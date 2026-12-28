"""Calypsa Discord bot entry point."""
from __future__ import annotations

import asyncio
import logging
import sys

from calypsa.bot import CalypsaBot
from calypsa.config import Settings


def configure_logging(level: str) -> None:
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
        handlers=[logging.StreamHandler(sys.stdout)],
    )


async def run() -> None:
    settings = Settings.from_env()
    configure_logging(settings.log_level)
    bot = CalypsaBot(settings)
    async with bot:
        await bot.start(settings.discord_token)


def main() -> None:
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        logging.getLogger("calypsa").info("Shutdown requested.")
    except Exception:
        logging.getLogger("calypsa").exception("Calypsa failed to start.")
        raise


if __name__ == "__main__":
    main()
