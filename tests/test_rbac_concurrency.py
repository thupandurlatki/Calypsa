from __future__ import annotations

import asyncio
import os

import pytest
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from calypsa.models import AuditLogEntry, GuildRole, RolePermission
from calypsa.rbac import RBACService, Subject


pytestmark = pytest.mark.asyncio


def _database_url() -> str:
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL is required for PostgreSQL concurrency coverage.")
    return url


async def _clear_guild(session_factory, guild_id: int) -> None:
    async with session_factory() as session, session.begin():
        role_ids = select(GuildRole.id).where(GuildRole.guild_id == guild_id)
        await session.execute(delete(AuditLogEntry).where(AuditLogEntry.guild_id == guild_id))
        await session.execute(delete(RolePermission).where(RolePermission.role_id.in_(role_ids)))
        await session.execute(delete(GuildRole).where(GuildRole.guild_id == guild_id))


async def test_concurrent_managed_role_permission_grants_serialize_without_duplicate_audits():
    engine = create_async_engine(_database_url(), pool_size=10, max_overflow=0)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    guild_id = 8_000_000_000_000_000_601
    actor_id = guild_id + 1
    subject = Subject(guild_id=guild_id, user_id=actor_id, is_guild_owner=True)

    try:
        await _clear_guild(session_factory, guild_id)
        async with session_factory() as session, session.begin():
            role = GuildRole(
                guild_id=guild_id,
                name="Concurrency Test Role",
                priority=10,
                is_system=False,
            )
            session.add(role)
            await session.flush()
            role_id = role.id

        async def grant_permission() -> None:
            async with session_factory() as session:
                await RBACService(session).set_role_permission(
                    role_id, "moderation.warn", True, subject,
                )
                await session.commit()

        await asyncio.wait_for(asyncio.gather(
            grant_permission(),
            grant_permission(),
        ), timeout=15)

        async with session_factory() as session:
            permissions = list((await session.scalars(select(RolePermission).where(
                RolePermission.role_id == role_id,
                RolePermission.permission == "moderation.warn",
            ))).all())
            assert len(permissions) == 1

            events = list((await session.scalars(select(AuditLogEntry).where(
                AuditLogEntry.guild_id == guild_id,
                AuditLogEntry.event_type == "rbac_permission_change",
                AuditLogEntry.target_id == role_id,
            ))).all())
            assert len(events) == 1
            assert events[0].details == {
                "permission": "moderation.warn",
                "enabled": True,
            }
    finally:
        await _clear_guild(session_factory, guild_id)
        await engine.dispose()
