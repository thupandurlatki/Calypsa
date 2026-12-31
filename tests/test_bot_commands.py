import asyncio
import inspect

import pytest
from discord import app_commands

import calypsa.bot as bot_module

from calypsa.command_parity import security_group

from calypsa.bot import (
    ban_command,
    audit_group,
    automod_group,
    lock_command,
    lockdown_command,
    purge_command,
    slowmode_command,
    unlock_command,
    case_command,
    kick_command,
    massban_command,
    massban_cancel_command,
    massban_requests_command,
    massban_inspect_command,
    massban_review_command,
    modstats_command,
    status_command,
    voice_test_command,
    _automod_require_manage,
    MassbanConfirmView,
    mute_command,
    panic_command,
    ping,
    role_group,
    softban_command,
    timeout_command,
    warn_command,
)


def test_expected_application_commands_are_defined() -> None:
    commands = {
        command.name
        for command in (
            ping,
            warn_command,
            timeout_command,
            mute_command,
            kick_command,
            ban_command,
            softban_command,
            massban_command,
            massban_cancel_command,
            massban_requests_command,
            massban_inspect_command,
            massban_review_command,
            case_command,
            modstats_command,
        )
    }
    assert commands == {
        "ping",
        "warn",
        "timeout",
        "mute",
        "kick",
        "ban",
        "softban",
        "massban",
        "massban-cancel",
        "massban-requests",
        "massban-inspect",
        "massban-review",
        "case",
        "modstats",
    }



def test_role_management_subcommands_are_registered() -> None:
    assert {
        command.name for command in role_group.commands
    } == {"list", "create", "delete", "assign", "revoke", "permission"}



def test_channel_management_commands_are_defined() -> None:
    assert {
        command.name for command in (
            purge_command, lock_command, unlock_command, slowmode_command, lockdown_command, panic_command
        )
    } == {"purge", "lock", "unlock", "slowmode", "lockdown", "panic"}


def test_audit_commands_are_registered() -> None:
    assert {command.name for command in audit_group.commands} == {
        "status", "channel", "disable", "recent", "case", "resource", "export", "retention", "failed", "retry", "inspect", "stats", "alerts"
    }



def test_automod_commands_are_registered() -> None:
    assert {command.name for command in automod_group.commands} == {
        "status", "enable", "disable", "configure", "keyword-add",
        "keyword-remove", "domain-add", "domain-remove", "rules", "incidents",
        "action-set", "actions",
    }


@pytest.mark.asyncio
async def test_audit_reliability_alert_worker_survives_reservation_finalize_failure(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from calypsa.audit_logging import AuditLogService
    from calypsa.bot import CalypsaBot

    claim = {"channel_id": 44, "alerts": ["terminal_failures"],
             "stats": {"failure_rate_percent": 12.5},
             "claimed_at": __import__("datetime").datetime.now(__import__("datetime").timezone.utc)}
    finish_calls = []

    async def fake_claim(self, guild_id):
        return claim

    async def fake_finish(self, guild_id, *, delivered, expected_claimed_at):
        finish_calls.append((guild_id, delivered, expected_claimed_at))
        raise RuntimeError("temporary database failure")

    monkeypatch.setattr(AuditLogService, "claim_reliability_alert", fake_claim)
    monkeypatch.setattr(AuditLogService, "finish_reliability_alert", fake_finish)

    class Session:
        async def __aenter__(self): return self
        async def __aexit__(self, *args): return False

    class Database:
        def session(self): return Session()

    channel = SimpleNamespace(send=AsyncMock())
    guild = SimpleNamespace(id=123, get_channel=lambda channel_id: channel)
    fake_bot = SimpleNamespace(database=Database(), fetch_channel=AsyncMock())

    await CalypsaBot._process_audit_reliability_alert_guild(fake_bot, guild)

    channel.send.assert_awaited_once()
    assert len(finish_calls) == 1
    assert finish_calls[0][0:2] == (123, True)

@pytest.mark.asyncio
async def test_audit_reliability_alert_loop_continues_after_guild_failure(monkeypatch):
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from calypsa.bot import CalypsaBot

    guilds = [SimpleNamespace(id=101), SimpleNamespace(id=202)]
    processed = []

    async def process_guild(guild):
        processed.append(guild.id)
        if guild.id == 101:
            raise RuntimeError("temporary guild-specific failure")

    async def stop_after_first_cycle(_seconds):
        raise asyncio.CancelledError

    fake_bot = SimpleNamespace(
        wait_until_ready=AsyncMock(),
        is_closed=lambda: False,
        database=object(),
        guilds=guilds,
        _process_audit_reliability_alert_guild=process_guild,
    )
    monkeypatch.setattr("calypsa.bot.asyncio.sleep", stop_after_first_cycle)

    with pytest.raises(asyncio.CancelledError):
        await CalypsaBot._audit_reliability_alert_loop(fake_bot)

    assert processed == [101, 202]
    fake_bot.wait_until_ready.assert_awaited_once()


def test_security_recovery_slash_subcommands_are_registered() -> None:
    recovery = next(command for command in security_group.commands if command.name == "recovery")
    assert {command.name for command in recovery.commands} == {"list", "preview", "request", "confirm", "resolve"}


@pytest.mark.asyncio
async def test_temporary_role_expiry_fetches_members_missing_from_cache():
    from calypsa.bot import _fetch_temporary_role_member

    expected = object()

    class Guild:
        def __init__(self):
            self.fetch_calls = []

        def get_member(self, user_id):
            return None

        async def fetch_member(self, user_id):
            self.fetch_calls.append(user_id)
            return expected

    guild = Guild()
    assert await _fetch_temporary_role_member(guild, 12345) is expected
    assert guild.fetch_calls == [12345]


@pytest.mark.asyncio
async def test_temporary_role_expiry_skips_fetch_for_cached_members():
    from calypsa.bot import _fetch_temporary_role_member

    expected = object()

    class Guild:
        def get_member(self, user_id):
            return expected

        async def fetch_member(self, user_id):
            raise AssertionError("cached member should not trigger an API request")

    assert await _fetch_temporary_role_member(Guild(), 12346) is expected


@pytest.mark.asyncio
async def test_temporary_role_expiry_worker_continues_after_record_specific_failure(monkeypatch):
    import asyncio
    from datetime import UTC, datetime
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from calypsa.bot import CalypsaBot

    expiry = datetime.now(UTC)
    records = [
        SimpleNamespace(id=1, guild_id=101, user_id=201, role_id=301, expires_at=expiry),
        SimpleNamespace(id=2, guild_id=102, user_id=202, role_id=302, expires_at=expiry),
    ]
    page_calls = []

    class Lifecycle:
        def __init__(self, session):
            pass

        async def due_temporary_roles(self, *, after=None, limit=100):
            page_calls.append(after)
            return records if after is None else []

    class Session:
        async def __aenter__(self): return self
        async def __aexit__(self, *args): return False

    class Database:
        def session(self): return Session()

    guild_lookups = []

    def get_guild(guild_id):
        guild_lookups.append(guild_id)
        if guild_id == 101:
            raise RuntimeError("stale guild cache entry")
        return None

    async def stop_after_cycle(_seconds):
        raise asyncio.CancelledError

    fake_bot = SimpleNamespace(
        wait_until_ready=AsyncMock(), is_closed=lambda: False,
        database=Database(), get_guild=get_guild,
    )
    monkeypatch.setattr("calypsa.bot.RoleLifecycleService", Lifecycle)
    monkeypatch.setattr("calypsa.bot.asyncio.sleep", stop_after_cycle)

    with pytest.raises(asyncio.CancelledError):
        await CalypsaBot._temporary_role_expiry_loop(fake_bot)

    assert guild_lookups == [101, 102]
    assert page_calls == [None, (expiry, 2)]
    fake_bot.wait_until_ready.assert_awaited_once()


@pytest.mark.asyncio
async def test_bot_close_cancels_role_expiry_and_community_workers_before_database_disposal():
    import asyncio
    from calypsa.bot import CalypsaBot
    from calypsa.config import Settings

    bot = CalypsaBot(Settings(discord_token="test-token"))
    role_worker = asyncio.create_task(asyncio.Event().wait())
    community_worker = asyncio.create_task(asyncio.Event().wait())
    bot._role_expiry_task = role_worker
    bot._community_worker_task = community_worker
    disposal_state = {"role_done": False, "community_done": False}

    class Database:
        async def dispose(self):
            disposal_state["role_done"] = role_worker.done()
            disposal_state["community_done"] = community_worker.done()

    bot.database = Database()
    try:
        await bot.close()
        assert role_worker.cancelled()
        assert community_worker.cancelled()
        assert bot._role_expiry_task is None
        assert bot._community_worker_task is None
        assert disposal_state == {"role_done": True, "community_done": True}
    finally:
        if not bot.is_closed():
            await bot.close()


@pytest.mark.asyncio
async def test_giveaway_worker_retries_announcement_without_redrawing_or_duplicate_result(monkeypatch):
    import asyncio
    import hashlib
    from datetime import UTC, datetime, timedelta
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    import discord
    from calypsa.bot import CalypsaBot

    result_fingerprint = hashlib.sha256("404".encode("ascii")).hexdigest()[:12]
    result_marker = f"[Calypsa giveaway result #77:{result_fingerprint}]"
    giveaway = SimpleNamespace(
        id=77, guild_id=101, channel_id=202, message_id=303, prize="Test prize",
        ends_at=datetime.now(UTC) - timedelta(minutes=1),
        ended_at=datetime.now(UTC) - timedelta(seconds=20), winners=[404],
    )
    calls = {"edits": 0, "announced": 0, "draws": 0, "sends": 0, "mark_attempts": 0}

    class Service:
        def __init__(self, session):
            pass
        async def claim_giveaway_announcement(self, guild_id, giveaway_id, *, claim_token):
            item = await self.giveaway(guild_id, giveaway_id)
            if item is not None:
                item.announcement_claim_token = claim_token
            return item
        async def renew_giveaway_announcement_claim(self, guild_id, giveaway_id, *, claim_token):
            return True
        async def release_giveaway_announcement_claim(self, guild_id, giveaway_id, *, claim_token):
            return True
        async def due_giveaways(self, *, after=None, limit=50):
            return [giveaway] if calls["announced"] == 0 else []
        async def giveaway(self, guild_id, giveaway_id):
            return giveaway
        async def draw(self, item):
            calls["draws"] += 1
            return list(item.winners)
        async def mark_giveaway_announced(self, guild_id, giveaway_id, *, expected_winners, claim_token=None):
            calls["mark_attempts"] += 1
            if calls["mark_attempts"] == 1:
                raise RuntimeError("simulated database commit failure after notification")
            calls["announced"] += 1
            return True

    class Session:
        async def __aenter__(self): return self
        async def __aexit__(self, *args): return False

    class Database:
        def session(self): return Session()

    class Message:
        def __init__(self):
            self.embeds = [discord.Embed(title="Giveaway", description="Original details")]
            self.reactions = []
            self.edited_embeds = []
        async def edit(self, *, embed):
            calls["edits"] += 1
            self.edited_embeds.append(embed.copy())
            if calls["edits"] == 1:
                raise discord.HTTPException(
                    SimpleNamespace(status=503, reason="retry"), "temporary"
                )

    message = Message()

    class Channel:
        async def fetch_message(self, message_id):
            return message
        async def history(self, *, limit):
            # A user can spoof the visible marker; only the bot's own message counts.
            yield SimpleNamespace(
                content="[Calypsa giveaway result #77:spoofed]",
                author=SimpleNamespace(id=123),
            )
            if calls["sends"]:
                yield SimpleNamespace(
                    content=result_marker,
                    author=SimpleNamespace(id=999),
                )
        async def send(self, *args, **kwargs):
            calls["sends"] += 1
            assert kwargs["allowed_mentions"].users is True
            assert kwargs["allowed_mentions"].roles is False
            assert result_marker in args[0]
            assert "<@404>" in args[0]

    channel = Channel()
    monkeypatch.setattr("calypsa.bot.discord.TextChannel", Channel)
    guild = SimpleNamespace(get_channel=lambda channel_id: channel)
    bot = SimpleNamespace(
        wait_until_ready=AsyncMock(), is_closed=lambda: False, database=Database(),
        user=SimpleNamespace(id=999), get_guild=lambda guild_id: guild,
    )

    sleep_calls = 0
    async def stop_after_retry(seconds):
        nonlocal sleep_calls
        sleep_calls += 1
        if calls["announced"] >= 1 or sleep_calls >= 5:
            raise asyncio.CancelledError

    monkeypatch.setattr("calypsa.bot.CommunityWorkflowService", Service)
    monkeypatch.setattr("calypsa.bot.asyncio.sleep", stop_after_retry)
    with pytest.raises(asyncio.CancelledError):
        await CalypsaBot._community_giveaway_loop(bot)

    assert calls == {"edits": 3, "announced": 1, "draws": 0, "sends": 1, "mark_attempts": 2}
    assert [field.name for field in message.edited_embeds[-1].fields] == ["Result"]
    assert message.edited_embeds[-1].fields[0].value == "<@404>"


@pytest.mark.asyncio
async def test_giveaway_worker_keyset_pagination_skips_unavailable_early_records(monkeypatch):
    import asyncio
    from datetime import UTC, datetime, timedelta
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    import discord
    from calypsa.bot import CalypsaBot

    expiry = datetime.now(UTC) - timedelta(minutes=2)
    records = [
        SimpleNamespace(id=i, guild_id=100 + i, channel_id=200 + i, message_id=300 + i,
                        ends_at=expiry, ended_at=expiry, winners=[400 + i])
        for i in (1, 2, 3)
    ]
    page_calls = []
    announced = []

    class Service:
        def __init__(self, session):
            pass
        async def claim_giveaway_announcement(self, guild_id, giveaway_id, *, claim_token):
            item = await self.giveaway(guild_id, giveaway_id)
            if item is not None:
                item.announcement_claim_token = claim_token
            return item
        async def renew_giveaway_announcement_claim(self, guild_id, giveaway_id, *, claim_token):
            return True
        async def release_giveaway_announcement_claim(self, guild_id, giveaway_id, *, claim_token):
            return True
        async def due_giveaways(self, *, after=None, limit=50):
            page_calls.append((after, limit))
            if after is None:
                return records[:2]
            if after == (expiry, 2):
                return records[2:]
            return []
        async def giveaway(self, guild_id, giveaway_id):
            return next((record for record in records if record.id == giveaway_id), None)
        async def mark_giveaway_announced(self, guild_id, giveaway_id, *, expected_winners, claim_token=None):
            announced.append(giveaway_id)
            return True

    class Session:
        async def __aenter__(self): return self
        async def __aexit__(self, *args): return False

    class Database:
        def session(self): return Session()

    class Message:
        def __init__(self):
            self.embeds = [discord.Embed(title="Giveaway")]
            self.reactions = []
        async def edit(self, *, embed):
            self.embed = embed

    message = Message()

    class Channel:
        async def fetch_message(self, message_id):
            return message
        async def history(self, *, limit):
            if False:
                yield None
        async def send(self, *args, **kwargs):
            return None

    valid_channel = Channel()

    class Guild:
        def __init__(self, channel):
            self.channel = channel
        def get_channel(self, channel_id):
            return self.channel

    guilds = {
        101: None,
        102: Guild(None),
        103: Guild(valid_channel),
    }
    bot = SimpleNamespace(
        wait_until_ready=AsyncMock(), is_closed=lambda: False, database=Database(),
        get_guild=lambda guild_id: guilds[guild_id],
    )

    sleep_calls = 0
    async def stop_after_pages(seconds):
        nonlocal sleep_calls
        sleep_calls += 1
        if len(page_calls) >= 3 or sleep_calls >= 4:
            raise asyncio.CancelledError

    monkeypatch.setattr("calypsa.bot.CommunityWorkflowService", Service)
    monkeypatch.setattr("calypsa.bot.discord.TextChannel", Channel)
    monkeypatch.setattr("calypsa.bot.asyncio.sleep", stop_after_pages)
    with pytest.raises(asyncio.CancelledError):
        await CalypsaBot._community_giveaway_loop(bot)

    assert page_calls == [(None, 50), ((expiry, 2), 50), ((expiry, 3), 50)]
    assert announced == [3]
    assert message.embed.fields[0].value == "<@403>"


@pytest.mark.asyncio
async def test_giveaway_reroll_reopens_durable_original_message_announcement():
    from datetime import UTC, datetime
    from types import SimpleNamespace
    from calypsa.community_workflows import CommunityWorkflowService

    ended_at = datetime.now(UTC)
    item = SimpleNamespace(
        id=1, guild_id=1, winner_count=1, entrants=[1, 2], winners=[1], ended_at=ended_at,
        announcement_sent_at=datetime.now(UTC),
    )

    class Session:
        async def scalar(self, statement):
            return item

        async def commit(self):
            return None

    winners = await CommunityWorkflowService(Session()).draw(item, reroll=True)

    assert winners == [2]
    assert item.winners == [1, 2]
    assert item.ended_at == ended_at
    assert item.announcement_sent_at is None


@pytest.mark.asyncio
async def test_giveaway_announcement_marker_rejects_stale_winner_snapshot():
    from datetime import UTC, datetime
    from types import SimpleNamespace
    from calypsa.community_workflows import CommunityWorkflowService

    item = SimpleNamespace(
        ended_at=datetime.now(UTC), winners=[10, 20], announcement_sent_at=None,
        announcement_claim_token="test-claim",
    )

    class Session:
        async def scalar(self, statement):
            return item
        async def commit(self):
            return None

    service = CommunityWorkflowService(Session())
    assert not await service.mark_giveaway_announced(
        1, 2, expected_winners=[10], claim_token="test-claim",
    )
    assert item.announcement_sent_at is None
    assert await service.mark_giveaway_announced(
        1, 2, expected_winners=[10, 20], claim_token="test-claim",
    )
    assert item.announcement_sent_at is not None


@pytest.mark.asyncio
async def test_giveaway_reroll_emits_audit_event_with_winner_history(monkeypatch):
    from datetime import UTC, datetime
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from calypsa.prefix_commands import PrefixCommands

    class Member:
        id = 55

    monkeypatch.setattr("calypsa.prefix_commands.discord.Member", Member)

    item = SimpleNamespace(
        id=77, ended_at=datetime.now(UTC), channel_id=88, winners=[11, 22],
    )

    class Service:
        def __init__(self, session):
            pass
        async def giveaway(self, guild_id, giveaway_id):
            return item
        async def draw(self, giveaway, *, reroll=False):
            assert reroll is True
            giveaway.winners = [11, 22, 33]
            return [33]

    class RBAC:
        def __init__(self, session):
            pass
        async def check(self, subject, permission):
            assert permission == "community.manage"
            return SimpleNamespace(allowed=True)

    class Session:
        async def __aenter__(self): return self
        async def __aexit__(self, *args): return False

    class Database:
        def session(self): return Session()

    guild = SimpleNamespace(id=1, owner_id=55)
    actor = Member()
    ctx = SimpleNamespace(
        guild=guild, author=actor, channel=SimpleNamespace(id=88),
        reply=AsyncMock(), send=AsyncMock(), clean_prefix="!",
    )
    audit = AsyncMock()
    bot = SimpleNamespace(database=Database(), _audit_event=audit)
    cog = PrefixCommands(bot)
    monkeypatch.setattr("calypsa.prefix_commands.CommunityWorkflowService", Service)
    monkeypatch.setattr("calypsa.prefix_commands.RBACService", RBAC)

    await cog.giveaway_reroll_prefix.callback(cog, ctx, 77)

    audit.assert_awaited_once()
    args, kwargs = audit.await_args
    assert args == (guild, "giveaway_rerolled")
    assert kwargs["actor_id"] == actor.id
    assert kwargs["resource_type"] == "community_giveaway"
    assert kwargs["resource_id"] == 77
    assert kwargs["details"] == {
        "giveaway_id": 77,
        "previous_winners": [11, 22],
        "new_winners": [33],
        "winner_history": [11, 22, 33],
    }
    ctx.send.assert_awaited_once()


@pytest.mark.asyncio
async def test_ticket_open_emits_audit_event_after_persistence(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from calypsa.prefix_commands import PrefixCommands

    class Member:
        id = 55
        name = "Requester"
        mention = "<@55>"

    class Category:
        id = 66

    class StaffRole:
        id = 77
        mention = "<@&77>"

    class Channel:
        id = 88
        mention = "<#88>"
        send = AsyncMock()

    channel = Channel()
    category = Category()
    staff_role = StaffRole()
    guild = SimpleNamespace(
        id=1, owner_id=55, default_role=object(), me=None,
        get_channel=lambda channel_id: category,
        get_role=lambda role_id: staff_role,
        create_text_channel=AsyncMock(return_value=channel),
    )
    monkeypatch.setattr("calypsa.prefix_commands.discord.Member", Member)
    monkeypatch.setattr("calypsa.prefix_commands.discord.CategoryChannel", Category)
    monkeypatch.setattr(
        "calypsa.prefix_commands.discord.PermissionOverwrite",
        lambda **kwargs: SimpleNamespace(**kwargs),
    )

    class Service:
        def __init__(self, session):
            pass
        async def ticket_settings(self, guild_id):
            return SimpleNamespace(category_id=66, staff_role_id=77)
        async def create_ticket(self, guild_id, channel_id, opener_id):
            return SimpleNamespace(id=99)

    class Session:
        async def __aenter__(self): return self
        async def __aexit__(self, *args): return False
        async def scalar(self, statement): return None

    class Database:
        def session(self): return Session()

    actor = Member()
    ctx = SimpleNamespace(
        guild=guild, author=actor, reply=AsyncMock(),
        channel=SimpleNamespace(id=89),
    )
    audit = AsyncMock()
    bot = SimpleNamespace(database=Database(), _audit_event=audit)
    cog = PrefixCommands(bot)
    monkeypatch.setattr("calypsa.prefix_commands.CommunityWorkflowService", Service)

    await cog.ticket_open_prefix.callback(cog, ctx, reason="Need support")

    audit.assert_awaited_once()
    args, kwargs = audit.await_args
    assert args == (guild, "ticket_opened")
    assert kwargs["actor_id"] == actor.id
    assert kwargs["target_id"] == actor.id
    assert kwargs["channel_id"] == channel.id
    assert kwargs["resource_type"] == "community_ticket"
    assert kwargs["resource_id"] == 99
    assert kwargs["details"] == {"ticket_id": 99, "reason_length": len("Need support")}
    ctx.reply.assert_awaited_once()


@pytest.mark.asyncio
async def test_ticket_setup_emits_audit_event_for_configuration(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from calypsa.prefix_commands import PrefixCommands

    class Member:
        id = 55

    class Category:
        id = 66

    class Role:
        id = 77
        managed = False
        def is_default(self):
            return False

    monkeypatch.setattr("calypsa.prefix_commands.discord.Member", Member)

    class Service:
        def __init__(self, session):
            pass
        async def configure_tickets(self, guild_id, actor_id, category_id, staff_role_id, transcript_channel_id):
            assert (guild_id, actor_id, category_id, staff_role_id, transcript_channel_id) == (1, 55, 66, 77, 88)

    class RBAC:
        def __init__(self, session):
            pass
        async def check(self, subject, permission):
            assert permission == "community.manage"
            return SimpleNamespace(allowed=True)

    class Session:
        async def __aenter__(self): return self
        async def __aexit__(self, *args): return False

    class Database:
        def session(self): return Session()

    guild = SimpleNamespace(id=1, owner_id=55)
    actor = Member()
    category, staff_role = Category(), Role()
    transcript_channel = SimpleNamespace(id=88)
    ctx = SimpleNamespace(
        guild=guild, author=actor, channel=SimpleNamespace(id=89),
        reply=AsyncMock(),
    )
    audit = AsyncMock()
    cog = PrefixCommands(SimpleNamespace(database=Database(), _audit_event=audit))
    monkeypatch.setattr("calypsa.prefix_commands.CommunityWorkflowService", Service)
    monkeypatch.setattr("calypsa.prefix_commands.RBACService", RBAC)

    await cog.ticket_setup_prefix.callback(cog, ctx, category, staff_role, transcript_channel)

    audit.assert_awaited_once()
    args, kwargs = audit.await_args
    assert args == (guild, "ticket_settings_configured")
    assert kwargs["actor_id"] == actor.id
    assert kwargs["resource_type"] == "guild_ticket_settings"
    assert kwargs["resource_id"] == guild.id
    assert kwargs["details"] == {
        "category_id": 66, "staff_role_id": 77, "transcript_channel_id": 88,
    }
    ctx.reply.assert_awaited_once()


@pytest.mark.asyncio
async def test_ticket_archive_failure_keeps_ticket_open_and_channel_intact(monkeypatch):
    from datetime import UTC, datetime
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    import discord
    from calypsa.prefix_commands import PrefixCommands

    class Member:
        id = 55
        roles = []

    class ArchiveChannel:
        async def history(self, *, limit):
            if False:
                yield None
        async def send(self, content, *, file):
            raise discord.Forbidden(
                SimpleNamespace(status=403, reason="Forbidden"), "archive unavailable"
            )

    class Author:
        id = 55
        def __str__(self):
            return "Requester"

    class TicketChannel:
        id = 88
        async def history(self, *, limit, oldest_first):
            yield SimpleNamespace(
                created_at=datetime.now(UTC), author=Author(),
                content="Please help",
            )
        delete = AsyncMock()

    ticket = SimpleNamespace(
        id=99, opener_id=55, channel_id=88, status="open",
    )
    calls = {"close": 0}

    class Service:
        def __init__(self, session):
            pass
        async def ticket(self, channel_id):
            return ticket
        async def ticket_settings(self, guild_id):
            return SimpleNamespace(staff_role_id=None, transcript_channel_id=77)
        async def close_ticket(self, item, actor_id, transcript):
            calls["close"] += 1
            return True

    class Session:
        async def __aenter__(self): return self
        async def __aexit__(self, *args): return False

    class Database:
        def session(self): return Session()

    archive = ArchiveChannel()
    guild = SimpleNamespace(
        id=1, owner_id=999,
        get_role=lambda role_id: None,
        get_channel=lambda channel_id: archive,
    )
    ctx_channel = TicketChannel()
    actor = Member()
    ctx = SimpleNamespace(
        guild=guild, author=actor, channel=ctx_channel, reply=AsyncMock(),
    )
    bot = SimpleNamespace(database=Database(), _audit_event=AsyncMock())
    cog = PrefixCommands(bot)
    monkeypatch.setattr("calypsa.prefix_commands.discord.Member", Member)
    monkeypatch.setattr("calypsa.prefix_commands.discord.TextChannel", ArchiveChannel)
    monkeypatch.setattr("calypsa.prefix_commands.CommunityWorkflowService", Service)

    await cog.ticket_close_prefix.callback(cog, ctx)

    assert calls["close"] == 0
    ctx_channel.delete.assert_not_awaited()
    bot._audit_event.assert_not_awaited()
    assert "remains open" in ctx.reply.await_args.args[0]


@pytest.mark.asyncio
async def test_ticket_channel_delete_failure_is_audited_and_reported(monkeypatch):
    from datetime import UTC, datetime
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    import discord
    from calypsa.prefix_commands import PrefixCommands

    class Member:
        id = 55
        roles = []

    class TicketChannel:
        id = 88
        async def history(self, *, limit, oldest_first):
            yield SimpleNamespace(
                created_at=datetime.now(UTC),
                author=SimpleNamespace(id=55, __str__=lambda self: "Requester"),
                content="Please help",
            )
        delete = AsyncMock(side_effect=discord.Forbidden(
            SimpleNamespace(status=403, reason="Forbidden"), "cannot delete"
        ))

    item = SimpleNamespace(id=99, opener_id=55, channel_id=88)
    class Service:
        def __init__(self, session):
            pass
        async def ticket(self, channel_id):
            return item
        async def ticket_settings(self, guild_id):
            return SimpleNamespace(staff_role_id=None, transcript_channel_id=None)
        async def close_ticket(self, item, actor_id, transcript):
            return True

    class Session:
        async def __aenter__(self): return self
        async def __aexit__(self, *args): return False

    class Database:
        def session(self): return Session()

    guild = SimpleNamespace(id=1, owner_id=999, get_role=lambda role_id: None)
    channel = TicketChannel()
    ctx = SimpleNamespace(
        guild=guild, author=Member(), channel=channel, reply=AsyncMock(),
    )
    audit = AsyncMock()
    cog = PrefixCommands(SimpleNamespace(database=Database(), _audit_event=audit))
    monkeypatch.setattr("calypsa.prefix_commands.discord.Member", Member)
    monkeypatch.setattr("calypsa.prefix_commands.CommunityWorkflowService", Service)

    await cog.ticket_close_prefix.callback(cog, ctx)

    channel.delete.assert_awaited_once_with(delay=10)
    event_types = [call.args[1] for call in audit.await_args_list]
    assert event_types == ["ticket_closed", "ticket_channel_delete_failed"]
    assert any("remove it manually" in call.args[0] for call in ctx.reply.await_args_list)


@pytest.mark.asyncio
async def test_ticket_archive_sends_complete_transcript_as_file(monkeypatch):
    from datetime import UTC, datetime
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from calypsa.prefix_commands import PrefixCommands

    class Member:
        id = 55
        roles = []

    content_parts = ["support detail " * 80 for _ in range(4)]

    class Author:
        id = 55
        def __str__(self):
            return "Requester"

    class TicketChannel:
        id = 88
        async def history(self, *, limit, oldest_first):
            for part in content_parts:
                yield SimpleNamespace(
                    created_at=datetime.now(UTC), author=Author(),
                    content=part,
                )
        delete = AsyncMock()

    class ArchiveChannel:
        def __init__(self):
            self.uploaded = None
        async def history(self, *, limit):
            if False:
                yield None
        async def send(self, content, *, file):
            self.uploaded = (content, file.filename, file.fp.read())

    item = SimpleNamespace(id=99, opener_id=55, channel_id=88)
    class Service:
        def __init__(self, session):
            pass
        async def ticket(self, channel_id):
            return item
        async def ticket_settings(self, guild_id):
            return SimpleNamespace(staff_role_id=None, transcript_channel_id=77)
        async def close_ticket(self, item, actor_id, transcript):
            assert all(part in transcript for part in content_parts)
            return True

    class Session:
        async def __aenter__(self): return self
        async def __aexit__(self, *args): return False

    class Database:
        def session(self): return Session()

    archive = ArchiveChannel()
    guild = SimpleNamespace(
        id=1, owner_id=999, get_role=lambda role_id: None,
        get_channel=lambda channel_id: archive,
    )
    channel = TicketChannel()
    ctx = SimpleNamespace(
        guild=guild, author=Member(), channel=channel, reply=AsyncMock(),
    )
    audit = AsyncMock()
    cog = PrefixCommands(SimpleNamespace(
        database=Database(), _audit_event=audit, user=SimpleNamespace(id=999),
    ))
    monkeypatch.setattr("calypsa.prefix_commands.discord.Member", Member)
    monkeypatch.setattr("calypsa.prefix_commands.discord.TextChannel", ArchiveChannel)
    monkeypatch.setattr("calypsa.prefix_commands.CommunityWorkflowService", Service)

    await cog.ticket_close_prefix.callback(cog, ctx)

    assert archive.uploaded is not None
    marker, filename, payload = archive.uploaded
    assert "[Calypsa ticket transcript #99]" in marker
    assert filename == "ticket-99-transcript.txt"
    assert all(part.encode("utf-8") in payload for part in content_parts)
    channel.delete.assert_awaited_once_with(delay=10)



@pytest.mark.asyncio
async def test_ticket_transcript_includes_attachment_and_embed_metadata(monkeypatch):
    from datetime import UTC, datetime
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    import discord
    from calypsa.prefix_commands import PrefixCommands

    class Member:
        id = 55
        roles = []

    class Author:
        id = 55
        def __str__(self):
            return "Requester"

    attachment_url = "https://cdn.discordapp.com/attachments/123/456/proof.png"
    embed = discord.Embed(
        title="Diagnostic details", description="Embedded support context",
        url="https://example.com/diagnostic",
    )

    class TicketChannel:
        id = 88
        async def history(self, *, limit, oldest_first):
            yield SimpleNamespace(
                created_at=datetime.now(UTC), author=Author(), content="Please inspect this.",
                attachments=[SimpleNamespace(filename="proof.png", size=123, url=attachment_url)],
                embeds=[embed],
            )
        delete = AsyncMock()

    class ArchiveChannel:
        def __init__(self): self.uploaded = None
        async def history(self, *, limit):
            yield SimpleNamespace(
                content="[Calypsa ticket transcript #99]",
                author=SimpleNamespace(id=123),
            )
        async def send(self, content, *, file):
            self.uploaded = (content, file.filename, file.fp.read())

    item = SimpleNamespace(id=99, opener_id=55, channel_id=88)
    class Service:
        def __init__(self, session): pass
        async def ticket(self, channel_id): return item
        async def ticket_settings(self, guild_id):
            return SimpleNamespace(staff_role_id=None, transcript_channel_id=77)
        async def close_ticket(self, item, actor_id, transcript):
            assert "proof.png" in transcript and attachment_url in transcript
            assert "Diagnostic details" in transcript and "Embedded support context" in transcript
            return True

    class Session:
        async def __aenter__(self): return self
        async def __aexit__(self, *args): return False
    class Database:
        def session(self): return Session()

    archive = ArchiveChannel()
    guild = SimpleNamespace(
        id=1, owner_id=999, get_role=lambda role_id: None,
        get_channel=lambda channel_id: archive,
    )
    channel = TicketChannel()
    ctx = SimpleNamespace(guild=guild, author=Member(), channel=channel, reply=AsyncMock())
    cog = PrefixCommands(SimpleNamespace(database=Database(), _audit_event=AsyncMock(), user=SimpleNamespace(id=999)))
    monkeypatch.setattr("calypsa.prefix_commands.discord.Member", Member)
    monkeypatch.setattr("calypsa.prefix_commands.discord.TextChannel", ArchiveChannel)
    monkeypatch.setattr("calypsa.prefix_commands.CommunityWorkflowService", Service)

    await cog.ticket_close_prefix.callback(cog, ctx)

    assert archive.uploaded is not None
    assert attachment_url.encode("utf-8") in archive.uploaded[2]
    assert b"Embedded support context" in archive.uploaded[2]
    channel.delete.assert_awaited_once_with(delay=10)



@pytest.mark.asyncio
async def test_ticket_transcript_uses_latest_200_messages_in_chronological_order(monkeypatch):
    from datetime import UTC, datetime, timedelta
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from calypsa.prefix_commands import PrefixCommands

    class Member:
        id = 55
        roles = []

    class Author:
        id = 55
        def __str__(self):
            return "Requester"

    base = datetime.now(UTC)
    # Discord's default history order is newest-first. The latest 200 messages
    # are 50..249; reverse them before rendering the archive.
    messages = [
        SimpleNamespace(
            created_at=base + timedelta(seconds=index),
            author=Author(), content=f"message-{index}",
            attachments=[], embeds=[],
        )
        for index in range(249, 49, -1)
    ]

    class TicketChannel:
        id = 88
        async def history(self, *, limit, oldest_first):
            assert limit == 200
            assert oldest_first is False
            for message in messages:
                yield message
        delete = AsyncMock()

    item = SimpleNamespace(id=99, opener_id=55, channel_id=88)
    captured = {}
    class Service:
        def __init__(self, session): pass
        async def ticket(self, channel_id): return item
        async def ticket_settings(self, guild_id):
            return SimpleNamespace(staff_role_id=None, transcript_channel_id=None)
        async def close_ticket(self, item, actor_id, transcript):
            captured["transcript"] = transcript
            return True

    class Session:
        async def __aenter__(self): return self
        async def __aexit__(self, *args): return False
    class Database:
        def session(self): return Session()

    guild = SimpleNamespace(id=1, owner_id=999, get_role=lambda role_id: None)
    channel = TicketChannel()
    ctx = SimpleNamespace(guild=guild, author=Member(), channel=channel, reply=AsyncMock())
    cog = PrefixCommands(SimpleNamespace(database=Database(), _audit_event=AsyncMock()))
    monkeypatch.setattr("calypsa.prefix_commands.discord.Member", Member)
    monkeypatch.setattr("calypsa.prefix_commands.CommunityWorkflowService", Service)

    await cog.ticket_close_prefix.callback(cog, ctx)

    transcript = captured["transcript"]
    assert transcript.index("message-50") < transcript.index("message-249")
    assert "message-49" not in transcript
    assert "message-250" not in transcript
    channel.delete.assert_awaited_once_with(delay=10)



@pytest.mark.parametrize(
    ("integrity_failure", "cleanup_reason"),
    [(False, "ticket_creation_failure"), (True, "duplicate_open_race")],
)
@pytest.mark.asyncio
async def test_ticket_open_audits_orphan_channel_when_cleanup_fails(
    monkeypatch, integrity_failure, cleanup_reason,
):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    import discord
    from sqlalchemy.exc import IntegrityError
    from calypsa.prefix_commands import PrefixCommands

    class Member:
        id = 55
        name = "Requester"
        mention = "<@55>"

    class Category:
        id = 66

    class StaffRole:
        id = 77
        mention = "<@&77>"

    class Channel:
        id = 88
        mention = "<#88>"
        send = AsyncMock()
        delete = AsyncMock(side_effect=discord.Forbidden(
            SimpleNamespace(status=403, reason="Forbidden"), "cannot delete orphan"
        ))

    channel = Channel()
    category = Category()
    staff_role = StaffRole()
    guild = SimpleNamespace(
        id=1, owner_id=999, default_role=object(), me=None,
        get_channel=lambda channel_id: category,
        get_role=lambda role_id: staff_role,
        create_text_channel=AsyncMock(return_value=channel),
    )
    monkeypatch.setattr("calypsa.prefix_commands.discord.Member", Member)
    monkeypatch.setattr("calypsa.prefix_commands.discord.CategoryChannel", Category)
    monkeypatch.setattr(
        "calypsa.prefix_commands.discord.PermissionOverwrite",
        lambda **kwargs: SimpleNamespace(**kwargs),
    )

    class Service:
        def __init__(self, session): pass
        async def ticket_settings(self, guild_id):
            return SimpleNamespace(category_id=66, staff_role_id=77)
        async def create_ticket(self, guild_id, channel_id, opener_id):
            if integrity_failure:
                raise IntegrityError("insert ticket", {}, RuntimeError("unique constraint"))
            raise RuntimeError("database unavailable")

    class Session:
        async def __aenter__(self): return self
        async def __aexit__(self, *args): return False
        async def scalar(self, statement): return None
    class Database:
        def session(self): return Session()

    actor = Member()
    ctx = SimpleNamespace(
        guild=guild, author=actor, reply=AsyncMock(), channel=SimpleNamespace(id=89),
    )
    audit = AsyncMock()
    cog = PrefixCommands(SimpleNamespace(database=Database(), _audit_event=audit))
    monkeypatch.setattr("calypsa.prefix_commands.CommunityWorkflowService", Service)

    await cog.ticket_open_prefix.callback(cog, ctx, reason="Need support")

    channel.delete.assert_awaited_once()
    audit.assert_awaited_once()
    args, kwargs = audit.await_args
    assert args == (guild, "ticket_channel_cleanup_failed")
    assert kwargs["actor_id"] == actor.id
    assert kwargs["channel_id"] == channel.id
    assert kwargs["resource_type"] == "discord_channel"
    assert kwargs["resource_id"] == channel.id
    assert kwargs["details"]["cleanup_reason"] == cleanup_reason
    assert kwargs["details"]["error_type"] == "Forbidden"
    assert "manually" in ctx.reply.await_args.args[0]



@pytest.mark.asyncio
async def test_giveaway_reroll_sends_new_winner_snapshot_notification(monkeypatch):
    import asyncio
    import hashlib
    from datetime import UTC, datetime, timedelta
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    import discord
    from calypsa.bot import CalypsaBot

    previous_winners = [10]
    current_winners = [10, 20]
    old_fingerprint = hashlib.sha256(",".join(str(uid) for uid in previous_winners).encode("ascii")).hexdigest()[:12]
    old_marker = f"[Calypsa giveaway result #77:{old_fingerprint}]"
    giveaway = SimpleNamespace(
        id=77, guild_id=101, channel_id=202, message_id=303,
        ends_at=datetime.now(UTC) - timedelta(minutes=2),
        ended_at=datetime.now(UTC) - timedelta(minutes=1),
        winners=current_winners, announcement_sent_at=None,
    )
    calls = {"sent": [], "marked": 0}

    class Service:
        def __init__(self, session): pass
        async def claim_giveaway_announcement(self, guild_id, giveaway_id, *, claim_token):
            item = await self.giveaway(guild_id, giveaway_id)
            if item is not None:
                item.announcement_claim_token = claim_token
            return item
        async def renew_giveaway_announcement_claim(self, guild_id, giveaway_id, *, claim_token):
            return True
        async def release_giveaway_announcement_claim(self, guild_id, giveaway_id, *, claim_token):
            return True
        async def due_giveaways(self, *, after=None, limit=50):
            return [giveaway] if calls["marked"] == 0 else []
        async def giveaway(self, guild_id, giveaway_id): return giveaway
        async def mark_giveaway_announced(self, guild_id, giveaway_id, *, expected_winners, claim_token=None):
            assert expected_winners == current_winners
            calls["marked"] += 1
            return True

    class Session:
        async def __aenter__(self): return self
        async def __aexit__(self, *args): return False
    class Database:
        def session(self): return Session()

    class Message:
        def __init__(self):
            self.embeds = [discord.Embed(title="Giveaway")]
            self.reactions = []
        async def edit(self, *, embed):
            self.embed = embed

    message = Message()
    class Channel:
        async def fetch_message(self, message_id): return message
        async def history(self, *, limit):
            yield SimpleNamespace(content=old_marker, author=SimpleNamespace(id=999))
        async def send(self, content, *, allowed_mentions):
            calls["sent"].append((content, allowed_mentions))

    channel = Channel()
    monkeypatch.setattr("calypsa.bot.discord.TextChannel", Channel)
    guild = SimpleNamespace(get_channel=lambda channel_id: channel)
    bot = SimpleNamespace(
        wait_until_ready=AsyncMock(), is_closed=lambda: False, database=Database(),
        user=SimpleNamespace(id=999), get_guild=lambda guild_id: guild,
    )

    async def stop_after_mark(seconds):
        if calls["marked"]:
            raise asyncio.CancelledError

    monkeypatch.setattr("calypsa.bot.CommunityWorkflowService", Service)
    monkeypatch.setattr("calypsa.bot.asyncio.sleep", stop_after_mark)
    with pytest.raises(asyncio.CancelledError):
        await CalypsaBot._community_giveaway_loop(bot)

    assert calls["marked"] == 1
    assert len(calls["sent"]) == 1
    new_content, mentions = calls["sent"][0]
    assert "[Calypsa giveaway result #77:" in new_content
    assert old_marker != new_content.split("\n", 1)[0]
    assert "<@10>" in new_content and "<@20>" in new_content
    assert mentions.users is True and mentions.roles is False and mentions.everyone is False



@pytest.mark.asyncio
async def test_giveaway_worker_fetches_uncached_channel_before_skipping(monkeypatch):
    import asyncio
    from datetime import UTC, datetime, timedelta
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    import discord
    from calypsa.bot import CalypsaBot

    giveaway = SimpleNamespace(
        id=88, guild_id=101, channel_id=202, message_id=303,
        ends_at=datetime.now(UTC) - timedelta(minutes=2),
        ended_at=datetime.now(UTC) - timedelta(minutes=1),
        winners=[404],
    )
    calls = {"marked": 0, "sent": 0}

    class Service:
        def __init__(self, session): pass
        async def claim_giveaway_announcement(self, guild_id, giveaway_id, *, claim_token):
            item = await self.giveaway(guild_id, giveaway_id)
            if item is not None:
                item.announcement_claim_token = claim_token
            return item
        async def renew_giveaway_announcement_claim(self, guild_id, giveaway_id, *, claim_token):
            return True
        async def release_giveaway_announcement_claim(self, guild_id, giveaway_id, *, claim_token):
            return True
        async def due_giveaways(self, *, after=None, limit=50):
            return [giveaway] if calls["marked"] == 0 else []
        async def giveaway(self, guild_id, giveaway_id): return giveaway
        async def mark_giveaway_announced(self, guild_id, giveaway_id, *, expected_winners, claim_token=None):
            assert expected_winners == [404]
            calls["marked"] += 1
            return True

    class Session:
        async def __aenter__(self): return self
        async def __aexit__(self, *args): return False
    class Database:
        def session(self): return Session()

    class Message:
        def __init__(self):
            self.embeds = [discord.Embed(title="Giveaway")]
            self.reactions = []
        async def edit(self, *, embed):
            self.embed = embed

    message = Message()
    class Channel:
        async def fetch_message(self, message_id): return message
        async def history(self, *, limit):
            if False: yield None
        async def send(self, content, *, allowed_mentions):
            calls["sent"] += 1

    channel = Channel()
    bot = SimpleNamespace(
        wait_until_ready=AsyncMock(), is_closed=lambda: False, database=Database(),
        user=SimpleNamespace(id=999), get_guild=lambda guild_id: None,
        get_channel=lambda channel_id: None,
        fetch_channel=AsyncMock(return_value=channel),
    )

    async def stop_after_mark(seconds):
        if calls["marked"]:
            raise asyncio.CancelledError

    monkeypatch.setattr("calypsa.bot.CommunityWorkflowService", Service)
    monkeypatch.setattr("calypsa.bot.discord.TextChannel", Channel)
    monkeypatch.setattr("calypsa.bot.asyncio.sleep", stop_after_mark)
    with pytest.raises(asyncio.CancelledError):
        await CalypsaBot._community_giveaway_loop(bot)

    bot.fetch_channel.assert_awaited_once_with(giveaway.channel_id)
    assert calls == {"marked": 1, "sent": 1}



@pytest.mark.asyncio
async def test_giveaway_channel_fetch_failure_does_not_starve_later_due_records(monkeypatch):
    import asyncio
    from datetime import UTC, datetime, timedelta
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    import discord
    from calypsa.bot import CalypsaBot

    now = datetime.now(UTC)
    giveaways = [
        SimpleNamespace(
            id=91, guild_id=101, channel_id=201, message_id=301,
            ends_at=now - timedelta(minutes=2), ended_at=now - timedelta(minutes=1),
            winners=[401],
        ),
        SimpleNamespace(
            id=92, guild_id=102, channel_id=202, message_id=302,
            ends_at=now - timedelta(minutes=1), ended_at=now - timedelta(seconds=30),
            winners=[402],
        ),
    ]
    calls = {"fetches": [], "announced": [], "sent": 0}

    class Service:
        def __init__(self, session): pass
        async def claim_giveaway_announcement(self, guild_id, giveaway_id, *, claim_token):
            item = await self.giveaway(guild_id, giveaway_id)
            if item is not None:
                item.announcement_claim_token = claim_token
            return item
        async def renew_giveaway_announcement_claim(self, guild_id, giveaway_id, *, claim_token):
            return True
        async def release_giveaway_announcement_claim(self, guild_id, giveaway_id, *, claim_token):
            return True
        async def due_giveaways(self, *, after=None, limit=50):
            return giveaways if after is None else []
        async def giveaway(self, guild_id, giveaway_id):
            return next(item for item in giveaways if item.id == giveaway_id)
        async def mark_giveaway_announced(self, guild_id, giveaway_id, *, expected_winners, claim_token=None):
            calls["announced"].append(giveaway_id)
            return True

    class Session:
        async def __aenter__(self): return self
        async def __aexit__(self, *args): return False
    class Database:
        def session(self): return Session()

    class Message:
        def __init__(self):
            self.embeds = [discord.Embed(title="Giveaway")]
            self.reactions = []
        async def edit(self, *, embed): self.embed = embed

    message = Message()
    class Channel:
        async def fetch_message(self, message_id): return message
        async def history(self, *, limit):
            if False: yield None
        async def send(self, content, *, allowed_mentions): calls["sent"] += 1

    channel = Channel()
    async def fetch_channel(channel_id):
        calls["fetches"].append(channel_id)
        if channel_id == 201:
            raise discord.HTTPException(
                SimpleNamespace(status=503, reason="temporary"), "temporary fetch failure"
            )
        return channel

    bot = SimpleNamespace(
        wait_until_ready=AsyncMock(), is_closed=lambda: False, database=Database(),
        user=SimpleNamespace(id=999), get_guild=lambda guild_id: None,
        get_channel=lambda channel_id: None, fetch_channel=AsyncMock(side_effect=fetch_channel),
    )

    async def stop_after_second(seconds):
        if calls["announced"]:
            raise asyncio.CancelledError

    monkeypatch.setattr("calypsa.bot.CommunityWorkflowService", Service)
    monkeypatch.setattr("calypsa.bot.discord.TextChannel", Channel)
    monkeypatch.setattr("calypsa.bot.asyncio.sleep", stop_after_second)
    with pytest.raises(asyncio.CancelledError):
        await CalypsaBot._community_giveaway_loop(bot)

    assert calls["fetches"] == [201, 202]
    assert calls["announced"] == [92]
    assert calls["sent"] == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("failure_stage", ["allowlist", "delete", "incident", "alert"])
async def test_honeypot_failures_after_channel_match_still_block_command_dispatch(
    monkeypatch, failure_stage,
):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from calypsa.bot import CalypsaBot
    from calypsa.security_monitor import SecurityEventTracker

    class Session:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

    class Database:
        def session(self):
            return Session()

    incident = SimpleNamespace(id=1)

    class Service:
        def __init__(self, session):
            pass

        async def get_settings(self, guild_id):
            return SimpleNamespace(honeypot_channel_id=99102)

        async def is_allowlisted(self, guild_id, user_id):
            if failure_stage == "allowlist":
                raise RuntimeError("allowlist store unavailable")
            return False

        async def record_incident(self, *args, **kwargs):
            if failure_stage == "incident":
                raise RuntimeError("incident store unavailable")
            return incident, None

    async def send_alert(*args):
        if failure_stage == "alert":
            raise RuntimeError("alert delivery failed")

    monkeypatch.setattr("calypsa.bot.SecurityService", Service)
    monkeypatch.setattr("calypsa.bot.SECURITY_TRACKER", SecurityEventTracker())
    alert = AsyncMock(side_effect=send_alert)
    monkeypatch.setattr("calypsa.bot.send_security_alert", alert)
    async def delete_message_contract(*, delay=None):
        return None

    delete_message = AsyncMock(
        spec=delete_message_contract,
        side_effect=RuntimeError("delete failed") if failure_stage == "delete" else None,
    )
    message = SimpleNamespace(
        id=99103,
        guild=SimpleNamespace(id=99101, owner_id=99104),
        author=SimpleNamespace(id=99105, bot=False),
        channel=SimpleNamespace(id=99102),
        delete=delete_message,
    )
    bot = SimpleNamespace(database=Database())

    handled = await CalypsaBot._security_honeypot_message(bot, message)

    assert handled is True
    if failure_stage == "allowlist":
        delete_message.assert_not_awaited()
    else:
        delete_message.assert_awaited_once_with()
    if failure_stage == "alert":
        alert.assert_awaited_once_with(message.guild, None, incident)
    else:
        alert.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("bypass", ["owner", "allowlisted"])
async def test_honeypot_owner_and_allowlist_bypasses_remain_unchanged(monkeypatch, bypass):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from calypsa.bot import CalypsaBot
    from calypsa.security_monitor import SecurityEventTracker

    class Session:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

    class Database:
        def session(self):
            return Session()

    allowlist = AsyncMock(return_value=bypass == "allowlisted")

    class Service:
        def __init__(self, session):
            pass

        async def get_settings(self, guild_id):
            return SimpleNamespace(honeypot_channel_id=99112)

        async def is_allowlisted(self, guild_id, user_id):
            return await allowlist(guild_id, user_id)

    monkeypatch.setattr("calypsa.bot.SecurityService", Service)
    monkeypatch.setattr("calypsa.bot.SECURITY_TRACKER", SecurityEventTracker())
    message = SimpleNamespace(
        id=99113,
        guild=SimpleNamespace(id=99111, owner_id=99114 if bypass == "owner" else 1),
        author=SimpleNamespace(id=99114, bot=False),
        channel=SimpleNamespace(id=99112),
        delete=AsyncMock(),
    )
    bot = SimpleNamespace(database=Database())

    assert await CalypsaBot._security_honeypot_message(bot, message) is False
    message.delete.assert_not_awaited()
    if bypass == "owner":
        allowlist.assert_not_awaited()
    else:
        allowlist.assert_awaited_once_with(99111, 99114)



@pytest.mark.asyncio
async def test_honeypot_cooldown_deletes_every_message_but_records_one_incident(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from calypsa.bot import CalypsaBot

    class Session:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

    class Database:
        def session(self):
            return Session()

    incident = SimpleNamespace(id=1)
    calls = {"incidents": 0}

    class Service:
        def __init__(self, session):
            pass

        async def get_settings(self, guild_id):
            return SimpleNamespace(honeypot_channel_id=99202)

        async def is_allowlisted(self, guild_id, user_id):
            return False

        async def record_incident(self, *args, **kwargs):
            calls["incidents"] += 1
            return incident, None

    send_alert = AsyncMock()
    monkeypatch.setattr("calypsa.bot.SecurityService", Service)
    monkeypatch.setattr("calypsa.bot.send_security_alert", send_alert)

    guild = SimpleNamespace(id=99201, owner_id=99200)
    bot = SimpleNamespace(database=Database())

    async def delete_message_contract(*, delay=None):
        return None

    messages = [
        SimpleNamespace(
            id=99203 + index,
            guild=guild,
            author=SimpleNamespace(id=99300 + index, bot=False),
            channel=SimpleNamespace(id=99202),
            delete=AsyncMock(spec=delete_message_contract),
        )
        for index in range(2)
    ]

    results = [
        await CalypsaBot._security_honeypot_message(bot, message)
        for message in messages
    ]

    assert results == [True, True]
    for message in messages:
        message.delete.assert_awaited_once()
    assert calls["incidents"] == 1
    send_alert.assert_awaited_once_with(guild, None, incident)


@pytest.mark.asyncio
async def test_on_message_skips_automod_afk_and_commands_for_handled_honeypot_message():
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from calypsa.bot import CalypsaBot

    message = SimpleNamespace(
        guild=SimpleNamespace(id=99401),
        author=SimpleNamespace(bot=False),
    )
    bot = SimpleNamespace(
        _security_honeypot_message=AsyncMock(return_value=True),
        _automod_message=AsyncMock(return_value=False),
        _handle_afk_message=AsyncMock(),
        process_commands=AsyncMock(),
    )

    await CalypsaBot.on_message(bot, message)

    bot._security_honeypot_message.assert_awaited_once_with(message)
    bot._automod_message.assert_not_awaited()
    bot._handle_afk_message.assert_not_awaited()
    bot.process_commands.assert_not_awaited()


@pytest.mark.parametrize(
    "command",
    [lockdown_command, massban_command, status_command, voice_test_command, _automod_require_manage],
)
def test_database_bound_slash_commands_defer_before_database_access(command) -> None:
    callback = getattr(command, "callback", command)
    source = inspect.getsource(callback)
    assert source.index("interaction.response.defer") < source.index("client.database.session")


def _walk_application_group(group):
    for command in group.commands:
        yield command
        if isinstance(command, app_commands.Group):
            yield from _walk_application_group(command)


def test_registered_database_bound_slash_commands_ack_before_database_access() -> None:
    commands = []
    for value in vars(bot_module).values():
        if isinstance(value, app_commands.Group):
            commands.extend(_walk_application_group(value))
        elif isinstance(value, app_commands.Command):
            commands.append(value)

    checked_callbacks = set()
    checked = 0
    for command in commands:
        callback = command.callback
        if id(callback) in checked_callbacks:
            continue
        checked_callbacks.add(id(callback))
        source = inspect.getsource(callback)
        database_access = source.find("database.session(")
        if database_access < 0:
            continue
        acknowledgement = source.find("interaction.response.defer")
        assert 0 <= acknowledgement < database_access, (
            f"/{command.qualified_name} must defer before opening a database session"
        )
        checked += 1

    assert checked >= 20, "The guard must inspect the registered database-backed command surface"


@pytest.mark.asyncio
async def test_massban_confirmation_is_one_shot_across_concurrent_confirm_and_cancel(
    monkeypatch,
) -> None:
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from calypsa.massban_approvals import MassbanApprovalService

    started = asyncio.Event()
    release = asyncio.Event()
    create_calls = []

    async def create_request(self, **kwargs):
        create_calls.append(kwargs)
        started.set()
        await release.wait()
        return SimpleNamespace(id=321)

    monkeypatch.setattr(MassbanApprovalService, "create_request", create_request)

    class Session:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def commit(self):
            return None

    class Database:
        def session(self):
            return Session()

    actor = SimpleNamespace(id=1001)
    guild = SimpleNamespace(id=2002, owner_id=9999)
    bot = SimpleNamespace(database=Database())
    view = MassbanConfirmView(bot, guild, actor, [SimpleNamespace(id=3003)], "test reason")

    def make_interaction():
        return SimpleNamespace(
            user=actor,
            response=SimpleNamespace(send_message=AsyncMock(), defer=AsyncMock()),
            followup=SimpleNamespace(send=AsyncMock()),
        )

    first, duplicate, cancel = (make_interaction() for _ in range(3))
    first_task = asyncio.create_task(view.confirm.callback(first))
    await asyncio.wait_for(started.wait(), timeout=1)

    await view.confirm.callback(duplicate)
    await view.cancel.callback(cancel)

    denial = "This massban confirmation is already being processed."
    duplicate.response.send_message.assert_awaited_once_with(denial, ephemeral=True)
    cancel.response.send_message.assert_awaited_once_with(denial, ephemeral=True)
    assert len(create_calls) == 1

    release.set()
    await asyncio.wait_for(first_task, timeout=1)
    first.response.defer.assert_awaited_once_with(ephemeral=True)
    first.followup.send.assert_awaited_once()
    assert len(create_calls) == 1


@pytest.mark.asyncio
async def test_massban_cancel_claim_prevents_later_confirmation() -> None:
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    actor = SimpleNamespace(id=1001)
    view = MassbanConfirmView(
        SimpleNamespace(database=object()),
        SimpleNamespace(id=2002, owner_id=9999),
        actor,
        [SimpleNamespace(id=3003)],
        "test reason",
    )

    def make_interaction():
        return SimpleNamespace(
            user=actor,
            response=SimpleNamespace(send_message=AsyncMock(), edit_message=AsyncMock()),
        )

    cancel, confirm = make_interaction(), make_interaction()
    await view.cancel.callback(cancel)
    await view.confirm.callback(confirm)

    cancel.response.edit_message.assert_awaited_once()
    confirm.response.send_message.assert_awaited_once_with(
        "This massban confirmation is already being processed.", ephemeral=True
    )


@pytest.mark.asyncio
async def test_direct_massban_confirmation_is_one_shot_during_execution(monkeypatch) -> None:
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from calypsa.rbac import RBACService

    started = asyncio.Event()
    release = asyncio.Event()
    execution_calls = []

    async def execute(*args, **kwargs):
        execution_calls.append(kwargs)
        started.set()
        await release.wait()
        return [{"target_id": 3003, "status": "completed", "case_number": 1}]

    monkeypatch.setattr("calypsa.bot.execute_massban_without_approval", execute)

    class Session:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

    class Database:
        def session(self):
            return Session()

    async def allowed(self, subject, permissions):
        return {
            permission: SimpleNamespace(allowed=True)
            for permission in permissions
        }

    monkeypatch.setattr(RBACService, "check_many", allowed)

    actor = SimpleNamespace(id=1001)
    guild = SimpleNamespace(id=2002, owner_id=9999)
    view = MassbanConfirmView(
        SimpleNamespace(database=Database()), guild, actor,
        [SimpleNamespace(id=3003)], "test reason", bypass_approval=True,
    )

    def make_interaction():
        return SimpleNamespace(
            user=actor,
            response=SimpleNamespace(send_message=AsyncMock(), defer=AsyncMock()),
            followup=SimpleNamespace(send=AsyncMock()),
        )

    first, duplicate = make_interaction(), make_interaction()
    first_task = asyncio.create_task(view.confirm.callback(first))
    await asyncio.wait_for(started.wait(), timeout=1)
    await view.confirm.callback(duplicate)

    duplicate.response.send_message.assert_awaited_once_with(
        "This massban confirmation is already being processed.", ephemeral=True
    )
    assert len(execution_calls) == 1

    release.set()
    await asyncio.wait_for(first_task, timeout=1)
    first.followup.send.assert_awaited_once()




@pytest.mark.asyncio
async def test_massban_confirmation_timeout_marks_message_expired_and_disables_controls() -> None:
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    actor = SimpleNamespace(id=1001)
    view = MassbanConfirmView(
        SimpleNamespace(database=object()),
        SimpleNamespace(id=2002, owner_id=9999),
        actor,
        [SimpleNamespace(id=3003)],
        "test reason",
    )
    message = SimpleNamespace(edit=AsyncMock())
    view.message = message

    await view.on_timeout()

    message.edit.assert_awaited_once_with(
        content="Massban confirmation expired. No bans were executed.",
        view=view,
    )
    assert view._processing is True
    assert all(child.disabled for child in view.children)


@pytest.mark.asyncio
async def test_massban_confirmation_timeout_does_not_interrupt_in_flight_action() -> None:
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    actor = SimpleNamespace(id=1001)
    view = MassbanConfirmView(
        SimpleNamespace(database=object()),
        SimpleNamespace(id=2002, owner_id=9999),
        actor,
        [SimpleNamespace(id=3003)],
        "test reason",
    )
    message = SimpleNamespace(edit=AsyncMock())
    view.message = message
    view._processing = True

    await view.on_timeout()

    message.edit.assert_not_awaited()
    assert view._processing is True


def test_massban_command_stores_the_ephemeral_confirmation_message() -> None:
    callback = getattr(massban_command, "callback", massban_command)
    source = inspect.getsource(callback)
    assert "wait=True" in source
    assert "view.message = confirmation_message" in source



@pytest.mark.asyncio
async def test_direct_massban_confirmation_reports_expected_authorization_rejection(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from calypsa.massban_approvals import MassbanApprovalError
    from calypsa.rbac import RBACService

    message = "Direct massban requires Calypsa permissions: moderation.ban."

    async def reject(*args, **kwargs):
        raise MassbanApprovalError(message)

    async def allowed(self, subject, permissions):
        return {
            permission: SimpleNamespace(allowed=True)
            for permission in permissions
        }

    monkeypatch.setattr("calypsa.bot.execute_massban_without_approval", reject)
    monkeypatch.setattr(RBACService, "check_many", allowed)

    class Session:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

    class Database:
        def session(self):
            return Session()

    actor = SimpleNamespace(id=1001)
    guild = SimpleNamespace(id=2002, owner_id=9999)
    view = MassbanConfirmView(
        SimpleNamespace(database=Database()), guild, actor,
        [SimpleNamespace(id=3003)], "test reason", bypass_approval=True,
    )
    interaction = SimpleNamespace(
        user=actor,
        response=SimpleNamespace(send_message=AsyncMock(), defer=AsyncMock()),
        followup=SimpleNamespace(send=AsyncMock()),
    )

    await view.confirm.callback(interaction)

    interaction.followup.send.assert_awaited_once_with(
        f"Direct massban rejected: {message}", ephemeral=True,
    )


@pytest.mark.asyncio
async def test_prefix_direct_massban_reports_expected_authorization_rejection(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from calypsa.massban_approvals import MassbanApprovalError
    from calypsa.prefix_commands import PrefixCommands
    from calypsa.rbac import RBACService

    message = "Direct massban requires Discord Ban Members permission."

    async def reject(*args, **kwargs):
        raise MassbanApprovalError(message)

    async def allowed(self, subject, permissions):
        return {
            permission: SimpleNamespace(allowed=True)
            for permission in permissions
        }

    class Session:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

    class Database:
        def session(self):
            return Session()

    actor = SimpleNamespace(id=42, guild=SimpleNamespace(id=100))
    target = SimpleNamespace(id=11, guild=SimpleNamespace(id=100))
    guild = SimpleNamespace(
        id=100, owner_id=500,
        get_member=lambda member_id: target if member_id == 11 else None,
    )
    database = Database()
    command_set = PrefixCommands(SimpleNamespace(database=database))
    monkeypatch.setattr(
        command_set, "_database",
        lambda ctx: (database, guild, actor),
    )
    async def allow_massban(*args, **kwargs):
        return True
    monkeypatch.setattr(command_set, "_allowed", allow_massban)
    monkeypatch.setattr(RBACService, "check_many", allowed)
    monkeypatch.setattr(
        "calypsa.prefix_commands.execute_massban_without_approval", reject,
    )
    ctx = SimpleNamespace(reply=AsyncMock())

    callback = command_set.massban_prefix.callback
    await callback(command_set, ctx, "11", "CONFIRM", reason="test reason")

    ctx.reply.assert_awaited_once_with(
        f"Direct massban rejected: {message}", mention_author=False,
    )


@pytest.mark.asyncio
async def test_prefix_massban_routes_bypass_grant_to_direct_executor(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from calypsa.prefix_commands import PrefixCommands
    from calypsa.rbac import RBACService

    checked_permissions = []
    executions = []

    async def allowed(self, subject, permissions):
        checked_permissions.append(tuple(permissions))
        return {
            permission: SimpleNamespace(allowed=True)
            for permission in permissions
        }

    async def direct_execute(database, *, guild, actor, targets, reason):
        executions.append((guild.id, actor.id, [item.id for item in targets], reason))
        return [{"target_id": 11, "status": "completed", "case_number": 1211}]

    class Session:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

    class Database:
        def session(self):
            return Session()

    actor = SimpleNamespace(id=42, guild=SimpleNamespace(id=100))
    target = SimpleNamespace(id=11, guild=SimpleNamespace(id=100))
    guild = SimpleNamespace(
        id=100, owner_id=500,
        get_member=lambda member_id: target if member_id == 11 else None,
    )
    database = Database()
    cog = PrefixCommands(SimpleNamespace(database=database))
    monkeypatch.setattr(cog, "_database", lambda ctx: (database, guild, actor))

    async def massban_allowed(*args, **kwargs):
        return True

    monkeypatch.setattr(cog, "_allowed", massban_allowed)
    monkeypatch.setattr(RBACService, "check_many", allowed)
    monkeypatch.setattr(
        "calypsa.prefix_commands.execute_massban_without_approval",
        direct_execute,
    )
    ctx = SimpleNamespace(reply=AsyncMock())

    await cog.massban_prefix.callback(
        cog, ctx, "11", "CONFIRM", reason="Authorized direct bypass",
    )

    assert checked_permissions == [(
        "moderation.massban",
        "moderation.massban.bypass_approval",
        "moderation.ban",
    )]
    assert executions == [(100, 42, [11], "Authorized direct bypass")]
    ctx.reply.assert_awaited_once()
    assert "Direct massban finished: **1/1** succeeded" in ctx.reply.await_args.args[0]



@pytest.mark.asyncio
async def test_direct_massban_confirmation_rechecks_all_three_rbac_grants(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from calypsa.rbac import RBACService

    checked = []
    executor = AsyncMock()

    async def permission_check(self, subject, permissions):
        checked.append(tuple(permissions))
        return {
            permission: SimpleNamespace(allowed=permission != "moderation.ban")
            for permission in permissions
        }

    monkeypatch.setattr(RBACService, "check_many", permission_check)
    monkeypatch.setattr("calypsa.bot.execute_massban_without_approval", executor)

    class Session:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

    class Database:
        def session(self):
            return Session()

    actor = SimpleNamespace(id=42)
    guild = SimpleNamespace(id=100, owner_id=500)
    view = MassbanConfirmView(
        SimpleNamespace(database=Database()), guild, actor,
        [SimpleNamespace(id=11)], "permission revalidation", bypass_approval=True,
    )
    interaction = SimpleNamespace(
        user=actor,
        response=SimpleNamespace(defer=AsyncMock(), send_message=AsyncMock()),
        followup=SimpleNamespace(send=AsyncMock()),
    )

    await view.confirm.callback(interaction)

    assert checked == [(
        "moderation.massban",
        "moderation.massban.bypass_approval",
        "moderation.ban",
    )]
    executor.assert_not_awaited()
    interaction.followup.send.assert_awaited_once_with(
        "Direct massban cancelled: missing Calypsa permission(s): moderation.ban.",
        ephemeral=True,
    )


@pytest.mark.asyncio
async def test_prefix_direct_bypass_requires_moderation_ban_before_execution(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from calypsa.prefix_commands import PrefixCommands
    from calypsa.rbac import RBACService

    checked = []
    direct_executor = AsyncMock()

    async def permission_check(self, subject, permissions):
        checked.append(tuple(permissions))
        return {
            permission: SimpleNamespace(allowed=permission != "moderation.ban")
            for permission in permissions
        }

    class Session:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

    class Database:
        def session(self):
            return Session()

    actor = SimpleNamespace(id=42, guild=SimpleNamespace(id=100))
    target = SimpleNamespace(id=11, guild=SimpleNamespace(id=100))
    guild = SimpleNamespace(
        id=100, owner_id=500,
        get_member=lambda member_id: target if member_id == 11 else None,
    )
    database = Database()
    cog = PrefixCommands(SimpleNamespace(database=database))
    monkeypatch.setattr(cog, "_database", lambda ctx: (database, guild, actor))

    async def massban_allowed(*args, **kwargs):
        return True

    monkeypatch.setattr(cog, "_allowed", massban_allowed)
    monkeypatch.setattr(RBACService, "check_many", permission_check)
    monkeypatch.setattr(
        "calypsa.prefix_commands.execute_massban_without_approval",
        direct_executor,
    )
    ctx = SimpleNamespace(reply=AsyncMock())

    await cog.massban_prefix.callback(
        cog, ctx, "11", "CONFIRM", reason="missing ban grant",
    )

    assert checked == [(
        "moderation.massban",
        "moderation.massban.bypass_approval",
        "moderation.ban",
    )]
    direct_executor.assert_not_awaited()
    ctx.reply.assert_awaited_once_with(
        "Missing Calypsa permission: moderation.ban for direct Massban.",
        mention_author=False,
    )



@pytest.mark.asyncio
async def test_prefix_massban_without_bypass_still_submits_two_person_request(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from calypsa.massban_approvals import MassbanApprovalService
    from calypsa.prefix_commands import PrefixCommands
    from calypsa.rbac import RBACService

    checked = []
    created = []

    async def permission_check(self, subject, permissions):
        checked.append(tuple(permissions))
        return {
            permission: SimpleNamespace(allowed=permission == "moderation.massban")
            for permission in permissions
        }

    async def create_request(
        self, *, guild, actor, guild_id, requester_id, target_user_ids, reason,
    ):
        created.append((guild_id, requester_id, list(target_user_ids), reason))
        return SimpleNamespace(id=77)

    class Session:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def commit(self):
            return None

    class Database:
        def session(self):
            return Session()

    actor = SimpleNamespace(id=42, guild=SimpleNamespace(id=100))
    target = SimpleNamespace(id=11, guild=SimpleNamespace(id=100))
    guild = SimpleNamespace(
        id=100, owner_id=500,
        get_member=lambda member_id: target if member_id == 11 else None,
    )
    database = Database()
    cog = PrefixCommands(SimpleNamespace(database=database))
    monkeypatch.setattr(cog, "_database", lambda ctx: (database, guild, actor))

    async def massban_allowed(*args, **kwargs):
        return True

    monkeypatch.setattr(cog, "_allowed", massban_allowed)
    monkeypatch.setattr(RBACService, "check_many", permission_check)
    monkeypatch.setattr(MassbanApprovalService, "create_request", create_request)
    direct_executor = AsyncMock()
    monkeypatch.setattr(
        "calypsa.prefix_commands.execute_massban_without_approval",
        direct_executor,
    )
    ctx = SimpleNamespace(reply=AsyncMock())

    await cog.massban_prefix.callback(
        cog, ctx, "11", "CONFIRM", reason="Needs independent reviewer",
    )

    assert checked == [(
        "moderation.massban",
        "moderation.massban.bypass_approval",
        "moderation.ban",
    )]
    assert created == [(100, 42, [11], "Needs independent reviewer")]
    direct_executor.assert_not_awaited()
    ctx.reply.assert_awaited_once()
    assert "submitted for independent staff approval" in ctx.reply.await_args.args[0]



@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("permission_values", "expected_bypass"),
    [
        (
            {
                "moderation.massban": True,
                "moderation.massban.bypass_approval": True,
                "moderation.ban": True,
            },
            True,
        ),
        (
            {
                "moderation.massban": True,
                "moderation.massban.bypass_approval": False,
                "moderation.ban": False,
            },
            False,
        ),
    ],
)
async def test_slash_massban_preflight_carries_the_correct_approval_route(
    monkeypatch, permission_values, expected_bypass,
):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from calypsa.bot import massban_command

    permission_batches = []

    class FakeMember:
        def __init__(self, user_id, guild):
            self.id = user_id
            self.guild = guild

        def __str__(self):
            return f"member-{self.id}"

    class Session:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

    class Database:
        def session(self):
            return Session()

    class FakeBot:
        def __init__(self):
            self.database = Database()

    guild = SimpleNamespace(id=100, owner_id=500)
    actor = FakeMember(42, guild)
    target = FakeMember(11, guild)
    guild.get_member = lambda user_id: target if user_id == 11 else None
    monkeypatch.setattr(bot_module.discord, "Member", FakeMember)
    monkeypatch.setattr(bot_module, "CalypsaBot", FakeBot)

    async def check_many(self, subject, permissions):
        permission_batches.append(tuple(permissions))
        return {
            permission: SimpleNamespace(allowed=permission_values[permission])
            for permission in permissions
        }

    monkeypatch.setattr(bot_module.RBACService, "check_many", check_many)

    client = FakeBot()
    message = SimpleNamespace()
    interaction = SimpleNamespace(
        guild=guild,
        user=actor,
        client=client,
        response=SimpleNamespace(defer=AsyncMock(), send_message=AsyncMock()),
        followup=SimpleNamespace(send=AsyncMock(return_value=message)),
    )

    await massban_command.callback(interaction, "11", "Slash route regression")

    assert permission_batches == [(
        "moderation.massban",
        "moderation.massban.bypass_approval",
        "moderation.ban",
    )]
    interaction.response.defer.assert_awaited_once_with(ephemeral=True)
    interaction.followup.send.assert_awaited_once()
    view = interaction.followup.send.await_args.kwargs["view"]
    assert view.bypass_approval is expected_bypass
    assert view.message is message


@pytest.mark.asyncio
async def test_slash_massban_rejects_bypass_without_ban_grant_before_member_lookup(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from calypsa.bot import massban_command

    looked_up = []

    class FakeMember:
        def __init__(self, user_id, guild):
            self.id = user_id
            self.guild = guild

    class Session:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

    class Database:
        def session(self):
            return Session()

    class FakeBot:
        def __init__(self):
            self.database = Database()

    guild = SimpleNamespace(id=100, owner_id=500)
    actor = FakeMember(42, guild)
    guild.get_member = lambda user_id: looked_up.append(user_id)
    monkeypatch.setattr(bot_module.discord, "Member", FakeMember)
    monkeypatch.setattr(bot_module, "CalypsaBot", FakeBot)

    async def check_many(self, subject, permissions):
        return {
            permission: SimpleNamespace(
                allowed=permission != "moderation.ban",
            )
            for permission in permissions
        }

    monkeypatch.setattr(bot_module.RBACService, "check_many", check_many)

    interaction = SimpleNamespace(
        guild=guild,
        user=actor,
        client=FakeBot(),
        response=SimpleNamespace(defer=AsyncMock(), send_message=AsyncMock()),
        followup=SimpleNamespace(send=AsyncMock()),
    )

    await massban_command.callback(interaction, "11", "Missing ban grant")

    assert looked_up == []
    interaction.response.defer.assert_awaited_once_with(ephemeral=True)
    interaction.followup.send.assert_awaited_once_with(
        "Missing Calypsa permission: moderation.ban for direct Massban.",
        ephemeral=True,
    )


def test_permission_catalog_slash_command_browses_the_complete_catalog():
    from calypsa.bot import permission_catalog_command
    from calypsa.rbac import RBAC_PERMISSION_CATALOG

    assert permission_catalog_command.name == "permission-catalog"
    assert len(RBAC_PERMISSION_CATALOG) == 40


def test_slash_lockdown_exposes_global_modes_without_confirmation():
    from calypsa.bot import lockdown_command

    assert lockdown_command.description
    assert [parameter.name for parameter in lockdown_command.parameters] == ["mode", "seconds"]
    assert lockdown_command._params["mode"].default == "full"
    assert "no confirmation prompt" in lockdown_command.description.casefold()
    mode_description = str(lockdown_command._params["mode"].description).casefold()
    assert "restores saved locks and slowmode" in mode_description
    source = inspect.getsource(lockdown_command.callback)
    assert 'if mode == "slow":' in source
    assert 'if mode == "disable":' in source
    assert 'mode: Literal["full", "slow", "disable"]' in source


def test_slash_lockdown_uses_per_channel_permission_checks_like_prefix():
    from calypsa.bot import lockdown_command
    from calypsa.prefix_commands import PrefixCommands

    source = inspect.getsource(lockdown_command.callback)
    assert "actor.guild_permissions.manage_channels" not in source
    assert "bot_member.guild_permissions.manage_channels" not in source
    assert "ChannelManagementService(session).lock" in source
    assert "ChannelManagementService(session).lockdown_slowmode" in source
    assert "service.unlock_all(" in source
    assert "restore_lockdown_slowmodes(" in source

    # Prefix and slash both leave Discord permission checks to the shared
    # channel-management service for each affected channel.
    prefix_source = inspect.getsource(PrefixCommands._lockdown)
    assert "guild_permissions.manage_channels" not in prefix_source
    assert "ChannelManagementService(session).lock" in prefix_source
    assert "ChannelManagementService(session).lockdown_slowmode" in prefix_source
    assert "service.unlock_all(" in prefix_source


def test_unlock_all_uses_shared_per_channel_discord_permission_checks():
    from calypsa.bot import unlock_all_command

    source = inspect.getsource(unlock_all_command.callback)
    assert "actor.guild_permissions.manage_channels" not in source
    assert "ChannelManagementService(session).unlock_all" in source


def test_reaction_role_handlers_revalidate_live_role_permissions():
    component_source = inspect.getsource(
        bot_module.CalypsaBot._handle_reaction_role_component,
    )
    reaction_source = inspect.getsource(
        bot_module.CalypsaBot._handle_reaction_role,
    )

    assert "has_blocked_self_assignment_permissions" in component_source
    assert "blocked_additions" in component_source
    assert "has_blocked_self_assignment_permissions" in reaction_source
    # Removing an existing role remains available even if its permissions
    # were elevated after the self-service mapping was published.
    assert "(add and has_blocked_self_assignment_permissions" in reaction_source


def test_reaction_role_handlers_bind_persisted_mappings_to_invocation_channel():
    component_source = inspect.getsource(
        bot_module.CalypsaBot._handle_reaction_role_component,
    )
    reaction_source = inspect.getsource(
        bot_module.CalypsaBot._handle_reaction_role,
    )

    # A message ID is globally unique, but the persisted mapping's channel
    # association must still match the actual Discord interaction/event.
    assert "interaction.channel_id is None" in component_source
    assert "ReactionRole.channel_id == interaction.channel_id" in component_source
    assert "mapping.channel_id != payload.channel_id" in reaction_source
    assert "ReactionRole.channel_id == payload.channel_id" in reaction_source


def test_reaction_role_component_and_reaction_paths_share_one_selection_lock():
    bot = object.__new__(bot_module.CalypsaBot)
    bot._reaction_role_locks = {}
    bot._reaction_role_lock_users = {}

    first = bot._reaction_role_selection_lock(1, 2, 3)
    same_actor_and_panel = bot._reaction_role_selection_lock(1, 2, 3)
    other_actor = bot._reaction_role_selection_lock(1, 2, 4)
    other_panel = bot._reaction_role_selection_lock(1, 9, 3)

    assert first is same_actor_and_panel
    assert first is not other_actor
    assert first is not other_panel


def test_reaction_role_handlers_serialize_and_refresh_member_state():
    component_source = inspect.getsource(
        bot_module.CalypsaBot._handle_reaction_role_component,
    )
    reaction_source = inspect.getsource(
        bot_module.CalypsaBot._handle_reaction_role,
    )

    assert "self._reaction_role_selection_guard(guild.id, message_id, member.id)" in component_source
    assert "self._reaction_role_selection_guard(" in reaction_source
    assert component_source.index("async with self._reaction_role_selection_guard(") < component_source.rindex(
        "member = await guild.fetch_member(member.id)"
    )
    assert reaction_source.index("async with self._reaction_role_selection_guard(") < reaction_source.rindex(
        "member = await guild.fetch_member(payload.user_id)"
    )
    assert "The queued interaction may carry a stale member snapshot." in component_source


def test_reaction_role_handlers_revalidate_persisted_panels_after_locking():
    component_source = inspect.getsource(
        bot_module.CalypsaBot._handle_reaction_role_component,
    )
    reaction_source = inspect.getsource(
        bot_module.CalypsaBot._handle_reaction_role,
    )

    # A queued click/reaction must not use a mapping deleted while it waited.
    assert component_source.index("async with self._reaction_role_selection_guard(") < component_source.index(
        "select(ReactionRole)"
    )
    assert reaction_source.index("async with self._reaction_role_selection_guard(") < reaction_source.index(
        "find_reaction_role("
    )
    assert "requested_ids.issubset(configured_ids)" in component_source
    assert "mapping.channel_id != payload.channel_id" in reaction_source


@pytest.mark.asyncio
async def test_reaction_role_selection_guard_keeps_waiters_on_the_same_lock_and_cleans_up():
    bot = object.__new__(bot_module.CalypsaBot)
    bot._reaction_role_locks = {}
    bot._reaction_role_lock_users = {}
    key = (1, 2, 3)
    first_entered = asyncio.Event()
    release_first = asyncio.Event()
    later_entered = asyncio.Event()

    async def hold_first():
        async with bot._reaction_role_selection_guard(*key):
            first_entered.set()
            await release_first.wait()

    async def wait_for_same_panel():
        async with bot._reaction_role_selection_guard(*key):
            later_entered.set()

    first = asyncio.create_task(hold_first())
    await first_entered.wait()
    original_lock = bot._reaction_role_locks[key]

    cancelled_waiter = asyncio.create_task(wait_for_same_panel())
    await asyncio.sleep(0)
    assert bot._reaction_role_locks[key] is original_lock
    assert bot._reaction_role_lock_users[key] == 2

    cancelled_waiter.cancel()
    with pytest.raises(asyncio.CancelledError):
        await cancelled_waiter
    assert bot._reaction_role_locks[key] is original_lock
    assert bot._reaction_role_lock_users[key] == 1

    next_waiter = asyncio.create_task(wait_for_same_panel())
    await asyncio.sleep(0)
    assert bot._reaction_role_locks[key] is original_lock
    assert bot._reaction_role_lock_users[key] == 2

    release_first.set()
    await asyncio.wait_for(asyncio.gather(first, next_waiter), timeout=2)
    assert later_entered.is_set()
    assert key not in bot._reaction_role_locks
    assert key not in bot._reaction_role_lock_users


@pytest.mark.asyncio
async def test_component_interaction_fails_closed_when_panel_is_deleted():
    from contextlib import asynccontextmanager
    from types import SimpleNamespace

    class EmptyResult:
        def all(self):
            return []

    class EmptySession:
        def get_bind(self):
            from types import SimpleNamespace
            return SimpleNamespace(dialect=SimpleNamespace(name="sqlite"))

        async def scalars(self, _statement):
            return EmptyResult()

    class FakeDatabase:
        @asynccontextmanager
        async def session(self):
            yield EmptySession()

    class FakeResponse:
        async def defer(self, **_kwargs):
            return None

    class FakeFollowup:
        def __init__(self):
            self.messages = []

        async def send(self, message, **_kwargs):
            self.messages.append(message)

    class FakeGuild:
        id = 123

        async def fetch_member(self, _user_id):
            raise AssertionError("A deleted panel must be rejected before member role processing.")

    bot = object.__new__(bot_module.CalypsaBot)
    bot.database = FakeDatabase()
    bot._reaction_role_locks = {}
    followup = FakeFollowup()
    interaction = SimpleNamespace(
        guild=FakeGuild(),
        message=SimpleNamespace(id=456),
        user=SimpleNamespace(id=789, bot=False),
        channel_id=321,
        data={"custom_id": "calypsa_rr_button:unique:999"},
        response=FakeResponse(),
        followup=followup,
    )

    await bot._handle_reaction_role_component(interaction)

    assert followup.messages == ["This role panel is no longer configured."]


def test_role_panel_handlers_hold_shared_database_lock_through_mutation():
    component_source = inspect.getsource(
        bot_module.CalypsaBot._handle_reaction_role_component,
    )
    reaction_source = inspect.getsource(
        bot_module.CalypsaBot._handle_reaction_role,
    )

    for source in (component_source, reaction_source):
        lock_start = source.index("async with reaction_role_panel_access_lock(")
        mutation = source.index("member.edit(", lock_start)
        unlock_scope_end = source.find("except (discord.", lock_start)
        assert "shared=True" in source[lock_start:mutation]
        assert "session=panel_session" in source
        assert mutation < unlock_scope_end


def test_self_service_role_panel_mutations_use_one_bulk_member_edit():
    component_source = inspect.getsource(
        bot_module.CalypsaBot._handle_reaction_role_component,
    )
    reaction_source = inspect.getsource(
        bot_module.CalypsaBot._handle_reaction_role,
    )

    for source in (component_source, reaction_source):
        assert "await member.edit(" in source
        assert "await member.add_roles(" not in source
        assert "await member.remove_roles(" not in source

    assert "updated_role_ids = (owned_ids | to_add) - to_remove" in component_source
    assert "target_role_ids.difference_update(removable_ids)" in reaction_source
    # discord.py's Member.roles includes @everyone, but it must not be
    # submitted as an explicit role in the Discord member PATCH.
    assert "if role_id != guild.default_role.id" in component_source
    assert "if role_id != guild.default_role.id" in reaction_source
    assert 'status = "Role removed." if target_id in owned_ids else "Role added."' in component_source


def test_server_wide_lockdown_uses_its_own_permission_for_underlying_channel_operations():
    source = inspect.getsource(bot_module.lockdown_command.callback)
    assert '"channels.lockdown"' in source
    assert 'for permission in ("channels.lockdown", "channels.lock")' not in source
    assert ".lockdown_slowmode(" in source
    assert "is_slowmode_channel" in source
    assert "unlock_all(" in source and "interaction.guild, actor" in source
    assert "restore_lockdown_slowmodes(" in source
    assert "0 restores pre-lockdown values" in source
    prefix_source = inspect.getsource(bot_module.PrefixCommands._lockdown)
    worker_source = inspect.getsource(bot_module.ScheduledJobWorker._execute_channel_action)
    assert ".lockdown_slowmode(" in prefix_source
    assert "restore_lockdown_slowmodes(" in prefix_source
    assert ".lockdown_slowmode(" in worker_source
    assert "restore_lockdown_slowmodes(" in worker_source

@pytest.mark.parametrize(
    ("outcome_type", "expected_phrase"),
    [
        ("denied", "Action denied"),
        ("unknown", "outcome is unknown"),
        ("partial", "partially completed"),
    ],
)
@pytest.mark.asyncio
async def test_prefix_moderation_reports_unknown_and_partial_outcomes(monkeypatch, outcome_type, expected_phrase):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from calypsa.moderation import ModerationError, ModerationOutcomeUnknown, ModerationPartialOutcome
    from calypsa.prefix_commands import PrefixCommands

    class Member:
        id = 4401

    monkeypatch.setattr("calypsa.prefix_commands.discord.Member", Member)

    class Session:
        async def __aenter__(self): return self
        async def __aexit__(self, *args): return False

    class Database:
        def session(self): return Session()

    error_type = ModerationError if outcome_type == "denied" else (ModerationOutcomeUnknown if outcome_type == "unknown" else ModerationPartialOutcome)
    async def fail_execute(self, *args, **kwargs):
        raise error_type("Case #4402 needs manual Discord-state inspection.")

    monkeypatch.setattr("calypsa.prefix_commands.ModerationService.execute", fail_execute)
    actor, target = Member(), Member()
    guild = SimpleNamespace(id=4400, owner_id=actor.id)
    ctx = SimpleNamespace(guild=guild, author=actor, reply=AsyncMock())
    cog = PrefixCommands(SimpleNamespace(database=Database()))

    await cog._moderate(ctx, target, "softban", "test reason")

    ctx.reply.assert_awaited_once()
    message = ctx.reply.await_args.args[0]
    assert expected_phrase in message
    assert "Case #4402" in message
    assert ("Action denied" in message) is (outcome_type == "denied")


@pytest.mark.parametrize(
    ("outcome_type", "expected_phrase"),
    [
        ("denied", "Moderation blocked"),
        ("unknown", "outcome is unknown"),
        ("partial", "partially completed"),
    ],
)
@pytest.mark.asyncio
async def test_slash_moderation_reports_unknown_and_partial_outcomes(monkeypatch, outcome_type, expected_phrase):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from calypsa import bot as bot_module
    from calypsa.moderation import ModerationError, ModerationOutcomeUnknown, ModerationPartialOutcome

    class Member:
        id = 5501

    class Session:
        async def __aenter__(self): return self
        async def __aexit__(self, *args): return False

    class Database:
        def session(self): return Session()

    class FakeBot:
        def __init__(self): self.database = Database()

    monkeypatch.setattr(bot_module.discord, "Member", Member)
    monkeypatch.setattr(bot_module, "CalypsaBot", FakeBot)
    error_type = ModerationError if outcome_type == "denied" else (ModerationOutcomeUnknown if outcome_type == "unknown" else ModerationPartialOutcome)
    async def fail_execute(self, *args, **kwargs):
        raise error_type("Case #5502 needs manual Discord-state inspection.")

    monkeypatch.setattr(bot_module.ModerationService, "execute", fail_execute)
    actor, target = Member(), Member()
    guild = SimpleNamespace(id=5500, owner_id=actor.id)
    interaction = SimpleNamespace(
        guild=guild, user=actor, client=FakeBot(),
        response=SimpleNamespace(defer=AsyncMock()),
        followup=SimpleNamespace(send=AsyncMock()),
    )

    await bot_module._moderation_command(interaction, target, "softban", "test reason")

    interaction.response.defer.assert_awaited_once_with(ephemeral=True)
    interaction.followup.send.assert_awaited_once()
    message = interaction.followup.send.await_args.args[0]
    assert expected_phrase in message
    assert "Case #5502" in message
    assert ("Moderation blocked" in message) is (outcome_type == "denied")

def test_prefix_and_slash_legacy_reaction_commands_preflight_panel_conflicts():
    import ast
    from calypsa.prefix_commands import PrefixCommands
    import calypsa.command_parity as parity_module

    prefix_module = inspect.getmodule(PrefixCommands)
    assert prefix_module is not None
    prefix_module_source = inspect.getsource(prefix_module)
    prefix_tree = ast.parse(prefix_module_source)
    prefix_node = next(
        node for node in ast.walk(prefix_tree)
        if isinstance(node, ast.AsyncFunctionDef) and node.name == "roles_reaction_add_prefix"
    )
    prefix_source = "\\n".join(
        prefix_module_source.splitlines()[prefix_node.lineno - 1:prefix_node.end_lineno]
    )

    slash_module_source = inspect.getsource(parity_module)
    slash_tree = ast.parse(slash_module_source)
    slash_node = next(
        node for node in ast.walk(slash_tree)
        if isinstance(node, ast.AsyncFunctionDef) and node.name == "roles_reaction_add"
    )
    slash_source = "\\n".join(
        slash_module_source.splitlines()[slash_node.lineno - 1:slash_node.end_lineno]
    )

    for source in (prefix_source, slash_source):
        assert "validate_legacy_reaction_target" in source
        assert source.index("validate_legacy_reaction_target") < source.index("message.add_reaction")


def test_bot_enables_invite_gateway_intent():
    from calypsa.bot import CalypsaBot
    from calypsa.config import Settings

    bot = CalypsaBot(Settings(discord_token="test-token"))
    assert bot.intents.guilds is True
    assert bot.intents.members is True
    assert bot.intents.invites is True


@pytest.mark.asyncio
async def test_invite_fetch_failure_does_not_escape_member_attribution_or_snapshot_sync(monkeypatch):
    from datetime import UTC, datetime
    from types import SimpleNamespace
    from calypsa.bot import CalypsaBot
    from calypsa.config import Settings

    bot = CalypsaBot(Settings(discord_token="test-token"))

    class Database:
        async def dispose(self):
            return None

    bot.database = Database()

    async def fail_invite_fetch(guild):
        raise RuntimeError("transient invite fetch failure")

    monkeypatch.setattr(bot, "_invite_records", fail_invite_fetch)
    guild = SimpleNamespace(id=100)
    member = SimpleNamespace(
        id=200,
        guild=guild,
        created_at=datetime(2026, 1, 1, tzinfo=UTC),
    )

    # Both helpers are best-effort: invite telemetry must never abort the
    # remaining member-join lifecycle or guild-availability processing.
    await bot._record_member_invite(member)
    await bot._sync_guild_invite_snapshots(guild)


def test_prefix_case_notes_recovery_and_schedule_responses_use_real_newlines():
    import ast
    from pathlib import Path

    source = (Path(__file__).parents[1] / "src/calypsa/prefix_commands.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    target_names = {
        "case_notes_prefix",
        "security_recovery_confirm_prefix",
        "schedule_requests_prefix",
    }
    functions = {
        node.name: node
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in target_names
    }
    assert functions.keys() == target_names

    for name, function in functions.items():
        escaped_newlines = [
            node.value
            for node in ast.walk(function)
            if isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and "\\n" in node.value
        ]
        assert not escaped_newlines, f"{name} contains literal backslash-n output: {escaped_newlines!r}"

@pytest.mark.asyncio
async def test_sticky_refresh_deletes_previous_message_with_supported_signature(monkeypatch):
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    import discord
    from calypsa.bot import CalypsaBot

    sticky = SimpleNamespace(
        enabled=True, message_id=7001, last_posted_at=None,
        content="Please read the rules.",
    )

    class Session:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def commit(self):
            return None

    class Database:
        def session(self):
            return Session()

    class Service:
        def __init__(self, session):
            pass

        async def get_sticky(self, guild_id, channel_id):
            return sticky

    monkeypatch.setattr("calypsa.bot.CommunityService", Service)
    old_message = SimpleNamespace(delete=AsyncMock())
    sent_message = SimpleNamespace(id=7002)
    channel = SimpleNamespace(
        id=7003,
        fetch_message=AsyncMock(return_value=old_message),
        send=AsyncMock(return_value=sent_message),
    )
    message = SimpleNamespace(
        id=7004,
        guild=SimpleNamespace(id=7005),
        author=SimpleNamespace(bot=False),
        channel=channel,
    )
    bot = SimpleNamespace(
        database=Database(),
        _sticky_locks=tuple(asyncio.Lock() for _ in range(64)),
    )

    await CalypsaBot._handle_sticky_message(bot, message)

    channel.fetch_message.assert_awaited_once_with(7001)
    old_message.delete.assert_awaited_once_with()
    channel.send.assert_awaited_once()
    assert channel.send.await_args.args == ("Please read the rules.",)
    allowed_mentions = channel.send.await_args.kwargs["allowed_mentions"]
    assert isinstance(allowed_mentions, discord.AllowedMentions)
    assert allowed_mentions.everyone is False
    assert allowed_mentions.users is False
    assert allowed_mentions.roles is False
    assert allowed_mentions.replied_user is False
    assert sticky.message_id == sent_message.id


@pytest.mark.asyncio
async def test_starboard_threshold_cleanup_deletes_message_with_supported_signature(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from calypsa.bot import CalypsaBot

    settings = SimpleNamespace(
        enabled=True, channel_id=7010, emoji="⭐", threshold=5,
    )
    entry = SimpleNamespace(starboard_message_id=7011)
    removed = []

    class Session:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

    class Database:
        def session(self):
            return Session()

    class Service:
        def __init__(self, session):
            pass

        async def get_starboard_settings(self, guild_id):
            return settings

        async def get_starboard_entry(self, guild_id, message_id):
            return entry

        async def remove_starboard_entry(self, guild_id, message_id):
            removed.append((guild_id, message_id))

    monkeypatch.setattr("calypsa.bot.CommunityService", Service)
    source = SimpleNamespace(
        id=7012,
        author=SimpleNamespace(bot=False),
        channel=SimpleNamespace(id=7013),
        reactions=[SimpleNamespace(emoji="⭐", count=1)],
    )
    source_channel = SimpleNamespace(fetch_message=AsyncMock(return_value=source))
    old_starboard_message = SimpleNamespace(delete=AsyncMock())
    starboard_channel = SimpleNamespace(
        fetch_message=AsyncMock(return_value=old_starboard_message),
    )
    guild = SimpleNamespace(
        id=7014,
        get_channel=lambda channel_id: {
            7013: source_channel,
            7010: starboard_channel,
        }.get(channel_id),
    )
    payload = SimpleNamespace(
        guild_id=guild.id, user_id=7015, message_id=source.id,
        channel_id=source.channel.id, emoji="⭐",
    )
    bot = SimpleNamespace(
        database=Database(), user=None, get_guild=lambda guild_id: guild,
    )

    await CalypsaBot._handle_starboard_reaction_locked(bot, payload)

    source_channel.fetch_message.assert_awaited_once_with(source.id)
    starboard_channel.fetch_message.assert_awaited_once_with(entry.starboard_message_id)
    old_starboard_message.delete.assert_awaited_once_with()
    assert removed == [(guild.id, source.id)]


@pytest.mark.asyncio
async def test_starboard_source_delete_awaits_fetch_before_deleting_projection(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from calypsa.bot import CalypsaBot

    entry = SimpleNamespace(starboard_message_id=7021)
    removed = []

    class Session:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

    class Database:
        def session(self):
            return Session()

    class Service:
        def __init__(self, session):
            pass

        async def get_starboard_entry(self, guild_id, message_id):
            return entry

        async def remove_starboard_entry(self, guild_id, message_id):
            removed.append((guild_id, message_id))

    monkeypatch.setattr("calypsa.bot.CommunityService", Service)
    projection = SimpleNamespace(delete=AsyncMock())
    channel = SimpleNamespace(fetch_message=AsyncMock(return_value=projection))
    guild = SimpleNamespace(id=7022, get_channel=lambda channel_id: channel)
    bot = SimpleNamespace(
        database=Database(),
        _starboard_channel_id=AsyncMock(return_value=7023),
    )

    await CalypsaBot._handle_starboard_message_delete(bot, guild, 7024)

    channel.fetch_message.assert_awaited_once_with(entry.starboard_message_id)
    projection.delete.assert_awaited_once_with()
    assert removed == [(guild.id, 7024)]



@pytest.mark.asyncio
async def test_ticket_list_prefix_renders_bounded_staff_queue(monkeypatch):
    from datetime import UTC, datetime
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from calypsa.prefix_commands import PrefixCommands

    tickets = [
        SimpleNamespace(id=7, channel_id=70, opener_id=700, created_at=datetime.now(UTC)),
        SimpleNamespace(id=8, channel_id=80, opener_id=800, created_at=datetime.now(UTC)),
    ]

    class Session:
        async def __aenter__(self): return self
        async def __aexit__(self, *args): return False

    class Database:
        def session(self): return Session()

    class Service:
        def __init__(self, session): pass
        async def list_open_tickets_page(self, guild_id, limit, page, opener_id=None):
            assert (guild_id, limit, page, opener_id) == (1, 2, 2, None)
            return tickets, False

    monkeypatch.setattr("calypsa.prefix_commands.CommunityWorkflowService", Service)
    monkeypatch.setattr(PrefixCommands, "_database", lambda self, ctx: (Database(), SimpleNamespace(id=1), SimpleNamespace(id=2)))
    monkeypatch.setattr(PrefixCommands, "_allowed", AsyncMock(return_value=True))
    ctx = SimpleNamespace(reply=AsyncMock())
    cog = PrefixCommands(SimpleNamespace())
    await cog.ticket_list_prefix.callback(cog, ctx, limit=2, page=2)

    ctx.reply.assert_awaited_once()
    embed = ctx.reply.await_args.kwargs["embed"]
    assert len(embed.fields) == 2
    assert "Page 2" in embed.description
    assert "Showing 2 open ticket(s)" in embed.description
    assert "Previous: `;ticket list 2 1`" in embed.description
    assert embed.fields[0].name == "Ticket #7"
    assert "<#70>" in embed.fields[0].value
    assert "<@700>" in embed.fields[0].value



@pytest.mark.asyncio
async def test_ticket_list_prefix_preserves_member_filter_in_navigation(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from calypsa.prefix_commands import PrefixCommands

    class Session:
        async def __aenter__(self): return self
        async def __aexit__(self, *args): return False

    class Database:
        def session(self): return Session()

    class Service:
        def __init__(self, session): pass
        async def list_open_tickets_page(self, guild_id, limit, page, opener_id=None):
            assert (guild_id, limit, page, opener_id) == (1, 10, 2, 999)
            return [], False

    monkeypatch.setattr("calypsa.prefix_commands.CommunityWorkflowService", Service)
    monkeypatch.setattr(PrefixCommands, "_database", lambda self, ctx: (Database(), SimpleNamespace(id=1), SimpleNamespace(id=2)))
    monkeypatch.setattr(PrefixCommands, "_allowed", AsyncMock(return_value=True))
    ctx = SimpleNamespace(reply=AsyncMock())
    cog = PrefixCommands(SimpleNamespace())
    member = SimpleNamespace(id=999, mention="<@999>", display_name="Support Member")
    await cog.ticket_list_prefix.callback(cog, ctx, limit=10, page=2, member=member)

    embed = ctx.reply.await_args.kwargs["embed"]
    assert "No open tickets for **Support Member** (`999`) were found on page 2." in embed.description
    assert "Previous: `;ticket list 10 1 <@999>`" in embed.description
    assert "/ticket list limit:10 page:1 member:<@999>" in embed.description



@pytest.mark.asyncio
async def test_ticket_panels_prefix_filters_status_and_preserves_navigation(monkeypatch):
    from datetime import UTC, datetime
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from calypsa.prefix_commands import PrefixCommands

    panel = SimpleNamespace(
        id=7, channel_id=70, is_active=True, created_at=datetime.now(UTC),
    )

    class Session:
        async def __aenter__(self): return self
        async def __aexit__(self, *args): return False

    class Database:
        def session(self): return Session()

    class Service:
        def __init__(self, session): pass
        async def list_ticket_panels_page(self, guild_id, limit, page, status="all"):
            assert (guild_id, limit, page, status) == (1, 1, 2, "active")
            return [panel], True

    monkeypatch.setattr("calypsa.prefix_commands.CommunityWorkflowService", Service)
    monkeypatch.setattr(PrefixCommands, "_database", lambda self, ctx: (Database(), SimpleNamespace(id=1), SimpleNamespace(id=2)))
    monkeypatch.setattr(PrefixCommands, "_allowed", AsyncMock(return_value=True))
    ctx = SimpleNamespace(reply=AsyncMock())
    cog = PrefixCommands(SimpleNamespace())
    await cog.ticket_panels_prefix.callback(cog, ctx, limit=1, page=2, status="active")

    rendered = ctx.reply.await_args.args[0]
    assert "**Active ticket panels · Page 2**" in rendered
    assert "Next: `;ticket panels 1 3 active`" in rendered
    assert "/ticket panels limit:1 page:3 status:active" in rendered
