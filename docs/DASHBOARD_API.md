# Calypsa Dashboard API

The dashboard API runs as a separate process from the Discord bot. It does not import the bot runtime or require a Discord bot token.

## Start

Install the project, then run the `calypsa-api` console entrypoint. The entrypoint starts Uvicorn using:

- `API_HOST` (default `0.0.0.0`)
- `PORT` when provided by the hosting platform; otherwise `API_PORT` (default `8000`)
- `DATABASE_URL` for database readiness checks

Example local command: `calypsa-api`.

## Health endpoints

- `GET /health/live` — process liveness; does not depend on PostgreSQL.
- `GET /health/ready` — database readiness; returns only generic configured/connected/unavailable state and never exposes connection details.

No CORS policy, browser session, privileged guild route or authentication bypass is enabled by this foundation. Add authentication and per-guild authorization before exposing operational or administrative data. Deploy the API as a separate Railway service with its own start command; do not replace the Discord bot service's process command.
