from __future__ import annotations

from contextlib import asynccontextmanager
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI, HTTPException

from calypsa.dashboard_extensions import register_dashboard_extension_routes


GUILD_ID = 8_000_000_000_000_005_101
CHANNEL_ID = GUILD_ID + 1
ROLE_ID = GUILD_ID + 2
ACTOR_ID = GUILD_ID + 3
MESSAGE_ID = GUILD_ID + 4


class _Rows:
    def __init__(self, rows: list[object]) -> None:
        self.rows = rows

    def all(self) -> list[object]:
        return self.rows


class _FakeDatabase:
    def __init__(self, *, with_mapping: bool = True) -> None:
        self.mappings: list[object] = []
        if with_mapping:
            self.mappings.append(SimpleNamespace(
                guild_id=GUILD_ID,
                channel_id=CHANNEL_ID,
                message_id=MESSAGE_ID,
                role_id=ROLE_ID,
                emoji="__calypsa_reaction_multi__:✅",
            ))
        self.audit_events: list[object] = []

    @asynccontextmanager
    async def session(self):
        database = self

        class Session:
            async def scalars(_self, _statement):
                return _Rows(database.mappings)

            async def scalar(_self, _statement):
                matches = [
                    row for row in database.audit_events
                    if getattr(row, "guild_id", None) == GUILD_ID
                    and getattr(row, "event_type", None) == "reaction_role_panel_deleted"
                    and getattr(row, "resource_id", None) == MESSAGE_ID
                ]
                return matches[-1] if matches else None

            async def delete(_self, row: object) -> None:
                database.mappings.remove(row)

            def add(_self, row: object) -> None:
                database.audit_events.append(row)

        yield Session()


@pytest.mark.asyncio
async def test_dashboard_can_retry_discord_delete_after_mappings_were_committed():
    db = _FakeDatabase()
    delete_calls: list[tuple[str, str]] = []

    async def dashboard_access(_request, _guild_id, _required_permissions):
        return db, ACTOR_ID, {}, {"roles.manage": True}

    @asynccontextmanager
    async def no_op_panel_lock(*_args, **_kwargs):
        yield

    async def fake_discord_request(method: str, path: str, **_kwargs):
        delete_calls.append((method, path))
        if len(delete_calls) == 1:
            raise HTTPException(status_code=503, detail="Discord is temporarily unavailable")
        return None

    monkeypatch = pytest.MonkeyPatch()
    try:
        monkeypatch.setattr(
            "calypsa.dashboard_extensions.reaction_role_panel_access_lock",
            no_op_panel_lock,
        )
        monkeypatch.setattr(
            "calypsa.dashboard_extensions._discord_api_request",
            fake_discord_request,
        )

        app = FastAPI()
        register_dashboard_extension_routes(app, dashboard_access)
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            first = await client.delete(
                f"/api/v1/guilds/{GUILD_ID}/roles/reaction-panels/{MESSAGE_ID}",
            )
            assert first.status_code == 502
            assert "mappings were deleted" in first.json()["detail"]
            assert "Try Delete panel again" in first.json()["detail"]

            second = await client.delete(
                f"/api/v1/guilds/{GUILD_ID}/roles/reaction-panels/{MESSAGE_ID}",
            )
            assert second.status_code == 200
            assert second.json() == {"deleted": True, "message_id": str(MESSAGE_ID)}
    finally:
        monkeypatch.undo()

    assert db.mappings == []
    assert len(db.audit_events) == 1
    assert db.audit_events[0].event_type == "reaction_role_panel_deleted"
    assert db.audit_events[0].channel_id == CHANNEL_ID
    assert delete_calls == [
        ("DELETE", f"/channels/{CHANNEL_ID}/messages/{MESSAGE_ID}"),
        ("DELETE", f"/channels/{CHANNEL_ID}/messages/{MESSAGE_ID}"),
    ]


@pytest.mark.asyncio
async def test_dashboard_delete_still_returns_not_found_without_mapping_or_prior_audit():
    db = _FakeDatabase(with_mapping=False)

    async def dashboard_access(_request, _guild_id, _required_permissions):
        return db, ACTOR_ID, {}, {"roles.manage": True}

    @asynccontextmanager
    async def no_op_panel_lock(*_args, **_kwargs):
        yield

    async def unexpected_discord_request(*_args, **_kwargs):
        raise AssertionError("Discord must not be called when no panel mapping or delete audit exists.")

    monkeypatch = pytest.MonkeyPatch()
    try:
        monkeypatch.setattr(
            "calypsa.dashboard_extensions.reaction_role_panel_access_lock",
            no_op_panel_lock,
        )
        monkeypatch.setattr(
            "calypsa.dashboard_extensions._discord_api_request",
            unexpected_discord_request,
        )

        app = FastAPI()
        register_dashboard_extension_routes(app, dashboard_access)
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.delete(
                f"/api/v1/guilds/{GUILD_ID}/roles/reaction-panels/{MESSAGE_ID}",
            )
        assert response.status_code == 404
    finally:
        monkeypatch.undo()
