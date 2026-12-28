from __future__ import annotations

from datetime import UTC, datetime, timedelta
import json
from urllib.parse import parse_qsl
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from itsdangerous import URLSafeTimedSerializer

from calypsa.api import LINKED_ROLE_STATE_COOKIE, create_app
from calypsa.linked_roles import discord_account_age_days, linked_role_metadata


SECRET = "linked-role-test-session-secret-with-entropy"
CLIENT_ID = "123456789012345678"


def snowflake_for_age(days: int, *, now: datetime | None = None) -> str:
    current = datetime.now(UTC) if now is None else now
    created_ms = int((current - timedelta(days=days)).timestamp() * 1000)
    discord_epoch_ms = 1_420_070_400_000
    return str((created_ms - discord_epoch_ms) << 22)


def test_linked_role_account_age_uses_discord_snowflake_and_string_metadata():
    now = datetime(2026, 12, 24, tzinfo=UTC)
    user_id = snowflake_for_age(42, now=now)
    assert discord_account_age_days(user_id, now=now) == 42
    assert linked_role_metadata(42) == {"account_age_days": "42"}
    for invalid in (None, True, "１２３", "0", "-1", "x", str(1 << 64)):
        with pytest.raises(ValueError):
            discord_account_age_days(invalid, now=now)
    with pytest.raises(ValueError):
        discord_account_age_days(user_id, now=datetime(2026, 12, 24))


def test_linked_role_metadata_rejects_invalid_age_values():
    for invalid in (True, -1, "1", 1.5):
        with pytest.raises(ValueError):
            linked_role_metadata(invalid)


@pytest.mark.asyncio
async def test_linked_roles_registers_schema_and_uses_confidential_oauth_without_pkce():
    requests: list[httpx.Request] = []
    user_id = snowflake_for_age(30)

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.method == "PUT" and request.url.path == f"/api/applications/{CLIENT_ID}/role-connections/metadata":
            assert request.headers["Authorization"] == "Bot bot-token"
            schema = request.read()
            schema_data = json.loads(schema)
            assert schema_data == [{
                "type": 2,
                "key": "account_age_days",
                "name": "Discord Account Age",
                "description": "Number of days since this Discord account was created.",
            }]
            return httpx.Response(200, json=[{"key": "account_age_days"}])
        if request.method == "POST" and request.url.path == "/api/oauth2/token":
            form = dict(parse_qsl(request.content.decode()))
            assert form["client_id"] == CLIENT_ID
            assert form["client_secret"] == "client-secret"
            assert form["redirect_uri"] == "https://dashboard.example.com/auth/linked-role/callback"
            assert "code_verifier" not in form
            return httpx.Response(200, json={
                "access_token": "linked-role-access-token",
                "scope": "identify role_connections.write",
                "token_type": "Bearer",
                "expires_in": 600,
            })
        if request.method == "GET" and request.url.path == "/api/users/@me":
            assert request.headers["Authorization"] == "Bearer linked-role-access-token"
            return httpx.Response(200, json={"id": user_id, "username": "linked-user"})
        if request.method == "PUT" and request.url.path == f"/api/users/@me/applications/{CLIENT_ID}/role-connection":
            assert request.headers["Authorization"] == "Bearer linked-role-access-token"
            body = json.loads(request.content)
            assert body["platform_name"] == "Calypsa"
            assert body["platform_username"] == "linked-user"
            assert body["metadata"]["account_age_days"] == "30"
            return httpx.Response(200, json=body)
        return httpx.Response(404)

    app = create_app(
        oauth_client_id=CLIENT_ID,
        oauth_client_secret="client-secret",
        oauth_redirect_uri="https://dashboard.example.com/auth/discord/callback",
        session_secret=SECRET,
        linked_role_redirect_uri="https://dashboard.example.com/auth/linked-role/callback",
        discord_bot_token="bot-token",
        discord_api_base_url="https://discord.test/api",
        oauth_transport=httpx.MockTransport(handler),
    )
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="https://dashboard.example.com",
        ) as client:
            start = await client.get("/auth/linked-role", follow_redirects=False)
            assert start.status_code == 302
            query = parse_qs(urlsplit(start.headers["location"]).query)
            assert query["scope"] == ["identify role_connections.write"]
            assert query["redirect_uri"] == ["https://dashboard.example.com/auth/linked-role/callback"]
            assert "code_challenge" not in query
            assert "code_challenge_method" not in query
            state = query["state"][0]
            assert LINKED_ROLE_STATE_COOKIE in start.cookies
            signed_cookie = start.cookies[LINKED_ROLE_STATE_COOKIE]
            state_payload = URLSafeTimedSerializer(
                SECRET, salt="calypsa-linked-role-state",
            ).loads(signed_cookie, max_age=600)
            assert state_payload["state"] == state
            set_cookie = start.headers["set-cookie"].lower()
            assert "httponly" in set_cookie and "secure" in set_cookie and "samesite=lax" in set_cookie
            assert "path=/auth/linked-role" in set_cookie

            callback = await client.get(
                "/auth/linked-role/callback",
                params={"code": "one-time-code", "state": state, "iss": "https://discord.com"},
            )
            assert callback.status_code == 200
            assert "now linked to Calypsa" in callback.text
            assert "access-token" not in callback.text
            assert LINKED_ROLE_STATE_COOKIE in callback.headers["set-cookie"]
    assert [r.url.path for r in requests] == [
        f"/api/applications/{CLIENT_ID}/role-connections/metadata",
        "/api/oauth2/token",
        "/api/users/@me",
        f"/api/users/@me/applications/{CLIENT_ID}/role-connection",
    ]


@pytest.mark.asyncio
async def test_linked_roles_rejects_state_mismatch_before_token_exchange():
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.path.endswith("/role-connections/metadata"):
            return httpx.Response(200, json=[])
        return httpx.Response(500)

    app = create_app(
        oauth_client_id=CLIENT_ID,
        oauth_client_secret="client-secret",
        oauth_redirect_uri="https://dashboard.example.com/auth/discord/callback",
        linked_role_redirect_uri="https://dashboard.example.com/auth/linked-role/callback",
        session_secret=SECRET,
        discord_bot_token="bot-token",
        discord_api_base_url="https://discord.test/api",
        oauth_transport=httpx.MockTransport(handler),
    )
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="https://dashboard.example.com",
        ) as client:
            await client.get("/auth/linked-role", follow_redirects=False)
            callback = await client.get(
                "/auth/linked-role/callback",
                params={"code": "code", "state": "attacker-state", "iss": "https://discord.com"},
                follow_redirects=False,
            )
            assert callback.status_code == 400
            assert "could not be verified" in callback.text
    assert [request.url.path for request in requests] == [
        f"/api/applications/{CLIENT_ID}/role-connections/metadata",
    ]


@pytest.mark.asyncio
async def test_linked_roles_requires_metadata_registration_bot_token():
    app = create_app(
        oauth_client_id=CLIENT_ID,
        oauth_client_secret="client-secret",
        oauth_redirect_uri="https://dashboard.example.com/auth/discord/callback",
        linked_role_redirect_uri="https://dashboard.example.com/auth/linked-role/callback",
        session_secret=SECRET,
    )
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="https://dashboard.example.com",
        ) as client:
            response = await client.get("/auth/linked-role")
    assert response.status_code == 503
    assert response.json()["detail"] == "Linked Roles metadata registration is unavailable."


@pytest.mark.asyncio
async def test_linked_roles_rejects_missing_granted_scope_without_role_update():
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.path.endswith("/role-connections/metadata"):
            return httpx.Response(200, json=[])
        if request.url.path.endswith("/oauth2/token"):
            return httpx.Response(200, json={
                "access_token": "token",
                "scope": "identify",
                "token_type": "Bearer",
            })
        return httpx.Response(500)

    app = create_app(
        oauth_client_id=CLIENT_ID,
        oauth_client_secret="client-secret",
        oauth_redirect_uri="https://dashboard.example.com/auth/discord/callback",
        linked_role_redirect_uri="https://dashboard.example.com/auth/linked-role/callback",
        session_secret=SECRET,
        discord_bot_token="bot-token",
        discord_api_base_url="https://discord.test/api",
        oauth_transport=httpx.MockTransport(handler),
    )
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="https://dashboard.example.com",
        ) as client:
            start = await client.get("/auth/linked-role", follow_redirects=False)
            state = parse_qs(urlsplit(start.headers["location"]).query)["state"][0]
            callback = await client.get(
                "/auth/linked-role/callback", params={"code": "code", "state": state, "iss": "https://discord.com"},
            )
            assert callback.status_code == 503
            assert "could not complete verification" in callback.text
    assert [r.url.path for r in requests] == [
        f"/api/applications/{CLIENT_ID}/role-connections/metadata",
        "/api/oauth2/token",
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("issuer", [None, "https://attacker.example"])
async def test_linked_roles_rejects_missing_or_untrusted_issuer_before_token_exchange(
    issuer: str | None,
):
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.path.endswith("/role-connections/metadata"):
            return httpx.Response(200, json=[])
        return httpx.Response(500)

    app = create_app(
        oauth_client_id=CLIENT_ID,
        oauth_client_secret="client-secret",
        oauth_redirect_uri="https://dashboard.example.com/auth/discord/callback",
        linked_role_redirect_uri="https://dashboard.example.com/auth/linked-role/callback",
        session_secret=SECRET,
        discord_bot_token="bot-token",
        discord_api_base_url="https://discord.test/api",
        oauth_transport=httpx.MockTransport(handler),
    )
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="https://dashboard.example.com",
        ) as client:
            start = await client.get("/auth/linked-role", follow_redirects=False)
            state = parse_qs(urlsplit(start.headers["location"]).query)["state"][0]
            params = {"code": "authorization-code", "state": state}
            if issuer is not None:
                params["iss"] = issuer
            callback = await client.get("/auth/linked-role/callback", params=params)
            assert callback.status_code == 400
            assert "could not be verified" in callback.text
    assert [request.url.path for request in requests] == [
        f"/api/applications/{CLIENT_ID}/role-connections/metadata",
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("authorization_code", ["bad code", "mauvais-é", ""])
async def test_linked_roles_rejects_malformed_authorization_code_before_token_exchange(
    authorization_code: str,
):
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.path.endswith("/role-connections/metadata"):
            return httpx.Response(200, json=[])
        return httpx.Response(500)

    app = create_app(
        oauth_client_id=CLIENT_ID,
        oauth_client_secret="client-secret",
        oauth_redirect_uri="https://dashboard.example.com/auth/discord/callback",
        linked_role_redirect_uri="https://dashboard.example.com/auth/linked-role/callback",
        session_secret=SECRET,
        discord_bot_token="bot-token",
        discord_api_base_url="https://discord.test/api",
        oauth_transport=httpx.MockTransport(handler),
    )
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="https://dashboard.example.com",
        ) as client:
            start = await client.get("/auth/linked-role", follow_redirects=False)
            state = parse_qs(urlsplit(start.headers["location"]).query)["state"][0]
            callback = await client.get(
                "/auth/linked-role/callback",
                params={
                    "code": authorization_code,
                    "state": state,
                    "iss": "https://discord.com",
                },
            )
            assert callback.status_code == 400
            assert "valid authorization code" in callback.text
    assert [request.url.path for request in requests] == [
        f"/api/applications/{CLIENT_ID}/role-connections/metadata",
    ]


@pytest.mark.asyncio
async def test_linked_roles_provider_denial_clears_state_without_token_exchange():
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.method == "PUT" and request.url.path.endswith("/role-connections/metadata"):
            return httpx.Response(200, json=[])
        return httpx.Response(500)

    app = create_app(
        oauth_client_id=CLIENT_ID,
        oauth_client_secret="client-secret",
        oauth_redirect_uri="https://dashboard.example.com/auth/discord/callback",
        linked_role_redirect_uri="https://dashboard.example.com/auth/linked-role/callback",
        session_secret=SECRET,
        discord_bot_token="bot-token",
        discord_api_base_url="https://discord.test/api",
        oauth_transport=httpx.MockTransport(handler),
    )
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="https://dashboard.example.com",
        ) as client:
            start = await client.get("/auth/linked-role", follow_redirects=False)
            state = parse_qs(urlsplit(start.headers["location"]).query)["state"][0]
            callback = await client.get(
                "/auth/linked-role/callback",
                params={"error": "access_denied", "state": state, "iss": "https://discord.com"},
            )
            assert callback.status_code == 400
            assert "Verification was cancelled" in callback.text
            clear_cookie = callback.headers["set-cookie"].lower()
            assert LINKED_ROLE_STATE_COOKIE in clear_cookie
            assert "max-age=0" in clear_cookie
            assert "path=/auth/linked-role" in clear_cookie
            replay = await client.get(
                "/auth/linked-role/callback",
                params={"code": "replay-code", "state": state, "iss": "https://discord.com"},
            )
            assert replay.status_code == 400
            assert "could not be verified" in replay.text
    assert [request.url.path for request in requests] == [
        f"/api/applications/{CLIENT_ID}/role-connections/metadata",
    ]


@pytest.mark.asyncio
async def test_linked_roles_duplicate_issuer_is_rejected_and_clears_state_cookie():
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.path.endswith("/role-connections/metadata"):
            return httpx.Response(200, json=[])
        return httpx.Response(500)

    app = create_app(
        oauth_client_id=CLIENT_ID,
        oauth_client_secret="client-secret",
        oauth_redirect_uri="https://dashboard.example.com/auth/discord/callback",
        linked_role_redirect_uri="https://dashboard.example.com/auth/linked-role/callback",
        session_secret=SECRET,
        discord_bot_token="bot-token",
        discord_api_base_url="https://discord.test/api",
        oauth_transport=httpx.MockTransport(handler),
    )
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="https://dashboard.example.com",
        ) as client:
            start = await client.get("/auth/linked-role", follow_redirects=False)
            state = parse_qs(urlsplit(start.headers["location"]).query)["state"][0]
            callback = await client.get(
                "/auth/linked-role/callback"
                f"?code=not-exchanged&state={state}&iss=https%3A%2F%2Fdiscord.com"
                "&iss=https%3A%2F%2Fattacker.example",
                follow_redirects=False,
            )
            assert callback.status_code == 303
            assert callback.headers["location"] == "/?auth_error=invalid_state"
            clear_cookie = callback.headers["set-cookie"].lower()
            assert LINKED_ROLE_STATE_COOKIE in clear_cookie
            assert "max-age=0" in clear_cookie
            assert "path=/auth/linked-role" in clear_cookie
    assert [request.url.path for request in requests] == [
        f"/api/applications/{CLIENT_ID}/role-connections/metadata",
    ]


@pytest.mark.asyncio
async def test_linked_roles_metadata_schema_registration_is_idempotent_and_redirect_is_derived():
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.method == "PUT" and request.url.path.endswith("/role-connections/metadata"):
            return httpx.Response(200, json=[])
        return httpx.Response(500)

    app = create_app(
        oauth_client_id=CLIENT_ID,
        oauth_client_secret="client-secret",
        oauth_redirect_uri="https://dashboard.example.com/auth/discord/callback",
        session_secret=SECRET,
        discord_bot_token="bot-token",
        discord_api_base_url="https://discord.test/api",
        oauth_transport=httpx.MockTransport(handler),
    )
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="https://dashboard.example.com",
        ) as client:
            first = await client.get("/auth/linked-role", follow_redirects=False)
            second = await client.get("/auth/linked-role", follow_redirects=False)
            expected_redirect = "https://dashboard.example.com/auth/linked-role/callback"
            assert parse_qs(urlsplit(first.headers["location"]).query)["redirect_uri"] == [expected_redirect]
            assert parse_qs(urlsplit(second.headers["location"]).query)["redirect_uri"] == [expected_redirect]
    schema_requests = [
        request for request in requests
        if request.method == "PUT" and request.url.path.endswith("/role-connections/metadata")
    ]
    assert len(schema_requests) == 1
