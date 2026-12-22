import pytest

from calypsa.rbac import (
    evaluate_permission,
    permission_matches,
    validate_role_priority,
)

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


def test_higher_priority_actor_can_manage_lower_role() -> None:
    validate_role_priority(100, 50)


@pytest.mark.parametrize("actor_priority,target_priority", [(50, 50), (10, 50), (100, 100)])
def test_equal_or_lower_priority_actor_cannot_manage_role(
    actor_priority: int, target_priority: int
) -> None:
    with pytest.raises(PermissionError):
        validate_role_priority(actor_priority, target_priority)


@pytest.mark.asyncio
async def test_builtin_roles_backfill_missing_permissions_without_overwriting_customizations():
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from calypsa.models import Base, GuildRole, RolePermission
    from calypsa.rbac import BUILTIN_ROLE_PERMISSIONS, RBACService

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)

        async with sessions() as session:
            # Simulate a pre-existing system role created before newer defaults.
            moderator = GuildRole(
                guild_id=950, name="Moderator", priority=50, is_system=True,
            )
            # A same-named non-system role must not be silently adopted.
            trusted_custom = GuildRole(
                guild_id=950, name="Trusted", priority=25, is_system=False,
            )
            session.add_all([moderator, trusted_custom])
            await session.flush()
            session.add(RolePermission(
                role_id=moderator.id, permission="custom.moderator.permission",
            ))
            await session.commit()

        async with sessions() as session:
            service = RBACService(session)
            await service.ensure_builtin_roles(950)
            await session.commit()

            moderator = await session.scalar(select(GuildRole).where(
                GuildRole.guild_id == 950, GuildRole.name == "Moderator",
            ))
            moderator_permissions = set((await session.scalars(select(
                RolePermission.permission,
            ).where(RolePermission.role_id == moderator.id))).all())
            assert BUILTIN_ROLE_PERMISSIONS["Moderator"] <= moderator_permissions
            assert "custom.moderator.permission" in moderator_permissions

            trusted = await session.scalar(select(GuildRole).where(
                GuildRole.guild_id == 950, GuildRole.name == "Trusted",
            ))
            trusted_permissions = set((await session.scalars(select(
                RolePermission.permission,
            ).where(RolePermission.role_id == trusted.id))).all())
            assert trusted.is_system is False
            assert trusted_permissions == set()

            admin = await session.scalar(select(GuildRole).where(
                GuildRole.guild_id == 950, GuildRole.name == "Admin",
            ))
            admin_permissions = set((await session.scalars(select(
                RolePermission.permission,
            ).where(RolePermission.role_id == admin.id))).all())
            assert BUILTIN_ROLE_PERMISSIONS["Admin"] == admin_permissions

            # Re-running setup is idempotent and does not duplicate grants.
            await service.ensure_builtin_roles(950)
            await session.commit()
            all_grants = list((await session.scalars(select(RolePermission).join(
                GuildRole, GuildRole.id == RolePermission.role_id,
            ).where(GuildRole.guild_id == 950))).all())
            assert len(all_grants) == len(set(
                (grant.role_id, grant.permission) for grant in all_grants
            ))
    finally:
        await engine.dispose()


def test_moderator_builtin_role_can_review_but_not_initiate_massban_by_default():
    from calypsa.rbac import BUILTIN_ROLE_PERMISSIONS

    moderator = BUILTIN_ROLE_PERMISSIONS["Moderator"]
    assert "moderation.massban.approve" in moderator
    assert "moderation.massban.bypass_approval" not in moderator
    assert "moderation.massban" not in moderator
    assert "moderation.ban" in moderator


def test_admin_and_owner_receive_massban_bypass_but_moderator_does_not():
    from calypsa.rbac import BUILTIN_ROLE_PERMISSIONS

    permission = "moderation.massban.bypass_approval"
    assert evaluate_permission(
        permission, set(BUILTIN_ROLE_PERMISSIONS["Admin"])
    ).allowed
    assert evaluate_permission(permission, set(), owner=True).allowed
    assert not evaluate_permission(
        permission, set(BUILTIN_ROLE_PERMISSIONS["Moderator"])
    ).allowed
