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
