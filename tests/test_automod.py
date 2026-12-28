import pytest

from calypsa.automod import (
    MessageRateTracker,
    count_emoji,
    domain_matches,
    extract_hosts,
    normalize_rule_value,
)


def test_extract_hosts_normalizes_urls_and_subdomains() -> None:
    assert extract_hosts("Visit https://Sub.Example.com/path and www.test.example") == {
        "sub.example.com", "www.test.example"
    }


def test_domain_matches_exact_and_subdomain_only() -> None:
    assert domain_matches("sub.example.com", "example.com")
    assert domain_matches("example.com", "example.com")
    assert not domain_matches("notexample.com", "example.com")


def test_rule_values_are_normalized_and_validated() -> None:
    assert normalize_rule_value("keyword", "  BAD Word ") == "bad word"
    assert normalize_rule_value("domain", "Exämple.com") == "xn--exmple-cua.com"
    try:
        normalize_rule_value("domain", "https://example.com/path")
    except ValueError:
        pass
    else:
        raise AssertionError("URLs must not be accepted as domain-only rules")


def test_emoji_count_includes_custom_and_unicode_emoji() -> None:
    assert count_emoji("hello 😀 <:wave:123456>") == 2


def test_message_rate_tracker_uses_a_sliding_window() -> None:
    tracker = MessageRateTracker()
    assert not tracker.hit(1, 2, threshold=3, window=5, now=0)
    assert not tracker.hit(1, 2, threshold=3, window=5, now=1)
    assert tracker.hit(1, 2, threshold=3, window=5, now=2)
    assert not tracker.hit(1, 2, threshold=3, window=5, now=10)


def test_extract_hosts_skips_malformed_urls_without_skipping_later_valid_urls() -> None:
    assert extract_hosts(
        "broken https://[::1 and valid https://sub.example.com/path"
    ) == {"sub.example.com"}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("setting", "value"),
    [
        ("spam_threshold", 1), ("spam_threshold", 16),
        ("spam_window_seconds", 2), ("spam_window_seconds", 61),
        ("mention_limit", 0), ("mention_limit", 21),
        ("emoji_limit", -1), ("emoji_limit", 51),
        ("max_attachments", -1), ("max_attachments", 11),
        ("spam_threshold", True), ("emoji_limit", 1.5),
        ("block_links", 1), ("block_invites", "false"),
    ],
)
async def test_automod_configure_rejects_invalid_values_before_database_access(
    setting: str, value: object,
) -> None:
    from unittest.mock import AsyncMock, Mock

    from calypsa.automod import AutoModService

    session = Mock()
    session.get = AsyncMock()
    session.add = Mock()
    session.commit = AsyncMock()

    with pytest.raises(ValueError):
        await AutoModService(session).configure(1, 2, **{setting: value})

    session.get.assert_not_awaited()
    session.add.assert_not_called()
    session.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_automod_configure_accepts_boundary_values_and_boolean_switches() -> None:
    from unittest.mock import AsyncMock, Mock

    from calypsa.automod import AutoModService

    session = Mock()
    session.get = AsyncMock(return_value=None)
    session.add = Mock()
    session.commit = AsyncMock()

    settings = await AutoModService(session).configure(
        1, 2, spam_threshold=15, spam_window_seconds=3,
        mention_limit=20, emoji_limit=0, max_attachments=10,
        block_links=True, block_invites=False,
    )

    assert settings.spam_threshold == 15
    assert settings.spam_window_seconds == 3
    assert settings.mention_limit == 20
    assert settings.emoji_limit == 0
    assert settings.max_attachments == 10
    assert settings.block_links is True
    assert settings.block_invites is False
    session.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_automod_enable_records_actor_audit_event() -> None:
    from unittest.mock import AsyncMock, Mock

    from calypsa.automod import AutoModService
    from calypsa.models import AuditLogEntry, GuildAutoModSettings

    session = Mock()
    session.get = AsyncMock(return_value=None)
    session.add = Mock()
    session.commit = AsyncMock()

    await AutoModService(session).set_enabled(10, 20, True)

    entries = [call.args[0] for call in session.add.call_args_list]
    event = next(item for item in entries if isinstance(item, AuditLogEntry))
    settings = next(item for item in entries if isinstance(item, GuildAutoModSettings))
    assert event.guild_id == 10
    assert event.actor_id == 20
    assert event.event_type == "automod_enabled"
    assert event.details == {"enabled": True}
    assert settings.enabled is True
    session.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_automod_rule_removal_audit_uses_authenticated_actor() -> None:
    from unittest.mock import AsyncMock, Mock
    from types import SimpleNamespace

    from calypsa.automod import AutoModService
    from calypsa.models import AuditLogEntry

    rule = SimpleNamespace(id=7, rule_type="domain", value="example.com")
    session = Mock()
    session.scalar = AsyncMock(return_value=rule)
    session.delete = AsyncMock()
    session.add = Mock()
    session.commit = AsyncMock()

    assert await AutoModService(session).remove_rule(10, 7, 20) is True

    event = next(
        item for item in (entry.args[0] for entry in session.add.call_args_list)
        if isinstance(item, AuditLogEntry)
    )
    assert event.guild_id == 10
    assert event.actor_id == 20
    assert event.event_type == "automod_rule_removed"
    assert event.details == {
        "rule_id": 7, "rule_type": "domain", "value": "example.com",
    }
    session.delete.assert_awaited_once_with(rule)
    session.commit.assert_awaited_once()

@pytest.mark.asyncio
async def test_automod_settings_update_audit_contains_only_changed_values() -> None:
    from unittest.mock import AsyncMock, Mock

    from calypsa.automod import AutoModService
    from calypsa.models import AuditLogEntry

    session = Mock()
    session.get = AsyncMock(return_value=None)
    session.add = Mock()
    session.commit = AsyncMock()

    await AutoModService(session).configure(
        10, 20, spam_threshold=7, block_links=True, emoji_limit=None,
    )

    event = next(
        item for item in (entry.args[0] for entry in session.add.call_args_list)
        if isinstance(item, AuditLogEntry)
    )
    assert event.actor_id == 20
    assert event.event_type == "automod_settings_updated"
    assert event.details == {"spam_threshold": 7, "block_links": True}
    session.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_automod_action_policy_update_is_audited_atomically() -> None:
    from unittest.mock import AsyncMock, Mock

    from calypsa.automod import AutoModService
    from calypsa.models import AuditLogEntry, AutoModActionPolicy

    session = Mock()
    session.scalar = AsyncMock(return_value=None)
    session.add = Mock()
    session.commit = AsyncMock()

    policy = await AutoModService(session).configure_action_policy(
        10, 20, "anti_spam", "timeout", 15,
    )

    entries = [entry.args[0] for entry in session.add.call_args_list]
    event = next(item for item in entries if isinstance(item, AuditLogEntry))
    stored_policy = next(item for item in entries if isinstance(item, AutoModActionPolicy))
    assert policy is stored_policy
    assert event.actor_id == 20
    assert event.event_type == "automod_action_policy_updated"
    assert event.details == {
        "rule_type": "anti_spam", "action": "timeout", "timeout_seconds": 900,
    }
    session.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_automod_set_enabled_rejects_non_boolean_before_database_access() -> None:
    from unittest.mock import AsyncMock, Mock

    from calypsa.automod import AutoModService

    session = Mock()
    session.get = AsyncMock()
    session.add = Mock()
    session.commit = AsyncMock()

    with pytest.raises(ValueError, match="enabled state must be a boolean"):
        await AutoModService(session).set_enabled(1, 2, 1)  # type: ignore[arg-type]

    session.get.assert_not_awaited()
    session.add.assert_not_called()
    session.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_automod_configure_rejects_empty_update_before_database_access() -> None:
    from unittest.mock import AsyncMock, Mock

    from calypsa.automod import AutoModService

    session = Mock()
    session.get = AsyncMock()
    session.add = Mock()
    session.commit = AsyncMock()

    with pytest.raises(ValueError, match="at least one AutoMod setting"):
        await AutoModService(session).configure(1, 2, spam_threshold=None)

    session.get.assert_not_awaited()
    session.add.assert_not_called()
    session.commit.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("timeout_minutes", [True, False, 1.5, 0, 40321])
async def test_automod_timeout_policy_rejects_invalid_duration_types_and_ranges(
    timeout_minutes: object,
) -> None:
    from unittest.mock import AsyncMock, Mock

    from calypsa.automod import AutoModService

    session = Mock()
    session.scalar = AsyncMock()
    session.add = Mock()
    session.commit = AsyncMock()

    with pytest.raises(ValueError, match="integer between 1 and 40,320"):
        await AutoModService(session).configure_action_policy(
            1, 2, "anti_spam", "timeout", timeout_minutes,  # type: ignore[arg-type]
        )

    session.scalar.assert_not_awaited()
    session.add.assert_not_called()
    session.commit.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "error",
    [
        __import__("discord").HTTPException(
            __import__("types").SimpleNamespace(status=503, reason="Service Unavailable", headers={}),
            {"message": "Discord server error"},
        ),
        __import__("discord").HTTPException(
            __import__("types").SimpleNamespace(status=408, reason="Request Timeout", headers={}),
            {"message": "Discord request timeout"},
        ),
        __import__("asyncio").TimeoutError(),
        __import__("aiohttp").ClientError("connection reset"),
        RuntimeError("unclassified response failure"),
    ],
    ids=["http-503", "http-408", "async-timeout", "transport-error", "unexpected-error"],
)
async def test_automod_timeout_ambiguous_outcomes_are_persisted_as_unknown(error, monkeypatch):
    import discord
    from types import SimpleNamespace

    monkeypatch.setattr(discord, "Member", SimpleNamespace)
    from unittest.mock import AsyncMock, Mock

    from calypsa.automod import AutoModService, AutoModViolation
    from calypsa.models import ModerationCase

    bot = SimpleNamespace(
        id=1003,
        top_role=SimpleNamespace(position=100),
        guild_permissions=SimpleNamespace(moderate_members=True),
    )
    target = SimpleNamespace(
        id=1002,
        top_role=SimpleNamespace(position=10),
    )

    async def timeout(duration, *, reason):
        raise error

    target.timeout = timeout

    class Role:
        def __init__(self, position):
            self.position = position

        def __le__(self, other):
            return self.position <= other.position

    bot.top_role = Role(100)
    target.top_role = Role(10)
    guild = SimpleNamespace(id=1000, me=bot)
    target.guild = guild
    message = SimpleNamespace(guild=guild, author=target)
    counter = SimpleNamespace(last_case_number=0)
    session = Mock()
    session.execute = AsyncMock()
    session.scalar = AsyncMock(return_value=counter)
    session.add = Mock()
    session.commit = AsyncMock()

    result, case_number = await AutoModService(session)._apply_automod_timeout(
        message,
        AutoModViolation("anti_spam", "Message rate exceeded."),
        600,
    )
    case = next(item for item in (call.args[0] for call in session.add.call_args_list)
                 if isinstance(item, ModerationCase))
    assert result == "timeout_unknown"
    assert case_number == 1
    assert case.status == "unknown"
    assert session.commit.await_count == 2


@pytest.mark.asyncio
async def test_automod_timeout_definitive_forbidden_is_failed(monkeypatch):
    import discord
    from types import SimpleNamespace

    monkeypatch.setattr(discord, "Member", SimpleNamespace)
    from unittest.mock import AsyncMock, Mock

    from calypsa.automod import AutoModService, AutoModViolation
    from calypsa.models import ModerationCase

    bot = SimpleNamespace(
        id=1013,
        top_role=SimpleNamespace(position=100),
        guild_permissions=SimpleNamespace(moderate_members=True),
    )
    target = SimpleNamespace(
        id=1012,
        top_role=SimpleNamespace(position=10),
    )

    async def timeout(duration, *, reason):
        raise discord.Forbidden(
            SimpleNamespace(status=403, reason="Forbidden", headers={}),
            {"message": "Missing permission"},
        )

    target.timeout = timeout
    class Role:
        def __init__(self, position):
            self.position = position
        def __le__(self, other):
            return self.position <= other.position
    bot.top_role = Role(100)
    target.top_role = Role(10)
    guild = SimpleNamespace(id=1010, me=bot)
    target.guild = guild
    message = SimpleNamespace(guild=guild, author=target)
    counter = SimpleNamespace(last_case_number=0)
    session = Mock()
    session.execute = AsyncMock()
    session.scalar = AsyncMock(return_value=counter)
    session.add = Mock()
    session.commit = AsyncMock()

    result, case_number = await AutoModService(session)._apply_automod_timeout(
        message, AutoModViolation("anti_spam", "Spam."), 600,
    )
    case = next(item for item in (call.args[0] for call in session.add.call_args_list)
                 if isinstance(item, ModerationCase))
    assert result == "timeout_failed"
    assert case_number == 1
    assert case.status == "failed"
    assert session.commit.await_count == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("timeout_seconds", [True, False, 0, 59, 2_419_201, 1.5, "600"])
async def test_automod_timeout_revalidates_persisted_duration_before_database_access(timeout_seconds):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, Mock

    from calypsa.automod import AutoModService, AutoModViolation

    session = Mock()
    session.execute = AsyncMock()
    session.scalar = AsyncMock()
    session.add = Mock()
    session.commit = AsyncMock()
    message = SimpleNamespace(guild=None, author=SimpleNamespace())

    result, case_number = await AutoModService(session)._apply_automod_timeout(
        message, AutoModViolation("anti_spam", "Spam."), timeout_seconds,
    )
    assert (result, case_number) == ("timeout_skipped", None)
    session.execute.assert_not_awaited()
    session.scalar.assert_not_awaited()
    session.add.assert_not_called()
    session.commit.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("timeout_seconds", [60, 2_419_200])
async def test_automod_timeout_accepts_configured_duration_boundaries(timeout_seconds, monkeypatch):
    import discord
    from types import SimpleNamespace

    monkeypatch.setattr(discord, "Member", SimpleNamespace)
    from unittest.mock import AsyncMock, Mock

    from calypsa.automod import AutoModService, AutoModViolation
    from calypsa.models import ModerationCase

    class Role:
        def __init__(self, position):
            self.position = position
        def __le__(self, other):
            return self.position <= other.position

    bot = SimpleNamespace(
        id=2003,
        top_role=Role(100),
        guild_permissions=SimpleNamespace(moderate_members=True),
    )
    target = SimpleNamespace(id=2002, top_role=Role(10))
    async def timeout(duration, *, reason):
        return None
    target.timeout = timeout
    guild = SimpleNamespace(id=2000, me=bot)
    target.guild = guild
    message = SimpleNamespace(guild=guild, author=target)
    counter = SimpleNamespace(last_case_number=0)
    session = Mock()
    session.execute = AsyncMock()
    session.scalar = AsyncMock(return_value=counter)
    session.add = Mock()
    session.commit = AsyncMock()

    result, case_number = await AutoModService(session)._apply_automod_timeout(
        message, AutoModViolation("anti_spam", "Spam."), timeout_seconds,
    )
    case = next(item for item in (call.args[0] for call in session.add.call_args_list)
                 if isinstance(item, ModerationCase))
    assert result == "timeout_applied"
    assert case_number == 1
    assert case.duration_seconds == timeout_seconds
    assert case.status == "completed"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "error",
    [
        __import__("discord").HTTPException(
            __import__("types").SimpleNamespace(status=503, reason="Service Unavailable", headers={}),
            {"message": "Discord server error"},
        ),
        __import__("discord").HTTPException(
            __import__("types").SimpleNamespace(status=408, reason="Request Timeout", headers={}),
            {"message": "Discord request timeout"},
        ),
        __import__("asyncio").TimeoutError(),
        __import__("aiohttp").ClientError("connection reset"),
        RuntimeError("unexpected transport wrapper failure"),
    ],
    ids=["http-503", "http-408", "async-timeout", "transport-error", "unexpected-error"],
)
async def test_automod_message_delete_ambiguous_outcome_is_recorded_without_false_failure(error):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, Mock

    from calypsa.automod import AutoModService, AutoModViolation
    from calypsa.models import AuditLogEntry, AutoModIncident

    message = SimpleNamespace(
        id=7001,
        guild=SimpleNamespace(id=7002),
        author=SimpleNamespace(id=7003),
        channel=SimpleNamespace(id=7004),
        attachments=[],
    )
    async def delete_message_contract(*, delay=None):
        return None

    message.delete = AsyncMock(spec=delete_message_contract, side_effect=error)
    session = Mock()
    session.add = Mock()
    session.commit = AsyncMock()
    service = AutoModService(session)
    service.inspect_message = AsyncMock(
        return_value=AutoModViolation("anti_link", "External links are blocked."),
    )
    service.get_action_policy = AsyncMock(return_value=None)

    await service.enforce_message(message)
    message.delete.assert_awaited_once_with()

    records = [call.args[0] for call in session.add.call_args_list]
    incident = next(item for item in records if isinstance(item, AutoModIncident))
    audit = next(item for item in records if isinstance(item, AuditLogEntry))
    assert incident.action == "delete_outcome_unknown"
    assert incident.details["message_delete_action"] == "delete_outcome_unknown"
    assert incident.details["message_delete_error"] is not None
    assert audit.details["action"] == "delete_outcome_unknown"
    assert audit.details["message_delete_error"] == incident.details["message_delete_error"]
    session.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_automod_message_delete_definitive_permission_rejection_stays_failed():
    import discord
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, Mock

    from calypsa.automod import AutoModService, AutoModViolation
    from calypsa.models import AutoModIncident

    message = SimpleNamespace(
        id=7101,
        guild=SimpleNamespace(id=7102),
        author=SimpleNamespace(id=7103),
        channel=SimpleNamespace(id=7104),
        attachments=[],
    )
    async def delete_message_contract(*, delay=None):
        return None

    message.delete = AsyncMock(spec=delete_message_contract, side_effect=discord.Forbidden(
        SimpleNamespace(status=403, reason="Forbidden", headers={}),
        {"message": "Missing permission"},
    ))
    session = Mock()
    session.add = Mock()
    session.commit = AsyncMock()
    service = AutoModService(session)
    service.inspect_message = AsyncMock(
        return_value=AutoModViolation("anti_link", "External links are blocked."),
    )
    service.get_action_policy = AsyncMock(return_value=None)

    await service.enforce_message(message)
    message.delete.assert_awaited_once_with()

    incident = next(
        call.args[0] for call in session.add.call_args_list
        if isinstance(call.args[0], AutoModIncident)
    )
    assert incident.action == "delete_failed_missing_permission"
    assert incident.details["message_delete_action"] == "delete_failed_missing_permission"
    assert incident.details["message_delete_error"] is None
