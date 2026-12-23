import pytest
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from calypsa.models import (
    AuditLogEntry,
    Base,
    GuildRole,
    MemberRoleAssignment,
    RolePermission,
)
from calypsa.rbac import RBACService, Subject


@pytest.mark.asyncio
async def test_rbac_mutations_only_audit_actual_state_changes():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    guild_id = 950
    owner_id = 9001
    target_id = 9002
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)

        async with sessions() as session:
            role = GuildRole(
                guild_id=guild_id, name="Audit test", priority=10, is_system=False,
            )
            session.add(role)
            await session.flush()
            session.add_all([
                RolePermission(role_id=role.id, permission="moderation.ban"),
                MemberRoleAssignment(
                    guild_id=guild_id, user_id=target_id, role_id=role.id,
                    granted_by=owner_id, expires_at=None,
                ),
            ])
            await session.commit()

        owner = Subject(guild_id=guild_id, user_id=owner_id, is_guild_owner=True)
        async with sessions() as session:
            service = RBACService(session)
            role = await session.scalar(select(GuildRole).where(
                GuildRole.guild_id == guild_id, GuildRole.name == "Audit test",
            ))

            # Repeating the current state, disabling a missing grant and
            # revoking a non-assigned member must not create change events.
            await service.set_role_permission(role.id, "moderation.ban", True, owner)
            await service.set_role_permission(role.id, "moderation.kick", False, owner)
            await service.assign_role(guild_id, target_id, role.id, owner)
            await service.revoke_role(guild_id, 9003, role.id, owner)
            await session.flush()

            empty_audit = list((await session.scalars(select(AuditLogEntry).where(
                AuditLogEntry.guild_id == guild_id,
                AuditLogEntry.event_type.in_([
                    "rbac_permission_change", "rbac_role_assign", "rbac_role_revoke",
                ]),
            ))).all())
            assert empty_audit == []

            # Actual grant/revoke/assignment transitions each receive one
            # actor-attributed audit event.
            await service.set_role_permission(role.id, "channels.lock", True, owner)
            await service.set_role_permission(role.id, "moderation.ban", False, owner)
            extended_until = datetime.now(UTC) + timedelta(hours=1)
            await service.assign_role(
                guild_id, target_id, role.id, owner, expires_at=extended_until,
            )
            await service.assign_role(guild_id, 9004, role.id, owner)
            await service.revoke_role(guild_id, target_id, role.id, owner)
            await session.flush()

            entries = list((await session.scalars(
                select(AuditLogEntry).where(
                    AuditLogEntry.guild_id == guild_id,
                    AuditLogEntry.event_type.in_([
                        "rbac_permission_change", "rbac_role_assign", "rbac_role_revoke",
                    ]),
                ).order_by(AuditLogEntry.id)
            )).all())
            assert [entry.event_type for entry in entries] == [
                "rbac_permission_change",
                "rbac_permission_change",
                "rbac_role_assign",
                "rbac_role_assign",
                "rbac_role_revoke",
            ]
            assert all(entry.actor_id == owner_id for entry in entries)
            assert [entry.target_id for entry in entries] == [
                role.id, role.id, target_id, 9004, target_id,
            ]
    finally:
        await engine.dispose()
