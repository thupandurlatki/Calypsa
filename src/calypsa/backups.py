"""Guild-scoped configuration backup creation and integrity verification."""
from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from calypsa.models import (
    AutoModActionPolicy, AutoModRule, GuildAuditSettings, GuildAutoModSettings,
    GuildAutoRole, GuildBackup, GuildCommunitySettings, GuildQuarantineSettings,
    GuildRole, GuildSecuritySettings, GuildSettings, GuildTicketSettings,
    GuildWarningPolicy, PermissionExemption, PermissionOverride, ReactionRole,
    RolePermission, SecurityAllowlist,
)

BACKUP_SCHEMA_VERSION = 1
# Explicit allowlist: configuration only. Never include messages, transcripts,
# moderation history, reports, tickets, user content, credentials, or secrets.
CONFIG_MODELS = (
    GuildSettings, GuildRole, RolePermission, PermissionOverride,
    PermissionExemption, GuildAuditSettings, GuildAutoModSettings, AutoModRule,
    GuildQuarantineSettings, GuildSecuritySettings, SecurityAllowlist,
    GuildAutoRole, ReactionRole, GuildCommunitySettings, GuildTicketSettings,
    GuildWarningPolicy, AutoModActionPolicy,
)

def _json_value(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc).isoformat()
    if isinstance(value, dict):
        return {str(k): _json_value(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_value(v) for v in value]
    return value

def canonical_json(payload: dict[str, Any]) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)

def payload_checksum(payload: dict[str, Any]) -> str:
    return hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()

class BackupError(ValueError):
    """Raised when a backup cannot be created or validated."""

class BackupService:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def create(self, guild_id: int, actor_id: int) -> GuildBackup:
        payload: dict[str, Any] = {"schema_version": BACKUP_SCHEMA_VERSION, "guild_id": str(guild_id), "tables": {}}
        for model in CONFIG_MODELS:
            if model is RolePermission:
                result = await self.session.execute(
                    select(RolePermission).join(GuildRole, RolePermission.role_id == GuildRole.id)
                    .where(GuildRole.guild_id == guild_id)
                )
            else:
                result = await self.session.execute(select(model).where(model.guild_id == guild_id))
            rows = []
            for row in result.scalars():
                values = {}
                for column in model.__table__.columns:
                    value = getattr(row, column.name)
                    values[column.name] = _json_value(value)
                rows.append(values)
            payload["tables"][model.__tablename__] = rows
        checksum = payload_checksum(payload)
        item = GuildBackup(
            guild_id=guild_id, backup_id=str(uuid.uuid4()),
            schema_version=BACKUP_SCHEMA_VERSION, payload=payload,
            checksum=checksum, created_by=actor_id,
        )
        self.session.add(item)
        await self.session.flush()
        return item

    async def list(self, guild_id: int, limit: int = 10) -> list[GuildBackup]:
        if not 1 <= limit <= 25:
            raise BackupError("Backup list limit must be between 1 and 25.")
        result = await self.session.scalars(
            select(GuildBackup).where(GuildBackup.guild_id == guild_id)
            .order_by(GuildBackup.created_at.desc(), GuildBackup.id.desc()).limit(limit)
        )
        return list(result.all())

    async def get(self, guild_id: int, backup_id: str) -> GuildBackup | None:
        return await self.session.scalar(select(GuildBackup).where(
            GuildBackup.guild_id == guild_id, GuildBackup.backup_id == backup_id,
        ))

    async def verify(self, guild_id: int, backup_id: str) -> tuple[GuildBackup, bool, str]:
        item = await self.get(guild_id, backup_id)
        if item is None:
            raise BackupError("Backup not found in this server.")
        if item.schema_version != BACKUP_SCHEMA_VERSION:
            return item, False, "Unsupported backup schema version."
        if item.payload.get("guild_id") != str(guild_id):
            return item, False, "Guild identifier mismatch."
        if item.payload.get("schema_version") != item.schema_version:
            return item, False, "Payload schema version mismatch."
        if payload_checksum(item.payload) != item.checksum:
            return item, False, "Checksum mismatch; backup may be corrupted."
        tables = item.payload.get("tables")
        if not isinstance(tables, dict) or set(tables) != {model.__tablename__ for model in CONFIG_MODELS}:
            return item, False, "Backup table manifest is invalid."
        for table, rows in tables.items():
            if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
                return item, False, f"Invalid row data in {table}."
        return item, True, "Backup integrity verified."

    async def preview(self, guild_id: int, backup_id: str) -> tuple[GuildBackup, dict[str, dict[str, int]]]:
        """Compare a verified snapshot with current config without changing data."""
        item, valid, message = await self.verify(guild_id, backup_id)
        if not valid:
            raise BackupError(message)
        summary: dict[str, dict[str, int]] = {}
        for model in CONFIG_MODELS:
            if model is RolePermission:
                result = await self.session.execute(
                    select(RolePermission).join(GuildRole, RolePermission.role_id == GuildRole.id)
                    .where(GuildRole.guild_id == guild_id)
                )
            else:
                result = await self.session.execute(select(model).where(model.guild_id == guild_id))
            current_rows = list(result.scalars())
            primary_keys = [column.name for column in model.__table__.primary_key.columns]
            if not primary_keys:
                raise BackupError(f"Cannot safely preview {model.__tablename__}: no primary key.")
            current_by_key = {
                tuple(getattr(row, key) for key in primary_keys): {
                    column.name: _json_value(getattr(row, column.name))
                    for column in model.__table__.columns
                }
                for row in current_rows
            }
            counts = {"would_add": 0, "unchanged": 0, "conflict": 0}
            for saved in item.payload["tables"][model.__tablename__]:
                if any(key not in saved for key in primary_keys):
                    raise BackupError(f"Backup row in {model.__tablename__} is missing a primary key.")
                key = tuple(saved[name] for name in primary_keys)
                existing = current_by_key.get(key)
                if existing is None:
                    counts["would_add"] += 1
                elif existing == saved:
                    counts["unchanged"] += 1
                else:
                    # Existing records are never overwritten by the safe restore policy.
                    counts["conflict"] += 1
            summary[model.__tablename__] = counts
        return item, summary
