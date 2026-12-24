from datetime import UTC, datetime
from pathlib import Path
import re
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from calypsa.dashboard_operations import (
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
