from __future__ import annotations

import asyncio
import os

import pytest
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from calypsa.automod import AutoModService
from calypsa.models import (
    AuditLogEntry,
    AutoModActionPolicy,
    AutoModRule,
    GuildAutoModSettings,
)


pytestmark = pytest.mark.asyncio


def _database_url() -> str:
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL is required for PostgreSQL concurrency coverage.")
    return url


async def _clear_guild(session_factory, guild_id: int) -> None:
    async with session_factory() as session, session.begin():
        await session.execute(delete(AuditLogEntry).where(AuditLogEntry.guild_id == guild_id))
        await session.execute(delete(AutoModActionPolicy).where(AutoModActionPolicy.guild_id == guild_id))
        await session.execute(delete(AutoModRule).where(AutoModRule.guild_id == guild_id))
        await session.execute(delete(GuildAutoModSettings).where(GuildAutoModSettings.guild_id == guild_id))


async def test_concurrent_initial_automod_settings_writes_merge_without_duplicate_rows():
    engine = create_async_engine(_database_url(), pool_size=10, max_overflow=0)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    guild_id = 8_000_000_000_000_000_541
    actor_id = guild_id + 1

    async def configure_threshold():
        async with session_factory() as session:
            await AutoModService(session).configure(
                guild_id, actor_id, spam_threshold=8, block_links=True,
            )

    async def enable_automod():
        async with session_factory() as session:
            await AutoModService(session).set_enabled(guild_id, actor_id, True)

    try:
        await _clear_guild(session_factory, guild_id)
        await asyncio.wait_for(asyncio.gather(
            configure_threshold(),
            enable_automod(),
        ), timeout=15)

        async with session_factory() as session:
            settings = await session.get(GuildAutoModSettings, guild_id)
            assert settings is not None
            assert settings.enabled is True
            assert settings.spam_threshold == 8
            assert settings.block_links is True

            events = list((await session.scalars(select(AuditLogEntry).where(
                AuditLogEntry.guild_id == guild_id,
                AuditLogEntry.event_type.in_(["automod_enabled", "automod_settings_updated"]),
            ))).all())
            assert len(events) == 2
    finally:
        await _clear_guild(session_factory, guild_id)
        await engine.dispose()


async def test_concurrent_initial_automod_action_policy_writes_update_one_policy_row():
    engine = create_async_engine(_database_url(), pool_size=10, max_overflow=0)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    guild_id = 8_000_000_000_000_000_551
    actor_id = guild_id + 1

    async def configure_timeout():
        async with session_factory() as session:
            await AutoModService(session).configure_action_policy(
                guild_id, actor_id, "anti_spam", "timeout", 15,
            )

    async def configure_delete():
        async with session_factory() as session:
            await AutoModService(session).configure_action_policy(
                guild_id, actor_id, "anti_spam", "delete",
            )

    try:
        await _clear_guild(session_factory, guild_id)
        await asyncio.wait_for(asyncio.gather(
            configure_timeout(),
            configure_delete(),
        ), timeout=15)

        async with session_factory() as session:
            policies = list((await session.scalars(select(AutoModActionPolicy).where(
                AutoModActionPolicy.guild_id == guild_id,
                AutoModActionPolicy.rule_type == "anti_spam",
            ))).all())
            assert len(policies) == 1
            assert (policies[0].action, policies[0].timeout_seconds) in {
                ("timeout", 900), ("delete", None),
            }
            events = list((await session.scalars(select(AuditLogEntry).where(
                AuditLogEntry.guild_id == guild_id,
                AuditLogEntry.event_type == "automod_action_policy_updated",
            ))).all())
            assert len(events) == 2
    finally:
        await _clear_guild(session_factory, guild_id)
        await engine.dispose()


async def test_concurrent_duplicate_automod_rule_adds_return_one_clean_duplicate_error():
    engine = create_async_engine(_database_url(), pool_size=10, max_overflow=0)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    guild_id = 8_000_000_000_000_000_561
    actor_id = guild_id + 1

    async def add_rule():
        async with session_factory() as session:
            return await AutoModService(session).add_rule(
                guild_id, "domain", "Example.com", actor_id,
            )

    try:
        await _clear_guild(session_factory, guild_id)
        results = await asyncio.wait_for(asyncio.gather(
            add_rule(), add_rule(), return_exceptions=True,
        ), timeout=15)
        assert sum(not isinstance(item, BaseException) for item in results) == 1
        errors = [item for item in results if isinstance(item, BaseException)]
        assert len(errors) == 1
        assert isinstance(errors[0], ValueError)
        assert "already exists" in str(errors[0])

        async with session_factory() as session:
            rules = list((await session.scalars(select(AutoModRule).where(
                AutoModRule.guild_id == guild_id,
                AutoModRule.rule_type == "domain",
                AutoModRule.value == "example.com",
            ))).all())
            assert len(rules) == 1
            events = list((await session.scalars(select(AuditLogEntry).where(
                AuditLogEntry.guild_id == guild_id,
                AuditLogEntry.event_type == "automod_rule_added",
            ))).all())
            assert len(events) == 1
    finally:
        await _clear_guild(session_factory, guild_id)
        await engine.dispose()
