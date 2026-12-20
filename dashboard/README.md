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
