from __future__ import annotations

import asyncio
import os

import pytest
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from calypsa.community import CommunityService
from calypsa.models import Base, GuildCommunitySettings, MemberAFK


pytestmark = pytest.mark.asyncio


def _database_url() -> str:
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL is required for PostgreSQL concurrency coverage.")
    return url


async def _clear_records(session_factory, guild_id: int) -> None:
    async with session_factory() as session, session.begin():
        await session.execute(delete(MemberAFK).where(MemberAFK.guild_id == guild_id))
        await session.execute(
            delete(GuildCommunitySettings).where(GuildCommunitySettings.guild_id == guild_id)
        )


async def test_concurrent_first_community_writes_are_atomic_and_merge_independent_fields():
    engine = create_async_engine(_database_url(), pool_size=10, max_overflow=0)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    guild_id = 8_000_000_000_000_000_881
    actor_a, actor_b = guild_id + 1, guild_id + 2
    user_id = guild_id + 3
    try:
        await _clear_records(session_factory, guild_id)

        async def configure_suggestions() -> None:
            async with session_factory() as session:
                await CommunityService(session).configure_channel(
                    guild_id, actor_a, suggestions=8_000_000_000_000_891,
                )

        async def configure_reports() -> None:
            async with session_factory() as session:
                await CommunityService(session).configure_channel(
                    guild_id, actor_b, reports=8_000_000_000_000_892,
                )

        await asyncio.wait_for(asyncio.gather(
            configure_suggestions(),
            configure_reports(),
        ), timeout=15)

        async with session_factory() as session:
            settings = await session.get(GuildCommunitySettings, guild_id)
            assert settings is not None
            assert settings.suggestion_channel_id == 8_000_000_000_000_891
            assert settings.report_channel_id == 8_000_000_000_000_892
            assert settings.updated_by in {actor_a, actor_b}

        async def set_afk(reason: str) -> None:
            async with session_factory() as session:
                await CommunityService(session).set_afk(guild_id, user_id, reason)

        await asyncio.wait_for(asyncio.gather(
            set_afk("Concurrent first status A"),
            set_afk("Concurrent first status B"),
        ), timeout=15)

        async with session_factory() as session:
            rows = list((await session.scalars(
                select(MemberAFK).where(
                    MemberAFK.guild_id == guild_id,
                    MemberAFK.user_id == user_id,
                )
            )).all())
            assert len(rows) == 1
            assert rows[0].reason in {
                "Concurrent first status A",
                "Concurrent first status B",
            }
    finally:
        await _clear_records(session_factory, guild_id)
        await engine.dispose()
