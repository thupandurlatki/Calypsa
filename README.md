# Calypsa

A modular, multi-guild Discord management bot built in reviewable phases.

## Current status

**Phase 2 — Persistence foundation**

- Async SQLAlchemy 2.x engine and session factory
- PostgreSQL/asyncpg connection configuration
- Alembic migration environment and initial guild-settings schema
- Environment validation and graceful database shutdown
- Database remains optional during local bot startup; configure it before enabling persistent modules

## Requirements

- Python 3.11+
- PostgreSQL 14+ (recommended for deployment)
- A Discord application and bot token

## Local setup

1. Create and activate a virtual environment.
2. Install dependencies: python -m pip install -r requirements.txt
3. Copy .env.example to .env and configure DISCORD_TOKEN.
4. Configure DATABASE_URL with a PostgreSQL connection URL.
5. Apply schema migrations: alembic upgrade head
6. Start the bot: python src/main.py

Example local URL: postgresql://calypsa:password@localhost:5432/calypsa

The application converts standard PostgreSQL URLs to the asyncpg SQLAlchemy dialect.

## Environment variables

See .env.example. Never commit .env, Discord tokens, database credentials, or other secrets.

## Database workflow

- Create a migration: alembic revision --autogenerate -m "describe change"
- Review generated migration scripts before applying them.
- Apply migrations: alembic upgrade head
- Roll back one revision: alembic downgrade -1

Migrations are separate from bot startup. Production deployments should run migrations as a controlled release step, not automatically from every bot replica.

## Railway

Deploy the bot as a worker service. Set DISCORD_TOKEN and DATABASE_URL in Railway Variables. Provision PostgreSQL and use its private connection URL where available.

## Architecture

Application code lives in src/calypsa. Database models inherit from the shared declarative Base; database access uses the async session factory. Feature modules must not create their own engines or run schema creation at runtime.
