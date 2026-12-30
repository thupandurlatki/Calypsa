from __future__ import annotations

import re
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_release_documentation_tracks_latest_roadmap_part() -> None:
    roadmap = (ROOT / "docs" / "IMPLEMENTATION_ROADMAP.md").read_text(encoding="utf-8")
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    checklist = (ROOT / "docs" / "RELEASE_CHECKLIST.md").read_text(encoding="utf-8")

    roadmap_parts = [
        int(match)
        for match in re.findall(r"^### Part (\d+) — ", roadmap, flags=re.MULTILINE)
    ]
    assert roadmap_parts, "The implementation roadmap must contain numbered parts."
    latest_part = max(roadmap_parts)
    assert roadmap_parts == sorted(set(roadmap_parts)), (
        "Roadmap part headings must be unique and strictly increasing."
    )

    status = re.search(
        r"Phase 16 Release Verification through Part (\d+) implemented[.]", readme,
    )
    assert status is not None, "README must expose the Phase 16 release-status marker."

    checklist_sections = {
        int(match.group(1)): match.group(2)
        for match in re.finditer(
            r"^## [^\n]*Part (\d+)(?:\D|$)(.*?)(?=^## |\Z)",
            checklist,
            flags=re.MULTILINE | re.DOTALL,
        )
    }
    assert latest_part in checklist_sections, (
        "Release checklist must include an entry for the latest roadmap part."
    )
    completed_parts = {
        part
        for part, section in checklist_sections.items()
        if not re.search(r"^\s*- \[ \] ", section, flags=re.MULTILINE)
    }
    assert completed_parts, "The release checklist must contain at least one completed part."
    latest_completed_part = max(completed_parts)
    assert latest_completed_part <= latest_part
    assert int(status.group(1)) == latest_completed_part, (
        "README Phase 16 status must match the latest part whose release checklist is complete."
    )
    assert re.search(
        rf"^### Part {latest_part} — ",
        readme,
        flags=re.MULTILINE,
    ), "README release history must include the latest numbered roadmap part."

    latest_checklist = checklist_sections[latest_part]
    if latest_part > latest_completed_part:
        assert re.search(
            r"^\s*- \[ \] ",
            latest_checklist,
            flags=re.MULTILINE,
        ), "An in-progress latest roadmap part must retain open release checklist tasks."


def test_roadmap_overviews_do_not_mark_shipped_work_as_future() -> None:
    roadmap = (ROOT / "docs" / "IMPLEMENTATION_ROADMAP.md").read_text(encoding="utf-8")
    community_overview = roadmap.split("## Phase 10 Part 2 progress", maxsplit=1)[0]
    moderation_overview = roadmap.split("## Phase 11 — Advanced moderation (Part 2)", maxsplit=1)[0]

    assert "Giveaway workflows, ticket panels" not in community_overview
    assert "Warning escalation policies, richer case notes" not in moderation_overview
    assert "Reaction-based giveaway creation" in community_overview
    assert "Interactive ticket panels are implemented in Part 745" in community_overview
    assert "richer poll closing is implemented in Parts 739 and 743" in community_overview
    assert "interactive ticket panels are implemented in Part 745; richer poll closing is implemented in Part 739" in roadmap
    assert "staff report resolution is implemented in Part 738" in community_overview
    assert "Warning escalation policies and private case notes" in moderation_overview
    assert "configurable per-rule AutoMod punishment actions" in moderation_overview
