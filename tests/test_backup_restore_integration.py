"""Database integration coverage for additive backup restore transactions."""
from __future__ import annotations

import pytest
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from calypsa.backups import BackupError, BackupService
from calypsa.models import (
    AuditLogEntry,
    Base,
    GuildBackupRestoreRequest,
    GuildRole,
    RolePermission,
)


@pytest.mark.asyncio
async def test_additive_restore_remaps_role_ids_and_rolls_back_atomically():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)

    try:
        async with sessions() as session:
            async with session.begin():
                role = GuildRole(guild_id=7001, name="Operations", priority=50, is_system=False)
                session.add(role)
                await session.flush()
                original_role_id = role.id
                session.add(RolePermission(role_id=role.id, permission="moderation.warn"))
                await session.flush()
                backup = await BackupService(session).create(7001, 9001)
                backup_id = backup.backup_id
                session.add(GuildRole(guild_id=7001, name="Existing", priority=1, is_system=False))
                await session.flush()

            async with session.begin():
                await session.execute(
                    delete(RolePermission).where(RolePermission.role_id == original_role_id)
                )
                await session.execute(delete(GuildRole).where(GuildRole.id == original_role_id))
                request, token = await BackupService(session).create_restore_request(
                    7001, 9001, backup_id
                )
                request_id = request.request_id

            # A failed outer transaction must roll back restored rows and token consumption.
            with pytest.raises(RuntimeError, match="force rollback"):
                async with session.begin():
                    await BackupService(session).restore_additive(
                        7001, 9001, request_id, token
                    )
                    raise RuntimeError("force rollback")

            assert await session.scalar(
                select(GuildRole.id).where(GuildRole.guild_id == 7001, GuildRole.name == "Operations")
            ) is None
            persisted_request = await session.scalar(
                select(GuildBackupRestoreRequest).where(
                    GuildBackupRestoreRequest.request_id == request_id
                )
            )
            assert persisted_request is not None
            assert persisted_request.consumed_at is None
            assert await session.scalar(
                select(AuditLogEntry.id).where(
                    AuditLogEntry.guild_id == 7001,
                    AuditLogEntry.event_type == "backup_restore_completed",
                )
            ) is None
            await session.commit()

            async with session.begin():
                result = await BackupService(session).restore_additive(
                    7001, 9001, request_id, token
                )
                assert result == {"added": 2, "unchanged": 0, "conflicts": 0}

            restored_role = await session.scalar(
                select(GuildRole).where(
                    GuildRole.guild_id == 7001, GuildRole.name == "Operations"
                )
            )
            assert restored_role is not None
            restored_permission = await session.scalar(
                select(RolePermission).where(
                    RolePermission.role_id == restored_role.id,
                    RolePermission.permission == "moderation.warn",
                )
            )
            assert restored_role.id != original_role_id
            assert restored_permission is not None
            assert restored_permission.role_id == restored_role.id
            await session.refresh(persisted_request)
            assert persisted_request.consumed_at is not None
            assert await session.scalar(
                select(AuditLogEntry.id).where(
                    AuditLogEntry.guild_id == 7001,
                    AuditLogEntry.event_type == "backup_restore_completed",
                )
            ) is not None
            with pytest.raises(BackupError, match="invalid, expired, already used"):
                async with session.begin():
                    await BackupService(session).restore_additive(
                        7001, 9001, request_id, token
                    )
    finally:
        await engine.dispose()
