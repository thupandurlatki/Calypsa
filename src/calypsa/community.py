"""Database operations for community utilities."""
from __future__ import annotations
from datetime import UTC, datetime, timedelta
from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession
from calypsa.models import CommunityPoll, CommunityReport, CommunitySuggestion, GuildCommunitySettings, MemberAFK

class CommunityService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def settings(self, guild_id: int) -> GuildCommunitySettings | None:
        return await self.session.get(GuildCommunitySettings, guild_id)

    async def configure_channel(self, guild_id: int, actor_id: int, *, suggestions: int | None = None,
                                reports: int | None = None, clear_suggestions: bool = False,
                                clear_reports: bool = False) -> GuildCommunitySettings:
        """Patch community destinations without racing another first-time guild write."""
        update_values: dict[str, object] = {
            "updated_by": actor_id,
            "updated_at": datetime.now(UTC),
        }
        if suggestions is not None or clear_suggestions:
            update_values["suggestion_channel_id"] = suggestions
        if reports is not None or clear_reports:
            update_values["report_channel_id"] = reports

        bind = self.session.get_bind()
        dialect = bind.dialect.name
        if dialect in {"postgresql", "sqlite"}:
            insert_statement = pg_insert if dialect == "postgresql" else sqlite_insert
            statement = insert_statement(GuildCommunitySettings).values(
                guild_id=guild_id,
                suggestion_channel_id=(suggestions if suggestions is not None or clear_suggestions else None),
                report_channel_id=(reports if reports is not None or clear_reports else None),
                updated_by=actor_id,
                updated_at=datetime.now(UTC),
            ).on_conflict_do_update(
                index_elements=[GuildCommunitySettings.guild_id],
                set_=update_values,
            )
            await self.session.execute(statement)
            await self.session.commit()
            item = await self.session.get(GuildCommunitySettings, guild_id)
            if item is None:
                raise RuntimeError("Community settings upsert completed without a persisted row.")
            await self.session.refresh(item)
            return item

        # Retain support for other SQLAlchemy dialects. Production PostgreSQL and
        # the SQLite test adapter use the atomic upsert path above.
        item = await self.session.get(GuildCommunitySettings, guild_id)
        if item is None:
            item = GuildCommunitySettings(guild_id=guild_id)
            self.session.add(item)
        if suggestions is not None or clear_suggestions:
            item.suggestion_channel_id = suggestions
        if reports is not None or clear_reports:
            item.report_channel_id = reports
        item.updated_by = actor_id
        await self.session.commit()
        return item

    async def create_poll(self, guild_id: int, channel_id: int, message_id: int, creator_id: int,
                          question: str, options: list[str], duration: timedelta) -> CommunityPoll:
        if not 1 <= len(options) <= 10 or any(not x.strip() or len(x) > 80 for x in options):
            raise ValueError("Polls require 1–10 options, each 1–80 characters.")
        if not question.strip() or len(question) > 250:
            raise ValueError("Poll question must contain 1–250 characters.")
        if duration < timedelta(minutes=1) or duration > timedelta(days=7):
            raise ValueError("Poll duration must be between 1 minute and 7 days.")
        item = CommunityPoll(guild_id=guild_id, channel_id=channel_id, message_id=message_id,
            creator_id=creator_id, question=question.strip(), options=[x.strip() for x in options],
            ends_at=datetime.now(UTC) + duration)
        self.session.add(item)
        await self.session.commit()
        return item

    async def poll(self, guild_id: int, poll_id: int) -> CommunityPoll | None:
        return await self.session.scalar(select(CommunityPoll).where(
            CommunityPoll.guild_id == guild_id, CommunityPoll.id == poll_id))

    async def create_suggestion(self, guild_id: int, author_id: int, channel_id: int, message_id: int,
                                content: str) -> CommunitySuggestion:
        clean = content.strip()
        if not clean or len(clean) > 1500:
            raise ValueError("Suggestion must contain 1–1,500 characters.")
        item = CommunitySuggestion(guild_id=guild_id, author_id=author_id, channel_id=channel_id,
                                   message_id=message_id, content=clean)
        self.session.add(item)
        await self.session.commit()
        return item

    async def review_suggestion(self, guild_id: int, suggestion_id: int, reviewer_id: int,
                                status: str) -> CommunitySuggestion | None:
        if status not in {"approved", "rejected", "considering"}:
            raise ValueError("Invalid suggestion status.")
        item = await self.session.scalar(select(CommunitySuggestion).where(
            CommunitySuggestion.guild_id == guild_id, CommunitySuggestion.id == suggestion_id))
        if item is None:
            return None
        item.status, item.reviewed_by, item.reviewed_at = status, reviewer_id, datetime.now(UTC)
        await self.session.commit()
        return item

    async def create_report(self, guild_id: int, reporter_id: int, target_id: int, channel_id: int,
                            message_id: int, reason: str) -> CommunityReport:
        clean = reason.strip()
        if not clean or len(clean) > 1000:
            raise ValueError("Report reason must contain 1–1,000 characters.")
        item = CommunityReport(guild_id=guild_id, reporter_id=reporter_id, target_id=target_id,
                               channel_id=channel_id, message_id=message_id, reason=clean)
        self.session.add(item)
        await self.session.commit()
        return item

    async def set_afk(self, guild_id: int, user_id: int, reason: str) -> MemberAFK:
        if type(guild_id) is not int or not 1 <= guild_id <= 9_223_372_036_854_775_807:
            raise ValueError("Guild ID must be a positive PostgreSQL BIGINT.")
        if type(user_id) is not int or not 1 <= user_id <= 9_223_372_036_854_775_807:
            raise ValueError("Member ID must be a positive PostgreSQL BIGINT.")
        if not isinstance(reason, str):
            raise ValueError("AFK reason must be a string.")
        clean = reason.strip()[:200] or "AFK"
        since = datetime.now(UTC)
        bind = self.session.get_bind()
        dialect = bind.dialect.name
        if dialect in {"postgresql", "sqlite"}:
            insert_statement = pg_insert if dialect == "postgresql" else sqlite_insert
            statement = insert_statement(MemberAFK).values(
                guild_id=guild_id,
                user_id=user_id,
                reason=clean,
                since=since,
            ).on_conflict_do_update(
                index_elements=[MemberAFK.guild_id, MemberAFK.user_id],
                set_={"reason": clean, "since": since},
            ).returning(MemberAFK.id)
            record_id = await self.session.scalar(statement)
            if record_id is None:
                raise RuntimeError("AFK upsert completed without returning its record ID.")
            await self.session.commit()
            item = await self.session.get(MemberAFK, record_id)
            if item is None:
                raise RuntimeError("AFK upsert completed without a persisted row.")
            await self.session.refresh(item)
            return item

        item = await self.session.scalar(select(MemberAFK).where(
            MemberAFK.guild_id == guild_id, MemberAFK.user_id == user_id))
        if item is None:
            item = MemberAFK(guild_id=guild_id, user_id=user_id, reason=clean, since=since)
            self.session.add(item)
        else:
            item.reason, item.since = clean, since
        await self.session.commit()
        return item

    async def clear_afk(self, guild_id: int, user_id: int) -> bool:
        if type(guild_id) is not int or not 1 <= guild_id <= 9_223_372_036_854_775_807:
            raise ValueError("Guild ID must be a positive PostgreSQL BIGINT.")
        if type(user_id) is not int or not 1 <= user_id <= 9_223_372_036_854_775_807:
            raise ValueError("Member ID must be a positive PostgreSQL BIGINT.")
        result = await self.session.execute(delete(MemberAFK).where(
            MemberAFK.guild_id == guild_id,
            MemberAFK.user_id == user_id,
        ))
        await self.session.commit()
        return bool(result.rowcount)

    async def afk_for_users(self, guild_id: int, user_ids: list[int]) -> list[MemberAFK]:
        if not user_ids:
            return []
        result = await self.session.scalars(select(MemberAFK).where(
            MemberAFK.guild_id == guild_id, MemberAFK.user_id.in_(user_ids[:25])))
        return list(result.all())
