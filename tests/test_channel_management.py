from __future__ import annotations

import discord
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from unittest.mock import AsyncMock
from types import SimpleNamespace

from calypsa.channel_management import ChannelManagementError, ChannelManagementService
from calypsa.models import AuditLogEntry, Base, ChannelLockState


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


@pytest.mark.asyncio
async def test_lock_and_unlock_restore_the_exact_saved_overwrite_with_real_rbac():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        everyone = object()
        guild = SimpleNamespace(id=961, owner_id=962, me=SimpleNamespace(id=963), default_role=everyone)
        actor = SimpleNamespace(id=guild.owner_id, guild=guild)
        original = discord.PermissionOverwrite(send_messages=True, connect=True, read_message_history=True)
        channel = SimpleNamespace(
            id=971, guild=guild,
            permissions_for=lambda _member: discord.Permissions(manage_channels=True),
            overwrites_for=lambda _role: original,
            set_permissions=AsyncMock(),
        )
        async with sessions() as session:
            service = ChannelManagementService(session)
            await service.lock(channel, actor)
            saved = await session.scalar(select(ChannelLockState).where(
                ChannelLockState.guild_id == guild.id,
                ChannelLockState.channel_id == channel.id,
            ))
            assert saved is not None
            assert saved.original_overwrite == {
                "allow": original.pair()[0].value,
                "deny": original.pair()[1].value,
            }
            locked = channel.set_permissions.await_args.kwargs["overwrite"]
            assert locked.send_messages is False
            assert locked.connect is False

            await service.unlock(channel, actor)
            restored = channel.set_permissions.await_args_list[1].kwargs["overwrite"]
            assert restored == original
            assert await session.scalar(select(ChannelLockState).where(
                ChannelLockState.guild_id == guild.id,
                ChannelLockState.channel_id == channel.id,
            )) is None
            events = list((await session.scalars(select(AuditLogEntry).where(
                AuditLogEntry.guild_id == guild.id,
                AuditLogEntry.resource_id == channel.id,
            ).order_by(AuditLogEntry.id))).all())
            assert [entry.event_type for entry in events] == ["channel_lock", "channel_unlock"]
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_lock_failure_rolls_back_saved_state_and_does_not_emit_success_audit():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        everyone = object()
        guild = SimpleNamespace(id=964, owner_id=965, me=SimpleNamespace(id=966), default_role=everyone)
        actor = SimpleNamespace(id=guild.owner_id, guild=guild)
        channel = SimpleNamespace(
            id=974, guild=guild,
            permissions_for=lambda _member: discord.Permissions(manage_channels=True),
            overwrites_for=lambda _role: discord.PermissionOverwrite(send_messages=True),
            set_permissions=AsyncMock(side_effect=discord.HTTPException(
                SimpleNamespace(status=403, reason="Forbidden"), "failed"
            )),
        )
        async with sessions() as session:
            with pytest.raises(ChannelManagementError, match="Discord rejected the channel lock"):
                await ChannelManagementService(session).lock(channel, actor)
            assert await session.scalar(select(ChannelLockState).where(
                ChannelLockState.guild_id == guild.id,
                ChannelLockState.channel_id == channel.id,
            )) is None
            assert list((await session.scalars(select(AuditLogEntry))).all()) == []
            channel.set_permissions.assert_awaited_once()
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_unlock_failure_preserves_saved_state_and_lock_audit_for_retry():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        everyone = object()
        guild = SimpleNamespace(id=967, owner_id=968, me=SimpleNamespace(id=969), default_role=everyone)
        actor = SimpleNamespace(id=guild.owner_id, guild=guild)
        channel = SimpleNamespace(
            id=977, guild=guild,
            permissions_for=lambda _member: discord.Permissions(manage_channels=True),
            overwrites_for=lambda _role: discord.PermissionOverwrite(send_messages=True),
            set_permissions=AsyncMock(),
        )
        async with sessions() as session:
            service = ChannelManagementService(session)
            await service.lock(channel, actor)
            channel.set_permissions.side_effect = discord.HTTPException(
                SimpleNamespace(status=500, reason="Internal Server Error"), "failed"
            )
            with pytest.raises(ChannelManagementError, match="Discord unlock outcome is unknown"):
                await service.unlock(channel, actor)
            saved = await session.scalar(select(ChannelLockState).where(
                ChannelLockState.guild_id == guild.id,
                ChannelLockState.channel_id == channel.id,
            ))
            assert saved is not None
            events = list((await session.scalars(select(AuditLogEntry).order_by(AuditLogEntry.id))).all())
            assert [entry.event_type for entry in events] == ["channel_lock", "channel_unlock_outcome_unknown"]
            assert channel.set_permissions.await_count == 2
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_channel_lock_requires_both_discord_permission_and_calypsa_rbac():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        everyone = object()
        guild = SimpleNamespace(id=970, owner_id=971, me=SimpleNamespace(id=972), default_role=everyone)
        actor = SimpleNamespace(id=973, guild=guild)
        channel = SimpleNamespace(
            id=980, guild=guild,
            permissions_for=lambda _member: discord.Permissions(manage_channels=True),
            overwrites_for=lambda _role: discord.PermissionOverwrite(),
            set_permissions=AsyncMock(),
        )
        async with sessions() as session:
            with pytest.raises(ChannelManagementError, match="Missing Calypsa permission: channels.lock"):
                await ChannelManagementService(session).lock(channel, actor)
            channel.set_permissions.assert_not_awaited()
            assert await session.scalar(select(ChannelLockState)) is None
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_unlock_all_retains_lock_state_for_channels_missing_from_guild_cache():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        guild = SimpleNamespace(id=981, get_channel=lambda _channel_id: None)
        actor = SimpleNamespace(id=982)
        async with sessions() as session:
            session.add(ChannelLockState(
                guild_id=guild.id, channel_id=983,
                original_overwrite={"allow": 0, "deny": 0}, locked_by=actor.id,
            ))
            await session.commit()
            restored, failures = await ChannelManagementService(session).unlock_all(guild, actor)
            assert restored == 0
            assert len(failures) == 1 and "saved state retained" in failures[0]
            assert await session.scalar(select(ChannelLockState).where(
                ChannelLockState.guild_id == guild.id,
                ChannelLockState.channel_id == 983,
            )) is not None
    finally:
        await engine.dispose()

@pytest.mark.parametrize(
    "operation",
    [
        lambda service, channel, actor: service.purge(channel, actor, True),
        lambda service, channel, actor: service.purge(channel, actor, 1.5),
        lambda service, channel, actor: service.slowmode(channel, actor, True),
        lambda service, channel, actor: service.slowmode(channel, actor, 1.5),
    ],
)
@pytest.mark.asyncio
async def test_channel_integer_controls_reject_boolean_and_fractional_values_before_database_access(operation):
    service = ChannelManagementService(object())
    with pytest.raises(ChannelManagementError):
        await operation(service, object(), object())

@pytest.mark.parametrize(
    "corrupt_overwrite",
    [
        [],
        "not-an-object",
        {},
        {"allow": 0},
        {"allow": 0, "deny": 0, "extra": 1},
        {"allow": True, "deny": 0},
        {"allow": 0, "deny": -1},
        {"allow": 0, "deny": 1 << 64},
        {"allow": 0.0, "deny": 0},
    ],
)
@pytest.mark.asyncio
async def test_unlock_fails_closed_and_preserves_corrupt_saved_overwrite(corrupt_overwrite):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        everyone = object()
        guild = SimpleNamespace(
            id=990, owner_id=991, me=SimpleNamespace(id=992),
            default_role=everyone,
        )
        actor = SimpleNamespace(id=guild.owner_id, guild=guild)
        channel = SimpleNamespace(
            id=993, guild=guild,
            permissions_for=lambda _member: discord.Permissions(manage_channels=True),
            set_permissions=AsyncMock(),
        )
        async with sessions() as session:
            state = ChannelLockState(
                guild_id=guild.id, channel_id=channel.id,
                original_overwrite={"allow": 0, "deny": 0}, locked_by=actor.id,
            )
            session.add(state)
            await session.commit()
            state.original_overwrite = corrupt_overwrite
            await session.commit()

            with pytest.raises(ChannelManagementError, match="malformed"):
                await ChannelManagementService(session).unlock(channel, actor)

            saved = await session.get(ChannelLockState, state.id)
            assert saved is not None
            assert saved.original_overwrite == corrupt_overwrite
            events = list((await session.scalars(select(AuditLogEntry))).all())
            assert events == []
            channel.set_permissions.assert_not_awaited()
    finally:
        await engine.dispose()

@pytest.mark.parametrize("status", [408, 500])
@pytest.mark.asyncio
async def test_ambiguous_channel_lock_response_retains_recovery_state_and_audits(status):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        everyone = object()
        guild = SimpleNamespace(
            id=994, owner_id=995, me=SimpleNamespace(id=996),
            default_role=everyone,
        )
        actor = SimpleNamespace(id=guild.owner_id, guild=guild)
        original = discord.PermissionOverwrite(send_messages=True)
        allow, deny = original.pair()
        channel = SimpleNamespace(
            id=997,
            guild=guild,
            permissions_for=lambda _member: discord.Permissions(manage_channels=True),
            overwrites_for=lambda _role: original,
            set_permissions=AsyncMock(side_effect=discord.HTTPException(
                SimpleNamespace(status=status, reason="Ambiguous server response"),
                "ambiguous",
            )),
        )
        async with sessions() as session:
            with pytest.raises(ChannelManagementError, match="outcome is unknown"):
                await ChannelManagementService(session).lock(channel, actor)

            saved = await session.scalar(select(ChannelLockState).where(
                ChannelLockState.guild_id == guild.id,
                ChannelLockState.channel_id == channel.id,
            ))
            assert saved is not None
            assert saved.original_overwrite == {"allow": allow.value, "deny": deny.value}
            event = await session.scalar(select(AuditLogEntry).where(
                AuditLogEntry.guild_id == guild.id,
                AuditLogEntry.event_type == "channel_lock_outcome_unknown",
            ))
            assert event is not None
            assert event.actor_id == actor.id
            assert event.details["discord_status"] == status
            channel.set_permissions.assert_awaited_once()
    finally:
        await engine.dispose()

