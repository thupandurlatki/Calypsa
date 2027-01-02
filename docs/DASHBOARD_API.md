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
- `DASHBOARD_TRUST_RAILWAY_X_REAL_IP` (optional; defaults to false; enable only for a trusted Railway public-edge ingress boundary as described below)

The OAuth flow requests identify and guild scopes, uses a random state bound to an HttpOnly cookie and PKCE S256; the signed verifier is held in a separate HttpOnly cookie and never embedded in the authorization URL, and validates the redirect URI against the allowlist. Login is limited to 10 requests per client IP per 60 seconds and callback to 20 per IP per 60 seconds; throttled requests return HTTP 429 with Retry-After. The limiter is bounded and process-local, so run one API replica until a shared limiter is configured. By default, rate limiting ignores client-supplied X-Real-IP and uses the ASGI peer address. On Railway, set DASHBOARD_TRUST_RAILWAY_X_REAL_IP=true only when the API receives traffic through Railway's public edge and every workload with private-network access is trusted; private callers can bypass edge header sanitization. The setting defaults to false.

The browser receives only a random opaque session identifier in an HttpOnly, SameSite=Lax cookie (Secure for HTTPS). The database stores a hash of that identifier and Fernet-encrypted access/refresh tokens; plaintext OAuth credentials are never stored or returned to the browser. Session creation validates Discord snowflake IDs and strict integer token lifetimes. Concurrent OAuth refreshes serialize on a PostgreSQL session-row lock, so workers reuse the first rotated refresh token instead of racing a single-use token. Logout revokes the row, serializes concurrent revocations, immediately erases encrypted OAuth credentials and clears the cookie even if OAuth client configuration is unavailable. Malformed/expired cookies map to HTTP 401 and session database outages to HTTP 503. Discord consent-denial callbacks and callbacks missing a code clear both temporary OAuth cookies and redirect with a generic error. Discord invalid_grant refresh failures revoke the unusable session and return HTTP 401, prompting a fresh sign-in. The response also expires the browser session cookie. Expired/revoked records are pruned in bounded batches at startup and periodically.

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


RBAC role IDs and AutoMod rule IDs in path parameters are constrained to the positive PostgreSQL INTEGER range before workspace lookup or database access; oversized values return HTTP 404.


CSV export formula protection examines the first non-whitespace/control character and neutralizes formula prefixes even when preceded by whitespace, line breaks, BOM or zero-width characters.


CSV formula detection also skips Unicode control/format prefixes and applies NFKC normalization for compatibility-form formula characters before deciding whether to prefix the cell.

CSV cell serialization also replaces invalid lone Unicode surrogates with a UTF-8-safe question mark so one malformed audit value cannot fail the full export.


Audit-detail redaction also covers Discord webhook URLs, bearer credentials, JWT values and signing/access/refresh keys, including nested objects.


The nested audit redaction filter also masks signatures, CSRF values, OTP/MFA codes and one-time verification codes.


The frontend sign-in view maps oauth_denied, invalid_state, expired_state, session_store_unavailable and oauth_failed to safe accessible messages; unknown query values are ignored and provider-supplied error descriptions are never displayed.


## Browser mutation protection

Unsafe browser mutations (POST, PUT, PATCH, DELETE) under /api/v1 and POST /auth/logout validate the request Origin against the API's exact scheme, host and effective port. Requests explicitly marked Sec-Fetch-Site: cross-site are rejected; same-site without a matching Origin is also rejected so sibling subdomains are not implicitly trusted. Rejections return a generic HTTP 403 and retain the private no-store/security headers. Requests from non-browser clients that omit both headers remain supported. Keep the dashboard frontend and API same-origin through the documented reverse proxy; do not add permissive CORS rules for credentialed dashboard mutations.


Origin parsing fails closed: malformed Host/port values, duplicate Host headers and duplicate Origin headers are rejected instead of causing middleware exceptions or selecting one ambiguous value. Duplicate Sec-Fetch-Site values are rejected as ambiguous browser metadata.


When deployed behind the private Nginx reverse proxy, the API may observe an internal HTTP hop even though the browser uses public HTTPS. Origin validation therefore uses the configured DASHBOARD_OAUTH_REDIRECT_URI origin as its canonical public origin when configured, rather than trusting arbitrary X-Forwarded-Proto values from private-network callers. Keep the OAuth callback on the same public origin as the dashboard frontend.


The mutation guard also verifies that the incoming Host authority matches the configured public OAuth origin (including a non-default port). The Nginx proxy preserves the original Host authority with $http_host; do not change it to $host, which can discard a non-default public port.


The frontend Nginx proxy passes the incoming X-Real-IP header through to the API so a dedicated API service can optionally use the address overwritten by Railway's public edge. If the header is duplicated or malformed, the API ignores it and uses the ASGI peer address instead. The API still ignores that header by default. Set DASHBOARD_TRUST_RAILWAY_X_REAL_IP=true only on the separate API service after verifying public-edge ingress and treating every private-network caller in that environment as trusted; never enable it on the current Discord worker.

Authentication endpoints reject duplicate `calypsa_session`, `calypsa_oauth_state` or `calypsa_oauth_verifier` cookie names, including duplicates split across multiple `Cookie` header fields. The API returns a generic HTTP 400 with private no-store/security headers before processing the request.

Authentication cookie value limits are 128 characters for `calypsa_session` and `calypsa_oauth_state`, and 1,024 characters for `calypsa_oauth_verifier`. Oversized authentication cookie values are rejected with HTTP 400 before route handling.

The Discord OAuth callback accepts at most one `code`, `state` and `error` query parameter. Duplicate security-sensitive parameters are rejected with the generic `invalid_state` redirect, and both temporary OAuth cookies are cleared before any code exchange.

OAuth callback query-value limits are 2,048 characters for `code` and 128 characters each for `state` and `error`. Repeated or oversized values are rejected before token exchange; both temporary OAuth cookies are cleared and the browser receives the generic `invalid_state` redirect.

The server-side session store independently enforces the same 32–128-character bound for opaque session identifiers before hashing or database access, so direct internal callers cannot bypass the HTTP cookie limit.

All `/api/v1` endpoints share a per-client-IP limit of 120 requests per 60 seconds. Exceeding the limit returns HTTP 429 with `Retry-After` and the private no-store/security headers. `/health/live` and `/health/ready` are not included; OAuth login and callback also retain their stricter route-specific limits. The limiter is process-local and bounded.

`POST /auth/logout` is limited to 10 requests per client IP per 60 seconds. Exceeding the limit returns HTTP 429 with `Retry-After` and the private no-store/security headers. This bucket is separate from the general `/api/v1` limit and the OAuth login/callback buckets.

Requests to /api/v1 and /auth are limited to 64 KiB, enforced both by the API process (including chunked or missing-length bodies) and by Nginx. Duplicate/malformed Content-Length headers and declared-length mismatches return HTTP 400; bodies larger than the limit return HTTP 413. Both rejection responses include the private no-store/security headers.

The API limits query strings on /api/v1 and /auth to 4 KiB. Requests above this limit return HTTP 414 with the private no-store/security headers before query parsing or route execution. The Nginx frontend explicitly sets 8 KiB large client header buffers as an outer request-line/header ceiling.

The API accepts at most 64 request-header fields and 16 KiB of aggregate header bytes on `/api/v1` and `/auth`. Requests exceeding either boundary return HTTP 431 before query, cookie or route processing, with the private no-store/security headers. Nginx separately uses 8 KiB client-header buffers.

For `/api/v1` and `/auth`, duplicate `Content-Type` or `Content-Encoding` fields are rejected with HTTP 400. Request compression is not supported: `Content-Encoding` may be absent or `identity`; other encodings return HTTP 415. Duplicate `Transfer-Encoding` fields and requests combining `Transfer-Encoding` with `Content-Length` are rejected with HTTP 400 before route parsing.

Private API request bodies must finish streaming within 30 seconds at the ASGI layer; otherwise the API returns HTTP 408 with the private no-store/security headers and does not invoke the route. Nginx additionally applies a 10-second client-header timeout and a 15-second client-body inactivity timeout.

All `/api/v1` query strings are parsed once at the request boundary before route validation. Parameter names must be unique after percent decoding, values must be valid UTF-8, and at most 64 fields are allowed. Duplicate names return HTTP 400 `Duplicate query parameter.`; malformed encoding or excess fields return HTTP 400 `Invalid query string.`. The 4 KiB query-string limit remains in force. OAuth callback parameters continue to use the dedicated invalid-state redirect behavior.

The raw request path for `/api/v1` and `/auth` is limited to 2 KiB before route matching, counting percent-encoded bytes as sent by the client. Oversized paths return HTTP 414 with private no-store/security headers. This is separate from the 4 KiB query-string cap.

Duplicate `Host` fields are rejected with HTTP 400 on all `/api/v1` and `/auth` methods before route dispatch. The rule also applies to GET requests; Origin and Fetch Metadata checks continue to protect cookie-authenticated mutations.

A single Host field must be syntactically valid: no invalid/out-of-range/zero port, userinfo, comma-joined host values, path, query, fragment, control/whitespace, percent-encoding or backslash. Invalid values return HTTP 400 before route dispatch; duplicate Host fields retain the distinct ambiguous-host rejection.

Before route dispatch, private dashboard requests must have non-empty HTTP token field names and header values without control bytes (horizontal tab remains allowed). Invalid raw header syntax returns HTTP 400 `Invalid request header.` with private no-store/security headers.

Any non-empty request body on `/api/v1` or `/auth` must use `application/json` or an `application/*+json` media type. The only accepted media-type parameter is a single `charset=utf-8` (case-insensitive; quoted value accepted). Missing/non-JSON content types and other charsets return HTTP 415; malformed or repeated charset parameters return HTTP 400. Bodyless routes such as logout do not require Content-Type.

`DASHBOARD_OAUTH_REDIRECT_URI` is validated as a canonical callback URI: HTTPS in production (or exact `http://localhost`/`http://127.0.0.1` for development), the exact `/auth/discord/callback` path, no query or fragment, no userinfo, and a valid non-zero port. Malformed, encoded or backslash-containing authorities return HTTP 503 before the OAuth flow begins.

The canonical OAuth callback URI must contain no literal query or fragment delimiter at all, including empty trailing `?` or `#` components.

Leading or trailing whitespace in `DASHBOARD_OAUTH_REDIRECT_URI` is rejected; configuration is not silently trimmed or repaired.

`DASHBOARD_OAUTH_REDIRECT_URI` is treated as an exact security-sensitive value. Leading or trailing whitespace is invalid and is not silently trimmed during OAuth configuration or dashboard Origin validation.

The private-route JSON Content-Type parser validates media-type tokens and parameter syntax. It accepts only an optional, well-formed `charset=utf-8` or `charset="utf-8"` parameter; malformed quoting, duplicate/unknown parameters and malformed media-type tokens return HTTP 400. Unsupported but syntactically valid media types or charsets retain their HTTP 415 responses.

Content-Type parameter whitespace follows HTTP optional whitespace rules (space or horizontal tab only); other whitespace and malformed syntax are rejected rather than normalized.

OAuth callback host validation accepts IP literals or canonical DNS hostnames. DNS labels must be 1–63 ASCII alphanumeric/hyphen characters, start and end with an alphanumeric character, and the complete DNS name may not exceed 253 characters. Empty labels, trailing dots, numeric final labels and malformed IPv4-like values fail configuration validation with HTTP 503.

The configured OAuth callback URI is validated by one shared canonical validator for both login setup and cookie-authenticated mutation Origin checks. If the configured value is malformed, padded or uses an invalid hostname, dashboard mutations fail closed with HTTP 403 rather than deriving an Origin from a normalized URL.

Private `/api/v1` and `/auth` endpoints accept only canonical ASCII paths. Percent-encoded path representations (even when they decode to a valid route), backslashes, duplicate slashes, dot segments and trailing slashes return HTTP 400 with private no-store/security headers before route dispatch. Query-string percent encoding remains separate and is handled by the existing query parser.

The private request-body boundary accepts only a single `Transfer-Encoding: chunked` field on HTTP/1.1. Unsupported or stacked transfer codings, transfer encoding on other HTTP versions, duplicate fields and simultaneous Transfer-Encoding/Content-Length return HTTP 400 before body processing.

Private-route `Host` values must be canonical IP literals or valid DNS hostnames using the same validator as `DASHBOARD_OAUTH_REDIRECT_URI`. Invalid DNS label syntax, empty labels, overlong labels, trailing dots, numeric final labels and malformed IPv4-like hosts return HTTP 400 before route dispatch.

For request `Host` fields, the shared hostname validator also permits a syntactically valid single-label internal alias, since private services and test environments may use one. OAuth callback configuration remains stricter and requires a canonical DNS name with at least two labels (except the explicit `localhost` development exception) or an IP literal.

Private `/api/v1` and `/auth` routes require exactly one valid `Host` header. Missing Host returns HTTP 400 (`Host header is required.`); duplicate Host fields remain rejected as ambiguous, and invalid authority or hostname syntax returns HTTP 400 before route dispatch.

The `/api/v1` query parser validates every percent escape before decoding. A percent sign must be followed by exactly two hexadecimal digits; truncated or malformed escapes return HTTP 400 (`Invalid query string.`). Valid percent-encoded values, including `%25` for a literal percent character, remain supported.

After percent decoding, private API query parameters must have non-empty names and may not contain C0/C1 control characters. Empty names and control values such as `%00`, `%0D%0A`, `%7F` or C1 controls return HTTP 400 before route dispatch; ordinary spaces and valid UTF-8 query values remain supported.

Strict query parsing applies to both `/api/v1` and `/auth`. Malformed percent escapes, invalid UTF-8, empty parameter names, decoded C0/C1 controls and duplicate names return HTTP 400 before route dispatch. The Discord OAuth callback is the deliberate exception for repeated `code`, `state` or `error` parameters: those are handled by the callback-specific invalid-state flow, which clears the temporary OAuth cookies.

Private dashboard routes reject non-empty bodies on GET, HEAD and OPTIONS with HTTP 400 before route dispatch. These methods remain available without a body (including OPTIONS preflight). JSON payloads remain supported on state-changing methods such as POST, PUT, PATCH and DELETE.

The dashboard test toolchain tracks jsdom 31.3+ and its supported Node.js runtime range; dependency audit checks are part of the dashboard CI gate.

All non-empty JSON request bodies on private dashboard routes must be valid UTF-8 bytes. The API rejects malformed UTF-8 and alternate encodings such as UTF-16 with HTTP 400 before route parsing, while preserving valid UTF-8 JSON payloads.

Before route handling, non-empty UTF-8 JSON bodies are checked recursively for duplicate object member names and non-standard numeric constants (`NaN`, `Infinity`, `-Infinity`). Duplicate members return HTTP 400 rather than relying on parser-specific first/last-wins behavior. Reusing a key in separate objects is valid.

The strict JSON boundary rejects unpaired surrogate escapes, integer tokens longer than 20 digits and numeric literals that overflow to non-finite floating-point values. Proper surrogate pairs and supported 64-bit integer values are retained.

Private dashboard query strings must use non-empty `name=value` fields separated by single ampersands. Bare names such as `?flag`, leading/trailing ampersands and repeated separators are rejected with HTTP 400. Empty values (`?flag=`), additional equals signs inside values, and percent-encoded delimiters remain valid.

Query parameter names on `/api/v1` and `/auth` may not contain whitespace after decoding; encoded spaces, tabs and Unicode whitespace in names return HTTP 400. Whitespace in values remains supported.

Private dashboard query parameter names must be ASCII after decoding. Unicode text remains allowed in values when percent-encoded as UTF-8.


### Trusted Railway client IP normalization

When `DASHBOARD_TRUST_RAILWAY_X_REAL_IP` is explicitly enabled, the API accepts
one syntactically valid IP literal from `X-Real-IP`. IPv4-mapped IPv6 literals
are canonicalized to their IPv4 address so both representations share one rate
limit identity. Scoped IPv6 addresses, bracketed values, comma-separated
forwarding chains and malformed values fall back to the ASGI peer address.
This does not make arbitrary private callers trustworthy; enable the flag only
when every path to the API is inside the verified trust boundary.


Rate-limit identity normalization also applies to the direct ASGI peer address
when the Railway header trust flag is disabled or the trusted header is absent
or invalid. IPv4-mapped IPv6 peers share the corresponding IPv4 bucket; scoped
IPv6 peers use the unknown fallback identity.


The process-local sliding-window limiter requires finite, non-boolean numeric
clock readings that never move backwards. Invalid injected clock readings are
rejected before rate-limit bucket state changes; production uses the monotonic
clock by default.


### Session input canonicalization

The server-side session store accepts only 32–128 character ASCII URL-safe
session identifiers and ASCII decimal Discord snowflake IDs. Unicode numeric
lookalikes are rejected. Injected timestamps must be timezone-aware and are
normalized to UTC; prune retention and batch-size controls require strict
integer values.


### Session-retention cleanup throughput

The background session-retention worker removes at most five batches of 500
rows per six-hour cycle. It stops early when a batch is not full, yields between
full batches, and retries after five minutes following a database error. This keeps
cleanup bounded while draining larger backlogs faster than one batch per cycle.


### Initial session cleanup cycle

Startup performs one bounded 500-row prune, then the background worker starts
its first multi-batch cleanup cycle immediately. Later cycles run every six
hours, with a maximum of five 500-row batches per cycle and a yield between
full batches.


### Discord OAuth response limits

OAuth token and profile responses are streamed and capped at 64 KiB; compressed responses are rejected. The callback rejects malformed UTF-8, duplicate JSON object
members, non-standard numeric constants, invalid Unicode scalar values and
oversized responses before persisting a browser session.


### Remaining Discord API response handling

OAuth refresh and guild-list responses use the same 64 KiB identity-encoded JSON
limit and strict parsing as the initial OAuth callback. Guild-member verification
reads only status and retry metadata; it closes the stream without buffering an
unused response body.


The response-size regression suite covers both the exact 64 KiB accepted
boundary and compressed responses are rejected before body parsing.


The guild-member verification integration test uses an unreadable response
stream to ensure the endpoint never buffers or parses a body it does not need.


### Guild-list response size

OAuth token, profile and refresh responses remain limited to 64 KiB. The
current-user guild-list response has a separate 2 MiB identity-encoded response limit to
accommodate larger Discord guild pages while keeping response memory bounded.


Discord API requests explicitly ask for identity encoding. The response reader
rejects compressed payloads and processes identity-encoded bodies in 16 KiB
chunks, avoiding decompression-expansion memory spikes before size enforcement.


Identity encoding is asserted in integration tests for OAuth, token refresh,
guild-list and guild-member verification requests, covering all four outbound
Discord API client paths.


Discord member-verification rate-limit responses normalize Retry-After to a
finite numeric delay between one and 60 seconds, falling back to five seconds
for missing or malformed upstream values.


When Discord supplies Content-Length, the reader validates it and rejects
known-oversized responses before consuming the body. Chunked or undeclared
responses remain protected by the streaming byte counter.

The bounded Discord response reader validates response `Content-Length` before consuming any bytes. Malformed, non-ASCII, duplicate/comma-joined or overlong declarations are rejected immediately; a valid declaration above the endpoint-specific byte ceiling is also rejected before body reads.

The Discord guild-list boundary accepts a guild ID only when it is a positive ASCII decimal value within signed PostgreSQL BIGINT range. Unicode digit lookalikes, signed forms, zero and out-of-range values are discarded before dashboard authorization or database access.

Discord guild-list permission bitfields are validated as unsigned 64-bit values. Calypsa prefers Discord's `permissions_new` decimal string when present; otherwise it accepts legacy `permissions` as either a non-negative JSON integer or an ASCII decimal string. Booleans, negative integers, signed/Unicode-digit/malformed strings, overlong strings and values above `18446744073709551615` are rejected. Guild owners are accepted independently of permission metadata; non-owners still need the Administrator or Manage Server bit.

The Discord OAuth callback validates the profile user ID against PostgreSQL signed BIGINT bounds before attempting session persistence. IDs must be positive ASCII decimal strings of at most 19 digits; malformed or out-of-range provider identities fail OAuth validation and never create a dashboard session.

The guild-list permission bitfield must fit unsigned 64-bit range (`0` through `18446744073709551615`) as well as the ASCII-decimal and 20-digit checks. Values above the 64-bit ceiling are discarded before checking Manage Server bits.

`honeypot_channel_id` and `alert_channel_id` must be positive ASCII decimal Discord snowflakes within signed BIGINT range. The API rejects Unicode digit lookalikes, signed forms, zero and over-range values before applying security settings.

Moderation and audit history query filters `target_id` and `actor_id` use ASCII-only `[0-9]` validation. Unicode decimal characters that Python's `\d` or `int()` might otherwise accept are rejected with HTTP 422.

The process-local dashboard limiter expires entries using elapsed age (`now - timestamp >= window`) rather than `timestamp <= now - window`. This avoids floating-point precision loss when an injected finite monotonic clock has a very large origin, while preserving the exact expiry boundary and bounded-key cleanup.

The inclusive unsigned 64-bit boundary is tested: `18446744073709551615` is accepted, while an over-range value whose low bits include Manage Server is rejected.

The authorization-code callback accepts `expires_in` only as a non-boolean integer in the session store's supported range (1–31,536,000 seconds). Out-of-range, negative, zero, boolean and fractional lifetimes are rejected as invalid provider data before a session is written.

OAuth refresh responses must provide `expires_in` as a non-boolean integer from 1 through 31,536,000 seconds. Invalid values are rejected before refreshed credentials are persisted; the API reports a temporary authentication-refresh failure and retains the existing stored credentials.

The session store rechecks the absolute session deadline after obtaining the row lock and after the remote Discord refresh completes. This prevents a queued or slow refresh request from persisting rotated credentials or returning a session after its 30-day absolute expiry.

Quarantine release is guarded by the `automod.manage` permission and actor role hierarchy. Guild owners may bypass the actor hierarchy check; other actors must outrank the configured quarantine role. Calypsa must independently outrank that role to remove it from a member.


### Discord guild permission serialization compatibility

Discord's current-user guild endpoint can serialize the legacy `permissions` field as either a JSON integer or a decimal string, and may include `permissions_new` as a decimal string. Calypsa prefers `permissions_new` when available and falls back to `permissions`. Both paths are bounded to unsigned 64-bit range and reject booleans, negative values, malformed/non-ASCII strings and overlong values. Guild owners are recognized before permission parsing; all other guilds must still carry Administrator or Manage Server. This behavior is covered by regression tests for integer permissions, `permissions_new`, owner records without a permissions field, booleans, negatives and uint64 overflow.


## Discord Linked Roles

Calypsa publishes one verifiable application metadata value: `account_age_days`,
calculated from the Discord user ID returned by Discord's authenticated
`/users/@me` endpoint. The metadata is an integer and uses comparison type
`2` (integer greater than or equal), so a server administrator can require,
for example, an account age of at least 30 days. The value is not self-reported
and no Discord user access token is stored; the short-lived token is used only
during the callback to update the user's role connection.

The Linked Roles flow is separate from dashboard sign-in. It uses the
confidential OAuth authorization-code flow with `identify role_connections.write`
and deliberately does not use PKCE because Discord does not support PKCE with
`role_connections.write`. The callback validates a short-lived HttpOnly
signed state cookie, checks Discord's `iss` response parameter, bounds
provider responses and clears its state cookie on every completed outcome.
The existing dashboard login PKCE flow is unchanged.

The API needs the already-configured `DISCORD_CLIENT_ID`,
`DISCORD_CLIENT_SECRET`, `DASHBOARD_SESSION_SECRET` and private
`DISCORD_BOT_TOKEN`. Set `DISCORD_LINKED_ROLE_REDIRECT_URI` to the exact
callback URL registered in Discord; when omitted, Calypsa derives it from
`DASHBOARD_OAUTH_REDIRECT_URI` using the same dashboard origin and the
`/auth/linked-role/callback` path.

### Discord Developer Portal setup

1. Under OAuth2, add both exact redirect URLs:
   `https://<dashboard-domain>/auth/discord/callback` and
   `https://<dashboard-domain>/auth/linked-role/callback`.
2. Under General Information, set **Linked Roles Verification URL** to
   `https://<dashboard-domain>/auth/linked-role`.
3. Save the application settings. The first verification attempt registers
   Calypsa's account-age metadata schema using the private bot token.
4. In a server where the app is installed, create or edit a role, open its
   **Links** section, select Calypsa, and add an `account_age_days` requirement.
   Choose the greater-than-or-equal comparison and set the minimum age.

The dashboard frontend proxies `/auth/` to the private API on the same origin;
do not expose the API service or any Discord credentials publicly. If the
verification URL is opened before the metadata schema can be registered,
Calypsa returns a configuration/service-unavailable response and does not
create a partial role connection.


### Reverse-proxy access-log privacy

The dashboard Nginx access log uses the `calypsa_safe` format. It records the
client address, timestamp, method, normalized path, protocol, status and
response byte count, but never the raw request line, query string or Referer
header. This is important for both Discord OAuth callbacks: authorization
codes, signed state values and issuer parameters are query parameters and must
not be persisted in ordinary Railway access logs. Keep the log-format assertions
in the container-build CI job when changing the Nginx template.


### Reaction-role panel publication cleanup failures

The POST reaction-role-panel endpoint still rolls back uncommitted role
mappings when Discord activation fails. If the compensating Discord message
DELETE also fails, the API returns HTTP 502 with the channel ID and temporary
message ID, and confirms that no role mappings were committed. The Dashboard
displays this detail; an operator should manually delete the inert placeholder
before trying Publish again. Request cancellation is not converted into an
HTTP response and continues to propagate.


### Role-panel publication compensation cancellation (Part 641)

If Discord activation fails after the temporary message is created, Calypsa
attempts a compensating DELETE while the database transaction rolls back. If
that DELETE itself is cancelled, the cancellation is propagated rather than
being converted into the Part 639 manual-cleanup HTTP 502. A normal HTTP/runtime
DELETE failure still returns the actionable 502 with the inert placeholder's
channel and message IDs.

## Audit notification reliability settings

The authenticated GET /api/v1/guilds/{guild_id}/audit/operations response includes the current per-guild reliability-alert enabled flag and cooldown. Operators with logs.manage can update these through PUT /api/v1/guilds/{guild_id}/audit/settings using reliability_alerts_enabled (strict boolean) and reliability_cooldown_seconds (strict integer, 60–86,400 seconds). If the cooldown is omitted, the service default is 900 seconds. Zero, booleans, strings and values outside the range are rejected. Extended Management saves alert tuning separately from audit destination and retention so unrelated edits do not reset the alert reservation fingerprint/cooldown state.


## Community ticket-panel inventory

`GET /api/v1/guilds/{guild_id}/community` includes `ticket_panels`, a newest-first list capped at 25 rows and scoped to the requested guild; `ticket_settings`, the selected guild's current ticket category, staff role, transcript destination and safe update metadata; and `ticket_summary`, accurate aggregate counts for open/closed/other tickets and active/inactive panels. It requires the existing authenticated Dashboard access check and `community.manage` permission before database access. Each panel row contains only `id`, `channel_id`, `message_id`, `created_by`, `is_active` and `created_at`; ticket settings contain only `category_id`, `staff_role_id`, `transcript_channel_id`, `updated_by` and `updated_at` (IDs are decimal strings or null); the summary contains only five non-negative integer counts. The Dashboard hydrates the ticket-settings form from this response on initial load, refresh and guild switch, preventing an empty form from overwriting existing configuration, and displays the aggregate counts separately from the paginated detail inventory. The summary uses one aggregate SQL statement and does not load ticket rows or transcript contents. No ticket transcript or content is exposed. Dashboard publishing and deactivation are available through the dedicated lifecycle endpoints below; prefix/slash commands remain supported.


## Paginated Dashboard ticket inventory and history

GET /api/v1/guilds/{guild_id}/community/tickets?limit=25&page=1&status=all&member_id=<snowflake> returns a guild-scoped, newest-first page of ticket metadata and requires the authenticated Dashboard guild-access boundary plus community.manage before database access. limit is bounded to 1–25, page to 1–1,000, status is all, open, closed or other, and optional member_id filters by ticket opener. The response contains items (only id, channel_id, opener_id, status, closed_by, created_at, closed_at and has_transcript), limit, page, status, member_id and has_more. The query selects only these metadata columns plus a SQL boolean for transcript availability; it never selects or returns transcript text. Stable ordering uses creation time and ticket ID. Invalid query values return HTTP 422; database errors return HTTP 503. The existing close action continues to queue the durable bot job and does not directly mutate Discord from the API.

## Dashboard ticket-panel publishing

`POST /api/v1/guilds/{guild_id}/community/ticket-panels` accepts `{ "channel_id": "<snowflake>" }`, requires the authenticated guild-access boundary and `community.manage` before database or Discord access, and returns HTTP 201 with `panel_id`, `channel_id`, `message_id` and `is_active`. The selected target must be a text channel in the requested guild; the configured ticket category must still exist and be a category channel. Ticket configuration must already include a category and staff role.

Publishing is a staged, non-replaying external workflow: the API posts an inert embed placeholder once, persists the guild/channel/message/actor binding as an inactive panel row, adds the persistent `calypsa_ticket_open:{panel_id}` button, then activates the database row. The bot's existing component handler remains database-authoritative and rejects interactions until the row is active. If Discord component activation fails, the API best-effort removes components and keeps the panel row inactive; the original message and row are retained. If the Discord POST response is ambiguous, the API returns HTTP 503 and explicitly asks the operator to inspect the channel before retrying; the Dashboard does not automatically retry POST requests. Publication records the metadata-only `ticket_panel_published` audit event. No ticket transcript or message content is stored in audit details.

## Paginated community ticket-panel inventory

`GET /api/v1/guilds/{guild_id}/community/ticket-panels?limit=25&page=1&status=all` returns one newest-first page of persistent ticket panels. It uses the same authenticated Dashboard access check and requires `community.manage` before opening a database session. Query parameters: `limit` (integer 1–25, default 25), `page` (integer 1–1000, default 1), and `status` (`all`, `active` or `inactive`, default `all`). Invalid values return HTTP 422. The response contains `items` (each item is exactly `id`, `channel_id`, `message_id`, `created_by`, `is_active`, `created_at`), `limit`, `page`, `status` and `has_more`. The existing `CommunityWorkflowService.list_ticket_panels_page` provides guild scoping, stable newest-first ordering, status filtering and bounded `limit + 1` lookahead. No ticket transcript/content or mutation controls are exposed. Invalid query values use FastAPI's standard JSON error envelope, for example `{"detail":"limit must be between 1 and 25."}` with HTTP 422.

`DELETE /api/v1/guilds/{guild_id}/community/ticket-panels/{panel_id}` deactivates one panel in the requested guild and requires `community.manage` before database access. It persists `is_active=false` first through `CommunityWorkflowService`; it never deletes the panel row or Discord message. If the panel was active, the API best-effort edits the original message to disable the `calypsa_ticket_open:{panel_id}` button and writes the existing metadata-only `ticket_panel_deactivated` audit event with `message_updated`. The component handler always checks the database state, so a Discord 403/404/rate limit/upstream failure cannot leave an inactive panel able to open tickets. Response fields are `panel_id`, `is_active`, `changed` and `message_updated` (`true`, `false`, or `null` when no update was needed). A panel ID not owned by the guild returns HTTP 404; invalid IDs return HTTP 422.


## Single-member Dashboard moderation queue

`POST /api/v1/guilds/{guild_id}/moderation/actions` accepts one immediate durable moderation job. The authenticated guild-access boundary and the action-specific Calypsa permission are checked before the route opens a database session: `moderation.warn`, `moderation.timeout`, `moderation.kick`, `moderation.ban` or `moderation.softban`. The strict JSON body is `target_user_id` (ASCII Discord snowflake string), `action`, `reason` (1–1,000 trimmed characters), `confirmation` (exactly `EXECUTE MODERATION`), and optional integer `duration_seconds`. Timeout requires 1–2,419,200 seconds (28 days); all other actions reject a duration. Self-targeting, unsupported actions, malformed/over-range IDs and incorrect confirmation return HTTP 422; missing action permission returns HTTP 403.

The API does not call Discord. It stores one `moderation_action` ScheduledJob with the authenticated actor ID, target ID, action, reason and duration, `run_at=now`, and `max_attempts=1`; response HTTP 202 returns `job_id`, `status`, `action`, `target_user_id` and `queued`. The existing scheduled worker re-fetches current actor/target membership and delegates to `ModerationService.execute`, which rechecks Calypsa RBAC, actor/bot Discord permissions, role hierarchy, moderation exemptions and action-specific rules before creating the case and contacting Discord. Existing durable external-effect markers and ambiguous-outcome quarantine remain authoritative; an unknown result is never automatically retried. Existing prefix/slash moderation commands are unchanged.

## Safe Discord role creation from Extended Management

POST /api/v1/guilds/{guild_id}/discord-roles requires the authenticated guild boundary and roles.manage before opening the queueing database session. The strict JSON body accepts only name (1–100 printable characters), optional color_hex (#RRGGBB) and exact confirmation (CREATE DISCORD ROLE). The API rejects @everyone, @here, control characters, malformed colors and incorrect confirmation with HTTP 422; missing roles.manage returns HTTP 403. It queues one immediate role_action job with action=create, authenticated actor ID, name and numeric color, max_attempts=1, and returns HTTP 202 with job_id, status, name and queued. It does not call Discord.

The bot worker re-fetches the operator, bot member and current role list, rechecks Calypsa roles.manage and both actor/bot Discord Manage Roles permissions, serializes role creation within the guild worker, and rejects case-insensitive duplicate names. It creates only a role with Permissions.none(), hoist=False and mentionable=False, then records a metadata-only discord_role_created audit event. No permission bitfield, position, hoist, mentionability, deletion or member assignment is accepted from the browser. Existing prefix/slash commands, role panels, temporary grants and persisted-role workflows are unchanged.


## Single-member Discord role assignment and revocation

`POST /api/v1/guilds/{guild_id}/discord-roles/assignments` requires the authenticated guild boundary and `roles.manage` before opening the queueing database session. The strict JSON body accepts only `target_user_id` and `role_id` (canonical ASCII Discord snowflake strings), `action` (`assign` or `revoke`), `reason` (1–1,000 trimmed characters), and action-specific typed `confirmation` (`ASSIGN DISCORD ROLE` or `REVOKE DISCORD ROLE`). The API rejects self-targeting, unsupported actions, malformed/non-canonical/over-range IDs, missing reasons, incorrect confirmation and extra fields with HTTP 422; missing `roles.manage` returns HTTP 403.

The API queues one immediate `role_action` job with `assign_member` or `revoke_member`, authenticated actor ID, target ID, role ID and reason, with `max_attempts=1`; response HTTP 202 returns `job_id`, `status`, `action`, `target_user_id`, `role_id` and `queued`. The API never calls Discord. The bot worker re-fetches the operator, target, bot member and live role inventory, rechecks `roles.manage`, actor/bot Discord Manage Roles and both role hierarchies, and rejects owner/bot targets, @everyone, managed roles and roles at/above the operator or bot. It serializes role changes with role creation per guild, rechecks live state under the lock, applies only one role, and records a metadata-only `discord_member_role_assigned` or `discord_member_role_revoked` audit event. Already-satisfied requests are idempotent no-ops. The existing external-effect marker quarantines uncertain Discord outcomes as `delivery_unknown`; they are never automatically replayed. Role deletion, permission bitfields, role positioning and bulk assignment are not exposed.


## Discord role catalog for member assignment

`GET /api/v1/guilds/{guild_id}/roles/catalog` requires `roles.manage` and returns only roles the bot can safely assign: managed roles, the @everyone role, roles at or above the bot's highest role, and roles containing blocked privileged permissions are omitted. Each entry contains only `id`, `name`, `position` and integer `color`; permission bitfields are never serialized. The Extended Management role-assignment form loads this catalog on demand and on each panel reopen/refresh, filters it locally by role name, and submits only the selected role ID to the existing single-member assignment/revocation queue endpoint. Catalog failures are isolated from unrelated Dashboard operations. The worker remains authoritative and rechecks live role state and hierarchy before applying a change.
