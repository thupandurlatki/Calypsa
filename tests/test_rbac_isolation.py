import pytest

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from calypsa.models import Base, GuildRole, PermissionOverride, RolePermission
from calypsa.rbac import RBACService, Subject


@pytest.mark.asyncio
async def test_batch_permission_checks_ignore_foreign_guild_roles_and_overrides():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)

        async with sessions() as session:
            foreign_role = GuildRole(
                guild_id=951, name="Foreign moderator", priority=100, is_system=False,
            )
            session.add(foreign_role)
            await session.flush()
            session.add_all([
                RolePermission(
                    role_id=foreign_role.id, permission="moderation.ban",
                ),
                PermissionOverride(
                    guild_id=951, subject_type="role", subject_id=foreign_role.id,
                    permission="backup.manage", allowed=True,
                ),
                PermissionOverride(
                    guild_id=950, subject_type="user", subject_id=9001,
                    permission="channels.lock", allowed=True,
                ),
            ])
            await session.commit()

        async with sessions() as session:
            subject = Subject(
                guild_id=950, user_id=9001,
                role_ids=frozenset({foreign_role.id}),
            )
            decisions = await RBACService(session).check_many(
                subject, ("moderation.ban", "backup.manage", "channels.lock"),
            )

            assert decisions["moderation.ban"].allowed is False
            assert decisions["moderation.ban"].reason == "missing_permission"
            assert decisions["backup.manage"].allowed is False
            assert decisions["backup.manage"].reason == "missing_permission"
            assert decisions["channels.lock"].allowed is True
            assert decisions["channels.lock"].reason == "explicit_allow"
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_user_permission_overrides_are_scoped_to_their_guild():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)

        async with sessions() as session:
            session.add_all([
                PermissionOverride(
                    guild_id=951, subject_type="user", subject_id=9001,
                    permission="backup.manage", allowed=True,
                ),
                PermissionOverride(
                    guild_id=950, subject_type="user", subject_id=9001,
                    permission="channels.lock", allowed=True,
                ),
            ])
            await session.commit()

        async with sessions() as session:
            subject = Subject(guild_id=950, user_id=9001)
            decisions = await RBACService(session).check_many(
                subject, ("backup.manage", "channels.lock"),
            )

            assert decisions["backup.manage"].allowed is False
            assert decisions["backup.manage"].reason == "missing_permission"
            assert decisions["channels.lock"].allowed is True
            assert decisions["channels.lock"].reason == "explicit_allow"
    finally:
        await engine.dispose()
