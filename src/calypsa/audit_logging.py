"""Persistent, privacy-conscious Discord event audit logging."""
from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timezone
from collections import deque

import discord
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from calypsa.models import AuditLogEntry, GuildAuditSettings

log = logging.getLogger(__name__)


class AuditNotificationDispatcher:
    """Bounded, serialized audit-message delivery outside event handlers."""

    def __init__(self, *, max_queue_size: int = 500, min_interval: float = 1.0) -> None:
        self._queue: asyncio.Queue[tuple[discord.TextChannel, discord.Embed]] = asyncio.Queue(
            maxsize=max(1, int(max_queue_size))
        )
        self.min_interval = max(0.0, float(min_interval))
        self.dropped = 0
        self.enqueued = 0
        self.peak_pending = 0
        self.delivered = 0
        self.failed = 0
        self.retry_attempts = 0
        self.retry_exhausted = 0
        self.shutdown_drain_timeouts = 0
        self.shutdown_abandoned_pending = 0
        self.shutdown_interrupted_in_flight = 0
        self.in_flight = 0
        self.in_flight_started_at: float | None = None
        self._pending_enqueued_at: deque[float] = deque()
        self._queue_wait_samples: deque[tuple[float, float]] = deque(maxlen=100)
        self._delivery_duration_samples: deque[tuple[float, float]] = deque(maxlen=100)
        self.max_delivery_attempts = 3
        self.retry_base_seconds = 1.0
        self.retry_max_seconds = 10.0
        self.delivery_timeout_seconds = 30.0
        self.delivery_timeouts = 0
        self.last_failure_category: str | None = None
        self.last_failure_channel_id: int | None = None
        self.last_failure_at: str | None = None
        self.worker_restarts = 0

    @property
    def pending(self) -> int:
        return self._queue.qsize()

    @property
    def capacity(self) -> int:
        """Return the configured maximum number of queued notifications."""
        return self._queue.maxsize

    @property
    def oldest_pending_age_seconds(self) -> int:
        """Return the age of the oldest queued notification, or zero when empty."""
        if not self._pending_enqueued_at:
            return 0
        oldest = self._pending_enqueued_at[0]
        return max(0, int(time.monotonic() - oldest))

    @property
    def in_flight_age_seconds(self) -> int:
        """Return the age of the currently delivering notification, or zero."""
        if self.in_flight_started_at is None:
            return 0
        return max(0, int(time.monotonic() - self.in_flight_started_at))

    @staticmethod
    def _latency_metrics(samples: deque[tuple[float, float]]) -> tuple[int, float | str, float | str]:
        cutoff = time.monotonic() - 60.0
        recent = [duration for timestamp, duration in samples if timestamp >= cutoff]
        if not recent:
            return 0, "n/a", "n/a"
        return len(recent), round(sum(recent) / len(recent), 2), round(max(recent), 2)

    @property
    def queue_wait_metrics(self) -> tuple[int, float | str, float | str]:
        """Return recent queue-wait sample count, average and maximum in milliseconds."""
        return self._latency_metrics(self._queue_wait_samples)

    @property
    def delivery_duration_metrics(self) -> tuple[int, float | str, float | str]:
        """Return recent delivery-duration sample count, average and maximum in milliseconds."""
        return self._latency_metrics(self._delivery_duration_samples)

    def _record_failure(self, channel: discord.TextChannel, category: str) -> None:
        """Keep the latest bounded, non-sensitive delivery failure diagnostic."""
        self.last_failure_category = category[:50]
        self.last_failure_channel_id = int(channel.id)
        self.last_failure_at = datetime.now(timezone.utc).isoformat(timespec="seconds")

    def enqueue(self, channel: discord.TextChannel, embed: discord.Embed) -> bool:
        try:
            self._queue.put_nowait((channel, embed))
            self._pending_enqueued_at.append(time.monotonic())
            self.enqueued += 1
            self.peak_pending = max(self.peak_pending, self.pending)
            return True
        except asyncio.QueueFull:
            self.dropped += 1
            log.warning(
                "Audit notification queue is full; notification was dropped (total dropped: %d).",
                self.dropped,
            )
            return False

    def record_shutdown_drain_timeout(self) -> tuple[int, int]:
        """Record queued and active notifications left when graceful shutdown expires."""
        pending = self.pending
        in_flight = self.in_flight
        self.shutdown_drain_timeouts += 1
        self.shutdown_abandoned_pending += pending
        self.shutdown_interrupted_in_flight += in_flight
        return pending, in_flight

    async def drain(self, timeout: float = 5.0) -> None:
        """Wait briefly for pending notifications to finish during shutdown."""
        await asyncio.wait_for(self._queue.join(), timeout=max(0.0, float(timeout)))

    async def run_supervised(self, restart_delay: float = 1.0) -> None:
        """Keep the dispatcher alive after unexpected worker exits."""
        delay = max(0.1, float(restart_delay))
        while True:
            try:
                await self.run()
                self.worker_restarts += 1
                log.error(
                    "Audit notification worker exited unexpectedly; restarting (total restarts: %d).",
                    self.worker_restarts,
                )
            except asyncio.CancelledError:
                raise
            except Exception:
                self.worker_restarts += 1
                log.exception(
                    "Audit notification worker crashed; restarting (total restarts: %d).",
                    self.worker_restarts,
                )
            await asyncio.sleep(delay)

    async def run(self) -> None:
        while True:
            channel, embed = await self._queue.get()
            started_at = time.monotonic()
            enqueued_at = self._pending_enqueued_at.popleft() if self._pending_enqueued_at else started_at
            self._queue_wait_samples.append((started_at, max(0.0, started_at - enqueued_at) * 1000))
            self.in_flight = 1
            self.in_flight_started_at = started_at
            try:
                for attempt in range(1, self.max_delivery_attempts + 1):
                    try:
                        await asyncio.wait_for(
                            channel.send(
                                embed=embed,
                                allowed_mentions=discord.AllowedMentions.none(),
                            ),
                            timeout=max(0.1, float(self.delivery_timeout_seconds)),
                        )
                        self.delivered += 1
                        break
                    except asyncio.TimeoutError:
                        self._record_failure(channel, "timeout")
                        self.delivery_timeouts += 1
                        self.failed += 1
                        log.warning(
                            "Audit notification delivery timed out for channel %s after %.1fs; outcome is unknown and will not be retried.",
                            channel.id, self.delivery_timeout_seconds,
                        )
                        break
                    except discord.Forbidden:
                        self._record_failure(channel, "forbidden")
                        self.failed += 1
                        log.warning("Audit notification delivery was rejected for channel %s.", channel.id)
                        break
                    except discord.NotFound:
                        self._record_failure(channel, "not_found")
                        self.failed += 1
                        log.warning("Audit notification destination was not found for channel %s.", channel.id)
                        break
                    except discord.HTTPException as exc:
                        status = int(getattr(exc, "status", 0) or 0)
                        retryable = status == 429 or status >= 500
                        if not retryable or attempt >= self.max_delivery_attempts:
                            self._record_failure(
                                channel,
                                f"http_{status}_retry_exhausted" if retryable else f"http_{status or 'unknown'}",
                            )
                            self.failed += 1
                            if retryable and attempt >= self.max_delivery_attempts:
                                self.retry_exhausted += 1
                            log.warning(
                                "Audit notification delivery failed for channel %s (HTTP %s, attempt %d).",
                                channel.id, status or "unknown", attempt,
                            )
                            break
                        self.retry_attempts += 1
                        retry_after = getattr(exc, "retry_after", None) if status == 429 else None
                        delay = min(
                            self.retry_max_seconds,
                            max(0.0, float(retry_after)) if retry_after is not None
                            else self.retry_base_seconds * (2 ** (attempt - 1)),
                        )
                        log.warning(
                            "Transient audit notification failure for channel %s (HTTP %s); retrying in %.2fs.",
                            channel.id, status, delay,
                        )
                        await asyncio.sleep(delay)
                    except Exception:
                        self._record_failure(channel, "unexpected_error")
                        self.failed += 1
                        log.exception("Unexpected audit notification delivery failure for channel %s.", channel.id)
                        break
            finally:
                finished_at = time.monotonic()
                self._delivery_duration_samples.append(
                    (finished_at, max(0.0, finished_at - started_at) * 1000)
                )
                self.in_flight = 0
                self.in_flight_started_at = None
                self._queue.task_done()
            if self.min_interval:
                await asyncio.sleep(self.min_interval)


class AuditLogService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def record(
        self, guild_id: int, event_type: str, *, actor_id: int | None = None,
        target_id: int | None = None, channel_id: int | None = None,
        details: dict[str, object] | None = None,
    ) -> AuditLogEntry:
        if not event_type or len(event_type) > 50:
            raise ValueError("Audit event type must contain 1–50 characters.")
        entry = AuditLogEntry(
            guild_id=guild_id, event_type=event_type, actor_id=actor_id,
            target_id=target_id, channel_id=channel_id, details=details or {},
        )
        self.session.add(entry)
        await self.session.commit()
        return entry

    async def set_log_channel(self, guild_id: int, channel_id: int, actor_id: int) -> GuildAuditSettings:
        settings = await self.session.get(GuildAuditSettings, guild_id)
        if settings is None:
            settings = GuildAuditSettings(guild_id=guild_id, log_channel_id=channel_id, enabled=True, updated_by=actor_id)
            self.session.add(settings)
        else:
            settings.log_channel_id = channel_id
            settings.enabled = True
            settings.updated_by = actor_id
        await self.session.commit()
        return settings

    async def disable_notifications(self, guild_id: int, actor_id: int) -> None:
        settings = await self.session.get(GuildAuditSettings, guild_id)
        if settings is None:
            settings = GuildAuditSettings(guild_id=guild_id, enabled=False, updated_by=actor_id)
            self.session.add(settings)
        else:
            settings.enabled = False
            settings.updated_by = actor_id
        await self.session.commit()

    async def get_settings(self, guild_id: int) -> GuildAuditSettings | None:
        return await self.session.get(GuildAuditSettings, guild_id)

    async def recent(self, guild_id: int, limit: int = 15) -> list[AuditLogEntry]:
        if not 1 <= limit <= 50:
            raise ValueError("Audit history limit must be between 1 and 50.")
        result = await self.session.scalars(
            select(AuditLogEntry).where(AuditLogEntry.guild_id == guild_id)
            .order_by(AuditLogEntry.created_at.desc(), AuditLogEntry.id.desc()).limit(limit)
        )
        return list(result.all())

    async def emit(
        self, guild: discord.Guild, event_type: str, *, actor_id: int | None = None,
        target_id: int | None = None, channel_id: int | None = None,
        details: dict[str, object] | None = None,
        notification_dispatcher: AuditNotificationDispatcher | None = None,
    ) -> None:
        await self.record(
            guild.id, event_type, actor_id=actor_id, target_id=target_id,
            channel_id=channel_id, details=details,
        )
        settings = await self.get_settings(guild.id)
        if settings is None or not settings.enabled or settings.log_channel_id is None:
            return
        channel = guild.get_channel(settings.log_channel_id)
        if not isinstance(channel, discord.TextChannel):
            return
        description = "\n".join(
            "**" + key.replace("_", " ").title() + ":** " + str(value)
            for key, value in (details or {}).items()
        )[:4000] or "No additional metadata."
        embed = discord.Embed(title=event_type.replace("_", " ").title(), description=description, color=discord.Color.blurple())
        if actor_id is not None:
            embed.add_field(name="Actor", value=f"<@{actor_id}> ({actor_id})", inline=True)
        if target_id is not None:
            embed.add_field(name="Target", value=f"<@{target_id}> ({target_id})", inline=True)
        if channel_id is not None:
            embed.add_field(name="Channel", value=f"<#{channel_id}>", inline=True)
        if notification_dispatcher is not None:
            notification_dispatcher.enqueue(channel, embed)
            return
        try:
            await channel.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
        except (discord.Forbidden, discord.NotFound, discord.HTTPException):
            return
