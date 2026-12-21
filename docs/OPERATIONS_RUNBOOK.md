# Calypsa Operations Runbook

This runbook describes the implemented deployment topology and a conservative release procedure. It does not authorize infrastructure provisioning or production database changes.

## 1. Current service topology

- **Discord worker:** existing Railway service; start command is `python src/main.py` through the `Procfile`.
- **PostgreSQL:** shared persistence service.
- **Dashboard API:** separate container entrypoint (`Dockerfile.api`, `calypsa-api`); not part of the existing worker process.
- **Dashboard frontend:** separate Nginx container under `dashboard/Dockerfile`; proxies same-origin `/auth`, `/api` and `/health` requests to the private API.

The currently configured Railway deployment is the existing Discord worker and PostgreSQL. Do not create another bot worker. The dashboard API and frontend are not publicly available until their separate services, OAuth settings, domains and secrets are deliberately provisioned.

## 2. Required and optional configuration

### Discord worker

| Variable | Requirement | Purpose |
| --- | --- | --- |
| `DISCORD_TOKEN` | Required | Bot token; secret |
| `DATABASE_URL` | Required for persistence | PostgreSQL URL; use asyncpg-compatible URL |
| `COMMAND_PREFIX` | Optional; default `!` | Prefix command trigger |
| `LOG_LEVEL` | Optional; default `INFO` | Logging threshold |
| `DEV_GUILD_ID` | Optional | Guild-scoped slash-command sync for development |
| `HEALTH_ALERT_OWNER_ID` | Optional | Discord user receiving configured health alerts |
| `DB_POOL_SIZE` | Optional; default `5` | SQLAlchemy pool size |
| `DB_MAX_OVERFLOW` | Optional; default `10` | Additional pool connections |
| `DB_POOL_TIMEOUT` | Optional; default `30` | Pool checkout timeout in seconds |

Audit outbox retention can be tuned with `AUDIT_OUTBOX_DELIVERED_RETENTION_DAYS` (30), `AUDIT_OUTBOX_FAILED_RETENTION_DAYS` (90), `AUDIT_OUTBOX_CLEANUP_INTERVAL_SECONDS` (3600), and `AUDIT_OUTBOX_CLEANUP_BATCH_SIZE` (500). The settings loader validates their ranges.

The Discord application must have the privileged intents required by enabled features (members and message content). Grant only the bot permissions needed for its configured moderation, channel, role and community features.

### Dashboard API (only when separately deployed)

- `DATABASE_URL` — shared PostgreSQL database.
- `DISCORD_CLIENT_ID`, `DISCORD_CLIENT_SECRET` — OAuth application credentials.
- `DASHBOARD_OAUTH_REDIRECT_URI` — exact HTTPS callback URL registered in Discord.
- `DASHBOARD_SESSION_SECRET` — high-entropy secret of at least 32 characters.
- `DISCORD_BOT_TOKEN` — private shared-variable reference to the existing bot token, required for member verification during RBAC role assignment.
- `PORT=8000` — container listener; Railway may provide this automatically.

Keep the API private/internal. Never expose OAuth client secrets, bot tokens, session secrets or database URLs to the frontend. Keep the API at one replica while its OAuth limiter is process-local.

### Dashboard frontend (only when separately deployed)

- Build from `dashboard/Dockerfile`, with service root `/dashboard`.
- Set `CALYPSA_API_UPSTREAM` to the private API URL, including the API port.
- Add a public domain only after the API is healthy.
- Configure the exact callback `https://<dashboard-domain>/auth/discord/callback` in Discord and set the same value on the API.

## 3. Health and smoke checks

For the API service:
- `GET /health/live` must return HTTP 200 and `{"status":"ok"}`.
- `GET /health/ready` must return HTTP 200 only when PostgreSQL is reachable; otherwise it returns HTTP 503 with a generic state.
- `GET /health/auth-ready` must return HTTP 200 only when OAuth settings and the encrypted session store are usable; otherwise it returns HTTP 503 without disclosing secret values.
- Do not expose readiness details beyond their intended operational use.

For the Discord worker:
- Confirm the Railway deployment is successful and the process remains running.
- Confirm logs show a successful Discord login and expected guild connection.
- In Discord, use the staff-only prefix `<prefix>status` and slash `/status` to inspect gateway, database, scheduler, queue and process telemetry.
- Confirm a representative read-only command works, then verify one low-risk operation in a test guild before production use.
- Verify both prefix and slash forms for any command family changed in the release.

A successful container build does not prove live Discord permissions, OAuth configuration, dashboard reachability or production database health.

## 4. Database migration procedure

**Migrations are not automatically applied by the bot worker or dashboard API.** The worker startup hook checks database connectivity; it does not execute Alembic. The dashboard API also does not run migrations.

For a release containing schema changes:

1. Review migration files and their `down_revision` chain. Confirm there is one head.
2. Confirm the latest production backup/snapshot is successful and its recovery path is understood.
3. Schedule a maintenance window if the migration may lock large tables or affect availability.
4. From one trusted environment that can reach production PostgreSQL, set `DATABASE_URL` securely. Do not paste it into chat, source control or logs.
5. Run `alembic current` and `alembic heads`; confirm the observed starting revision is expected and there is exactly one head.
6. Run `alembic upgrade head` once. Never run two migration commands concurrently against the same database.
7. Run `alembic current` and verify the expected head. Where appropriate, run `alembic check` to detect metadata drift.
8. Deploy application code only after the migration succeeds. Verify worker health and critical read/write paths.
9. Record the migration revision, deployment commit, operator and verification outcome without recording secrets.

CI applies the complete migration chain against an ephemeral PostgreSQL 16 database and runs restore integration tests. This proves migration reproducibility in CI; it does not prove the production database has been migrated.

Do not run migrations from both bot and API services. Do not use `alembic downgrade` as an automatic rollback: a downgrade may be destructive or unsupported. Prefer application rollback only when the previous application version is compatible with the already-applied schema. Otherwise use a reviewed, provider-supported database recovery plan.

## 5. Release and rollback

- Deploy one application change at a time to the existing worker service.
- Watch Railway until deployment status is `SUCCESS`; inspect build/runtime logs if it fails.
- Verify the deployed commit hash matches the intended Git commit.
- Check Discord gateway connection, database readiness, scheduler, audit notification delivery and command parity.
- If the worker fails after a code-only deployment, redeploy the last known-good application commit. Do not delete or recreate PostgreSQL.
- If a migration has already been applied, first establish backward compatibility. Do not assume rolling back application code reverses schema changes.
- Preserve audit records and backups during incident response. Never perform destructive restore/recovery without a reviewed backup, exact target guild and authorized operator.

## 6. Security and incident handling

- Rotate compromised Discord/OAuth/database credentials at their issuing provider, then update only the affected Railway variables.
- Never print environment variables, access tokens, cookies, database URLs or decrypted OAuth credentials in diagnostics.
- Restrict Railway/GitHub access to trusted maintainers; use least privilege.
- Keep the API private and the frontend as the only public dashboard origin. The frontend Nginx layer applies a restrictive CSP, HSTS, frame denial, nosniff, referrer and permissions policies; its HTML entrypoint is no-store while fingerprinted assets are immutable. CI renders the Nginx template with a placeholder upstream, runs `nginx -t`, and checks that the proxy target, Nginx variables and security/cache headers survive substitution.
- For suspected moderation abuse or anti-nuke events, preserve audit evidence before changing permissions or restoring server structure.
- Record incident time, deployment commit, affected service and non-sensitive symptoms.

## 7. Explicitly gated actions

Provisioning new Railway services (which may incur cost), creating public domains, changing Discord OAuth redirects, rotating credentials, applying production migrations, changing PostgreSQL plans, and restoring production data require deliberate owner approval. They are not ordinary code-commit actions.
