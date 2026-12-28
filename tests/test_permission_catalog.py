import pytest

from calypsa.permission_catalog import (
    format_permission_catalog_page,
    permission_catalog_pages,
    permission_autocomplete_matches,
)
from calypsa.rbac import RBAC_PERMISSION_CATALOG


def test_catalog_pages_cover_every_permission_once():
    catalog = ("moderation.warn", "logs.view", "voice.test", "moderation.warn")
    pages = permission_catalog_pages(catalog, page_size=2)
    flattened = [key for page in pages for key in page]
    assert flattened == ["logs.view", "moderation.warn", "voice.test"]
    assert len(flattened) == len(set(flattened))


def test_catalog_page_groups_namespaces_and_reports_total():
    title, description, total = format_permission_catalog_page(
        ("security.manage", "moderation.warn", "moderation.ban"),
        1,
        page_size=2,
    )
    assert title == "Permission Catalog · Page 1/2"
    assert "**moderation**" in description
    assert "`moderation.ban`" in description
    assert total == 2


def test_catalog_rejects_invalid_page_and_page_size():
    with pytest.raises(ValueError):
        permission_catalog_pages(("logs.view",), page_size=0)
    with pytest.raises(ValueError):
        format_permission_catalog_page(("logs.view",), 2)

def test_application_catalog_has_all_40_entries_across_two_pages():
    assert len(RBAC_PERMISSION_CATALOG) == 40
    assert len(set(RBAC_PERMISSION_CATALOG)) == 40
    pages = permission_catalog_pages(RBAC_PERMISSION_CATALOG, page_size=20)
    assert len(pages) == 2
    assert {key for page in pages for key in page} == set(RBAC_PERMISSION_CATALOG)


def test_every_catalog_key_is_rendered_on_a_page():
    rendered = []
    for page in range(1, 3):
        _, description, _ = format_permission_catalog_page(
            RBAC_PERMISSION_CATALOG, page, page_size=20,
        )
        assert len(description) <= 4096
        rendered.append(description)
    combined = "\\n".join(rendered)
    assert all(f"`{key}`" in combined for key in RBAC_PERMISSION_CATALOG)


def test_permission_autocomplete_respects_discord_limit_and_keeps_all_keys_searchable():
    assert len(permission_autocomplete_matches(RBAC_PERMISSION_CATALOG, "")) == 25
    for key in RBAC_PERMISSION_CATALOG:
        matches = permission_autocomplete_matches(RBAC_PERMISSION_CATALOG, key)
        assert len(matches) <= 25
        assert key in matches


def test_permission_autocomplete_prioritizes_exact_prefix_and_namespace_matches():
    catalog = (
        "moderation.timeout",
        "security.manage",
        "moderation.warn",
        "automation.manage",
        "logs.view",
        "moderation.warning_policy.manage",
    )
    assert permission_autocomplete_matches(catalog, "moderation.warn")[0] == "moderation.warn"
    assert permission_autocomplete_matches(catalog, "moderation") == (
        "moderation.timeout",
        "moderation.warn",
        "moderation.warning_policy.manage",
    )
    assert permission_autocomplete_matches(catalog, "warning") == (
        "moderation.warning_policy.manage",
    )


@pytest.mark.parametrize("query", [None, 1, True])
def test_permission_autocomplete_rejects_non_string_queries(query):
    with pytest.raises(ValueError, match="query must be a string"):
        permission_autocomplete_matches(RBAC_PERMISSION_CATALOG, query)


@pytest.mark.parametrize("limit", [0, 26, True, 1.5])
def test_permission_autocomplete_rejects_limits_outside_discord_cap(limit):
    with pytest.raises(ValueError, match="between 1 and 25"):
        permission_autocomplete_matches(RBAC_PERMISSION_CATALOG, "mod", limit=limit)


@pytest.mark.parametrize("page_size", [True, False, 1.5, "20", 0, -1])
def test_catalog_rejects_non_integer_or_non_positive_page_sizes(page_size):
    with pytest.raises(ValueError, match="positive integer"):
        permission_catalog_pages(("logs.view",), page_size=page_size)


@pytest.mark.parametrize("page", [True, False, 1.5, "1", None])
def test_catalog_page_rejects_non_integer_page_values(page):
    with pytest.raises(ValueError, match="page must be an integer"):
        format_permission_catalog_page(("logs.view",), page)


@pytest.mark.parametrize("catalog", ["logs.view", [None], [""], [" logs.view"], [1]])
def test_catalog_rejects_malformed_catalog_sequences(catalog):
    with pytest.raises(ValueError, match="catalog"):
        permission_catalog_pages(catalog)



def test_catalog_navigation_points_forward_then_back_from_the_last_page():
    from calypsa.permission_catalog import format_permission_catalog_navigation

    assert format_permission_catalog_navigation(
        1, 2, command_prefix=";permission-catalog ",
    ) == "Next: ;permission-catalog 2"
    assert format_permission_catalog_navigation(
        2, 2, command_prefix="/permission-catalog page:",
    ) == "Previous: /permission-catalog page:1"


def test_single_page_catalog_has_no_fake_next_page():
    from calypsa.permission_catalog import format_permission_catalog_navigation

    assert format_permission_catalog_navigation(
        1, 1, command_prefix=";permission-catalog ",
    ) == "End of catalog"


@pytest.mark.parametrize(
    ("page", "total", "command_prefix"),
    [(0, 2, ";permission-catalog "), (3, 2, ";permission-catalog "), (1, 0, ";permission-catalog "), (1, 1, "")],
)
def test_catalog_navigation_rejects_invalid_page_bounds_and_command_prefix(page, total, command_prefix):
    from calypsa.permission_catalog import format_permission_catalog_navigation

    with pytest.raises(ValueError):
        format_permission_catalog_navigation(page, total, command_prefix=command_prefix)


@pytest.mark.parametrize("catalog", ["moderation.warn", b"logs.view", bytearray(b"logs.view"), None, [None], [""], [" logs.view"], [1]])
def test_permission_autocomplete_rejects_malformed_catalog_sequences(catalog):
    with pytest.raises(ValueError, match="catalog"):
        permission_autocomplete_matches(catalog, "")


def test_permission_autocomplete_skips_values_discord_cannot_represent():
    too_long = "moderation." + ("x" * 100)
    matches = permission_autocomplete_matches(("logs.view", too_long), "")
    assert matches == ("logs.view",)


def test_permission_autocomplete_ranking_uses_stable_catalog_order_for_ties():
    catalog = ("moderation.timeout", "moderation.warn", "moderation.ban")
    assert permission_autocomplete_matches(catalog, "moderation") == catalog
