"""Environment-backed application settings."""
from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Settings:
    discord_token: str
    log_level: str = "INFO"
    command_prefix: str = "!"
    dev_guild_id: int | None = None

    @classmethod
    def from_env(cls) -> "Settings":
        token = os.getenv("DISCORD_TOKEN", "").strip()
        if not token:
            raise RuntimeError(
                "DISCORD_TOKEN is missing. Set it in your deployment environment; "
                "never commit bot tokens to source control."
            )

        raw_guild_id = os.getenv("DEV_GUILD_ID", "").strip()
        try:
            guild_id = int(raw_guild_id) if raw_guild_id else None
        except ValueError as exc:
            raise RuntimeError("DEV_GUILD_ID must be a numeric Discord server ID.") from exc

        return cls(
            discord_token=token,
            log_level=os.getenv("LOG_LEVEL", "INFO").upper(),
            command_prefix=os.getenv("COMMAND_PREFIX", "!"),
            dev_guild_id=guild_id,
        )
