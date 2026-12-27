from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

import discord
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from unittest.mock import AsyncMock, Mock
from types import SimpleNamespace

from calypsa.channel_management import ChannelManagementError, ChannelManagementService, lockdown_channel_order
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
                "present": True,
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
        {"allow": 0, "deny": 0, "present": 1},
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
            assert saved.original_overwrite == {"allow": allow.value, "deny": deny.value, "present": True}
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



@pytest.mark.asyncio
async def test_purge_discord_failure_returns_service_error_without_success_audit():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        guild = SimpleNamespace(id=990, me=object())
        channel = SimpleNamespace(
            id=991, guild=guild,
            permissions_for=lambda _member: SimpleNamespace(read_message_history=True),
            purge=AsyncMock(side_effect=discord.HTTPException(
                SimpleNamespace(status=500, reason="Internal Server Error"), "failed"
            )),
        )
        actor = SimpleNamespace(id=992)
        async with sessions() as session:
            service = ChannelManagementService(session)
            service._authorize = AsyncMock(return_value=guild.me)
            with pytest.raises(ChannelManagementError, match="Purge outcome is unknown"):
                await service.purge(channel, actor, 3)
            assert await session.scalar(select(AuditLogEntry)) is None
            channel.purge.assert_awaited_once()
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_slowmode_discord_failure_does_not_emit_success_audit():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        guild = SimpleNamespace(id=993, me=object())
        channel = SimpleNamespace(
            id=994, guild=guild,
            edit=AsyncMock(side_effect=discord.HTTPException(
                SimpleNamespace(status=403, reason="Forbidden"), "failed"
            )),
        )
        actor = SimpleNamespace(id=995)
        async with sessions() as session:
            service = ChannelManagementService(session)
            service._authorize = AsyncMock(return_value=guild.me)
            with pytest.raises(ChannelManagementError, match="Discord rejected the slowmode"):
                await service.slowmode(channel, actor, 45)
            assert await session.scalar(select(AuditLogEntry)) is None
            channel.edit.assert_awaited_once()
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_channel_success_audit_records_purge_and_slowmode_values():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        guild = SimpleNamespace(id=996, me=object())
        channel = SimpleNamespace(
            id=997, guild=guild,
            permissions_for=lambda _member: SimpleNamespace(read_message_history=True),
            purge=AsyncMock(return_value=[object(), object(), object()]),
            edit=AsyncMock(),
        )
        actor = SimpleNamespace(id=998)
        async with sessions() as session:
            service = ChannelManagementService(session)
            service._authorize = AsyncMock(return_value=guild.me)
            assert await service.purge(channel, actor, 5) == 3
            await service.slowmode(channel, actor, 90)
            entries = list((await session.scalars(
                select(AuditLogEntry).where(
                    AuditLogEntry.guild_id == guild.id,
                    AuditLogEntry.resource_id == channel.id,
                ).order_by(AuditLogEntry.id)
            )).all())
            assert [entry.event_type for entry in entries] == [
                "channel_purge", "channel_slowmode",
            ]
            assert entries[0].details == {"deleted_count": 3}
            assert entries[1].details == {"slowmode_seconds": 90}
            assert all(entry.actor_id == actor.id for entry in entries)
    finally:
        await engine.dispose()


@pytest.mark.parametrize("action", ["purge", "lock", "unlock", "slowmode"])
@pytest.mark.asyncio
async def test_channel_mutations_reject_actor_from_another_guild_before_side_effects(action):
    target_guild = SimpleNamespace(id=1001)
    foreign_guild = SimpleNamespace(id=1002)
    actor = SimpleNamespace(id=1003, guild=foreign_guild)
    channel = SimpleNamespace(
        id=1004, guild=target_guild,
        purge=AsyncMock(), edit=AsyncMock(), set_permissions=AsyncMock(),
        permissions_for=AsyncMock(),
    )
    service = ChannelManagementService(object())
    with pytest.raises(ChannelManagementError, match="same server"):
        if action == "purge":
            await service.purge(channel, actor, 1)
        elif action == "lock":
            await service.lock(channel, actor)
        elif action == "unlock":
            await service.unlock(channel, actor)
        else:
            await service.slowmode(channel, actor, 0)
    channel.purge.assert_not_awaited()
    channel.edit.assert_not_awaited()
    channel.set_permissions.assert_not_awaited()
    channel.permissions_for.assert_not_awaited()


@pytest.mark.asyncio
async def test_unlock_all_keeps_foreign_actor_from_restoring_another_guild_locks():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        target_guild = SimpleNamespace(id=1005)
        foreign_guild = SimpleNamespace(id=1006)
        actor = SimpleNamespace(id=1007, guild=foreign_guild)
        channel = SimpleNamespace(
            id=1008, name="protected-channel", guild=target_guild,
            set_permissions=AsyncMock(), permissions_for=AsyncMock(),
        )
        target_guild.get_channel = lambda _channel_id: channel
        async with sessions() as session:
            session.add(ChannelLockState(
                guild_id=target_guild.id, channel_id=channel.id,
                original_overwrite={"allow": 0, "deny": 0}, locked_by=1009,
            ))
            await session.commit()
            restored, failures = await ChannelManagementService(session).unlock_all(
                target_guild, actor,
            )
            assert restored == 0
            assert len(failures) == 1 and "same server" in failures[0]
            saved = await session.scalar(select(ChannelLockState).where(
                ChannelLockState.guild_id == target_guild.id,
                ChannelLockState.channel_id == channel.id,
            ))
            assert saved is not None
            assert await session.scalar(select(AuditLogEntry)) is None
            channel.set_permissions.assert_not_awaited()
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_lock_unique_constraint_race_rolls_back_before_discord_mutation():
    from sqlalchemy.exc import IntegrityError

    everyone = object()
    guild = SimpleNamespace(
        id=1010, owner_id=1011, me=SimpleNamespace(id=1012), default_role=everyone,
    )
    actor = SimpleNamespace(id=guild.owner_id, guild=guild)
    channel = SimpleNamespace(
        id=1013, guild=guild,
        overwrites_for=lambda _role: discord.PermissionOverwrite(send_messages=True),
        set_permissions=AsyncMock(),
    )
    session = SimpleNamespace(
        get_bind=lambda: SimpleNamespace(dialect=SimpleNamespace(name="sqlite")),
        scalar=AsyncMock(return_value=None),
        add=Mock(),
        commit=AsyncMock(side_effect=IntegrityError(
            "INSERT channel_lock_states", {}, Exception("unique constraint")
        )),
        rollback=AsyncMock(),
    )
    service = ChannelManagementService(session)
    service._authorize = AsyncMock(return_value=guild.me)
    with pytest.raises(ChannelManagementError, match="already locked"):
        await service.lock(channel, actor)
    session.rollback.assert_awaited_once()
    channel.set_permissions.assert_not_awaited()



@pytest.mark.parametrize(
    ("channel_type", "locked_permissions"),
    [
        (discord.TextChannel, (
            "send_messages", "send_messages_in_threads",
            "create_public_threads", "create_private_threads",
        )),
        (discord.ForumChannel, (
            "send_messages", "send_messages_in_threads",
            "create_public_threads", "create_private_threads",
        )),
        (discord.StageChannel, (
            "send_messages", "send_messages_in_threads",
            "create_public_threads", "create_private_threads",
            "connect", "speak", "stream", "use_voice_activation", "request_to_speak",
        )),
        (discord.VoiceChannel, (
            "send_messages", "send_messages_in_threads",
            "create_public_threads", "create_private_threads",
            "connect", "speak", "stream", "use_voice_activation",
            "use_soundboard", "use_external_sounds", "use_embedded_activities",
            "send_voice_messages",
        )),
        (discord.CategoryChannel, (
            "send_messages", "send_messages_in_threads",
            "create_public_threads", "create_private_threads",
            "connect", "speak", "stream", "use_voice_activation",
            "use_soundboard", "use_external_sounds", "use_embedded_activities",
            "send_voice_messages", "request_to_speak",
        )),
        *(
            [(discord.MediaChannel, (
                "send_messages", "send_messages_in_threads",
                "create_public_threads", "create_private_threads",
            ))]
            if hasattr(discord, "MediaChannel") else []
        ),
    ],
)
@pytest.mark.asyncio
async def test_lock_applies_channel_family_permissions_and_preserves_unrelated_overwrites(
    channel_type, locked_permissions,
):
    """Every first-class guild channel family receives its intended deny set."""
    from types import SimpleNamespace

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)

        everyone = object()
        guild = SimpleNamespace(
            id=1300, owner_id=1301,
            me=SimpleNamespace(id=1302),
            default_role=everyone,
        )
        actor = SimpleNamespace(id=guild.owner_id, guild=guild)
        original = discord.PermissionOverwrite(
            send_messages=True,
            connect=True,
            manage_messages=True,
            read_message_history=True,
        )
        channel = Mock(spec=channel_type)
        channel.id = 1310
        channel.name = channel_type.__name__
        channel.guild = guild
        channel.permissions_for = Mock(return_value=discord.Permissions(manage_channels=True))
        channel.overwrites_for = Mock(return_value=original)
        channel.set_permissions = AsyncMock()

        async with sessions() as session:
            await ChannelManagementService(session).lock(channel, actor)
            channel.set_permissions.assert_awaited_once()
            applied = channel.set_permissions.await_args.kwargs["overwrite"]
            for permission_name in locked_permissions:
                assert hasattr(applied, permission_name), (
                    f"{channel_type.__name__} does not expose expected permission {permission_name}"
                )
                assert getattr(applied, permission_name) is False, (
                    f"{channel_type.__name__}.{permission_name} was not denied"
                )
            assert applied.manage_messages is True
            assert applied.read_message_history is True
            saved = await session.scalar(select(ChannelLockState).where(
                ChannelLockState.guild_id == guild.id,
                ChannelLockState.channel_id == channel.id,
            ))
            assert saved is not None
            assert saved.original_overwrite == {
                "allow": original.pair()[0].value,
                "deny": original.pair()[1].value,
                "present": True,
            }
            event = await session.scalar(select(AuditLogEntry).where(
                AuditLogEntry.guild_id == guild.id,
                AuditLogEntry.event_type == "channel_lock",
                AuditLogEntry.channel_id == channel.id,
            ))
            assert event is not None
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_lock_fallback_channel_family_denies_send_and_connect_without_touching_other_flags():
    from types import SimpleNamespace

    class OtherGuildChannel:
        def __init__(self, guild, everyone, original):
            self.id = 1320
            self.name = "other-channel"
            self.guild = guild
            self._everyone = everyone
            self._original = original
            self.set_permissions = AsyncMock()

        def permissions_for(self, _member):
            return discord.Permissions(manage_channels=True)

        def overwrites_for(self, role):
            assert role is self._everyone
            return self._original

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        everyone = object()
        guild = SimpleNamespace(
            id=1330, owner_id=1331,
            me=SimpleNamespace(id=1332),
            default_role=everyone,
        )
        actor = SimpleNamespace(id=guild.owner_id, guild=guild)
        original = discord.PermissionOverwrite(
            send_messages=True, connect=True, manage_messages=True,
        )
        channel = OtherGuildChannel(guild, everyone, original)
        async with sessions() as session:
            await ChannelManagementService(session).lock(channel, actor)
        applied = channel.set_permissions.await_args.kwargs["overwrite"]
        assert applied.send_messages is False
        assert applied.connect is False
        assert applied.manage_messages is True
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_lock_records_absent_default_role_overwrite_for_exact_category_sync_restoration():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        everyone = object()
        guild = SimpleNamespace(
            id=1400, owner_id=1401, me=SimpleNamespace(id=1402),
            default_role=everyone,
        )
        actor = SimpleNamespace(id=guild.owner_id, guild=guild)
        channel = SimpleNamespace(
            id=1410, guild=guild, overwrites={},
            permissions_for=lambda _member: discord.Permissions(manage_channels=True),
            overwrites_for=lambda _role: discord.PermissionOverwrite(),
            set_permissions=AsyncMock(),
        )
        async with sessions() as session:
            await ChannelManagementService(session).lock(channel, actor)
            saved = await session.scalar(select(ChannelLockState).where(
                ChannelLockState.guild_id == guild.id,
                ChannelLockState.channel_id == channel.id,
            ))
            assert saved is not None
            assert saved.original_overwrite == {"allow": 0, "deny": 0, "present": False}
            channel.set_permissions.assert_awaited_once()
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_unlock_removes_generated_default_role_overwrite_when_original_was_absent():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        everyone = object()
        guild = SimpleNamespace(
            id=1420, owner_id=1421, me=SimpleNamespace(id=1422),
            default_role=everyone,
        )
        actor = SimpleNamespace(id=guild.owner_id, guild=guild)
        channel = SimpleNamespace(
            id=1430, guild=guild,
            permissions_for=lambda _member: discord.Permissions(manage_channels=True),
            set_permissions=AsyncMock(),
        )
        async with sessions() as session:
            session.add(ChannelLockState(
                guild_id=guild.id, channel_id=channel.id,
                original_overwrite={"allow": 0, "deny": 0, "present": False},
                locked_by=actor.id,
            ))
            await session.commit()
            await ChannelManagementService(session).unlock(channel, actor)
            channel.set_permissions.assert_awaited_once_with(
                everyone, overwrite=None,
                reason=f"Channel unlocked by {actor} ({actor.id}) via Calypsa",
            )
            assert await session.scalar(select(ChannelLockState).where(
                ChannelLockState.guild_id == guild.id,
                ChannelLockState.channel_id == channel.id,
            )) is None
            event = await session.scalar(select(AuditLogEntry).where(
                AuditLogEntry.guild_id == guild.id,
                AuditLogEntry.event_type == "channel_unlock",
                AuditLogEntry.channel_id == channel.id,
            ))
            assert event is not None
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_unlock_legacy_lock_state_without_presence_marker_restores_explicit_overwrite():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        everyone = object()
        guild = SimpleNamespace(
            id=1440, owner_id=1441, me=SimpleNamespace(id=1442),
            default_role=everyone,
        )
        actor = SimpleNamespace(id=guild.owner_id, guild=guild)
        channel = SimpleNamespace(
            id=1450, guild=guild,
            permissions_for=lambda _member: discord.Permissions(manage_channels=True),
            set_permissions=AsyncMock(),
        )
        async with sessions() as session:
            session.add(ChannelLockState(
                guild_id=guild.id, channel_id=channel.id,
                original_overwrite={"allow": 0, "deny": 0},
                locked_by=actor.id,
            ))
            await session.commit()
            await ChannelManagementService(session).unlock(channel, actor)
            overwrite = channel.set_permissions.await_args.kwargs["overwrite"]
            assert isinstance(overwrite, discord.PermissionOverwrite)
            assert overwrite.pair() == (
                discord.Permissions.none(),
                discord.Permissions.none(),
            )
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_lock_preserves_an_explicit_neutral_default_role_overwrite():
    """An explicit neutral overwrite must not be mistaken for category inheritance."""
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        everyone = object()
        guild = SimpleNamespace(
            id=1460, owner_id=1461, me=SimpleNamespace(id=1462),
            default_role=everyone,
        )
        actor = SimpleNamespace(id=guild.owner_id, guild=guild)
        explicit_neutral = discord.PermissionOverwrite()
        channel = SimpleNamespace(
            id=1470,
            guild=guild,
            overwrites={everyone: explicit_neutral},
            permissions_for=lambda _member: discord.Permissions(manage_channels=True),
            overwrites_for=lambda _role: explicit_neutral,
            set_permissions=AsyncMock(),
        )
        async with sessions() as session:
            await ChannelManagementService(session).lock(channel, actor)
            saved = await session.scalar(select(ChannelLockState).where(
                ChannelLockState.guild_id == guild.id,
                ChannelLockState.channel_id == channel.id,
            ))
            assert saved is not None
            assert saved.original_overwrite == {
                "allow": 0, "deny": 0, "present": True,
            }

            await ChannelManagementService(session).unlock(channel, actor)
            assert channel.set_permissions.await_count == 2
            restored = channel.set_permissions.await_args.kwargs["overwrite"]
            assert isinstance(restored, discord.PermissionOverwrite)
            assert restored.pair() == (discord.Permissions.none(), discord.Permissions.none())
            assert await session.scalar(select(ChannelLockState).where(
                ChannelLockState.guild_id == guild.id,
                ChannelLockState.channel_id == channel.id,
            )) is None
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_non_http_lock_transport_failure_retains_state_and_records_unknown_outcome():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        everyone = object()
        guild = SimpleNamespace(
            id=1500, owner_id=1501, me=SimpleNamespace(id=1502),
            default_role=everyone,
        )
        actor = SimpleNamespace(id=guild.owner_id, guild=guild)
        channel = SimpleNamespace(
            id=1510, guild=guild,
            permissions_for=lambda _member: discord.Permissions(manage_channels=True),
            overwrites_for=lambda _role: discord.PermissionOverwrite(send_messages=True),
            set_permissions=AsyncMock(side_effect=TimeoutError("transport reset")),
        )
        async with sessions() as session:
            with pytest.raises(ChannelManagementError, match="lock outcome is unknown"):
                await ChannelManagementService(session).lock(channel, actor)
            saved = await session.scalar(select(ChannelLockState).where(
                ChannelLockState.guild_id == guild.id,
                ChannelLockState.channel_id == channel.id,
            ))
            assert saved is not None
            event = await session.scalar(select(AuditLogEntry).where(
                AuditLogEntry.guild_id == guild.id,
                AuditLogEntry.event_type == "channel_lock_outcome_unknown",
            ))
            assert event is not None
            assert event.details["discord_status"] is None
            assert event.details["error_type"] == "TimeoutError"
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_non_http_unlock_transport_failure_preserves_state_and_records_unknown_outcome():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        everyone = object()
        guild = SimpleNamespace(
            id=1520, owner_id=1521, me=SimpleNamespace(id=1522),
            default_role=everyone,
        )
        actor = SimpleNamespace(id=guild.owner_id, guild=guild)
        channel = SimpleNamespace(
            id=1530, guild=guild,
            permissions_for=lambda _member: discord.Permissions(manage_channels=True),
            set_permissions=AsyncMock(side_effect=ConnectionError("connection reset")),
        )
        async with sessions() as session:
            session.add(ChannelLockState(
                guild_id=guild.id,
                channel_id=channel.id,
                original_overwrite={"allow": 0, "deny": 0, "present": True},
                locked_by=actor.id,
            ))
            await session.commit()
            with pytest.raises(ChannelManagementError, match="unlock outcome is unknown"):
                await ChannelManagementService(session).unlock(channel, actor)
            saved = await session.scalar(select(ChannelLockState).where(
                ChannelLockState.guild_id == guild.id,
                ChannelLockState.channel_id == channel.id,
            ))
            assert saved is not None
            event = await session.scalar(select(AuditLogEntry).where(
                AuditLogEntry.guild_id == guild.id,
                AuditLogEntry.event_type == "channel_unlock_outcome_unknown",
            ))
            assert event is not None
            assert event.details["discord_status"] is None
            assert event.details["error_type"] == "ConnectionError"
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_purge_definite_discord_rejection_is_not_marked_ambiguous():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        guild = SimpleNamespace(id=996, me=object())
        channel = SimpleNamespace(
            id=997, guild=guild,
            permissions_for=lambda _member: SimpleNamespace(read_message_history=True),
            purge=AsyncMock(side_effect=discord.HTTPException(
                SimpleNamespace(status=403, reason="Forbidden"), "denied"
            )),
        )
        actor = SimpleNamespace(id=998)
        async with sessions() as session:
            service = ChannelManagementService(session)
            service._authorize = AsyncMock(return_value=guild.me)
            with pytest.raises(ChannelManagementError, match="Discord rejected the purge"):
                await service.purge(channel, actor, 3)
            assert await session.scalar(select(AuditLogEntry)) is None
            channel.purge.assert_awaited_once()
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_lockdown_permission_authorizes_bulk_channel_operations_only_when_explicit():
    service = ChannelManagementService(object())
    guild = SimpleNamespace(id=990, owner_id=991, me=SimpleNamespace(id=992))
    actor = SimpleNamespace(id=993, guild=guild)
    channel = SimpleNamespace(
        guild=guild,
        permissions_for=lambda _member: SimpleNamespace(manage_channels=True),
    )
    checked = []

    async def check(_subject, permission):
        checked.append(permission)
        return SimpleNamespace(allowed=permission == "channels.lockdown")

    service.rbac = SimpleNamespace(check=AsyncMock(side_effect=check))
    for action in ("lock", "unlock", "slowmode"):
        assert await service._authorize(
            channel, actor, action, "manage_channels", allow_lockdown=True,
        ) is guild.me

    assert checked == [
        "channels.lock", "channels.lockdown",
        "channels.unlock", "channels.lockdown",
        "channels.slowmode", "channels.lockdown",
    ]

    checked.clear()
    with pytest.raises(ChannelManagementError, match="channels.lock"):
        await service._authorize(channel, actor, "lock", "manage_channels")
    assert checked == ["channels.lock"]


@pytest.mark.parametrize("status", [408, 500])
@pytest.mark.asyncio
async def test_slowmode_ambiguous_discord_outcome_is_audited(status):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        guild = SimpleNamespace(id=1001, me=SimpleNamespace(id=1002))
        actor = SimpleNamespace(id=1003, guild=guild)
        channel = SimpleNamespace(
            id=1004,
            guild=guild,
            edit=AsyncMock(side_effect=discord.HTTPException(
                SimpleNamespace(status=status, reason="Ambiguous server response"),
                "slowmode update",
            )),
        )
        async with sessions() as session:
            service = ChannelManagementService(session)
            service._authorize = AsyncMock(return_value=guild.me)
            with pytest.raises(ChannelManagementError, match="slowmode outcome is unknown"):
                await service.slowmode(channel, actor, 120)
            event = await session.scalar(select(AuditLogEntry).where(
                AuditLogEntry.guild_id == guild.id,
                AuditLogEntry.event_type == "channel_slowmode_outcome_unknown",
            ))
            assert event is not None
            assert event.details == {
                "discord_status": status,
                "slowmode_seconds": 120,
            }
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_slowmode_transport_failure_is_audited_as_unknown():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        guild = SimpleNamespace(id=1005, me=SimpleNamespace(id=1006))
        actor = SimpleNamespace(id=1007, guild=guild)
        channel = SimpleNamespace(
            id=1008,
            guild=guild,
            edit=AsyncMock(side_effect=TimeoutError("connection reset")),
        )
        async with sessions() as session:
            service = ChannelManagementService(session)
            service._authorize = AsyncMock(return_value=guild.me)
            with pytest.raises(ChannelManagementError, match="slowmode outcome is unknown"):
                await service.slowmode(channel, actor, 30)
            event = await session.scalar(select(AuditLogEntry).where(
                AuditLogEntry.guild_id == guild.id,
                AuditLogEntry.event_type == "channel_slowmode_outcome_unknown",
            ))
            assert event is not None
            assert event.details["discord_status"] is None
            assert event.details["slowmode_seconds"] == 30
            assert event.details["error_type"] == "TimeoutError"
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_slowmode_definite_discord_rejection_is_not_marked_ambiguous():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        guild = SimpleNamespace(id=1009, me=SimpleNamespace(id=1010))
        actor = SimpleNamespace(id=1011, guild=guild)
        channel = SimpleNamespace(
            id=1012,
            guild=guild,
            edit=AsyncMock(side_effect=discord.HTTPException(
                SimpleNamespace(status=403, reason="Forbidden"),
                "denied",
            )),
        )
        async with sessions() as session:
            service = ChannelManagementService(session)
            service._authorize = AsyncMock(return_value=guild.me)
            with pytest.raises(ChannelManagementError, match="Discord rejected the slowmode update"):
                await service.slowmode(channel, actor, 30)
            assert await session.scalar(select(AuditLogEntry)) is None
    finally:
        await engine.dispose()


@pytest.mark.parametrize("channel_type,is_forum", [
    (discord.TextChannel, False),
    (discord.ForumChannel, True),
])
@pytest.mark.asyncio
async def test_lockdown_slowmode_saves_original_values_once_and_restores_them(channel_type, is_forum):
    from calypsa.channel_management import is_slowmode_channel
    from calypsa.models import ChannelLockdownSlowmodeState

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        guild = SimpleNamespace(id=7100, owner_id=7101, me=SimpleNamespace(id=7102))
        actor = SimpleNamespace(id=7101, guild=guild)
        channel = Mock(spec=channel_type)
        channel.id = 7103
        channel.name = "slowmode-target"
        channel.guild = guild
        channel.slowmode_delay = 7
        if is_forum:
            channel.default_thread_slowmode_delay = 13
        channel.edit = AsyncMock()
        assert is_slowmode_channel(channel)

        async with sessions() as session:
            service = ChannelManagementService(session)
            service._authorize = AsyncMock(return_value=guild.me)

            await service.lockdown_slowmode(channel, actor, 60)
            saved = await session.scalar(select(ChannelLockdownSlowmodeState).where(
                ChannelLockdownSlowmodeState.guild_id == guild.id,
                ChannelLockdownSlowmodeState.channel_id == channel.id,
            ))
            assert saved is not None
            assert saved.original_slowmode_delay == 7
            assert saved.original_default_thread_slowmode_delay == (13 if is_forum else None)

            # A second non-zero override must be rejected rather than racing
            # the first external edit or changing the saved recovery point.
            channel.slowmode_delay = 60
            if is_forum:
                channel.default_thread_slowmode_delay = 60
            with pytest.raises(ChannelManagementError, match="backup already exists"):
                await service.lockdown_slowmode(channel, actor, 120)
            saved = await session.scalar(select(ChannelLockdownSlowmodeState).where(
                ChannelLockdownSlowmodeState.guild_id == guild.id,
                ChannelLockdownSlowmodeState.channel_id == channel.id,
            ))
            assert saved is not None
            assert saved.original_slowmode_delay == 7
            assert saved.original_default_thread_slowmode_delay == (13 if is_forum else None)
            assert channel.edit.await_count == 1

            assert await service.restore_lockdown_slowmode(channel, actor) is True
            assert await session.scalar(select(ChannelLockdownSlowmodeState)) is None

            restored = channel.edit.await_args.kwargs
            assert restored["slowmode_delay"] == 7
            if is_forum:
                assert restored["default_thread_slowmode_delay"] == 13
            assert await session.scalar(select(AuditLogEntry).where(
                AuditLogEntry.event_type == "channel_lockdown_slowmode_restored",
                AuditLogEntry.resource_id == channel.id,
            )) is not None
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_lockdown_slowmode_ambiguous_discord_failure_keeps_original_backup():
    from calypsa.models import ChannelLockdownSlowmodeState

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        guild = SimpleNamespace(id=7110, owner_id=7111, me=SimpleNamespace(id=7112))
        actor = SimpleNamespace(id=7111, guild=guild)
        channel = Mock(spec=discord.ForumChannel)
        channel.id = 7113
        channel.name = "forum"
        channel.guild = guild
        channel.slowmode_delay = 9
        channel.default_thread_slowmode_delay = 14
        channel.edit = AsyncMock(side_effect=discord.HTTPException(
            SimpleNamespace(status=503, reason="Service Unavailable"), "ambiguous"
        ))

        async with sessions() as session:
            service = ChannelManagementService(session)
            service._authorize = AsyncMock(return_value=guild.me)
            with pytest.raises(ChannelManagementError, match="outcome is unknown"):
                await service.lockdown_slowmode(channel, actor, 120)
            saved = await session.scalar(select(ChannelLockdownSlowmodeState).where(
                ChannelLockdownSlowmodeState.guild_id == guild.id,
                ChannelLockdownSlowmodeState.channel_id == channel.id,
            ))
            assert saved is not None
            assert saved.original_slowmode_delay == 9
            assert saved.original_default_thread_slowmode_delay == 14
            assert await session.scalar(select(AuditLogEntry).where(
                AuditLogEntry.event_type == "channel_lockdown_slowmode_outcome_unknown",
                AuditLogEntry.resource_id == channel.id,
            )) is not None
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_global_slowmode_zero_without_backup_is_a_reportable_noop():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        guild = SimpleNamespace(id=7160, owner_id=7161, me=SimpleNamespace(id=7162))
        actor = SimpleNamespace(id=guild.owner_id, guild=guild)
        channel = Mock(spec=discord.TextChannel)
        channel.id = 7163
        channel.guild = guild
        channel.slowmode_delay = 17
        channel.edit = AsyncMock()

        async with sessions() as session:
            service = ChannelManagementService(session)
            service._authorize = AsyncMock(return_value=guild.me)
            assert await service.lockdown_slowmode(channel, actor, 0) is False
            channel.edit.assert_not_awaited()
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_restore_refuses_while_global_slowmode_apply_is_in_flight(tmp_path):
    from calypsa.models import ChannelLockdownSlowmodeState

    database_path = tmp_path / "lockdown-slowmode-race.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{database_path}")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    apply_started = asyncio.Event()
    finish_apply = asyncio.Event()

    async def hold_discord_edit(**_kwargs):
        apply_started.set()
        await finish_apply.wait()

    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        guild = SimpleNamespace(id=7140, owner_id=7141, me=SimpleNamespace(id=7142))
        actor = SimpleNamespace(id=guild.owner_id, guild=guild)
        channel = Mock(spec=discord.TextChannel)
        channel.id = 7143
        channel.name = "general"
        channel.guild = guild
        channel.slowmode_delay = 8
        channel.edit = AsyncMock(side_effect=hold_discord_edit)

        async with sessions() as apply_session:
            apply_service = ChannelManagementService(apply_session)
            apply_service._authorize = AsyncMock(return_value=guild.me)
            apply_task = asyncio.create_task(apply_service.lockdown_slowmode(channel, actor, 90))
            await asyncio.wait_for(apply_started.wait(), timeout=5)

            # The recovery point is durable, but Discord has not acknowledged
            # the first edit yet. A concurrent disable must not overtake it.
            async with sessions() as restore_session:
                restore_service = ChannelManagementService(restore_session)
                restore_service._authorize = AsyncMock(return_value=guild.me)
                with pytest.raises(ChannelManagementError, match="still in progress"):
                    await restore_service.lockdown_slowmode(channel, actor, 0)

            assert channel.edit.await_count == 1
            finish_apply.set()
            await asyncio.wait_for(apply_task, timeout=5)

        async with sessions() as session:
            saved = await session.scalar(select(ChannelLockdownSlowmodeState).where(
                ChannelLockdownSlowmodeState.guild_id == guild.id,
                ChannelLockdownSlowmodeState.channel_id == channel.id,
            ))
            assert saved is not None
            assert saved.status == "active"

            channel.slowmode_delay = 90
            channel.edit.reset_mock()
            service = ChannelManagementService(session)
            service._authorize = AsyncMock(return_value=guild.me)
            await service.lockdown_slowmode(channel, actor, 0)
            assert channel.edit.await_count == 1
            assert channel.edit.await_args.kwargs["slowmode_delay"] == 8
            assert await session.scalar(select(ChannelLockdownSlowmodeState).where(
                ChannelLockdownSlowmodeState.guild_id == guild.id,
                ChannelLockdownSlowmodeState.channel_id == channel.id,
            )) is None
    finally:
        finish_apply.set()
        await engine.dispose()


@pytest.mark.asyncio
async def test_restore_recovers_abandoned_global_slowmode_apply_after_five_minutes():
    from calypsa.models import ChannelLockdownSlowmodeState

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        guild = SimpleNamespace(id=7150, owner_id=7151, me=SimpleNamespace(id=7152))
        actor = SimpleNamespace(id=guild.owner_id, guild=guild)
        channel = Mock(spec=discord.TextChannel)
        channel.id = 7153
        channel.guild = guild
        channel.slowmode_delay = 90
        channel.edit = AsyncMock()

        async with sessions() as session:
            session.add(ChannelLockdownSlowmodeState(
                guild_id=guild.id,
                channel_id=channel.id,
                original_slowmode_delay=6,
                original_default_thread_slowmode_delay=None,
                locked_by=actor.id,
                status="applying",
                created_at=datetime.now(UTC) - timedelta(minutes=6),
            ))
            await session.commit()
            service = ChannelManagementService(session)
            service._authorize = AsyncMock(return_value=guild.me)
            assert await service.restore_lockdown_slowmode(channel, actor) is True
            assert channel.edit.await_args.kwargs["slowmode_delay"] == 6
            assert await session.scalar(select(ChannelLockdownSlowmodeState).where(
                ChannelLockdownSlowmodeState.guild_id == guild.id,
                ChannelLockdownSlowmodeState.channel_id == channel.id,
            )) is None
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_restore_lockdown_slowmodes_keeps_backup_when_channel_has_disappeared():
    from calypsa.models import ChannelLockdownSlowmodeState

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        guild = SimpleNamespace(id=7120, get_channel=lambda _channel_id: None)
        actor = SimpleNamespace(id=7121, guild=guild)
        async with sessions() as session:
            session.add(ChannelLockdownSlowmodeState(
                guild_id=guild.id,
                channel_id=7122,
                original_slowmode_delay=5,
                original_default_thread_slowmode_delay=None,
                locked_by=actor.id,
            ))
            await session.commit()
            restored, failures = await ChannelManagementService(session).restore_lockdown_slowmodes(guild, actor)
            assert restored == 0
            assert failures and "backup retained" in failures[0]
            assert await session.scalar(select(ChannelLockdownSlowmodeState)) is not None
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_global_slowmode_zero_restores_original_values_instead_of_wiping_them():
    from calypsa.models import ChannelLockdownSlowmodeState

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        guild = SimpleNamespace(id=7130, owner_id=7131, me=SimpleNamespace(id=7132))
        actor = SimpleNamespace(id=guild.owner_id, guild=guild)
        channel = Mock(spec=discord.TextChannel)
        channel.id = 7133
        channel.name = "general"
        channel.guild = guild
        channel.slowmode_delay = 11
        channel.edit = AsyncMock()

        async with sessions() as session:
            service = ChannelManagementService(session)
            service._authorize = AsyncMock(return_value=guild.me)
            await service.lockdown_slowmode(channel, actor, 90)
            channel.slowmode_delay = 90
            assert await service.lockdown_slowmode(channel, actor, 0) is True
            assert channel.edit.await_args.kwargs["slowmode_delay"] == 11
            assert await session.scalar(select(ChannelLockdownSlowmodeState)) is None
            assert await session.scalar(select(AuditLogEntry).where(
                AuditLogEntry.event_type == "channel_lockdown_slowmode_restored",
                AuditLogEntry.resource_id == channel.id,
            )) is not None
    finally:
        await engine.dispose()



def test_full_lockdown_processes_child_channels_before_categories():
    """Category overwrites must not contaminate synced child recovery snapshots."""
    category = Mock(spec=discord.CategoryChannel)
    text = Mock(spec=discord.TextChannel)
    voice = Mock(spec=discord.VoiceChannel)

    ordered = lockdown_channel_order([category, text, voice])

    assert ordered == [text, voice, category]
