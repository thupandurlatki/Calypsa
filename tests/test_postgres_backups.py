from __future__ import annotations

import base64
from types import SimpleNamespace

import pytest
from cryptography.exceptions import InvalidTag

from calypsa.postgres_backups import (
    _database_connection_env,
    _decrypt_bytes,
    _encrypt_bytes,
    _encrypt_file,
    _require_pg_dump_18_or_newer,
    _sha256_file,
    load_backup_config,
)


def test_encrypted_backup_round_trip_and_authentication() -> None:
    key = bytes(range(32))
    nonce = bytes(range(12))
    encrypted = _encrypt_bytes(b"production database snapshot", key, nonce)
    assert encrypted != b"production database snapshot"
    assert _decrypt_bytes(encrypted, key) == b"production database snapshot"
    with pytest.raises(InvalidTag):
        _decrypt_bytes(encrypted, bytes(reversed(range(32))))


def test_database_url_is_converted_without_losing_ssl_mode() -> None:
    values = _database_connection_env(
        "postgresql+asyncpg://backup-user:p%40ss%3Aword@db.example:5432/calypsa?sslmode=require"
    )
    assert values == {
        "PGHOST": "db.example",
        "PGDATABASE": "calypsa",
        "PGUSER": "backup-user",
        "PGPORT": "5432",
        "PGCONNECT_TIMEOUT": "15",
        "PGPASSWORD": "p@ss:word",
        "PGSSLMODE": "require",
    }


def test_backup_scheduler_is_opt_in(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("BACKUP_ENABLED", raising=False)
    assert load_backup_config() is None


def test_backup_config_requires_complete_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BACKUP_ENABLED", "true")
    monkeypatch.delenv("B2_ACCESS_KEY_ID", raising=False)
    with pytest.raises(RuntimeError, match="B2_ACCESS_KEY_ID"):
        load_backup_config()


def test_backup_config_validates_endpoint_and_aes_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BACKUP_ENABLED", "true")
    monkeypatch.setenv("B2_ENDPOINT_URL", "https://s3.us-east-005.backblazeb2.com")
    monkeypatch.setenv("B2_REGION", "us-east-005")
    monkeypatch.setenv("B2_BUCKET", "calypsa-postgres-backups")
    monkeypatch.setenv("B2_ACCESS_KEY_ID", "test-key-id")
    monkeypatch.setenv("B2_SECRET_ACCESS_KEY", "test-secret")
    monkeypatch.setenv("BACKUP_ENCRYPTION_KEY", base64.b64encode(bytes(32)).decode("ascii"))
    config = load_backup_config()
    assert config is not None
    assert config.bucket == "calypsa-postgres-backups"
    assert config.region == "us-east-005"
    assert config.retention_count == 14
    assert config.max_bucket_bytes == 8 * 1024 * 1024 * 1024

    monkeypatch.setenv("B2_ENDPOINT_URL", "http://s3.us-east-005.backblazeb2.com")
    with pytest.raises(RuntimeError, match="HTTPS"):
        load_backup_config()


def test_streamed_file_encryption_matches_checksum(tmp_path) -> None:
    source = tmp_path / "dump.bin"
    encrypted = tmp_path / "dump.bin.aes"
    source.write_bytes(b"database contents" * 1000)
    key = bytes(range(32))
    checksum = _encrypt_file(source, encrypted, key)
    payload = encrypted.read_bytes()
    assert _decrypt_bytes(payload, key) == source.read_bytes()
    assert _sha256_file(encrypted) == checksum


def test_pg_dump_requires_postgresql_18_or_newer(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "calypsa.postgres_backups.subprocess.run",
        lambda *args, **kwargs: SimpleNamespace(stdout="pg_dump (PostgreSQL) 18.1", stderr=""),
    )
    assert _require_pg_dump_18_or_newer("/usr/bin/pg_dump") == "pg_dump (PostgreSQL) 18.1"

    monkeypatch.setattr(
        "calypsa.postgres_backups.subprocess.run",
        lambda *args, **kwargs: SimpleNamespace(stdout="", stderr="pg_dump (PostgreSQL) 18.4-1.pgdg13+1"),
    )
    assert _require_pg_dump_18_or_newer("/usr/bin/pg_dump").startswith("pg_dump (PostgreSQL) 18.4")

    monkeypatch.setattr(
        "calypsa.postgres_backups.subprocess.run",
        lambda *args, **kwargs: SimpleNamespace(stdout="pg_dump (PostgreSQL) 17.9", stderr=""),
    )
    with pytest.raises(RuntimeError, match="older than the PostgreSQL 18 server"):
        _require_pg_dump_18_or_newer("/usr/bin/pg_dump")


def test_pg_dump_rejects_unrecognized_version(monkeypatch: pytest.Monkeypatch) -> None:
    monkeypatch.setattr(
        "calypsa.postgres_backups.subprocess.run",
        lambda *args, **kwargs: SimpleNamespace(stdout="not a pg_dump version", stderr=""),
    )
    with pytest.raises(RuntimeError, match="unrecognized version"):
        _require_pg_dump_18_or_newer("/usr/bin/pg_dump")
