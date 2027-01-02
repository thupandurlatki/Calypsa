"""Additional authenticated dashboard controls for Calypsa features that predate the Operations Center."""
from __future__ import annotations

import asyncio
import logging
import math
import os
import re
import unicodedata
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any, Literal
from urllib.parse import quote

import httpx
import discord

from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, StrictStr
from sqlalchemy import and_, func, or_, select
from sqlalchemy.exc import SQLAlchemyError

from calypsa.audit_logging import AuditLogService
from calypsa.community import CommunityService
from calypsa.community_workflows import CommunityWorkflowService
from calypsa.moderation import ModerationService
from calypsa.models import (
    AuditLogEntry,
    CommunityGiveaway,
    CommunityPoll,
    CommunityReport,
    CommunitySuggestion,
    CommunityTicket,
    CommunityTicketPanel,
    GuildAutoRole,
    PersistedDiscordRole,
    GuildPersistentRoleSettings,
    PersistentDiscordRoleSnapshot,
    GuildCommunitySettings,
    GuildMemberInviteAttribution,
    GuildQuarantineSettings,
    GuildWarningPolicy,
    GuildMuteRoleSettings,
    MemberAFK,
    ModerationBlacklist,
    QuarantineRecord,
    SecurityAllowlist,
    ReactionRole,
    TemporaryDiscordRole,
)
from calypsa.role_lifecycle import (
    RoleLifecycleError,
    RoleLifecycleService,
    reaction_role_panel_access_lock,
)
from calypsa.role_security import has_blocked_self_assignment_permissions
from calypsa.scheduler import SchedulerError, SchedulerService
from calypsa.security_monitor import SecurityError, SecurityService
from calypsa.structure_recovery import StructureRecoveryError, StructureRecoveryService

from calypsa.dashboard_operations import DashboardAccess


log = logging.getLogger(__name__)


class _StrictPayload(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class CommunitySettingsPayload(_StrictPayload):
    suggestion_channel_id: StrictStr | None = None
    report_channel_id: StrictStr | None = None
    welcome_channel_id: StrictStr | None = None
    welcome_message: StrictStr | None = Field(default=None, max_length=1500)
    welcome_dm_message: StrictStr | None = Field(default=None, max_length=1500)
    welcome_include_bots: StrictBool = False
    leave_channel_id: StrictStr | None = None
    leave_message: StrictStr | None = Field(default=None, max_length=1500)
    boost_channel_id: StrictStr | None = None
    boost_message: StrictStr | None = Field(default=None, max_length=1500)

class CounterPayload(_StrictPayload):
    channel_id: StrictStr
    metric: StrictStr
    label_format: StrictStr


class CustomCommandPayload(_StrictPayload):
    trigger: StrictStr
    response: StrictStr
    cooldown_seconds: StrictInt = 0


class StarboardPayload(_StrictPayload):
    enabled: StrictBool = True
    channel_id: StrictStr | None = None
    emoji: StrictStr = "⭐"
    threshold: StrictInt = 3


class StickyPayload(_StrictPayload):
    channel_id: StrictStr
    content: StrictStr

class PollCreatePayload(_StrictPayload):
    channel_id: StrictStr
    question: StrictStr
    options: list[StrictStr]
    duration_seconds: StrictInt


class GiveawayCreatePayload(_StrictPayload):
    channel_id: StrictStr
    prize: StrictStr
    winner_count: StrictInt
    duration_seconds: StrictInt


class TicketSettingsPayload(_StrictPayload):
    category_id: StrictStr | None = None
    staff_role_id: StrictStr | None = None
    transcript_channel_id: StrictStr | None = None

class TicketClosePayload(_StrictPayload):
    channel_id: StrictStr


class ChannelActionPayload(_StrictPayload):
    action: Literal[
        "lock", "unlock", "slowmode", "purge",
        "lockdown_full", "lockdown_slow", "lockdown_disable",
    ]
    channel_id: StrictStr | None = None
    slowmode_seconds: StrictInt | None = None
    amount: StrictInt | None = None
    confirmation: StrictStr | None = None


class ModStatsQueryPayload(_StrictPayload):
    moderator_user_id: StrictStr | None = None


class SuggestionReviewPayload(_StrictPayload):
    status: StrictStr
    note: StrictStr = ""


class ReportStatusPayload(_StrictPayload):
    status: StrictStr


class AutorolePayload(_StrictPayload):
    role_id: StrictStr


class PersistentRolesPayload(_StrictPayload):
    enabled: StrictBool


class ReactionRolePayload(_StrictPayload):
    channel_id: StrictStr
    message_id: StrictStr
    emoji: StrictStr
    role_id: StrictStr


class ReactionPanelOptionPayload(_StrictPayload):
    emoji: StrictStr = ""
    label: StrictStr
    role_id: StrictStr


class ReactionPanelPayload(_StrictPayload):
    channel_id: StrictStr
    title: StrictStr = "Choose your roles"
    description: StrictStr = ""
    panel_type: Literal["reaction", "buttons", "select"]
    selection_mode: Literal["multi", "unique"] = "multi"
    options: list[ReactionPanelOptionPayload]


class TicketPanelPublishPayload(_StrictPayload):
    channel_id: StrictStr


class TemporaryRolePayload(_StrictPayload):
    user_id: StrictStr
    role_id: StrictStr
    duration_seconds: StrictInt


class PersistedRolePayload(_StrictPayload):
    user_id: StrictStr
    role_id: StrictStr


class RecoveryAuthorizationPayload(_StrictPayload):
    snapshot_id: StrictInt
    expires_seconds: StrictInt = 300


class RecoveryRestorePayload(_StrictPayload):
    token: StrictStr
    reason: StrictStr
    confirmation: StrictStr


class AuditSettingsPayload(_StrictPayload):
    log_channel_id: StrictStr | None = None
    enabled: StrictBool = True
    retention_days: StrictInt | None = None
    reliability_alerts_enabled: StrictBool | None = None
    reliability_cooldown_seconds: StrictInt | None = Field(default=None, ge=60, le=86400)


class AuditRetryPayload(_StrictPayload):
    confirmation: StrictStr


class VoiceTestPayload(_StrictPayload):
    channel_id: StrictStr


class QuarantineActionPayload(_StrictPayload):
    action: StrictStr
    role_id: StrictStr | None = None
    min_age_days: StrictInt | None = None
    target_user_id: StrictStr | None = None

class WarningPolicyPayload(_StrictPayload):
    enabled: StrictBool
    threshold: StrictInt = 3
    window_days: StrictInt = 30
    timeout_minutes: StrictInt = 60


class MuteRolePayload(_StrictPayload):
    role_id: StrictStr


class BlacklistPayload(_StrictPayload):
    user_id: StrictStr
    reason: StrictStr


class AllowlistPayload(_StrictPayload):
    user_id: StrictStr
    reason: StrictStr = ""


def _snowflake(value: str | None, field: str) -> int | None:
    if value is None:
        return None
    if (
        not value.isascii()
        or not value.isdecimal()
        or len(value) > 19
        or (len(value) > 1 and value.startswith("0"))
        or not 1 <= int(value) <= 9_223_372_036_854_775_807
    ):
        raise HTTPException(status_code=422, detail=f"{field} must be a valid Discord ID.")
    return int(value)


_AUDIT_FAILURE_CATEGORIES = frozenset({
    "forbidden", "not_found", "timeout", "unexpected_error", "invalid_channel",
    "invalid_payload", "unknown_outcome", "stale_lease_recovered", "manual_retry",
    "rate_limited", "http_unknown",
})
_AUDIT_HTTP_FAILURE_CATEGORY = re.compile(r"^http_(\d{3})(_retry_exhausted)?$")
_AUDIT_OUTBOX_STATUSES = frozenset({"pending", "processing", "failed", "delivered"})
_AUDIT_ATTEMPT_OUTCOMES = frozenset({"processing", "delivered", "retry_scheduled", "failed", "interrupted"})


def _safe_audit_failure_category(value: object) -> str:
    """Return only documented audit failure labels or bounded HTTP status labels."""
    if not isinstance(value, str):
        return "unknown"
    category = value.strip().lower()
    if category in _AUDIT_FAILURE_CATEGORIES:
        return category
    match = _AUDIT_HTTP_FAILURE_CATEGORY.fullmatch(category)
    if match is None:
        return "unknown"
    status = int(match.group(1))
    if not 100 <= status <= 599:
        return "unknown"
    return f"http_{status}{match.group(2) or ''}"


def _safe_audit_label(value: object, allowed: frozenset[str]) -> str:
    if not isinstance(value, str):
        return "unknown"
    normalized = value.strip().lower()
    return normalized if normalized in allowed else "unknown"


def _safe_audit_count_map(value: object, normalize) -> dict[str, int]:
    if not isinstance(value, Mapping):
        raise ValueError("Audit statistics map is invalid.")
    normalized: dict[str, int] = {}
    for key, count in value.items():
        if isinstance(count, bool) or not isinstance(count, int) or count < 0:
            raise ValueError("Audit statistics count is invalid.")
        label = normalize(key)
        normalized[label] = normalized.get(label, 0) + count
    return normalized


def _safe_audit_statistics(value: object) -> dict[str, object]:
    if not isinstance(value, Mapping):
        raise ValueError("Audit statistics are invalid.")
    result = dict(value)
    result["statuses"] = _safe_audit_count_map(
        value.get("statuses"), lambda item: _safe_audit_label(item, _AUDIT_OUTBOX_STATUSES),
    )
    result["failures"] = _safe_audit_count_map(value.get("failures"), _safe_audit_failure_category)
    result["attempts"] = _safe_audit_count_map(
        value.get("attempts"), lambda item: _safe_audit_label(item, _AUDIT_ATTEMPT_OUTCOMES),
    )
    return result


def _audit_diagnostic_field(record: object, name: str) -> object:
    if isinstance(record, Mapping):
        return record.get(name)
    return getattr(record, name, None)


def _strict_audit_integer(value: object, *, minimum: int = 0) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise ValueError("Audit diagnostic integer is invalid.")
    return value


def _audit_timestamp(value: object) -> str | None:
    if value is None:
        return None
    if not isinstance(value, datetime):
        raise ValueError("Audit diagnostic timestamp is invalid.")
    return _iso(value)


def _serialize_audit_notification_diagnostics(
    diagnostics: object, requested_outbox_id: int,
) -> dict[str, object]:
    if not isinstance(diagnostics, Mapping) or diagnostics.get("status") != "failed":
        raise ValueError("Audit diagnostic result is invalid.")
    outbox_id = _strict_audit_integer(diagnostics.get("outbox_id"), minimum=1)
    channel_id = _strict_audit_integer(diagnostics.get("channel_id"), minimum=1)
    attempts = _strict_audit_integer(diagnostics.get("attempts"), minimum=0)
    if outbox_id != requested_outbox_id:
        raise ValueError("Audit diagnostic scope is invalid.")
    history = diagnostics.get("history")
    if not isinstance(history, (list, tuple)):
        raise ValueError("Audit diagnostic history is invalid.")
    serialized_history = []
    for attempt in history:
        attempt_id = _strict_audit_integer(_audit_diagnostic_field(attempt, "id"), minimum=1)
        attempt_number = _strict_audit_integer(
            _audit_diagnostic_field(attempt, "attempt_number"), minimum=1,
        )
        retry_delay = _audit_diagnostic_field(attempt, "retry_delay_seconds")
        if retry_delay is not None:
            if isinstance(retry_delay, bool) or not isinstance(retry_delay, (int, float)):
                raise ValueError("Audit retry delay is invalid.")
            if not math.isfinite(float(retry_delay)) or retry_delay < 0:
                raise ValueError("Audit retry delay is invalid.")
            retry_delay = float(retry_delay)
        serialized_history.append({
            "id": attempt_id,
            "attempt_number": attempt_number,
            "outcome": _safe_audit_label(
                _audit_diagnostic_field(attempt, "outcome"), _AUDIT_ATTEMPT_OUTCOMES,
            ),
            "failure_category": _safe_audit_failure_category(
                _audit_diagnostic_field(attempt, "failure_category"),
            ) if _audit_diagnostic_field(attempt, "failure_category") is not None else None,
            "retry_delay_seconds": retry_delay,
            "started_at": _audit_timestamp(_audit_diagnostic_field(attempt, "started_at")),
            "finished_at": _audit_timestamp(_audit_diagnostic_field(attempt, "finished_at")),
        })
    serialized_history.sort(key=lambda attempt: attempt["id"], reverse=True)
    serialized_history = serialized_history[:20]
    return {
        "outbox_id": outbox_id,
        "channel_id": str(channel_id),
        "status": _safe_audit_label(diagnostics.get("status"), _AUDIT_OUTBOX_STATUSES),
        "attempts": attempts,
        "failure_category": _safe_audit_failure_category(diagnostics.get("failure_category"))
            if diagnostics.get("failure_category") is not None else None,
        "created_at": _audit_timestamp(diagnostics.get("created_at")),
        "available_at": _audit_timestamp(diagnostics.get("available_at")),
        "delivered_at": _audit_timestamp(diagnostics.get("delivered_at")),
        "history": serialized_history,
    }


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if isinstance(value, datetime) else None


def _account_age_days_at_join(
    account_created_at: datetime | None,
    joined_at: datetime | None,
) -> int | None:
    """Compute the account's age on the join date without assuming timezone data."""
    if not isinstance(account_created_at, datetime) or not isinstance(joined_at, datetime):
        return None
    created = account_created_at if account_created_at.tzinfo else account_created_at.replace(tzinfo=UTC)
    joined = joined_at if joined_at.tzinfo else joined_at.replace(tzinfo=UTC)
    age = joined - created
    if age.total_seconds() < 0:
        return None
    return age.days


def _serialize_ticket_panel(row: CommunityTicketPanel) -> dict[str, object]:
    return {
        "id": int(row.id), "channel_id": str(row.channel_id), "message_id": str(row.message_id),
        "created_by": str(row.created_by), "is_active": bool(row.is_active),
        "created_at": _iso(row.created_at),
    }


def _serialize_community(
    settings, suggestions, reports, polls, giveaways, tickets, afk, invites,
    invite_leaderboard: list[dict[str, int]] | None = None,
    ticket_panels: list[CommunityTicketPanel] | None = None,
    ticket_settings=None,
    ticket_summary: dict[str, int] | None = None,
) -> dict[str, object]:
    return {
        "settings": {
            "suggestion_channel_id": str(settings.suggestion_channel_id) if settings and settings.suggestion_channel_id else None,
            "report_channel_id": str(settings.report_channel_id) if settings and settings.report_channel_id else None,
            "welcome_channel_id": str(settings.welcome_channel_id) if settings and settings.welcome_channel_id else None,
            "welcome_message": settings.welcome_message if settings else None,
            "welcome_dm_message": settings.welcome_dm_message if settings else None,
            "welcome_include_bots": bool(settings.welcome_include_bots) if settings else False,
            "leave_channel_id": str(settings.leave_channel_id) if settings and settings.leave_channel_id else None,
            "leave_message": settings.leave_message if settings else None,
            "boost_channel_id": str(settings.boost_channel_id) if settings and settings.boost_channel_id else None,
            "boost_message": settings.boost_message if settings else None,
        },
        "suggestions": [{
            "id": int(row.id), "author_id": str(row.author_id), "channel_id": str(row.channel_id),
            "message_id": str(row.message_id), "content": str(row.content)[:1500],
            "status": str(row.status), "reviewed_by": str(row.reviewed_by) if row.reviewed_by else None,
            "created_at": _iso(row.created_at), "reviewed_at": _iso(row.reviewed_at),
        } for row in suggestions],
        "reports": [{
            "id": int(row.id), "reporter_id": str(row.reporter_id), "target_id": str(row.target_id),
            "channel_id": str(row.channel_id), "message_id": str(row.message_id),
            "reason": str(row.reason)[:1000], "status": str(row.status), "created_at": _iso(row.created_at),
        } for row in reports],
        "polls": [{
            "id": int(row.id), "channel_id": str(row.channel_id), "message_id": str(row.message_id),
            "creator_id": str(row.creator_id), "question": str(row.question)[:250],
            "options": list(row.options or []), "ends_at": _iso(row.ends_at), "created_at": _iso(row.created_at),
        } for row in polls],
        "giveaways": [{
            "id": int(row.id), "channel_id": str(row.channel_id), "message_id": str(row.message_id),
            "host_id": str(row.host_id), "prize": str(row.prize)[:200], "winner_count": int(row.winner_count),
            "entrants": len(row.entrants or []), "winners": [str(x) for x in (row.winners or [])],
            "ends_at": _iso(row.ends_at), "ended_at": _iso(row.ended_at), "created_at": _iso(row.created_at),
        } for row in giveaways],
        "tickets": [{
            "id": int(row.id), "channel_id": str(row.channel_id), "opener_id": str(row.opener_id),
            "status": str(row.status), "closed_by": str(row.closed_by) if row.closed_by else None,
            "created_at": _iso(row.created_at), "closed_at": _iso(row.closed_at),
            "has_transcript": bool(row.transcript),
        } for row in tickets],
        "ticket_panels": [_serialize_ticket_panel(row) for row in (ticket_panels or [])],
        "ticket_settings": {
            "category_id": str(ticket_settings.category_id) if ticket_settings and ticket_settings.category_id else None,
            "staff_role_id": str(ticket_settings.staff_role_id) if ticket_settings and ticket_settings.staff_role_id else None,
            "transcript_channel_id": str(ticket_settings.transcript_channel_id) if ticket_settings and ticket_settings.transcript_channel_id else None,
            "updated_by": str(ticket_settings.updated_by) if ticket_settings and ticket_settings.updated_by else None,
            "updated_at": _iso(ticket_settings.updated_at) if ticket_settings else None,
        },
        "ticket_summary": {
            key: int((ticket_summary or {}).get(key, 0))
            for key in ("open_tickets", "closed_tickets", "other_tickets", "active_panels", "inactive_panels")
        },
        "afk": [{
            "user_id": str(row.user_id), "reason": str(row.reason)[:200], "since": _iso(row.since),
        } for row in afk],
        "invites": [{
            "member_id": str(row.member_id),
            "inviter_id": str(row.inviter_id) if row.inviter_id else None,
            "invite_code": row.invite_code,
            "source": str(row.source),
            "joined_at": _iso(row.joined_at),
            "account_created_at": _iso(row.account_created_at),
            "account_age_days_at_join": (
                age_days := _account_age_days_at_join(row.account_created_at, row.joined_at)
            ),
            "new_account_at_join": age_days is not None and age_days < 7,
        } for row in invites],
        "invite_leaderboard": [{
            "inviter_id": str(row["inviter_id"]),
            "invite_count": int(row["invite_count"]),
        } for row in (invite_leaderboard or [])],
    }



DISCORD_API_BASE = "https://discord.com/api/v10"
DISCORD_MANAGE_ROLES = 1 << 28


async def _discord_api_request(
    method: str,
    path: str,
    *,
    payload: dict[str, object] | None = None,
    allow_not_found: bool = False,
) -> Any:
    """Call Discord with the private bot token held only by the API service."""
    token = os.getenv("DISCORD_BOT_TOKEN", "").strip()
    if not token:
        raise HTTPException(status_code=503, detail="The Discord bot connection is not configured on the dashboard API.")
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(12.0, connect=4.0)) as client:
            response = await client.request(
                method,
                f"{DISCORD_API_BASE}{path}",
                headers={"Authorization": f"Bot {token}"},
                json=payload,
            )
    except httpx.RequestError:
        raise HTTPException(status_code=503, detail="Discord could not be reached. Please try again.") from None
    if response.status_code == 404 and allow_not_found:
        return None
    if response.status_code == 403:
        raise HTTPException(status_code=403, detail="Calypsa lacks the Discord permission required for this panel operation.") from None
    if response.status_code == 404:
        raise HTTPException(status_code=404, detail="The selected Discord channel, role or message no longer exists.") from None
    if response.status_code == 429:
        raise HTTPException(status_code=503, detail="Discord rate-limited this request. Please try again shortly.") from None
    if response.status_code >= 400:
        raise HTTPException(status_code=502, detail="Discord rejected the reaction-role panel request.") from None
    if response.status_code == 204 or not response.content:
        return None
    try:
        return response.json()
    except ValueError:
        raise HTTPException(status_code=502, detail="Discord returned an invalid response.") from None


def _panel_emoji_component(value: str) -> dict[str, object] | None:
    clean = value.strip()
    if not clean:
        return None
    custom = re.fullmatch(r"<(a?):([A-Za-z0-9_]{2,32}):(\d{1,20})>", clean)
    if custom:
        return {
            "name": custom.group(2),
            "id": custom.group(3),
            "animated": bool(custom.group(1)),
        }
    return {"name": clean}


def _reaction_panel_emoji_identity(value: str) -> str:
    """Return the same duplicate key used by the Dashboard role-panel validator."""
    clean = unicodedata.normalize("NFC", value.strip())
    custom = _panel_emoji_component(clean)
    if custom is not None and custom.get("id"):
        return f"discord:{custom['id']}"
    # VS16 selects emoji presentation but does not change the underlying emoji.
    return f"unicode:{clean.replace(chr(0xFE0F), '').lower()}"


def _legacy_reaction_emoji_candidate_filter(panel_emojis: list[str]) -> Any | None:
    """Build a bounded DB-side prefilter for possible legacy/panel emoji collisions.

    Python performs the final identity comparison. This predicate keeps the
    endpoint from loading every legacy row attached to a panel message just to
    discard unrelated emojis afterwards.
    """
    unicode_candidates: set[str] = set()
    custom_ids: set[str] = set()
    for value in panel_emojis:
        clean = unicodedata.normalize("NFC", value.strip())
        custom = _panel_emoji_component(clean)
        if custom is not None and custom.get("id"):
            # Discord custom emoji identity is its stable snowflake, not its
            # display name or animated/static presentation.
            custom_ids.add(str(custom["id"]))
            continue
        normalized = clean.replace(chr(0xFE0F), "").lower()
        if normalized:
            unicode_candidates.add(normalized)
            # Match canonical-equivalent values stored before normalization.
            unicode_candidates.add(unicodedata.normalize("NFD", normalized))

    predicates = []
    if unicode_candidates:
        stored_unicode = func.lower(
            func.replace(func.trim(ReactionRole.emoji), chr(0xFE0F), "")
        )
        predicates.append(stored_unicode.in_(tuple(sorted(unicode_candidates))))
    predicates.extend(
        ReactionRole.emoji.endswith(f":{emoji_id}>")
        for emoji_id in sorted(custom_ids)
    )
    return or_(*predicates) if predicates else None


def _legacy_reaction_panel_candidate_filter(
    panel_emojis_by_message: dict[int, list[str]],
) -> Any | None:
    """Match each candidate emoji only against its own published panel message."""
    predicates = []
    for message_id, emojis in sorted(panel_emojis_by_message.items()):
        emoji_filter = _legacy_reaction_emoji_candidate_filter(emojis)
        if emoji_filter is not None:
            predicates.append(and_(ReactionRole.message_id == message_id, emoji_filter))
    return or_(*predicates) if predicates else None


def _panel_reaction_path_emoji(value: str) -> str:
    clean = value.strip()
    custom = re.fullmatch(r"<a?:([A-Za-z0-9_]{2,32}):(\d{1,20})>", clean)
    raw = f"{custom.group(1)}:{custom.group(2)}" if custom else clean
    return quote(raw, safe="")


def _validate_reaction_panel_channel(channel: Any, guild_id: int) -> None:
    """Reject non-message channels at the API boundary, not only in the Dashboard picker."""
    if not isinstance(channel, dict) or str(channel.get("guild_id")) != str(guild_id):
        raise HTTPException(status_code=422, detail="The selected channel does not belong to this server.")
    try:
        channel_type = int(channel.get("type", -1))
    except (TypeError, ValueError):
        channel_type = -1
    # Discord channel types: 0 = guild text, 5 = guild announcement.
    # Threads, forums, voice, stage, category and DM channels are not valid panel targets.
    if channel_type not in {0, 5}:
        raise HTTPException(
            status_code=422,
            detail="Role panels can only be published in text or announcement channels.",
        )


async def _validate_reaction_panel_targets(guild_id: int, channel_id: int, role_ids: list[int]) -> None:
    channel = await _discord_api_request("GET", f"/channels/{channel_id}")
    _validate_reaction_panel_channel(channel, guild_id)
    roles = await _discord_api_request("GET", f"/guilds/{guild_id}/roles")
    current_user = await _discord_api_request("GET", "/users/@me")
    bot_member = await _discord_api_request("GET", f"/guilds/{guild_id}/members/{current_user['id']}")
    role_by_id = {str(role.get("id")): role for role in roles if isinstance(role, dict)}
    bot_role_ids = {str(role_id) for role_id in bot_member.get("roles", [])}
    bot_permissions = 0
    for role_id in bot_role_ids | {str(guild_id)}:
        role = role_by_id.get(role_id)
        if role is not None:
            try:
                bot_permissions |= int(role.get("permissions", "0"))
            except (TypeError, ValueError):
                pass
    if not (bot_permissions & DISCORD_MANAGE_ROLES or bot_permissions & (1 << 3)):
        raise HTTPException(status_code=403, detail="Calypsa needs Manage Roles in this server.")
    bot_roles = [
        role for role_id, role in role_by_id.items()
        if role_id in bot_role_ids
    ]
    highest_bot_position = max((int(role.get("position", 0)) for role in bot_roles), default=0)
    for role_id in role_ids:
        role = role_by_id.get(str(role_id))
        if role is None:
            raise HTTPException(status_code=422, detail=f"Role {role_id} does not belong to this server.")
        role_permissions = int(role.get("permissions", "0"))
        if (
            str(role_id) == str(guild_id)
            or role.get("managed", False)
            or int(role.get("position", 0)) >= highest_bot_position
        ):
            raise HTTPException(
                status_code=422,
                detail=f"Role {role.get('name', role_id)} is above or equal to Calypsa's highest role, or is managed.",
            )
        if has_blocked_self_assignment_permissions(role_permissions):
            raise HTTPException(
                status_code=422,
                detail=f"Role {role.get('name', role_id)} has elevated permissions and cannot be self-assigned.",
            )


def _validate_channel_management_target(channel: Any, guild_id: int, action: str) -> int:
    """Validate channel ownership and type before queuing a bot-side mutation."""
    if not isinstance(channel, dict) or str(channel.get("guild_id")) != str(guild_id):
        raise HTTPException(status_code=422, detail="The selected channel does not belong to this server.")
    try:
        channel_type = int(channel.get("type", -1))
    except (TypeError, ValueError):
        channel_type = -1
    if action == "slowmode":
        # Discord type 15 is forum and 16 is media; both expose channel and
        # default-thread slowmode controls in current discord.py versions.
        allowed_types = {0, 5, 15, 16}
        message = "Slowmode is only available for text, announcement, forum or media channels."
    elif action == "purge":
        allowed_types = {0, 5}
        message = "Purge is only available for text or announcement channels."
    else:
        allowed_types = {0, 2, 4, 5, 13, 15, 16}
        message = "Choose a supported guild channel, category, forum or voice channel."
    if channel_type not in allowed_types:
        raise HTTPException(status_code=422, detail=message)
    channel_id = _snowflake(str(channel.get("id", "")), "Channel")
    if channel_id is None:
        raise HTTPException(status_code=422, detail="The selected channel ID is invalid.")
    return channel_id


def _validate_community_text_channel(channel: Any, guild_id: int, field: str) -> None:
    """Ensure a greeting destination is a text/news channel in the active guild."""
    if not isinstance(channel, dict) or str(channel.get("guild_id")) != str(guild_id):
        raise HTTPException(status_code=422, detail=f"{field} must belong to this server.")
    try:
        channel_type = int(channel.get("type", -1))
    except (TypeError, ValueError):
        channel_type = -1
    if channel_type not in {0, 5}:
        raise HTTPException(status_code=422, detail=f"{field} must be a text or announcement channel.")

def _reaction_panel_prefix(panel_type: str, mode: str) -> str:
    return f"__calypsa_{panel_type}_{mode}__:"

def register_dashboard_extension_routes(app: FastAPI, dashboard_access: DashboardAccess) -> None:
    @app.get("/api/v1/guilds/{guild_id}/dashboard-extensions", tags=["dashboard"])
    async def dashboard_extension_capabilities(guild_id: int, request: Request) -> dict[str, object]:
        requested = (
            "community.manage", "community.suggest", "community.report", "community.poll",
            "roles.manage", "security.manage", "logs.view", "logs.manage", "voice.test",
            "moderation.warning_policy.manage", "moderation.mute_role.manage",
            "moderation.blacklist.manage", "channels.lock", "channels.unlock",
            "channels.slowmode", "channels.purge", "channels.lockdown",
        )
        _db, _actor, _guild, permissions = await dashboard_access(request, guild_id, requested)
        return {
            "community": permissions.get("community.manage", False),
            "community_suggest": permissions.get("community.suggest", False),
            "community_report": permissions.get("community.report", False),
            "community_poll": permissions.get("community.poll", False),
            "roles": permissions.get("roles.manage", False),
            "security": permissions.get("security.manage", False),
            "audit_view": permissions.get("logs.view", False),
            "audit_manage": permissions.get("logs.manage", False),
            "voice": permissions.get("voice.test", False),
            "warning_policy": permissions.get("moderation.warning_policy.manage", False),
            "mute_role": permissions.get("moderation.mute_role.manage", False),
            "blacklist": permissions.get("moderation.blacklist.manage", False),
            "allowlist": permissions.get("security.manage", False),
            "channel_lock": permissions.get("channels.lock", False),
            "channel_unlock": permissions.get("channels.unlock", False),
            "channel_slowmode": permissions.get("channels.slowmode", False),
            "channel_purge": permissions.get("channels.purge", False),
            "channel_lockdown": permissions.get("channels.lockdown", False),
        }

    @app.get("/api/v1/guilds/{guild_id}/dashboard-extensions/jobs", tags=["dashboard"])
    async def dashboard_extension_jobs(guild_id: int, request: Request) -> dict[str, object]:
        requested = (
            "community.manage", "roles.manage", "security.manage", "voice.test", "logs.view",
            "channels.lock", "channels.unlock", "channels.slowmode", "channels.purge",
            "channels.lockdown",
        )
        db, actor_id, _guild, permissions = await dashboard_access(request, guild_id, requested)
        if not any(permissions.values()):
            raise HTTPException(status_code=403, detail="No extended dashboard job permission is available.")
        async with db.session() as session:
            jobs = await SchedulerService(session).list_jobs(guild_id=guild_id, limit=50)
        return {"jobs": [{
            "id": int(job.id), "job_type": str(job.job_type), "status": str(job.status),
            "run_at": _iso(job.run_at), "created_at": _iso(job.created_at),
            "last_error": job.last_error, "attempts": int(job.attempts), "max_attempts": int(job.max_attempts),
        } for job in jobs]}
    
    @app.get("/api/v1/guilds/{guild_id}/channels/catalog", tags=["dashboard"])
    async def dashboard_channel_catalog(guild_id: int, request: Request) -> dict[str, object]:
        requested = (
            "channels.lock", "channels.unlock", "channels.slowmode", "channels.purge",
            "channels.lockdown",
        )
        _db, _actor_id, _guild, permissions = await dashboard_access(request, guild_id, requested)
        if not any(permissions.get(key, False) for key in requested):
            raise HTTPException(status_code=403, detail="Missing Calypsa channel-management permission.")
        channels = await _discord_api_request("GET", f"/guilds/{guild_id}/channels")
        rows = [
            {
                "id": str(channel.get("id")),
                "name": str(channel.get("name", "unnamed")),
                "type": int(channel.get("type", -1)),
                "parent_id": str(channel.get("parent_id")) if channel.get("parent_id") else None,
                "position": int(channel.get("position", 0)),
            }
            for channel in channels
            if isinstance(channel, dict) and int(channel.get("type", -1)) in {0, 2, 4, 5, 13, 15, 16}
        ]
        rows.sort(key=lambda row: (row["parent_id"] or "", row["position"], row["name"].casefold()))
        return {"channels": rows}

    @app.post("/api/v1/guilds/{guild_id}/channels/actions", status_code=202, tags=["dashboard"])
    async def queue_dashboard_channel_action(
        guild_id: int, payload: ChannelActionPayload, request: Request,
    ) -> dict[str, object]:
        global_actions = {"lockdown_full", "lockdown_slow", "lockdown_disable"}
        permission = (
            "channels.lockdown" if payload.action in global_actions else {
                "lock": "channels.lock",
                "unlock": "channels.unlock",
                "slowmode": "channels.slowmode",
                "purge": "channels.purge",
            }[payload.action]
        )
        db, actor_id, _guild, permissions = await dashboard_access(request, guild_id, (permission,))
        if not permissions.get(permission, False):
            raise HTTPException(status_code=403, detail=f"Missing Calypsa permission: {permission}.")

        job_payload: dict[str, object] = {"actor_id": actor_id, "action": payload.action}
        if payload.action in global_actions:
            if payload.channel_id is not None or payload.amount is not None:
                raise HTTPException(status_code=422, detail="Server-wide lockdown does not accept a channel ID or purge amount.")
            if payload.action == "lockdown_slow":
                if type(payload.slowmode_seconds) is not int or not 0 <= payload.slowmode_seconds <= 21_600:
                    raise HTTPException(status_code=422, detail="Global slowmode must be between 0 and 21600 seconds.")
                job_payload["slowmode_seconds"] = payload.slowmode_seconds
            else:
                if payload.slowmode_seconds is not None:
                    raise HTTPException(status_code=422, detail="slowmode_seconds is only valid for global slowmode.")
                if payload.action == "lockdown_full" and payload.confirmation != "LOCKDOWN FULL":
                    raise HTTPException(
                        status_code=422,
                        detail="Type LOCKDOWN FULL exactly to confirm this server-wide action.",
                    )
            # Global slowmode and disable are intentionally immediate. Ignore
            # optional legacy confirmation strings from previously cached dashboards.
        else:
            channel_id = _snowflake(payload.channel_id, "Channel")
            assert channel_id is not None
            if payload.action == "slowmode":
                if type(payload.slowmode_seconds) is not int or not 0 <= payload.slowmode_seconds <= 21_600:
                    raise HTTPException(status_code=422, detail="Slowmode must be between 0 and 21600 seconds.")
                if payload.amount is not None or payload.confirmation is not None:
                    raise HTTPException(status_code=422, detail="Purge fields are only valid for purge actions.")
            elif payload.action == "purge":
                if type(payload.amount) is not int or not 1 <= payload.amount <= 100:
                    raise HTTPException(status_code=422, detail="Purge amount must be between 1 and 100.")
                if payload.confirmation != f"PURGE {payload.amount}":
                    raise HTTPException(status_code=422, detail=f"Type PURGE {payload.amount} exactly to confirm this deletion.")
                if payload.slowmode_seconds is not None:
                    raise HTTPException(status_code=422, detail="slowmode_seconds is only valid for slowmode actions.")
            elif payload.slowmode_seconds is not None or payload.amount is not None or payload.confirmation is not None:
                raise HTTPException(status_code=422, detail="Action-specific fields were provided for the wrong action.")
            channel = await _discord_api_request("GET", f"/channels/{channel_id}")
            _validate_channel_management_target(channel, guild_id, payload.action)
            job_payload["channel_id"] = channel_id
            if payload.action == "slowmode":
                job_payload["slowmode_seconds"] = payload.slowmode_seconds
            elif payload.action == "purge":
                job_payload["amount"] = payload.amount
        try:
            async with db.session() as session:
                job = await SchedulerService(session).enqueue(
                    guild_id=guild_id, job_type="channel_action", payload=job_payload,
                    run_at=datetime.now(UTC), created_by=actor_id, max_attempts=1,
                )
                await session.commit()
            return {"job_id": int(job.id), "status": str(job.status), "action": payload.action}
        except SchedulerError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        except SQLAlchemyError:
            raise HTTPException(status_code=503, detail="Channel action could not be queued.") from None



    @app.get("/api/v1/guilds/{guild_id}/social", tags=["dashboard"])
    async def dashboard_social(guild_id: int, request: Request) -> dict[str, object]:
        db, _actor_id, _guild, permissions = await dashboard_access(request, guild_id, ("community.manage",))
        if not permissions.get("community.manage", False):
            raise HTTPException(status_code=403, detail="Missing Calypsa permission: community.manage.")
        async with db.session() as session:
            service = CommunityService(session)
            counters = await service.list_counters(guild_id)
            custom = await service.list_custom_commands(guild_id)
            starboard = await service.get_starboard_settings(guild_id)
            sticky = await service.list_sticky(guild_id)
        return {
            "counters": [{
                "id": int(row.id), "channel_id": str(row.channel_id), "metric": row.metric,
                "label_format": row.label_format, "enabled": bool(row.enabled),
            } for row in counters],
            "custom_commands": [{
                "id": int(row.id), "trigger": row.trigger, "response": row.response,
                "cooldown_seconds": int(row.cooldown_seconds), "enabled": bool(row.enabled),
            } for row in custom],
            "starboard": None if starboard is None else {
                "enabled": bool(starboard.enabled), "channel_id": str(starboard.channel_id) if starboard.channel_id else None,
                "emoji": starboard.emoji, "threshold": int(starboard.threshold),
            },
            "sticky": [{
                "id": int(row.id), "channel_id": str(row.channel_id), "content": row.content,
                "message_id": str(row.message_id) if row.message_id else None, "enabled": bool(row.enabled),
            } for row in sticky],
        }

    @app.post("/api/v1/guilds/{guild_id}/social/counters", status_code=201, tags=["dashboard"])
    async def dashboard_social_counter(guild_id: int, payload: CounterPayload, request: Request) -> dict[str, object]:
        db, actor_id, _guild, permissions = await dashboard_access(request, guild_id, ("community.manage",))
        if not permissions.get("community.manage", False):
            raise HTTPException(status_code=403, detail="Missing Calypsa permission: community.manage.")
        channel_id = _snowflake(payload.channel_id, "Counter channel")
        assert channel_id is not None
        try:
            async with db.session() as session:
                row = await CommunityService(session).upsert_counter(guild_id, actor_id, channel_id, payload.metric, payload.label_format)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        return {"id": int(row.id), "channel_id": str(row.channel_id), "metric": row.metric, "label_format": row.label_format}

    @app.delete("/api/v1/guilds/{guild_id}/social/counters/{counter_id}", tags=["dashboard"])
    async def dashboard_social_counter_delete(guild_id: int, counter_id: int, request: Request) -> dict[str, object]:
        db, _actor_id, _guild, permissions = await dashboard_access(request, guild_id, ("community.manage",))
        if not permissions.get("community.manage", False):
            raise HTTPException(status_code=403, detail="Missing Calypsa permission: community.manage.")
        async with db.session() as session:
            removed = await CommunityService(session).remove_counter(guild_id, counter_id)
        if not removed:
            raise HTTPException(status_code=404, detail="Counter not found.")
        return {"removed": True}

    @app.post("/api/v1/guilds/{guild_id}/social/custom-commands", status_code=201, tags=["dashboard"])
    async def dashboard_social_custom(guild_id: int, payload: CustomCommandPayload, request: Request) -> dict[str, object]:
        db, actor_id, _guild, permissions = await dashboard_access(request, guild_id, ("community.manage",))
        if not permissions.get("community.manage", False):
            raise HTTPException(status_code=403, detail="Missing Calypsa permission: community.manage.")
        try:
            async with db.session() as session:
                row = await CommunityService(session).upsert_custom_command(
                    guild_id, actor_id, payload.trigger, payload.response, payload.cooldown_seconds,
                )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        return {"id": int(row.id), "trigger": row.trigger, "response": row.response, "cooldown_seconds": int(row.cooldown_seconds)}

    @app.delete("/api/v1/guilds/{guild_id}/social/custom-commands/{trigger}", tags=["dashboard"])
    async def dashboard_social_custom_delete(guild_id: int, trigger: str, request: Request) -> dict[str, object]:
        db, _actor_id, _guild, permissions = await dashboard_access(request, guild_id, ("community.manage",))
        if not permissions.get("community.manage", False):
            raise HTTPException(status_code=403, detail="Missing Calypsa permission: community.manage.")
        async with db.session() as session:
            removed = await CommunityService(session).remove_custom_command(guild_id, trigger)
        if not removed:
            raise HTTPException(status_code=404, detail="Custom command not found.")
        return {"removed": True}

    @app.put("/api/v1/guilds/{guild_id}/social/starboard", tags=["dashboard"])
    async def dashboard_social_starboard(guild_id: int, payload: StarboardPayload, request: Request) -> dict[str, object]:
        db, actor_id, _guild, permissions = await dashboard_access(request, guild_id, ("community.manage",))
        if not permissions.get("community.manage", False):
            raise HTTPException(status_code=403, detail="Missing Calypsa permission: community.manage.")
        channel_id = _snowflake(payload.channel_id, "Starboard channel") if payload.channel_id else None
        try:
            async with db.session() as session:
                row = await CommunityService(session).configure_starboard(
                    guild_id, actor_id, enabled=payload.enabled, channel_id=channel_id,
                    emoji=payload.emoji, threshold=payload.threshold,
                )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        return {"enabled": bool(row.enabled), "channel_id": str(row.channel_id) if row.channel_id else None, "emoji": row.emoji, "threshold": int(row.threshold)}

    @app.post("/api/v1/guilds/{guild_id}/social/sticky", status_code=201, tags=["dashboard"])
    async def dashboard_social_sticky(guild_id: int, payload: StickyPayload, request: Request) -> dict[str, object]:
        db, actor_id, _guild, permissions = await dashboard_access(request, guild_id, ("community.manage",))
        if not permissions.get("community.manage", False):
            raise HTTPException(status_code=403, detail="Missing Calypsa permission: community.manage.")
        channel_id = _snowflake(payload.channel_id, "Sticky channel")
        assert channel_id is not None
        try:
            async with db.session() as session:
                row = await CommunityService(session).configure_sticky(guild_id, actor_id, channel_id, payload.content)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        return {"id": int(row.id), "channel_id": str(row.channel_id), "content": row.content, "message_id": str(row.message_id) if row.message_id else None}

    @app.delete("/api/v1/guilds/{guild_id}/social/sticky/{channel_id}", tags=["dashboard"])
    async def dashboard_social_sticky_delete(guild_id: int, channel_id: int, request: Request) -> dict[str, object]:
        db, _actor_id, _guild, permissions = await dashboard_access(request, guild_id, ("community.manage",))
        if not permissions.get("community.manage", False):
            raise HTTPException(status_code=403, detail="Missing Calypsa permission: community.manage.")
        async with db.session() as session:
            removed = await CommunityService(session).remove_sticky(guild_id, channel_id)
        if not removed:
            raise HTTPException(status_code=404, detail="Sticky message not found.")
        return {"removed": True}

    @app.get("/api/v1/guilds/{guild_id}/community", tags=["dashboard"])
    async def dashboard_community(guild_id: int, request: Request) -> dict[str, object]:
        db, _actor_id, _guild, permissions = await dashboard_access(
            request, guild_id, ("community.manage",),
        )
        if not permissions.get("community.manage", False):
            raise HTTPException(status_code=403, detail="Missing Calypsa permission: community.manage.")
        async with db.session() as session:
            settings = await session.get(GuildCommunitySettings, guild_id)
            suggestions = list((await session.scalars(
                select(CommunitySuggestion).where(
                    CommunitySuggestion.guild_id == guild_id,
                ).order_by(CommunitySuggestion.created_at.desc(), CommunitySuggestion.id.desc()).limit(50)
            )).all())
            reports = list((await session.scalars(
                select(CommunityReport).where(
                    CommunityReport.guild_id == guild_id,
                ).order_by(CommunityReport.created_at.desc(), CommunityReport.id.desc()).limit(50)
            )).all())
            polls = list((await session.scalars(
                select(CommunityPoll).where(
                    CommunityPoll.guild_id == guild_id,
                ).order_by(CommunityPoll.created_at.desc(), CommunityPoll.id.desc()).limit(25)
            )).all())
            giveaways = list((await session.scalars(
                select(CommunityGiveaway).where(
                    CommunityGiveaway.guild_id == guild_id,
                ).order_by(CommunityGiveaway.created_at.desc(), CommunityGiveaway.id.desc()).limit(25)
            )).all())
            tickets = list((await session.scalars(
                select(CommunityTicket).where(
                    CommunityTicket.guild_id == guild_id,
                ).order_by(CommunityTicket.created_at.desc(), CommunityTicket.id.desc()).limit(50)
            )).all())
            ticket_panels = list((await session.scalars(
                select(CommunityTicketPanel).where(
                    CommunityTicketPanel.guild_id == guild_id,
                ).order_by(
                    CommunityTicketPanel.created_at.desc(),
                    CommunityTicketPanel.id.desc(),
                ).limit(25)
            )).all())
            ticket_settings = await CommunityWorkflowService(session).ticket_settings(guild_id)
            ticket_summary = await CommunityWorkflowService(session).ticket_operations_summary(guild_id)
            afk = list((await session.scalars(
                select(MemberAFK).where(
                    MemberAFK.guild_id == guild_id,
                ).order_by(MemberAFK.since.desc(), MemberAFK.id.desc()).limit(50)
            )).all())
            invite_attributions = list((await session.scalars(
                select(GuildMemberInviteAttribution).where(
                    GuildMemberInviteAttribution.guild_id == guild_id,
                ).order_by(
                    GuildMemberInviteAttribution.joined_at.desc(),
                    GuildMemberInviteAttribution.id.desc(),
                ).limit(50)
            )).all())
            invite_leaderboard = await CommunityService(session).top_invite_leaderboard(guild_id, limit=10)
        return _serialize_community(
            settings, suggestions, reports, polls, giveaways, tickets, afk,
            invite_attributions, invite_leaderboard, ticket_panels, ticket_settings, ticket_summary,
        )

    @app.post("/api/v1/guilds/{guild_id}/community/ticket-panels", status_code=201, tags=["dashboard"])
    async def dashboard_publish_ticket_panel(
        guild_id: int, payload: TicketPanelPublishPayload, request: Request,
    ) -> dict[str, object]:
        db, actor_id, _guild, permissions = await dashboard_access(
            request, guild_id, ("community.manage",),
        )
        if not permissions.get("community.manage", False):
            raise HTTPException(status_code=403, detail="Missing Calypsa permission: community.manage.")
        channel_id = _snowflake(payload.channel_id, "Ticket panel channel")
        assert channel_id is not None
        try:
            async with db.session() as session:
                settings = await CommunityWorkflowService(session).ticket_settings(guild_id)
        except SQLAlchemyError:
            raise HTTPException(status_code=503, detail="Ticket configuration could not be loaded.") from None
        if settings is None or settings.category_id is None or settings.staff_role_id is None:
            raise HTTPException(status_code=422, detail="Tickets are not configured. Run ticket setup before publishing a panel.")
        try:
            guild_channels = await _discord_api_request("GET", f"/guilds/{guild_id}/channels")
        except HTTPException:
            raise
        if not isinstance(guild_channels, list):
            raise HTTPException(status_code=502, detail="Discord returned an invalid server channel list.")
        selected_channel = next(
            (item for item in guild_channels if isinstance(item, dict) and str(item.get("id")) == str(channel_id)),
            None,
        )
        if selected_channel is None or selected_channel.get("type") != 0:
            raise HTTPException(status_code=422, detail="Choose a text channel from this server.")
        category = next(
            (item for item in guild_channels
             if isinstance(item, dict) and str(item.get("id")) == str(settings.category_id)),
            None,
        )
        if category is None or category.get("type") != 4:
            raise HTTPException(status_code=422, detail="The configured ticket category is unavailable. Run ticket setup again.")

        # The placeholder is deliberately inert. This Discord POST is never retried:
        # a timeout can leave an unbound message, so the user must inspect the channel.
        try:
            message = await _discord_api_request(
                "POST", f"/channels/{channel_id}/messages",
                payload={
                    "embeds": [{
                        "title": "Need help? Open a support ticket",
                        "description": (
                            "Press the button below to create a private support channel. "
                            "It is visible to you, configured support staff and Calypsa. "
                            "Server administrators may also access it through Discord's Administrator permission."
                        ),
                        "color": 5793266,
                        "footer": {"text": "Powered by Calypsa"},
                    }],
                    "allowed_mentions": {"parse": []},
                },
            )
        except HTTPException as exc:
            if exc.status_code in {502, 503}:
                raise HTTPException(
                    status_code=503,
                    detail="Discord's response to publishing was uncertain. Check the selected channel before trying again; Calypsa never retries this message automatically.",
                ) from None
            raise
        if not isinstance(message, dict) or not isinstance(message.get("id"), str) or not message["id"].isascii() or not message["id"].isdecimal():
            raise HTTPException(
                status_code=502,
                detail="Discord may have posted an inert placeholder, but returned no valid message ID. Check the channel before trying again.",
            )
        message_id = _snowflake(message["id"], "Ticket panel message")
        assert message_id is not None
        try:
            async with db.session() as session:
                panel = await CommunityWorkflowService(session).create_ticket_panel(
                    guild_id, channel_id, message_id, actor_id,
                )
                panel_id = int(panel.id)
        except Exception:
            log.exception("Could not persist Dashboard ticket-panel placeholder in guild %s.", guild_id)
            raise HTTPException(
                status_code=503,
                detail="An inert Discord placeholder was posted but could not be registered. Inspect the channel before attempting another publish.",
            ) from None

        try:
            await _discord_api_request(
                "PATCH", f"/channels/{channel_id}/messages/{message_id}",
                payload={"components": [{
                    "type": 1,
                    "components": [{
                        "type": 2,
                        "style": 1,
                        "label": "Open a ticket",
                        "emoji": {"name": "🎫"},
                        "custom_id": f"calypsa_ticket_open:{panel_id}",
                    }],
                }]},
            )
        except Exception:
            # The persisted row remains inactive, so the component handler rejects
            # the button even if Discord accepted the edit before a transport failure.
            log.exception("Could not activate Dashboard ticket panel %s; leaving it inactive.", panel_id)
            try:
                await _discord_api_request(
                    "PATCH", f"/channels/{channel_id}/messages/{message_id}",
                    payload={"components": []},
                )
            except Exception:
                log.exception("Could not leave failed ticket panel %s without components.", panel_id)
            try:
                async with db.session() as session:
                    await AuditLogService(session).record(
                        guild_id, "ticket_panel_publish_failed", actor_id=actor_id,
                        channel_id=channel_id, resource_type="community_ticket_panel",
                        resource_id=panel_id,
                        details={"panel_id": panel_id, "stage": "discord_activation"},
                    )
            except Exception:
                log.exception("Could not audit failed Dashboard ticket-panel activation %s.", panel_id)
            raise HTTPException(
                status_code=503,
                detail=f"Ticket panel #{panel_id} was saved but remains inactive. The placeholder and record were retained; inspect the channel before retrying.",
            ) from None

        try:
            async with db.session() as session:
                activated = await CommunityWorkflowService(session).activate_ticket_panel(panel_id, guild_id)
        except Exception:
            log.exception("Could not persist activation for Dashboard ticket panel %s.", panel_id)
            activated = False
        if not activated:
            try:
                await _discord_api_request(
                    "PATCH", f"/channels/{channel_id}/messages/{message_id}",
                    payload={"components": []},
                )
            except Exception:
                log.exception("Could not remove components from unactivated ticket panel %s.", panel_id)
            try:
                async with db.session() as session:
                    await CommunityWorkflowService(session).deactivate_ticket_panel(panel_id, guild_id)
            except Exception:
                log.exception("Could not enforce inactive state for unactivated ticket panel %s.", panel_id)
            raise HTTPException(
                status_code=503,
                detail=f"Ticket panel #{panel_id} was saved but could not be activated. Its record and message were retained.",
            )
        try:
            async with db.session() as session:
                await AuditLogService(session).record(
                    guild_id, "ticket_panel_published", actor_id=actor_id,
                    channel_id=channel_id, resource_type="community_ticket_panel",
                    resource_id=panel_id,
                    details={"panel_id": panel_id, "message_id": message_id},
                )
        except Exception:
            log.exception("Could not write the Dashboard ticket-panel publication audit event for panel %s.", panel_id)
        return {
            "panel_id": panel_id,
            "channel_id": str(channel_id),
            "message_id": str(message_id),
            "is_active": True,
        }

    @app.get("/api/v1/guilds/{guild_id}/community/tickets", tags=["dashboard"])
    async def dashboard_community_tickets(guild_id: int, request: Request) -> dict[str, object]:
        db, _actor_id, _guild, permissions = await dashboard_access(
            request, guild_id, ("community.manage",),
        )
        if not permissions.get("community.manage", False):
            raise HTTPException(status_code=403, detail="Missing Calypsa permission: community.manage.")
        params = request.query_params

        def query_int(name: str, default: int) -> int:
            raw = params.get(name)
            if raw is None:
                return default
            try:
                return int(raw)
            except (TypeError, ValueError):
                raise HTTPException(status_code=422, detail=f"{name} must be an integer.") from None

        limit = query_int("limit", 25)
        page = query_int("page", 1)
        status = params.get("status", "all")
        member_raw = params.get("member_id")
        member_id = _snowflake(member_raw, "Ticket opener") if member_raw is not None else None
        if not 1 <= limit <= 25:
            raise HTTPException(status_code=422, detail="limit must be between 1 and 25.")
        if not 1 <= page <= 1000:
            raise HTTPException(status_code=422, detail="page must be between 1 and 1000.")
        if status not in {"all", "open", "closed", "other"}:
            raise HTTPException(
                status_code=422,
                detail="status must be one of: all, open, closed, other.",
            )
        try:
            async with db.session() as session:
                tickets, has_more = await CommunityWorkflowService(session).list_tickets_page(
                    guild_id, limit=limit, page=page, status=status, opener_id=member_id,
                )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        except SQLAlchemyError:
            raise HTTPException(status_code=503, detail="Ticket inventory could not be loaded.") from None
        return {
            "items": [{
                "id": int(row.id),
                "channel_id": str(row.channel_id),
                "opener_id": str(row.opener_id),
                "status": str(row.status),
                "closed_by": str(row.closed_by) if row.closed_by is not None else None,
                "created_at": _iso(row.created_at),
                "closed_at": _iso(row.closed_at),
                "has_transcript": bool(row.has_transcript),
            } for row in tickets],
            "limit": limit,
            "page": page,
            "status": status,
            "member_id": str(member_id) if member_id is not None else None,
            "has_more": bool(has_more),
        }

    @app.get("/api/v1/guilds/{guild_id}/community/ticket-panels", tags=["dashboard"])
    async def dashboard_community_ticket_panels(guild_id: int, request: Request) -> dict[str, object]:
        db, _actor_id, _guild, permissions = await dashboard_access(
            request, guild_id, ("community.manage",),
        )
        if not permissions.get("community.manage", False):
            raise HTTPException(status_code=403, detail="Missing Calypsa permission: community.manage.")
        params = request.query_params

        def query_int(name: str, default: int) -> int:
            raw = params.get(name)
            if raw is None:
                return default
            try:
                return int(raw)
            except (TypeError, ValueError):
                raise HTTPException(status_code=422, detail=f"{name} must be an integer.") from None

        limit = query_int("limit", 25)
        page = query_int("page", 1)
        status = params.get("status", "all")
        if not 1 <= limit <= 25:
            raise HTTPException(status_code=422, detail="limit must be between 1 and 25.")
        if not 1 <= page <= 1000:
            raise HTTPException(status_code=422, detail="page must be between 1 and 1000.")
        if status not in {"all", "active", "inactive"}:
            raise HTTPException(
                status_code=422,
                detail="status must be one of: all, active, inactive.",
            )
        try:
            async with db.session() as session:
                panels, has_more = await CommunityWorkflowService(session).list_ticket_panels_page(
                    guild_id, limit=limit, page=page, status=status,
                )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        return {
            "items": [_serialize_ticket_panel(row) for row in panels],
            "limit": limit,
            "page": page,
            "status": status,
            "has_more": bool(has_more),
        }

    @app.delete("/api/v1/guilds/{guild_id}/community/ticket-panels/{panel_id}", tags=["dashboard"])
    async def dashboard_deactivate_ticket_panel(
        guild_id: int, panel_id: int, request: Request,
    ) -> dict[str, object]:
        db, actor_id, _guild, permissions = await dashboard_access(
            request, guild_id, ("community.manage",),
        )
        if not permissions.get("community.manage", False):
            raise HTTPException(status_code=403, detail="Missing Calypsa permission: community.manage.")
        try:
            async with db.session() as session:
                panel, was_active = await CommunityWorkflowService(session).deactivate_ticket_panel(
                    panel_id, guild_id,
                )
                if panel is None:
                    raise HTTPException(status_code=404, detail="Ticket panel not found in this server.")
                channel_id, message_id = int(panel.channel_id), int(panel.message_id)
                panel_id = int(panel.id)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None

        message_updated: bool | None = None
        if was_active:
            try:
                await _discord_api_request(
                    "PATCH", f"/channels/{channel_id}/messages/{message_id}",
                    payload={"components": [{
                        "type": 1,
                        "components": [{
                            "type": 2,
                            "style": 1,
                            "label": "Open a ticket",
                            "emoji": {"name": "🎫"},
                            "custom_id": f"calypsa_ticket_open:{panel_id}",
                            "disabled": True,
                        }],
                    }]},
                )
                message_updated = True
            except HTTPException:
                # The database is authoritative: the component handler rejects an
                # inactive panel even if Discord cannot update the retained message.
                log.exception(
                    "Discord could not update retained ticket panel message %s after panel %s was deactivated.",
                    message_id, panel_id,
                )
                message_updated = False
            except Exception:
                # Unexpected transport/client failures must not undo or obscure the
                # already-committed deactivation; cancellation remains unsuppressed.
                log.exception(
                    "Unexpected Discord update failure for retained ticket panel %s.",
                    panel_id,
                )
                message_updated = False

            try:
                async with db.session() as session:
                    await AuditLogService(session).record(
                        guild_id, "ticket_panel_deactivated", actor_id=actor_id,
                        channel_id=channel_id, resource_type="community_ticket_panel",
                        resource_id=panel_id,
                        details={"panel_id": panel_id, "message_updated": message_updated},
                    )
            except Exception:
                log.exception("Could not write the Dashboard ticket-panel deactivation audit event for panel %s.", panel_id)

        return {
            "panel_id": panel_id,
            "is_active": False,
            "changed": bool(was_active),
            "message_updated": message_updated,
        }

    @app.put("/api/v1/guilds/{guild_id}/community/settings", tags=["dashboard"])
    async def dashboard_community_settings(guild_id: int, payload: CommunitySettingsPayload, request: Request) -> dict[str, object]:
        db, actor_id, _guild, permissions = await dashboard_access(
            request, guild_id, ("community.manage",),
        )
        if not permissions.get("community.manage", False):
            raise HTTPException(status_code=403, detail="Missing Calypsa permission: community.manage.")
        fields_set = set(payload.model_fields_set)
        if not fields_set:
            raise HTTPException(status_code=422, detail="At least one community setting must be supplied.")
        suggestions = _snowflake(payload.suggestion_channel_id, "Suggestion channel") if "suggestion_channel_id" in fields_set else None
        reports = _snowflake(payload.report_channel_id, "Report channel") if "report_channel_id" in fields_set else None
        welcome_channel = _snowflake(payload.welcome_channel_id, "Welcome channel") if "welcome_channel_id" in fields_set else None
        leave_channel = _snowflake(payload.leave_channel_id, "Leave channel") if "leave_channel_id" in fields_set else None
        boost_channel = _snowflake(payload.boost_channel_id, "Boost channel") if "boost_channel_id" in fields_set else None
        try:
            for channel_id, field_name, input_name in (
                (welcome_channel, "Welcome channel", "welcome_channel_id"),
                (leave_channel, "Leave channel", "leave_channel_id"),
                (boost_channel, "Boost channel", "boost_channel_id"),
            ):
                if input_name in fields_set and channel_id is not None:
                    channel = await _discord_api_request("GET", f"/channels/{channel_id}")
                    _validate_community_text_channel(channel, guild_id, field_name)
            async with db.session() as session:
                item = await CommunityService(session).configure_community_settings(
                    guild_id, actor_id,
                    suggestions=suggestions, reports=reports,
                    welcome_channel_id=welcome_channel,
                    welcome_message=payload.welcome_message,
                    welcome_dm_message=payload.welcome_dm_message,
                    welcome_include_bots=payload.welcome_include_bots,
                    leave_channel_id=leave_channel, leave_message=payload.leave_message,
                    boost_channel_id=boost_channel, boost_message=payload.boost_message,
                    update_fields=fields_set,
                )
            return {
                "suggestion_channel_id": str(item.suggestion_channel_id) if item.suggestion_channel_id else None,
                "report_channel_id": str(item.report_channel_id) if item.report_channel_id else None,
                "welcome_channel_id": str(item.welcome_channel_id) if item.welcome_channel_id else None,
                "leave_channel_id": str(item.leave_channel_id) if item.leave_channel_id else None,
                "boost_channel_id": str(item.boost_channel_id) if item.boost_channel_id else None,
            }
        except (ValueError, RuntimeError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        except SQLAlchemyError:
            raise HTTPException(status_code=503, detail="Community settings could not be saved.") from None

    @app.post("/api/v1/guilds/{guild_id}/community/polls", status_code=202, tags=["dashboard"])
    async def queue_dashboard_poll(
        guild_id: int, payload: PollCreatePayload, request: Request,
    ) -> dict[str, object]:
        db, actor_id, _guild, permissions = await dashboard_access(request, guild_id, ("community.poll",))
        if not permissions.get("community.poll", False):
            raise HTTPException(status_code=403, detail="Missing Calypsa permission: community.poll.")
        channel_id = _snowflake(payload.channel_id, "Poll channel")
        assert channel_id is not None
        if not 1 <= len(payload.options) <= 10:
            raise HTTPException(status_code=422, detail="Polls require 1–10 options.")
        if not 60 <= payload.duration_seconds <= 7 * 86400:
            raise HTTPException(status_code=422, detail="Poll duration must be between 60 seconds and 7 days.")
        if not payload.question.strip() or len(payload.question) > 250:
            raise HTTPException(status_code=422, detail="Poll question must contain 1–250 characters.")
        async with db.session() as session:
            job = await SchedulerService(session).enqueue(
                guild_id=guild_id, job_type="community_poll_create",
                payload={
                    "actor_id": actor_id, "channel_id": channel_id,
                    "question": payload.question.strip(),
                    "options": [str(option).strip() for option in payload.options],
                    "duration_seconds": payload.duration_seconds,
                },
                run_at=datetime.now(UTC), created_by=actor_id, max_attempts=1,
            )
        return {"job_id": int(job.id), "status": job.status}

    @app.post("/api/v1/guilds/{guild_id}/community/giveaways", status_code=202, tags=["dashboard"])
    async def queue_dashboard_giveaway(
        guild_id: int, payload: GiveawayCreatePayload, request: Request,
    ) -> dict[str, object]:
        db, actor_id, _guild, permissions = await dashboard_access(request, guild_id, ("community.manage",))
        if not permissions.get("community.manage", False):
            raise HTTPException(status_code=403, detail="Missing Calypsa permission: community.manage.")
        channel_id = _snowflake(payload.channel_id, "Giveaway channel")
        assert channel_id is not None
        if not 1 <= payload.winner_count <= 10:
            raise HTTPException(status_code=422, detail="Winner count must be between 1 and 10.")
        if not 60 <= payload.duration_seconds <= 30 * 86400:
            raise HTTPException(status_code=422, detail="Giveaway duration must be between 60 seconds and 30 days.")
        if not payload.prize.strip() or len(payload.prize) > 200:
            raise HTTPException(status_code=422, detail="Prize must contain 1–200 characters.")
        async with db.session() as session:
            job = await SchedulerService(session).enqueue(
                guild_id=guild_id, job_type="community_giveaway_create",
                payload={
                    "actor_id": actor_id, "channel_id": channel_id,
                    "prize": payload.prize.strip(), "winner_count": payload.winner_count,
                    "duration_seconds": payload.duration_seconds,
                },
                run_at=datetime.now(UTC), created_by=actor_id, max_attempts=1,
            )
        return {"job_id": int(job.id), "status": job.status}

    @app.post("/api/v1/guilds/{guild_id}/community/suggestions/{suggestion_id}/review", tags=["dashboard"])
    async def review_dashboard_suggestion(
        guild_id: int, suggestion_id: int, payload: SuggestionReviewPayload, request: Request,
    ) -> dict[str, object]:
        db, actor_id, _guild, permissions = await dashboard_access(request, guild_id, ("community.manage",))
        if not permissions.get("community.manage", False):
            raise HTTPException(status_code=403, detail="Missing Calypsa permission: community.manage.")
        if payload.status not in {"approved", "rejected", "considering"}:
            raise HTTPException(status_code=422, detail="Suggestion status must be approved, rejected, or considering.")
        try:
            async with db.session() as session:
                row = await CommunityService(session).review_suggestion(
                    guild_id, suggestion_id, actor_id, payload.status,
                )
            if row is None:
                raise HTTPException(status_code=404, detail="Suggestion not found.")
            return {"id": int(row.id), "status": row.status, "reviewed_by": str(row.reviewed_by)}
        except HTTPException:
            raise
        except (ValueError, RuntimeError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        except SQLAlchemyError:
            raise HTTPException(status_code=503, detail="Suggestion review could not be saved.") from None

    @app.post("/api/v1/guilds/{guild_id}/community/reports/{report_id}/status", tags=["dashboard"])
    async def update_dashboard_report_status(
        guild_id: int, report_id: int, payload: ReportStatusPayload, request: Request,
    ) -> dict[str, object]:
        db, actor_id, _guild, permissions = await dashboard_access(request, guild_id, ("community.manage",))
        if not permissions.get("community.manage", False):
            raise HTTPException(status_code=403, detail="Missing Calypsa permission: community.manage.")
        if payload.status not in {"open", "reviewing", "resolved", "dismissed"}:
            raise HTTPException(status_code=422, detail="Invalid report status.")
        try:
            async with db.session() as session:
                row = await session.scalar(select(CommunityReport).where(
                    CommunityReport.guild_id == guild_id, CommunityReport.id == report_id,
                ).with_for_update())
                if row is None:
                    raise HTTPException(status_code=404, detail="Report not found.")
                row.status = payload.status
                session.add(AuditLogEntry(
                    guild_id=guild_id, event_type="community_report_status_changed",
                    actor_id=actor_id, target_id=row.target_id,
                    resource_type="community_report", resource_id=row.id,
                    details={"report_id": row.id, "status": payload.status},
                ))
                await session.commit()
            return {"id": report_id, "status": payload.status}
        except HTTPException:
            raise
        except SQLAlchemyError:
            raise HTTPException(status_code=503, detail="Report status could not be saved.") from None

    @app.get("/api/v1/guilds/{guild_id}/roles/lifecycle", tags=["dashboard"])
    async def dashboard_role_lifecycle(guild_id: int, request: Request) -> dict[str, object]:
        db, _actor_id, _guild, permissions = await dashboard_access(request, guild_id, ("roles.manage",))
        if not permissions.get("roles.manage", False):
            raise HTTPException(status_code=403, detail="Missing Calypsa permission: roles.manage.")
        panel_prefixes = tuple(
            _reaction_panel_prefix(panel_type, selection_mode)
            for panel_type in ("reaction", "buttons", "select")
            for selection_mode in ("multi", "unique")
        )
        panel_predicates = tuple(
            ReactionRole.emoji.startswith(prefix, autoescape=True)
            for prefix in panel_prefixes
        )
        panel_filter = or_(*panel_predicates)
        async with db.session() as session:
            autorole = await session.get(GuildAutoRole, guild_id)
            persistent_settings = await session.get(GuildPersistentRoleSettings, guild_id)
            persistent_snapshot_count = await session.scalar(
                select(func.count(PersistentDiscordRoleSnapshot.id)).where(
                    PersistentDiscordRoleSnapshot.guild_id == guild_id,
                )
            )
            # Bound the number of panels, not the number of mapping rows. A
            # 25-option panel must never be split by a row-level LIMIT when a
            # guild has more than four other panels.
            panel_groups = list((await session.execute(
                select(
                    ReactionRole.message_id,
                    ReactionRole.channel_id,
                    func.max(ReactionRole.created_at).label("latest_created_at"),
                    func.max(ReactionRole.id).label("latest_id"),
                ).where(
                    ReactionRole.guild_id == guild_id,
                    panel_filter,
                ).group_by(
                    ReactionRole.message_id,
                    ReactionRole.channel_id,
                ).order_by(
                    func.max(ReactionRole.created_at).desc(),
                    func.max(ReactionRole.id).desc(),
                ).limit(100)
            )).all())
            panel_message_ids = [int(row.message_id) for row in panel_groups]
            panel_rows = []
            if panel_message_ids:
                panel_rows = list((await session.scalars(
                    select(ReactionRole).where(
                        ReactionRole.guild_id == guild_id,
                        ReactionRole.message_id.in_(panel_message_ids),
                        panel_filter,
                    ).order_by(ReactionRole.created_at.desc(), ReactionRole.id.desc())
                )).all())
            legacy_reactions = list((await session.scalars(
                select(ReactionRole).where(
                    ReactionRole.guild_id == guild_id,
                    # Preserve the legacy contract: internal Calypsa-prefixed
                    # rows are never exposed as manually configured mappings,
                    # even when their prefix is unknown to this panel version.
                    ~ReactionRole.emoji.startswith("__calypsa_", autoescape=True),
                ).order_by(ReactionRole.created_at.desc(), ReactionRole.id.desc()).limit(100)
            )).all())
            # The visible legacy list is intentionally capped at 100, but a
            # conflict on any published panel message must remain discoverable
            # even when that legacy row is older than the preview window.
            # Filter by panel emoji identity in SQL first so unrelated legacy
            # rows on those messages never need to be materialized in Python.
            reaction_panel_prefixes = tuple(
                _reaction_panel_prefix("reaction", selection_mode)
                for selection_mode in ("multi", "unique")
            )
            reaction_panel_emojis_by_message: dict[int, list[str]] = {}
            for row in panel_rows:
                for prefix in reaction_panel_prefixes:
                    if row.emoji.startswith(prefix):
                        reaction_panel_emojis_by_message.setdefault(
                            int(row.message_id), []
                        ).append(row.emoji[len(prefix):])
            legacy_candidate_filter = _legacy_reaction_panel_candidate_filter(
                reaction_panel_emojis_by_message
            )
            panel_legacy_reactions = []
            if panel_message_ids and legacy_candidate_filter is not None:
                panel_legacy_reactions = list((await session.scalars(
                    select(ReactionRole).where(
                        ReactionRole.guild_id == guild_id,
                        ReactionRole.message_id.in_(panel_message_ids),
                        ~ReactionRole.emoji.startswith("__calypsa_", autoescape=True),
                        legacy_candidate_filter,
                    ).order_by(ReactionRole.created_at.desc(), ReactionRole.id.desc())
                )).all())
            temporary = list((await session.scalars(
                select(TemporaryDiscordRole).where(
                    TemporaryDiscordRole.guild_id == guild_id,
                    TemporaryDiscordRole.expires_at > datetime.now(UTC),
                ).order_by(TemporaryDiscordRole.expires_at.asc(), TemporaryDiscordRole.id.asc()).limit(100)
            )).all())
            persisted = list((await session.scalars(
                select(PersistedDiscordRole).where(
                    PersistedDiscordRole.guild_id == guild_id,
                ).order_by(PersistedDiscordRole.user_id.asc(), PersistedDiscordRole.role_id.asc()).limit(100)
            )).all())
        panel_map: dict[int, dict[str, Any]] = {}
        for row in panel_rows:
            panel_type = "reaction"
            selection_mode = "multi"
            option_emoji = row.emoji
            recognized_panel = False
            for candidate_type in ("reaction", "buttons", "select"):
                for candidate_mode in ("multi", "unique"):
                    prefix = _reaction_panel_prefix(candidate_type, candidate_mode)
                    if row.emoji.startswith(prefix):
                        panel_type = candidate_type
                        selection_mode = candidate_mode
                        option_emoji = row.emoji[len(prefix):] if candidate_type == "reaction" else ""
                        recognized_panel = True
                        break
                if recognized_panel:
                    break
            if not recognized_panel:
                continue
            panel = panel_map.setdefault(int(row.message_id), {
                "message_id": str(row.message_id), "channel_id": str(row.channel_id),
                "panel_type": panel_type, "selection_mode": selection_mode,
                "options": [], "created_at": _iso(row.created_at),
            })
            panel["options"].append({
                "emoji": option_emoji, "role_id": str(row.role_id),
            })

        # Legacy mappings and reaction panels listen to the same message event.
        # Keep historical/directly-written conflicts visible so a manager can
        # remove the legacy row that makes the bot deliberately fail closed.
        reaction_role_conflicts: list[dict[str, object]] = []
        conflicting_legacy_ids: set[int] = set()
        reaction_panels = list(panel_map.values())
        # Index each published reaction option once. A guild can have up to
        # 100 panels; scanning every panel/option for every historical legacy
        # mapping makes the response cost multiply by both result sizes.
        panel_roles_by_identity: dict[tuple[str, str, str], list[str]] = {}
        for panel in reaction_panels:
            if panel["panel_type"] != "reaction":
                continue
            message_id = str(panel["message_id"])
            channel_id = str(panel["channel_id"])
            for option in panel["options"]:
                identity_key = (
                    message_id,
                    channel_id,
                    _reaction_panel_emoji_identity(str(option["emoji"])),
                )
                panel_roles_by_identity.setdefault(identity_key, []).append(
                    str(option["role_id"])
                )

        for legacy in panel_legacy_reactions:
            identity_key = (
                str(legacy.message_id),
                str(legacy.channel_id),
                _reaction_panel_emoji_identity(legacy.emoji),
            )
            for panel_role_id in panel_roles_by_identity.get(identity_key, []):
                conflicting_legacy_ids.add(int(legacy.id))
                reaction_role_conflicts.append({
                    "legacy_mapping_id": int(legacy.id),
                    "message_id": str(legacy.message_id),
                    "channel_id": str(legacy.channel_id),
                    "emoji": legacy.emoji,
                    "legacy_role_id": str(legacy.role_id),
                    "panel_role_id": panel_role_id,
                })
        # The 100-row legacy preview remains bounded. Append only older rows
        # that need remediation so the Dashboard can always render Remove.
        preview_legacy_ids = {int(row.id) for row in legacy_reactions}
        visible_legacy_reactions = list(legacy_reactions) + [
            row for row in panel_legacy_reactions
            if int(row.id) in conflicting_legacy_ids
            and int(row.id) not in preview_legacy_ids
        ]

        return {
            "autorole": str(autorole.role_id) if autorole else None,
            "persistent_roles": {
                "enabled": bool(persistent_settings and persistent_settings.enabled),
                "snapshot_count": int(persistent_snapshot_count or 0),
            },
            "reaction_roles": [{
                "id": int(row.id), "channel_id": str(row.channel_id), "message_id": str(row.message_id),
                "emoji": row.emoji, "role_id": str(row.role_id), "created_by": str(row.created_by) if row.created_by else None,
                "created_at": _iso(row.created_at),
            } for row in visible_legacy_reactions],
            "reaction_panels": reaction_panels,
            "reaction_role_conflicts": reaction_role_conflicts,
            "temporary_roles": [{
                "id": int(row.id), "user_id": str(row.user_id), "role_id": str(row.role_id),
                "expires_at": _iso(row.expires_at), "granted_by": str(row.granted_by) if row.granted_by else None,
            } for row in temporary],
            "persisted_roles": [{
                "id": int(row.id), "user_id": str(row.user_id), "role_id": str(row.role_id),
                "created_by": str(row.created_by) if row.created_by else None,
                "created_at": _iso(row.created_at),
            } for row in persisted],
        }

    @app.get("/api/v1/guilds/{guild_id}/roles/catalog", tags=["dashboard"])
    async def dashboard_role_catalog(guild_id: int, request: Request) -> dict[str, object]:
        _db, _actor_id, _guild, permissions = await dashboard_access(request, guild_id, ("roles.manage",))
        if not permissions.get("roles.manage", False):
            raise HTTPException(status_code=403, detail="Missing Calypsa permission: roles.manage.")
        roles = await _discord_api_request("GET", f"/guilds/{guild_id}/roles")
        current_user = await _discord_api_request("GET", "/users/@me")
        bot_member = await _discord_api_request("GET", f"/guilds/{guild_id}/members/{current_user['id']}")
        role_by_id = {str(role.get("id")): role for role in roles if isinstance(role, dict)}
        bot_role_ids = {str(role_id) for role_id in bot_member.get("roles", [])}
        bot_permissions = 0
        for role_id in bot_role_ids | {str(guild_id)}:
            role = role_by_id.get(role_id)
            if role is not None:
                try:
                    bot_permissions |= int(role.get("permissions", "0"))
                except (TypeError, ValueError):
                    pass
        if not (bot_permissions & DISCORD_MANAGE_ROLES or bot_permissions & (1 << 3)):
            raise HTTPException(status_code=403, detail="Calypsa needs Manage Roles in this server.")
        highest_bot_position = max(
            (
                int(role.get("position", 0))
                for role_id, role in role_by_id.items()
                if role_id in bot_role_ids
            ),
            default=0,
        )
        assignable = [
            {
                "id": str(role.get("id")),
                "name": str(role.get("name", "Unnamed role")),
                "position": int(role.get("position", 0)),
                "color": int(role.get("color", 0)),
            }
            for role in roles
            if isinstance(role, dict)
            and str(role.get("id")) != str(guild_id)
            and not role.get("managed", False)
            and int(role.get("position", 0)) < highest_bot_position
            and not has_blocked_self_assignment_permissions(int(role.get("permissions", "0")))
        ]
        assignable.sort(key=lambda role: (role["position"], role["name"].casefold()), reverse=True)
        return {"roles": assignable}

    @app.get("/api/v1/guilds/{guild_id}/roles/channels", tags=["dashboard"])
    async def dashboard_role_panel_channels(guild_id: int, request: Request) -> dict[str, object]:
        _db, _actor_id, _guild, permissions = await dashboard_access(request, guild_id, ("roles.manage",))
        if not permissions.get("roles.manage", False):
            raise HTTPException(status_code=403, detail="Missing Calypsa permission: roles.manage.")
        channels = await _discord_api_request("GET", f"/guilds/{guild_id}/channels")
        rows = [
            {
                "id": str(channel.get("id")),
                "name": str(channel.get("name", "unnamed")),
                "type": int(channel.get("type", -1)),
                "parent_id": str(channel.get("parent_id")) if channel.get("parent_id") else None,
                "position": int(channel.get("position", 0)),
            }
            for channel in channels
            if isinstance(channel, dict) and int(channel.get("type", -1)) in {0, 5}
        ]
        rows.sort(key=lambda channel: (
            channel["parent_id"] or "",
            channel["position"],
            channel["name"].casefold(),
        ))
        return {"channels": rows}

    @app.put("/api/v1/guilds/{guild_id}/roles/autorole", tags=["dashboard"])
    async def set_dashboard_autorole(guild_id: int, payload: AutorolePayload, request: Request) -> dict[str, object]:
        db, actor_id, _guild, permissions = await dashboard_access(request, guild_id, ("roles.manage",))
        if not permissions.get("roles.manage", False):
            raise HTTPException(status_code=403, detail="Missing Calypsa permission: roles.manage.")
        role_id = _snowflake(payload.role_id, "Autorole")
        assert role_id is not None
        try:
            async with db.session() as session:
                item = await RoleLifecycleService(session).set_autorole(guild_id, role_id, actor_id)
            return {"role_id": str(item.role_id)}
        except (RoleLifecycleError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        except SQLAlchemyError:
            raise HTTPException(status_code=503, detail="Autorole could not be saved.") from None

    @app.delete("/api/v1/guilds/{guild_id}/roles/autorole", tags=["dashboard"])
    async def clear_dashboard_autorole(guild_id: int, request: Request) -> dict[str, object]:
        db, actor_id, _guild, permissions = await dashboard_access(request, guild_id, ("roles.manage",))
        if not permissions.get("roles.manage", False):
            raise HTTPException(status_code=403, detail="Missing Calypsa permission: roles.manage.")
        try:
            async with db.session() as session:
                changed = await RoleLifecycleService(session).clear_autorole(guild_id, actor_id)
            return {"cleared": changed}
        except (RoleLifecycleError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        except SQLAlchemyError:
            raise HTTPException(status_code=503, detail="Autorole could not be cleared.") from None


    @app.post("/api/v1/guilds/{guild_id}/roles/persisted", status_code=201, tags=["dashboard"])
    async def add_dashboard_persisted_role(
        guild_id: int, payload: PersistedRolePayload, request: Request,
    ) -> dict[str, object]:
        db, actor_id, guild, permissions = await dashboard_access(request, guild_id, ("roles.manage",))
        if not permissions.get("roles.manage", False):
            raise HTTPException(status_code=403, detail="Missing Calypsa permission: roles.manage.")
        user_id = _snowflake(payload.user_id, "Persistent-role member")
        role_id = _snowflake(payload.role_id, "Persistent-role")
        assert user_id is not None and role_id is not None
        target = guild.get_member(user_id)
        role = guild.get_role(role_id)
        if target is None:
            try:
                target = await guild.fetch_member(user_id)
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                target = None
        if target is None:
            raise HTTPException(status_code=422, detail="Choose a member from this server.")
        if role is None or role.is_default() or role.managed:
            raise HTTPException(status_code=422, detail="Choose a normal, unmanaged role from this server.")
        if guild.me is None or not guild.me.guild_permissions.manage_roles or role >= guild.me.top_role:
            raise HTTPException(status_code=422, detail="The role must be below Calypsa's highest role and manageable by Discord.")
        if actor_id != guild.owner_id:
            actor = guild.get_member(actor_id)
            if actor is None:
                try:
                    actor = await guild.fetch_member(actor_id)
                except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                    actor = None
            if actor is None:
                raise HTTPException(status_code=403, detail="Calypsa could not verify your role hierarchy.")
            if role >= actor.top_role:
                raise HTTPException(status_code=422, detail="You cannot persist a role equal to or higher than your highest role.")
        try:
            async with db.session() as session:
                item = await RoleLifecycleService(session).add_persisted_role(
                    guild_id, user_id, role_id, actor_id,
                )
            return {"id": int(item.id), "user_id": str(item.user_id), "role_id": str(item.role_id)}
        except (RoleLifecycleError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        except SQLAlchemyError:
            raise HTTPException(status_code=503, detail="Persistent role could not be saved.") from None

    @app.delete("/api/v1/guilds/{guild_id}/roles/persisted", tags=["dashboard"])
    async def remove_dashboard_persisted_role(
        guild_id: int, user_id: str, role_id: str, request: Request,
    ) -> dict[str, object]:
        db, actor_id, _guild, permissions = await dashboard_access(request, guild_id, ("roles.manage",))
        if not permissions.get("roles.manage", False):
            raise HTTPException(status_code=403, detail="Missing Calypsa permission: roles.manage.")
        clean_user_id = _snowflake(user_id, "Persistent-role member")
        clean_role_id = _snowflake(role_id, "Persistent-role")
        assert clean_user_id is not None and clean_role_id is not None
        try:
            async with db.session() as session:
                removed = await RoleLifecycleService(session).remove_persisted_role(
                    guild_id, clean_user_id, clean_role_id, actor_id,
                )
            return {"cleared": removed}
        except (RoleLifecycleError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        except SQLAlchemyError:
            raise HTTPException(status_code=503, detail="Persistent role could not be removed.") from None



    @app.put("/api/v1/guilds/{guild_id}/roles/persistent", tags=["dashboard"])
    async def configure_dashboard_persistent_roles(
        guild_id: int, payload: PersistentRolesPayload, request: Request,
    ) -> dict[str, object]:
        db, actor_id, _guild, permissions = await dashboard_access(
            request, guild_id, ("roles.manage",),
        )
        if not permissions.get("roles.manage", False):
            raise HTTPException(status_code=403, detail="Missing Calypsa permission: roles.manage.")
        try:
            async with db.session() as session:
                item = await RoleLifecycleService(session).configure_persistent_roles(
                    guild_id, actor_id, enabled=payload.enabled,
                )
            return {"enabled": bool(item.enabled)}
        except (RoleLifecycleError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        except SQLAlchemyError:
            raise HTTPException(status_code=503, detail="Persistent role settings could not be saved.") from None

    @app.post("/api/v1/guilds/{guild_id}/roles/reaction-panels", status_code=201, tags=["dashboard"])
    async def create_dashboard_reaction_panel(
        guild_id: int, payload: ReactionPanelPayload, request: Request,
    ) -> dict[str, object]:
        db, actor_id, _guild, permissions = await dashboard_access(request, guild_id, ("roles.manage",))
        if not permissions.get("roles.manage", False):
            raise HTTPException(status_code=403, detail="Missing Calypsa permission: roles.manage.")
        channel_id = _snowflake(payload.channel_id, "Reaction-role channel")
        assert channel_id is not None
        title = payload.title.strip()
        description = payload.description.strip()
        if not title or len(title) > 256:
            raise HTTPException(status_code=422, detail="Panel title must contain 1–256 characters.")
        if len(description) > 4000:
            raise HTTPException(status_code=422, detail="Panel description cannot exceed 4,000 characters.")
        if not 1 <= len(payload.options) <= 25:
            raise HTTPException(status_code=422, detail="A reaction-role panel must contain between 1 and 25 options.")
        role_ids: list[int] = []
        seen_roles: set[int] = set()
        seen_emojis: set[str] = set()
        normalized_options: list[dict[str, object]] = []
        for index, option in enumerate(payload.options, start=1):
            role_id = _snowflake(option.role_id, f"Option {index} role")
            assert role_id is not None
            if role_id in seen_roles:
                raise HTTPException(status_code=422, detail="Each panel option must use a different role.")
            seen_roles.add(role_id)
            role_ids.append(role_id)
            label = option.label.strip()
            emoji = option.emoji.strip()
            if not label or len(label) > 80:
                raise HTTPException(status_code=422, detail=f"Option {index} label must contain 1–80 characters.")
            if payload.panel_type == "reaction":
                if not emoji or len(emoji) > 65:
                    raise HTTPException(status_code=422, detail=f"Option {index} needs a valid emoji (maximum 65 characters).")
                emoji_identity = _reaction_panel_emoji_identity(emoji)
                if emoji_identity in seen_emojis:
                    raise HTTPException(status_code=422, detail="Each reaction option must use a different emoji.")
                seen_emojis.add(emoji_identity)
            elif emoji and len(emoji) > 100:
                raise HTTPException(status_code=422, detail=f"Option {index} emoji is too long.")
            normalized_options.append({
                "role_id": role_id, "label": label, "emoji": emoji,
            })
        if payload.panel_type == "select" and payload.selection_mode == "unique":
            max_values = 1
        else:
            max_values = len(normalized_options)
        created_message: dict[str, Any] | None = None
        message_id: int | None = None
        try:
            await _validate_reaction_panel_targets(guild_id, channel_id, role_ids)
            embed: dict[str, object] = {
                "title": title,
                "color": 5793266,
                "footer": {"text": "Calypsa Role Selection"},
            }
            embed_description = description
            if payload.panel_type == "reaction":
                role_lines = [
                    f"{option['emoji']} — {option['label']}"
                    for option in normalized_options
                ]
                role_legend = "\n".join(role_lines)
                embed_description = (description + "\n\n" if description else "") + role_legend
            if embed_description:
                if len(embed_description) > 4096:
                    raise HTTPException(
                        status_code=422,
                        detail="The panel description and role legend exceed Discord's 4,096-character embed limit.",
                    )
                embed["description"] = embed_description
            message_body: dict[str, object] = {
                "embeds": [embed],
                "allowed_mentions": {"parse": []},
            }
            if payload.panel_type == "buttons":
                action_rows: list[dict[str, object]] = []
                for start in range(0, len(normalized_options), 5):
                    components: list[dict[str, object]] = []
                    for option in normalized_options[start:start + 5]:
                        component: dict[str, object] = {
                            "type": 2,
                            "style": 2,
                            "label": str(option["label"]),
                            "custom_id": f"calypsa_rr_button:{payload.selection_mode}:{option['role_id']}",
                        }
                        emoji_component = _panel_emoji_component(str(option["emoji"]))
                        if emoji_component:
                            component["emoji"] = emoji_component
                        components.append(component)
                    action_rows.append({"type": 1, "components": components})
                message_body["components"] = action_rows
            elif payload.panel_type == "select":
                select_options: list[dict[str, object]] = []
                for option in normalized_options:
                    select_option: dict[str, object] = {
                        "label": str(option["label"]),
                        "value": str(option["role_id"]),
                    }
                    emoji_component = _panel_emoji_component(str(option["emoji"]))
                    if emoji_component:
                        select_option["emoji"] = emoji_component
                    select_options.append(select_option)
                message_body["components"] = [{
                    "type": 1,
                    "components": [{
                        "type": 3,
                        "custom_id": f"calypsa_rr_select:{payload.selection_mode}",
                        "placeholder": "Choose your roles",
                        "min_values": 0,
                        "max_values": max_values,
                        "options": select_options,
                    }],
                }]
            # Create an inert placeholder first. Publishing the interactive
            # message before its mappings exist can lose a fast click/reaction.
            created_message = await _discord_api_request(
                "POST",
                f"/channels/{channel_id}/messages",
                payload={
                    "content": "Preparing Calypsa role panel…",
                    "allowed_mentions": {"parse": []},
                },
            )
            message_id = _snowflake(str(created_message.get("id", "")), "Created Discord message")
            assert message_id is not None
            try:
                prefix = _reaction_panel_prefix(payload.panel_type, payload.selection_mode)
                async with db.session() as session:
                    # Hold the exclusive cross-service panel lock while the
                    # mappings are inserted and the visible controls are activated.
                    async with reaction_role_panel_access_lock(
                        session, guild_id, message_id, shared=False,
                    ):
                        session.add_all([
                            ReactionRole(
                                guild_id=guild_id, channel_id=channel_id, message_id=message_id,
                                emoji=prefix + (
                                    str(option["emoji"]) if payload.panel_type == "reaction"
                                    else str(option["role_id"])
                                ),
                                role_id=int(option["role_id"]), created_by=actor_id,
                            )
                            for option in normalized_options
                        ])
                        session.add(AuditLogEntry(
                            guild_id=guild_id, event_type="reaction_role_panel_created",
                            actor_id=actor_id, channel_id=channel_id,
                            resource_type="discord_message", resource_id=message_id,
                            details={
                                "panel_type": payload.panel_type,
                                "selection_mode": payload.selection_mode,
                                "option_count": len(normalized_options),
                            },
                        ))
                        # Surface constraint/flush failures before exposing the
                        # panel, while keeping the transaction and lock open.
                        await session.flush()
                        await _discord_api_request(
                            "PATCH",
                            f"/channels/{channel_id}/messages/{message_id}",
                            payload=message_body,
                        )
                        if payload.panel_type == "reaction":
                            for option in normalized_options:
                                emoji_path = _panel_reaction_path_emoji(str(option["emoji"]))
                                await _discord_api_request(
                                    "PUT",
                                    f"/channels/{channel_id}/messages/{message_id}/reactions/{emoji_path}/@me",
                                )
            except BaseException as original_error:
                # Include task cancellation: cancellation after PATCH must still
                # roll back mappings and remove any now-unmapped interactive message.
                cleanup_failed = False
                cleanup_cancellation: asyncio.CancelledError | None = None
                try:
                    await _discord_api_request(
                        "DELETE", f"/channels/{channel_id}/messages/{message_id}",
                        allow_not_found=True,
                    )
                except asyncio.CancelledError as cleanup_error:
                    cleanup_failed = True
                    cleanup_cancellation = cleanup_error
                    # Preserve cancellation that arrives during compensation. A
                    # normal activation error must not turn a cancelled request into
                    # an HTTP 502 response.
                    log.exception(
                        "Could not remove failed or cancelled role panel message %s.",
                        message_id,
                    )
                except Exception:
                    cleanup_failed = True
                    # An HTTP/runtime cleanup failure is best-effort. The database
                    # transaction has rolled back, so a leftover message remains
                    # inert because no ReactionRole mappings committed.
                    log.exception(
                        "Could not remove failed or cancelled role panel message %s.",
                        message_id,
                    )
                if isinstance(original_error, asyncio.CancelledError):
                    raise
                if cleanup_cancellation is not None:
                    raise cleanup_cancellation from None
                if cleanup_failed and isinstance(original_error, Exception):
                    # Unlike cancellation, a normal failed request can tell the
                    # operator how to find and remove the inert placeholder. The
                    # message has no committed mappings and cannot assign roles.
                    raise HTTPException(
                        status_code=502,
                        detail=(
                            "Role panel publication failed and Discord could not remove the temporary message. "
                            f"The inert placeholder may still exist in channel {channel_id} "
                            f"with message ID {message_id}. Delete that message manually. "
                            "No role mappings were committed."
                        ),
                    ) from None
                raise
            return {
                "message_id": str(message_id), "channel_id": str(channel_id),
                "panel_type": payload.panel_type, "selection_mode": payload.selection_mode,
                "option_count": len(normalized_options),
            }
        except HTTPException:
            raise
        except (RoleLifecycleError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        except SQLAlchemyError:
            raise HTTPException(status_code=503, detail="Reaction-role panel could not be saved.") from None

    @app.delete("/api/v1/guilds/{guild_id}/roles/reaction-panels/{message_id}", tags=["dashboard"])
    async def delete_dashboard_reaction_panel(
        guild_id: int, message_id: str, request: Request,
    ) -> dict[str, object]:
        db, actor_id, _guild, permissions = await dashboard_access(request, guild_id, ("roles.manage",))
        if not permissions.get("roles.manage", False):
            raise HTTPException(status_code=403, detail="Missing Calypsa permission: roles.manage.")
        mid = _snowflake(message_id, "Reaction-role panel message")
        assert mid is not None
        try:
            async with db.session() as session:
                # Wait for in-flight selections, then remove the authoritative
                # mappings before releasing the exclusive cross-service lock.
                async with reaction_role_panel_access_lock(
                    session, guild_id, mid, shared=False,
                ):
                    rows = list((await session.scalars(
                        select(ReactionRole).where(
                            ReactionRole.guild_id == guild_id,
                            ReactionRole.message_id == mid,
                        ).with_for_update()
                    )).all())
                    panel_rows = [
                        row for row in rows
                        if any(
                            row.emoji.startswith(_reaction_panel_prefix(panel_type, mode))
                            for panel_type in ("reaction", "buttons", "select")
                            for mode in ("multi", "unique")
                        )
                    ]
                    if not panel_rows:
                        # A previous delete may have committed the mapping removal
                        # but failed/cancelled before Discord removed the message.
                        # Let the Dashboard retry that idempotent cleanup using the
                        # channel recorded in the original deletion audit event.
                        previous_delete = None
                        if not rows:
                            previous_delete = await session.scalar(
                                select(AuditLogEntry).where(
                                    AuditLogEntry.guild_id == guild_id,
                                    AuditLogEntry.event_type == "reaction_role_panel_deleted",
                                    AuditLogEntry.resource_type == "discord_message",
                                    AuditLogEntry.resource_id == mid,
                                ).order_by(AuditLogEntry.id.desc()).limit(1)
                            )
                        if previous_delete is None or previous_delete.channel_id is None:
                            raise HTTPException(status_code=404, detail="Published reaction-role panel was not found.")
                        channel_id = previous_delete.channel_id
                    else:
                        if len(panel_rows) != len(rows):
                            raise HTTPException(
                                status_code=409,
                                detail="This message also contains legacy reaction mappings. Remove those mappings before deleting the whole panel.",
                            )
                        channel_id = panel_rows[0].channel_id
                        option_count = len(panel_rows)
                        for row in panel_rows:
                            await session.delete(row)
                        session.add(AuditLogEntry(
                            guild_id=guild_id, event_type="reaction_role_panel_deleted",
                            actor_id=actor_id, channel_id=channel_id,
                            resource_type="discord_message", resource_id=mid,
                            details={"option_count": option_count},
                        ))
            # Mappings are committed before the external Discord delete. If
            # Discord is temporarily unavailable, the remaining message is inert:
            # all queued/new bot events fail closed because no mapping remains.
            delete_path = f"/channels/{channel_id}/messages/{mid}"
            try:
                await _discord_api_request(
                    "DELETE", delete_path,
                    allow_not_found=True,
                )
            except asyncio.CancelledError:
                # Mapping deletion is already committed, so the panel is inert.
                # Retry Discord's idempotent DELETE once before propagating the
                # original cancellation; this also handles an unknown first result.
                try:
                    await _discord_api_request(
                        "DELETE", delete_path,
                        allow_not_found=True,
                    )
                except (Exception, asyncio.CancelledError):
                    log.exception(
                        "Could not finish cancelled role panel deletion for message %s; "
                        "its role mappings are already disabled.",
                        mid,
                    )
                raise
            except Exception:
                raise HTTPException(
                    status_code=502,
                    detail=(
                        "The role panel was disabled and its mappings were deleted, "
                        "but Discord could not remove the message. Try Delete panel again; "
                        "if Discord remains unavailable, delete that message manually."
                    ),
                ) from None
            return {"deleted": True, "message_id": str(mid)}
        except HTTPException:
            raise
        except SQLAlchemyError:
            raise HTTPException(status_code=503, detail="Reaction-role panel could not be deleted.") from None

    @app.post("/api/v1/guilds/{guild_id}/roles/reaction", tags=["dashboard"])
    async def add_dashboard_reaction_role(guild_id: int, payload: ReactionRolePayload, request: Request) -> dict[str, object]:
        db, actor_id, _guild, permissions = await dashboard_access(request, guild_id, ("roles.manage",))
        if not permissions.get("roles.manage", False):
            raise HTTPException(status_code=403, detail="Missing Calypsa permission: roles.manage.")
        channel_id = _snowflake(payload.channel_id, "Reaction-role channel")
        message_id = _snowflake(payload.message_id, "Reaction-role message")
        role_id = _snowflake(payload.role_id, "Reaction-role")
        assert channel_id and message_id and role_id
        try:
            # The legacy single-reaction route must use the same current
            # channel, hierarchy and elevated-permission validation as panels.
            await _validate_reaction_panel_targets(guild_id, channel_id, [role_id])
            async with db.session() as session:
                item = await RoleLifecycleService(session).add_reaction_role(
                    guild_id, channel_id, message_id, payload.emoji, role_id, actor_id,
                )
            return {"id": int(item.id), "channel_id": str(item.channel_id), "message_id": str(item.message_id),
                    "emoji": item.emoji, "role_id": str(item.role_id)}
        except (RoleLifecycleError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        except SQLAlchemyError:
            raise HTTPException(status_code=503, detail="Reaction role could not be saved.") from None

    @app.delete("/api/v1/guilds/{guild_id}/roles/reaction", tags=["dashboard"])
    async def remove_dashboard_reaction_role(
        guild_id: int, request: Request, message_id: str, emoji: str,
    ) -> dict[str, object]:
        db, actor_id, _guild, permissions = await dashboard_access(request, guild_id, ("roles.manage",))
        if not permissions.get("roles.manage", False):
            raise HTTPException(status_code=403, detail="Missing Calypsa permission: roles.manage.")
        mid = _snowflake(message_id, "Reaction-role message")
        assert mid
        try:
            async with db.session() as session:
                changed = await RoleLifecycleService(session).remove_reaction_role(
                    guild_id, mid, emoji, actor_id,
                )
            return {"removed": changed}
        except (RoleLifecycleError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        except SQLAlchemyError:
            raise HTTPException(status_code=503, detail="Reaction role could not be removed.") from None

    @app.post("/api/v1/guilds/{guild_id}/roles/temporary", status_code=202, tags=["dashboard"])
    async def queue_dashboard_temporary_role(
        guild_id: int, payload: TemporaryRolePayload, request: Request,
    ) -> dict[str, object]:
        db, actor_id, _guild, permissions = await dashboard_access(request, guild_id, ("roles.manage",))
        if not permissions.get("roles.manage", False):
            raise HTTPException(status_code=403, detail="Missing Calypsa permission: roles.manage.")
        user_id = _snowflake(payload.user_id, "Temporary-role member")
        role_id = _snowflake(payload.role_id, "Temporary-role")
        assert user_id and role_id
        if not 60 <= payload.duration_seconds <= 30 * 86400:
            raise HTTPException(status_code=422, detail="Temporary role duration must be between 60 seconds and 30 days.")
        try:
            async with db.session() as session:
                job = await SchedulerService(session).enqueue(
                    guild_id=guild_id,
                    job_type="role_action",
                    payload={
                        "actor_id": actor_id, "action": "temporary_grant",
                        "user_id": user_id, "role_id": role_id,
                        "duration_seconds": payload.duration_seconds,
                    },
                    run_at=datetime.now(UTC), created_by=actor_id, max_attempts=1,
                    idempotency_key=f"dashboard-role-{guild_id}-{actor_id}-{user_id}-{role_id}-{datetime.now(UTC).timestamp()}",
                )
            return {"job_id": int(job.id), "status": job.status}
        except SchedulerError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        except SQLAlchemyError:
            raise HTTPException(status_code=503, detail="Temporary role operation could not be queued.") from None

    @app.get("/api/v1/guilds/{guild_id}/recovery", tags=["dashboard"])
    async def dashboard_recovery(guild_id: int, request: Request) -> dict[str, object]:
        db, _actor_id, _guild, permissions = await dashboard_access(request, guild_id, ("security.manage",))
        if not permissions.get("security.manage", False):
            raise HTTPException(status_code=403, detail="Missing Calypsa permission: security.manage.")
        async with db.session() as session:
            snapshots = await StructureRecoveryService(session).recent(guild_id, limit=25)
        return {"snapshots": [{
            "id": int(row.id), "structure_type": row.structure_type, "structure_id": str(row.structure_id),
            "actor_id": str(row.actor_id) if row.actor_id else None, "status": row.status,
            "created_at": _iso(row.created_at), "recovered_by": str(row.recovered_by) if row.recovered_by else None,
            "recovered_at": _iso(row.recovered_at),
            "name": str((row.payload or {}).get("name", ""))[:120],
        } for row in snapshots]}

    @app.post("/api/v1/guilds/{guild_id}/recovery/{snapshot_id}/preview", tags=["dashboard"])
    async def preview_dashboard_recovery(guild_id: int, snapshot_id: int, request: Request) -> dict[str, object]:
        db, _actor_id, _guild, permissions = await dashboard_access(request, guild_id, ("security.manage",))
        if not permissions.get("security.manage", False):
            raise HTTPException(status_code=403, detail="Missing Calypsa permission: security.manage.")
        try:
            async with db.session() as session:
                preview = await StructureRecoveryService(session).preview(guild_id, snapshot_id)
            preview["created_at"] = _iso(preview["created_at"]) if isinstance(preview.get("created_at"), datetime) else preview.get("created_at")
            return preview
        except StructureRecoveryError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        except SQLAlchemyError:
            raise HTTPException(status_code=503, detail="Recovery preview is temporarily unavailable.") from None

    @app.post("/api/v1/guilds/{guild_id}/recovery/authorize", status_code=201, tags=["dashboard"])
    async def authorize_dashboard_recovery(guild_id: int, payload: RecoveryAuthorizationPayload, request: Request) -> dict[str, object]:
        db, actor_id, _guild, permissions = await dashboard_access(request, guild_id, ("security.manage",))
        if not permissions.get("security.manage", False):
            raise HTTPException(status_code=403, detail="Missing Calypsa permission: security.manage.")
        try:
            async with db.session() as session:
                token, expires_at = await StructureRecoveryService(session).create_request(
                    guild_id, payload.snapshot_id, actor_id, expires_seconds=payload.expires_seconds,
                )
                snapshot, _ = await StructureRecoveryService(session).inspect_request(
                    guild_id, actor_id, token,
                )
            return {
                "token": token,
                "snapshot_id": int(snapshot.id),
                "structure_type": snapshot.structure_type,
                "expires_at": _iso(expires_at),
                "confirmation_phrase": "CONFIRM STRUCTURE RECOVERY",
                "request_id": None,
            }
        except StructureRecoveryError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        except SQLAlchemyError:
            raise HTTPException(status_code=503, detail="Recovery authorization could not be created.") from None

    @app.post("/api/v1/guilds/{guild_id}/recovery/restore", status_code=202, tags=["dashboard"])
    async def queue_dashboard_recovery(
        guild_id: int, payload: RecoveryRestorePayload, request: Request,
    ) -> dict[str, object]:
        db, actor_id, _guild, permissions = await dashboard_access(request, guild_id, ("security.manage",))
        if not permissions.get("security.manage", False):
            raise HTTPException(status_code=403, detail="Missing Calypsa permission: security.manage.")
        if payload.confirmation != "CONFIRM STRUCTURE RECOVERY":
            raise HTTPException(status_code=422, detail="Type CONFIRM STRUCTURE RECOVERY to continue.")
        if not payload.reason.strip() or len(payload.reason) > 512:
            raise HTTPException(status_code=422, detail="Recovery reason must contain 1–512 characters.")
        try:
            async with db.session() as session:
                job = await SchedulerService(session).enqueue(
                    guild_id=guild_id, job_type="structure_restore",
                    payload={
                        "actor_id": actor_id, "token": payload.token,
                        "reason": payload.reason.strip(),
                    },
                    run_at=datetime.now(UTC), created_by=actor_id, max_attempts=1,
                    idempotency_key=f"dashboard-recovery-{guild_id}-{actor_id}-{payload.request_id}",
                )
            return {"job_id": int(job.id), "status": job.status}
        except SchedulerError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        except SQLAlchemyError:
            raise HTTPException(status_code=503, detail="Recovery could not be queued.") from None

    @app.get("/api/v1/guilds/{guild_id}/audit/operations", tags=["dashboard"])
    async def dashboard_audit_operations(guild_id: int, request: Request) -> dict[str, object]:
        db, _actor_id, _guild, permissions = await dashboard_access(request, guild_id, ("logs.view",))
        if not permissions.get("logs.view", False):
            raise HTTPException(status_code=403, detail="Missing Calypsa permission: logs.view.")
        try:
            async with db.session() as session:
                service = AuditLogService(session)
                settings = await service.get_settings(guild_id)
                stats = _safe_audit_statistics(await service.notification_statistics(guild_id))
                failed = await service.failed_notifications(guild_id, limit=25)
        except SQLAlchemyError:
            raise HTTPException(status_code=503, detail="Audit notification operations are temporarily unavailable.") from None
        except (TypeError, ValueError):
            raise HTTPException(status_code=503, detail="Audit notification operations are temporarily unavailable.") from None
        return {
            "settings": {
                "log_channel_id": str(settings.log_channel_id) if settings and settings.log_channel_id else None,
                "enabled": bool(settings.enabled) if settings else False,
                "retention_days": int(settings.audit_history_retention_days) if settings else 365,
                "reliability_alerts_enabled": bool(settings.reliability_alerts_enabled) if settings else False,
                "reliability_cooldown_seconds": int(settings.reliability_alert_cooldown_seconds) if settings else 900,
                "reliability_reservation": AuditLogService.reliability_alert_reservation_diagnostics(settings),
            },
            "stats": stats,
            "failed": [{
                "id": int(row.id), "channel_id": str(row.channel_id), "status": _safe_audit_label(row.status, _AUDIT_OUTBOX_STATUSES),
                "attempts": int(row.attempts or 0), "failure": _safe_audit_failure_category(row.last_failure_category)
                    if row.last_failure_category is not None else None,
                "created_at": _iso(row.created_at), "available_at": _iso(row.available_at),
            } for row in failed],
        }

    @app.get("/api/v1/guilds/{guild_id}/audit/notifications/{outbox_id}/diagnostics", tags=["dashboard"])
    async def dashboard_audit_notification_diagnostics(
        guild_id: int, outbox_id: int, request: Request,
    ) -> dict[str, object]:
        db, _actor_id, _guild, permissions = await dashboard_access(request, guild_id, ("logs.view",))
        if not permissions.get("logs.view", False):
            raise HTTPException(status_code=403, detail="Missing Calypsa permission: logs.view.")
        try:
            async with db.session() as session:
                diagnostics = await AuditLogService(session).notification_diagnostics(guild_id, outbox_id)
        except SQLAlchemyError:
            raise HTTPException(status_code=503, detail="Audit notification diagnostics are temporarily unavailable.") from None
        if diagnostics is None or not isinstance(diagnostics, Mapping) or diagnostics.get("status") != "failed":
            raise HTTPException(status_code=404, detail="Failed audit notification not found.")
        try:
            return _serialize_audit_notification_diagnostics(diagnostics, outbox_id)
        except (AttributeError, KeyError, TypeError, ValueError):
            raise HTTPException(status_code=503, detail="Audit notification diagnostics are temporarily unavailable.") from None

    @app.put("/api/v1/guilds/{guild_id}/audit/settings", tags=["dashboard"])
    async def update_dashboard_audit_settings(guild_id: int, payload: AuditSettingsPayload, request: Request) -> dict[str, object]:
        db, actor_id, _guild, permissions = await dashboard_access(request, guild_id, ("logs.manage",))
        if not permissions.get("logs.manage", False):
            raise HTTPException(status_code=403, detail="Missing Calypsa permission: logs.manage.")
        try:
            async with db.session() as session:
                service = AuditLogService(session)
                if payload.log_channel_id is not None:
                    channel_id = _snowflake(payload.log_channel_id, "Audit log channel")
                    assert channel_id is not None
                    settings = await service.set_log_channel(guild_id, channel_id, actor_id)
                else:
                    settings = await service.get_settings(guild_id)
                if not payload.enabled:
                    await service.disable_notifications(guild_id, actor_id)
                    settings = await service.get_settings(guild_id)
                if payload.retention_days is not None:
                    settings = await service.configure_history_retention(guild_id, actor_id, payload.retention_days)
                if payload.reliability_alerts_enabled is not None:
                    settings = await service.configure_reliability_alerts(
                        guild_id, actor_id, payload.reliability_alerts_enabled,
                        payload.reliability_cooldown_seconds if payload.reliability_cooldown_seconds is not None else 900,
                    )
            return {"saved": True, "enabled": bool(settings.enabled) if settings else False}
        except (ValueError, SQLAlchemyError) as exc:
            if isinstance(exc, SQLAlchemyError):
                raise HTTPException(status_code=503, detail="Audit settings could not be saved.") from None
            raise HTTPException(status_code=422, detail=str(exc)) from None

    @app.post("/api/v1/guilds/{guild_id}/audit/notifications/{outbox_id}/retry", tags=["dashboard"])
    async def retry_dashboard_audit_notification(guild_id: int, outbox_id: int, payload: AuditRetryPayload, request: Request) -> dict[str, object]:
        db, actor_id, _guild, permissions = await dashboard_access(request, guild_id, ("logs.manage",))
        if not permissions.get("logs.manage", False):
            raise HTTPException(status_code=403, detail="Missing Calypsa permission: logs.manage.")
        if payload.confirmation != "I_CONFIRM_AUDIT_RETRY":
            raise HTTPException(status_code=422, detail="Type I_CONFIRM_AUDIT_RETRY to requeue this notification.")
        async with db.session() as session:
            result = await AuditLogService(session).retry_failed_notification(guild_id, outbox_id, actor_id)
        if result is None:
            raise HTTPException(status_code=404, detail="Failed audit notification not found.")
        return result

    @app.get("/api/v1/guilds/{guild_id}/security/quarantine", tags=["dashboard"])
    async def dashboard_quarantine(guild_id: int, request: Request) -> dict[str, object]:
        db, _actor_id, _guild, permissions = await dashboard_access(request, guild_id, ("security.manage",))
        if not permissions.get("security.manage", False):
            raise HTTPException(status_code=403, detail="Missing Calypsa permission: security.manage.")
        async with db.session() as session:
            settings = await session.get(GuildQuarantineSettings, guild_id)
            rows = list((await session.scalars(
                select(QuarantineRecord).where(
                    QuarantineRecord.guild_id == guild_id,
                    QuarantineRecord.status.in_(("active", "pending", "unknown")),
                ).order_by(QuarantineRecord.created_at.desc(), QuarantineRecord.id.desc()).limit(100)
            )).all())
        return {
            "settings": {
                "role_id": str(settings.quarantine_role_id) if settings else None,
                "min_age_days": int(settings.min_account_age_days) if settings else None,
                "enabled": bool(settings.enabled) if settings else False,
            },
            "records": [{
                "id": int(row.id), "user_id": str(row.user_id), "role_id": str(row.role_id),
                "status": row.status, "created_at": _iso(row.created_at),
            } for row in rows],
        }

    @app.get("/api/v1/guilds/{guild_id}/moderation/policies", tags=["dashboard"])
    async def dashboard_moderation_policies(guild_id: int, request: Request) -> dict[str, object]:
        requested = ("moderation.warning_policy.manage", "moderation.mute_role.manage", "moderation.blacklist.manage")
        db, _actor_id, _guild, permissions = await dashboard_access(request, guild_id, requested)
        if not any(permissions.values()):
            raise HTTPException(status_code=403, detail="No moderation policy management permission is available.")
        async with db.session() as session:
            warning = await session.get(GuildWarningPolicy, guild_id)
            mute = await session.get(GuildMuteRoleSettings, guild_id)
            blacklist = list((await session.scalars(
                select(ModerationBlacklist).where(ModerationBlacklist.guild_id == guild_id)
                .order_by(ModerationBlacklist.created_at.desc(), ModerationBlacklist.id.desc()).limit(100)
            )).all())
        return {
            "warning_policy": {
                "enabled": bool(warning.enabled) if warning else False,
                "threshold": int(warning.threshold) if warning else 3,
                "window_days": int(warning.window_seconds // 86400) if warning else 30,
                "timeout_minutes": int(warning.timeout_seconds // 60) if warning else 60,
            },
            "mute_role_id": str(mute.role_id) if mute else None,
            "blacklist": [{
                "id": int(item.id), "user_id": str(item.user_id), "reason": str(item.reason)[:1000],
                "added_by": str(item.added_by), "created_at": _iso(item.created_at),
            } for item in blacklist],
        }

    @app.post("/api/v1/guilds/{guild_id}/moderation/warning-policy", status_code=202, tags=["dashboard"])
    async def queue_dashboard_warning_policy(
        guild_id: int, payload: WarningPolicyPayload, request: Request,
    ) -> dict[str, object]:
        db, actor_id, _guild, permissions = await dashboard_access(request, guild_id, ("moderation.warning_policy.manage",))
        if not permissions.get("moderation.warning_policy.manage", False):
            raise HTTPException(status_code=403, detail="Missing Calypsa permission: moderation.warning_policy.manage.")
        if not 2 <= payload.threshold <= 10 or not 1 <= payload.window_days <= 90 or not 1 <= payload.timeout_minutes <= 40320:
            raise HTTPException(status_code=422, detail="Warning policy values are outside Calypsa's safe bounds.")
        async with db.session() as session:
            job = await SchedulerService(session).enqueue(
                guild_id=guild_id, job_type="security_action",
                payload={"actor_id": actor_id, "action": "warning_policy",
                         "enabled": payload.enabled, "threshold": payload.threshold,
                         "window_days": payload.window_days, "timeout_minutes": payload.timeout_minutes},
                run_at=datetime.now(UTC), created_by=actor_id, max_attempts=1,
            )
        return {"job_id": int(job.id), "status": job.status}

    @app.post("/api/v1/guilds/{guild_id}/moderation/mute-role", status_code=202, tags=["dashboard"])
    async def queue_dashboard_mute_role(guild_id: int, payload: MuteRolePayload, request: Request) -> dict[str, object]:
        db, actor_id, _guild, permissions = await dashboard_access(request, guild_id, ("moderation.mute_role.manage",))
        if not permissions.get("moderation.mute_role.manage", False):
            raise HTTPException(status_code=403, detail="Missing Calypsa permission: moderation.mute_role.manage.")
        role_id = _snowflake(payload.role_id, "Mute role")
        assert role_id is not None
        async with db.session() as session:
            job = await SchedulerService(session).enqueue(
                guild_id=guild_id, job_type="security_action",
                payload={"actor_id": actor_id, "action": "mute_role", "role_id": role_id},
                run_at=datetime.now(UTC), created_by=actor_id, max_attempts=1,
            )
        return {"job_id": int(job.id), "status": job.status}

    @app.post("/api/v1/guilds/{guild_id}/moderation/blacklist", tags=["dashboard"])
    async def add_dashboard_blacklist(guild_id: int, payload: BlacklistPayload, request: Request) -> dict[str, object]:
        db, actor_id, _guild, permissions = await dashboard_access(request, guild_id, ("moderation.blacklist.manage",))
        if not permissions.get("moderation.blacklist.manage", False):
            raise HTTPException(status_code=403, detail="Missing Calypsa permission: moderation.blacklist.manage.")
        user_id = _snowflake(payload.user_id, "Blacklist member")
        assert user_id is not None
        reason = payload.reason.strip()
        if not reason or len(reason) > 1000:
            raise HTTPException(status_code=422, detail="Blacklist reason must contain 1–1,000 characters.")
        async with db.session() as session:
            exists = await session.scalar(select(ModerationBlacklist.id).where(
                ModerationBlacklist.guild_id == guild_id, ModerationBlacklist.user_id == user_id,
            ))
            if exists is not None:
                raise HTTPException(status_code=409, detail="That member is already on the moderation blacklist.")
            item = ModerationBlacklist(guild_id=guild_id, user_id=user_id, reason=reason, added_by=actor_id)
            session.add(item)
            session.add(AuditLogEntry(
                guild_id=guild_id, event_type="moderation_blacklist_member_added",
                actor_id=actor_id, target_id=user_id, details={"reason_provided": True},
            ))
            await session.commit()
        return {"id": int(item.id), "user_id": str(user_id)}

    @app.delete("/api/v1/guilds/{guild_id}/moderation/blacklist", tags=["dashboard"])
    async def remove_dashboard_blacklist(guild_id: int, request: Request, user_id: str) -> dict[str, object]:
        db, actor_id, _guild, permissions = await dashboard_access(request, guild_id, ("moderation.blacklist.manage",))
        if not permissions.get("moderation.blacklist.manage", False):
            raise HTTPException(status_code=403, detail="Missing Calypsa permission: moderation.blacklist.manage.")
        member_id = _snowflake(user_id, "Blacklist member")
        assert member_id is not None
        async with db.session() as session:
            row = await session.scalar(select(ModerationBlacklist).where(
                ModerationBlacklist.guild_id == guild_id, ModerationBlacklist.user_id == member_id,
            ).with_for_update())
            if row is None:
                raise HTTPException(status_code=404, detail="Member is not on the moderation blacklist.")
            await session.delete(row)
            session.add(AuditLogEntry(
                guild_id=guild_id, event_type="moderation_blacklist_member_removed",
                actor_id=actor_id, target_id=member_id, details={},
            ))
            await session.commit()
        return {"removed": True}

    @app.get("/api/v1/guilds/{guild_id}/security/allowlist", tags=["dashboard"])
    async def dashboard_security_allowlist(guild_id: int, request: Request) -> dict[str, object]:
        db, _actor_id, _guild, permissions = await dashboard_access(request, guild_id, ("security.manage",))
        if not permissions.get("security.manage", False):
            raise HTTPException(status_code=403, detail="Missing Calypsa permission: security.manage.")
        async with db.session() as session:
            rows = list((await session.scalars(
                select(SecurityAllowlist).where(SecurityAllowlist.guild_id == guild_id)
                .order_by(SecurityAllowlist.created_at.desc(), SecurityAllowlist.id.desc()).limit(100)
            )).all())
        return {"members": [{
            "id": int(row.id), "user_id": str(row.user_id),
            "reason": str(row.reason or "")[:500], "created_by": str(row.created_by),
            "created_at": _iso(row.created_at),
        } for row in rows]}

    @app.post("/api/v1/guilds/{guild_id}/security/allowlist", tags=["dashboard"])
    async def add_dashboard_allowlist(guild_id: int, payload: AllowlistPayload, request: Request) -> dict[str, object]:
        db, actor_id, _guild, permissions = await dashboard_access(request, guild_id, ("security.manage",))
        if not permissions.get("security.manage", False):
            raise HTTPException(status_code=403, detail="Missing Calypsa permission: security.manage.")
        member_id = _snowflake(payload.user_id, "Security allowlist member")
        assert member_id is not None
        async with db.session() as session:
            try:
                item = await SecurityService(session).add_allowlist(guild_id, member_id, actor_id, payload.reason.strip() or None)
            except SecurityError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from None
        return {"id": int(item.id), "user_id": str(item.user_id)}

    @app.delete("/api/v1/guilds/{guild_id}/security/allowlist", tags=["dashboard"])
    async def remove_dashboard_allowlist(guild_id: int, request: Request, user_id: str) -> dict[str, object]:
        db, actor_id, _guild, permissions = await dashboard_access(request, guild_id, ("security.manage",))
        if not permissions.get("security.manage", False):
            raise HTTPException(status_code=403, detail="Missing Calypsa permission: security.manage.")
        member_id = _snowflake(user_id, "Security allowlist member")
        assert member_id is not None
        async with db.session() as session:
            try:
                changed = await SecurityService(session).remove_allowlist(guild_id, member_id, actor_id)
            except SecurityError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from None
        return {"removed": changed}

    @app.get("/api/v1/guilds/{guild_id}/moderation/stats", tags=["dashboard"])
    async def dashboard_moderation_stats(guild_id: int, request: Request) -> dict[str, object]:
        db, _actor_id, _guild, permissions = await dashboard_access(request, guild_id, ("moderation.case.view",))
        if not permissions.get("moderation.case.view", False):
            raise HTTPException(status_code=403, detail="Missing Calypsa permission: moderation.case.view.")
        async with db.session() as session:
            rows = await ModerationService(session).get_staff_stats(guild_id)
        return {"rows": [{
            "moderator_user_id": str(mod),
            "action": action,
            "count": int(count),
            "last_action_at": _iso(latest),
        } for mod, action, count, latest in rows]}

    @app.put("/api/v1/guilds/{guild_id}/community/tickets/settings", tags=["dashboard"])
    async def update_dashboard_ticket_settings(
        guild_id: int, payload: TicketSettingsPayload, request: Request,
    ) -> dict[str, object]:
        db, actor_id, _guild, permissions = await dashboard_access(request, guild_id, ("community.manage",))
        if not permissions.get("community.manage", False):
            raise HTTPException(status_code=403, detail="Missing Calypsa permission: community.manage.")
        category_id = _snowflake(payload.category_id, "Ticket category")
        staff_role_id = _snowflake(payload.staff_role_id, "Ticket staff role")
        transcript_channel_id = _snowflake(payload.transcript_channel_id, "Ticket transcript channel")
        async with db.session() as session:
            item = await CommunityWorkflowService(session).configure_tickets(
                guild_id, actor_id, category_id, staff_role_id, transcript_channel_id,
            )
            return {
                "category_id": str(item.category_id) if item.category_id else None,
                "staff_role_id": str(item.staff_role_id) if item.staff_role_id else None,
                "transcript_channel_id": str(item.transcript_channel_id) if item.transcript_channel_id else None,
            }

    @app.post("/api/v1/guilds/{guild_id}/community/tickets/close", status_code=202, tags=["dashboard"])
    async def queue_dashboard_ticket_close(
        guild_id: int, payload: TicketClosePayload, request: Request,
    ) -> dict[str, object]:
        db, actor_id, _guild, permissions = await dashboard_access(request, guild_id, ("community.manage",))
        if not permissions.get("community.manage", False):
            raise HTTPException(status_code=403, detail="Missing Calypsa permission: community.manage.")
        channel_id = _snowflake(payload.channel_id, "Ticket channel")
        assert channel_id is not None
        async with db.session() as session:
            job = await SchedulerService(session).enqueue(
                guild_id=guild_id, job_type="ticket_close",
                payload={"actor_id": actor_id, "channel_id": channel_id},
                run_at=datetime.now(UTC), created_by=actor_id, max_attempts=1,
                idempotency_key=f"dashboard-ticket-close-{guild_id}-{channel_id}-{actor_id}-{datetime.now(UTC).timestamp()}",
            )
        return {"job_id": int(job.id), "status": job.status}

    @app.post("/api/v1/guilds/{guild_id}/security/quarantine/actions", status_code=202, tags=["dashboard"])
    async def queue_dashboard_quarantine_action(
        guild_id: int, payload: QuarantineActionPayload, request: Request,
    ) -> dict[str, object]:
        db, actor_id, _guild, permissions = await dashboard_access(request, guild_id, ("security.manage",))
        if not permissions.get("security.manage", False):
            raise HTTPException(status_code=403, detail="Missing Calypsa permission: security.manage.")
        if payload.action not in {"configure", "disable", "release"}:
            raise HTTPException(status_code=422, detail="Unsupported quarantine action.")
        role_id = _snowflake(payload.role_id, "Quarantine role") if payload.action == "configure" else None
        target_id = _snowflake(payload.target_user_id, "Quarantine target") if payload.action == "release" else None
        if payload.action == "configure" and (role_id is None or payload.min_age_days is None or not 1 <= payload.min_age_days <= 365):
            raise HTTPException(status_code=422, detail="Configure requires a role ID and an account-age threshold from 1 to 365 days.")
        async with db.session() as session:
            job = await SchedulerService(session).enqueue(
                guild_id=guild_id, job_type="security_action",
                payload={
                    "actor_id": actor_id, "action": payload.action, "role_id": role_id,
                    "min_age_days": payload.min_age_days, "target_user_id": target_id,
                },
                run_at=datetime.now(UTC), created_by=actor_id, max_attempts=1,
                idempotency_key=f"dashboard-quarantine-{guild_id}-{actor_id}-{payload.action}-{target_id or role_id or 'guild'}-{datetime.now(UTC).timestamp()}",
            )
        return {"job_id": int(job.id), "status": job.status}

    @app.get("/api/v1/guilds/{guild_id}/voice/runtime", tags=["dashboard"])
    async def dashboard_voice_runtime(guild_id: int, request: Request) -> dict[str, object]:
        _db, _actor_id, _guild, permissions = await dashboard_access(request, guild_id, ("voice.test",))
        if not permissions.get("voice.test", False):
            raise HTTPException(status_code=403, detail="Missing Calypsa permission: voice.test.")
        from calypsa.voice_support import voice_runtime_report
        return voice_runtime_report()

    @app.post("/api/v1/guilds/{guild_id}/voice/test", status_code=202, tags=["dashboard"])
    async def queue_dashboard_voice_test(
        guild_id: int, payload: VoiceTestPayload, request: Request,
    ) -> dict[str, object]:
        db, actor_id, _guild, permissions = await dashboard_access(request, guild_id, ("voice.test",))
        if not permissions.get("voice.test", False):
            raise HTTPException(status_code=403, detail="Missing Calypsa permission: voice.test.")
        channel_id = _snowflake(payload.channel_id, "Voice channel")
        assert channel_id is not None
        async with db.session() as session:
            job = await SchedulerService(session).enqueue(
                guild_id=guild_id, job_type="voice_test",
                payload={"actor_id": actor_id, "channel_id": channel_id},
                run_at=datetime.now(UTC), created_by=actor_id, max_attempts=1,
                idempotency_key=f"dashboard-voice-{guild_id}-{actor_id}-{channel_id}-{datetime.now(UTC).timestamp()}",
            )
        return {"job_id": int(job.id), "status": job.status}
