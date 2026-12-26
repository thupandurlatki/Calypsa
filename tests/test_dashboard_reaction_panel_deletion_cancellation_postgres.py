from __future__ import annotations

import asyncio
import os
from contextlib import asynccontextmanager

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from calypsa.dashboard_extensions import register_dashboard_extension_routes
from calypsa.models import AuditLogEntry, ReactionRole


GUILD_ID = 8_000_000_000_000_004_101
CHANNEL_ID = GUILD_ID + 1
ROLE_ID = GUILD_ID + 2
ACTOR_ID = GUILD_ID + 3
MESSAGE_ID = GUILD_ID + 4


def _database_url() -> str:
    url = os.environ.get("TEST_DATABASE_URL", "").strip()
    if not url:
        pytest.skip("TEST_DATABASE_URL is required for PostgreSQL deletion cancellation tests.")
    return url


async def _clear_test_rows(session_factory) -> None:
    async with session_factory() as session, session.begin():
        await session.execute(
            delete(AuditLogEntry).where(
                AuditLogEntry.guild_id == GUILD_ID,
                AuditLogEntry.event_type == "reaction_role_panel_deleted",
            )
        )
        await session.execute(
            delete(ReactionRole).where(
                ReactionRole.guild_id == GUILD_ID,
                ReactionRole.message_id == MESSAGE_ID,
            )
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("retry_fails", [False, True])
async def test_role_panel_delete_cancellation_keeps_inert_state_and_allows_retry(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    retry_fails: bool,
) -> None:
    engine = create_async_engine(_database_url(), pool_size=5, max_overflow=0)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)

    class _PostgresDatabase:
        @asynccontextmanager
        async def session(self):
            async with session_factory() as session:
                yield session

    db = _PostgresDatabase()
    calls: list[tuple[str, str]] = []

    async def dashboard_access(_request, _guild_id, _required_permissions):
        return db, ACTOR_ID, {}, {"roles.manage": True}

    async def fake_discord_request(method: str, path: str, **_kwargs):
        calls.append((method, path))
        if len(calls) == 1:
            raise asyncio.CancelledError("request cancelled during panel message deletion")
        if retry_fails and len(calls) == 2:
            raise RuntimeError("unexpected Discord cleanup failure")
        return None

    monkeypatch.setattr(
        "calypsa.dashboard_extensions._discord_api_request",
        fake_discord_request,
    )

    app = FastAPI()
    register_dashboard_extension_routes(app, dashboard_access)
    try:
        await _clear_test_rows(session_factory)
        async with session_factory() as session, session.begin():
            session.add(ReactionRole(
                guild_id=GUILD_ID,
                channel_id=CHANNEL_ID,
                message_id=MESSAGE_ID,
                emoji="__calypsa_reaction_multi__:✅",
                role_id=ROLE_ID,
                created_by=ACTOR_ID,
            ))

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            with pytest.raises(
                asyncio.CancelledError,
                match="request cancelled during panel message deletion",
            ):
                await client.delete(
                    f"/api/v1/guilds/{GUILD_ID}/roles/reaction-panels/{MESSAGE_ID}",
                )

            if retry_fails:
                # The first request removed and committed the mappings, but its
                # best-effort Discord retry failed. A later Dashboard click must
                # recover the channel from the deletion audit event and finish.
                retried = await client.delete(
                    f"/api/v1/guilds/{GUILD_ID}/roles/reaction-panels/{MESSAGE_ID}",
                )
                assert retried.status_code == 200
                assert retried.json() == {"deleted": True, "message_id": str(MESSAGE_ID)}

        expected_delete_calls = 3 if retry_fails else 2
        assert len(calls) == expected_delete_calls
        assert all(
            call == ("DELETE", f"/channels/{CHANNEL_ID}/messages/{MESSAGE_ID}")
            for call in calls
        )

        async with session_factory() as session:
            mapping_count = await session.scalar(
                select(func.count()).select_from(ReactionRole).where(
                    ReactionRole.guild_id == GUILD_ID,
                    ReactionRole.message_id == MESSAGE_ID,
                )
            )
            audit_count = await session.scalar(
                select(func.count()).select_from(AuditLogEntry).where(
                    AuditLogEntry.guild_id == GUILD_ID,
                    AuditLogEntry.event_type == "reaction_role_panel_deleted",
                    AuditLogEntry.resource_type == "discord_message",
                    AuditLogEntry.resource_id == MESSAGE_ID,
                )
            )
        assert mapping_count == 0
        assert audit_count == 1
        if retry_fails:
            assert "Could not finish cancelled role panel deletion" in caplog.text
    finally:
        await _clear_test_rows(session_factory)
        await engine.dispose()
