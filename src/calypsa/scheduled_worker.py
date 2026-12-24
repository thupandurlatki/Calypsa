"""Supervised worker for explicitly registered scheduled job handlers.

For Discord message sends, the worker persists a delivery-start marker before
calling the API. If the outcome becomes ambiguous, it stops automatic retries
and marks the job delivery_unknown rather than risking a duplicate. Other
registered handlers retain bounded at-least-once retries.
"""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

import discord

from calypsa.database import Database
from calypsa.massban_approvals import MassbanApprovalError, execute_approved_massban
from calypsa.scheduler import SchedulerError, SchedulerService

if TYPE_CHECKING:
    from discord.ext.commands import Bot

log = logging.getLogger(__name__)

JobHandler = Callable[[int, dict[str, object], int], Awaitable[int | None]]


@dataclass(frozen=True, slots=True)
class ClaimedJob:
    id: int
    guild_id: int
    job_type: str
    payload: dict[str, object]
    lease_token: str


class ScheduledJobWorker:
    """Polls the durable queue and dispatches only registered handlers."""

    def __init__(
        self,
        bot: Bot,
        database: Database,
        *,
        poll_interval: float = 3.0,
        lease_seconds: int = 120,
        batch_size: int = 5,
    ) -> None:
        if poll_interval < 0.5 or poll_interval > 60:
            raise ValueError("Poll interval must be between 0.5 and 60 seconds.")
        if not 30 <= lease_seconds <= 900:
            raise ValueError("Lease duration must be between 30 and 900 seconds.")
        if not 1 <= batch_size <= 20:
            raise ValueError("Batch size must be between 1 and 20.")
        self.bot = bot
        self.database = database
        self.poll_interval = poll_interval
        self.lease_seconds = lease_seconds
        self.batch_size = batch_size
        self.handlers: dict[str, JobHandler] = {
            "send_message": self._send_message,
            "massban_execute": self._execute_approved_massban,
        }
        self._stopping = asyncio.Event()
        self._last_retention_cleanup = 0.0

    def register(self, job_type: str, handler: JobHandler) -> None:
        """Register a trusted handler at startup; never from job payload data."""
        if not job_type or not job_type.replace("_", "").isalnum() or len(job_type) > 50:
            raise ValueError("Invalid scheduled job type.")
        if job_type in self.handlers:
            raise ValueError(f"Handler already registered for job type: {job_type}")
        self.handlers[job_type] = handler

    async def _send_message(self, guild_id: int, payload: dict[str, object], job_id: int) -> int:
        channel_id = payload.get("channel_id")
        content = payload.get("content")
        if not isinstance(channel_id, int) or isinstance(channel_id, bool) or channel_id <= 0:
            raise SchedulerError("Scheduled message has an invalid channel ID.")
        if not isinstance(content, str) or not content.strip() or len(content) > 2000:
            raise SchedulerError("Scheduled message content must contain 1–2000 characters.")

        guild = self.bot.get_guild(guild_id)
        if guild is None:
            raise SchedulerError("Target server is unavailable.")
        channel_lookup = getattr(guild, "get_channel_or_thread", guild.get_channel)
        channel = channel_lookup(channel_id)
        if channel is None or not callable(getattr(channel, "send", None)):
            raise SchedulerError("Target channel is unavailable or cannot receive messages.")
        channel_guild = getattr(channel, "guild", None)
        if channel_guild is None or channel_guild.id != guild_id:
            raise SchedulerError("Target channel does not belong to the scheduled server.")
        message = await channel.send(
            content,
            allowed_mentions=discord.AllowedMentions.none(),
        )
        message_id = getattr(message, "id", None)
        if not isinstance(message_id, int) or isinstance(message_id, bool):
            raise RuntimeError("Discord did not return a message ID after sending.")
        return message_id

    async def _execute_approved_massban(
        self, guild_id: int, payload: dict[str, object], job_id: int,
    ) -> None:
        """Hand an independently approved dashboard massban to the bot's live Discord client."""
        request_id = payload.get("request_id")
        reviewer_id = payload.get("reviewer_id")
        if (
            type(request_id) is not int or request_id <= 0
            or type(reviewer_id) is not int or reviewer_id <= 0
        ):
            raise SchedulerError("Dashboard massban execution payload is invalid.")
        guild = self.bot.get_guild(guild_id)
        if guild is None:
            raise SchedulerError("Target server is not currently available to Calypsa.")
        reviewer = guild.get_member(reviewer_id)
        if reviewer is None:
            try:
                reviewer = await guild.fetch_member(reviewer_id)
            except discord.NotFound:
                raise SchedulerError("The approving reviewer is no longer in the server.") from None
        if self.database is None:
            raise SchedulerError("Database is unavailable for massban execution.")
        try:
            outcome = await execute_approved_massban(
                self.database, guild=guild, reviewer=reviewer, request_id=request_id,
            )
        except MassbanApprovalError as exc:
            raise SchedulerError(str(exc)) from None
        if outcome is None:
            raise SchedulerError(
                "Approved massban could not be claimed; inspect its state and reviewer permissions."
            )
        status, results = outcome
        succeeded = sum(item.get("status") == "completed" for item in results)
        log.info(
            "Dashboard massban job %s finished for guild %s: request=%s status=%s targets=%s completed=%s",
            job_id, guild_id, request_id, status, len(results), succeeded,
        )

    async def _claim(self) -> list[ClaimedJob]:
        async with self.database.session() as session:
            async with session.begin():
                jobs = await SchedulerService(session).claim_due(
                    limit=self.batch_size,
                    lease_seconds=self.lease_seconds,
                )
                claimed = [
                    ClaimedJob(
                        id=job.id,
                        guild_id=job.guild_id,
                        job_type=job.job_type,
                        payload=dict(job.payload),
                        lease_token=job.lease_token or "",
                    )
                    for job in jobs
                ]
        return claimed

    async def _finish(
        self, job: ClaimedJob, *, error: Exception | None = None,
        delivered_message_id: int | None = None, delivery_unknown: bool = False,
    ) -> None:
        async with self.database.session() as session:
            async with session.begin():
                service = SchedulerService(session)
                if delivery_unknown and error is not None:
                    accepted = await service.mark_delivery_unknown(
                        job_id=job.id, lease_token=job.lease_token,
                        error=type(error).__name__,
                    )
                elif error is None:
                    accepted = await service.complete(
                        job_id=job.id,
                        lease_token=job.lease_token,
                        delivered_message_id=(
                            delivered_message_id if job.job_type == "send_message" else None
                        ),
                    )
                else:
                    accepted = await service.fail(
                        job_id=job.id,
                        lease_token=job.lease_token,
                        error=type(error).__name__,
                    )
                if not accepted:
                    log.warning(
                        "Scheduled job %s could not be finalized because its lease is no longer valid.",
                        job.id,
                    )

    async def run_once(self) -> int:
        """Claim and process one bounded batch; useful for tests and operations."""
        jobs = await self._claim()
        for job in jobs:
            handler = self.handlers.get(job.job_type)
            try:
                if handler is None:
                    raise SchedulerError("No handler is registered for this job type.")
                if job.job_type == "send_message":
                    async with self.database.session() as session:
                        async with session.begin():
                            started = await SchedulerService(session).mark_delivery_started(
                                job_id=job.id, lease_token=job.lease_token,
                            )
                    if not started:
                        log.warning("Scheduled message job %s lost its lease before delivery began.", job.id)
                        continue
                delivered_message_id = await handler(job.guild_id, job.payload, job.id)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.error(
                    "Scheduled job %s failed with %s.",
                    job.id,
                    type(exc).__name__,
                )
                ambiguous = (
                    job.job_type == "send_message"
                    and not isinstance(exc, SchedulerError)
                    and not (isinstance(exc, discord.HTTPException) and 400 <= exc.status < 500)
                )
                await self._finish(job, error=exc, delivery_unknown=ambiguous)
            else:
                await self._finish(job, delivered_message_id=delivered_message_id)
        return len(jobs)

    async def _cleanup_terminal_jobs(self) -> int:
        """Run bounded 90-day terminal-job retention without deleting audit logs."""
        async with self.database.session() as session:
            async with session.begin():
                return await SchedulerService(session).cleanup_terminal_jobs(
                    batch_size=100,
                    retention_days=90,
                )

    async def run(self) -> None:
        """Long-running supervised polling loop; safe to cancel during shutdown."""
        await self.bot.wait_until_ready()
        log.info("Scheduled job worker started.")
        try:
            while not self._stopping.is_set() and not self.bot.is_closed():
                try:
                    loop_time = asyncio.get_running_loop().time()
                    if loop_time - self._last_retention_cleanup >= 6 * 60 * 60:
                        removed = await self._cleanup_terminal_jobs()
                        self._last_retention_cleanup = loop_time
                        if removed:
                            log.info("Scheduled-job retention removed %s old terminal jobs.", removed)
                    processed = await self.run_once()
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    log.error("Scheduled job worker polling cycle failed (%s).", type(exc).__name__)
                    processed = 0
                if processed == 0:
                    try:
                        await asyncio.wait_for(
                            self._stopping.wait(),
                            timeout=self.poll_interval,
                        )
                    except TimeoutError:
                        pass
        finally:
            log.info("Scheduled job worker stopped.")

    def stop(self) -> None:
        self._stopping.set()
