"""Giveaway and private-ticket persistence services."""
from __future__ import annotations

import random
from datetime import UTC, datetime, timedelta
from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from calypsa.models import CommunityGiveaway, CommunityTicket, GuildTicketSettings


class CommunityWorkflowService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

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
        clean = prize.strip()
        if not clean or len(clean) > 200:
            raise ValueError("Prize must contain 1–200 characters.")
        if not 1 <= winners <= 10:
            raise ValueError("Winner count must be between 1 and 10.")
        if duration < timedelta(minutes=1) or duration > timedelta(days=30):
            raise ValueError("Duration must be between 1 minute and 30 days.")
        item = CommunityGiveaway(guild_id=guild_id, channel_id=channel_id, message_id=message_id,
            host_id=host_id, prize=clean, winner_count=winners, ends_at=datetime.now(UTC) + duration)
        self.session.add(item)
        await self.session.commit()
        return item

    async def giveaway(self, guild_id: int, giveaway_id: int) -> CommunityGiveaway | None:
        return await self.session.scalar(select(CommunityGiveaway).where(
            CommunityGiveaway.guild_id == guild_id, CommunityGiveaway.id == giveaway_id
        ).with_for_update())

    async def due_giveaways(
        self, *, after: tuple[datetime, int] | None = None, limit: int = 50,
    ) -> list[CommunityGiveaway]:
        if not 1 <= limit <= 500:
            raise ValueError("Giveaway page size must be between 1 and 500.")
        statement = select(CommunityGiveaway).where(
            CommunityGiveaway.announcement_sent_at.is_(None),
            CommunityGiveaway.ends_at <= datetime.now(UTC),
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

    async def join_giveaway(
        self, guild_id: int, message_id: int, user_id: int, *, allow_expired: bool = False,
    ) -> bool:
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
        if not reroll and item.ended_at is not None:
            return list(item.winners or [])
        pool = list(dict.fromkeys(int(x) for x in (item.entrants or [])))
        previous_winners = list(item.winners or [])
        if reroll:
            pool = [x for x in pool if x not in set(previous_winners)]
        selected = random.SystemRandom().sample(pool, min(item.winner_count, len(pool))) if pool else []
        item.winners = previous_winners + selected if reroll else selected
        if reroll:
            # The existing worker republishes the updated winner list on the original
            # giveaway message; keep it pending until that idempotent edit succeeds.
            item.announcement_sent_at = None
        else:
            item.ended_at = datetime.now(UTC)
        await self.session.commit()
        return selected

    async def mark_giveaway_announced(
        self, guild_id: int, giveaway_id: int, *, expected_winners: list[int],
    ) -> bool:
        item = await self.session.scalar(select(CommunityGiveaway).where(
            CommunityGiveaway.guild_id == guild_id,
            CommunityGiveaway.id == giveaway_id,
        ).with_for_update())
        if (
            item is None or item.ended_at is None or item.announcement_sent_at is not None
            or list(item.winners or []) != expected_winners
        ):
            return False
        item.announcement_sent_at = datetime.now(UTC)
        await self.session.commit()
        return True

    async def configure_tickets(self, guild_id: int, actor_id: int, category_id: int | None,
                                staff_role_id: int | None, transcript_channel_id: int | None) -> GuildTicketSettings:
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
        return await self.session.get(GuildTicketSettings, guild_id)

    async def create_ticket(self, guild_id: int, channel_id: int, opener_id: int) -> CommunityTicket:
        await self._serialize_ticket_opener(guild_id, opener_id)
        item = CommunityTicket(guild_id=guild_id, channel_id=channel_id, opener_id=opener_id)
        self.session.add(item)
        await self.session.commit()
        return item

    async def ticket(self, channel_id: int) -> CommunityTicket | None:
        return await self.session.scalar(select(CommunityTicket).where(
            CommunityTicket.channel_id == channel_id,
            CommunityTicket.status == "open",
        ).with_for_update())

    async def close_ticket(self, item: CommunityTicket, actor_id: int, transcript: str) -> bool:
        current = await self.session.scalar(select(CommunityTicket).where(
            CommunityTicket.id == item.id,
            CommunityTicket.status == "open",
        ).with_for_update())
        if current is None:
            return False
        current.status, current.closed_by = "closed", actor_id
        current.transcript, current.closed_at = transcript, datetime.now(UTC)
        await self.session.commit()
        return True
