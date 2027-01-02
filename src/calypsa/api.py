"""FastAPI health and Discord OAuth surface for the Calypsa dashboard."""
from __future__ import annotations

import asyncio
import csv
import io
import json
import base64
import hashlib
import hmac
import ipaddress
import logging
import math
import os
import secrets
import unicodedata
from collections.abc import Mapping
from contextlib import asynccontextmanager, suppress
from datetime import UTC, datetime, timedelta
from typing import Any, Literal
from urllib.parse import parse_qsl, urlencode, urlsplit

import httpx
from fastapi import FastAPI, HTTPException, Query, Request, Response
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, StrictStr, field_validator
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse

from calypsa.automod import normalize_rule_value
from calypsa.config import _database_url
from calypsa.database import Database
from calypsa.dashboard_rate_limits import DashboardRateLimiter
from calypsa.dashboard_sessions import DashboardSessionError, DashboardSessionStore
from calypsa.linked_roles import discord_account_age_days, linked_role_metadata
from calypsa.models import (
    AuditLogEntry, AutoModRule, GuildAutoModSettings, GuildSecuritySettings, ModerationCase,
    GuildSettings, MemberRoleAssignment, RolePermission,
)
from calypsa.rbac import RBAC_PERMISSION_CATALOG, RBACService, Subject
from calypsa.dashboard_operations import register_dashboard_operations_routes
from calypsa.dashboard_extensions import register_dashboard_extension_routes

log = logging.getLogger(__name__)
# Keep application errors on the module logger; send privacy-safe operational diagnostics
# through Uvicorn's configured console logger so Railway captures them consistently.
diagnostic_log = logging.getLogger("uvicorn.error")
log.setLevel(logging.INFO)


class DashboardOAuthRefreshInvalid(RuntimeError):
    """Raised when Discord has permanently invalidated a stored refresh token."""
STATE_COOKIE = "calypsa_oauth_state"
STATE_VERIFIER_COOKIE = "calypsa_oauth_verifier"
LINKED_ROLE_STATE_COOKIE = "calypsa_linked_role_state"
SESSION_COOKIE = "calypsa_session"
SESSION_MAX_AGE = 30 * 24 * 60 * 60
STATE_MAX_AGE = 600
AUTH_COOKIE_VALUE_LIMITS = {
    SESSION_COOKIE: 128,
    STATE_COOKIE: 128,
    STATE_VERIFIER_COOKIE: 1024,
    LINKED_ROLE_STATE_COOKIE: 1024,
}
SESSION_CLEANUP_INTERVAL_SECONDS = 6 * 60 * 60
MAX_POSTGRES_INTEGER = 2_147_483_647
MAX_POSTGRES_BIGINT = 9_223_372_036_854_775_807
MAX_DASHBOARD_REQUEST_BODY_BYTES = 64 * 1024
MAX_DASHBOARD_QUERY_STRING_BYTES = 4 * 1024

class _InvalidJSONBody(ValueError):
    """Raised for duplicate object members or non-standard JSON constants."""


def _unique_json_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise _InvalidJSONBody("Duplicate JSON object member.")
        result[key] = value
    return result


def _reject_nonstandard_json_constant(value: str) -> None:
    raise _InvalidJSONBody("Non-standard JSON numeric constant.")


def _bounded_json_integer(value: str) -> int:
    digits = value[1:] if value.startswith("-") else value
    if len(digits) > 20:
        raise _InvalidJSONBody("JSON integer exceeds the supported digit limit.")
    return int(value)


def _finite_json_float(value: str) -> float:
    parsed = float(value)
    if not math.isfinite(parsed):
        raise _InvalidJSONBody("JSON number is outside the supported finite range.")
    return parsed


def _validate_json_unicode_scalars(value: Any) -> None:
    pending = [value]
    while pending:
        item = pending.pop()
        if isinstance(item, str):
            if any(0xD800 <= ord(character) <= 0xDFFF for character in item):
                raise _InvalidJSONBody("JSON string contains an unpaired surrogate.")
        elif isinstance(item, dict):
            for key, child in item.items():
                pending.append(key)
                pending.append(child)
        elif isinstance(item, list):
            pending.extend(item)


MAX_DISCORD_OAUTH_RESPONSE_BYTES = 64 * 1024
MAX_DISCORD_GUILD_LIST_RESPONSE_BYTES = 2 * 1024 * 1024
DASHBOARD_GUILD_CACHE_TTL_SECONDS = 60.0
DASHBOARD_GUILD_CACHE_STALE_SECONDS = 120.0
DASHBOARD_GUILD_CACHE_MAX_ENTRIES = 1000

DASHBOARD_GUILD_RATE_LIMIT_MAX_ENTRIES = DASHBOARD_GUILD_CACHE_MAX_ENTRIES


def _prune_dashboard_guild_state(
    *,
    guild_cache: dict[str, tuple[float, Any]],
    guild_cache_locks: dict[str, asyncio.Lock],
    guild_rate_limits: dict[str, float],
    now: float,
) -> None:
    """Prune expired per-session guild state and bound rate-limit metadata."""
    stale_before = now - DASHBOARD_GUILD_CACHE_STALE_SECONDS
    for key, (entry_time, _entry) in list(guild_cache.items()):
        if entry_time < stale_before:
            guild_cache.pop(key, None)

    for key, retry_deadline in list(guild_rate_limits.items()):
        if retry_deadline <= now:
            guild_rate_limits.pop(key, None)

    # When many distinct sessions are simultaneously rate-limited, retain the
    # cooldowns with the most time remaining and discard the soonest-expiring
    # entries first. Discord remains the authoritative rate-limit enforcer.
    excess = len(guild_rate_limits) - DASHBOARD_GUILD_RATE_LIMIT_MAX_ENTRIES
    if excess > 0:
        earliest = sorted(guild_rate_limits, key=guild_rate_limits.__getitem__)[:excess]
        for key in earliest:
            guild_rate_limits.pop(key, None)

    for key, lock in list(guild_cache_locks.items()):
        if (
            key not in guild_cache
            and key not in guild_rate_limits
            and not lock.locked()
            and not getattr(lock, "_waiters", None)
        ):
            guild_cache_locks.pop(key, None)



async def _read_bounded_discord_json(
    response: httpx.Response,
    *,
    require_success: bool = True,
    max_bytes: int = MAX_DISCORD_OAUTH_RESPONSE_BYTES,
) -> Any:
    """Read a standards-compliant identity-encoded Discord JSON response with a byte cap."""
    if (
        isinstance(max_bytes, bool)
        or not isinstance(max_bytes, int)
        or max_bytes < 1
    ):
        raise ValueError("Discord response size limit must be a positive integer.")
    if require_success:
        response.raise_for_status()
    content_encoding = response.headers.get("Content-Encoding", "identity").strip().lower()
    if content_encoding not in ("", "identity"):
        raise ValueError("Compressed Discord responses are not accepted.")
    content_length = response.headers.get("Content-Length")
    if content_length is not None:
        if (
            not content_length.isascii()
            or not content_length.isdecimal()
            or len(content_length) > 20
        ):
            raise ValueError("Discord response Content-Length is invalid.")
        if int(content_length) > max_bytes:
            raise ValueError("Discord response exceeds the accepted size limit.")
    body = bytearray()
    async for chunk in response.aiter_bytes(chunk_size=16 * 1024):
        if len(body) + len(chunk) > max_bytes:
            raise ValueError("Discord response exceeds the accepted size limit.")
        body.extend(chunk)
    try:
        text = body.decode("utf-8", errors="strict")
        payload = json.loads(
            text,
            object_pairs_hook=_unique_json_object,
            parse_constant=_reject_nonstandard_json_constant,
            parse_int=_bounded_json_integer,
            parse_float=_finite_json_float,
        )
        _validate_json_unicode_scalars(payload)
        return payload
    except (UnicodeDecodeError, ValueError, RecursionError) as exc:
        raise ValueError("Discord returned invalid JSON.") from exc


MAX_DASHBOARD_PATH_BYTES = 2 * 1024
MAX_DASHBOARD_HEADER_BYTES = 16 * 1024
MAX_DASHBOARD_HEADER_COUNT = 64
MAX_DASHBOARD_BODY_READ_SECONDS = 30.0


DEFAULT_DISCORD_RETRY_AFTER_SECONDS = 5
MAX_DISCORD_RETRY_AFTER_SECONDS = 60


def _safe_discord_retry_after(value: str | None) -> str:
    if not isinstance(value, str):
        return str(DEFAULT_DISCORD_RETRY_AFTER_SECONDS)
    try:
        seconds = float(value)
    except (OverflowError, ValueError):
        return str(DEFAULT_DISCORD_RETRY_AFTER_SECONDS)
    if not math.isfinite(seconds) or seconds < 0:
        return str(DEFAULT_DISCORD_RETRY_AFTER_SECONDS)
    return str(max(1, min(MAX_DISCORD_RETRY_AFTER_SECONDS, math.ceil(seconds))))


def _is_valid_dashboard_hostname(hostname: str, *, allow_single_label: bool = False) -> bool:
    """Validate an ASCII DNS hostname or an IP literal without parser normalization."""
    try:
        ipaddress.ip_address(hostname)
        return True
    except ValueError:
        pass
    if hostname == "localhost":
        return True
    labels = hostname.split(".")
    return (
        len(hostname) <= 253
        and (allow_single_label or len(labels) >= 2)
        and not labels[-1].isdigit()
        and all(
            1 <= len(label) <= 63
            and label[0].isalnum()
            and label[-1].isalnum()
            and all(character.isascii() and (character.isalnum() or character == "-") for character in label)
            for label in labels
        )
    )


def _validated_oauth_redirect_uri(
    value: str, *, expected_path: str = "/auth/discord/callback",
) -> tuple[Any | None, str | None]:
    """Return the parsed callback URI only when its raw value is canonical."""
    if (
        not isinstance(value, str)
        or not value
        or value != value.strip()
        or any(character.isspace() or ord(character) < 33 or ord(character) == 127 for character in value)
    ):
        return None, "invalid"
    try:
        parsed = urlsplit(value)
        port = parsed.port
    except ValueError:
        return None, "invalid"

    scheme = parsed.scheme.casefold()
    hostname = parsed.hostname.casefold() if parsed.hostname else ""
    local_http = scheme == "http" and hostname in {"localhost", "127.0.0.1"}
    if scheme != "https" and not local_http:
        return None, "https"

    try:
        value.encode("ascii")
    except UnicodeEncodeError:
        return None, "invalid"

    valid_hostname = _is_valid_dashboard_hostname(hostname)
    invalid = (
        not hostname
        or not valid_hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.path != expected_path
        or bool(parsed.query)
        or bool(parsed.fragment)
        or "?" in value
        or "#" in value
        or port == 0
        or not parsed.netloc
        or "%" in parsed.netloc
        or "\\" in parsed.netloc
        or "," in parsed.netloc
    )
    if invalid:
        return None, "invalid"
    return parsed, None


class DashboardRequestLimitsMiddleware:
    """Bound request headers, query strings and bodies before route parsing."""

    def __init__(
        self,
        app: Any,
        *,
        max_body_bytes: int = MAX_DASHBOARD_REQUEST_BODY_BYTES,
        max_header_bytes: int = MAX_DASHBOARD_HEADER_BYTES,
        max_header_count: int = MAX_DASHBOARD_HEADER_COUNT,
        body_read_timeout_seconds: float = MAX_DASHBOARD_BODY_READ_SECONDS,
    ) -> None:
        for name, value in (
            ("body", max_body_bytes),
            ("header bytes", max_header_bytes),
            ("header count", max_header_count),
        ):
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise ValueError(f"Dashboard request {name} limit must be a positive integer.")
        if (
            isinstance(body_read_timeout_seconds, bool)
            or not isinstance(body_read_timeout_seconds, (int, float))
            or not 0 < body_read_timeout_seconds <= 300
        ):
            raise ValueError("Dashboard request body read timeout must be between 0 and 300 seconds.")
        self.app = app
        self.max_body_bytes = max_body_bytes
        self.max_header_bytes = max_header_bytes
        self.max_header_count = max_header_count
        self.body_read_timeout_seconds = float(body_read_timeout_seconds)

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        path = scope.get("path", "")
        is_dashboard_private = (
            path == "/auth" or path.startswith("/auth/")
            or path == "/api/v1" or path.startswith("/api/v1/")
        )
        if not is_dashboard_private:
            await self.app(scope, receive, send)
            return

        raw_path = scope.get("raw_path")
        path_bytes = len(raw_path) if isinstance(raw_path, bytes) else len(path.encode("utf-8"))
        async def reject(status_code: int, detail: str) -> None:
            response = JSONResponse(status_code=status_code, content={"detail": detail})
            response.headers["Cache-Control"] = "no-store"
            response.headers["Pragma"] = "no-cache"
            response.headers["X-Content-Type-Options"] = "nosniff"
            response.headers["Referrer-Policy"] = "no-referrer"
            response.headers["X-Frame-Options"] = "DENY"
            await response(scope, receive, send)

        headers = scope.get("headers", ())
        if len(headers) > self.max_header_count:
            await reject(431, "Request headers are too large.")
            return
        allowed_name_bytes = frozenset(
            b"!#$%&'*+-.^_`|~0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"
        )
        for name, value in headers:
            if not name or any(byte not in allowed_name_bytes for byte in name):
                await reject(400, "Invalid request header.")
                return
            if any((byte < 32 and byte != 9) or byte == 127 for byte in value):
                await reject(400, "Invalid request header.")
                return
        host_headers = [
            value for name, value in headers if name.lower() == b"host"
        ]
        if len(host_headers) > 1:
            await reject(400, "Ambiguous Host header.")
            return
        if not host_headers:
            await reject(400, "Host header is required.")
            return
        if host_headers:
            try:
                host_value = host_headers[0].decode("ascii")
                parsed_host = urlsplit(f"//{host_value}")
                host_port = parsed_host.port
                invalid_host = (
                    not host_value
                    or not parsed_host.hostname
                    or not _is_valid_dashboard_hostname(parsed_host.hostname.casefold(), allow_single_label=True)
                    or parsed_host.username is not None
                    or parsed_host.password is not None
                    or parsed_host.path != ""
                    or parsed_host.query
                    or parsed_host.fragment
                    or host_value.endswith(":")
                    or host_port == 0
                    or "," in host_value
                    or "%" in host_value
                    or "\\" in host_value
                    or any(character.isspace() or ord(character) < 33 or ord(character) == 127
                           for character in host_value)
                )
            except (UnicodeDecodeError, ValueError):
                invalid_host = True
            if invalid_host:
                await reject(400, "Invalid Host header.")
                return
        header_bytes = sum(len(name) + len(value) + 4 for name, value in headers)
        if header_bytes > self.max_header_bytes:
            await reject(431, "Request headers are too large.")
            return

        if path_bytes > MAX_DASHBOARD_PATH_BYTES:
            await reject(414, "Request URI is too long.")
            return

        try:
            canonical_path = path.encode("ascii")
        except UnicodeEncodeError:
            await reject(400, "Non-canonical request path.")
            return
        raw_path_bytes = raw_path if isinstance(raw_path, bytes) else canonical_path
        if (
            raw_path_bytes != canonical_path
            or b"%" in raw_path_bytes
            or b"\\" in raw_path_bytes
            or path.endswith("/")
            or "//" in path
            or any(segment in {".", ".."} for segment in path.split("/")[1:])
        ):
            await reject(400, "Non-canonical request path.")
            return

        query_string = scope.get("query_string", b"")
        if len(query_string) > MAX_DASHBOARD_QUERY_STRING_BYTES:
            await reject(414, "Request URI is too long.")
            return
        if is_dashboard_private and query_string:
            query_fields = query_string.split(b"&")
            if any(not field or b"=" not in field for field in query_fields):
                await reject(400, "Invalid query string.")
                return
        if is_dashboard_private:
            hex_bytes = frozenset(b"0123456789abcdefABCDEF")
            for index, byte in enumerate(query_string):
                if byte == 37 and (
                    index + 2 >= len(query_string)
                    or query_string[index + 1] not in hex_bytes
                    or query_string[index + 2] not in hex_bytes
                ):
                    await reject(400, "Invalid query string.")
                    return
            try:
                query_pairs = parse_qsl(
                    query_string.decode("ascii"),
                    keep_blank_values=True,
                    encoding="utf-8",
                    errors="strict",
                    max_num_fields=64,
                )
            except (UnicodeDecodeError, ValueError):
                await reject(400, "Invalid query string.")
                return
            query_names: set[str] = set()
            for name, value in query_pairs:
                if (
                    not name.strip()
                    or not name.isascii()
                    or any(character.isspace() for character in name)
                    or any(
                        ord(character) < 32 or 0x7F <= ord(character) <= 0x9F
                        for character in name + value
                    )
                ):
                    await reject(400, "Invalid query string.")
                    return
                if name in query_names:
                    if path in {"/auth/discord/callback", "/auth/linked-role/callback"} and name in {"code", "state", "error", "iss"}:
                        # The OAuth callback middleware converts duplicate security
                        # parameters into the generic invalid-state redirect.
                        continue
                    await reject(400, "Duplicate query parameter.")
                    return
                query_names.add(name)

        request_headers = scope.get("headers", ())
        content_types = [
            value for name, value in request_headers if name.lower() == b"content-type"
        ]
        content_encodings = [
            value for name, value in request_headers if name.lower() == b"content-encoding"
        ]
        content_lengths = [
            value for name, value in request_headers if name.lower() == b"content-length"
        ]
        transfer_encodings = [
            value for name, value in request_headers if name.lower() == b"transfer-encoding"
        ]

        if len(content_types) > 1 or len(content_encodings) > 1:
            await reject(400, "Ambiguous request content metadata.")
            return
        if content_encodings:
            try:
                encoding = content_encodings[0].decode("ascii").strip().casefold()
            except UnicodeDecodeError:
                await reject(400, "Invalid request content metadata.")
                return
            if not encoding:
                await reject(400, "Invalid request content metadata.")
                return
            if encoding != "identity":
                await reject(415, "Request content encoding is not supported.")
                return

        if len(content_lengths) > 1:
            await reject(400, "Invalid request body length.")
            return
        if len(transfer_encodings) > 1:
            await reject(400, "Invalid request body framing.")
            return
        if content_lengths and transfer_encodings:
            await reject(400, "Invalid request body framing.")
            return
        if transfer_encodings:
            try:
                transfer_encoding = transfer_encodings[0].decode("ascii").strip(" " + chr(9)).casefold()
            except UnicodeDecodeError:
                await reject(400, "Invalid request body framing.")
                return
            if transfer_encoding != "chunked" or scope.get("http_version") != "1.1":
                await reject(400, "Invalid request body framing.")
                return

        declared_length: int | None = None
        if content_lengths:
            try:
                raw_length = content_lengths[0].decode("ascii").strip()
            except UnicodeDecodeError:
                await reject(400, "Invalid request body length.")
                return
            if not raw_length or not raw_length.isascii() or not raw_length.isdigit():
                await reject(400, "Invalid request body length.")
                return
            normalized_length = raw_length.lstrip("0") or "0"
            if len(normalized_length) > len(str(self.max_body_bytes)):
                await reject(413, "Request body is too large.")
                return
            declared_length = int(normalized_length)
            if declared_length > self.max_body_bytes:
                await reject(413, "Request body is too large.")
                return

        body = bytearray()
        body_too_large = False
        try:
            async with asyncio.timeout(self.body_read_timeout_seconds):
                while True:
                    message = await receive()
                    if message["type"] == "http.disconnect":
                        return
                    if message["type"] != "http.request":
                        continue
                    chunk = message.get("body", b"")
                    if len(body) + len(chunk) > self.max_body_bytes:
                        body_too_large = True
                        break
                    body.extend(chunk)
                    if not message.get("more_body", False):
                        break
        except TimeoutError:
            await reject(408, "Request body timed out.")
            return

        if body_too_large:
            await reject(413, "Request body is too large.")
            return

        if declared_length is not None and declared_length != len(body):
            await reject(400, "Invalid request body length.")
            return

        if body and str(scope.get("method", "")).upper() in {"GET", "HEAD", "OPTIONS"}:
            await reject(400, "Request body is not allowed for this method.")
            return

        if body:
            if not content_types:
                await reject(415, "Request body must use a JSON content type.")
                return
            try:
                raw_content_type = content_types[0].decode("ascii")
            except UnicodeDecodeError:
                await reject(400, "Invalid request content metadata.")
                return
            content_type_parts = raw_content_type.split(";")
            media_type = content_type_parts[0].strip(" " + chr(9)).casefold()
            if media_type.count("/") != 1:
                await reject(400, "Invalid request content metadata.")
                return
            major_type, subtype = media_type.split("/", 1)
            token_characters = "!#$%&'*+-.^_\u0060|~"

            def is_http_token(value: str) -> bool:
                return bool(value) and all(
                    character.isascii()
                    and (character.isalnum() or character in token_characters)
                    for character in value
                )

            if not is_http_token(major_type) or not is_http_token(subtype):
                await reject(400, "Invalid request content metadata.")
                return
            is_json_media_type = (
                major_type == "application"
                and (subtype == "json" or subtype.endswith("+json"))
            )
            if not is_json_media_type:
                await reject(415, "Request body must use a JSON content type.")
                return

            seen_content_type_parameters: set[str] = set()
            for parameter in content_type_parts[1:]:
                parameter = parameter.strip(" " + chr(9))
                name, separator, value = parameter.partition("=")
                parameter_name = name.strip(" " + chr(9)).casefold()
                raw_parameter_value = value.strip(" " + chr(9))
                if (
                    not separator
                    or value.count("=") != 0
                    or not is_http_token(parameter_name)
                    or parameter_name != "charset"
                    or parameter_name in seen_content_type_parameters
                    or not raw_parameter_value
                ):
                    await reject(400, "Invalid request content metadata.")
                    return
                if raw_parameter_value.startswith('"'):
                    if (
                        len(raw_parameter_value) < 2
                        or not raw_parameter_value.endswith('"')
                        or '"' in raw_parameter_value[1:-1]
                    ):
                        await reject(400, "Invalid request content metadata.")
                        return
                    parameter_value = raw_parameter_value[1:-1]
                    if not parameter_value or any(
                        not character.isascii() or ord(character) < 32 or ord(character) == 127
                        for character in parameter_value
                    ):
                        await reject(400, "Invalid request content metadata.")
                        return
                else:
                    if not is_http_token(raw_parameter_value):
                        await reject(400, "Invalid request content metadata.")
                        return
                    parameter_value = raw_parameter_value
                if parameter_value.casefold() != "utf-8":
                    await reject(415, "Request body must use UTF-8 JSON.")
                    return
                seen_content_type_parameters.add(parameter_name)

        if body:
            try:
                body_text = body.decode("utf-8", errors="strict")
            except UnicodeDecodeError:
                await reject(400, "Request body must be UTF-8 JSON.")
                return
            try:
                parsed_body = json.loads(
                    body_text,
                    object_pairs_hook=_unique_json_object,
                    parse_constant=_reject_nonstandard_json_constant,
                    parse_int=_bounded_json_integer,
                    parse_float=_finite_json_float,
                )
                _validate_json_unicode_scalars(parsed_body)
            except _InvalidJSONBody:
                await reject(400, "Invalid JSON request body.")
                return
            except json.JSONDecodeError:
                # Preserve FastAPI/Pydantic's normal validation response for
                # malformed JSON syntax; this pass only enforces unambiguous,
                # standards-compliant JSON values before routing.
                pass
            except (RecursionError, ValueError):
                await reject(400, "Invalid JSON request body.")
                return

        body_sent = False

        async def replay_receive() -> dict[str, Any]:
            nonlocal body_sent
            if not body_sent:
                body_sent = True
                return {"type": "http.request", "body": bytes(body), "more_body": False}
            return await receive()

        await self.app(scope, replay_receive, send)
DISCORD_AUTHORIZE_URL = "https://discord.com/oauth2/authorize"
DISCORD_TOKEN_URL = "https://discord.com/api/oauth2/token"
DISCORD_USER_URL = "https://discord.com/api/users/@me"
DISCORD_GUILDS_URL = "https://discord.com/api/users/@me/guilds"


class GuildSettingsUpdate(BaseModel):
    enabled: StrictBool


class RBACRoleCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: StrictStr = Field(min_length=1, max_length=50)
    priority: StrictInt = Field(ge=0, le=1000)


class RBACPermissionUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    permission: StrictStr = Field(min_length=1, max_length=100)
    enabled: StrictBool


class AutoModSettingsUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: StrictBool
    spam_threshold: StrictInt = Field(ge=2, le=20)
    spam_window_seconds: StrictInt = Field(ge=1, le=60)
    mention_limit: StrictInt = Field(ge=1, le=50)
    emoji_limit: StrictInt = Field(ge=1, le=50)
    max_attachments: StrictInt = Field(ge=0, le=20)
    block_links: StrictBool
    block_invites: StrictBool


class AutoModRuleEnabledUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: StrictBool


class AutoModRuleCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rule_type: Literal["keyword", "domain"]
    value: StrictStr = Field(min_length=1, max_length=253)

    @field_validator("value")
    @classmethod
    def validate_rule_value(cls, value: str, info: Any) -> str:
        rule_type = info.data.get("rule_type")
        if rule_type not in {"keyword", "domain"}:
            return value
        return normalize_rule_value(rule_type, value)


class SecuritySettingsUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    raid_enabled: StrictBool
    raid_join_threshold: StrictInt = Field(ge=2, le=50)
    raid_window_seconds: StrictInt = Field(ge=5, le=120)
    anti_nuke_enabled: StrictBool
    nuke_action_threshold: StrictInt = Field(ge=2, le=20)
    nuke_window_seconds: StrictInt = Field(ge=5, le=120)
    honeypot_channel_id: StrictStr | None = None
    alert_channel_id: StrictStr | None = None

    @field_validator("honeypot_channel_id", "alert_channel_id")
    @classmethod
    def validate_channel_snowflake(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if (
            not value.isascii()
            or not value.isdecimal()
            or len(value) > 19
            or not 1 <= int(value) <= MAX_POSTGRES_BIGINT
        ):
            raise ValueError("Channel IDs must be positive ASCII Discord snowflake strings.")
        return value


_SENSITIVE_AUDIT_KEY_FRAGMENTS = (
    "token", "secret", "password", "authorization", "session",
    "cookie", "credential", "apikey", "privatekey", "webhook",
    "bearer", "jwt", "signingkey", "accesskey", "refreshkey",
    "signature", "csrf", "otp", "mfacode", "verificationcode", "onetimecode",
)



def _safe_csv_cell(value: object) -> str:
    """Prevent spreadsheet formula execution in exported untrusted audit values."""
    text = "" if value is None else str(value)
    if not text:
        return text
    # CSV response bodies are UTF-8; replace lone surrogate code points so
    # malformed external audit data cannot make the entire export fail.
    text = text.encode("utf-8", errors="replace").decode("utf-8")
    index = 0
    while index < len(text):
        character = text[index]
        if character.isspace() or unicodedata.category(character) in {"Cc", "Cf"}:
            index += 1
            continue
        break
    normalized_probe = unicodedata.normalize("NFKC", text[index:])
    if (
        unicodedata.category(text[0]) in {"Cc", "Cf"}
        or normalized_probe.startswith(("=", "+", "-", "@"))
    ):
        return "'" + text
    return text


def _safe_audit_details(value: Any) -> dict[str, object]:
    def clean(item: Any, key: str = "", depth: int = 0) -> Any:
        normalized_key = "".join(character for character in key.casefold() if character.isalnum())
        if any(fragment in normalized_key for fragment in _SENSITIVE_AUDIT_KEY_FRAGMENTS):
            return "[REDACTED]"
        if isinstance(item, (dict, list)) and depth >= 6:
            return "[TRUNCATED]"
        if isinstance(item, dict):
            return {
                str(child_key)[:100]: clean(child_value, str(child_key), depth + 1)
                for child_key, child_value in list(item.items())[:30]
            }
        if isinstance(item, list):
            return [clean(child, depth=depth + 1) for child in item[:20]]
        if isinstance(item, str):
            return item[:500]
        if item is None or isinstance(item, (bool, int, float)):
            return item
        return str(item)[:500]

    cleaned = clean(value if isinstance(value, dict) else {})
    return cleaned if isinstance(cleaned, dict) else {}


SESSION_CLEANUP_MAX_BATCHES_PER_CYCLE = 5
SESSION_CLEANUP_RETRY_DELAY_SECONDS = 300


async def _dashboard_session_cleanup_loop(store: DashboardSessionStore) -> None:
    while True:
        cycle_failed = False
        for _ in range(SESSION_CLEANUP_MAX_BATCHES_PER_CYCLE):
            try:
                pruned = await store.prune(batch_size=500)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("Dashboard session retention cleanup failed; it will retry in five minutes.")
                cycle_failed = True
                break
            if pruned < 500:
                break
            # Yield between full batches so API requests and shutdown can proceed.
            await asyncio.sleep(0)
        await asyncio.sleep(
            SESSION_CLEANUP_RETRY_DELAY_SECONDS if cycle_failed
            else SESSION_CLEANUP_INTERVAL_SECONDS
        )


def create_app(
    *,
    database_url: str | None = None,
    database_factory: Any = Database,
    oauth_client_id: str | None = None,
    oauth_client_secret: str | None = None,
    oauth_redirect_uri: str | None = None,
    linked_role_redirect_uri: str | None = None,
    session_secret: str | None = None,
    oauth_transport: httpx.AsyncBaseTransport | None = None,
    session_store_factory: Any = DashboardSessionStore,
    rbac_checker: Any = None,
    rate_limiter: DashboardRateLimiter | None = None,
    discord_bot_token: str | None = None,
    discord_api_base_url: str = "https://discord.com/api/v10",
    trust_railway_real_ip: bool | None = None,
) -> FastAPI:
    """Create an API application with isolated database and auth lifecycles."""
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        raw_url = (database_url if database_url is not None else os.getenv("DATABASE_URL", "")).strip()
        normalized_url = _database_url(raw_url) if raw_url else None
        db = database_factory(normalized_url) if normalized_url else None
        app.state.database = db
        configured_secret = (
            session_secret if session_secret is not None
            else os.getenv("DASHBOARD_SESSION_SECRET", "")
        ).strip()
        app.state.dashboard_session_store = (
            session_store_factory(db.sessions, configured_secret)
            if db is not None and len(configured_secret) >= 32 else None
        )
        cleanup_task = None
        if app.state.dashboard_session_store is not None:
            try:
                await app.state.dashboard_session_store.prune(batch_size=500)
            except Exception:
                log.exception("Initial dashboard session retention cleanup failed; background cleanup will retry.")
            cleanup_task = asyncio.create_task(
                _dashboard_session_cleanup_loop(app.state.dashboard_session_store),
                name="calypsa-dashboard-session-retention",
            )
        app.state.dashboard_session_cleanup_task = cleanup_task
        try:
            yield
        finally:
            if cleanup_task is not None:
                cleanup_task.cancel()
                with suppress(asyncio.CancelledError):
                    await cleanup_task
            if db is not None:
                await db.dispose()

    app = FastAPI(
        title="Calypsa API",
        version="0.1.0",
        description="Health and operational API for the Calypsa Discord management platform.",
        lifespan=lifespan,
    )

    # The extension panel calls several protected routes concurrently. Share one
    # short-lived OAuth guild lookup per session and coalesce those requests.
    app.state.dashboard_guild_cache = {}
    app.state.dashboard_guild_cache_locks = {}
    app.state.dashboard_guild_rate_limits = {}

    @app.middleware("http")
    async def prevent_dashboard_api_caching(request: Request, call_next):
        path = request.url.path
        is_private = any(
            path == prefix or path.startswith(f"{prefix}/")
            for prefix in ("/api/v1", "/auth")
        )
        if path in {"/auth/discord/callback", "/auth/linked-role/callback"}:
            callback_parameter_limits = {"code": 2048, "state": 128, "error": 128, "iss": 128}
            callback_counts: dict[str, int] = {}
            oversized_callback_parameter = False
            for name, value in request.query_params.multi_items():
                if name in callback_parameter_limits:
                    callback_counts[name] = callback_counts.get(name, 0) + 1
                    oversized_callback_parameter = oversized_callback_parameter or (
                        len(value) > callback_parameter_limits[name]
                    )
            ambiguous_callback = any(count > 1 for count in callback_counts.values())
            if ambiguous_callback or oversized_callback_parameter:
                secure = session_cookie_secure(request)
                response = RedirectResponse("/?auth_error=invalid_state", status_code=303)
                if path == "/auth/linked-role/callback":
                    response.delete_cookie(
                        LINKED_ROLE_STATE_COOKIE, path="/auth/linked-role",
                        secure=secure, httponly=True, samesite="lax",
                    )
                else:
                    clear_state_cookie(response, secure)
                response.headers["Cache-Control"] = "no-store"
                response.headers["Pragma"] = "no-cache"
                response.headers["X-Content-Type-Options"] = "nosniff"
                response.headers["Referrer-Policy"] = "no-referrer"
                response.headers["X-Frame-Options"] = "DENY"
                return response

        if path == "/auth" or path.startswith("/auth/") or path == "/api/v1" or path.startswith("/api/v1/"):
            # Authentication cookies are bearer credentials. Duplicate cookie
            # names are ambiguous because clients and intermediaries may choose
            # different values from the same request.
            cookie_counts: dict[str, int] = {}
            oversized_auth_cookie = False
            for cookie_header in request.headers.getlist("cookie"):
                for item in cookie_header.split(";"):
                    name, separator, value = item.strip().partition("=")
                    if separator and name in AUTH_COOKIE_VALUE_LIMITS:
                        cookie_counts[name] = cookie_counts.get(name, 0) + 1
                        oversized_auth_cookie = oversized_auth_cookie or (
                            len(value) > AUTH_COOKIE_VALUE_LIMITS[name]
                        )
            ambiguous_auth_cookie = any(count > 1 for count in cookie_counts.values())
            if ambiguous_auth_cookie or oversized_auth_cookie:
                detail = (
                    "Ambiguous authentication cookie."
                    if ambiguous_auth_cookie else "Invalid authentication cookie."
                )
                response = JSONResponse(status_code=400, content={"detail": detail})
                response.headers["Cache-Control"] = "no-store"
                response.headers["Pragma"] = "no-cache"
                response.headers["X-Content-Type-Options"] = "nosniff"
                response.headers["Referrer-Policy"] = "no-referrer"
                response.headers["X-Frame-Options"] = "DENY"
                return response

        if path == "/api/v1" or path.startswith("/api/v1/"):
            try:
                await enforce_dashboard_rate_limit(
                    request, "dashboard-api", limit=120, window_seconds=60,
                )
            except HTTPException as exc:
                response = JSONResponse(
                    status_code=exc.status_code,
                    content={"detail": exc.detail},
                    headers=exc.headers,
                )
                response.headers["Cache-Control"] = "no-store"
                response.headers["Pragma"] = "no-cache"
                response.headers["X-Content-Type-Options"] = "nosniff"
                response.headers["Referrer-Policy"] = "no-referrer"
                response.headers["X-Frame-Options"] = "DENY"
                return response

        if path == "/auth/logout":
            try:
                await enforce_dashboard_rate_limit(
                    request, "auth-logout", limit=10, window_seconds=60,
                )
            except HTTPException as exc:
                response = JSONResponse(
                    status_code=exc.status_code,
                    content={"detail": exc.detail},
                    headers=exc.headers,
                )
                response.headers["Cache-Control"] = "no-store"
                response.headers["Pragma"] = "no-cache"
                response.headers["X-Content-Type-Options"] = "nosniff"
                response.headers["Referrer-Policy"] = "no-referrer"
                response.headers["X-Frame-Options"] = "DENY"
                return response

        is_mutation = request.method.upper() in {"POST", "PUT", "PATCH", "DELETE"}
        is_cookie_authenticated_mutation = (
            is_mutation
            and (
                path == "/auth/logout"
                or path == "/api/v1"
                or path.startswith("/api/v1/")
            )
        )

        if is_cookie_authenticated_mutation:
            origins = request.headers.getlist("origin")
            hosts = request.headers.getlist("host")
            origin = origins[0] if len(origins) == 1 else None
            fetch_sites = request.headers.getlist("sec-fetch-site")
            fetch_site = fetch_sites[0].strip().casefold() if len(fetch_sites) == 1 else ""
            # The API may sit behind a private reverse proxy that terminates
            # public HTTPS. Do not trust arbitrary forwarded headers from private
            # callers; use the configured OAuth callback origin as the canonical
            # browser origin when available.
            configured_redirect = (
                oauth_redirect_uri if oauth_redirect_uri is not None
                else os.getenv("DASHBOARD_OAUTH_REDIRECT_URI", "")
            )
            try:
                request_url = urlsplit(str(request.url))
                if configured_redirect:
                    expected_url, _redirect_error = _validated_oauth_redirect_uri(configured_redirect)
                else:
                    expected_url = request_url
                if expected_url is None:
                    expected = None
                else:
                    scheme = expected_url.scheme.casefold()
                    host = expected_url.hostname.casefold() if expected_url.hostname else ""
                    port = expected_url.port
                    if port == (443 if scheme == "https" else 80):
                        port = None
                    expected = (scheme, host, port) if scheme in {"http", "https"} and host else None

                request_host = request_url.hostname.casefold() if request_url.hostname else ""
                request_port = request_url.port
                if request_port == (443 if request_url.scheme.casefold() == "https" else 80):
                    request_port = None
                request_host_mismatch = (
                    expected is None
                    or request_host != expected[1]
                    or request_port != expected[2]
                )
            except ValueError:
                expected = None
                request_host_mismatch = True

            origin_mismatch = len(origins) > 1 or len(hosts) != 1 or expected is None or request_host_mismatch
            if origin is not None:
                try:
                    parsed_origin = urlsplit(origin)
                    if (
                        parsed_origin.scheme.casefold() not in {"http", "https"}
                        or not parsed_origin.hostname
                        or parsed_origin.username is not None
                        or parsed_origin.password is not None
                        or parsed_origin.path not in {"", "/"}
                        or parsed_origin.query
                        or parsed_origin.fragment
                    ):
                        origin_mismatch = True
                    else:
                        origin_scheme = parsed_origin.scheme.casefold()
                        origin_port = parsed_origin.port
                        if origin_port == (443 if origin_scheme == "https" else 80):
                            origin_port = None
                        supplied = (origin_scheme, parsed_origin.hostname.casefold(), origin_port)
                        origin_mismatch = origin_mismatch or supplied != expected
                except ValueError:
                    origin_mismatch = True

            # Same-site sibling subdomains are not trusted as same-origin.
            fetch_metadata_mismatch = len(fetch_sites) > 1 or fetch_site == "cross-site" or (
                fetch_site == "same-site" and origin is None
            )
            if origin_mismatch or fetch_metadata_mismatch:
                response = JSONResponse(
                    status_code=403,
                    content={"detail": "Cross-origin request blocked."},
                )
                response.headers["Cache-Control"] = "no-store"
                response.headers["Pragma"] = "no-cache"
                response.headers["X-Content-Type-Options"] = "nosniff"
                response.headers["Referrer-Policy"] = "no-referrer"
                response.headers["X-Frame-Options"] = "DENY"
                return response

        try:
            response = await call_next(request)
        except Exception:
            if not is_private:
                raise
            log.exception("Unhandled dashboard private-route request failure.")
            response = JSONResponse(
                status_code=500,
                content={"detail": "Internal server error."},
            )
        if is_private:
            response.headers["Cache-Control"] = "no-store"
            response.headers["Pragma"] = "no-cache"
            response.headers["X-Content-Type-Options"] = "nosniff"
            response.headers["Referrer-Policy"] = "no-referrer"
            response.headers["X-Frame-Options"] = "DENY"
        return response

    app.state.dashboard_rate_limiter = (
        rate_limiter if rate_limiter is not None else DashboardRateLimiter()
    )
    if trust_railway_real_ip is None:
        raw_trust_real_ip = os.getenv("DASHBOARD_TRUST_RAILWAY_X_REAL_IP", "false").strip().casefold()
        if raw_trust_real_ip not in {"1", "true", "yes", "on", "0", "false", "no", "off", ""}:
            raise ValueError("DASHBOARD_TRUST_RAILWAY_X_REAL_IP must be a boolean value.")
        app.state.trust_railway_real_ip = raw_trust_real_ip in {"1", "true", "yes", "on"}
    elif isinstance(trust_railway_real_ip, bool):
        app.state.trust_railway_real_ip = trust_railway_real_ip
    else:
        raise ValueError("trust_railway_real_ip must be a boolean.")

    app.state.discord_bot_token = (
        discord_bot_token if discord_bot_token is not None
        else os.getenv("DISCORD_BOT_TOKEN", "")
    ).strip()
    app.state.discord_api_base_url = (
        discord_api_base_url or "https://discord.com/api/v10"
    ).rstrip("/")
    app.state.linked_role_metadata_registered = False
    app.state.linked_role_metadata_lock = asyncio.Lock()

    async def verify_guild_member(guild_id: int, user_id: int) -> None:
        bot_token = app.state.discord_bot_token
        if not bot_token:
            raise HTTPException(status_code=503, detail="Discord member verification is not configured.")
        try:
            async with httpx.AsyncClient(
                timeout=10, transport=oauth_transport,
                headers={"Accept-Encoding": "identity"},
            ) as client:
                async with client.stream(
                    "GET",
                    f"{app.state.discord_api_base_url}/guilds/{guild_id}/members/{user_id}",
                    headers={"Authorization": f"Bot {bot_token}"},
                ) as response:
                    status_code = response.status_code
                    retry_after = _safe_discord_retry_after(response.headers.get("Retry-After"))
        except httpx.HTTPError:
            log.exception("Discord member verification request failed.")
            raise HTTPException(status_code=503, detail="Discord member verification is temporarily unavailable.") from None
        if status_code == 404:
            raise HTTPException(status_code=404, detail="The target user is not a member of this server.")
        if status_code == 429:
            raise HTTPException(
                status_code=503,
                detail="Discord member verification is rate limited.",
                headers={"Retry-After": retry_after},
            )
        if not 200 <= status_code < 300:
            log.error("Discord member verification returned HTTP %s.", status_code)
            raise HTTPException(status_code=503, detail="Discord member verification is unavailable.")

    async def enforce_dashboard_rate_limit(
        request: Request, scope: str, *, limit: int, window_seconds: int,
    ) -> None:
        candidate = request.client.host if request.client is not None else None
        if app.state.trust_railway_real_ip:
            # Railway's public HTTP edge overwrites X-Real-IP. Private-network
            # callers bypass that edge, so enable this only when same-environment
            # services and any alternate ingress are within the trust boundary.
            # A duplicated edge header is ambiguous: never choose one value.
            # Fall back to the ASGI peer address unless exactly one valid IP
            # value is present.
            railway_ip_headers = request.headers.getlist("x-real-ip")
            railway_client_ip = railway_ip_headers[0].strip() if len(railway_ip_headers) == 1 else ""
            try:
                parsed_railway_ip = ipaddress.ip_address(railway_client_ip)
                if isinstance(parsed_railway_ip, ipaddress.IPv6Address):
                    # Treat IPv4-mapped IPv6 as the same client as its IPv4
                    # address so alternate textual families cannot split a
                    # single client's rate-limit bucket. Scoped IPv6 values
                    # are interface-local identifiers, not public client IPs.
                    if parsed_railway_ip.scope_id is not None:
                        raise ValueError("Scoped IPv6 addresses are not valid client identities.")
                    parsed_railway_ip = parsed_railway_ip.ipv4_mapped or parsed_railway_ip
            except ValueError:
                pass
            else:
                candidate = str(parsed_railway_ip)
        try:
            parsed_client_ip = ipaddress.ip_address((candidate or "unknown").strip())
            if isinstance(parsed_client_ip, ipaddress.IPv6Address):
                if parsed_client_ip.scope_id is not None:
                    raise ValueError("Scoped IPv6 addresses are not valid client identities.")
                parsed_client_ip = parsed_client_ip.ipv4_mapped or parsed_client_ip
            client_ip = str(parsed_client_ip)
        except ValueError:
            client_ip = "unknown"
        allowed, retry_after = await app.state.dashboard_rate_limiter.consume(
            f"{scope}:{client_ip}", limit=limit, window_seconds=window_seconds,
        )
        if not allowed:
            raise HTTPException(
                status_code=429,
                detail="Too many requests. Please try again shortly.",
                headers={"Retry-After": str(retry_after)},
            )

    async def check_dashboard_permission(
        session: Any, guild_id: int, user_id: int, is_owner: bool, permission: str,
    ) -> bool:
        if rbac_checker is not None:
            return bool(await rbac_checker(session, guild_id, user_id, is_owner, permission))
        subject = Subject(guild_id=guild_id, user_id=user_id, is_guild_owner=is_owner)
        return (await RBACService(session).check(subject, permission)).allowed

    def session_cookie_secure(request: Request) -> bool:
        """Choose the cookie security flag without requiring OAuth to be configured."""
        redirect_uri = (
            oauth_redirect_uri if oauth_redirect_uri is not None
            else os.getenv("DASHBOARD_OAUTH_REDIRECT_URI", "")
        )
        if redirect_uri:
            return urlsplit(redirect_uri).scheme.casefold() == "https"
        return request.url.scheme.casefold() == "https"

    def auth_config() -> tuple[str, str, str, str, bool]:
        client_id = (oauth_client_id if oauth_client_id is not None else os.getenv("DISCORD_CLIENT_ID", "")).strip()
        client_secret = (
            oauth_client_secret if oauth_client_secret is not None
            else os.getenv("DISCORD_CLIENT_SECRET", "")
        ).strip()
        redirect_uri = (
            oauth_redirect_uri if oauth_redirect_uri is not None
            else os.getenv("DASHBOARD_OAUTH_REDIRECT_URI", "")
        )
        secret = (
            session_secret if session_secret is not None
            else os.getenv("DASHBOARD_SESSION_SECRET", "")
        ).strip()
        if not all((client_id, client_secret, redirect_uri, secret)):
            raise HTTPException(status_code=503, detail="Dashboard authentication is not configured.")
        if len(secret) < 32:
            raise HTTPException(status_code=503, detail="Dashboard session secret must contain at least 32 characters.")
        parsed_redirect, redirect_error = _validated_oauth_redirect_uri(redirect_uri)
        if redirect_error == "https":
            raise HTTPException(status_code=503, detail="Dashboard OAuth redirect URI must use HTTPS.")
        if parsed_redirect is None:
            raise HTTPException(
                status_code=503, detail="Dashboard OAuth redirect URI is invalid.",
            )
        scheme = parsed_redirect.scheme.casefold()
        return client_id, client_secret, redirect_uri, secret, scheme == "https"

    def linked_role_config() -> tuple[str, str, str, str, bool]:
        """Resolve the separate confidential OAuth callback without altering dashboard PKCE."""
        client_id = (
            oauth_client_id if oauth_client_id is not None
            else os.getenv("DISCORD_CLIENT_ID", "")
        ).strip()
        client_secret = (
            oauth_client_secret if oauth_client_secret is not None
            else os.getenv("DISCORD_CLIENT_SECRET", "")
        ).strip()
        redirect_uri = (
            linked_role_redirect_uri if linked_role_redirect_uri is not None
            else os.getenv("DISCORD_LINKED_ROLE_REDIRECT_URI", "")
        )
        if not redirect_uri:
            dashboard_uri = (
                oauth_redirect_uri if oauth_redirect_uri is not None
                else os.getenv("DASHBOARD_OAUTH_REDIRECT_URI", "")
            )
            try:
                dashboard_parts = urlsplit(dashboard_uri)
                if dashboard_parts.scheme and dashboard_parts.netloc:
                    redirect_uri = (
                        f"{dashboard_parts.scheme}://{dashboard_parts.netloc}"
                        "/auth/linked-role/callback"
                    )
            except ValueError:
                redirect_uri = ""
        signing_secret = (
            session_secret if session_secret is not None
            else os.getenv("DASHBOARD_SESSION_SECRET", "")
        ).strip()
        if (
            not client_id or not client_secret or not redirect_uri
            or len(signing_secret) < 32
        ):
            raise HTTPException(
                status_code=503,
                detail="Linked Roles verification is not configured.",
            )
        if (
            not client_id.isascii() or not client_id.isdecimal()
            or len(client_id) > 20 or not 1 <= int(client_id) <= (2**64 - 1)
        ):
            raise HTTPException(
                status_code=503,
                detail="Linked Roles application configuration is invalid.",
            )
        parsed_redirect, redirect_error = _validated_oauth_redirect_uri(
            redirect_uri, expected_path="/auth/linked-role/callback",
        )
        if redirect_error == "https":
            raise HTTPException(
                status_code=503,
                detail="Linked Roles OAuth redirect URI must use HTTPS.",
            )
        if parsed_redirect is None:
            raise HTTPException(
                status_code=503,
                detail="Linked Roles OAuth redirect URI is invalid.",
            )
        return (
            client_id, client_secret, redirect_uri, signing_secret,
            parsed_redirect.scheme.casefold() == "https",
        )

    async def ensure_linked_role_metadata(client_id: str) -> None:
        """Register Calypsa's verifiable Discord account-age metadata schema once per process."""
        if app.state.linked_role_metadata_registered:
            return
        async with app.state.linked_role_metadata_lock:
            if app.state.linked_role_metadata_registered:
                return
            bot_token = app.state.discord_bot_token
            if not bot_token:
                raise HTTPException(
                    status_code=503,
                    detail="Linked Roles metadata registration is unavailable.",
                )
            try:
                async with httpx.AsyncClient(
                    transport=oauth_transport,
                    timeout=10.0,
                    headers={"Accept-Encoding": "identity"},
                ) as client:
                    async with client.stream(
                        "PUT",
                        f"{app.state.discord_api_base_url}/applications/{client_id}/role-connections/metadata",
                        headers={
                            "Authorization": f"Bot {bot_token}",
                            "Content-Type": "application/json",
                        },
                        json=[{
                            "type": 2,
                            "key": "account_age_days",
                            "name": "Discord Account Age",
                            "description": "Number of days since this Discord account was created.",
                        }],
                    ) as response:
                        payload = await _read_bounded_discord_json(response)
                if payload is not None and not isinstance(payload, (list, dict)):
                    raise ValueError("Discord returned an invalid Linked Roles metadata response.")
            except (httpx.HTTPError, ValueError, TypeError):
                log.exception("Discord Linked Roles metadata registration failed.")
                raise HTTPException(
                    status_code=503,
                    detail="Linked Roles metadata registration is temporarily unavailable.",
                ) from None
            app.state.linked_role_metadata_registered = True

    def linked_role_result_page(message: str, *, status_code: int = 200) -> HTMLResponse:
        # All messages passed here are fixed server-owned text; provider error text is never reflected.
        return HTMLResponse(
            "<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\">"
            "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">"
            "<title>Calypsa Linked Roles</title></head><body>"
            "<main><h1>Calypsa Linked Roles</h1><p>"
            + message
            + "</p></main></body></html>",
            status_code=status_code,
        )

    def clear_state_cookie(response: Response, secure: bool) -> None:
        response.delete_cookie(STATE_COOKIE, path="/", secure=secure, httponly=True, samesite="lax")
        response.delete_cookie(
            STATE_VERIFIER_COOKIE, path="/", secure=secure, httponly=True, samesite="lax",
        )

    async def require_dashboard_identity(store: Any, session_id: str) -> Any:
        """Map invalid cookies and storage outages to consistent HTTP responses."""
        try:
            identity = await store.get_identity(session_id)
        except DashboardSessionError:
            raise HTTPException(status_code=401, detail="Session is invalid or expired.") from None
        except SQLAlchemyError:
            log.exception("Dashboard session identity lookup failed.")
            raise HTTPException(
                status_code=503, detail="Dashboard session storage is unavailable.",
            ) from None
        if identity is None:
            raise HTTPException(status_code=401, detail="Session is invalid or expired.")
        return identity

    @app.get("/health/live", tags=["health"])
    async def liveness() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/health/ready", tags=["health"])
    async def readiness() -> dict[str, str]:
        db = getattr(app.state, "database", None)
        if db is None:
            raise HTTPException(
                status_code=503,
                detail={"status": "not_ready", "database": "not_configured"},
            )
        try:
            await db.check_connection()
        except Exception:
            log.exception("Dashboard API database readiness check failed.")
            raise HTTPException(
                status_code=503,
                detail={"status": "not_ready", "database": "unavailable"},
            ) from None
        return {"status": "ready", "database": "connected"}

    @app.get("/health/auth-ready", tags=["health"])
    async def authentication_readiness() -> dict[str, str]:
        """Report whether OAuth and the encrypted server-side session store are usable."""
        if getattr(app.state, "database", None) is None:
            raise HTTPException(
                status_code=503,
                detail={"status": "not_ready", "database": "not_configured"},
            )
        if getattr(app.state, "dashboard_session_store", None) is None:
            raise HTTPException(
                status_code=503,
                detail={"status": "not_ready", "session_store": "unavailable"},
            )
        try:
            auth_config()
        except HTTPException:
            raise HTTPException(
                status_code=503,
                detail={"status": "not_ready", "oauth": "misconfigured"},
            ) from None
        return {
            "status": "ready",
            "oauth": "configured",
            "session_store": "available",
        }

    @app.get("/auth/discord/login", tags=["authentication"])
    async def discord_login(request: Request) -> RedirectResponse:
        await enforce_dashboard_rate_limit(request, "oauth-login", limit=10, window_seconds=60)
        client_id, _, redirect_uri, secret, secure = auth_config()
        verifier = secrets.token_urlsafe(48)
        state = secrets.token_urlsafe(32)
        verifier_cookie = URLSafeTimedSerializer(
            secret, salt="calypsa-oauth-verifier",
        ).dumps({"state": state, "verifier": verifier})
        challenge = base64.urlsafe_b64encode(
            hashlib.sha256(verifier.encode("ascii")).digest()
        ).rstrip(b"=").decode("ascii")
        query = urlencode({
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": "identify guilds",
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        })
        response = RedirectResponse(f"{DISCORD_AUTHORIZE_URL}?{query}", status_code=302)
        response.set_cookie(
            STATE_COOKIE, state, max_age=STATE_MAX_AGE, httponly=True,
            secure=secure, samesite="lax", path="/",
        )
        response.set_cookie(
            STATE_VERIFIER_COOKIE, verifier_cookie, max_age=STATE_MAX_AGE, httponly=True,
            secure=secure, samesite="lax", path="/",
        )
        return response

    @app.get("/auth/discord/callback", tags=["authentication"])
    async def discord_callback(
        request: Request,
        code: str | None = None,
        state: str | None = None,
        error: str | None = None,
    ) -> RedirectResponse:
        await enforce_dashboard_rate_limit(request, "oauth-callback", limit=20, window_seconds=60)
        client_id, client_secret, redirect_uri, secret, secure = auth_config()
        state_cookie = request.cookies.get(STATE_COOKIE, "")
        verifier_cookie = request.cookies.get(STATE_VERIFIER_COOKIE, "")
        if not state_cookie or not state or not hmac.compare_digest(state_cookie, state):
            response = RedirectResponse("/?auth_error=invalid_state", status_code=303)
            clear_state_cookie(response, secure)
            return response
        if error is not None:
            # Discord redirects here without a code when the user denies consent
            # or the provider rejects the authorization request. Never reflect
            # the untrusted provider error or description into the redirect URL.
            response = RedirectResponse("/?auth_error=oauth_denied", status_code=303)
            clear_state_cookie(response, secure)
            return response
        if not code or not verifier_cookie:
            response = RedirectResponse("/?auth_error=invalid_state", status_code=303)
            clear_state_cookie(response, secure)
            return response
        try:
            verifier_data = URLSafeTimedSerializer(
                secret, salt="calypsa-oauth-verifier",
            ).loads(verifier_cookie, max_age=STATE_MAX_AGE)
        except SignatureExpired:
            response = RedirectResponse("/?auth_error=expired_state", status_code=303)
            clear_state_cookie(response, secure)
            return response
        except BadSignature:
            response = RedirectResponse("/?auth_error=invalid_state", status_code=303)
            clear_state_cookie(response, secure)
            return response
        verifier_state = verifier_data.get("state") if isinstance(verifier_data, dict) else None
        verifier = verifier_data.get("verifier") if isinstance(verifier_data, dict) else None
        if (
            not isinstance(verifier_state, str)
            or not hmac.compare_digest(verifier_state, state)
            or not isinstance(verifier, str) or not verifier
        ):
            response = RedirectResponse("/?auth_error=invalid_state", status_code=303)
            clear_state_cookie(response, secure)
            return response

        session_store = getattr(app.state, "dashboard_session_store", None)
        if session_store is None:
            response = RedirectResponse("/?auth_error=session_store_unavailable", status_code=303)
            clear_state_cookie(response, secure)
            return response

        try:
            async with httpx.AsyncClient(
                transport=oauth_transport, timeout=10.0,
                headers={"Accept-Encoding": "identity"},
            ) as client:
                async with client.stream(
                    "POST",
                    DISCORD_TOKEN_URL,
                    data={
                        "client_id": client_id,
                        "client_secret": client_secret,
                        "grant_type": "authorization_code",
                        "code": code,
                        "redirect_uri": redirect_uri,
                        "code_verifier": verifier,
                    },
                    headers={"Content-Type": "application/x-www-form-urlencoded"},
                ) as token_response:
                    token_data = await _read_bounded_discord_json(token_response)
                if not isinstance(token_data, dict):
                    raise ValueError("Discord returned an invalid token response.")
                access_token = token_data.get("access_token")
                if not isinstance(access_token, str) or not access_token:
                    raise ValueError("Discord did not return an access token.")
                granted_scope = token_data.get("scope")
                if isinstance(granted_scope, str):
                    granted_scopes = set(granted_scope.split())
                    diagnostic_log.info(
                        "Discord dashboard OAuth scopes received: scope_field_present=true "
                        "identify=%s guilds=%s",
                        "identify" in granted_scopes,
                        "guilds" in granted_scopes,
                    )
                else:
                    diagnostic_log.warning(
                        "Discord dashboard OAuth token response omitted a valid scope field; "
                        "requested identify and guilds scopes.",
                    )
                async with client.stream(
                    "GET",
                    DISCORD_USER_URL,
                    headers={"Authorization": f"Bearer {access_token}"},
                ) as user_response:
                    user_data = await _read_bounded_discord_json(user_response)
                if not isinstance(user_data, dict):
                    raise ValueError("Discord returned an invalid user profile.")
                user_id = user_data.get("id")
                username = user_data.get("username")
                refresh_token = token_data.get("refresh_token")
                expires_in = token_data.get("expires_in")
                if (
                    not isinstance(user_id, str) or not user_id.isascii() or not user_id.isdigit()
                    or len(user_id) > 19
                    or not 1 <= int(user_id) <= MAX_POSTGRES_BIGINT
                    or not isinstance(username, str)
                    or not isinstance(refresh_token, str) or not refresh_token
                    or isinstance(expires_in, bool) or not isinstance(expires_in, int)
                    or not 1 <= expires_in <= 31_536_000
                ):
                    raise ValueError("Discord returned an invalid OAuth profile or token response.")
        except (httpx.HTTPError, ValueError, TypeError):
            log.exception("Discord OAuth callback failed.")
            response = RedirectResponse("/?auth_error=oauth_failed", status_code=303)
            clear_state_cookie(response, secure)
            return response

        session_id = secrets.token_urlsafe(32)
        try:
            await session_store.create(
                session_id,
                user_id=user_id,
                username=username,
                access_token=access_token,
                refresh_token=refresh_token,
                expires_in=expires_in,
            )
        except Exception:
            log.exception("Dashboard OAuth session could not be persisted.")
            response = RedirectResponse("/?auth_error=session_store_unavailable", status_code=303)
            clear_state_cookie(response, secure)
            return response
        response = RedirectResponse("/", status_code=303)
        response.set_cookie(
            SESSION_COOKIE, session_id, max_age=SESSION_MAX_AGE, httponly=True,
            secure=secure, samesite="lax", path="/",
        )
        clear_state_cookie(response, secure)
        return response

    @app.get("/auth/linked-role", tags=["authentication"])
    async def linked_role_verification(request: Request) -> RedirectResponse:
        await enforce_dashboard_rate_limit(
            request, "linked-role-start", limit=10, window_seconds=60,
        )
        client_id, _client_secret, redirect_uri, signing_secret, secure = linked_role_config()
        await ensure_linked_role_metadata(client_id)
        state = secrets.token_urlsafe(32)
        state_cookie = URLSafeTimedSerializer(
            signing_secret, salt="calypsa-linked-role-state",
        ).dumps({"state": state})
        query = urlencode({
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": "identify role_connections.write",
            "state": state,
        })
        response = RedirectResponse(f"{DISCORD_AUTHORIZE_URL}?{query}", status_code=302)
        response.set_cookie(
            LINKED_ROLE_STATE_COOKIE,
            state_cookie,
            max_age=STATE_MAX_AGE,
            httponly=True,
            secure=secure,
            samesite="lax",
            path="/auth/linked-role",
        )
        return response

    @app.get("/auth/linked-role/callback", tags=["authentication"])
    async def linked_role_callback(
        request: Request,
        code: str | None = None,
        state: str | None = None,
        error: str | None = None,
        iss: str | None = None,
    ) -> HTMLResponse:
        await enforce_dashboard_rate_limit(
            request, "linked-role-callback", limit=20, window_seconds=60,
        )
        client_id, client_secret, redirect_uri, signing_secret, secure = linked_role_config()

        def finish(message: str, *, status_code: int = 200) -> HTMLResponse:
            response = linked_role_result_page(message, status_code=status_code)
            response.delete_cookie(
                LINKED_ROLE_STATE_COOKIE,
                path="/auth/linked-role",
                secure=secure,
                httponly=True,
                samesite="lax",
            )
            return response

        signed_state = request.cookies.get(LINKED_ROLE_STATE_COOKIE, "")
        if not signed_state or not state:
            return finish(
                "This verification request could not be verified. Please start again.",
                status_code=400,
            )
        try:
            state_data = URLSafeTimedSerializer(
                signing_secret, salt="calypsa-linked-role-state",
            ).loads(signed_state, max_age=STATE_MAX_AGE)
        except SignatureExpired:
            return finish("This verification request expired. Please start again.", status_code=400)
        except BadSignature:
            return finish(
                "This verification request could not be verified. Please start again.",
                status_code=400,
            )
        expected_state = state_data.get("state") if isinstance(state_data, dict) else None
        if not isinstance(expected_state, str) or not hmac.compare_digest(expected_state, state):
            return finish(
                "This verification request could not be verified. Please start again.",
                status_code=400,
            )
        if iss != "https://discord.com":
            return finish(
                "This verification response could not be verified. Please start again.",
                status_code=400,
            )
        if error is not None:
            return finish(
                "Verification was cancelled. You can return to Discord and try again.",
                status_code=400,
            )
        if (
            not isinstance(code, str)
            or not 1 <= len(code) <= 2048
            or not code.isascii()
            or any(ord(character) < 33 or ord(character) > 126 for character in code)
        ):
            return finish(
                "Discord did not return a valid authorization code. Please start again.",
                status_code=400,
            )

        try:
            async with httpx.AsyncClient(
                transport=oauth_transport,
                timeout=10.0,
                headers={"Accept-Encoding": "identity"},
            ) as client:
                async with client.stream(
                    "POST",
                    DISCORD_TOKEN_URL,
                    data={
                        "client_id": client_id,
                        "client_secret": client_secret,
                        "grant_type": "authorization_code",
                        "code": code,
                        "redirect_uri": redirect_uri,
                    },
                    headers={"Content-Type": "application/x-www-form-urlencoded"},
                ) as token_response:
                    token_data = await _read_bounded_discord_json(token_response)
                if not isinstance(token_data, dict):
                    raise ValueError("Discord returned an invalid Linked Roles token response.")
                access_token = token_data.get("access_token")
                scopes = token_data.get("scope")
                if (
                    not isinstance(access_token, str)
                    or not 1 <= len(access_token) <= 4096
                    or not access_token.isascii()
                    or not isinstance(scopes, str)
                    or not {"identify", "role_connections.write"}.issubset(set(scopes.split()))
                    or str(token_data.get("token_type", "")).casefold() != "bearer"
                ):
                    raise ValueError("Discord did not grant the required Linked Roles scopes.")
                async with client.stream(
                    "GET",
                    f"{app.state.discord_api_base_url}/users/@me",
                    headers={"Authorization": f"Bearer {access_token}"},
                ) as user_response:
                    user_data = await _read_bounded_discord_json(user_response)
                if not isinstance(user_data, dict):
                    raise ValueError("Discord returned an invalid account profile.")
                user_id = user_data.get("id")
                username = user_data.get("global_name")
                if not isinstance(username, str) or not username.strip():
                    username = user_data.get("username")
                if not isinstance(username, str) or not username.strip():
                    raise ValueError("Discord returned an invalid account name.")
                age_days = discord_account_age_days(user_id)
                role_connection = {
                    "platform_name": "Calypsa",
                    "platform_username": username.strip()[:100],
                    "metadata": linked_role_metadata(age_days),
                }
                async with client.stream(
                    "PUT",
                    f"{app.state.discord_api_base_url}/users/@me/applications/{client_id}/role-connection",
                    headers={"Authorization": f"Bearer {access_token}"},
                    json=role_connection,
                ) as connection_response:
                    connection_data = await _read_bounded_discord_json(connection_response)
                if not isinstance(connection_data, dict):
                    raise ValueError("Discord returned an invalid Linked Roles connection response.")
        except (httpx.HTTPError, ValueError, TypeError):
            log.exception("Discord Linked Roles verification failed.")
            return finish(
                "Calypsa could not complete verification with Discord. Please return to Discord and try again.",
                status_code=503,
            )

        return finish(
            "Your Discord account is now linked to Calypsa. You can close this page and return to Discord."
        )

    @app.get("/api/v1/me", tags=["authentication"])
    async def current_user(request: Request) -> dict[str, str]:
        auth_config()
        token = request.cookies.get(SESSION_COOKIE, "")
        if not token:
            raise HTTPException(status_code=401, detail="Authentication required.")
        store = getattr(app.state, "dashboard_session_store", None)
        if store is None:
            raise HTTPException(status_code=503, detail="Dashboard session storage is unavailable.")
        data = await require_dashboard_identity(store, token)
        return {"user_id": data.user_id, "username": data.username}

    @app.get("/api/v1/guilds", tags=["dashboard"])
    async def current_user_guilds(request: Request) -> dict[str, list[dict[str, object]]]:
        client_id, client_secret, _, _, secure = auth_config()
        session_id = request.cookies.get(SESSION_COOKIE, "")
        if not session_id:
            raise HTTPException(status_code=401, detail="Authentication required.")
        store = getattr(app.state, "dashboard_session_store", None)
        if store is None:
            raise HTTPException(status_code=503, detail="Dashboard session storage is unavailable.")
        try:
            data = await store.get(session_id)
        except DashboardSessionError:
            log.exception("Dashboard session validation failed.")
            raise HTTPException(status_code=401, detail="Session is invalid or expired.") from None
        except SQLAlchemyError:
            log.exception("Dashboard session database lookup failed.")
            raise HTTPException(status_code=503, detail="Dashboard session storage is unavailable.") from None
        if data is None:
            raise HTTPException(status_code=401, detail="Session is invalid or expired.")

        expiry = data.access_token_expires_at
        if expiry.tzinfo is None:
            expiry = expiry.replace(tzinfo=UTC)
        if expiry <= datetime.now(UTC) + timedelta(seconds=60):
            async def refresh_discord_credentials() -> tuple[str, str, int]:
                async with httpx.AsyncClient(
                transport=oauth_transport, timeout=10.0,
                headers={"Accept-Encoding": "identity"},
            ) as client:
                    async with client.stream(
                        "POST",
                        DISCORD_TOKEN_URL,
                        data={
                            "client_id": client_id,
                            "client_secret": client_secret,
                            "grant_type": "refresh_token",
                            "refresh_token": data.refresh_token,
                        },
                        headers={"Content-Type": "application/x-www-form-urlencoded"},
                    ) as refreshed:
                        if refreshed.status_code == 400:
                            try:
                                error_payload = await _read_bounded_discord_json(
                                    refreshed, require_success=False,
                                )
                            except ValueError:
                                error_payload = None
                            if isinstance(error_payload, dict) and error_payload.get("error") == "invalid_grant":
                                raise DashboardOAuthRefreshInvalid(
                                    "Discord invalidated the stored refresh token.",
                                )
                            refreshed.raise_for_status()
                        token_data = await _read_bounded_discord_json(refreshed)
                if not isinstance(token_data, dict):
                    raise ValueError("Discord returned an invalid refresh response.")
                new_access = token_data.get("access_token")
                new_refresh = token_data.get("refresh_token")
                expires_in = token_data.get("expires_in")
                if (
                    not isinstance(new_access, str) or not new_access
                    or not isinstance(new_refresh, str) or not new_refresh
                    or isinstance(expires_in, bool) or not isinstance(expires_in, int)
                    or not 1 <= expires_in <= 31_536_000
                ):
                    raise ValueError("Discord returned invalid refreshed credentials.")
                return new_access, new_refresh, expires_in

            try:
                data = await store.refresh_tokens(
                    session_id,
                    expected_refresh_token=data.refresh_token,
                    refresh=refresh_discord_credentials,
                )
                if data is None:
                    raise HTTPException(status_code=401, detail="Session is invalid or expired.")
            except DashboardOAuthRefreshInvalid:
                try:
                    await store.revoke(session_id)
                except SQLAlchemyError:
                    log.exception("Invalid Discord dashboard session could not be revoked.")
                    raise HTTPException(
                        status_code=503, detail="Dashboard session storage is unavailable.",
                    ) from None
                cookie_response = Response()
                cookie_response.delete_cookie(
                    SESSION_COOKIE, path="/", secure=secure, httponly=True, samesite="lax",
                )
                raise HTTPException(
                    status_code=401,
                    detail="Discord session expired. Please sign in again.",
                    headers={"Set-Cookie": cookie_response.headers["set-cookie"]},
                ) from None
            except HTTPException:
                raise
            except (httpx.HTTPError, ValueError, TypeError, SQLAlchemyError, DashboardSessionError):
                log.exception("Discord dashboard token refresh failed.")
                raise HTTPException(status_code=502, detail="Discord authentication could not be refreshed.") from None

        cache_key = hashlib.sha256(
            f"{data.user_id}:{session_id}".encode("utf-8"),
        ).hexdigest()
        guild_cache = app.state.dashboard_guild_cache
        guild_cache_locks = app.state.dashboard_guild_cache_locks
        guild_rate_limits = app.state.dashboard_guild_rate_limits
        loop = asyncio.get_running_loop()
        _prune_dashboard_guild_state(
            guild_cache=guild_cache,
            guild_cache_locks=guild_cache_locks,
            guild_rate_limits=guild_rate_limits,
            now=loop.time(),
        )
        cache_lock = guild_cache_locks.setdefault(cache_key, asyncio.Lock())

        async with cache_lock:
            now = loop.time()
            cached = guild_cache.get(cache_key)
            cached_age = now - cached[0] if cached is not None else None
            if cached is not None and cached_age <= DASHBOARD_GUILD_CACHE_TTL_SECONDS:
                guild_data = cached[1]
            else:
                if cached is not None and cached_age > DASHBOARD_GUILD_CACHE_STALE_SECONDS:
                    guild_cache.pop(cache_key, None)
                    cached = None

                retry_deadline = guild_rate_limits.get(cache_key, 0.0)
                if retry_deadline > now:
                    retry_after = str(max(1, math.ceil(retry_deadline - now)))
                    if cached is not None:
                        diagnostic_log.warning(
                            "Discord dashboard guild list is cooling down; serving a recent cached result."
                        )
                        guild_data = cached[1]
                    else:
                        raise HTTPException(
                            status_code=503,
                            detail="Discord is rate limiting your server list. Try again shortly.",
                            headers={"Retry-After": retry_after},
                        )
                else:
                    try:
                        async with httpx.AsyncClient(
                            transport=oauth_transport, timeout=10.0,
                            headers={"Accept-Encoding": "identity"},
                        ) as client:
                            async with client.stream(
                                "GET",
                                DISCORD_GUILDS_URL,
                                headers={"Authorization": f"Bearer {data.access_token}"},
                            ) as response:
                                guild_data = await _read_bounded_discord_json(
                                    response, max_bytes=MAX_DISCORD_GUILD_LIST_RESPONSE_BYTES,
                                )
                    except httpx.HTTPStatusError as exc:
                        if exc.response.status_code == 429:
                            retry_after = _safe_discord_retry_after(
                                exc.response.headers.get("Retry-After")
                                or exc.response.headers.get("X-RateLimit-Reset-After")
                            )
                            guild_rate_limits[cache_key] = loop.time() + int(retry_after)
                            _prune_dashboard_guild_state(
                                guild_cache=guild_cache,
                                guild_cache_locks=guild_cache_locks,
                                guild_rate_limits=guild_rate_limits,
                                now=loop.time(),
                            )
                            if cached is not None:
                                diagnostic_log.warning(
                                    "Discord dashboard guild list was rate limited; serving a recent cached result."
                                )
                                guild_data = cached[1]
                            else:
                                diagnostic_log.warning(
                                    "Discord dashboard guild list was rate limited; retry_after=%s",
                                    retry_after,
                                )
                                raise HTTPException(
                                    status_code=503,
                                    detail="Discord is rate limiting your server list. Try again shortly.",
                                    headers={"Retry-After": retry_after},
                                ) from None
                        else:
                            log.exception("Discord dashboard guild lookup failed.")
                            raise HTTPException(
                                status_code=502,
                                detail="Discord server list is temporarily unavailable.",
                            ) from None
                    except (httpx.HTTPError, ValueError):
                        log.exception("Discord dashboard guild lookup failed.")
                        raise HTTPException(
                            status_code=502,
                            detail="Discord server list is temporarily unavailable.",
                        ) from None
                    else:
                        if not isinstance(guild_data, list):
                            raise HTTPException(
                                status_code=502, detail="Discord returned an invalid server list.",
                            )
                        cached_at = loop.time()
                        guild_cache[cache_key] = (cached_at, guild_data)
                        guild_rate_limits.pop(cache_key, None)

                        # Keep cache and lock dictionaries bounded for long-lived workers.
                        if len(guild_cache) > DASHBOARD_GUILD_CACHE_MAX_ENTRIES:
                            stale_before = cached_at - DASHBOARD_GUILD_CACHE_STALE_SECONDS
                            for key, (entry_time, _entry) in list(guild_cache.items()):
                                if entry_time < stale_before:
                                    guild_cache.pop(key, None)
                            excess = len(guild_cache) - DASHBOARD_GUILD_CACHE_MAX_ENTRIES
                            if excess > 0:
                                oldest = sorted(
                                    guild_cache,
                                    key=lambda key: guild_cache[key][0],
                                )[:excess]
                                for key in oldest:
                                    guild_cache.pop(key, None)
                            for key, lock in list(guild_cache_locks.items()):
                                if key not in guild_cache and not lock.locked():
                                    guild_cache_locks.pop(key, None)
        if not isinstance(guild_data, list):
            raise HTTPException(status_code=502, detail="Discord returned an invalid server list.")

        manageable: list[dict[str, object]] = []
        diagnostics = {
            "total": len(guild_data),
            "non_object": 0,
            "invalid_identity": 0,
            "invalid_permissions": 0,
            "manageable": 0,
        }
        for guild in guild_data:
            if not isinstance(guild, dict):
                diagnostics["non_object"] += 1
                continue
            guild_id, name = guild.get("id"), guild.get("name")
            if (
                not isinstance(guild_id, str)
                or not guild_id.isascii()
                or not guild_id.isdecimal()
                or len(guild_id) > 19
                or not 1 <= int(guild_id) <= MAX_POSTGRES_BIGINT
                or not isinstance(name, str)
            ):
                diagnostics["invalid_identity"] += 1
                continue
            is_owner = guild.get("owner") is True
            # Discord currently serializes the legacy permissions bitfield as a JSON
            # integer in some responses, while permissions_new is a stringified uint64.
            # Prefer the newer full-width field when supplied; accept either safe
            # representation for the legacy field. Owners need no permission bitfield.
            raw_permissions = guild.get("permissions_new", guild.get("permissions"))
            permissions = 0
            if not is_owner:
                if isinstance(raw_permissions, str):
                    if (
                        not raw_permissions.isascii()
                        or not raw_permissions.isdecimal()
                        or len(raw_permissions) > 20
                    ):
                        diagnostics["invalid_permissions"] += 1
                        continue
                    permissions = int(raw_permissions)
                elif isinstance(raw_permissions, int) and not isinstance(raw_permissions, bool):
                    if raw_permissions < 0:
                        diagnostics["invalid_permissions"] += 1
                        continue
                    permissions = raw_permissions
                else:
                    diagnostics["invalid_permissions"] += 1
                    continue
                if permissions > (1 << 64) - 1:
                    diagnostics["invalid_permissions"] += 1
                    continue
            can_manage = is_owner or bool(permissions & (8 | 32))
            if can_manage:
                icon = guild.get("icon")
                manageable.append({
                    "id": guild_id,
                    "name": name[:100],
                    "icon": icon if isinstance(icon, str) else None,
                    "is_owner": is_owner,
                    "can_manage": True,
                })
                diagnostics["manageable"] += 1
        diagnostic_log.info(
            "Discord dashboard guild list processed: total=%d non_object=%d "
            "invalid_identity=%d invalid_permissions=%d manageable=%d",
            diagnostics["total"], diagnostics["non_object"],
            diagnostics["invalid_identity"], diagnostics["invalid_permissions"],
            diagnostics["manageable"],
        )
        manageable.sort(key=lambda item: str(item["name"]).casefold())
        return {"guilds": manageable}

    @app.get("/api/v1/guilds/{guild_id}/workspace", tags=["dashboard"])
    async def guild_workspace(guild_id: int, request: Request) -> dict[str, object]:
        if guild_id <= 0:
            raise HTTPException(status_code=404, detail="Server not found.")
        available = await current_user_guilds(request)
        guild = next((item for item in available["guilds"] if item["id"] == str(guild_id)), None)
        if guild is None:
            raise HTTPException(status_code=404, detail="Server not found.")
        session_id = request.cookies.get(SESSION_COOKIE, "")
        store = getattr(app.state, "dashboard_session_store", None)
        if not session_id or store is None:
            raise HTTPException(status_code=401, detail="Authentication required.")
        try:
            identity = await require_dashboard_identity(store, session_id)
        except SQLAlchemyError:
            log.exception("Dashboard workspace identity lookup failed.")
            raise HTTPException(status_code=503, detail="Dashboard session storage is unavailable.") from None
        if identity is None:
            raise HTTPException(status_code=401, detail="Session is invalid or expired.")
        db = getattr(app.state, "database", None)
        if db is None:
            raise HTTPException(status_code=503, detail="Dashboard data storage is unavailable.")

        owner = guild.get("is_owner") is True
        user_id = int(identity.user_id)
        try:
            async with db.session() as session:
                can_manage_settings = await check_dashboard_permission(
                    session, guild_id, user_id, owner, "security.manage",
                )
                can_view_audit = await check_dashboard_permission(
                    session, guild_id, user_id, owner, "logs.view",
                )
                can_manage_automod = await check_dashboard_permission(
                    session, guild_id, user_id, owner, "automod.manage",
                )
                can_manage_rbac = await check_dashboard_permission(
                    session, guild_id, user_id, owner, "rbac.manage",
                )
                can_manage_backups = await check_dashboard_permission(
                    session, guild_id, user_id, owner, "backup.manage",
                )
                can_manage_automation = await check_dashboard_permission(
                    session, guild_id, user_id, owner, "automation.manage",
                )
                can_schedule_automation = await check_dashboard_permission(
                    session, guild_id, user_id, owner, "automation.schedule",
                )
                can_request_scheduled_jobs = await check_dashboard_permission(
                    session, guild_id, user_id, owner, "automation.schedule.request",
                )
                can_approve_scheduled_jobs = await check_dashboard_permission(
                    session, guild_id, user_id, owner, "automation.schedule.approve",
                )
                can_request_massban = await check_dashboard_permission(
                    session, guild_id, user_id, owner, "moderation.massban",
                )
                can_review_massban = await check_dashboard_permission(
                    session, guild_id, user_id, owner, "moderation.massban.approve",
                )
                can_execute_massban = await check_dashboard_permission(
                    session, guild_id, user_id, owner, "moderation.ban",
                )
                # Owners are granted the same bypass through check_dashboard_permission.
                can_bypass_massban_permission = await check_dashboard_permission(
                    session, guild_id, user_id, owner, "moderation.massban.bypass_approval",
                )
                can_bypass_massban = all((
                    can_request_massban, can_bypass_massban_permission, can_execute_massban,
                ))
                can_view_case_notes = await check_dashboard_permission(
                    session, guild_id, user_id, owner, "moderation.case.view",
                )
                can_add_case_notes = await check_dashboard_permission(
                    session, guild_id, user_id, owner, "moderation.case.note",
                )
                base_settings = await session.get(GuildSettings, guild_id)
                security_row = await session.get(GuildSecuritySettings, guild_id) if can_manage_settings else None
                automod_row = await session.get(GuildAutoModSettings, guild_id) if can_manage_automod else None
                automod_rule_rows = (list((await session.scalars(
                    select(AutoModRule).where(AutoModRule.guild_id == guild_id)
                    .order_by(AutoModRule.rule_type, AutoModRule.value)
                )).all()) if can_manage_automod else [])
                security = None
                if can_manage_settings:
                    security = {
                        "raid_enabled": bool(security_row.raid_enabled) if security_row is not None else False,
                        "raid_join_threshold": int(security_row.raid_join_threshold) if security_row is not None else 8,
                        "raid_window_seconds": int(security_row.raid_window_seconds) if security_row is not None else 10,
                        "anti_nuke_enabled": bool(security_row.anti_nuke_enabled) if security_row is not None else False,
                        "nuke_action_threshold": int(security_row.nuke_action_threshold) if security_row is not None else 3,
                        "nuke_window_seconds": int(security_row.nuke_window_seconds) if security_row is not None else 10,
                        "honeypot_channel_id": str(security_row.honeypot_channel_id) if security_row is not None and security_row.honeypot_channel_id is not None else None,
                        "alert_channel_id": str(security_row.alert_channel_id) if security_row is not None and security_row.alert_channel_id is not None else None,
                    }
                automod = None
                if can_manage_automod:
                    automod = {
                        "enabled": bool(automod_row.enabled) if automod_row is not None else False,
                        "spam_threshold": int(automod_row.spam_threshold) if automod_row is not None else 5,
                        "spam_window_seconds": int(automod_row.spam_window_seconds) if automod_row is not None else 8,
                        "mention_limit": int(automod_row.mention_limit) if automod_row is not None else 5,
                        "emoji_limit": int(automod_row.emoji_limit) if automod_row is not None else 10,
                        "max_attachments": int(automod_row.max_attachments) if automod_row is not None else 5,
                        "block_links": bool(automod_row.block_links) if automod_row is not None else False,
                        "block_invites": bool(automod_row.block_invites) if automod_row is not None else True,
                    }
                roles: list[dict[str, object]] | None = None
                if can_manage_rbac:
                    managed_roles = await RBACService(session).list_roles(guild_id)
                    role_ids = [role.id for role in managed_roles]
                    permission_rows = (
                        list((await session.scalars(
                            select(RolePermission).where(RolePermission.role_id.in_(role_ids))
                        )).all()) if role_ids else []
                    )
                    assignment_rows = (
                        list((await session.scalars(
                            select(MemberRoleAssignment).where(
                                MemberRoleAssignment.guild_id == guild_id,
                                MemberRoleAssignment.role_id.in_(role_ids),
                            )
                        )).all()) if role_ids else []
                    )
                    permissions_by_role: dict[int, list[str]] = {}
                    counts_by_role: dict[int, int] = {}
                    for permission_row in permission_rows:
                        permissions_by_role.setdefault(permission_row.role_id, []).append(permission_row.permission)
                    for assignment in assignment_rows:
                        counts_by_role[assignment.role_id] = counts_by_role.get(assignment.role_id, 0) + 1
                    members_by_role: dict[int, list[str]] = {}
                    for assignment in assignment_rows:
                        members_by_role.setdefault(assignment.role_id, []).append(str(assignment.user_id))
                    roles = [{
                        "id": role.id,
                        "name": role.name,
                        "priority": role.priority,
                        "is_system": role.is_system,
                        "permissions": sorted(permissions_by_role.get(role.id, [])),
                        "member_count": counts_by_role.get(role.id, 0),
                        "members": sorted(members_by_role.get(role.id, [])),
                    } for role in managed_roles]
                audit = None
                if can_view_audit:
                    result = await session.scalars(
                        select(AuditLogEntry).where(AuditLogEntry.guild_id == guild_id)
                        .order_by(AuditLogEntry.id.desc()).limit(11)
                    )
                    rows = list(result.all())
                    has_more = len(rows) > 10
                    rows = rows[:10]
                    audit = {
                        "events": [{
                            "id": row.id,
                            "event_type": str(row.event_type)[:100],
                            "actor_id": str(row.actor_id) if row.actor_id is not None else None,
                            "target_id": str(row.target_id) if row.target_id is not None else None,
                            "details": _safe_audit_details(row.details),
                            "created_at": row.created_at.isoformat() if row.created_at is not None else None,
                        } for row in rows],
                        "next_cursor": rows[-1].id if has_more and rows else None,
                    }
        except SQLAlchemyError:
            log.exception("Dashboard workspace lookup failed.")
            raise HTTPException(status_code=503, detail="Dashboard workspace data is unavailable.") from None

        return {
            "guild": guild,
            "configuration": {
                "configured": base_settings is not None,
                "enabled": bool(base_settings.is_enabled) if base_settings is not None else None,
            },
            "can_manage_settings": can_manage_settings,
            "can_view_audit": can_view_audit,
            "can_manage_automod": can_manage_automod,
            "can_manage_rbac": can_manage_rbac,
            "can_manage_backups": can_manage_backups,
            "can_manage_automation": can_manage_automation,
            "can_schedule_automation": can_schedule_automation,
            "can_request_scheduled_jobs": can_request_scheduled_jobs,
            "can_approve_scheduled_jobs": can_approve_scheduled_jobs,
            "can_request_massban": can_request_massban,
            "can_review_massban": can_review_massban,
            "can_execute_massban": can_execute_massban,
            "can_bypass_massban": can_bypass_massban,
            "can_view_case_notes": can_view_case_notes,
            "can_add_case_notes": can_add_case_notes,
            "roles": roles,
            "permission_catalog": list(RBAC_PERMISSION_CATALOG) if can_manage_rbac else [],
            "security": security,
            "automod": automod,
            "automod_rules": [
                {"id": int(rule.id), "rule_type": rule.rule_type, "value": rule.value, "enabled": bool(rule.enabled)}
                for rule in automod_rule_rows
            ],
            "audit": audit,
        }

    @app.get("/api/v1/guilds/{guild_id}", tags=["dashboard"])
    async def guild_overview(guild_id: int, request: Request) -> dict[str, object]:
        if guild_id <= 0:
            raise HTTPException(status_code=404, detail="Server not found.")
        available = await current_user_guilds(request)
        guild = next((item for item in available["guilds"] if item["id"] == str(guild_id)), None)
        if guild is None:
            raise HTTPException(status_code=404, detail="Server not found.")
        db = getattr(app.state, "database", None)
        if db is None:
            raise HTTPException(status_code=503, detail="Dashboard data storage is unavailable.")
        session_id = request.cookies.get(SESSION_COOKIE, "")
        store = getattr(app.state, "dashboard_session_store", None)
        if not session_id or store is None:
            raise HTTPException(status_code=401, detail="Authentication required.")
        try:
            identity = await require_dashboard_identity(store, session_id)
        except SQLAlchemyError:
            log.exception("Dashboard session identity lookup failed.")
            raise HTTPException(status_code=503, detail="Dashboard session storage is unavailable.") from None
        if identity is None:
            raise HTTPException(status_code=401, detail="Session is invalid or expired.")

        try:
            async with db.session() as session:
                settings = await session.get(GuildSettings, guild_id)
                can_manage_settings = await check_dashboard_permission(
                    session, guild_id, int(identity.user_id), guild.get("is_owner") is True,
                    "security.manage",
                )
                can_view_audit = await check_dashboard_permission(
                    session, guild_id, int(identity.user_id), guild.get("is_owner") is True,
                    "logs.view",
                )
                can_manage_automod = await check_dashboard_permission(
                    session, guild_id, int(identity.user_id), guild.get("is_owner") is True,
                    "automod.manage",
                )
                can_manage_rbac = await check_dashboard_permission(
                    session, guild_id, int(identity.user_id), guild.get("is_owner") is True,
                    "rbac.manage",
                )
                can_moderate_warn = await check_dashboard_permission(
                    session, guild_id, int(identity.user_id), guild.get("is_owner") is True,
                    "moderation.warn",
                )
                can_moderate_timeout = await check_dashboard_permission(
                    session, guild_id, int(identity.user_id), guild.get("is_owner") is True,
                    "moderation.timeout",
                )
                can_moderate_kick = await check_dashboard_permission(
                    session, guild_id, int(identity.user_id), guild.get("is_owner") is True,
                    "moderation.kick",
                )
                can_moderate_ban = await check_dashboard_permission(
                    session, guild_id, int(identity.user_id), guild.get("is_owner") is True,
                    "moderation.ban",
                )
                can_moderate_softban = await check_dashboard_permission(
                    session, guild_id, int(identity.user_id), guild.get("is_owner") is True,
                    "moderation.softban",
                )
                can_manage_discord_roles = await check_dashboard_permission(
                    session, guild_id, int(identity.user_id), guild.get("is_owner") is True,
                    "roles.manage",
                )
        except SQLAlchemyError:
            log.exception("Dashboard guild configuration lookup failed.")
            raise HTTPException(status_code=503, detail="Dashboard data storage is unavailable.") from None
        return {
            "guild": guild,
            "configuration": {
                "configured": settings is not None,
                "enabled": bool(settings.is_enabled) if settings is not None else None,
            },
            "can_manage_settings": can_manage_settings,
            "can_view_audit": can_view_audit,
            "can_manage_automod": can_manage_automod,
            "can_manage_rbac": can_manage_rbac,
            "can_moderate_warn": can_moderate_warn,
            "can_moderate_timeout": can_moderate_timeout,
            "can_moderate_kick": can_moderate_kick,
            "can_moderate_ban": can_moderate_ban,
            "can_moderate_softban": can_moderate_softban,
            "can_manage_discord_roles": can_manage_discord_roles,
        }

    @app.post(
        "/api/v1/guilds/{guild_id}/rbac/roles/{role_id}/members/{user_id}",
        status_code=204, tags=["dashboard"],
    )
    async def assign_dashboard_role_member(
        guild_id: int, role_id: int, user_id: int, request: Request,
    ) -> Response:
        if not 1 <= role_id <= MAX_POSTGRES_INTEGER or not 1 <= user_id <= 9_223_372_036_854_775_807:
            raise HTTPException(status_code=404, detail="Role or member not found.")
        workspace = await guild_workspace(guild_id, request)
        if workspace.get("can_manage_rbac") is not True:
            raise HTTPException(status_code=403, detail="Missing the rbac.manage permission in Calypsa.")
        await verify_guild_member(guild_id, user_id)
        session_id = request.cookies.get(SESSION_COOKIE, "")
        store = getattr(app.state, "dashboard_session_store", None)
        if not session_id or store is None:
            raise HTTPException(status_code=401, detail="Authentication required.")
        identity = await require_dashboard_identity(store, session_id)
        if identity is None:
            raise HTTPException(status_code=401, detail="Session is invalid or expired.")
        guild = workspace["guild"]
        actor = Subject(
            guild_id=guild_id, user_id=int(identity.user_id),
            is_guild_owner=isinstance(guild, dict) and guild.get("is_owner") is True,
        )
        db = getattr(app.state, "database", None)
        if db is None:
            raise HTTPException(status_code=503, detail="Dashboard data storage is unavailable.")
        try:
            async with db.session() as session:
                await RBACService(session).assign_role(guild_id, user_id, role_id, actor)
                await session.commit()
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from None
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from None
        except SQLAlchemyError:
            log.exception("Dashboard RBAC member assignment failed.")
            raise HTTPException(status_code=503, detail="The member role could not be assigned.") from None
        return Response(status_code=204)

    @app.delete(
        "/api/v1/guilds/{guild_id}/rbac/roles/{role_id}/members/{user_id}",
        status_code=204, tags=["dashboard"],
    )
    async def revoke_dashboard_role_member(
        guild_id: int, role_id: int, user_id: int, request: Request,
    ) -> Response:
        if not 1 <= role_id <= MAX_POSTGRES_INTEGER or not 1 <= user_id <= 9_223_372_036_854_775_807:
            raise HTTPException(status_code=404, detail="Role or member not found.")
        workspace = await guild_workspace(guild_id, request)
        if workspace.get("can_manage_rbac") is not True:
            raise HTTPException(status_code=403, detail="Missing the rbac.manage permission in Calypsa.")
        session_id = request.cookies.get(SESSION_COOKIE, "")
        store = getattr(app.state, "dashboard_session_store", None)
        if not session_id or store is None:
            raise HTTPException(status_code=401, detail="Authentication required.")
        identity = await require_dashboard_identity(store, session_id)
        if identity is None:
            raise HTTPException(status_code=401, detail="Session is invalid or expired.")
        guild = workspace["guild"]
        actor = Subject(
            guild_id=guild_id, user_id=int(identity.user_id),
            is_guild_owner=isinstance(guild, dict) and guild.get("is_owner") is True,
        )
        db = getattr(app.state, "database", None)
        if db is None:
            raise HTTPException(status_code=503, detail="Dashboard data storage is unavailable.")
        try:
            async with db.session() as session:
                await RBACService(session).revoke_role(guild_id, user_id, role_id, actor)
                await session.commit()
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from None
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from None
        except SQLAlchemyError:
            log.exception("Dashboard RBAC member revocation failed.")
            raise HTTPException(status_code=503, detail="The member role could not be revoked.") from None
        return Response(status_code=204)

    @app.post("/api/v1/guilds/{guild_id}/rbac/roles", status_code=201, tags=["dashboard"])
    async def create_dashboard_role(
        guild_id: int, payload: RBACRoleCreate, request: Request,
    ) -> dict[str, object]:
        workspace = await guild_workspace(guild_id, request)
        if workspace.get("can_manage_rbac") is not True:
            raise HTTPException(status_code=403, detail="Missing the rbac.manage permission in Calypsa.")
        session_id = request.cookies.get(SESSION_COOKIE, "")
        store = getattr(app.state, "dashboard_session_store", None)
        if not session_id or store is None:
            raise HTTPException(status_code=401, detail="Authentication required.")
        identity = await require_dashboard_identity(store, session_id)
        if identity is None:
            raise HTTPException(status_code=401, detail="Session is invalid or expired.")
        db = getattr(app.state, "database", None)
        if db is None:
            raise HTTPException(status_code=503, detail="Dashboard data storage is unavailable.")
        guild = workspace["guild"]
        actor = Subject(
            guild_id=guild_id, user_id=int(identity.user_id),
            is_guild_owner=isinstance(guild, dict) and guild.get("is_owner") is True,
        )
        try:
            async with db.session() as session:
                role = await RBACService(session).create_role(guild_id, payload.name, payload.priority, actor)
                await session.commit()
                return {
                    "id": role.id, "name": role.name, "priority": role.priority,
                    "is_system": role.is_system,
                }
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from None
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        except SQLAlchemyError:
            log.exception("Dashboard RBAC role creation failed.")
            raise HTTPException(status_code=503, detail="The role could not be created.") from None

    @app.patch("/api/v1/guilds/{guild_id}/rbac/roles/{role_id}/permissions", tags=["dashboard"])
    async def update_dashboard_role_permission(
        guild_id: int, role_id: int, payload: RBACPermissionUpdate, request: Request,
    ) -> dict[str, object]:
        if not 1 <= role_id <= MAX_POSTGRES_INTEGER:
            raise HTTPException(status_code=404, detail="Role not found.")
        if payload.permission not in RBAC_PERMISSION_CATALOG and payload.permission != "*":
            raise HTTPException(status_code=422, detail="Unknown Calypsa permission key.")
        workspace = await guild_workspace(guild_id, request)
        if workspace.get("can_manage_rbac") is not True:
            raise HTTPException(status_code=403, detail="Missing the rbac.manage permission in Calypsa.")
        session_id = request.cookies.get(SESSION_COOKIE, "")
        store = getattr(app.state, "dashboard_session_store", None)
        if not session_id or store is None:
            raise HTTPException(status_code=401, detail="Authentication required.")
        identity = await require_dashboard_identity(store, session_id)
        if identity is None:
            raise HTTPException(status_code=401, detail="Session is invalid or expired.")
        guild = workspace["guild"]
        actor = Subject(
            guild_id=guild_id, user_id=int(identity.user_id),
            is_guild_owner=isinstance(guild, dict) and guild.get("is_owner") is True,
        )
        db = getattr(app.state, "database", None)
        if db is None:
            raise HTTPException(status_code=503, detail="Dashboard data storage is unavailable.")
        try:
            async with db.session() as session:
                await RBACService(session).set_role_permission(
                    role_id, payload.permission, payload.enabled, actor,
                )
                await session.commit()
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from None
        except ValueError as exc:
            status = 404 if "not found" in str(exc).lower() else 422
            raise HTTPException(status_code=status, detail=str(exc)) from None
        except SQLAlchemyError:
            log.exception("Dashboard RBAC permission update failed.")
            raise HTTPException(status_code=503, detail="The role permission could not be updated.") from None
        return {"guild_id": str(guild_id), "role_id": role_id, "permission": payload.permission, "enabled": payload.enabled}

    @app.delete("/api/v1/guilds/{guild_id}/rbac/roles/{role_id}", status_code=204, tags=["dashboard"])
    async def delete_dashboard_role(guild_id: int, role_id: int, request: Request) -> Response:
        if not 1 <= role_id <= MAX_POSTGRES_INTEGER:
            raise HTTPException(status_code=404, detail="Role not found.")
        workspace = await guild_workspace(guild_id, request)
        if workspace.get("can_manage_rbac") is not True:
            raise HTTPException(status_code=403, detail="Missing the rbac.manage permission in Calypsa.")
        session_id = request.cookies.get(SESSION_COOKIE, "")
        store = getattr(app.state, "dashboard_session_store", None)
        if not session_id or store is None:
            raise HTTPException(status_code=401, detail="Authentication required.")
        identity = await require_dashboard_identity(store, session_id)
        if identity is None:
            raise HTTPException(status_code=401, detail="Session is invalid or expired.")
        guild = workspace["guild"]
        actor = Subject(
            guild_id=guild_id, user_id=int(identity.user_id),
            is_guild_owner=isinstance(guild, dict) and guild.get("is_owner") is True,
        )
        db = getattr(app.state, "database", None)
        if db is None:
            raise HTTPException(status_code=503, detail="Dashboard data storage is unavailable.")
        try:
            async with db.session() as session:
                await RBACService(session).delete_role(guild_id, role_id, actor)
                await session.commit()
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from None
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from None
        except SQLAlchemyError:
            log.exception("Dashboard RBAC role deletion failed.")
            raise HTTPException(status_code=503, detail="The role could not be deleted.") from None
        return Response(status_code=204)

    @app.get("/api/v1/guilds/{guild_id}/automod", tags=["dashboard"])
    async def get_guild_automod_settings(guild_id: int, request: Request) -> dict[str, object]:
        overview = await guild_overview(guild_id, request)
        if overview.get("can_manage_automod") is not True:
            raise HTTPException(status_code=403, detail="Missing the automod.manage permission in Calypsa.")
        db = getattr(app.state, "database", None)
        if db is None:
            raise HTTPException(status_code=503, detail="Dashboard data storage is unavailable.")
        try:
            async with db.session() as session:
                settings = await session.get(GuildAutoModSettings, guild_id)
                values = {
                    "enabled": bool(settings.enabled) if settings is not None else False,
                    "spam_threshold": int(settings.spam_threshold) if settings is not None else 5,
                    "spam_window_seconds": int(settings.spam_window_seconds) if settings is not None else 8,
                    "mention_limit": int(settings.mention_limit) if settings is not None else 5,
                    "emoji_limit": int(settings.emoji_limit) if settings is not None else 10,
                    "max_attachments": int(settings.max_attachments) if settings is not None else 5,
                    "block_links": bool(settings.block_links) if settings is not None else False,
                    "block_invites": bool(settings.block_invites) if settings is not None else True,
                }
        except SQLAlchemyError:
            log.exception("Dashboard AutoMod settings lookup failed.")
            raise HTTPException(status_code=503, detail="Dashboard AutoMod settings are unavailable.") from None
        return {"guild_id": str(guild_id), "settings": values}

    @app.patch("/api/v1/guilds/{guild_id}/automod", tags=["dashboard"])
    async def update_guild_automod_settings(
        guild_id: int, payload: AutoModSettingsUpdate, request: Request,
    ) -> dict[str, object]:
        overview = await guild_overview(guild_id, request)
        if overview.get("can_manage_automod") is not True:
            raise HTTPException(status_code=403, detail="Missing the automod.manage permission in Calypsa.")
        session_id = request.cookies.get(SESSION_COOKIE, "")
        store = getattr(app.state, "dashboard_session_store", None)
        if not session_id or store is None:
            raise HTTPException(status_code=401, detail="Authentication required.")
        try:
            identity = await require_dashboard_identity(store, session_id)
        except SQLAlchemyError:
            log.exception("Dashboard AutoMod identity lookup failed.")
            raise HTTPException(status_code=503, detail="Dashboard session storage is unavailable.") from None
        if identity is None:
            raise HTTPException(status_code=401, detail="Session is invalid or expired.")
        db = getattr(app.state, "database", None)
        if db is None:
            raise HTTPException(status_code=503, detail="Dashboard data storage is unavailable.")
        values = payload.model_dump()
        try:
            async with db.session() as session:
                settings = await session.get(GuildAutoModSettings, guild_id)
                defaults = {
                    "enabled": False, "spam_threshold": 5, "spam_window_seconds": 8,
                    "mention_limit": 5, "emoji_limit": 10, "max_attachments": 5,
                    "block_links": False, "block_invites": True,
                }
                previous = {
                    key: getattr(settings, key) if settings is not None else default
                    for key, default in defaults.items()
                }
                changes = {
                    key: {"from": previous[key], "to": value}
                    for key, value in values.items()
                    if previous[key] != value
                }
                if changes:
                    if settings is None:
                        settings = GuildAutoModSettings(guild_id=guild_id, **values, updated_by=int(identity.user_id))
                        session.add(settings)
                    else:
                        for key, value in values.items():
                            setattr(settings, key, value)
                        settings.updated_by = int(identity.user_id)
                    session.add(AuditLogEntry(
                        guild_id=guild_id,
                        event_type="dashboard_automod_settings_changed",
                        actor_id=int(identity.user_id),
                        details={"changes": changes},
                    ))
                    await session.commit()
        except SQLAlchemyError:
            log.exception("Dashboard AutoMod settings update failed.")
            raise HTTPException(status_code=503, detail="Dashboard AutoMod settings could not be saved.") from None
        return {"guild_id": str(guild_id), "settings": values, "changed": bool(changes)}


    @app.get("/api/v1/guilds/{guild_id}/automod/rules", tags=["dashboard"])
    async def list_guild_automod_rules(guild_id: int, request: Request) -> dict[str, object]:
        overview = await guild_overview(guild_id, request)
        if overview.get("can_manage_automod") is not True:
            raise HTTPException(status_code=403, detail="Missing the automod.manage permission in Calypsa.")
        db = getattr(app.state, "database", None)
        if db is None:
            raise HTTPException(status_code=503, detail="Dashboard data storage is unavailable.")
        try:
            async with db.session() as session:
                result = await session.scalars(
                    select(AutoModRule).where(AutoModRule.guild_id == guild_id)
                    .order_by(AutoModRule.rule_type, AutoModRule.value)
                )
                rules = list(result.all())
        except SQLAlchemyError:
            log.exception("Dashboard AutoMod rule lookup failed.")
            raise HTTPException(status_code=503, detail="AutoMod rules are unavailable.") from None
        return {"guild_id": str(guild_id), "rules": [
            {"id": int(rule.id), "rule_type": rule.rule_type, "value": rule.value, "enabled": bool(rule.enabled)}
            for rule in rules
        ]}

    @app.post("/api/v1/guilds/{guild_id}/automod/rules", tags=["dashboard"])
    async def create_guild_automod_rule(guild_id: int, payload: AutoModRuleCreate, request: Request) -> dict[str, object]:
        overview = await guild_overview(guild_id, request)
        if overview.get("can_manage_automod") is not True:
            raise HTTPException(status_code=403, detail="Missing the automod.manage permission in Calypsa.")
        session_id = request.cookies.get(SESSION_COOKIE, "")
        store = getattr(app.state, "dashboard_session_store", None)
        if not session_id or store is None:
            raise HTTPException(status_code=401, detail="Authentication required.")
        try:
            identity = await require_dashboard_identity(store, session_id)
        except SQLAlchemyError:
            log.exception("Dashboard AutoMod rule identity lookup failed.")
            raise HTTPException(status_code=503, detail="Dashboard session storage is unavailable.") from None
        if identity is None:
            raise HTTPException(status_code=401, detail="Session is invalid or expired.")
        db = getattr(app.state, "database", None)
        if db is None:
            raise HTTPException(status_code=503, detail="Dashboard data storage is unavailable.")
        try:
            async with db.session() as session:
                existing = await session.scalar(select(AutoModRule).where(
                    AutoModRule.guild_id == guild_id,
                    AutoModRule.rule_type == payload.rule_type,
                    AutoModRule.value == payload.value,
                ))
                if existing is not None:
                    raise HTTPException(status_code=409, detail="That AutoMod rule already exists.")
                rule = AutoModRule(
                    guild_id=guild_id, rule_type=payload.rule_type, value=payload.value,
                    enabled=True, created_by=int(identity.user_id),
                )
                session.add(rule)
                await session.flush()
                session.add(AuditLogEntry(
                    guild_id=guild_id, event_type="dashboard_automod_rule_created",
                    actor_id=int(identity.user_id),
                    details={"rule_id": int(rule.id), "rule_type": rule.rule_type, "value": rule.value},
                ))
                await session.commit()
        except HTTPException:
            raise
        except SQLAlchemyError:
            log.exception("Dashboard AutoMod rule creation failed.")
            raise HTTPException(status_code=503, detail="The AutoMod rule could not be created.") from None
        return {"guild_id": str(guild_id), "rule": {
            "id": int(rule.id), "rule_type": rule.rule_type, "value": rule.value, "enabled": bool(rule.enabled),
        }}


    @app.patch("/api/v1/guilds/{guild_id}/automod/rules/{rule_id}", tags=["dashboard"])
    async def update_guild_automod_rule(
        guild_id: int, rule_id: int, payload: AutoModRuleEnabledUpdate, request: Request,
    ) -> dict[str, object]:
        if not 1 <= rule_id <= MAX_POSTGRES_INTEGER:
            raise HTTPException(status_code=404, detail="AutoMod rule not found.")
        overview = await guild_overview(guild_id, request)
        if overview.get("can_manage_automod") is not True:
            raise HTTPException(status_code=403, detail="Missing the automod.manage permission in Calypsa.")
        session_id = request.cookies.get(SESSION_COOKIE, "")
        store = getattr(app.state, "dashboard_session_store", None)
        if not session_id or store is None:
            raise HTTPException(status_code=401, detail="Authentication required.")
        try:
            identity = await require_dashboard_identity(store, session_id)
        except SQLAlchemyError:
            log.exception("Dashboard AutoMod rule identity lookup failed.")
            raise HTTPException(status_code=503, detail="Dashboard session storage is unavailable.") from None
        if identity is None:
            raise HTTPException(status_code=401, detail="Session is invalid or expired.")
        db = getattr(app.state, "database", None)
        if db is None:
            raise HTTPException(status_code=503, detail="Dashboard data storage is unavailable.")
        try:
            async with db.session() as session:
                rule = await session.scalar(select(AutoModRule).where(
                    AutoModRule.guild_id == guild_id, AutoModRule.id == rule_id,
                ))
                if rule is None:
                    raise HTTPException(status_code=404, detail="AutoMod rule not found.")
                before = bool(rule.enabled)
                if before != payload.enabled:
                    rule.enabled = payload.enabled
                    session.add(AuditLogEntry(
                        guild_id=guild_id, event_type="dashboard_automod_rule_updated",
                        actor_id=int(identity.user_id),
                        details={"rule_id": int(rule.id), "rule_type": rule.rule_type,
                                 "value": rule.value, "changes": {"enabled": {"before": before, "after": payload.enabled}}},
                    ))
                    await session.commit()
        except HTTPException:
            raise
        except SQLAlchemyError:
            log.exception("Dashboard AutoMod rule update failed.")
            raise HTTPException(status_code=503, detail="The AutoMod rule could not be updated.") from None
        return {"guild_id": str(guild_id), "rule": {
            "id": int(rule.id), "rule_type": rule.rule_type, "value": rule.value, "enabled": bool(rule.enabled),
        }}

    @app.delete("/api/v1/guilds/{guild_id}/automod/rules/{rule_id}", status_code=204, tags=["dashboard"])
    async def delete_guild_automod_rule(guild_id: int, rule_id: int, request: Request) -> Response:
        if not 1 <= rule_id <= MAX_POSTGRES_INTEGER:
            raise HTTPException(status_code=404, detail="AutoMod rule not found.")
        overview = await guild_overview(guild_id, request)
        if overview.get("can_manage_automod") is not True:
            raise HTTPException(status_code=403, detail="Missing the automod.manage permission in Calypsa.")
        session_id = request.cookies.get(SESSION_COOKIE, "")
        store = getattr(app.state, "dashboard_session_store", None)
        if not session_id or store is None:
            raise HTTPException(status_code=401, detail="Authentication required.")
        try:
            identity = await require_dashboard_identity(store, session_id)
        except SQLAlchemyError:
            log.exception("Dashboard AutoMod rule identity lookup failed.")
            raise HTTPException(status_code=503, detail="Dashboard session storage is unavailable.") from None
        if identity is None:
            raise HTTPException(status_code=401, detail="Session is invalid or expired.")
        db = getattr(app.state, "database", None)
        if db is None:
            raise HTTPException(status_code=503, detail="Dashboard data storage is unavailable.")
        try:
            async with db.session() as session:
                rule = await session.scalar(select(AutoModRule).where(
                    AutoModRule.guild_id == guild_id, AutoModRule.id == rule_id,
                ))
                if rule is None:
                    raise HTTPException(status_code=404, detail="AutoMod rule not found.")
                details = {"rule_id": int(rule.id), "rule_type": rule.rule_type, "value": rule.value}
                await session.delete(rule)
                session.add(AuditLogEntry(
                    guild_id=guild_id, event_type="dashboard_automod_rule_deleted",
                    actor_id=int(identity.user_id), details=details,
                ))
                await session.commit()
        except HTTPException:
            raise
        except SQLAlchemyError:
            log.exception("Dashboard AutoMod rule deletion failed.")
            raise HTTPException(status_code=503, detail="The AutoMod rule could not be deleted.") from None
        return Response(status_code=204)

    @app.get("/api/v1/guilds/{guild_id}/security", tags=["dashboard"])
    async def get_guild_security_settings(guild_id: int, request: Request) -> dict[str, object]:
        overview = await guild_overview(guild_id, request)
        if overview.get("can_manage_settings") is not True:
            raise HTTPException(status_code=403, detail="Missing the security.manage permission in Calypsa.")
        db = getattr(app.state, "database", None)
        if db is None:
            raise HTTPException(status_code=503, detail="Dashboard data storage is unavailable.")
        try:
            async with db.session() as session:
                settings = await session.get(GuildSecuritySettings, guild_id)
                values = {
                    "raid_enabled": bool(settings.raid_enabled) if settings is not None else False,
                    "raid_join_threshold": int(settings.raid_join_threshold) if settings is not None else 8,
                    "raid_window_seconds": int(settings.raid_window_seconds) if settings is not None else 10,
                    "anti_nuke_enabled": bool(settings.anti_nuke_enabled) if settings is not None else False,
                    "nuke_action_threshold": int(settings.nuke_action_threshold) if settings is not None else 3,
                    "nuke_window_seconds": int(settings.nuke_window_seconds) if settings is not None else 10,
                    "honeypot_channel_id": str(settings.honeypot_channel_id) if settings is not None and settings.honeypot_channel_id is not None else None,
                    "alert_channel_id": str(settings.alert_channel_id) if settings is not None and settings.alert_channel_id is not None else None,
                }
        except SQLAlchemyError:
            log.exception("Dashboard security settings lookup failed.")
            raise HTTPException(status_code=503, detail="Dashboard security settings are unavailable.") from None
        return {"guild_id": str(guild_id), "settings": values}

    @app.patch("/api/v1/guilds/{guild_id}/security", tags=["dashboard"])
    async def update_guild_security_settings(
        guild_id: int, payload: SecuritySettingsUpdate, request: Request,
    ) -> dict[str, object]:
        overview = await guild_overview(guild_id, request)
        if overview.get("can_manage_settings") is not True:
            raise HTTPException(status_code=403, detail="Missing the security.manage permission in Calypsa.")
        session_id = request.cookies.get(SESSION_COOKIE, "")
        store = getattr(app.state, "dashboard_session_store", None)
        if not session_id or store is None:
            raise HTTPException(status_code=401, detail="Authentication required.")
        try:
            identity = await require_dashboard_identity(store, session_id)
        except SQLAlchemyError:
            log.exception("Dashboard security settings identity lookup failed.")
            raise HTTPException(status_code=503, detail="Dashboard session storage is unavailable.") from None
        if identity is None:
            raise HTTPException(status_code=401, detail="Session is invalid or expired.")
        db = getattr(app.state, "database", None)
        if db is None:
            raise HTTPException(status_code=503, detail="Dashboard data storage is unavailable.")
        response_values = payload.model_dump()
        values = {
            key: int(value) if key in {"honeypot_channel_id", "alert_channel_id"} and value is not None else value
            for key, value in response_values.items()
        }
        try:
            async with db.session() as session:
                settings = await session.get(GuildSecuritySettings, guild_id)
                previous = {
                    "raid_enabled": bool(settings.raid_enabled) if settings is not None else False,
                    "raid_join_threshold": int(settings.raid_join_threshold) if settings is not None else 8,
                    "raid_window_seconds": int(settings.raid_window_seconds) if settings is not None else 10,
                    "anti_nuke_enabled": bool(settings.anti_nuke_enabled) if settings is not None else False,
                    "nuke_action_threshold": int(settings.nuke_action_threshold) if settings is not None else 3,
                    "nuke_window_seconds": int(settings.nuke_window_seconds) if settings is not None else 10,
                    "honeypot_channel_id": settings.honeypot_channel_id if settings is not None else None,
                    "alert_channel_id": settings.alert_channel_id if settings is not None else None,
                }
                changes = {
                    key: {"from": previous[key], "to": value}
                    for key, value in values.items()
                    if previous[key] != value
                }
                if changes:
                    if settings is None:
                        settings = GuildSecuritySettings(guild_id=guild_id, **values, updated_by=int(identity.user_id))
                        session.add(settings)
                    else:
                        for key, value in values.items():
                            setattr(settings, key, value)
                        settings.updated_by = int(identity.user_id)
                    session.add(AuditLogEntry(
                        guild_id=guild_id,
                        event_type="dashboard_security_settings_changed",
                        actor_id=int(identity.user_id),
                        details={"changes": changes},
                    ))
                    await session.commit()
        except SQLAlchemyError:
            log.exception("Dashboard security settings update failed.")
            raise HTTPException(status_code=503, detail="Dashboard security settings could not be saved.") from None
        return {
            "guild_id": str(guild_id),
            "settings": response_values,
            "changed": bool(changes),
        }


    @app.get("/api/v1/guilds/{guild_id}/moderation/cases", tags=["dashboard"])
    async def guild_moderation_cases(
        guild_id: int, request: Request,
        limit: int = Query(default=50, ge=1, le=100),
        before_id: int | None = Query(default=None, ge=1, le=MAX_POSTGRES_INTEGER),
        target_id: str | None = Query(default=None, min_length=1, max_length=19, pattern=r"^[0-9]{1,19}$"),
        action: str | None = Query(default=None, min_length=1, max_length=20),
        status: str | None = Query(default=None, min_length=1, max_length=20),
    ) -> dict[str, object]:
        if guild_id <= 0:
            raise HTTPException(status_code=404, detail="Server not found.")
        available = await current_user_guilds(request)
        guild = next((item for item in available["guilds"] if item["id"] == str(guild_id)), None)
        if guild is None:
            raise HTTPException(status_code=404, detail="Server not found.")
        session_id = request.cookies.get(SESSION_COOKIE, "")
        store = getattr(app.state, "dashboard_session_store", None)
        if not session_id or store is None:
            raise HTTPException(status_code=401, detail="Authentication required.")
        try:
            identity = await require_dashboard_identity(store, session_id)
        except SQLAlchemyError:
            log.exception("Dashboard moderation identity lookup failed.")
            raise HTTPException(status_code=503, detail="Dashboard session storage is unavailable.") from None
        if identity is None:
            raise HTTPException(status_code=401, detail="Session is invalid or expired.")
        db = getattr(app.state, "database", None)
        if db is None:
            raise HTTPException(status_code=503, detail="Dashboard moderation storage is unavailable.")
        normalized_action = action.strip().lower() if action is not None else None
        normalized_status = status.strip().lower() if status is not None else None
        if action is not None and (not normalized_action or normalized_action not in {"warn", "timeout", "mute", "unmute", "kick", "ban", "softban"}):
            raise HTTPException(status_code=422, detail="Unsupported moderation action.")
        if status is not None and (not normalized_status or normalized_status not in {"pending", "completed", "failed", "partial"}):
            raise HTTPException(status_code=422, detail="Unsupported moderation case status.")
        target_value = int(target_id) if target_id is not None else None
        if target_value is not None and not 1 <= target_value <= 9_223_372_036_854_775_807:
            raise HTTPException(status_code=422, detail="Target ID is outside the Discord snowflake range.")
        try:
            async with db.session() as session:
                allowed = await check_dashboard_permission(
                    session, guild_id, int(identity.user_id), guild.get("is_owner") is True,
                    "moderation.case.view",
                )
                if not allowed:
                    allowed = await check_dashboard_permission(
                        session, guild_id, int(identity.user_id), guild.get("is_owner") is True,
                        "logs.view",
                    )
                if not allowed:
                    raise HTTPException(
                        status_code=403,
                        detail="Missing Calypsa permission: moderation.case.view or logs.view.",
                    )
                statement = select(ModerationCase).where(ModerationCase.guild_id == guild_id)
                if target_value is not None:
                    statement = statement.where(ModerationCase.target_user_id == target_value)
                if normalized_action is not None:
                    statement = statement.where(ModerationCase.action == normalized_action)
                if normalized_status is not None:
                    statement = statement.where(ModerationCase.status == normalized_status)
                if before_id is not None:
                    statement = statement.where(ModerationCase.id < before_id)
                result = await session.scalars(statement.order_by(ModerationCase.id.desc()).limit(limit + 1))
                rows = list(result.all())
        except HTTPException:
            raise
        except SQLAlchemyError:
            log.exception("Dashboard moderation case lookup failed.")
            raise HTTPException(status_code=503, detail="Moderation case history is unavailable.") from None
        has_more = len(rows) > limit
        rows = rows[:limit]
        return {
            "cases": [{
                "id": row.id, "case_number": row.case_number,
                "target_user_id": str(row.target_user_id),
                "moderator_user_id": str(row.moderator_user_id),
                "action": str(row.action), "reason": str(row.reason)[:1000],
                "status": str(row.status), "duration_seconds": row.duration_seconds,
                "created_at": row.created_at.isoformat() if row.created_at else None,
                "expires_at": row.expires_at.isoformat() if row.expires_at else None,
                "updated_at": row.updated_at.isoformat() if row.updated_at else None,
            } for row in rows],
            "next_cursor": rows[-1].id if has_more and rows else None,
            "filters": {"target_id": target_id, "action": normalized_action, "status": normalized_status},
        }

    @app.get("/api/v1/guilds/{guild_id}/moderation/cases/export", tags=["dashboard"])
    async def guild_moderation_cases_export(
        guild_id: int,
        request: Request,
        target_id: str | None = Query(default=None, min_length=1, max_length=19, pattern=r"^[0-9]{1,19}$"),
        action: str | None = Query(default=None, min_length=1, max_length=20),
        status: str | None = Query(default=None, min_length=1, max_length=20),
    ) -> Response:
        # Reuse the same authentication, current guild access, RBAC and filter path.
        cases = await guild_moderation_cases(
            guild_id, request, limit=5000, before_id=None,
            target_id=target_id, action=action, status=status,
        )
        output = io.StringIO(newline="")
        writer = csv.writer(output, lineterminator="\r\n")
        writer.writerow((
            "id", "case_number", "created_at", "action", "status",
            "target_user_id", "moderator_user_id", "reason",
            "duration_seconds", "expires_at", "updated_at",
        ))
        for item in cases["cases"]:
            writer.writerow(tuple(_safe_csv_cell(item[key]) for key in (
                "id", "case_number", "created_at", "action", "status",
                "target_user_id", "moderator_user_id", "reason",
                "duration_seconds", "expires_at", "updated_at",
            )))
        headers = {"Content-Disposition": f'attachment; filename="calypsa-moderation-cases-{guild_id}.csv"'}
        if cases["next_cursor"] is not None:
            headers["X-Export-Truncated"] = "true"
        return Response(content=output.getvalue(), media_type="text/csv", headers=headers)

    @app.get("/api/v1/guilds/{guild_id}/audit", tags=["dashboard"])
    async def guild_audit_events(
        guild_id: int,
        request: Request,
        limit: int = Query(default=50, ge=1, le=100),
        before_id: int | None = Query(default=None, ge=1, le=2_147_483_647),
        event_type: str | None = Query(default=None, min_length=1, max_length=100),
        actor_id: str | None = Query(default=None, min_length=1, max_length=19, pattern=r"^[0-9]{1,19}$"),
        target_id: str | None = Query(default=None, min_length=1, max_length=19, pattern=r"^[0-9]{1,19}$"),
        from_at: datetime | None = Query(default=None, alias="from"),
        to_at: datetime | None = Query(default=None, alias="to"),
    ) -> dict[str, object]:
        if guild_id <= 0:
            raise HTTPException(status_code=404, detail="Server not found.")
        available = await current_user_guilds(request)
        guild = next((item for item in available["guilds"] if item["id"] == str(guild_id)), None)
        if guild is None:
            raise HTTPException(status_code=404, detail="Server not found.")
        session_id = request.cookies.get(SESSION_COOKIE, "")
        store = getattr(app.state, "dashboard_session_store", None)
        if not session_id or store is None:
            raise HTTPException(status_code=401, detail="Authentication required.")
        try:
            identity = await require_dashboard_identity(store, session_id)
        except SQLAlchemyError:
            log.exception("Dashboard audit identity lookup failed.")
            raise HTTPException(status_code=503, detail="Dashboard session storage is unavailable.") from None
        if identity is None:
            raise HTTPException(status_code=401, detail="Session is invalid or expired.")
        db = getattr(app.state, "database", None)
        if db is None:
            raise HTTPException(status_code=503, detail="Dashboard audit storage is unavailable.")
        try:
            async with db.session() as session:
                allowed = await check_dashboard_permission(
                    session, guild_id, int(identity.user_id), guild.get("is_owner") is True,
                    "logs.view",
                )
                if not allowed:
                    raise HTTPException(status_code=403, detail="Missing the logs.view permission in Calypsa.")
                statement = select(AuditLogEntry).where(AuditLogEntry.guild_id == guild_id)
                normalized_event_type = event_type.strip().lower() if event_type is not None else None
                if event_type is not None and not normalized_event_type:
                    raise HTTPException(status_code=422, detail="Event type cannot be empty.")
                actor_value = int(actor_id) if actor_id is not None else None
                target_value = int(target_id) if target_id is not None else None
                if actor_value is not None and not 1 <= actor_value <= 9_223_372_036_854_775_807:
                    raise HTTPException(status_code=422, detail="Actor ID is outside the Discord snowflake range.")
                if target_value is not None and not 1 <= target_value <= 9_223_372_036_854_775_807:
                    raise HTTPException(status_code=422, detail="Target ID is outside the Discord snowflake range.")
                if from_at is not None and from_at.tzinfo is None:
                    from_at = from_at.replace(tzinfo=UTC)
                if to_at is not None and to_at.tzinfo is None:
                    to_at = to_at.replace(tzinfo=UTC)
                if from_at is not None and to_at is not None and from_at > to_at:
                    raise HTTPException(status_code=422, detail="The audit date range is invalid.")
                if normalized_event_type is not None:
                    statement = statement.where(AuditLogEntry.event_type == normalized_event_type)
                if actor_value is not None:
                    statement = statement.where(AuditLogEntry.actor_id == actor_value)
                if target_value is not None:
                    statement = statement.where(AuditLogEntry.target_id == target_value)
                if from_at is not None:
                    statement = statement.where(AuditLogEntry.created_at >= from_at)
                if to_at is not None:
                    statement = statement.where(AuditLogEntry.created_at <= to_at)
                if before_id is not None:
                    statement = statement.where(AuditLogEntry.id < before_id)
                result = await session.scalars(
                    statement.order_by(AuditLogEntry.id.desc())
                    .limit(limit + 1)
                )
                rows = list(result.all())
        except HTTPException:
            raise
        except SQLAlchemyError:
            log.exception("Dashboard audit event lookup failed.")
            raise HTTPException(status_code=503, detail="Dashboard audit history is unavailable.") from None
        has_more = len(rows) > limit
        rows = rows[:limit]
        events = [{
            "id": row.id,
            "event_type": str(row.event_type)[:100],
            "actor_id": str(row.actor_id) if row.actor_id is not None else None,
            "target_id": str(row.target_id) if row.target_id is not None else None,
            "details": _safe_audit_details(row.details),
            "created_at": row.created_at.isoformat() if row.created_at is not None else None,
        } for row in rows]
        return {
            "events": events,
            "next_cursor": rows[-1].id if has_more and rows else None,
            "filters": {
                "event_type": event_type.strip().lower() if event_type else None,
                "actor_id": actor_id,
                "target_id": target_id,
                "from": from_at.isoformat() if from_at is not None else None,
                "to": to_at.isoformat() if to_at is not None else None,
            },
        }


    @app.get("/api/v1/guilds/{guild_id}/audit/export", tags=["dashboard"])
    async def guild_audit_export(
        guild_id: int,
        request: Request,
        event_type: str | None = Query(default=None, min_length=1, max_length=100),
        actor_id: str | None = Query(default=None, min_length=1, max_length=19, pattern=r"^[0-9]{1,19}$"),
        target_id: str | None = Query(default=None, min_length=1, max_length=19, pattern=r"^[0-9]{1,19}$"),
        from_at: datetime | None = Query(default=None, alias="from"),
        to_at: datetime | None = Query(default=None, alias="to"),
    ) -> Response:
        # Reuse the exact same guild-access, logs.view, filter and redaction path.
        audit = await guild_audit_events(
            guild_id, request, limit=5000, before_id=None,
            event_type=event_type, actor_id=actor_id, target_id=target_id, from_at=from_at, to_at=to_at,
        )
        output = io.StringIO(newline="")
        writer = csv.writer(output, lineterminator="\r\n")
        writer.writerow(("id", "created_at", "event_type", "actor_id", "target_id", "details"))
        for event in audit["events"]:
            writer.writerow((
                _safe_csv_cell(event["id"]),
                _safe_csv_cell(event["created_at"]),
                _safe_csv_cell(event["event_type"]),
                _safe_csv_cell(event["actor_id"]),
                _safe_csv_cell(event["target_id"]),
                _safe_csv_cell(json.dumps(event["details"], ensure_ascii=True, separators=(",", ":"))),
            ))
        headers = {"Content-Disposition": f'attachment; filename="calypsa-audit-{guild_id}.csv"'}
        if audit["next_cursor"] is not None:
            headers["X-Export-Truncated"] = "true"
        return Response(content=output.getvalue(), media_type="text/csv", headers=headers)

    @app.patch("/api/v1/guilds/{guild_id}/settings", tags=["dashboard"])
    async def update_guild_settings(
        guild_id: int, payload: GuildSettingsUpdate, request: Request,
    ) -> dict[str, object]:
        overview = await guild_overview(guild_id, request)
        guild = overview["guild"]
        if not isinstance(guild, dict) or overview.get("can_manage_settings") is not True:
            raise HTTPException(
                status_code=403,
                detail="Missing the security.manage permission in Calypsa.",
            )
        session_id = request.cookies.get(SESSION_COOKIE, "")
        store = getattr(app.state, "dashboard_session_store", None)
        if not session_id or store is None:
            raise HTTPException(status_code=401, detail="Authentication required.")
        try:
            identity = await require_dashboard_identity(store, session_id)
        except SQLAlchemyError:
            log.exception("Dashboard session identity lookup failed.")
            raise HTTPException(status_code=503, detail="Dashboard session storage is unavailable.") from None
        if identity is None:
            raise HTTPException(status_code=401, detail="Session is invalid or expired.")
        db = getattr(app.state, "database", None)
        if db is None:
            raise HTTPException(status_code=503, detail="Dashboard data storage is unavailable.")
        try:
            async with db.session() as session:
                settings = await session.get(GuildSettings, guild_id)
                previous = bool(settings.is_enabled) if settings is not None else None
                changed = previous != payload.enabled
                if changed:
                    if settings is None:
                        settings = GuildSettings(guild_id=guild_id, is_enabled=payload.enabled)
                        session.add(settings)
                    else:
                        settings.is_enabled = payload.enabled
                    session.add(AuditLogEntry(
                        guild_id=guild_id,
                        event_type="dashboard_guild_settings_changed",
                        actor_id=int(identity.user_id),
                        details={"setting": "is_enabled", "previous": previous, "enabled": payload.enabled},
                    ))
                    await session.commit()
        except SQLAlchemyError:
            log.exception("Dashboard guild settings update failed.")
            raise HTTPException(status_code=503, detail="Dashboard settings could not be saved.") from None
        return {
            "guild_id": str(guild_id),
            "enabled": payload.enabled,
            "changed": changed,
        }

    @app.post("/auth/logout", status_code=204, tags=["authentication"])
    async def logout(request: Request) -> Response:
        secure = session_cookie_secure(request)
        token = request.cookies.get(SESSION_COOKIE, "")
        store = getattr(app.state, "dashboard_session_store", None)
        if token and store is not None:
            try:
                await store.revoke(token)
            except DashboardSessionError:
                # Malformed or tampered cookies are already unauthenticated;
                # still clear the browser cookie and complete logout.
                pass
            except SQLAlchemyError:
                log.exception("Dashboard session revocation failed.")
                raise HTTPException(status_code=503, detail="Dashboard session storage is unavailable.") from None
        response = Response(status_code=204)
        response.delete_cookie(SESSION_COOKIE, path="/", secure=secure, httponly=True, samesite="lax")
        return response


    async def dashboard_operation_access(
        request: Request, guild_id: int, requested_permissions: tuple[str, ...],
    ) -> tuple[Any, int, dict[str, Any], dict[str, bool]]:
        """Revalidate OAuth guild access, session identity and Calypsa RBAC for every operation."""
        if guild_id <= 0 or not requested_permissions:
            raise HTTPException(status_code=404, detail="Server not found.")
        available = await current_user_guilds(request)
        guild = next((item for item in available["guilds"] if item["id"] == str(guild_id)), None)
        if guild is None:
            raise HTTPException(status_code=404, detail="Server not found.")
        session_id = request.cookies.get(SESSION_COOKIE, "")
        store = getattr(app.state, "dashboard_session_store", None)
        if not session_id or store is None:
            raise HTTPException(status_code=401, detail="Authentication required.")
        identity = await require_dashboard_identity(store, session_id)
        db = getattr(app.state, "database", None)
        if db is None:
            raise HTTPException(status_code=503, detail="Dashboard data storage is unavailable.")
        user_id = int(identity.user_id)
        owner = guild.get("is_owner") is True
        try:
            async with db.session() as session:
                permissions = {
                    permission: await check_dashboard_permission(
                        session, guild_id, user_id, owner, permission,
                    )
                    for permission in dict.fromkeys(requested_permissions)
                }
        except SQLAlchemyError:
            log.exception("Dashboard operation permission lookup failed.")
            raise HTTPException(status_code=503, detail="Dashboard permissions are temporarily unavailable.") from None
        return db, user_id, guild, permissions

    register_dashboard_operations_routes(app, dashboard_operation_access)

    register_dashboard_extension_routes(app, dashboard_operation_access)

    app.add_middleware(DashboardRequestLimitsMiddleware)
    return app


def api_runtime_settings(environ: Mapping[str, str] | None = None) -> tuple[str, int]:
    """Resolve standalone API bind settings, preferring the platform-provided PORT."""
    values = os.environ if environ is None else environ
    host = (values.get("API_HOST") or "0.0.0.0").strip()
    raw_port = values.get("PORT") or values.get("API_PORT") or "8000"
    try:
        port = int(raw_port)
    except (TypeError, ValueError) as exc:
        raise ValueError("API port must be an integer between 1 and 65535.") from exc
    if not host or not 1 <= port <= 65535:
        raise ValueError("API host must be non-empty and port must be between 1 and 65535.")
    return host, port


def run() -> None:
    """Launch the independent dashboard API process through Uvicorn."""
    import uvicorn

    host, port = api_runtime_settings()
    # Build the ASGI application explicitly: this module exposes create_app(), not a module-level app.
    application = create_app()
    uvicorn.run(
        application, host=host, port=port,
        log_level="info", access_log=False,
    )
