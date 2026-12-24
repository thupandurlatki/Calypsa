"""Authenticated dashboard endpoints for backups and scheduled server operations."""
from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel, ConfigDict, StrictBool, StrictStr
from sqlalchemy.exc import SQLAlchemyError

from calypsa.backups import BackupError, BackupService
from calypsa.models import AuditLogEntry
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
