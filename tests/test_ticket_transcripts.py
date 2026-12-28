from datetime import UTC, datetime
from types import SimpleNamespace

from calypsa.ticket_transcripts import build_ticket_transcript


class _FakeEmbed:
    def to_dict(self):
        return {"title": "Staff update", "description": "A complete embed payload"}


def test_ticket_transcript_includes_escaped_message_attachment_and_embed_metadata():
    message = SimpleNamespace(
        created_at=datetime(2026, 12, 28, tzinfo=UTC),
        author=SimpleNamespace(id=123),
        content="Please review @everyone and <@456>.",
        attachments=[SimpleNamespace(filename="evidence.png", size=2048, url="https://cdn.example/evidence.png")],
        embeds=[_FakeEmbed()],
    )

    transcript = build_ticket_transcript([message])

    assert "2026-12-28T00:00:00+00:00" in transcript
    assert "123" in transcript
    assert "@\u200beveryone" in transcript
    assert "<@456>" in transcript  # discord.py escapes @everyone/@here, not explicit user mentions
    assert "Attachment: evidence.png (2048 bytes) — https://cdn.example/evidence.png" in transcript
    assert '"title": "Staff update"' in transcript
    assert "A complete embed payload" in transcript


def test_ticket_transcript_preserves_long_message_content_without_truncation():
    content = "ticket detail " * 3000
    message = SimpleNamespace(
        created_at=datetime(2026, 12, 28, tzinfo=UTC),
        author=SimpleNamespace(id=789),
        content=content,
        attachments=(),
        embeds=(),
    )

    transcript = build_ticket_transcript([message])
    assert content in transcript
    assert len(transcript) > 30000
