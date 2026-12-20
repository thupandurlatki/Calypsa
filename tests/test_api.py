from __future__ import annotations

from contextlib import asynccontextmanager

import httpx
import pytest

from calypsa.api import create_app


class FakeDatabase:
    def __init__(self, _url: str, *, fail: bool = False) -> None:
        self.fail = fail
        self.disposed = False

    async def check_connection(self) -> None:
        if self.fail:
            raise RuntimeError("private connection detail")

    async def dispose(self) -> None:
        self.disposed = True


@pytest.mark.asyncio
async def test_dashboard_api_liveness_and_database_readiness_lifecycle():
    instances: list[FakeDatabase] = []

    def factory(url: str) -> FakeDatabase:
        db = FakeDatabase(url)
        instances.append(db)
        return db

    app = create_app(database_url="postgresql://localhost/calypsa", database_factory=factory)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test",
        ) as client:
            live = await client.get("/health/live")
            ready = await client.get("/health/ready")
        assert live.status_code == 200
        assert live.json() == {"status": "ok"}
        assert ready.status_code == 200
        assert ready.json() == {"status": "ready", "database": "connected"}
    assert instances[0].disposed is True


@pytest.mark.asyncio
async def test_dashboard_api_reports_unconfigured_database_without_blocking_liveness():
    app = create_app(database_url="", database_factory=FakeDatabase)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test",
        ) as client:
            live = await client.get("/health/live")
            ready = await client.get("/health/ready")
        assert live.status_code == 200
        assert ready.status_code == 503
        assert ready.json()["detail"] == {
            "status": "not_ready", "database": "not_configured",
        }


@pytest.mark.asyncio
async def test_dashboard_api_hides_database_exception_details_from_readiness_response():
    def factory(url: str) -> FakeDatabase:
        return FakeDatabase(url, fail=True)

    app = create_app(database_url="postgresql://localhost/calypsa", database_factory=factory)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test",
        ) as client:
            response = await client.get("/health/ready")
        assert response.status_code == 503
        assert response.json()["detail"] == {
            "status": "not_ready", "database": "unavailable",
        }
        assert "private connection detail" not in response.text



def test_dashboard_api_runtime_settings_prefer_platform_port_and_validate_bounds():
    from calypsa.api import api_runtime_settings

    assert api_runtime_settings({"PORT": "9000", "API_PORT": "8000", "API_HOST": "127.0.0.1"}) == (
        "127.0.0.1", 9000,
    )
    assert api_runtime_settings({"API_PORT": "8081"}) == ("0.0.0.0", 8081)
    assert api_runtime_settings({}) == ("0.0.0.0", 8000)
    with pytest.raises(ValueError):
        api_runtime_settings({"PORT": "not-a-port"})
    with pytest.raises(ValueError):
        api_runtime_settings({"PORT": "65536"})


def test_dashboard_api_entrypoint_runs_uvicorn_without_discord_credentials(monkeypatch):
    import sys
    from types import SimpleNamespace
    import calypsa.api as api_module

    calls = []
    monkeypatch.setattr(api_module, "api_runtime_settings", lambda: ("0.0.0.0", 8123))
    monkeypatch.setitem(sys.modules, "uvicorn", SimpleNamespace(run=lambda *args, **kwargs: calls.append((args, kwargs))))
    api_module.run()
    assert calls == [(("calypsa.api:app",), {
        "host": "0.0.0.0", "port": 8123, "log_level": "info", "access_log": True,
    })]
