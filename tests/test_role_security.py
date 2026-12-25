import pytest

from calypsa.role_security import (
    DISCORD_SELF_ASSIGN_BLOCKED_PERMISSIONS,
    has_blocked_self_assignment_permissions,
)


BLOCKED_PERMISSION_BITS = (1, 2, 3, 4, 5, 7, 13, 27, 28, 29, 30, 33, 34, 40)


@pytest.mark.parametrize("permission_bit", BLOCKED_PERMISSION_BITS)
def test_all_elevated_discord_permission_bits_are_blocked_for_self_assignment(permission_bit):
    assert has_blocked_self_assignment_permissions(1 << permission_bit)


@pytest.mark.parametrize("permissions", [0, 1 << 10, (1 << 10) | (1 << 15)])
def test_ordinary_discord_permissions_remain_self_assignable(permissions):
    assert not has_blocked_self_assignment_permissions(permissions)


@pytest.mark.parametrize("permissions", [True, False, -1, "0", None, object()])
def test_malformed_permission_values_fail_closed(permissions):
    assert has_blocked_self_assignment_permissions(permissions)


def test_permission_wrapper_is_supported_and_shared_mask_is_nonzero():
    class PermissionValue:
        value = 1 << 28

    assert has_blocked_self_assignment_permissions(PermissionValue())
    assert DISCORD_SELF_ASSIGN_BLOCKED_PERMISSIONS > 0
