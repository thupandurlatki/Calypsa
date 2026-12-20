# Calypsa Dashboard API

The dashboard API runs as a separate process from the Discord bot. It does not import the bot runtime and does not require the Discord bot token.

## Start

Install the project and run the `calypsa-api` console entrypoint. It launches Uvicorn using:

- `API_HOST` (default `0.0.0.0`)
- `PORT` when provided by the hosting platform; otherwise `API_PORT` (default `8000`)
- `DATABASE_URL` for PostgreSQL readiness and server-side session storage

## Health endpoints

- `GET /health/live` — process liveness; independent of PostgreSQL.
- `GET /health/ready` — database readiness; returns only generic configured/connected/unavailable state.

## Discord OAuth and sessions

Configure all of the following:

- `DISCORD_CLIENT_ID`
- `DISCORD_CLIENT_SECRET`
- `DASHBOARD_OAUTH_REDIRECT_URI` (HTTPS in production; exact localhost/127.0.0.1 HTTP origins are allowed for development)
- `DASHBOARD_SESSION_SECRET` (at least 32 characters of high-entropy random data)

The OAuth flow requests `identify guilds`, uses signed short-lived state and PKCE S256, and validates the redirect URI against the allowlist. The browser receives only a random opaque session identifier in an HttpOnly, SameSite=Lax cookie (Secure for HTTPS). The database stores a hash of that identifier and Fernet-encrypted access/refresh tokens; plaintext OAuth credentials are never stored or returned to the browser. Sessions expire after 30 days, logout revokes them, and expired/revoked records are pruned in bounded batches at startup and periodically.

Routes:

- `GET /auth/discord/login` — starts the OAuth flow.
- `GET /auth/discord/callback` — validates state, exchanges the code server-side and creates the opaque database-backed session.
- `GET /api/v1/me` — returns the authenticated Discord user identity without decrypting OAuth tokens.
- `GET /api/v1/guilds` — returns only servers the user owns or where they have Manage Server/Administrator permissions; refreshes expiring OAuth credentials server-side.
- `GET /api/v1/guilds/{guild_id}` — revalidates the user's current access with Discord and returns only safe configuration flags; unauthorized servers return the same not-found response.
- `PATCH /api/v1/guilds/{guild_id}/settings` — accepts only a strict boolean `enabled` value; requires current Discord Manage Server access plus the owner exception or Calypsa's `security.manage` RBAC permission, and records changes in the audit log.
- `GET /api/v1/guilds/{guild_id}/audit?limit=50&before_id=...` — returns guild-scoped audit events only to users with Calypsa's `logs.view` permission; `limit` is capped at 100 and `before_id` is an ID cursor. Sensitive detail keys are recursively redacted and nested payloads are bounded.
- `GET /api/v1/guilds/{guild_id}/workspace` — performs one fresh Discord guild-access check and returns the selected guild, core configuration, server-computed `security.manage`/`logs.view`/`automod.manage` capabilities, permission-gated security and AutoMod settings, and the first ten audit events. It uses one database session, returns only data authorized by each capability, and redacts sensitive audit details before serialization. The dashboard uses this endpoint for its initial server view; mutations and audit pagination continue through their narrowly scoped endpoints.\n- `GET /api/v1/guilds/{guild_id}/security` — reads anti-raid, anti-nuke and honeypot configuration for users with `security.manage`.
- `PATCH /api/v1/guilds/{guild_id}/security` — validates strict booleans, bounded thresholds/windows and channel snowflakes sent as decimal strings; persists changes with actor attribution and suppresses audit events for no-op updates.
- `GET /api/v1/guilds/{guild_id}/automod` — reads AutoMod configuration only when the user has the server-computed `automod.manage` permission.
- `PATCH /api/v1/guilds/{guild_id}/automod` — validates strict switches and bounded spam/mention/emoji/attachment thresholds, then records field-level changes with actor attribution and suppresses no-op audit events.
- `POST /auth/logout` — revokes the server-side session and clears the cookie.

No general privileged guild-management routes or permissive CORS are enabled; the single availability setting endpoint is narrowly permission-gated and audited. Add bot-membership checks and per-guild Calypsa RBAC before exposing administrative data. Deploy the API as a separate Railway service with its own start command; do not replace the Discord bot service's process command.
