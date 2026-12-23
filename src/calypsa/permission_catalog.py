"""Formatting helpers for the complete, paginated RBAC permission catalog."""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence


def permission_catalog_pages(
    catalog: Sequence[str], *, page_size: int = 20,
) -> tuple[tuple[str, ...], ...]:
    """Return stable pages covering every unique permission key exactly once."""
    if page_size < 1:
        raise ValueError("page_size must be positive")
    keys = tuple(sorted(set(catalog)))
    return tuple(
        keys[offset:offset + page_size]
        for offset in range(0, len(keys), page_size)
    )


def format_permission_catalog_page(
    catalog: Sequence[str], page: int, *, page_size: int = 20,
) -> tuple[str, str, int]:
    """Build a Discord-safe title/description and total-page count."""
    pages = permission_catalog_pages(catalog, page_size=page_size)
    total = max(1, len(pages))
    if page < 1 or page > total:
        raise ValueError(f"Page must be between 1 and {total}.")
    grouped: dict[str, list[str]] = defaultdict(list)
    for key in pages[page - 1]:
        namespace = key.split(".", 1)[0] if "." in key else "other"
        grouped[namespace].append(key)
    lines = []
    for namespace in sorted(grouped):
        lines.append(f"**{namespace}**")
        lines.extend(f"\u2022 `{key}`" for key in grouped[namespace])
        lines.append("")
    description = "\\n".join(lines).strip() or "No permissions are registered."
    return f"Permission Catalog · Page {page}/{total}", description, total
