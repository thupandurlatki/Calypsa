from __future__ import annotations

import asyncio
import os

import pytest
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from calypsa.massban_approvals import (
    MAX_PENDING_MASSBAN_REQUESTS_PER_GUILD,
    MAX_PENDING_MASSBAN_REQUESTS_PER_REQUESTER,
    MassbanApprovalError,
    MassbanApprovalService,
)
from calypsa.models import AuditLogEntry, MassbanApprovalRequest


pytestmark = pytest.mark.asyncio


def _database_url() -> str:
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL is required for PostgreSQL concurrency coverage.")
    return url


async def _clear_guild(session_factory, guild_id: int) -> None:
    async with session_factory() as session, session.begin():
        await session.execute(
            delete(AuditLogEntry).where(AuditLogEntry.guild_id == guild_id)
        )
        await session.execute(
            delete(MassbanApprovalRequest).where(
                MassbanApprovalRequest.guild_id == guild_id
            )
        )


async def _attempt_request(session_factory, *, guild_id: int, requester_id: int, target_id: int) -> bool:
    try:
        async with session_factory() as session, session.begin():
            await MassbanApprovalService(session)._create_request_unchecked(
                guild_id=guild_id,
                requester_id=requester_id,
                target_user_ids=[target_id],
                reason="Concurrency capacity test",
            )
        return True
    except MassbanApprovalError:
        return False


async def _pending_count(session_factory, guild_id: int) -> int:
    async with session_factory() as session:
        return await session.scalar(
            select(func.count(MassbanApprovalRequest.id)).where(
                MassbanApprovalRequest.guild_id == guild_id,
                MassbanApprovalRequest.status == "pending_approval",
            )
        )


async def test_concurrent_massban_requests_cannot_exceed_guild_pending_cap():
    engine = create_async_engine(_database_url(), pool_size=20, max_overflow=0)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    guild_id = 8_000_000_000_000_000_101
    try:
        await _clear_guild(session_factory, guild_id)
        outcomes = await asyncio.gather(*(
            _attempt_request(
                session_factory,
                guild_id=guild_id,
                requester_id=8_000_000_000_000_001_000 + index,
                target_id=8_000_000_000_000_002_000 + index,
            )
            for index in range(MAX_PENDING_MASSBAN_REQUESTS_PER_GUILD + 10)
        ))
        assert sum(outcomes) == MAX_PENDING_MASSBAN_REQUESTS_PER_GUILD
        assert await _pending_count(session_factory, guild_id) == MAX_PENDING_MASSBAN_REQUESTS_PER_GUILD
    finally:
        await _clear_guild(session_factory, guild_id)
        await engine.dispose()


async def test_concurrent_massban_requests_cannot_exceed_requester_pending_cap():
    engine = create_async_engine(_database_url(), pool_size=10, max_overflow=0)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    guild_id = 8_000_000_000_000_000_102
    requester_id = 8_000_000_000_000_001_102
    try:
        await _clear_guild(session_factory, guild_id)
        outcomes = await asyncio.gather(*(
            _attempt_request(
                session_factory,
                guild_id=guild_id,
                requester_id=requester_id,
                target_id=8_000_000_000_000_002_100 + index,
            )
            for index in range(MAX_PENDING_MASSBAN_REQUESTS_PER_REQUESTER + 5)
        ))
        assert sum(outcomes) == MAX_PENDING_MASSBAN_REQUESTS_PER_REQUESTER
        assert await _pending_count(session_factory, guild_id) == MAX_PENDING_MASSBAN_REQUESTS_PER_REQUESTER
    finally:
        await _clear_guild(session_factory, guild_id)
        await engine.dispose()
