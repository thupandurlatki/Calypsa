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
