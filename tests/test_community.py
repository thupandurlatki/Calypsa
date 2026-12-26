from __future__ import annotations

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from calypsa.community import CommunityService
from calypsa.models import Base, MemberAFK


@pytest.mark.asyncio
async def test_community_channel_configuration_preserves_untouched_fields():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)

        async with sessions() as session:
            service = CommunityService(session)
            first = await service.configure_channel(
                100, 200, suggestions=300, reports=400,
            )
            assert (first.suggestion_channel_id, first.report_channel_id) == (300, 400)

        async with sessions() as session:
            updated = await CommunityService(session).configure_channel(
                100, 201, suggestions=301,
            )
            assert (updated.suggestion_channel_id, updated.report_channel_id) == (301, 400)
            assert updated.updated_by == 201

        async with sessions() as session:
            cleared = await CommunityService(session).configure_channel(
                100, 202, clear_suggestions=True,
            )
            assert cleared.suggestion_channel_id is None
            assert cleared.report_channel_id == 400
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_afk_upsert_updates_existing_member_and_clear_is_idempotent():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)

        async with sessions() as session:
            first = await CommunityService(session).set_afk(100, 200, "  away  ")
            first_id = first.id
            assert first.reason == "away"

        async with sessions() as session:
            updated = await CommunityService(session).set_afk(100, 200, "back later")
            assert updated.id == first_id
            assert updated.reason == "back later"

        async with sessions() as session:
            other_guild = await CommunityService(session).set_afk(101, 200, "other guild")
            rows = list((await session.scalars(
                select(MemberAFK).where(MemberAFK.user_id == 200)
            )).all())
            assert len(rows) == 2
            assert {row.guild_id for row in rows} == {100, 101}
            assert other_guild.guild_id == 101

        async with sessions() as session:
            service = CommunityService(session)
            assert await service.clear_afk(100, 200) is True
            assert await service.clear_afk(100, 200) is False
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_afk_reason_validation_happens_before_database_access():
    from unittest.mock import Mock

    service = CommunityService(Mock())
    with pytest.raises(ValueError, match="reason must be a string"):
        await service.set_afk(100, 200, None)
    with pytest.raises(ValueError, match="Guild ID"):
        await service.set_afk(True, 200, "AFK")
    with pytest.raises(ValueError, match="Member ID"):
        await service.set_afk(100, False, "AFK")


@pytest.mark.asyncio
async def test_community_greetings_are_audited_and_partial_updates_preserve_existing_fields():
    from calypsa.models import AuditLogEntry

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)

        async with sessions() as session:
            first = await CommunityService(session).configure_community_settings(
                100, 200,
                suggestions=300, reports=400,
                welcome_channel_id=500, welcome_message="Welcome {mention} to {server}",
                welcome_dm_message="Hello {user}", welcome_include_bots=False,
                leave_channel_id=600, leave_message="{user} left {server}",
                boost_channel_id=700, boost_message="Thanks {mention} for boosting!",
            )
            assert (first.suggestion_channel_id, first.report_channel_id) == (300, 400)
            assert (first.welcome_channel_id, first.leave_channel_id, first.boost_channel_id) == (500, 600, 700)
            assert first.welcome_include_bots is False
            event = await session.scalar(select(AuditLogEntry).where(
                AuditLogEntry.guild_id == 100,
                AuditLogEntry.event_type == "community_greetings_configured",
            ))
            assert event is not None and event.actor_id == 200
            assert "Welcome {mention}" not in str(event.details)
            assert event.details["welcome_template_length"] == len("Welcome {mention} to {server}")

        async with sessions() as session:
            patched = await CommunityService(session).configure_community_settings(
                100, 201, suggestions=301, update_fields={"suggestion_channel_id"},
            )
            assert patched.suggestion_channel_id == 301
            assert patched.report_channel_id == 400
            assert patched.welcome_channel_id == 500
            assert patched.welcome_message == "Welcome {mention} to {server}"

        async with sessions() as session:
            cleared = await CommunityService(session).configure_community_settings(
                100, 202, welcome_channel_id=None, welcome_message=None, welcome_dm_message=None,
                update_fields={"welcome_channel_id", "welcome_message", "welcome_dm_message"},
            )
            assert cleared.welcome_channel_id is None
            assert cleared.welcome_message is None
            assert cleared.welcome_dm_message is None
            assert cleared.leave_message == "{user} left {server}"
            assert cleared.boost_message == "Thanks {mention} for boosting!"
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_community_greeting_service_rejects_oversized_templates_and_non_boolean_flags():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions() as session:
            service = CommunityService(session)
            with pytest.raises(ValueError, match="1,500"):
                await service.configure_community_settings(
                    100, 200, welcome_channel_id=300, welcome_message="x" * 1501,
                )
            with pytest.raises(ValueError, match="boolean"):
                await service.configure_community_settings(
                    100, 200, welcome_include_bots=1,
                )
    finally:
        await engine.dispose()
