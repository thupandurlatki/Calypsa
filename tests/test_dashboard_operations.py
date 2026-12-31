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
    from datetime import UTC, datetime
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
