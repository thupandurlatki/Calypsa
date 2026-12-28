"""Encrypted PostgreSQL backups to private Backblaze B2 object storage.

Backups are opt-in. No network call is made until BACKUP_ENABLED=true and every
required setting is present. The database dump is produced by pg_dump, encrypted
with AES-256-GCM before leaving the process, uploaded with a SHA-256 checksum,
and retained as a bounded rolling set.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import logging
import os
import re
import shutil
import subprocess
import tempfile
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

log = logging.getLogger(__name__)
_MAGIC = b"CALYPSA-B2-AESGCM-v1\x00"
_NONCE_BYTES = 12
_DEFAULT_MAX_DUMP_BYTES = 256 * 1024 * 1024
_DEFAULT_MAX_BUCKET_BYTES = 8 * 1024 * 1024 * 1024
_DEFAULT_RETENTION = 14
_DEFAULT_INTERVAL_SECONDS = 24 * 60 * 60
_CHUNK_BYTES = 1024 * 1024


@dataclass(frozen=True, slots=True)
class BackupConfig:
    endpoint_url: str
    region: str
    bucket: str
    access_key_id: str
    secret_access_key: str
    encryption_key: bytes
    retention_count: int = _DEFAULT_RETENTION
    interval_seconds: int = _DEFAULT_INTERVAL_SECONDS
    max_dump_bytes: int = _DEFAULT_MAX_DUMP_BYTES
    max_bucket_bytes: int = _DEFAULT_MAX_BUCKET_BYTES
    prefix: str = "postgresql/"


def _positive_int_env(name: str, default: int, *, minimum: int, maximum: int) -> int:
    raw = os.getenv(name, str(default)).strip()
    try:
        value = int(raw)
    except ValueError as exc:
        raise RuntimeError(f"{name} must be an integer.") from exc
    if not minimum <= value <= maximum:
        raise RuntimeError(f"{name} is outside its allowed range.")
    return value


def load_backup_config() -> BackupConfig | None:
    """Return None when backups are disabled; reject partial or unsafe configuration."""
    if os.getenv("BACKUP_ENABLED", "false").strip().lower() not in {"1", "true", "yes"}:
        return None

    required = {
        "B2_ENDPOINT_URL": os.getenv("B2_ENDPOINT_URL", "").strip(),
        "B2_REGION": os.getenv("B2_REGION", "").strip(),
        "B2_BUCKET": os.getenv("B2_BUCKET", "").strip(),
        "B2_ACCESS_KEY_ID": os.getenv("B2_ACCESS_KEY_ID", "").strip(),
        "B2_SECRET_ACCESS_KEY": os.getenv("B2_SECRET_ACCESS_KEY", "").strip(),
        "BACKUP_ENCRYPTION_KEY": os.getenv("BACKUP_ENCRYPTION_KEY", "").strip(),
    }
    missing = [name for name, value in required.items() if not value]
    if missing:
        raise RuntimeError("PostgreSQL backups are enabled but required settings are missing: " + ", ".join(missing))

    endpoint = urlsplit(required["B2_ENDPOINT_URL"])
    region = required["B2_REGION"]
    if (
        endpoint.scheme != "https"
        or not endpoint.hostname
        or endpoint.username is not None
        or endpoint.password is not None
        or endpoint.query
        or endpoint.fragment
        or endpoint.path not in {"", "/"}
        or endpoint.hostname != f"s3.{region}.backblazeb2.com"
    ):
        raise RuntimeError("B2_ENDPOINT_URL must be the HTTPS S3 endpoint matching B2_REGION.")
    if not required["B2_BUCKET"] or "/" in required["B2_BUCKET"]:
        raise RuntimeError("B2_BUCKET must be a bucket name, not a path.")
    try:
        encryption_key = base64.b64decode(required["BACKUP_ENCRYPTION_KEY"], validate=True)
    except (ValueError, base64.binascii.Error) as exc:
        raise RuntimeError("BACKUP_ENCRYPTION_KEY must be Base64-encoded 32-byte key material.") from exc
    if len(encryption_key) != 32:
        raise RuntimeError("BACKUP_ENCRYPTION_KEY must decode to exactly 32 bytes.")

    prefix = os.getenv("BACKUP_OBJECT_PREFIX", "postgresql/").strip()
    if not prefix or prefix.startswith("/") or ".." in prefix.split("/"):
        raise RuntimeError("BACKUP_OBJECT_PREFIX must be a safe relative object prefix.")
    if not prefix.endswith("/"):
        prefix += "/"

    return BackupConfig(
        endpoint_url=required["B2_ENDPOINT_URL"].rstrip("/"),
        region=region,
        bucket=required["B2_BUCKET"],
        access_key_id=required["B2_ACCESS_KEY_ID"],
        secret_access_key=required["B2_SECRET_ACCESS_KEY"],
        encryption_key=encryption_key,
        retention_count=_positive_int_env("BACKUP_RETENTION_COUNT", _DEFAULT_RETENTION, minimum=1, maximum=30),
        interval_seconds=_positive_int_env("BACKUP_INTERVAL_SECONDS", _DEFAULT_INTERVAL_SECONDS, minimum=3600, maximum=31 * 86400),
        max_dump_bytes=_positive_int_env("BACKUP_MAX_DUMP_BYTES", _DEFAULT_MAX_DUMP_BYTES, minimum=1024, maximum=2 * 1024 * 1024 * 1024),
        max_bucket_bytes=_positive_int_env("BACKUP_MAX_BUCKET_BYTES", _DEFAULT_MAX_BUCKET_BYTES, minimum=1024 * 1024, maximum=9 * 1024 * 1024 * 1024),
        prefix=prefix,
    )


def _database_connection_env(database_url: str) -> dict[str, str]:
    """Translate SQLAlchemy's asyncpg URL into libpq environment variables."""
    parsed = urlsplit(database_url)
    if parsed.scheme not in {"postgresql+asyncpg", "postgresql", "postgres"} or not parsed.hostname:
        raise RuntimeError("A valid PostgreSQL DATABASE_URL is required for backups.")
    database = unquote(parsed.path.lstrip("/"))
    username = unquote(parsed.username or "")
    if not database or not username:
        raise RuntimeError("DATABASE_URL must include a database name and username.")
    values = {
        "PGHOST": parsed.hostname,
        "PGDATABASE": database,
        "PGUSER": username,
        "PGPORT": str(parsed.port or 5432),
        "PGCONNECT_TIMEOUT": "15",
    }
    password = unquote(parsed.password or "")
    if password:
        values["PGPASSWORD"] = password
    query = parse_qs(parsed.query)
    sslmode = query.get("sslmode", [None])[0]
    if sslmode in {"disable", "allow", "prefer", "require", "verify-ca", "verify-full"}:
        values["PGSSLMODE"] = sslmode
    return values


def _encrypt_bytes(plaintext: bytes, key: bytes, nonce: bytes) -> bytes:
    """Small deterministic test/helper primitive; production uses the file streamer."""
    return _MAGIC + nonce + AESGCM(key).encrypt(nonce, plaintext, _MAGIC)


def _decrypt_bytes(payload: bytes, key: bytes) -> bytes:
    if not payload.startswith(_MAGIC) or len(payload) < len(_MAGIC) + _NONCE_BYTES + 16:
        raise ValueError("Backup file header or length is invalid.")
    offset = len(_MAGIC)
    nonce = payload[offset:offset + _NONCE_BYTES]
    return AESGCM(key).decrypt(nonce, payload[offset + _NONCE_BYTES:], _MAGIC)


def _encrypt_file(source: Path, destination: Path, key: bytes) -> str:
    """Stream AES-256-GCM encryption to disk and return SHA-256 of the ciphertext file."""
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

    nonce = os.urandom(_NONCE_BYTES)
    encryptor = Cipher(algorithms.AES(key), modes.GCM(nonce)).encryptor()
    encryptor.authenticate_additional_data(_MAGIC)
    digest = hashlib.sha256()
    with source.open("rb") as incoming, destination.open("wb") as outgoing:
        header = _MAGIC + nonce
        outgoing.write(header)
        digest.update(header)
        while chunk := incoming.read(_CHUNK_BYTES):
            encrypted = encryptor.update(chunk)
            outgoing.write(encrypted)
            digest.update(encrypted)
        tail = encryptor.finalize()
        if tail:
            outgoing.write(tail)
            digest.update(tail)
        outgoing.write(encryptor.tag)
        digest.update(encryptor.tag)
    return digest.hexdigest()


def _require_pg_dump_18_or_newer(pg_dump: str) -> str:
    """Reject clients older than the PostgreSQL 18 production server."""
    try:
        result = subprocess.run(
            [pg_dump, "--version"], capture_output=True, text=True, check=True, timeout=10
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise RuntimeError("Could not determine the installed pg_dump version.") from exc
    version_text = "\n".join(
        part.strip() for part in (result.stdout, result.stderr) if part and part.strip()
    )
    match = re.search(r"pg_dump\s+\(PostgreSQL\)\s+(\d+)(?=\.|\s|$)", version_text)
    if match is None:
        raise RuntimeError("pg_dump returned an unrecognized version string.")
    major = int(match.group(1))
    if major < 18:
        raise RuntimeError(
            f"pg_dump major version {major} is older than the PostgreSQL 18 server; "
            "install PostgreSQL client 18 or newer before enabling backups."
        )
    return version_text


def _sha256_file(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def _make_s3_client(config: BackupConfig):
    import boto3
    from botocore.config import Config

    return boto3.client(
        "s3",
        endpoint_url=config.endpoint_url,
        region_name=config.region,
        aws_access_key_id=config.access_key_id,
        aws_secret_access_key=config.secret_access_key,
        config=Config(signature_version="s3v4", retries={"max_attempts": 3, "mode": "standard"}),
    )


def _list_backup_objects(client, config: BackupConfig) -> list[dict]:
    objects: list[dict] = []
    paginator = client.get_paginator("list_objects_v2")
    for page in paginator.paginate(Bucket=config.bucket, Prefix=config.prefix):
        objects.extend(page.get("Contents", []))
    return objects


def _list_backup_versions(client, config: BackupConfig) -> list[dict]:
    """List every stored backup version, including noncurrent versions."""
    versions: list[dict] = []
    paginator = client.get_paginator("list_object_versions")
    for page in paginator.paginate(Bucket=config.bucket, Prefix=config.prefix):
        versions.extend(page.get("Versions", []))
    return versions


def _upload_and_prune(client, config: BackupConfig, encrypted_path: Path, checksum: str, object_key: str) -> None:
    client.head_bucket(Bucket=config.bucket)
    acl = client.get_bucket_acl(Bucket=config.bucket)
    for grant in acl.get("Grants", []):
        grantee = grant.get("Grantee", {})
        if grantee.get("URI", "").endswith(("/AllUsers", "/AuthenticatedUsers")):
            raise RuntimeError("B2 bucket ACL is public; refusing to upload database backups.")

    # Backblaze B2 buckets are always versioned. Retention must enumerate and
    # delete exact VersionIds; deleting by key alone only creates hide markers.
    versioning = client.get_bucket_versioning(Bucket=config.bucket)
    if versioning.get("Status") != "Enabled":
        raise RuntimeError("B2 did not report its required versioned-bucket state; refusing backup upload.")
    current = _list_backup_versions(client, config)
    if any(not item.get("Key") or not item.get("VersionId") for item in current):
        raise RuntimeError("B2 returned an incomplete object-version record; refusing backup upload.")

    encrypted_size = encrypted_path.stat().st_size
    total_bytes = sum(int(item.get("Size", 0)) for item in current)

    # Count noncurrent versions too: ListObjectsV2 omits hidden versions and
    # would understate real storage use in a versioned B2 bucket.
    if total_bytes + encrypted_size > config.max_bucket_bytes:
        raise RuntimeError(
            "Backup refused by storage safety cap; existing backup versions were left untouched."
        )

    client.upload_file(
        str(encrypted_path),
        config.bucket,
        object_key,
        ExtraArgs={
            "ContentType": "application/octet-stream",
            "Metadata": {"sha256": checksum, "encryption": "AES-256-GCM"},
        },
    )
    remote = client.head_object(Bucket=config.bucket, Key=object_key)
    metadata = remote.get("Metadata", {})
    if int(remote.get("ContentLength", -1)) != encrypted_size or metadata.get("sha256") != checksum:
        raise RuntimeError("Uploaded backup failed remote size/checksum-metadata verification.")
    downloaded = client.get_object(Bucket=config.bucket, Key=object_key)
    remote_digest = hashlib.sha256()
    body = downloaded["Body"]
    try:
        while chunk := body.read(_CHUNK_BYTES):
            remote_digest.update(chunk)
    finally:
        body.close()
    if remote_digest.hexdigest() != checksum:
        raise RuntimeError("Uploaded backup failed full remote SHA-256 verification.")

    versions = _list_backup_versions(client, config)
    if any(not item.get("Key") or not item.get("VersionId") for item in versions):
        raise RuntimeError("B2 returned an incomplete object-version record after upload; retention was skipped.")
    ordered = sorted(
        versions,
        key=lambda item: (
            item.get("Key") == object_key,
            item.get("LastModified", datetime.min.replace(tzinfo=UTC)),
        ),
        reverse=True,
    )
    expired = ordered[config.retention_count:]
    for start in range(0, len(expired), 1000):
        batch = expired[start:start + 1000]
        if batch:
            result = client.delete_objects(
                Bucket=config.bucket,
                Delete={
                    "Objects": [
                        {"Key": item["Key"], "VersionId": item["VersionId"]}
                        for item in batch
                    ],
                    "Quiet": True,
                },
            )
            if result.get("Errors"):
                raise RuntimeError("One or more expired backup object versions could not be pruned.")


async def create_postgres_backup(database_url: str, config: BackupConfig) -> dict[str, object]:
    pg_dump = shutil.which("pg_dump")
    if pg_dump is None:
        raise RuntimeError("pg_dump is not installed in the Calypsa runtime image.")
    version_text = await asyncio.to_thread(_require_pg_dump_18_or_newer, pg_dump)
    log.info("PostgreSQL backup client verified: %s", version_text)
    timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    object_key = f"{config.prefix}calypsa-postgres-{timestamp}-{uuid.uuid4().hex[:8]}.dump.aes"
    with tempfile.TemporaryDirectory(prefix="calypsa-pg-backup-") as directory:
        dump_path = Path(directory) / "database.dump"
        encrypted_path = Path(directory) / "database.dump.aes"
        env = os.environ.copy()
        env.pop("PGPASSWORD", None)
        env.update(_database_connection_env(database_url))
        process = await asyncio.create_subprocess_exec(
            pg_dump,
            "--no-password",
            "--format=custom",
            "--no-owner",
            "--no-privileges",
            "--compress=6",
            "--file", str(dump_path),
            env=env,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
        )
        _stdout, stderr = await process.communicate()
        if process.returncode != 0:
            # Do not echo connection strings or environment values into logs.
            message = stderr.decode("utf-8", errors="replace")[-1000:]
            raise RuntimeError(f"pg_dump failed (exit {process.returncode}): {message}")
        dump_size = dump_path.stat().st_size
        if dump_size <= 0 or dump_size > config.max_dump_bytes:
            raise RuntimeError("PostgreSQL dump is empty or exceeds BACKUP_MAX_DUMP_BYTES.")
        checksum = _encrypt_file(dump_path, encrypted_path, config.encryption_key)
        client = _make_s3_client(config)
        await asyncio.to_thread(_upload_and_prune, client, config, encrypted_path, checksum, object_key)
        log.info(
            "Encrypted PostgreSQL backup uploaded: key=%s bytes=%d sha256=%s",
            object_key, encrypted_path.stat().st_size, checksum,
        )
        return {"key": object_key, "bytes": encrypted_path.stat().st_size, "sha256": checksum}


async def run_backup_scheduler(database_url: str | None) -> None:
    """Run daily backups in the bot process; disabled by default and single-flight."""
    if not database_url:
        log.info("PostgreSQL backup scheduler is disabled because DATABASE_URL is not configured.")
        return
    try:
        config = load_backup_config()
    except Exception:
        log.exception("PostgreSQL backup scheduler configuration is invalid; backups remain disabled.")
        return
    if config is None:
        log.info("PostgreSQL backup scheduler is disabled (BACKUP_ENABLED is not true).")
        return

    log.info(
        "PostgreSQL backup scheduler enabled: interval=%ss retention=%s bucket=%s region=%s",
        config.interval_seconds, config.retention_count, config.bucket, config.region,
    )
    while True:
        try:
            await create_postgres_backup(database_url, config)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("PostgreSQL backup attempt failed; retrying in one hour.")
            await asyncio.sleep(min(config.interval_seconds, 3600))
        else:
            await asyncio.sleep(config.interval_seconds)
