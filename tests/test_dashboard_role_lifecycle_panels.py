from __future__ import annotations

from contextlib import asynccontextmanager

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from calypsa.dashboard_extensions import register_dashboard_extension_routes
from calypsa.models import Base, ReactionRole


GUILD_ID = 8_000_000_000_000_009_001
ACTOR_ID = GUILD_ID + 1


class _Database:
    def __init__(self, session_factory):
        self.session_factory = session_factory

    @asynccontextmanager
    async def session(self):
        async with self.session_factory() as session:
            yield session


@pytest.mark.asyncio
async def test_dashboard_role_lifecycle_never_truncates_a_multi_option_panel():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    db = _Database(sessions)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)

        prefixes = [
            "__calypsa_reaction_multi__:",
            "__calypsa_reaction_unique__:",
            "__calypsa_buttons_multi__:",
            "__calypsa_buttons_unique__:",
            "__calypsa_select_multi__:",
            "__calypsa_select_unique__:",
        ]
        async with sessions() as session:
            rows = []
            for panel_index, prefix in enumerate(prefixes):
                message_id = GUILD_ID + 10 + panel_index
                for option_index in range(25):
                    emoji_or_role = (
                        f"emoji-{panel_index}-{option_index}"
                        if prefix.startswith("__calypsa_reaction_")
                        else str(GUILD_ID + 1_000 + panel_index * 25 + option_index)
                    )
                    rows.append(ReactionRole(
                        guild_id=GUILD_ID,
                        channel_id=GUILD_ID + 100,
                        message_id=message_id,
                        emoji=prefix + emoji_or_role,
                        role_id=GUILD_ID + 1_000 + panel_index * 25 + option_index,
                        created_by=ACTOR_ID,
                    ))
            # This historical/directly-written legacy row overlaps the
            # first reaction-panel option and must be surfaced for cleanup.
            rows.append(ReactionRole(
                guild_id=GUILD_ID,
                channel_id=GUILD_ID + 100,
                message_id=GUILD_ID + 10,
                emoji="emoji-0-0",
                role_id=GUILD_ID + 9_000,
                created_by=ACTOR_ID,
            ))
            # A legacy mapping on a separate message remains independently visible.
            rows.append(ReactionRole(
                guild_id=GUILD_ID,
                channel_id=GUILD_ID + 101,
                message_id=GUILD_ID + 500,
                emoji="✅",
                role_id=GUILD_ID + 501,
                created_by=ACTOR_ID,
            ))
            rows.append(ReactionRole(
                guild_id=GUILD_ID,
                channel_id=GUILD_ID + 101,
                message_id=GUILD_ID + 501,
                emoji="__calypsa_future_internal__:stale",
                role_id=GUILD_ID + 502,
                created_by=ACTOR_ID,
            ))
            session.add_all(rows)
            await session.commit()

        async def dashboard_access(_request, guild_id, _required_permissions):
            assert guild_id == GUILD_ID
            return db, ACTOR_ID, {}, {"roles.manage": True}

        app = FastAPI()
        register_dashboard_extension_routes(app, dashboard_access)
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get(
                f"/api/v1/guilds/{GUILD_ID}/roles/lifecycle",
            )

        assert response.status_code == 200
        payload = response.json()
        panels = payload["reaction_panels"]
        assert len(panels) == 6
        assert {len(panel["options"]) for panel in panels} == {25}
        assert {panel["message_id"] for panel in panels} == {
            str(GUILD_ID + 10 + index) for index in range(6)
        }
        assert len(payload["reaction_roles"]) == 2
        separate_legacy = next(
            row for row in payload["reaction_roles"] if row["message_id"] == str(GUILD_ID + 500)
        )
        assert separate_legacy["channel_id"] == str(GUILD_ID + 101)
        assert separate_legacy["emoji"] == "✅"
        assert separate_legacy["role_id"] == str(GUILD_ID + 501)

        conflicts = payload["reaction_role_conflicts"]
        assert len(conflicts) == 1
        assert conflicts[0] == {
            "legacy_mapping_id": next(
                row["id"] for row in payload["reaction_roles"]
                if row["message_id"] == str(GUILD_ID + 10)
            ),
            "message_id": str(GUILD_ID + 10),
            "channel_id": str(GUILD_ID + 100),
            "emoji": "emoji-0-0",
            "legacy_role_id": str(GUILD_ID + 9_000),
            "panel_role_id": str(GUILD_ID + 1_000),
        }
    finally:
        await engine.dispose()
