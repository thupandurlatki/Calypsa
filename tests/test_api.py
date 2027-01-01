from __future__ import annotations

import asyncio
import gzip
from contextlib import asynccontextmanager
from types import SimpleNamespace

import httpx
import pytest
from fastapi import Request

from calypsa.api import (
    DASHBOARD_GUILD_CACHE_TTL_SECONDS,
    DASHBOARD_GUILD_RATE_LIMIT_MAX_ENTRIES,
    _prune_dashboard_guild_state,
    MAX_DISCORD_GUILD_LIST_RESPONSE_BYTES,
    MAX_DISCORD_OAUTH_RESPONSE_BYTES,
    _dashboard_session_cleanup_loop,
    _read_bounded_discord_json,
    _safe_csv_cell,
    _safe_discord_retry_after,
    create_app,
)


class FakeDatabase:
    def __init__(self, _url: str, *, fail: bool = False) -> None:
        self.fail = fail
        self.disposed = False
        self.sessions = object()
        self.guild_settings: dict[int, object] = {}
        self.security_settings: dict[int, object] = {}
        self.automod_settings: dict[int, object] = {}
        self.automod_rules: list[object] = []
        self.moderation_cases: list[object] = []
        self.roles: list[object] = []
        self.role_permissions: list[object] = []
        self.assignments: list[object] = []
        self.audit_events: list[object] = []

    @asynccontextmanager
    async def session(self):
        class FakeGuildSession:
            async def get(_self, model: object, guild_id: int):
                model_name = getattr(model, "__name__", "")
                if model_name == "GuildSecuritySettings":
                    return self.security_settings.get(guild_id)
                if model_name == "GuildAutoModSettings":
                    return self.automod_settings.get(guild_id)
                return self.guild_settings.get(guild_id)

            async def scalars(_self, statement: object):
                class Result:
                    def __init__(result_self, rows: list[object]) -> None:
                        result_self.rows = rows
                    def all(result_self) -> list[object]:
                        return result_self.rows
                entity = getattr(statement, "column_descriptions", [{}])[0].get("entity")
                if getattr(entity, "__name__", "") == "AutoModRule":
                    rows = list(self.automod_rules)
                    for criterion in getattr(statement, "_where_criteria", ()):
                        left = getattr(criterion, "left", None)
                        right = getattr(criterion, "right", None)
                        name = getattr(left, "name", None)
                        value = getattr(right, "value", None)
                        if name:
                            rows = [row for row in rows if getattr(row, name, None) == value]
                    rows.sort(key=lambda row: (row.rule_type, row.value))
                    return Result(rows)
                if getattr(entity, "__name__", "") == "ModerationCase":
                    rows = [row for row in self.moderation_cases if row.guild_id == next((getattr(c.right, "value", None) for c in getattr(statement, "_where_criteria", ()) if getattr(getattr(c, "left", None), "name", None) == "guild_id"), row.guild_id)]
                    for criterion in getattr(statement, "_where_criteria", ()):
                        left, right = getattr(criterion, "left", None), getattr(criterion, "right", None)
                        name, value = getattr(left, "name", None), getattr(right, "value", None)
                        operator_name = getattr(getattr(criterion, "operator", None), "__name__", "")
                        if not name or name == "guild_id":
                            continue
                        if operator_name == "lt":
                            rows = [row for row in rows if getattr(row, name, None) < value]
                        elif operator_name == "eq":
                            rows = [row for row in rows if getattr(row, name, None) == value]
                    rows.sort(key=lambda row: row.id, reverse=True)
                    limit_clause = getattr(statement, "_limit_clause", None)
                    limit_value = getattr(limit_clause, "value", limit_clause)
                    return Result(rows[:limit_value] if isinstance(limit_value, int) else rows)
                if getattr(entity, "__name__", "") == "AuditLogEntry":
                    rows = list(self.audit_events)
                    criteria = []
                    for criterion in getattr(statement, "_where_criteria", ()):
                        left = getattr(criterion, "left", None)
                        right = getattr(criterion, "right", None)
                        column_name = getattr(left, "name", None)
                        value = getattr(right, "value", None)
                        operator_name = getattr(getattr(criterion, "operator", None), "__name__", "")
                        if column_name:
                            criteria.append((column_name, operator_name, value))
                    for column_name, operator_name, value in criteria:
                        if operator_name == "eq":
                            rows = [row for row in rows if getattr(row, column_name, None) == value]
                        elif operator_name == "lt":
                            rows = [row for row in rows if getattr(row, column_name, None) < value]
                        elif operator_name == "ge":
                            rows = [row for row in rows if getattr(row, column_name, None) >= value]
                        elif operator_name == "le":
                            rows = [row for row in rows if getattr(row, column_name, None) <= value]
                    rows.sort(key=lambda row: row.id, reverse=True)
                    limit_clause = getattr(statement, "_limit_clause", None)
                    limit_value = getattr(limit_clause, "value", limit_clause)
                    if isinstance(limit_value, int):
                        rows = rows[:limit_value]
                    return Result(rows)
                entity_name = getattr(entity, "__name__", "")
                if entity_name == "GuildRole":
                    return Result(list(self.roles))
                if entity_name == "RolePermission":
                    return Result(list(self.role_permissions))
                if entity_name == "MemberRoleAssignment":
                    return Result(list(self.assignments))
                return Result([])

            async def scalar(_self, statement: object):
                entity = getattr(statement, "column_descriptions", [{}])[0].get("entity")
                entity_name = getattr(entity, "__name__", "")
                criteria = {}
                for criterion in getattr(statement, "_where_criteria", ()):
                    left = getattr(criterion, "left", None)
                    right = getattr(criterion, "right", None)
                    name = getattr(left, "name", None)
                    value = getattr(right, "value", None)
                    if name:
                        criteria[name] = value
                rows = (
                    self.roles if entity_name == "GuildRole"
                    else self.assignments if entity_name == "MemberRoleAssignment"
                    else self.automod_rules if entity_name == "AutoModRule"
                    else self.role_permissions
                )
                return next((
                    row for row in rows
                    if all(getattr(row, key, None) == value for key, value in criteria.items())
                ), None)

            def add(_self, item: object) -> None:
                model_name = item.__class__.__name__
                if model_name == "GuildRole":
                    self.roles.append(item)
                elif model_name == "RolePermission":
                    self.role_permissions.append(item)
                elif model_name == "AutoModRule":
                    item.id = max((getattr(existing, "id", 0) or 0 for existing in self.automod_rules), default=0) + 1
                    self.automod_rules.append(item)
                elif model_name == "MemberRoleAssignment":
                    self.assignments.append(item)
                elif hasattr(item, "guild_id") and hasattr(item, "spam_threshold"):
                    self.automod_settings[item.guild_id] = item
                elif hasattr(item, "guild_id") and hasattr(item, "raid_enabled"):
                    self.security_settings[item.guild_id] = item
                elif hasattr(item, "guild_id") and hasattr(item, "is_enabled"):
                    self.guild_settings[item.guild_id] = item
                elif hasattr(item, "event_type"):
                    if getattr(item, "id", None) is None:
                        item.id = max(
                            (getattr(existing, "id", 0) or 0 for existing in self.audit_events),
                            default=0,
                        ) + 1
                    self.audit_events.append(item)

            async def flush(_self) -> None:
                for role in self.roles:
                    if getattr(role, "id", None) is None:
                        role.id = max((getattr(existing, "id", 0) or 0 for existing in self.roles), default=0) + 1
                    if getattr(role, "is_system", None) is None:
                        role.is_system = False

            async def delete(_self, item: object) -> None:
                for collection in (self.roles, self.role_permissions, self.assignments, self.audit_events, self.automod_rules):
                    if item in collection:
                        collection.remove(item)

            async def execute(_self, statement: object) -> None:
                table = getattr(statement, "table", None)
                if getattr(table, "name", "") == "member_role_assignments":
                    criteria = {}
                    for criterion in getattr(statement, "_where_criteria", ()):
                        left = getattr(criterion, "left", None)
                        right = getattr(criterion, "right", None)
                        name = getattr(left, "name", None)
                        value = getattr(right, "value", None)
                        if name:
                            criteria[name] = value
                    self.assignments[:] = [
                        row for row in self.assignments
                        if not all(getattr(row, key, None) == value for key, value in criteria.items())
                    ]

            async def commit(_self) -> None:
                return None
        yield FakeGuildSession()

    async def check_connection(self) -> None:
        if self.fail:
            raise RuntimeError("private connection detail")

    async def dispose(self) -> None:
        self.disposed = True


class FakeSessionStore:
    def __init__(self, _sessions: object, _secret: str) -> None:
        self.rows: dict[str, object] = {}
        self.prune_calls = 0

    async def create(self, session_id: str, **values: object) -> None:
        from types import SimpleNamespace
        self.rows[session_id] = SimpleNamespace(
            user_id=str(values["user_id"]),
            username=str(values["username"]),
            access_token=str(values["access_token"]),
            refresh_token=str(values["refresh_token"]),
            access_token_expires_at=__import__("datetime").datetime.now(__import__("datetime").timezone.utc)
                + __import__("datetime").timedelta(seconds=int(values["expires_in"])),
        )

    async def get(self, session_id: str):
        return self.rows.get(session_id)
    async def get_identity(self, session_id: str):
        row = self.rows.get(session_id)
        if row is None:
            return None
        from types import SimpleNamespace
        return SimpleNamespace(user_id=row.user_id, username=row.username)

    async def prune(self, **_kwargs: object) -> int:
        self.prune_calls += 1
        return 0


    async def refresh_tokens(
        self, session_id: str, *, expected_refresh_token: str, refresh,
    ):
        if not hasattr(self, "_refresh_lock"):
            self._refresh_lock = asyncio.Lock()
        async with self._refresh_lock:
            row = self.rows.get(session_id)
            if row is None:
                return None
            if row.refresh_token == expected_refresh_token:
                access_token, refresh_token, expires_in = await refresh()
                row.access_token = access_token
                row.refresh_token = refresh_token
                row.access_token_expires_at = (
                    __import__("datetime").datetime.now(__import__("datetime").timezone.utc)
                    + __import__("datetime").timedelta(seconds=expires_in)
                )
            return row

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
        for public_response in (live, ready):
            for private_header in (
                "cache-control", "pragma", "x-content-type-options",
                "referrer-policy", "x-frame-options",
            ):
                assert private_header not in public_response.headers
    assert instances[0].disposed is True


@pytest.mark.asyncio
async def test_dashboard_auth_readiness_requires_oauth_configuration_and_session_store():
    class Store:
        async def prune(self, *, batch_size: int) -> int:
            return 0
    app = create_app(
        database_url="postgresql://localhost/calypsa",
        database_factory=FakeDatabase,
        oauth_client_id="client-id",
        oauth_client_secret="client-secret",
        oauth_redirect_uri="https://dashboard.example.com/auth/discord/callback",
        session_secret="s" * 48,
        session_store_factory=lambda _sessions, _secret: Store(),
    )
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test",
        ) as client:
            response = await client.get("/health/auth-ready")
        assert response.status_code == 200
        assert response.json() == {
            "status": "ready", "oauth": "configured", "session_store": "available",
        }


@pytest.mark.asyncio
async def test_dashboard_auth_readiness_reports_missing_oauth_without_secret_details():
    class Store:
        async def prune(self, *, batch_size: int) -> int:
            return 0

    app = create_app(
        database_url="postgresql://localhost/calypsa",
        database_factory=FakeDatabase,
        session_secret="s" * 48,
        session_store_factory=lambda _sessions, _secret: Store(),
    )
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test",
        ) as client:
            response = await client.get("/health/auth-ready")
        assert response.status_code == 503
        assert response.json() == {
            "detail": {"status": "not_ready", "oauth": "misconfigured"},
        }
        assert "client-secret" not in response.text
        assert "session" not in response.text.lower().replace("session_store", "")


@pytest.mark.asyncio
async def test_dashboard_auth_readiness_reports_unavailable_session_store():
    app = create_app(
        database_url="postgresql://localhost/calypsa",
        database_factory=FakeDatabase,
        session_secret="short",
        oauth_client_id="client-id",
        oauth_client_secret="client-secret",
        oauth_redirect_uri="https://dashboard.example.com/auth/discord/callback",
    )
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test",
        ) as client:
            response = await client.get("/health/auth-ready")
        assert response.status_code == 503
        assert response.json() == {
            "detail": {"status": "not_ready", "session_store": "unavailable"},
        }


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
    application = object()
    monkeypatch.setattr(api_module, "api_runtime_settings", lambda: ("0.0.0.0", 8123))
    monkeypatch.setattr(api_module, "create_app", lambda: application)
    monkeypatch.setitem(sys.modules, "uvicorn", SimpleNamespace(run=lambda *args, **kwargs: calls.append((args, kwargs))))
    api_module.run()
    assert api_module.log.level == api_module.logging.INFO
    assert api_module.diagnostic_log.name == "uvicorn.error"
    assert calls == [((application,), {
        "host": "0.0.0.0", "port": 8123, "log_level": "info", "access_log": False,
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
            assert login.headers["cache-control"] == "no-store"
            assert login.headers["x-content-type-options"] == "nosniff"
            assert login.headers["referrer-policy"] == "no-referrer"
            assert login.headers["x-frame-options"] == "DENY"
            from urllib.parse import parse_qs, urlsplit
            query = parse_qs(urlsplit(login.headers["location"]).query)
            state = query["state"][0]
            assert query["scope"] == ["identify guilds"]
            assert query["code_challenge_method"] == ["S256"]
            assert login.cookies["calypsa_oauth_state"] == state
            verifier_cookie = login.cookies["calypsa_oauth_verifier"]
            from itsdangerous import URLSafeTimedSerializer
            verifier_data = URLSafeTimedSerializer(
                "test-session-secret-with-enough-entropy", salt="calypsa-oauth-verifier",
            ).loads(verifier_cookie, max_age=600)
            assert verifier_data["state"] == state
            assert verifier_data["verifier"] not in login.headers["location"]
            assert "httponly" in login.headers["set-cookie"].lower()
            assert "secure" in login.headers["set-cookie"].lower()

            callback = await client.get(
                "/auth/discord/callback", params={"code": "one-time-code", "state": state},
                follow_redirects=False,
            )
            assert callback.status_code == 303
            assert callback.headers["cache-control"] == "no-store"
            assert callback.headers["x-content-type-options"] == "nosniff"
            assert callback.headers["referrer-policy"] == "no-referrer"
            assert callback.headers["x-frame-options"] == "DENY"
            assert callback.headers["location"] == "/"
            callback_cookies = callback.headers.get_list("set-cookie")
            assert any("calypsa_oauth_state" in value for value in callback_cookies)
            assert any("calypsa_oauth_verifier" in value for value in callback_cookies)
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
            assert logout.headers["cache-control"] == "no-store"
            assert logout.headers["pragma"] == "no-cache"
            assert logout.headers["x-content-type-options"] == "nosniff"
            assert logout.headers["referrer-policy"] == "no-referrer"
            assert logout.headers["x-frame-options"] == "DENY"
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
        assert response.headers["cache-control"] == "no-store"
        assert response.headers["pragma"] == "no-cache"
        assert response.headers["x-content-type-options"] == "nosniff"
        assert response.headers["referrer-policy"] == "no-referrer"
        assert response.headers["x-frame-options"] == "DENY"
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
        assert response.headers["cache-control"] == "no-store"
        assert response.headers["x-content-type-options"] == "nosniff"
        assert response.headers["referrer-policy"] == "no-referrer"
        assert response.headers["x-frame-options"] == "DENY"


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
@pytest.mark.parametrize(
    "redirect_uri",
    [
        "https://dashboard.example.com/other",
        "https://dashboard.example.com/auth/discord/callback/",
        "https://dashboard.example.com/auth/discord/callback?next=/",
        "https://dashboard.example.com/auth/discord/callback?",
        "https://dashboard.example.com/auth/discord/callback#fragment",
        "https://dashboard.example.com/auth/discord/callback#",
        "https://user@dashboard.example.com/auth/discord/callback",
        "https://dashboard.example.com:0/auth/discord/callback",
        "https://dashboard.example.com:70000/auth/discord/callback",
        "https://dashboard..example.com/auth/discord/callback",
        "https://_dashboard.example.com/auth/discord/callback",
        "https://-dashboard.example.com/auth/discord/callback",
        "https://dashboard-.example.com/auth/discord/callback",
        "https://dashboard.example.123/auth/discord/callback",
        "https://dashboard.example.com./auth/discord/callback",
        "https://dashboard.example.com%2eattacker.example/auth/discord/callback",
        "https://127.0.0.999/auth/discord/callback",
        f"https://{'a' * 64}.example.com/auth/discord/callback",
        "https://dashboard.example.com\\attacker/auth/discord/callback",
        " https://dashboard.example.com/auth/discord/callback",
        "https://dashboard.example.com/auth/discord/callback ",
    ],
)
async def test_dashboard_oauth_rejects_noncanonical_callback_redirect_uris(redirect_uri: str):
    app = create_app(
        oauth_client_id="client-id",
        oauth_client_secret="client-secret",
        oauth_redirect_uri=redirect_uri,
        session_secret="test-session-secret-with-enough-entropy",
    )
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="https://dashboard.example.com",
        ) as client:
            response = await client.get("/auth/discord/login")

    assert response.status_code == 503
    assert response.json() == {"detail": "Dashboard OAuth redirect URI is invalid."}


@pytest.mark.asyncio
async def test_dashboard_oauth_accepts_valid_hyphenated_dns_callback_hostname():
    app = create_app(
        oauth_client_id="client-id",
        oauth_client_secret="client-secret",
        oauth_redirect_uri="https://calypsa-dashboard.example.com/auth/discord/callback",
        session_secret="test-session-secret-with-enough-entropy",
    )
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="https://calypsa-dashboard.example.com",
        ) as client:
            response = await client.get("/auth/discord/login", follow_redirects=False)

    assert response.status_code == 302
    assert "redirect_uri=https%3A%2F%2Fcalypsa-dashboard.example.com%2Fauth%2Fdiscord%2Fcallback" in response.headers["location"]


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


@pytest.mark.asyncio
async def test_dashboard_guilds_returns_only_manageable_servers_without_exposing_tokens(caplog):
    caplog.set_level(20)
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.path == "/api/oauth2/token":
            return httpx.Response(200, json={
                "access_token": "private-access-token", "refresh_token": "private-refresh-token",
                "expires_in": 3600, "scope": "identify guilds",
            })
        if request.url.path == "/api/users/@me":
            return httpx.Response(200, json={"id": "123456789", "username": "guild-admin"})
        if request.url.path == "/api/users/@me/guilds":
            assert request.headers["Authorization"] == "Bearer private-access-token"
            return httpx.Response(200, json=[
                {"id": "10", "name": "No Access", "owner": False, "permissions": "0"},
                {"id": "11", "name": "Managed", "owner": False, "permissions": "32"},
                {"id": "12", "name": "Owned", "owner": True, "permissions": "0"},
                {"id": "13", "name": "Malformed", "owner": False, "permissions": "invalid"},
                {"id": "１４", "name": "Unicode ID", "owner": True, "permissions": "0"},
                {"id": "9" * 20, "name": "Out-of-range ID", "owner": True, "permissions": "0"},
                {"id": "+15", "name": "Signed ID", "owner": True, "permissions": "0"},
                {"id": "14", "name": "Negative permissions", "owner": False, "permissions": "-1"},
                {"id": "15", "name": "Unicode permissions", "owner": False, "permissions": "３２"},
                {"id": "16", "name": "Signed permissions", "owner": False, "permissions": "+32"},
                {"id": "17", "name": "Overlong permissions", "owner": False, "permissions": "9" * 21},
                {"id": "19", "name": "Out-of-range permissions", "owner": False, "permissions": "18446744073709551648"},
                {"id": "20", "name": "Maximum uint64 permissions", "owner": False, "permissions": "18446744073709551615"},
                {"id": "21", "name": "Integer Managed", "owner": False, "permissions": 32},
                {"id": "22", "name": "New Permissions Managed", "owner": False, "permissions": 0, "permissions_new": "32"},
                {"id": "23", "name": "Owner Without Permissions", "owner": True},
                {"id": "24", "name": "Boolean Permissions", "owner": False, "permissions": True},
                {"id": "25", "name": "Negative Integer Permissions", "owner": False, "permissions": -1},
            ])
        return httpx.Response(404)

    app = create_app(
        oauth_client_id="client-id", oauth_client_secret="client-secret",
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
            await client.get("/auth/discord/callback", params={"code": "code", "state": state}, follow_redirects=False)
            response = await client.get("/api/v1/guilds")
        assert response.status_code == 200
        assert response.json() == {"guilds": [
            {"id": "21", "name": "Integer Managed", "icon": None, "is_owner": False, "can_manage": True},
            {"id": "11", "name": "Managed", "icon": None, "is_owner": False, "can_manage": True},
            {"id": "20", "name": "Maximum uint64 permissions", "icon": None, "is_owner": False, "can_manage": True},
            {"id": "22", "name": "New Permissions Managed", "icon": None, "is_owner": False, "can_manage": True},
            {"id": "12", "name": "Owned", "icon": None, "is_owner": True, "can_manage": True},
            {"id": "23", "name": "Owner Without Permissions", "icon": None, "is_owner": True, "can_manage": True},
        ]}
        assert "private-access-token" not in response.text
        assert "private-refresh-token" not in response.text
    assert requests[-1].url.path == "/api/users/@me/guilds"
    assert "identify=True guilds=True" in caplog.text
    assert "total=18" in caplog.text and "manageable=6" in caplog.text
    assert "Managed" not in caplog.text
    assert "123456789" not in caplog.text


@pytest.mark.asyncio
async def test_dashboard_guild_lookups_coalesce_and_serve_stale_cache_when_rate_limited():
    import hashlib

    requests: list[httpx.Request] = []
    guild_list_calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal guild_list_calls
        requests.append(request)
        if request.url.path == "/api/oauth2/token":
            return httpx.Response(200, json={
                "access_token": "guild-cache-access",
                "refresh_token": "guild-cache-refresh",
                "expires_in": 3600,
            })
        if request.url.path == "/api/users/@me":
            return httpx.Response(200, json={"id": "123456789", "username": "guild-cache-user"})
        if request.url.path == "/api/users/@me/guilds":
            guild_list_calls += 1
            if guild_list_calls == 1:
                return httpx.Response(200, json=[
                    {"id": "777", "name": "Cached Guild", "owner": True},
                ])
            return httpx.Response(
                429,
                headers={"Retry-After": "17"},
                json={"message": "You are being rate limited."},
            )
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
            transport=httpx.ASGITransport(app=app),
            base_url="https://dashboard.example.com",
        ) as client:
            login = await client.get("/auth/discord/login", follow_redirects=False)
            state = login.cookies["calypsa_oauth_state"]
            await client.get(
                "/auth/discord/callback",
                params={"code": "code", "state": state},
                follow_redirects=False,
            )

            # The extended-controls panel performs several protected requests at once.
            burst = await asyncio.gather(
                *(client.get("/api/v1/guilds") for _ in range(8))
            )
            expected = {"guilds": [{
                "id": "777",
                "name": "Cached Guild",
                "icon": None,
                "is_owner": True,
                "can_manage": True,
            }]}
            assert all(response.status_code == 200 for response in burst)
            assert all(response.json() == expected for response in burst)
            assert guild_list_calls == 1

            # Age the cached entry past its normal TTL but keep it inside the
            # explicitly bounded stale fallback window.
            session_id = client.cookies.get("calypsa_session")
            assert session_id is not None
            cache_key = hashlib.sha256(
                f"123456789:{session_id}".encode("utf-8"),
            ).hexdigest()
            _cached_at, cached_result = app.state.dashboard_guild_cache[cache_key]
            app.state.dashboard_guild_cache[cache_key] = (
                asyncio.get_running_loop().time() - DASHBOARD_GUILD_CACHE_TTL_SECONDS - 1,
                cached_result,
            )

            rate_limited = await client.get("/api/v1/guilds")
            assert rate_limited.status_code == 200
            assert rate_limited.json() == expected
            assert guild_list_calls == 2

            # Retry-After cooldown should use the same bounded cache and avoid
            # making another request to Discord while the 429 window is active.
            during_cooldown = await client.get("/api/v1/guilds")
            assert during_cooldown.status_code == 200
            assert during_cooldown.json() == expected
            assert guild_list_calls == 2

    assert [request.url.path for request in requests].count("/api/users/@me/guilds") == 2


@pytest.mark.asyncio
async def test_dashboard_guilds_refreshes_expired_access_token_and_rotates_credentials():
    from datetime import UTC, datetime, timedelta
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.path == "/api/oauth2/token" and request.content and b"grant_type=authorization_code" in request.content:
            return httpx.Response(200, json={
                "access_token": "initial-access", "refresh_token": "initial-refresh", "expires_in": 3600,
            })
        if request.url.path == "/api/users/@me":
            return httpx.Response(200, json={"id": "123456789", "username": "refresh-user"})
        if request.url.path == "/api/oauth2/token":
            assert b"grant_type=refresh_token" in request.content
            assert b"refresh_token=initial-refresh" in request.content
            return httpx.Response(200, json={
                "access_token": "rotated-access", "refresh_token": "rotated-refresh", "expires_in": 3600,
            })
        if request.url.path == "/api/users/@me/guilds":
            assert request.headers["Authorization"] == "Bearer rotated-access"
            return httpx.Response(200, json=[])
        return httpx.Response(404)

    stores: list[FakeSessionStore] = []
    def store_factory(sessions: object, secret: str) -> FakeSessionStore:
        store = FakeSessionStore(sessions, secret)
        stores.append(store)
        return store

    app = create_app(
        oauth_client_id="client-id", oauth_client_secret="client-secret",
        oauth_redirect_uri="https://dashboard.example.com/auth/discord/callback",
        session_secret="test-session-secret-with-enough-entropy",
        oauth_transport=httpx.MockTransport(handler),
        database_url="postgresql://localhost/calypsa",
        database_factory=FakeDatabase,
        session_store_factory=store_factory,
    )
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="https://dashboard.example.com",
        ) as client:
            login = await client.get("/auth/discord/login", follow_redirects=False)
            state = login.cookies["calypsa_oauth_state"]
            await client.get("/auth/discord/callback", params={"code": "code", "state": state}, follow_redirects=False)
            session_id = client.cookies.get("calypsa_session")
            assert session_id is not None
            stores[0].rows[session_id].access_token_expires_at = datetime.now(UTC) - timedelta(seconds=1)
            response = await client.get("/api/v1/guilds")
        assert response.status_code == 200
        assert response.json() == {"guilds": []}
        assert stores[0].rows[session_id].access_token == "rotated-access"
        assert stores[0].rows[session_id].refresh_token == "rotated-refresh"
    assert [request.url.path for request in requests].count("/api/oauth2/token") == 2


@pytest.mark.asyncio
async def test_dashboard_api_prunes_sessions_on_startup_and_stops_cleanup_worker():
    app = create_app(
        database_url="postgresql://localhost/calypsa",
        database_factory=FakeDatabase,
        session_store_factory=FakeSessionStore,
        session_secret="a-dashboard-session-secret-with-sufficient-entropy",
    )
    async with app.router.lifespan_context(app):
        store = app.state.dashboard_session_store
        task = app.state.dashboard_session_cleanup_task
        assert store.prune_calls == 1
        assert task is not None and not task.done()
    assert task.cancelled()


@pytest.mark.asyncio
async def test_dashboard_guild_overview_revalidates_manage_access_and_returns_safe_configuration():
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.path == "/api/oauth2/token":
            return httpx.Response(200, json={
                "access_token": "overview-access", "refresh_token": "overview-refresh", "expires_in": 3600,
            })
        if request.url.path == "/api/users/@me":
            return httpx.Response(200, json={"id": "123456789", "username": "overview-admin"})
        if request.url.path == "/api/users/@me/guilds":
            return httpx.Response(200, json=[
                {"id": "777", "name": "Managed Guild", "owner": False, "permissions": "32"},
                {"id": "778", "name": "Read Only Guild", "owner": False, "permissions": "0"},
            ])
        return httpx.Response(404)

    database_instances: list[FakeDatabase] = []
    def database_factory(url: str) -> FakeDatabase:
        db = FakeDatabase(url)
        db.guild_settings[777] = SimpleNamespace(is_enabled=True)
        database_instances.append(db)
        return db

    app = create_app(
        oauth_client_id="client-id", oauth_client_secret="client-secret",
        oauth_redirect_uri="https://dashboard.example.com/auth/discord/callback",
        session_secret="test-session-secret-with-enough-entropy",
        oauth_transport=httpx.MockTransport(handler),
        database_url="postgresql://localhost/calypsa",
        database_factory=database_factory,
        session_store_factory=FakeSessionStore,
    )
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="https://dashboard.example.com",
        ) as client:
            login = await client.get("/auth/discord/login", follow_redirects=False)
            state = login.cookies["calypsa_oauth_state"]
            await client.get("/auth/discord/callback", params={"code": "code", "state": state}, follow_redirects=False)
            overview = await client.get("/api/v1/guilds/777")
            denied = await client.get("/api/v1/guilds/778")
        assert overview.status_code == 200
        assert overview.json() == {
            "guild": {
                "id": "777", "name": "Managed Guild", "icon": None,
                "is_owner": False, "can_manage": True,
            },
            "configuration": {"configured": True, "enabled": True},
            "can_manage_settings": False,
            "can_view_audit": False,
            "can_manage_automod": False,
            "can_manage_rbac": False,
        }
        assert denied.status_code == 404
        assert denied.json()["detail"] == "Server not found."
    assert database_instances[0].guild_settings[777].is_enabled is True


@pytest.mark.asyncio
async def test_dashboard_core_availability_update_is_owner_only_and_audited():
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.path == "/api/oauth2/token":
            return httpx.Response(200, json={
                "access_token": "settings-access", "refresh_token": "settings-refresh", "expires_in": 3600,
            })
        if request.url.path == "/api/users/@me":
            return httpx.Response(200, json={"id": "123456789", "username": "server-owner"})
        if request.url.path == "/api/users/@me/guilds":
            return httpx.Response(200, json=[
                {"id": "777", "name": "Owned Guild", "owner": True, "permissions": "0"},
                {"id": "778", "name": "Managed Guild", "owner": False, "permissions": "32"},
            ])
        return httpx.Response(404)

    databases: list[FakeDatabase] = []
    def database_factory(url: str) -> FakeDatabase:
        db = FakeDatabase(url)
        db.guild_settings[777] = SimpleNamespace(guild_id=777, is_enabled=True)
        databases.append(db)
        return db

    app = create_app(
        oauth_client_id="client-id", oauth_client_secret="client-secret",
        oauth_redirect_uri="https://dashboard.example.com/auth/discord/callback",
        session_secret="test-session-secret-with-enough-entropy",
        oauth_transport=httpx.MockTransport(handler),
        database_url="postgresql://localhost/calypsa",
        database_factory=database_factory,
        session_store_factory=FakeSessionStore,
    )
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="https://dashboard.example.com",
        ) as client:
            login = await client.get("/auth/discord/login", follow_redirects=False)
            state = login.cookies["calypsa_oauth_state"]
            await client.get("/auth/discord/callback", params={"code": "code", "state": state}, follow_redirects=False)
            allowed = await client.patch("/api/v1/guilds/777/settings", json={"enabled": False})
            denied = await client.patch("/api/v1/guilds/778/settings", json={"enabled": False})
        assert allowed.status_code == 200
        assert allowed.json() == {"guild_id": "777", "enabled": False, "changed": True}
        assert denied.status_code == 403
        assert databases[0].guild_settings[777].is_enabled is False
        assert len(databases[0].audit_events) == 1
        event = databases[0].audit_events[0]
        assert event.event_type == "dashboard_guild_settings_changed"
        assert event.actor_id == 123456789
        assert event.details == {"setting": "is_enabled", "previous": True, "enabled": False}


@pytest.mark.asyncio
async def test_dashboard_core_availability_update_rejects_non_boolean_values():
    app = create_app(
        oauth_client_id="client-id", oauth_client_secret="client-secret",
        oauth_redirect_uri="https://dashboard.example.com/auth/discord/callback",
        session_secret="test-session-secret-with-enough-entropy",
    )
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="https://dashboard.example.com",
        ) as client:
            response = await client.patch("/api/v1/guilds/777/settings", json={"enabled": "false"})
        assert response.status_code == 422


@pytest.mark.asyncio
async def test_dashboard_rbac_manager_can_change_settings_with_discord_manage_access():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/oauth2/token":
            return httpx.Response(200, json={
                "access_token": "rbac-access", "refresh_token": "rbac-refresh", "expires_in": 3600,
            })
        if request.url.path == "/api/users/@me":
            return httpx.Response(200, json={"id": "123456789", "username": "rbac-manager"})
        if request.url.path == "/api/users/@me/guilds":
            return httpx.Response(200, json=[
                {"id": "778", "name": "Managed Guild", "owner": False, "permissions": "32"},
            ])
        return httpx.Response(404)

    async def rbac_checker(
        _session: object, guild_id: int, user_id: int, is_owner: bool, permission: str,
    ) -> bool:
        return guild_id == 778 and user_id == 123456789 and not is_owner and permission == "security.manage"

    databases: list[FakeDatabase] = []
    def database_factory(url: str) -> FakeDatabase:
        database = FakeDatabase(url)
        databases.append(database)
        return database

    app = create_app(
        oauth_client_id="client-id", oauth_client_secret="client-secret",
        oauth_redirect_uri="https://dashboard.example.com/auth/discord/callback",
        session_secret="test-session-secret-with-enough-entropy",
        oauth_transport=httpx.MockTransport(handler),
        database_url="postgresql://localhost/calypsa",
        database_factory=database_factory,
        session_store_factory=FakeSessionStore,
        rbac_checker=rbac_checker,
    )
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="https://dashboard.example.com",
        ) as client:
            login = await client.get("/auth/discord/login", follow_redirects=False)
            state = login.cookies["calypsa_oauth_state"]
            await client.get("/auth/discord/callback", params={"code": "code", "state": state}, follow_redirects=False)
            overview = await client.get("/api/v1/guilds/778")
            initialized = await client.patch("/api/v1/guilds/778/settings", json={"enabled": True})
        assert overview.status_code == 200
        assert overview.json()["configuration"] == {"configured": False, "enabled": None}
        assert overview.json()["can_manage_settings"] is True
        assert initialized.status_code == 200
        assert initialized.json() == {"guild_id": "778", "enabled": True, "changed": True}
        assert databases[0].guild_settings[778].is_enabled is True
        assert len(databases[0].audit_events) == 1
        event = databases[0].audit_events[0]
        assert event.event_type == "dashboard_guild_settings_changed"
        assert event.actor_id == 123456789
        assert event.details == {"setting": "is_enabled", "previous": None, "enabled": True}


@pytest.mark.asyncio
async def test_dashboard_audit_endpoint_requires_logs_view_and_redacts_sensitive_details():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/oauth2/token":
            return httpx.Response(200, json={
                "access_token": "audit-access", "refresh_token": "audit-refresh", "expires_in": 3600,
            })
        if request.url.path == "/api/users/@me":
            return httpx.Response(200, json={"id": "123456789", "username": "audit-owner"})
        if request.url.path == "/api/users/@me/guilds":
            return httpx.Response(200, json=[
                {"id": "777", "name": "Audit Guild", "owner": True, "permissions": "0"},
                {"id": "778", "name": "Managed but no RBAC", "owner": False, "permissions": "32"},
            ])
        return httpx.Response(404)

    databases: list[FakeDatabase] = []
    def database_factory(url: str) -> FakeDatabase:
        db = FakeDatabase(url)
        created = __import__("datetime").datetime(2026, 12, 20, tzinfo=__import__("datetime").timezone.utc)
        db.audit_events = [
            SimpleNamespace(
                id=91, guild_id=777, event_type="member_banned", actor_id=123,
                target_id=456, details={
                    "reason": "spam", "access_token": "must-not-leak",
                    "nested": {
                        "secret": "hidden", "count": 2,
                        "session_identifier": "session-must-not-leak",
                        "Authorization": "bearer-must-not-leak",
                        "api_key": "key-must-not-leak",
                        "webhook_url": "https://discord.com/api/webhooks/123/webhook-must-not-leak",
                        "jwt": "jwt-must-not-leak",
                        "signing_key": "signing-key-must-not-leak",
                        "bearer": "bearer-value-must-not-leak",
                        "signature": "signature-must-not-leak",
                        "csrf": "csrf-must-not-leak",
                        "otp": "otp-must-not-leak",
                        "mfa_code": "mfa-must-not-leak",
                        "verification_code": "verification-must-not-leak",
                        "items": [{"refresh_token": "refresh-must-not-leak"}] * 25,
                        "long_text": "x" * 600,
                        "many_keys": {f"field-{index}": index for index in range(40)},
                        "deep": {"a": {"b": {"c": {"d": {"e": {"f": {"g": "too-deep"}}}}}}},

                    },
                }, created_at=created,
            ),
            SimpleNamespace(id=90, guild_id=777, event_type="member_join", actor_id=None,
                target_id=789, details={"note": "older"}, created_at=created),
            SimpleNamespace(id=88, guild_id=777, event_type="=1+1", actor_id=123,
                target_id=456, details={}, created_at=created),
            SimpleNamespace(id=89, guild_id=778, event_type="other_guild", actor_id=None,
                target_id=None, details={}, created_at=created),
        ]
        databases.append(db)
        return db

    app = create_app(
        oauth_client_id="client-id", oauth_client_secret="client-secret",
        oauth_redirect_uri="https://dashboard.example.com/auth/discord/callback",
        session_secret="test-session-secret-with-enough-entropy",
        oauth_transport=httpx.MockTransport(handler),
        database_url="postgresql://localhost/calypsa",
        database_factory=database_factory,
        session_store_factory=FakeSessionStore,
    )
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="https://dashboard.example.com",
        ) as client:
            login = await client.get("/auth/discord/login", follow_redirects=False)
            state = login.cookies["calypsa_oauth_state"]
            await client.get("/auth/discord/callback", params={"code": "code", "state": state}, follow_redirects=False)
            events = await client.get("/api/v1/guilds/777/audit?limit=1")
            older = await client.get("/api/v1/guilds/777/audit?limit=1&before_id=91")
            exported = await client.get("/api/v1/guilds/777/audit/export")
            denied = await client.get("/api/v1/guilds/778/audit")
            denied_export = await client.get("/api/v1/guilds/778/audit/export")
            invalid_limit = await client.get("/api/v1/guilds/777/audit?limit=101")
            client.cookies.clear()
            unauthenticated = await client.get("/api/v1/guilds/777/audit")
            api_prefix = await client.get("/api/v1")
            auth_prefix = await client.get("/auth")
            api_nested_404 = await client.get("/api/v1/no-such-route")
            auth_nested_404 = await client.get("/auth/no-such-route")
            api_lookalike = await client.get("/api/v10")
            api_sibling = await client.get("/api/v1x")
            auth_lookalike = await client.get("/author")
            auth_sibling = await client.get("/authentic")
        assert events.status_code == 200
        assert events.headers["cache-control"] == "no-store"
        assert events.headers["pragma"] == "no-cache"
        assert events.headers["x-content-type-options"] == "nosniff"
        assert events.headers["referrer-policy"] == "no-referrer"
        assert events.headers["x-frame-options"] == "DENY"
        assert exported.status_code == 200
        assert exported.headers["cache-control"] == "no-store"
        assert exported.headers["pragma"] == "no-cache"
        assert exported.headers["x-content-type-options"] == "nosniff"
        assert exported.headers["referrer-policy"] == "no-referrer"
        assert exported.headers["x-frame-options"] == "DENY"
        assert "[REDACTED]" in exported.text
        assert "'=1+1" in exported.text
        assert "\\r\\n=1+1" not in exported.text
        for sensitive_value in (
            "must-not-leak", "session-must-not-leak", "bearer-must-not-leak",
            "key-must-not-leak", "refresh-must-not-leak",
            "webhook-must-not-leak", "jwt-must-not-leak",
            "signing-key-must-not-leak", "bearer-value-must-not-leak",
            "signature-must-not-leak", "csrf-must-not-leak",
            "otp-must-not-leak", "mfa-must-not-leak", "verification-must-not-leak",
        ):
            assert sensitive_value not in exported.text
        assert denied_export.status_code == 403
        assert denied_export.headers["cache-control"] == "no-store"
        assert denied_export.headers["pragma"] == "no-cache"
        assert denied_export.headers["x-content-type-options"] == "nosniff"
        assert denied_export.headers["referrer-policy"] == "no-referrer"
        assert denied_export.headers["x-frame-options"] == "DENY"
        event = events.json()["events"][0]
        assert event["event_type"] == "member_banned"
        assert event["details"] == {
            "reason": "spam", "access_token": "[REDACTED]",
            "nested": {
                "secret": "[REDACTED]", "count": 2,
                "session_identifier": "[REDACTED]",
                "Authorization": "[REDACTED]",
                "api_key": "[REDACTED]",
                "webhook_url": "[REDACTED]",
                "jwt": "[REDACTED]",
                "signing_key": "[REDACTED]",
                "bearer": "[REDACTED]",
                "signature": "[REDACTED]",
                "csrf": "[REDACTED]",
                "otp": "[REDACTED]",
                "mfa_code": "[REDACTED]",
                "verification_code": "[REDACTED]",
                "items": [{"refresh_token": "[REDACTED]"}] * 20,
                "long_text": "x" * 500,
                "many_keys": {f"field-{index}": index for index in range(30)},
                "deep": {"a": {"b": {"c": {"d": "[TRUNCATED]"}}}},
            },
        }
        assert events.json()["next_cursor"] == 91
        assert older.status_code == 200
        assert [item["id"] for item in older.json()["events"]] == [90]
        assert older.json()["next_cursor"] == 90
        assert all(secret not in events.text for secret in (
            "must-not-leak", "session-must-not-leak", "bearer-must-not-leak",
            "key-must-not-leak", "refresh-must-not-leak",
        ))
        assert denied.status_code == 403
        assert invalid_limit.status_code == 422
        assert invalid_limit.headers["cache-control"] == "no-store"
        assert invalid_limit.headers["pragma"] == "no-cache"
        assert invalid_limit.headers["x-content-type-options"] == "nosniff"
        assert invalid_limit.headers["referrer-policy"] == "no-referrer"
        assert invalid_limit.headers["x-frame-options"] == "DENY"
        assert unauthenticated.status_code == 401
        assert unauthenticated.headers["cache-control"] == "no-store"
        assert unauthenticated.headers["x-content-type-options"] == "nosniff"
        assert unauthenticated.headers["referrer-policy"] == "no-referrer"
        assert unauthenticated.headers["x-frame-options"] == "DENY"
        for exact_prefix_response in (api_prefix, auth_prefix):
            assert exact_prefix_response.status_code == 404
            assert exact_prefix_response.headers["cache-control"] == "no-store"
            assert exact_prefix_response.headers["pragma"] == "no-cache"
            assert exact_prefix_response.headers["x-content-type-options"] == "nosniff"
            assert exact_prefix_response.headers["referrer-policy"] == "no-referrer"
            assert exact_prefix_response.headers["x-frame-options"] == "DENY"
        for private_nested_404 in (api_nested_404, auth_nested_404):
            assert private_nested_404.status_code == 404
            assert private_nested_404.headers["cache-control"] == "no-store"
            assert private_nested_404.headers["pragma"] == "no-cache"
            assert private_nested_404.headers["x-content-type-options"] == "nosniff"
            assert private_nested_404.headers["referrer-policy"] == "no-referrer"
            assert private_nested_404.headers["x-frame-options"] == "DENY"
        for unrelated in (api_lookalike, api_sibling, auth_lookalike, auth_sibling):
            assert unrelated.status_code == 404
            assert "cache-control" not in unrelated.headers
            assert "pragma" not in unrelated.headers
            assert "x-content-type-options" not in unrelated.headers
            assert "referrer-policy" not in unrelated.headers
            assert "x-frame-options" not in unrelated.headers
    assert databases[0].audit_events[0].guild_id == 777


@pytest.mark.asyncio
async def test_dashboard_automod_requires_internal_rbac_beyond_discord_manage_server():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/oauth2/token":
            return httpx.Response(200, json={
                "access_token": "automod-manager-access", "refresh_token": "automod-manager-refresh", "expires_in": 3600,
            })
        if request.url.path == "/api/users/@me":
            return httpx.Response(200, json={"id": "123456789", "username": "discord-manager"})
        if request.url.path == "/api/users/@me/guilds":
            return httpx.Response(200, json=[
                {"id": "777", "name": "Managed Guild", "owner": False, "permissions": "32"},
            ])
        return httpx.Response(404)

    async def deny_automod(_session, _guild_id, _user_id, _is_owner, permission):
        return permission != "automod.manage"

    app = create_app(
        oauth_client_id="client-id", oauth_client_secret="client-secret",
        oauth_redirect_uri="https://dashboard.example.com/auth/discord/callback",
        session_secret="test-session-secret-with-enough-entropy",
        oauth_transport=httpx.MockTransport(handler),
        database_url="postgresql://localhost/calypsa",
        database_factory=FakeDatabase,
        session_store_factory=FakeSessionStore,
        rbac_checker=deny_automod,
    )
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="https://dashboard.example.com",
        ) as client:
            login = await client.get("/auth/discord/login", follow_redirects=False)
            state = login.cookies["calypsa_oauth_state"]
            await client.get("/auth/discord/callback", params={"code": "code", "state": state}, follow_redirects=False)
            overview = await client.get("/api/v1/guilds/777")
            read_settings = await client.get("/api/v1/guilds/777/automod")
            update_settings = await client.patch("/api/v1/guilds/777/automod", json={
                "enabled": True, "spam_threshold": 7, "spam_window_seconds": 12,
                "mention_limit": 6, "emoji_limit": 12, "max_attachments": 4,
                "block_links": True, "block_invites": True,
            })
        assert overview.status_code == 200
        assert overview.json()["can_manage_automod"] is False
        assert read_settings.status_code == 403
        assert update_settings.status_code == 403


@pytest.mark.asyncio
async def test_dashboard_core_availability_noop_update_does_not_emit_audit_event():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/oauth2/token":
            return httpx.Response(200, json={
                "access_token": "noop-access", "refresh_token": "noop-refresh", "expires_in": 3600,
            })
        if request.url.path == "/api/users/@me":
            return httpx.Response(200, json={"id": "123456789", "username": "server-owner"})
        if request.url.path == "/api/users/@me/guilds":
            return httpx.Response(200, json=[
                {"id": "777", "name": "Owned Guild", "owner": True, "permissions": "0"},
            ])
        return httpx.Response(404)

    databases: list[FakeDatabase] = []
    def database_factory(url: str) -> FakeDatabase:
        db = FakeDatabase(url)
        db.guild_settings[777] = SimpleNamespace(guild_id=777, is_enabled=True)
        databases.append(db)
        return db

    app = create_app(
        oauth_client_id="client-id", oauth_client_secret="client-secret",
        oauth_redirect_uri="https://dashboard.example.com/auth/discord/callback",
        session_secret="test-session-secret-with-enough-entropy",
        oauth_transport=httpx.MockTransport(handler),
        database_url="postgresql://localhost/calypsa",
        database_factory=database_factory,
        session_store_factory=FakeSessionStore,
    )
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="https://dashboard.example.com",
        ) as client:
            login = await client.get("/auth/discord/login", follow_redirects=False)
            state = login.cookies["calypsa_oauth_state"]
            await client.get("/auth/discord/callback", params={"code": "code", "state": state}, follow_redirects=False)
            response = await client.patch("/api/v1/guilds/777/settings", json={"enabled": True})
        assert response.status_code == 200
        assert response.json() == {"guild_id": "777", "enabled": True, "changed": False}
        assert databases[0].audit_events == []


@pytest.mark.asyncio
async def test_dashboard_security_settings_are_rbac_protected_validated_and_audited():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/oauth2/token":
            return httpx.Response(200, json={
                "access_token": "security-access", "refresh_token": "security-refresh", "expires_in": 3600,
            })
        if request.url.path == "/api/users/@me":
            return httpx.Response(200, json={"id": "123456789", "username": "security-owner"})
        if request.url.path == "/api/users/@me/guilds":
            return httpx.Response(200, json=[
                {"id": "777", "name": "Security Guild", "owner": True, "permissions": "0"},
            ])
        return httpx.Response(404)

    databases: list[FakeDatabase] = []
    def database_factory(url: str) -> FakeDatabase:
        db = FakeDatabase(url)
        databases.append(db)
        return db

    app = create_app(
        oauth_client_id="client-id", oauth_client_secret="client-secret",
        oauth_redirect_uri="https://dashboard.example.com/auth/discord/callback",
        session_secret="test-session-secret-with-enough-entropy",
        oauth_transport=httpx.MockTransport(handler),
        database_url="postgresql://localhost/calypsa",
        database_factory=database_factory,
        session_store_factory=FakeSessionStore,
    )
    payload = {
        "raid_enabled": True,
        "raid_join_threshold": 12,
        "raid_window_seconds": 15,
        "anti_nuke_enabled": True,
        "nuke_action_threshold": 4,
        "nuke_window_seconds": 20,
        "honeypot_channel_id": "123456789012345678",
        "alert_channel_id": None,
    }
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="https://dashboard.example.com",
        ) as client:
            login = await client.get("/auth/discord/login", follow_redirects=False)
            state = login.cookies["calypsa_oauth_state"]
            await client.get("/auth/discord/callback", params={"code": "code", "state": state}, follow_redirects=False)
            defaults = await client.get("/api/v1/guilds/777/security")
            updated = await client.patch("/api/v1/guilds/777/security", json=payload)
            noop = await client.patch("/api/v1/guilds/777/security", json=payload)
            invalid = await client.patch(
                "/api/v1/guilds/777/security",
                json={**payload, "raid_join_threshold": 1},
            )
            invalid_channel = await client.patch(
                "/api/v1/guilds/777/security",
                json={**payload, "honeypot_channel_id": "not-a-snowflake"},
            )
        assert defaults.status_code == 200
        assert defaults.json()["settings"]["raid_join_threshold"] == 8
        assert updated.status_code == 200
        assert updated.json()["settings"] == payload
        assert updated.json()["changed"] is True
        assert noop.status_code == 200
        assert noop.json()["changed"] is False
        assert invalid.status_code == 422
        assert invalid_channel.status_code == 422
        assert databases[0].security_settings[777].updated_by == 123456789
        assert len(databases[0].audit_events) == 1
        event = databases[0].audit_events[0]
        assert event.event_type == "dashboard_security_settings_changed"
        assert event.actor_id == 123456789
        assert event.details["changes"]["raid_enabled"] == {"from": False, "to": True}


@pytest.mark.asyncio
async def test_dashboard_automod_settings_require_automod_manage_and_audit_changes():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/oauth2/token":
            return httpx.Response(200, json={
                "access_token": "automod-access", "refresh_token": "automod-refresh", "expires_in": 3600,
            })
        if request.url.path == "/api/users/@me":
            return httpx.Response(200, json={"id": "123456789", "username": "automod-admin"})
        if request.url.path == "/api/users/@me/guilds":
            return httpx.Response(200, json=[
                {"id": "777", "name": "AutoMod Guild", "owner": True, "permissions": "0"},
            ])
        return httpx.Response(404)

    databases: list[FakeDatabase] = []
    def database_factory(url: str) -> FakeDatabase:
        db = FakeDatabase(url)
        databases.append(db)
        return db

    app = create_app(
        oauth_client_id="client-id", oauth_client_secret="client-secret",
        oauth_redirect_uri="https://dashboard.example.com/auth/discord/callback",
        session_secret="test-session-secret-with-enough-entropy",
        oauth_transport=httpx.MockTransport(handler),
        database_url="postgresql://localhost/calypsa",
        database_factory=database_factory,
        session_store_factory=FakeSessionStore,
    )
    payload = {
        "enabled": True, "spam_threshold": 7, "spam_window_seconds": 12,
        "mention_limit": 6, "emoji_limit": 12, "max_attachments": 4,
        "block_links": True, "block_invites": True,
    }
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="https://dashboard.example.com",
        ) as client:
            login = await client.get("/auth/discord/login", follow_redirects=False)
            state = login.cookies["calypsa_oauth_state"]
            await client.get("/auth/discord/callback", params={"code": "code", "state": state}, follow_redirects=False)
            defaults = await client.get("/api/v1/guilds/777/automod")
            updated = await client.patch("/api/v1/guilds/777/automod", json=payload)
            noop = await client.patch("/api/v1/guilds/777/automod", json=payload)
            invalid = await client.patch(
                "/api/v1/guilds/777/automod",
                json={**payload, "max_attachments": 21},
            )
        assert defaults.status_code == 200
        assert defaults.json()["settings"] == {
            "enabled": False, "spam_threshold": 5, "spam_window_seconds": 8,
            "mention_limit": 5, "emoji_limit": 10, "max_attachments": 5,
            "block_links": False, "block_invites": True,
        }
        assert updated.status_code == 200
        assert updated.json() == {"guild_id": "777", "settings": payload, "changed": True}
        assert noop.status_code == 200
        assert noop.json() == {"guild_id": "777", "settings": payload, "changed": False}
        assert invalid.status_code == 422
        settings = databases[0].automod_settings[777]
        assert settings.updated_by == 123456789
        assert settings.spam_threshold == 7
        event = databases[0].audit_events[0]
        assert event.event_type == "dashboard_automod_settings_changed"
        assert event.actor_id == 123456789
        assert event.details["changes"]["enabled"] == {"from": False, "to": True}


@pytest.mark.asyncio
async def test_dashboard_workspace_aggregates_authorized_data_in_one_guild_access_check():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/oauth2/token":
            return httpx.Response(200, json={
                "access_token": "workspace-access", "refresh_token": "workspace-refresh", "expires_in": 3600,
            })
        if request.url.path == "/api/users/@me":
            return httpx.Response(200, json={"id": "123456789", "username": "workspace-owner"})
        if request.url.path == "/api/users/@me/guilds":
            return httpx.Response(200, json=[
                {"id": "777", "name": "Workspace Guild", "owner": True, "permissions": "0"},
            ])
        return httpx.Response(404)

    databases: list[FakeDatabase] = []
    def database_factory(url: str) -> FakeDatabase:
        db = FakeDatabase(url)
        db.guild_settings[777] = SimpleNamespace(is_enabled=True)
        db.security_settings[777] = SimpleNamespace(
            raid_enabled=True, raid_join_threshold=9, raid_window_seconds=12,
            anti_nuke_enabled=False, nuke_action_threshold=3, nuke_window_seconds=10,
            honeypot_channel_id=123456789012345678, alert_channel_id=None,
        )
        db.automod_settings[777] = SimpleNamespace(
            enabled=True, spam_threshold=6, spam_window_seconds=8,
            mention_limit=5, emoji_limit=10, max_attachments=4,
            block_links=True, block_invites=True,
        )
        db.roles = [SimpleNamespace(id=50, guild_id=777, name="Moderator", priority=50, is_system=True)]
        db.role_permissions = [SimpleNamespace(role_id=50, permission="moderation.warn")]
        db.assignments = [SimpleNamespace(guild_id=777, role_id=50, user_id=456)]
        db.audit_events = [SimpleNamespace(
            id=99, guild_id=777, event_type="guild_updated", actor_id=123,
            target_id=None, details={"token": "never-return-this"},
            created_at=__import__("datetime").datetime(2026, 12, 20, tzinfo=__import__("datetime").timezone.utc),
        )]
        databases.append(db)
        return db

    app = create_app(
        oauth_client_id="client-id", oauth_client_secret="client-secret",
        oauth_redirect_uri="https://dashboard.example.com/auth/discord/callback",
        session_secret="test-session-secret-with-enough-entropy",
        oauth_transport=httpx.MockTransport(handler),
        database_url="postgresql://localhost/calypsa",
        database_factory=database_factory,
        session_store_factory=FakeSessionStore,
    )
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="https://dashboard.example.com",
        ) as client:
            login = await client.get("/auth/discord/login", follow_redirects=False)
            state = login.cookies["calypsa_oauth_state"]
            await client.get("/auth/discord/callback", params={"code": "code", "state": state}, follow_redirects=False)
            response = await client.get("/api/v1/guilds/777/workspace")
        assert response.status_code == 200
        payload = response.json()
        assert payload["guild"]["name"] == "Workspace Guild"
        assert payload["configuration"] == {"configured": True, "enabled": True}
        assert payload["can_manage_settings"] is True
        assert payload["can_view_audit"] is True
        assert payload["can_manage_automod"] is True
        assert payload["can_manage_rbac"] is True
        assert "community.suggest" in payload["permission_catalog"]
        assert payload["roles"] == [{
            "id": 50, "name": "Moderator", "priority": 50, "is_system": True,
            "permissions": ["moderation.warn"], "member_count": 1, "members": ["456"],
        }]
        assert payload["security"]["honeypot_channel_id"] == "123456789012345678"
        assert payload["automod"]["spam_threshold"] == 6
        assert payload["audit"]["events"][0]["event_type"] == "guild_updated"
        assert payload["audit"]["events"][0]["details"]["token"] == "[REDACTED]"
        assert "never-return-this" not in response.text
    assert len(databases) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "malformed_headers",
    [
        [(b"x bad", b"value")],
        [(b"x-bad", b"value\r\nInjected: yes")],
        [(b"", b"value")],
        [(b"x-bad", b"value\x00")],
        [(b"x-bad", b"value\x7f")],
    ],
)
async def test_dashboard_private_request_headers_reject_invalid_field_syntax(malformed_headers):
    from calypsa.api import DashboardRequestLimitsMiddleware

    entered_app = False
    messages = []

    async def downstream(_scope, _receive, _send):
        nonlocal entered_app
        entered_app = True

    delivered = False

    async def receive():
        nonlocal delivered
        if delivered:
            return {"type": "http.disconnect"}
        delivered = True
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        messages.append(message)

    middleware = DashboardRequestLimitsMiddleware(downstream)
    scope = {
        "type": "http",
        "method": "GET",
        "path": "/api/v1/test/header-syntax",
        "raw_path": b"/api/v1/test/header-syntax",
        "query_string": b"",
        "headers": [(b"host", b"dashboard.example.com"), *malformed_headers],
    }
    await middleware(scope, receive, send)

    assert entered_app is False
    response_start = next(message for message in messages if message["type"] == "http.response.start")
    response_body = next(message for message in messages if message["type"] == "http.response.body")
    assert response_start["status"] == 400
    assert response_body["body"] == b'{"detail":"Invalid request header."}'
    response_headers = dict(response_start["headers"])
    assert response_headers[b"cache-control"] == b"no-store"
    assert response_headers[b"x-content-type-options"] == b"nosniff"


@pytest.mark.asyncio
async def test_dashboard_private_routes_require_a_host_header():
    from calypsa.api import DashboardRequestLimitsMiddleware

    entered_app = False
    messages = []

    async def downstream(_scope, _receive, _send):
        nonlocal entered_app
        entered_app = True

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        messages.append(message)

    middleware = DashboardRequestLimitsMiddleware(downstream)
    scope = {
        "type": "http",
        "method": "GET",
        "path": "/api/v1/test/missing-host",
        "raw_path": b"/api/v1/test/missing-host",
        "query_string": b"",
        "headers": [],
    }
    await middleware(scope, receive, send)

    assert entered_app is False
    response_start = next(message for message in messages if message["type"] == "http.response.start")
    response_body = next(message for message in messages if message["type"] == "http.response.body")
    assert response_start["status"] == 400
    assert response_body["body"] == b'{"detail":"Host header is required."}'
    response_headers = dict(response_start["headers"])
    assert response_headers[b"cache-control"] == b"no-store"
    assert response_headers[b"pragma"] == b"no-cache"
    assert response_headers[b"x-content-type-options"] == b"nosniff"
    assert response_headers[b"referrer-policy"] == b"no-referrer"
    assert response_headers[b"x-frame-options"] == b"DENY"


@pytest.mark.asyncio
async def test_dashboard_private_body_read_deadline_returns_408_without_entering_route():
    from calypsa.api import DashboardRequestLimitsMiddleware

    entered_app = False
    messages = []

    async def downstream(_scope, _receive, _send):
        nonlocal entered_app
        entered_app = True

    async def slow_receive():
        await asyncio.sleep(0.05)
        return {"type": "http.request", "body": b"late", "more_body": False}

    async def send(message):
        messages.append(message)

    middleware = DashboardRequestLimitsMiddleware(
        downstream, body_read_timeout_seconds=0.001,
    )
    scope = {
        "type": "http",
        "method": "POST",
        "path": "/api/v1/test/body-timeout",
        "query_string": b"",
        "headers": [(b"host", b"dashboard.example.com")],
    }
    await middleware(scope, slow_receive, send)

    assert entered_app is False
    response_start = next(message for message in messages if message["type"] == "http.response.start")
    response_body = next(message for message in messages if message["type"] == "http.response.body")
    assert response_start["status"] == 408
    assert response_body["body"] == b'{"detail":"Request body timed out."}'
    response_headers = dict(response_start["headers"])
    assert response_headers[b"cache-control"] == b"no-store"
    assert response_headers[b"pragma"] == b"no-cache"
    assert response_headers[b"x-content-type-options"] == b"nosniff"
    assert response_headers[b"referrer-policy"] == b"no-referrer"
    assert response_headers[b"x-frame-options"] == b"DENY"


def test_dashboard_request_body_read_timeout_rejects_invalid_values():
    from calypsa.api import DashboardRequestLimitsMiddleware

    async def downstream(_scope, _receive, _send):
        return None

    for invalid_timeout in (True, False, 0, -1, 300.1, float("nan"), "10"):
        with pytest.raises(ValueError):
            DashboardRequestLimitsMiddleware(
                downstream, body_read_timeout_seconds=invalid_timeout,
            )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "host",
    [
        "dashboard.example.com:invalid",
        "dashboard.example.com,attacker.example",
        "user@dashboard.example.com",
        "dashboard.example.com/path",
        "dashboard.example.com/",
        "dashboard.example.com?next=attacker.example",
        "dashboard.example.com#fragment",
        "dashboard.example.com:",
        "dashboard.example.com:0",
        "dashboard.example.com:70000",
        " dashboard.example.com",
        "dashboard..example.com",
        "_dashboard.example.com",
        "-dashboard.example.com",
        "dashboard-.example.com",
        "dashboard.example.123",
        "dashboard.example.com.",
        "127.0.0.999",
        f"{'a' * 64}.example.com",
    ],
)
async def test_dashboard_get_routes_reject_malformed_host_values(host: str):
    app = create_app()
    entered_route = False

    @app.get("/api/v1/test/host-syntax", status_code=204)
    async def host_syntax_probe():
        nonlocal entered_route
        entered_route = True
        return None

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://dashboard.example.com",
    ) as client:
        response = await client.get("/api/v1/test/host-syntax", headers={"Host": host})

    assert response.status_code == 400
    assert response.json() == {"detail": "Invalid Host header."}
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert entered_route is False


@pytest.mark.asyncio
async def test_dashboard_get_routes_reject_duplicate_host_headers_before_route_handling():
    app = create_app()
    entered_route = False

    @app.get("/api/v1/test/host-guard", status_code=204)
    async def host_guard_probe():
        nonlocal entered_route
        entered_route = True
        return None

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://dashboard.example.com",
    ) as client:
        single_host = await client.get(
            "/api/v1/test/host-guard", headers={"Host": "dashboard.example.com"},
        )
        entered_route = False
        duplicate_host = await client.get(
            "/api/v1/test/host-guard",
            headers=[("Host", "dashboard.example.com"), ("Host", "attacker.example")],
        )

    assert single_host.status_code == 204
    assert duplicate_host.status_code == 400
    assert duplicate_host.json() == {"detail": "Ambiguous Host header."}
    assert duplicate_host.headers["cache-control"] == "no-store"
    assert duplicate_host.headers["x-content-type-options"] == "nosniff"
    assert entered_route is False


@pytest.mark.asyncio
async def test_dashboard_private_query_parser_rejects_empty_names_and_decoded_controls():
    app = create_app()

    @app.get("/api/v1/test/query-controls")
    async def query_controls_probe(request: Request):
        return {"value": request.query_params.get("value")}

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://dashboard.example.com",
    ) as client:
        valid_space = await client.get("/api/v1/test/query-controls?value=hello%20world")
        invalid_queries = [
            await client.get("/api/v1/test/query-controls?=orphan"),
            await client.get("/api/v1/test/query-controls?value=%00"),
            await client.get("/api/v1/test/query-controls?value=%0D%0A"),
            await client.get("/api/v1/test/query-controls?value=%7F"),
            await client.get("/api/v1/test/query-controls?value=%C2%85"),
            await client.get("/api/v1/test/query-controls?%00=value"),
        ]

    assert valid_space.status_code == 200
    assert valid_space.json() == {"value": "hello world"}
    for response in invalid_queries:
        assert response.status_code == 400
        assert response.json() == {"detail": "Invalid query string."}
        assert response.headers["cache-control"] == "no-store"
        assert response.headers["pragma"] == "no-cache"
        assert response.headers["x-content-type-options"] == "nosniff"


@pytest.mark.asyncio
async def test_dashboard_private_query_parser_rejects_malformed_percent_escapes():
    app = create_app()

    @app.get("/api/v1/test/query-percent")
    async def query_percent_probe(request: Request):
        return {"value": request.query_params.get("value")}

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://dashboard.example.com",
    ) as client:
        valid_escape = await client.get("/api/v1/test/query-percent?value=hello%20world")
        valid_literal_percent = await client.get("/api/v1/test/query-percent?value=100%25")
        malformed = [
            await client.get("/api/v1/test/query-percent?value=%"),
            await client.get("/api/v1/test/query-percent?value=%2"),
            await client.get("/api/v1/test/query-percent?value=%GG"),
            await client.get("/api/v1/test/query-percent?value=%0G"),
        ]

    assert valid_escape.status_code == 200
    assert valid_escape.json() == {"value": "hello world"}
    assert valid_literal_percent.status_code == 200
    assert valid_literal_percent.json() == {"value": "100%"}
    for response in malformed:
        assert response.status_code == 400
        assert response.json() == {"detail": "Invalid query string."}
        assert response.headers["cache-control"] == "no-store"
        assert response.headers["pragma"] == "no-cache"
        assert response.headers["x-content-type-options"] == "nosniff"


@pytest.mark.asyncio
async def test_dashboard_private_request_header_bytes_are_bounded_at_exact_limit():
    from calypsa.api import MAX_DASHBOARD_HEADER_BYTES

    app = create_app()

    @app.get("/api/v1/test/header-budget")
    async def header_budget(request: Request):
        headers = request.scope["headers"]
        return {"bytes": sum(len(name) + len(value) + 4 for name, value in headers)}

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://dashboard.example.com",
    ) as client:
        baseline = await client.get("/api/v1/test/header-budget")
        assert baseline.status_code == 200
        padding_length = MAX_DASHBOARD_HEADER_BYTES - baseline.json()["bytes"] - len(b"x-padding") - 4
        assert padding_length > 0
        at_limit = await client.get(
            "/api/v1/test/header-budget", headers={"X-Padding": "x" * padding_length},
        )
        oversized = await client.get(
            "/api/v1/test/header-budget", headers={"X-Padding": "x" * (padding_length + 1)},
        )

    assert at_limit.status_code == 200
    assert at_limit.json()["bytes"] == MAX_DASHBOARD_HEADER_BYTES
    assert oversized.status_code == 431
    assert oversized.json() == {"detail": "Request headers are too large."}
    assert oversized.headers["cache-control"] == "no-store"
    assert oversized.headers["pragma"] == "no-cache"
    assert oversized.headers["x-content-type-options"] == "nosniff"
    assert oversized.headers["referrer-policy"] == "no-referrer"
    assert oversized.headers["x-frame-options"] == "DENY"


@pytest.mark.asyncio
async def test_dashboard_private_request_header_count_is_bounded():
    from calypsa.api import MAX_DASHBOARD_HEADER_COUNT

    app = create_app()

    @app.get("/api/v1/test/header-count")
    async def header_count(request: Request):
        return {"count": len(request.scope["headers"])}

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://dashboard.example.com",
    ) as client:
        baseline = await client.get("/api/v1/test/header-count")
        assert baseline.status_code == 200
        extra_count = MAX_DASHBOARD_HEADER_COUNT - baseline.json()["count"]
        at_limit = await client.get(
            "/api/v1/test/header-count",
            headers=[(f"X-Extra-{index}", "v") for index in range(extra_count)],
        )
        oversized = await client.get(
            "/api/v1/test/header-count",
            headers=[(f"X-Extra-{index}", "v") for index in range(extra_count + 1)],
        )

    assert at_limit.status_code == 200
    assert at_limit.json()["count"] == MAX_DASHBOARD_HEADER_COUNT
    assert oversized.status_code == 431
    assert oversized.json() == {"detail": "Request headers are too large."}


@pytest.mark.asyncio
async def test_dashboard_private_path_length_is_bounded_using_raw_path_bytes():
    from calypsa.api import MAX_DASHBOARD_PATH_BYTES

    app = create_app()

    @app.get("/api/v1/test/path/{rest:path}")
    async def path_probe(request: Request):
        raw_path = request.scope.get("raw_path")
        return {"bytes": len(raw_path) if isinstance(raw_path, bytes) else len(request.scope["path"].encode("utf-8"))}

    prefix = "/api/v1/test/path/"
    padding = MAX_DASHBOARD_PATH_BYTES - len(prefix.encode("ascii"))
    assert padding > 0
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://dashboard.example.com",
    ) as client:
        at_limit = await client.get(prefix + "a" * padding)
        oversized = await client.get(prefix + "a" * (padding + 1))
        encoded_oversized = await client.get(prefix + "%61" * (padding // 3 + 1))

    assert at_limit.status_code == 200
    assert at_limit.json() == {"bytes": MAX_DASHBOARD_PATH_BYTES}
    assert oversized.status_code == 414
    assert oversized.json() == {"detail": "Request URI is too long."}
    assert oversized.headers["cache-control"] == "no-store"
    assert encoded_oversized.status_code == 414


@pytest.mark.asyncio
async def test_dashboard_api_rejects_duplicate_query_parameter_names_after_decoding():
    app = create_app()

    @app.get("/api/v1/test/query-pollution")
    async def query_pollution_probe(request: Request):
        return {"items": request.query_params.getlist("filter")}

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://dashboard.example.com",
    ) as client:
        duplicate = await client.get(
            "/api/v1/test/query-pollution?filter=first&filter=second",
        )
        encoded_duplicate = await client.get(
            "/api/v1/test/query-pollution?filter=first&%66ilter=second",
        )
        ordinary = await client.get(
            "/api/v1/test/query-pollution?filter=first&mode=recent",
        )

    for response in (duplicate, encoded_duplicate):
        assert response.status_code == 400
        assert response.json() == {"detail": "Duplicate query parameter."}
        assert response.headers["cache-control"] == "no-store"
        assert response.headers["pragma"] == "no-cache"
        assert response.headers["x-content-type-options"] == "nosniff"
        assert response.headers["referrer-policy"] == "no-referrer"
        assert response.headers["x-frame-options"] == "DENY"
    assert ordinary.status_code == 200
    assert ordinary.json() == {"items": ["first"]}


@pytest.mark.asyncio
async def test_dashboard_api_query_parameter_count_and_encoding_are_bounded():
    app = create_app()

    @app.get("/api/v1/test/query-fields")
    async def query_fields_probe(request: Request):
        return {"count": len(request.query_params.multi_items())}

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://dashboard.example.com",
    ) as client:
        exactly_allowed = await client.get(
            "/api/v1/test/query-fields?"
            + "&".join(f"f{index}=v" for index in range(64)),
        )
        too_many = await client.get(
            "/api/v1/test/query-fields?"
            + "&".join(f"f{index}=v" for index in range(65)),
        )
        invalid_utf8 = await client.get("/api/v1/test/query-fields?filter=%FF")

    assert exactly_allowed.status_code == 200
    assert exactly_allowed.json() == {"count": 64}
    for response in (too_many, invalid_utf8):
        assert response.status_code == 400
        assert response.json() == {"detail": "Invalid query string."}
        assert response.headers["cache-control"] == "no-store"
        assert response.headers["x-content-type-options"] == "nosniff"


@pytest.mark.asyncio
async def test_dashboard_private_routes_reject_noncanonical_raw_paths():
    app = create_app()

    @app.get("/api/v1/test/path-canonical", status_code=204)
    async def canonical_path_probe():
        return None

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://dashboard.example.com",
    ) as client:
        canonical = await client.get("/api/v1/test/path-canonical")
        percent_encoded = await client.get("/api/v1/%74est/path-canonical")
        duplicate_slash = await client.get("/api/v1/test//path-canonical")
        trailing_slash = await client.get("/api/v1/test/path-canonical/")

    assert canonical.status_code == 204
    for response in (percent_encoded, duplicate_slash, trailing_slash):
        assert response.status_code == 400
        assert response.json() == {"detail": "Non-canonical request path."}
        assert response.headers["cache-control"] == "no-store"
        assert response.headers["pragma"] == "no-cache"
        assert response.headers["x-content-type-options"] == "nosniff"
        assert response.headers["referrer-policy"] == "no-referrer"
        assert response.headers["x-frame-options"] == "DENY"


@pytest.mark.asyncio
async def test_dashboard_private_query_parameter_names_must_be_ascii_but_values_may_be_unicode():
    app = create_app()

    @app.get("/api/v1/test/query-name-ascii")
    async def query_name_ascii_probe(request: Request):
        return {"items": list(request.query_params.multi_items())}

    invalid_queries = [
        "%C3%A9=value",
        "%E2%84%AA=value",
        "na%C3%AFve=value",
    ]
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://dashboard.example.com",
    ) as client:
        invalid = [
            await client.get("/api/v1/test/query-name-ascii?" + query)
            for query in invalid_queries
        ]
        valid_unicode_value = await client.get(
            "/api/v1/test/query-name-ascii?name=caf%C3%A9&description=hello+world",
        )

    for response in invalid:
        assert response.status_code == 400
        assert response.json() == {"detail": "Invalid query string."}
        assert response.headers["cache-control"] == "no-store"
        assert response.headers["x-content-type-options"] == "nosniff"
    assert valid_unicode_value.status_code == 200
    assert valid_unicode_value.json() == {
        "items": [["name", "café"], ["description", "hello world"]],
    }


@pytest.mark.asyncio
async def test_dashboard_private_query_parameter_names_reject_whitespace_but_values_may_contain_it():
    app = create_app()

    @app.get("/api/v1/test/query-name-whitespace")
    async def query_name_whitespace_probe(request: Request):
        return {"items": list(request.query_params.multi_items())}

    invalid_queries = [
        "%20role=admin",
        "role%20=admin",
        "user+name=admin",
        "role%09=admin",
        "role%C2%A0name=admin",
    ]
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://dashboard.example.com",
    ) as client:
        invalid = [
            await client.get("/api/v1/test/query-name-whitespace?" + query)
            for query in invalid_queries
        ]
        valid_value_spaces = await client.get(
            "/api/v1/test/query-name-whitespace?search=two+words&label=%C2%A0",
        )

    for response in invalid:
        assert response.status_code == 400
        assert response.json() == {"detail": "Invalid query string."}
        assert response.headers["cache-control"] == "no-store"
        assert response.headers["x-content-type-options"] == "nosniff"
    assert valid_value_spaces.status_code == 200
    assert valid_value_spaces.json() == {
        "items": [["search", "two words"], ["label", "\u00a0"]],
    }


@pytest.mark.asyncio
async def test_dashboard_private_query_strings_require_nonempty_key_value_fields():
    app = create_app()

    @app.get("/api/v1/test/query-shape")
    async def query_shape_probe(request: Request):
        return {"items": list(request.query_params.multi_items())}

    invalid_queries = [
        "flag",
        "first=1&&second=2",
        "&first=1",
        "first=1&",
        "first=1&&",
    ]
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://dashboard.example.com",
    ) as client:
        invalid_responses = [
            await client.get("/api/v1/test/query-shape?" + query)
            for query in invalid_queries
        ]
        valid_equals_in_value = await client.get(
            "/api/v1/test/query-shape?filter=a=b=c&empty=",
        )
        valid_encoded_delimiters = await client.get(
            "/api/v1/test/query-shape?name=a%3Db&value=c%26d",
        )
        no_query = await client.get("/api/v1/test/query-shape")

    for response in invalid_responses:
        assert response.status_code == 400
        assert response.json() == {"detail": "Invalid query string."}
        assert response.headers["cache-control"] == "no-store"
        assert response.headers["pragma"] == "no-cache"
        assert response.headers["x-content-type-options"] == "nosniff"
        assert response.headers["referrer-policy"] == "no-referrer"
        assert response.headers["x-frame-options"] == "DENY"
    assert valid_equals_in_value.status_code == 200
    assert valid_equals_in_value.json() == {
        "items": [["filter", "a=b=c"], ["empty", ""]],
    }
    assert valid_encoded_delimiters.status_code == 200
    assert valid_encoded_delimiters.json() == {
        "items": [["name", "a=b"], ["value", "c&d"]],
    }
    assert no_query.status_code == 200
    assert no_query.json() == {"items": []}


@pytest.mark.asyncio
async def test_dashboard_private_query_string_size_is_bounded():
    from calypsa.api import MAX_DASHBOARD_QUERY_STRING_BYTES

    app = create_app()

    @app.get("/api/v1/test/query-size")
    async def query_size(request: Request):
        return {"size": len(request.scope["query_string"])}

    query_prefix = "x="
    value_length = MAX_DASHBOARD_QUERY_STRING_BYTES - len(query_prefix)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://dashboard.example.com",
    ) as client:
        at_limit = await client.get("/api/v1/test/query-size?" + query_prefix + "a" * value_length)
        oversized = await client.get("/api/v1/test/query-size?" + query_prefix + "a" * (value_length + 1))

    assert at_limit.status_code == 200
    assert at_limit.json() == {"size": MAX_DASHBOARD_QUERY_STRING_BYTES}
    assert oversized.status_code == 414
    assert oversized.json() == {"detail": "Request URI is too long."}
    assert oversized.headers["cache-control"] == "no-store"
    assert oversized.headers["pragma"] == "no-cache"
    assert oversized.headers["x-content-type-options"] == "nosniff"
    assert oversized.headers["referrer-policy"] == "no-referrer"
    assert oversized.headers["x-frame-options"] == "DENY"


@pytest.mark.asyncio
async def test_dashboard_private_nonempty_bodies_require_utf8_json_content_type():
    app = create_app()

    @app.post("/api/v1/test/json-content-type", status_code=204)
    async def json_content_type_probe():
        return None

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://dashboard.example.com",
    ) as client:
        valid_json = await client.post(
            "/api/v1/test/json-content-type",
            content=b"{}",
            headers={"Content-Type": "application/json"},
        )
        valid_charset = await client.post(
            "/api/v1/test/json-content-type",
            content=b"{}",
            headers={"Content-Type": "application/json; charset=UTF-8"},
        )
        valid_vendor_json = await client.post(
            "/api/v1/test/json-content-type",
            content=b"{}",
            headers={"Content-Type": "application/vnd.calypsa+json"},
        )
        missing_type = await client.post("/api/v1/test/json-content-type", content=b"{}")
        text_plain = await client.post(
            "/api/v1/test/json-content-type",
            content=b"{}",
            headers={"Content-Type": "text/plain"},
        )
        invalid_charset = await client.post(
            "/api/v1/test/json-content-type",
            content=b"{}",
            headers={"Content-Type": "application/json; charset=utf-16"},
        )
        duplicate_charset = await client.post(
            "/api/v1/test/json-content-type",
            content=b"{}",
            headers={"Content-Type": "application/json; charset=utf-8; charset=utf-8"},
        )
        empty_no_type = await client.post("/api/v1/test/json-content-type")

    assert valid_json.status_code == 204
    assert valid_charset.status_code == 204
    assert valid_vendor_json.status_code == 204
    for response in (missing_type, text_plain):
        assert response.status_code == 415
        assert response.json() == {"detail": "Request body must use a JSON content type."}
        assert response.headers["cache-control"] == "no-store"
        assert response.headers["x-content-type-options"] == "nosniff"
    assert invalid_charset.status_code == 415
    assert invalid_charset.json() == {"detail": "Request body must use UTF-8 JSON."}
    assert duplicate_charset.status_code == 400
    assert duplicate_charset.json() == {"detail": "Invalid request content metadata."}
    assert empty_no_type.status_code == 204


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "content_type",
    [
        'application/json; charset="utf-8',
        'application/json; charset=utf-8"',
        'application/json; charset="utf-8"junk',
        "application/json;;charset=utf-8",
        "application/json; charset=utf-8;",
        "application/json; charset=utf-8; boundary=x",
        "application/json; charset=utf-8; charset=utf-8",
        "application//json",
        "application/json/extra",
    ],
)
async def test_dashboard_private_content_type_rejects_malformed_media_parameters(content_type: str):
    app = create_app()

    @app.post("/api/v1/test/content-type-syntax", status_code=204)
    async def content_type_syntax_probe():
        return None

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://dashboard.example.com",
    ) as client:
        response = await client.post(
            "/api/v1/test/content-type-syntax",
            content=b"{}",
            headers={"Content-Type": content_type},
        )

    assert response.status_code == 400
    assert response.json() == {"detail": "Invalid request content metadata."}
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["pragma"] == "no-cache"
    assert response.headers["x-content-type-options"] == "nosniff"


@pytest.mark.asyncio
async def test_dashboard_private_content_type_accepts_well_formed_quoted_utf8_charset():
    app = create_app()

    @app.post("/api/v1/test/quoted-charset", status_code=204)
    async def quoted_charset_probe():
        return None

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://dashboard.example.com",
    ) as client:
        response = await client.post(
            "/api/v1/test/quoted-charset",
            content=b"{}",
            headers={"Content-Type": 'application/json; charset = "UTF-8"'},
        )
        tab_ows = await client.post(
            "/api/v1/test/quoted-charset",
            content=b"{}",
            headers={"Content-Type": 'application/json; charset\t=\t"UTF-8"'},
        )

    assert response.status_code == 204
    assert tab_ows.status_code == 204


@pytest.mark.asyncio
async def test_dashboard_json_body_rejects_unpaired_surrogates_and_unbounded_numbers():
    app = create_app()

    @app.post("/api/v1/test/json-scalars")
    async def json_scalar_probe(request: Request):
        return {"payload": await request.json()}

    rejected_payloads = [
        b'{"name":"\\ud800"}',
        b'{"nested":["valid","\\udfff"]}',
        b'{"id":' + b"9" * 5000 + b"}",
        b'{"ratio":1e9999}',
        b'{"ratio":-1e9999}',
    ]
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://dashboard.example.com",
    ) as client:
        rejected = [
            await client.post(
                "/api/v1/test/json-scalars",
                content=payload,
                headers={"Content-Type": "application/json"},
            )
            for payload in rejected_payloads
        ]
        valid_surrogate_pair = await client.post(
            "/api/v1/test/json-scalars",
            content=b'{"name":"\\ud83d\\ude00"}',
            headers={"Content-Type": "application/json"},
        )
        valid_integer_boundary = await client.post(
            "/api/v1/test/json-scalars",
            content=b'{"id":9223372036854775807}',
            headers={"Content-Type": "application/json"},
        )

    for response in rejected:
        assert response.status_code == 400
        assert response.json() == {"detail": "Invalid JSON request body."}
        assert response.headers["cache-control"] == "no-store"
        assert response.headers["x-content-type-options"] == "nosniff"
    assert valid_surrogate_pair.status_code == 200
    assert valid_surrogate_pair.json() == {"payload": {"name": "😀"}}
    assert valid_integer_boundary.status_code == 200
    assert valid_integer_boundary.json() == {"payload": {"id": 9223372036854775807}}


@pytest.mark.asyncio
async def test_dashboard_json_body_rejects_duplicate_members_and_nonstandard_constants():
    app = create_app()

    @app.post("/api/v1/test/strict-json")
    async def strict_json_probe(request: Request):
        return {"payload": await request.json()}

    ambiguous_payloads = [
        b'{"role":"moderator","role":"admin"}',
        b'{"outer":{"enabled":true,"enabled":false}}',
        b'{"name":"first","na\\u006de":"second"}',
        b'{"ratio":NaN}',
        b'{"ratio":Infinity}',
        b'{"ratio":-Infinity}',
    ]
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://dashboard.example.com",
    ) as client:
        responses = [
            await client.post(
                "/api/v1/test/strict-json",
                content=payload,
                headers={"Content-Type": "application/json"},
            )
            for payload in ambiguous_payloads
        ]
        valid_repeated_names_in_separate_objects = await client.post(
            "/api/v1/test/strict-json",
            content=b'{"left":{"id":1},"right":{"id":2}}',
            headers={"Content-Type": "application/json"},
        )

    for response in responses:
        assert response.status_code == 400
        assert response.json() == {"detail": "Invalid JSON request body."}
        assert response.headers["cache-control"] == "no-store"
        assert response.headers["pragma"] == "no-cache"
        assert response.headers["x-content-type-options"] == "nosniff"
        assert response.headers["referrer-policy"] == "no-referrer"
        assert response.headers["x-frame-options"] == "DENY"
    assert valid_repeated_names_in_separate_objects.status_code == 200
    assert valid_repeated_names_in_separate_objects.json() == {
        "payload": {"left": {"id": 1}, "right": {"id": 2}},
    }


@pytest.mark.asyncio
async def test_dashboard_json_request_bodies_must_be_valid_utf8():
    app = create_app()

    @app.post("/api/v1/test/utf8-json")
    async def utf8_json_probe(request: Request):
        return {"payload": await request.json()}

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://dashboard.example.com",
    ) as client:
        valid_utf8 = await client.post(
            "/api/v1/test/utf8-json",
            content='{"name":"café"}'.encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        utf16_body = await client.post(
            "/api/v1/test/utf8-json",
            content='{"name":"café"}'.encode("utf-16"),
            headers={"Content-Type": "application/json"},
        )
        invalid_utf8 = await client.post(
            "/api/v1/test/utf8-json",
            content=b'{"name":"\xff"}',
            headers={"Content-Type": "application/json"},
        )

    assert valid_utf8.status_code == 200
    assert valid_utf8.json() == {"payload": {"name": "café"}}
    for response in (utf16_body, invalid_utf8):
        assert response.status_code == 400
        assert response.json() == {"detail": "Request body must be UTF-8 JSON."}
        assert response.headers["cache-control"] == "no-store"
        assert response.headers["pragma"] == "no-cache"
        assert response.headers["x-content-type-options"] == "nosniff"
        assert response.headers["referrer-policy"] == "no-referrer"
        assert response.headers["x-frame-options"] == "DENY"


@pytest.mark.asyncio
async def test_dashboard_safe_methods_reject_nonempty_request_bodies():
    app = create_app()

    @app.get("/api/v1/test/safe-method-body")
    async def safe_get_probe():
        return {"ok": True}

    @app.head("/api/v1/test/safe-method-body")
    async def safe_head_probe():
        return None

    @app.options("/api/v1/test/safe-method-body", status_code=204)
    async def safe_options_probe():
        return None

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://dashboard.example.com",
    ) as client:
        get_with_body = await client.request(
            "GET", "/api/v1/test/safe-method-body",
            content=b"{}", headers={"Content-Type": "application/json"},
        )
        head_with_body = await client.request(
            "HEAD", "/api/v1/test/safe-method-body",
            content=b"{}", headers={"Content-Type": "application/json"},
        )
        options_with_body = await client.request(
            "OPTIONS", "/api/v1/test/safe-method-body",
            content=b"{}", headers={"Content-Type": "application/json"},
        )
        get_without_body = await client.get("/api/v1/test/safe-method-body")
        options_without_body = await client.options("/api/v1/test/safe-method-body")

    for response in (get_with_body, head_with_body, options_with_body):
        assert response.status_code == 400
        assert response.headers["cache-control"] == "no-store"
        assert response.headers["pragma"] == "no-cache"
        assert response.headers["x-content-type-options"] == "nosniff"
        assert response.headers["referrer-policy"] == "no-referrer"
        assert response.headers["x-frame-options"] == "DENY"
    for response in (get_with_body, options_with_body):
        assert response.json() == {"detail": "Request body is not allowed for this method."}
    # HTTP semantics suppress response bodies for HEAD, even on an error status.
    assert head_with_body.content == b""
    assert get_without_body.status_code == 200
    assert options_without_body.status_code == 204


@pytest.mark.asyncio
async def test_dashboard_private_content_metadata_rejects_duplicate_and_unsupported_values():
    app = create_app()

    @app.post("/api/v1/test/content-metadata", status_code=204)
    async def content_metadata_probe():
        return None

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://dashboard.example.com",
    ) as client:
        duplicate_content_type = await client.post(
            "/api/v1/test/content-metadata",
            headers=[("Content-Type", "application/json"), ("Content-Type", "text/plain")],
        )
        duplicate_content_encoding = await client.post(
            "/api/v1/test/content-metadata",
            headers=[("Content-Encoding", "identity"), ("Content-Encoding", "gzip")],
        )
        unsupported_content_encoding = await client.post(
            "/api/v1/test/content-metadata", headers={"Content-Encoding": "gzip"},
        )
        identity_content_encoding = await client.post(
            "/api/v1/test/content-metadata", headers={"Content-Encoding": "identity"},
        )

    for response in (duplicate_content_type, duplicate_content_encoding):
        assert response.status_code == 400
        assert response.json() == {"detail": "Ambiguous request content metadata."}
        assert response.headers["cache-control"] == "no-store"
        assert response.headers["pragma"] == "no-cache"
        assert response.headers["x-content-type-options"] == "nosniff"
    assert unsupported_content_encoding.status_code == 415
    assert unsupported_content_encoding.json() == {
        "detail": "Request content encoding is not supported.",
    }
    assert unsupported_content_encoding.headers["cache-control"] == "no-store"
    assert identity_content_encoding.status_code == 204


@pytest.mark.asyncio
async def test_dashboard_private_request_body_accepts_only_http11_chunked_transfer_encoding():
    app = create_app()

    @app.post("/api/v1/test/transfer-encoding", status_code=204)
    async def transfer_encoding_probe():
        return None

    async def stream_body():
        yield b"{}"

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://dashboard.example.com",
    ) as client:
        valid_chunked = await client.post(
            "/api/v1/test/transfer-encoding",
            content=stream_body(),
            headers={"Transfer-Encoding": "chunked", "Content-Type": "application/json"},
        )
        unsupported_gzip = await client.post(
            "/api/v1/test/transfer-encoding",
            content=stream_body(),
            headers={"Transfer-Encoding": "gzip", "Content-Type": "application/json"},
        )
        stacked_codings = await client.post(
            "/api/v1/test/transfer-encoding",
            content=stream_body(),
            headers={"Transfer-Encoding": "gzip, chunked", "Content-Type": "application/json"},
        )

    assert valid_chunked.status_code == 204
    for response in (unsupported_gzip, stacked_codings):
        assert response.status_code == 400
        assert response.json() == {"detail": "Invalid request body framing."}
        assert response.headers["cache-control"] == "no-store"
        assert response.headers["x-content-type-options"] == "nosniff"


@pytest.mark.asyncio
async def test_dashboard_private_request_body_rejects_ambiguous_transfer_framing():
    app = create_app()

    @app.post("/api/v1/test/body-framing", status_code=204)
    async def body_framing_probe():
        return None

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://dashboard.example.com",
    ) as client:
        content_length_and_transfer_encoding = await client.post(
            "/api/v1/test/body-framing",
            content=b"abc",
            headers=[("Content-Length", "3"), ("Transfer-Encoding", "chunked"), ("Content-Type", "application/json")],
        )
        duplicate_transfer_encoding = await client.post(
            "/api/v1/test/body-framing",
            content=b"abc",
            headers=[("Transfer-Encoding", "chunked"), ("Transfer-Encoding", "chunked"), ("Content-Type", "application/json")],
        )

    for response in (content_length_and_transfer_encoding, duplicate_transfer_encoding):
        assert response.status_code == 400
        assert response.json() == {"detail": "Invalid request body framing."}
        assert response.headers["cache-control"] == "no-store"
        assert response.headers["x-content-type-options"] == "nosniff"


@pytest.mark.asyncio
async def test_dashboard_private_request_body_limit_enforces_streamed_and_declared_sizes():
    from calypsa.api import MAX_DASHBOARD_REQUEST_BODY_BYTES

    app = create_app()

    @app.post("/api/v1/test/body-size")
    async def api_body_size(request: Request):
        body = await request.body()
        return {"size": len(body)}

    @app.post("/auth/test/body-size")
    async def auth_body_size(request: Request):
        body = await request.body()
        return {"size": len(body)}

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://dashboard.example.com",
    ) as client:
        at_limit = await client.post(
            "/api/v1/test/body-size", content=b"x" * MAX_DASHBOARD_REQUEST_BODY_BYTES,
            headers={"Content-Type": "application/json"},
        )
        oversized_api = await client.post(
            "/api/v1/test/body-size", content=b"x" * (MAX_DASHBOARD_REQUEST_BODY_BYTES + 1),
            headers={"Content-Type": "application/json"},
        )
        oversized_auth = await client.post(
            "/auth/test/body-size", content=b"x" * (MAX_DASHBOARD_REQUEST_BODY_BYTES + 1),
            headers={"Content-Type": "application/json"},
        )

        async def oversized_chunked_body():
            yield b"x" * (MAX_DASHBOARD_REQUEST_BODY_BYTES // 2)
            yield b"x" * (MAX_DASHBOARD_REQUEST_BODY_BYTES // 2 + 1)

        oversized_chunked = await client.post(
            "/api/v1/test/body-size", content=oversized_chunked_body(),
            headers={"Content-Type": "application/json"},
        )
        declared_length_mismatch = await client.post(
            "/api/v1/test/body-size", content=b"abc", headers={"Content-Length": "2", "Content-Type": "application/json"},
        )
        duplicate_content_length = await client.post(
            "/api/v1/test/body-size",
            content=b"abc",
            headers=[("Content-Length", "3"), ("Content-Length", "3"), ("Content-Type", "application/json")],
        )

    assert at_limit.status_code == 200
    assert at_limit.json() == {"size": MAX_DASHBOARD_REQUEST_BODY_BYTES}
    for response in (oversized_api, oversized_auth, oversized_chunked):
        assert response.status_code == 413
        assert response.json() == {"detail": "Request body is too large."}
        assert response.headers["cache-control"] == "no-store"
        assert response.headers["pragma"] == "no-cache"
        assert response.headers["x-content-type-options"] == "nosniff"
        assert response.headers["referrer-policy"] == "no-referrer"
        assert response.headers["x-frame-options"] == "DENY"
    assert duplicate_content_length.status_code == 400
    assert duplicate_content_length.json() == {"detail": "Invalid request body length."}
    assert declared_length_mismatch.status_code == 400
    assert declared_length_mismatch.json() == {"detail": "Invalid request body length."}


@pytest.mark.asyncio
async def test_dashboard_logout_has_a_dedicated_rate_limit_and_private_rejection_headers():
    class RejectingLimiter:
        def __init__(self):
            self.calls = []

        async def consume(self, key: str, *, limit: int, window_seconds: int):
            self.calls.append((key, limit, window_seconds))
            return False, 17

    limiter = RejectingLimiter()
    app = create_app(rate_limiter=limiter)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="https://dashboard.example.com",
        ) as client:
            response = await client.post("/auth/logout")

    assert response.status_code == 429
    assert response.json() == {"detail": "Too many requests. Please try again shortly."}
    assert response.headers["retry-after"] == "17"
    for header, expected in (
        ("cache-control", "no-store"),
        ("pragma", "no-cache"),
        ("x-content-type-options", "nosniff"),
        ("referrer-policy", "no-referrer"),
        ("x-frame-options", "DENY"),
    ):
        assert response.headers[header] == expected
    assert limiter.calls == [("auth-logout:127.0.0.1", 10, 60)]


@pytest.mark.asyncio
async def test_dashboard_api_rate_limit_applies_to_all_api_routes_and_preserves_health():
    class RejectingLimiter:
        def __init__(self):
            self.calls = []

        async def consume(self, key: str, *, limit: int, window_seconds: int):
            self.calls.append((key, limit, window_seconds))
            return False, 9

    limiter = RejectingLimiter()
    app = create_app(rate_limiter=limiter)

    @app.get("/api/v1/test/rate-limited", status_code=204)
    async def rate_limit_probe():
        return None

    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="https://dashboard.example.com",
        ) as client:
            limited = await client.get("/api/v1/test/rate-limited")
            live = await client.get("/health/live")

    assert limited.status_code == 429
    assert limited.json() == {"detail": "Too many requests. Please try again shortly."}
    assert limited.headers["retry-after"] == "9"
    for header, expected in (
        ("cache-control", "no-store"),
        ("pragma", "no-cache"),
        ("x-content-type-options", "nosniff"),
        ("referrer-policy", "no-referrer"),
        ("x-frame-options", "DENY"),
    ):
        assert limited.headers[header] == expected
    assert live.status_code == 200
    assert limiter.calls == [("dashboard-api:127.0.0.1", 120, 60)]


@pytest.mark.asyncio
async def test_dashboard_oauth_login_rate_limit_returns_retry_after():
    from calypsa.dashboard_rate_limits import DashboardRateLimiter

    now = [100.0]
    limiter = DashboardRateLimiter(clock=lambda: now[0])
    app = create_app(
        oauth_client_id="client-id",
        oauth_client_secret="client-secret",
        oauth_redirect_uri="https://dashboard.example.com/auth/discord/callback",
        session_secret="test-session-secret-with-enough-entropy",
        rate_limiter=limiter,
    )
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="https://dashboard.example.com",
        ) as client:
            responses = [
                await client.get("/auth/discord/login", follow_redirects=False)
                for _ in range(10)
            ]
            limited = await client.get("/auth/discord/login", follow_redirects=False)
            callbacks = [
                await client.get("/auth/discord/callback", params={"code": "x", "state": "y"}, follow_redirects=False)
                for _ in range(20)
            ]
            callback_limited = await client.get(
                "/auth/discord/callback", params={"code": "x", "state": "y"}, follow_redirects=False,
            )
        assert all(response.status_code == 302 for response in responses)
        assert limited.status_code == 429
        assert limited.headers["Retry-After"] == "60"
        assert all(response.status_code == 303 for response in callbacks)
        assert callback_limited.status_code == 429
        assert callback_limited.headers["Retry-After"] == "60"


@pytest.mark.asyncio
async def test_dashboard_rbac_role_mutations_use_service_hierarchy_and_audit():
    class UnreadableBodyStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            raise AssertionError("Guild-member verification must not consume the response body.")
            yield b""

        async def aclose(self) -> None:
            return None

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/oauth2/token":
            return httpx.Response(200, json={
                "access_token": "rbac-mutation-access", "refresh_token": "rbac-mutation-refresh", "expires_in": 3600,
            })
        if request.url.path == "/api/users/@me":
            return httpx.Response(200, json={"id": "123456789", "username": "rbac-owner"})
        if request.url.path == "/api/users/@me/guilds":
            return httpx.Response(200, json=[
                {"id": "777", "name": "RBAC Guild", "owner": True, "permissions": "0"},
            ])
        if request.url.path == "/api/v10/guilds/777/members/456":
            assert request.headers["Authorization"] == "Bot test-discord-bot-token"
            assert request.headers["Accept-Encoding"] == "identity"
            return httpx.Response(200, stream=UnreadableBodyStream())
        return httpx.Response(404)

    databases: list[FakeDatabase] = []
    def database_factory(url: str) -> FakeDatabase:
        db = FakeDatabase(url)
        databases.append(db)
        return db

    app = create_app(
        oauth_client_id="client-id", oauth_client_secret="client-secret",
        oauth_redirect_uri="https://dashboard.example.com/auth/discord/callback",
        session_secret="test-session-secret-with-enough-entropy",
        oauth_transport=httpx.MockTransport(handler),
        database_url="postgresql://localhost/calypsa",
        database_factory=database_factory,
        session_store_factory=FakeSessionStore,
        discord_bot_token="test-discord-bot-token",
    )
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="https://dashboard.example.com",
        ) as client:
            login = await client.get("/auth/discord/login", follow_redirects=False)
            state = login.cookies["calypsa_oauth_state"]
            await client.get("/auth/discord/callback", params={"code": "code", "state": state}, follow_redirects=False)
            created = await client.post(
                "/api/v1/guilds/777/rbac/roles", json={"name": "Support", "priority": 10},
            )
            role_id = created.json()["id"]
            assigned = await client.post(f"/api/v1/guilds/777/rbac/roles/{role_id}/members/456")
            granted = await client.patch(
                f"/api/v1/guilds/777/rbac/roles/{role_id}/permissions",
                json={"permission": "community.suggest", "enabled": True},
            )
            invalid = await client.patch(
                f"/api/v1/guilds/777/rbac/roles/{role_id}/permissions",
                json={"permission": "not.a.real.permission", "enabled": True},
            )
            revoked = await client.delete(f"/api/v1/guilds/777/rbac/roles/{role_id}/members/456")
            deleted = await client.delete(f"/api/v1/guilds/777/rbac/roles/{role_id}")
        assert created.status_code == 201
        assert created.json()["name"] == "Support"
        assert assigned.status_code == 204
        assert granted.status_code == 200
        assert granted.json()["permission"] == "community.suggest"
        assert invalid.status_code == 422
        assert revoked.status_code == 204
        assert deleted.status_code == 204


@pytest.mark.asyncio
async def test_dashboard_rbac_role_creation_denies_discord_managers_without_internal_rbac():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/oauth2/token":
            return httpx.Response(200, json={
                "access_token": "rbac-deny-access", "refresh_token": "rbac-deny-refresh", "expires_in": 3600,
            })
        if request.url.path == "/api/users/@me":
            return httpx.Response(200, json={"id": "123456789", "username": "discord-manager"})
        if request.url.path == "/api/users/@me/guilds":
            return httpx.Response(200, json=[
                {"id": "777", "name": "Managed Guild", "owner": False, "permissions": "32"},
            ])
        return httpx.Response(404)

    async def rbac_checker(_session: object, _guild_id: int, _user_id: int, _owner: bool, permission: str) -> bool:
        return permission != "rbac.manage"

    app = create_app(
        oauth_client_id="client-id", oauth_client_secret="client-secret",
        oauth_redirect_uri="https://dashboard.example.com/auth/discord/callback",
        session_secret="test-session-secret-with-enough-entropy",
        oauth_transport=httpx.MockTransport(handler),
        database_url="postgresql://localhost/calypsa",
        database_factory=FakeDatabase,
        session_store_factory=FakeSessionStore,
        rbac_checker=rbac_checker,
    )
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="https://dashboard.example.com",
        ) as client:
            login = await client.get("/auth/discord/login", follow_redirects=False)
            state = login.cookies["calypsa_oauth_state"]
            await client.get("/auth/discord/callback", params={"code": "code", "state": state}, follow_redirects=False)
            response = await client.post(
                "/api/v1/guilds/777/rbac/roles", json={"name": "Escalated", "priority": 900},
            )
        assert response.status_code == 403
        assert "rbac.manage" in response.json()["detail"]


@pytest.mark.asyncio
async def test_dashboard_role_assignment_verifies_private_bot_membership_and_allows_departed_member_revocation():
    member_available = [True]
    member_requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/oauth2/token"):
            return httpx.Response(200, json={
                "access_token": "rbac-access", "refresh_token": "rbac-refresh", "expires_in": 3600,
            })
        if path.endswith("/users/@me"):
            return httpx.Response(200, json={"id": "123456789", "username": "rbac-owner"})
        if path.endswith("/users/@me/guilds"):
            return httpx.Response(200, json=[
                {"id": "777", "name": "RBAC Guild", "owner": True, "permissions": "0"},
            ])
        if path.endswith("/guilds/777/members/456"):
            member_requests.append(request)
            assert request.headers.get("Authorization") == "Bot private-test-token"
            if member_available[0]:
                return httpx.Response(200, json={"user": {"id": "456"}})
            return httpx.Response(404, json={"message": "Unknown Member"})
        return httpx.Response(404)

    databases: list[FakeDatabase] = []
    def database_factory(url: str) -> FakeDatabase:
        db = FakeDatabase(url)
        db.roles = [
            SimpleNamespace(id=51, guild_id=777, name="Helper", priority=10, is_system=False),
        ]
        databases.append(db)
        return db

    app = create_app(
        oauth_client_id="client-id", oauth_client_secret="client-secret",
        oauth_redirect_uri="https://dashboard.example.com/auth/discord/callback",
        session_secret="test-session-secret-with-enough-entropy",
        oauth_transport=httpx.MockTransport(handler),
        database_url="postgresql://localhost/calypsa",
        database_factory=database_factory,
        session_store_factory=FakeSessionStore,
        discord_bot_token="private-test-token",
        discord_api_base_url="https://discord.example/api/v10",
    )
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="https://dashboard.example.com",
        ) as client:
            login = await client.get("/auth/discord/login", follow_redirects=False)
            state = login.cookies["calypsa_oauth_state"]
            await client.get(
                "/auth/discord/callback", params={"code": "code", "state": state},
                follow_redirects=False,
            )

            assigned = await client.post("/api/v1/guilds/777/rbac/roles/51/members/456")
            assert assigned.status_code == 204
            assert len(databases[0].assignments) == 1
            assert len(member_requests) == 1

            member_available[0] = False
            revoked = await client.delete("/api/v1/guilds/777/rbac/roles/51/members/456")
            assert revoked.status_code == 204
            assert databases[0].assignments == []
            assert len(member_requests) == 1

            rejected = await client.post("/api/v1/guilds/777/rbac/roles/51/members/456")
            assert rejected.status_code == 404
            assert databases[0].assignments == []
            assert len(member_requests) == 2

    assert [event.event_type for event in databases[0].audit_events] == [
        "rbac_role_assign", "rbac_role_revoke",
    ]


@pytest.mark.asyncio
async def test_dashboard_audit_filters_scope_actor_event_and_date_range():
    from datetime import datetime, timezone

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/oauth2/token":
            return httpx.Response(200, json={
                "access_token": "audit-filter-access", "refresh_token": "audit-filter-refresh", "expires_in": 3600,
            })
        if request.url.path == "/api/users/@me":
            return httpx.Response(200, json={"id": "123456789", "username": "audit-owner"})
        if request.url.path == "/api/users/@me/guilds":
            return httpx.Response(200, json=[
                {"id": "777", "name": "Audit Guild", "owner": True, "permissions": "0"},
            ])
        return httpx.Response(404)

    databases: list[FakeDatabase] = []
    def database_factory(url: str) -> FakeDatabase:
        db = FakeDatabase(url)
        db.audit_events = [
            SimpleNamespace(
                id=30, guild_id=777, event_type="member_banned", actor_id=123,
                target_id=456, details={}, created_at=datetime(2026, 12, 20, 12, tzinfo=timezone.utc),
            ),
            SimpleNamespace(
                id=29, guild_id=777, event_type="role_updated", actor_id=123,
                target_id=789, details={}, created_at=datetime(2026, 12, 20, 10, tzinfo=timezone.utc),
            ),
            SimpleNamespace(
                id=28, guild_id=777, event_type="member_banned", actor_id=999,
                target_id=456, details={}, created_at=datetime(2026, 12, 19, 12, tzinfo=timezone.utc),
            ),
            SimpleNamespace(
                id=27, guild_id=777, event_type="member_banned", actor_id=123,
                target_id=456, details={}, created_at=datetime(2026, 12, 20, 12, tzinfo=timezone.utc),
            ),            SimpleNamespace(
                id=26, guild_id=777, event_type="role_updated", actor_id=999,
                target_id=789, details={}, created_at=datetime(2026, 12, 20, 12, tzinfo=timezone.utc),
            ),
        ]
        databases.append(db)
        return db

    app = create_app(
        oauth_client_id="client-id", oauth_client_secret="client-secret",
        oauth_redirect_uri="https://dashboard.example.com/auth/discord/callback",
        session_secret="test-session-secret-with-enough-entropy",
        oauth_transport=httpx.MockTransport(handler),
        database_url="postgresql://localhost/calypsa",
        database_factory=database_factory,
        session_store_factory=FakeSessionStore,
    )
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="https://dashboard.example.com",
        ) as client:
            login = await client.get("/auth/discord/login", follow_redirects=False)
            state = login.cookies["calypsa_oauth_state"]
            await client.get("/auth/discord/callback", params={"code": "code", "state": state}, follow_redirects=False)
            response = await client.get(
                "/api/v1/guilds/777/audit?event_type=member_banned&actor_id=123&target_id=456&from=2026-12-20T00:00:00Z&limit=1",
            )
            older_filtered = await client.get(
                "/api/v1/guilds/777/audit?event_type=member_banned&actor_id=123&target_id=456&from=2026-12-20T00:00:00Z&before_id=30&limit=1",
            )
            actor_only = await client.get("/api/v1/guilds/777/audit?actor_id=123&limit=1")
            actor_older = await client.get("/api/v1/guilds/777/audit?actor_id=123&before_id=30&limit=1")
            target_only = await client.get("/api/v1/guilds/777/audit?target_id=456&limit=1")
            target_older = await client.get("/api/v1/guilds/777/audit?target_id=456&before_id=30&limit=1")
            actor_target_only = await client.get(
                "/api/v1/guilds/777/audit?actor_id=123&target_id=456&limit=1",
            )
            actor_target_older = await client.get(
                "/api/v1/guilds/777/audit?actor_id=123&target_id=456&before_id=30&limit=1",
            )
            invalid_cursor_zero = await client.get("/api/v1/guilds/777/audit?before_id=0")
            invalid_cursor_negative = await client.get("/api/v1/guilds/777/audit?before_id=-1")
            invalid_cursor_overflow = await client.get(
                "/api/v1/guilds/777/audit?before_id=2147483648",
            )
            max_cursor = await client.get(
                "/api/v1/guilds/777/audit?before_id=2147483647",
            )
            invalid_limit_zero = await client.get("/api/v1/guilds/777/audit?limit=0")
            invalid_limit_overflow = await client.get("/api/v1/guilds/777/audit?limit=101")
            invalid = await client.get("/api/v1/guilds/777/audit?actor_id=not-a-number")
            invalid_target = await client.get("/api/v1/guilds/777/audit?target_id=0")
            invalid_actor_zero = await client.get("/api/v1/guilds/777/audit?actor_id=0")
            invalid_actor_overflow = await client.get(
                "/api/v1/guilds/777/audit?actor_id=9223372036854775808",
            )
            invalid_actor_too_long = await client.get(
                "/api/v1/guilds/777/audit?actor_id=12345678901234567890",
            )
            invalid_target_text = await client.get("/api/v1/guilds/777/audit?target_id=not-a-number")
            invalid_target_overflow = await client.get(
                "/api/v1/guilds/777/audit?target_id=9223372036854775808",
            )
            invalid_target_too_long = await client.get(
                "/api/v1/guilds/777/audit?target_id=12345678901234567890",
            )
            invalid_export_actor = await client.get(
                "/api/v1/guilds/777/audit/export?actor_id=9223372036854775808",
            )
            invalid_export_target = await client.get(
                "/api/v1/guilds/777/audit/export?target_id=not-a-number",
            )
            invalid_range = await client.get(
                "/api/v1/guilds/777/audit?from=2026-12-21T00:00:00Z&to=2026-12-20T00:00:00Z",
            )
            invalid_export_range = await client.get(
                "/api/v1/guilds/777/audit/export?from=2026-12-21T00:00:00Z&to=2026-12-20T00:00:00Z",
            )
            exported = await client.get(
                "/api/v1/guilds/777/audit/export?event_type=member_banned&actor_id=123&target_id=456&from=2026-12-20T00:00:00Z",
            )
            export_actor_only = await client.get("/api/v1/guilds/777/audit/export?actor_id=123")
            export_target_only = await client.get("/api/v1/guilds/777/audit/export?target_id=456")
            export_actor_target = await client.get(
                "/api/v1/guilds/777/audit/export?actor_id=123&target_id=456",
            )
            export_date_boundary = await client.get(
                "/api/v1/guilds/777/audit/export?event_type=role_updated&from=2026-12-20T10:00:00Z&to=2026-12-20T10:00:00Z",
            )
            json_date_boundary = await client.get(
                "/api/v1/guilds/777/audit?event_type=role_updated&from=2026-12-20T10:00:00Z&to=2026-12-20T10:00:00Z",
            )
            export_offset_boundary = await client.get(
                "/api/v1/guilds/777/audit/export?event_type=role_updated&from=2026-12-20T12:00:00%2B02:00&to=2026-12-20T12:00:00%2B02:00",
            )
            databases[0].audit_events = [
                SimpleNamespace(
                    id=5000 - index, guild_id=777, event_type="bulk_export",
                    actor_id=123, target_id=None, details={},
                    created_at=datetime(2026, 12, 20, 12, tzinfo=timezone.utc),
                )
                for index in range(5000)
            ]
            exact_limit = await client.get("/api/v1/guilds/777/audit/export?event_type=bulk_export")
            databases[0].audit_events = [
                SimpleNamespace(
                    id=5001 - index, guild_id=777, event_type="bulk_export",
                    actor_id=123, target_id=None, details={},
                    created_at=datetime(2026, 12, 20, 12, tzinfo=timezone.utc),
                )
                for index in range(5001)
            ]
            truncated = await client.get("/api/v1/guilds/777/audit/export?event_type=bulk_export")
        assert response.status_code == 200
        assert [event["id"] for event in response.json()["events"]] == [30]
        assert response.json()["next_cursor"] == 30
        assert older_filtered.status_code == 200
        assert [event["id"] for event in older_filtered.json()["events"]] == [27]
        assert actor_only.status_code == actor_older.status_code == 200
        assert [event["id"] for event in actor_only.json()["events"]] == [30]
        assert [event["id"] for event in actor_older.json()["events"]] == [29]
        assert target_only.status_code == target_older.status_code == 200
        assert [event["id"] for event in target_only.json()["events"]] == [30]
        assert [event["id"] for event in target_older.json()["events"]] == [28]
        assert actor_target_only.status_code == actor_target_older.status_code == 200
        assert [event["id"] for event in actor_target_only.json()["events"]] == [30]
        assert [event["id"] for event in actor_target_older.json()["events"]] == [27]
        assert response.json()["filters"]["event_type"] == "member_banned"
        assert response.json()["filters"]["actor_id"] == "123"
        assert response.json()["filters"]["target_id"] == "456"
        assert all(response.status_code == 422 for response in (
            invalid_cursor_zero, invalid_cursor_negative, invalid_cursor_overflow,
            invalid_limit_zero, invalid_limit_overflow,
        ))
        assert max_cursor.status_code == 200
        assert invalid.status_code == 422
        assert invalid_target.status_code == 422
        assert all(response.status_code == 422 for response in (
            invalid_actor_zero, invalid_actor_overflow, invalid_actor_too_long,
            invalid_target_text, invalid_target_overflow, invalid_target_too_long,
            invalid_export_actor, invalid_export_target,
        ))
        assert invalid_range.status_code == 422
        assert invalid_export_range.status_code == 422
        assert exported.status_code == 200
        assert exported.text.splitlines()[0] == "id,created_at,event_type,actor_id,target_id,details"
        assert "\r\n" in exported.text
        assert "\n" not in exported.text.replace("\r\n", "")
        assert exported.headers["content-type"].startswith("text/csv")
        assert 'attachment; filename="calypsa-audit-777.csv"' == exported.headers["content-disposition"]
        assert "member_banned" in exported.text
        assert "role_updated" not in exported.text
        assert "123" in exported.text
        assert export_actor_only.status_code == 200
        assert export_target_only.status_code == 200
        assert export_actor_target.status_code == 200
        assert "role_updated" in export_actor_only.text
        assert "789" in export_actor_only.text
        assert "role_updated" not in export_target_only.text
        assert "999" in export_target_only.text
        assert "role_updated" not in export_actor_target.text
        assert "999" not in export_actor_target.text
        assert "789" not in export_actor_target.text
        combined_export_ids = [
            int(row.split(",", 1)[0]) for row in export_actor_target.text.splitlines()[1:]
        ]
        assert combined_export_ids == [30, 27]
        assert export_date_boundary.status_code == 200
        date_export_rows = export_date_boundary.text.splitlines()
        assert any(row.startswith("29,") for row in date_export_rows)
        assert not any(row.startswith("26,") for row in date_export_rows)
        assert json_date_boundary.status_code == 200
        json_date_ids = [event["id"] for event in json_date_boundary.json()["events"]]
        assert json_date_ids == [29]
        csv_date_ids = [int(row.split(",", 1)[0]) for row in date_export_rows[1:]]
        assert csv_date_ids == json_date_ids
        assert export_offset_boundary.status_code == 200
        offset_export_rows = export_offset_boundary.text.splitlines()
        assert any(row.startswith("29,") for row in offset_export_rows)
        assert not any(row.startswith("26,") for row in offset_export_rows)
        assert exact_limit.status_code == 200
        assert "X-Export-Truncated" not in exact_limit.headers
        assert len(exact_limit.text.splitlines()) == 5001
        assert truncated.status_code == 200
        assert truncated.headers["X-Export-Truncated"] == "true"
        assert len(truncated.text.splitlines()) == 5001


@pytest.mark.parametrize("value", [
    "=1+1", "+1+1", "-1+1", "@SUM(A1:A2)", chr(9) + "=1+1", chr(13) + "=1+1",
    " =1+1", "  +1+1", "\n=1+1", "\u00a0=1+1", "\ufeff=1+1", "\u200b=1+1", "\u200e=1+1", "＝1+1", "＋1+1", "＠SUM(A1:A2)",
])
def test_audit_csv_cells_neutralize_spreadsheet_formulas(value: str):
    assert _safe_csv_cell(value) == "'" + value


def test_audit_csv_cells_preserve_safe_values():
    assert _safe_csv_cell("member_banned") == "member_banned"
    assert _safe_csv_cell("  member_banned") == "  member_banned"
    assert _safe_csv_cell("123456789") == "123456789"
    assert _safe_csv_cell(None) == ""
    assert _safe_csv_cell("\ud800") == "?"


@pytest.mark.asyncio
async def test_dashboard_automod_rule_crud_normalizes_values_and_audits_changes():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/oauth2/token":
            return httpx.Response(200, json={"access_token": "rules-access", "refresh_token": "rules-refresh", "expires_in": 3600})
        if request.url.path == "/api/users/@me":
            return httpx.Response(200, json={"id": "123456789", "username": "automod-owner"})
        if request.url.path == "/api/users/@me/guilds":
            return httpx.Response(200, json=[{"id": "777", "name": "AutoMod Guild", "owner": True, "permissions": "0"}])
        return httpx.Response(404)

    databases: list[FakeDatabase] = []
    def database_factory(url: str) -> FakeDatabase:
        db = FakeDatabase(url)
        databases.append(db)
        return db

    app = create_app(
        oauth_client_id="client-id", oauth_client_secret="client-secret",
        oauth_redirect_uri="https://dashboard.example.com/auth/discord/callback",
        session_secret="test-session-secret-with-enough-entropy",
        oauth_transport=httpx.MockTransport(handler), database_url="postgresql://localhost/calypsa",
        database_factory=database_factory, session_store_factory=FakeSessionStore,
    )
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="https://dashboard.example.com") as client:
            login = await client.get("/auth/discord/login", follow_redirects=False)
            state = login.cookies["calypsa_oauth_state"]
            await client.get("/auth/discord/callback", params={"code": "code", "state": state}, follow_redirects=False)
            created = await client.post("/api/v1/guilds/777/automod/rules", json={"rule_type": "keyword", "value": "  BAD WORD  "})
            duplicate = await client.post("/api/v1/guilds/777/automod/rules", json={"rule_type": "keyword", "value": "bad word"})
            invalid_domain = await client.post("/api/v1/guilds/777/automod/rules", json={"rule_type": "domain", "value": "https://example.com/path"})
            listed = await client.get("/api/v1/guilds/777/automod/rules")
            deleted = await client.delete("/api/v1/guilds/777/automod/rules/1")
            missing = await client.delete("/api/v1/guilds/777/automod/rules/1")
            after_delete = await client.get("/api/v1/guilds/777/automod/rules")
    assert created.status_code == 200
    assert created.json()["rule"] == {"id": 1, "rule_type": "keyword", "value": "bad word", "enabled": True}
    assert duplicate.status_code == 409
    assert invalid_domain.status_code == 422
    assert listed.json()["rules"] == [created.json()["rule"]]
    assert deleted.status_code == 204
    assert missing.status_code == 404
    assert after_delete.json()["rules"] == []
    assert [event.event_type for event in databases[0].audit_events] == [
        "dashboard_automod_rule_created", "dashboard_automod_rule_deleted",
    ]
    assert databases[0].automod_rules == []


@pytest.mark.asyncio
async def test_dashboard_automod_rule_endpoints_require_automod_rbac():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/oauth2/token":
            return httpx.Response(200, json={"access_token": "denied-access", "refresh_token": "denied-refresh", "expires_in": 3600})
        if request.url.path == "/api/users/@me":
            return httpx.Response(200, json={"id": "123456789", "username": "automod-denied"})
        if request.url.path == "/api/users/@me/guilds":
            return httpx.Response(200, json=[{"id": "777", "name": "Managed Guild", "owner": False, "permissions": "32"}])
        return httpx.Response(404)

    async def deny_automod(_session, _guild_id, _user_id, _is_owner, permission):
        return permission != "automod.manage"

    app = create_app(
        oauth_client_id="client-id", oauth_client_secret="client-secret",
        oauth_redirect_uri="https://dashboard.example.com/auth/discord/callback",
        session_secret="test-session-secret-with-enough-entropy",
        oauth_transport=httpx.MockTransport(handler), database_url="postgresql://localhost/calypsa",
        database_factory=FakeDatabase, session_store_factory=FakeSessionStore, rbac_checker=deny_automod,
    )
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="https://dashboard.example.com") as client:
            login = await client.get("/auth/discord/login", follow_redirects=False)
            state = login.cookies["calypsa_oauth_state"]
            await client.get("/auth/discord/callback", params={"code": "code", "state": state}, follow_redirects=False)
            listing = await client.get("/api/v1/guilds/777/automod/rules")
            creation = await client.post("/api/v1/guilds/777/automod/rules", json={"rule_type": "keyword", "value": "spam"})
            deletion = await client.delete("/api/v1/guilds/777/automod/rules/1")
    assert listing.status_code == creation.status_code == deletion.status_code == 403



@pytest.mark.asyncio
async def test_dashboard_automod_rule_toggle_audits_only_real_state_changes():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/oauth2/token":
            return httpx.Response(200, json={"access_token": "toggle-access", "refresh_token": "toggle-refresh", "expires_in": 3600})
        if request.url.path == "/api/users/@me":
            return httpx.Response(200, json={"id": "123456789", "username": "automod-toggle"})
        if request.url.path == "/api/users/@me/guilds":
            return httpx.Response(200, json=[{"id": "777", "name": "Toggle Guild", "owner": True, "permissions": "0"}])
        return httpx.Response(404)

    databases: list[FakeDatabase] = []
    def database_factory(url: str) -> FakeDatabase:
        db = FakeDatabase(url)
        databases.append(db)
        return db

    app = create_app(
        oauth_client_id="client-id", oauth_client_secret="client-secret",
        oauth_redirect_uri="https://dashboard.example.com/auth/discord/callback",
        session_secret="test-session-secret-with-enough-entropy",
        oauth_transport=httpx.MockTransport(handler), database_url="postgresql://localhost/calypsa",
        database_factory=database_factory, session_store_factory=FakeSessionStore,
    )
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="https://dashboard.example.com") as client:
            login = await client.get("/auth/discord/login", follow_redirects=False)
            state = login.cookies["calypsa_oauth_state"]
            await client.get("/auth/discord/callback", params={"code": "code", "state": state}, follow_redirects=False)
            created = await client.post("/api/v1/guilds/777/automod/rules", json={"rule_type": "keyword", "value": "spam"})
            disabled = await client.patch("/api/v1/guilds/777/automod/rules/1", json={"enabled": False})
            unchanged = await client.patch("/api/v1/guilds/777/automod/rules/1", json={"enabled": False})
            missing = await client.patch("/api/v1/guilds/777/automod/rules/999", json={"enabled": True})
            invalid = await client.patch("/api/v1/guilds/777/automod/rules/1", json={"enabled": "false"})
    assert created.status_code == 200
    assert disabled.status_code == 200 and disabled.json()["rule"]["enabled"] is False
    assert unchanged.status_code == 200 and unchanged.json()["rule"]["enabled"] is False
    assert missing.status_code == 404
    assert invalid.status_code == 422
    assert [event.event_type for event in databases[0].audit_events] == [
        "dashboard_automod_rule_created", "dashboard_automod_rule_updated",
    ]
    assert databases[0].automod_rules[0].enabled is False




@pytest.mark.asyncio
async def test_dashboard_moderation_cases_filters_paginates_and_scopes_guilds():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/oauth2/token":
            return httpx.Response(200, json={"access_token": "cases-access", "refresh_token": "cases-refresh", "expires_in": 3600})
        if request.url.path == "/api/users/@me":
            return httpx.Response(200, json={"id": "123456789", "username": "cases-owner"})
        if request.url.path == "/api/users/@me/guilds":
            return httpx.Response(200, json=[
                {"id": "777", "name": "Cases Guild", "owner": True, "permissions": "0"},
                {"id": "778", "name": "Other Guild", "owner": True, "permissions": "0"},
            ])
        return httpx.Response(404)

    databases: list[FakeDatabase] = []
    def database_factory(url: str) -> FakeDatabase:
        db = FakeDatabase(url)
        created = __import__("datetime").datetime(2026, 12, 20, tzinfo=__import__("datetime").timezone.utc)
        db.moderation_cases = [
            SimpleNamespace(id=4, guild_id=777, case_number=14, target_user_id=123456789, moderator_user_id=987654321, action="ban", reason="newest matching", status="completed", duration_seconds=None, created_at=created, expires_at=None, updated_at=created),
            SimpleNamespace(id=3, guild_id=777, case_number=13, target_user_id=123456789, moderator_user_id=987654321, action="ban", reason="matching older", status="completed", duration_seconds=3600, created_at=created, expires_at=created, updated_at=created),
            SimpleNamespace(id=2, guild_id=777, case_number=12, target_user_id=123456789, moderator_user_id=987654321, action="ban", reason="matching oldest", status="completed", duration_seconds=60, created_at=created, expires_at=None, updated_at=created),
            SimpleNamespace(id=1, guild_id=777, case_number=11, target_user_id=222222222, moderator_user_id=987654321, action="warn", reason="different filters", status="failed", duration_seconds=None, created_at=created, expires_at=None, updated_at=created),
            SimpleNamespace(id=5, guild_id=778, case_number=1, target_user_id=123456789, moderator_user_id=987654321, action="ban", reason="must remain private to other guild", status="completed", duration_seconds=None, created_at=created, expires_at=None, updated_at=created),
            SimpleNamespace(id=6, guild_id=777, case_number=15, target_user_id=123456789, moderator_user_id=987654321, action="mute", reason="role mute partial retry", status="partial", duration_seconds=3600, created_at=created, expires_at=created, updated_at=created),
        ]
        databases.append(db)
        return db

    app = create_app(
        oauth_client_id="client-id", oauth_client_secret="client-secret",
        oauth_redirect_uri="https://dashboard.example.com/auth/discord/callback",
        session_secret="test-session-secret-with-enough-entropy",
        oauth_transport=httpx.MockTransport(handler), database_url="postgresql://localhost/calypsa",
        database_factory=database_factory, session_store_factory=FakeSessionStore,
    )
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="https://dashboard.example.com") as client:
            login = await client.get("/auth/discord/login", follow_redirects=False)
            state = login.cookies["calypsa_oauth_state"]
            await client.get("/auth/discord/callback", params={"code": "code", "state": state}, follow_redirects=False)
            first = await client.get("/api/v1/guilds/777/moderation/cases?limit=1&target_id=123456789&action=BAN&status=COMPLETED")
            second = await client.get(f"/api/v1/guilds/777/moderation/cases?limit=1&target_id=123456789&action=ban&status=completed&before_id={first.json().get('next_cursor')}")
            invalid_target = await client.get("/api/v1/guilds/777/moderation/cases?target_id=not-a-snowflake")
            out_of_range = await client.get("/api/v1/guilds/777/moderation/cases?target_id=9223372036854775808")
            invalid_cursor = await client.get(
                "/api/v1/guilds/777/moderation/cases?before_id=2147483648",
            )
            max_cursor = await client.get(
                "/api/v1/guilds/777/moderation/cases?before_id=2147483647",
            )
            other_guild = await client.get("/api/v1/guilds/778/moderation/cases")
            partial_case = await client.get("/api/v1/guilds/777/moderation/cases?action=mute&status=partial")

    assert first.status_code == 200
    assert [item["id"] for item in first.json()["cases"]] == [4]
    assert first.json()["next_cursor"] == 4
    assert first.json()["filters"] == {"target_id": "123456789", "action": "ban", "status": "completed"}
    assert second.status_code == 200
    assert [item["id"] for item in second.json()["cases"]] == [3]
    assert second.json()["next_cursor"] == 3
    assert invalid_target.status_code == 422
    assert out_of_range.status_code == 422
    assert invalid_cursor.status_code == 422
    assert max_cursor.status_code == 200
    assert partial_case.status_code == 200
    assert [(item["action"], item["status"]) for item in partial_case.json()["cases"]] == [("mute", "partial")]
    assert other_guild.status_code == 200
    assert [item["reason"] for item in other_guild.json()["cases"]] == ["must remain private to other guild"]
    assert all("must remain private to other guild" not in response.text for response in (first, second))


@pytest.mark.asyncio
async def test_dashboard_moderation_case_history_requires_logs_view_rbac():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/oauth2/token":
            return httpx.Response(200, json={"access_token": "cases-denied", "refresh_token": "cases-denied-refresh", "expires_in": 3600})
        if request.url.path == "/api/users/@me":
            return httpx.Response(200, json={"id": "123456789", "username": "cases-denied"})
        if request.url.path == "/api/users/@me/guilds":
            return httpx.Response(200, json=[{"id": "777", "name": "Managed Guild", "owner": False, "permissions": "32"}])
        return httpx.Response(404)

    async def deny_logs(_session, _guild_id, _user_id, _is_owner, permission):
        return False

    app = create_app(
        oauth_client_id="client-id", oauth_client_secret="client-secret",
        oauth_redirect_uri="https://dashboard.example.com/auth/discord/callback",
        session_secret="test-session-secret-with-enough-entropy",
        oauth_transport=httpx.MockTransport(handler), database_url="postgresql://localhost/calypsa",
        database_factory=FakeDatabase, session_store_factory=FakeSessionStore, rbac_checker=deny_logs,
    )
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="https://dashboard.example.com") as client:
            login = await client.get("/auth/discord/login", follow_redirects=False)
            state = login.cookies["calypsa_oauth_state"]
            await client.get("/auth/discord/callback", params={"code": "code", "state": state}, follow_redirects=False)
            response = await client.get("/api/v1/guilds/777/moderation/cases")
            export_response = await client.get("/api/v1/guilds/777/moderation/cases/export")

    assert response.status_code == 403
    assert export_response.status_code == 403
    assert response.json()["detail"] == "Missing Calypsa permission: moderation.case.view or logs.view."
    assert export_response.json()["detail"] == "Missing Calypsa permission: moderation.case.view or logs.view."



@pytest.mark.asyncio
async def test_dashboard_moderation_case_csv_export_reuses_filters_and_prevents_formula_injection():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/oauth2/token":
            return httpx.Response(200, json={"access_token": "case-export-access", "refresh_token": "case-export-refresh", "expires_in": 3600})
        if request.url.path == "/api/users/@me":
            return httpx.Response(200, json={"id": "123456789", "username": "case-export-owner"})
        if request.url.path == "/api/users/@me/guilds":
            return httpx.Response(200, json=[{"id": "777", "name": "Export Guild", "owner": True, "permissions": "0"}])
        return httpx.Response(404)

    def database_factory(url: str) -> FakeDatabase:
        db = FakeDatabase(url)
        created = __import__("datetime").datetime(2026, 12, 20, tzinfo=__import__("datetime").timezone.utc)
        db.moderation_cases = [
            SimpleNamespace(id=2, guild_id=777, case_number=22, target_user_id=123456789, moderator_user_id=987654321, action="ban", reason='=HYPERLINK("https://evil.example")', status="completed", duration_seconds=None, created_at=created, expires_at=None, updated_at=created),
            SimpleNamespace(id=1, guild_id=777, case_number=21, target_user_id=222222222, moderator_user_id=987654321, action="warn", reason="ordinary reason", status="completed", duration_seconds=60, created_at=created, expires_at=None, updated_at=created),
        ]
        return db

    app = create_app(
        oauth_client_id="client-id", oauth_client_secret="client-secret",
        oauth_redirect_uri="https://dashboard.example.com/auth/discord/callback",
        session_secret="test-session-secret-with-enough-entropy",
        oauth_transport=httpx.MockTransport(handler), database_url="postgresql://localhost/calypsa",
        database_factory=database_factory, session_store_factory=FakeSessionStore,
    )
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="https://dashboard.example.com") as client:
            login = await client.get("/auth/discord/login", follow_redirects=False)
            state = login.cookies["calypsa_oauth_state"]
            await client.get("/auth/discord/callback", params={"code": "code", "state": state}, follow_redirects=False)
            exported = await client.get("/api/v1/guilds/777/moderation/cases/export?target_id=123456789&action=BAN&status=completed")
            invalid = await client.get("/api/v1/guilds/777/moderation/cases/export?action=unknown")

    assert exported.status_code == 200
    assert exported.headers["content-type"].startswith("text/csv")
    assert 'attachment; filename="calypsa-moderation-cases-777.csv"' == exported.headers["content-disposition"]
    assert "case_number" in exported.text
    assert "22" in exported.text
    assert "'=HYPERLINK" in exported.text
    assert "ordinary reason" not in exported.text
    assert invalid.status_code == 422



@pytest.mark.asyncio
async def test_dashboard_moderation_case_csv_export_is_bounded_and_marks_truncation():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/oauth2/token":
            return httpx.Response(200, json={"access_token": "case-cap-access", "refresh_token": "case-cap-refresh", "expires_in": 3600})
        if request.url.path == "/api/users/@me":
            return httpx.Response(200, json={"id": "123456789", "username": "case-cap-owner"})
        if request.url.path == "/api/users/@me/guilds":
            return httpx.Response(200, json=[{"id": "777", "name": "Export Guild", "owner": True, "permissions": "0"}])
        return httpx.Response(404)

    def database_factory(url: str) -> FakeDatabase:
        db = FakeDatabase(url)
        created = __import__("datetime").datetime(2026, 12, 20, tzinfo=__import__("datetime").timezone.utc)
        db.moderation_cases = [
            SimpleNamespace(
                id=case_id, guild_id=777, case_number=case_id,
                target_user_id=123456789, moderator_user_id=987654321,
                action="warn", reason=f"case-{case_id}", status="completed",
                duration_seconds=None, created_at=created, expires_at=None, updated_at=created,
            )
            for case_id in range(1, 5002)
        ]
        return db

    app = create_app(
        oauth_client_id="client-id", oauth_client_secret="client-secret",
        oauth_redirect_uri="https://dashboard.example.com/auth/discord/callback",
        session_secret="test-session-secret-with-enough-entropy",
        oauth_transport=httpx.MockTransport(handler), database_url="postgresql://localhost/calypsa",
        database_factory=database_factory, session_store_factory=FakeSessionStore,
    )
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="https://dashboard.example.com") as client:
            login = await client.get("/auth/discord/login", follow_redirects=False)
            state = login.cookies["calypsa_oauth_state"]
            await client.get("/auth/discord/callback", params={"code": "code", "state": state}, follow_redirects=False)
            exported = await client.get("/api/v1/guilds/777/moderation/cases/export")

    lines = exported.text.splitlines()
    assert exported.status_code == 200
    assert exported.headers.get("x-export-truncated") == "true"
    assert len(lines) == 5001
    assert lines[1].startswith("5001,5001,")
    assert lines[-1].startswith("2,2,")


@pytest.mark.asyncio
async def test_dashboard_private_route_internal_errors_keep_security_headers():
    app = create_app()

    @app.get("/api/v1/test/internal-error")
    async def raise_internal_error():
        raise RuntimeError("private implementation detail")

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="https://dashboard.example.com",
    ) as client:
        response = await client.get("/api/v1/test/internal-error")

    assert response.status_code == 500
    assert response.json() == {"detail": "Internal server error."}
    assert "private implementation detail" not in response.text
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["pragma"] == "no-cache"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["referrer-policy"] == "no-referrer"
    assert response.headers["x-frame-options"] == "DENY"



@pytest.mark.asyncio
async def test_dashboard_rate_limit_ignores_client_supplied_real_ip_header():
    class RecordingLimiter:
        def __init__(self) -> None:
            self.keys: list[str] = []

        async def consume(self, key: str, *, limit: int, window_seconds: int):
            self.keys.append(key)
            return True, 0

    limiter = RecordingLimiter()
    app = create_app(
        oauth_client_id="client-id",
        oauth_client_secret="client-secret",
        oauth_redirect_uri="https://dashboard.example.com/auth/discord/callback",
        session_secret="test-session-secret-with-enough-entropy",
        rate_limiter=limiter,
    )
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="https://dashboard.example.com",
        ) as client:
            first = await client.get(
                "/auth/discord/login",
                headers={"X-Real-IP": "198.51.100.10"},
                follow_redirects=False,
            )
            second = await client.get(
                "/auth/discord/login",
                headers={"X-Real-IP": "203.0.113.99"},
                follow_redirects=False,
            )

    assert first.status_code == 302
    assert second.status_code == 302
    assert len(limiter.keys) == 2
    assert limiter.keys[0] == limiter.keys[1] == "oauth-login:127.0.0.1"



@pytest.mark.asyncio
async def test_dashboard_rate_limit_ignores_ambiguous_duplicate_railway_real_ip_headers():
    class RecordingLimiter:
        def __init__(self) -> None:
            self.keys: list[str] = []

        async def consume(self, key: str, *, limit: int, window_seconds: int):
            self.keys.append(key)
            return True, 0

    limiter = RecordingLimiter()
    app = create_app(
        oauth_client_id="client-id",
        oauth_client_secret="client-secret",
        oauth_redirect_uri="https://dashboard.example.com/auth/discord/callback",
        session_secret="test-session-secret-with-enough-entropy",
        rate_limiter=limiter,
        trust_railway_real_ip=True,
    )
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="https://dashboard.example.com",
        ) as client:
            response = await client.get(
                "/auth/discord/login",
                headers=[
                    ("X-Real-IP", "198.51.100.10"),
                    ("X-Real-IP", "203.0.113.99"),
                ],
                follow_redirects=False,
            )

    assert response.status_code == 302
    assert limiter.keys == ["oauth-login:127.0.0.1"]


@pytest.mark.asyncio
async def test_dashboard_concurrent_guild_requests_share_one_rotated_oauth_refresh():
    refresh_calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal refresh_calls
        if request.url.path == "/api/oauth2/token":
            refresh_calls += 1
            if refresh_calls > 1:
                return httpx.Response(400, json={"error": "invalid_grant"})
            return httpx.Response(200, json={
                "access_token": "rotated-access", "refresh_token": "rotated-refresh",
                "expires_in": 3600,
            })
        if request.url.path == "/api/users/@me":
            return httpx.Response(200, json={"id": "123456789", "username": "refresh-race"})
        if request.url.path == "/api/users/@me/guilds":
            return httpx.Response(200, json=[{"id": "777", "name": "Refresh Guild", "owner": True, "permissions": "0"}])
        return httpx.Response(404)

    app = create_app(
        oauth_client_id="client-id", oauth_client_secret="client-secret",
        oauth_redirect_uri="https://dashboard.example.com/auth/discord/callback",
        session_secret="test-session-secret-with-enough-entropy",
        oauth_transport=httpx.MockTransport(handler), database_url="postgresql://localhost/calypsa",
        database_factory=FakeDatabase, session_store_factory=FakeSessionStore,
    )
    async with app.router.lifespan_context(app):
        store = app.state.dashboard_session_store
        session_id = "concurrent-refresh-session-" + "x" * 40
        from types import SimpleNamespace
        store.rows[session_id] = SimpleNamespace(
            user_id="123456789", username="refresh-race",
            access_token="expired-access", refresh_token="single-use-refresh",
            access_token_expires_at=__import__("datetime").datetime.now(
                __import__("datetime").timezone.utc,
            ) - __import__("datetime").timedelta(seconds=1),
        )
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="https://dashboard.example.com",
            cookies={"calypsa_session": session_id},
        ) as client:
            first, second = await asyncio.gather(
                client.get("/api/v1/guilds"),
                client.get("/api/v1/guilds"),
            )

    assert first.status_code == second.status_code == 200
    assert first.json() == second.json() == {"guilds": [{
        "id": "777", "name": "Refresh Guild", "icon": None,
        "is_owner": True, "can_manage": True,
    }]}
    assert refresh_calls == 1





@pytest.mark.asyncio
async def test_dashboard_rate_limit_uses_railway_real_ip_only_when_explicitly_trusted():
    class RecordingLimiter:
        def __init__(self) -> None:
            self.keys: list[str] = []

        async def consume(self, key: str, *, limit: int, window_seconds: int):
            self.keys.append(key)
            return True, 0

    limiter = RecordingLimiter()
    app = create_app(
        oauth_client_id="client-id", oauth_client_secret="client-secret",
        oauth_redirect_uri="https://dashboard.example.com/auth/discord/callback",
        session_secret="test-session-secret-with-enough-entropy",
        rate_limiter=limiter, trust_railway_real_ip=True,
    )
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="https://dashboard.example.com",
        ) as client:
            first = await client.get(
                "/auth/discord/login", headers={"X-Real-IP": "198.51.100.10"},
                follow_redirects=False,
            )
            second = await client.get(
                "/auth/discord/login", headers={"X-Real-IP": "203.0.113.99"},
                follow_redirects=False,
            )
            invalid = await client.get(
                "/auth/discord/login", headers={"X-Real-IP": "not-an-ip"},
                follow_redirects=False,
            )

    assert first.status_code == second.status_code == invalid.status_code == 302
    assert limiter.keys == [
        "oauth-login:198.51.100.10",
        "oauth-login:203.0.113.99",
        "oauth-login:127.0.0.1",
    ]



@pytest.mark.asyncio
async def test_dashboard_identity_routes_return_unauthorized_for_malformed_session_cookie():
    from calypsa.dashboard_sessions import DashboardSessionError

    class MalformedCookieStore:
        async def get_identity(self, _session_id: str):
            raise DashboardSessionError("Invalid dashboard session identifier.")

    app = create_app(
        oauth_client_id="client-id",
        oauth_client_secret="client-secret",
        oauth_redirect_uri="https://dashboard.example.com/auth/discord/callback",
        session_secret="test-session-secret-with-enough-entropy",
    )
    async with app.router.lifespan_context(app):
        app.state.dashboard_session_store = MalformedCookieStore()
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="https://dashboard.example.com",
            cookies={"calypsa_session": "short"},
        ) as client:
            current_user = await client.get("/api/v1/me")

    assert current_user.status_code == 401
    assert current_user.json() == {"detail": "Session is invalid or expired."}


@pytest.mark.asyncio
async def test_dashboard_logout_clears_malformed_session_cookie():
    from calypsa.dashboard_sessions import DashboardSessionError

    class MalformedCookieStore:
        async def revoke(self, _session_id: str) -> bool:
            raise DashboardSessionError("Invalid dashboard session identifier.")

    app = create_app(
        oauth_client_id="client-id",
        oauth_client_secret="client-secret",
        oauth_redirect_uri="https://dashboard.example.com/auth/discord/callback",
        session_secret="test-session-secret-with-enough-entropy",
    )
    async with app.router.lifespan_context(app):
        app.state.dashboard_session_store = MalformedCookieStore()
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="https://dashboard.example.com",
            cookies={"calypsa_session": "short"},
        ) as client:
            response = await client.post("/auth/logout")

    assert response.status_code == 204
    assert "calypsa_session" in response.headers.get("set-cookie", "")



@pytest.mark.asyncio
async def test_dashboard_identity_route_maps_database_errors_to_service_unavailable():
    from sqlalchemy.exc import SQLAlchemyError

    class UnavailableSessionStore:
        async def get_identity(self, _session_id: str):
            raise SQLAlchemyError("database connection failed")

    app = create_app(
        oauth_client_id="client-id",
        oauth_client_secret="client-secret",
        oauth_redirect_uri="https://dashboard.example.com/auth/discord/callback",
        session_secret="test-session-secret-with-enough-entropy",
    )
    async with app.router.lifespan_context(app):
        app.state.dashboard_session_store = UnavailableSessionStore()
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="https://dashboard.example.com",
            cookies={"calypsa_session": "valid-session-id-" + "x" * 40},
        ) as client:
            response = await client.get("/api/v1/me")

    assert response.status_code == 503
    assert response.json() == {"detail": "Dashboard session storage is unavailable."}



@pytest.mark.asyncio
async def test_dashboard_logout_remains_available_when_oauth_is_unconfigured():
    app = create_app()
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="https://dashboard.example.com",
        ) as client:
            response = await client.post("/auth/logout")

    assert response.status_code == 204
    cookie = response.headers.get("set-cookie", "").casefold()
    assert "calypsa_session=" in cookie
    assert "max-age=0" in cookie
    assert "httponly" in cookie
    assert "secure" in cookie



@pytest.mark.asyncio
async def test_dashboard_invalid_discord_refresh_token_revokes_session_and_returns_unauthorized():
    refresh_calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal refresh_calls
        if request.url.path == "/api/oauth2/token":
            refresh_calls += 1
            return httpx.Response(400, json={"error": "invalid_grant"})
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
        store = app.state.dashboard_session_store
        session_id = "invalid-refresh-session-" + "z" * 40
        store.rows[session_id] = SimpleNamespace(
            user_id="123456789",
            username="invalid-refresh",
            access_token="expired-access",
            refresh_token="revoked-refresh",
            access_token_expires_at=__import__("datetime").datetime.now(
                __import__("datetime").timezone.utc,
            ) - __import__("datetime").timedelta(seconds=1),
        )
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="https://dashboard.example.com",
            cookies={"calypsa_session": session_id},
        ) as client:
            response = await client.get("/api/v1/guilds")
            after_revoke = await client.get("/api/v1/me")

    assert response.status_code == 401
    assert response.json() == {"detail": "Discord session expired. Please sign in again."}
    cleared_cookie = response.headers.get("set-cookie", "").casefold()
    assert "calypsa_session=" in cleared_cookie and "max-age=0" in cleared_cookie
    assert "httponly" in cleared_cookie and "secure" in cleared_cookie
    assert after_revoke.status_code == 401
    assert refresh_calls == 1
    assert session_id not in store.rows



@pytest.mark.asyncio
async def test_dashboard_oauth_rejects_missing_pkce_verifier_cookie_before_token_exchange():
    requests: list[httpx.Request] = []
    app = create_app(
        oauth_client_id="client-id",
        oauth_client_secret="client-secret",
        oauth_redirect_uri="https://dashboard.example.com/auth/discord/callback",
        session_secret="test-session-secret-with-enough-entropy",
        oauth_transport=httpx.MockTransport(
            lambda request: requests.append(request) or httpx.Response(500),
        ),
    )
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="https://dashboard.example.com",
        ) as client:
            login = await client.get("/auth/discord/login", follow_redirects=False)
            state = login.cookies["calypsa_oauth_state"]
            client.cookies.delete("calypsa_oauth_verifier")
            response = await client.get(
                "/auth/discord/callback",
                params={"code": "one-time-code", "state": state},
                follow_redirects=False,
            )

    assert response.status_code == 303
    assert response.headers["location"] == "/?auth_error=invalid_state"
    assert requests == []



@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("method", "path", "payload"),
    [
        ("POST", "/api/v1/guilds/777/rbac/roles/2147483648/members/123456789", None),
        ("DELETE", "/api/v1/guilds/777/rbac/roles/2147483648/members/123456789", None),
        ("PATCH", "/api/v1/guilds/777/rbac/roles/2147483648/permissions", {
            "permission": "moderation.warn", "enabled": True,
        }),
        ("DELETE", "/api/v1/guilds/777/rbac/roles/2147483648", None),
        ("PATCH", "/api/v1/guilds/777/automod/rules/2147483648", {"enabled": True}),
        ("DELETE", "/api/v1/guilds/777/automod/rules/2147483648", None),
    ],
)
async def test_dashboard_rejects_oversized_database_path_ids_before_auth_or_queries(method, path, payload):
    app = create_app()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="https://dashboard.example.com",
    ) as client:
        response = await client.request(method, path, json=payload)

    assert response.status_code == 404



@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("callback_params", "expected_location"),
    [
        ({"error": "access_denied"}, "/?auth_error=oauth_denied"),
        ({}, "/?auth_error=invalid_state"),
    ],
)
async def test_dashboard_oauth_provider_denial_or_missing_code_clears_temporary_cookies(
    callback_params, expected_location,
):
    token_requests: list[httpx.Request] = []
    app = create_app(
        oauth_client_id="client-id",
        oauth_client_secret="client-secret",
        oauth_redirect_uri="https://dashboard.example.com/auth/discord/callback",
        session_secret="test-session-secret-with-enough-entropy",
        oauth_transport=httpx.MockTransport(
            lambda request: token_requests.append(request) or httpx.Response(500),
        ),
    )
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="https://dashboard.example.com",
        ) as client:
            login = await client.get("/auth/discord/login", follow_redirects=False)
            state = login.cookies["calypsa_oauth_state"]
            callback = await client.get(
                "/auth/discord/callback",
                params={"state": state, **callback_params},
                follow_redirects=False,
            )

    assert callback.status_code == 303
    assert callback.headers["location"] == expected_location
    cleared_cookies = callback.headers.get_list("set-cookie")
    assert any("calypsa_oauth_state" in value and "max-age=0" in value.lower() for value in cleared_cookies)
    assert any("calypsa_oauth_verifier" in value and "max-age=0" in value.lower() for value in cleared_cookies)
    assert token_requests == []



@pytest.mark.asyncio
async def test_dashboard_oauth_rejects_tampered_pkce_verifier_cookie_as_invalid_state():
    token_requests: list[httpx.Request] = []
    app = create_app(
        oauth_client_id="client-id",
        oauth_client_secret="client-secret",
        oauth_redirect_uri="https://dashboard.example.com/auth/discord/callback",
        session_secret="test-session-secret-with-enough-entropy",
        oauth_transport=httpx.MockTransport(
            lambda request: token_requests.append(request) or httpx.Response(500),
        ),
    )
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="https://dashboard.example.com",
        ) as client:
            login = await client.get("/auth/discord/login", follow_redirects=False)
            state = login.cookies["calypsa_oauth_state"]
            client.cookies.delete(
                "calypsa_oauth_verifier", domain="dashboard.example.com", path="/",
            )
            client.cookies.set(
                "calypsa_oauth_verifier", "tampered-verifier-cookie",
                domain="dashboard.example.com", path="/",
            )
            callback = await client.get(
                "/auth/discord/callback",
                params={"code": "one-time-code", "state": state},
                follow_redirects=False,
            )

    assert callback.status_code == 303
    assert callback.headers["location"] == "/?auth_error=invalid_state"
    assert any("calypsa_oauth_state" in value and "max-age=0" in value.lower()
               for value in callback.headers.get_list("set-cookie"))
    assert any("calypsa_oauth_verifier" in value and "max-age=0" in value.lower()
               for value in callback.headers.get_list("set-cookie"))
    assert token_requests == []



@pytest.mark.asyncio
async def test_dashboard_mutations_reject_cross_origin_and_cross_site_requests():
    app = create_app()

    @app.post("/api/v1/test/csrf", status_code=204)
    async def csrf_probe():
        return None

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="https://dashboard.example.com",
    ) as client:
        same_origin = await client.post(
            "/api/v1/test/csrf",
            headers={"Origin": "https://dashboard.example.com", "Sec-Fetch-Site": "same-origin"},
        )
        sibling_origin = await client.post(
            "/api/v1/test/csrf",
            headers={"Origin": "https://evil.dashboard.example.com", "Sec-Fetch-Site": "same-site"},
        )
        cross_site_without_origin = await client.post(
            "/api/v1/test/csrf",
            headers={"Sec-Fetch-Site": "cross-site"},
        )
        non_browser_client = await client.post("/api/v1/test/csrf")

    assert same_origin.status_code == 204
    assert sibling_origin.status_code == 403
    assert sibling_origin.json() == {"detail": "Cross-origin request blocked."}
    assert sibling_origin.headers["cache-control"] == "no-store"
    assert sibling_origin.headers["x-frame-options"] == "DENY"
    assert cross_site_without_origin.status_code == 403
    assert non_browser_client.status_code == 204


@pytest.mark.asyncio
async def test_dashboard_logout_rejects_cross_origin_request_before_revocation():
    app = create_app()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="https://dashboard.example.com",
    ) as client:
        response = await client.post(
            "/auth/logout",
            headers={"Origin": "https://attacker.example"},
        )

    assert response.status_code == 403
    assert response.json() == {"detail": "Cross-origin request blocked."}
    assert response.headers["cache-control"] == "no-store"



@pytest.mark.asyncio
async def test_dashboard_auth_routes_reject_malformed_query_encoding_and_duplicates():
    app = create_app()

    @app.get("/auth/test/query-guard", status_code=204)
    async def auth_query_guard_probe():
        return None

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://dashboard.example.com",
    ) as client:
        malformed_escape = await client.get("/auth/test/query-guard?value=%GG")
        control_value = await client.get("/auth/test/query-guard?value=%00")
        empty_name = await client.get("/auth/test/query-guard?=blank")
        duplicate_unknown = await client.get("/auth/test/query-guard?next=one&next=two")

    for response in (malformed_escape, control_value, empty_name):
        assert response.status_code == 400
        assert response.json() == {"detail": "Invalid query string."}
        assert response.headers["cache-control"] == "no-store"
        assert response.headers["x-content-type-options"] == "nosniff"
    assert duplicate_unknown.status_code == 400
    assert duplicate_unknown.json() == {"detail": "Duplicate query parameter."}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("duplicate_name", "duplicate_values"),
    [
        ("code", ("one", "two")),
        ("state", ("same", "same")),
        ("error", ("access_denied", "server_error")),
    ],
)
async def test_dashboard_oauth_callback_rejects_duplicate_security_parameters(
    duplicate_name: str, duplicate_values: tuple[str, str],
):
    token_requests: list[httpx.Request] = []
    app = create_app(
        oauth_client_id="client-id",
        oauth_client_secret="client-secret",
        oauth_redirect_uri="https://dashboard.example.com/auth/discord/callback",
        session_secret="test-session-secret-with-enough-entropy",
        oauth_transport=httpx.MockTransport(
            lambda request: token_requests.append(request) or httpx.Response(500),
        ),
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="https://dashboard.example.com",
    ) as client:
        login = await client.get("/auth/discord/login", follow_redirects=False)
        state = login.cookies["calypsa_oauth_state"]
        params = [("state", state)]
        params.extend((duplicate_name, value) for value in duplicate_values)
        response = await client.get(
            "/auth/discord/callback", params=params, follow_redirects=False,
        )

    assert response.status_code == 303
    assert response.headers["location"] == "/?auth_error=invalid_state"
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["pragma"] == "no-cache"
    cleared_cookies = response.headers.get_list("set-cookie")
    assert any("calypsa_oauth_state" in value and "max-age=0" in value.lower() for value in cleared_cookies)
    assert any("calypsa_oauth_verifier" in value and "max-age=0" in value.lower() for value in cleared_cookies)
    assert token_requests == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("parameter", "value"),
    [
        ("code", "c" * 2049),
        ("state", "s" * 129),
        ("error", "e" * 129),
    ],
)
async def test_dashboard_oauth_callback_rejects_oversized_security_parameters(
    parameter: str, value: str,
):
    token_requests: list[httpx.Request] = []
    app = create_app(
        oauth_client_id="client-id",
        oauth_client_secret="client-secret",
        oauth_redirect_uri="https://dashboard.example.com/auth/discord/callback",
        session_secret="test-session-secret-with-enough-entropy",
        oauth_transport=httpx.MockTransport(
            lambda request: token_requests.append(request) or httpx.Response(500),
        ),
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="https://dashboard.example.com",
    ) as client:
        login = await client.get("/auth/discord/login", follow_redirects=False)
        state = login.cookies["calypsa_oauth_state"]
        params = [("state", state)] if parameter != "state" else [("state", value)]
        if parameter != "state":
            params.append((parameter, value))
        response = await client.get(
            "/auth/discord/callback", params=params, follow_redirects=False,
        )

    assert response.status_code == 303
    assert response.headers["location"] == "/?auth_error=invalid_state"
    assert response.headers["cache-control"] == "no-store"
    assert token_requests == []


@pytest.mark.asyncio
async def test_dashboard_rejects_duplicate_authentication_cookies():
    app = create_app()

    @app.get("/api/v1/test/cookie-guard", status_code=204)
    async def cookie_guard_probe():
        return None

    @app.get("/auth/test/cookie-guard", status_code=204)
    async def auth_cookie_guard_probe():
        return None

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://dashboard.example.com",
    ) as client:
        duplicate_session = await client.get(
            "/api/v1/test/cookie-guard",
            headers={"Cookie": "calypsa_session=first; theme=dark; calypsa_session=second"},
        )
        duplicate_split_headers = await client.get(
            "/api/v1/test/cookie-guard",
            headers=[("Cookie", "calypsa_session=first"), ("Cookie", "calypsa_session=second")],
        )
        duplicate_oauth_state = await client.get(
            "/auth/discord/callback",
            headers={"Cookie": "calypsa_oauth_state=one; calypsa_oauth_state=two"},
        )
        ordinary_cookie = await client.get(
            "/api/v1/test/cookie-guard", headers={"Cookie": "calypsa_session=single; theme=dark"},
        )
        oversized_session = await client.get(
            "/api/v1/test/cookie-guard", headers={"Cookie": "calypsa_session=" + "a" * 129},
        )
        oversized_oauth_state = await client.get(
            "/auth/discord/callback", headers={"Cookie": "calypsa_oauth_state=" + "a" * 129},
        )
        oversized_pkce_verifier = await client.get(
            "/auth/test/cookie-guard", headers={"Cookie": "calypsa_oauth_verifier=" + "a" * 1025},
        )
        maximum_session_cookie = await client.get(
            "/api/v1/test/cookie-guard", headers={"Cookie": "calypsa_session=" + "a" * 128},
        )
        maximum_oauth_state_cookie = await client.get(
            "/auth/test/cookie-guard", headers={"Cookie": "calypsa_oauth_state=" + "a" * 128},
        )
        maximum_pkce_verifier_cookie = await client.get(
            "/auth/test/cookie-guard", headers={"Cookie": "calypsa_oauth_verifier=" + "a" * 1024},
        )

    for response in (duplicate_session, duplicate_split_headers, duplicate_oauth_state):
        assert response.status_code == 400
        assert response.json() == {"detail": "Ambiguous authentication cookie."}
        assert response.headers["cache-control"] == "no-store"
        assert response.headers["x-content-type-options"] == "nosniff"
    assert ordinary_cookie.status_code == 204
    for response in (oversized_session, oversized_oauth_state, oversized_pkce_verifier):
        assert response.status_code == 400
        assert response.json() == {"detail": "Invalid authentication cookie."}
        assert response.headers["cache-control"] == "no-store"
        assert response.headers["x-content-type-options"] == "nosniff"
    assert maximum_session_cookie.status_code == 204
    assert maximum_oauth_state_cookie.status_code == 204
    assert maximum_pkce_verifier_cookie.status_code == 204


@pytest.mark.asyncio
async def test_dashboard_mutation_origin_parser_fails_closed_on_invalid_host_and_duplicate_origin():
    app = create_app()

    @app.post("/api/v1/test/origin-validation", status_code=204)
    async def origin_validation_probe():
        return None

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="https://dashboard.example.com",
    ) as client:
        invalid_host = await client.post(
            "/api/v1/test/origin-validation",
            headers={
                "Origin": "https://dashboard.example.com",
                "Host": "dashboard.example.com:invalid",
            },
        )
        duplicate_origin = await client.post(
            "/api/v1/test/origin-validation",
            headers=[
                ("Origin", "https://dashboard.example.com"),
                ("Origin", "https://attacker.example"),
            ],
        )
        duplicate_host = await client.post(
            "/api/v1/test/origin-validation",
            headers=[
                ("Host", "dashboard.example.com"),
                ("Host", "attacker.example"),
                ("Origin", "https://dashboard.example.com"),
            ],
        )
        duplicate_fetch_site = await client.post(
            "/api/v1/test/origin-validation",
            headers=[
                ("Origin", "https://dashboard.example.com"),
                ("Sec-Fetch-Site", "same-origin"),
                ("Sec-Fetch-Site", "cross-site"),
            ],
        )

    assert invalid_host.status_code == 400
    assert invalid_host.json() == {"detail": "Invalid Host header."}
    assert duplicate_origin.status_code == 403
    assert duplicate_host.status_code == 400
    assert duplicate_host.json() == {"detail": "Ambiguous Host header."}
    assert duplicate_fetch_site.status_code == 403
    assert invalid_host.headers["cache-control"] == "no-store"



@pytest.mark.asyncio
@pytest.mark.parametrize(
    "redirect_uri",
    [
        " https://dashboard.example.com/auth/discord/callback",
        "https://dashboard.example.com/auth/discord/callback ",
        "https://dashboard.example.com/auth/discord/callback?next=/",
        "https://dashboard..example.com/auth/discord/callback",
    ],
)
async def test_dashboard_mutations_fail_closed_when_configured_oauth_origin_is_invalid(
    redirect_uri: str,
):
    app = create_app(
        oauth_client_id="client-id",
        oauth_client_secret="client-secret",
        oauth_redirect_uri=redirect_uri,
        session_secret="test-session-secret-with-enough-entropy",
    )

    @app.post("/api/v1/test/invalid-config-origin", status_code=204)
    async def invalid_config_origin_probe():
        return None

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://api.private.railway.internal",
    ) as client:
        response = await client.post(
            "/api/v1/test/invalid-config-origin",
            headers={
                "Origin": "https://dashboard.example.com",
                "Sec-Fetch-Site": "same-origin",
            },
        )

    assert response.status_code == 403
    assert response.json() == {"detail": "Cross-origin request blocked."}
    assert response.headers["cache-control"] == "no-store"


@pytest.mark.asyncio
async def test_dashboard_origin_validation_uses_configured_public_oauth_origin_behind_private_http_proxy():
    app = create_app(
        oauth_client_id="client-id",
        oauth_client_secret="client-secret",
        oauth_redirect_uri="https://dashboard.example.com/auth/discord/callback",
        session_secret="test-session-secret-with-enough-entropy",
    )

    @app.post("/api/v1/test/proxied-origin", status_code=204)
    async def proxied_origin_probe():
        return None

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://api.private.railway.internal",
    ) as client:
        response = await client.post(
            "/api/v1/test/proxied-origin",
            headers={
                "Host": "dashboard.example.com",
                "Origin": "https://dashboard.example.com",
                "Sec-Fetch-Site": "same-origin",
            },
        )

    assert response.status_code == 204



@pytest.mark.asyncio
async def test_dashboard_mutation_rejects_same_site_sibling_host_even_with_canonical_origin():
    app = create_app(
        oauth_client_id="client-id",
        oauth_client_secret="client-secret",
        oauth_redirect_uri="https://dashboard.example.com/auth/discord/callback",
        session_secret="test-session-secret-with-enough-entropy",
    )

    @app.post("/api/v1/test/sibling-host", status_code=204)
    async def sibling_host_probe():
        return None

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://api.private.railway.internal",
    ) as client:
        response = await client.post(
            "/api/v1/test/sibling-host",
            headers={
                "Host": "evil.dashboard.example.com",
                "Origin": "https://dashboard.example.com",
                "Sec-Fetch-Site": "same-site",
            },
        )

    assert response.status_code == 403


@pytest.mark.parametrize("value", ["1", "true", "yes", "on", "TRUE"])
def test_dashboard_railway_real_ip_environment_flag_accepts_true_values(
    monkeypatch: pytest.MonkeyPatch, value: str,
) -> None:
    monkeypatch.setenv("DASHBOARD_TRUST_RAILWAY_X_REAL_IP", value)
    app = create_app()
    assert app.state.trust_railway_real_ip is True


@pytest.mark.parametrize("value", ["0", "false", "no", "off", ""])
def test_dashboard_railway_real_ip_environment_flag_accepts_false_values(
    monkeypatch: pytest.MonkeyPatch, value: str,
) -> None:
    monkeypatch.setenv("DASHBOARD_TRUST_RAILWAY_X_REAL_IP", value)
    app = create_app()
    assert app.state.trust_railway_real_ip is False


def test_dashboard_railway_real_ip_environment_flag_defaults_to_false(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("DASHBOARD_TRUST_RAILWAY_X_REAL_IP", raising=False)
    app = create_app()
    assert app.state.trust_railway_real_ip is False


@pytest.mark.parametrize("value", ["sometimes", "2", "enabled", "true,false"])
def test_dashboard_railway_real_ip_environment_flag_rejects_ambiguous_values(
    monkeypatch: pytest.MonkeyPatch, value: str,
) -> None:
    monkeypatch.setenv("DASHBOARD_TRUST_RAILWAY_X_REAL_IP", value)
    with pytest.raises(ValueError, match="DASHBOARD_TRUST_RAILWAY_X_REAL_IP"):
        create_app()


@pytest.mark.asyncio
async def test_dashboard_rate_limit_canonicalizes_ipv4_mapped_railway_ip_and_rejects_scoped_ipv6():
    class RecordingLimiter:
        def __init__(self) -> None:
            self.keys: list[str] = []

        async def consume(self, key: str, *, limit: int, window_seconds: int):
            self.keys.append(key)
            return True, 0

    limiter = RecordingLimiter()
    app = create_app(
        oauth_client_id="client-id", oauth_client_secret="client-secret",
        oauth_redirect_uri="https://dashboard.example.com/auth/discord/callback",
        session_secret="test-session-secret-with-enough-entropy",
        rate_limiter=limiter, trust_railway_real_ip=True,
    )
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="https://dashboard.example.com",
        ) as client:
            ipv4 = await client.get(
                "/auth/discord/login", headers={"X-Real-IP": "192.0.2.44"},
                follow_redirects=False,
            )
            mapped = await client.get(
                "/auth/discord/login", headers={"X-Real-IP": "::ffff:192.0.2.44"},
                follow_redirects=False,
            )
            scoped = await client.get(
                "/auth/discord/login", headers={"X-Real-IP": "fe80::1%eth0"},
                follow_redirects=False,
            )
            bracketed = await client.get(
                "/auth/discord/login", headers={"X-Real-IP": "[2001:db8::1]"},
                follow_redirects=False,
            )
            list_value = await client.get(
                "/auth/discord/login", headers={"X-Real-IP": "192.0.2.44, 198.51.100.2"},
                follow_redirects=False,
            )

    assert all(response.status_code == 302 for response in (ipv4, mapped, scoped, bracketed, list_value))
    assert limiter.keys == [
        "oauth-login:192.0.2.44",
        "oauth-login:192.0.2.44",
        "oauth-login:127.0.0.1",
        "oauth-login:127.0.0.1",
        "oauth-login:127.0.0.1",
    ]


@pytest.mark.asyncio
async def test_dashboard_rate_limit_canonicalizes_asgi_peer_ipv4_mapped_ipv6():
    class RecordingLimiter:
        def __init__(self) -> None:
            self.keys: list[str] = []

        async def consume(self, key: str, *, limit: int, window_seconds: int):
            self.keys.append(key)
            return True, 0

    limiter = RecordingLimiter()
    app = create_app(
        oauth_client_id="client-id", oauth_client_secret="client-secret",
        oauth_redirect_uri="https://dashboard.example.com/auth/discord/callback",
        session_secret="test-session-secret-with-enough-entropy",
        rate_limiter=limiter, trust_railway_real_ip=False,
    )
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("192.0.2.88", 12345)),
            base_url="https://dashboard.example.com",
        ) as ipv4_client:
            ipv4 = await ipv4_client.get("/auth/discord/login", follow_redirects=False)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("::ffff:192.0.2.88", 12345)),
            base_url="https://dashboard.example.com",
        ) as mapped_client:
            mapped = await mapped_client.get("/auth/discord/login", follow_redirects=False)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("fe80::1%eth0", 12345)),
            base_url="https://dashboard.example.com",
        ) as scoped_client:
            scoped = await scoped_client.get("/auth/discord/login", follow_redirects=False)

    assert ipv4.status_code == mapped.status_code == scoped.status_code == 302
    assert limiter.keys == [
        "oauth-login:192.0.2.88",
        "oauth-login:192.0.2.88",
        "oauth-login:unknown",
    ]


@pytest.mark.asyncio
async def test_dashboard_discord_oauth_rejects_non_ascii_numeric_user_ids():
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.path == "/api/oauth2/token":
            return httpx.Response(200, json={
                "access_token": "oauth-secret-token", "refresh_token": "oauth-refresh-token",
                "expires_in": 3600, "token_type": "Bearer",
            })
        if request.url.path == "/api/users/@me":
            return httpx.Response(200, json={"id": "١٢٣٤٥٦٧٨٩", "username": "unicode-id"})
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
            state = parse_qs(urlsplit(login.headers["location"]).query)["state"][0]
            callback = await client.get(
                "/auth/discord/callback", params={"code": "one-time-code", "state": state},
                follow_redirects=False,
            )
            assert callback.status_code == 303
            assert callback.headers["location"] == "/?auth_error=oauth_failed"
            assert not any("calypsa_session" in value for value in callback.headers.get_list("set-cookie"))
    assert [request.url.path for request in requests] == [
        "/api/oauth2/token", "/api/users/@me",
    ]


@pytest.mark.asyncio
async def test_dashboard_session_cleanup_loop_drains_bounded_batches_and_yields(monkeypatch):
    class RecordingStore:
        def __init__(self) -> None:
            self.results = [500, 500, 123]
            self.calls: list[int] = []

        async def prune(self, *, batch_size: int) -> int:
            self.calls.append(batch_size)
            return self.results.pop(0)

    store = RecordingStore()
    async def controlled_sleep(seconds: float) -> None:
        if seconds == 0:
            return
        raise asyncio.CancelledError

    monkeypatch.setattr("calypsa.api.asyncio.sleep", controlled_sleep)
    task = asyncio.create_task(_dashboard_session_cleanup_loop(store))
    with pytest.raises(asyncio.CancelledError):
        await task

    assert store.calls == [500, 500, 500]


@pytest.mark.asyncio
async def test_dashboard_session_cleanup_loop_retries_transient_database_failure_early(monkeypatch):
    class RecoveringStore:
        def __init__(self) -> None:
            self.calls = 0

        async def prune(self, *, batch_size: int) -> int:
            assert batch_size == 500
            self.calls += 1
            if self.calls == 1:
                raise RuntimeError("temporary database outage")
            return 0

    store = RecoveringStore()
    sleeps: list[float] = []

    async def controlled_sleep(seconds: float) -> None:
        sleeps.append(seconds)
        if seconds != 300:
            raise asyncio.CancelledError

    monkeypatch.setattr("calypsa.api.asyncio.sleep", controlled_sleep)
    task = asyncio.create_task(_dashboard_session_cleanup_loop(store))
    with pytest.raises(asyncio.CancelledError):
        await task

    assert store.calls == 2
    assert sleeps == [300, 21_600]


@pytest.mark.asyncio
@pytest.mark.parametrize("failure_mode", ["oversized_token", "oversized_profile", "duplicate_token_member"])
async def test_dashboard_discord_oauth_rejects_unbounded_or_ambiguous_json_responses(failure_mode):
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.path == "/api/oauth2/token":
            if failure_mode == "oversized_token":
                return httpx.Response(200, content=b'{"access_token":"' + b"a" * (64 * 1024) + b'"}')
            if failure_mode == "duplicate_token_member":
                return httpx.Response(
                    200,
                    content=(
                        b'{"access_token":"first","access_token":"second",'
                        b'"refresh_token":"refresh","expires_in":3600}'
                    ),
                )
            return httpx.Response(200, json={
                "access_token": "oauth-secret-token", "refresh_token": "oauth-refresh-token",
                "expires_in": 3600,
            })
        if request.url.path == "/api/users/@me":
            if failure_mode == "oversized_profile":
                return httpx.Response(
                    200, content=b'{"id":"' + b"1" * (64 * 1024) + b'","username":"oversized"}',
                )
            return httpx.Response(200, json={"id": "123456789", "username": "bounded-user"})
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
            state = parse_qs(urlsplit(login.headers["location"]).query)["state"][0]
            callback = await client.get(
                "/auth/discord/callback", params={"code": "one-time-code", "state": state},
                follow_redirects=False,
            )
            assert callback.status_code == 303
            assert callback.headers["location"] == "/?auth_error=oauth_failed"
            assert not any("calypsa_session" in value for value in callback.headers.get_list("set-cookie"))

    expected_paths = ["/api/oauth2/token"]
    if failure_mode == "oversized_profile":
        expected_paths.append("/api/users/@me")
    assert [request.url.path for request in requests] == expected_paths


@pytest.mark.asyncio
@pytest.mark.parametrize("failure_mode", ["oversized_refresh", "invalid_refresh_lifetime", "oversized_guild_list"])
async def test_dashboard_api_bounds_refresh_and_guild_list_responses(failure_mode):
    from datetime import UTC, datetime, timedelta

    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        assert request.headers["Accept-Encoding"] == "identity"
        if request.url.path == "/api/oauth2/token":
            if b"grant_type=refresh_token" in request.content:
                if failure_mode == "invalid_refresh_lifetime":
                    return httpx.Response(200, json={
                        "access_token": "refreshed-access", "refresh_token": "refreshed-refresh",
                        "expires_in": 0,
                    })
                return httpx.Response(
                    200, content=b'{"access_token":"' + b"a" * (64 * 1024) + b'"}',
                )
            return httpx.Response(200, json={
                "access_token": "initial-access", "refresh_token": "initial-refresh",
                "expires_in": 3600,
            })
        if request.url.path == "/api/users/@me":
            return httpx.Response(200, json={"id": "123456789", "username": "bounded-user"})
        if request.url.path == "/api/users/@me/guilds":
            return httpx.Response(
                200, content=b'[' + b'{"id":"123","name":"' + b"x" * (MAX_DISCORD_GUILD_LIST_RESPONSE_BYTES) + b'"}]',
            )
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
            state = parse_qs(urlsplit(login.headers["location"]).query)["state"][0]
            callback = await client.get(
                "/auth/discord/callback", params={"code": "one-time-code", "state": state},
                follow_redirects=False,
            )
            assert callback.headers["location"] == "/"
            session_id = client.cookies.get("calypsa_session")
            assert session_id is not None
            if failure_mode == "oversized_refresh":
                store = app.state.dashboard_session_store
                store.rows[session_id].access_token_expires_at = datetime.now(UTC) - timedelta(seconds=1)

            response = await client.get("/api/v1/guilds")
            assert response.status_code == 502
            if failure_mode == "oversized_refresh":
                assert response.json()["detail"] == "Discord authentication could not be refreshed."
            else:
                assert response.json()["detail"] == "Discord server list is temporarily unavailable."

    paths = [request.url.path for request in requests]
    if failure_mode == "oversized_refresh":
        assert paths == ["/api/oauth2/token", "/api/users/@me", "/api/oauth2/token"]
    else:
        assert paths == ["/api/oauth2/token", "/api/users/@me", "/api/users/@me/guilds"]


@pytest.mark.asyncio
async def test_bounded_discord_json_reader_caps_identity_bytes_and_rejects_compression():
    prefix = b'{"payload":"'
    suffix = b'"}'
    exact_body = prefix + b"a" * (MAX_DISCORD_OAUTH_RESPONSE_BYTES - len(prefix) - len(suffix)) + suffix
    assert len(exact_body) == MAX_DISCORD_OAUTH_RESPONSE_BYTES
    exact_payload = await _read_bounded_discord_json(httpx.Response(
        200, content=exact_body, request=httpx.Request("GET", "https://discord.com/api"),
    ))
    assert len(exact_payload["payload"]) == MAX_DISCORD_OAUTH_RESPONSE_BYTES - len(prefix) - len(suffix)

    expanded_body = prefix + b"a" * MAX_DISCORD_OAUTH_RESPONSE_BYTES + suffix
    compressed_response = httpx.Response(
        200,
        headers={"Content-Encoding": "gzip"},
        content=gzip.compress(expanded_body),
        request=httpx.Request("GET", "https://discord.com/api"),
    )
    with pytest.raises(ValueError, match="Compressed Discord responses"):
        await _read_bounded_discord_json(compressed_response)


@pytest.mark.asyncio
async def test_bounded_discord_json_reader_allows_larger_guild_list_limit():
    prefix = b'{"padding":"'
    suffix = b'"}'
    body = prefix + b"x" * (MAX_DISCORD_OAUTH_RESPONSE_BYTES + 1024) + suffix
    response = httpx.Response(
        200,
        content=body,
        request=httpx.Request("GET", "https://discord.com/api/users/@me/guilds"),
    )
    payload = await _read_bounded_discord_json(
        response, max_bytes=MAX_DISCORD_GUILD_LIST_RESPONSE_BYTES,
    )
    assert len(payload["padding"]) == MAX_DISCORD_OAUTH_RESPONSE_BYTES + 1024


@pytest.mark.asyncio
async def test_discord_clients_request_identity_encoding():
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.path == "/api/oauth2/token":
            return httpx.Response(200, json={
                "access_token": "identity-access", "refresh_token": "identity-refresh",
                "expires_in": 3600,
            })
        if request.url.path == "/api/users/@me":
            return httpx.Response(200, json={"id": "123456789", "username": "identity-user"})
        return httpx.Response(404)

    app = create_app(
        oauth_client_id="client-id", oauth_client_secret="client-secret",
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
            state = parse_qs(urlsplit(login.headers["location"]).query)["state"][0]
            callback = await client.get(
                "/auth/discord/callback", params={"code": "one-time-code", "state": state},
                follow_redirects=False,
            )
            assert callback.headers["location"] == "/"

    assert requests
    assert all(request.headers["Accept-Encoding"] == "identity" for request in requests)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (None, "5"),
        ("", "5"),
        ("invalid", "5"),
        ("NaN", "5"),
        ("inf", "5"),
        ("-1", "5"),
        ("0", "1"),
        ("0.2", "1"),
        ("1.2", "2"),
        ("60", "60"),
        ("999999", "60"),
    ],
)
def test_discord_retry_after_is_finite_rounded_and_capped(value, expected):
    assert _safe_discord_retry_after(value) == expected


@pytest.mark.asyncio
async def test_bounded_discord_json_reader_rejects_oversized_content_length_without_reading_body():
    class UnreadableBodyStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            raise AssertionError("An oversized declared body must be rejected before reading.")
            yield b""

        async def aclose(self) -> None:
            return None

    response = httpx.Response(
        200,
        headers={"Content-Length": str(MAX_DISCORD_OAUTH_RESPONSE_BYTES + 1)},
        stream=UnreadableBodyStream(),
        request=httpx.Request("GET", "https://discord.com/api/oauth2/token"),
    )
    with pytest.raises(ValueError, match="size limit"):
        await _read_bounded_discord_json(response)


@pytest.mark.parametrize(
    "content_length",
    ["", "+12", "-1", "1, 1", "1.0", b"\xff", "9" * 21],
)
@pytest.mark.asyncio
async def test_bounded_discord_json_reader_rejects_malformed_content_length_before_reading(content_length):
    class UnreadableBodyStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            raise AssertionError("Malformed Content-Length must be rejected before reading.")
            yield b""

        async def aclose(self) -> None:
            return None

    response = httpx.Response(
        200,
        headers={"Content-Length": content_length},
        stream=UnreadableBodyStream(),
        request=httpx.Request("GET", "https://discord.com/api/oauth2/token"),
    )
    with pytest.raises(ValueError, match="Content-Length is invalid"):
        await _read_bounded_discord_json(response)


@pytest.mark.parametrize(
    "invalid_user_id",
    ["０", "0", "+123456789", "9223372036854775808", "12345678901234567890"],
)
@pytest.mark.asyncio
async def test_discord_oauth_rejects_user_ids_outside_postgres_bigint_before_session_creation(invalid_user_id):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/oauth2/token":
            return httpx.Response(200, json={
                "access_token": "invalid-id-access",
                "refresh_token": "invalid-id-refresh",
                "expires_in": 3600,
            })
        if request.url.path == "/api/users/@me":
            return httpx.Response(200, json={"id": invalid_user_id, "username": "invalid-id"})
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
            transport=httpx.ASGITransport(app=app),
            base_url="https://dashboard.example.com",
        ) as client:
            login = await client.get("/auth/discord/login", follow_redirects=False)
            callback = await client.get(
                "/auth/discord/callback",
                params={"code": "invalid-id-code", "state": login.cookies["calypsa_oauth_state"]},
                follow_redirects=False,
            )

        assert callback.status_code == 303
        assert callback.headers["location"] == "/?auth_error=oauth_failed"
        assert app.state.dashboard_session_store.rows == {}


@pytest.mark.parametrize(
    "channel_id",
    ["１２３", "١٢٣", "+123", "0", "9223372036854775808", "12345678901234567890"],
)
def test_dashboard_security_channel_ids_require_positive_ascii_snowflakes(channel_id):
    from pydantic import ValidationError
    from calypsa.api import SecuritySettingsUpdate

    with pytest.raises(ValidationError):
        SecuritySettingsUpdate(
            raid_enabled=False,
            raid_join_threshold=2,
            raid_window_seconds=5,
            anti_nuke_enabled=False,
            nuke_action_threshold=2,
            nuke_window_seconds=5,
            honeypot_channel_id=channel_id,
            alert_channel_id=None,
        )


def test_dashboard_security_channel_ids_accept_valid_ascii_snowflakes():
    from calypsa.api import SecuritySettingsUpdate

    payload = SecuritySettingsUpdate(
        raid_enabled=False,
        raid_join_threshold=2,
        raid_window_seconds=5,
        anti_nuke_enabled=False,
        nuke_action_threshold=2,
        nuke_window_seconds=5,
        honeypot_channel_id="123456789012345678",
        alert_channel_id=None,
    )
    assert payload.honeypot_channel_id == "123456789012345678"


@pytest.mark.parametrize(
    "path",
    [
        "/api/v1/guilds/777/moderation/cases?target_id=１２３",
        "/api/v1/guilds/777/moderation/cases/export?target_id=１２３",
        "/api/v1/guilds/777/audit?actor_id=١٢٣",
        "/api/v1/guilds/777/audit?target_id=١٢٣",
        "/api/v1/guilds/777/audit/export?actor_id=１２３",
        "/api/v1/guilds/777/audit/export?target_id=１２３",
    ],
)
@pytest.mark.asyncio
async def test_dashboard_snowflake_query_filters_reject_unicode_digits(path):
    app = create_app()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="https://dashboard.example.com",
    ) as client:
        response = await client.get(path)

    assert response.status_code == 422


@pytest.mark.parametrize(
    "invalid_expires_in",
    [0, -1, 31_536_001, True, 1.5],
)
@pytest.mark.asyncio
async def test_discord_oauth_rejects_invalid_token_lifetime_before_session_creation(invalid_expires_in):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/oauth2/token":
            return httpx.Response(200, json={
                "access_token": "invalid-lifetime-access",
                "refresh_token": "invalid-lifetime-refresh",
                "expires_in": invalid_expires_in,
            })
        if request.url.path == "/api/users/@me":
            return httpx.Response(200, json={"id": "123456789", "username": "invalid-lifetime"})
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
            transport=httpx.ASGITransport(app=app),
            base_url="https://dashboard.example.com",
        ) as client:
            login = await client.get("/auth/discord/login", follow_redirects=False)
            callback = await client.get(
                "/auth/discord/callback",
                params={"code": "invalid-lifetime-code", "state": login.cookies["calypsa_oauth_state"]},
                follow_redirects=False,
            )

        assert callback.status_code == 303
        assert callback.headers["location"] == "/?auth_error=oauth_failed"
        assert app.state.dashboard_session_store.rows == {}



@pytest.mark.asyncio
async def test_dashboard_guild_state_prunes_expired_entries_and_preserves_active_locks():
    now = 1_000.0
    active_lock = asyncio.Lock()
    await active_lock.acquire()
    cache = {
        "stale": (now - 121.0, []),
        "fresh": (now, []),
    }
    locks = {
        "stale": asyncio.Lock(),
        "orphan": asyncio.Lock(),
        "fresh": asyncio.Lock(),
        "active": active_lock,
    }
    rate_limits = {
        "expired": now - 1.0,
        "cooling-down": now + 15.0,
    }

    _prune_dashboard_guild_state(
        guild_cache=cache,
        guild_cache_locks=locks,
        guild_rate_limits=rate_limits,
        now=now,
    )

    assert set(cache) == {"fresh"}
    assert set(rate_limits) == {"cooling-down"}
    assert "stale" not in locks and "orphan" not in locks
    assert "fresh" in locks and "active" in locks
    active_lock.release()


def test_dashboard_guild_rate_limit_metadata_is_bounded():
    now = 500.0
    rate_limits = {
        f"session-{index}": now + index + 1.0
        for index in range(DASHBOARD_GUILD_RATE_LIMIT_MAX_ENTRIES + 1)
    }

    _prune_dashboard_guild_state(
        guild_cache={},
        guild_cache_locks={},
        guild_rate_limits=rate_limits,
        now=now,
    )

    assert len(rate_limits) == DASHBOARD_GUILD_RATE_LIMIT_MAX_ENTRIES
    assert "session-0" not in rate_limits
    assert "session-1" in rate_limits


@pytest.mark.asyncio
async def test_dashboard_guild_state_preserves_unlocked_lock_with_queued_waiter():
    lock = asyncio.Lock()
    await lock.acquire()
    waiter = asyncio.create_task(lock.acquire())
    await asyncio.sleep(0)

    assert lock.locked()
    assert getattr(lock, "_waiters", None)

    lock.release()
    # release() wakes the waiter but it has not resumed yet, so locked() is
    # false while the lock still has a queued waiter that must keep this object.
    assert not lock.locked()

    locks = {"pending": lock}
    _prune_dashboard_guild_state(
        guild_cache={},
        guild_cache_locks=locks,
        guild_rate_limits={},
        now=1_000.0,
    )

    assert locks.get("pending") is lock
    await waiter
    lock.release()



@pytest.mark.asyncio
async def test_dashboard_audit_operations_preserves_nested_reliability_statistics_contract(monkeypatch):
    from calypsa.audit_logging import AuditLogService

    # This exact dictionary is the shared API/UI contract; update it alongside
    # AuditStatistics and the Dashboard fixture if the response intentionally evolves.
    expected_stats = {
        "statuses": {"pending": 2, "processing": 1, "failed": 3, "delivered": 4},
        "failures": {"forbidden": 2, "rate_limited": 1},
        "attempts": {"failed": 3, "retry_scheduled": 2},
        "total": 10,
        "failure_rate_percent": 30.0,
        "pending_age_seconds": 95,
        "processing_age_seconds": 145,
        "alerts": ["terminal_failures", "pending_backlog", "stalled_processing"],
    }
    from datetime import datetime, timezone
    created_at = datetime(2027, 1, 1, 9, 0, tzinfo=timezone.utc)
    failed_row = SimpleNamespace(
        id=17, channel_id=123, status="failed", attempts=3,
        last_failure_category="internal_key_leak", created_at=created_at,
        available_at=created_at, payload={"private": "must-not-leak"},
    )
    calls = []

    async def notification_statistics(_service, guild_id):
        calls.append(("statistics", guild_id))
        return expected_stats

    async def failed_notifications(_service, guild_id, limit=10):
        assert limit == 25
        calls.append(("failed", guild_id, limit))
        return [failed_row]

    monkeypatch.setattr(AuditLogService, "notification_statistics", notification_statistics)
    monkeypatch.setattr(AuditLogService, "failed_notifications", failed_notifications)

    attempt = SimpleNamespace(
        attempt_number=3, outcome="retry_scheduled", failure_category="rate_limited",
        retry_delay_seconds=12.5, started_at=created_at, finished_at=created_at,
        exception_text="private exception must not leak",
    )
    mapping_attempt = {
        "attempt_number": 2, "outcome": "failed", "failure_category": "internal_key_leak",
        "retry_delay_seconds": None, "started_at": created_at, "finished_at": None,
        "exception_text": "mapping exception must not leak",
    }

    async def notification_diagnostics(_service, guild_id, outbox_id):
        calls.append(("diagnostics", guild_id, outbox_id))
        if guild_id != 777 or outbox_id not in {17, 19}:
            return None
        return {
            "outbox_id": outbox_id, "channel_id": 123,
            "status": "failed" if outbox_id == 17 else "delivered", "attempts": 3,
            "failure_category": "forbidden", "created_at": created_at,
            "available_at": created_at, "delivered_at": None,
            "history": [attempt, mapping_attempt],
            "payload": {"private": "must-not-leak"},
        }

    monkeypatch.setattr(AuditLogService, "notification_diagnostics", notification_diagnostics)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/oauth2/token":
            return httpx.Response(200, json={
                "access_token": "audit-operations-access",
                "refresh_token": "audit-operations-refresh",
                "expires_in": 3600,
            })
        if request.url.path == "/api/users/@me":
            return httpx.Response(200, json={"id": "123456789", "username": "audit-operations-owner"})
        if request.url.path == "/api/users/@me/guilds":
            return httpx.Response(200, json=[
                {"id": "777", "name": "Audit Guild", "owner": True, "permissions": "0"},
                # Discord Manage Server bit 32 does not grant Calypsa's logs.view RBAC permission.
                {"id": "778", "name": "No Audit Access", "owner": False, "permissions": "32"},
            ])
        return httpx.Response(404)

    databases: list[FakeDatabase] = []

    def database_factory(url: str) -> FakeDatabase:
        database = FakeDatabase(url)
        databases.append(database)
        return database

    app = create_app(
        oauth_client_id="client-id",
        oauth_client_secret="client-secret",
        oauth_redirect_uri="https://dashboard.example.com/auth/discord/callback",
        session_secret="test-session-secret-with-enough-entropy",
        oauth_transport=httpx.MockTransport(handler),
        database_url="postgresql://localhost/calypsa",
        database_factory=database_factory,
        session_store_factory=FakeSessionStore,
    )
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="https://dashboard.example.com",
        ) as client:
            login = await client.get("/auth/discord/login", follow_redirects=False)
            await client.get(
                "/auth/discord/callback",
                params={"code": "audit-operations-code", "state": login.cookies["calypsa_oauth_state"]},
                follow_redirects=False,
            )
            response = await client.get("/api/v1/guilds/777/audit/operations")
            denied = await client.get("/api/v1/guilds/778/audit/operations")
            detail_response = await client.get("/api/v1/guilds/777/audit/notifications/17/diagnostics")
            missing_detail = await client.get("/api/v1/guilds/777/audit/notifications/18/diagnostics")
            delivered_detail = await client.get("/api/v1/guilds/777/audit/notifications/19/diagnostics")
            denied_detail = await client.get("/api/v1/guilds/778/audit/notifications/17/diagnostics")

    assert response.status_code == 200
    payload = response.json()
    assert payload["stats"] == expected_stats
    assert payload["failed"] == [{
        "id": 17, "channel_id": "123", "status": "failed", "attempts": 3,
        "failure": "other", "created_at": created_at.isoformat(),
        "available_at": created_at.isoformat(),
    }]
    assert "must-not-leak" not in response.text
    assert payload["settings"] == {
        "log_channel_id": None,
        "enabled": False,
        "retention_days": 365,
        "reliability_alerts_enabled": False,
        "reliability_cooldown_seconds": 900,
        "reliability_reservation": {
            "state": "not reserved", "age_seconds": None, "lease_seconds": 180,
        },
    }
    assert denied.status_code == 403
    assert detail_response.status_code == 200
    assert detail_response.json() == {
        "outbox_id": 17, "channel_id": "123", "status": "failed", "attempts": 3,
        "failure_category": "forbidden", "created_at": created_at.isoformat(),
        "available_at": created_at.isoformat(), "delivered_at": None,
        "history": [{
            "attempt_number": 3, "outcome": "retry_scheduled",
            "failure_category": "rate_limited", "retry_delay_seconds": 12.5,
            "started_at": created_at.isoformat(), "finished_at": created_at.isoformat(),
        }, {
            "attempt_number": 2, "outcome": "failed",
            "failure_category": "other", "retry_delay_seconds": None,
            "started_at": created_at.isoformat(), "finished_at": None,
        }],
    }
    assert "must-not-leak" not in detail_response.text
    assert "mapping exception must not leak" not in detail_response.text
    assert "payload" not in detail_response.json()
    assert "private exception must not leak" not in detail_response.text
    assert missing_detail.status_code == 404
    assert delivered_detail.status_code == 404
    assert denied_detail.status_code == 403
    assert calls == [
        ("statistics", 777), ("failed", 777, 25),
        ("diagnostics", 777, 17), ("diagnostics", 777, 18),
        ("diagnostics", 777, 19),
    ]
