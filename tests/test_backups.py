from calypsa.backups import canonical_json, payload_checksum

def test_backup_checksum_is_stable_for_key_order():
    left = {"schema_version": 1, "tables": {"a": [{"x": 1, "y": 2}]}}
    right = {"tables": {"a": [{"y": 2, "x": 1}]}, "schema_version": 1}
    assert canonical_json(left) == canonical_json(right)
    assert payload_checksum(left) == payload_checksum(right)

def test_backup_checksum_detects_payload_changes():
    original = {"schema_version": 1, "tables": {"guild_settings": []}}
    changed = {"schema_version": 1, "tables": {"guild_settings": [{"is_enabled": False}]}}
    assert payload_checksum(original) != payload_checksum(changed)

from calypsa.backups import classify_backup_row


def test_preview_marks_exact_single_match_unchanged():
    saved = {"id": 1, "guild_id": 10, "name": "Admin"}
    assert classify_backup_row(saved, [saved.copy()], (("id",), ("guild_id", "name"))) == "unchanged"


def test_preview_marks_partial_unique_collision_as_conflict():
    saved = {"id": 1, "guild_id": 10, "name": "Admin"}
    current = {"id": 2, "guild_id": 10, "name": "Admin"}
    assert classify_backup_row(saved, [current], (("id",), ("guild_id", "name"))) == "conflict"


def test_preview_marks_multiple_matching_records_as_conflict():
    saved = {"id": 1, "guild_id": 10, "name": "Admin"}
    other = {"id": 1, "guild_id": 10, "name": "Moderator"}
    assert classify_backup_row(saved, [saved.copy(), other], (("id",), ("guild_id", "name"))) == "conflict"


def test_preview_marks_nonmatching_record_as_additive():
    saved = {"id": 1, "guild_id": 10, "name": "Admin"}
    current = {"id": 2, "guild_id": 10, "name": "Moderator"}
    assert classify_backup_row(saved, [current], (("id",), ("guild_id", "name"))) == "would_add"
