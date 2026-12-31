"""Durable two-person approval workflow for bounded massban batches."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from calypsa.models import AuditLogEntry, MassbanApprovalRequest

MASSBAN_APPROVAL_TTL = timedelta(hours=24)
MAX_MASSBAN_TARGETS = 5
MAX_PENDING_MASSBAN_REQUESTS_PER_GUILD = 50
MAX_PENDING_MASSBAN_REQUESTS_PER_REQUESTER = 5
MAX_POSTGRES_BIGINT = 9_223_372_036_854_775_807
MAX_POSTGRES_INTEGER = 2_147_483_647
MAX_EXPIRED_MASSBAN_REQUESTS_PER_PASS = 100
MASSBAN_APPROVAL_BYPASS_NOTE = "Approval bypassed by the requester with moderation.massban.bypass_approval."



def _valid_massban_target_ids(value: object) -> bool:
    """Validate the persisted target list before using it for state transitions."""
    if not isinstance(value, list) or not 1 <= len(value) <= MAX_MASSBAN_TARGETS:
        return False
    if any(
        type(item) is not int or not 1 <= item <= MAX_POSTGRES_BIGINT
        for item in value
    ):
        return False
    return len(set(value)) == len(value)


def _valid_massban_reason(value: object) -> bool:
    """Validate the persisted moderation reason before approval or execution."""
    return isinstance(value, str) and 1 <= len(value.strip()) <= 1000


def _valid_massban_result_rows(
    value: object, target_ids: list[int], *, allow_started: bool,
) -> bool:
    """Fail closed when persisted per-target JSON no longer matches its contract."""
    if not isinstance(value, list):
        return False
    allowed_statuses = {"completed", "failed", "skipped", "unknown"}
    if allow_started:
        allowed_statuses.add("started")
    seen: set[int] = set()
    for row in value:
        if not isinstance(row, dict):
            return False
        if (
            not {"target_id", "status"}.issubset(row)
            or set(row).difference({"target_id", "status", "case_number", "message"})
        ):
            return False
        target_id = row.get("target_id")
        if (
            type(target_id) is not int
            or target_id not in target_ids
            or target_id in seen
        ):
            return False
        status = row.get("status")
        if not isinstance(status, str) or status not in allowed_statuses:
            return False
        if status == "started" and set(row).difference({"target_id", "status"}):
            return False
        if "case_number" in row and status != "completed":
            return False
        case_number = row.get("case_number")
        if case_number is not None and (
            type(case_number) is not int
            or not 1 <= case_number <= MAX_POSTGRES_INTEGER
        ):
            return False
        message = row.get("message")
        if message is not None and (
            not isinstance(message, str) or len(message) > 500
        ):
            return False
        seen.add(target_id)
    return True


class MassbanApprovalError(ValueError):
    """Raised when a massban approval transition is invalid."""


class MassbanExecutionOutcomeUnknown(MassbanApprovalError):
    """Raised when an execution-stage result may not have been durably recorded."""


def _positive_integer(value: object, field: str, *, maximum: int) -> int:
    if type(value) is not int or not 1 <= value <= maximum:
        raise MassbanApprovalError(
            f"{field} must be a positive integer no greater than {maximum}."
        )
    return value


def _current_time(value: datetime | None) -> datetime:
    if value is None:
        return datetime.now(UTC)
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise MassbanApprovalError("Current time must be a timezone-aware datetime.")
    return value.astimezone(UTC)


class MassbanApprovalService:
    """Persist and serialize second-staff review of small massban requests.

    Review and execution claims are separate single-use transitions. A request
    left in `executing` after a process crash is deliberately not auto-replayed:
    operators must inspect moderation cases before deciding how to recover it.
    """

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create_request(
        self, *, guild, actor, guild_id: int, requester_id: int,
        target_user_ids: list[int], reason: str,
        now: datetime | None = None,
    ) -> MassbanApprovalRequest:
        """Authorize a requester and create a pending two-person review."""
        if getattr(getattr(actor, "guild", None), "id", None) != getattr(guild, "id", None):
            raise MassbanApprovalError("Massban requester must belong to the target server.")
        if getattr(actor, "id", None) != requester_id or getattr(guild, "id", None) != guild_id:
            raise MassbanApprovalError("Massban requester identity does not match the request.")
        # Snapshot caller-owned target IDs before the awaited RBAC check. A
        # mutable list must not be able to change between validation and save.
        target_snapshot = list(target_user_ids) if isinstance(target_user_ids, list) else target_user_ids
        if not await _massban_rbac_permissions_available(
            self.session, guild, actor, ("moderation.massban",),
        ):
            raise MassbanApprovalError("Missing Calypsa permission: moderation.massban.")
        return await self._create_request_unchecked(
            guild_id=guild_id, requester_id=requester_id,
            target_user_ids=target_snapshot, reason=reason, now=now,
        )

    async def _create_request_unchecked(
        self, *, guild_id: int, requester_id: int,
        target_user_ids: list[int], reason: str,
        now: datetime | None = None, bypass_approval_by: int | None = None,
    ) -> MassbanApprovalRequest:
        guild_id = _positive_integer(
            guild_id, "Guild ID", maximum=MAX_POSTGRES_BIGINT
        )
        requester_id = _positive_integer(
            requester_id, "Requester ID", maximum=MAX_POSTGRES_BIGINT
        )
        # Also defend the internal entry point: the request payload must remain
        # unchanged across capacity locks and database count queries.
        target_snapshot = list(target_user_ids) if isinstance(target_user_ids, list) else target_user_ids
        current = _current_time(now)
        if not isinstance(reason, str):
            raise MassbanApprovalError("Reason must be a string.")
        clean_reason = reason.strip()
        if (
            not isinstance(target_snapshot, list)
            or not 1 <= len(target_snapshot) <= MAX_MASSBAN_TARGETS
            or any(type(item) is not int or not 1 <= item <= 9_223_372_036_854_775_807 for item in target_snapshot)
            or len(set(target_snapshot)) != len(target_snapshot)
        ):
            raise MassbanApprovalError("Massban requests require 1–5 unique positive member IDs.")
        if not clean_reason or len(clean_reason) > 1000:
            raise MassbanApprovalError("Reason must contain 1–1000 characters.")
        bypass_actor_id = None
        if bypass_approval_by is not None:
            bypass_actor_id = _positive_integer(
                bypass_approval_by, "Bypass actor ID", maximum=MAX_POSTGRES_BIGINT,
            )
            if bypass_actor_id != requester_id:
                raise MassbanApprovalError("Only the requester may create a bypassed massban.")
        else:
            # Serialize pending-capacity checks per guild until this transaction commits.
            # Bypassed requests are already approved and do not consume pending capacity.
            await self._lock_pending_request_capacity(guild_id)
            pending_guild_count = await self.session.scalar(
                select(func.count(MassbanApprovalRequest.id)).where(
                    MassbanApprovalRequest.guild_id == guild_id,
                    MassbanApprovalRequest.status == "pending_approval",
                    MassbanApprovalRequest.expires_at > current,
                )
            ) or 0
            pending_requester_count = await self.session.scalar(
                select(func.count(MassbanApprovalRequest.id)).where(
                    MassbanApprovalRequest.guild_id == guild_id,
                    MassbanApprovalRequest.requester_id == requester_id,
                    MassbanApprovalRequest.status == "pending_approval",
                    MassbanApprovalRequest.expires_at > current,
                )
            ) or 0
            if pending_guild_count >= MAX_PENDING_MASSBAN_REQUESTS_PER_GUILD:
                raise MassbanApprovalError("This server already has too many pending massban requests.")
            if pending_requester_count >= MAX_PENDING_MASSBAN_REQUESTS_PER_REQUESTER:
                raise MassbanApprovalError("You already have the maximum number of pending massban requests.")
        request = MassbanApprovalRequest(
            guild_id=guild_id,
            requester_id=requester_id,
            target_user_ids=list(target_snapshot),
            reason=clean_reason,
            status="approved" if bypass_actor_id is not None else "pending_approval",
            reviewer_id=bypass_actor_id,
            reviewed_at=current if bypass_actor_id is not None else None,
            review_note=MASSBAN_APPROVAL_BYPASS_NOTE if bypass_actor_id is not None else None,
            expires_at=current + MASSBAN_APPROVAL_TTL,
        )
        self.session.add(request)
        await self.session.flush()
        bypass_details = {
            "request_id": request.id,
            "target_count": len(target_snapshot),
        }
        if bypass_actor_id is not None:
            bypass_details.update({
                "target_ids": list(target_snapshot),
                "reason": clean_reason[:500],
            })
        self.session.add(AuditLogEntry(
            guild_id=guild_id,
            event_type="massban_approval_bypassed" if bypass_actor_id is not None else "massban_approval_requested",
            actor_id=requester_id,
            details=bypass_details,
        ))
        await self.session.flush()
        return request

    async def _lock_pending_request_capacity(self, guild_id: int) -> None:
        """Serialize pending-capacity checks for one guild on PostgreSQL."""
        bind = self.session.get_bind()
        if bind.dialect.name != "postgresql":
            # SQLite-backed unit tests do not exercise concurrent production writes.
            return
        lock_name = f"calypsa:massban-pending-capacity:guild:{guild_id}"
        await self.session.execute(
            select(func.pg_advisory_xact_lock(func.hashtextextended(lock_name, 0)))
        )

    async def list_pending(
        self, *, guild, actor, guild_id: int, limit: int = 20,
        now: datetime | None = None,
    ) -> list[MassbanApprovalRequest]:
        """Authorize staff before listing or expiring pending requests."""
        if getattr(getattr(actor, "guild", None), "id", None) != getattr(guild, "id", None):
            raise MassbanApprovalError("Massban reviewer must belong to the target server.")
        if getattr(guild, "id", None) != guild_id:
            raise MassbanApprovalError("Massban guild identity does not match the request list.")
        # Validate caller-controlled values before any RBAC/database lookup.
        guild_id = _positive_integer(
            guild_id, "Guild ID", maximum=MAX_POSTGRES_BIGINT
        )
        if type(limit) is not int or not 1 <= limit <= 100:
            raise MassbanApprovalError("List limit must be an integer between 1 and 100.")
        if not await _massban_rbac_permissions_available(
            self.session, guild, actor, ("moderation.massban.approve",),
        ):
            raise MassbanApprovalError("Missing Calypsa permission: moderation.massban.approve.")
        return await self._list_pending_unchecked(guild_id=guild_id, limit=limit, now=now)

    async def _list_pending_unchecked(
        self, *, guild_id: int, limit: int = 20,
        now: datetime | None = None,
    ) -> list[MassbanApprovalRequest]:
        guild_id = _positive_integer(
            guild_id, "Guild ID", maximum=MAX_POSTGRES_BIGINT
        )
        if type(limit) is not int or not 1 <= limit <= 100:
            raise MassbanApprovalError("List limit must be an integer between 1 and 100.")
        current = _current_time(now)
        expired = list((await self.session.scalars(
            select(MassbanApprovalRequest).where(
                MassbanApprovalRequest.guild_id == guild_id,
                MassbanApprovalRequest.status == "pending_approval",
                MassbanApprovalRequest.expires_at <= current,
            ).order_by(
                MassbanApprovalRequest.expires_at.asc(),
                MassbanApprovalRequest.id.asc(),
            ).limit(MAX_EXPIRED_MASSBAN_REQUESTS_PER_PASS).with_for_update(skip_locked=True)
        )).all())
        for request in expired:
            request.status = "expired"
            self.session.add(AuditLogEntry(
                guild_id=guild_id, event_type="massban_approval_expired",
                actor_id=None, details={"request_id": request.id},
            ))
        if expired:
            await self.session.flush()
        rows = list((await self.session.scalars(
            select(MassbanApprovalRequest).where(
                MassbanApprovalRequest.guild_id == guild_id,
                MassbanApprovalRequest.status == "pending_approval",
                MassbanApprovalRequest.expires_at > current,
            ).order_by(MassbanApprovalRequest.created_at.asc(), MassbanApprovalRequest.id.asc()).limit(limit)
        )).all())
        return rows

    async def get_request(
        self, *, guild, actor, guild_id: int, request_id: int,
    ) -> MassbanApprovalRequest | None:
        """Return a request only to its requester or an authorized reviewer."""
        if getattr(getattr(actor, "guild", None), "id", None) != getattr(guild, "id", None):
            raise MassbanApprovalError("Massban inspector must belong to the target server.")
        if getattr(guild, "id", None) != guild_id:
            raise MassbanApprovalError("Massban guild identity does not match the request.")
        request = await self._get_request_unchecked(guild_id=guild_id, request_id=request_id)
        if request is not None and request.requester_id != getattr(actor, "id", None):
            if not await _massban_rbac_permissions_available(
                self.session, guild, actor, ("moderation.massban.approve",),
            ):
                raise MassbanApprovalError("Missing Calypsa permission: moderation.massban.approve.")
        return request

    async def _get_request_unchecked(
        self, *, guild_id: int, request_id: int,
    ) -> MassbanApprovalRequest | None:
        """Internal guild-scoped lookup for trusted service fixtures."""
        guild_id = _positive_integer(
            guild_id, "Guild ID", maximum=MAX_POSTGRES_BIGINT
        )
        request_id = _positive_integer(
            request_id, "Request ID", maximum=MAX_POSTGRES_INTEGER
        )
        return await self.session.scalar(
            select(MassbanApprovalRequest).where(
                MassbanApprovalRequest.id == request_id,
                MassbanApprovalRequest.guild_id == guild_id,
            )
        )

    async def review_request(
        self, *, guild, actor, guild_id: int, request_id: int, reviewer_id: int,
        approve: bool, note: str | None = None,
        now: datetime | None = None,
    ) -> bool:
        """Authorize a reviewer immediately before recording the decision."""
        if getattr(getattr(actor, "guild", None), "id", None) != getattr(guild, "id", None):
            raise MassbanApprovalError("Massban reviewer must belong to the target server.")
        if getattr(actor, "id", None) != reviewer_id or getattr(guild, "id", None) != guild_id:
            raise MassbanApprovalError("Massban reviewer identity does not match the review.")
        required = ("moderation.massban.approve", "moderation.ban") if approve else ("moderation.massban.approve",)
        if not await _massban_rbac_permissions_available(
            self.session, guild, actor, required,
        ):
            raise MassbanApprovalError(
                "Missing Calypsa permission: " + ", ".join(required) + "."
            )
        return await self._review_request_unchecked(
            guild_id=guild_id, request_id=request_id, reviewer_id=reviewer_id,
            approve=approve, note=note, now=now,
        )

    async def _review_request_unchecked(
        self, *, guild_id: int, request_id: int, reviewer_id: int,
        approve: bool, note: str | None = None,
        now: datetime | None = None,
    ) -> bool:
        guild_id = _positive_integer(
            guild_id, "Guild ID", maximum=MAX_POSTGRES_BIGINT
        )
        request_id = _positive_integer(
            request_id, "Request ID", maximum=MAX_POSTGRES_INTEGER
        )
        reviewer_id = _positive_integer(
            reviewer_id, "Reviewer ID", maximum=MAX_POSTGRES_BIGINT
        )
        if not isinstance(approve, bool):
            raise MassbanApprovalError("Approval decision must be a boolean.")
        if note is not None and not isinstance(note, str):
            raise MassbanApprovalError("Review note must be a string or None.")
        current = _current_time(now)
        clean_note = (note or "").strip() or None
        if clean_note is not None and len(clean_note) > 500:
            raise MassbanApprovalError("Review notes must be 500 characters or fewer.")
        request = await self.session.scalar(
            select(MassbanApprovalRequest).where(
                MassbanApprovalRequest.id == request_id,
                MassbanApprovalRequest.guild_id == guild_id,
                MassbanApprovalRequest.status == "pending_approval",
            ).with_for_update()
        )
        if request is None or request.requester_id == reviewer_id:
            return False
        # Do not approve a record whose persisted execution inputs have drifted
        # from the same contract enforced at request creation.
        if (
            not _valid_massban_target_ids(request.target_user_ids)
            or not _valid_massban_reason(request.reason)
        ):
            return False
        if self._utc(request.expires_at) <= current:
            request.status = "expired"
            self.session.add(AuditLogEntry(
                guild_id=guild_id, event_type="massban_approval_expired",
                actor_id=None, details={"request_id": request.id},
            ))
            await self.session.flush()
            return False
        request.status = "approved" if approve else "rejected"
        request.reviewer_id = reviewer_id
        request.reviewed_at = current
        request.review_note = clean_note
        self.session.add(AuditLogEntry(
            guild_id=guild_id,
            event_type="massban_approval_approved" if approve else "massban_approval_rejected",
            actor_id=reviewer_id,
            target_id=request.requester_id,
            details={"request_id": request.id, "target_count": len(request.target_user_ids)},
        ))
        await self.session.flush()
        return True

    async def claim_execution(
        self, *, guild, actor, guild_id: int, request_id: int,
        now: datetime | None = None,
    ) -> MassbanApprovalRequest | None:
        """Revalidate the real reviewer and both permission systems before claiming."""
        if getattr(getattr(actor, "guild", None), "id", None) != getattr(guild, "id", None):
            raise MassbanApprovalError("Massban executor must belong to the target server.")
        if getattr(guild, "id", None) != guild_id:
            raise MassbanApprovalError("Massban guild identity does not match the execution claim.")
        guild_id = _positive_integer(
            guild_id, "Guild ID", maximum=MAX_POSTGRES_BIGINT
        )
        request_id = _positive_integer(
            request_id, "Request ID", maximum=MAX_POSTGRES_INTEGER
        )
        reviewer_id = _positive_integer(
            getattr(actor, "id", None), "Reviewer ID", maximum=MAX_POSTGRES_BIGINT
        )
        candidate = await self.session.scalar(
            select(MassbanApprovalRequest).where(
                MassbanApprovalRequest.id == request_id,
                MassbanApprovalRequest.guild_id == guild_id,
                MassbanApprovalRequest.status == "approved",
                MassbanApprovalRequest.reviewer_id == reviewer_id,
            ).with_for_update()
        )
        if candidate is None:
            return None
        bypassed = (
            candidate.requester_id == reviewer_id
            and candidate.review_note == MASSBAN_APPROVAL_BYPASS_NOTE
        )
        if candidate.requester_id == reviewer_id and not bypassed:
            return None
        required_permissions = (
            ("moderation.massban", "moderation.massban.bypass_approval", "moderation.ban")
            if bypassed else ("moderation.massban.approve", "moderation.ban")
        )
        rbac_available = await _massban_rbac_permissions_available(
            self.session, guild, actor, required_permissions,
        )
        discord_available = _discord_ban_permissions_available(guild, actor)
        return await self._claim_execution_unchecked(
            guild_id=guild_id, request_id=request_id, reviewer_id=reviewer_id,
            permission_available=discord_available,
            rbac_permission_available=rbac_available, now=now,
        )

    async def _claim_execution_unchecked(
        self, *, guild_id: int, request_id: int, reviewer_id: int,
        now: datetime | None = None, permission_available: bool = True,
        rbac_permission_available: bool = True,
    ) -> MassbanApprovalRequest | None:
        """Internal single-use state transition after permission validation."""
        guild_id = _positive_integer(
            guild_id, "Guild ID", maximum=MAX_POSTGRES_BIGINT
        )
        request_id = _positive_integer(
            request_id, "Request ID", maximum=MAX_POSTGRES_INTEGER
        )
        reviewer_id = _positive_integer(
            reviewer_id, "Reviewer ID", maximum=MAX_POSTGRES_BIGINT
        )
        if type(permission_available) is not bool:
            raise MassbanApprovalError("Execution permission state must be a boolean.")
        if type(rbac_permission_available) is not bool:
            raise MassbanApprovalError("RBAC execution permission state must be a boolean.")
        current = _current_time(now)
        request = await self.session.scalar(
            select(MassbanApprovalRequest).where(
                MassbanApprovalRequest.id == request_id,
                MassbanApprovalRequest.guild_id == guild_id,
                MassbanApprovalRequest.status == "approved",
                MassbanApprovalRequest.reviewer_id == reviewer_id,
            ).with_for_update()
        )
        if request is None:
            return None
        # Self-execution is permitted only for the exact marker created by the
        # Dashboard's permission-checked bypass path. Ordinary requests remain
        # strictly two-person even if their requester can execute other bans.
        if (
            request.requester_id == reviewer_id
            and request.review_note != MASSBAN_APPROVAL_BYPASS_NOTE
        ):
            return None
        # Revalidate immediately before consuming the one-shot execution claim.
        # Invalid persisted content stays approved for operator inspection.
        if (
            not _valid_massban_target_ids(request.target_user_ids)
            or not _valid_massban_reason(request.reason)
        ):
            return None
        if self._utc(request.expires_at) <= current:
            request.status = "expired"
            self.session.add(AuditLogEntry(
                guild_id=guild_id,
                event_type="massban_approval_expired",
                actor_id=None,
                target_id=request.requester_id,
                details={"request_id": request.id, "stage": "approved_unclaimed"},
            ))
            await self.session.flush()
            return None
        # Expiry is persisted even when Discord permissions have since been
        # removed. Otherwise keep the approved row untouched and unclaimed.
        if not permission_available or not rbac_permission_available:
            return None
        request.status = "executing"
        request.results = []
        await self.session.flush()
        self.session.add(AuditLogEntry(
            guild_id=guild_id, event_type="massban_execution_started",
            actor_id=reviewer_id, target_id=request.requester_id,
            details={"request_id": request.id, "target_count": len(request.target_user_ids)},
        ))
        await self.session.flush()
        return request

    async def record_target_result(
        self, *, guild, actor, guild_id: int, request_id: int, reviewer_id: int,
        target_id: int, status: str, case_number: int | None = None,
        message: str | None = None,
    ) -> bool:
        """Bind result persistence to the actual reviewer and target guild."""
        self._validate_execution_actor(guild=guild, actor=actor, guild_id=guild_id, reviewer_id=reviewer_id)
        return await self._record_target_result_unchecked(
            guild_id=guild_id, request_id=request_id, reviewer_id=reviewer_id,
            target_id=target_id, status=status, case_number=case_number, message=message,
        )

    async def _record_target_result_unchecked(
        self, *, guild_id: int, request_id: int, reviewer_id: int,
        target_id: int, status: str, case_number: int | None = None,
        message: str | None = None,
    ) -> bool:
        """Internal persistence transition after a Discord operation."""
        guild_id = _positive_integer(
            guild_id, "Guild ID", maximum=MAX_POSTGRES_BIGINT
        )
        request_id = _positive_integer(
            request_id, "Request ID", maximum=MAX_POSTGRES_INTEGER
        )
        reviewer_id = _positive_integer(
            reviewer_id, "Reviewer ID", maximum=MAX_POSTGRES_BIGINT
        )
        target_id = _positive_integer(
            target_id, "Target ID", maximum=MAX_POSTGRES_BIGINT
        )
        if not isinstance(status, str) or status not in {
            "started", "completed", "failed", "skipped", "unknown"
        }:
            raise MassbanApprovalError("Execution result status is invalid.")
        if case_number is not None:
            _positive_integer(
                case_number, "Case number", maximum=MAX_POSTGRES_INTEGER
            )
        if message is not None and (
            not isinstance(message, str) or len(message) > 500
        ):
            raise MassbanApprovalError("Execution result message must be 500 characters or fewer.")
        request = await self.session.scalar(
            select(MassbanApprovalRequest).where(
                MassbanApprovalRequest.id == request_id,
                MassbanApprovalRequest.guild_id == guild_id,
                MassbanApprovalRequest.status == "executing",
                MassbanApprovalRequest.reviewer_id == reviewer_id,
            ).with_for_update()
        )
        if request is None:
            return False
        target_ids = request.target_user_ids
        if not _valid_massban_target_ids(target_ids) or target_id not in target_ids:
            return False
        stored_results = request.results
        if stored_results is None:
            current_results = []
        else:
            if not _valid_massban_result_rows(
                stored_results, target_ids, allow_started=True
            ):
                return False
            # Copy the JSON list before appending. SQLAlchemy's plain JSON
            # column does not track in-place list mutations.
            current_results = list(stored_results)
        existing = next((item for item in current_results if item.get("target_id") == target_id), None)
        if existing is not None:
            if existing.get("status") != "started" or status == "started":
                return False
            current_results.remove(existing)
        elif status != "started":
            raise MassbanApprovalError("A target must be marked started before recording its outcome.")
        result: dict[str, object] = {"target_id": target_id, "status": status}
        if case_number is not None:
            result["case_number"] = case_number
        if message:
            result["message"] = message
        current_results.append(result)
        request.results = current_results
        await self.session.flush()
        return True

    async def finish_execution(
        self, *, guild, actor, guild_id: int, request_id: int, reviewer_id: int,
        now: datetime | None = None,
    ) -> bool:
        """Bind the terminal execution transition to its Discord reviewer."""
        self._validate_execution_actor(guild=guild, actor=actor, guild_id=guild_id, reviewer_id=reviewer_id)
        return await self._finish_execution_unchecked(
            guild_id=guild_id, request_id=request_id, reviewer_id=reviewer_id, now=now,
        )

    async def _finish_execution_unchecked(
        self, *, guild_id: int, request_id: int, reviewer_id: int,
        now: datetime | None = None,
    ) -> bool:
        """Internal terminal transition after every target result is persisted."""
        guild_id = _positive_integer(
            guild_id, "Guild ID", maximum=MAX_POSTGRES_BIGINT
        )
        request_id = _positive_integer(
            request_id, "Request ID", maximum=MAX_POSTGRES_INTEGER
        )
        reviewer_id = _positive_integer(
            reviewer_id, "Reviewer ID", maximum=MAX_POSTGRES_BIGINT
        )
        current = _current_time(now)
        request = await self.session.scalar(
            select(MassbanApprovalRequest).where(
                MassbanApprovalRequest.id == request_id,
                MassbanApprovalRequest.guild_id == guild_id,
                MassbanApprovalRequest.status == "executing",
                MassbanApprovalRequest.reviewer_id == reviewer_id,
            ).with_for_update()
        )
        if request is None:
            return False
        target_ids = request.target_user_ids
        results = request.results
        if (
            not _valid_massban_target_ids(target_ids)
            or not _valid_massban_result_rows(results, target_ids, allow_started=False)
        ):
            return False
        if len(results) != len(target_ids) or {
            item.get("target_id") for item in results
        } != set(target_ids):
            return False
        succeeded = sum(1 for item in results if item.get("status") == "completed")
        request.status = "completed" if succeeded == len(results) else "partial"
        request.completed_at = current
        self.session.add(AuditLogEntry(
            guild_id=guild_id,
            event_type="massban_execution_completed" if request.status == "completed" else "massban_execution_partial",
            actor_id=reviewer_id, target_id=request.requester_id,
            details={"request_id": request.id, "completed_count": succeeded, "target_count": len(results)},
        ))
        await self.session.flush()
        return True

    async def cancel_request(
        self, *, guild, actor, guild_id: int, request_id: int, requester_id: int,
        now: datetime | None = None,
    ) -> bool:
        """Validate the Discord actor before allowing requester-owned cancellation."""
        if getattr(getattr(actor, "guild", None), "id", None) != getattr(guild, "id", None):
            raise MassbanApprovalError("Massban requester must belong to the target server.")
        if getattr(actor, "id", None) != requester_id or getattr(guild, "id", None) != guild_id:
            raise MassbanApprovalError("Massban requester identity does not match the cancellation.")
        return await self._cancel_request_unchecked(
            guild_id=guild_id, request_id=request_id, requester_id=requester_id, now=now,
        )

    async def _cancel_request_unchecked(
        self, *, guild_id: int, request_id: int, requester_id: int,
        now: datetime | None = None,
    ) -> bool:
        """Internal state transition; caller must establish requester identity."""
        guild_id = _positive_integer(
            guild_id, "Guild ID", maximum=MAX_POSTGRES_BIGINT
        )
        request_id = _positive_integer(
            request_id, "Request ID", maximum=MAX_POSTGRES_INTEGER
        )
        requester_id = _positive_integer(
            requester_id, "Requester ID", maximum=MAX_POSTGRES_BIGINT
        )
        current = _current_time(now)
        request = await self.session.scalar(
            select(MassbanApprovalRequest).where(
                MassbanApprovalRequest.id == request_id,
                MassbanApprovalRequest.guild_id == guild_id,
                MassbanApprovalRequest.status == "pending_approval",
            ).with_for_update()
        )
        if request is None or request.requester_id != requester_id:
            return False
        if self._utc(request.expires_at) <= current:
            request.status = "expired"
            self.session.add(AuditLogEntry(
                guild_id=guild_id,
                event_type="massban_approval_expired",
                actor_id=None,
                target_id=request.requester_id,
                details={"request_id": request.id, "stage": "requester_cancel"},
            ))
            await self.session.flush()
            return False
        request.status = "cancelled"
        self.session.add(AuditLogEntry(
            guild_id=guild_id, event_type="massban_approval_cancelled",
            actor_id=requester_id, details={"request_id": request.id},
        ))
        await self.session.flush()
        return True

    @staticmethod
    def _validate_execution_actor(*, guild, actor, guild_id: int, reviewer_id: int) -> None:
        if getattr(getattr(actor, "guild", None), "id", None) != getattr(guild, "id", None):
            raise MassbanApprovalError("Massban executor must belong to the target server.")
        if getattr(guild, "id", None) != guild_id or getattr(actor, "id", None) != reviewer_id:
            raise MassbanApprovalError("Massban executor identity does not match the execution record.")
        _positive_integer(guild_id, "Guild ID", maximum=MAX_POSTGRES_BIGINT)
        _positive_integer(reviewer_id, "Reviewer ID", maximum=MAX_POSTGRES_BIGINT)

    @staticmethod
    def _utc(value: datetime) -> datetime:
        if value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value.astimezone(UTC)


async def _massban_rbac_permissions_available(session, guild, actor, permissions: tuple[str, ...]) -> bool:
    """Revalidate Calypsa permissions at the shared execution boundary."""
    from calypsa.rbac import RBACService, Subject

    if getattr(getattr(actor, "guild", None), "id", None) != getattr(guild, "id", None):
        return False
    subject = Subject(
        guild_id=guild.id,
        user_id=actor.id,
        is_guild_owner=(actor.id == getattr(guild, "owner_id", None)),
    )
    decisions = await RBACService(session).check_many(subject, permissions)
    return all(decisions[key].allowed for key in permissions)


def _discord_ban_permissions_available(guild, actor) -> bool:
    """Fail closed when the actor or bot lost Discord Ban Members permission."""
    actor_guild = getattr(actor, "guild", None)
    if getattr(actor_guild, "id", None) != getattr(guild, "id", None):
        return False
    actor_permissions = getattr(actor, "guild_permissions", None)
    is_guild_owner = getattr(actor, "id", None) == getattr(guild, "owner_id", None)
    if not is_guild_owner and not getattr(actor_permissions, "ban_members", False):
        return False
    bot_member = getattr(guild, "me", None)
    bot_permissions = getattr(bot_member, "guild_permissions", None)
    return bool(getattr(bot_permissions, "ban_members", False))


def _validated_direct_massban_inputs(guild, targets: object, reason: object) -> tuple[list[int], str]:
    """Validate a direct batch before recording its bypass audit or banning members."""
    if not isinstance(reason, str) or not 1 <= len(reason.strip()) <= 1000:
        raise MassbanApprovalError("Massban reason must contain 1–1000 characters.")
    if (
        not isinstance(targets, list)
        or not 1 <= len(targets) <= MAX_MASSBAN_TARGETS
    ):
        raise MassbanApprovalError("Direct massban requires 1–5 target members.")
    target_ids: list[int] = []
    for target in targets:
        target_id = getattr(target, "id", None)
        target_guild_id = getattr(getattr(target, "guild", None), "id", None)
        if (
            type(target_id) is not int
            or not 1 <= target_id <= MAX_POSTGRES_BIGINT
            or target_guild_id != guild.id
        ):
            raise MassbanApprovalError(
                "Every direct massban target must be a valid member of this server."
            )
        if target_id in target_ids:
            raise MassbanApprovalError("Direct massban targets must be unique.")
        target_ids.append(target_id)
    return target_ids, reason.strip()


async def execute_massban_without_approval(
    database, *, guild, actor, targets: list, reason: str,
) -> list[dict[str, object]]:
    """Execute a permission-gated direct massban and explicitly audit the bypass."""
    guild_id = _positive_integer(
        getattr(guild, "id", None), "Guild ID", maximum=MAX_POSTGRES_BIGINT
    )
    _positive_integer(
        getattr(actor, "id", None), "Actor ID", maximum=MAX_POSTGRES_BIGINT
    )
    if getattr(getattr(actor, "guild", None), "id", None) != guild_id:
        raise MassbanApprovalError("Direct massban actor must belong to the target server.")
    # Freeze the caller's mutable list before the first await. Authorization below
    # can yield control; audit IDs and moderation actions must use the exact same
    # validated batch even if another task mutates the original list meanwhile.
    if not isinstance(targets, list):
        raise MassbanApprovalError("Direct massban requires 1–5 target members.")
    target_snapshot = list(targets)
    # Reject malformed batches and reasons before Discord permission inspection,
    # RBAC/database access, bypass audit persistence, or any moderation action.
    target_ids, clean_reason = _validated_direct_massban_inputs(guild, target_snapshot, reason)
    if not _discord_ban_permissions_available(guild, actor):
        raise MassbanApprovalError(
            "Direct massban requires the actor and Calypsa to have Discord Ban Members permission in this server."
        )
    from calypsa.models import AuditLogEntry
    from calypsa.moderation import ModerationError, ModerationOutcomeUnknown, ModerationService

    async with database.session() as session:
        required_permissions = (
            "moderation.massban",
            "moderation.massban.bypass_approval",
            "moderation.ban",
        )
        if not await _massban_rbac_permissions_available(
            session, guild, actor, required_permissions,
        ):
            raise MassbanApprovalError(
                "Direct massban requires Calypsa permissions: "
                "moderation.massban, moderation.massban.bypass_approval, "
                "and moderation.ban."
            )
        session.add(AuditLogEntry(
            guild_id=guild.id, event_type="massban_approval_bypassed",
            actor_id=actor.id,
            details={"target_ids": target_ids, "target_count": len(target_ids), "reason": clean_reason[:500]},
        ))
        await session.commit()

    results: list[dict[str, object]] = []
    for target in target_snapshot:
        try:
            async with database.session() as session:
                case = await ModerationService(session).execute(
                    guild, actor, target, "ban", clean_reason,
                )
                await session.commit()
            results.append({"target_id": target.id, "status": "completed", "case_number": case.case_number})
        except ModerationOutcomeUnknown as exc:
            results.append({"target_id": target.id, "status": "unknown", "message": str(exc)[:300]})
        except ModerationError as exc:
            # ModerationService has recorded a known validation/Discord failure.
            results.append({"target_id": target.id, "status": "failed", "message": str(exc)[:300]})
        except Exception:
            # An unexpected error may occur after Discord accepted the ban but
            # before the case outcome committed. Never mislabel it as a definite
            # failure: operators must reconcile Discord state and the case.
            results.append({
                "target_id": target.id,
                "status": "unknown",
                "message": "Outcome may be ambiguous; inspect Discord ban state and moderation case history.",
            })
    return results


async def execute_approved_massban(
    database, *, guild, reviewer, request_id: int,
) -> tuple[str, list[dict[str, object]]] | None:
    """Claim and execute an approved batch once, persisting every target transition.

    A crash after a target is marked started leaves that target visibly ambiguous;
    the request is never automatically replayed because Discord may have accepted
    the ban before the worker or database failed.
    """
    import discord

    from calypsa.moderation import ModerationError, ModerationOutcomeUnknown, ModerationService

    async with database.session() as session:
        request = await MassbanApprovalService(session).claim_execution(
            guild=guild, actor=reviewer,
            guild_id=guild.id, request_id=request_id,
        )
        if request is None:
            # Persist an expiry transition made by claim_execution even though
            # no execution claim was returned.
            await session.commit()
            return None
        target_ids = list(request.target_user_ids)
        reason = request.reason
        await session.commit()

    results: list[dict[str, object]] = []
    for target_id in target_ids:
        async with database.session() as session:
            marked = await MassbanApprovalService(session).record_target_result(
                guild=guild, actor=reviewer,
                guild_id=guild.id, request_id=request_id, reviewer_id=reviewer.id,
                target_id=target_id, status="started",
            )
            if not marked:
                await session.rollback()
                raise MassbanExecutionOutcomeUnknown(
                    f"Target {target_id} was already started or the approval claim is no longer valid."
                )
            await session.commit()
        try:
            target = guild.get_member(target_id)
            if target is None:
                target = await guild.fetch_member(target_id)
        except discord.NotFound:
            result_status = "skipped"
            result_message = "Member is no longer in this server."
            result_case_number = None
        except Exception:
            result_status = "unknown"
            result_message = "Member lookup failed; inspect before retrying."
            result_case_number = None
        else:
            try:
                async with database.session() as session:
                    case = await ModerationService(session).execute(
                        guild, reviewer, target, "ban", reason,
                    )
                result_status = "completed"
                result_message = None
                result_case_number = case.case_number
            except ModerationOutcomeUnknown as exc:
                result_status = "unknown"
                result_message = str(exc)[:300]
                result_case_number = None
            except ModerationError as exc:
                result_status = "failed"
                result_message = str(exc)[:300]
                result_case_number = None
            except Exception:
                result_status = "unknown"
                result_message = "Moderation outcome may be ambiguous; inspect Discord and case history."
                result_case_number = None

        result: dict[str, object] = {"target_id": target_id, "status": result_status}
        if result_case_number is not None:
            result["case_number"] = result_case_number
        if result_message:
            result["message"] = result_message
        async with database.session() as session:
            saved = await MassbanApprovalService(session).record_target_result(
                guild=guild, actor=reviewer,
                guild_id=guild.id, request_id=request_id, reviewer_id=reviewer.id,
                target_id=target_id, status=result_status,
                case_number=result_case_number, message=result_message,
            )
            if not saved:
                await session.rollback()
                raise MassbanExecutionOutcomeUnknown(
                    f"Could not persist the result for target {target_id}; inspect the request before recovery."
                )
            await session.commit()
        results.append(result)

    async with database.session() as session:
        service = MassbanApprovalService(session)
        finished = await service.finish_execution(
            guild=guild, actor=reviewer,
            guild_id=guild.id, request_id=request_id, reviewer_id=reviewer.id,
        )
        if not finished:
            await session.rollback()
            raise MassbanExecutionOutcomeUnknown("Execution results are incomplete; request remains in manual-review state.")
        await session.commit()
    return ("completed" if all(item["status"] == "completed" for item in results) else "partial", results)
