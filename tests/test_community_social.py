from __future__ import annotations

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from calypsa.community import CommunityService
from calypsa.models import Base

GUILD_ID = 8_000_000_000_000_009_001
ACTOR_ID = GUILD_ID + 1


@pytest.mark.asyncio
async def test_social_service_counters_and_custom_commands_are_guild_scoped():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions() as session:
            service = CommunityService(session)
            row = await service.upsert_counter(
                GUILD_ID, ACTOR_ID, GUILD_ID + 100, "members", "{metric}: {value}",
            )
            assert row.metric == "members"
            assert (await service.list_counters(GUILD_ID))[0].channel_id == GUILD_ID + 100

            command = await service.upsert_custom_command(
                GUILD_ID, ACTOR_ID, "rules", "Read {server} rules, {mention}.", 15,
            )
            assert command.trigger == "rules"
            assert (await service.get_custom_command(GUILD_ID, ";rules")) is not None
            assert await service.get_custom_command(GUILD_ID + 999, "rules") is None

            with pytest.raises(ValueError):
                await service.upsert_counter(
                    GUILD_ID, ACTOR_ID, GUILD_ID + 101, "invalid", "{value}",
                )
            with pytest.raises(ValueError):
                await service.upsert_custom_command(
                    GUILD_ID, ACTOR_ID, "bad trigger", "nope",
                )
            with pytest.raises(ValueError, match="reserved"):
                await service.upsert_custom_command(
                    GUILD_ID, ACTOR_ID, "help", "nope",
                )
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_starboard_and_sticky_configuration_round_trip():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions() as session:
            service = CommunityService(session)

            starboard = await service.configure_starboard(
                GUILD_ID, ACTOR_ID, enabled=True,
                channel_id=GUILD_ID + 200, emoji="⭐", threshold=5,
            )
            assert starboard.enabled is True
            assert starboard.threshold == 5
            assert (await service.get_starboard_settings(GUILD_ID)).channel_id == GUILD_ID + 200

            first_entry = await service.upsert_starboard_entry(
                GUILD_ID, GUILD_ID + 300, GUILD_ID + 200, ACTOR_ID, 5, GUILD_ID + 400,
            )
            updated_entry = await service.upsert_starboard_entry(
                GUILD_ID, GUILD_ID + 300, GUILD_ID + 200, ACTOR_ID, 7, GUILD_ID + 401,
            )
            assert updated_entry.id == first_entry.id
            assert updated_entry.reaction_count == 7
            assert updated_entry.starboard_message_id == GUILD_ID + 401

            sticky = await service.configure_sticky(
                GUILD_ID, ACTOR_ID, GUILD_ID + 201, "Read the rules before chatting.",
            )
            assert sticky.enabled is True
            assert sticky.message_id is None
            assert (await service.list_sticky(GUILD_ID))[0].content == "Read the rules before chatting."

            assert await service.remove_sticky(GUILD_ID, GUILD_ID + 201) is True
            assert await service.remove_sticky(GUILD_ID, GUILD_ID + 201) is False

            with pytest.raises(ValueError):
                await service.configure_starboard(
                    GUILD_ID, ACTOR_ID, enabled=True,
                    channel_id=GUILD_ID + 200, emoji="⭐", threshold=0,
                )
            with pytest.raises(ValueError):
                await service.configure_sticky(
                    GUILD_ID, ACTOR_ID, GUILD_ID + 202, "",
                )
    finally:
        await engine.dispose()


def test_community_template_rendering_never_executes_expressions():
    class FakeAuthor:
        id = 123
        name = "alice"
        display_name = "Alice"
        mention = "<@123>"

    class FakeGuild:
        id = GUILD_ID
        name = "Example"
        member_count = 42

    class FakeChannel:
        name = "general"

    rendered = CommunityService.render_template(
        "Hello {mention} / {username} / {server} / {member_count} / {channel} / {1+1}",
        FakeAuthor(),
        FakeGuild(),
        FakeChannel(),
    )
    assert "<@123>" in rendered
    assert "alice" in rendered
    assert "Example" in rendered
    assert "42" in rendered
    assert "general" in rendered
    assert "{1+1}" in rendered


def test_custom_command_cooldown_cache_prunes_expired_and_caps_growth():
    from calypsa.bot import CalypsaBot

    bot = object.__new__(CalypsaBot)
    bot._custom_command_cooldowns = {
        (1, index, "rules"): (1000.0 if index < 3 else 9500.0)
        for index in range(10005)
    }
    removed = bot._prune_custom_command_cooldowns(now=10000.0)
    assert removed == 5
    assert len(bot._custom_command_cooldowns) == 10000
    assert all(timestamp > 2800.0 for timestamp in bot._custom_command_cooldowns.values())


@pytest.mark.asyncio
async def test_starboard_upsert_atomically_updates_conflicting_projection():
    # Use SQLAlchemy's default expire_on_commit=True to exercise the same
    # identity-map behavior as production sessions.
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions() as session:
            service = CommunityService(session)
            first = await service.upsert_starboard_entry(
                GUILD_ID, GUILD_ID + 500, GUILD_ID + 200, ACTOR_ID, 3, GUILD_ID + 600,
            )
            updated = await service.upsert_starboard_entry(
                GUILD_ID, GUILD_ID + 500, GUILD_ID + 201, ACTOR_ID + 1, 7, GUILD_ID + 601,
            )
            assert updated.id == first.id
            assert updated.guild_id == GUILD_ID
            assert updated.message_id == GUILD_ID + 500
            assert updated.channel_id == GUILD_ID + 201
            assert updated.author_id == ACTOR_ID + 1
            assert updated.reaction_count == 7
            assert updated.starboard_message_id == GUILD_ID + 601
    finally:
        await engine.dispose()
