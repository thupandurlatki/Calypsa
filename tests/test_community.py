from __future__ import annotations

import asyncio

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



@pytest.mark.asyncio
async def test_invite_tracker_attributes_only_unambiguous_single_use_increases():
    from datetime import UTC, datetime
    from calypsa.models import GuildInviteSnapshot

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)

        baseline = [{
            "code": "Invite_One",
            "channel_id": 300,
            "inviter_id": 400,
            "uses": 3,
            "max_uses": 0,
            "max_age": 0,
            "temporary": False,
            "created_at": datetime(2026, 1, 1, tzinfo=UTC),
        }]
        async with sessions() as session:
            no_baseline = await CommunityService(session).record_member_invite(100, 499, baseline)
            assert no_baseline.source == "unknown"
            assert no_baseline.inviter_id is None

        async with sessions() as session:
            await CommunityService(session).sync_invite_snapshots(100, baseline)

        async with sessions() as session:
            one_use = await CommunityService(session).record_member_invite(
                100, 500, [{**baseline[0], "uses": 4}],
                account_created_at=datetime(2025, 1, 1, tzinfo=UTC),
            )
            assert one_use.source == "invite"
            assert one_use.invite_code == "Invite_One"
            assert one_use.inviter_id == 400

        async with sessions() as session:
            multi_use = await CommunityService(session).record_member_invite(
                100, 501, [{**baseline[0], "uses": 6}],
            )
            assert multi_use.source == "ambiguous"
            assert multi_use.invite_code is None
            assert multi_use.inviter_id is None

        async with sessions() as session:
            unavailable = await CommunityService(session).record_member_invite(
                100, 502, None,
            )
            assert unavailable.source == "unknown"
            assert unavailable.inviter_id is None

        async with sessions() as session:
            duplicate = await CommunityService(session).record_member_invite(
                100, 500, [{**baseline[0], "uses": 7}],
            )
            assert duplicate.id == one_use.id
            rows = await CommunityService(session).recent_invite_attributions(100)
            assert len(rows) == 4
            assert {row.source for row in rows} == {"invite", "ambiguous", "unknown"}
            snapshot = await session.scalar(select(GuildInviteSnapshot).where(
                GuildInviteSnapshot.guild_id == 100,
                GuildInviteSnapshot.code == "Invite_One",
            ))
            assert snapshot is not None
            assert snapshot.uses == 7
            await CommunityService(session).sync_invite_snapshots(
                100, [{**baseline[0], "uses": 5}],
            )

        async with sessions() as session:
            refreshed = await session.scalar(select(GuildInviteSnapshot).where(
                GuildInviteSnapshot.guild_id == 100,
                GuildInviteSnapshot.code == "Invite_One",
            ))
            assert refreshed is not None
            assert refreshed.uses == 7
            leaderboard = await CommunityService(session).top_invite_leaderboard(100)
            assert leaderboard == [{"inviter_id": 400, "invite_count": 1}]
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_invite_tracker_rejects_malformed_snapshot_records():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions() as session:
            service = CommunityService(session)
            with pytest.raises(ValueError, match="non-negative integer"):
                await service.sync_invite_snapshots(100, [{"code": "validCode", "uses": True}])
            with pytest.raises(ValueError, match="unsupported characters"):
                await service.sync_invite_snapshots(100, [{"code": "bad code", "uses": 0}])
            with pytest.raises(ValueError, match="boolean"):
                await service.sync_invite_snapshots(100, [{"code": "validCode", "temporary": 1}])
    finally:
        await engine.dispose()

@pytest.mark.asyncio
async def test_invite_stats_are_guild_scoped_and_count_only_confirmed_attributions():
    from datetime import UTC, datetime
    from calypsa.models import GuildMemberInviteAttribution

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)

        joined_earlier = datetime(2026, 12, 20, tzinfo=UTC)
        joined_later = datetime(2026, 12, 21, tzinfo=UTC)
        async with sessions() as session:
            session.add_all([
                GuildMemberInviteAttribution(
                    guild_id=100, member_id=501, inviter_id=400, invite_code="first",
                    source="invite", joined_at=joined_earlier,
                ),
                GuildMemberInviteAttribution(
                    guild_id=100, member_id=502, inviter_id=400, invite_code="second",
                    source="invite", joined_at=joined_later,
                ),
                GuildMemberInviteAttribution(
                    guild_id=100, member_id=503, inviter_id=400, source="ambiguous",
                    joined_at=datetime(2026, 12, 22, tzinfo=UTC),
                ),
                GuildMemberInviteAttribution(
                    guild_id=101, member_id=504, inviter_id=400, invite_code="other-guild",
                    source="invite", joined_at=datetime(2026, 12, 23, tzinfo=UTC),
                ),
                GuildMemberInviteAttribution(
                    guild_id=100, member_id=505, inviter_id=401, invite_code="other-inviter",
                    source="invite", joined_at=joined_later,
                ),
            ])
            await session.commit()

        async with sessions() as session:
            count, recent = await CommunityService(session).invite_stats_for_inviter(
                100, 400, recent_limit=5,
            )
            assert count == 2
            assert [row.member_id for row in recent] == [502, 501]
            assert {row.source for row in recent} == {"invite"}

        async with sessions() as session:
            service = CommunityService(session)
            with pytest.raises(ValueError, match="Inviter ID"):
                await service.invite_stats_for_inviter(100, 0)
            with pytest.raises(ValueError, match="between 1 and 10"):
                await service.invite_stats_for_inviter(100, 400, recent_limit=0)
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_community_report_resolution_is_audited_and_idempotent():
    """SQLite verifies service semantics; PostgreSQL row-lock concurrency is tested separately."""
    from calypsa.models import AuditLogEntry, CommunityReport

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)

        async with sessions() as session:
            report = await CommunityService(session).create_report(
                100, 200, 300, 400, 500, "private report reason",
            )
            report_id = report.id

        async with sessions() as session:
            created_event = await session.scalar(select(AuditLogEntry).where(
                AuditLogEntry.guild_id == 100,
                AuditLogEntry.event_type == "community_report_created",
                AuditLogEntry.resource_id == report_id,
            ))
            assert created_event is not None
            assert created_event.actor_id == 200
            assert created_event.target_id == 300
            assert created_event.channel_id == 400
            assert created_event.details == {"report_id": report_id, "status": "open"}
            assert "private report reason" not in str(created_event.details)

        async with sessions() as session:
            assert await CommunityService(session).resolve_report(999, report_id, 600) is None

        async with sessions() as session:
            resolved = await CommunityService(session).resolve_report(100, report_id, 600)
            assert resolved is not None
            assert resolved.status == "resolved"
            assert resolved.resolved_by == 600
            assert resolved.resolved_at is not None

            event = await session.scalar(select(AuditLogEntry).where(
                AuditLogEntry.guild_id == 100,
                AuditLogEntry.event_type == "community_report_resolved",
                AuditLogEntry.resource_id == report_id,
            ))
            assert event is not None
            assert event.actor_id == 600
            assert event.target_id == 300
            assert event.channel_id == 400
            assert event.resource_type == "community_report"
            assert event.details == {"report_id": report_id, "status": "resolved"}
            assert "private report reason" not in str(event.details)

        async with sessions() as session:
            repeated = await CommunityService(session).resolve_report(100, report_id, 601)
            events = list((await session.scalars(select(AuditLogEntry).where(
                AuditLogEntry.guild_id == 100,
                AuditLogEntry.event_type == "community_report_resolved",
                AuditLogEntry.resource_id == report_id,
            ))).all())
            persisted = await session.get(CommunityReport, report_id)
            assert repeated is not None and repeated.resolved_by == 600
            assert persisted is not None and persisted.resolved_by == 600
            assert len(events) == 1
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_community_report_resolution_rejects_invalid_ids_before_database_access():
    from unittest.mock import Mock

    service = CommunityService(Mock())
    with pytest.raises(ValueError, match="Guild ID"):
        await service.resolve_report(True, 1, 2)
    with pytest.raises(ValueError, match="Report ID"):
        await service.resolve_report(1, True, 2)
    with pytest.raises(ValueError, match="Report resolver ID"):
        await service.resolve_report(1, 2, False)


def test_report_resolution_command_is_reserved_from_custom_autoresponders():
    from calypsa.community import CUSTOM_COMMAND_RESERVED_TRIGGERS

    assert "report-resolve" in CUSTOM_COMMAND_RESERVED_TRIGGERS


@pytest.mark.asyncio
async def test_community_report_resolution_commit_failure_rolls_back_state_and_audit(monkeypatch):
    from calypsa.models import AuditLogEntry, CommunityReport

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions() as session:
            report = await CommunityService(session).create_report(
                101, 201, 301, 401, 501, "rollback report reason",
            )
            report_id = report.id

        async with sessions() as session:
            async def fail_commit():
                raise RuntimeError("forced report resolution commit failure")

            monkeypatch.setattr(session, "commit", fail_commit)
            with pytest.raises(RuntimeError, match="forced report resolution commit failure"):
                await CommunityService(session).resolve_report(101, report_id, 601)

        async with sessions() as session:
            persisted = await session.get(CommunityReport, report_id)
            resolved_events = list((await session.scalars(select(AuditLogEntry).where(
                AuditLogEntry.guild_id == 101,
                AuditLogEntry.event_type == "community_report_resolved",
                AuditLogEntry.resource_id == report_id,
            ))).all())
            assert persisted is not None
            assert persisted.status == "open"
            assert persisted.resolved_by is None
            assert persisted.resolved_at is None
            assert resolved_events == []
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_community_poll_creation_and_closure_freezes_results_and_audits_once():
    from datetime import timedelta
    from calypsa.models import AuditLogEntry, CommunityPoll

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)

        async with sessions() as session:
            poll = await CommunityService(session).create_poll(
                100, 200, 300, 400, "Favourite colour?", ["Red", "Blue"], timedelta(hours=1),
            )
            assert poll.id > 0
            created = await session.scalar(select(AuditLogEntry).where(
                AuditLogEntry.event_type == "community_poll_created",
                AuditLogEntry.resource_id == poll.id,
            ))
            assert created is not None
            assert created.actor_id == 400
            assert created.details == {"poll_id": poll.id, "option_count": 2, "duration_seconds": 3600}

        async with sessions() as session:
            closed = await CommunityService(session).close_poll(100, poll.id, 500, [7, 3])
            assert closed is not None
            assert closed.closed_by == 500
            assert closed.closed_at is not None
            assert closed.final_results == [7, 3]
            event = await session.scalar(select(AuditLogEntry).where(
                AuditLogEntry.event_type == "community_poll_closed",
                AuditLogEntry.resource_id == poll.id,
            ))
            assert event is not None
            assert event.actor_id == 500
            assert event.details == {"poll_id": poll.id, "status": "closed", "results": [7, 3]}

        async with sessions() as session:
            repeated = await CommunityService(session).close_poll(100, poll.id, 501, [99, 99])
            assert not session.in_transaction()
            events = list((await session.scalars(select(AuditLogEntry).where(
                AuditLogEntry.event_type == "community_poll_closed",
                AuditLogEntry.resource_id == poll.id,
            ))).all())
            persisted = await session.get(CommunityPoll, poll.id)
            assert repeated is not None and repeated.closed_by == 500
            assert repeated.final_results == [7, 3]
            assert persisted is not None and persisted.final_results == [7, 3]
            assert len(events) == 1
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_community_poll_close_rejects_malformed_results_without_mutation():
    from datetime import timedelta
    from calypsa.models import CommunityPoll

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions() as session:
            poll = await CommunityService(session).create_poll(
                100, 200, 300, 400, "Question", ["A", "B"], timedelta(minutes=5),
            )
            poll_id = poll.id
            with pytest.raises(ValueError, match="one non-negative count"):
                await CommunityService(session).close_poll(100, poll_id, 500, [1])
            assert not session.in_transaction()
            persisted = await session.get(CommunityPoll, poll_id)
            assert persisted is not None
            assert persisted.closed_at is None
            assert persisted.final_results is None
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_community_poll_creation_rolls_back_when_flush_is_cancelled(monkeypatch):
    from datetime import timedelta
    from calypsa.models import AuditLogEntry, CommunityPoll

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions() as session:
            original_flush = session.flush

            async def cancel_flush(*args, **kwargs):
                # Simulate cancellation after the INSERT has reached the DB but
                # before flush returns to the service method.
                await original_flush(*args, **kwargs)
                raise asyncio.CancelledError

            monkeypatch.setattr(session, "flush", cancel_flush)
            with pytest.raises(asyncio.CancelledError):
                await CommunityService(session).create_poll(
                    100, 200, 300, 400, "Question", ["A", "B"], timedelta(minutes=5),
                )
            assert not session.in_transaction()

        async with sessions() as session:
            assert await session.scalar(select(CommunityPoll)) is None
            assert await session.scalar(select(AuditLogEntry).where(
                AuditLogEntry.event_type == "community_poll_created",
            )) is None
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_community_poll_close_rolls_back_when_commit_is_cancelled(monkeypatch):
    from datetime import timedelta
    from calypsa.models import AuditLogEntry, CommunityPoll

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions() as session:
            poll = await CommunityService(session).create_poll(
                100, 200, 300, 400, "Question", ["A", "B"], timedelta(minutes=5),
            )
            poll_id = poll.id
            async def cancel_commit(*args, **kwargs):
                raise asyncio.CancelledError

            monkeypatch.setattr(session, "commit", cancel_commit)
            with pytest.raises(asyncio.CancelledError):
                await CommunityService(session).close_poll(100, poll_id, 500, [4, 2])
            assert not session.in_transaction()

        async with sessions() as session:
            persisted = await session.get(CommunityPoll, poll_id)
            events = list((await session.scalars(select(AuditLogEntry).where(
                AuditLogEntry.event_type == "community_poll_closed",
                AuditLogEntry.resource_id == poll_id,
            ))).all())
            assert persisted is not None
            assert persisted.closed_by is None
            assert persisted.closed_at is None
            assert persisted.final_results is None
            assert events == []
    finally:
        await engine.dispose()
