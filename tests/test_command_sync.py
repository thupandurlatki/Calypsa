from __future__ import annotations

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from calypsa.command_sync import CommandSyncService, command_tree_fingerprint
from calypsa.models import Base, DiscordCommandSyncState


class FakeCommand:
    def __init__(self, name: str, description: str) -> None:
        self.name = name
        self.description = description

    def to_dict(self, tree) -> dict[str, str]:
        return {"name": self.name, "description": self.description}


class FakeTree:
    def __init__(self, commands: list[FakeCommand]) -> None:
        self.commands = commands

    def get_commands(self, *, guild=None) -> list[FakeCommand]:
        return self.commands


def test_command_tree_fingerprint_is_stable_and_tracks_definition_changes() -> None:
    first = FakeTree([FakeCommand("status", "Show status"), FakeCommand("warn", "Warn a member")])
    reordered = FakeTree([FakeCommand("warn", "Warn a member"), FakeCommand("status", "Show status")])
    changed = FakeTree([FakeCommand("status", "Show current status"), FakeCommand("warn", "Warn a member")])

    assert command_tree_fingerprint(first) == command_tree_fingerprint(reordered)
    assert command_tree_fingerprint(first) != command_tree_fingerprint(changed)


@pytest.mark.asyncio
async def test_command_sync_hash_is_persisted_only_after_success_and_scoped() -> None:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions() as session:
            service = CommandSyncService(session)
            assert not await service.is_current("global", "a" * 64)
            await service.record_success("global", "a" * 64)
            assert await service.is_current("global", "a" * 64)
            assert not await service.is_current("guild:123", "a" * 64)
            await service.record_success("global", "b" * 64)
            assert not await service.is_current("global", "a" * 64)
            assert await service.is_current("global", "b" * 64)
            state = await session.get(DiscordCommandSyncState, "global")
            assert state is not None and len(state.command_hash) == 64
    finally:
        await engine.dispose()
