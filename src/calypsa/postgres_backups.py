"""Encrypted whole-database PostgreSQL backups to Google Drive.

The feature is opt-in. It never restores or modifies the source database.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import shutil
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import quote

import httpx
from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy.engine import make_url

log = logging.getLogger(__name__)
DRIVE_API = "https://www.googleapis.com/drive/v3"
DRIVE_UPLOAD_API = "https://www.googleapis.com/upload/drive/v3"
BACKUP_PREFIX = "calypsa-postgres-"
RETENTION_COUNT = 14
MAX_DUMP_BYTES = 128 * 1024 * 1024


class PostgresBackupError(RuntimeError):
    """A backup could not be created, verified, or uploaded."""


def _required_env(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise PostgresBackupError(f"Required backup setting {name} is missing.")
    return value


def backup_configuration_ready() -> bool:
    """Return whether all opt-in settings are present; never log their values."""
    names = (
        "CALYPSA_POSTGRES_BACKUP_ENABLED",
        "DATABASE_URL",
        "CALYPSA_BACKUP_FERNET_KEY",
        "GOOGLE_DRIVE_CLIENT_ID",
        "GOOGLE_DRIVE_CLIENT_SECRET",
        "GOOGLE_DRIVE_REFRESH_TOKEN",
        "GOOGLE_DRIVE_FOLDER_ID",
    )
    return (
        os.getenv(names[0], "").strip().lower() == "true"
        and all(os.getenv(name, "").strip() for name in names[1:])
    )


def _fernet() -> Fernet:
    key = _required_env("CALYPSA_BACKUP_FERNET_KEY")
    try:
        return Fernet(key.encode("ascii"))
    except (ValueError, UnicodeEncodeError):
        raise PostgresBackupError("CALYPSA_BACKUP_FERNET_KEY is not a valid Fernet key.") from None


def _pg_dump_environment(database_url: str) -> tuple[list[str], dict[str, str]]:
    """Build pg_dump arguments/environment without putting credentials in argv."""
    try:
        url = make_url(database_url)
    except Exception:
        raise PostgresBackupError("DATABASE_URL is invalid.") from None
    if url.drivername not in {"postgresql", "postgres", "postgresql+asyncpg"}:
        raise PostgresBackupError("Whole-database backups require a PostgreSQL DATABASE_URL.")
    if not url.host or not url.database or not url.username:
        raise PostgresBackupError("DATABASE_URL must include a PostgreSQL host, database, and user.")
    args = [
        "pg_dump", "--no-password", "--format=custom", "--no-owner", "--no-acl",
        "--host", url.host, "--port", str(url.port or 5432),
        "--username", url.username, "--dbname", url.database,
        "--file", "",  # Replaced by the caller.
    ]
    env = os.environ.copy()
    env["PGPASSWORD"] = url.password or ""
    query = dict(url.query)
    sslmode = query.get("sslmode")
    if isinstance(sslmode, str) and sslmode:
        env["PGSSLMODE"] = sslmode
    sslrootcert = query.get("sslrootcert")
    if isinstance(sslrootcert, str) and sslrootcert:
        env["PGSSLROOTCERT"] = sslrootcert
    env["PGCONNECT_TIMEOUT"] = "15"
    return args, env


async def _run_command(args: list[str], env: dict[str, str], *, timeout: int = 900) -> None:
    try:
        process = await asyncio.create_subprocess_exec(
            *args, env=env, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await asyncio.wait_for(process.communicate(), timeout=timeout)
    except FileNotFoundError as exc:
        raise PostgresBackupError(f"Required PostgreSQL utility is unavailable: {exc.filename}.") from None
    except TimeoutError:
        raise PostgresBackupError("PostgreSQL backup utility timed out.") from None
    if process.returncode != 0:
        # Do not include command arguments or environment: both may contain private DB metadata.
        detail = stderr.decode("utf-8", errors="replace")[-1200:]
        raise PostgresBackupError(f"PostgreSQL backup utility failed (exit {process.returncode}): {detail}")


async def _refresh_drive_token(client: httpx.AsyncClient) -> str:
    response = await client.post(
        "https://oauth2.googleapis.com/token",
        data={
            "client_id": _required_env("GOOGLE_DRIVE_CLIENT_ID"),
            "client_secret": _required_env("GOOGLE_DRIVE_CLIENT_SECRET"),
            "refresh_token": _required_env("GOOGLE_DRIVE_REFRESH_TOKEN"),
            "grant_type": "refresh_token",
        },
    )
    if response.status_code != 200:
        raise PostgresBackupError("Google Drive OAuth token refresh failed; check the Drive OAuth settings.")
    payload = response.json()
    token = payload.get("access_token")
    if not isinstance(token, str) or not token:
        raise PostgresBackupError("Google Drive did not return an access token.")
    return token


async def _upload_encrypted_backup(
    client: httpx.AsyncClient, token: str, encrypted_path: Path, checksum: str, name: str,
) -> dict[str, str]:
    folder_id = os.getenv("GOOGLE_DRIVE_FOLDER_ID", "").strip()
    metadata = {
        "name": name,
        "mimeType": "application/octet-stream",
        "appProperties": {"sha256": checksum, "format": "fernet-pg-dump-v1"},
    }
    if folder_id:
        metadata["parents"] = [folder_id]
    with encrypted_path.open("rb") as stream:
        response = await client.post(
            f"{DRIVE_UPLOAD_API}/files",
            params={"uploadType": "multipart", "fields": "id,name,createdTime"},
            headers={"Authorization": f"Bearer {token}"},
            files={
                "metadata": (None, json.dumps(metadata, separators=(",", ":")), "application/json"),
                "file": (name, stream, "application/octet-stream"),
            },
        )
    if response.status_code not in {200, 201}:
        raise PostgresBackupError(f"Google Drive upload failed (HTTP {response.status_code}).")
    result = response.json()
    if not isinstance(result.get("id"), str):
        raise PostgresBackupError("Google Drive upload response did not include a file ID.")
    return {"id": result["id"], "name": result.get("name", name)}


async def _prune_drive_backups(client: httpx.AsyncClient, token: str) -> int:
    folder_id = os.getenv("GOOGLE_DRIVE_FOLDER_ID", "").strip()
    query = "trashed = false and name contains '" + BACKUP_PREFIX + "'"
    if folder_id:
        query = f"'{folder_id}' in parents and " + query
    files: list[dict[str, object]] = []
    page_token: str | None = None
    while True:
        params: dict[str, str | int] = {
            "q": query, "pageSize": 100, "orderBy": "createdTime desc",
            "fields": "files(id,name,createdTime,appProperties),nextPageToken",
        }
        if page_token:
            params["pageToken"] = page_token
        response = await client.get(
            f"{DRIVE_API}/files", params=params,
            headers={"Authorization": f"Bearer {token}"},
        )
        if response.status_code != 200:
            raise PostgresBackupError("Google Drive retention listing failed.")
        payload = response.json()
        page_files = payload.get("files", [])
        if not isinstance(page_files, list) or any(not isinstance(item, dict) for item in page_files):
            raise PostgresBackupError("Google Drive returned an invalid backup listing.")
        files.extend(page_files)
        page_token = payload.get("nextPageToken")
        if not isinstance(page_token, str) or not page_token:
            break
    stale = [item for item in files[RETENTION_COUNT:] if isinstance(item.get("id"), str)]
    deleted = 0
    for item in stale:
        result = await client.delete(
            f"{DRIVE_API}/files/{quote(item['id'], safe='')}",
            headers={"Authorization": f"Bearer {token}"},
        )
        if result.status_code not in {200, 204}:
            raise PostgresBackupError("Google Drive could not prune an expired backup.")
        deleted += 1
    return deleted


async def create_postgres_drive_backup(
    database_url: str | None = None,
    *,
    client: httpx.AsyncClient | None = None,
) -> dict[str, object]:
    """Dump, encrypt, restore-list-validate, upload, and enforce 14-copy retention."""
    raw_url = (database_url or os.getenv("DATABASE_URL", "")).strip()
    if not raw_url:
        raise PostgresBackupError("DATABASE_URL is missing.")
    if shutil.which("pg_dump") is None or shutil.which("pg_restore") is None:
        raise PostgresBackupError("PostgreSQL client tools (pg_dump and pg_restore) are not installed.")
    cipher = _fernet()
    own_client = client is None
    http = client or httpx.AsyncClient(timeout=httpx.Timeout(120.0, connect=20.0))
    try:
        with tempfile.TemporaryDirectory(prefix="calypsa-pg-backup-") as directory:
            root = Path(directory)
            dump_path = root / "database.dump"
            encrypted_path = root / "database.dump.fernet"
            args, env = _pg_dump_environment(raw_url)
            args[args.index("--file") + 1] = str(dump_path)
            await _run_command(args, env)
            if not dump_path.is_file() or dump_path.stat().st_size < 1:
                raise PostgresBackupError("pg_dump produced an empty backup.")
            if dump_path.stat().st_size > MAX_DUMP_BYTES:
                raise PostgresBackupError("Database dump exceeds the configured 512 MiB safety limit.")
            encrypted = cipher.encrypt(dump_path.read_bytes())
            encrypted_path.write_bytes(encrypted)
            encrypted_path.chmod(0o600)
            # Validate that the encrypted artifact decrypts and pg_restore can parse it.
            try:
                verified = cipher.decrypt(encrypted_path.read_bytes())
            except InvalidToken:
                raise PostgresBackupError("Encrypted backup failed its decryption check.") from None
            verified_path = root / "verify.dump"
            verified_path.write_bytes(verified)
            restore_env = os.environ.copy()
            await _run_command(["pg_restore", "--list", str(verified_path)], restore_env, timeout=120)
            checksum = hashlib.sha256(encrypted).hexdigest()
            name = f"{BACKUP_PREFIX}{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}.dump.fernet"
            token = await _refresh_drive_token(http)
            uploaded = await _upload_encrypted_backup(http, token, encrypted_path, checksum, name)
            deleted = await _prune_drive_backups(http, token)
            return {
                "status": "success",
                "file_id": uploaded["id"],
                "file_name": uploaded["name"],
                "sha256": checksum,
                "encrypted_bytes": len(encrypted),
                "retention_deleted": deleted,
            }
    finally:
        if own_client:
            await http.aclose()


async def postgres_backup_scheduler(stop_event: asyncio.Event) -> None:
    """Run once daily in the existing API process; disabled unless explicitly configured."""
    if not backup_configuration_ready():
        return
    interval = 24 * 60 * 60
    # Delay first run after process startup to avoid competing with deploy/migrations.
    while not stop_event.is_set():
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=interval)
            break
        except TimeoutError:
            pass
        try:
            result = await create_postgres_drive_backup()
            log.info(
                "Encrypted PostgreSQL backup uploaded: file_id=%s bytes=%s retention_deleted=%s",
                result["file_id"], result["encrypted_bytes"], result["retention_deleted"],
            )
        except Exception:
            log.exception("Scheduled encrypted PostgreSQL backup failed.")
