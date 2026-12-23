import pytest

from calypsa.permission_catalog import (
    format_permission_catalog_page,
    permission_catalog_pages,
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
