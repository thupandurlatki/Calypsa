from __future__ import annotations

import asyncio
import os
from types import SimpleNamespace
from unittest.mock import AsyncMock

import discord
import pytest
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from calypsa.channel_management import ChannelManagementError, ChannelManagementService
from calypsa.models import AuditLogEntry, ChannelLockState


pytestmark = pytest.mark.asyncio


def _database_url() -> str:
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL is required for PostgreSQL concurrency coverage.")
    return url


async def _clear_guild(session_factory, guild_id: int) -> None:
    async with session_factory() as session, session.begin():
        await session.execute(delete(AuditLogEntry).where(AuditLogEntry.guild_id == guild_id))
        await session.execute(delete(ChannelLockState).where(ChannelLockState.guild_id == guild_id))


def _context(guild_id: int, channel_id: int):
    everyone = object()
    guild = SimpleNamespace(
        id=guild_id,
        owner_id=guild_id + 1,
        me=SimpleNamespace(id=guild_id + 2),
        default_role=everyone,
    )
    actor = SimpleNamespace(id=guild.owner_id, guild=guild)
    channel = SimpleNamespace(
        id=channel_id,
        guild=guild,
        permissions_for=lambda _member: discord.Permissions(manage_channels=True),
        overwrites_for=lambda _role: discord.PermissionOverwrite(send_messages=True),
        set_permissions=AsyncMock(),
    )
    return guild, actor, channel


async def test_concurrent_channel_locks_apply_exactly_one_external_change():
    engine = create_async_engine(_database_url(), pool_size=10, max_overflow=0)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    guild_id = 8_000_000_000_000_000_201
    channel_id = 8_000_000_000_000_000_202
    try:
        await _clear_guild(session_factory, guild_id)
        guild, actor, channel = _context(guild_id, channel_id)

        async def attempt_lock() -> bool:
            async with session_factory() as session:
                try:
                    await ChannelManagementService(session).lock(channel, actor)
                    return True
                except ChannelManagementError:
                    await session.rollback()
                    return False

        results = await asyncio.gather(attempt_lock(), attempt_lock())
        assert sum(results) == 1
        channel.set_permissions.assert_awaited_once()

        async with session_factory() as session:
            state = await session.scalar(
                select(ChannelLockState).where(
                    ChannelLockState.guild_id == guild_id,
                    ChannelLockState.channel_id == channel_id,
                )
            )
            events = list((await session.scalars(
                select(AuditLogEntry).where(
                    AuditLogEntry.guild_id == guild_id,
                    AuditLogEntry.event_type == "channel_lock",
                    AuditLogEntry.resource_id == channel_id,
                )
            )).all())
            assert state is not None
            assert len(events) == 1
    finally:
        await _clear_guild(session_factory, guild_id)
        await engine.dispose()


async def test_concurrent_channel_unlocks_restore_exactly_once():
    engine = create_async_engine(_database_url(), pool_size=10, max_overflow=0)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    guild_id = 8_000_000_000_000_000_211
    channel_id = 8_000_000_000_000_000_212
    try:
        await _clear_guild(session_factory, guild_id)
        guild, actor, channel = _context(guild_id, channel_id)
        original = discord.PermissionOverwrite(send_messages=True, connect=True)
        allow, deny = original.pair()
        async with session_factory() as session, session.begin():
            session.add(ChannelLockState(
                guild_id=guild_id,
                channel_id=channel_id,
                original_overwrite={"allow": allow.value, "deny": deny.value},
                locked_by=actor.id,
            ))

        async def attempt_unlock() -> bool:
            async with session_factory() as session:
                try:
                    await ChannelManagementService(session).unlock(channel, actor)
                    return True
                except ChannelManagementError:
                    await session.rollback()
                    return False

        results = await asyncio.gather(attempt_unlock(), attempt_unlock())
        assert sum(results) == 1
        channel.set_permissions.assert_awaited_once()
        restored = channel.set_permissions.await_args.kwargs["overwrite"]
        assert restored == original

        async with session_factory() as session:
            state = await session.scalar(
                select(ChannelLockState).where(
                    ChannelLockState.guild_id == guild_id,
                    ChannelLockState.channel_id == channel_id,
                )
            )
            events = list((await session.scalars(
                select(AuditLogEntry).where(
                    AuditLogEntry.guild_id == guild_id,
                    AuditLogEntry.event_type == "channel_unlock",
                    AuditLogEntry.resource_id == channel_id,
                )
            )).all())
            assert state is None
            assert len(events) == 1
    finally:
        await _clear_guild(session_factory, guild_id)
        await engine.dispose()
