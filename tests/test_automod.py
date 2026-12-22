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
