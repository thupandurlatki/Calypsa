# Calypsa

A modular, multi-guild Discord management bot. This repository is being built in
small, reviewable phases, beginning with a secure application foundation.

## Current status

**Phase 1 — Foundation (initial implementation)**

- Environment-based configuration and token validation
- Discord client lifecycle and structured console logging
- Minimal slash-command health check
- Python packaging and lint/test configuration
- Railway worker start command

Feature modules, persistence, dashboard, and production safeguards are not yet
implemented. They will be added in later phases.

## Requirements

- Python 3.11+
- A Discord application and bot token
- The bot invited to a test server with the permissions it needs

## Local setup

1. Create a virtual environment and install dependencies:

   `python -m venv .venv`
   `python -m pip install -r requirements.txt`

2. Copy `.env.example` to `.env` and set `DISCORD_TOKEN`.
3. Enable the privileged Gateway Intents required by the enabled features in
   Discord Developer Portal. Member and Message Content intents are currently
   enabled in code.
4. Start the bot:

   `python src/main.py`

Never commit `.env`, bot tokens, database credentials, or other secrets.

## Railway

Deploy the repository as a worker service. Set `DISCORD_TOKEN` in Railway
Variables. The included Procfile starts `python src/main.py`.

## Architecture direction

The application package lives in `src/calypsa`. Feature areas will be isolated
into extensions/modules and will depend on shared core services rather than
cross-importing each other. Durable jobs and moderation records will use a
database in a later phase; they must not depend on process memory.

See [docs/IMPLEMENTATION_ROADMAP.md](docs/IMPLEMENTATION_ROADMAP.md).
