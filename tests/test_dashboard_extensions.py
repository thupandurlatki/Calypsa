from pydantic import ValidationError

from calypsa.dashboard_extensions import (
    AuditRetryPayload,
    CommunitySettingsPayload,
    TicketClosePayload,
    ModStatsQueryPayload,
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


def test_temporary_role_payload_requires_bounded_integer():
    payload = TemporaryRolePayload.model_validate({
        "user_id": "123", "role_id": "456", "duration_seconds": 3600,
    })
    assert payload.duration_seconds == 3600
    with __import__("pytest").raises(ValidationError):
        TemporaryRolePayload.model_validate({
            "user_id": "123", "role_id": "456", "duration_seconds": True,
        })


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
