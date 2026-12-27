"""Formatting helpers for the complete, paginated RBAC permission catalog."""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence


def permission_catalog_pages(
    catalog: Sequence[str], *, page_size: int = 20,
) -> tuple[tuple[str, ...], ...]:
    """Return stable pages covering every unique permission key exactly once."""
    if type(page_size) is not int or page_size < 1:
        raise ValueError("page_size must be a positive integer.")
    if not isinstance(catalog, Sequence) or isinstance(catalog, (str, bytes, bytearray)):
        raise ValueError("catalog must be a sequence of permission-key strings.")
    if any(not isinstance(key, str) or not key or key != key.strip() for key in catalog):
        raise ValueError("catalog entries must be non-empty, trimmed permission-key strings.")
    keys = tuple(sorted(set(catalog)))
    return tuple(
        keys[offset:offset + page_size]
        for offset in range(0, len(keys), page_size)
    )


def format_permission_catalog_page(
    catalog: Sequence[str], page: int, *, page_size: int = 20,
) -> tuple[str, str, int]:
    """Build a Discord-safe title/description and total-page count."""
    if type(page) is not int:
        raise ValueError("page must be an integer.")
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
    description = "\n".join(lines).strip() or "No permissions are registered."
    return f"Permission Catalog · Page {page}/{total}", description, total



def permission_autocomplete_matches(
    catalog: Sequence[str], current: str, *, limit: int = 25,
) -> tuple[str, ...]:
    """Return the most relevant matching keys within Discord's 25-choice limit.

    A blank query cannot display an entire 40+ item catalog in one Discord
    autocomplete response. Prefix, namespace, segment and substring searches
    make every key individually discoverable as the user types.
    """
    if not isinstance(catalog, Sequence) or isinstance(catalog, (str, bytes, bytearray)):
        raise ValueError("catalog must be a sequence of permission-key strings.")
    if any(not isinstance(key, str) or not key or key != key.strip() for key in catalog):
        raise ValueError("catalog entries must be non-empty, trimmed permission-key strings.")
    if not isinstance(current, str):
        raise ValueError("Autocomplete query must be a string.")
    if type(limit) is not int or not 1 <= limit <= 25:
        raise ValueError("Autocomplete limit must be an integer between 1 and 25.")
    # Discord limits autocomplete values to 100 characters. Keep longer
    # registered keys in the paginated catalog but do not emit invalid choices.
    keys = tuple(dict.fromkeys(key for key in catalog if len(key) <= 100))
    key_order = {key: index for index, key in enumerate(keys)}
    query = current.strip().casefold()
    if not query:
        return keys[:limit]

    def rank(key: str) -> tuple[int, int]:
        folded = key.casefold()
        segments = folded.split(".")
        if folded == query:
            return 0, key_order[key]
        if folded.startswith(query):
            return 1, key_order[key]
        if any(segment.startswith(query) for segment in segments[1:]):
            return 2, key_order[key]
        return 3, key_order[key]

    matches = [key for key in keys if query in key.casefold()]
    return tuple(sorted(matches, key=rank)[:limit])


def format_permission_catalog_navigation(
    page: int, total: int, *, command_prefix: str,
) -> str:
    """Return an actionable next/previous hint without looping on the last page."""
    if type(page) is not int or type(total) is not int or total < 1 or not 1 <= page <= total:
        raise ValueError("page must be between 1 and the positive total page count.")
    if not isinstance(command_prefix, str) or not command_prefix.strip():
        raise ValueError("command_prefix must be a non-empty string.")
    if page < total:
        return f"Next: {command_prefix}{page + 1}"
    if page > 1:
        return f"Previous: {command_prefix}{page - 1}"
    return "End of catalog"
