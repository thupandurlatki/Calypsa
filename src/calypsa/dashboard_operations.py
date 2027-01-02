"""Authenticated dashboard endpoints for backups and scheduled server operations."""
from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel, ConfigDict, StrictBool, StrictInt, StrictStr
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from calypsa.backups import BackupError, BackupService
from calypsa.massban_approvals import MassbanApprovalError, MassbanApprovalService
from calypsa.models import (
    AuditLogEntry, MassbanApprovalRequest, ModerationCase, ModerationCaseNote,
)
from calypsa.scheduler import SchedulerError, SchedulerService, parse_schedule_time


DashboardAccess = Callable[
    [Request, int, tuple[str, ...]],
    Awaitable[tuple[Any, int, dict[str, Any], dict[str, bool]]],
]


class _StrictPayload(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class ScheduleMessagePayload(_StrictPayload):
    channel_id: StrictStr
    content: StrictStr
    run_at: StrictStr
    requires_approval: StrictBool = False


class ScheduleReviewPayload(_StrictPayload):
    approve: StrictBool
    note: StrictStr | None = None


class ScheduleRetryPayload(_StrictPayload):
    confirmation: StrictStr
    note: StrictStr = ""


class ScheduleResolvePayload(_StrictPayload):
    action: StrictStr
    confirmation: StrictStr
    note: StrictStr = ""


class BackupRestorePayload(_StrictPayload):
    request_id: StrictStr
    token: StrictStr
    confirmation: StrictStr

class MassbanRequestPayload(_StrictPayload):
    target_user_ids: list[StrictStr]
    reason: StrictStr
    confirmation: StrictStr


class MassbanReviewPayload(_StrictPayload):
    approve: StrictBool
    note: StrictStr = ""

class CaseNotePayload(_StrictPayload):
    note: StrictStr


class DashboardModerationActionPayload(_StrictPayload):
    target_user_id: StrictStr
    action: StrictStr
    reason: StrictStr
    confirmation: StrictStr
    duration_seconds: StrictInt | None = None


class DashboardDiscordRoleCreatePayload(_StrictPayload):
    name: StrictStr
    color_hex: StrictStr | None = None
    confirmation: StrictStr


class DashboardDiscordRoleAssignmentPayload(_StrictPayload):
    target_user_id: StrictStr
    role_id: StrictStr
    action: StrictStr
    reason: StrictStr
    confirmation: StrictStr


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if isinstance(value, datetime) else None


def _serialize_backup(item: Any, valid: bool, verification: str) -> dict[str, object]:
    return {
        "backup_id": str(item.backup_id),
        "schema_version": int(item.schema_version),
        "created_at": _iso(item.created_at),
        "created_by": str(item.created_by),
        "integrity_valid": valid,
        "verification": verification,
    }


def _serialize_job(job: Any) -> dict[str, object]:
    payload = job.payload if isinstance(job.payload, dict) else {}
    content = payload.get("content")
    channel_id = payload.get("channel_id")
    return {
        "id": int(job.id),
        "job_type": str(job.job_type),
        "status": str(job.status),
        "run_at": _iso(job.run_at),
        "created_at": _iso(job.created_at),
        "updated_at": _iso(job.updated_at),
        "created_by": str(job.created_by) if job.created_by is not None else None,
        "reviewed_by": str(job.reviewed_by) if job.reviewed_by is not None else None,
        "review_note": job.review_note,
        "attempts": int(job.attempts),
        "max_attempts": int(job.max_attempts),
        "last_error": job.last_error,
        "channel_id": str(channel_id) if isinstance(channel_id, int) and not isinstance(channel_id, bool) else None,
        "content_preview": content[:160] if isinstance(content, str) else None,
        "delivered_message_id": str(job.delivered_message_id) if job.delivered_message_id is not None else None,
        "delivery_resolution": job.delivery_resolution,
    }


def register_dashboard_operations_routes(app: FastAPI, dashboard_access: DashboardAccess) -> None:
    """Register database-backed dashboard features while reusing the API's session/RBAC boundary."""

    @app.get("/api/v1/guilds/{guild_id}/backups", tags=["dashboard"])
    async def list_guild_backups(guild_id: int, request: Request) -> dict[str, object]:
        db, _actor_id, _guild, permissions = await dashboard_access(request, guild_id, ("backup.manage",))
        if not permissions.get("backup.manage", False):
            raise HTTPException(status_code=403, detail="Missing Calypsa permission: backup.manage.")
        try:
            async with db.session() as session:
                service = BackupService(session)
                rows = await service.list(guild_id, limit=25)
                backups = []
                for item in rows:
                    _, valid, verification = await service.verify(guild_id, item.backup_id)
                    backups.append(_serialize_backup(item, valid, verification))
            return {"backups": backups, "retention_limit": 25}
        except BackupError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        except SQLAlchemyError:
            raise HTTPException(status_code=503, detail="Backup storage is temporarily unavailable.") from None

    @app.post("/api/v1/guilds/{guild_id}/backups", status_code=201, tags=["dashboard"])
    async def create_guild_backup(guild_id: int, request: Request) -> dict[str, object]:
        db, actor_id, _guild, permissions = await dashboard_access(request, guild_id, ("backup.manage",))
        if not permissions.get("backup.manage", False):
            raise HTTPException(status_code=403, detail="Missing Calypsa permission: backup.manage.")
        try:
            async with db.session() as session:
                async with session.begin():
                    item = await BackupService(session).create(guild_id, actor_id)
                    session.add(AuditLogEntry(
                        guild_id=guild_id, event_type="dashboard_backup_created",
                        actor_id=actor_id, details={"backup_id": item.backup_id},
                    ))
                return _serialize_backup(item, True, "Backup created and checksummed.")
        except BackupError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        except SQLAlchemyError:
            raise HTTPException(status_code=503, detail="Backup could not be created.") from None

    @app.post("/api/v1/guilds/{guild_id}/backups/{backup_id}/preview", tags=["dashboard"])
    async def preview_guild_backup(guild_id: int, backup_id: str, request: Request) -> dict[str, object]:
        db, _actor_id, _guild, permissions = await dashboard_access(request, guild_id, ("backup.manage",))
        if not permissions.get("backup.manage", False):
            raise HTTPException(status_code=403, detail="Missing Calypsa permission: backup.manage.")
        try:
            async with db.session() as session:
                item, summary = await BackupService(session).preview(guild_id, backup_id)
            return {
                "backup_id": item.backup_id,
                "created_at": _iso(item.created_at),
                "mode": "additive_only",
                "tables": summary,
                "totals": {
                    key: sum(counts[key] for counts in summary.values())
                    for key in ("would_add", "unchanged", "conflict")
                },
            }
        except BackupError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        except SQLAlchemyError:
            raise HTTPException(status_code=503, detail="Backup preview is temporarily unavailable.") from None

    @app.post("/api/v1/guilds/{guild_id}/backups/{backup_id}/restore-authorization", tags=["dashboard"])
    async def authorize_guild_backup_restore(guild_id: int, backup_id: str, request: Request) -> dict[str, object]:
        db, actor_id, _guild, permissions = await dashboard_access(request, guild_id, ("backup.manage",))
        if not permissions.get("backup.manage", False):
            raise HTTPException(status_code=403, detail="Missing Calypsa permission: backup.manage.")
        try:
            async with db.session() as session:
                item, summary = await BackupService(session).preview(guild_id, backup_id)
                conflicts = sum(counts["conflict"] for counts in summary.values())
                if conflicts:
                    raise HTTPException(status_code=409, detail="Restore is blocked because the preview contains configuration conflicts.")
                service = BackupService(session)
                authorization, token = await service.create_restore_request(guild_id, actor_id, backup_id)
                await session.commit()
            return {
                "request_id": authorization.request_id,
                "token": token,
                "backup_id": item.backup_id,
                "expires_at": _iso(authorization.expires_at),
                "confirmation_phrase": "RESTORE ADDITIVE CONFIGURATION",
            }
        except HTTPException:
            raise
        except BackupError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        except SQLAlchemyError:
            raise HTTPException(status_code=503, detail="Restore authorization could not be created.") from None

    @app.post("/api/v1/guilds/{guild_id}/backups/restore", tags=["dashboard"])
    async def restore_guild_backup(guild_id: int, payload: BackupRestorePayload, request: Request) -> dict[str, object]:
        db, actor_id, _guild, permissions = await dashboard_access(request, guild_id, ("backup.manage",))
        if not permissions.get("backup.manage", False):
            raise HTTPException(status_code=403, detail="Missing Calypsa permission: backup.manage.")
        if payload.confirmation != "RESTORE ADDITIVE CONFIGURATION":
            raise HTTPException(status_code=422, detail="Type RESTORE ADDITIVE CONFIGURATION to confirm this additive restore.")
        try:
            async with db.session() as session:
                async with session.begin():
                    result = await BackupService(session).restore_additive(
                        guild_id, actor_id, payload.request_id, payload.token,
                    )
            return {"restored": True, **result}
        except BackupError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from None
        except SQLAlchemyError:
            raise HTTPException(status_code=503, detail="Backup restore failed; no changes were committed.") from None

    @app.get("/api/v1/guilds/{guild_id}/scheduled-jobs", tags=["dashboard"])
    async def list_guild_scheduled_jobs(guild_id: int, request: Request) -> dict[str, object]:
        permissions_requested = (
            "automation.manage", "automation.schedule", "automation.schedule.request",
            "automation.schedule.approve",
        )
        db, actor_id, _guild, permissions = await dashboard_access(request, guild_id, permissions_requested)
        can_manage = permissions.get("automation.manage", False)
        can_approve = permissions.get("automation.schedule.approve", False)
        if not any(permissions.values()):
            raise HTTPException(status_code=403, detail="Missing Calypsa automation permission.")
        try:
            async with db.session() as session:
                service = SchedulerService(session)
                if can_manage:
                    jobs = await service.list_jobs(guild_id=guild_id, limit=50)
                    health = await service.get_health_summary(guild_id=guild_id)
                else:
                    from sqlalchemy import select
                    from calypsa.models import ScheduledJob
                    jobs = list((await session.scalars(
                        select(ScheduledJob).where(
                            ScheduledJob.guild_id == guild_id,
                            ScheduledJob.created_by == actor_id,
                        ).order_by(ScheduledJob.run_at.asc(), ScheduledJob.id.asc()).limit(50)
                    )).all())
                    health = None
                approvals = await service.list_pending_approvals(guild_id=guild_id, limit=50) if can_approve else []
            by_id = {int(job.id): job for job in jobs}
            by_id.update({int(job.id): job for job in approvals})
            return {
                "jobs": [_serialize_job(job) for job in sorted(by_id.values(), key=lambda item: (item.run_at, item.id))],
                "health": health,
                "can_manage": can_manage,
                "can_approve": can_approve,
                "can_schedule": permissions.get("automation.schedule", False),
                "can_request_schedule": permissions.get("automation.schedule.request", False),
            }
        except SchedulerError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        except SQLAlchemyError:
            raise HTTPException(status_code=503, detail="Scheduled jobs are temporarily unavailable.") from None

    @app.post("/api/v1/guilds/{guild_id}/scheduled-jobs", status_code=201, tags=["dashboard"])
    async def create_guild_scheduled_message(guild_id: int, payload: ScheduleMessagePayload, request: Request) -> dict[str, object]:
        requested = ("automation.schedule", "automation.schedule.request")
        db, actor_id, _guild, permissions = await dashboard_access(request, guild_id, requested)
        direct = permissions.get("automation.schedule", False)
        may_request = permissions.get("automation.schedule.request", False)
        needs_approval = payload.requires_approval or not direct
        if not direct and not may_request:
            raise HTTPException(status_code=403, detail="Missing Calypsa permission: automation.schedule or automation.schedule.request.")
        if needs_approval and not may_request:
            raise HTTPException(status_code=403, detail="Approval-required schedules require automation.schedule.request.")
        raw_channel_id = payload.channel_id
        if (
            not raw_channel_id.isascii() or not raw_channel_id.isdecimal()
            or len(raw_channel_id) > 19 or not 1 <= int(raw_channel_id) <= 9_223_372_036_854_775_807
        ):
            raise HTTPException(status_code=422, detail="Enter a valid Discord channel ID.")
        if not payload.content.strip() or len(payload.content) > 2000:
            raise HTTPException(status_code=422, detail="Scheduled message must contain 1–2,000 characters.")
        try:
            run_at = parse_schedule_time(payload.run_at)
            async with db.session() as session:
                async with session.begin():
                    job = await SchedulerService(session).enqueue(
                        guild_id=guild_id,
                        job_type="send_message",
                        payload={"channel_id": int(raw_channel_id), "content": payload.content},
                        run_at=run_at,
                        created_by=actor_id,
                        requires_approval=needs_approval,
                    )
            return {"job": _serialize_job(job), "requires_approval": needs_approval}
        except SchedulerError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        except SQLAlchemyError:
            raise HTTPException(status_code=503, detail="Scheduled message could not be saved.") from None

    @app.post("/api/v1/guilds/{guild_id}/scheduled-jobs/{job_id}/review", tags=["dashboard"])
    async def review_guild_scheduled_job(guild_id: int, job_id: int, payload: ScheduleReviewPayload, request: Request) -> dict[str, object]:
        db, actor_id, _guild, permissions = await dashboard_access(request, guild_id, ("automation.schedule.approve",))
        if not permissions.get("automation.schedule.approve", False):
            raise HTTPException(status_code=403, detail="Missing Calypsa permission: automation.schedule.approve.")
        try:
            async with db.session() as session:
                async with session.begin():
                    changed = await SchedulerService(session).review_request(
                        guild_id=guild_id, job_id=job_id, actor_id=actor_id,
                        approve=payload.approve, note=payload.note,
                    )
            if not changed:
                raise HTTPException(status_code=409, detail="This request is no longer reviewable, or you created it yourself.")
            return {"job_id": job_id, "status": "approved" if payload.approve else "rejected"}
        except HTTPException:
            raise
        except SchedulerError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        except SQLAlchemyError:
            raise HTTPException(status_code=503, detail="Schedule review could not be recorded.") from None

    @app.delete("/api/v1/guilds/{guild_id}/scheduled-jobs/{job_id}", tags=["dashboard"])
    async def cancel_guild_scheduled_job(guild_id: int, job_id: int, request: Request) -> dict[str, object]:
        requested = ("automation.manage", "automation.schedule", "automation.schedule.request")
        db, actor_id, _guild, permissions = await dashboard_access(request, guild_id, requested)
        if not any(permissions.values()):
            raise HTTPException(status_code=403, detail="Missing Calypsa automation permission.")
        try:
            async with db.session() as session:
                async with session.begin():
                    changed = await SchedulerService(session).cancel(
                        guild_id=guild_id, job_id=job_id, actor_id=actor_id,
                        allow_manage=permissions.get("automation.manage", False),
                    )
            if not changed:
                raise HTTPException(status_code=404, detail="Scheduled job not found or cannot be cancelled.")
            return {"job_id": job_id, "status": "cancelled"}
        except HTTPException:
            raise
        except SchedulerError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        except SQLAlchemyError:
            raise HTTPException(status_code=503, detail="Scheduled job could not be cancelled.") from None

    @app.post("/api/v1/guilds/{guild_id}/scheduled-jobs/{job_id}/retry", tags=["dashboard"])
    async def retry_guild_scheduled_job(guild_id: int, job_id: int, payload: ScheduleRetryPayload, request: Request) -> dict[str, object]:
        db, actor_id, _guild, permissions = await dashboard_access(request, guild_id, ("automation.manage",))
        if not permissions.get("automation.manage", False):
            raise HTTPException(status_code=403, detail="Missing Calypsa permission: automation.manage.")
        try:
            async with db.session() as session:
                async with session.begin():
                    changed = await SchedulerService(session).retry_failed(
                        guild_id=guild_id, job_id=job_id, actor_id=actor_id,
                        confirmation=payload.confirmation, note=payload.note,
                    )
            if not changed:
                raise HTTPException(status_code=409, detail="This job is not eligible for a safe retry.")
            return {"job_id": job_id, "status": "queued"}
        except HTTPException:
            raise
        except SchedulerError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        except SQLAlchemyError:
            raise HTTPException(status_code=503, detail="Scheduled job could not be retried.") from None

    @app.post("/api/v1/guilds/{guild_id}/scheduled-jobs/{job_id}/resolve", tags=["dashboard"])
    async def resolve_guild_scheduled_job(guild_id: int, job_id: int, payload: ScheduleResolvePayload, request: Request) -> dict[str, object]:
        db, actor_id, _guild, permissions = await dashboard_access(request, guild_id, ("automation.manage",))
        if not permissions.get("automation.manage", False):
            raise HTTPException(status_code=403, detail="Missing Calypsa permission: automation.manage.")
        try:
            async with db.session() as session:
                async with session.begin():
                    changed = await SchedulerService(session).resolve_delivery_unknown(
                        guild_id=guild_id, job_id=job_id, actor_id=actor_id,
                        action=payload.action, confirmation=payload.confirmation, note=payload.note,
                    )
            if not changed:
                raise HTTPException(status_code=409, detail="This job is not awaiting delivery resolution.")
            return {"job_id": job_id, "status": "resolved", "resolution": payload.action}
        except HTTPException:
            raise
        except SchedulerError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        except SQLAlchemyError:
            raise HTTPException(status_code=503, detail="Delivery outcome could not be resolved.") from None


    @app.get("/api/v1/guilds/{guild_id}/massban-requests", tags=["dashboard"])
    async def list_dashboard_massban_requests(guild_id: int, request: Request) -> dict[str, object]:
        requested = ("moderation.massban", "moderation.massban.approve", "moderation.ban")
        db, actor_id, _guild, permissions = await dashboard_access(request, guild_id, requested)
        can_request = permissions.get("moderation.massban", False)
        can_review = permissions.get("moderation.massban.approve", False)
        if not can_request and not can_review:
            raise HTTPException(status_code=403, detail="Missing Calypsa massban permission.")
        try:
            async with db.session() as session:
                statement = select(MassbanApprovalRequest).where(
                    MassbanApprovalRequest.guild_id == guild_id,
                )
                if not can_review:
                    statement = statement.where(MassbanApprovalRequest.requester_id == actor_id)
                rows = list((await session.scalars(
                    statement.order_by(
                        MassbanApprovalRequest.created_at.desc(),
                        MassbanApprovalRequest.id.desc(),
                    ).limit(50)
                )).all())
            return {
                "requests": [{
                    "id": int(item.id),
                    "requester_id": str(item.requester_id),
                    "target_user_ids": [
                        str(value) for value in item.target_user_ids
                        if type(value) is int and value > 0
                    ] if isinstance(item.target_user_ids, list) else [],
                    "target_count": len(item.target_user_ids) if isinstance(item.target_user_ids, list) else 0,
                    "reason": str(item.reason)[:1000],
                    "status": str(item.status),
                    "created_at": _iso(item.created_at),
                    "expires_at": _iso(item.expires_at),
                    "reviewer_id": str(item.reviewer_id) if item.reviewer_id is not None else None,
                    "reviewed_at": _iso(item.reviewed_at),
                    "review_note": item.review_note,
                    "results": [
                        {
                            "target_id": str(result.get("target_id")),
                            "status": str(result.get("status", "unknown"))[:30],
                            "case_number": result.get("case_number") if type(result.get("case_number")) is int else None,
                            "message": str(result.get("message", ""))[:300],
                        }
                        for result in (item.results or [])
                        if isinstance(result, dict)
                    ] if isinstance(item.results, list) else [],
                    "can_review": can_review and item.requester_id != actor_id,
                } for item in rows],
                "can_request": can_request,
                "can_review": can_review,
                "can_execute": can_review and permissions.get("moderation.ban", False),
            }
        except SQLAlchemyError:
            raise HTTPException(status_code=503, detail="Massban requests are temporarily unavailable.") from None

    @app.post("/api/v1/guilds/{guild_id}/massban-requests", status_code=201, tags=["dashboard"])
    async def create_dashboard_massban_request(
        guild_id: int, payload: MassbanRequestPayload, request: Request,
    ) -> dict[str, object]:
        requested = (
            "moderation.massban", "moderation.massban.bypass_approval", "moderation.ban",
        )
        db, actor_id, _guild, permissions = await dashboard_access(
            request, guild_id, requested,
        )
        if not permissions.get("moderation.massban", False):
            raise HTTPException(status_code=403, detail="Missing Calypsa permission: moderation.massban.")
        bypass_requested = payload.confirmation == "EXECUTE MASSBAN"
        if bypass_requested:
            missing = [
                permission for permission in (
                    "moderation.massban.bypass_approval", "moderation.ban",
                ) if not permissions.get(permission, False)
            ]
            if missing:
                raise HTTPException(
                    status_code=403,
                    detail="Missing Calypsa permission: " + ", ".join(missing) + ".",
                )
        elif payload.confirmation != "REQUEST MASSBAN":
            raise HTTPException(
                status_code=422,
                detail="Type REQUEST MASSBAN to request independent review, or EXECUTE MASSBAN to use the authorized bypass.",
            )
        raw_ids = payload.target_user_ids
        if (
            not isinstance(raw_ids, list) or not 1 <= len(raw_ids) <= 5
            or any(
                not isinstance(value, str)
                or not value.isascii()
                or not value.isdecimal()
                or len(value) > 19
                or (len(value) > 1 and value.startswith("0"))
                or not 1 <= int(value) <= 9_223_372_036_854_775_807
                for value in raw_ids
            )
            or len(set(raw_ids)) != len(raw_ids)
        ):
            raise HTTPException(status_code=422, detail="Provide 1–5 unique positive decimal Discord member IDs.")
        clean_reason = payload.reason.strip()
        if not clean_reason or len(clean_reason) > 1000:
            raise HTTPException(status_code=422, detail="Reason must contain 1–1,000 characters.")
        try:
            async with db.session() as session:
                async with session.begin():
                    item = await MassbanApprovalService(session)._create_request_unchecked(
                        guild_id=guild_id,
                        requester_id=actor_id,
                        target_user_ids=[int(value) for value in raw_ids],
                        reason=clean_reason,
                        bypass_approval_by=actor_id if bypass_requested else None,
                    )
                    execution_job = None
                    if bypass_requested:
                        execution_job = await SchedulerService(session).enqueue(
                            guild_id=guild_id,
                            job_type="massban_execute",
                            payload={"request_id": int(item.id), "reviewer_id": actor_id},
                            run_at=datetime.now(UTC),
                            created_by=actor_id,
                            idempotency_key=f"dashboard-massban-{item.id}",
                        )
            return {
                "request_id": int(item.id),
                "status": str(item.status),
                "target_count": len(raw_ids),
                "expires_at": _iso(item.expires_at),
                "execution_job_id": int(execution_job.id) if execution_job is not None else None,
                "message": (
                    "Approval bypass authorized; execution was queued for the Calypsa bot."
                    if bypass_requested else
                    "Request submitted. No bans have been executed; an independent reviewer is required."
                ),
            }
        except MassbanApprovalError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        except SQLAlchemyError:
            raise HTTPException(status_code=503, detail="Massban request could not be saved.") from None

    @app.post("/api/v1/guilds/{guild_id}/massban-requests/{request_id}/review", tags=["dashboard"])
    async def review_dashboard_massban_request(
        guild_id: int, request_id: int, payload: MassbanReviewPayload, request: Request,
    ) -> dict[str, object]:
        requested = (
            ("moderation.massban.approve", "moderation.ban")
            if payload.approve else ("moderation.massban.approve",)
        )
        db, actor_id, _guild, permissions = await dashboard_access(request, guild_id, requested)
        missing = [permission for permission in requested if not permissions.get(permission, False)]
        if missing:
            raise HTTPException(status_code=403, detail="Missing Calypsa permission: " + ", ".join(missing) + ".")
        if request_id <= 0:
            raise HTTPException(status_code=404, detail="Massban request not found in this server.")
        if len(payload.note) > 500:
            raise HTTPException(status_code=422, detail="Review notes must be 500 characters or fewer.")
        try:
            async with db.session() as session:
                async with session.begin():
                    reviewed = await MassbanApprovalService(session)._review_request_unchecked(
                        guild_id=guild_id,
                        request_id=request_id,
                        reviewer_id=actor_id,
                        approve=payload.approve,
                        note=payload.note,
                    )
                    if not reviewed:
                        raise HTTPException(
                            status_code=409,
                            detail="Request is missing, expired, already reviewed, or you are its requester.",
                        )
                    execution_job = None
                    if payload.approve:
                        execution_job = await SchedulerService(session).enqueue(
                            guild_id=guild_id,
                            job_type="massban_execute",
                            payload={"request_id": request_id, "reviewer_id": actor_id},
                            run_at=datetime.now(UTC),
                            created_by=actor_id,
                            idempotency_key=f"dashboard-massban-{request_id}",
                        )
            return {
                "request_id": request_id,
                "status": "approved" if payload.approve else "rejected",
                "execution_job_id": int(execution_job.id) if execution_job is not None else None,
                "message": (
                    "Request approved and securely handed to the Calypsa bot for execution."
                    if payload.approve else "Massban request rejected."
                ),
            }
        except HTTPException:
            raise
        except MassbanApprovalError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        except SchedulerError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        except SQLAlchemyError:
            raise HTTPException(status_code=503, detail="Massban review could not be recorded.") from None


    @app.post(
        "/api/v1/guilds/{guild_id}/discord-roles/assignments",
        status_code=202,
        tags=["dashboard"],
    )
    async def queue_dashboard_discord_role_assignment(
        guild_id: int, payload: DashboardDiscordRoleAssignmentPayload, request: Request,
    ) -> dict[str, object]:
        db, actor_id, _guild, permissions = await dashboard_access(
            request, guild_id, ("roles.manage",),
        )
        if not permissions.get("roles.manage", False):
            raise HTTPException(status_code=403, detail="Missing Calypsa permission: roles.manage.")
        if payload.action not in {"assign", "revoke"}:
            raise HTTPException(status_code=422, detail="Action must be assign or revoke.")
        def parse_snowflake(value: str, label: str) -> int:
            if (
                not value.isascii() or not value.isdecimal() or len(value) > 19
                or not 1 <= int(value) <= 9_223_372_036_854_775_807
                or value != str(int(value))
            ):
                raise HTTPException(status_code=422, detail=f"Enter a valid Discord {label} ID.")
            return int(value)
        target_user_id = parse_snowflake(payload.target_user_id, "member")
        role_id = parse_snowflake(payload.role_id, "role")
        if target_user_id == actor_id:
            raise HTTPException(status_code=422, detail="You cannot change your own Discord roles from this form.")
        reason = payload.reason.strip()
        if not reason or len(reason) > 1000 or any(
            ord(character) < 32 or ord(character) == 127 for character in reason
        ):
            raise HTTPException(
                status_code=422,
                detail="Reason must contain 1–1,000 printable characters.",
            )
        expected_confirmation = "ASSIGN DISCORD ROLE" if payload.action == "assign" else "REVOKE DISCORD ROLE"
        if payload.confirmation != expected_confirmation:
            raise HTTPException(status_code=422, detail=f"Type {expected_confirmation} to confirm this action.")
        try:
            async with db.session() as session:
                async with session.begin():
                    job = await SchedulerService(session).enqueue(
                        guild_id=guild_id,
                        job_type="role_action",
                        payload={
                            "action": f"{payload.action}_member",
                            "actor_id": actor_id,
                            "target_user_id": target_user_id,
                            "role_id": role_id,
                            "reason": reason,
                        },
                        run_at=datetime.now(UTC),
                        created_by=actor_id,
                        max_attempts=1,
                    )
            return {
                "job_id": int(job.id),
                "status": str(job.status),
                "action": payload.action,
                "target_user_id": str(target_user_id),
                "role_id": str(role_id),
                "queued": True,
            }
        except SchedulerError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        except SQLAlchemyError:
            raise HTTPException(status_code=503, detail="Discord role assignment could not be queued.") from None

    @app.post(
        "/api/v1/guilds/{guild_id}/discord-roles",
        status_code=202,
        tags=["dashboard"],
    )
    async def queue_dashboard_discord_role_create(
        guild_id: int, payload: DashboardDiscordRoleCreatePayload, request: Request,
    ) -> dict[str, object]:
        db, actor_id, _guild, permissions = await dashboard_access(
            request, guild_id, ("roles.manage",),
        )
        if not permissions.get("roles.manage", False):
            raise HTTPException(status_code=403, detail="Missing Calypsa permission: roles.manage.")
        name = payload.name.strip()
        if (
            not name or len(name) > 100
            or name.casefold() in {"@everyone", "@here"}
            or any(ord(character) < 32 or ord(character) == 127 for character in name)
        ):
            raise HTTPException(status_code=422, detail="Role name must contain 1–100 printable characters.")
        color_hex = payload.color_hex.strip() if payload.color_hex is not None else None
        if color_hex and (
            len(color_hex) != 7 or color_hex[0] != "#"
            or any(character not in "0123456789abcdefABCDEF" for character in color_hex[1:])
        ):
            raise HTTPException(status_code=422, detail="Color must be a six-digit hex value such as #5865F2.")
        if payload.confirmation != "CREATE DISCORD ROLE":
            raise HTTPException(status_code=422, detail="Type CREATE DISCORD ROLE to confirm this action.")
        color_value = int(color_hex[1:], 16) if color_hex else 0
        try:
            async with db.session() as session:
                async with session.begin():
                    job = await SchedulerService(session).enqueue(
                        guild_id=guild_id,
                        job_type="role_action",
                        payload={
                            "action": "create",
                            "actor_id": actor_id,
                            "name": name,
                            "color": color_value,
                        },
                        run_at=datetime.now(UTC),
                        created_by=actor_id,
                        max_attempts=1,
                    )
            return {
                "job_id": int(job.id),
                "status": str(job.status),
                "name": name,
                "queued": True,
            }
        except SchedulerError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        except SQLAlchemyError:
            raise HTTPException(status_code=503, detail="Discord role creation could not be queued.") from None

    @app.post(
        "/api/v1/guilds/{guild_id}/moderation/actions",
        status_code=202,
        tags=["dashboard"],
    )
    async def queue_dashboard_moderation_action(
        guild_id: int, payload: DashboardModerationActionPayload, request: Request,
    ) -> dict[str, object]:
        action_permissions = {
            "warn": "moderation.warn",
            "timeout": "moderation.timeout",
            "kick": "moderation.kick",
            "ban": "moderation.ban",
            "softban": "moderation.softban",
        }
        permission = action_permissions.get(payload.action)
        if permission is None:
            raise HTTPException(status_code=422, detail="Unsupported moderation action.")
        db, actor_id, _guild, permissions = await dashboard_access(
            request, guild_id, (permission,),
        )
        if not permissions.get(permission, False):
            raise HTTPException(status_code=403, detail=f"Missing Calypsa permission: {permission}.")
        raw_target_id = payload.target_user_id
        if (
            not raw_target_id.isascii() or not raw_target_id.isdecimal()
            or len(raw_target_id) > 19
            or not 1 <= int(raw_target_id) <= 9_223_372_036_854_775_807
        ):
            raise HTTPException(status_code=422, detail="Enter a valid Discord member ID.")
        target_user_id = int(raw_target_id)
        if target_user_id == actor_id:
            raise HTTPException(status_code=422, detail="You cannot moderate yourself.")
        reason = payload.reason.strip()
        if not reason or len(reason) > 1000 or any(
            ord(character) < 32 or ord(character) == 127 for character in reason
        ):
            raise HTTPException(
                status_code=422,
                detail="Reason must contain 1–1,000 printable characters.",
            )
        if payload.confirmation != "EXECUTE MODERATION":
            raise HTTPException(status_code=422, detail="Type EXECUTE MODERATION to confirm this action.")
        duration_seconds = payload.duration_seconds
        if payload.action == "timeout":
            if duration_seconds is None or not 1 <= duration_seconds <= 2_419_200:
                raise HTTPException(status_code=422, detail="Timeout duration must be between 1 second and 28 days.")
        elif duration_seconds is not None:
            raise HTTPException(status_code=422, detail="Duration is supported only for timeout actions.")
        try:
            async with db.session() as session:
                async with session.begin():
                    job = await SchedulerService(session).enqueue(
                        guild_id=guild_id,
                        job_type="moderation_action",
                        payload={
                            "actor_id": actor_id,
                            "target_user_id": target_user_id,
                            "action": payload.action,
                            "reason": reason,
                            "duration_seconds": duration_seconds,
                        },
                        run_at=datetime.now(UTC),
                        created_by=actor_id,
                        max_attempts=1,
                    )
            return {
                "job_id": int(job.id),
                "status": str(job.status),
                "action": payload.action,
                "target_user_id": str(target_user_id),
                "queued": True,
            }
        except SchedulerError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        except SQLAlchemyError:
            raise HTTPException(status_code=503, detail="Moderation action could not be queued.") from None

    @app.get(
        "/api/v1/guilds/{guild_id}/moderation/cases/{case_number}/notes",
        tags=["dashboard"],
    )
    async def list_dashboard_case_notes(
        guild_id: int, case_number: int, request: Request,
    ) -> dict[str, object]:
        db, _actor_id, _guild, permissions = await dashboard_access(
            request, guild_id, ("moderation.case.view",),
        )
        if not permissions.get("moderation.case.view", False):
            raise HTTPException(status_code=403, detail="Missing Calypsa permission: moderation.case.view.")
        if not 1 <= case_number <= 2_147_483_647:
            raise HTTPException(status_code=404, detail="Moderation case not found.")
        try:
            async with db.session() as session:
                case = await session.scalar(select(ModerationCase).where(
                    ModerationCase.guild_id == guild_id,
                    ModerationCase.case_number == case_number,
                ))
                if case is None:
                    raise HTTPException(status_code=404, detail="Moderation case not found.")
                rows = list((await session.scalars(
                    select(ModerationCaseNote).where(
                        ModerationCaseNote.guild_id == guild_id,
                        ModerationCaseNote.case_number == case_number,
                    ).order_by(
                        ModerationCaseNote.created_at.asc(),
                        ModerationCaseNote.id.asc(),
                    ).limit(100)
                )).all())
            return {
                "case_number": case_number,
                "notes": [{
                    "id": int(item.id),
                    "author_user_id": str(item.author_user_id),
                    "note": str(item.note)[:1000],
                    "created_at": _iso(item.created_at),
                } for item in rows],
            }
        except HTTPException:
            raise
        except SQLAlchemyError:
            raise HTTPException(status_code=503, detail="Case notes are temporarily unavailable.") from None

    @app.post(
        "/api/v1/guilds/{guild_id}/moderation/cases/{case_number}/notes",
        status_code=201,
        tags=["dashboard"],
    )
    async def add_dashboard_case_note(
        guild_id: int, case_number: int, payload: CaseNotePayload, request: Request,
    ) -> dict[str, object]:
        db, actor_id, _guild, permissions = await dashboard_access(
            request, guild_id, ("moderation.case.note",),
        )
        if not permissions.get("moderation.case.note", False):
            raise HTTPException(status_code=403, detail="Missing Calypsa permission: moderation.case.note.")
        if not 1 <= case_number <= 2_147_483_647:
            raise HTTPException(status_code=404, detail="Moderation case not found.")
        clean_note = payload.note.strip()
        if not clean_note or len(clean_note) > 1000:
            raise HTTPException(status_code=422, detail="Case notes must contain 1–1,000 characters.")
        try:
            async with db.session() as session:
                async with session.begin():
                    case = await session.scalar(select(ModerationCase).where(
                        ModerationCase.guild_id == guild_id,
                        ModerationCase.case_number == case_number,
                    ).with_for_update())
                    if case is None:
                        raise HTTPException(status_code=404, detail="Moderation case not found.")
                    item = ModerationCaseNote(
                        guild_id=guild_id,
                        case_number=case_number,
                        author_user_id=actor_id,
                        note=clean_note,
                    )
                    session.add(item)
                    await session.flush()
                    session.add(AuditLogEntry(
                        guild_id=guild_id,
                        event_type="moderation_case_note_added",
                        actor_id=actor_id,
                        target_id=case.target_user_id,
                        moderation_case_id=case.id,
                        details={"case_number": case_number, "note_id": item.id},
                    ))
                return {
                    "id": int(item.id),
                    "case_number": case_number,
                    "author_user_id": str(actor_id),
                    "note": clean_note,
                    "created_at": _iso(item.created_at),
                }
        except HTTPException:
            raise
        except SQLAlchemyError:
            raise HTTPException(status_code=503, detail="Case note could not be saved.") from None
