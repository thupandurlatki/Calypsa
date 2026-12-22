"""Durable two-person approval workflow for bounded massban batches."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from calypsa.models import AuditLogEntry, MassbanApprovalRequest

MASSBAN_APPROVAL_TTL = timedelta(hours=24)
MAX_MASSBAN_TARGETS = 5


class MassbanApprovalError(ValueError):
    """Raised when a massban approval transition is invalid."""


class MassbanApprovalService:
    """Persist and serialize second-staff review of small massban requests.

    Review and execution claims are separate single-use transitions. A request
    left in `executing` after a process crash is deliberately not auto-replayed:
    operators must inspect moderation cases before deciding how to recover it.
    """

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create_request(
        self, *, guild_id: int, requester_id: int,
        target_user_ids: list[int], reason: str,
        now: datetime | None = None,
    ) -> MassbanApprovalRequest:
        current = self._utc(now or datetime.now(UTC))
        if type(guild_id) is not int or type(requester_id) is not int or guild_id <= 0 or requester_id <= 0:
            raise MassbanApprovalError("A valid guild and requester are required.")
        if not isinstance(reason, str):
            raise MassbanApprovalError("Reason must be a string.")
        clean_reason = reason.strip()
        if (
            not isinstance(target_user_ids, list)
            or not 1 <= len(target_user_ids) <= MAX_MASSBAN_TARGETS
            or any(type(item) is not int or not 1 <= item <= 9_223_372_036_854_775_807 for item in target_user_ids)
            or len(set(target_user_ids)) != len(target_user_ids)
        ):
            raise MassbanApprovalError("Massban requests require 1–5 unique positive member IDs.")
        if not clean_reason or len(clean_reason) > 1000:
            raise MassbanApprovalError("Reason must contain 1–1000 characters.")
        request = MassbanApprovalRequest(
            guild_id=guild_id,
            requester_id=requester_id,
            target_user_ids=list(target_user_ids),
            reason=clean_reason,
            status="pending_approval",
            expires_at=current + MASSBAN_APPROVAL_TTL,
        )
        self.session.add(request)
        await self.session.flush()
        self.session.add(AuditLogEntry(
            guild_id=guild_id,
            event_type="massban_approval_requested",
            actor_id=requester_id,
            details={"request_id": request.id, "target_count": len(target_user_ids)},
        ))
        await self.session.flush()
        return request

    async def list_pending(
        self, *, guild_id: int, limit: int = 20,
        now: datetime | None = None,
    ) -> list[MassbanApprovalRequest]:
        if not 1 <= limit <= 100:
            raise MassbanApprovalError("List limit must be between 1 and 100.")
        current = self._utc(now or datetime.now(UTC))
        rows = list((await self.session.scalars(
            select(MassbanApprovalRequest).where(
                MassbanApprovalRequest.guild_id == guild_id,
                MassbanApprovalRequest.status == "pending_approval",
                MassbanApprovalRequest.expires_at > current,
            ).order_by(MassbanApprovalRequest.created_at.asc(), MassbanApprovalRequest.id.asc()).limit(limit)
        )).all())
        return rows

    async def review_request(
        self, *, guild_id: int, request_id: int, reviewer_id: int,
        approve: bool, note: str | None = None,
        now: datetime | None = None,
    ) -> bool:
        current = self._utc(now or datetime.now(UTC))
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
        if request.expires_at <= current:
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
        self, *, guild_id: int, request_id: int, reviewer_id: int,
    ) -> MassbanApprovalRequest | None:
        """Atomically consume an approved request exactly once."""
        request = await self.session.scalar(
            select(MassbanApprovalRequest).where(
                MassbanApprovalRequest.id == request_id,
                MassbanApprovalRequest.guild_id == guild_id,
                MassbanApprovalRequest.status == "approved",
                MassbanApprovalRequest.reviewer_id == reviewer_id,
            ).with_for_update()
        )
        if request is None or request.requester_id == reviewer_id:
            return None
        request.status = "executing"
        await self.session.flush()
        self.session.add(AuditLogEntry(
            guild_id=guild_id, event_type="massban_execution_started",
            actor_id=reviewer_id, target_id=request.requester_id,
            details={"request_id": request.id, "target_count": len(request.target_user_ids)},
        ))
        await self.session.flush()
        return request

    async def finish_execution(
        self, *, guild_id: int, request_id: int, reviewer_id: int,
        results: list[dict[str, object]], now: datetime | None = None,
    ) -> bool:
        if not isinstance(results, list) or not 1 <= len(results) <= MAX_MASSBAN_TARGETS:
            raise MassbanApprovalError("Execution results must contain 1–5 entries.")
        request = await self.session.scalar(
            select(MassbanApprovalRequest).where(
                MassbanApprovalRequest.id == request_id,
                MassbanApprovalRequest.guild_id == guild_id,
                MassbanApprovalRequest.status == "executing",
                MassbanApprovalRequest.reviewer_id == reviewer_id,
            ).with_for_update()
        )
        if request is None or len(results) != len(request.target_user_ids):
            return False
        safe_results: list[dict[str, object]] = []
        seen_targets: set[int] = set()
        for item in results:
            if not isinstance(item, dict) or set(item) - {"target_id", "status", "case_number", "message"}:
                raise MassbanApprovalError("Execution result contains unsupported fields.")
            if (
                type(item.get("target_id")) is not int
                or item["target_id"] not in request.target_user_ids
                or item["target_id"] in seen_targets
            ):
                raise MassbanApprovalError("Execution result target does not match the approved request.")
            seen_targets.add(item["target_id"])
            if item.get("status") not in {"completed", "failed", "skipped", "unknown"}:
                raise MassbanApprovalError("Execution result status is invalid.")
            safe_results.append(item)
        if seen_targets != set(request.target_user_ids):
            raise MassbanApprovalError("Execution results do not cover every approved target.")
        succeeded = sum(1 for item in safe_results if item.get("status") == "completed")
        request.results = safe_results
        request.status = "completed" if succeeded == len(safe_results) else "partial"
        request.completed_at = self._utc(now or datetime.now(UTC))
        self.session.add(AuditLogEntry(
            guild_id=guild_id,
            event_type="massban_execution_completed" if request.status == "completed" else "massban_execution_partial",
            actor_id=reviewer_id, target_id=request.requester_id,
            details={"request_id": request.id, "completed_count": succeeded, "target_count": len(safe_results)},
        ))
        await self.session.flush()
        return True

    async def cancel_request(
        self, *, guild_id: int, request_id: int, requester_id: int,
    ) -> bool:
        request = await self.session.scalar(
            select(MassbanApprovalRequest).where(
                MassbanApprovalRequest.id == request_id,
                MassbanApprovalRequest.guild_id == guild_id,
                MassbanApprovalRequest.status == "pending_approval",
            ).with_for_update()
        )
        if request is None or request.requester_id != requester_id:
            return False
        request.status = "cancelled"
        self.session.add(AuditLogEntry(
            guild_id=guild_id, event_type="massban_approval_cancelled",
            actor_id=requester_id, details={"request_id": request.id},
        ))
        await self.session.flush()
        return True

    @staticmethod
    def _utc(value: datetime) -> datetime:
        if value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value.astimezone(UTC)


async def execute_approved_massban(
    database, *, guild, reviewer, request_id: int,
) -> tuple[str, list[dict[str, object]]] | None:
    """Claim and execute an approved batch once, using the reviewer as executor.

    A crash after the claim leaves the request in `executing` for manual
    reconciliation; it is never automatically replayed because Discord bans
    are external side effects and the last outcome may be ambiguous.
    """
    import discord

    from calypsa.moderation import ModerationError, ModerationService

    async with database.session() as session:
        request = await MassbanApprovalService(session).claim_execution(
            guild_id=guild.id, request_id=request_id, reviewer_id=reviewer.id,
        )
        if request is None:
            return None
        target_ids = list(request.target_user_ids)
        reason = request.reason
        await session.commit()

    results: list[dict[str, object]] = []
    for target_id in target_ids:
        try:
            target = guild.get_member(target_id)
            if target is None:
                target = await guild.fetch_member(target_id)
        except discord.NotFound:
            results.append({"target_id": target_id, "status": "skipped", "message": "Member is no longer in this server."})
            continue
        except Exception:
            results.append({"target_id": target_id, "status": "unknown", "message": "Member lookup failed; inspect before retrying."})
            continue
        try:
            async with database.session() as session:
                case = await ModerationService(session).execute(
                    guild, reviewer, target, "ban", reason,
                )
            results.append({
                "target_id": target_id, "status": "completed",
                "case_number": case.case_number,
            })
        except ModerationError as exc:
            results.append({
                "target_id": target_id, "status": "failed",
                "message": str(exc)[:300],
            })
        except Exception:
            results.append({
                "target_id": target_id, "status": "unknown",
                "message": "Moderation outcome may be ambiguous; inspect Discord and case history.",
            })

    async with database.session() as session:
        service = MassbanApprovalService(session)
        await service.finish_execution(
            guild_id=guild.id, request_id=request_id,
            reviewer_id=reviewer.id, results=results,
        )
        await session.commit()
    return ("completed" if all(item["status"] == "completed" for item in results) else "partial", results)
