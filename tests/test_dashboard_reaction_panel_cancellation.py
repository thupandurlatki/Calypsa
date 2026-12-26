from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager

import httpx
import pytest
from fastapi import FastAPI, HTTPException

from calypsa.dashboard_extensions import register_dashboard_extension_routes


GUILD_ID = 8_000_000_000_000_001_001
CHANNEL_ID = 8_000_000_000_000_001_002
ROLE_ID = 8_000_000_000_000_001_003
ACTOR_ID = 8_000_000_000_000_001_004
MESSAGE_ID = 8_000_000_000_000_001_005


class _FakeSession:
    def __init__(self, *, cancel_on_flush: bool = False) -> None:
        self.pending: list[object] = []
        self.flush_called = False
        self.cancel_on_flush = cancel_on_flush
        self.rolled_back = False
        self.closed = False

    def add_all(self, rows: list[object]) -> None:
        self.pending.extend(rows)

    def add(self, row: object) -> None:
        self.pending.append(row)

    async def flush(self) -> None:
        self.flush_called = True
        if self.cancel_on_flush:
            raise asyncio.CancelledError("request cancelled during panel publication")


class _FakeDatabase:
    def __init__(self, *, cancel_on_flush: bool = False) -> None:
        self.last_session: _FakeSession | None = None
        self.cancel_on_flush = cancel_on_flush

    @asynccontextmanager
    async def session(self):
        session = _FakeSession(cancel_on_flush=self.cancel_on_flush)
        self.last_session = session
        try:
            yield session
        except BaseException:
            # Match AsyncSession's close-on-exception behavior: flushed but
            # uncommitted work must not become durable.
            session.rolled_back = True
            session.pending.clear()
            raise
        finally:
            session.closed = True


@pytest.mark.asyncio
@pytest.mark.parametrize("cancel_at", ["FLUSH", "PATCH", "PUT"])
@pytest.mark.parametrize("cleanup_error", [None, "http", "cancel", "runtime"])
async def test_role_panel_cancellation_rolls_back_and_deletes_partial_message(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    cancel_at: str,
    cleanup_error: str | None,
) -> None:
    db = _FakeDatabase(cancel_on_flush=cancel_at == "FLUSH")
    calls: list[tuple[str, str]] = []

    async def dashboard_access(_request, _guild_id, _required_permissions):
        return db, ACTOR_ID, {}, {"roles.manage": True}

    @asynccontextmanager
    async def no_op_panel_lock(*_args, **_kwargs):
        yield

    async def valid_panel_targets(*_args, **_kwargs) -> None:
        return None

    async def fake_discord_request(method: str, path: str, **_kwargs):
        calls.append((method, path))
        if method == "POST":
            return {"id": str(MESSAGE_ID)}
        if method == cancel_at:
            raise asyncio.CancelledError("request cancelled during panel publication")
        if method == "DELETE" and cleanup_error == "http":
            raise HTTPException(status_code=503, detail="Discord cleanup failed")
        if method == "DELETE" and cleanup_error == "cancel":
            raise asyncio.CancelledError("cleanup request was cancelled")
        if method == "DELETE" and cleanup_error == "runtime":
            raise RuntimeError("unexpected cleanup failure")
        return None

    monkeypatch.setattr(
        "calypsa.dashboard_extensions.reaction_role_panel_access_lock",
        no_op_panel_lock,
    )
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

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        with pytest.raises(asyncio.CancelledError, match="request cancelled"):
            await client.post(f"/api/v1/guilds/{GUILD_ID}/roles/reaction-panels", json=payload)

    expected_methods = ["POST"]
    if cancel_at != "FLUSH":
        expected_methods.append("PATCH")
    if cancel_at == "PUT":
        expected_methods.append("PUT")
    expected_methods.append("DELETE")
    assert [method for method, _path in calls] == expected_methods
    assert calls[0] == ("POST", f"/channels/{CHANNEL_ID}/messages")
    assert calls[-1] == ("DELETE", f"/channels/{CHANNEL_ID}/messages/{MESSAGE_ID}")

    session = db.last_session
    assert session is not None
    assert session.flush_called
    assert session.rolled_back
    assert session.closed
    assert session.pending == []

    if cleanup_error is not None:
        assert "Could not remove failed or cancelled role panel message" in caplog.text


@pytest.mark.asyncio
async def test_role_panel_publish_reports_orphan_placeholder_when_cleanup_fails(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    db = _FakeDatabase()
    calls: list[tuple[str, str]] = []

    async def dashboard_access(_request, _guild_id, _required_permissions):
        return db, ACTOR_ID, {}, {"roles.manage": True}

    @asynccontextmanager
    async def no_op_panel_lock(*_args, **_kwargs):
        yield

    async def valid_panel_targets(*_args, **_kwargs) -> None:
        return None

    async def fake_discord_request(method: str, path: str, **_kwargs):
        calls.append((method, path))
        if method == "POST":
            return {"id": str(MESSAGE_ID)}
        if method == "PATCH":
            raise HTTPException(status_code=502, detail="Discord rejected panel activation")
        if method == "DELETE":
            raise HTTPException(status_code=503, detail="Discord cleanup failed")
        return None

    monkeypatch.setattr(
        "calypsa.dashboard_extensions.reaction_role_panel_access_lock",
        no_op_panel_lock,
    )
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

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post(
            f"/api/v1/guilds/{GUILD_ID}/roles/reaction-panels",
            json=payload,
        )

    assert response.status_code == 502
    detail = response.json()["detail"]
    assert f"channel {CHANNEL_ID}" in detail
    assert f"message ID {MESSAGE_ID}" in detail
    assert "Delete that message manually." in detail
    assert "No role mappings were committed." in detail
    assert calls == [
        ("POST", f"/channels/{CHANNEL_ID}/messages"),
        ("PATCH", f"/channels/{CHANNEL_ID}/messages/{MESSAGE_ID}"),
        ("DELETE", f"/channels/{CHANNEL_ID}/messages/{MESSAGE_ID}"),
    ]
    session = db.last_session
    assert session is not None
    assert session.flush_called
    assert session.rolled_back
    assert session.closed
    assert session.pending == []
    assert "Could not remove failed or cancelled role panel message" in caplog.text


@pytest.mark.asyncio
async def test_role_panel_publish_preserves_cancellation_during_placeholder_cleanup(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db = _FakeDatabase()
    calls: list[tuple[str, str]] = []

    async def dashboard_access(_request, _guild_id, _required_permissions):
        return db, ACTOR_ID, {}, {"roles.manage": True}

    @asynccontextmanager
    async def no_op_panel_lock(*_args, **_kwargs):
        yield

    async def valid_panel_targets(*_args, **_kwargs) -> None:
        return None

    async def fake_discord_request(method: str, path: str, **_kwargs):
        calls.append((method, path))
        if method == "POST":
            return {"id": str(MESSAGE_ID)}
        if method == "PATCH":
            raise HTTPException(status_code=502, detail="Discord rejected panel activation")
        if method == "DELETE":
            raise asyncio.CancelledError("cleanup request was cancelled")
        return None

    monkeypatch.setattr(
        "calypsa.dashboard_extensions.reaction_role_panel_access_lock",
        no_op_panel_lock,
    )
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

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        with pytest.raises(asyncio.CancelledError, match="cleanup request was cancelled"):
            await client.post(
                f"/api/v1/guilds/{GUILD_ID}/roles/reaction-panels",
                json=payload,
            )

    assert calls == [
        ("POST", f"/channels/{CHANNEL_ID}/messages"),
        ("PATCH", f"/channels/{CHANNEL_ID}/messages/{MESSAGE_ID}"),
        ("DELETE", f"/channels/{CHANNEL_ID}/messages/{MESSAGE_ID}"),
    ]
    session = db.last_session
    assert session is not None
    assert session.flush_called
    assert session.rolled_back
    assert session.closed
    assert session.pending == []
