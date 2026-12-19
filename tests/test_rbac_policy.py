from calypsa.rbac import evaluate_permission, permission_matches

def test_exact_and_wildcard_permissions() -> None:
    assert permission_matches("moderation.*", "moderation.ban")
    assert permission_matches("moderation.ban", "moderation.ban")
    assert not permission_matches("moderation.*", "channels.lock")

def test_owner_bypasses_role_policy() -> None:
    assert evaluate_permission("rbac.manage", set(), owner=True).allowed

def test_explicit_deny_wins_over_role_grant_and_allow() -> None:
    result = evaluate_permission("moderation.ban", {"moderation.*"}, denied=True, explicitly_allowed=True)
    assert not result.allowed
    assert result.reason == "explicit_deny"

def test_explicit_allow_wins_over_missing_role_grant() -> None:
    assert evaluate_permission("moderation.ban", set(), explicitly_allowed=True).allowed

def test_missing_permission_is_denied_by_default() -> None:
    result = evaluate_permission("moderation.ban", {"channels.*"})
    assert not result.allowed
    assert result.reason == "missing_permission"


import pytest

from calypsa.rbac import validate_role_priority


def test_higher_priority_actor_can_manage_lower_role() -> None:
    validate_role_priority(100, 50)


@pytest.mark.parametrize("actor_priority,target_priority", [(50, 50), (10, 50), (100, 100)])
def test_equal_or_lower_priority_actor_cannot_manage_role(
    actor_priority: int, target_priority: int
) -> None:
    with pytest.raises(PermissionError):
        validate_role_priority(actor_priority, target_priority)
