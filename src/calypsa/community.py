"""Database operations for community utilities."""
from __future__ import annotations
from datetime import UTC, datetime, timedelta
from sqlalchemy import case, delete, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession
from calypsa.models import AuditLogEntry, CommunityPoll, CommunityReport, CommunitySuggestion, GuildCommunitySettings, GuildInviteSnapshot, GuildMemberInviteAttribution, MemberAFK, GuildCounter, GuildCustomCommand, GuildStarboardSettings, StarboardEntry, GuildStickyMessage

CUSTOM_COMMAND_RESERVED_TRIGGERS = {
    "help", "ping", "status", "permissions", "permission-catalog",
    "warn", "timeout", "mute", "kick", "ban", "softban", "massban",
    "massban-cancel", "massban-requests", "massban-inspect", "massban-review",
    "case", "case-note", "case-notes", "modstats", "purge", "lock", "unlock",
    "unlock-all", "slowmode", "lockdown", "panic", "role", "audit", "automod",
    "quarantine", "security", "schedule", "backup", "suggestion", "report", "report-resolve",
    "poll", "poll-close", "giveaway", "ticket", "blacklist", "mute-role", "reaction-role",
    "welcome", "counter", "cc", "starboard", "sticky",
}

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

    @classmethod
    def _normalize_invite_records(cls, records: object) -> list[dict[str, object]]:
        if not isinstance(records, list):
            raise ValueError("Invite records must be provided as a list.")
        normalized: list[dict[str, object]] = []
        seen_codes: set[str] = set()
        for record in records:
            if not isinstance(record, dict):
                raise ValueError("Each invite record must be an object.")
            code = record.get("code")
            if not isinstance(code, str) or not code.isascii() or not 1 <= len(code) <= 32:
                raise ValueError("Invite code must contain 1–32 ASCII characters.")
            if any(not (char.isalnum() or char in "_-") for char in code):
                raise ValueError("Invite code contains unsupported characters.")
            if code in seen_codes:
                raise ValueError("Invite codes must be unique within a snapshot.")
            seen_codes.add(code)
            values: dict[str, object] = {"code": code}
            for field in ("uses", "max_uses", "max_age"):
                raw_value = record.get(field, 0)
                value = 0 if raw_value is None else raw_value
                if type(value) is not int or not 0 <= value <= cls.MAX_INTEGER:
                    raise ValueError(f"Invite {field} must be a non-negative integer.")
                values[field] = value
            for field in ("channel_id", "inviter_id"):
                value = record.get(field)
                values[field] = None if value is None else cls._validate_id(value, f"Invite {field}")
            temporary = record.get("temporary", False)
            if type(temporary) is not bool:
                raise ValueError("Invite temporary flag must be a boolean.")
            values["temporary"] = temporary
            created_at = record.get("created_at")
            if created_at is not None and (
                not isinstance(created_at, datetime) or created_at.tzinfo is None
            ):
                raise ValueError("Invite creation time must be a timezone-aware datetime or null.")
            values["created_at"] = created_at
            normalized.append(values)
        return normalized

    async def sync_invite_snapshots(self, guild_id: int, records: list[dict[str, object]]) -> int:
        """Upsert active invite counts without regressing newer observations."""
        guild_id = self._validate_id(guild_id, "Guild ID")
        normalized = self._normalize_invite_records(records)
        now = datetime.now(UTC)
        dialect = self.session.get_bind().dialect.name
        if dialect not in {"postgresql", "sqlite"}:
            raise RuntimeError("Invite tracking requires PostgreSQL or SQLite upsert support.")
        if normalized:
            values = [
                {"guild_id": guild_id, **item, "observed_at": now}
                for item in normalized
            ]
            insert_statement = pg_insert if dialect == "postgresql" else sqlite_insert
            statement = insert_statement(GuildInviteSnapshot).values(values).on_conflict_do_update(
                index_elements=[GuildInviteSnapshot.guild_id, GuildInviteSnapshot.code],
                set_={
                    "channel_id": insert_statement(GuildInviteSnapshot).excluded.channel_id,
                    "inviter_id": insert_statement(GuildInviteSnapshot).excluded.inviter_id,
                    "uses": case(
                        (GuildInviteSnapshot.uses > insert_statement(GuildInviteSnapshot).excluded.uses, GuildInviteSnapshot.uses),
                        else_=insert_statement(GuildInviteSnapshot).excluded.uses,
                    ),
                    "max_uses": insert_statement(GuildInviteSnapshot).excluded.max_uses,
                    "max_age": insert_statement(GuildInviteSnapshot).excluded.max_age,
                    "temporary": insert_statement(GuildInviteSnapshot).excluded.temporary,
                    "created_at": insert_statement(GuildInviteSnapshot).excluded.created_at,
                    "observed_at": now,
                },
            )
            await self.session.execute(statement)

        else:
            await self.session.execute(delete(GuildInviteSnapshot).where(
                GuildInviteSnapshot.guild_id == guild_id,
            ))
        await self.session.commit()
        return len(normalized)

    async def record_member_invite(
        self, guild_id: int, member_id: int, invite_records: list[dict[str, object]] | None,
        *, account_created_at: datetime | None = None,
    ) -> GuildMemberInviteAttribution:
        """Record best-effort attribution; never guess when invite-use deltas are ambiguous."""
        guild_id = self._validate_id(guild_id, "Guild ID")
        member_id = self._validate_id(member_id, "Member ID")
        if account_created_at is not None and (
            not isinstance(account_created_at, datetime) or account_created_at.tzinfo is None
        ):
            raise ValueError("Account creation time must be timezone-aware or null.")
        normalized = None if invite_records is None else self._normalize_invite_records(invite_records)
        source = "unknown"
        invite_code: str | None = None
        inviter_id: int | None = None
        if normalized is not None:
            previous = list((await self.session.scalars(
                select(GuildInviteSnapshot).where(
                    GuildInviteSnapshot.guild_id == guild_id,
                ).order_by(GuildInviteSnapshot.code).with_for_update()
            )).all())
            previous_uses = {row.code: row.uses for row in previous}
            increases = [
                item for item in normalized
                if item["code"] in previous_uses and int(item["uses"]) > previous_uses[str(item["code"])]
            ]
            if len(increases) == 1:
                delta = int(increases[0]["uses"]) - previous_uses[str(increases[0]["code"])]
                if delta == 1:
                    source = "invite"
                    invite_code = str(increases[0]["code"])
                    inviter_id = increases[0]["inviter_id"] if isinstance(increases[0]["inviter_id"], int) else None
                else:
                    source = "ambiguous"
            elif increases:
                source = "ambiguous"
        dialect = self.session.get_bind().dialect.name
        if dialect not in {"postgresql", "sqlite"}:
            raise RuntimeError("Invite attribution requires PostgreSQL or SQLite upsert support.")
        insert_statement = pg_insert if dialect == "postgresql" else sqlite_insert
        statement = insert_statement(GuildMemberInviteAttribution).values(
            guild_id=guild_id, member_id=member_id, inviter_id=inviter_id,
            invite_code=invite_code, source=source, account_created_at=account_created_at,
            joined_at=datetime.now(UTC),
        ).on_conflict_do_nothing(
            index_elements=[GuildMemberInviteAttribution.guild_id, GuildMemberInviteAttribution.member_id],
        )
        await self.session.execute(statement)
        if normalized is not None:
            now = datetime.now(UTC)
            if normalized:
                values = [{"guild_id": guild_id, **item, "observed_at": now} for item in normalized]
                snapshot_insert = pg_insert if dialect == "postgresql" else sqlite_insert
                snapshot_stmt = snapshot_insert(GuildInviteSnapshot).values(values).on_conflict_do_update(
                    index_elements=[GuildInviteSnapshot.guild_id, GuildInviteSnapshot.code],
                    set_={
                        "channel_id": snapshot_insert(GuildInviteSnapshot).excluded.channel_id,
                        "inviter_id": snapshot_insert(GuildInviteSnapshot).excluded.inviter_id,
                        "uses": case(
                            (GuildInviteSnapshot.uses > snapshot_insert(GuildInviteSnapshot).excluded.uses, GuildInviteSnapshot.uses),
                            else_=snapshot_insert(GuildInviteSnapshot).excluded.uses,
                        ),
                        "max_uses": snapshot_insert(GuildInviteSnapshot).excluded.max_uses,
                        "max_age": snapshot_insert(GuildInviteSnapshot).excluded.max_age,
                        "temporary": snapshot_insert(GuildInviteSnapshot).excluded.temporary,
                        "created_at": snapshot_insert(GuildInviteSnapshot).excluded.created_at,
                        "observed_at": now,
                    },
                )
                await self.session.execute(snapshot_stmt)

            else:
                await self.session.execute(delete(GuildInviteSnapshot).where(
                    GuildInviteSnapshot.guild_id == guild_id,
                ))
        item = await self.session.scalar(
            select(GuildMemberInviteAttribution).where(
                GuildMemberInviteAttribution.guild_id == guild_id,
                GuildMemberInviteAttribution.member_id == member_id,
            ).execution_options(populate_existing=True)
        )
        if item is None:
            raise RuntimeError("Invite attribution insert completed without a persisted row.")
        await self.session.commit()
        await self.session.refresh(item)
        return item

    async def top_invite_leaderboard(
        self, guild_id: int, *, limit: int = 10,
    ) -> list[dict[str, int]]:
        """Return the most successful inviters using confirmed attribution only."""
        guild_id = self._validate_id(guild_id, "Guild ID")
        if type(limit) is not int or not 1 <= limit <= 25:
            raise ValueError("Invite leaderboard limit must be between 1 and 25.")
        result = await self.session.execute(
            select(
                GuildMemberInviteAttribution.inviter_id,
                func.count(GuildMemberInviteAttribution.id).label("invite_count"),
            ).where(
                GuildMemberInviteAttribution.guild_id == guild_id,
                GuildMemberInviteAttribution.source == "invite",
                GuildMemberInviteAttribution.inviter_id.is_not(None),
            ).group_by(
                GuildMemberInviteAttribution.inviter_id,
            ).order_by(
                func.count(GuildMemberInviteAttribution.id).desc(),
                GuildMemberInviteAttribution.inviter_id.asc(),
            ).limit(limit)
        )
        return [
            {"inviter_id": int(row.inviter_id), "invite_count": int(row.invite_count)}
            for row in result.all()
            if row.inviter_id is not None
        ]

    async def invite_stats_for_inviter(
        self, guild_id: int, inviter_id: int, *, recent_limit: int = 5,
    ) -> tuple[int, list[GuildMemberInviteAttribution]]:
        """Return confirmed invite count and recent attributed joins for one inviter."""
        guild_id = self._validate_id(guild_id, "Guild ID")
        inviter_id = self._validate_id(inviter_id, "Inviter ID")
        if type(recent_limit) is not int or not 1 <= recent_limit <= 10:
            raise ValueError("Recent invite limit must be between 1 and 10.")
        filters = (
            GuildMemberInviteAttribution.guild_id == guild_id,
            GuildMemberInviteAttribution.inviter_id == inviter_id,
            GuildMemberInviteAttribution.source == "invite",
        )
        confirmed_count = await self.session.scalar(
            select(func.count(GuildMemberInviteAttribution.id)).where(*filters)
        )
        recent = list((await self.session.scalars(
            select(GuildMemberInviteAttribution).where(*filters).order_by(
                GuildMemberInviteAttribution.joined_at.desc(),
                GuildMemberInviteAttribution.id.desc(),
            ).limit(recent_limit)
        )).all())
        return int(confirmed_count or 0), recent

    async def remove_invite_snapshot(self, guild_id: int, code: str) -> bool:
        guild_id = self._validate_id(guild_id, "Guild ID")
        if not isinstance(code, str) or not code.isascii() or not 1 <= len(code) <= 32:
            raise ValueError("Invite code must contain 1–32 ASCII characters.")
        result = await self.session.execute(delete(GuildInviteSnapshot).where(
            GuildInviteSnapshot.guild_id == guild_id, GuildInviteSnapshot.code == code,
        ))
        await self.session.commit()
        return bool(result.rowcount)

    async def recent_invite_attributions(
        self, guild_id: int, *, limit: int = 50,
    ) -> list[GuildMemberInviteAttribution]:
        guild_id = self._validate_id(guild_id, "Guild ID")
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("Invite attribution limit must be between 1 and 100.")
        result = await self.session.scalars(
            select(GuildMemberInviteAttribution).where(
                GuildMemberInviteAttribution.guild_id == guild_id,
            ).order_by(
                GuildMemberInviteAttribution.joined_at.desc(),
                GuildMemberInviteAttribution.id.desc(),
            ).limit(limit)
        )
        return list(result.all())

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
        try:
            self.session.add(item)
            await self.session.flush()
            if item.id is None:
                raise RuntimeError("Poll creation completed without a generated poll ID.")
            self.session.add(AuditLogEntry(
                guild_id=guild_id,
                event_type="community_poll_created",
                actor_id=creator_id,
                channel_id=channel_id,
                resource_type="community_poll",
                resource_id=item.id,
                details={"poll_id": item.id, "option_count": len(clean_options), "duration_seconds": int(duration.total_seconds())},
            ))
            await self.session.commit()
        except BaseException:
            # Cancellation is a transaction failure too: never leave a pending
            # poll row or its creation audit event in a reusable session.
            await self.session.rollback()
            raise
        return item

    @classmethod
    def _normalize_poll_results(cls, final_results: object, option_count: int) -> list[int]:
        if not isinstance(final_results, list) or len(final_results) != option_count:
            raise ValueError("Poll final results must contain one non-negative count per option.")
        normalized: list[int] = []
        for count in final_results:
            if type(count) is not int or count < 0 or count > cls.MAX_INTEGER:
                raise ValueError("Poll final results must contain non-negative integer counts.")
            normalized.append(count)
        return normalized

    async def poll(self, guild_id: int, poll_id: int) -> CommunityPoll | None:
        guild_id = self._validate_id(guild_id, "Guild ID")
        poll_id = self._validate_id(poll_id, "Poll ID", maximum=self.MAX_INTEGER)
        return await self.session.scalar(select(CommunityPoll).where(
            CommunityPoll.guild_id == guild_id, CommunityPoll.id == poll_id))

    async def close_poll(
        self, guild_id: int, poll_id: int, actor_id: int, final_results: object,
    ) -> CommunityPoll | None:
        guild_id = self._validate_id(guild_id, "Guild ID")
        poll_id = self._validate_id(poll_id, "Poll ID", maximum=self.MAX_INTEGER)
        actor_id = self._validate_id(actor_id, "Poll closer ID")
        if not isinstance(final_results, list):
            raise ValueError("Poll final results must be provided as a list.")
        try:
            item = await self.session.scalar(
                select(CommunityPoll)
                .where(CommunityPoll.guild_id == guild_id, CommunityPoll.id == poll_id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
            if item is None:
                await self.session.rollback()
                return None
            if item.closed_at is not None:
                # Preserve the loaded snapshot before rollback expires ORM
                # instances; the returned no-op result is intentionally detached.
                self.session.expunge(item)
                await self.session.rollback()
                return item
            normalized_results = self._normalize_poll_results(final_results, len(item.options))
            item.closed_by = actor_id
            item.closed_at = datetime.now(UTC)
            item.final_results = normalized_results
            self.session.add(AuditLogEntry(
                guild_id=guild_id,
                event_type="community_poll_closed",
                actor_id=actor_id,
                channel_id=item.channel_id,
                resource_type="community_poll",
                resource_id=item.id,
                details={"poll_id": item.id, "status": "closed", "results": normalized_results},
            ))
            await self.session.commit()
        except BaseException:
            # A cancelled row-lock/commit must release the transaction and
            # discard both the frozen result and its matching audit event.
            await self.session.rollback()
            raise
        return item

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
        try:
            self.session.add(item)
            await self.session.flush()
            if item.id is None:
                raise RuntimeError("Community report ID was not assigned after flush")
            self.session.add(AuditLogEntry(
                guild_id=guild_id,
                event_type="community_report_created",
                actor_id=reporter_id,
                target_id=target_id,
                channel_id=channel_id,
                resource_type="community_report",
                resource_id=item.id,
                details={"report_id": item.id, "status": "open"},
            ))
            await self.session.commit()
        except BaseException:
            await self.session.rollback()
            raise
        return item

    async def resolve_report(
        self, guild_id: int, report_id: int, actor_id: int,
    ) -> CommunityReport | None:
        """Resolve a guild-scoped report once, retaining actor attribution and an audit event.

        Callers must enforce the community.manage permission before invoking this
        persistence operation; authorization remains at the command boundary.
        """
        guild_id = self._validate_id(guild_id, "Guild ID")
        report_id = self._validate_id(report_id, "Report ID", maximum=self.MAX_INTEGER)
        actor_id = self._validate_id(actor_id, "Report resolver ID")
        item = await self.session.scalar(
            select(CommunityReport).where(
                CommunityReport.guild_id == guild_id,
                CommunityReport.id == report_id,
            ).with_for_update().execution_options(populate_existing=True)
        )
        if item is None:
            return None
        if item.status != "open":
            return item

        try:
            item.status = "resolved"
            item.resolved_by = actor_id
            item.resolved_at = datetime.now(UTC)
            self.session.add(AuditLogEntry(
                guild_id=guild_id,
                event_type="community_report_resolved",
                actor_id=actor_id,
                target_id=item.target_id,
                channel_id=item.channel_id,
                resource_type="community_report",
                resource_id=item.id,
                details={"report_id": item.id, "status": "resolved"},
            ))
            await self.session.commit()
        except BaseException:
            await self.session.rollback()
            raise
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

    def render_template(
        template: str,
        author: object,
        guild: object,
        channel: object,
    ) -> str:
        """Render bounded, non-executable community placeholders."""
        clean = CommunityService._validate_text(template, "Template", maximum=2000)
        member_count = getattr(guild, "member_count", None) or 0
        author_id = getattr(author, "id", 0)
        mention = getattr(author, "mention", f"<@{author_id}>")
        username = str(getattr(author, "name", author_id))
        display_name = str(getattr(author, "display_name", username))
        server_name = str(getattr(guild, "name", "server"))
        server_id = str(getattr(guild, "id", ""))
        channel_name = str(getattr(channel, "name", "channel"))
        values = {
            "{user}": username,
            "{mention}": mention,
            "{username}": username,
            "{display_name}": display_name,
            "{server}": server_name,
            "{server_id}": server_id,
            "{member_count}": str(member_count),
            "{user_id}": str(author_id),
            "{channel}": channel_name,
        }
        rendered = clean
        for key, value in values.items():
            rendered = rendered.replace(key, value)
        return rendered[:2000]

    async def list_counters(self, guild_id: int) -> list[GuildCounter]:
        guild_id = self._validate_id(guild_id, "Guild ID")
        result = await self.session.scalars(select(GuildCounter).where(GuildCounter.guild_id == guild_id).order_by(GuildCounter.id.asc()).limit(100))
        return list(result.all())

    async def upsert_counter(self, guild_id: int, actor_id: int, channel_id: int, metric: str, label_format: str) -> GuildCounter:
        guild_id = self._validate_id(guild_id, "Guild ID"); actor_id = self._validate_id(actor_id, "Actor ID"); channel_id = self._validate_id(channel_id, "Counter channel ID")
        if metric not in {"members", "humans", "bots", "boosts", "channels", "roles", "online"}: raise ValueError("Unsupported counter metric.")
        clean_label = self._validate_text(label_format, "Counter label", maximum=90)
        if "{value}" not in clean_label: raise ValueError("Counter label must contain the {value} placeholder.")
        row = await self.session.scalar(select(GuildCounter).where(GuildCounter.guild_id == guild_id, GuildCounter.channel_id == channel_id, GuildCounter.metric == metric))
        if row is None:
            row = GuildCounter(guild_id=guild_id, channel_id=channel_id, metric=metric, label_format=clean_label, enabled=True, updated_by=actor_id); self.session.add(row)
        else:
            row.label_format = clean_label; row.enabled = True; row.updated_by = actor_id
        await self.session.commit(); await self.session.refresh(row); return row

    async def remove_counter(self, guild_id: int, counter_id: int) -> bool:
        guild_id = self._validate_id(guild_id, "Guild ID"); counter_id = self._validate_id(counter_id, "Counter ID", maximum=self.MAX_INTEGER)
        result = await self.session.execute(delete(GuildCounter).where(GuildCounter.guild_id == guild_id, GuildCounter.id == counter_id))
        await self.session.commit(); return bool(result.rowcount)

    async def list_custom_commands(self, guild_id: int) -> list[GuildCustomCommand]:
        guild_id = self._validate_id(guild_id, "Guild ID")
        result = await self.session.scalars(select(GuildCustomCommand).where(GuildCustomCommand.guild_id == guild_id, GuildCustomCommand.enabled.is_(True)).order_by(GuildCustomCommand.trigger.asc()).limit(100))
        return list(result.all())

    async def get_custom_command(self, guild_id: int, trigger: str) -> GuildCustomCommand | None:
        guild_id = self._validate_id(guild_id, "Guild ID"); trigger = self._validate_text(trigger.casefold().lstrip(";"), "Custom command trigger", maximum=64)
        return await self.session.scalar(select(GuildCustomCommand).where(GuildCustomCommand.guild_id == guild_id, GuildCustomCommand.trigger == trigger, GuildCustomCommand.enabled.is_(True)))

    async def upsert_custom_command(self, guild_id: int, actor_id: int, trigger: str, response: str, cooldown_seconds: int = 0) -> GuildCustomCommand:
        guild_id = self._validate_id(guild_id, "Guild ID"); actor_id = self._validate_id(actor_id, "Actor ID")
        trigger = self._validate_text(trigger.casefold().lstrip(";"), "Custom command trigger", maximum=64)
        if (
            " " in trigger
            or not trigger.isascii()
            or not trigger.replace("-", "").replace("_", "").isalnum()
        ):
            raise ValueError("Custom command trigger may contain only ASCII letters, numbers, underscores and hyphens.")
        if trigger in CUSTOM_COMMAND_RESERVED_TRIGGERS:
            raise ValueError(f"Custom command trigger '{trigger}' is reserved by a built-in Calypsa command.")
        response = self._validate_text(response, "Custom command response", maximum=2000)
        if type(cooldown_seconds) is not int or not 0 <= cooldown_seconds <= 3600: raise ValueError("Custom command cooldown must be between 0 and 3600 seconds.")
        row = await self.session.scalar(select(GuildCustomCommand).where(GuildCustomCommand.guild_id == guild_id, GuildCustomCommand.trigger == trigger))
        if row is None:
            row = GuildCustomCommand(guild_id=guild_id, trigger=trigger, response=response, cooldown_seconds=cooldown_seconds, enabled=True, created_by=actor_id); self.session.add(row)
        else:
            row.response = response; row.cooldown_seconds = cooldown_seconds; row.enabled = True
        await self.session.commit(); await self.session.refresh(row); return row

    async def remove_custom_command(self, guild_id: int, trigger: str) -> bool:
        guild_id = self._validate_id(guild_id, "Guild ID"); trigger = self._validate_text(trigger.casefold().lstrip(";"), "Custom command trigger", maximum=64)
        result = await self.session.execute(delete(GuildCustomCommand).where(GuildCustomCommand.guild_id == guild_id, GuildCustomCommand.trigger == trigger))
        await self.session.commit(); return bool(result.rowcount)

    async def get_starboard_settings(self, guild_id: int) -> GuildStarboardSettings | None:
        guild_id = self._validate_id(guild_id, "Guild ID"); return await self.session.get(GuildStarboardSettings, guild_id)

    async def configure_starboard(self, guild_id: int, actor_id: int, *, enabled: bool, channel_id: int | None, emoji: str, threshold: int) -> GuildStarboardSettings:
        guild_id = self._validate_id(guild_id, "Guild ID"); actor_id = self._validate_id(actor_id, "Actor ID")
        if type(enabled) is not bool or not isinstance(emoji, str) or not 1 <= len(emoji.strip()) <= 16: raise ValueError("Starboard configuration is invalid.")
        if channel_id is not None: channel_id = self._validate_id(channel_id, "Starboard channel ID")
        if type(threshold) is not int or not 1 <= threshold <= 100: raise ValueError("Starboard threshold must be between 1 and 100.")
        row = await self.session.get(GuildStarboardSettings, guild_id)
        if row is None: row = GuildStarboardSettings(guild_id=guild_id); self.session.add(row)
        row.enabled = enabled; row.channel_id = channel_id; row.emoji = emoji.strip(); row.threshold = threshold; row.updated_by = actor_id
        await self.session.commit(); await self.session.refresh(row); return row

    async def get_starboard_entry(self, guild_id: int, message_id: int) -> StarboardEntry | None:
        guild_id = self._validate_id(guild_id, "Guild ID"); message_id = self._validate_id(message_id, "Message ID")
        return await self.session.scalar(select(StarboardEntry).where(StarboardEntry.guild_id == guild_id, StarboardEntry.message_id == message_id))

    async def upsert_starboard_entry(self, guild_id: int, message_id: int, channel_id: int, author_id: int, reaction_count: int, starboard_message_id: int | None) -> StarboardEntry:
        guild_id = self._validate_id(guild_id, "Guild ID"); message_id = self._validate_id(message_id, "Message ID"); channel_id = self._validate_id(channel_id, "Channel ID"); author_id = self._validate_id(author_id, "Author ID")
        if type(reaction_count) is not int or not 0 <= reaction_count <= 1000000: raise ValueError("Invalid starboard reaction count.")
        if starboard_message_id is not None: starboard_message_id = self._validate_id(starboard_message_id, "Starboard message ID")
        dialect = self.session.get_bind().dialect.name
        if dialect not in {"postgresql", "sqlite"}:
            raise RuntimeError("Starboard persistence requires PostgreSQL or SQLite upsert support.")
        insert_statement = pg_insert if dialect == "postgresql" else sqlite_insert
        now = datetime.now(UTC)
        insert = insert_statement(StarboardEntry).values(
            guild_id=guild_id,
            message_id=message_id,
            channel_id=channel_id,
            author_id=author_id,
            reaction_count=reaction_count,
            starboard_message_id=starboard_message_id,
            last_seen_at=now,
        )
        statement = insert.on_conflict_do_update(
            index_elements=[StarboardEntry.guild_id, StarboardEntry.message_id],
            set_={
                "channel_id": insert.excluded.channel_id,
                "author_id": insert.excluded.author_id,
                "reaction_count": insert.excluded.reaction_count,
                "starboard_message_id": insert.excluded.starboard_message_id,
                "last_seen_at": now,
            },
        )
        await self.session.execute(statement)
        row = await self.session.scalar(
            select(StarboardEntry).where(
                StarboardEntry.guild_id == guild_id,
                StarboardEntry.message_id == message_id,
            ).execution_options(populate_existing=True)
        )
        if row is None:
            raise RuntimeError("Starboard upsert completed without a persisted row.")
        await self.session.commit()
        await self.session.refresh(row)
        return row

    async def remove_starboard_entry(self, guild_id: int, message_id: int) -> bool:
        guild_id = self._validate_id(guild_id, "Guild ID"); message_id = self._validate_id(message_id, "Message ID")
        result = await self.session.execute(delete(StarboardEntry).where(StarboardEntry.guild_id == guild_id, StarboardEntry.message_id == message_id))
        await self.session.commit(); return bool(result.rowcount)

    async def get_sticky(self, guild_id: int, channel_id: int) -> GuildStickyMessage | None:
        guild_id = self._validate_id(guild_id, "Guild ID"); channel_id = self._validate_id(channel_id, "Sticky channel ID")
        return await self.session.scalar(select(GuildStickyMessage).where(GuildStickyMessage.guild_id == guild_id, GuildStickyMessage.channel_id == channel_id))

    async def list_sticky(self, guild_id: int) -> list[GuildStickyMessage]:
        guild_id = self._validate_id(guild_id, "Guild ID")
        result = await self.session.scalars(select(GuildStickyMessage).where(GuildStickyMessage.guild_id == guild_id).order_by(GuildStickyMessage.channel_id.asc()).limit(100))
        return list(result.all())

    async def configure_sticky(self, guild_id: int, actor_id: int, channel_id: int, content: str) -> GuildStickyMessage:
        guild_id = self._validate_id(guild_id, "Guild ID"); actor_id = self._validate_id(actor_id, "Actor ID"); channel_id = self._validate_id(channel_id, "Sticky channel ID")
        content = self._validate_text(content, "Sticky message", maximum=2000)
        row = await self.get_sticky(guild_id, channel_id)
        if row is None: row = GuildStickyMessage(guild_id=guild_id, channel_id=channel_id, content=content, enabled=True); self.session.add(row)
        else: row.content = content; row.enabled = True
        row.updated_by = actor_id
        await self.session.commit(); await self.session.refresh(row); return row

    async def remove_sticky(self, guild_id: int, channel_id: int) -> bool:
        guild_id = self._validate_id(guild_id, "Guild ID"); channel_id = self._validate_id(channel_id, "Sticky channel ID")
        row = await self.get_sticky(guild_id, channel_id)
        if row is None: return False
        await self.session.delete(row); await self.session.commit(); return True
