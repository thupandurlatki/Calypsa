# Calypsa Release Checklist

Use this checklist for every production release. CI success and production approval are separate gates.

## A. Source and CI gate

- [ ] Confirm the intended branch and commit are correct.
- [ ] Confirm the default command prefix is `;` consistently across config, `.env.example`, README and the operations runbook.
- [ ] Confirm no secrets, credentials, private URLs or local environment files are committed.
- [ ] Confirm Python 3.11, 3.12 and 3.13 unit-test jobs pass.
- [ ] Confirm dashboard tests and production build pass.
- [ ] Confirm the persisted command-tree fingerprint is active and COMMAND_SYNC_FORCE is false unless a deliberate one-off sync is intended.
- [ ] Confirm `npm audit --audit-level=high` reports no high/critical dashboard dependency advisories.
- [ ] Confirm PostgreSQL 16 migration upgrade, `alembic check` and backup/restore integration pass.
- [ ] Confirm API and frontend container builds pass.
- [ ] Review the migration graph and ensure there is one Alembic head.
- [ ] Complete the compatibility pass: prefix/slash parity, help/usage, RBAC, audit logging, tests, docs and lifecycle hooks.
- [ ] Verify `/permissions` and `;permissions` return the same catalog decisions while using the bounded batch RBAC lookup; cover owner bypass, explicit deny/allow precedence and wildcard grants.
- [ ] Confirm source-level authorization permission literals and channel-management permission mappings are all included in the canonical RBAC catalog.
- [ ] Verify RBAC shared services reject invalid IDs, booleans, out-of-range priorities, malformed permission strings and naive expiry timestamps before database access.
- [ ] Verify RBAC role listing rejects invalid guild IDs before issuing its database query.
- [ ] Verify RBAC permission/assignment/revocation events are written only for actual state transitions and always retain actor/target attribution.
- [ ] Verify a managed role's grants and role overrides from another guild never affect effective permission results; keep same-guild user overrides working.
- [ ] Verify user-level permission overrides are scoped by guild even when the Discord user ID is the same across servers.
- [ ] Verify a foreign-guild `rbac.manage` grant and high-priority role ID cannot authorize management of local managed roles or create local grants/audit events.
- [ ] Verify moderation exemptions stored for another guild do not exempt the same user/role in the current guild.
- [ ] Verify RBAC assignments with past expiry timestamps stop granting permissions while non-expiring and future-expiring assignments remain active.
- [ ] Review the diff and release notes; confirm no unrelated behavior was removed.

## B. Production database gate (only when applicable)

- [ ] Confirm a recent provider backup/snapshot completed and its recovery path is understood.
- [ ] Review migration lock/availability implications and schedule a maintenance window if needed.
- [ ] Confirm the observed production Alembic revision and expected target head.
- [ ] Confirm the existing Calypsa Railway worker has exactly one pre-deploy command: `alembic upgrade head`.
- [ ] Confirm no API or second worker service runs a competing migration command.
- [ ] Verify the Railway pre-deploy migration step succeeds before the new worker starts.
- [ ] Do not use downgrade as an unreviewed rollback.

## C. Railway deployment gate

- [ ] Confirm the existing Calypsa worker service is the intended target; do not create a duplicate worker.
- [ ] Confirm required variables exist in Railway without copying their values into logs or chat.
- [ ] Deploy the intended commit and wait for Railway `SUCCESS`.
- [ ] Verify the deployment commit hash.
- [ ] Inspect startup logs for Discord login and expected guild connection.
- [ ] Verify database connectivity, scheduler, audit outbox and critical command paths.
- [ ] Verify one representative prefix and slash command for each changed command family.
- [ ] If the dashboard is separately provisioned, verify API health, OAuth callback, session cookie flags, RBAC and frontend proxy; otherwise explicitly mark dashboard deployment as not provisioned.
- [ ] If the dashboard is deployed on Railway, verify the OAuth limiter replica constraint and confirm DASHBOARD_TRUST_RAILWAY_X_REAL_IP is enabled only for a trusted Railway ingress boundary.
- [ ] Verify session refresh serialization, malformed-cookie handling, logout token erasure and database-outage responses.\n- [ ] Verify Discord invalid_grant refresh responses revoke the unusable session and require a fresh sign-in.
- [ ] Verify the PKCE verifier is absent from the authorization URL and both short-lived state/verifier cookies have the expected HttpOnly, SameSite and Secure flags.
- [ ] Verify oversized RBAC role and AutoMod rule path IDs are rejected before database access.
- [ ] Verify audit and moderation CSV exports neutralize formulas preceded by whitespace, control characters and invisible Unicode.
- [ ] Verify Unicode format controls and NFKC compatibility formula characters are neutralized without mutating safe exported text.
- [ ] Verify malformed lone-surrogate audit values cannot break UTF-8 CSV responses.
- [ ] Verify nested audit details redact webhook URLs, bearer credentials, JWTs and signing/access/refresh keys.
- [ ] Verify nested audit details redact signatures, CSRF tokens, OTP/MFA and one-time verification codes.
- [ ] Verify Discord access_denied and missing-code callbacks clear both temporary OAuth cookies without reflecting provider error text.
- [ ] Verify the dashboard sign-in UI displays accessible safe messages for all known OAuth callback error codes.
- [ ] Verify a tampered PKCE verifier cookie is rejected as invalid_state and never reaches Discord token exchange.
- [ ] Verify invalid_grant revocation also expires the browser session cookie with HttpOnly and Secure attributes.

## D. Rollback and closure

- [ ] Identify the last known-good application commit.
- [ ] Confirm whether a schema migration was applied and whether the old application is schema-compatible.
- [ ] Roll back application code only when schema compatibility is established.
- [ ] Preserve PostgreSQL data and audit evidence; no destructive restore without explicit review.
- [ ] Record commit, migration revision, Railway deployment ID, CI run and smoke-test outcome.
- [ ] Update the implementation roadmap with verified status only.

## Current project caveats

- Production topology is four Railway services: one Discord worker, PostgreSQL, a private Dashboard API and the public Dashboard frontend. The frontend is https://calypsa-dashboard-production.up.railway.app; the API remains private at calypsa-api.railway.internal:8000. The worker alone runs the single pre-deploy command `alembic upgrade head`.
- Production migrations run through the existing Railway worker's single `alembic upgrade head` pre-deploy command. The dashboard API does not run migrations; do not launch a parallel manual runner.
- CI migration tests use an ephemeral PostgreSQL database and do not modify production data.


- [x] Automated regression: same-origin mutation succeeds; cross-origin Origin, cross-site Fetch Metadata and same-site sibling-origin requests fail closed with HTTP 403 and private security headers (tests/test_api.py).

- [x] Automated regression: malformed Host/port and duplicate Host/Origin/Sec-Fetch-Site headers fail closed with expected 400/403 responses and no middleware 500 (tests/test_api.py).

- [x] Automated regression: HTTPS Origin succeeds through the private HTTP API hop by matching the configured public OAuth callback origin; arbitrary forwarded-protocol headers are not trusted (tests/test_api.py).

- [x] Automated regression/config check: a same-site sibling Host is rejected despite a canonical Origin, and dashboard/nginx.conf.template forwards the original Host with $http_host (tests/test_api.py).

- [x] Configuration/regression check: Nginx forwards the incoming X-Real-IP header; DASHBOARD_TRUST_RAILWAY_X_REAL_IP defaults to false and invalid/ambiguous values fail closed (tests/test_api.py and dashboard/nginx.conf.template).


## Massban approval release checks

- [x] Shared service rejects malformed or out-of-range IDs, boolean/fractional limits, non-boolean review decisions, non-string notes/results and naive timestamps before database access (Part 464).

- [x] Confirm migration `0060_massban_approval_request` is the single Alembic head (migration graph regression); Railway worker is configured with the sole `alembic upgrade head` pre-deploy command, and production logs show upgrade from 0059 to 0060 before the worker logged in and connected (2026-12-22 deployment `d98b8bf7-b315-420e-b592-aab257d579bc`).
- [x] Verify prefix command registration and slash command registration/parity for `massban`, `massban-cancel`, `massban-requests`, `massban-inspect` and `massban-review` (prefix inventory / slash command tests).
- [x] Automated database-backed tests cover pending request creation without executing bans, requester self-review prevention, distinct-reviewer approval, per-target result persistence and correlated audit records.
- [ ] Manual staging-only end-to-end check remains outstanding: in a non-production test guild with test accounts only, confirm the prefix and slash confirmation UX and review/inspection flow against Discord, including DMs/ephemeral responses. No live-guild verification is claimed.
- [x] Automated service tests cover rejection, in-window requester cancellation, 24-hour expiry, post-expiry cancellation transitioning to expired, and same-reviewer approved-unclaimed recovery before the deadline; a different reviewer cannot claim execution (Parts 469–470).
- [ ] Verify an approved-but-unclaimed request can be resumed by the same reviewer before its original 24-hour deadline, but expires with an audit event and cannot be claimed after that deadline.
- [x] Automated policy/service tests prove Moderator receives `moderation.massban.approve` but not `moderation.massban.bypass_approval`; direct bypass writes `massban_approval_bypassed` and delegates each ban to ModerationService.
- [ ] Manual staging-only end-to-end check remains outstanding for the explicit confirmation UI, Discord Ban Members and role hierarchy behavior. Do not test on production members.
- [x] Automated regression tests preserve Discord 5xx/408 and transport-timeout outcomes as `unknown` for direct and approved execution, while known rejection paths remain `failed` (tests/test_massban_approvals.py).
- [ ] Never test massban execution against real production members. For an interrupted `executing` request or any `unknown` target, inspect stored per-target state, Discord ban state and moderation cases; do not replay automatically.


## Channel-management release checks

- [x] Shared service rejects boolean, fractional, string, null and out-of-range purge/slowmode arguments before authorization or side effects (Part 465).
- [x] Verify successful purge and slowmode changes persist actor-attributed channel audit events with exact deleted-count/delay values (Part 466).
- [x] Verify Discord purge/slowmode errors do not create success audit events and surface as ChannelManagementError (Part 466).
- [x] Verify purge, lock, unlock and slowmode reject cross-guild actors before Discord side effects; unlock-all preserves saved lock state and creates no success audit (Part 467).


- [x] Verify concurrent channel-lock insert conflicts roll back and cannot call Discord permission mutation (Part 468).


- [x] Verify a requester cannot cancel a request after its original 24-hour deadline; the request becomes expired and the expiry audit is persisted by both command handlers (Part 469).


## Part 470 verification notes

The migration and dashboard security checks above are marked complete from
source-level regression tests plus the production configuration/log evidence
recorded in the runbook. Live massban interaction with a non-production Discord
test guild remains unchecked and must not be inferred from unit/service tests.
