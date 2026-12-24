"""Verifiable Discord account metadata for Linked Roles."""
from __future__ import annotations

from datetime import UTC, datetime

DISCORD_EPOCH_MILLISECONDS = 1_420_070_400_000
MAX_DISCORD_SNOWFLAKE = (1 << 64) - 1
MILLISECONDS_PER_DAY = 86_400_000


def discord_account_age_days(user_id: object, *, now: datetime | None = None) -> int:
    """Return age in whole UTC days from Discord's authenticated snowflake ID."""
    if (
        not isinstance(user_id, str)
        or not user_id.isascii()
        or not user_id.isdecimal()
        or len(user_id) > 20
    ):
        raise ValueError("Discord user ID must be an unsigned decimal snowflake.")

    snowflake = int(user_id)
    if not 1 <= snowflake <= MAX_DISCORD_SNOWFLAKE:
        raise ValueError("Discord user ID is outside the snowflake range.")

    current = datetime.now(UTC) if now is None else now
    if (
        not isinstance(current, datetime)
        or current.tzinfo is None
        or current.utcoffset() is None
    ):
        raise ValueError("Current time must be timezone-aware.")

    current_milliseconds = int(current.astimezone(UTC).timestamp() * 1000)
    created_milliseconds = (snowflake >> 22) + DISCORD_EPOCH_MILLISECONDS
    if created_milliseconds > current_milliseconds + 300_000:
        raise ValueError("Discord account creation timestamp is in the future.")

    return max(
        0,
        (current_milliseconds - created_milliseconds) // MILLISECONDS_PER_DAY,
    )


def linked_role_metadata(age_days: int) -> dict[str, str]:
    """Serialize metadata using Discord's required string-valued representation."""
    if isinstance(age_days, bool) or not isinstance(age_days, int) or age_days < 0:
        raise ValueError("Discord account age must be a non-negative integer.")
    return {"account_age_days": str(age_days)}
