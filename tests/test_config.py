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
