from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI

from calypsa.dashboard_extensions import register_dashboard_extension_routes


GUILD_ID = 8_000_000_000_000_002_001
CHANNEL_ID = 8_000_000_000_000_002_002
ROLE_ID = 8_000_000_000_000_002_003
ACTOR_ID = 8_000_000_000_000_002_004
MESSAGE_ID = 8_000_000_000_000_002_005


class _Rows:
    def __init__(self, rows: list[object]) -> None:
        self.rows = rows

    def all(self) -> list[object]:
        return self.rows


class _FakeSession:
    def __init__(self) -> None:
        self.panel_row = SimpleNamespace(
            guild_id=GUILD_ID,
            channel_id=CHANNEL_ID,
            message_id=MESSAGE_ID,
            role_id=ROLE_ID,
            emoji="__calypsa_reaction_multi__:✅",
        )
        self.deleted: list[object] = []
        self.audit_events: list[object] = []

    async def scalars(self, _statement):
        return _Rows([self.panel_row])

    async def delete(self, row: object) -> None:
        self.deleted.append(row)

    def add(self, row: object) -> None:
        self.audit_events.append(row)


class _FakeDatabase:
    def __init__(self) -> None:
        self.last_session: _FakeSession | None = None
        self.committed = False

    @asynccontextmanager
    async def session(self):
        session = _FakeSession()
        self.last_session = session
        try:
            yield session
        except BaseException:
            raise
        else:
            # The API exits its session context before making the external
            # Discord DELETE request; this records the completed DB phase.
            self.committed = True


@pytest.mark.asyncio
@pytest.mark.parametrize("retry_fails", [False, True])
async def test_role_panel_delete_retries_discord_after_request_cancellation(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    retry_fails: bool,
) -> None:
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
            raise asyncio.CancelledError(
                "request cancelled during panel message deletion",
            )
        if retry_fails:
            raise RuntimeError("unexpected Discord cleanup failure")
        return None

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
        with pytest.raises(
            __import__("asyncio").CancelledError,
            match="request cancelled during panel message deletion",
        ):
            await client.delete(
                f"/api/v1/guilds/{GUILD_ID}/roles/reaction-panels/{MESSAGE_ID}",
            )

    assert delete_calls == [
        ("DELETE", f"/channels/{CHANNEL_ID}/messages/{MESSAGE_ID}"),
        ("DELETE", f"/channels/{CHANNEL_ID}/messages/{MESSAGE_ID}"),
    ]
    assert db.committed
    assert db.last_session is not None
    assert db.last_session.deleted == [db.last_session.panel_row]
    assert len(db.last_session.audit_events) == 1
    assert db.last_session.audit_events[0].event_type == "reaction_role_panel_deleted"

    if retry_fails:
        assert "Could not finish cancelled role panel deletion" in caplog.text
