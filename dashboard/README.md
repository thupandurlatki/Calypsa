# Calypsa Dashboard

React and TypeScript frontend for the Calypsa management platform.

## Local development

1. Start the API in a separate terminal:

   `python -m pip install -e .`

   Set `DATABASE_URL`, `DISCORD_CLIENT_ID`, `DISCORD_CLIENT_SECRET`,
   `DASHBOARD_OAUTH_REDIRECT_URI`, and a random `DASHBOARD_SESSION_SECRET`
   (at least 32 characters), then run `calypsa-api`.

2. Start the frontend:

   `cd dashboard`

   `npm install`

   `npm run dev`

Vite proxies `/auth` and `/api` to `http://127.0.0.1:8000` during development.
In production, serve the built `dist/` directory from a static host or reverse
proxy and route `/auth` and `/api` to the standalone API service on the same
site origin so HttpOnly session cookies remain same-site.

## Quality checks

- `npm test`
- `npm run build`

The frontend intentionally exposes no Discord access token to JavaScript. The
API owns the OAuth callback and session cookie.


## Railway deployment layout

Deploy the API and static dashboard as two additional Railway services; keep the existing Discord bot service unchanged.

### Dashboard API service

- Select the repository and set its Dockerfile path to `Dockerfile.api`.
- Set `PORT=8000`.
- Configure `DATABASE_URL`, `DISCORD_CLIENT_ID`, `DISCORD_CLIENT_SECRET`,
  `DASHBOARD_OAUTH_REDIRECT_URI` and a random `DASHBOARD_SESSION_SECRET`
  (at least 32 characters).
- Set the service health check path to `/health/live`.
- Keep the API service private/internal. Do not expose its OAuth client secret or database URL to the browser.
- The existing Railway Discord worker service has the single pre-deploy command `alembic upgrade head`; Railway runs it before starting each new worker deployment. The dashboard API does not run migrations. Do not add a second migration command or manually run Alembic concurrently with a Railway deployment.

### Dashboard frontend service

- Set the service root directory to `/dashboard` and Dockerfile path to `Dockerfile`.
- Set `CALYPSA_API_UPSTREAM` to the private API service URL, for example
  `http://calypsa-api.railway.internal:8000`.
- Add a public domain to this frontend service.
- Register the exact callback URL
  `https://<dashboard-domain>/auth/discord/callback` in the Discord application OAuth2 redirect settings and use the same value for `DASHBOARD_OAUTH_REDIRECT_URI`.

The Nginx frontend proxies `/auth`, `/api` and `/health` to the private API, keeping OAuth cookies same-origin and HttpOnly.


Both production containers run with reduced privileges: the API process uses a dedicated non-root UID, and the frontend uses the unprivileged Nginx image. The container-builds CI job builds both images on every push.


### OAuth rate limiting

OAuth login and callback attempts use a bounded in-memory sliding-window limiter (10 login attempts and 20 callbacks per client IP per 60 seconds). The limiter is per API process; keep the API at one replica until a shared Redis/database limiter is configured for multi-replica deployments. The reverse proxy must set `X-Real-IP` to the connecting client address.


### RBAC member assignment verification

The dashboard API uses the private `DISCORD_BOT_TOKEN` to verify that a target user is currently a member of the selected server before granting a Calypsa role. Configure this variable on the private API service using a Railway shared-variable reference to the existing bot token; never copy the token into source control or expose it to the frontend. Role revocation remains available even after a member leaves the server so stale assignments can be cleaned up.


### Discord Linked Roles

For the same dashboard origin, register
`https://<dashboard-domain>/auth/linked-role/callback` as an additional
Discord OAuth2 redirect URI and set the Discord Linked Roles Verification
URL to `https://<dashboard-domain>/auth/linked-role`. The API requires the
same `DISCORD_CLIENT_ID`, `DISCORD_CLIENT_SECRET` and
`DASHBOARD_SESSION_SECRET` as dashboard login plus the private
`DISCORD_BOT_TOKEN` for metadata-schema registration. Optionally set
`DISCORD_LINKED_ROLE_REDIRECT_URI` to the exact callback URL; otherwise it
is derived from `DASHBOARD_OAUTH_REDIRECT_URI`.

Calypsa currently publishes `account_age_days` from Discord's authenticated
user snowflake. Its metadata type is integer greater than or equal, allowing
server administrators to set minimum account-age requirements. The existing
dashboard login flow continues using PKCE; the separate Linked Roles callback
uses confidential OAuth without PKCE as required by Discord for
`role_connections.write`.


### Part 589 — prevent OAuth query secrets from entering reverse-proxy access logs

The Dashboard Nginx access-log format records only the client address, request
method, normalized path, HTTP protocol, status and response byte count. It
deliberately excludes the raw request line, query string and Referer header so
Discord authorization codes, OAuth state values and issuer parameters are not
copied into Railway access logs. The container-build job validates the rendered
Nginx configuration and guards against reintroducing query-bearing log fields.


## Dashboard feature coverage

The feature-by-feature coverage map, including controls already available and bot-backed features still awaiting a safe web execution bridge, is maintained in [the Dashboard Feature Map](../docs/DASHBOARD_FEATURE_MAP.md).

The Operations Center adds configuration backup/restore and scheduled-message management. It uses the existing `backup.manage` and `automation.*` RBAC permissions and keeps restore and delivery-recovery actions behind explicit confirmations.

Private moderation case notes are available through the Operations Center for staff with `moderation.case.view` and/or `moderation.case.note`. Notes create a dedicated audit event, without exposing the note body in the audit details.

The Operations Center also supports two-person massban request/review. The dashboard does not expose the direct approval-bypass route; an approved request is handed to the live bot worker, which revalidates reviewer membership, Discord Ban Members access, Calypsa RBAC and target hierarchy before applying bans.
