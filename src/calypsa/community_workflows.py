"""Giveaway and private-ticket persistence services."""
from __future__ import annotations

import random
from datetime import UTC, datetime, timedelta
from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only
from calypsa.models import CommunityGiveaway, CommunityTicket, CommunityTicketPanel, GuildTicketSettings


class CommunityWorkflowService:
    ANNOUNCEMENT_CLAIM_LEASE = timedelta(minutes=10)

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    @staticmethod
    def _validate_id(value: object, label: str, *, maximum: int = 9_223_372_036_854_775_807) -> int:
        if type(value) is not int or not 1 <= value <= maximum:
            raise ValueError(f"{label} must be a positive integer no greater than {maximum}.")
        return value

    @staticmethod
    def _validate_page(page: object, label: str) -> int:
        if type(page) is not int or not 1 <= page <= 1000:
            raise ValueError(f"{label} page must be an integer between 1 and 1000.")
        return page

    async def _serialize_giveaway_message(self, message_id: int) -> None:
        """Serialize creation for the globally unique Discord giveaway message ID."""
        get_bind = getattr(self.session, "get_bind", None)
        if not callable(get_bind):
            return
        bind = get_bind()
        if bind.dialect.name != "postgresql":
            return
        lock_name = f"calypsa:giveaway-message:{message_id}"
        await self.session.execute(
            select(func.pg_advisory_xact_lock(func.hashtextextended(lock_name, 0)))
        )

    async def _serialize_ticket_settings(self, guild_id: int) -> None:
        """Serialize first-time and concurrent ticket settings updates for one guild."""
        get_bind = getattr(self.session, "get_bind", None)
        if not callable(get_bind):
            return
        bind = get_bind()
        if bind.dialect.name != "postgresql":
            return
        lock_name = f"calypsa:ticket-settings:guild:{guild_id}"
        await self.session.execute(
            select(func.pg_advisory_xact_lock(func.hashtextextended(lock_name, 0)))
        )

    async def _serialize_ticket_opener(self, guild_id: int, opener_id: int) -> None:
        """Serialize open-ticket creation attempts for the same guild member."""
        get_bind = getattr(self.session, "get_bind", None)
        if not callable(get_bind):
            return
        bind = get_bind()
        if bind.dialect.name != "postgresql":
            return
        lock_name = f"calypsa:ticket-opener:guild:{guild_id}:user:{opener_id}"
        await self.session.execute(
            select(func.pg_advisory_xact_lock(func.hashtextextended(lock_name, 0)))
        )

    async def create_giveaway(self, guild_id: int, channel_id: int, message_id: int,
                              host_id: int, prize: str, winners: int, duration: timedelta) -> CommunityGiveaway:
        guild_id = self._validate_id(guild_id, "Guild ID")
        channel_id = self._validate_id(channel_id, "Channel ID")
        message_id = self._validate_id(message_id, "Message ID")
        host_id = self._validate_id(host_id, "Host ID")
        if not isinstance(prize, str):
            raise ValueError("Prize must be a string.")
        clean = prize.strip()
        if not clean or len(clean) > 200:
            raise ValueError("Prize must contain 1–200 characters.")
        if type(winners) is not int or not 1 <= winners <= 10:
            raise ValueError("Winner count must be an integer between 1 and 10.")
        if not isinstance(duration, timedelta) or not timedelta(minutes=1) <= duration <= timedelta(days=30):
            raise ValueError("Duration must be a timedelta between 1 minute and 30 days.")
        await self._serialize_giveaway_message(message_id)
        existing = await self.session.scalar(
            select(CommunityGiveaway.id).where(
                CommunityGiveaway.message_id == message_id,
            ).limit(1)
        )
        if existing is not None:
            raise ValueError("A giveaway is already registered for this Discord message.")
        item = CommunityGiveaway(guild_id=guild_id, channel_id=channel_id, message_id=message_id,
            host_id=host_id, prize=clean, winner_count=winners, ends_at=datetime.now(UTC) + duration)
        self.session.add(item)
        await self.session.commit()
        return item

    async def giveaway(self, guild_id: int, giveaway_id: int) -> CommunityGiveaway | None:
        guild_id = self._validate_id(guild_id, "Guild ID")
        giveaway_id = self._validate_id(
            giveaway_id, "Giveaway ID", maximum=2_147_483_647,
        )
        return await self.session.scalar(select(CommunityGiveaway).where(
            CommunityGiveaway.guild_id == guild_id, CommunityGiveaway.id == giveaway_id
        ).with_for_update().execution_options(populate_existing=True))

    async def due_giveaways(
        self, *, after: tuple[datetime, int] | None = None, limit: int = 50,
    ) -> list[CommunityGiveaway]:
        if type(limit) is not int or not 1 <= limit <= 500:
            raise ValueError("Giveaway page size must be an integer between 1 and 500.")
        if after is not None and (
            not isinstance(after, tuple) or len(after) != 2
            or not isinstance(after[0], datetime) or after[0].utcoffset() is None
            or type(after[1]) is not int or not 1 <= after[1] <= 2_147_483_647
        ):
            raise ValueError("Giveaway cursor must contain an aware timestamp and positive giveaway ID.")
        now = datetime.now(UTC)
        claim_expired_before = now - self.ANNOUNCEMENT_CLAIM_LEASE
        statement = select(CommunityGiveaway).where(
            CommunityGiveaway.announcement_sent_at.is_(None),
            CommunityGiveaway.ends_at <= now,
            or_(
                CommunityGiveaway.announcement_claim_token.is_(None),
                CommunityGiveaway.announcement_claimed_at.is_(None),
                CommunityGiveaway.announcement_claimed_at <= claim_expired_before,
            ),
        )
        if after is not None:
            statement = statement.where(or_(
                CommunityGiveaway.ends_at > after[0],
                and_(
                    CommunityGiveaway.ends_at == after[0],
                    CommunityGiveaway.id > after[1],
                ),
            ))
        result = await self.session.scalars(
            statement.order_by(CommunityGiveaway.ends_at, CommunityGiveaway.id).limit(limit)
        )
        return list(result.all())

    async def claim_giveaway_announcement(
        self, guild_id: int, giveaway_id: int, *, claim_token: str,
    ) -> CommunityGiveaway | None:
        """Atomically claim one pending announcement; expired claims are recoverable."""
        guild_id = self._validate_id(guild_id, "Guild ID")
        giveaway_id = self._validate_id(
            giveaway_id, "Giveaway ID", maximum=2_147_483_647,
        )
        if not isinstance(claim_token, str) or not claim_token or len(claim_token) > 64:
            raise ValueError("Giveaway announcement claim token must contain 1–64 characters.")

        now = datetime.now(UTC)
        claim_expired_before = now - self.ANNOUNCEMENT_CLAIM_LEASE
        claimed_id = await self.session.scalar(
            update(CommunityGiveaway)
            .where(
                CommunityGiveaway.guild_id == guild_id,
                CommunityGiveaway.id == giveaway_id,
                CommunityGiveaway.announcement_sent_at.is_(None),
                or_(
                    CommunityGiveaway.announcement_claim_token.is_(None),
                    CommunityGiveaway.announcement_claimed_at.is_(None),
                    CommunityGiveaway.announcement_claimed_at <= claim_expired_before,
                ),
            )
            .values(
                announcement_claim_token=claim_token,
                announcement_claimed_at=now,
            )
            .returning(CommunityGiveaway.id)
        )
        await self.session.commit()
        if claimed_id is None:
            return None
        return await self.session.scalar(
            select(CommunityGiveaway)
            .where(CommunityGiveaway.id == claimed_id)
            .execution_options(populate_existing=True)
        )

    async def renew_giveaway_announcement_claim(
        self, guild_id: int, giveaway_id: int, *, claim_token: str,
    ) -> bool:
        """Extend this worker's active lease without reviving an already replaced claim."""
        guild_id = self._validate_id(guild_id, "Guild ID")
        giveaway_id = self._validate_id(
            giveaway_id, "Giveaway ID", maximum=2_147_483_647,
        )
        if not isinstance(claim_token, str) or not claim_token or len(claim_token) > 64:
            raise ValueError("Giveaway announcement claim token must contain 1–64 characters.")
        renewed_id = await self.session.scalar(
            update(CommunityGiveaway)
            .where(
                CommunityGiveaway.guild_id == guild_id,
                CommunityGiveaway.id == giveaway_id,
                CommunityGiveaway.announcement_sent_at.is_(None),
                CommunityGiveaway.announcement_claim_token == claim_token,
            )
            .values(announcement_claimed_at=datetime.now(UTC))
            .returning(CommunityGiveaway.id)
        )
        await self.session.commit()
        return renewed_id is not None

    async def release_giveaway_announcement_claim(
        self, guild_id: int, giveaway_id: int, *, claim_token: str,
    ) -> bool:
        """Release only this worker's unfinished claim; stale workers cannot clear a new lease."""
        guild_id = self._validate_id(guild_id, "Guild ID")
        giveaway_id = self._validate_id(
            giveaway_id, "Giveaway ID", maximum=2_147_483_647,
        )
        if not isinstance(claim_token, str) or not claim_token or len(claim_token) > 64:
            raise ValueError("Giveaway announcement claim token must contain 1–64 characters.")
        released_id = await self.session.scalar(
            update(CommunityGiveaway)
            .where(
                CommunityGiveaway.guild_id == guild_id,
                CommunityGiveaway.id == giveaway_id,
                CommunityGiveaway.announcement_sent_at.is_(None),
                CommunityGiveaway.announcement_claim_token == claim_token,
            )
            .values(
                announcement_claim_token=None,
                announcement_claimed_at=None,
            )
            .returning(CommunityGiveaway.id)
        )
        await self.session.commit()
        return released_id is not None

    async def join_giveaway(
        self, guild_id: int, message_id: int, user_id: int, *, allow_expired: bool = False,
    ) -> bool:
        guild_id = self._validate_id(guild_id, "Guild ID")
        message_id = self._validate_id(message_id, "Message ID")
        user_id = self._validate_id(user_id, "Member ID")
        if type(allow_expired) is not bool:
            raise ValueError("allow_expired must be a boolean.")
        item = await self.session.scalar(select(CommunityGiveaway).where(
            CommunityGiveaway.guild_id == guild_id, CommunityGiveaway.message_id == message_id
        ).with_for_update())
        if item is None or item.ended_at is not None or (
            not allow_expired and item.ends_at <= datetime.now(UTC)
        ):
            return False
        entrants = list(item.entrants or [])
        if user_id in entrants:
            return False
        entrants.append(user_id)
        item.entrants = entrants
        await self.session.commit()
        return True

    async def leave_giveaway(self, guild_id: int, message_id: int, user_id: int) -> bool:
        guild_id = self._validate_id(guild_id, "Guild ID")
        message_id = self._validate_id(message_id, "Message ID")
        user_id = self._validate_id(user_id, "Member ID")
        item = await self.session.scalar(select(CommunityGiveaway).where(
            CommunityGiveaway.guild_id == guild_id, CommunityGiveaway.message_id == message_id
        ).with_for_update())
        if item is None or item.ended_at is not None or item.ends_at <= datetime.now(UTC):
            return False
        entrants = list(item.entrants or [])
        if user_id not in entrants:
            return False
        item.entrants = [entrant for entrant in entrants if entrant != user_id]
        await self.session.commit()
        return True

    async def draw(self, item: CommunityGiveaway, *, reroll: bool = False) -> list[int]:
        if type(reroll) is not bool:
            raise ValueError("reroll must be a boolean.")
        guild_id = self._validate_id(getattr(item, "guild_id", None), "Guild ID")
        giveaway_id = self._validate_id(
            getattr(item, "id", None), "Giveaway ID", maximum=2_147_483_647,
        )
        if type(item.winner_count) is not int or not 1 <= item.winner_count <= 10:
            raise ValueError("Stored giveaway winner count is malformed.")
        if not isinstance(item.entrants, list) or not isinstance(item.winners, list):
            raise ValueError("Stored giveaway entrants and winners must be lists.")
        # Reload under a row lock instead of trusting a possibly stale ORM object.
        # This serializes draw/reroll against concurrent entrant join/leave calls.
        locked = await self.session.scalar(
            select(CommunityGiveaway).where(
                CommunityGiveaway.guild_id == guild_id,
                CommunityGiveaway.id == giveaway_id,
            ).with_for_update().execution_options(populate_existing=True)
        )
        if locked is None:
            raise ValueError("The giveaway no longer exists.")
        if type(locked.winner_count) is not int or not 1 <= locked.winner_count <= 10:
            raise ValueError("Stored giveaway winner count is malformed.")
        if not isinstance(locked.entrants, list) or not isinstance(locked.winners, list):
            raise ValueError("Stored giveaway entrants and winners must be lists.")
        pool_values = [self._validate_id(value, "Entrant ID") for value in locked.entrants]
        previous_winners = [self._validate_id(value, "Winner ID") for value in locked.winners]
        pool = list(dict.fromkeys(pool_values))
        if not reroll and locked.ended_at is not None:
            return list(previous_winners)
        if reroll:
            if locked.ended_at is None:
                raise ValueError("A giveaway must be ended before it can be rerolled.")
            if locked.announcement_sent_at is None:
                raise ValueError("The current giveaway result must be announced before another reroll.")
            pool = [x for x in pool if x not in set(previous_winners)]
        selected = random.SystemRandom().sample(pool, min(locked.winner_count, len(pool))) if pool else []
        locked.winners = previous_winners + selected if reroll else selected
        if reroll:
            # The existing worker republishes the updated winner list on the original
            # giveaway message; keep it pending until that idempotent edit succeeds.
            locked.announcement_sent_at = None
            locked.announcement_claim_token = None
            locked.announcement_claimed_at = None
        else:
            locked.ended_at = datetime.now(UTC)
        await self.session.commit()
        return selected

    async def mark_giveaway_announced(
        self, guild_id: int, giveaway_id: int, *,
        expected_winners: list[int], claim_token: str,
    ) -> bool:
        guild_id = self._validate_id(guild_id, "Guild ID")
        giveaway_id = self._validate_id(giveaway_id, "Giveaway ID", maximum=2_147_483_647)
        if not isinstance(expected_winners, list) or len(expected_winners) > 10:
            raise ValueError("Expected winners must be a list of at most 10 member IDs.")
        expected_winners = [self._validate_id(value, "Winner ID") for value in expected_winners]
        if not isinstance(claim_token, str) or not claim_token or len(claim_token) > 64:
            raise ValueError("Giveaway announcement claim token must contain 1–64 characters.")
        item = await self.session.scalar(select(CommunityGiveaway).where(
            CommunityGiveaway.guild_id == guild_id,
            CommunityGiveaway.id == giveaway_id,
        ).with_for_update())
        if (
            item is None or item.ended_at is None or item.announcement_sent_at is not None
            or item.announcement_claim_token != claim_token
            or list(item.winners or []) != expected_winners
        ):
            return False
        item.announcement_sent_at = datetime.now(UTC)
        item.announcement_claim_token = None
        item.announcement_claimed_at = None
        await self.session.commit()
        return True

    async def configure_tickets(self, guild_id: int, actor_id: int, category_id: int | None,
                                staff_role_id: int | None, transcript_channel_id: int | None) -> GuildTicketSettings:
        guild_id = self._validate_id(guild_id, "Guild ID")
        actor_id = self._validate_id(actor_id, "Actor ID")
        if category_id is not None:
            category_id = self._validate_id(category_id, "Ticket category ID")
        if staff_role_id is not None:
            staff_role_id = self._validate_id(staff_role_id, "Ticket staff role ID")
        if transcript_channel_id is not None:
            transcript_channel_id = self._validate_id(transcript_channel_id, "Transcript channel ID")
        await self._serialize_ticket_settings(guild_id)
        item = await self.session.get(GuildTicketSettings, guild_id)
        if item is None:
            item = GuildTicketSettings(guild_id=guild_id)
            self.session.add(item)
        item.category_id, item.staff_role_id = category_id, staff_role_id
        item.transcript_channel_id, item.updated_by = transcript_channel_id, actor_id
        await self.session.commit()
        return item

    async def ticket_settings(self, guild_id: int) -> GuildTicketSettings | None:
        guild_id = self._validate_id(guild_id, "Guild ID")
        return await self.session.get(GuildTicketSettings, guild_id)

    async def list_open_tickets(
        self, guild_id: int, limit: int = 10, page: int = 1,
        opener_id: int | None = None,
    ) -> list[CommunityTicket]:
        """Return one bounded oldest-first page; retain the original list-only API."""
        tickets, _ = await self.list_open_tickets_page(guild_id, limit, page, opener_id)
        return tickets

    async def list_open_tickets_page(
        self, guild_id: int, limit: int = 10, page: int = 1,
        opener_id: int | None = None,
    ) -> tuple[list[CommunityTicket], bool]:
        """Return a bounded oldest-first page, continuation flag and optional opener filter."""
        guild_id = self._validate_id(guild_id, "Guild ID")
        if type(limit) is not int or not 1 <= limit <= 25:
            raise ValueError("Ticket list limit must be an integer between 1 and 25.")
        page = self._validate_page(page, "Ticket list")
        conditions = [
            CommunityTicket.guild_id == guild_id,
            CommunityTicket.status == "open",
        ]
        if opener_id is not None:
            opener_id = self._validate_id(opener_id, "Ticket opener ID")
            conditions.append(CommunityTicket.opener_id == opener_id)
        result = await self.session.scalars(
            select(CommunityTicket)
            .where(*conditions)
            .options(load_only(
                CommunityTicket.id, CommunityTicket.guild_id, CommunityTicket.channel_id,
                CommunityTicket.opener_id, CommunityTicket.status, CommunityTicket.created_at,
                raiseload=True,
            ))
            .order_by(CommunityTicket.created_at.asc(), CommunityTicket.id.asc())
            .limit(limit + 1)
            .offset((page - 1) * limit)
        )
        records = list(result.all())
        return records[:limit], len(records) > limit

    async def list_closed_tickets_page(
        self, guild_id: int, limit: int = 10, page: int = 1,
        opener_id: int | None = None,
    ) -> tuple[list[CommunityTicket], bool]:
        """Return a bounded newest-closed-first page without exposing transcript content."""
        guild_id = self._validate_id(guild_id, "Guild ID")
        if type(limit) is not int or not 1 <= limit <= 25:
            raise ValueError("Ticket history limit must be an integer between 1 and 25.")
        page = self._validate_page(page, "Ticket history")
        conditions = [
            CommunityTicket.guild_id == guild_id,
            CommunityTicket.status == "closed",
        ]
        if opener_id is not None:
            opener_id = self._validate_id(opener_id, "Ticket opener ID")
            conditions.append(CommunityTicket.opener_id == opener_id)
        result = await self.session.scalars(
            select(CommunityTicket)
            .where(*conditions)
            .options(load_only(
                CommunityTicket.id, CommunityTicket.channel_id, CommunityTicket.opener_id,
                CommunityTicket.closed_by, CommunityTicket.closed_at, raiseload=True,
            ))
            .order_by(
                CommunityTicket.closed_at.is_(None).asc(),
                CommunityTicket.closed_at.desc(),
                CommunityTicket.id.desc(),
            )
            .limit(limit + 1)
            .offset((page - 1) * limit)
        )
        records = list(result.all())
        return records[:limit], len(records) > limit

    async def list_tickets_page(
        self, guild_id: int, limit: int = 25, page: int = 1,
        status: str = "all", opener_id: int | None = None,
    ):
        """Return a bounded ticket metadata page without selecting transcript text."""
        guild_id = self._validate_id(guild_id, "Guild ID")
        if type(limit) is not int or not 1 <= limit <= 25:
            raise ValueError("Ticket inventory limit must be an integer between 1 and 25.")
        page = self._validate_page(page, "Ticket inventory")
        if type(status) is not str or status not in {"all", "open", "closed", "other"}:
            raise ValueError("Ticket inventory status must be one of: all, open, closed, other.")
        conditions = [CommunityTicket.guild_id == guild_id]
        if status == "open":
            conditions.append(CommunityTicket.status == "open")
        elif status == "closed":
            conditions.append(CommunityTicket.status == "closed")
        elif status == "other":
            conditions.append(CommunityTicket.status.notin_(("open", "closed")))
        if opener_id is not None:
            opener_id = self._validate_id(opener_id, "Ticket opener ID")
            conditions.append(CommunityTicket.opener_id == opener_id)
        # Select only safe metadata and a SQL boolean; never load transcript text.
        statement = select(
            CommunityTicket.id.label("id"),
            CommunityTicket.channel_id.label("channel_id"),
            CommunityTicket.opener_id.label("opener_id"),
            CommunityTicket.status.label("status"),
            CommunityTicket.closed_by.label("closed_by"),
            CommunityTicket.created_at.label("created_at"),
            CommunityTicket.closed_at.label("closed_at"),
            CommunityTicket.transcript.is_not(None).label("has_transcript"),
        ).where(*conditions).order_by(
            CommunityTicket.created_at.desc(),
            CommunityTicket.id.desc(),
        ).limit(limit + 1).offset((page - 1) * limit)
        result = await self.session.execute(statement)
        records = list(result.all())
        return records[:limit], len(records) > limit

    async def ticket_operations_summary(self, guild_id: int) -> dict[str, int]:
        """Return guild-scoped aggregate counts without loading individual tickets or transcripts."""
        guild_id = self._validate_id(guild_id, "Guild ID")
        # One SQL statement gives every aggregate the same database snapshot and
        # avoids loading ticket rows (especially the private transcript column).
        ticket_scope = CommunityTicket.guild_id == guild_id
        panel_scope = CommunityTicketPanel.guild_id == guild_id
        statement = select(
            select(func.count()).where(
                ticket_scope, CommunityTicket.status == "open",
            ).scalar_subquery().label("open_tickets"),
            select(func.count()).where(
                ticket_scope, CommunityTicket.status == "closed",
            ).scalar_subquery().label("closed_tickets"),
            select(func.count()).where(
                ticket_scope,
                or_(
                    CommunityTicket.status.is_(None),
                    CommunityTicket.status.not_in(("open", "closed")),
                ),
            ).scalar_subquery().label("other_tickets"),
            select(func.count()).where(
                panel_scope, CommunityTicketPanel.is_active.is_(True),
            ).scalar_subquery().label("active_panels"),
            select(func.count()).where(
                panel_scope, CommunityTicketPanel.is_active.is_(False),
            ).scalar_subquery().label("inactive_panels"),
        )
        row = (await self.session.execute(statement)).one()
        return {
            "open_tickets": int(row.open_tickets),
            "closed_tickets": int(row.closed_tickets),
            "other_tickets": int(row.other_tickets),
            "active_panels": int(row.active_panels),
            "inactive_panels": int(row.inactive_panels),
        }

    async def create_ticket_panel(
        self, guild_id: int, channel_id: int, message_id: int, actor_id: int,
    ) -> CommunityTicketPanel:
        guild_id = self._validate_id(guild_id, "Guild ID")
        channel_id = self._validate_id(channel_id, "Ticket panel channel ID")
        message_id = self._validate_id(message_id, "Ticket panel message ID")
        actor_id = self._validate_id(actor_id, "Actor ID")
        item = CommunityTicketPanel(
            guild_id=guild_id, channel_id=channel_id, message_id=message_id,
            created_by=actor_id, is_active=False,
        )
        self.session.add(item)
        await self.session.commit()
        return item

    async def activate_ticket_panel(self, panel_id: int, guild_id: int) -> bool:
        panel_id = self._validate_id(panel_id, "Ticket panel ID", maximum=2_147_483_647)
        guild_id = self._validate_id(guild_id, "Guild ID")
        item = await self.session.scalar(
            select(CommunityTicketPanel).where(
                CommunityTicketPanel.id == panel_id,
                CommunityTicketPanel.guild_id == guild_id,
            ).with_for_update()
        )
        if item is None:
            return False
        if not item.is_active:
            item.is_active = True
            await self.session.commit()
        return True

    async def list_ticket_panels(
        self, guild_id: int, limit: int = 10, page: int = 1,
        status: str = "all",
    ) -> list[CommunityTicketPanel]:
        """Return one bounded newest-first page; retain the original list-only API."""
        panels, _ = await self.list_ticket_panels_page(guild_id, limit, page, status)
        return panels

    async def list_ticket_panels_page(
        self, guild_id: int, limit: int = 10, page: int = 1,
        status: str = "all",
    ) -> tuple[list[CommunityTicketPanel], bool]:
        """Return a bounded newest-first page with optional activation-state filtering."""
        guild_id = self._validate_id(guild_id, "Guild ID")
        if type(limit) is not int or not 1 <= limit <= 25:
            raise ValueError("Ticket panel limit must be an integer between 1 and 25.")
        page = self._validate_page(page, "Ticket panel")
        if type(status) is not str or status not in {"all", "active", "inactive"}:
            raise ValueError("Ticket panel status must be one of: all, active, inactive.")
        conditions = [CommunityTicketPanel.guild_id == guild_id]
        if status == "active":
            conditions.append(CommunityTicketPanel.is_active.is_(True))
        elif status == "inactive":
            conditions.append(CommunityTicketPanel.is_active.is_(False))
        elif status == "all":
            pass
        else:
            raise ValueError("Ticket panel status must be one of: all, active, inactive.")
        result = await self.session.scalars(
            select(CommunityTicketPanel).where(*conditions).order_by(
                CommunityTicketPanel.created_at.desc(),
                CommunityTicketPanel.id.desc(),
            ).limit(limit + 1).offset((page - 1) * limit)
        )
        records = list(result.all())
        return records[:limit], len(records) > limit

    async def deactivate_ticket_panel(
        self, panel_id: int, guild_id: int,
    ) -> tuple[CommunityTicketPanel | None, bool]:
        panel_id = self._validate_id(panel_id, "Ticket panel ID", maximum=2_147_483_647)
        guild_id = self._validate_id(guild_id, "Guild ID")
        item = await self.session.scalar(
            select(CommunityTicketPanel).where(
                CommunityTicketPanel.id == panel_id,
                CommunityTicketPanel.guild_id == guild_id,
            ).with_for_update()
        )
        if item is None:
            return None, False
        was_active = bool(item.is_active)
        if was_active:
            item.is_active = False
            await self.session.commit()
        return item, was_active

    async def ticket_panel(
        self, panel_id: int, guild_id: int, channel_id: int, message_id: int,
    ) -> CommunityTicketPanel | None:
        panel_id = self._validate_id(panel_id, "Ticket panel ID", maximum=2_147_483_647)
        guild_id = self._validate_id(guild_id, "Guild ID")
        channel_id = self._validate_id(channel_id, "Ticket panel channel ID")
        message_id = self._validate_id(message_id, "Ticket panel message ID")
        return await self.session.scalar(
            select(CommunityTicketPanel).where(
                CommunityTicketPanel.id == panel_id,
                CommunityTicketPanel.guild_id == guild_id,
                CommunityTicketPanel.channel_id == channel_id,
                CommunityTicketPanel.message_id == message_id,
                CommunityTicketPanel.is_active.is_(True),
            )
        )

    async def create_ticket(self, guild_id: int, channel_id: int, opener_id: int) -> CommunityTicket:
        guild_id = self._validate_id(guild_id, "Guild ID")
        channel_id = self._validate_id(channel_id, "Ticket channel ID")
        opener_id = self._validate_id(opener_id, "Ticket opener ID")
        await self._serialize_ticket_opener(guild_id, opener_id)
        item = CommunityTicket(guild_id=guild_id, channel_id=channel_id, opener_id=opener_id)
        self.session.add(item)
        await self.session.commit()
        return item

    async def ticket(self, channel_id: int) -> CommunityTicket | None:
        channel_id = self._validate_id(channel_id, "Ticket channel ID")
        return await self.session.scalar(select(CommunityTicket).where(
            CommunityTicket.channel_id == channel_id,
            CommunityTicket.status == "open",
        ).with_for_update().execution_options(populate_existing=True))

    async def ticket_for_close(self, channel_id: int) -> CommunityTicket | None:
        """Fetch an open or closed ticket so interrupted closure can resume safely."""
        channel_id = self._validate_id(channel_id, "Ticket channel ID")
        return await self.session.scalar(select(CommunityTicket).where(
            CommunityTicket.channel_id == channel_id,
        ).with_for_update().execution_options(populate_existing=True))

    async def ticket_for_finalization(
        self, guild_id: int, ticket_id: int,
    ) -> CommunityTicket | None:
        """Lock and return only a closed ticket's non-transcript metadata for cleanup retry."""
        guild_id = self._validate_id(guild_id, "Guild ID")
        ticket_id = self._validate_id(ticket_id, "Ticket ID", maximum=2_147_483_647)
        return await self.session.scalar(
            select(CommunityTicket)
            .where(
                CommunityTicket.guild_id == guild_id,
                CommunityTicket.id == ticket_id,
                CommunityTicket.status == "closed",
            )
            .options(load_only(
                CommunityTicket.id, CommunityTicket.guild_id, CommunityTicket.channel_id,
                CommunityTicket.opener_id, CommunityTicket.closed_by, CommunityTicket.closed_at,
                raiseload=True,
            ))
            .with_for_update()
            .execution_options(populate_existing=True)
        )

    async def close_ticket(self, item: CommunityTicket, actor_id: int, transcript: str) -> bool:
        ticket_id = self._validate_id(getattr(item, "id", None), "Ticket ID", maximum=2_147_483_647)
        actor_id = self._validate_id(actor_id, "Ticket closer ID")
        if not isinstance(transcript, str):
            raise ValueError("Ticket transcript must be a string.")
        current = await self.session.scalar(select(CommunityTicket).where(
            CommunityTicket.id == ticket_id,
            CommunityTicket.status == "open",
        ).with_for_update())
        if current is None:
            return False
        current.status, current.closed_by = "closed", actor_id
        current.transcript, current.closed_at = transcript, datetime.now(UTC)
        await self.session.commit()
        return True
