"""Shared Discord role safety policy for self-service role selection."""

from __future__ import annotations

# These permission bits are too powerful for roles members can assign to
# themselves. Re-evaluate the live role permissions on every interaction:
# administrators can change a role after its panel was originally published.
DISCORD_SELF_ASSIGN_BLOCKED_PERMISSIONS = sum(
    1 << bit for bit in (
        1, 2, 3, 4, 5, 7, 13, 27, 28, 29, 30, 33, 34, 40,
    )
)


def has_blocked_self_assignment_permissions(permissions: object) -> bool:
    """Return True for elevated or malformed permission values (fail closed)."""
    value = getattr(permissions, "value", permissions)
    if type(value) is not int or value < 0:
        return True
    return bool(value & DISCORD_SELF_ASSIGN_BLOCKED_PERMISSIONS)
