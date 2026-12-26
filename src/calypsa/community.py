"""Database operations for community utilities."""
from __future__ import annotations
from datetime import UTC, datetime, timedelta
from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession
from calypsa.models import AuditLogEntry, CommunityPoll, CommunityReport, CommunitySuggestion, GuildCommunitySettings, MemberAFK

class CommunityService:
    MAX_BIGINT = 9_223_372_036_854_775_807
    MAX_INTEGER = 2_147_483_647

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    @classmethod
    def _validate_id(
        cls, value: object, label: str, *, maximum: int | None = None,
    ) -> int:
        maximum = cls.MAX_BIGINT if maximum is None else maximum
        if type(value) is not int or not 1 <= value <= maximum:
            raise ValueError(
                f"{label} must be a positive integer no greater than {maximum}."
            )
        return value

    @staticmethod
    def _validate_text(value: object, label: str, *, maximum: int) -> str:
        if not isinstance(value, str):
            raise ValueError(f"{label} must be a string.")
        clean = value.strip()
        if not clean or len(clean) > maximum:
            raise ValueError(f"{label} must contain 1–{maximum} characters.")
        return clean

    async def settings(self, guild_id: int) -> GuildCommunitySettings | None:
        guild_id = self._validate_id(guild_id, "Guild ID")
        return await self.session.get(GuildCommunitySettings, guild_id)

    async def configure_channel(self, guild_id: int, actor_id: int, *, suggestions: int | None = None,
                                reports: int | None = None, clear_suggestions: bool = False,
                                clear_reports: bool = False) -> GuildCommunitySettings:
        """Patch community destinations without racing another first-time guild write."""
        guild_id = self._validate_id(guild_id, "Guild ID")
        actor_id = self._validate_id(actor_id, "Actor ID")
        if suggestions is not None:
            suggestions = self._validate_id(suggestions, "Suggestion channel ID")
        if reports is not None:
            reports = self._validate_id(reports, "Report channel ID")
        if type(clear_suggestions) is not bool or type(clear_reports) is not bool:
            raise ValueError("Community destination clear flags must be booleans.")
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

    async def configure_community_settings(
        self, guild_id: int, actor_id: int, *,
        suggestions: int | None = None, reports: int | None = None,
        welcome_channel_id: int | None = None, welcome_message: str | None = None,
        welcome_dm_message: str | None = None, welcome_include_bots: bool = False,
        leave_channel_id: int | None = None, leave_message: str | None = None,
        boost_channel_id: int | None = None, boost_message: str | None = None,
        update_fields: set[str] | None = None,
    ) -> GuildCommunitySettings:
        """Atomically patch community destinations/greetings and audit the resulting state."""
        guild_id = self._validate_id(guild_id, "Guild ID")
        actor_id = self._validate_id(actor_id, "Actor ID")
        channel_values = {
            "Suggestion channel ID": suggestions, "Report channel ID": reports,
            "Welcome channel ID": welcome_channel_id, "Leave channel ID": leave_channel_id,
            "Boost channel ID": boost_channel_id,
        }
        for label, value in channel_values.items():
            if value is not None:
                self._validate_id(value, label)
        if type(welcome_include_bots) is not bool:
            raise ValueError("Welcome include-bots setting must be a boolean.")

        def clean_template(value: object, label: str) -> str | None:
            if value is None:
                return None
            if not isinstance(value, str):
                raise ValueError(f"{label} must be a string or null.")
            clean = value.strip()
            if not clean:
                return None
            if len(clean) > 1500:
                raise ValueError(f"{label} cannot exceed 1,500 characters.")
            return clean

        welcome_message = clean_template(welcome_message, "Welcome message")
        welcome_dm_message = clean_template(welcome_dm_message, "Welcome DM message")
        leave_message = clean_template(leave_message, "Leave message")
        boost_message = clean_template(boost_message, "Boost message")
        values: dict[str, object] = {
            "suggestion_channel_id": suggestions, "report_channel_id": reports,
            "welcome_channel_id": welcome_channel_id, "welcome_message": welcome_message,
            "welcome_dm_message": welcome_dm_message, "welcome_include_bots": welcome_include_bots,
            "leave_channel_id": leave_channel_id, "leave_message": leave_message,
            "boost_channel_id": boost_channel_id, "boost_message": boost_message,
            "updated_by": actor_id, "updated_at": datetime.now(UTC),
        }
        field_names = {
            "suggestion_channel_id", "report_channel_id", "welcome_channel_id",
            "welcome_message", "welcome_dm_message", "welcome_include_bots",
            "leave_channel_id", "leave_message", "boost_channel_id", "boost_message",
        }
        selected_fields = field_names if update_fields is None else set(update_fields)
        if not selected_fields.issubset(field_names):
            raise ValueError("Community settings update contains an unsupported field.")
        update_values = {name: values[name] for name in selected_fields}
        update_values.update({"updated_by": actor_id, "updated_at": values["updated_at"]})
        dialect = self.session.get_bind().dialect.name
        if dialect not in {"postgresql", "sqlite"}:
            raise RuntimeError("Community settings require PostgreSQL or SQLite upsert support.")
        insert_statement = pg_insert if dialect == "postgresql" else sqlite_insert
        statement = insert_statement(GuildCommunitySettings).values(guild_id=guild_id, **values).on_conflict_do_update(
            index_elements=[GuildCommunitySettings.guild_id], set_=update_values,
        )
        await self.session.execute(statement)
        item = await self.session.scalar(
            select(GuildCommunitySettings).where(GuildCommunitySettings.guild_id == guild_id)
            .execution_options(populate_existing=True)
        )
        if item is None:
            raise RuntimeError("Community settings upsert completed without a persisted row.")
        self.session.add(AuditLogEntry(
            guild_id=guild_id, event_type="community_greetings_configured", actor_id=actor_id,
            details={
                "suggestion_channel_id": item.suggestion_channel_id,
                "report_channel_id": item.report_channel_id,
                "welcome_channel_id": item.welcome_channel_id,
                "welcome_enabled": bool(item.welcome_channel_id and item.welcome_message),
                "welcome_dm_enabled": bool(item.welcome_dm_message),
                "welcome_include_bots": bool(item.welcome_include_bots),
                "welcome_template_length": len(item.welcome_message or ""),
                "welcome_dm_template_length": len(item.welcome_dm_message or ""),
                "leave_channel_id": item.leave_channel_id,
                "leave_enabled": bool(item.leave_channel_id and item.leave_message),
                "leave_template_length": len(item.leave_message or ""),
                "boost_channel_id": item.boost_channel_id,
                "boost_enabled": bool(item.boost_channel_id and item.boost_message),
                "boost_template_length": len(item.boost_message or ""),
            },
        ))
        await self.session.commit()
        await self.session.refresh(item)
        return item

    async def create_poll(self, guild_id: int, channel_id: int, message_id: int, creator_id: int,
                          question: str, options: list[str], duration: timedelta) -> CommunityPoll:
        guild_id = self._validate_id(guild_id, "Guild ID")
        channel_id = self._validate_id(channel_id, "Poll channel ID")
        message_id = self._validate_id(message_id, "Poll message ID")
        creator_id = self._validate_id(creator_id, "Poll creator ID")
        clean_question = self._validate_text(question, "Poll question", maximum=250)
        if not isinstance(options, list) or not 1 <= len(options) <= 10:
            raise ValueError("Polls require 1–10 options, each 1–80 characters.")
        clean_options = [
            self._validate_text(option, "Poll option", maximum=80)
            for option in options
        ]
        if not isinstance(duration, timedelta) or not timedelta(minutes=1) <= duration <= timedelta(days=7):
            raise ValueError("Poll duration must be between 1 minute and 7 days.")
        item = CommunityPoll(guild_id=guild_id, channel_id=channel_id, message_id=message_id,
            creator_id=creator_id, question=clean_question, options=clean_options,
            ends_at=datetime.now(UTC) + duration)
        self.session.add(item)
        await self.session.commit()
        return item

    async def poll(self, guild_id: int, poll_id: int) -> CommunityPoll | None:
        guild_id = self._validate_id(guild_id, "Guild ID")
        poll_id = self._validate_id(poll_id, "Poll ID", maximum=self.MAX_INTEGER)
        return await self.session.scalar(select(CommunityPoll).where(
            CommunityPoll.guild_id == guild_id, CommunityPoll.id == poll_id))

    async def create_suggestion(self, guild_id: int, author_id: int, channel_id: int, message_id: int,
                                content: str) -> CommunitySuggestion:
        guild_id = self._validate_id(guild_id, "Guild ID")
        author_id = self._validate_id(author_id, "Suggestion author ID")
        channel_id = self._validate_id(channel_id, "Suggestion channel ID")
        message_id = self._validate_id(message_id, "Suggestion message ID")
        clean = self._validate_text(content, "Suggestion", maximum=1500)
        item = CommunitySuggestion(guild_id=guild_id, author_id=author_id, channel_id=channel_id,
                                   message_id=message_id, content=clean)
        self.session.add(item)
        await self.session.commit()
        return item

    async def review_suggestion(self, guild_id: int, suggestion_id: int, reviewer_id: int,
                                status: str) -> CommunitySuggestion | None:
        guild_id = self._validate_id(guild_id, "Guild ID")
        suggestion_id = self._validate_id(
            suggestion_id, "Suggestion ID", maximum=self.MAX_INTEGER,
        )
        reviewer_id = self._validate_id(reviewer_id, "Suggestion reviewer ID")
        if not isinstance(status, str) or status not in {"approved", "rejected", "considering"}:
            raise ValueError("Invalid suggestion status.")
        item = await self.session.scalar(select(CommunitySuggestion).where(
            CommunitySuggestion.guild_id == guild_id, CommunitySuggestion.id == suggestion_id
        ).with_for_update().execution_options(populate_existing=True))
        if item is None:
            return None
        item.status, item.reviewed_by, item.reviewed_at = status, reviewer_id, datetime.now(UTC)
        await self.session.commit()
        return item

    async def create_report(self, guild_id: int, reporter_id: int, target_id: int, channel_id: int,
                            message_id: int, reason: str) -> CommunityReport:
        guild_id = self._validate_id(guild_id, "Guild ID")
        reporter_id = self._validate_id(reporter_id, "Report reporter ID")
        target_id = self._validate_id(target_id, "Report target ID")
        channel_id = self._validate_id(channel_id, "Report channel ID")
        message_id = self._validate_id(message_id, "Report message ID")
        clean = self._validate_text(reason, "Report reason", maximum=1000)
        item = CommunityReport(guild_id=guild_id, reporter_id=reporter_id, target_id=target_id,
                               channel_id=channel_id, message_id=message_id, reason=clean)
        self.session.add(item)
        await self.session.commit()
        return item

    async def set_afk(self, guild_id: int, user_id: int, reason: str) -> MemberAFK:
        guild_id = self._validate_id(guild_id, "Guild ID")
        user_id = self._validate_id(user_id, "Member ID")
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
        guild_id = self._validate_id(guild_id, "Guild ID")
        if not isinstance(user_ids, list):
            raise ValueError("Member IDs must be provided as a list.")
        validated_user_ids = [
            self._validate_id(user_id, "Member ID")
            for user_id in user_ids[:25]
        ]
        if not validated_user_ids:
            return []
        result = await self.session.scalars(select(MemberAFK).where(
            MemberAFK.guild_id == guild_id, MemberAFK.user_id.in_(validated_user_ids)))
        return list(result.all())
