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


GUILD_ID = 8_000_000_000_000_003_101
CHANNEL_ID = GUILD_ID + 1
ROLE_ID = GUILD_ID + 2
ACTOR_ID = GUILD_ID + 3
MESSAGE_ID = GUILD_ID + 4


def _database_url() -> str:
    url = os.environ.get("TEST_DATABASE_URL", "").strip()
    if not url:
        pytest.skip("TEST_DATABASE_URL is required for PostgreSQL cancellation rollback tests.")
    return url


async def _clear_test_rows(session_factory) -> None:
    async with session_factory() as session, session.begin():
        await session.execute(
            delete(AuditLogEntry).where(
                AuditLogEntry.guild_id == GUILD_ID,
                AuditLogEntry.event_type == "reaction_role_panel_created",
            )
        )
        await session.execute(
            delete(ReactionRole).where(
                ReactionRole.guild_id == GUILD_ID,
                ReactionRole.message_id == MESSAGE_ID,
            )
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("cancel_at", ["PATCH", "PUT"])
async def test_role_panel_creation_cancellation_rolls_back_real_postgres_transaction(
    monkeypatch: pytest.MonkeyPatch,
    cancel_at: str,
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

    async def valid_panel_targets(_guild_id, _channel_id, _role_ids) -> None:
        return None

    async def fake_discord_request(method: str, path: str, **_kwargs):
        calls.append((method, path))
        if method == "POST":
            return {"id": str(MESSAGE_ID)}
        if method == cancel_at:
            raise asyncio.CancelledError("request cancelled during panel publication")
        return None

    monkeypatch.setattr(
        "calypsa.dashboard_extensions._validate_reaction_panel_targets",
        valid_panel_targets,
    )
    monkeypatch.setattr(
        "calypsa.dashboard_extensions._discord_api_request",
        fake_discord_request,
    )

    app = FastAPI()
    register_dashboard_extension_routes(app, dashboard_access)
    payload = {
        "channel_id": str(CHANNEL_ID),
        "title": "Choose roles",
        "panel_type": "reaction",
        "selection_mode": "multi",
        "options": [{"emoji": "✅", "label": "Announcements", "role_id": str(ROLE_ID)}],
    }

    try:
        await _clear_test_rows(session_factory)
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            with pytest.raises(asyncio.CancelledError, match="request cancelled"):
                await client.post(
                    f"/api/v1/guilds/{GUILD_ID}/roles/reaction-panels",
                    json=payload,
                )

        expected_methods = ["POST", "PATCH"]
        if cancel_at == "PUT":
            expected_methods.append("PUT")
        expected_methods.append("DELETE")
        assert [method for method, _path in calls] == expected_methods
        assert calls[0] == ("POST", f"/channels/{CHANNEL_ID}/messages")
        assert calls[-1] == ("DELETE", f"/channels/{CHANNEL_ID}/messages/{MESSAGE_ID}")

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
                    AuditLogEntry.event_type == "reaction_role_panel_created",
                    AuditLogEntry.resource_id == MESSAGE_ID,
                )
            )
        assert mapping_count == 0
        assert audit_count == 0
    finally:
        await _clear_test_rows(session_factory)
        await engine.dispose()
