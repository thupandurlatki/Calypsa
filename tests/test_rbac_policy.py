import ast
from pathlib import Path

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


@pytest.mark.asyncio
async def test_check_many_batches_queries_and_matches_single_permission_checks():
    from sqlalchemy import event
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from calypsa.models import (
        Base,
        GuildRole,
        MemberRoleAssignment,
        PermissionOverride,
        RolePermission,
    )
    from calypsa.rbac import RBAC_PERMISSION_CATALOG, RBACService, Subject

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    select_statements = []

    def count_selects(connection, cursor, statement, parameters, context, executemany):
        if statement.lstrip().lower().startswith("select"):
            select_statements.append(statement)

    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)

        async with sessions() as session:
            moderator = GuildRole(
                guild_id=9500, name="Moderator", priority=50, is_system=True,
            )
            session.add(moderator)
            await session.flush()
            session.add_all([
                RolePermission(role_id=moderator.id, permission="moderation.*"),
                RolePermission(role_id=moderator.id, permission="logs.view"),
                MemberRoleAssignment(
                    guild_id=9500, user_id=9501, role_id=moderator.id,
                    granted_by=9502, expires_at=None,
                ),
                PermissionOverride(
                    guild_id=9500, subject_type="user", subject_id=9501,
                    permission="moderation.ban", allowed=False,
                ),
                PermissionOverride(
                    guild_id=9500, subject_type="role", subject_id=moderator.id,
                    permission="moderation.ban", allowed=True,
                ),
                PermissionOverride(
                    guild_id=9500, subject_type="user", subject_id=9501,
                    permission="backup.manage", allowed=True,
                ),
            ])
            await session.commit()

        subject = Subject(guild_id=9500, user_id=9501)
        async with sessions() as session:
            service = RBACService(session)
            event.listen(engine.sync_engine, "before_cursor_execute", count_selects)
            batch = await service.check_many(subject, RBAC_PERMISSION_CATALOG)
            event.remove(engine.sync_engine, "before_cursor_execute", count_selects)

            assert len(batch) == len(RBAC_PERMISSION_CATALOG)
            assert len(select_statements) == 3

            individual = {
                permission: await service.check(subject, permission)
                for permission in RBAC_PERMISSION_CATALOG
            }
            assert batch == individual

            assert batch["moderation.kick"].allowed is True
            assert batch["moderation.kick"].matched_by == "moderation.*"
            assert batch["moderation.ban"].allowed is False
            assert batch["moderation.ban"].reason == "explicit_deny"
            assert batch["backup.manage"].allowed is True
            assert batch["backup.manage"].reason == "explicit_allow"
            assert batch["security.manage"].allowed is False
    finally:
        await engine.dispose()


def test_builtin_role_permissions_are_represented_in_the_canonical_catalog():
    from calypsa.rbac import BUILTIN_ROLE_PERMISSIONS, RBAC_PERMISSION_CATALOG

    catalog = set(RBAC_PERMISSION_CATALOG)
    for permissions in BUILTIN_ROLE_PERMISSIONS.values():
        assert permissions - {"*"} <= catalog


def test_literal_rbac_authorization_keys_are_registered():
    """Keep source-level RBAC checks discoverable through the canonical catalog."""
    from calypsa.rbac import RBAC_PERMISSION_CATALOG

    catalog = set(RBAC_PERMISSION_CATALOG)
    source_root = Path(__file__).resolve().parents[1] / "src" / "calypsa"
    protected_modules = (
        "api.py",
        "automod.py",
        "bot.py",
        "channel_management.py",
        "prefix_commands.py",
        "security.py",
    )
    permission_prefixes = (
        "automation.", "automod.", "backup.", "channels.", "community.",
        "logs.", "moderation.", "rbac.", "roles.", "security.", "voice.",
    )
    referenced = set()

    for module_name in protected_modules:
        source = (source_root / module_name).read_text(encoding="utf-8")
        tree = ast.parse(source, filename=module_name)
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            method = node.func.attr if isinstance(node.func, ast.Attribute) else ""
            if method not in {"check", "_allowed"}:
                continue
            values = list(node.args) + [keyword.value for keyword in node.keywords]
            for value in values:
                if (
                    isinstance(value, ast.Constant)
                    and isinstance(value.value, str)
                    and value.value.startswith(permission_prefixes)
                ):
                    referenced.add(value.value)

    from calypsa.channel_management import ChannelManagementService

    referenced.update(ChannelManagementService.REQUIRED_PERMISSIONS.values())
    missing = sorted(referenced - catalog)
    assert not missing, f"Authorization keys missing from RBAC_PERMISSION_CATALOG: {missing}"


@pytest.mark.parametrize(
    "actor_priority,target_priority",
    [(True, 1), (1, True), (-1, 0), (0, 1001), (1.5, 1)],
)
def test_role_priority_rejects_booleans_non_integers_and_out_of_range_values(
    actor_priority, target_priority,
):
    with pytest.raises(ValueError):
        validate_role_priority(actor_priority, target_priority)


@pytest.mark.asyncio
async def test_rbac_mutations_reject_invalid_inputs_before_database_access():
    from datetime import datetime

    class NoDatabaseAccess:
        def __getattr__(self, name):
            raise AssertionError(f"Database access attempted through {name}")

    from calypsa.rbac import RBACService, Subject

    service = RBACService(NoDatabaseAccess())
    actor = Subject(
        guild_id=950, user_id=9001, is_guild_owner=True,
    )
    assert await service.check_many(actor, ()) == {}
    owner_decisions = await service.check_many(
        actor, ("moderation.ban", "channels.lock", "moderation.ban"),
    )
    assert tuple(owner_decisions) == ("moderation.ban", "channels.lock")
    assert all(decision.allowed for decision in owner_decisions.values())

    with pytest.raises(ValueError, match="priority"):
        await service.create_role(950, "Valid role", True, actor)
    with pytest.raises(ValueError, match="enabled flag"):
        await service.set_role_permission(1, "moderation.ban", 1, actor)
    with pytest.raises(ValueError, match="User ID"):
        await service.assign_role(950, True, 1, actor)
    with pytest.raises(ValueError, match="User ID"):
        await service.revoke_role(950, 0, 1, actor)
    with pytest.raises(ValueError, match="role IDs"):
        await service.check_many(
            Subject(
                guild_id=950, user_id=9002, role_ids=(1,),
            ),
            ("moderation.ban",),
        )
    with pytest.raises(ValueError, match="sequence"):
        await service.check_many(actor, "moderation.ban")
    with pytest.raises(ValueError, match="timezone-aware"):
        await service.assign_role(
            950, 9002, 1, actor, expires_at=datetime(2030, 1, 1),
        )


@pytest.mark.asyncio
async def test_rbac_exemption_inputs_are_bounded_and_strict_before_database_access():
    class NoDatabaseAccess:
        def __getattr__(self, name):
            raise AssertionError(f"Database access attempted through {name}")

    from calypsa.rbac import RBACService

    service = RBACService(NoDatabaseAccess())
    with pytest.raises(ValueError, match="Guild ID"):
        await service.add_exemption(0, "user", 9001, "moderation")
    with pytest.raises(ValueError, match="subject_type"):
        await service.add_exemption(950, True, 9001, "moderation")
    with pytest.raises(ValueError, match="scope"):
        await service.add_exemption(950, "user", 9001, " ")
    with pytest.raises(ValueError, match="reason"):
        await service.add_exemption(950, "user", 9001, "moderation", reason="x" * 501)
    with pytest.raises(ValueError, match="role IDs"):
        await service.is_exempt(950, 9001, [1], "moderation")


@pytest.mark.parametrize(
    "guild_id",
    [True, False, 0, -1, 1.5, "950", 9_223_372_036_854_775_808],
)
@pytest.mark.asyncio
async def test_list_roles_rejects_invalid_guild_ids_before_database_access(guild_id):
    class NoDatabaseAccess:
        def __getattr__(self, name):
            raise AssertionError(f"Database access attempted through {name}")

    from calypsa.rbac import RBACService

    service = RBACService(NoDatabaseAccess())
    with pytest.raises(ValueError, match="Guild ID"):
        await service.list_roles(guild_id)



@pytest.mark.asyncio
@pytest.mark.parametrize(
    "permission",
    ["moderation.case", "moderation.bna", "community.admin", "made.up.permission", "*"],
)
async def test_role_permission_mutation_rejects_unregistered_catalog_keys_before_database_access(permission):
    from calypsa.rbac import RBACService, Subject

    class NoDatabaseAccess:
        def __getattr__(self, name):
            raise AssertionError(f"Database access attempted through {name}")

    service = RBACService(NoDatabaseAccess())
    actor = Subject(guild_id=950, user_id=9001, is_guild_owner=True)
    with pytest.raises(ValueError, match="Unknown Calypsa permission key"):
        await service.set_role_permission(1, permission, True, actor)


def test_registered_permission_key_accepts_only_the_catalog_not_the_admin_wildcard():
    from calypsa.rbac import RBAC_PERMISSION_CATALOG, _registered_permission_key

    assert tuple(_registered_permission_key(key) for key in RBAC_PERMISSION_CATALOG) == RBAC_PERMISSION_CATALOG
    assert _registered_permission_key(" MODERATION.BAN ", normalize=True) == "moderation.ban"
    with pytest.raises(ValueError, match="non-assignable"):
        _registered_permission_key("*")


@pytest.mark.asyncio
async def test_legacy_unregistered_permission_can_be_revoked_and_audited():
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from calypsa.models import AuditLogEntry, Base, GuildRole, RolePermission
    from calypsa.rbac import RBACService, Subject

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)

        async with sessions.begin() as session:
            role = GuildRole(
                guild_id=950, name="Legacy Moderator", priority=50, is_system=False,
            )
            session.add(role)
            await session.flush()
            role_id = role.id
            session.add(RolePermission(role_id=role_id, permission="moderation.case"))

        async with sessions.begin() as session:
            await RBACService(session).set_role_permission(
                role_id, "moderation.case", False,
                Subject(guild_id=950, user_id=9001, is_guild_owner=True),
            )

        async with sessions() as session:
            remaining = await session.scalar(
                select(RolePermission).where(
                    RolePermission.role_id == role_id,
                    RolePermission.permission == "moderation.case",
                )
            )
            event = await session.scalar(
                select(AuditLogEntry).where(
                    AuditLogEntry.guild_id == 950,
                    AuditLogEntry.event_type == "rbac_permission_change",
                    AuditLogEntry.target_id == role_id,
                )
            )
            assert remaining is None
            assert event is not None
            assert event.details == {"permission": "moderation.case", "enabled": False}
    finally:
        await engine.dispose()
