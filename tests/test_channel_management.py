from __future__ import annotations

import discord
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from unittest.mock import AsyncMock
from types import SimpleNamespace

from calypsa.channel_management import ChannelManagementService
from calypsa.models import AuditLogEntry, Base


@pytest.mark.asyncio
async def test_channel_staff_actions_are_correlated_to_channel_audit_history():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        guild = SimpleNamespace(id=960, me=object(), default_role=object())
        permissions = SimpleNamespace(read_message_history=True)
        channel = SimpleNamespace(
            id=970, guild=guild,
            permissions_for=lambda _member: permissions,
            purge=AsyncMock(return_value=[object(), object()]),
            edit=AsyncMock(),
            overwrites_for=lambda _role: discord.PermissionOverwrite(),
            set_permissions=AsyncMock(),
        )
        actor = SimpleNamespace(id=980)
        async with sessions() as session:
            service = ChannelManagementService(session)
            service._authorize = AsyncMock(return_value=guild.me)
            assert await service.purge(channel, actor, 2) == 2
            await service.lock(channel, actor)
            await service.unlock(channel, actor)
            await service.slowmode(channel, actor, 30)
            entries = list((await session.scalars(
                select(AuditLogEntry).where(
                    AuditLogEntry.guild_id == guild.id,
                    AuditLogEntry.resource_type == "discord_channel",
                    AuditLogEntry.resource_id == channel.id,
                ).order_by(AuditLogEntry.id)
            )).all())
            assert [entry.event_type for entry in entries] == [
                "channel_purge", "channel_lock", "channel_unlock", "channel_slowmode",
            ]
            assert all(entry.actor_id == actor.id for entry in entries)
    finally:
        await engine.dispose()
