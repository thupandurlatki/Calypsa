# Calypsa Dashboard API

The dashboard API runs as a separate process from the Discord bot. It does not import the bot runtime and does not require the Discord bot token.

## Start

Install the project and run the calypsa-api console entrypoint. It launches Uvicorn using:

- API_HOST (default 0.0.0.0)
- PORT when provided by the hosting platform; otherwise API_PORT (default 8000)
- DATABASE_URL for database readiness checks

## Health endpoints

- GET /health/live — process liveness; independent of PostgreSQL.
- GET /health/ready — database readiness; returns only generic configured/connected/unavailable state.

## Discord OAuth

Configure all of the following before enabling dashboard login:

- DISCORD_CLIENT_ID
- DISCORD_CLIENT_SECRET
- DASHBOARD_OAUTH_REDIRECT_URI (HTTPS in production; localhost is allowed for local development)
- DASHBOARD_SESSION_SECRET (use a long, random secret)

Routes:

- GET /auth/discord/login — starts the identify-only OAuth flow with signed state and PKCE.
- GET /auth/discord/callback — validates state, exchanges the code server-side and creates a signed, HttpOnly session cookie.
- GET /api/v1/me — returns the authenticated Discord user profile.
- POST /auth/logout — clears the session cookie.

The OAuth access token is not stored in the browser session. Cookies use HttpOnly and SameSite=Lax, and Secure is enabled for HTTPS redirect URIs. No privileged guild-management routes or permissive CORS are enabled yet. Add guild membership checks and per-guild RBAC before exposing administrative data.

Deploy the API as a separate Railway service with its own start command; do not replace the Discord bot service's process command.
