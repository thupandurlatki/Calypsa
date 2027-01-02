import pytest
from pydantic import ValidationError

from calypsa.dashboard_extensions import (
    AuditRetryPayload,
    AuditSettingsPayload,
    CommunitySettingsPayload,
    TicketClosePayload,
    TicketPanelPublishPayload,
    ModStatsQueryPayload,
    ReactionPanelOptionPayload,
    ReactionPanelPayload,
    PersistedRolePayload,
    ReactionRolePayload,
    RecoveryRestorePayload,
    TemporaryRolePayload,
    VoiceTestPayload,
)


def test_extension_snowflake_payloads_are_strict():
    payload = CommunitySettingsPayload.model_validate({
        "suggestion_channel_id": "123456789012345678",
        "report_channel_id": None,
    })
    assert payload.suggestion_channel_id == "123456789012345678"
    with __import__("pytest").raises(ValidationError):
        CommunitySettingsPayload.model_validate({"suggestion_channel_id": 123456789012345678})
    with __import__("pytest").raises(ValidationError):
        ReactionRolePayload.model_validate({
            "channel_id": "123", "message_id": "456", "emoji": "✅",
            "role_id": 789, "unexpected": True,
        })


def test_recovery_and_voice_payloads_forbid_untrusted_fields():
    recovery = RecoveryRestorePayload.model_validate({
        "token": "token", "reason": "Recover deleted channel",
        "confirmation": "CONFIRM STRUCTURE RECOVERY",
    })
    assert recovery.reason == "Recover deleted channel"
    voice = VoiceTestPayload.model_validate({"channel_id": "123456789012345678"})
    assert voice.channel_id.isdecimal()
    with __import__("pytest").raises(ValidationError):
        VoiceTestPayload.model_validate({"channel_id": "123", "skip_permissions": True})


def test_persisted_role_payload_requires_strict_snowflakes():
    payload = PersistedRolePayload.model_validate({
        "user_id": "123", "role_id": "456",
    })
    assert payload.user_id == "123"
    with __import__("pytest").raises(ValidationError):
        PersistedRolePayload.model_validate({"user_id": 123, "role_id": "456"})

def test_temporary_role_payload_requires_bounded_integer():
    payload = TemporaryRolePayload.model_validate({
        "user_id": "123", "role_id": "456", "duration_seconds": 3600,
    })
    assert payload.duration_seconds == 3600
    with __import__("pytest").raises(ValidationError):
        TemporaryRolePayload.model_validate({
            "user_id": "123", "role_id": "456", "duration_seconds": True,
        })


@pytest.mark.asyncio
async def test_dashboard_audit_notification_diagnostics_is_guild_scoped_read_only_and_payload_free(monkeypatch):
    from contextlib import asynccontextmanager
    from datetime import UTC, datetime
    from types import SimpleNamespace

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from calypsa.audit_logging import AuditLogService
    from calypsa.dashboard_extensions import register_dashboard_extension_routes

    started = datetime(2027, 1, 1, 10, 0, tzinfo=UTC)
    finished = datetime(2027, 1, 1, 10, 0, 2, tzinfo=UTC)
    captured = {}

    class Database:
        @asynccontextmanager
        async def session(self):
            yield object()

    async def diagnostics(self, guild_id, outbox_id):
        captured["scope"] = (guild_id, outbox_id)
        if outbox_id == 88:
            return None
        if outbox_id == 89:
            return {
                "outbox_id": outbox_id, "channel_id": 555, "status": "delivered",
                "attempts": 1, "failure_category": None, "created_at": started,
                "available_at": None, "delivered_at": finished, "history": [],
            }
        history = []
        for attempt_id in range(1, 26):
            row = {
                "id": attempt_id, "attempt_number": attempt_id, "outcome": "failed",
                "failure_category": "forbidden", "retry_delay_seconds": 30.0,
                "started_at": started, "finished_at": finished,
            }
            if attempt_id == 25:
                row["outcome"] = "private_stacktrace_value"
                row["failure_category"] = "private_exception:database_password"
            history.append(SimpleNamespace(**row) if attempt_id % 2 else row)
        return {
            "outbox_id": outbox_id, "channel_id": 555, "status": "failed",
            "attempts": 25, "failure_category": "private_exception:database_password",
            "created_at": started, "available_at": finished, "delivered_at": None,
            "history": history,
        }

    monkeypatch.setattr(AuditLogService, "notification_diagnostics", diagnostics)

    def client_for(permissions):
        async def access(_request, _guild_id, requested):
            captured["permissions_requested"] = requested
            return Database(), 42, {}, permissions
        app = FastAPI()
        register_dashboard_extension_routes(app, access)
        return TestClient(app)

    with client_for({"logs.view": True, "logs.manage": False}) as client:
        response = client.get("/api/v1/guilds/100/audit/notifications/77/diagnostics")
    assert response.status_code == 200
    body = response.json()
    assert captured["scope"] == (100, 77)
    assert captured["permissions_requested"] == ("logs.view",)
    assert body["outbox_id"] == 77
    assert body["channel_id"] == "555"
    assert body["status"] == "failed"
    assert body["attempts"] == 25
    assert body["failure_category"] == "unknown"
    assert body["created_at"] == started.isoformat()
    assert len(body["history"]) == 20
    assert [item["id"] for item in body["history"]] == list(range(25, 5, -1))
    assert body["history"][0]["outcome"] == "unknown"
    assert body["history"][0]["failure_category"] == "unknown"
    assert body["history"][1]["outcome"] == "failed"
    assert body["history"][1]["failure_category"] == "forbidden"
    assert all("payload" not in item for item in body["history"])
    assert "payload" not in body
    assert "database_password" not in response.text

    with client_for({"logs.view": False, "logs.manage": True}) as client:
        denied = client.get("/api/v1/guilds/100/audit/notifications/77/diagnostics")
    assert denied.status_code == 403

    with client_for({"logs.view": True}) as client:
        missing = client.get("/api/v1/guilds/100/audit/notifications/88/diagnostics")
        no_longer_failed = client.get("/api/v1/guilds/100/audit/notifications/89/diagnostics")
    assert missing.status_code == 404
    assert no_longer_failed.status_code == 404


@pytest.mark.asyncio
async def test_dashboard_audit_operations_normalizes_unknown_database_labels(monkeypatch):
    from contextlib import asynccontextmanager
    from datetime import UTC, datetime
    from types import SimpleNamespace

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from calypsa.audit_logging import AuditLogService
    from calypsa.dashboard_extensions import register_dashboard_extension_routes

    class Database:
        @asynccontextmanager
        async def session(self):
            yield object()

    async def get_settings(self, guild_id):
        return None

    async def statistics(self, guild_id):
        return {
            "statuses": {"failed": 1, "secret_status": 3},
            "failures": {"forbidden": 1, "http_429_retry_exhausted": 2,
                         "http_999": 4, "secret_exception:token": 5},
            "attempts": {"failed": 1, "secret_outcome": 2},
            "total": 4, "failure_rate_percent": 25.0,
            "pending_age_seconds": None, "processing_age_seconds": None, "alerts": [],
        }

    async def failed(self, guild_id, limit=25):
        return [SimpleNamespace(
            id=7, channel_id=555, status="failed", attempts=2,
            last_failure_category="secret_exception:token",
            created_at=datetime(2027, 1, 1, tzinfo=UTC), available_at=None,
        )]

    monkeypatch.setattr(AuditLogService, "get_settings", get_settings)
    monkeypatch.setattr(AuditLogService, "notification_statistics", statistics)
    monkeypatch.setattr(AuditLogService, "failed_notifications", failed)

    async def access(_request, _guild_id, requested):
        assert requested == ("logs.view",)
        return Database(), 42, {}, {"logs.view": True}

    app = FastAPI()
    register_dashboard_extension_routes(app, access)
    with TestClient(app) as client:
        response = client.get("/api/v1/guilds/100/audit/operations")
    assert response.status_code == 200
    body = response.json()
    assert body["stats"]["statuses"] == {"failed": 1, "unknown": 3}
    assert body["stats"]["failures"] == {
        "forbidden": 1, "http_429_retry_exhausted": 2, "unknown": 9,
    }
    assert body["stats"]["attempts"] == {"failed": 1, "unknown": 2}
    assert body["failed"][0]["failure"] == "unknown"
    assert body["failed"][0]["status"] == "failed"
    assert "secret_exception" not in response.text
    assert "secret_status" not in response.text
    assert "secret_outcome" not in response.text


@pytest.mark.asyncio
async def test_dashboard_audit_diagnostics_rejects_malformed_history_with_generic_503(monkeypatch):
    from contextlib import asynccontextmanager

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from calypsa.audit_logging import AuditLogService
    from calypsa.dashboard_extensions import register_dashboard_extension_routes

    class Database:
        @asynccontextmanager
        async def session(self):
            yield object()

    async def diagnostics(self, guild_id, outbox_id):
        return {
            "outbox_id": outbox_id, "channel_id": 555, "status": "failed",
            "attempts": 1, "failure_category": "forbidden",
            "created_at": None, "available_at": None, "delivered_at": None,
            "history": "not-a-history-list",
        }

    monkeypatch.setattr(AuditLogService, "notification_diagnostics", diagnostics)

    async def access(_request, _guild_id, _requested):
        return Database(), 42, {}, {"logs.view": True}

    app = FastAPI()
    register_dashboard_extension_routes(app, access)
    with TestClient(app) as client:
        response = client.get("/api/v1/guilds/100/audit/notifications/77/diagnostics")
    assert response.status_code == 503
    assert response.json()["detail"] == "Audit notification diagnostics are temporarily unavailable."


@pytest.mark.asyncio
async def test_dashboard_audit_diagnostics_maps_database_errors_to_generic_503(monkeypatch):
    from contextlib import asynccontextmanager

    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from sqlalchemy.exc import SQLAlchemyError

    from calypsa.audit_logging import AuditLogService
    from calypsa.dashboard_extensions import register_dashboard_extension_routes

    class Database:
        @asynccontextmanager
        async def session(self):
            yield object()

    async def diagnostics(self, guild_id, outbox_id):
        raise SQLAlchemyError("private database diagnostic detail")

    monkeypatch.setattr(AuditLogService, "notification_diagnostics", diagnostics)

    async def access(_request, _guild_id, requested):
        return Database(), 42, {}, {"logs.view": True}

    app = FastAPI()
    register_dashboard_extension_routes(app, access)
    with TestClient(app) as client:
        response = client.get("/api/v1/guilds/100/audit/notifications/77/diagnostics")
    assert response.status_code == 503
    assert response.json()["detail"] == "Audit notification diagnostics are temporarily unavailable."
    assert "private database diagnostic detail" not in response.text


def test_audit_retry_payload_is_exact():
    assert AuditRetryPayload.model_validate({
        "confirmation": "I_CONFIRM_AUDIT_RETRY",
    }).confirmation == "I_CONFIRM_AUDIT_RETRY"
    with __import__("pytest").raises(ValidationError):
        AuditRetryPayload.model_validate({
            "confirmation": "I_CONFIRM_AUDIT_RETRY", "payload": {"raw": "x"},
        })


def test_ticket_close_and_stats_query_payloads_are_strict():
    payload = TicketClosePayload.model_validate({"channel_id": "123456789012345678"})
    assert payload.channel_id.isdecimal()
    with __import__("pytest").raises(ValidationError):
        TicketClosePayload.model_validate({
            "channel_id": 123456789012345678,
            "force": True,
        })

    stats = ModStatsQueryPayload.model_validate({"moderator_user_id": "123"})
    assert stats.moderator_user_id == "123"



def test_reaction_role_panel_payload_supports_all_modes_with_strict_option_shapes():
    reaction = ReactionPanelPayload.model_validate({
        "channel_id": "123456789012345678",
        "title": "Choose games",
        "description": "Pick all games you play.",
        "panel_type": "reaction",
        "selection_mode": "multi",
        "options": [
            {"emoji": "🎮", "label": "Genshin Impact", "role_id": "234567890123456789"},
            {"emoji": "🚂", "label": "Honkai: Star Rail", "role_id": "345678901234567890"},
        ],
    })
    assert reaction.panel_type == "reaction"
    assert reaction.selection_mode == "multi"
    assert len(reaction.options) == 2

    buttons = ReactionPanelPayload.model_validate({
        "channel_id": "123456789012345678",
        "panel_type": "buttons",
        "selection_mode": "unique",
        "options": [{"label": "News", "role_id": "234567890123456789"}],
    })
    assert buttons.panel_type == "buttons"
    assert buttons.selection_mode == "unique"
    assert buttons.options[0].emoji == ""

    dropdown = ReactionPanelPayload.model_validate({
        "channel_id": "123456789012345678",
        "panel_type": "select",
        "selection_mode": "multi",
        "options": [{"label": "Announcements", "role_id": "234567890123456789"}],
    })
    assert dropdown.panel_type == "select"


def test_reaction_role_panel_payload_rejects_unknown_types_and_untrusted_option_fields():
    with __import__("pytest").raises(ValidationError):
        ReactionPanelPayload.model_validate({
            "channel_id": "123456789012345678",
            "panel_type": "modal",
            "options": [{"label": "News", "role_id": "234567890123456789"}],
        })
    with __import__("pytest").raises(ValidationError):
        ReactionPanelOptionPayload.model_validate({
            "emoji": "✅", "label": "Verified", "role_id": "234567890123456789",
            "administrator": True,
        })


def test_reaction_panel_channel_validation_allows_only_guild_text_channels():
    from fastapi import HTTPException
    from calypsa.dashboard_extensions import _validate_reaction_panel_channel

    # Discord guild text and announcement channels are the only panel targets.
    for channel_type in (0, 5):
        _validate_reaction_panel_channel(
            {"id": "234567890123456789", "guild_id": "123456789012345678", "type": channel_type},
            123456789012345678,
        )

    for channel_type in (1, 2, 3, 4, 10, 11, 12, 13, 14, 15, 16):
        with pytest.raises(HTTPException) as error:
            _validate_reaction_panel_channel(
                {
                    "id": "234567890123456789",
                    "guild_id": "123456789012345678",
                    "type": channel_type,
                },
                123456789012345678,
            )
        assert error.value.status_code == 422
        assert "text or announcement" in str(error.value.detail).lower()

    with pytest.raises(HTTPException) as wrong_guild:
        _validate_reaction_panel_channel(
            {"id": "234567890123456789", "guild_id": "999999999999999999", "type": 0},
            123456789012345678,
        )
    assert wrong_guild.value.status_code == 422
    assert "does not belong" in str(wrong_guild.value.detail).lower()

    with pytest.raises(HTTPException):
        _validate_reaction_panel_channel(
            {"id": "234567890123456789", "guild_id": "123456789012345678", "type": "invalid"},
            123456789012345678,
        )


@pytest.mark.asyncio
async def test_reaction_panel_rejects_unsupported_channel_before_role_or_message_calls(monkeypatch):
    from fastapi import HTTPException
    from calypsa.dashboard_extensions import _validate_reaction_panel_targets

    calls = []

    async def fake_discord_request(method, path, **kwargs):
        calls.append((method, path))
        return {
            "id": "234567890123456789",
            "guild_id": "123456789012345678",
            "type": 2,
        }

    monkeypatch.setattr(
        "calypsa.dashboard_extensions._discord_api_request",
        fake_discord_request,
    )
    with pytest.raises(HTTPException) as error:
        await _validate_reaction_panel_targets(
            123456789012345678,
            234567890123456789,
            [345678901234567890],
        )

    assert error.value.status_code == 422
    assert calls == [("GET", "/channels/234567890123456789")]



def test_reaction_role_panel_emoji_identity_matches_dashboard_normalization():
    from calypsa.dashboard_extensions import _reaction_panel_emoji_identity

    # Variation selector and canonically equivalent Unicode spellings are the
    # same identity, just as they are in the Dashboard validator.
    assert _reaction_panel_emoji_identity("🎮") == _reaction_panel_emoji_identity("🎮\ufe0f")
    assert _reaction_panel_emoji_identity("e\u0301") == _reaction_panel_emoji_identity("é")
    assert _reaction_panel_emoji_identity("I") == _reaction_panel_emoji_identity("i")
    assert _reaction_panel_emoji_identity("ß") != _reaction_panel_emoji_identity("ss")

    # Discord's emoji ID is stable across changed names and animated markers.
    assert _reaction_panel_emoji_identity(
        "<:party:123456789012345678>"
    ) == _reaction_panel_emoji_identity(
        "<a:renamed:123456789012345678>"
    )
    assert _reaction_panel_emoji_identity(
        "<:party:123456789012345678>"
    ) != _reaction_panel_emoji_identity(
        "<:party:123456789012345679>"
    )


def test_reaction_role_panel_discord_emoji_formatting():
    from calypsa.dashboard_extensions import (
        _panel_emoji_component, _panel_reaction_path_emoji, _reaction_panel_prefix,
    )

    assert _panel_emoji_component("🎮") == {"name": "🎮"}
    assert _panel_emoji_component("<a:party:123456789012345678>") == {
        "name": "party", "id": "123456789012345678", "animated": True,
    }
    assert _panel_reaction_path_emoji("<:party:123456789012345678>") == "party%3A123456789012345678"
    assert _reaction_panel_prefix("buttons", "unique") == "__calypsa_buttons_unique__:"



def test_reaction_role_panels_block_privileged_self_assignable_roles():
    from calypsa.role_security import DISCORD_SELF_ASSIGN_BLOCKED_PERMISSIONS

    for permission_bit in (1, 2, 3, 4, 5, 7, 13, 27, 28, 29, 30, 33, 34, 40):
        assert DISCORD_SELF_ASSIGN_BLOCKED_PERMISSIONS & (1 << permission_bit)


def test_dashboard_panel_deletion_uses_exclusive_cross_service_lock():
    import inspect
    import calypsa.dashboard_extensions as dashboard_extensions

    source = inspect.getsource(
        dashboard_extensions.register_dashboard_extension_routes,
    )
    delete_route = source.index(
        '@app.delete("/api/v1/guilds/{guild_id}/roles/reaction-panels/{message_id}"'
    )
    legacy_route = source.index(
        '@app.post("/api/v1/guilds/{guild_id}/roles/reaction"',
        delete_route,
    )
    handler = source[delete_route:legacy_route]

    lock = handler.index("reaction_role_panel_access_lock(")
    database_cleanup = handler.index("await session.delete(row)")
    delete_path = handler.index('delete_path = f"/channels/{channel_id}/messages/{mid}"')
    discord_delete = handler.index('"DELETE", delete_path', delete_path)
    assert handler.index("shared=False", lock) < database_cleanup < delete_path < discord_delete


def test_dashboard_role_panel_persists_mappings_before_activating_discord_message():
    import inspect
    import calypsa.dashboard_extensions as dashboard_extensions

    source = inspect.getsource(
        dashboard_extensions.register_dashboard_extension_routes,
    )
    create_route = source.index(
        '@app.post("/api/v1/guilds/{guild_id}/roles/reaction-panels"'
    )
    delete_route = source.index(
        '@app.delete("/api/v1/guilds/{guild_id}/roles/reaction-panels/',
        create_route,
    )
    handler = source[create_route:delete_route]

    placeholder = handler.index('"Preparing Calypsa role panel…"')
    exclusive_lock = handler.index("reaction_role_panel_access_lock(")
    mapping_insert = handler.index("session.add_all([", exclusive_lock)
    flush = handler.index("await session.flush()", mapping_insert)
    activation = handler.index('"PATCH",', flush)
    activation_target = handler.index(
        'f"/channels/{channel_id}/messages/{message_id}"',
        activation,
    )
    reaction_seed = handler.index(
        'f"/channels/{channel_id}/messages/{message_id}/reactions/',
        activation_target,
    )

    assert placeholder < exclusive_lock < mapping_insert < flush < activation
    assert activation < activation_target < reaction_seed
    assert "shared=False" in handler[exclusive_lock:activation]


def test_dashboard_role_panel_creation_cleans_up_uncommitted_placeholder():
    import inspect
    import calypsa.dashboard_extensions as dashboard_extensions

    source = inspect.getsource(
        dashboard_extensions.register_dashboard_extension_routes,
    )
    create_route = source.index(
        '@app.post("/api/v1/guilds/{guild_id}/roles/reaction-panels"'
    )
    delete_route = source.index(
        '@app.delete("/api/v1/guilds/{guild_id}/roles/reaction-panels/',
        create_route,
    )
    handler = source[create_route:delete_route]

    cleanup = handler.index('"DELETE", f"/channels/{channel_id}/messages/{message_id}"')
    flush = handler.index("await session.flush()")
    rollback_cleanup = handler.index("except BaseException", flush)
    cleanup_handler = handler[rollback_cleanup:]
    assert rollback_cleanup < cleanup
    assert "original_error" in cleanup_handler
    assert "asyncio.CancelledError" in cleanup_handler
    assert "allow_not_found=True" in handler[cleanup:cleanup + 180]
    assert handler.rfind("raise") > cleanup
    assert "task cancellation" in handler[rollback_cleanup:cleanup].lower()


def test_community_greeting_payload_and_channel_scope_are_strict():
    from fastapi import HTTPException
    from calypsa.dashboard_extensions import _validate_community_text_channel

    payload = CommunitySettingsPayload.model_validate({
        "welcome_channel_id": "123456789012345678",
        "welcome_message": "Welcome {mention}",
        "welcome_dm_message": None,
        "welcome_include_bots": False,
        "leave_channel_id": None,
        "leave_message": None,
        "boost_channel_id": "223456789012345678",
        "boost_message": "Thanks!",
    })
    assert payload.welcome_channel_id == "123456789012345678"
    assert payload.welcome_include_bots is False

    with pytest.raises(ValidationError):
        CommunitySettingsPayload.model_validate({"welcome_channel_id": 123456789012345678})
    with pytest.raises(ValidationError):
        CommunitySettingsPayload.model_validate({"welcome_include_bots": "false"})

    _validate_community_text_channel(
        {"guild_id": "123456789012345678", "type": 0},
        123456789012345678,
        "Welcome channel",
    )
    with pytest.raises(HTTPException) as wrong_guild:
        _validate_community_text_channel(
            {"guild_id": "999999999999999999", "type": 0},
            123456789012345678,
            "Welcome channel",
        )
    assert wrong_guild.value.status_code == 422
    with pytest.raises(HTTPException):
        _validate_community_text_channel(
            {"guild_id": "123456789012345678", "type": 2},
            123456789012345678,
            "Welcome channel",
        )


def test_community_greeting_templates_have_api_length_limits():
    with pytest.raises(ValidationError):
        CommunitySettingsPayload.model_validate({"welcome_message": "x" * 1501})
    with pytest.raises(ValidationError):
        CommunitySettingsPayload.model_validate({"boost_message": "x" * 1501})



def test_community_serializer_includes_guild_invite_attributions():
    from datetime import UTC, datetime
    from types import SimpleNamespace
    from calypsa.dashboard_extensions import _serialize_community

    attribution = SimpleNamespace(
        member_id=100,
        inviter_id=200,
        invite_code="InviteCode",
        source="invite",
        joined_at=datetime(2026, 12, 26, tzinfo=UTC),
        account_created_at=datetime(2024, 1, 1, tzinfo=UTC),
    )
    payload = _serialize_community(
        None, [], [], [], [], [], [], [attribution],
        [{"inviter_id": 200, "invite_count": 1}],
    )
    assert payload["invites"] == [{
        "member_id": "100",
        "inviter_id": "200",
        "invite_code": "InviteCode",
        "source": "invite",
        "joined_at": "2026-12-26T00:00:00+00:00",
        "account_created_at": "2024-01-01T00:00:00+00:00",
        "account_age_days_at_join": 1090,
        "new_account_at_join": False,
    }]
    assert payload["invite_leaderboard"] == [{"inviter_id": "200", "invite_count": 1}]
    assert payload["invites"][0]["account_age_days_at_join"] == 1090
    assert payload["invites"][0]["new_account_at_join"] is False



@pytest.mark.asyncio
async def test_dashboard_community_ticket_panel_inventory_is_guild_scoped_and_bounded(monkeypatch):
    from contextlib import asynccontextmanager
    from types import SimpleNamespace

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from calypsa.community import CommunityService
    from calypsa.community_workflows import CommunityWorkflowService
    from calypsa.dashboard_extensions import register_dashboard_extension_routes

    captured = {"statements": [], "permissions": None}

    class Rows:
        def all(self):
            return []

    class Session:
        async def get(self, _model, _key):
            return None

        async def scalars(self, statement):
            captured["statements"].append(statement)
            return Rows()

    class Database:
        @asynccontextmanager
        async def session(self):
            yield Session()

    async def leaderboard(self, _guild_id, limit=10):
        assert limit == 10
        return []

    monkeypatch.setattr(CommunityService, "top_invite_leaderboard", leaderboard)

    async def ticket_settings(self, guild_id):
        assert guild_id == 100
        return SimpleNamespace(
            category_id=123, staff_role_id=456, transcript_channel_id=789,
            updated_by=42, updated_at=None,
        )

    async def ticket_operations_summary(self, guild_id):
        assert guild_id == 100
        return {
            "open_tickets": 7, "closed_tickets": 12, "other_tickets": 1,
            "active_panels": 2, "inactive_panels": 3,
        }

    monkeypatch.setattr(CommunityWorkflowService, "ticket_settings", ticket_settings)
    monkeypatch.setattr(CommunityWorkflowService, "ticket_operations_summary", ticket_operations_summary)

    async def access(_request, guild_id, requested):
        assert guild_id == 100
        captured["permissions"] = requested
        return Database(), 42, {}, {"community.manage": True}

    app = FastAPI()
    register_dashboard_extension_routes(app, access)
    with TestClient(app) as client:
        response = client.get("/api/v1/guilds/100/community")

    assert response.status_code == 200
    assert captured["permissions"] == ("community.manage",)
    assert response.json()["ticket_panels"] == []
    assert response.json()["ticket_settings"] == {
        "category_id": "123", "staff_role_id": "456", "transcript_channel_id": "789",
        "updated_by": "42", "updated_at": None,
    }
    assert response.json()["ticket_summary"] == {
        "open_tickets": 7, "closed_tickets": 12, "other_tickets": 1,
        "active_panels": 2, "inactive_panels": 3,
    }
    assert "transcript" not in str(response.json()["ticket_summary"]).lower()
    panel_queries = [
        statement for statement in captured["statements"]
        if "community_ticket_panels" in str(statement)
    ]
    assert len(panel_queries) == 1
    sql = str(panel_queries[0])
    assert "community_ticket_panels.guild_id" in sql
    assert "ORDER BY community_ticket_panels.created_at DESC, community_ticket_panels.id DESC" in sql
    assert "LIMIT" in sql
    assert "transcript" not in sql.lower()


@pytest.mark.parametrize("permissions", [{"community.manage": False}, {}])
def test_dashboard_community_ticket_panel_inventory_requires_community_manage(permissions):
    from contextlib import asynccontextmanager

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from calypsa.dashboard_extensions import register_dashboard_extension_routes

    class Database:
        @asynccontextmanager
        async def session(self):
            raise AssertionError("unauthorized community access must not query the database")
            yield None

    async def access(_request, _guild_id, requested):
        assert requested == ("community.manage",)
        return Database(), 42, {}, permissions

    app = FastAPI()
    register_dashboard_extension_routes(app, access)
    with TestClient(app) as client:
        response = client.get("/api/v1/guilds/100/community")
    assert response.status_code == 403



def test_dashboard_ticket_panel_page_endpoint_returns_bounded_metadata(monkeypatch):
    from contextlib import asynccontextmanager
    from types import SimpleNamespace

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from calypsa.community_workflows import CommunityWorkflowService
    from calypsa.dashboard_extensions import register_dashboard_extension_routes

    captured = {}
    panel = SimpleNamespace(
        id=22, channel_id=123456789012345678, message_id=223456789012345678,
        created_by=323456789012345678, is_active=False,
        created_at=None,
    )

    async def page(self, guild_id, *, limit, page, status):
        captured.update(guild_id=guild_id, limit=limit, page=page, status=status)
        return [panel], True

    monkeypatch.setattr(CommunityWorkflowService, "list_ticket_panels_page", page)

    class Session:
        pass

    class Database:
        @asynccontextmanager
        async def session(self):
            yield Session()

    async def access(_request, guild_id, requested):
        assert guild_id == 100
        assert requested == ("community.manage",)
        return Database(), 42, {}, {"community.manage": True}

    app = FastAPI()
    register_dashboard_extension_routes(app, access)
    with TestClient(app) as client:
        response = client.get(
            "/api/v1/guilds/100/community/ticket-panels?limit=2&page=3&status=inactive",
        )

    assert response.status_code == 200
    assert captured == {"guild_id": 100, "limit": 2, "page": 3, "status": "inactive"}
    payload = response.json()
    assert payload["page"] == 3
    assert payload["limit"] == 2
    assert payload["status"] == "inactive"
    assert payload["has_more"] is True
    assert payload["items"] == [{
        "id": 22,
        "channel_id": "123456789012345678",
        "message_id": "223456789012345678",
        "created_by": "323456789012345678",
        "is_active": False,
        "created_at": None,
    }]
    assert set(payload["items"][0]) == {
        "id", "channel_id", "message_id", "created_by", "is_active", "created_at",
    }


def test_dashboard_ticket_panel_page_endpoint_returns_empty_page(monkeypatch):
    from contextlib import asynccontextmanager
    from calypsa.community_workflows import CommunityWorkflowService
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from calypsa.dashboard_extensions import register_dashboard_extension_routes

    async def empty_page(self, guild_id, *, limit, page, status):
        assert (guild_id, limit, page, status) == (100, 25, 1, "all")
        return [], False

    monkeypatch.setattr(CommunityWorkflowService, "list_ticket_panels_page", empty_page)

    class Database:
        @asynccontextmanager
        async def session(self):
            yield object()

    async def access(_request, guild_id, requested):
        assert guild_id == 100
        assert requested == ("community.manage",)
        return Database(), 42, {}, {"community.manage": True}

    app = FastAPI()
    register_dashboard_extension_routes(app, access)
    with TestClient(app) as client:
        response = client.get("/api/v1/guilds/100/community/ticket-panels")

    assert response.status_code == 200
    assert response.json() == {
        "items": [], "limit": 25, "page": 1, "status": "all", "has_more": False,
    }


@pytest.mark.parametrize(
    "query",
    ["limit=abc", "page=1.5", "limit=0", "limit=26", "page=0", "page=1001", "status=unknown"],
)
def test_dashboard_ticket_panel_page_endpoint_rejects_invalid_query(query):
    from contextlib import asynccontextmanager

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from calypsa.dashboard_extensions import register_dashboard_extension_routes

    class Database:
        @asynccontextmanager
        async def session(self):
            raise AssertionError("invalid pagination parameters must be rejected before DB access")
            yield None

    async def access(_request, _guild_id, _requested):
        return Database(), 42, {}, {"community.manage": True}

    app = FastAPI()
    register_dashboard_extension_routes(app, access)
    with TestClient(app) as client:
        response = client.get(f"/api/v1/guilds/100/community/ticket-panels?{query}")
    assert response.status_code == 422


def test_dashboard_ticket_panel_page_endpoint_requires_community_manage():
    from contextlib import asynccontextmanager

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from calypsa.dashboard_extensions import register_dashboard_extension_routes

    class Database:
        @asynccontextmanager
        async def session(self):
            raise AssertionError("unauthorized panel inventory must not query the database")
            yield None

    async def access(_request, _guild_id, requested):
        assert requested == ("community.manage",)
        return Database(), 42, {}, {}

    app = FastAPI()
    register_dashboard_extension_routes(app, access)
    with TestClient(app) as client:
        response = client.get("/api/v1/guilds/100/community/ticket-panels")
    assert response.status_code == 403



def test_dashboard_ticket_panel_deactivation_is_guild_scoped_audited_and_disables_button(monkeypatch):
    from contextlib import asynccontextmanager
    from types import SimpleNamespace

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from calypsa.community_workflows import CommunityWorkflowService
    from calypsa.dashboard_extensions import register_dashboard_extension_routes

    captured = {"deactivation": None, "discord": None, "audit": []}
    panel = SimpleNamespace(
        id=22, guild_id=100, channel_id=123456789012345678,
        message_id=223456789012345678, is_active=False,
    )

    async def deactivate(self, panel_id, guild_id):
        captured["deactivation"] = (panel_id, guild_id)
        return panel, True

    async def discord_request(method, path, *, payload=None, allow_not_found=False):
        captured["discord"] = (method, path, payload, allow_not_found)
        return None

    monkeypatch.setattr(CommunityWorkflowService, "deactivate_ticket_panel", deactivate)
    monkeypatch.setattr("calypsa.dashboard_extensions._discord_api_request", discord_request)

    class Session:
        def add(self, item):
            captured["audit"].append(item)

        async def commit(self):
            return None

    class Database:
        @asynccontextmanager
        async def session(self):
            yield Session()

    async def access(_request, guild_id, requested):
        assert guild_id == 100
        assert requested == ("community.manage",)
        return Database(), 42, {}, {"community.manage": True}

    app = FastAPI()
    register_dashboard_extension_routes(app, access)
    with TestClient(app) as client:
        response = client.delete("/api/v1/guilds/100/community/ticket-panels/22")

    assert response.status_code == 200
    assert response.json() == {
        "panel_id": 22, "is_active": False, "changed": True, "message_updated": True,
    }
    assert captured["deactivation"] == (22, 100)
    method, path, payload, allow_not_found = captured["discord"]
    assert method == "PATCH"
    assert path == "/channels/123456789012345678/messages/223456789012345678"
    assert allow_not_found is False
    button = payload["components"][0]["components"][0]
    assert button == {
        "type": 2, "style": 1, "label": "Open a ticket",
        "emoji": {"name": "🎫"}, "custom_id": "calypsa_ticket_open:22",
        "disabled": True,
    }
    assert len(captured["audit"]) == 1
    audit = captured["audit"][0]
    assert audit.guild_id == 100
    assert audit.event_type == "ticket_panel_deactivated"
    assert audit.actor_id == 42
    assert audit.channel_id == 123456789012345678
    assert audit.resource_type == "community_ticket_panel"
    assert audit.resource_id == 22
    assert audit.details == {"panel_id": 22, "message_updated": True}


@pytest.mark.parametrize("discord_status", [403, 404, 500, 502, 503, 504])
def test_dashboard_ticket_panel_deactivation_remains_safe_when_message_update_fails(monkeypatch, discord_status):
    from contextlib import asynccontextmanager
    from types import SimpleNamespace

    from fastapi import FastAPI, HTTPException
    from fastapi.testclient import TestClient

    from calypsa.community_workflows import CommunityWorkflowService
    from calypsa.dashboard_extensions import register_dashboard_extension_routes

    captured = {"audit": []}
    panel = SimpleNamespace(id=22, channel_id=123, message_id=456)

    async def deactivate(self, panel_id, guild_id):
        assert (panel_id, guild_id) == (22, 100)
        return panel, True

    async def discord_request(*_args, **_kwargs):
        raise HTTPException(status_code=discord_status, detail="Discord update failed")

    monkeypatch.setattr(CommunityWorkflowService, "deactivate_ticket_panel", deactivate)
    monkeypatch.setattr("calypsa.dashboard_extensions._discord_api_request", discord_request)

    class Session:
        def add(self, item):
            captured["audit"].append(item)

        async def commit(self):
            return None

    class Database:
        @asynccontextmanager
        async def session(self):
            yield Session()

    async def access(_request, guild_id, requested):
        return Database(), 42, {}, {"community.manage": True}

    app = FastAPI()
    register_dashboard_extension_routes(app, access)
    with TestClient(app) as client:
        response = client.delete("/api/v1/guilds/100/community/ticket-panels/22")

    assert response.status_code == 200
    assert response.json()["is_active"] is False
    assert response.json()["changed"] is True
    assert response.json()["message_updated"] is False
    assert len(captured["audit"]) == 1
    assert captured["audit"][0].details["message_updated"] is False


def test_dashboard_ticket_panel_deactivation_handles_unexpected_discord_client_errors(monkeypatch):
    from contextlib import asynccontextmanager
    from types import SimpleNamespace

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from calypsa.community_workflows import CommunityWorkflowService
    from calypsa.dashboard_extensions import register_dashboard_extension_routes

    captured = {"audit": []}
    panel = SimpleNamespace(id=22, channel_id=123, message_id=456)

    async def deactivate(self, panel_id, guild_id):
        return panel, True

    async def discord_request(*_args, **_kwargs):
        raise TimeoutError("simulated transport timeout")

    monkeypatch.setattr(CommunityWorkflowService, "deactivate_ticket_panel", deactivate)
    monkeypatch.setattr("calypsa.dashboard_extensions._discord_api_request", discord_request)

    class Session:
        def add(self, item):
            captured["audit"].append(item)

        async def commit(self):
            return None

    class Database:
        @asynccontextmanager
        async def session(self):
            yield Session()

    async def access(_request, guild_id, requested):
        return Database(), 42, {}, {"community.manage": True}

    app = FastAPI()
    register_dashboard_extension_routes(app, access)
    with TestClient(app) as client:
        response = client.delete("/api/v1/guilds/100/community/ticket-panels/22")

    assert response.status_code == 200
    assert response.json() == {
        "panel_id": 22, "is_active": False, "changed": True, "message_updated": False,
    }
    assert len(captured["audit"]) == 1
    assert captured["audit"][0].details == {"panel_id": 22, "message_updated": False}


def test_dashboard_ticket_panel_deactivation_is_idempotent_for_inactive_panels(monkeypatch):
    from contextlib import asynccontextmanager
    from types import SimpleNamespace

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from calypsa.community_workflows import CommunityWorkflowService
    from calypsa.dashboard_extensions import register_dashboard_extension_routes

    panel = SimpleNamespace(id=22, channel_id=123, message_id=456)

    async def deactivate(self, panel_id, guild_id):
        assert (panel_id, guild_id) == (22, 100)
        return panel, False

    async def discord_request(*_args, **_kwargs):
        raise AssertionError("already-inactive panels must not trigger Discord message edits")

    monkeypatch.setattr(CommunityWorkflowService, "deactivate_ticket_panel", deactivate)
    monkeypatch.setattr("calypsa.dashboard_extensions._discord_api_request", discord_request)

    class Database:
        @asynccontextmanager
        async def session(self):
            yield object()

    async def access(_request, guild_id, requested):
        return Database(), 42, {}, {"community.manage": True}

    app = FastAPI()
    register_dashboard_extension_routes(app, access)
    with TestClient(app) as client:
        response = client.delete("/api/v1/guilds/100/community/ticket-panels/22")

    assert response.status_code == 200
    assert response.json() == {
        "panel_id": 22, "is_active": False, "changed": False, "message_updated": None,
    }


def test_dashboard_ticket_panel_deactivation_requires_community_manage_before_database_access():
    from contextlib import asynccontextmanager

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from calypsa.dashboard_extensions import register_dashboard_extension_routes

    class Database:
        @asynccontextmanager
        async def session(self):
            raise AssertionError("unauthorized panel deactivation must not access the database")
            yield None

    async def access(_request, guild_id, requested):
        assert guild_id == 100
        assert requested == ("community.manage",)
        return Database(), 42, {}, {}

    app = FastAPI()
    register_dashboard_extension_routes(app, access)
    with TestClient(app) as client:
        response = client.delete("/api/v1/guilds/100/community/ticket-panels/22")
    assert response.status_code == 403



def test_community_serializer_includes_ticket_panel_metadata_without_ticket_content():
    from datetime import UTC, datetime
    from types import SimpleNamespace
    from calypsa.dashboard_extensions import _serialize_community

    panel = SimpleNamespace(
        id=12, channel_id=123456789012345678, message_id=223456789012345678,
        created_by=323456789012345678, is_active=True,
        created_at=datetime(2027, 1, 2, tzinfo=UTC),
    )
    payload = _serialize_community(None, [], [], [], [], [], [], [], ticket_panels=[panel])
    assert payload["ticket_panels"] == [{
        "id": 12,
        "channel_id": "123456789012345678",
        "message_id": "223456789012345678",
        "created_by": "323456789012345678",
        "is_active": True,
        "created_at": "2027-01-02T00:00:00+00:00",
    }]
    assert set(payload["ticket_panels"][0]) == {
        "id", "channel_id", "message_id", "created_by", "is_active", "created_at",
    }
    assert "transcript" not in str(payload["ticket_panels"]).lower()
    assert "content" not in payload["ticket_panels"][0]
    assert payload["ticket_settings"] == {
        "category_id": None, "staff_role_id": None, "transcript_channel_id": None,
        "updated_by": None, "updated_at": None,
    }



def test_invite_account_age_signal_uses_join_time_and_exact_seven_day_boundary():
    from datetime import UTC, datetime
    from types import SimpleNamespace
    from calypsa.dashboard_extensions import _serialize_community

    joined_at = datetime(2026, 12, 26, tzinfo=UTC)
    rows = [
        SimpleNamespace(member_id=101, inviter_id=None, invite_code=None, source="unknown",
                        joined_at=joined_at, account_created_at=datetime(2026, 12, 20, tzinfo=UTC)),
        SimpleNamespace(member_id=102, inviter_id=None, invite_code=None, source="unknown",
                        joined_at=joined_at, account_created_at=datetime(2026, 12, 19, tzinfo=UTC)),
        SimpleNamespace(member_id=103, inviter_id=None, invite_code=None, source="unknown",
                        joined_at=joined_at, account_created_at=datetime(2026, 12, 27, tzinfo=UTC)),
        SimpleNamespace(member_id=104, inviter_id=None, invite_code=None, source="unknown",
                        joined_at=joined_at, account_created_at=None),
    ]
    payload = _serialize_community(None, [], [], [], [], [], [], rows)
    invites = payload["invites"]
    assert invites[0]["account_age_days_at_join"] == 6
    assert invites[0]["new_account_at_join"] is True
    assert invites[1]["account_age_days_at_join"] == 7
    assert invites[1]["new_account_at_join"] is False
    assert invites[2]["account_age_days_at_join"] is None
    assert invites[2]["new_account_at_join"] is False
    assert invites[3]["account_age_days_at_join"] is None
    assert invites[3]["new_account_at_join"] is False

def test_audit_reliability_settings_payload_bounds_cooldown():
    enabled = AuditSettingsPayload.model_validate({
        "reliability_alerts_enabled": True,
        "reliability_cooldown_seconds": 60,
    })
    assert enabled.reliability_alerts_enabled is True
    assert enabled.reliability_cooldown_seconds == 60

    disabled = AuditSettingsPayload.model_validate({
        "reliability_alerts_enabled": False,
        "reliability_cooldown_seconds": 86400,
    })
    assert disabled.reliability_alerts_enabled is False
    assert disabled.reliability_cooldown_seconds == 86400

    for invalid in (0, 59, 86401, True, "900"):
        with pytest.raises(ValidationError):
            AuditSettingsPayload.model_validate({
                "reliability_alerts_enabled": True,
                "reliability_cooldown_seconds": invalid,
            })


def test_ticket_panel_publish_payload_requires_a_strict_snowflake():
    payload = TicketPanelPublishPayload.model_validate({"channel_id": "123456789012345678"})
    assert payload.channel_id == "123456789012345678"
    with pytest.raises(ValidationError):
        TicketPanelPublishPayload.model_validate({"channel_id": 123456789012345678})
    with pytest.raises(ValidationError):
        TicketPanelPublishPayload.model_validate({"channel_id": "123", "is_active": True})


def test_dashboard_ticket_panel_publish_is_guild_scoped_audited_and_activates_after_persistence(monkeypatch):
    from contextlib import asynccontextmanager
    from types import SimpleNamespace

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from calypsa.audit_logging import AuditLogService
    from calypsa.community_workflows import CommunityWorkflowService
    from calypsa.dashboard_extensions import register_dashboard_extension_routes

    captured = {"discord": [], "created": None, "activated": None, "audit": []}
    async def ticket_settings(self, guild_id):
        assert guild_id == 100
        return SimpleNamespace(category_id=777, staff_role_id=888)

    async def create_panel(self, guild_id, channel_id, message_id, actor_id):
        captured["created"] = (guild_id, channel_id, message_id, actor_id)
        return SimpleNamespace(id=22)

    async def activate_panel(self, panel_id, guild_id):
        captured["activated"] = (panel_id, guild_id)
        return True

    async def discord_request(method, path, *, payload=None, allow_not_found=False):
        captured["discord"].append((method, path, payload))
        if method == "GET":
            return [
                {"id": "123", "type": 0},
                {"id": "777", "type": 4},
            ]
        if method == "POST":
            return {"id": "456"}
        return None

    async def record(self, guild_id, event_type, **kwargs):
        captured["audit"].append((guild_id, event_type, kwargs))

    monkeypatch.setattr(CommunityWorkflowService, "ticket_settings", ticket_settings)
    monkeypatch.setattr(CommunityWorkflowService, "create_ticket_panel", create_panel)
    monkeypatch.setattr(CommunityWorkflowService, "activate_ticket_panel", activate_panel)
    monkeypatch.setattr(AuditLogService, "record", record)
    monkeypatch.setattr("calypsa.dashboard_extensions._discord_api_request", discord_request)

    class Database:
        @asynccontextmanager
        async def session(self):
            yield object()

    async def access(_request, guild_id, requested):
        assert guild_id == 100
        assert requested == ("community.manage",)
        return Database(), 42, {}, {"community.manage": True}

    app = FastAPI()
    register_dashboard_extension_routes(app, access)
    with TestClient(app) as client:
        response = client.post(
            "/api/v1/guilds/100/community/ticket-panels",
            json={"channel_id": "123"},
        )

    assert response.status_code == 201
    assert response.json() == {
        "panel_id": 22, "channel_id": "123", "message_id": "456", "is_active": True,
    }
    assert captured["created"] == (100, 123, 456, 42)
    assert captured["activated"] == (22, 100)
    assert [item[:2] for item in captured["discord"]] == [
        ("GET", "/guilds/100/channels"),
        ("POST", "/channels/123/messages"),
        ("PATCH", "/channels/123/messages/456"),
    ]
    assert captured["discord"][1][2]["embeds"][0]["title"] == "Need help? Open a support ticket"
    assert captured["discord"][1][2]["allowed_mentions"] == {"parse": []}
    assert captured["discord"][2][2]["components"][0]["components"][0]["custom_id"] == "calypsa_ticket_open:22"
    assert captured["audit"][0][0:2] == (100, "ticket_panel_published")
    assert captured["audit"][0][2]["details"] == {"panel_id": 22, "message_id": 456}


def test_dashboard_ticket_panel_publish_rejects_foreign_or_non_text_channels_before_posting(monkeypatch):
    from contextlib import asynccontextmanager
    from types import SimpleNamespace

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from calypsa.community_workflows import CommunityWorkflowService
    from calypsa.dashboard_extensions import register_dashboard_extension_routes

    calls = []
    async def ticket_settings(self, guild_id):
        return SimpleNamespace(category_id=777, staff_role_id=888)

    async def discord_request(method, path, *, payload=None, allow_not_found=False):
        calls.append((method, path))
        if method == "GET":
            return [{"id": "777", "type": 4}, {"id": "123", "type": 2}]
        raise AssertionError("invalid channel must never create a Discord message")

    monkeypatch.setattr(CommunityWorkflowService, "ticket_settings", ticket_settings)
    monkeypatch.setattr("calypsa.dashboard_extensions._discord_api_request", discord_request)

    class Database:
        @asynccontextmanager
        async def session(self):
            yield object()

    async def access(_request, guild_id, requested):
        return Database(), 42, {}, {"community.manage": True}

    app = FastAPI()
    register_dashboard_extension_routes(app, access)
    with TestClient(app) as client:
        response = client.post("/api/v1/guilds/100/community/ticket-panels", json={"channel_id": "123"})
    assert response.status_code == 422
    assert calls == [("GET", "/guilds/100/channels")]


def test_dashboard_ticket_panel_publish_never_retries_an_uncertain_discord_post(monkeypatch):
    from contextlib import asynccontextmanager
    from fastapi import FastAPI, HTTPException
    from fastapi.testclient import TestClient

    from calypsa.community_workflows import CommunityWorkflowService
    from calypsa.dashboard_extensions import register_dashboard_extension_routes

    calls = []
    async def ticket_settings(self, guild_id):
        return type("Settings", (), {"category_id": 777, "staff_role_id": 888})()

    async def discord_request(method, path, *, payload=None, allow_not_found=False):
        calls.append((method, path))
        if method == "GET":
            return [{"id": "123", "type": 0}, {"id": "777", "type": 4}]
        raise HTTPException(status_code=503, detail="uncertain transport")

    monkeypatch.setattr(CommunityWorkflowService, "ticket_settings", ticket_settings)
    monkeypatch.setattr("calypsa.dashboard_extensions._discord_api_request", discord_request)

    class Database:
        @asynccontextmanager
        async def session(self):
            yield object()

    async def access(_request, guild_id, requested):
        return Database(), 42, {}, {"community.manage": True}

    app = FastAPI()
    register_dashboard_extension_routes(app, access)
    with TestClient(app) as client:
        response = client.post("/api/v1/guilds/100/community/ticket-panels", json={"channel_id": "123"})
    assert response.status_code == 503
    assert "Check the selected channel before trying again" in response.json()["detail"]
    assert calls == [
        ("GET", "/guilds/100/channels"),
        ("POST", "/channels/123/messages"),
    ]


def test_dashboard_ticket_panel_publish_requires_community_manage_before_database_or_discord(monkeypatch):
    from contextlib import asynccontextmanager
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from calypsa.dashboard_extensions import register_dashboard_extension_routes

    class Database:
        @asynccontextmanager
        async def session(self):
            raise AssertionError("unauthorized publish must not access the database")
            yield None

    async def access(_request, guild_id, requested):
        assert requested == ("community.manage",)
        return Database(), 42, {}, {}

    async def discord_request(*_args, **_kwargs):
        raise AssertionError("unauthorized publish must not call Discord")

    monkeypatch.setattr("calypsa.dashboard_extensions._discord_api_request", discord_request)
    app = FastAPI()
    register_dashboard_extension_routes(app, access)
    with TestClient(app) as client:
        response = client.post("/api/v1/guilds/100/community/ticket-panels", json={"channel_id": "123"})
    assert response.status_code == 403


def test_dashboard_ticket_inventory_is_guild_scoped_paginated_and_metadata_only(monkeypatch):
    from contextlib import asynccontextmanager
    from datetime import UTC, datetime
    from types import SimpleNamespace

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from calypsa.community_workflows import CommunityWorkflowService
    from calypsa.dashboard_extensions import register_dashboard_extension_routes

    captured = {}
    async def list_tickets_page(self, guild_id, *, limit, page, status, opener_id):
        captured.update({
            "guild_id": guild_id, "limit": limit, "page": page,
            "status": status, "opener_id": opener_id,
        })
        return [SimpleNamespace(
            id=12, channel_id=123, opener_id=456, status="closed",
            closed_by=789, created_at=datetime(2027, 1, 1, tzinfo=UTC),
            closed_at=datetime(2027, 1, 2, tzinfo=UTC), has_transcript=True,
        )], True

    monkeypatch.setattr(CommunityWorkflowService, "list_tickets_page", list_tickets_page)

    class Database:
        @asynccontextmanager
        async def session(self):
            yield object()

    async def access(_request, guild_id, requested):
        assert guild_id == 100
        assert requested == ("community.manage",)
        return Database(), 42, {}, {"community.manage": True}

    app = FastAPI()
    register_dashboard_extension_routes(app, access)
    with TestClient(app) as client:
        response = client.get(
            "/api/v1/guilds/100/community/tickets?limit=10&page=2&status=closed&member_id=123456789012345678"
        )

    assert response.status_code == 200
    assert captured == {
        "guild_id": 100, "limit": 10, "page": 2, "status": "closed",
        "opener_id": 123456789012345678,
    }
    payload = response.json()
    assert payload == {
        "items": [{
            "id": 12, "channel_id": "123", "opener_id": "456", "status": "closed",
            "closed_by": "789", "created_at": "2027-01-01T00:00:00+00:00",
            "closed_at": "2027-01-02T00:00:00+00:00", "has_transcript": True,
        }],
        "limit": 10, "page": 2, "status": "closed",
        "member_id": "123456789012345678", "has_more": True,
    }
    assert "transcript" not in payload["items"][0]
    assert "PRIVATE" not in str(payload)


def test_dashboard_ticket_inventory_requires_community_manage_before_database_access():
    from contextlib import asynccontextmanager

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from calypsa.dashboard_extensions import register_dashboard_extension_routes

    class Database:
        @asynccontextmanager
        async def session(self):
            raise AssertionError("unauthorized ticket inventory must not access the database")
            yield None

    async def access(_request, guild_id, requested):
        assert requested == ("community.manage",)
        return Database(), 42, {}, {}

    app = FastAPI()
    register_dashboard_extension_routes(app, access)
    with TestClient(app) as client:
        response = client.get("/api/v1/guilds/100/community/tickets")
    assert response.status_code == 403


def test_dashboard_ticket_inventory_rejects_invalid_query_values_before_database_access():
    from contextlib import asynccontextmanager

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from calypsa.dashboard_extensions import register_dashboard_extension_routes

    class Database:
        @asynccontextmanager
        async def session(self):
            raise AssertionError("invalid ticket inventory query must not access the database")
            yield None

    async def access(_request, guild_id, requested):
        return Database(), 42, {}, {"community.manage": True}

    app = FastAPI()
    register_dashboard_extension_routes(app, access)
    with TestClient(app) as client:
        invalid = [
            "?limit=0", "?limit=26", "?page=0", "?page=1001",
            "?status=unknown", "?member_id=not-a-snowflake",
        ]
        for query in invalid:
            response = client.get("/api/v1/guilds/100/community/tickets" + query)
            assert response.status_code == 422
