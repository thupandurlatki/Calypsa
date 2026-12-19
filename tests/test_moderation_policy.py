from datetime import timedelta

import pytest

from calypsa.moderation import ModerationError, validate_timeout_duration


@pytest.mark.parametrize(
    "duration",
    [timedelta(seconds=1), timedelta(days=1), timedelta(days=28)],
)
def test_valid_timeout_durations(duration: timedelta) -> None:
    validate_timeout_duration(duration)


@pytest.mark.parametrize(
    "duration",
    [None, timedelta(0), timedelta(seconds=-1), timedelta(days=28, seconds=1)],
)
def test_invalid_timeout_durations(duration: timedelta | None) -> None:
    with pytest.raises(ModerationError):
        validate_timeout_duration(duration)
