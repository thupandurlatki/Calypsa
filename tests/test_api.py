from __future__ import annotations

import httpx
import pytest

from calypsa.api import create_app


class FakeDatabase:
    def __init__(self, _url: str, *, fail: bool = False) -> None:
        self.fail = fail
        self.disposed = False
        self.sessions = object()

    async def check_connection(self) -> None:
        if self.fail:
            raise RuntimeError("private connection detail")

    async def dispose(self) -> None:
        self.disposed = True


class FakeSessionStore:
    def __init__(self, _sessions: object, _secret: str) -> None:
        self.rows: dict[str, object] = {}

    async def create(self, session_id: str, **values: object) -> None:
        from types import SimpleNamespace
        self.rows[session_id] = SimpleNamespace(
            user_id=str(values["user_id"]),
            username=str(values["username"]),
            access_token=str(values["access_token"]),
            refresh_token=str(values["refresh_token"]),
        )

    async def get(self, session_id: str):
        return self.rows.get(session_id)

    async def revoke(self, session_id: str) -> bool:
        return self.rows.pop(session_id, None) is not None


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


@pytest.mark.asyncio
async def test_dashboard_discord_oauth_uses_state_pkce_and_issues_token_free_session():
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.path == "/api/oauth2/token":
            return httpx.Response(200, json={
                "access_token": "oauth-secret-token", "refresh_token": "oauth-refresh-token",
                "expires_in": 3600, "token_type": "Bearer",
            })
        if request.url.path == "/api/users/@me":
            assert request.headers["Authorization"] == "Bearer oauth-secret-token"
            return httpx.Response(200, json={"id": "123456789", "username": "calypsa-user"})
        return httpx.Response(404)

    app = create_app(
        oauth_client_id="client-id",
        oauth_client_secret="client-secret",
        oauth_redirect_uri="https://dashboard.example.com/auth/discord/callback",
        session_secret="test-session-secret-with-enough-entropy",
        oauth_transport=httpx.MockTransport(handler),
        database_url="postgresql://localhost/calypsa",
        database_factory=FakeDatabase,
        session_store_factory=FakeSessionStore,
    )
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="https://dashboard.example.com",
        ) as client:
            login = await client.get("/auth/discord/login", follow_redirects=False)
            from urllib.parse import parse_qs, urlsplit
            query = parse_qs(urlsplit(login.headers["location"]).query)
            state = query["state"][0]
            assert query["scope"] == ["identify guilds"]
            assert query["code_challenge_method"] == ["S256"]
            assert login.cookies[ "calypsa_oauth_state" ] == state
            assert "httponly" in login.headers["set-cookie"].lower()
            assert "secure" in login.headers["set-cookie"].lower()

            callback = await client.get(
                "/auth/discord/callback", params={"code": "one-time-code", "state": state},
                follow_redirects=False,
            )
            assert callback.status_code == 303
            assert callback.headers["location"] == "/"
            callback_cookies = callback.headers.get_list("set-cookie")
            assert any("calypsa_oauth_state" in value for value in callback_cookies)
            session_cookie = next(value for value in callback_cookies if "calypsa_session" in value)
            assert "httponly" in session_cookie.lower()
            assert "secure" in session_cookie.lower()
            assert "samesite=lax" in session_cookie.lower()

            me = await client.get("/api/v1/me")
            assert me.status_code == 200
            assert me.json() == {"user_id": "123456789", "username": "calypsa-user"}
            session_value = client.cookies.get("calypsa_session")
            assert session_value is not None
            assert len(session_value) >= 40
            assert "oauth-secret-token" not in session_value

            logout = await client.post("/auth/logout")
            assert logout.status_code == 204
            assert (await client.get("/api/v1/me")).status_code == 401
    assert [request.url.path for request in requests] == [
        "/api/oauth2/token", "/api/users/@me",
    ]


@pytest.mark.asyncio
async def test_dashboard_discord_oauth_rejects_state_mismatch_before_token_exchange():
    requests: list[httpx.Request] = []
    transport = httpx.MockTransport(lambda request: requests.append(request) or httpx.Response(500))
    app = create_app(
        oauth_client_id="client-id",
        oauth_client_secret="client-secret",
        oauth_redirect_uri="https://dashboard.example.com/auth/discord/callback",
        session_secret="test-session-secret-with-enough-entropy",
        oauth_transport=transport,
        database_url="postgresql://localhost/calypsa",
        database_factory=FakeDatabase,
        session_store_factory=FakeSessionStore,
    )
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="https://dashboard.example.com",
        ) as client:
            response = await client.get(
                "/auth/discord/callback", params={"code": "code", "state": "attacker-state"},
                follow_redirects=False,
            )
        assert response.status_code == 303
        assert response.headers["location"] == "/?auth_error=invalid_state"
    assert requests == []


@pytest.mark.asyncio
async def test_dashboard_oauth_is_disabled_until_all_secrets_are_configured():
    app = create_app(session_secret="only-a-session-secret")
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test",
        ) as client:
            response = await client.get("/auth/discord/login")
        assert response.status_code == 503
        assert response.json()["detail"] == "Dashboard authentication is not configured."


@pytest.mark.asyncio
async def test_dashboard_oauth_rejects_expired_signed_state(monkeypatch):
    import calypsa.api as api_module

    app = create_app(
        oauth_client_id="client-id",
        oauth_client_secret="client-secret",
        oauth_redirect_uri="https://dashboard.example.com/auth/discord/callback",
        session_secret="test-session-secret-with-enough-entropy",
    )
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="https://dashboard.example.com",
        ) as client:
            login = await client.get("/auth/discord/login", follow_redirects=False)
            state = login.cookies["calypsa_oauth_state"]
            monkeypatch.setattr(api_module, "STATE_MAX_AGE", -1)
            callback = await client.get(
                "/auth/discord/callback", params={"code": "code", "state": state},
                follow_redirects=False,
            )
        assert callback.status_code == 303
        assert callback.headers["location"] == "/?auth_error=expired_state"


@pytest.mark.asyncio
async def test_dashboard_oauth_rejects_malformed_token_response_without_creating_session():
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=["not", "an", "object"])

    app = create_app(
        oauth_client_id="client-id",
        oauth_client_secret="client-secret",
        oauth_redirect_uri="https://dashboard.example.com/auth/discord/callback",
        session_secret="test-session-secret-with-enough-entropy",
        oauth_transport=httpx.MockTransport(handler),
        database_url="postgresql://localhost/calypsa",
        database_factory=FakeDatabase,
        session_store_factory=FakeSessionStore,
    )
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="https://dashboard.example.com",
        ) as client:
            login = await client.get("/auth/discord/login", follow_redirects=False)
            state = login.cookies["calypsa_oauth_state"]
            callback = await client.get(
                "/auth/discord/callback", params={"code": "code", "state": state},
                follow_redirects=False,
            )
        assert callback.status_code == 303
        assert callback.headers["location"] == "/?auth_error=oauth_failed"
        assert "calypsa_session" not in callback.headers.get("set-cookie", "")


@pytest.mark.asyncio
async def test_dashboard_current_user_rejects_expired_or_unknown_opaque_session():
    app = create_app(
        oauth_client_id="client-id",
        oauth_client_secret="client-secret",
        oauth_redirect_uri="https://dashboard.example.com/auth/discord/callback",
        session_secret="test-session-secret-with-enough-entropy",
        database_url="postgresql://localhost/calypsa",
        database_factory=FakeDatabase,
        session_store_factory=FakeSessionStore,
    )
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="https://dashboard.example.com",
        ) as client:
            client.cookies.set("calypsa_session", "unknown-opaque-session-" + "x" * 40)
            response = await client.get("/api/v1/me")
        assert response.status_code == 401
        assert response.json()["detail"] == "Session is invalid or expired."

@pytest.mark.asyncio
async def test_dashboard_oauth_rejects_short_session_signing_secret():
    app = create_app(
        oauth_client_id="client-id",
        oauth_client_secret="client-secret",
        oauth_redirect_uri="https://dashboard.example.com/auth/discord/callback",
        session_secret="too-short",
    )
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="https://dashboard.example.com",
        ) as client:
            response = await client.get("/auth/discord/login")
        assert response.status_code == 503
        assert "at least 32 characters" in response.json()["detail"]


@pytest.mark.asyncio
async def test_dashboard_oauth_rejects_http_redirect_uri_with_lookalike_localhost_host():
    app = create_app(
        oauth_client_id="client-id",
        oauth_client_secret="client-secret",
        oauth_redirect_uri="http://localhost.attacker.example/callback",
        session_secret="test-session-secret-with-enough-entropy",
    )
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test",
        ) as client:
            response = await client.get("/auth/discord/login")
        assert response.status_code == 503
        assert response.json()["detail"] == "Dashboard OAuth redirect URI must use HTTPS."


@pytest.mark.asyncio
async def test_dashboard_oauth_allows_exact_localhost_http_for_development():
    app = create_app(
        oauth_client_id="client-id",
        oauth_client_secret="client-secret",
        oauth_redirect_uri="http://localhost:8000/auth/discord/callback",
        session_secret="test-session-secret-with-enough-entropy",
    )
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://localhost:8000",
        ) as client:
            response = await client.get("/auth/discord/login", follow_redirects=False)
        assert response.status_code == 302
        assert "secure" not in response.headers["set-cookie"].lower()


@pytest.mark.asyncio
async def test_dashboard_oauth_rejects_malformed_user_profile_without_creating_session():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/oauth2/token":
            return httpx.Response(200, json={"access_token": "short-lived-token"})
        return httpx.Response(200, json={"id": ["not", "a", "snowflake"], "username": None})

    app = create_app(
        oauth_client_id="client-id",
        oauth_client_secret="client-secret",
        oauth_redirect_uri="https://dashboard.example.com/auth/discord/callback",
        session_secret="test-session-secret-with-enough-entropy",
        oauth_transport=httpx.MockTransport(handler),
        database_url="postgresql://localhost/calypsa",
        database_factory=FakeDatabase,
        session_store_factory=FakeSessionStore,
    )
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="https://dashboard.example.com",
        ) as client:
            login = await client.get("/auth/discord/login", follow_redirects=False)
            state = login.cookies["calypsa_oauth_state"]
            callback = await client.get(
                "/auth/discord/callback", params={"code": "code", "state": state},
                follow_redirects=False,
            )
        assert callback.status_code == 303
        assert callback.headers["location"] == "/?auth_error=oauth_failed"
        assert not any("calypsa_session=" in value for value in callback.headers.get_list("set-cookie"))


@pytest.mark.asyncio
async def test_dashboard_oauth_fails_closed_when_database_session_store_is_unavailable():
    requests: list[httpx.Request] = []
    app = create_app(
        oauth_client_id="client-id",
        oauth_client_secret="client-secret",
        oauth_redirect_uri="https://dashboard.example.com/auth/discord/callback",
        session_secret="test-session-secret-with-enough-entropy",
        oauth_transport=httpx.MockTransport(
            lambda request: requests.append(request) or httpx.Response(500)
        ),
    )
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="https://dashboard.example.com",
        ) as client:
            login = await client.get("/auth/discord/login", follow_redirects=False)
            state = login.cookies["calypsa_oauth_state"]
            callback = await client.get(
                "/auth/discord/callback", params={"code": "code", "state": state},
                follow_redirects=False,
            )
        assert callback.status_code == 303
        assert callback.headers["location"] == "/?auth_error=session_store_unavailable"
    assert requests == []
