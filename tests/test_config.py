from __future__ import annotations
import pytest
from calypsa.config import Settings, _database_url

def test_postgres_url_is_normalized_for_asyncpg() -> None:
    assert _database_url("postgres://user:pass@localhost:5432/app") == "postgresql+asyncpg://user:pass@localhost:5432/app"

def test_empty_database_url_disables_persistence() -> None:
    assert _database_url("") is None

def test_non_postgres_database_url_is_rejected() -> None:
    with pytest.raises(RuntimeError, match="PostgreSQL"):
        _database_url("mysql://localhost/app")

def test_command_prefix_defaults_to_semicolon_and_can_be_overridden(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("calypsa.config.load_dotenv", lambda: None)
    monkeypatch.setenv("DISCORD_TOKEN", "test-token")
    monkeypatch.delenv("COMMAND_PREFIX", raising=False)
    assert Settings.from_env().command_prefix == ";"
    monkeypatch.setenv("COMMAND_PREFIX", "?")
    assert Settings.from_env().command_prefix == "?"


def test_settings_require_discord_token(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("calypsa.config.load_dotenv", lambda: None)
    monkeypatch.delenv("DISCORD_TOKEN", raising=False)
    with pytest.raises(RuntimeError, match="DISCORD_TOKEN"):
        Settings.from_env()


def test_health_alert_owner_id_is_optional_and_validated(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("calypsa.config.load_dotenv", lambda: None)
    monkeypatch.setenv("DISCORD_TOKEN", "test-token")
    monkeypatch.delenv("HEALTH_ALERT_OWNER_ID", raising=False)
    assert Settings.from_env().health_alert_owner_id is None
    monkeypatch.setenv("HEALTH_ALERT_OWNER_ID", "123456789")
    assert Settings.from_env().health_alert_owner_id == 123456789
    monkeypatch.setenv("HEALTH_ALERT_OWNER_ID", "not-a-number")
    with pytest.raises(RuntimeError, match="HEALTH_ALERT_OWNER_ID"):
        Settings.from_env()


def test_audit_outbox_retention_defaults_and_overrides(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("calypsa.config.load_dotenv", lambda: None)
    monkeypatch.setenv("DISCORD_TOKEN", "test-token")
    settings = Settings.from_env()
    assert settings.audit_outbox_delivered_retention_days == 30
    assert settings.audit_outbox_failed_retention_days == 90
    assert settings.audit_outbox_cleanup_interval_seconds == 3600
    assert settings.audit_outbox_cleanup_batch_size == 500

    monkeypatch.setenv("AUDIT_OUTBOX_DELIVERED_RETENTION_DAYS", "14")
    monkeypatch.setenv("AUDIT_OUTBOX_FAILED_RETENTION_DAYS", "60")
    monkeypatch.setenv("AUDIT_OUTBOX_CLEANUP_INTERVAL_SECONDS", "7200")
    monkeypatch.setenv("AUDIT_OUTBOX_CLEANUP_BATCH_SIZE", "1000")
    settings = Settings.from_env()
    assert settings.audit_outbox_delivered_retention_days == 14
    assert settings.audit_outbox_failed_retention_days == 60
    assert settings.audit_outbox_cleanup_interval_seconds == 7200
    assert settings.audit_outbox_cleanup_batch_size == 1000


@pytest.mark.parametrize(
    "name,value",
    [
        ("AUDIT_OUTBOX_DELIVERED_RETENTION_DAYS", "0"),
        ("AUDIT_OUTBOX_FAILED_RETENTION_DAYS", "10"),
        ("AUDIT_OUTBOX_CLEANUP_INTERVAL_SECONDS", "30"),
        ("AUDIT_OUTBOX_CLEANUP_BATCH_SIZE", "5001"),
        ("AUDIT_OUTBOX_CLEANUP_BATCH_SIZE", "invalid"),
    ],
)
def test_audit_outbox_retention_settings_reject_unsafe_values(
    monkeypatch: pytest.MonkeyPatch, name: str, value: str
) -> None:
    monkeypatch.setattr("calypsa.config.load_dotenv", lambda: None)
    monkeypatch.setenv("DISCORD_TOKEN", "test-token")
    monkeypatch.setenv(name, value)
    with pytest.raises(RuntimeError, match="Audit outbox retention"):
        Settings.from_env()



def test_command_sync_force_defaults_false_and_is_validated(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("calypsa.config.load_dotenv", lambda: None)
    monkeypatch.setenv("DISCORD_TOKEN", "test-token")
    monkeypatch.delenv("COMMAND_SYNC_FORCE", raising=False)
    assert Settings.from_env().force_command_sync is False
    monkeypatch.setenv("COMMAND_SYNC_FORCE", "true")
    assert Settings.from_env().force_command_sync is True
    monkeypatch.setenv("COMMAND_SYNC_FORCE", "sometimes")
    with pytest.raises(RuntimeError, match="COMMAND_SYNC_FORCE"):
        Settings.from_env()
