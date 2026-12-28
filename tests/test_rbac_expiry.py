from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from calypsa.models import Base, GuildRole, MemberRoleAssignment, RolePermission
from calypsa.rbac import RBACService, Subject


@pytest.mark.asyncio
async def test_batch_and_single_permission_checks_ignore_expired_role_assignments():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    guild_id = 950
    user_id = 9001
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)

        async with sessions() as session:
            permanent = GuildRole(
                guild_id=guild_id, name="Permanent", priority=10, is_system=False,
            )
            future = GuildRole(
                guild_id=guild_id, name="Future", priority=20, is_system=False,
            )
            expired = GuildRole(
                guild_id=guild_id, name="Expired", priority=30, is_system=False,
            )
            session.add_all([permanent, future, expired])
            await session.flush()

            now = datetime.now(UTC)
            session.add_all([
                RolePermission(role_id=permanent.id, permission="community.report"),
                RolePermission(role_id=future.id, permission="channels.lock"),
                RolePermission(role_id=expired.id, permission="moderation.ban"),
                MemberRoleAssignment(
                    guild_id=guild_id, user_id=user_id, role_id=permanent.id,
                    granted_by=9002, expires_at=None,
                ),
                MemberRoleAssignment(
                    guild_id=guild_id, user_id=user_id, role_id=future.id,
                    granted_by=9002, expires_at=now + timedelta(hours=1),
                ),
                MemberRoleAssignment(
                    guild_id=guild_id, user_id=user_id, role_id=expired.id,
                    granted_by=9002, expires_at=now - timedelta(seconds=1),
                ),
            ])
            await session.commit()

        async with sessions() as session:
            service = RBACService(session)
            subject = Subject(guild_id=guild_id, user_id=user_id)
            decisions = await service.check_many(
                subject,
                ("community.report", "channels.lock", "moderation.ban"),
            )

            assert decisions["community.report"].allowed is True
            assert decisions["channels.lock"].allowed is True
            assert decisions["moderation.ban"].allowed is False
            assert decisions["moderation.ban"].reason == "missing_permission"
            assert (await service.check(subject, "moderation.ban")).allowed is False
    finally:
        await engine.dispose()
