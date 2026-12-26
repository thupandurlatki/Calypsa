from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from calypsa import dashboard_extensions
from calypsa.dashboard_extensions import (
    _legacy_reaction_emoji_candidate_filter,
    _legacy_reaction_panel_candidate_filter,
    register_dashboard_extension_routes,
)
from calypsa.models import Base, ReactionRole


GUILD_ID = 8_000_000_000_000_009_001
ACTOR_ID = GUILD_ID + 1


@pytest.mark.asyncio
async def test_legacy_reaction_candidate_filter_matches_normalized_emoji_identities():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)

        legacy_emojis = [
            "❤️",  # VS16 is optional for reaction identity.
            "e\u0301",  # Canonically equivalent to the composed panel value.
            "<a:renamed_custom:123456789>",  # Name/animation do not define custom identity.
            "🚀",
            "<:different_custom:987654321>",
        ]
        async with sessions() as session:
            session.add_all([
                ReactionRole(
                    guild_id=GUILD_ID,
                    channel_id=GUILD_ID + 100,
                    message_id=GUILD_ID + 10,
                    emoji=emoji,
                    role_id=GUILD_ID + 500 + index,
                    created_by=ACTOR_ID,
                )
                for index, emoji in enumerate(legacy_emojis)
            ])
            await session.commit()

            candidate_filter = _legacy_reaction_emoji_candidate_filter([
                "❤",
                "é",
                "<:original_custom:123456789>",
            ])
            rows = list((await session.scalars(
                select(ReactionRole).where(
                    ReactionRole.guild_id == GUILD_ID,
                    ReactionRole.message_id == GUILD_ID + 10,
                    candidate_filter,
                )
            )).all())

        assert {row.emoji for row in rows} == {
            "❤️",
            "e\u0301",
            "<a:renamed_custom:123456789>",
        }
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_legacy_reaction_candidate_filter_keeps_panel_message_pairs_isolated():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)

        async with sessions() as session:
            session.add_all([
                ReactionRole(
                    guild_id=GUILD_ID,
                    channel_id=GUILD_ID + 100,
                    message_id=GUILD_ID + 10,
                    emoji="❤️",
                    role_id=GUILD_ID + 510,
                    created_by=ACTOR_ID,
                ),
                ReactionRole(
                    guild_id=GUILD_ID,
                    channel_id=GUILD_ID + 100,
                    message_id=GUILD_ID + 10,
                    emoji="<a:renamed_custom:123456789>",
                    role_id=GUILD_ID + 511,
                    created_by=ACTOR_ID,
                ),
                ReactionRole(
                    guild_id=GUILD_ID,
                    channel_id=GUILD_ID + 100,
                    message_id=GUILD_ID + 11,
                    emoji="❤️",
                    role_id=GUILD_ID + 512,
                    created_by=ACTOR_ID,
                ),
                ReactionRole(
                    guild_id=GUILD_ID,
                    channel_id=GUILD_ID + 100,
                    message_id=GUILD_ID + 11,
                    emoji="<a:renamed_custom:123456789>",
                    role_id=GUILD_ID + 513,
                    created_by=ACTOR_ID,
                ),
            ])
            await session.commit()

            candidate_filter = _legacy_reaction_panel_candidate_filter({
                GUILD_ID + 10: ["❤"],
                GUILD_ID + 11: ["<:original_custom:123456789>"],
            })
            rows = list((await session.scalars(
                select(ReactionRole).where(
                    ReactionRole.guild_id == GUILD_ID,
                    candidate_filter,
                )
            )).all())

        assert {(row.message_id, row.emoji) for row in rows} == {
            (GUILD_ID + 10, "❤️"),
            (GUILD_ID + 11, "<a:renamed_custom:123456789>"),
        }
    finally:
        await engine.dispose()


class _Database:
    def __init__(self, session_factory):
        self.session_factory = session_factory

    @asynccontextmanager
    async def session(self):
        async with self.session_factory() as session:
            yield session


@pytest.mark.asyncio
async def test_dashboard_role_lifecycle_never_truncates_a_multi_option_panel(monkeypatch):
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
            # Historical data can contain many legacy rows across distinct panel
            # emojis. Resolving them must not rescan every panel option.
            for index in range(1, 25):
                rows.append(ReactionRole(
                    guild_id=GUILD_ID,
                    channel_id=GUILD_ID + 100,
                    message_id=GUILD_ID + 10,
                    emoji=f"emoji-0-{index}",
                    role_id=GUILD_ID + 9_000 + index,
                    created_by=ACTOR_ID,
                ))
            # A matching emoji on the same message ID but a different
            # channel is historical corruption, not a panel conflict.
            rows.append(ReactionRole(
                guild_id=GUILD_ID,
                channel_id=GUILD_ID + 999,
                message_id=GUILD_ID + 11,
                emoji="emoji-1-0",
                role_id=GUILD_ID + 9_999,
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
            # More than 100 newer unrelated legacy mappings push the older
            # collision outside the public legacy preview. It must still be
            # returned as an actionable conflict row.
            for index in range(105):
                rows.append(ReactionRole(
                    guild_id=GUILD_ID,
                    channel_id=GUILD_ID + 102,
                    message_id=GUILD_ID + 2_000 + index,
                    emoji=f"noise-{index}",
                    role_id=GUILD_ID + 3_000 + index,
                    created_by=ACTOR_ID,
                    created_at=datetime(2030, 1, 1, tzinfo=UTC) + timedelta(seconds=index),
                ))
            session.add_all(rows)
            await session.commit()

        identity_calls = 0
        original_identity = dashboard_extensions._reaction_panel_emoji_identity

        def counted_identity(value):
            nonlocal identity_calls
            identity_calls += 1
            return original_identity(value)

        monkeypatch.setattr(
            dashboard_extensions,
            "_reaction_panel_emoji_identity",
            counted_identity,
        )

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
        # The ordinary preview remains capped at 100 rows, plus any older
        # conflict rows that an operator must be able to remove.
        assert len(payload["reaction_roles"]) == 125
        assert not any(
            row["message_id"] in {str(GUILD_ID + 500), str(GUILD_ID + 11)}
            for row in payload["reaction_roles"]
        )

        conflicts = payload["reaction_role_conflicts"]
        visible_collision_rows = [
            row for row in payload["reaction_roles"]
            if row["message_id"] == str(GUILD_ID + 10)
        ]
        assert len(visible_collision_rows) == 25
        assert {row["legacy_mapping_id"] for row in conflicts} == {
            row["id"] for row in visible_collision_rows
        }
        assert len(conflicts) == 25
        assert {
            (row["legacy_role_id"], row["panel_role_id"])
            for row in conflicts
        } == {
            (str(GUILD_ID + 9_000 + index), str(GUILD_ID + 1_000 + index))
            for index in range(25)
        }
        # Two reaction panels have 25 options each, and 25 distinct legacy
        # candidates match the first panel. Each identity is normalized once.
        assert identity_calls == 76
    finally:
        await engine.dispose()
