from __future__ import annotations

import asyncio

import discord
import pytest

from calypsa.audit_logging import AuditNotificationDispatcher


class FakeAuditChannel:
    def __init__(self, channel_id: int = 123) -> None:
        self.id = channel_id
        self.sent: list[discord.Embed] = []

    async def send(self, *, embed: discord.Embed, allowed_mentions: discord.AllowedMentions) -> None:
        self.sent.append(embed)


@pytest.mark.asyncio
async def test_audit_dispatcher_delivers_queued_events_in_order() -> None:
    dispatcher = AuditNotificationDispatcher(max_queue_size=5, min_interval=0)
    channel = FakeAuditChannel()
    first = discord.Embed(title="Message Deleted")
    second = discord.Embed(title="Member Joined")

    assert dispatcher.enqueue(channel, first)
    assert dispatcher.enqueue(channel, second)
    task = asyncio.create_task(dispatcher.run())
    try:
        await dispatcher.drain(timeout=1)
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    assert [embed.title for embed in channel.sent] == ["Message Deleted", "Member Joined"]
    assert dispatcher.delivered == 2
    assert dispatcher.failed == 0
    assert dispatcher.pending == 0


def test_audit_dispatcher_bounds_queue_and_counts_dropped_notifications() -> None:
    dispatcher = AuditNotificationDispatcher(max_queue_size=1, min_interval=0)
    channel = FakeAuditChannel()

    assert dispatcher.enqueue(channel, discord.Embed(title="First"))
    assert not dispatcher.enqueue(channel, discord.Embed(title="Second"))
    assert dispatcher.pending == 1
    assert dispatcher.dropped == 1


@pytest.mark.asyncio
async def test_audit_dispatcher_continues_after_channel_send_failure() -> None:
    class FailingChannel(FakeAuditChannel):
        async def send(self, *, embed: discord.Embed, allowed_mentions: discord.AllowedMentions) -> None:
            raise discord.Forbidden(response=None, message="forbidden")

    dispatcher = AuditNotificationDispatcher(max_queue_size=2, min_interval=0)
    channel = FailingChannel()
    assert dispatcher.enqueue(channel, discord.Embed(title="Unavailable"))
    task = asyncio.create_task(dispatcher.run())
    try:
        await dispatcher.drain(timeout=1)
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    assert dispatcher.failed == 1
    assert dispatcher.pending == 0
