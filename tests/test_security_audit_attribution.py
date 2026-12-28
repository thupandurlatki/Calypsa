from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import discord
import pytest

from calypsa.bot import CalypsaBot


@pytest.mark.asyncio
async def test_security_audit_actor_finds_target_beyond_previous_six_entry_cap() -> None:
    bot = CalypsaBot.__new__(CalypsaBot)
    bot.database = object()
    actor = SimpleNamespace(id=987654321)
    target_id = 123456789
    now = discord.utils.utcnow()
    entries = [
        SimpleNamespace(
            target=SimpleNamespace(id=target_id + index + 1),
            created_at=now - timedelta(seconds=1),
            user=SimpleNamespace(id=1000 + index),
        )
        for index in range(7)
    ]
    entries.append(
        SimpleNamespace(
            target=SimpleNamespace(id=target_id),
            created_at=now - timedelta(seconds=2),
            user=actor,
        )
    )

    async def audit_logs(*, limit: int, action: discord.AuditLogAction):
        assert limit == 20
        assert action is discord.AuditLogAction.channel_delete
        for entry in entries:
            yield entry

    guild = SimpleNamespace(
        id=42,
        me=SimpleNamespace(guild_permissions=SimpleNamespace(view_audit_log=True)),
        audit_logs=audit_logs,
    )

    assert await bot._security_audit_actor(guild, "channel_delete", target_id) == actor.id


@pytest.mark.asyncio
async def test_security_audit_actor_rejects_stale_matching_entry() -> None:
    bot = CalypsaBot.__new__(CalypsaBot)
    bot.database = object()
    now = discord.utils.utcnow()

    async def audit_logs(*, limit: int, action: discord.AuditLogAction):
        yield SimpleNamespace(
            target=SimpleNamespace(id=123),
            created_at=now - timedelta(seconds=16),
            user=SimpleNamespace(id=456),
        )

    guild = SimpleNamespace(
        id=42,
        me=SimpleNamespace(guild_permissions=SimpleNamespace(view_audit_log=True)),
        audit_logs=audit_logs,
    )

    assert await bot._security_audit_actor(guild, "channel_delete", 123) is None
