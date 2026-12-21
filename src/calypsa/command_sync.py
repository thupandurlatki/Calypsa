"""Persistent Discord application-command synchronization state."""
from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from calypsa.models import DiscordCommandSyncState


def command_tree_fingerprint(tree, *, guild=None) -> str:
    """Return a stable hash of every command definition sent to Discord."""
    commands = sorted(tree.get_commands(guild=guild), key=lambda command: command.name)
    payload = [command.to_dict(tree) for command in commands]
    encoded = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


class CommandSyncService:
    """Read and persist command hashes only after Discord accepts a sync."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def is_current(self, scope: str, command_hash: str) -> bool:
        state = await self.session.get(DiscordCommandSyncState, scope)
        return state is not None and state.command_hash == command_hash

    async def record_success(self, scope: str, command_hash: str) -> None:
        state = await self.session.get(DiscordCommandSyncState, scope)
        if state is None:
            state = DiscordCommandSyncState(
                scope=scope,
                command_hash=command_hash,
                synced_at=datetime.now(UTC),
            )
            self.session.add(state)
        else:
            state.command_hash = command_hash
            state.synced_at = datetime.now(UTC)
        await self.session.commit()
