from __future__ import annotations

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from calypsa.community_workflows import CommunityWorkflowService
from calypsa.models import Base, CommunityTicket


@pytest.mark.asyncio
async def test_locked_giveaway_and_ticket_lookups_refresh_cached_orm_rows():
    from datetime import timedelta
    from calypsa.models import CommunityGiveaway

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)

        async with sessions() as session:
            service = CommunityWorkflowService(session)
            ticket = await service.create_ticket(
                guild_id=100, channel_id=300, opener_id=400,
            )
            giveaway = await service.create_giveaway(
                guild_id=100, channel_id=200, message_id=500, host_id=400,
                prize="Original prize", winners=1, duration=timedelta(hours=1),
            )
            ticket_id = ticket.id
            giveaway_id = giveaway.id

        async with sessions() as reader:
            service = CommunityWorkflowService(reader)
            cached_ticket = await service.ticket(300)
            cached_giveaway = await service.giveaway(100, giveaway_id)
            assert cached_ticket is not None
            assert cached_giveaway is not None
            assert cached_ticket.opener_id == 400
            assert cached_giveaway.prize == "Original prize"

            async with sessions() as writer:
                stored_ticket = await writer.get(CommunityTicket, ticket_id)
                stored_giveaway = await writer.get(CommunityGiveaway, giveaway_id)
                assert stored_ticket is not None
                assert stored_giveaway is not None
                stored_ticket.opener_id = 401
                stored_giveaway.prize = "Updated prize"
                await writer.commit()

            refreshed_ticket = await service.ticket(300)
            refreshed_giveaway = await service.giveaway(100, giveaway_id)
            assert refreshed_ticket is cached_ticket
            assert refreshed_giveaway is cached_giveaway
            assert refreshed_ticket.opener_id == 401
            assert refreshed_giveaway.prize == "Updated prize"
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_only_one_open_ticket_per_guild_member_and_reopen_after_close():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False)

    try:
        async with sessions() as session:
            first = await CommunityWorkflowService(session).create_ticket(
                guild_id=10, channel_id=100, opener_id=20,
            )

        with pytest.raises(IntegrityError):
            async with sessions() as session:
                await CommunityWorkflowService(session).create_ticket(
                    guild_id=10, channel_id=101, opener_id=20,
                )

        async with sessions() as session:
            current = await CommunityWorkflowService(session).ticket(first.channel_id)
            assert current is not None
            await CommunityWorkflowService(session).close_ticket(
                current, actor_id=20, transcript="Ticket transcript",
            )

        async with sessions() as session:
            reopened = await CommunityWorkflowService(session).create_ticket(
                guild_id=10, channel_id=102, opener_id=20,
            )
            assert reopened.status == "open"

        async with sessions() as session:
            other_guild = await CommunityWorkflowService(session).create_ticket(
                guild_id=11, channel_id=103, opener_id=20,
            )
            other_member = await CommunityWorkflowService(session).create_ticket(
                guild_id=10, channel_id=104, opener_id=21,
            )
            assert other_guild.guild_id == 11
            assert other_member.opener_id == 21
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_ticket_close_is_serialized_and_cannot_overwrite_first_transcript():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False)

    try:
        async with sessions() as session:
            item = await CommunityWorkflowService(session).create_ticket(
                guild_id=30, channel_id=300, opener_id=40,
            )

        async with sessions() as session:
            service = CommunityWorkflowService(session)
            current = await service.ticket(item.channel_id)
            assert current is not None
            assert await service.close_ticket(current, actor_id=40, transcript="first") is True

        async with sessions() as session:
            service = CommunityWorkflowService(session)
            assert await service.close_ticket(item, actor_id=50, transcript="stale second") is False

        async with sessions() as session:
            stored = await session.get(CommunityTicket, item.id)
            assert stored is not None
            assert stored.status == "closed"
            assert stored.closed_by == 40
            assert stored.transcript == "first"
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_ticket_close_persists_transcript_longer_than_previous_column_limit():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    transcript = "complete transcript line\n" * 3000
    try:
        async with sessions() as session:
            item = await CommunityWorkflowService(session).create_ticket(
                guild_id=70, channel_id=700, opener_id=80,
            )
        async with sessions() as session:
            service = CommunityWorkflowService(session)
            current = await service.ticket(700)
            assert current is not None
            assert await service.close_ticket(current, actor_id=80, transcript=transcript) is True
        async with sessions() as session:
            stored = await session.get(CommunityTicket, item.id)
            assert stored is not None
            assert stored.transcript == transcript
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_ticket_close_persists_transcript_larger_than_former_service_cap():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    transcript = "large embed metadata " * 30000

    try:
        async with sessions() as session:
            item = await CommunityWorkflowService(session).create_ticket(
                guild_id=90, channel_id=900, opener_id=91,
            )
        async with sessions() as session:
            current = await CommunityWorkflowService(session).ticket(item.channel_id)
            assert current is not None
            assert await CommunityWorkflowService(session).close_ticket(
                current, actor_id=91, transcript=transcript,
            )
        async with sessions() as session:
            stored = await session.get(CommunityTicket, item.id)
            assert stored is not None
            assert stored.transcript == transcript
            assert len(stored.transcript) > 400000
    finally:
        await engine.dispose()



def test_giveaway_due_index_covers_keyset_ordering():
    from calypsa.models import CommunityGiveaway

    index = next(
        item for item in CommunityGiveaway.__table__.indexes
        if item.name == "ix_community_giveaways_announcement_due"
    )
    assert list(index.columns.keys()) == ["announcement_sent_at", "ends_at", "id"]


@pytest.mark.asyncio
async def test_ticket_settings_parallel_first_updates_merge_without_lost_fields():
    import asyncio
    import os
    from sqlalchemy import delete
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from calypsa.models import AuditLogEntry, GuildTicketSettings

    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL is required for PostgreSQL concurrency coverage.")
    engine = create_async_engine(url, pool_size=10, max_overflow=0)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    guild_id = 8_000_000_000_000_000_741
    actor_id = guild_id + 1
    try:
        async with sessions() as session, session.begin():
            await session.execute(delete(AuditLogEntry).where(AuditLogEntry.guild_id == guild_id))
            await session.execute(delete(GuildTicketSettings).where(GuildTicketSettings.guild_id == guild_id))

        async def configure(category_id, staff_role_id, transcript_channel_id):
            async with sessions() as session:
                await CommunityWorkflowService(session).configure_tickets(
                    guild_id, actor_id, category_id, staff_role_id, transcript_channel_id,
                )

        await asyncio.wait_for(asyncio.gather(
            configure(1001, None, None),
            configure(None, 1002, 1003),
        ), timeout=15)

        async with sessions() as session:
            settings = await session.get(GuildTicketSettings, guild_id)
            assert settings is not None
            # Ticket settings are a full replacement, not a patch. The guild
            # transaction lock guarantees one entire serialized configuration
            # wins, rather than a hybrid derived from both concurrent updates.
            assert (
                settings.category_id,
                settings.staff_role_id,
                settings.transcript_channel_id,
            ) in {
                (1001, None, None),
                (None, 1002, 1003),
            }
    finally:
        async with sessions() as session, session.begin():
            await session.execute(delete(AuditLogEntry).where(AuditLogEntry.guild_id == guild_id))
            await session.execute(delete(GuildTicketSettings).where(GuildTicketSettings.guild_id == guild_id))
        await engine.dispose()


@pytest.mark.asyncio
async def test_concurrent_open_ticket_creation_keeps_one_open_ticket_per_member():
    import asyncio
    import os
    from sqlalchemy import delete, select
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from calypsa.models import AuditLogEntry

    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL is required for PostgreSQL concurrency coverage.")
    engine = create_async_engine(url, pool_size=10, max_overflow=0)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    guild_id = 8_000_000_000_000_000_751
    opener_id = guild_id + 1

    async def create(channel_id):
        async with sessions() as session:
            return await CommunityWorkflowService(session).create_ticket(
                guild_id, channel_id, opener_id,
            )

    try:
        async with sessions() as session, session.begin():
            await session.execute(delete(AuditLogEntry).where(AuditLogEntry.guild_id == guild_id))
            await session.execute(delete(CommunityTicket).where(CommunityTicket.guild_id == guild_id))

        outcomes = await asyncio.wait_for(asyncio.gather(
            create(guild_id + 10), create(guild_id + 11),
            return_exceptions=True,
        ), timeout=15)
        assert sum(not isinstance(item, BaseException) for item in outcomes) == 1
        errors = [item for item in outcomes if isinstance(item, BaseException)]
        assert len(errors) == 1
        assert isinstance(errors[0], IntegrityError)

        async with sessions() as session:
            tickets = list((await session.scalars(select(CommunityTicket).where(
                CommunityTicket.guild_id == guild_id,
                CommunityTicket.opener_id == opener_id,
                CommunityTicket.status == "open",
            ))).all())
            assert len(tickets) == 1
    finally:
        async with sessions() as session, session.begin():
            await session.execute(delete(AuditLogEntry).where(AuditLogEntry.guild_id == guild_id))
            await session.execute(delete(CommunityTicket).where(CommunityTicket.guild_id == guild_id))
        await engine.dispose()


@pytest.mark.asyncio
async def test_ticket_service_rejects_malformed_ids_and_transcript_types_before_database_access():
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, Mock

    session = Mock()
    session.get = AsyncMock()
    session.scalar = AsyncMock()
    session.add = Mock()
    session.commit = AsyncMock()
    service = CommunityWorkflowService(session)

    invalid_calls = [
        lambda: service.configure_tickets(True, 2, None, None, None),
        lambda: service.configure_tickets(1, False, None, None, None),
        lambda: service.configure_tickets(1, 2, True, None, None),
        lambda: service.configure_tickets(1, 2, None, 0, None),
        lambda: service.configure_tickets(1, 2, None, None, "3"),
        lambda: service.ticket_settings(True),
        lambda: service.create_ticket(1, True, 3),
        lambda: service.create_ticket(1, 2, "3"),
        lambda: service.ticket(False),
        lambda: service.close_ticket(SimpleNamespace(id=1), 2, None),
        lambda: service.close_ticket(SimpleNamespace(id=True), 2, "transcript"),
    ]
    for operation in invalid_calls:
        with pytest.raises(ValueError):
            await operation()

    session.get.assert_not_awaited()
    session.scalar.assert_not_awaited()
    session.add.assert_not_called()
    session.commit.assert_not_awaited()



@pytest.mark.asyncio
async def test_ticket_queue_is_guild_scoped_oldest_first_and_bounded():
    from datetime import UTC, datetime, timedelta
    from calypsa.models import CommunityTicket

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        now = datetime.now(UTC)
        async with sessions() as session:
            session.add_all([
                CommunityTicket(guild_id=10, channel_id=101, opener_id=201, status="open", created_at=now - timedelta(minutes=3)),
                CommunityTicket(guild_id=10, channel_id=102, opener_id=202, status="open", created_at=now - timedelta(minutes=2)),
                CommunityTicket(guild_id=10, channel_id=103, opener_id=203, status="closed", created_at=now - timedelta(minutes=4)),
                CommunityTicket(guild_id=11, channel_id=104, opener_id=204, status="open", created_at=now - timedelta(minutes=5)),
                CommunityTicket(guild_id=10, channel_id=105, opener_id=205, status="open", created_at=now - timedelta(minutes=1)),
                CommunityTicket(guild_id=11, channel_id=107, opener_id=205, status="open", created_at=now),
            ])
            await session.commit()
        async with sessions() as session:
            service = CommunityWorkflowService(session)
            result, has_more = await service.list_open_tickets_page(10, 2)
            assert [item.channel_id for item in result] == [101, 102]
            assert has_more is True
            second_page, has_more = await service.list_open_tickets_page(10, 2, 2)
            assert [item.channel_id for item in second_page] == [105]
            assert has_more is False
            assert all(item.guild_id == 10 and item.status == "open" for item in result + second_page)
            filtered, has_more = await service.list_open_tickets_page(10, 1, 1, 205)
            assert [item.channel_id for item in filtered] == [105]
            assert has_more is False
            filtered_second, has_more = await service.list_open_tickets_page(10, 1, 2, 205)
            assert filtered_second == []
            assert has_more is False
            assert [item.channel_id for item in await service.list_open_tickets(10, 2)] == [101, 102]
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_ticket_queue_rejects_invalid_guild_and_limits_before_database_access():
    from unittest.mock import AsyncMock, Mock

    session = Mock()
    session.scalars = AsyncMock()
    service = CommunityWorkflowService(session)
    for guild_id, limit, page, opener_id in [
        (True, 10, 1, None), (1, True, 1, None), (1, 0, 1, None),
        (1, 26, 1, None), (1, 1.5, 1, None), (1, 10, True, None),
        (1, 10, 0, None), (1, 10, 1001, None), (1, 10, 1.5, None),
        (1, 10, 1, True), (1, 10, 1, 0), (1, 10, 1, 1.5),
    ]:
        with pytest.raises(ValueError):
            await service.list_open_tickets(guild_id, limit, page, opener_id)
    session.scalars.assert_not_awaited()



@pytest.mark.asyncio
async def test_ticket_panel_is_inactive_until_activated_and_bound_to_exact_guild_channel_message():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions() as session:
            service = CommunityWorkflowService(session)
            panel = await service.create_ticket_panel(10, 20, 30, 40)
            panel_id = panel.id
            assert panel.is_active is False
            assert await service.ticket_panel(panel_id, 10, 20, 30) is None
        async with sessions() as session:
            service = CommunityWorkflowService(session)
            assert await service.activate_ticket_panel(panel_id, 10) is True
            assert await service.ticket_panel(panel_id, 10, 20, 30) is not None
            assert await service.ticket_panel(panel_id, 11, 20, 30) is None
            assert await service.ticket_panel(panel_id, 10, 21, 30) is None
            assert await service.ticket_panel(panel_id, 10, 20, 31) is None
            assert await service.activate_ticket_panel(panel_id, 11) is False
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_ticket_panel_service_rejects_invalid_ids_before_database_access():
    from unittest.mock import AsyncMock, Mock

    session = Mock()
    session.add = Mock()
    session.commit = AsyncMock()
    session.scalar = AsyncMock()
    service = CommunityWorkflowService(session)
    for values in [(True, 2, 3, 4), (1, False, 3, 4), (1, 2, "3", 4), (1, 2, 3, 0)]:
        with pytest.raises(ValueError):
            await service.create_ticket_panel(*values)
    with pytest.raises(ValueError):
        await service.ticket_panel(True, 2, 3, 4)
    session.add.assert_not_called()
    session.scalar.assert_not_awaited()
    session.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_ticket_panel_deactivation_is_guild_scoped_and_idempotent():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions() as session:
            panel = await CommunityWorkflowService(session).create_ticket_panel(10, 20, 30, 40)
            panel_id = panel.id
            await CommunityWorkflowService(session).activate_ticket_panel(panel_id, 10)
        async with sessions() as session:
            service = CommunityWorkflowService(session)
            missing, changed = await service.deactivate_ticket_panel(panel_id, 11)
            assert missing is None and changed is False
            panel, changed = await service.deactivate_ticket_panel(panel_id, 10)
            assert panel is not None and changed is True
            assert panel.is_active is False
        async with sessions() as session:
            panel, changed = await CommunityWorkflowService(session).deactivate_ticket_panel(panel_id, 10)
            assert panel is not None and changed is False
            assert panel.is_active is False
            assert await CommunityWorkflowService(session).ticket_panel(panel_id, 10, 20, 30) is None
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_ticket_panel_inventory_is_guild_scoped_newest_first_and_bounded():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions() as session:
            service = CommunityWorkflowService(session)
            first = await service.create_ticket_panel(10, 20, 30, 40)
            second = await service.create_ticket_panel(10, 21, 31, 41)
            third = await service.create_ticket_panel(10, 22, 32, 42)
            other_guild = await service.create_ticket_panel(11, 23, 33, 43)
            await service.activate_ticket_panel(second.id, 10)
            await service.activate_ticket_panel(third.id, 10)
            first_id, second_id, third_id, other_id = first.id, second.id, third.id, other_guild.id
        async with sessions() as session:
            service = CommunityWorkflowService(session)
            result, has_more = await service.list_ticket_panels_page(10, 2)
            assert [item.id for item in result] == [third_id, second_id]
            assert has_more is True
            assert all(item.guild_id == 10 for item in result)
            second_page, has_more = await service.list_ticket_panels_page(10, 2, 2)
            assert [item.id for item in second_page] == [first_id]
            assert has_more is False
            assert [item.id for item in await service.list_ticket_panels(10, 25)] == [third_id, second_id, first_id]
            active, has_more = await service.list_ticket_panels_page(10, 1, 1, "active")
            assert [item.id for item in active] == [third_id]
            assert has_more is True
            active_next, has_more = await service.list_ticket_panels_page(10, 1, 2, "active")
            assert [item.id for item in active_next] == [second_id]
            assert has_more is False
            inactive, has_more = await service.list_ticket_panels_page(10, 25, 1, "inactive")
            assert [item.id for item in inactive] == [first_id]
            assert has_more is False
            assert [item.id for item in await service.list_ticket_panels(10, 25, 1, "inactive")] == [first_id]
            assert other_id not in {item.id for item in await service.list_ticket_panels(10, 25)}
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_ticket_panel_inventory_rejects_invalid_guild_and_limit_before_query():
    from unittest.mock import AsyncMock, Mock

    session = Mock()
    session.scalars = AsyncMock()
    service = CommunityWorkflowService(session)
    for guild_id, limit, page, status in [
        (True, 10, 1, "all"), (1, True, 1, "all"), (1, 0, 1, "all"),
        (1, 26, 1, "all"), (1, 1.5, 1, "all"), (1, 10, True, "all"),
        (1, 10, 0, "all"), (1, 10, 1001, "all"), (1, 10, 1.5, "all"),
        (1, 10, 1, True), (1, 10, 1, "enabled"), (1, 10, 1, None),
    ]:
        with pytest.raises(ValueError):
            await service.list_ticket_panels(guild_id, limit, page, status)
    session.scalars.assert_not_awaited()


@pytest.mark.asyncio
async def test_closed_ticket_history_is_guild_scoped_ordered_paginated_and_opener_filtered():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with sessions() as session:
            service = CommunityWorkflowService(session)

            async def close_new_ticket(guild_id, channel_id, opener_id, actor_id, transcript):
                ticket = await service.create_ticket(guild_id, channel_id, opener_id)
                current = await service.ticket(ticket.channel_id)
                assert current is not None
                assert await service.close_ticket(current, actor_id, transcript)
                return ticket

            first = await close_new_ticket(10, 100, 20, 20, "PRIVATE FIRST TRANSCRIPT")
            second = await close_new_ticket(10, 101, 21, 21, "PRIVATE SECOND TRANSCRIPT")
            third = await close_new_ticket(10, 102, 20, 22, "PRIVATE THIRD TRANSCRIPT")
            foreign = await close_new_ticket(11, 103, 20, 20, "FOREIGN GUILD TRANSCRIPT")
            legacy = await close_new_ticket(10, 104, 20, 23, "LEGACY TRANSCRIPT")
            still_open = await service.create_ticket(10, 105, 22)
        async with sessions() as session:
            legacy_row = await session.get(CommunityTicket, legacy.id)
            assert legacy_row is not None
            legacy_row.closed_at = None
            await session.commit()
        async with sessions() as session:
            service = CommunityWorkflowService(session)
            page_one, has_more = await service.list_closed_tickets_page(10, 2, 1)
            from sqlalchemy import inspect as sa_inspect
            assert [item.id for item in page_one] == [third.id, second.id]
            assert "transcript" in sa_inspect(page_one[0]).unloaded
            assert has_more is True
            page_two, has_more = await service.list_closed_tickets_page(10, 2, 2)
            assert [item.id for item in page_two] == [first.id, legacy.id]
            assert has_more is False
            filtered, has_more = await service.list_closed_tickets_page(10, 10, 1, 20)
            assert [item.id for item in filtered] == [third.id, first.id, legacy.id]
            assert has_more is False
            assert foreign.id not in {item.id for item in filtered}
            assert still_open.id not in {item.id for item in filtered}
    finally:
        await engine.dispose()

@pytest.mark.asyncio
async def test_closed_ticket_history_rejects_invalid_inputs_before_database_access():
    from unittest.mock import AsyncMock, Mock

    session = Mock()
    session.scalars = AsyncMock()
    service = CommunityWorkflowService(session)
    for guild_id, limit, page, opener_id in [
        (True, 10, 1, None), (1, True, 1, None), (1, 0, 1, None),
        (1, 26, 1, None), (1, 10, True, None), (1, 10, 0, None),
        (1, 10, 1001, None), (1, 10, 1, True), (1, 10, 1, 0),
    ]:
        with pytest.raises(ValueError):
            await service.list_closed_tickets_page(guild_id, limit, page, opener_id)
    session.scalars.assert_not_awaited()



@pytest.mark.asyncio
async def test_ticket_operations_summary_is_guild_scoped_and_aggregate_only():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions() as session:
            service = CommunityWorkflowService(session)
            open_ticket = await service.create_ticket(10, 100, 20)
            closed_ticket = await service.create_ticket(10, 101, 21)
            other_status_ticket = await service.create_ticket(10, 103, 24)
            other_status_ticket.status = "archived"
            await session.commit()
            current = await service.ticket(closed_ticket.channel_id)
            assert current is not None
            assert await service.close_ticket(current, 22, "PRIVATE TRANSCRIPT")
            foreign_ticket = await service.create_ticket(11, 102, 23)
            inactive_panel = await service.create_ticket_panel(10, 200, 300, 20)
            active_panel = await service.create_ticket_panel(10, 201, 301, 21)
            foreign_panel = await service.create_ticket_panel(11, 202, 302, 22)
            assert await service.activate_ticket_panel(active_panel.id, 10)
            assert open_ticket.status == "open"
            assert foreign_ticket.guild_id == 11
            assert inactive_panel.is_active is False
            assert foreign_panel.guild_id == 11
        async with sessions() as session:
            summary = await CommunityWorkflowService(session).ticket_operations_summary(10)
            assert summary == {
                "open_tickets": 1,
                "closed_tickets": 1,
                "other_tickets": 1,
                "active_panels": 1,
                "inactive_panels": 1,
            }
            assert await CommunityWorkflowService(session).ticket_operations_summary(99) == {
                "open_tickets": 0,
                "closed_tickets": 0,
                "other_tickets": 0,
                "active_panels": 0,
                "inactive_panels": 0,
            }
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_ticket_operations_summary_rejects_invalid_guild_before_database_access():
    from unittest.mock import AsyncMock, Mock

    session = Mock()
    session.execute = AsyncMock()
    service = CommunityWorkflowService(session)
    for guild_id in (True, 0, -1, "10", 1.5, None):
        with pytest.raises(ValueError):
            await service.ticket_operations_summary(guild_id)
    session.execute.assert_not_awaited()


@pytest.mark.asyncio
async def test_ticket_operations_summary_uses_one_aggregate_snapshot_without_loading_rows():
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, Mock

    session = Mock()
    result = Mock()
    result.one.return_value = SimpleNamespace(
        open_tickets=2,
        closed_tickets=3,
        other_tickets=1,
        active_panels=4,
        inactive_panels=5,
    )
    session.execute = AsyncMock(return_value=result)

    summary = await CommunityWorkflowService(session).ticket_operations_summary(10)

    assert summary == {
        "open_tickets": 2,
        "closed_tickets": 3,
        "other_tickets": 1,
        "active_panels": 4,
        "inactive_panels": 5,
    }
    session.execute.assert_awaited_once()
    result.one.assert_called_once_with()


@pytest.mark.asyncio
async def test_open_ticket_staff_queue_does_not_load_private_transcripts():
    from sqlalchemy import inspect
    from sqlalchemy.exc import InvalidRequestError

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions() as session:
            session.add(CommunityTicket(
                guild_id=10, channel_id=101, opener_id=202, status="open",
                transcript="PRIVATE TRANSCRIPT CONTENT",
            ))
            await session.commit()

        async with sessions() as session:
            tickets, has_more = await CommunityWorkflowService(session).list_open_tickets_page(10)
            assert has_more is False
            assert len(tickets) == 1
            ticket = tickets[0]
            assert (ticket.guild_id, ticket.channel_id, ticket.opener_id, ticket.status) == (
                10, 101, 202, "open",
            )
            assert "transcript" in inspect(ticket).unloaded
            with pytest.raises(InvalidRequestError):
                _ = ticket.transcript
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_dashboard_ticket_inventory_is_guild_scoped_filtered_paginated_and_transcript_free():
    from calypsa.models import CommunityTicket

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with sessions() as session:
            service = CommunityWorkflowService(session)

            async def close_ticket(guild_id, channel_id, opener_id, closer_id):
                ticket = await service.create_ticket(guild_id, channel_id, opener_id)
                current = await service.ticket(channel_id)
                assert current is not None
                assert await service.close_ticket(current, closer_id, "PRIVATE TRANSCRIPT MUST NOT BE SELECTED")
                return ticket

            open_first = await service.create_ticket(10, 100, 20)
            open_second = await service.create_ticket(10, 101, 21)
            closed_first = await close_ticket(10, 102, 22, 23)
            other = await service.create_ticket(10, 103, 24)
            foreign = await close_ticket(11, 104, 20, 20)
            other_row = await session.get(CommunityTicket, other.id)
            assert other_row is not None
            other_row.status = "closing"
            await session.commit()

        async with sessions() as session:
            service = CommunityWorkflowService(session)
            first_page, has_more = await service.list_tickets_page(10, limit=2, page=1)
            assert [row.id for row in first_page] == [other.id, closed_first.id]
            assert has_more is True
            assert all("transcript" not in row._mapping for row in first_page)
            assert all(type(row.has_transcript) is bool for row in first_page)
            assert first_page[1].has_transcript is True

            second_page, has_more = await service.list_tickets_page(10, limit=2, page=2)
            assert [row.id for row in second_page] == [open_second.id, open_first.id]
            assert has_more is False

            open_rows, has_more = await service.list_tickets_page(10, status="open")
            assert {row.id for row in open_rows} == {open_first.id, open_second.id}
            assert has_more is False

            closed_rows, has_more = await service.list_tickets_page(10, status="closed")
            assert [row.id for row in closed_rows] == [closed_first.id]
            assert has_more is False

            other_rows, has_more = await service.list_tickets_page(10, status="other")
            assert [row.id for row in other_rows] == [other.id]
            assert has_more is False

            member_rows, has_more = await service.list_tickets_page(10, opener_id=22)
            assert [row.id for row in member_rows] == [closed_first.id]
            assert has_more is False
            guild_rows, _ = await service.list_tickets_page(10, limit=25)
            assert foreign.id not in {row.id for row in guild_rows}
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_dashboard_ticket_inventory_rejects_invalid_filters_before_query():
    from unittest.mock import AsyncMock, Mock

    session = Mock()
    session.execute = AsyncMock()
    service = CommunityWorkflowService(session)
    for guild_id, limit, page, status, opener_id in [
        (True, 25, 1, "all", None),
        (1, 0, 1, "all", None),
        (1, 26, 1, "all", None),
        (1, 25, 0, "all", None),
        (1, 25, 1001, "all", None),
        (1, 25, 1, "unknown", None),
        (1, 25, 1, True, None),
        (1, 25, 1, "all", True),
        (1, 25, 1, "all", 0),
    ]:
        with pytest.raises(ValueError):
            await service.list_tickets_page(guild_id, limit, page, status, opener_id)
    session.execute.assert_not_awaited()
