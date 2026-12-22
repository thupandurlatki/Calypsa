from datetime import timedelta

import pytest

from calypsa.moderation import ModerationError, parse_massban_member_ids, validate_timeout_duration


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



@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("1", [1]),
        ("1, 2,3", [1, 2, 3]),
        ("9223372036854775807", [9223372036854775807]),
    ],
)
def test_parse_massban_member_ids_accepts_ascii_snowflakes(value, expected):
    assert parse_massban_member_ids(value) == expected


@pytest.mark.parametrize(
    "value",
    [
        "",
        "1,,2",
        ",1",
        "1,",
        "0",
        "01",
        "-1",
        "+1",
        "１２３",
        "١٢٣",
        "1,1",
        "1,2,3,4,5,6",
        "9223372036854775808",
        "99999999999999999999",
    ],
)
def test_parse_massban_member_ids_rejects_invalid_values(value):
    with pytest.raises(ModerationError):
        parse_massban_member_ids(value)


def test_parse_massban_member_ids_rejects_non_string_input():
    with pytest.raises(ModerationError):
        parse_massban_member_ids(None)
