from __future__ import annotations

import asyncio

import pytest
from sqlalchemy.engine import make_url

from calypsa import postgres_backups as backups


def test_backup_is_disabled_by_default(monkeypatch):
    for name in (
        "CALYPSA_POSTGRES_BACKUP_ENABLED", "DATABASE_URL",
        "CALYPSA_BACKUP_FERNET_KEY", "GOOGLE_DRIVE_CLIENT_ID",
        "GOOGLE_DRIVE_CLIENT_SECRET", "GOOGLE_DRIVE_REFRESH_TOKEN",
        "GOOGLE_DRIVE_FOLDER_ID",
    ):
        monkeypatch.delenv(name, raising=False)
    assert backups.backup_configuration_ready() is False


def test_backup_requires_explicit_enable_and_all_credentials(monkeypatch):
    monkeypatch.setenv("CALYPSA_POSTGRES_BACKUP_ENABLED", "true")
    monkeypatch.setenv("DATABASE_URL", "postgresql://backup:secret@db.example:5432/calypsa")
    monkeypatch.setenv("CALYPSA_BACKUP_FERNET_KEY", "key")
    monkeypatch.setenv("GOOGLE_DRIVE_CLIENT_ID", "client")
    monkeypatch.setenv("GOOGLE_DRIVE_CLIENT_SECRET", "secret")
    monkeypatch.setenv("GOOGLE_DRIVE_REFRESH_TOKEN", "refresh")
    monkeypatch.setenv("GOOGLE_DRIVE_FOLDER_ID", "folder")
    assert backups.backup_configuration_ready() is True
    monkeypatch.setenv("CALYPSA_POSTGRES_BACKUP_ENABLED", "yes")
    assert backups.backup_configuration_ready() is False


def test_pg_dump_never_places_database_password_in_command_arguments(monkeypatch):
    url = "postgresql+asyncpg://backup-user:p%40ssword@db.example:5432/calypsa?sslmode=require"
    args, env = backups._pg_dump_environment(url)
    assert "p@ssword" not in " ".join(args)
    assert env["PGPASSWORD"] == "p@ssword"
    assert env["PGSSLMODE"] == "require"
    assert args[args.index("--username") + 1] == "backup-user"
    assert args[args.index("--dbname") + 1] == "calypsa"


def test_pg_dump_rejects_non_postgresql_database_urls():
    with pytest.raises(backups.PostgresBackupError, match="PostgreSQL"):
        backups._pg_dump_environment("sqlite:///not-a-postgres-database.db")


def test_fernet_key_is_validated_without_echoing_it(monkeypatch):
    monkeypatch.setenv("CALYPSA_BACKUP_FERNET_KEY", "not-a-key")
    with pytest.raises(backups.PostgresBackupError, match="valid Fernet key"):
        backups._fernet()


@pytest.mark.asyncio
async def test_disabled_scheduler_exits_without_waiting(monkeypatch):
    monkeypatch.setattr(backups, "backup_configuration_ready", lambda: False)
    await asyncio.wait_for(backups.postgres_backup_scheduler(asyncio.Event()), timeout=0.1)


def test_retention_is_fourteen_and_dump_limit_is_bounded():
    assert backups.RETENTION_COUNT == 14
    assert backups.MAX_DUMP_BYTES <= 128 * 1024 * 1024
