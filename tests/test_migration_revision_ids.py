from __future__ import annotations

import ast
from pathlib import Path


def test_alembic_revision_ids_fit_version_column_and_down_revisions_resolve():
    migration_dir = Path(__file__).resolve().parents[1] / "alembic" / "versions"
    revisions: dict[str, str | None] = {}

    for path in sorted(migration_dir.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        values: dict[str, object] = {}
        for node in tree.body:
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Name):
                        try:
                            values[target.id] = ast.literal_eval(node.value)
                        except (ValueError, TypeError):
                            if isinstance(node.value, ast.Name) and node.value.id in values:
                                values[target.id] = values[node.value.id]
        revision = values.get("revision")
        down_revision = values.get("down_revision")
        assert isinstance(revision, str), f"{path.name} must define a string revision"
        assert len(revision) <= 32, f"{path.name} revision exceeds alembic_version.version_num"
        assert revision not in revisions, f"Duplicate Alembic revision: {revision}"
        if down_revision is not None:
            assert isinstance(down_revision, str)
            assert len(down_revision) <= 32
        revisions[revision] = down_revision

    for revision, down_revision in revisions.items():
        if down_revision is not None:
            assert down_revision in revisions, (
                f"Migration {revision} references missing down_revision {down_revision}"
            )
