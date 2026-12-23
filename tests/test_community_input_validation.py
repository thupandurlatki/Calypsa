from __future__ import annotations

from datetime import timedelta
from unittest.mock import AsyncMock, Mock

import pytest

from calypsa.community import CommunityService


@pytest.mark.asyncio
async def test_community_service_rejects_malformed_identifiers_before_database_access():
    session = Mock()
    session.get = AsyncMock()
    session.scalar = AsyncMock()
    session.scalars = AsyncMock()
    session.execute = AsyncMock()
    session.add = Mock()
    session.commit = AsyncMock()
    service = CommunityService(session)

    invalid_calls = [
        lambda: service.settings(True),
        lambda: service.configure_channel(100, False),
        lambda: service.configure_channel(100, 200, suggestions=True),
        lambda: service.configure_channel(100, 200, reports=0),
        lambda: service.configure_channel(100, 200, clear_suggestions=1),
        lambda: service.create_poll(True, 2, 3, 4, "Question", ["A", "B"], timedelta(hours=1)),
        lambda: service.create_poll(1, 2, 3, 4, "Question", ["A", "B"], 3600),
        lambda: service.poll(1, True),
        lambda: service.create_suggestion(1, 2, 3, 4, None),
        lambda: service.create_suggestion(True, 2, 3, 4, "Suggestion"),
        lambda: service.review_suggestion(1, True, 3, "approved"),
        lambda: service.review_suggestion(1, 2, 3, ["approved"]),
        lambda: service.create_report(1, 2, 3, 4, 5, None),
        lambda: service.create_report(1, 2, False, 4, 5, "Reason"),
        lambda: service.afk_for_users(True, [1]),
        lambda: service.afk_for_users(1, "123"),
        lambda: service.afk_for_users(1, [True]),
    ]
    for operation in invalid_calls:
        with pytest.raises(ValueError):
            await operation()

    session.get.assert_not_awaited()
    session.scalar.assert_not_awaited()
    session.scalars.assert_not_awaited()
    session.execute.assert_not_awaited()
    session.add.assert_not_called()
    session.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_community_service_validates_poll_suggestion_report_and_review_contracts():
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from calypsa.models import (
        Base,
        CommunityPoll,
        CommunityReport,
    )

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)

        async with sessions() as session:
            service = CommunityService(session)
            poll = await service.create_poll(
                10, 20, 30, 40, "  Choose one  ", [" Alpha ", "Beta"],
                timedelta(hours=1),
            )
            suggestion = await service.create_suggestion(
                10, 40, 20, 31, "  A useful idea  ",
            )
            report = await service.create_report(
                10, 40, 41, 20, 32, "  A report reason  ",
            )
            reviewed = await service.review_suggestion(
                10, suggestion.id, 42, "considering",
            )
            assert poll.question == "Choose one"
            assert poll.options == ["Alpha", "Beta"]
            assert suggestion.content == "A useful idea"
            assert report.reason == "A report reason"
            assert reviewed is not None
            assert reviewed.status == "considering"
            assert reviewed.reviewed_by == 42

        async with sessions() as session:
            assert await session.scalar(select(CommunityPoll).where(
                CommunityPoll.guild_id == 10,
            )) is not None
            assert await session.scalar(select(CommunityReport).where(
                CommunityReport.guild_id == 10,
            )) is not None
            assert await CommunityService(session).review_suggestion(
                11, suggestion.id, 43, "approved",
            ) is None
    finally:
        await engine.dispose()
