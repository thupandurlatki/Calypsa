from datetime import UTC, datetime
from pathlib import Path
import re
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from calypsa.dashboard_operations import (
    CaseNotePayload,
    MassbanRequestPayload,
    ScheduleMessagePayload,
    ScheduleResolvePayload,
    _serialize_job,
)


def test_schedule_message_payload_requires_string_snowflake_and_timezone_value():
    payload = ScheduleMessagePayload.model_validate({
        "channel_id": "123456789012345678",
        "content": "Announcement",
        "run_at": "2026-12-25T10:00:00+07:00",
        "requires_approval": False,
    })
    assert payload.channel_id == "123456789012345678"

    with pytest.raises(ValidationError):
        ScheduleMessagePayload.model_validate({
            "channel_id": 123456789012345678,
            "content": "Announcement",
            "run_at": "2026-12-25T10:00:00+07:00",
        })


def test_schedule_message_payload_rejects_untrusted_extra_fields():
    with pytest.raises(ValidationError):
        ScheduleMessagePayload.model_validate({
            "channel_id": "123",
            "content": "Announcement",
            "run_at": "2026-12-25T10:00:00+07:00",
            "handler": "arbitrary_python",
        })


def test_scheduled_job_serialization_only_exposes_a_bounded_content_preview():
    now = datetime(2026, 12, 24, 10, tzinfo=UTC)
    job = SimpleNamespace(
        id=42,
        job_type="send_message",
        status="queued",
        run_at=now,
        created_at=now,
        updated_at=now,
        created_by=123,
        reviewed_by=None,
        review_note=None,
        attempts=0,
        max_attempts=5,
        last_error=None,
        payload={
            "channel_id": 999,
            "content": "x" * 300,
            "private_internal_value": "must not be returned",
        },
        delivered_message_id=None,
        delivery_resolution=None,
    )

    result = _serialize_job(job)
    assert result["id"] == 42
    assert result["channel_id"] == "999"
    assert result["content_preview"] == "x" * 160
    assert "payload" not in result
    assert "private_internal_value" not in result


def test_schedule_delivery_resolution_rejects_implicit_string_coercion():
    with pytest.raises(ValidationError):
        ScheduleResolvePayload.model_validate({
            "action": "retry",
            "confirmation": "I_ACCEPT_DUPLICATE_RISK",
            "note": 12,
        })


def test_lockdown_slash_description_stays_within_discord_limit():
    source = Path(__file__).parents[1] / "src" / "calypsa" / "bot.py"
    match = re.search(
        r'name="lockdown",\s*description="([^"]+)"',
        source.read_text(encoding="utf-8"),
    )
    assert match is not None
    assert len(match.group(1)) <= 100


def test_massban_request_payload_is_strict_and_forbids_unreviewed_execution_flags():
    payload = MassbanRequestPayload.model_validate({
        "target_user_ids": ["123456789012345678", "234567890123456789"],
        "reason": "Coordinated raid accounts",
        "confirmation": "REQUEST MASSBAN",
    })
    assert payload.target_user_ids == ["123456789012345678", "234567890123456789"]

    with pytest.raises(ValidationError):
        MassbanRequestPayload.model_validate({
            "target_user_ids": [123456789012345678],
            "reason": "Coordinated raid accounts",
            "confirmation": "REQUEST MASSBAN",
        })

    with pytest.raises(ValidationError):
        MassbanRequestPayload.model_validate({
            "target_user_ids": ["123"],
            "reason": "Coordinated raid accounts",
            "confirmation": "REQUEST MASSBAN",
            "execute_without_approval": True,
        })


@pytest.mark.asyncio
async def test_scheduled_worker_hands_massban_to_live_executor(monkeypatch):
    from calypsa import scheduled_worker
    from calypsa.scheduled_worker import ScheduledJobWorker

    guild = SimpleNamespace(id=10)
    reviewer = SimpleNamespace(id=22, guild=guild)
    guild.get_member = lambda user_id: reviewer if user_id == reviewer.id else None
    bot = SimpleNamespace(get_guild=lambda guild_id: guild if guild_id == guild.id else None)
    database = object()
    captured = {}

    async def fake_execute(received_database, *, guild, reviewer, request_id):
        captured.update({
            "database": received_database,
            "guild": guild,
            "reviewer": reviewer,
            "request_id": request_id,
        })
        return ("completed", [{"status": "completed"}])

    monkeypatch.setattr(scheduled_worker, "execute_approved_massban", fake_execute)
    worker = ScheduledJobWorker(bot, database)
    assert "massban_execute" in worker.handlers

    await worker._execute_approved_massban(
        10, {"request_id": 81, "reviewer_id": 22}, 99,
    )

    assert captured == {
        "database": database,
        "guild": guild,
        "reviewer": reviewer,
        "request_id": 81,
    }


@pytest.mark.asyncio
async def test_scheduled_worker_rejects_malformed_massban_execution_payload():
    from calypsa.scheduled_worker import ScheduledJobWorker
    from calypsa.scheduler import SchedulerError

    worker = ScheduledJobWorker(SimpleNamespace(), object())
    with pytest.raises(SchedulerError, match="payload is invalid"):
        await worker._execute_approved_massban(
            10, {"request_id": True, "reviewer_id": 22}, 99,
        )


def test_case_note_payload_rejects_untrusted_extra_fields():
    valid = CaseNotePayload.model_validate({"note": "Reviewed the appeal."})
    assert valid.note == "Reviewed the appeal."

    with pytest.raises(ValidationError):
        CaseNotePayload.model_validate({
            "note": "Reviewed the appeal.",
            "public_reason": True,
        })


def test_dashboard_massban_bypass_queues_bot_execution_only_with_all_permissions(monkeypatch):
    from contextlib import asynccontextmanager
    from datetime import datetime
    from types import SimpleNamespace

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from calypsa.dashboard_operations import register_dashboard_operations_routes
    from calypsa.massban_approvals import MassbanApprovalService
    from calypsa.scheduler import SchedulerService

    captured = {}

    class Session:
        @asynccontextmanager
        async def begin(self):
            yield self

    class Database:
        @asynccontextmanager
        async def session(self):
            yield Session()

    async def create_request(self, **kwargs):
        captured["create"] = kwargs
        bypass = kwargs.get("bypass_approval_by") is not None
        return SimpleNamespace(
            id=81, status="approved" if bypass else "pending_approval",
            expires_at=datetime(2026, 12, 31, tzinfo=UTC),
        )

    async def enqueue(self, **kwargs):
        captured["job"] = kwargs
        return SimpleNamespace(id=91)

    monkeypatch.setattr(MassbanApprovalService, "_create_request_unchecked", create_request)
    monkeypatch.setattr(SchedulerService, "enqueue", enqueue)

    def make_client(permissions):
        async def access(_request, _guild_id, requested):
            captured["requested"] = requested
            return Database(), 42, {}, permissions

        app = FastAPI()
        register_dashboard_operations_routes(app, access)
        return TestClient(app)

    payload = {
        "target_user_ids": ["123456789012345678"],
        "reason": "Confirmed raid",
        "confirmation": "EXECUTE MASSBAN",
    }
    all_permissions = {
        "moderation.massban": True,
        "moderation.massban.bypass_approval": True,
        "moderation.ban": True,
    }
    with make_client(all_permissions) as client:
        response = client.post("/api/v1/guilds/100/massban-requests", json=payload)
    assert response.status_code == 201
    assert response.json()["status"] == "approved"
    assert response.json()["execution_job_id"] == 91
    assert captured["create"]["bypass_approval_by"] == 42
    assert captured["job"]["job_type"] == "massban_execute"
    assert captured["job"]["payload"] == {"request_id": 81, "reviewer_id": 42}
    assert captured["job"]["idempotency_key"] == "dashboard-massban-81"
    assert set(captured["requested"]) == set(all_permissions)

    captured.clear()
    normal_permissions = {
        "moderation.massban": True,
        "moderation.massban.bypass_approval": False,
        "moderation.ban": False,
    }
    with make_client(normal_permissions) as client:
        response = client.post(
            "/api/v1/guilds/100/massban-requests",
            json={**payload, "confirmation": "REQUEST MASSBAN"},
        )
    assert response.status_code == 201
    assert response.json()["status"] == "pending_approval"
    assert response.json()["execution_job_id"] is None
    assert captured["create"]["bypass_approval_by"] is None
    assert "job" not in captured

    for missing_permission in (
        "moderation.massban",
        "moderation.massban.bypass_approval",
        "moderation.ban",
    ):
        captured.clear()
        permissions = dict(all_permissions)
        permissions[missing_permission] = False
        with make_client(permissions) as client:
            response = client.post("/api/v1/guilds/100/massban-requests", json=payload)
        assert response.status_code == 403
        assert missing_permission in response.json()["detail"]
        assert "create" not in captured
        assert "job" not in captured


def test_dashboard_moderation_action_queues_one_durable_job_with_action_permission(monkeypatch):
    from contextlib import asynccontextmanager
    from datetime import datetime
    from types import SimpleNamespace

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from calypsa.dashboard_operations import register_dashboard_operations_routes
    from calypsa.scheduler import SchedulerService

    captured = {}

    class Session:
        @asynccontextmanager
        async def begin(self):
            yield self

    class Database:
        @asynccontextmanager
        async def session(self):
            yield Session()

    async def enqueue(self, **kwargs):
        captured.update(kwargs)
        return SimpleNamespace(id=88, status="queued")

    monkeypatch.setattr(SchedulerService, "enqueue", enqueue)

    async def access(_request, guild_id, requested):
        assert guild_id == 100
        assert requested == ("moderation.warn",)
        return Database(), 42, {}, {"moderation.warn": True}

    app = FastAPI()
    register_dashboard_operations_routes(app, access)
    payload = {
        "target_user_id": "123456789012345678",
        "action": "warn",
        "reason": "Repeated spam",
        "confirmation": "EXECUTE MODERATION",
        "duration_seconds": None,
    }
    with TestClient(app) as client:
        response = client.post("/api/v1/guilds/100/moderation/actions", json=payload)

    assert response.status_code == 202
    assert response.json() == {
        "job_id": 88, "status": "queued", "action": "warn",
        "target_user_id": "123456789012345678", "queued": True,
    }
    assert captured["guild_id"] == 100
    assert captured["job_type"] == "moderation_action"
    assert captured["payload"] == {
        "actor_id": 42, "target_user_id": 123456789012345678,
        "action": "warn", "reason": "Repeated spam", "duration_seconds": None,
    }
    assert captured["created_by"] == 42
    assert captured["max_attempts"] == 1
    assert isinstance(captured["run_at"], datetime)
    assert captured["run_at"].tzinfo is not None and captured["run_at"].utcoffset() is not None


def test_dashboard_moderation_action_denies_before_database_access(monkeypatch):
    from contextlib import asynccontextmanager

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from calypsa.dashboard_operations import register_dashboard_operations_routes

    class Database:
        @asynccontextmanager
        async def session(self):
            raise AssertionError("unauthorized moderation action must not open a database session")
            yield None

    async def access(_request, guild_id, requested):
        assert requested == ("moderation.ban",)
        return Database(), 42, {}, {}

    app = FastAPI()
    register_dashboard_operations_routes(app, access)
    with TestClient(app) as client:
        response = client.post("/api/v1/guilds/100/moderation/actions", json={
            "target_user_id": "123456789012345678", "action": "ban",
            "reason": "Confirmed abuse", "confirmation": "EXECUTE MODERATION",
        })
    assert response.status_code == 403
    assert "moderation.ban" in response.json()["detail"]


def test_dashboard_moderation_action_rejects_invalid_payloads_without_enqueue(monkeypatch):
    from contextlib import asynccontextmanager
    from types import SimpleNamespace

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from calypsa.dashboard_operations import register_dashboard_operations_routes
    from calypsa.scheduler import SchedulerService

    calls = []

    class Session:
        @asynccontextmanager
        async def begin(self):
            yield self

    class Database:
        @asynccontextmanager
        async def session(self):
            yield Session()

    async def enqueue(self, **kwargs):
        calls.append(kwargs)
        return SimpleNamespace(id=1, status="queued")

    monkeypatch.setattr(SchedulerService, "enqueue", enqueue)

    async def access(_request, guild_id, requested):
        return Database(), 42, {}, {requested[0]: True}

    app = FastAPI()
    register_dashboard_operations_routes(app, access)
    valid = {
        "target_user_id": "123456789012345678", "action": "warn",
        "reason": "Reason", "confirmation": "EXECUTE MODERATION",
    }
    invalid_payloads = [
        {**valid, "target_user_id": "１２３４５６７８９０１２３４５６７８"},
        {**valid, "target_user_id": "9223372036854775808"},
        {**valid, "target_user_id": "42"},
        {**valid, "action": "massban"},
        {**valid, "reason": "   "},
        {**valid, "reason": "Bad\\nreason"},
        {**valid, "confirmation": "confirm"},
        {**valid, "action": "timeout", "duration_seconds": None},
        {**valid, "action": "timeout", "duration_seconds": 0},
        {**valid, "action": "timeout", "duration_seconds": 2419201},
        {**valid, "action": "warn", "duration_seconds": 60},
    ]
    with TestClient(app) as client:
        for payload in invalid_payloads:
            response = client.post("/api/v1/guilds/100/moderation/actions", json=payload)
            assert response.status_code in {422}
    assert calls == []


def test_dashboard_discord_role_create_queues_safe_role_action(monkeypatch):
    from contextlib import asynccontextmanager
    from datetime import datetime
    from types import SimpleNamespace

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from calypsa.dashboard_operations import register_dashboard_operations_routes
    from calypsa.scheduler import SchedulerService

    captured = {}

    class Session:
        @asynccontextmanager
        async def begin(self):
            yield self

    class Database:
        @asynccontextmanager
        async def session(self):
            yield Session()

    async def enqueue(self, **kwargs):
        captured.update(kwargs)
        return SimpleNamespace(id=89, status="queued")

    monkeypatch.setattr(SchedulerService, "enqueue", enqueue)

    async def access(_request, guild_id, requested):
        assert guild_id == 100
        assert requested == ("roles.manage",)
        return Database(), 42, {}, {"roles.manage": True}

    app = FastAPI()
    register_dashboard_operations_routes(app, access)
    with TestClient(app) as client:
        response = client.post("/api/v1/guilds/100/discord-roles", json={
            "name": "Community Helper",
            "color_hex": "#5865F2",
            "confirmation": "CREATE DISCORD ROLE",
        })

    assert response.status_code == 202
    assert response.json() == {
        "job_id": 89, "status": "queued", "name": "Community Helper", "queued": True,
    }
    assert captured["guild_id"] == 100
    assert captured["job_type"] == "role_action"
    assert captured["payload"] == {
        "action": "create", "actor_id": 42,
        "name": "Community Helper", "color": 0x5865F2,
    }
    assert captured["created_by"] == 42
    assert captured["max_attempts"] == 1
    assert isinstance(captured["run_at"], datetime)
    assert captured["run_at"].tzinfo is not None and captured["run_at"].utcoffset() is not None


def test_dashboard_discord_role_create_denies_before_database_access():
    from contextlib import asynccontextmanager

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from calypsa.dashboard_operations import register_dashboard_operations_routes

    class Database:
        @asynccontextmanager
        async def session(self):
            raise AssertionError("unauthorized Discord role creation must not open a DB session")
            yield None

    async def access(_request, guild_id, requested):
        assert requested == ("roles.manage",)
        return Database(), 42, {}, {}

    app = FastAPI()
    register_dashboard_operations_routes(app, access)
    with TestClient(app) as client:
        response = client.post("/api/v1/guilds/100/discord-roles", json={
            "name": "Community Helper", "color_hex": "#5865F2",
            "confirmation": "CREATE DISCORD ROLE",
        })
    assert response.status_code == 403
    assert "roles.manage" in response.json()["detail"]


def test_dashboard_discord_role_create_rejects_invalid_input_before_enqueue(monkeypatch):
    from contextlib import asynccontextmanager
    from types import SimpleNamespace

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from calypsa.dashboard_operations import register_dashboard_operations_routes
    from calypsa.scheduler import SchedulerService

    calls = []

    class Session:
        @asynccontextmanager
        async def begin(self):
            yield self

    class Database:
        @asynccontextmanager
        async def session(self):
            yield Session()

    async def enqueue(self, **kwargs):
        calls.append(kwargs)
        return SimpleNamespace(id=1, status="queued")

    monkeypatch.setattr(SchedulerService, "enqueue", enqueue)

    async def access(_request, guild_id, requested):
        return Database(), 42, {}, {"roles.manage": True}

    app = FastAPI()
    register_dashboard_operations_routes(app, access)
    invalid = [
        {"name": "", "color_hex": "#5865F2", "confirmation": "CREATE DISCORD ROLE"},
        {"name": "x" * 101, "color_hex": "#5865F2", "confirmation": "CREATE DISCORD ROLE"},
        {"name": "@everyone", "color_hex": "#5865F2", "confirmation": "CREATE DISCORD ROLE"},
        {"name": "@here", "color_hex": "#5865F2", "confirmation": "CREATE DISCORD ROLE"},
        {"name": "bad\nrole", "color_hex": "#5865F2", "confirmation": "CREATE DISCORD ROLE"},
        {"name": "Community Helper", "color_hex": "blue", "confirmation": "CREATE DISCORD ROLE"},
        {"name": "Community Helper", "color_hex": "#12345", "confirmation": "CREATE DISCORD ROLE"},
        {"name": "Community Helper", "color_hex": "#5865F2", "confirmation": "confirm"},
        {"name": "Community Helper", "color_hex": "#5865F2", "confirmation": "CREATE DISCORD ROLE", "permissions": 8},
    ]
    with TestClient(app) as client:
        for payload in invalid:
            response = client.post("/api/v1/guilds/100/discord-roles", json=payload)
            assert response.status_code == 422
    assert calls == []


def test_dashboard_discord_member_role_change_queues_one_audited_worker_job(monkeypatch):
    from contextlib import asynccontextmanager
    from datetime import datetime
    from types import SimpleNamespace

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from calypsa.dashboard_operations import register_dashboard_operations_routes
    from calypsa.scheduler import SchedulerService

    captured = {}

    class Session:
        @asynccontextmanager
        async def begin(self):
            yield self

    class Database:
        @asynccontextmanager
        async def session(self):
            yield Session()

    async def enqueue(self, **kwargs):
        captured.update(kwargs)
        return SimpleNamespace(id=91, status="queued")

    monkeypatch.setattr(SchedulerService, "enqueue", enqueue)

    async def access(_request, guild_id, requested):
        assert guild_id == 100
        assert requested == ("roles.manage",)
        return Database(), 42, {}, {"roles.manage": True}

    app = FastAPI()
    register_dashboard_operations_routes(app, access)
    with TestClient(app) as client:
        response = client.post("/api/v1/guilds/100/discord-roles/assignments", json={
            "target_user_id": "123456789012345678",
            "role_id": "234567890123456789",
            "action": "assign",
            "reason": "Promoted to community helper",
            "confirmation": "ASSIGN DISCORD ROLE",
        })

    assert response.status_code == 202
    assert response.json() == {
        "job_id": 91, "status": "queued", "action": "assign",
        "target_user_id": "123456789012345678",
        "role_id": "234567890123456789", "queued": True,
    }
    assert captured["guild_id"] == 100
    assert captured["job_type"] == "role_action"
    assert captured["payload"] == {
        "action": "assign_member",
        "actor_id": 42,
        "target_user_id": 123456789012345678,
        "role_id": 234567890123456789,
        "reason": "Promoted to community helper",
    }
    assert captured["created_by"] == 42
    assert captured["max_attempts"] == 1
    assert isinstance(captured["run_at"], datetime)
    assert captured["run_at"].tzinfo is not None and captured["run_at"].utcoffset() is not None


def test_dashboard_discord_member_role_change_denies_before_database_access():
    from contextlib import asynccontextmanager

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from calypsa.dashboard_operations import register_dashboard_operations_routes

    class Database:
        @asynccontextmanager
        async def session(self):
            raise AssertionError("unauthorized role changes must not open a database session")
            yield None

    async def access(_request, _guild_id, requested):
        assert requested == ("roles.manage",)
        return Database(), 42, {}, {}

    app = FastAPI()
    register_dashboard_operations_routes(app, access)
    with TestClient(app) as client:
        response = client.post("/api/v1/guilds/100/discord-roles/assignments", json={
            "target_user_id": "123456789012345678",
            "role_id": "234567890123456789",
            "action": "revoke",
            "reason": "Remove outdated access",
            "confirmation": "REVOKE DISCORD ROLE",
        })
    assert response.status_code == 403
    assert "roles.manage" in response.json()["detail"]


def test_dashboard_discord_member_role_change_rejects_invalid_payloads_without_enqueue(monkeypatch):
    from contextlib import asynccontextmanager
    from types import SimpleNamespace

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from calypsa.dashboard_operations import register_dashboard_operations_routes
    from calypsa.scheduler import SchedulerService

    calls = []

    class Session:
        @asynccontextmanager
        async def begin(self):
            yield self

    class Database:
        @asynccontextmanager
        async def session(self):
            yield Session()

    async def enqueue(self, **kwargs):
        calls.append(kwargs)
        return SimpleNamespace(id=1, status="queued")

    monkeypatch.setattr(SchedulerService, "enqueue", enqueue)

    async def access(_request, _guild_id, requested):
        return Database(), 42, {}, {"roles.manage": True}

    app = FastAPI()
    register_dashboard_operations_routes(app, access)
    valid = {
        "target_user_id": "123456789012345678",
        "role_id": "234567890123456789",
        "action": "assign",
        "reason": "Reason",
        "confirmation": "ASSIGN DISCORD ROLE",
    }
    invalid = [
        {**valid, "target_user_id": "１２３４５６７８９０１２３４５６７８"},
        {**valid, "target_user_id": "012345678901234567"},
        {**valid, "role_id": "9223372036854775808"},
        {**valid, "target_user_id": "42"},
        {**valid, "action": "delete"},
        {**valid, "reason": "   "},
        {**valid, "confirmation": "confirm"},
        {**valid, "permissions": 8},
    ]
    with TestClient(app) as client:
        for payload in invalid:
            response = client.post("/api/v1/guilds/100/discord-roles/assignments", json=payload)
            assert response.status_code == 422
    assert calls == []
