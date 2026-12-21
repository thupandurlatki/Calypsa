# Calypsa Dashboard API

The dashboard API runs as a separate process from the Discord bot and does not import the bot runtime. It needs a private `DISCORD_BOT_TOKEN` reference only to verify target guild membership before RBAC role assignment. Keep this service private; the bot token must never reach the browser.

## Start

Install the project and run the `calypsa-api` console entrypoint. It launches Uvicorn using:

- `API_HOST` (default `0.0.0.0`)
- `PORT` when provided by the hosting platform; otherwise `API_PORT` (default `8000`)
- `DATABASE_URL` for PostgreSQL readiness and server-side session storage

## Health endpoints

- `GET /health/live` — process liveness; independent of PostgreSQL.
- `GET /health/ready` — database connectivity readiness; returns only generic configured/connected/unavailable state.
- `GET /health/auth-ready` — dashboard authentication readiness; returns ready only when the encrypted server-side session store is initialized and the Discord OAuth client ID, secret, HTTPS redirect URI and session secret pass validation. It never returns secret values.

## Discord OAuth and sessions

Configure all of the following:

- `DISCORD_CLIENT_ID`
- `DISCORD_CLIENT_SECRET`
- `DASHBOARD_OAUTH_REDIRECT_URI` (HTTPS in production; exact localhost/127.0.0.1 HTTP origins are allowed for development)
- `DASHBOARD_SESSION_SECRET` (at least 32 characters of high-entropy random data)
- `DISCORD_BOT_TOKEN` (private Railway variable reference to the existing bot service's token; used only for Discord guild-member verification)

The OAuth flow requests `identify guilds`, uses signed short-lived state and PKCE S256, and validates the redirect URI against the allowlist. Login is limited to 10 requests per client IP per 60 seconds and callback to 20 per IP per 60 seconds; throttled requests return HTTP 429 with `Retry-After`. The limiter is bounded and process-local, so run one API replica until a shared limiter is configured. The browser receives only a random opaque session identifier in an HttpOnly, SameSite=Lax cookie (Secure for HTTPS). The database stores a hash of that identifier and Fernet-encrypted access/refresh tokens; plaintext OAuth credentials are never stored or returned to the browser. Sessions expire after 30 days, logout revokes them, and expired/revoked records are pruned in bounded batches at startup and periodically.

Routes:

- `GET /auth/discord/login` — starts the OAuth flow.
- `GET /auth/discord/callback` — validates state, exchanges the code server-side and creates the opaque database-backed session.
- `GET /api/v1/me` — returns the authenticated Discord user identity without decrypting OAuth tokens.
- `GET /api/v1/guilds` — returns only servers the user owns or where they have Manage Server/Administrator permissions; refreshes expiring OAuth credentials server-side.
- `GET /api/v1/guilds/{guild_id}` — revalidates the user's current access with Discord and returns only safe configuration flags; unauthorized servers return the same not-found response.
- `PATCH /api/v1/guilds/{guild_id}/settings` — accepts only a strict boolean `enabled` value; requires current Discord Manage Server access plus the owner exception or Calypsa's `security.manage` RBAC permission, and records changes in the audit log.
- `GET /api/v1/guilds/{guild_id}/moderation/cases?limit=50&before_id=...&target_id=...&action=...&status=...` — returns guild-scoped moderation cases to users with `logs.view`, newest first, with bounded cursor pagination and optional target/action/status filters. Actions include warn, timeout, mute, unmute, kick, ban and softban; statuses include pending, completed, failed and partial. Reasons are length-bounded and IDs are serialized as strings.
- `GET /api/v1/guilds/{guild_id}/moderation/cases/export?target_id=...&action=...&status=...` — exports up to 5,000 guild-scoped moderation cases as CSV, using the same authentication, `logs.view` RBAC, target/action/status filters and spreadsheet-formula protection; sets `X-Export-Truncated: true` when more records remain.
- `GET /api/v1/guilds/{guild_id}/audit?limit=50&before_id=...&event_type=...&actor_id=...&from=...&to=...` — returns guild-scoped audit events only to users with `logs.view`. Supports normalized event-type filtering, numeric actor filtering, ISO-8601 date bounds, and descending ID cursor pagination; `limit` is capped at 100, naive date-times are interpreted as UTC, and reversed ranges are rejected. Sensitive detail keys are recursively redacted and nested payloads are bounded.
- `GET /api/v1/guilds/{guild_id}/workspace` — performs one fresh Discord guild-access check and returns the selected guild, core configuration, server-computed `security.manage`/`logs.view`/`automod.manage`/`rbac.manage` capabilities, permission-gated security and AutoMod settings, and the first ten audit events. When `rbac.manage` is granted, it also returns the role inventory, centralized permission catalog, and assigned member IDs. It uses one database session, returns only data authorized by each capability, and redacts sensitive audit details before serialization. The dashboard uses this endpoint for its initial server view; mutations and audit pagination continue through narrowly scoped endpoints.
- `GET /api/v1/guilds/{guild_id}/security` — reads anti-raid, anti-nuke and honeypot configuration for users with `security.manage`.
- `PATCH /api/v1/guilds/{guild_id}/security` — validates strict booleans, bounded thresholds/windows and channel snowflakes sent as decimal strings; persists changes with actor attribution and suppresses audit events for no-op updates.
- `GET /api/v1/guilds/{guild_id}/automod` — reads AutoMod configuration only when the user has the server-computed `automod.manage` permission.
- `PATCH /api/v1/guilds/{guild_id}/automod` — validates strict switches and bounded spam/mention/emoji/attachment thresholds, then records field-level changes with actor attribution and suppresses no-op audit events.
- `GET /api/v1/guilds/{guild_id}/automod/rules` — lists guild-scoped keyword and blocked-domain rules for users with `automod.manage`.
- `POST /api/v1/guilds/{guild_id}/automod/rules` — validates and normalizes keyword/domain values, rejects duplicates with `409`, creates enabled rules and records actor-attributed audit events.
- `PATCH /api/v1/guilds/{guild_id}/automod/rules/{rule_id}` — strictly toggles a rule, returns the persisted state and audits only actual state changes.
- `DELETE /api/v1/guilds/{guild_id}/automod/rules/{rule_id}` — deletes only the requested guild rule, returns `404` when absent and records deleted rule metadata in the audit log.
- `POST /api/v1/guilds/{guild_id}/rbac/roles` — creates a guild-scoped Calypsa role; requires current Discord guild access and `rbac.manage`, validates name/priority, and delegates actor hierarchy plus audit logging to `RBACService`.
- `PATCH /api/v1/guilds/{guild_id}/rbac/roles/{role_id}/permissions` — grants or revokes one permission from the centralized catalog; actor hierarchy and audit logging are enforced by `RBACService`.
- `DELETE /api/v1/guilds/{guild_id}/rbac/roles/{role_id}` — deletes only eligible non-system roles and their assignments; system roles and above-actor-priority changes are rejected.
- `POST /api/v1/guilds/{guild_id}/rbac/roles/{role_id}/members/{user_id}` — verifies the target is currently a member through Discord's API using the private bot token, then assigns the role through `RBACService` hierarchy checks.
- `DELETE /api/v1/guilds/{guild_id}/rbac/roles/{role_id}/members/{user_id}` — revokes a guild-scoped assignment through `RBACService`; revocation remains possible after the target has left the Discord server.
- `POST /auth/logout` — revokes the server-side session and clears the cookie.

All administrative routes revalidate guild access, enforce the relevant Calypsa RBAC permission and delegate hierarchy-sensitive changes to the shared RBAC service. Keep the API service private because it holds the bot-token reference. Deploy it as a separate Railway service with its own start command; do not replace the Discord bot service's process command.
 — returns guild-scoped moderation cases to users with `logs.view`, newest first, with bounded cursor pagination and optional target/action/status filters. Reasons are length-bounded and IDs are serialized as strings.
- `GET /api/v1/guilds/{guild_id}/audit?limit=50&before_id=...&event_type=...&actor_id=...&from=...&to=...` — returns guild-scoped audit events only to users with `logs.view`. Supports normalized event-type filtering, numeric actor filtering, ISO-8601 date bounds, and descending ID cursor pagination; `limit` is capped at 100, naive date-times are interpreted as UTC, and reversed ranges are rejected. Sensitive detail keys are recursively redacted and nested payloads are bounded.
- `GET /api/v1/guilds/{guild_id}/workspace` — performs one fresh Discord guild-access check and returns the selected guild, core configuration, server-computed `security.manage`/`logs.view`/`automod.manage`/`rbac.manage` capabilities, permission-gated security and AutoMod settings, and the first ten audit events. When `rbac.manage` is granted, it also returns the role inventory, centralized permission catalog, and assigned member IDs. It uses one database session, returns only data authorized by each capability, and redacts sensitive audit details before serialization. The dashboard uses this endpoint for its initial server view; mutations and audit pagination continue through narrowly scoped endpoints.
- `GET /api/v1/guilds/{guild_id}/security` — reads anti-raid, anti-nuke and honeypot configuration for users with `security.manage`.
- `PATCH /api/v1/guilds/{guild_id}/security` — validates strict booleans, bounded thresholds/windows and channel snowflakes sent as decimal strings; persists changes with actor attribution and suppresses audit events for no-op updates.
- `GET /api/v1/guilds/{guild_id}/automod` — reads AutoMod configuration only when the user has the server-computed `automod.manage` permission.
- `PATCH /api/v1/guilds/{guild_id}/automod` — validates strict switches and bounded spam/mention/emoji/attachment thresholds, then records field-level changes with actor attribution and suppresses no-op audit events.
- `GET /api/v1/guilds/{guild_id}/automod/rules` — lists guild-scoped keyword and blocked-domain rules for users with `automod.manage`.
- `POST /api/v1/guilds/{guild_id}/automod/rules` — validates and normalizes keyword/domain values, rejects duplicates with `409`, creates enabled rules and records actor-attributed audit events.
- `PATCH /api/v1/guilds/{guild_id}/automod/rules/{rule_id}` — strictly toggles a rule, returns the persisted state and audits only actual state changes.
- `DELETE /api/v1/guilds/{guild_id}/automod/rules/{rule_id}` — deletes only the requested guild rule, returns `404` when absent and records deleted rule metadata in the audit log.
- `POST /api/v1/guilds/{guild_id}/rbac/roles` — creates a guild-scoped Calypsa role; requires current Discord guild access and `rbac.manage`, validates name/priority, and delegates actor hierarchy plus audit logging to `RBACService`.
- `PATCH /api/v1/guilds/{guild_id}/rbac/roles/{role_id}/permissions` — grants or revokes one permission from the centralized catalog; actor hierarchy and audit logging are enforced by `RBACService`.
- `DELETE /api/v1/guilds/{guild_id}/rbac/roles/{role_id}` — deletes only eligible non-system roles and their assignments; system roles and above-actor-priority changes are rejected.
- `POST /api/v1/guilds/{guild_id}/rbac/roles/{role_id}/members/{user_id}` — verifies the target is currently a member through Discord's API using the private bot token, then assigns the role through `RBACService` hierarchy checks.
- `DELETE /api/v1/guilds/{guild_id}/rbac/roles/{role_id}/members/{user_id}` — revokes a guild-scoped assignment through `RBACService`; revocation remains possible after the target has left the Discord server.
- `POST /auth/logout` — revokes the server-side session and clears the cookie.

All administrative routes revalidate guild access, enforce the relevant Calypsa RBAC permission and delegate hierarchy-sensitive changes to the shared RBAC service. Keep the API service private because it holds the bot-token reference. Deploy it as a separate Railway service with its own start command; do not replace the Discord bot service's process command.
