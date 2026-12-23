"""Validated environment-backed application settings."""
from __future__ import annotations
import os
from dataclasses import dataclass
from urllib.parse import urlsplit, urlunsplit
from dotenv import load_dotenv

def _database_url(value: str) -> str | None:
    value = value.strip()
    if not value:
        return None
    if value.startswith("postgres://"):
        value = "postgresql://" + value.removeprefix("postgres://")
    if value.startswith("postgresql://"):
        value = "postgresql+asyncpg://" + value.removeprefix("postgresql://")
    parsed = urlsplit(value)
    if parsed.scheme != "postgresql+asyncpg":
        raise RuntimeError("DATABASE_URL must be a PostgreSQL URL.")
    if not parsed.hostname or not parsed.path.strip("/"):
        raise RuntimeError("DATABASE_URL must include a host and database name.")
    return urlunsplit(parsed)

@dataclass(frozen=True, slots=True)
class Settings:
    discord_token: str
    log_level: str = "INFO"
    command_prefix: str = ";"
    dev_guild_id: int | None = None
    database_url: str | None = None
    db_pool_size: int = 5
    db_max_overflow: int = 10
    db_pool_timeout: int = 30
    health_alert_owner_id: int | None = None
    audit_outbox_delivered_retention_days: int = 30
    audit_outbox_failed_retention_days: int = 90
    audit_outbox_cleanup_interval_seconds: int = 3600
    audit_outbox_cleanup_batch_size: int = 500
    force_command_sync: bool = False

    @classmethod
    def from_env(cls) -> "Settings":
        load_dotenv()
        token = os.getenv("DISCORD_TOKEN", "").strip()
        if not token:
            raise RuntimeError("DISCORD_TOKEN is missing. Set it in your deployment environment; never commit bot tokens.")
        command_prefix = os.getenv("COMMAND_PREFIX", ";").strip()
        if not command_prefix or len(command_prefix) > 5 or any(char.isspace() for char in command_prefix):
            raise RuntimeError("COMMAND_PREFIX must contain 1–5 non-whitespace characters.")
        raw_guild_id = os.getenv("DEV_GUILD_ID", "").strip()
        raw_health_owner_id = os.getenv("HEALTH_ALERT_OWNER_ID", "").strip()
        try:
            guild_id = int(raw_guild_id) if raw_guild_id else None
        except ValueError as exc:
            raise RuntimeError("DEV_GUILD_ID must be a numeric Discord server ID.") from exc
        if guild_id is not None and guild_id <= 0:
            raise RuntimeError("DEV_GUILD_ID must be a positive Discord server ID.")
        try:
            health_owner_id = int(raw_health_owner_id) if raw_health_owner_id else None
        except ValueError as exc:
            raise RuntimeError("HEALTH_ALERT_OWNER_ID must be a numeric Discord user ID.") from exc
        if health_owner_id is not None and health_owner_id <= 0:
            raise RuntimeError("HEALTH_ALERT_OWNER_ID must be a positive Discord user ID.")
        try:
            pool_size = int(os.getenv("DB_POOL_SIZE", "5"))
            max_overflow = int(os.getenv("DB_MAX_OVERFLOW", "10"))
            pool_timeout = int(os.getenv("DB_POOL_TIMEOUT", "30"))
        except ValueError as exc:
            raise RuntimeError("Database pool settings must be integers.") from exc
        if pool_size < 1 or max_overflow < 0 or pool_timeout < 1:
            raise RuntimeError("Database pool settings are outside their valid ranges.")
        raw_force_command_sync = os.getenv("COMMAND_SYNC_FORCE", "false").strip().lower()
        if raw_force_command_sync not in {"0", "1", "false", "true", "no", "yes"}:
            raise RuntimeError("COMMAND_SYNC_FORCE must be a boolean (true/false).")
        force_command_sync = raw_force_command_sync in {"1", "true", "yes"}
        try:
            outbox_delivered_days = int(os.getenv("AUDIT_OUTBOX_DELIVERED_RETENTION_DAYS", "30"))
            outbox_failed_days = int(os.getenv("AUDIT_OUTBOX_FAILED_RETENTION_DAYS", "90"))
            outbox_cleanup_interval = int(os.getenv("AUDIT_OUTBOX_CLEANUP_INTERVAL_SECONDS", "3600"))
            outbox_cleanup_batch = int(os.getenv("AUDIT_OUTBOX_CLEANUP_BATCH_SIZE", "500"))
        except ValueError as exc:
            raise RuntimeError("Audit outbox retention settings must be integers.") from exc
        if (outbox_delivered_days < 1 or outbox_failed_days < outbox_delivered_days
                or outbox_cleanup_interval < 60 or not 1 <= outbox_cleanup_batch <= 5000):
            raise RuntimeError("Audit outbox retention settings are outside their valid ranges.")
        return cls(
            discord_token=token,
            log_level=os.getenv("LOG_LEVEL", "INFO").upper(),
            command_prefix=command_prefix,
            dev_guild_id=guild_id,
            database_url=_database_url(os.getenv("DATABASE_URL", "")),
            db_pool_size=pool_size,
            db_max_overflow=max_overflow,
            db_pool_timeout=pool_timeout,
            health_alert_owner_id=health_owner_id,
            audit_outbox_delivered_retention_days=outbox_delivered_days,
            audit_outbox_failed_retention_days=outbox_failed_days,
            audit_outbox_cleanup_interval_seconds=outbox_cleanup_interval,
            audit_outbox_cleanup_batch_size=outbox_cleanup_batch,
            force_command_sync=force_command_sync,
        )
