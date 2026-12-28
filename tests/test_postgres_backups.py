from __future__ import annotations

import base64
import hashlib
import io
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from cryptography.exceptions import InvalidTag

from calypsa.postgres_backups import (
    BackupConfig,
    _database_connection_env,
    _decrypt_bytes,
    _encrypt_bytes,
    _encrypt_file,
    _require_pg_dump_18_or_newer,
    _sha256_file,
    _upload_and_prune,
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



class _VersionPaginator:
    def __init__(self, client):
        self.client = client

    def paginate(self, **kwargs):
        assert kwargs["Prefix"] == "postgresql/"
        yield {"Versions": list(self.client.versions)}


class _FakeVersionedB2Client:
    def __init__(self, versions):
        self.versions = list(versions)
        self.uploaded = None
        self.deleted = []

    def head_bucket(self, **kwargs):
        return {}

    def get_bucket_acl(self, **kwargs):
        return {"Grants": []}

    def get_bucket_versioning(self, **kwargs):
        return {"Status": "Enabled"}

    def get_paginator(self, name):
        assert name == "list_object_versions"
        return _VersionPaginator(self)

    def upload_file(self, filename, bucket, key, ExtraArgs):
        with open(filename, "rb") as handle:
            self.uploaded = handle.read()
        self.versions.append({
            "Key": key,
            "VersionId": "version-new",
            "Size": len(self.uploaded),
            "LastModified": datetime.now(UTC),
            "IsLatest": True,
        })

    def head_object(self, **kwargs):
        return {
            "ContentLength": len(self.uploaded),
            "Metadata": {"sha256": hashlib.sha256(self.uploaded).hexdigest()},
        }

    def get_object(self, **kwargs):
        return {"Body": io.BytesIO(self.uploaded)}

    def delete_objects(self, **kwargs):
        self.deleted.extend(kwargs["Delete"]["Objects"])
        return {"Errors": []}


def _backup_test_config(*, retention_count=2, max_bucket_bytes=1024):
    return BackupConfig(
        endpoint_url="https://s3.us-east-005.backblazeb2.com",
        region="us-east-005",
        bucket="calypsa-postgres-backups",
        access_key_id="test-key",
        secret_access_key="test-secret",
        encryption_key=bytes(32),
        retention_count=retention_count,
        max_bucket_bytes=max_bucket_bytes,
    )


def test_b2_retention_deletes_exact_old_object_versions(tmp_path) -> None:
    now = datetime.now(UTC)
    client = _FakeVersionedB2Client([
        {
            "Key": "postgresql/oldest.dump.aes",
            "VersionId": "version-oldest",
            "Size": 10,
            "LastModified": now - timedelta(days=2),
        },
        {
            "Key": "postgresql/newer.dump.aes",
            "VersionId": "version-newer",
            "Size": 10,
            "LastModified": now - timedelta(days=1),
        },
    ])
    encrypted = tmp_path / "backup.dump.aes"
    encrypted.write_bytes(b"encrypted-backup")
    checksum = hashlib.sha256(encrypted.read_bytes()).hexdigest()

    _upload_and_prune(
        client,
        _backup_test_config(),
        encrypted,
        checksum,
        "postgresql/newest.dump.aes",
    )

    assert client.uploaded == b"encrypted-backup"
    assert client.deleted == [
        {"Key": "postgresql/oldest.dump.aes", "VersionId": "version-oldest"}
    ]


def test_b2_storage_cap_counts_noncurrent_versions_before_upload(tmp_path) -> None:
    now = datetime.now(UTC)
    client = _FakeVersionedB2Client([
        {
            "Key": "postgresql/hidden-old.dump.aes",
            "VersionId": "version-hidden",
            "Size": 100,
            "LastModified": now - timedelta(days=3),
            "IsLatest": False,
        }
    ])
    encrypted = tmp_path / "backup.dump.aes"
    encrypted.write_bytes(b"new-backup")
    checksum = hashlib.sha256(encrypted.read_bytes()).hexdigest()

    with pytest.raises(RuntimeError, match="storage safety cap"):
        _upload_and_prune(
            client,
            _backup_test_config(max_bucket_bytes=105),
            encrypted,
            checksum,
            "postgresql/new.dump.aes",
        )

    assert client.uploaded is None
    assert client.deleted == []



def test_b2_retention_keeps_versions_at_exact_storage_and_retention_limits(tmp_path) -> None:
    now = datetime.now(UTC)
    client = _FakeVersionedB2Client([
        {
            "Key": "postgresql/existing.dump.aes",
            "VersionId": "version-existing",
            "Size": 16,
            "LastModified": now - timedelta(days=1),
        }
    ])
    encrypted = tmp_path / "backup.dump.aes"
    encrypted.write_bytes(b"new-backup-bytes")
    checksum = hashlib.sha256(encrypted.read_bytes()).hexdigest()

    _upload_and_prune(
        client,
        _backup_test_config(retention_count=2, max_bucket_bytes=32),
        encrypted,
        checksum,
        "postgresql/newest.dump.aes",
    )

    assert len(client.versions) == 2
    assert client.deleted == []
