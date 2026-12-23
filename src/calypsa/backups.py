"""Guild-scoped configuration backup creation and integrity verification."""
from __future__ import annotations

import hashlib
import json
import math
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import DateTime, delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from calypsa.models import (
    AuditLogEntry, GuildBackupRestoreRequest, AutoModActionPolicy, AutoModRule, GuildAuditSettings, GuildAutoModSettings,
    GuildAutoRole, GuildBackup, GuildCommunitySettings, GuildQuarantineSettings,
    GuildRole, GuildSecuritySettings, GuildSettings, GuildTicketSettings,
    GuildWarningPolicy, PermissionExemption, PermissionOverride, ReactionRole,
    RolePermission, SecurityAllowlist,
)

BACKUP_SCHEMA_VERSION = 1
MAX_BACKUP_PAYLOAD_BYTES = 1_000_000
MAX_BACKUPS_PER_GUILD = 25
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
        normalized = value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)
        return normalized.astimezone(timezone.utc).isoformat()

    if isinstance(value, dict):
        return {str(k): _json_value(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_value(v) for v in value]
    return value

def canonical_json(payload: dict[str, Any]) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)

def payload_checksum(payload: dict[str, Any]) -> str:
    return hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()


def preview_state_fingerprint(
    backup_id: str, backup_checksum: str, guild_id: int,
    current_state: dict[str, list[dict[str, Any]]],
) -> str:
    """Bind authorization to every compared config value, not only preview counts."""
    normalized = {
        table: sorted(rows, key=canonical_json)
        for table, rows in sorted(current_state.items())
    }
    return payload_checksum({
        "backup_id": backup_id,
        "backup_checksum": backup_checksum,
        "guild_id": str(guild_id),
        "current_state": normalized,
    })

def classify_backup_row(
    saved: dict[str, Any],
    current_records: list[dict[str, Any]],
    unique_keys: tuple[tuple[str, ...], ...],
    ignored_columns: frozenset[str] = frozenset(),
) -> str:
    """Classify by natural identity while ignoring regenerated surrogate identifiers."""
    matches = [
        current for current in current_records
        if any(all(current.get(name) == saved.get(name) for name in key) for key in unique_keys)
    ]
    if not matches:
        return "would_add"
    comparable_saved = {key: value for key, value in saved.items() if key not in ignored_columns}
    if len(matches) == 1 and {
        key: value for key, value in matches[0].items() if key not in ignored_columns
    } == comparable_saved:
        return "unchanged"
    return "conflict"


def _generated_primary_key_columns(model: Any) -> frozenset[str]:
    return frozenset(
        column.name for column in model.__table__.primary_key.columns
        if column.autoincrement is True or column.autoincrement == "auto"
    )


def _unique_key_sets(model: Any) -> tuple[tuple[str, ...], ...]:
    keys: list[tuple[str, ...]] = [tuple(column.name for column in model.__table__.primary_key.columns)]
    for constraint in model.__table__.constraints:
        if getattr(constraint, "unique", False):
            names = tuple(column.name for column in constraint.columns)
            if names and names not in keys:
                keys.append(names)
    for index in model.__table__.indexes:
        if getattr(index, "unique", False):
            names = tuple(column.name for column in index.columns)
            if names and names not in keys:
                keys.append(names)
    return tuple(keys)

class BackupError(ValueError):
    """Raised when a backup cannot be created or validated."""

class BackupService:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def create(self, guild_id: int, actor_id: int) -> GuildBackup:
        # Backup retention is a guild-wide invariant. Serialize PostgreSQL
        # creators before reading configuration or pruning so concurrent
        # transactions cannot each retain an over-limit snapshot set.
        bind = self.session.get_bind()
        if bind.dialect.name == "postgresql":
            await self.session.execute(
                select(func.pg_advisory_xact_lock(
                    func.hashtextextended(f"calypsa:guild-backup:{guild_id}", 0)
                ))
            )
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
        payload_size = len(canonical_json(payload).encode("utf-8"))
        if payload_size > MAX_BACKUP_PAYLOAD_BYTES:
            raise BackupError(
                f"Backup payload is too large ({payload_size} bytes; "
                f"maximum is {MAX_BACKUP_PAYLOAD_BYTES} bytes)."
            )
        checksum = payload_checksum(payload)
        item = GuildBackup(
            guild_id=guild_id, backup_id=str(uuid.uuid4()),
            schema_version=BACKUP_SCHEMA_VERSION, payload=payload,
            checksum=checksum, created_by=actor_id,
        )
        self.session.add(item)
        await self.session.flush()

        # Keep the newest N backups for this guild. Deletion is scoped to this
        # guild and occurs in the same transaction as the new backup insert.
        stale_ids = await self.session.scalars(
            select(GuildBackup.id)
            .where(GuildBackup.guild_id == guild_id)
            .order_by(GuildBackup.created_at.desc(), GuildBackup.id.desc())
            .offset(MAX_BACKUPS_PER_GUILD)
        )
        ids_to_prune = list(stale_ids.all())
        if ids_to_prune:
            await self.session.execute(
                delete(GuildBackup).where(
                    GuildBackup.guild_id == guild_id,
                    GuildBackup.id.in_(ids_to_prune),
                )
            )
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
        model_by_table = {model.__tablename__: model for model in CONFIG_MODELS}
        for table, rows in tables.items():
            if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
                return item, False, f"Invalid row data in {table}."
            model = model_by_table[table]
            columns = {column.name for column in model.__table__.columns}
            if any(set(row) != columns for row in rows):
                return item, False, f"Invalid column manifest in {table}."
            unique_keys = _unique_key_sets(model)
            seen_by_key: dict[tuple[str, ...], set[tuple[Any, ...]]] = {key: set() for key in unique_keys}
            for row in rows:
                for key in unique_keys:
                    values = tuple(row[name] for name in key)
                    if any(value is None for value in values):
                        continue
                    if any(
                        not isinstance(value, (str, int, float, bool))
                        or (isinstance(value, float) and not math.isfinite(value))
                        for value in values
                    ):
                        return item, False, f"Invalid unique-key value in {table}."
                    if values in seen_by_key[key]:
                        return item, False, f"Duplicate unique-key values in {table}."
                    seen_by_key[key].add(values)
        return item, True, "Backup integrity verified."

    async def _preview_state(
        self, guild_id: int, backup_id: str,
    ) -> tuple[GuildBackup, dict[str, dict[str, int]], str]:
        """Return a read-only preview and a digest of the exact compared state."""
        item, valid, message = await self.verify(guild_id, backup_id)
        if not valid:
            raise BackupError(message)
        summary: dict[str, dict[str, int]] = {}
        current_state: dict[str, list[dict[str, Any]]] = {}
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
            columns = {column.name for column in model.__table__.columns}
            unique_keys = _unique_key_sets(model)
            current_records = [
                {column.name: _json_value(getattr(row, column.name)) for column in model.__table__.columns}
                for row in current_rows
            ]
            # Sort complete rows, not just aggregate counts. Any value change,
            # insertion, or deletion now invalidates a pending authorization.
            current_records.sort(key=canonical_json)
            current_state[model.__tablename__] = current_records
            counts = {"would_add": 0, "unchanged": 0, "conflict": 0}
            for saved in item.payload["tables"][model.__tablename__]:
                if set(saved) != columns:
                    raise BackupError(f"Backup row in {model.__tablename__} has an invalid column manifest.")
                counts[classify_backup_row(saved, current_records, unique_keys, _generated_primary_key_columns(model))] += 1
            summary[model.__tablename__] = counts
        fingerprint = preview_state_fingerprint(item.backup_id, item.checksum, guild_id, current_state)
        return item, summary, fingerprint

    async def preview(self, guild_id: int, backup_id: str) -> tuple[GuildBackup, dict[str, dict[str, int]]]:
        """Compare a verified snapshot with current config without changing data."""
        item, summary, _ = await self._preview_state(guild_id, backup_id)
        return item, summary

    async def restore_additive(
        self, guild_id: int, actor_id: int, request_id: str, token: str,
    ) -> dict[str, int]:
        """Apply a pre-authorized additive restore inside the caller's transaction.

        The caller MUST wrap this method in one database transaction and commit only
        after it returns. Any exception must roll back the transaction, including
        the one-time authorization consumption and audit records.
        """
        request = await self.consume_restore_request(guild_id, actor_id, request_id, token)
        item, valid, message = await self.verify(guild_id, request.backup_id)
        if not valid or item.checksum != request.backup_checksum:
            raise BackupError("Backup changed or failed integrity verification.")
        _, preview, fingerprint = await self._preview_state(guild_id, request.backup_id)
        if fingerprint != request.preview_fingerprint:
            raise BackupError("Server configuration changed after authorization.")
        conflicts = {
            table: counts["conflict"] for table, counts in preview.items()
            if counts["conflict"]
        }
        if conflicts:
            raise BackupError("Restore stopped: configuration conflicts detected: " +
                              ", ".join(f"{table}={count}" for table, count in sorted(conflicts.items())))

        role_id_map: dict[int, int] = {}
        added = 0
        unchanged = 0
        # GuildRole must exist before its RolePermission children can be restored.
        ordered_models = (GuildSettings, GuildRole) + tuple(
            model for model in CONFIG_MODELS if model not in (GuildSettings, GuildRole, RolePermission)
        ) + (RolePermission,)
        for model in ordered_models:
            saved_rows = item.payload["tables"][model.__tablename__]
            if model is RolePermission:
                existing_result = await self.session.execute(
                    select(RolePermission).join(GuildRole, RolePermission.role_id == GuildRole.id)
                    .where(GuildRole.guild_id == guild_id)
                )
            else:
                existing_result = await self.session.execute(select(model).where(model.guild_id == guild_id))
            current_rows = list(existing_result.scalars())
            current_records = [
                {column.name: _json_value(getattr(row, column.name)) for column in model.__table__.columns}
                for row in current_rows
            ]
            pk_names = {column.name for column in model.__table__.primary_key.columns}
            natural_keys = tuple(key for key in _unique_key_sets(model) if not set(key).issubset(pk_names))
            match_keys = natural_keys or _unique_key_sets(model)
            columns = [column.name for column in model.__table__.columns]
            for original in saved_rows:
                row_data = dict(original)
                if model is RolePermission:
                    old_role_id = int(row_data["role_id"])
                    if old_role_id not in role_id_map:
                        raise BackupError("Backup contains a permission referencing a missing role.")
                    row_data["role_id"] = role_id_map[old_role_id]
                if model is GuildRole:
                    matches = [
                        row for row in current_rows
                        if row.guild_id == guild_id and row.name == row_data["name"]
                    ]
                    if len(matches) > 1:
                        raise BackupError("Multiple existing roles match a backed-up role name.")
                    if matches:
                        existing = matches[0]
                        comparable = {name: _json_value(getattr(existing, name)) for name in columns if name != "id"}
                        expected = {name: row_data[name] for name in columns if name != "id"}
                        if comparable != expected:
                            raise BackupError("A role with the same name exists but has different settings.")
                        role_id_map[int(row_data["id"])] = int(existing.id)
                        unchanged += 1
                        continue
                else:
                    classification = classify_backup_row(row_data, current_records, match_keys, _generated_primary_key_columns(model))
                    if classification == "conflict":
                        raise BackupError(f"Restore conflict detected in {model.__tablename__}.")
                    if classification == "unchanged":
                        if model is RolePermission:
                            unchanged += 1
                            continue
                        unchanged += 1
                        continue
                insert_data = dict(row_data)
                # Restore JSON-serialized timestamps to native Python datetime values.
                for column in model.__table__.columns:
                    value = insert_data.get(column.name)
                    if isinstance(column.type, DateTime) and isinstance(value, str):
                        insert_data[column.name] = datetime.fromisoformat(value)
                # Never carry auto-generated database identifiers into a different database.
                for column in model.__table__.primary_key.columns:
                    if column.autoincrement is True or column.autoincrement == "auto":
                        insert_data.pop(column.name, None)
                obj = model(**insert_data)
                self.session.add(obj)
                await self.session.flush()
                added += 1
                if model is GuildRole:
                    role_id_map[int(row_data["id"])] = int(obj.id)
                current_rows.append(obj)
                current_records.append({
                    column.name: _json_value(getattr(obj, column.name)) for column in model.__table__.columns
                })
        self.session.add(AuditLogEntry(
            guild_id=guild_id, event_type="backup_restore_completed",
            actor_id=actor_id, target_id=None,
            details={"request_id": request.request_id, "backup_id": item.backup_id,
                     "added": added, "unchanged": unchanged, "mode": "additive_only"},
        ))
        await self.session.flush()
        return {"added": added, "unchanged": unchanged, "conflicts": 0}

    async def cleanup_expired_restore_requests(
        self,
        *,
        now: datetime | None = None,
        batch_size: int = 100,
        consumed_retention_days: int = 30,
    ) -> int:
        """Delete expired authorizations in bounded batches; keep recent consumed records.

        AuditLogEntry records are intentionally retained. Unconsumed expired tokens
        are immediately eligible; consumed request rows are retained for 30 days.
        """
        if not 1 <= batch_size <= 500:
            raise BackupError("Cleanup batch size must be between 1 and 500.")
        if not 1 <= consumed_retention_days <= 365:
            raise BackupError("Consumed authorization retention must be between 1 and 365 days.")
        current = now or datetime.now(timezone.utc)
        cutoff = current - timedelta(days=consumed_retention_days)
        candidates = await self.session.scalars(
            select(GuildBackupRestoreRequest.id)
            .where(
                GuildBackupRestoreRequest.expires_at <= current,
                (GuildBackupRestoreRequest.consumed_at.is_(None)
                 | (GuildBackupRestoreRequest.consumed_at <= cutoff)),
            )
            .order_by(GuildBackupRestoreRequest.id.asc())
            .limit(batch_size)
        )
        ids = list(candidates.all())
        if not ids:
            return 0
        result = await self.session.execute(
            delete(GuildBackupRestoreRequest).where(GuildBackupRestoreRequest.id.in_(ids))
        )
        return max(result.rowcount or 0, 0)

    async def create_restore_request(
        self, guild_id: int, actor_id: int, backup_id: str, ttl_seconds: int = 300,
    ) -> tuple[GuildBackupRestoreRequest, str]:
        """Issue a short-lived one-time token bound to this actor and exact preview."""
        if not 60 <= ttl_seconds <= 900:
            raise BackupError("Restore confirmation lifetime must be between 60 and 900 seconds.")
        await self.cleanup_expired_restore_requests()
        item, summary, fingerprint = await self._preview_state(guild_id, backup_id)
        token = secrets.token_urlsafe(32)
        request = GuildBackupRestoreRequest(
            request_id=str(uuid.uuid4()), guild_id=guild_id, backup_id=item.backup_id,
            actor_id=actor_id, token_hash=hashlib.sha256(token.encode("utf-8")).hexdigest(),
            backup_checksum=item.checksum, preview_fingerprint=fingerprint,
            expires_at=datetime.now(timezone.utc) + timedelta(seconds=ttl_seconds),
        )
        self.session.add(request)
        self.session.add(AuditLogEntry(
            guild_id=guild_id, event_type="backup_restore_authorization_created",
            actor_id=actor_id, target_id=None,
            details={"request_id": request.request_id, "backup_id": item.backup_id,
                     "expires_at": request.expires_at.isoformat()},
        ))
        await self.session.flush()
        return request, token

    async def consume_restore_request(
        self, guild_id: int, actor_id: int, request_id: str, token: str,
    ) -> GuildBackupRestoreRequest:
        """Atomically consume a matching, unexpired authorization; never permits replay."""
        now = datetime.now(timezone.utc)
        token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
        result = await self.session.execute(
            update(GuildBackupRestoreRequest)
            .where(
                GuildBackupRestoreRequest.guild_id == guild_id,
                GuildBackupRestoreRequest.actor_id == actor_id,
                GuildBackupRestoreRequest.request_id == request_id,
                GuildBackupRestoreRequest.token_hash == token_hash,
                GuildBackupRestoreRequest.expires_at > now,
                GuildBackupRestoreRequest.consumed_at.is_(None),
            )
            .values(consumed_at=now)
            .execution_options(synchronize_session=False)
        )
        if result.rowcount != 1:
            raise BackupError("Restore authorization is invalid, expired, already used, or belongs to another actor/server.")
        request = await self.session.scalar(select(GuildBackupRestoreRequest).where(
            GuildBackupRestoreRequest.guild_id == guild_id,
            GuildBackupRestoreRequest.request_id == request_id,
        ))
        if request is None:
            raise BackupError("Restore authorization could not be loaded.")
        item, valid, message = await self.verify(guild_id, request.backup_id)
        if not valid or item.checksum != request.backup_checksum:
            raise BackupError("Backup changed or failed integrity verification after authorization.")
        _, _, fingerprint = await self._preview_state(guild_id, request.backup_id)
        if fingerprint != request.preview_fingerprint:
            raise BackupError("Server configuration changed after authorization; create a new preview and confirmation.")
        self.session.add(AuditLogEntry(
            guild_id=guild_id, event_type="backup_restore_authorization_consumed",
            actor_id=actor_id, target_id=None,
            details={"request_id": request.request_id, "backup_id": request.backup_id},
        ))
        await self.session.flush()
        return request
