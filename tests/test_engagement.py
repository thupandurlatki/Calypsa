from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from calypsa.engagement import EngagementError, EngagementService
from calypsa.models import Base


GUILD_ID = 8_000_000_000_000_009_001
ACTOR_ID = GUILD_ID + 1


@pytest.mark.asyncio
async def test_welcome_rendering_and_configuration():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions() as session:
            service = EngagementService(session)
            item = await service.configure_welcome(
                GUILD_ID, ACTOR_ID,
                enabled=True,
                join_channel_id=GUILD_ID + 10,
                join_message="Welcome {user} to {guild} — member #{member_count}.",
                leave_channel_id=None,
                leave_message=None,
                boost_channel_id=GUILD_ID + 11,
                boost_message="Thanks {user_id}!",
            )
            assert item.enabled is True
            assert item.join_channel_id == GUILD_ID + 10
            rendered = service.render_message(
                item.join_message or "",
                user_mention="<@123>",
                user_id=123,
                guild_name="Example",
                member_count=42,
                channel_name="general",
            )
            assert rendered == "Welcome <@123> to Example — member #42."
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_invite_tracking_stats_handle_fake_and_left_members():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions() as session:
            service = EngagementService(session)
            await service.configure_invite_tracking(
                GUILD_ID, ACTOR_ID, enabled=True, fake_delay_days=7, count_rejoins=False,
            )
            await service.record_join(
                GUILD_ID, GUILD_ID + 10, inviter_id=GUILD_ID + 20,
                invite_code="abc123", join_type="invite", fake=False,
            )
            await service.record_join(
                GUILD_ID, GUILD_ID + 11, inviter_id=GUILD_ID + 20,
                invite_code="abc123", join_type="invite", fake=True,
            )
            await service.record_leave(GUILD_ID, GUILD_ID + 10)
            stats = await service.invite_stats(GUILD_ID)
            assert stats["total_joins"] == 2
            assert stats["fake_joins"] == 1
            assert stats["left_members"] == 1
            assert stats["retained_joins"] == 1
            assert stats["top_inviters"][0] == {"user_id": str(GUILD_ID + 20), "joins": 2}
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_counter_and_custom_command_validation():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions() as session:
            service = EngagementService(session)
            counter = await service.upsert_counter(
                GUILD_ID, ACTOR_ID, GUILD_ID + 100, "members", "Members: {value}",
            )
            assert counter.metric == "members"
            with pytest.raises(EngagementError):
                await service.upsert_counter(
                    GUILD_ID, ACTOR_ID, GUILD_ID + 101, "members", "Members",
                )

            custom = await service.upsert_custom_command(
                GUILD_ID, ACTOR_ID, "rules", "Please read {guild} rules, {user}.", 10,
            )
            assert custom.trigger == "rules"
            found = await service.get_custom_command(GUILD_ID, ";rules")
            assert found is not None
            assert found.response == "Please read {guild} rules, {user}."
            with pytest.raises(EngagementError):
                await service.upsert_custom_command(
                    GUILD_ID, ACTOR_ID, "bad trigger", "nope",
                )
            assert await service.delete_custom_command(GUILD_ID, "rules") is True
            assert await service.get_custom_command(GUILD_ID, "rules") is None
    finally:
        await engine.dispose()
