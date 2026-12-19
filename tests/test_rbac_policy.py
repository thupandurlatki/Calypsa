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
