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
- [ ] Verify session refresh serialization, malformed-cookie handling, logout token erasure and database-outage responses.
- [ ] Verify Discord invalid_grant refresh responses revoke the unusable session and require a fresh sign-in.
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

## Current project topology and caveats

- Production runs four Railway services: the existing Discord worker, PostgreSQL, the private Dashboard API, and the public Dashboard frontend. The worker remains the only Discord bot process.
- The Dashboard API runs one replica at `calypsa-api.railway.internal:8000`; the public frontend is `https://calypsa-dashboard-production.up.railway.app` and proxies same-origin API/auth/health routes.
- Production migrations run only through the existing worker's single `alembic upgrade head` pre-deploy command. The API does not run migrations; never launch a parallel migration runner.
- The API and worker keep `DASHBOARD_TRUST_RAILWAY_X_REAL_IP=false` for the current private Nginx-to-API hop. Do not enable forwarded-IP trust without a separately verified ingress boundary.
- CI migration and concurrency tests use an ephemeral PostgreSQL database and do not modify production data.


- [ ] Verify dashboard mutation CSRF protections: same-origin write succeeds; cross-origin Origin, cross-site Fetch Metadata and sibling-subdomain requests are rejected with HTTP 403 and private security headers.

- [ ] Verify malformed Host/port values and duplicate Origin headers fail closed with HTTP 403 (no middleware 500).

- [ ] Verify HTTPS browser Origin succeeds through the private HTTP Nginx-to-API hop using the configured OAuth callback origin; do not rely on untrusted forwarded-protocol headers.

- [ ] Verify a same-site sibling hostname is rejected even when the Origin header equals the configured dashboard origin; confirm Nginx preserves Host authority with $http_host.

- [ ] Verify Nginx forwards the Railway edge X-Real-IP value to the API, while API trust remains disabled by default and is enabled only on a dedicated API with a verified private-network trust boundary.


## Massban approval release checks

- [x] Shared service rejects malformed or out-of-range IDs, boolean/fractional limits, non-boolean review decisions, non-string notes/results and naive timestamps before database access (Part 464).
- [x] Verify concurrent request creation cannot exceed the 50-per-guild or 5-per-requester pending caps on PostgreSQL (Part 465; GitHub Actions run #2196 passed the PostgreSQL concurrency integration job).

- [ ] Confirm migration revision `0060_massban_approval_request` is present at the single Alembic head and the controlled pre-deploy migration succeeds exactly once.
- [ ] Verify both prefix and slash command registration for `massban`, `massban-cancel`, `massban-requests`, `massban-inspect` and `massban-review`.
- [ ] In a non-production test guild with test accounts only, verify requester confirmation creates a pending request without banning anyone; requester self-review is rejected; a distinct Moderator can inspect and approve; and per-target moderation cases/audit outcomes are recorded.
- [ ] Verify reject, requester cancellation, 24-hour expiry and same-reviewer retry for an approved-but-unclaimed request.
- [ ] Verify an approved-but-unclaimed request can be resumed by the same reviewer before its original 24-hour deadline, but expires with an audit event and cannot be claimed after that deadline.
- [ ] In the non-production test guild, verify a test actor with both `moderation.massban` and `moderation.massban.bypass_approval` can execute directly only after explicit confirmation; verify Moderator has no bypass grant by default and direct execution still enforces `moderation.ban`, Discord Ban Members, hierarchy and exemptions while recording `massban_approval_bypassed` plus normal per-target cases.
- [ ] Verify Discord 5xx/408 and transport-timeout outcomes are stored as `unknown` (not definite `failed`) for both direct-bypass and approved execution; verify clear permission/not-found rejections remain `failed`.
- [ ] Never test massban execution against real production members. For an interrupted `executing` request or any `unknown` target, inspect stored per-target state, Discord ban state and moderation cases; do not replay automatically.


## Backup service boundary checks (Part 537)

- [ ] Validate guild/actor IDs, backup/request UUIDs and one-time restore tokens before database access.
- [ ] Reject boolean and non-integer list, authorization TTL and cleanup bounds.
- [ ] Reject naive or malformed cleanup timestamps before database access.
- [ ] Return a controlled invalid-payload result for non-object backup JSON.
- [ ] Compatibility pass: prefix/slash backup commands continue sharing BackupService; backup checksum, preview fingerprint, actor-bound single-use authorization, additive-only restore, role-ID remapping, audit records, schema and worker lifecycle remain unchanged.
- [ ] No migration, permission or command change is required.


## Channel and massban compatibility regression checks (Part 538)

- [ ] Normalize Discord purge HTTP failures and verify no success audit is written for a failed operation.
- [ ] Verify purge/slowmode success audit entries preserve actor, channel and action results.
- [ ] Verify purge, lock, unlock and slowmode reject foreign-guild actors before Discord permission lookups or side effects.
- [ ] Verify unlock-all retains saved lock rows and emits no success audit when an actor belongs to another guild.
- [ ] Verify a losing concurrent channel-lock insert rolls back before Discord permission changes.
- [ ] Verify an approved-but-unclaimed massban execution can only be claimed by its original reviewer.
- [ ] Compatibility pass: prefix/slash command registration and syntax, dynamic help, RBAC grants, existing advisory-lock serialization, ambiguous Discord outcome recovery, audit events, migrations and worker lifecycle remain unchanged.
- [ ] No migration, new permission or command syntax change is required.


## Previously implemented concurrency and recovery safeguards (Parts 493–536)

- [ ] Verify warning escalation and warning-policy updates remain serialized; never automatically replay an ambiguous escalation.
- [ ] Verify quarantine release/join processing and policy changes remain coordinated with their persisted role state.
- [ ] Verify structure-recovery snapshots are validated and ambiguous recovery attempts remain available for manual inspection.
- [ ] Verify AutoMod stored timeout policies are validated and ambiguous timeout/deletion outcomes remain classified as unknown.
- [ ] Verify RBAC/managed-role, security allowlist, role-lifecycle, ticket, blacklist and giveaway service mutations retain their concurrency regression coverage.
- [ ] Verify backup creation retention remains guild-scoped and PostgreSQL-serialized, and stored backup payload validation fails closed.


## Massban permission-drift regression checks (Part 539)

- [ ] Verify direct bypass re-checks actor and bot Discord Ban Members permissions before the bypass audit event.
- [ ] Verify cross-guild actors fail closed before any audit or moderation side effect.
- [ ] Verify approved massban remains approved/unclaimed when the bot loses Ban Members after review.
- [ ] Verify the original reviewer can resume only after the Discord permission precondition is restored.
- [ ] Compatibility pass: slash/prefix preflight, RBAC checks, direct-bypass permission, approval single-use claim, per-target audit/results, and moderation outcome-unknown handling remain aligned.
- [ ] No migration, new permission, dependency or command syntax change.


## Direct massban input-boundary regression checks (Part 540)

- [ ] Verify 1–5 positive unique target IDs are required at the shared direct-execution service boundary.
- [ ] Verify every target belongs to the requested guild before the bypass audit is written.
- [ ] Verify blank, non-string and overlong reasons are rejected before the bypass audit.
- [ ] Verify invalid batches create no bypass audit and do not start moderation actions.
- [ ] Compatibility pass: prefix/slash parsing, permission-bypass RBAC, Discord permission checks, actor ownership, audit content, and per-target unknown-outcome recovery remain unchanged.
- [ ] No migration, new permission, dependency or command syntax change.

- [ ] Verify direct massban rechecks `moderation.ban` before writing its bypass audit event; missing permission must leave no bypass audit.
- [ ] Verify approved massban rechecks `moderation.massban.approve` and `moderation.ban` before consuming its execution claim; missing permission leaves the request approved and unclaimed, while expiry is still persisted first.

- [ ] Verify unauthorized massban request creation is rejected by the shared service before request/audit persistence.
- [ ] Verify unauthorized massban approval/rejection is rejected before review state changes; approval additionally requires `moderation.ban`.
- [ ] Verify cross-guild or mismatched actor IDs fail closed and guild-owner authorization remains intact.


## Massban cancellation identity regression checks (Part 543)

- [ ] Verify the shared cancellation service rejects actors from another guild before database access.
- [ ] Verify a caller cannot spoof a different requester ID to cancel another member's request.
- [ ] Verify both prefix and slash cancellation commands pass the current Discord guild and actor to the shared service.
- [ ] Preserve requester-only ownership, pending-only transition, expiry audit and existing confirmation/review behavior.


## Massban request read authorization checks (Part 544)

- [ ] Verify pending-request listing requires moderation.massban.approve at the service boundary before expiry processing or result disclosure.
- [ ] Verify request inspection is limited to the original requester or a currently authorized reviewer.
- [ ] Verify cross-guild actors and mismatched guild IDs fail closed.
- [ ] Verify prefix and slash commands pass actor/guild context and preserve requester self-inspection and same-reviewer recovery.


## Massban pending-list validation order (Part 545)

- [ ] Verify malformed guild IDs and non-integer/out-of-range limits are rejected before RBAC/database lookup.
- [ ] Verify valid inputs still require reviewer permission before listing or expiry processing.


## Massban execution-claim boundary (Part 546)

- [ ] Verify the public claim method rejects an actor from another guild.
- [ ] Verify missing reviewer RBAC or Discord Ban Members does not consume an approved request.
- [ ] Verify bot Ban Members permission is rechecked immediately before claim.
- [ ] Verify malformed request IDs fail before RBAC/database access.
- [ ] Verify only the original reviewer can claim an approved request and expiry is still persisted first.


## Massban result persistence identity (Part 547)

- [ ] Verify cross-guild actors cannot write per-target execution results.
- [ ] Verify a caller cannot finalize an execution using a different reviewer ID.
- [ ] Verify valid reviewer context can still persist completed, failed and unknown outcomes after the Discord action.


## Direct massban preflight order (Part 548)

- [ ] Verify invalid actor/guild identifiers and cross-guild actors fail before permission checks.
- [ ] Verify invalid target batches and blank/oversized reasons fail before Discord permission inspection and RBAC/database access.
- [ ] Verify valid direct bypass still requires actor/bot Discord Ban Members and Calypsa moderation.ban before writing the bypass audit.


## Database-bound slash interaction acknowledgement (Part 549)

- [ ] Verify lockdown defers before its database-backed RBAC checks and reports denial ephemerally.
- [ ] Verify status and voice-test defer before opening a database session.
- [ ] Verify massban defers before RBAC and remote member fetches, and still presents the confirmation view.
- [ ] Verify all permission-denied responses remain ephemeral and no moderation action occurs before confirmation.


## AutoMod authorization interaction guard (Part 550)

- [ ] Verify the shared AutoMod authorization helper defers before its RBAC database session when invoked directly.
- [ ] Verify an already-deferred caller is not deferred a second time.
- [ ] Verify missing automod.manage still produces an ephemeral denial and no AutoMod mutation.


## Registered slash-command acknowledgement guard (Part 551)

- [ ] Verify CI discovers top-level slash commands and nested command groups.
- [ ] Verify every discovered callback with direct database-session access defers before that access.
- [ ] Verify the guard inspects a meaningful minimum number of registered database-backed callbacks.


## Massban confirmation one-shot behavior (Part 552)

- [ ] Verify duplicate staff-approval clicks create only one durable request.
- [ ] Verify duplicate direct-bypass clicks start only one execution.
- [ ] Verify cancel is rejected once confirmation processing has claimed the view.
- [ ] Verify confirm is rejected once cancellation has claimed the view.
- [ ] Verify only the original requester can confirm or cancel and current approval/bypass checks remain active.


## Massban confirmation expiry (Part 553)

- [ ] Verify an untouched confirmation view edits its ephemeral message to an expired/no-bans-executed state.
- [ ] Verify both buttons are disabled after expiry.
- [ ] Verify expiry does not interrupt a confirmation already in progress.
- [ ] Verify the slash command retains the returned ephemeral message handle.


## Lockdown command-surface contract (Part 554)

- [ ] Verify slash `/lockdown` and `/panic` have descriptions that accurately state immediate execution after authorization.
- [ ] Verify `/panic` delegates to the same lockdown callback as `/lockdown`.
- [ ] Verify slash commands do not add a confirmation UI; retain the regression for immediate execution.
- [ ] Verify prefix `;lockdown full`, `;lockdown slow [seconds|disable]` and `;lockdown disable` work without a confirmation argument; `;panic` is argument-free and delegates to full lockdown.
- [ ] Verify retired `CONFIRM` arguments are rejected for lockdown/panic while prefix massban remains confirmation-gated.
- [ ] Verify prefix massban remains confirmation-gated.


## Scheduled-job cancellation race protection (Part 556)

- [ ] Verify only the creator or an authorized manager can cancel a job in its own guild.
- [ ] Verify cancellation returns false once a worker has claimed the job.
- [ ] Verify PostgreSQL cancellation row locking makes a concurrent `FOR UPDATE SKIP LOCKED` worker leave the job unclaimed.
- [ ] Verify a successful cancellation writes the existing audit event and never clears an active worker lease.



## Server-wide slowmode authorization boundary (Part 557)

- [ ] Verify prefix `;lockdown slow [seconds|disable]` checks `channels.lockdown` before enumerating or changing any text channels.
- [ ] Verify every channel update still checks `channels.slowmode` and both actor/bot Discord Manage Channels permissions.
- [ ] Verify ordinary `;slowmode <seconds>` remains channel-scoped and does not require `channels.lockdown`.
- [ ] Verify dynamic prefix help states both RBAC permissions required by global slowmode.
- [ ] Verify `;lockdown slow disable` is documented as disabling slowmode, not restoring saved permission overwrites.



## Scheduled-job retry and failure audit trail (Part 558)

- [ ] Verify a retryable handler failure writes one `scheduled_job_retry_scheduled` event with attempt and next-run metadata.
- [ ] Verify a final handler failure writes one `scheduled_job_failed` event.
- [ ] Verify an expired lease reclaimed below the attempt limit writes one `scheduled_job_lease_reclaimed` event.
- [ ] Verify an expired lease at the attempt limit becomes failed with one audit event.
- [ ] Verify concurrent PostgreSQL workers cannot duplicate the attempt-exhaustion audit event.
- [ ] Verify raw error text and job payload contents are not copied into audit details.



## Community settings and AFK first-write safety (Part 559)

- [ ] Verify setting one community destination preserves the other destination.
- [ ] Verify clearing one destination does not clear the other destination.
- [ ] Verify concurrent first-time suggestion/report destination writes both persist without a unique-key failure or hybrid loss.
- [ ] Verify repeated AFK updates retain one row per guild/member and update the reason.
- [ ] Verify concurrent first-time AFK writes create exactly one row per guild/member.
- [ ] Verify AFK clear is idempotent and guild-scoped.
- [ ] Verify prefix/slash syntax and existing `community.manage` authorization remain unchanged.


## Giveaway announcement worker claims (Part 560)

- [ ] Verify concurrent PostgreSQL workers can claim a giveaway only once.
- [ ] Verify an active claim is omitted from due-giveaway scans.
- [ ] Verify an expired claim can be reclaimed by a replacement worker.
- [ ] Verify stale worker tokens cannot release or complete a replacement claim.
- [ ] Verify a successful result announcement clears its claim and is no longer due.
- [ ] Verify Discord original-message editing, winner notification marker, reroll and retry behavior remain intact.
- [ ] Verify no prefix/slash command syntax, RBAC permission, or manual database operation was introduced.


## Giveaway lease renewal (Part 561)

- [ ] Verify the current claim token can renew its lease.
- [ ] Verify a stale/replaced token cannot renew the claim.
- [ ] Verify long reaction imports periodically renew before lease expiry.
- [ ] Verify renewal loss stops further edit/history/send actions.
- [ ] Verify no migration, command syntax, or RBAC permission changes are introduced.


## Community persistence input boundaries (Part 562)

- [ ] Verify invalid guild/member/channel/message IDs fail before database access.
- [ ] Verify poll question, option list, option text and duration bounds are enforced.
- [ ] Verify suggestion content and report reason types/lengths are enforced.
- [ ] Verify suggestion review status and reviewer IDs are validated before lookup.
- [ ] Verify suggestion review queries use a row lock on PostgreSQL.
- [ ] Verify AFK lookup rejects non-list or malformed member IDs.
- [ ] Verify prefix command syntax, RBAC requirements, embeds, and existing stored rows remain compatible.
- [ ] Verify no schema migration is introduced.


## Audit outbox pending-count accuracy (Part 563)

- [ ] Verify the worker flushes the processing transition before recounting pending rows.
- [ ] Verify claiming one of two pending rows reports exactly one remaining pending row with autoflush disabled.
- [ ] Verify the claimed row remains processing and the other row remains pending.
- [ ] Verify attempt numbering, delivery ordering, lease recovery, and retry behavior remain unchanged.
- [ ] Verify no migration, permission, or command changes are introduced.


## Giveaway lookup identifier validation (Part 564)

- [ ] Verify boolean, non-integer, zero and negative guild IDs are rejected before querying.
- [ ] Verify boolean, non-integer, zero, negative and out-of-range giveaway IDs are rejected before querying.
- [ ] Verify valid lookups remain scoped to the requested guild and use the existing row lock.
- [ ] Verify command syntax, permissions, stored rows and schema remain unchanged.


## Refreshing locked community workflow reads (Part 565)

- [ ] Load giveaway and open-ticket rows into one session, update them in another, and verify a repeated locked lookup refreshes the original ORM objects.
- [ ] Verify the ticket lookup remains restricted to open tickets.
- [ ] Verify giveaway guild scoping, ticket behavior, command syntax and RBAC permissions remain unchanged.
- [ ] Verify no schema migration is introduced.



## Direct massban bypass RBAC boundary (Part 566)

- [ ] Verify the shared direct-execution service requests all three grants: `moderation.massban`, `moderation.massban.bypass_approval`, and `moderation.ban`.
- [ ] Verify omission of each grant independently rejects direct execution before a `massban_approval_bypassed` audit event is written.
- [ ] Verify a fully authorized caller still writes the bypass audit and executes through the existing moderation service.
- [ ] Verify prefix/slash preflight checks and slash confirmation-time revalidation remain in place.
- [ ] Verify the ordinary two-person approval flow, Discord permissions, hierarchy, exemptions and target validation remain unchanged.
- [ ] Verify no schema migration or dependency change is introduced.


## Pytest hang diagnostics and per-test bound (Part 567)

- [ ] Verify the development extra installs `pytest-timeout>=2.4.0,<2.5.0` (the yanked 2.5.0 release is excluded).
- [ ] Verify pytest applies a 180-second timeout to each test, including fixtures.
- [ ] Verify CI uses concise pytest summaries and slowest-test timing output; a timed-out test still identifies its node and stack dump.
- [ ] Verify a deliberately stalled test reports the active node and stack dump rather than hanging indefinitely.
- [ ] Verify the plugin is not included in production dependencies and no application/runtime behavior or schema changes occur.


## Independent massban reviewer regression (Part 568)

- [ ] Verify a requester with guild-owner RBAC authority still cannot approve their own request through the public service.
- [ ] Verify self-review leaves the request pending, reviewer ID unset, and no approval audit event written.
- [ ] Verify an approved persisted record with requester ID equal to reviewer ID cannot consume an execution claim.
- [ ] Verify an independent reviewer can still approve and claim execution under existing Discord and Calypsa permission checks.
- [ ] Verify the two-person approval and explicit bypass paths, command syntax and schema remain unchanged.


## Direct massban target snapshot consistency (Part 569)

- [ ] Verify the direct-bypass target list is copied before the first await.
- [ ] Verify all target validation and audit IDs derive from the immutable local snapshot.
- [ ] Mutate the caller-owned list during the async RBAC gate and verify actual moderation calls still use only the validated/audited target IDs.
- [ ] Verify invalid batches still fail before Discord/RBAC/database access and bypass audit.
- [ ] Verify no schema migration, permission, command syntax or per-target outcome behavior changes.


## Direct massban snapshot scope regression (Part 570)

- [ ] Verify the shared input validator only uses its supplied targets argument.
- [ ] Verify the direct executor creates a snapshot before its first await.
- [ ] Verify the same snapshot supplies validation IDs, bypass audit IDs and moderation targets.
- [ ] Run the Part 569 concurrent input-mutation regression through the full service path.
- [ ] Verify invalid batches still fail before permission/database/audit work.


## Explicit Massban bypass grant regression (Part 571)

- [ ] Verify a non-owner with all three explicit RBAC grants enters direct execution without second-person approval.
- [ ] Verify `massban_approval_bypassed` contains the actor and exact target IDs.
- [ ] Verify no `massban_approval_requested` event or pending approval row is created for that direct execution.
- [ ] Verify the separate self-approval regression still rejects requester == reviewer, including for the guild owner.
- [ ] Verify prefix and slash Massban commands both preserve the direct-bypass branch and command parity.


## Prefix Massban duplicate-query cleanup (Part 572)

- [ ] Verify unauthorized users are rejected before Discord member lookups.
- [ ] Verify both Massban permissions are re-read after member resolution.
- [ ] Verify a bypass-granted member still enters direct execution and a member without bypass still submits for independent approval.
- [ ] Verify slash behavior, audit events and the Part 571 explicit-grant regression remain unchanged.


## Direct Massban expected-denial handling (Part 573)

- [ ] Verify a revoked/missing `moderation.ban` grant is reported as a direct Massban rejection, not an unexpected crash.
- [ ] Verify missing actor or bot Discord Ban Members permissions are shown clearly.
- [ ] Verify both prefix and slash command tests cover the known-denial path.
- [ ] Verify unexpected runtime exceptions still log a stack trace and display the generic operator-directed message.
- [ ] Verify no failed authorization writes a bypass audit entry or executes bans.


## CI concurrency and bounded-job checks (Part 574)

- [ ] Verify the concurrency group is keyed by workflow and Git ref.
- [ ] Verify a newer run cancels the superseded run on the same ref but does not affect other refs.
- [ ] Verify unit-test matrix timeout is 45 minutes and PostgreSQL integration timeout is 30 minutes.
- [ ] Verify security-quality timeout is 15 minutes and dashboard/container timeouts are 20 minutes.
- [ ] Verify the 180-second pytest per-test timeout remains enabled.
- [ ] Confirm the newest branch run reaches a terminal result; do not treat queued or cancelled older runs as test failures.
- [ ] Verify no runtime package, code path, database schema, migration or Railway setting changed.


## Prefix direct-bypass route regression (Part 575)

- [ ] Verify a non-owner with `moderation.massban` and `moderation.massban.bypass_approval` uses direct Massban from the prefix command.
- [ ] Verify both permissions are checked after target resolution and the shared direct executor is called.
- [ ] Verify no approval-request path is invoked for the bypass-granted prefix command.
- [ ] Verify slash confirmation still uses the direct executor when the confirmation was created with bypass enabled.
- [ ] Verify README current status matches the latest completed phase part.


## Direct Massban ban-permission preflight (Part 576)

- [ ] Verify direct-bypass prefix and slash routes require all three RBAC grants before execution.
- [ ] Verify the slash confirmation view rechecks the three grants after the button is clicked.
- [ ] Verify missing/revoked `moderation.ban` prevents execution and produces a precise message.
- [ ] Verify a requester without direct-bypass can still submit a two-person request with only `moderation.massban`.
- [ ] Verify the shared executor independently rejects missing permissions and writes no bypass audit.


## Direct-bypass positive-route permission assertion (Part 577)

- [ ] Verify the positive prefix path expects all three required Calypsa grants.
- [ ] Verify the negative prefix path rejects missing `moderation.ban` without invoking the executor.
- [ ] Verify the slash confirmation view performs the same three-grant check.
- [ ] Verify normal two-person request creation is not made dependent on requester `moderation.ban`.


## Request-only Massban permission regression (Part 578)

- [ ] Verify a requester with `moderation.massban` and no bypass grant creates a pending two-person request.
- [ ] Verify the requester's `moderation.ban` permission is not queried or required.
- [ ] Verify the direct executor is not invoked.
- [ ] Verify an independent reviewer still needs `moderation.massban.approve` and `moderation.ban`.
- [ ] Verify direct-bypass command paths still require all three RBAC grants.


## Pytest log-volume guard (Part 579)

- [ ] Verify no workflow step runs the full suite with `pytest -vv`.
- [ ] Verify unit and PostgreSQL integration commands use `-q -ra --tb=short --durations=20`.
- [ ] Verify the 180-second per-test timeout remains active and still emits a stack dump on a timeout.
- [ ] Verify failed test summaries name the affected node and completed runs list the 20 slowest tests.
- [ ] Verify CI logs stay within retrievable bounds; do not interpret an oversized/unavailable log as a confirmed test assertion failure.


## CI timeout documentation consistency (Part 580)

- [ ] Verify README, roadmap, runbook and checklist all describe concise pytest output.
- [ ] Verify no operator instructions recommend `pytest -vv` for the full suite.
- [ ] Verify timeout reports still identify the failing node and include thread stacks.


## Massban batched RBAC evaluation (Part 581)

- [ ] Verify Prefix Massban uses one post-resolution `check_many` call for the three direct-path grants, while retaining its early request permission gate.
- [ ] Verify Slash Massban performs one preflight batch and its confirmation view performs another batch on click.
- [ ] Verify no direct execution occurs if any direct-path grant is missing at confirmation time.
- [ ] Verify no-bypass requesters can submit with only `moderation.massban`, even if the batched `moderation.ban` decision is false.
- [ ] Verify the service boundary continues to recheck all three grants before audit or execution.


## Slash Massban route-selection tests (Part 582)

- [ ] Verify all three grants produce a confirmation view with `bypass_approval=True`.
- [ ] Verify no-bypass requesters with only `moderation.massban` receive a view with `bypass_approval=False`, even when `moderation.ban` is denied.
- [ ] Verify bypass without `moderation.ban` is rejected before guild member lookup.
- [ ] Verify the command uses the same `check_many` permission set as Prefix Massban and the confirmation view.


## Guild-owner direct Massban authorization (Part 583)

- [ ] Verify a guild owner can use the explicitly authorized direct-bypass path when their explicit Discord Ban Members flag is false, provided Calypsa has Ban Members and the owner RBAC policy authorizes the three required permissions.
- [ ] Verify the bypass audit and normal per-target moderation cases are still recorded.
- [ ] Verify the same owner remains unable to self-approve a pending two-person Massban request.

- [ ] Verify duplicate or oversized Linked Roles callback parameters clear the Linked Roles state cookie without touching the dashboard PKCE cookies.
- [ ] Verify direct Massban owner authorization independently: a matching owner bypasses the explicit actor permission flag, a non-owner does not, and the bot permission is still mandatory.


## Discord Linked Roles release verification (Part 587)

- [ ] Verify the Linked Roles OAuth callback requires `iss=https://discord.com` and rejects missing, mismatched, duplicated or oversized issuer parameters before token exchange.
- [ ] Verify malformed, non-ASCII, whitespace-containing and oversized authorization codes are rejected before a Discord token request.
- [ ] Verify the confidential Linked Roles OAuth flow requests `identify role_connections.write`, does not use PKCE, and leaves the existing dashboard PKCE flow unchanged.
- [ ] Verify the signed state cookie is HttpOnly, Secure in production, SameSite=Lax, route-scoped, short-lived and cleared on every outcome.
- [ ] Verify metadata registration uses the bot token, publishes only the account-age field, and uses Discord metadata type 2 (integer greater than or equal).
- [ ] Verify access tokens are not returned, logged or persisted, and that missing scope/provider errors do not write a role connection.
- [ ] Verify the Dashboard frontend proxies Linked Roles routes to the private API and that the exact OAuth redirect and Linked Roles Verification URLs are registered in Discord Developer Portal.

- [ ] Verify Discord provider denial clears Linked Roles state and never exchanges a token.
- [ ] Verify replay after denial or completion is rejected because the route-scoped state cookie was consumed.
- [ ] Verify duplicate `iss` values are rejected in middleware and clear the Linked Roles cookie.
- [ ] Verify repeated verification starts register the Discord metadata schema once per API process.
- [ ] Verify callback URL derivation preserves the Dashboard origin and uses only `/auth/linked-role/callback`.

- [ ] Verify the rendered Dashboard Nginx access-log format contains only the normalized URI path and excludes request line, request URI/query string and Referer.
- [ ] Verify OAuth authorization codes, state and issuer query values do not appear in Dashboard or API access logs.

- [ ] Ensure the Docker exec Nginx log assertions preserve literal shell quoting and pass with `nginx -t`.

- [ ] Verify full lockdown deny permissions for text/forum/media, stage, voice and category channel families, and the conservative fallback path.
- [ ] Verify unrelated channel overwrite bits are preserved and the exact original allow/deny pair is recorded for restoration.


### Part 592 — embedded chat and Stage media lockdown

- [ ] Verify Voice channel locks deny embedded Send Messages, Send Messages in Threads and thread-creation permissions as well as voice/video permissions.
- [ ] Verify Stage channel locks deny embedded text chat, Connect, Speak, Video/Stream and Request to Speak.
- [ ] Verify Category locks deny the combined text-chat, voice and Stage permissions used by child channels.
- [ ] Verify every permission listed by a family test exists in the pinned discord.py version; do not silently skip unknown permission names.
- [ ] Verify unrelated overwrite bits and exact unlock restoration remain unchanged.


### Part 593 — exact restoration of inherited permission overwrites

- [ ] Verify a child channel with no explicit @everyone overwrite stores present=false.
- [ ] Verify unlock calls set_permissions(@everyone, overwrite=None) when the original overwrite was absent.
- [ ] Verify explicit @everyone overwrites restore their saved allow/deny bitfields.
- [ ] Verify legacy rows containing only allow and deny remain supported.
- [ ] Verify malformed present values fail closed without deleting saved lock state.
- [ ] Verify category and child lock/unlock order preserves permission inheritance.

- [ ] Verify `;permission-catalog <page>` and `/permission-catalog page:<page>` expose the same 40 permission keys and page boundaries.

- [ ] Verify slash and prefix `panic` commands take no confirmation argument and execute immediate full lockdown.
- [ ] Verify the legacy `lockdown confirm` mode and confirmation UI are absent from source and help text.

- [ ] Verify the prefix Cog contains exactly one `permission_catalog_prefix` definition and the slash/prefix catalog surfaces both register once.

- [ ] Verify `/lockdown` exposes full/slow/disable modes and optional slowmode seconds, with full as the default.
- [ ] Verify `;lockdown` and `/lockdown` have equivalent full/slow/disable behavior and no confirmation mode.

- [ ] Verify an explicitly present neutral @everyone overwrite is restored as an explicit overwrite, not removed.
- [ ] Verify the channel-family snapshot assertions include the Part 593 `present` marker.

- [ ] Verify both `;help` and slash help list `permission-catalog` under Role & Permission Management rather than Other.

- [ ] Verify Discord's registered slash metadata exposes only the lockdown mode choices full/slow/disable, defaults to full, and bounds seconds to 0–21,600.

- [ ] Verify slash and prefix full/slow/disable lockdown rely on shared per-channel actor and bot permission checks, not guild-wide Manage Channels.

- [ ] Verify `/unlock-all` has no guild-wide Manage Channels precondition and delegates actor/bot permissions to the shared per-channel service.

- [ ] Verify mutating the original massban target list during the RBAC await cannot change the persisted request.
- [ ] Verify mutating the original massban target list during the pending-capacity await cannot change the persisted request.

- [ ] Verify the internal massban request path copies from `target_user_ids` and persists via the ORM `target_user_ids` field.

- [ ] Verify non-HTTP lock and unlock transport exceptions preserve recovery state and create *_outcome_unknown audit events without storing exception messages.

- [ ] Verify prefix and slash help explain lockdown full/slow/disable modes, seconds, required permissions and no-confirmation behavior.


## Dashboard reaction-role panel option validation (Part 618)

- [ ] Verify each role-panel option requires a non-empty label and a distinct assignable role.
- [ ] Verify reaction panels require a unique emoji per option, including equivalent Unicode presentation and duplicate custom-emoji IDs.
- [ ] Verify buttons and dropdowns continue allowing optional emojis.
- [ ] Verify invalid forms display an inline error and do not POST to the reaction-panel API.
- [ ] Verify valid panels still publish, refresh into the panel list and remain deletable.
- [ ] Preserve the API's server-side role/emoji checks, role hierarchy, roles.manage permission checks and audit events.
- [ ] Verify the reaction-panel API rejects equivalent Unicode emoji identities and duplicate Discord custom emoji IDs even when requests bypass the Dashboard.


## Prefix lockdown mode naming and documentation parity (Part 607)

- [x] Rename the shared prefix lockdown helper input from a confirmation token to an explicit mode and guard its signature with a regression test.
- [x] Align README command inventory and operator guidance with the argument-free panic command and the full/slow/disable lockdown modes.
- [x] Align the operations runbook and historical command-surface checklist with the current behavior; preserve the separate confirmation requirement for massban.
- [x] Preserve existing prefix/slash RBAC checks, per-channel Discord permission checks, saved-overwrite recovery and audit behavior.
- [x] No database migration, permission, dependency, dashboard endpoint or command syntax change.


## Dashboard selected-server state isolation (Part 608)

- [ ] Verify Extended Management reloads capabilities and records after changing the selected Discord server while the panel is open.
- [ ] Verify a slow response from the previously selected server cannot overwrite the active server's roles, channels, settings or form drafts.
- [ ] Verify one-time structure-recovery tokens, preview data and confirmation text are cleared when the selected server changes.
- [ ] Verify a late mutation response from a previous server cannot publish success/error state in the newly selected server's panel.
- [ ] Preserve the existing OAuth server-access checks, per-operation RBAC, prefix/slash behavior, bot job handlers and audit events.
- [ ] No database migration, permission, command syntax or production environment variable change.

## Dashboard feature-map accuracy (Part 609)

- [ ] Keep the Available list aligned with implemented API routes and visible Extended Management controls.
- [ ] Keep only genuinely bot-only operations in the execution-boundary list; distinguish staff management controls from member-facing Discord commands.
- [ ] Verify the permission table matches each endpoint's server-side RBAC requirement.


## Dashboard transient read recovery (Part 610)

- [ ] Verify Extended Management retries transient GET/HEAD 502, 503, 504 and network TypeError failures with bounded backoff.
- [ ] Verify GET/HEAD responses carrying Retry-After are not retried before the requested delay.
- [ ] Verify POST/PUT/DELETE actions are attempted exactly once after a transient 502/503/504 response.
- [ ] Verify the retry logic does not change 400/401/403/404 handling or leak response bodies.


## Permission catalog navigation (Part 611)

- [ ] Verify page 1 links to page 2 when a second page exists.
- [ ] Verify the last page links back to the preceding page, never to itself.
- [ ] Verify a one-page catalog reports its end without a fake next-page link.
- [ ] Verify prefix and slash command surfaces use the same tested navigation helper.


## RBAC grant catalog validation (Part 612)

- [ ] Verify all 40 registered permission keys can be granted or removed.
- [ ] Verify the seeded Admin role retains its built-in global `*` grant and that role mutations cannot assign `*` to other roles.
- [ ] Verify new unknown, misspelled and retired grants are rejected before database access.
- [ ] Verify an existing legacy permission can still be revoked and the removal is audited.
- [ ] Verify prefix/slash autocomplete and Dashboard pickers still use the canonical catalog.
- [ ] Preserve existing legacy database grants for administrator review; do not silently delete them.


## Dashboard permission picker guidance (Part 613)

- [ ] Verify each role shows the remaining unassigned count against the registered catalog total.
- [ ] Verify an existing grant is omitted from the add picker and the count decreases after granting it.
- [ ] Verify the helper text points to the complete permission catalog and explains Discord's 25-choice autocomplete limit.


## Dashboard first-run server initialization (Part 614)

- [ ] A server without a settings row shows "Awaiting setup" and an Initialize Calypsa action to security.manage users.
- [ ] Initialization sends a single PATCH with enabled=true, creates the guild settings row and writes an audit event with previous=null.
- [ ] After success, the overview changes to Initialized/Enabled and exposes Disable Calypsa.
- [ ] A user without security.manage cannot initialize or toggle server controls.
- [ ] A failed request leaves the server uninitialized and displays a safe error; no optimistic state change.


## Python CI failure artifacts and summaries (Part 618)

- [ ] Verify each Python matrix job writes `pytest-results.xml`, including when tests fail after collection.
- [ ] Verify the GitHub Actions job summary reports test, failure, error and skipped totals plus failing test nodes.
- [ ] Verify the JUnit artifact uploads with `if: always()` and remains available for seven days.
- [ ] Verify a failed pytest command still fails its job; reporting and artifact upload must never mask the test exit code.
- [ ] Verify the existing Python 3.11/3.12/3.13 matrix, 180-second per-test timeout, concise logs, PostgreSQL integration, Dashboard build, security checks and container builds remain unchanged.


## Pull-request CI trigger efficiency (Part 616)

- [ ] Verify pushes to `main` and `feat/core-foundation` run the full workflow.
- [ ] Verify feature/fix branch pushes with an open pull request start one pull-request workflow rather than duplicate push and pull-request matrices.
- [ ] Verify every pull-request head update still receives Python 3.11/3.12/3.13, PostgreSQL integration, Dashboard tests/build, security and container checks.
- [ ] Verify concurrency cancellation still stops a superseded run without cancelling the latest run.


## Self-service role permission revalidation (Part 617)

- [ ] Verify every configured privileged Discord permission bit is rejected when a member tries to add a reaction, button or dropdown role.
- [ ] Verify a role that becomes privileged after panel publication is blocked at interaction time, without requiring panel recreation.
- [ ] Verify a member can still remove an existing self-service role after its permissions have been elevated.
- [ ] Verify normal role assignment continues to enforce bot Manage Roles, role existence, managed-role and live hierarchy checks.
- [ ] Verify the legacy Dashboard single-reaction route uses the same current channel, role hierarchy and elevated-permission validation as reaction-role panels.
- [ ] Verify role-selection changes continue to emit the existing audit events and multi/unique selection semantics remain unchanged.


## Reaction-role panel channel validation (Part 621)

- [ ] Verify the Dashboard exposes only guild text and announcement channels as panel targets.
- [ ] Verify the API accepts Discord channel types 0 and 5 and rejects voice, stage, category, forum and thread channels before creating a message or reaction.
- [ ] Verify the legacy single-reaction Dashboard route uses the same guild/channel type validation.
- [ ] Verify an unsupported or cross-guild channel returns a clear 422 response and leaves no message or role mapping behind.
- [ ] Preserve role hierarchy, elevated-role exclusions, roles.manage, persistence and audit behavior.


## Self-service role panel channel binding (Part 622)

- [ ] Verify reaction events whose stored channel differs from the actual message channel cannot change member roles.
- [ ] Verify button and dropdown interactions are rejected when the persisted panel mapping channel differs from the interaction channel.
- [ ] Verify reaction sibling lookups and unique-role replacement remain scoped to the same message and channel.
- [ ] Verify valid panels still support multi/unique selection and existing role removals while preserving hierarchy, elevated-permission checks and audit events.


## Concurrent self-service role selections (Part 623)

- [ ] Verify reaction events for the same member and panel use one shared lock.
- [ ] Verify reaction, button and dropdown changes for the same member/panel share the same lock key.
- [ ] Verify member state is refreshed from Discord after acquiring the lock before applying role changes.
- [ ] Verify simultaneous unique-mode selections cannot leave more than one panel role assigned.
- [ ] Verify independent members/panels are not serialized together and audit, RBAC, hierarchy and elevated-role checks remain intact.


## Revalidate panel mappings inside the selection lock (Part 624)

- [ ] Verify component handlers query active persisted mappings after acquiring the per-member lock.
- [ ] Verify reaction handlers query the current mapping and sibling rows after acquiring the same lock.
- [ ] Verify a queued interaction for a panel deleted while waiting cannot assign or remove a role.
- [ ] Verify a queued selection for an option removed while waiting is rejected.
- [ ] Verify current channel binding, multi/unique semantics, hierarchy, elevated-role checks and audit behavior remain unchanged.


## Cross-service panel deletion and role selection (Part 625)

- [ ] Verify the bot takes a shared PostgreSQL advisory lock keyed by guild and panel message before querying persisted options.
- [ ] Verify the shared lock remains held through role changes and audit emission for reaction, button and dropdown paths.
- [ ] Verify panel audit emission reuses the locked session and does not allocate a second connection or commit the advisory lock early.
- [ ] Verify the Dashboard delete endpoint takes the matching exclusive advisory lock, removes mappings and commits the audit event before releasing the lock.
- [ ] Verify Discord message cleanup happens after the mapping commit; a Discord deletion failure must leave an inert message with no role mappings.
- [ ] Verify deletion waits for selections already in progress and queued interactions after deletion fail closed.
- [ ] Verify lock acquisition and release are paired for both shared and exclusive modes, including exception paths.
- [ ] Verify SQLite tests bypass PostgreSQL-only advisory SQL and retain existing in-process serialization.


## Publish role panels only after mappings are ready (Part 626)

- [ ] Verify the API first creates an inert placeholder with no active components or reaction seeds.
- [ ] Verify the database transaction and exclusive guild/message advisory lock are acquired before inserting mappings.
- [ ] Verify mapping and creation-audit rows are flushed successfully before the message is patched with embeds/components.
- [ ] Verify reaction seeds are added only after the active message content is patched, while the exclusive lock remains held.
- [ ] Verify the transaction commits and releases the exclusive lock only after panel activation completes.
- [ ] Verify failure at flush, message patch or reaction seeding rolls back mappings and attempts to delete the placeholder/partial message.
- [ ] Verify a cleanup failure leaves no persisted role mappings, so the leftover message cannot assign roles.


## PostgreSQL panel lock integration (Part 628)

- [ ] Verify a shared role-selection lock prevents an exclusive lock attempt from a second PostgreSQL session using the same guild/message key.
- [ ] Verify releasing the shared lock allows the exclusive try-lock to succeed.
- [ ] Verify an exclusive deletion lock prevents a shared lock attempt from a second PostgreSQL session.
- [ ] Verify releasing the exclusive lock allows a shared try-lock to succeed.
- [ ] Confirm the dedicated PostgreSQL integration CI job executes this test; a skipped local run without `TEST_DATABASE_URL` is not production verification.


## Cancellation during role-panel activation (Part 627)

- [ ] Verify task cancellation after Discord message PATCH enters the same compensation path as ordinary failures.
- [ ] Verify uncommitted mappings and audit records roll back.
- [ ] Verify the partially activated Discord message is removed on a best-effort basis.
- [ ] Verify cancellation is re-raised after cleanup rather than converted into an HTTP success or swallowed.
- [ ] Verify a Discord cleanup failure cannot leave persisted mappings capable of assigning roles.


## Role-panel cancellation behavior tests (Part 629)

- [ ] Run `tests/test_dashboard_reaction_panel_cancellation.py` and verify cancellation during message PATCH and reaction PUT.
- [ ] Verify the test asserts rollback/discard of flushed uncommitted session work.
- [ ] Verify the partially activated Discord message receives a best-effort DELETE.
- [ ] Verify a Discord DELETE HTTP error is logged and does not replace the original cancellation.
- [ ] Confirm the complete Python matrix and Dashboard/container build jobs pass before release.


## Repeated cancellation during role-panel cleanup (Part 630)

- [ ] Verify a second cancellation during the cleanup DELETE is logged.
- [ ] Verify the original request cancellation is re-raised rather than replaced by the cleanup cancellation.
- [ ] Verify the transaction's uncommitted role mappings remain rolled back when cleanup is interrupted.


## Pre-activation cancellation and cleanup exception coverage (Part 631)

- [ ] Verify cancellation during database flush removes the inert placeholder and rolls back the mappings.
- [ ] Verify cancellation during message activation and reaction seeding still removes the partial message.
- [ ] Verify HTTP errors, unexpected runtime errors and a second cancellation during cleanup are logged.
- [ ] Verify all cleanup failure variants preserve the original request cancellation.


## Cancellation during role-panel deletion (Part 632)

- [ ] Verify the panel mapping deletion and audit event commit before the external Discord DELETE.
- [ ] Verify cancellation during Discord DELETE causes one idempotent retry with allow-not-found behavior.
- [ ] Verify a successful retry still propagates the original request cancellation.
- [ ] Verify a failed retry is logged and the already-removed mapping set leaves the message inert.


## PostgreSQL transaction rollback for role-panel cancellation (Part 633)

- [ ] Verify the dedicated PostgreSQL CI job executes the new Dashboard cancellation integration test after Alembic upgrade/check.
- [ ] Verify cancellation during PATCH and PUT rolls back all ReactionRole mappings.
- [ ] Verify the associated `reaction_role_panel_created` audit event is also rolled back.
- [ ] Verify the compensating Discord DELETE is attempted after rollback.


## PostgreSQL verification for panel-deletion cancellation (Part 634)

- [ ] Verify the dedicated PostgreSQL CI job executes the deletion-cancellation integration test after Alembic upgrade/check.
- [ ] Verify the real route commits mapping removal and its audit event before Discord cleanup.
- [ ] Verify cancellation triggers a second Discord DELETE attempt.
- [ ] Verify a fresh session sees no ReactionRole mappings and exactly one deletion audit event after both successful and failed retries.


## Retry previously disabled role-panel messages (Part 635)

- [ ] Verify a Discord DELETE failure returns an actionable error after mappings and the audit event commit.
- [ ] Verify a second Dashboard DELETE request reads the prior deletion audit event and retries Discord cleanup.
- [ ] Verify the retry does not create a duplicate deletion audit event.
- [ ] Verify a missing message with no mapping and no prior deletion event still returns 404.
- [ ] Verify mixed legacy reaction mappings remain protected by the existing 409 conflict behavior.


## Dashboard retry interaction for panel deletion (Part 636)

- [ ] Verify the Dashboard keeps the panel visible and retry button available after an actionable 502 from Discord message deletion.
- [ ] Verify a second explicit click succeeds and only two one-shot DELETE requests were sent.
- [ ] Verify the frontend does not automatically replay the failed mutation.


## User-facing role-panel retry guidance (Part 637)

- [ ] Verify the 502 detail recommends retrying Delete panel before manual Discord cleanup.
- [ ] Verify the Dashboard surfaces the retry instruction after the first failed deletion.
- [ ] Verify manual deletion is described only as the fallback when Discord remains unavailable.


## Follow-up retry after failed cancellation cleanup (Part 638)

- [ ] Verify a PostgreSQL test cancels the first Discord DELETE and fails the in-handler retry.
- [ ] Verify a later Dashboard DELETE request recovers the channel from the committed audit record and succeeds.
- [ ] Verify the follow-up cleanup removes no extra database rows and does not duplicate the deletion audit event.

## Role-panel activation and release documentation reconciliation (Parts 639–645)

- [ ] Part 639: Force panel activation and compensating DELETE to fail; verify the API returns channel/message identifiers and states that mappings were not committed, while the Dashboard surfaces the detail without replaying the mutation.
- [ ] Part 640: Verify the permission option description names Discord's 25-choice limit and the prefix/slash catalog commands still expose every registered permission.
- [ ] Part 641: Cancel the compensating DELETE after an ordinary activation failure; verify cancellation propagates and the mapping transaction rolls back.
- [ ] Part 642: Verify valid panel IDs produce the exact Discord channel/message jump link and malformed IDs produce no external link.
- [ ] Part 643: Verify reaction, button and dropdown interactions retain one shared per-member/panel lock across holder/waiter hand-off and cancellation; verify the registry entry is removed after the final waiter exits.
- [ ] Part 644: Verify the lifecycle listing returns complete options for each selected panel while bounding the panel count and legacy mapping list independently.
- [ ] Part 645: Verify all internal `__calypsa_` mappings stay out of the legacy reaction-mapping view, including unknown future internal prefixes.

## Dashboard channel controls and external-action recovery (Parts 646–652)

- [ ] Part 646: Verify the Dashboard channel catalogue and per-channel lock/unlock/slowmode controls are capability-gated, guild-bound, audited and queued once; the live bot rechecks membership, Calypsa RBAC and Discord Manage Channels.
- [ ] Part 647: Verify purge accepts only text/announcement channels and 1–100 messages, requires exact `PURGE {amount}` confirmation at UI and API boundaries, and is never auto-replayed after an ambiguous Discord response.
- [ ] Part 648: Verify full/slow/disable server-wide lockdown each requires its own exact typed phrase, uses `channels.lockdown` for the bulk action, and still checks Discord Manage Channels for each affected channel. Confirm ordinary per-channel RBAC is unchanged.
- [ ] Part 649: Simulate timeout/server-error outcomes for lock, unlock, slowmode and partial bulk lockdown; verify the job and applicable audit events record `delivery_unknown` and no automatic retry occurs. Verify definite Discord 4xx responses are terminal.
- [ ] Part 650: Expire a worker lease after the durable side-effect marker for every registered external-effect job type; verify each becomes `delivery_unknown` and is excluded from automatic claims. Verify jobs without the marker remain recoverable.
- [ ] Part 651: Verify a classified terminal worker rejection goes directly to `failed` even when attempts remain; transient safe failures retain bounded retries and ambiguous outcomes remain non-retryable.
- [ ] Part 652: Verify `send_message` exposes only `sent`/`retry`, other external-effect jobs expose only `applied`/`not_applied`, incorrect cross-type actions are rejected, and every manual resolution is audit-recorded.
- [ ] Verify prefix/slash command parity, RBAC catalog completeness, help/usage text, audit logging, Dashboard capabilities, API validation, service/worker behavior and regression tests across the complete integration surface.
- [ ] Confirm Python 3.11/3.12/3.13 tests, PostgreSQL migration/concurrency integration tests, Dashboard tests/build, container builds and security checks pass before production rollout.
- [ ] After rollout, verify bot, API, Dashboard and PostgreSQL are healthy; there are no pending deployments or staged environment changes; inspect runtime errors and HTTP 5xx before declaring release complete.

## Ambiguous poll and giveaway announcement creation (Part 654)

- [ ] Force a worker failure after a poll announcement is sent but before the poll record is committed; verify the job becomes `delivery_unknown`, writes one audit event and is excluded from automatic claims.
- [ ] Repeat the same failure after a giveaway announcement is sent; verify the worker does not requeue or repeat the Discord send.
- [ ] Verify an invalid payload or unavailable target that raises `SchedulerError` before the Discord side effect becomes terminal `failed`, not `delivery_unknown`.
- [ ] Verify Dashboard resolution offers only `applied` or `not_applied` for these non-message jobs, requires explicit inspection confirmation, rejects cross-type message actions and records the operator resolution.
- [ ] Run the scheduled-worker test suite, full Python 3.11/3.12/3.13 matrix, PostgreSQL integration, Dashboard tests/build, container builds and security checks.

## Resumable ticket closure after ambiguous channel deletion (Part 655)

- [ ] Force channel deletion to fail before application after the ticket record is committed closed; verify the job becomes `delivery_unknown` and a manual not-applied resolution requeues it.
- [ ] Verify the retried handler loads the closed ticket, skips transcript generation/archive and completes channel deletion without a duplicate transcript.
- [ ] Simulate channel deletion applying before the response is lost; verify the job becomes `delivery_unknown` and an operator can mark it applied without a second delete.
- [ ] Verify a missing channel plus a persisted closed ticket is treated as completed, while a missing channel plus an open ticket fails closed.
- [ ] Verify ticket opener/staff/owner authorization remains enforced on resumed closure and the existing transcript/audit behavior is unchanged.
- [ ] Run scheduled-worker and community-workflow tests, Python 3.11/3.12/3.13, PostgreSQL integration, Dashboard build, container builds and security checks.

## Preserve unknown moderation action outcomes (Part 656)

- [ ] Simulate `ModerationOutcomeUnknown` from a scheduled moderation handler after the durable external-effect start marker; verify the job becomes `delivery_unknown`, retains the marker and writes one scheduler audit event.
- [ ] Verify the unknown moderation job is not returned by `claim_due` and the Dashboard exposes only action-resolution controls, not Safe retry.
- [ ] Verify a definite `ModerationError` and `SchedulerError` from preflight validation remain terminal `failed` outcomes.
- [ ] Run scheduled-worker and moderation tests, Python 3.11/3.12/3.13, PostgreSQL integration, Dashboard build, container builds and security checks.

## Partially completed softban recovery (Part 657)

- [ ] Simulate a successful Discord ban followed by a rejected unban; verify the moderation case is `partial` and the service raises `ModerationPartialOutcome`.
- [ ] Verify a scheduled softban receiving `ModerationPartialOutcome` becomes `delivery_unknown`, retains the start marker and is excluded from `claim_due`.
- [ ] Verify the Dashboard does not show the generic Safe retry for that job, and the operator can only resolve it after inspecting and reconciling the actual member ban state.
- [ ] Verify definite moderation validation/authorization/Discord 4xx failures remain terminal and that ordinary ban/kick/timeout/warn behavior is unchanged.
- [ ] Run moderation and scheduler worker tests, Python 3.11/3.12/3.13, PostgreSQL integration, Dashboard build, container builds and security checks.

## Partial timed mute and direct moderation outcome handling (Parts 658–659)

- [ ] Simulate Discord uncertainty while applying a timed mute role; verify the case is `partial`, the audit event is present, the expiry record remains, and `ModerationPartialOutcome` is raised.
- [ ] Simulate Discord uncertainty while removing a timed mute role; verify the case is `partial`, the immediate expiry cleanup is queued, and `ModerationPartialOutcome` is raised.
- [ ] Verify prefix `ban`, `kick`, `softban`, `warn`, `timeout`, timed mute and unmute commands show a manual-review warning for unknown/partial outcomes rather than a definite denial.
- [ ] Verify slash moderation commands show the same outcome wording, include the moderation case detail and instruct staff to inspect Discord before retrying.
- [ ] Verify definite `ModerationError` validation/authorization failures retain their existing denial wording, and massban's specialized per-target `unknown`/`failed` handling is unchanged.
- [ ] Run moderation/mute-role and bot-command tests, Python 3.11/3.12/3.13, PostgreSQL integration, Dashboard build, container builds and security checks.

## Atomic self-service role-panel updates (Part 660)

- [ ] Verify button and dropdown selections calculate the final role set from a freshly fetched member and use one Discord member edit.
- [ ] Verify unique reaction selections remove eligible sibling roles and assign the selected role through one member edit, without separate role-mutation requests.
- [ ] Verify unrelated member roles remain assigned and stale/missing role objects fail closed rather than being silently dropped.
- [ ] Verify exact added/removed role IDs are still audit-logged and mutations remain inside the per-member guard and shared PostgreSQL panel lock.
- [ ] Verify existing role hierarchy, elevated-permission checks, multi/unique semantics, Dashboard panel publication/deletion and legacy single-reaction behavior remain unchanged.
- [ ] Run bot-command and role-panel regressions, Python 3.11/3.12/3.13, PostgreSQL integration, Dashboard build, container builds and security checks.

## Legacy reaction-role and panel collision protection (Part 661)

- [ ] Verify legacy mapping creation rejects a message containing any Calypsa-internal role-panel mapping before persisting a legacy row.
- [ ] Verify prefix and slash reaction-role add commands run the same preflight before adding the bot's visible reaction.
- [ ] Verify the service rechecks the message under the same PostgreSQL exclusive advisory-lock key used by panel creation/deletion.
- [ ] Verify a legacy write waits for an in-flight panel publication, then rejects after the panel mapping commits.
- [ ] Verify historical/directly-written legacy-plus-panel emoji collisions fail closed rather than selecting one matching role arbitrarily.
- [ ] Verify ordinary legacy mappings, panel interactions, audit history, Dashboard listing/deletion and role-selection locks remain unchanged.
- [ ] Run role lifecycle, bot-command and PostgreSQL concurrency tests, Python 3.11/3.12/3.13, Dashboard build, container builds and security checks.

## Dashboard visibility for historical reaction-role conflicts (Part 662)

- [ ] Verify the role-lifecycle API returns conflicts only when a legacy mapping and a reaction-panel option share the same message, channel and normalized emoji identity.
- [ ] Verify custom emoji IDs and Unicode presentation variants use the same identity rules as panel publication validation.
- [ ] Verify conflict details identify the legacy mapping ID, message/channel, emoji, legacy role and panel role.
- [ ] Verify Extended Management displays an accessible warning and leaves the existing Remove mapping control available for remediation.
- [ ] Verify non-conflicting legacy mappings and reaction, button and dropdown panels remain visible and functional.
- [ ] Run Dashboard Extensions frontend tests, role-lifecycle API tests, Python 3.11/3.12/3.13, PostgreSQL integration, container builds and security checks.

## Legacy conflicts outside the mapping preview (Part 663)

- [ ] Create more than 100 newer unrelated legacy mappings and an older legacy mapping that overlaps a published reaction panel option.
- [ ] Verify the regular legacy mapping preview remains capped at 100 rows.
- [ ] Verify the older conflicting row is still included in the response and can be removed from Extended Management.
- [ ] Verify unrelated older legacy mappings are not appended and button/select panels do not produce reaction-emoji conflicts.
- [ ] Run role lifecycle Dashboard API tests, Dashboard frontend tests, all Python versions, PostgreSQL integration, container builds and security checks.


## Bound historical reaction-role conflict lookup (Part 664)

- [ ] Verify the legacy candidate query is filtered in SQL rather than loading every legacy mapping from the selected panel messages.
- [ ] Verify Unicode emoji candidates match optional VS16 and canonical NFC/NFD variants.
- [ ] Verify custom emoji candidates match by stable Discord emoji ID across changed names and animated/static forms.
- [ ] Verify unrelated legacy emojis are not returned, while a conflicting mapping outside the 100-row preview remains removable.
- [ ] Run role-lifecycle API tests, Dashboard frontend tests, Python 3.11/3.12/3.13, PostgreSQL integration, container builds and security checks.


## Indexed historical reaction-role conflict resolution (Part 665)

- [ ] Verify each published reaction-panel option is normalized once per Dashboard lifecycle response and indexed by message, channel and emoji identity.
- [ ] Verify every matching historical legacy mapping remains individually visible/removable, including multiple legacy rows across distinct reaction-panel options.
- [ ] Verify cross-message and cross-channel rows do not become conflicts, and button/select panels remain excluded from reaction collisions.
- [ ] Verify identity-normalization calls scale with panel options plus SQL-filtered legacy candidates, not their product.
- [ ] Run role-lifecycle API tests, Dashboard frontend tests, Python 3.11/3.12/3.13, PostgreSQL restore integration, container builds and security checks.


## Historical reaction conflict channel isolation (Part 666)

- [ ] Verify a same-message/same-emoji legacy candidate with a different stored channel ID is not reported as a panel conflict.
- [ ] Verify cross-message candidates remain isolated and button/select panels do not produce reaction conflicts.
- [ ] Verify correctly scoped historical conflicts remain individually removable and the 100-row preview remains bounded.
- [ ] Run role-lifecycle API tests, Python 3.11/3.12/3.13, PostgreSQL restore integration, Dashboard build, container builds and security checks.


## Community welcome, leave and boost messages (Part 667)

- [ ] Verify partial settings updates preserve all omitted legacy and greeting fields; explicit null/empty values clear only selected fields.
- [ ] Verify community settings audit records actor, channel IDs, enablement and template lengths but never template bodies.
- [ ] Verify only text/announcement channels belonging to the active guild can be saved as greeting destinations.
- [ ] Verify welcome channel and optional DM, leave announcement and first-boost transition use the configured templates.
- [ ] Verify bot joins are excluded by default, the include-bots toggle is honored, and leave/boost never send a welcome DM.
- [ ] Verify only the explicit `{mention}` placeholder can ping the affected member on welcome/boost; leave and role/everyone mentions remain suppressed.
- [ ] Verify placeholders are literal substitutions (no expression evaluation), and oversized templates are rejected at both API and service boundaries.
- [ ] Verify delivery failures do not prevent audit, quarantine, raid, autorole or other member lifecycle hooks from completing.
- [ ] Run community service/API tests, Dashboard component tests/build, Python 3.11/3.12/3.13, PostgreSQL migration/restore integration, container builds and security checks.


## Durable Invite Tracker and Dashboard attribution (Part 668)

- [ ] Verify invite snapshots are guild-scoped and uniquely keyed by invite code.
- [ ] Verify a single invite use increase of exactly one records the invite code and inviter.
- [ ] Verify multiple invite increments, a delta greater than one, no prior baseline, and missing Manage Server access do not invent an inviter.
- [ ] Verify snapshot uses never move backwards when an older Discord fetch finishes after a newer observation.
- [ ] Verify duplicate member-join dispatch creates only one guild/member attribution row.
- [ ] Verify invite create/delete events update the snapshot and deleted codes are removed.
- [ ] Verify Dashboard attribution is guild-scoped, newest-first, bounded to 50 rows, and visible only through the existing community.manage boundary.
- [ ] Verify migrations upgrade/downgrade cleanly and preserve all existing community settings, suggestions, reports, tickets, polls, giveaways and AFK data.
- [ ] Run community/API tests, bot event tests, Dashboard component tests/build, Python 3.11/3.12/3.13, PostgreSQL restore integration, container builds and security checks.


## Confirmed invite leaderboard (Part 669)

- [ ] Verify only `source=invite` attribution rows with non-null inviter IDs contribute to the leaderboard.
- [ ] Verify ambiguous/unknown joins do not increase anyone's count.
- [ ] Verify counts are guild-scoped, deterministic on ties, and capped at the requested limit.
- [ ] Verify Extended Management renders the top 10 inviters and clearly labels counts as confirmed attributions.
- [ ] Run invite service, Dashboard API/component, Python matrix, PostgreSQL restore, Dashboard build, container and security checks.


## Invite gateway lifecycle intent (Part 670)

- [ ] Verify Calypsa enables the Discord invite gateway intent alongside guild/member intents.
- [ ] Verify the intent is non-privileged and does not alter existing privileged-intent requirements.
- [ ] Verify invite create/delete event handlers remain wired to snapshot synchronization/removal.
- [ ] Run bot constructor/event tests and the Python 3.11/3.12/3.13, PostgreSQL, Dashboard, container and security CI jobs.


## New-account invite review signal (Part 671)

- [ ] Verify account age is calculated at join time, not current time.
- [ ] Verify accounts younger than seven full days are highlighted; exactly seven days is not.
- [ ] Verify missing timestamps and future account-creation timestamps show unavailable and do not trigger the signal.
- [ ] Verify the Dashboard signal is informational and does not automatically punish or modify member state.
- [ ] Run serializer/API and Dashboard component tests, Python matrix, PostgreSQL, Dashboard build, containers and security checks.

## Invite Tracker command parity (Part 672)

- [ ] Verify prefix and slash invites show the same guild-scoped confirmed count and recent join rows.
- [ ] Verify a member can inspect their own statistics without a new RBAC grant.
- [ ] Verify inspecting another member is denied without community.manage and allowed with it.
- [ ] Verify invite-leaderboard ranks only source=invite rows with non-null inviter IDs; ambiguous/unknown rows are excluded.
- [ ] Verify ties remain deterministic and the leaderboard is capped at ten in both command surfaces.
- [ ] Verify automatic help includes both commands and the complete prefix/slash inventory parity test passes.
- [ ] Run community service tests, command parity tests, Python 3.11/3.12/3.13, PostgreSQL integration, Dashboard build, container builds and security checks before rollout.

## Invite Tracker help metadata (Part 673)

- [ ] Verify prefix dynamic help lists both invite commands under Community.
- [ ] Verify slash dynamic help lists both invite commands under Community.
- [ ] Verify `;help invites` resolves the command and shows its usage.
- [ ] Run help UI tests and full prefix/slash command parity tests.


## Community social tooling — Parts 674–677

### Part 674
- [ ] Verify counters are guild-scoped, metric-validated, label-bounded, and update only changed channel names.
- [ ] Verify prefix, slash and Dashboard counter management use identical validation.
### Part 675
- [ ] Verify custom-command triggers cannot shadow registered prefix commands.
- [ ] Verify responses are literal-only, bounded and cooldown-scoped per guild/member/trigger.
- [ ] Verify prefix, slash and Dashboard custom-command management parity.
### Part 676
- [ ] Verify starboard reaction add/remove transitions are idempotent and serialized per source message.
- [ ] Verify source deletion cleans the projection and starboard messages never trigger their own reactions.
### Part 677
- [ ] Verify one sticky row per guild/channel, debounce, serialized replacement and idempotent removal.
- [ ] Verify Discord failures do not interrupt normal command processing.
- [ ] Run Python matrix, PostgreSQL integration, Dashboard tests/build, container and security checks.

## Community social hardening (Part 678)

- [ ] Run community social regression tests, including the starboard race recovery test.
- [ ] Verify prefix counter removal rejects invalid IDs cleanly.
- [ ] Verify Alembic 0065 upgrade/downgrade adds and removes the starboard settings channel index without rewriting the already-released 0064 migration.
- [ ] Re-run full CI and AI advisory review before merge/deploy.


## Read-only server information commands (Part 679)

- [ ] Verify `serverinfo`, `userinfo`, `roleinfo`, `channelinfo` and `membercount` exist on prefix and slash interfaces.
- [ ] Verify user, role and channel targets are scoped to the invoking guild.
- [ ] Verify dynamic help classifies all five commands under Info & Statistics.
- [ ] Verify cached human/bot counts are omitted unless the guild member cache is complete.
- [ ] Verify embeds respect Discord field limits and handle missing owner/join timestamps.
- [ ] Run the Python version matrix, Dashboard build, PostgreSQL integration, container and security-quality checks.


## Persistent member roles (Part 680)

- [ ] Verify `roles persist add`, `roles persist remove` and `roles persist list` are available on prefix and slash surfaces.
- [ ] Verify a persisted mapping is guild-scoped, unique and audit-logged.
- [ ] Verify member rejoin reapplies only manageable, non-managed roles below Calypsa's highest role.
- [ ] Verify the Dashboard can create/remove persistent role mappings and displays current mappings.
- [ ] Verify migration `0066_persisted_roles` is the single successor of `0065_starboard_channel_index` and passes Alembic upgrade/current/check.
- [ ] Run Python unit tests, PostgreSQL integration, Dashboard tests and security-quality checks before merge/deploy.


## Persistent-role lifecycle and CI regression repair (Part 681)

- [ ] Verify member rejoin restores only existing, non-default, unmanaged roles below Calypsa's current top role.
- [ ] Verify missing Manage Roles, already-assigned roles, missing roles and Discord API failures do not create duplicate or unsafe assignments.
- [ ] Verify successful restoration emits a guild-scoped audit event with the member and role IDs.
- [ ] Verify older Dashboard role-lifecycle payloads without newly introduced arrays still render safely.
- [ ] Verify Dashboard extension routes import and handle Discord NotFound, Forbidden and HTTPException errors.
- [ ] Verify migration 0066 remains unchanged and migration 0067 creates/removes the guild lookup index; pass PostgreSQL Alembic upgrade/current/check on both fresh and already-upgraded databases.
- [ ] Run Python 3.11/3.12/3.13, Ruff/security quality, Dashboard tests/build, PostgreSQL restore integration and container builds before rollout.

- [ ] Verify Dashboard tests expand Extended Management before asserting controls hidden behind the collapsed panel.
- [ ] Verify no already-deployed Alembic revision is edited in place; schema corrections use a new successor migration.


## Reversible global slowmode for text, forum and media channels (Part 682)

- [ ] Verify global slowmode targets text, announcement, forum and media channels, but not voice, stage or category channels.
- [ ] Verify forum/media global slowmode updates both channel post slowmode and the default delay for newly-created threads.
- [ ] Verify the first pre-lockdown values are saved exactly once and repeated global slowmode changes never overwrite the original backup.
- [ ] Verify disabling lockdown restores the saved @everyone lock overwrites and saved channel/forum slowmode values independently.
- [ ] Verify ordinary per-channel slowmode does not create or modify global-lockdown backup records.
- [ ] Verify missing channels, ambiguous Discord outcomes and definite failures retain recovery state; only confirmed successful restores delete backups.
- [ ] Verify text/forum/media slowmode support is consistent through scheduler, Dashboard API, prefix, slash and Dashboard selectors; purge remains text/announcement-only.
- [ ] Verify migration 0068 is a linear successor of 0067 and passes PostgreSQL upgrade/current/downgrade checks.
- [ ] Run channel service/scheduler/API tests, prefix/slash parity checks, Dashboard component tests/build, Python 3.11/3.12/3.13, PostgreSQL restore, container and security-quality jobs.
- [ ] Verify a repeated non-zero global override is rejected while a backup exists and global slowmode zero restores original channel/forum values.
- [ ] Verify the scheduled Dashboard lockdown worker executes global slowmode for forum/media channels and excludes voice channels.


## Global lockdown slowmode concurrency checks (Part 682)

- [ ] Verify a concurrent `lockdown disable` cannot overtake a non-zero slowmode API edit after the durable backup is written.
- [ ] Verify an interrupted apply remains fail-closed during its five-minute recovery window and can restore the original text/forum/media values after that window.
- [ ] Verify success, ambiguous API outcomes and definite rejections transition or retain the backup state correctly, with audit evidence preserved.


- [ ] Verify global `lockdown slow` and `lockdown disable` execute without a typed confirmation in prefix, slash and Dashboard surfaces; full lockdown retains its explicit safeguard.


## Persistent member roles (Part 680)

- [ ] Verify the setting is disabled by default and isolated by guild.
- [ ] Verify safe role capture excludes @everyone, managed roles, temporary role records, roles at/above Calypsa's top role and sensitive permission flags.
- [ ] Verify rejoin restoration is skipped for bots, the server owner, blacklisted members, quarantined members and failed quarantine lookups.
- [ ] Verify missing/deleted roles and roles Calypsa cannot manage are skipped without aborting the join flow.
- [ ] Verify prefix/slash parity for `roles snapshots status|enable|disable|clear` and the existing `roles.manage` + Discord Manage Roles checks.
- [ ] Verify Dashboard setting, guild isolation, snapshot count and audit events.
- [ ] Verify capture upserts exactly one latest snapshot per guild/member and clear is guild-scoped.
- [ ] Verify Alembic 0066 upgrade/downgrade and PostgreSQL metadata checks.
- [ ] Run Python matrix, PostgreSQL integration, Dashboard tests/build, container and security checks.


- [ ] Verify the configured quarantine role and each member's historical quarantine role are excluded from both snapshot capture and rejoin restoration, including after the quarantine record is released.


- [ ] Verify persistent-role restoration acquires the same per-member PostgreSQL advisory lock as quarantine processing, checks active/pending/unknown/malformed states, and holds the lock until the Discord role edit and audit update finish.


## Persistent member-role snapshot migration (Part 683)

- [ ] Verify Alembic revision `0069_member_role_snapshots` follows production revision `0068_lockdown_slowmode_backups`, with no reused revision IDs.
- [ ] Verify the persistent-role settings and snapshot tables are created/dropped without modifying existing Discord role mappings or quarantine records.


## AI review parser free-endpoint validation (Part 684)

- [ ] Verify `parse_ai_review_command` rejects a syntactically valid model ID without the `:free` suffix before returning it.
- [ ] Verify the parser self-test accepts a known free model, rejects a non-free model ID, and separately rejects malformed command syntax.
- [ ] Verify the GitHub Actions test workflow fails if the parser guard or non-free regression case is removed; this validation must not call OpenRouter or consume model quota.
- [ ] Verify the runtime static allowlist and second `:free` suffix check remain in place, with owner-only same-repository PR access and advisory-only review permissions unchanged.


## Quarantine-gated staff-managed persisted roles (Part 685)

- [ ] Verify staff-managed persisted role restoration acquires the same per-member quarantine advisory lock used by quarantine assignment and snapshot restoration.
- [ ] Verify active, pending, unknown, and malformed quarantine states fail closed before staff mappings are loaded or applied.
- [ ] Verify the lock/transaction remains open through Discord role edits, preventing a concurrent quarantine assignment race.
- [ ] Verify ordinary eligible members still receive only missing, manageable, non-managed roles and audit events remain intact.


## On-demand AI reviewer free-quota handling (Part 686)

- [ ] Verify the explicit OpenRouter `openrouter_free_tier_daily` response posts a clearly labeled skipped-review status and exits successfully without claiming a review was generated.
- [ ] Verify this path does not retry the exhausted daily quota or purchase credits.
- [ ] Verify unrelated HTTP errors continue to fail normally and required application CI remains independent.


## Release documentation consistency (Part 687)


- [ ] Confirm the README phase-status marker reflects the latest completed release-verification part.
- [ ] Confirm the roadmap and release checklist describe the documentation-only change without implying runtime functionality or a Dashboard behavior change.


## Part 688 — release-documentation alignment

- [ ] Confirm the README, roadmap and checklist consistently record the Part 687 documentation correction.
- [ ] Confirm no runtime or Dashboard behavior is attributed to this documentation-only part.


## Automated release-documentation consistency guard (Part 689)

- [ ] Verify the CI regression test discovers the latest numbered Phase 16 roadmap part.
- [ ] Verify the README Phase 16 status marker equals that latest part number.
- [ ] Verify the release checklist contains an entry for the same latest part.
- [ ] Verify the test fails when any of the three documents is intentionally made stale.


## Part 690 — release-history numbering gap

- [ ] Confirm Part 688 is explicitly recorded in README, roadmap and checklist.
- [ ] Confirm the README Phase 16 marker advances through Part 690 and the Part 689 consistency guard remains active.


## Part 691 — roadmap numbering integrity

- [ ] Verify numbered roadmap part headings are unique.
- [ ] Verify numbered roadmap part headings are strictly increasing in document order, including Part 627 before Part 628.
- [ ] Verify the README marker and release checklist still match the latest roadmap part.
- [ ] Verify the guard runs in the standard Python test matrix without external services.


## Part 692 — permission autocomplete input contract

- [ ] Verify slash `/role permission` autocomplete uses the shared catalog helper.
- [ ] Verify prefix and slash permission-catalog commands expose the same canonical catalog and pagination.
- [ ] Verify malformed catalog inputs fail closed with a clear validation error.
- [ ] Verify Discord choice values remain within the 100-character limit and 25-choice cap.
- [ ] Verify stable matching order and all registered permission keys remain discoverable.
- [ ] Verify RBAC grants, permission checks, audit behavior and database schema are unchanged.


## Part 693 — permission-command parity wording

- [ ] Confirm slash role-permission autocomplete is tested independently from prefix parsing.
- [ ] Confirm prefix and slash permission-catalog views use the same canonical catalog and pagination formatter.
- [ ] Do not describe prefix commands as having Discord autocomplete.


## Part 694 — README release-history synchronization

- [x] Confirm README release history contains summaries for Parts 691, 692 and 693.
- [x] Verify the README's latest numbered part matches the latest roadmap part.
- [x] Keep the README status marker and release checklist aligned with the roadmap.
- [x] Confirm this documentation-only correction introduces no runtime or migration changes.


## Part 695 — Dashboard rate-limit eviction correctness

- [x] Verify capacity cleanup evaluates each bucket against its own retained window.
- [x] Verify a short-window request cannot evict a still-active long-window bucket.
- [x] Verify expired bucket metadata is removed together with the bucket.
- [x] Run focused rate-limiter tests and the full required CI matrix.
- [x] Confirm Dashboard/API/Bot compatibility and production deployment health.


## Part 696 — default-branch AI review quota synchronization

- [x] Confirm the owner-triggered workflow source on the default branch handles explicit free daily quota exhaustion.
- [x] Keep unrelated HTTP/provider failures as failures.
- [x] Verify the quota skip is inside the HTTP 429 handler and exits before generic error handling.
- [x] Verify the skip message states no review was generated and no paid credits were used.
- [x] Run the default-branch validation workflow and a live owner-triggered quota-exhaustion test.
- [x] Update AI review documentation and development CI guards.


## Part 697 — AI review status-comment formatting

- [x] Remove unnecessary backslashes before Markdown backticks in the default-branch quota status comment.
- [x] Add validation rejecting escaped Markdown backticks in the embedded Python script.
- [x] Compile embedded AI-review Python with SyntaxWarning treated as an error.
- [x] Mirror the validation in the development branch CI contract.
- [x] Run default-branch workflow validation and full development CI.


## Part 698 — latest release checklist completion guard

- [x] Verify the release-documentation test extracts the latest roadmap part's checklist section.
- [x] Verify CI rejects any unchecked task in the latest checklist section.
- [x] Close Part 697's remaining verification task after successful default-branch validation and full development CI.
- [x] Keep README marker, README history, roadmap and release checklist synchronized through Part 698.



## Part 699 — bound Dashboard guild rate-limit session state

- [x] Prune stale guild-cache entries and expired Discord cooldown metadata on every guild-list lookup, including error and rate-limit paths.
- [x] Bound per-session rate-limit metadata to 1,000 entries and retain the longest remaining cooldowns when capacity is exceeded.
- [x] Remove only orphaned unlocked cache locks; preserve active locks and queued waiters.
- [x] Add regression tests for expiry, active-lock safety, and rate-limit metadata capacity.
- [x] Run the Python test matrix on Python 3.11, 3.12 and 3.13.
- [x] Pass PostgreSQL restore/concurrency integration, Dashboard tests/build, security-quality checks and container builds.
- [x] Verify prefix/slash command coverage, RBAC, audit behavior, Dashboard frontend contract and database schema remain unchanged.
- [x] Verify Railway Bot, Dashboard and API deployments succeeded and all four services are online without warnings or critical issues.


## Part 700 — preserve Dashboard guild locks with queued waiters

- [x] Verify queued waiters keep their guild lock registered during the release/resume scheduling window.
- [x] Pass Python 3.11/3.12/3.13, PostgreSQL integration, Dashboard tests/build, security-quality and container builds.
- [x] Verify Bot, API readiness/database connectivity and Dashboard homepage on Railway; all production services online.

## Part 701 — preserve synced child-channel overwrites during full lockdown

- [x] Verify regular channels are processed before categories in prefix and scheduled/Dashboard lockdown paths.
- [x] Pass Python 3.11/3.12/3.13, PostgreSQL integration, Dashboard tests/build, security-quality and container builds.
- [x] Verify Bot, API readiness/database connectivity and Dashboard homepage on Railway; all production services online.

## Part 702 — serialize quarantine disable with configuration updates

- [x] Verify disable acquires the same guild-scoped transaction advisory lock as configuration before reading settings.
- [x] Verify the regression test covers lock-before-read ordering.
- [x] Pass Python 3.11/3.12/3.13, PostgreSQL integration, Dashboard tests/build, security-quality and container builds.
- [x] Verify Bot, API readiness/database connectivity and Dashboard homepage on Railway; all production services online.

## Part 703 — serialize persisted role assignment mutations

- [x] Verify add and remove use the same guild/member/role transaction advisory-lock key before querying or mutating the row.
- [x] Verify the shared SQLAlchemy AsyncSession transaction retains the advisory lock until the mutation and audit write commit.
- [x] Verify persisted-role audit events and prefix/slash command behavior remain unchanged; no Dashboard/API contract or schema changes.
- [x] Pass Python 3.11/3.12/3.13, PostgreSQL integration, Dashboard tests/build, security-quality and container builds.
- [x] Verify Bot, API, Dashboard and PostgreSQL latest deployments are SUCCESS; bot login, API startup and Dashboard Nginx startup are present in runtime logs.



## Part 704 — Backblaze B2 version-aware PostgreSQL backup retention

- [x] Verify B2's always-versioned bucket contract is handled without rejecting every upload.
- [x] Verify storage-cap accounting includes noncurrent object versions.
- [x] Verify retention deletes exact key/VersionId pairs only after remote size and SHA-256 verification.
- [x] Verify storage-cap failure leaves all existing versions untouched and does not upload.
- [x] Run focused backup tests and the complete Python/PostgreSQL/Dashboard/security/container CI matrix.
- [x] Verify prefix/slash commands, dynamic help, RBAC, audit events, Dashboard/API contracts, migrations and backup scheduler lifecycle remain unchanged.
- [x] Deploy Bot, API and Dashboard as applicable; verify all production services and the first encrypted B2 backup before marking complete.




## Part 705 — audit Railway Agent coordination and production state

- [x] Confirm `main` remains the default branch and Railway production source; no open PRs existed at audit start.
- [x] Verify Tests workflow run #3049 passed on main commit `917e195aacf56b64a291b4550d19c9134c8c6f94`.
- [x] Verify Bot, API, Dashboard and PostgreSQL online; Bot/API/Dashboard deployments SUCCESS; no pending work, recent failures, warnings or critical notifications.
- [x] Record trial current/projected bill $0, credits $3.95 and Agent/VM usage $0.
- [x] Record that the exposed Railway MCP tool registry had model/task inspection but no launch action; no paid task dispatch was attempted and issue #172 remained open.
- [x] Confirm documentation-only scope; no application, database, Railway configuration or deployment changes.

## Part 706 — Railway Cloud Agent dispatch support clarification

- [x] Record Railway support's confirmation that the hosted MCP dispatch operation exists but is missing from this ChatGPT session.
- [x] Record that MCP, CLI and public API task creation are billable; do not silently use a paid workaround.
- [x] Keep issue #172 open until direct dispatch and a real repository-instructions adherence test are verified.
- [x] Update shared agent memory and coordination handoff with the authoritative support clarification.
- [x] Pass Python 3.11/3.12/3.13, PostgreSQL integration, Dashboard tests/build, security-quality and container CI on the documentation PR.
- [x] Verify the documentation commit deploys to Bot, API and Dashboard without changing runtime code or database state.
- [x] Confirm no Cloud Agent, VM, Automation, paid model, database mutation or destructive infrastructure operation was initiated.

## Part 707 — preserve security alert cooldowns during event-window eviction

- [x] Verify event-window LRU eviction never clears a still-active alert cooldown.
- [x] Verify event-window and alert-cooldown maps remain independently bounded by max_keys.
- [x] Verify exact cooldown expiry, explicit tracker clear, and invalid-input behavior.
- [x] Verify the previous prefix-security eviction regression now asserts cooldown preservation.
- [x] Run Python 3.11/3.12/3.13, PostgreSQL integration, Dashboard build, security-quality and container CI.
- [x] Compatibility pass: prefix/slash commands, dynamic help, RBAC, audit semantics, Dashboard/API contracts, schema/migrations and lifecycle hooks remain unchanged.
- [x] Deploy Bot, API and Dashboard from the merged main commit; verify all production services and PostgreSQL remain healthy.


## Part 708 — security audit actor attribution under burst load

- [x] Confirm the old six-entry audit-log lookup could miss the matching actor during bursts.
- [x] Increase the bounded lookup to 20 entries while retaining the 15-second recency guard.
- [x] Add regression tests for entries beyond the old cap and stale matching entries.
- [x] Verify existing permission checks, error handling and attribution-only security behavior remain intact.
- [x] Compatibility pass: prefix/slash parity, dynamic help, RBAC, audit schema, database migrations, API/Dashboard contracts and lifecycle hooks unchanged.
- [x] Pass Python 3.11/3.12/3.13, PostgreSQL integration, Dashboard build, security-quality and container CI.
- [x] Deploy Bot, API and Dashboard from main; verify Discord login, API readiness, Dashboard readiness and PostgreSQL health.


## Part 709 — approved massban delivery safety

- [x] Confirm `massban_execute` is classified as an external-effect job.
- [x] Verify the worker persists the delivery-start marker before approved massban execution.
- [x] Verify expired started leases become `delivery_unknown` and cannot be automatically reclaimed.
- [x] Pass Python 3.11/3.12/3.13, PostgreSQL integration, Dashboard tests/build, security-quality and container CI (PR #190 and post-merge run #52297334969).
- [x] Compatibility pass: prefix/slash parity, dynamic help, RBAC, audit semantics, approval policy, Dashboard/API contracts, schema/migrations and lifecycle hooks unchanged.
- [x] Deploy Bot, API and Dashboard from main and verify all production services.

## Part 710 — approved massban ambiguous-outcome quarantine

- [x] Introduce a distinct execution-stage uncertainty error for post-claim target/result persistence failures.
- [x] Verify uncertain massban execution is finalized as `delivery_unknown`; never requeue or automatically replay it.
- [x] Verify ordinary approval/preflight failures remain terminal and do not enter the ambiguous-delivery path.
- [x] Verify worker-handler and external-effect registries are synchronized in both directions.
- [x] Add regression tests for typed uncertainty propagation, terminal preflight rejection, durable delivery marker, and no automatic reclaim.
- [x] Pass Python 3.11/3.12/3.13, PostgreSQL restore integration, Dashboard tests/build, security-quality and container builds (PR #191 run #52303868602 and post-merge run #52304277842, both 7/7).
- [x] Compatibility pass: two-person approval, reviewer RBAC, audit semantics, schema/migrations, command parity, API/Dashboard contracts and lifecycle hooks remain unchanged.
- [x] Deploy Bot, API and Dashboard from main; verify Discord login, API readiness, Dashboard readiness and PostgreSQL health.

## Part 711 — preserve Dashboard audit-filter keyboard focus

- [x] Keep Apply/Clear/Refresh audit actions focusable while loading and expose the busy state through `aria-disabled`.
- [x] Preserve handler-level `auditLoading` guards for Apply, Refresh and Clear to prevent overlapping requests.
- [x] Match the visual busy state for aria-disabled buttons in the stylesheet.
- [x] Add regression coverage proving repeated Apply/Clear/Refresh activation creates no duplicate audit request while focus remains on Apply.
- [x] Pass Dashboard tests/build, Python 3.11/3.12/3.13, PostgreSQL integration, security-quality and container builds (PR #191 run #52303868602 and post-merge run #52304277842, both 7/7).
- [x] Compatibility pass: audit API contract, RBAC, audit persistence, command surfaces, schema/migrations and service lifecycle remain unchanged.
- [x] Deploy Dashboard from main; verify `/health/ready` returns HTTP 200 and all four Railway services remain healthy.


## Part 712 — redact credentials embedded in scheduled-job diagnostic URLs

- [x] Redact URI userinfo before persisting scheduled-job failure diagnostics, including percent-encoded PostgreSQL and Redis credentials.
- [x] Preserve scheme, host, port and path to retain useful troubleshooting context.
- [x] Extend scheduler failure-diagnostic regression coverage while preserving existing token/secret redaction assertions.
- [x] Pass PR CI run #52306732995 across all seven jobs (Python 3.11/3.12/3.13, PostgreSQL restore integration, Dashboard build, security-quality and container builds).
- [x] Gemini advisory review found no actionable findings; Nemotron free-tier review was rate-limited (HTTP 429), with no paid fallback.
- [x] Pass post-merge CI run #52307125888 across all seven jobs.
- [x] Compatibility pass: no command/prefix/slash, dynamic help, RBAC, audit contract, schema/migrations, API/Dashboard contract or lifecycle changes.
- [x] Deploy Bot, API and Dashboard from main; verify Bot login and two-guild connection, scheduler startup, API readiness, Dashboard /health/ready HTTP 200 and PostgreSQL health.
- [x] Confirm Railway billing remains $0 with $3.95 credits and no paid Agent/VM usage.

## Part 713 — preserve the latest Dashboard server selection during list refresh

- [x] Reproduce the race where a refresh started for guild A resolves after the user selects guild B.
- [x] Track the latest selected guild and selection request generation; do not restore a stale selection after refresh.
- [x] Keep revocation behavior: clear the current selection if the refreshed list no longer grants access.
- [x] Add a deferred-response regression test asserting the newer guild remains selected and no stale workspace request is issued.
- [x] Pass merged-main CI run #52313943118; the run completed successfully.
- [x] Complete compatibility review: Dashboard-only client race fix; no bot commands, prefix/slash parity, help, RBAC, audit persistence, API schema, database migration or service lifecycle changes.
- [x] Verify current Railway production health: Bot, API, Dashboard and PostgreSQL online (4/4, one replica each), zero warnings/criticals and zero recent failures.

## Part 714 — use the supported discord.py message deletion API

- [x] Verify discord.py 2.7.1 `Message.delete()` signature and identify unsupported `reason=` calls in AutoMod, honeypot, sticky refresh, and both starboard cleanup paths.
- [x] Replace all five unsupported delete calls and await the starboard source-message fetch before deleting its projection.
- [x] Add strict-signature regression coverage for AutoMod, honeypot, sticky refresh, starboard threshold cleanup, and starboard source cleanup.
- [x] Pass full CI: PR run #52316541906 completed all 7 jobs successfully across Python 3.11/3.12/3.13, container builds, Dashboard build, security-quality checks, and PostgreSQL restore/concurrency integration. Gemini review #52316541896 found no actionable findings; Nemotron review completed successfully.
- [x] Merge PR #199 as `772bed5222a88ca29226555f6736c7fe8b577c56` and deploy from main. Bot `def7ce00-327e-4a61-85cb-48f52924792d`, API `6809a090-3a36-44dd-a7f8-b20d260a0070`, and Dashboard `f5a348b2-e6ef-4985-99ad-f2191e894362` all succeeded; PostgreSQL remained healthy. Bot connected to 2 guilds, scheduler started, encrypted backup uploaded; API healthcheck succeeded; Dashboard `/health/ready` returned HTTP 200.

## Part 715 — restore actual line breaks in prefix command responses

- [x] Identify double-escaped newline literals in `case_notes_prefix`, `security_recovery_confirm_prefix`, and `schedule_requests_prefix`.
- [x] Replace literal backslash-n output with real line breaks.
- [x] Add regression coverage for the three prefix callbacks and confirm slash counterparts already format correctly.
- [x] Pass full CI: run #52315034808 completed all 7 jobs successfully; Gemini review run #52315034746 found no actionable findings.
- [x] Deploy from main commit `3370c24cfa061e40e561697e3e12da2f901ca2a0`: Bot, API and Dashboard deployments succeeded; Bot connected to 2 guilds, scheduler started, encrypted backup uploaded, API healthcheck succeeded, Dashboard `/health/ready` returned HTTP 200.


## Part 716 — synchronize release documentation

- [x] Reconcile README, implementation roadmap, release checklist, shared agent memory and coordination log with the merged Part 713 state.
- [x] Record PR #196 merge commit `ed6aae381d15348af6a9b8e4cf698ea971c2c4e4` and successful merged-main CI run #52313943118.
- [x] Verify Railway production health snapshot: all four services online, one replica each, zero warnings/criticals and zero recent failures.
- [x] Confirm documentation-only scope; no code, database, secrets, configuration, backups, branches or services were deleted or changed.


## Part 717 — fail closed on security alert cooldown capacity

- [x] Identify that active alert cooldowns were evicted by LRU admission when the bounded map reached capacity.
- [x] Prune only expired cooldown entries before admitting a new key; suppress new alerts if all slots remain active.
- [x] Preserve independent event-window LRU behavior and bounded tracker memory.
- [x] Verify anti-raid, anti-nuke and honeypot call sites treat a suppressed alert as no-send; honeypot still deletes offending messages.
- [x] Add regression tests for active cooldown preservation, fail-closed capacity and expired-entry reclamation.
- [x] Pass PR CI run #52322498184 and post-merge CI run #52322925133; all seven jobs passed on both runs.
- [x] Gemini and Nemotron reviews completed successfully with no actionable findings.
- [x] Complete compatibility review: no command/prefix/slash/help, RBAC, audit schema, database migration, API/Dashboard contract or lifecycle changes; all three bot call sites suppress only alert delivery, while honeypot still deletes the offending message.
- [x] Deploy Bot, API and Dashboard from merged main; verify Bot/API/Dashboard/PostgreSQL all SUCCESS and environment health 4/4 online, one replica each, zero warnings/criticals, zero recent failures and no pending work.


## Part 718 — restore omitted release-history entry

- [x] Verify the original Part 705 scope and evidence from PR #181 and its merged shared handoff files.
- [x] Restore Part 705 in chronological order between Parts 704 and 706 in README, roadmap and release checklist.
- [x] Pass Part 718 PR CI #52324662561 and post-merge CI #52325028758; all seven jobs passed on both runs.
- [x] Gemini and Nemotron reviews completed successfully.
- [x] Merge docs PR #208 as `da482673663cf1810b6e54584edc6072037a55c9` and verify Bot/API/Dashboard/PostgreSQL all SUCCESS, 4/4 online, zero warnings/criticals and zero recent failures.
- [x] Confirm documentation-only scope; no runtime code, database, secrets, Railway configuration or service resources changed.


## Part 719 — repair the slash quarantine-disable service contract

- [x] Confirm the slash adapter passed raw IDs while QuarantineService.disable requires Guild/Member objects.
- [x] Pass guild and actor objects from the slash adapter, matching the prefix adapter.
- [x] Add regression coverage preventing the raw-ID service call from returning.
- [x] Verify existing automod.manage RBAC, actor-attributed audit, transaction lock and persistence behavior remain in the service.
- [x] Pass Python 3.11/3.12/3.13, PostgreSQL integration, Dashboard build, security-quality and container CI; all seven jobs passed in post-merge CI #52326944159 and Gemini review succeeded.
- [x] Verify main commit `fa038307f9a0732fc4c07bbecdf5807da57c9ef3` is deployed: Bot `ed79939b-ae9c-4d52-8267-4a6a51ed85f6`, API `61b69d89-3877-4cce-ad72-be66509ac23c`, Dashboard `fe08a374-2098-41ab-9383-3b0ca4c06ee5`, PostgreSQL `6127b4c1-fd8f-4807-91e6-023b75f6f1e8`; all SUCCESS, 4/4 online, one replica each, zero warnings/criticals and zero recent failures.
- [x] Close issue #205 after CI and production verification. No data, backups, branches or services were deleted.


## Part 720 — align slash quarantine-disable error handling with prefix

- [x] Confirm the prefix adapter and slash setup/release translate QuarantineError, while slash disable allowed it to escape.
- [x] Catch QuarantineError in slash disable and return the same actionable Action denied response ephemerally.
- [x] Add regression coverage for error translation and ephemeral response behavior.
- [x] Preserve success text, RBAC, audit event, transaction lock, persistence and prefix/slash command semantics.
- [x] Pass Python 3.11/3.12/3.13, PostgreSQL integration, Dashboard build, security-quality and container CI in PR CI #52328360880 (7/7); Gemini review found no actionable issues.
- [x] Merge PR #214 as `b401b67b32f78e9cfc028a3b2173b8af31a43c29`; verify Bot `1b08d622-34ec-4857-8c47-7af12fb54456`, API `67e0b5b0-5166-4c05-a554-7080354115ff`, Dashboard `ee556a95-889b-412b-9eea-d822add78c93`, PostgreSQL `6127b4c1-fd8f-4807-91e6-023b75f6f1e8` all SUCCESS, 4/4 online, zero warnings/criticals, zero recent failures and no pending work.
- [x] Close issue #213 after verification. No data, backups, branches or services were deleted.


## Part 721 — slash security allowlist removal actor attribution

- [x] Confirm service signature requires `(guild_id, user_id, actor_id)` and prefix adapter supplies all three.
- [x] Pass `actor.id` from slash context; preserve `security.manage` authorization and service audit attribution.
- [x] Add regression coverage preventing the two-argument call from returning.
- [x] Compatibility review: prefix/slash command coverage, usage, RBAC, audit, DB schema, API/Dashboard and lifecycle contracts unchanged beyond the argument repair.
- [x] Pass PR CI #52329566279 (7/7) and Gemini review with no actionable findings.
- [x] Merge as `70d55290ddbd799cccff9b5327d5c93b6e97b7eb`; post-merge CI #52330062665 passed 7/7; deploy and verify production services SUCCESS.
- [x] Close issue #215 after verification.


## Part 722 — ambiguous slash structure-recovery outcome safety

- [x] Confirm prefix adapter quarantines ambiguous external outcomes while slash adapter previously made them retryable.
- [x] Use the shared conservative ambiguity classifier and pass outcome_unknown to record_failure.
- [x] Preserve recovering state and give explicit no-retry guidance for ambiguous outcomes; return only definite rejections to available.
- [x] Add regression coverage for slash classifier parity and no-retry response.
- [x] Compatibility review: command/help/RBAC/audit/DB schema/API/Dashboard/lifecycle contracts unchanged; existing recovery reconciler remains authoritative.
- [x] Pass PR CI #52330253898 (7/7) and Gemini review with no actionable findings.
- [x] Merge as `e9e6cedc86d1e0c6853c3b570cef29ec8d932030`; post-merge CI #52330736006 passed 7/7.
- [x] Deploy Bot `881da08f-5d46-4cc4-bf5f-0d869f860558`, API `3619618b-0041-4677-b070-854c0a79400c`, Dashboard `d29df9fa-7ef2-47e0-b332-456ad17adc8e`, PostgreSQL `6127b4c1-fd8f-4807-91e6-023b75f6f1e8`; all SUCCESS, 4/4 online, one replica each, zero warnings/criticals, zero recent failures and no pending work.
- [x] Close issue #219 after verification.


## Part 723 — slash role lifecycle actor attribution

- [x] Identify slash autorole disable and reaction-role remove discarding actor IDs that prefix commands supply.
- [x] Pass actor.id to clear_autorole and remove_reaction_role.
- [x] Add regression coverage for both actor-attributed service calls.
- [x] Compatibility review: roles.manage RBAC, service locks, audit event types/persistence, command usage, schema/API/Dashboard/lifecycle unchanged.
- [x] Pass PR CI #52331627170 (7/7) and Gemini review with no actionable findings.
- [x] Merge as `01e384440d1b67a570df19a323ec33e29de80e01`; post-merge CI #52332247193 passed 7/7.
- [x] Verify combined production release on main `189d535d4040238fb976401f67d3deb564acff75`: Bot `93dd887b-3d65-48a2-a98f-75000365a072`, API `8723d417-cd0f-48e9-9364-db97307f6ffd`, Dashboard `19bc7cf0-09b3-42fc-954a-edc437064fa3`, PostgreSQL `6127b4c1-fd8f-4807-91e6-023b75f6f1e8`; all SUCCESS, 4/4 online, zero warnings/criticals/recent failures, no pending work.
- [x] Close issue #222.


## Part 724 — slash ticket creation cleanup and audit parity

- [x] Confirm slash adapter lacked the prefix command's partial-channel cleanup and ticket audit events.
- [x] Defer the slash interaction before Discord/DB side effects.
- [x] Handle duplicate-open IntegrityError races and clean up the newly created channel.
- [x] On other failures, remove only the channel created by this invocation; if deletion fails, emit ticket_channel_cleanup_failed and expose its ID for manual reconciliation.
- [x] Emit actor-attributed ticket_opened after successful persistence; preserve existing channel permission overwrites and ticket constraints.
- [x] Add regression coverage for cleanup, audit and response handling.
- [x] Pass PR CI #52333098634 (7/7) and Gemini review with no actionable findings.
- [x] Merge as `6b84ebe2efe32851a50ad1a28d08d680807d9cb0`; post-merge CI #52333604364 passed 7/7.
- [x] Verify combined production release: Bot `93dd887b-3d65-48a2-a98f-75000365a072`, API `8723d417-cd0f-48e9-9364-db97307f6ffd`, Dashboard `19bc7cf0-09b3-42fc-954a-edc437064fa3`, PostgreSQL `6127b4c1-fd8f-4807-91e6-023b75f6f1e8`; all SUCCESS, 4/4 online, zero warnings/criticals/recent failures, no pending work.
- [x] Close issue #224.


## Part 725 — slash ticket-close transcript safety

- [x] Match prefix transcript contents: message text, attachment metadata and serialized embeds.
- [x] Archive a transcript file with an idempotency marker before closing the DB ticket.
- [x] Keep the ticket/channel open when a configured archive destination is unavailable or archival fails.
- [x] Emit actor-attributed ticket_closed audit after successful DB closure.
- [x] Delete the source channel only after successful archive and closure; report deletion failures with the channel ID.
- [x] Add regression coverage for archive ordering, missing destination, attachments/embeds and audit/deletion sequencing.
- [x] Pass PR CI #52334102682 (7/7) and Gemini review with no actionable findings.
- [x] Merge as `189d535d4040238fb976401f67d3deb564acff75`; post-merge CI #52334626598 passed 7/7.
- [x] Deploy and verify Bot `93dd887b-3d65-48a2-a98f-75000365a072`, API `8723d417-cd0f-48e9-9364-db97307f6ffd`, Dashboard `19bc7cf0-09b3-42fc-954a-edc437064fa3`, PostgreSQL `6127b4c1-fd8f-4807-91e6-023b75f6f1e8`; all SUCCESS, 4/4 online, one replica each, zero warnings/criticals/recent failures and no pending work.
- [x] Close issue #226.


## Part 726 — shared ticket transcript and deletion-failure audit parity

- [x] Port shared build_ticket_transcript() and use it from both prefix and slash adapters.
- [x] Preserve complete message text, escaped mentions, attachment metadata/URLs and embed payloads without truncation.
- [x] Add helper-level tests for message escaping, attachment/embed serialization and long content.
- [x] Emit actor-attributed ticket_channel_delete_failed audit from slash when channel deletion fails.
- [x] Preserve Part 725 archive-before-close, idempotency, archive failure protection and deletion ordering.
- [x] Pass PR CI #52336180248 and post-merge CI #52336694292; all 7 jobs passed on both, Gemini review no actionable findings.
- [x] Merge PR #228 as `26a313b3525a5696206e702f4e4ae6cac546d46a`; port all useful unfinished work from PR #218: shared formatter in both adapters, helper-level transcript tests and slash deletion-failure audit.
- [x] Close PR #218 as superseded while retaining its branch; close issue #217 after verification.
- [x] Deploy Bot `69a54902-28e7-45ad-a8ff-e9ca1074298c`, API `244bdfc0-2f8c-4003-8611-67811eead9c3`, Dashboard `53c391b3-e3b8-4ebd-9509-04207737cb87`, PostgreSQL `6127b4c1-fd8f-4807-91e6-023b75f6f1e8`; all SUCCESS, 4/4 online, one replica each, zero warnings/criticals/recent failures and no pending work.


## Part 727 — shared agent memory and release-state reconciliation

- [x] Advance README and shared-memory release counters through completed Part 727.
- [x] Record the current Railway PR-review automation state and verified HTTP 402 Cloud Agent usage-limit failures.
- [x] Keep issue #172 open with its actual remaining acceptance criteria; do not claim an unsuccessful task as an agent handoff.
- [x] Pass PR CI #52398156349 and post-merge CI #52398491897; all seven jobs passed on both runs.
- [x] Complete Gemini review with no actionable findings; record Nemotron HTTP 429 free-model rate limit without purchasing credits.
- [x] Merge PR #230 as `77e61834f2bc1702a071b21173db36c74fa8c3a6`.
- [x] Deploy Bot `99fa75b1-b0a4-4612-b6a4-a28999618b5f`, API `109dc2fd-436c-46a9-9b98-3e67035fe2c6`, Dashboard `ea989713-778f-411d-8a0e-aaf9a25c676e`, PostgreSQL `6127b4c1-fd8f-4807-91e6-023b75f6f1e8`; all SUCCESS, 4/4 online, zero warnings/criticals/recent failures and no pending work.
- [x] Close issue #229 after all release checks passed; keep issue #172 open.


## Part 728 — Invite-fetch failure isolation

- [x] Verify `_record_member_invite()` catches unexpected failures from `_invite_records()`.
- [x] Verify `_sync_guild_invite_snapshots()` catches unexpected failures from `_invite_records()`.
- [x] Verify unavailable invite data returns without deleting snapshots or changing attribution semantics.
- [x] Verify member-join audit, blacklist, quarantine, role restoration/assignment and greeting workflows remain reachable when invite telemetry fails.
- [x] Verify no prefix/slash command, RBAC, audit schema, API/Dashboard contract, migration or lifecycle registration changes were introduced.
- [x] Pass PR CI #52402367824 and post-merge CI #52402669164 (7/7 jobs each).
- [x] Complete Gemini and Nemotron reviews; no actionable findings.
- [x] Merge PR #233 as `b92c9fc1df5cffdddfd1151d650972daaffbd652`.
- [x] Verify Railway Bot `018bb28f-8ac6-458d-be95-83b0b36021fa`, API `f0baab75-a048-4bec-bc60-3510f06a88d0`, Dashboard `7712ff0f-b850-4c10-9b70-145aa0a7dba2`, and PostgreSQL `6127b4c1-fd8f-4807-91e6-023b75f6f1e8`; all SUCCESS, 4/4 online, no warnings, criticals, recent failures or pending work.
## Part 729 — keep all new-member role assignment paths behind quarantine safety

- [x] Gate snapshot restoration, autorole and staff-managed persisted-role restoration on a successful, non-quarantined screening result.
- [x] Make autorole acquire the shared member-scoped quarantine lock and hold it through the Discord role edit.
- [x] Add regression coverage for quarantined autorole denial, lock lifetime and member-join gating.
- [x] Compatibility review: no prefix/slash command, dynamic help, RBAC, audit event, API/Dashboard contract, schema or migration changes.
- [x] Pass PR CI #52521772184 and post-merge CI #52522183870: all seven jobs SUCCESS on both runs; Python 3.11/3.12/3.13 each passed 1,517 tests (39 PostgreSQL-only tests skipped in the unit-test matrix).
- [x] Complete independent Gemini 3.5 Flash-Lite and Nemotron 3.5 Lightning reviews; no blocking/actionable remediation.
- [x] Merge PR #236 as `b96977181ea6c735ecb64bfd6ed4ee1e35179bb7`.
- [x] Verify Railway Bot `22b746ce-6344-4b8c-97be-e83cba2719f9`, API `9edd747a-52cb-497b-a646-6f46eb5b69b0`, Dashboard `a901529f-9997-4512-a1fd-6be9697b1f4e`, PostgreSQL `6127b4c1-fd8f-4807-91e6-023b75f6f1e8`; all SUCCESS, 4/4 online, one replica each, zero warnings/criticals/recent failures and no pending work. Runtime verified bot DB/login/2 guilds/scheduler/backup, API readiness and Dashboard `/health/ready` HTTP 200.
- [x] Close issue #235 after production verification. No data, backups, branches, services or database content were deleted.


## Part 730 — fail closed when enabled quarantine cannot be enforced

- [x] Preserve `quarantine_failed` audit events and raise a domain error when a matching underage member cannot be quarantined due to missing role, missing Manage Roles, or role hierarchy.
- [x] Verify the member-join fail-closed gate skips all three role reapplication paths.
- [x] Add three regression cases; Python 3.11/3.12/3.13 each pass 1,520 tests (39 PostgreSQL-only tests skipped); PostgreSQL integration passes.
- [x] PR #239 and post-merge CI #52528295590 / #52528621502: 7/7 jobs SUCCESS each; Gemini and Nemotron reviews succeed without actionable findings.
- [x] Code deployments Bot `524f689d-f350-4475-af6f-9b5718682010`, API `dc90862b-539a-46a1-a3a2-41c2e2a6baed`, Dashboard `18bc3ef9-e747-41e2-966e-c66e19718b8b`, PostgreSQL unchanged `6127b4c1-fd8f-4807-91e6-023b75f6f1e8` all SUCCESS. Docs PR #240 deployments Bot `e812556d-5cfa-47a7-ace8-3ac36e10713e`, API `1c6ae18e-bc17-4724-ab06-e9ef6cde2089`, Dashboard `50511685-9a09-4986-a10e-128337d02b7d`, PostgreSQL unchanged; all SUCCESS. PR CI #52529488110 and post-merge CI #52529902206 passed 7/7; Gemini and Nemotron reviews succeeded. Final production state after Part 731 documentation reconciliation (PR #244): Bot `a7aa53e6-7147-45a9-a43b-f9d8ed11ac19`, API `9785cee6-48a2-4531-81f5-5268a2f595f7`, Dashboard `7f163376-8840-4d8b-98b9-f27cb3cf2a16`, PostgreSQL unchanged `6127b4c1-fd8f-4807-91e6-023b75f6f1e8`; all SUCCESS, 4/4 online, one replica each, zero warnings/criticals/recent failures, no pending work.
- [x] No destructive database action or deletion.


## Part 731 — block role grants after definite quarantine assignment rejection

- [x] Preserve the failed quarantine record/audit event and raise after commit on Discord Forbidden and definite 4xx role-assignment rejection.
- [x] Verify member-join fail-closed handling skips all role reapplication paths.
- [x] Add regression tests for Forbidden and definite 4xx responses; PR CI #52530046540 passes all seven jobs.
- [x] Gemini and Nemotron review jobs succeed without actionable findings.
- [x] Production code deployments Bot `be788d46-0c70-4a7f-9b08-6633dd3155ba`, API `73610245-1b61-49a9-b037-cd4a4fd0d7e7`, Dashboard `1c224ffe-a7b5-4f4b-a459-1f1aea0e95b7`, PostgreSQL `6127b4c1-fd8f-4807-91e6-023b75f6f1e8` reached SUCCESS. Production docs rollout (PR #243): Bot `c8e9250c-c3de-4f31-9ee9-4c259998e5ab`, API `7536485b-fd3e-4138-8b0f-3d757beb0f34`, Dashboard `87b90827-7522-438e-9acb-106b6f952e4a`, PostgreSQL unchanged `6127b4c1-fd8f-4807-91e6-023b75f6f1e8`; all SUCCESS. Final health: 4/4 online, one replica each, zero warnings/criticals/recent failures, no pending work.
- [x] No destructive database action or deletion.


## Part 732 — temporary-role grant, rollback and expiry coordination

- [x] Persist the Dashboard temporary-role expiry record before the Discord role mutation.
- [x] Use one PostgreSQL transaction advisory lock for grant preparation/update, failed-grant rollback and expiry removal; recheck due expiry under the lock.
- [x] Preserve expiry tracking for ambiguous Discord outcomes; on definite rejection restore a previous timer or remove only a new first-time record.
- [x] Emit `temporary_role_grant_failed` instead of misreporting a failed grant as expired.
- [x] Recheck Dashboard `roles.manage` at execution and reject bot/server-owner targets.
- [x] Python 3.11/3.12/3.13: 1,537 passed / 40 skipped each; PostgreSQL concurrency lock test passed. PR #247/#248, post-merge CI #52541132315/#52542248568, Gemini and Nemotron reviews all successful.
- [x] Code rollout Bot `be715155-6a6b-45e0-ad1e-20f8f14c58da`, API `f8f40a86-794b-44c7-aa76-61220dff09db`, Dashboard `03d0f3a9-401d-4f4f-b86d-16d1c68a92b3`, PostgreSQL unchanged; all SUCCESS.

## Part 733 — protect pre-existing permanent roles from temporary expiry

- [x] Reject an attempted temporary grant if the member already has the role but no temporary expiry record exists.
- [x] Allow new grants and extensions of an already-tracked temporary role.
- [x] Apply the same rule to prefix, slash and Dashboard worker; slash returns an actionable ephemeral response.
- [x] Python 3.11/3.12/3.13: 1,543 passed / 40 skipped each; PostgreSQL restore integration, Dashboard build, security-quality and container builds pass. PR #250 and post-merge CI #52542876868: 7/7 jobs; Gemini and Nemotron review succeed.
- [x] Production Bot `cbfbd09f-bcb7-466b-bdd1-48cc09f3ade5`, API `7b49464b-22c9-43a9-833c-326cd62e5ec8`, Dashboard `8d1dccbe-2a45-46ff-a327-6537ae2f0ac0`, PostgreSQL unchanged; all SUCCESS. API and Dashboard readiness verifiers pass; Bot logs confirm login, 2 guilds, scheduler and encrypted backup with no ERROR/Traceback/Exception matches.
- [x] No schema/migration or Dashboard API contract change. No data, backups, branches, services or existing database records deleted.

## Part 734 — concurrency-safe temporary-role expiry deletion

- [x] Acquire the same PostgreSQL advisory lock used by grant/extension before re-reading and deleting an expiry record.
- [x] Pin the exact expiry version observed before lock acquisition; a concurrent extension causes a safe false return instead of deleting the newer timer.
- [x] Roll back stale/no-rowcount outcomes and unexpected DB/audit/commit failures; rollback and propagate cancellation so transaction-scoped locks are released.
- [x] Tests: Python 3.11/3.12/3.13 each 1,546 passed / 41 skipped; PostgreSQL role-lifecycle concurrency suite 6/6 passed, including cross-session extension-vs-delete and lock-release checks.
- [x] PR #253/#254 and post-merge CI #52547590117, #52549049739, #52548067139 and #52549511629 all passed 7/7; Gemini and Nemotron reviews completed, findings addressed.
- [x] Production Bot `ccbb31eb-9b5d-437c-8165-830129bef4c9`, API `14b58d83-3ab5-4342-a53d-ddd602c4509d`, Dashboard `61752030-ab5f-4847-8685-bd35b898fd30`, PostgreSQL unchanged `6127b4c1-fd8f-4807-91e6-023b75f6f1e8`: all SUCCESS. 4/4 online, zero warnings/criticals/recent failures and no pending work.
- [x] Railway verifiers: API `/health/ready` HTTP 200 with database connected; Dashboard public `/health/ready` HTTP 200 with database connected; Bot temporary-role expiry worker logged zero cleanup-failure matches over 60 seconds.
- [x] No schema/migration, command, RBAC, audit-event, API or Dashboard contract changes. No data, backups, branches, services or existing database records deleted.


## Part 735 — temporary-role failed-grant rollback lock cleanup

- [x] Stale expected expiry after lock acquisition rolls back and returns `False`.
- [x] Query, mutation, audit, commit failures and task cancellation roll back and re-raise.
- [x] Existing prior expiry/actor restoration remains intact on definite grant rejection.
- [x] Regression tests cover stale-version, exception and cancellation paths; PostgreSQL integration proves stale rollback releases the cross-session advisory lock.
- [x] Prefix/slash/Dashboard temporary-role grant paths and expiry worker remain aligned; no command/help/RBAC/audit contract drift.
- [x] Python 3.11/3.12/3.13 each passed 1,549 tests / 42 skipped; PostgreSQL integration, Dashboard build, security-quality and container builds passed.
- [x] PR #258 merged as `dbee5d4d86e232344dbaee2735276c061f4971c1`; CI #52554724317 passed 7/7; Gemini and Nemotron reviews completed.
- [x] Follow-up documentation PR #259 merged as `c6cfb1b1905be8a9016161555b9efc03c6b34b08` to restore the canonical numbered `### Part 735 — ...` roadmap heading required by the release-documentation guard. PR CI #52556969303 and post-merge CI #52557465796 passed 7/7; Python 3.11/3.12/3.13 each passed 1,549 tests / 42 skipped; Gemini and Nemotron reviews found no actionable findings.
- [x] Production Bot `5ca37cd3-7c9c-465c-a133-e4beb768806b`, API `47cbed6a-4ea1-4110-9466-55897157608b`, Dashboard `e64eea6a-fc81-4981-98c7-a54db0cc9a6f`, PostgreSQL unchanged `6127b4c1-fd8f-4807-91e6-023b75f6f1e8`: all SUCCESS; 4/4 online, zero warnings/criticals/recent failures, no pending work.
- [x] API and Dashboard readiness verifiers returned HTTP 200 with database connected; Bot verifier found zero ERROR/Traceback matches over 60 seconds.
- [x] No data, backups, branches, services or existing database records deleted.


## Part 736 — cancellation-safe structure recovery outcome audit

- [x] Cancellation during Discord structure recreation records `structure_recovery_outcome_unknown`, keeps the snapshot in `recovering`, and propagates `asyncio.CancelledError`.
- [x] Regression test verifies cancellation, durable audit event, and no unsafe release of the recovery snapshot.
- [x] Python 3.11/3.12/3.13 each passed 1,550 tests / 42 skipped; PostgreSQL restore integration, Dashboard build, security-quality and container builds passed.
- [x] PR #262 merged as `be16ce386d28192e157e67385e6c987211b92f29`; CI #52560013055 passed 7/7. Gemini and Nemotron reviews completed with no actionable findings.
- [x] No schema/migration, command, help/usage, RBAC, API or Dashboard contract change.
- [x] Post-merge CI #52560398485 passed 7/7 jobs. Railway Bot `ed493a9b-b6a0-4002-8870-4b9ffb8e00ab`, API `ec7e9bb2-c7eb-4f28-b7c9-d1ab8f2ab684`, Dashboard `2d5aad3e-292d-449a-b1f2-deb8ca31388c`, PostgreSQL unchanged `6127b4c1-fd8f-4807-91e6-023b75f6f1e8`: all SUCCESS; 4/4 online, zero warnings/criticals/recent failures. API readiness HTTP 200 with DB connected; Dashboard readiness HTTP 200; Bot logged in, connected to 2 guilds, started scheduled worker, uploaded encrypted PostgreSQL backup, and passed a 60-second zero-ERROR/Traceback verifier. One superseded Bot deployment remained in Railway's automatic REMOVING cleanup; no manual deletion.
- [x] No data, backups, branches, services or existing database records deleted.


## Part 737 — roadmap status-summary reconciliation

- [x] Confirm the Phase 10 summary distinguishes implemented giveaway/private-ticket workflows and interactive ticket panels (Part 745), richer poll closing and report-resolution tooling.
- [x] Confirm the Phase 11 summary no longer lists implemented warning escalation, private case notes or configurable AutoMod actions as future work.
- [x] Add regression assertions preventing these stale roadmap claims from returning.
- [x] Synchronize README, roadmap, release checklist, shared memory and coordination log.
- [x] PR #265 merged as a944478320c444724dc27aee1296d9e8e77b3b84. PR CI #52668761984 and post-merge CI #52669073730 passed 7/7 jobs; Python 3.11/3.12/3.13 each passed 1,551 tests / 42 skipped. PostgreSQL restore integration, Dashboard build, security-quality and container builds passed; Gemini and Nemotron reviews found no actionable findings.
- [x] Railway Bot 6ade0339-2e65-45cb-9f57-1cf90577ad92, API 7b6e7161-ecd7-4fe7-9827-d60d0c4a00be, Dashboard f443d0ac-2984-40ec-8a50-bd960fad32f4 and PostgreSQL unchanged 6127b4c1-fd8f-4807-91e6-023b75f6f1e8 all SUCCESS; 4/4 online, zero warnings/criticals/recent failures, no pending work.
- [x] Verifiers passed: Dashboard homepage displays SERVER MANAGEMENT and Connect your Discord account; API /health/ready HTTP 200 with database connected; Bot connected to two guilds and recorded zero ERROR/Traceback matches over 60 seconds.
- [x] No application code, schema/migration, command, RBAC, audit, API/Dashboard contract or lifecycle behavior changes; no data, backups, branches, services or existing records deleted.


## Part 738 — audited community report resolution

- [x] Migration 0070 adds only nullable resolver metadata and upgrades PostgreSQL from Alembic head 0069 without modifying existing report rows.
- [x] Report resolution validates IDs before DB access, scopes by guild, locks the report row, records actor/time once, rolls back state/audit together on commit failure, and emits one audit event without copying the private report reason.
- [x] Report creation audit metadata excludes report reason and retains reporter/target/channel/resource attribution.
- [x] Prefix ;report-resolve and slash /report-resolve use the same service and existing community.manage authorization.
- [x] Dynamic help/usage and custom-command reserved triggers include report-resolve, clearly show the community.manage requirement, and command inventory parity passes.
- [x] Report submission distinguishes persistence failure from best-effort staff-message refresh; unpersisted messages are marked Not recorded when possible; saved reports remain reported as saved if footer refresh fails. Resolution-message edit failure is logged/disclosed without rolling back durable state; retry is safe and creates no duplicate audit event.
- [x] PR #268 merged as 2f1060e7b7b0fd9beb03d375835365e6d0991f50. PR CI #52673724360 and post-merge CI #52674113182 passed 7/7; Python 3.11/3.12/3.13 each passed 1,562 tests / 43 skipped. PostgreSQL migration/restore and concurrent report-resolution integration passed; Dashboard build, security-quality and container builds passed. Gemini/Nemotron reviews found no actionable findings.
- [x] Railway Bot b9e6e721-a5fd-4664-934e-c3af184369a5, API 91afb561-2e5c-4563-9a9a-b4a176d32078, Dashboard f6d5af7b-e354-46fd-a574-12d49d3d07b7, PostgreSQL unchanged 6127b4c1-fd8f-4807-91e6-023b75f6f1e8 all SUCCESS; 4/4 online, zero warnings/criticals/recent failures, no pending work. Alembic revision 0070 upgrade logged.
- [x] Dashboard homepage, API readiness HTTP 200 with DB connected, Bot two-guild connection, and zero ERROR/Traceback matches for Bot/API/Dashboard over 60 seconds all verified.
- [x] No report, audit record, existing data, backup, branch, service or resource is deleted; no Dashboard API contract change.

## Part 739 — freeze and audit community poll closure

- [x] Confirm additive Alembic 0071 adds nullable poll closure metadata without modifying existing poll rows.
- [x] Confirm poll creation/closure audit metadata excludes message content and closure is guild-scoped, row-locked and idempotent with rollback on failure.
- [x] Confirm prefix ;poll-close <poll_id> and slash /poll-close share community.poll, dynamic help, reserved-trigger and command-parity coverage.
- [x] Confirm poll-results uses frozen totals after closure and best-effort embed/reaction cleanup does not undo durable state.
- [x] Python 3.11/3.12/3.13 each passed 1,566 tests / 44 skipped; PostgreSQL migration/restore and concurrent closure integration, Dashboard build, security-quality and container builds passed; Gemini/Nemotron reviews completed with no actionable findings.
- [x] PR #270 merged as `f476821a24835fb0a9ec3c8f936c77c611d6514f`; Railway Bot `fc32e141-efd1-4e50-8d75-036ba7ce580b`, API `7447802d-137a-4130-88fa-f897ef9faf51`, Dashboard `80b7a022-cc07-4e61-acc2-8410c001edd4`, PostgreSQL unchanged `6127b4c1-fd8f-4807-91e6-023b75f6f1e8` all SUCCESS. Alembic 0071 upgrade observed; API readiness HTTP 200 with DB connected; Dashboard browser verifier passed; Bot connected to 2 guilds.
- [x] No poll, reaction, message, report, audit record, existing data, backup, branch, service or resource is deleted; no Dashboard API contract change.


## Part 740 — cancellation-safe community poll persistence

- [x] create_poll rolls back the poll and creation audit if flush, audit insertion or commit is cancelled/fails; regression simulates cancellation after INSERT flush.
- [x] close_poll rolls back frozen result metadata and closure audit on cancellation/failure after row locking.
- [x] Regression tests prove no partial poll/audit state persists and the session transaction is closed after cancellation, including no-op closure.
- [x] Python 3.11/3.12/3.13 each passed 1,568 tests / 44 skipped; PostgreSQL restore integration, Dashboard build, security-quality and container gates passed (CI #52763385415, 7/7).
- [x] Gemini review completed with no actionable findings; Nemotron review contained no blocking concern; inaccurate dead-code note manually checked.
- [x] Prefix/slash parity, dynamic help/usage, community.poll RBAC, audit event contract, API/Dashboard compatibility and lifecycle checks passed; no schema/API contract change.
- [x] PR #274 merged as 9b2ba9ac6ba1e1ef5d34a34e322e45d8bf74f65a; Railway Bot 64dabf74-6fd5-48b6-9a27-d8200737f2ad, API 41bddc87-c55b-4174-b6bb-2916206eab41, Dashboard 387ce963-05dc-49f2-b496-a91b3313e719 all SUCCESS; PostgreSQL unchanged 6127b4c1-fd8f-4807-91e6-023b75f6f1e8.
- [x] API readiness HTTP 200 with database connected; Dashboard browser verifier saw SERVER MANAGEMENT; Bot verifier recorded zero Traceback/Unhandled exception matches over 60 seconds and logs confirmed Connected to 2 guild(s).
- [x] No poll, reaction, message, report, audit record, existing data, backup, branch, service or resource was deleted. No Dashboard API contract change.



## Part 741 — resilient poll command interaction and failure feedback

- [x] Prefix and slash poll-close disclose uncertain persistence outcomes and direct staff to check frozen results before retrying; cancellation continues propagating.
- [x] Slash poll-results defers before database/Discord I/O and uses followup responses for all outcomes.
- [x] Regression tests cover persistence-failure feedback and early interaction acknowledgement.
- [x] Python 3.11/3.12/3.13 each passed 1,570 tests / 44 skipped; PostgreSQL restore integration, Dashboard build, security-quality and container gates passed (CI #52766136559, 7/7).
- [x] Gemini/Nemotron reviews complete with no actionable findings.
- [x] Prefix/slash parity, dynamic help/usage, community.poll RBAC, audit event contract, API/Dashboard compatibility and lifecycle checks passed.
- [x] Railway Bot/API/Dashboard deployed successfully; API readiness HTTP 200, Dashboard browser SERVER MANAGEMENT, Bot zero traceback verifier and 2-guild connection verified.
- [x] No schema/migration or destructive data/resource changes.

## Part 742 — compensate unconfirmed poll creation messages

- [x] Prefix and slash creation clear reactions and mark posted messages as creation status unknown after persistence cannot be confirmed.
- [x] Successful creation updates the footer with its persisted poll ID; footer edit failure discloses the saved ID.
- [x] Slash poll creation defers before DB/Discord I/O and uses followups.
- [x] Cancellation propagates after shielded best-effort compensation; nested cleanup cancellation is logged.
- [x] Regression tests cover failure compensation, successful persistence, cancellation and acknowledgement ordering.
- [x] Python 3.11/3.12/3.13 each passed 1,575 tests / 44 skipped; PostgreSQL restore integration, Dashboard build, security-quality and container gates passed (CI #52768835122, 7/7).
- [x] Gemini review found no actionable findings; Nemotron findings triaged and latest re-review skipped due free-tier quota exhaustion. No paid credits used.
- [x] Prefix/slash parity, dynamic help/usage, community.poll RBAC, audit contract, API/Dashboard compatibility and lifecycle checked.
- [x] Railway Bot/API/Dashboard SUCCESS; API readiness HTTP 200/database connected, Dashboard browser SERVER MANAGEMENT, Bot zero traceback and two-guild connection verified.
- [x] No schema/migration, data, message, poll, audit record, backup, branch, service or resource is deleted.



## Part 743 — show frozen poll totals in the original message embed

- [x] Embed builder renders frozen option totals with actual newline characters and safe handling for missing/inconsistent/oversized results.
- [x] Preserve all embeds, fields, title, color and metadata; update first embed footer with resolver attribution.
- [x] Prefix/slash poll-close update the embed only after durable service commit; message edit failures are best-effort and do not roll back results.
- [x] Regression tests cover exact frozen totals, embed preservation, newline formatting, invalid metadata and post-commit ordering.
- [x] Python 3.11/3.12/3.13 each passed 1,578 tests / 44 skipped; PostgreSQL restore integration, Dashboard build, security-quality and container gates passed (CI #52771272610, 7/7).
- [x] Gemini review found no actionable findings; Nemotron unavailable due shared free-tier quota exhaustion, no paid credits used.
- [x] Prefix/slash parity, dynamic help/usage, community.poll RBAC, audit contract, API/Dashboard compatibility and lifecycle verified.
- [x] Railway Bot/API/Dashboard SUCCESS; API readiness HTTP 200/database connected, Dashboard browser SERVER MANAGEMENT, Bot zero traceback and two-guild connection verified.
- [x] No schema/migration, poll, message, audit record, backup, branch, service or resource is deleted.



## Part 744 — permission-gated staff ticket queue

- [x] Validate positive guild IDs and strict integer limits from 1 to 25 before querying.
- [x] Return only open tickets belonging to the requested guild, ordered oldest-first with ticket ID tie-breaking and a database-side result cap.
- [x] Add `;ticket list [limit]` and `/ticket list [limit]` with the existing community.manage authorization.
- [x] Defer the slash command before RBAC/database access and keep its queue response ephemeral.
- [x] Keep ticket transcripts private; render only ticket ID, channel, opener and relative creation time.
- [x] Update dynamic prefix usage/help and verify slash command-group registration and prefix/slash parity.
- [x] Regression tests cover guild isolation, closed-ticket exclusion, ordering, bounds, malformed input and prefix rendering.
- [x] PR #288 merged; PR CI #52779999510 and post-merge CI #52780414763 passed 7/7 jobs; Gemini/Nemotron advisory review workflows completed.
- [x] Railway Bot/API/Dashboard/PostgreSQL deployments all SUCCESS; API readiness HTTP 200/database connected, Dashboard browser SERVER MANAGEMENT, Bot zero traceback/unhandled-exception matches over 60 seconds.
- [x] No schema/migration, audit contract, Dashboard/API contract, service lifecycle, existing data, tickets, transcripts, backups or resources deleted.


## Part 745 — persistent interactive support-ticket panels

- [x] Additive Alembic 0072 creates only `community_ticket_panels`; no existing table or row is altered.
- [x] Persist exact guild/channel/message bindings and inactive-to-active publication state.
- [x] Prefix `;ticket panel` and slash `/ticket panel` share the publication helper and `community.manage` authorization.
- [x] Persistent component handler validates the panel binding and current settings; button opens a private channel for the member.
- [x] Enforce one-open-ticket-per-member through the existing DB uniqueness rule; compensate only newly created channels if persistence fails.
- [x] Ticket opening and panel publication are metadata-audited without transcript/reason content.
- [x] Test custom-ID parsing, persistent view shape, service activation/binding and invalid ID handling.
- [x] PR #291 and post-merge CI passed 7/7 jobs; Gemini/Nemotron reviews completed without actionable blockers.
- [x] Railway Bot/API/Dashboard/PostgreSQL all SUCCESS; API readiness HTTP 200/database connected, Dashboard SERVER MANAGEMENT, Bot zero Traceback/Unhandled exception matches over 60 seconds. Runtime logs confirmed migration 0072 applied and Bot connected to 2 guilds.
- [x] No existing ticket, transcript, message, audit record, backup, branch, service or resource deleted.


## Part 746 — safe ticket-panel deactivation

- [x] Add idempotent guild-scoped deactivation with row locking; keep panel row.
- [x] Add ;ticket panel-disable <panel_id> and /ticket panel-disable <panel_id> using community.manage.
- [x] Persist inactive state before editing the Discord message; component handler rejects inactive panels regardless of message-edit outcome.
- [x] Best-effort replace the original button with a disabled button and retain the message.
- [x] Write metadata-only ticket_panel_deactivated audit event when the active state changes.
- [x] Add service idempotency/guild-scope tests, disabled view test and prefix/slash parity assertion.
- [x] PR #293 and post-merge CI passed all 7/7 jobs; Gemini and Nemotron review workflows completed without actionable blockers.
- [x] Railway Bot/API/Dashboard/PostgreSQL all SUCCESS; API readiness HTTP 200/database connected; Dashboard browser saw SERVER MANAGEMENT; Bot log verifier recorded zero Traceback/Unhandled exception matches over 60 seconds.
- [x] No ticket panel message/row, ticket, transcript, audit record, backup, branch, service or resource deleted; no schema migration required.


## Part 747 — staff ticket-panel inventory

- [x] Add a guild-scoped newest-first panel query with deterministic ID tie-break and SQL-side 1–25 limit.
- [x] Add `;ticket panels [limit]` and `/ticket panels [limit]` with `community.manage` authorization.
- [x] Display only panel ID/channel/status/relative creation time; do not expose transcript or private ticket content.
- [x] Validate limits before database access and return consistent prefix/slash results.
- [x] Add service isolation/order/bounds tests, inventory rendering privacy test and command parity regression.
- [x] PR #296 and post-merge CI passed 7/7 jobs; Gemini and Nemotron review workflows completed without actionable blockers.
- [x] Railway Bot/API/Dashboard/PostgreSQL all SUCCESS; API readiness HTTP 200/database connected; Dashboard browser saw SERVER MANAGEMENT; Bot verifier recorded zero Traceback/Unhandled exception matches over 60 seconds and connected to 2 guilds.
- [x] No panel/message/ticket/transcript/audit record/backup/branch/service/resource deleted; no migration required.



## Part 748 — paginated staff ticket inventories

- [x] Add bounded one-based page support to the staff open-ticket queue and ticket-panel inventory, preserving 1–25 per-page limits and page 1 defaults.
- [x] Validate page 1–1,000 before database access and keep guild isolation/deterministic ordering.
- [x] Keep prefix/slash parity, `community.manage` RBAC, slash early defer, ephemeral replies, dynamic help and private transcript boundaries; tell staff to keep the same page size while navigating.
- [x] Add page-two, invalid-input, rendering and command-parameter parity regression tests.
- [x] PR #300 merged; PR and post-merge CI passed 7/7 jobs; Gemini and Nemotron reviews found no actionable findings.
- [x] Railway Bot/API/Dashboard/PostgreSQL all SUCCESS and online; API readiness/database, Dashboard browser UI and Bot runtime verifiers passed (IDs recorded in the implementation roadmap and AGENT_MEMORY).


## Part 749 — ticket inventory continuation guidance

- [x] Add `limit + 1` continuation detection without COUNT queries and keep existing list-only service APIs compatible.
- [x] Render exact previous/next prefix and slash commands; show the page-1,000 boundary when more records remain.
- [x] Keep guild isolation, deterministic ordering, bounded inputs, community.manage RBAC, early slash defer, ephemeral output and transcript privacy.
- [x] Add tests for has-more, final page, formatter navigation, maximum page and prefix/slash command wiring.
- [x] PR #305 merged; CI #52897484450 passed 7/7 jobs; Gemini and Nemotron reviews completed, with low-severity empty-result navigation feedback addressed.
- [x] Railway Bot/API/Dashboard/PostgreSQL all SUCCESS and online; API readiness/database, Dashboard browser UI and Bot 60-second log verifier passed (verifier IDs recorded in the implementation roadmap).


## Part 750 — staff ticket queue opener filter

- [x] Apply the optional opener filter in the guild-scoped service query before ordering/pagination and validate opener IDs.
- [x] Preserve the old list-only API, no-filter default, page continuation semantics and navigation filters.
- [x] Keep prefix/slash member argument parity, RBAC, early defer, ephemeral slash replies and transcript privacy.
- [x] Add filtered pagination, cross-guild isolation, invalid ID and command parity regression tests.
- [x] PR #309 merged; CI #52899538792 passed all 7 jobs; Gemini and Nemotron review workflows completed with no unresolved actionable findings.
- [x] Railway Bot/API/Dashboard/PostgreSQL all SUCCESS and online; API readiness/database, Dashboard browser UI, Bot 60-second log verifier and command synchronization/runtime logs passed (IDs recorded in the implementation roadmap).


## Part 751 — ticket-panel activation-state filter

- [x] Apply validated all/active/inactive filtering inside the guild-scoped query before ordering and pagination.
- [x] Keep list-only API compatibility, all-panels default, continuation detection and filter-preserving navigation.
- [x] Maintain prefix/slash parity, community.manage RBAC, early defer, ephemeral slash replies and transcript privacy.
- [x] Add active/inactive, guild-isolation, invalid-status, output and command-parity regression tests.
- [x] PR #314 merged; CI #52902018070 passed all 7 jobs; Gemini/Nemotron review workflows completed and low-severity suggestions were triaged.
- [x] Railway Bot/API/Dashboard/PostgreSQL all SUCCESS and online; API readiness/database, Dashboard browser UI, Bot 60-second log verifier and command synchronization/runtime logs passed (IDs recorded in the implementation roadmap).


## Part 752 — staff closed-ticket history

- [x] Closed-ticket history query is guild-scoped, newest-closed-first, deterministic and bounded; invalid guild/page/limit/opener inputs are rejected before database access.
- [x] Prefix/slash `ticket history` parity, `community.manage` authorization, early slash defer and ephemeral responses are covered.
- [x] Inventory displays metadata only and does not include stored transcript content.
- [x] PR #317 merged; PR and post-merge CI passed all 7 jobs across Python 3.11/3.12/3.13, PostgreSQL restore integration, Dashboard build, security-quality and container builds. Gemini/Nemotron reviews completed; no actionable blockers remain.
- [x] Railway Bot/API/Dashboard/PostgreSQL all SUCCESS and online (4/4); API readiness/database, Dashboard browser and Bot 60-second runtime verifier passed. Verifier IDs and deployment IDs are recorded in IMPLEMENTATION_ROADMAP.md.
- [x] No schema migration, Dashboard UI/API contract change, transcript exposure or destructive data/resource change.
- [x] No migration or destructive data/resource change.


## Part 753 — confirmed retry for failed ticket-channel cleanup

- [x] Service lookup is guild-scoped, closed-only, row-locked and transcript-free.
- [x] Prefix/slash commands require `community.manage` and use an actor-bound one-shot confirmation (DM for prefix, ephemeral for slash).
- [x] Confirmation revalidates ticket/channel identity, requester membership/current `community.manage` RBAC and Manage Channels permission; cancellation, timeout, stale records, other actors and unsupported channels do not delete anything.
- [x] Retry intent, success and failure are audit-logged; ticket rows and transcripts are preserved.
- [x] PR #320 merged; CI #52961727783 passed 7/7 jobs across Python 3.11/3.12/3.13, PostgreSQL restore integration, Dashboard build, security-quality and container builds. Fixed the unsupported discord.py View helper found by the first CI run; Gemini/Nemotron reviews completed and triaged.
- [x] Railway Bot/API/Dashboard SUCCESS; PostgreSQL unchanged; 4/4 services online with zero warnings/criticals/recent failures. API readiness/database, Dashboard browser and Bot 60-second runtime verifiers passed (IDs and deployment IDs recorded in IMPLEMENTATION_ROADMAP.md).
- [x] No schema migration or destructive development/deployment action.



## Part 754 — staff ticket operations summary

- [x] Summary uses guild-scoped aggregate SQL only and never loads ticket rows or transcripts.
- [x] Prefix/slash commands both require `community.manage`; slash response is ephemeral.
- [x] Service, formatter, zero-count, guild-isolation, invalid-input and command-parity tests added.
- [x] PR #323 merged; PR CI #52964431650 and post-merge CI #52964727115 passed 7/7 jobs; Gemini/Nemotron reviews completed with no actionable findings.
- [x] Railway Bot/API/Dashboard SUCCESS; PostgreSQL unchanged; 4/4 services online with zero warnings/criticals/recent failures. API readiness/database, Dashboard browser and Bot 60-second runtime verifiers passed (IDs/deployments recorded in IMPLEMENTATION_ROADMAP.md).
- [x] No migration, Dashboard API/UI change, record mutation or destructive action.


## Part 755 — staff ticket configuration inspection

- [x] Read-only, guild-scoped configuration inspection; no ticket rows or transcripts are loaded by the formatter.
- [x] Prefix/slash hybrid command requires community.manage.
- [x] Configured and unconfigured formatter regression tests added.
- [x] PR #325 merged; CI #52976878588 passed all 7 jobs; Gemini/Nemotron reviews completed with no actionable findings.
- [x] Railway Bot/API/Dashboard/PostgreSQL all SUCCESS and online; API readiness, Dashboard browser and Bot runtime verifier passed.


## Part 756 — consistent ticket operations summary snapshot

- [x] Replace separate ticket/panel aggregate queries with one guild-scoped SQL statement so all counters share one statement snapshot.
- [x] Preserve NULL/unknown statuses in the other-ticket count; no ticket rows or transcript content are loaded.
- [x] Add a regression asserting one database execution and correct five-counter mapping; retain existing aggregate/guild-isolation integration coverage.
- [x] No command, prefix/slash, help, RBAC, audit, Dashboard/API, schema, migration or lifecycle change.
- [x] PR #327 merged; PR CI #52984360665 and post-merge CI #52984730495 passed all 7 jobs; Gemini and Nemotron reviews succeeded with no actionable findings.
- [x] Railway Bot/API/Dashboard/PostgreSQL all SUCCESS and online (4/4); Bot runtime verifier passed with zero unhandled exception matches over 60 seconds.
- [x] No migration, Dashboard/API contract change, data mutation or destructive operation.



## Part 757 — open ticket staff queue metadata-only query

- [x] Select only ticket ID, guild ID, channel ID, opener ID, status and creation time for the open-ticket staff queue.
- [x] Apply SQLAlchemy raiseload to omitted fields so private transcript access cannot silently issue another query.
- [x] Preserve guild/opener filters, oldest-first ordering, bounded pagination and continuation detection.
- [x] Add regression coverage for available metadata and blocked transcript loading.
- [x] PR #329 merged as `6156146b83f69f9f6a65f881c7d8e154d3dcf0c1`; issue #328 closed as completed.
- [x] PR CI #52986232954 and post-merge CI #52986487210 passed all 7 jobs. Post-merge security-quality initially hit a transient FastAPI 0.170.9 PyPI metadata lookup failure; the job rerun passed with no known vulnerabilities and Ruff clean.
- [x] Gemini review: no actionable findings. Nemotron free quota returned HTTP 429; no paid fallback.
- [x] Railway Bot/API/Dashboard/PostgreSQL all SUCCESS and online (4/4), one replica each, zero warnings/criticals/recent failures and no pending work.
- [x] Bot runtime verifier `e4954abf-7c05-443a-8409-0b2c64df6351`, API readiness verifier `b784ca7a-e229-440a-aaaa-0b5887402300` and Dashboard browser verifier `ecab71ae-faf8-4471-8507-8ce228392840` VERIFIED.
- [x] No schema migration, data mutation, transcript deletion or infrastructure resource deletion.



## Part 758 — Dashboard massban bypass

- [x] Dashboard permission projection requires `moderation.massban`, `moderation.massban.bypass_approval` and `moderation.ban`; guild owners follow existing RBAC.
- [x] Explicit `EXECUTE MASSBAN` toggle and typed confirmation; ordinary `REQUEST MASSBAN` still requires independent review.
- [x] API atomically creates the marked pre-approved request and existing bot-worker job; no direct Discord ban from API.
- [x] Worker revalidates all three Calypsa permissions, marker, actor membership and actor/bot Discord permissions; normal self-review remains blocked.
- [x] Service, worker, API and Dashboard UI regression coverage.
- [x] PR #331 merged as `8bb980cc2feba31ab7bf16169cc512e606f7f47a`; issue #330 completed.
- [x] PR CI #52988867345 and post-merge CI #52989181913 passed all 7 jobs; Python 3.11–3.13 each passed 1,633 tests (44 skipped), with Dashboard, PostgreSQL, security-quality and container checks green.
- [x] Gemini review completed with no actionable findings; no paid agent/model used.
- [x] Railway Bot/API/Dashboard/PostgreSQL all SUCCESS and online (4/4, one replica each, zero warnings/criticals).
- [x] Bot verifier `fe7be899-23ac-4560-a210-75bf511149b5`, API verifier `754f5288-9389-48cc-b7c2-2973d81b6b78` and Dashboard browser verifier `fd3e5b05-7d00-446b-bbec-20214f58981b` all VERIFIED.
- [x] No schema migration, data deletion or infrastructure change.

## Part 759 — Audit reliability-alert controls

- The authenticated GET /api/v1/guilds/{guild_id}/audit/operations response includes the current per-guild reliability-alert enabled flag and cooldown.
- The PUT /api/v1/guilds/{guild_id}/audit/settings endpoint accepts both fields and requires logs.manage.
- The cooldown is strictly validated as an integer from 60 through 86,400 seconds. If omitted, the service default is 900 seconds. Zero, booleans, strings and values outside the range are rejected.
- Extended Management hydrates the current values and provides a separate save form. Destination/retention updates do not submit alert fields and therefore do not reset the alert reservation fingerprint/cooldown state.

- [x] Issue #332 / PR #333 merged as `db501341e8e49c028e75b94cb30cf67ebdfa5ec2`.
- [x] PR CI #52994966933 and post-merge CI #52995287397 passed all 7 jobs; Python 3.11/3.12/3.13 each passed 1,634 tests (44 skipped); Dashboard, PostgreSQL, security-quality and container jobs passed.
- [x] Gemini review found no actionable findings; free Nemotron review workflow completed without paid fallback.
- [x] Railway Bot/API/Dashboard/PostgreSQL 4/4 online, one replica each, zero warnings/criticals; Bot/API/Dashboard verifiers all VERIFIED.
- [x] No schema migration, data deletion or infrastructure mutation.

## Part 760 — Audit reliability-alert reservation diagnostics

- The existing audit operations API exposes a read-only reservation state, age and lease duration.
- Extended Management displays the state and, when present, the elapsed age against the lease. The values distinguish not reserved, active and expired/reclaim-eligible reservations.
- This is diagnostic only. The Dashboard does not reclaim a reservation or perform alert delivery; the bot worker retains sole ownership of those operations.
- Alert delivery requires audit notifications enabled and an audit log channel.

- [x] Issue #334 / PR #335 merged as `d68f6648d6303f2c7c00b7e11495fe13c2accbab`.
- [x] PR CI #52996574376 and post-merge CI #52996877493 passed all 7 jobs; Python 3.11/3.12/3.13 each passed 1,634 tests (44 skipped); Dashboard, PostgreSQL, security-quality and container jobs passed.
- [x] Gemini and Nemotron reviews found no actionable issues; no paid fallback used.
- [x] Railway Bot/API/Dashboard/PostgreSQL 4/4 online, one replica each, zero warnings/criticals; Bot/API/Dashboard verifiers all VERIFIED.
- [x] No API contract, schema, migration, data deletion or infrastructure mutation.


## Part 761 — audit notification queue-age snapshot

- `AuditLogService.notification_statistics` now calculates the oldest pending and processing timestamps in one guild-scoped SQL statement using conditional MIN aggregates.
- This reduces aggregate round-trips from five to four without changing returned fields, alert thresholds, timezone normalization or guild isolation.
- Regression asserts the query count and shared timestamp statement; the event listener is cleaned up in `finally`.
- [x] Issue #336 / PR #337 merged as `20765de05d2e3a3ceaf72e4d70cfdbdf9e315e66`.
- [x] PR and post-merge CI passed 7/7; all three Python versions passed 1,634 tests (44 skipped), PostgreSQL integration, Dashboard, security-quality and container checks passed.
- [x] Gemini found no actionable findings; Nemotron free endpoint was rate-limited and no paid fallback was used.
- [x] Railway Bot/API/Dashboard/PostgreSQL 4/4 online, zero warnings/criticals; all three runtime/readiness/browser verifiers VERIFIED.
- [x] No command/RBAC/help/audit-event/Dashboard/API/schema/migration/lifecycle or destructive data changes.


## Part 762 — unified audit notification reliability snapshot

- `AuditLogService.notification_statistics` now calculates status counts, top-ten failure categories, attempt outcomes and pending/processing queue ages in one guild-scoped SQL statement.
- The summary sentinel preserves empty-guild output; window-function ranking preserves deterministic top-ten failure ordering without non-portable compound-query ORDER BY/LIMIT syntax.
- Response fields, guild isolation, alert thresholds, timezone normalization and fractional-second flooring are unchanged. The query-count and empty-guild regressions cover the one-statement behavior.
- [x] Issue #338 / PR #339 merged as `41e649c72905bbfd70292245aa5b57e7c9e55d8c`.
- [x] PR/post-merge CI passed 7/7; Python 3.11/3.12/3.13 each passed 1,635 tests (44 skipped); PostgreSQL, Dashboard, security-quality and container checks passed.
- [x] Gemini found no actionable findings; Nemotron free endpoint was rate-limited and no paid fallback was used.
- [x] Railway Bot/API/Dashboard/PostgreSQL 4/4 online, zero warnings/criticals and no pending work; all three production verifiers VERIFIED.
- [x] No command/RBAC/help/audit-event/Dashboard/API/schema/migration/lifecycle or destructive data changes.


## Part 763 — Dashboard audit notification reliability telemetry

- [x] Dashboard reads the actual nested `stats.statuses` shape; queue counters no longer default to zero because of a stale property lookup.
- [x] Display pending, processing, failed, delivered, total, failure rate, oldest queue ages, alert signals, top failure categories and attempt outcomes.
- [x] Preserve read-only `logs.view` visibility and `logs.manage` mutation gating; no serialized audit payloads exposed.
- [x] Regression tests cover non-zero real API metrics and empty-guild zero/null defaults.
- [x] PR CI #53119741540 and post-merge CI #53120004895 passed all 7 jobs; Python 3.11/3.12/3.13 each passed 1,635 tests (44 skipped); PostgreSQL restore integration, Dashboard tests/build, security-quality and container builds passed.
- [x] Railway Bot/API/Dashboard/PostgreSQL deployments SUCCESS; 4/4 services online, one replica each, zero warnings/criticals, no pending work. Bot/API/Dashboard verifiers VERIFIED (IDs/evidence in README and AGENT_MEMORY).


## Part 764 — Dashboard audit operations API contract regression

- [x] Exercise the authenticated FastAPI audit operations route with an owner and a guild lacking `logs.view`.
- [x] Assert the nested reliability statistics contract is returned unchanged, failed metadata is bounded to 25, and settings defaults/reservation diagnostics are stable.
- [x] Keep database-backed service calls stubbed; no data mutation or schema change.
- [x] PR CI #53121026609 and post-merge CI #53121277461 passed all 7 jobs; Python 3.11/3.12/3.13 each passed 1,636 tests (44 skipped); PostgreSQL restore integration, Dashboard tests/build, security-quality and container builds passed.
- [x] Railway Bot/API/Dashboard/PostgreSQL deployments SUCCESS; 4/4 services online, one replica each, zero warnings/criticals, no pending work. Bot/API/Dashboard verifiers VERIFIED (IDs/evidence in README and AGENT_MEMORY).


## Part 765 — Dashboard audit cooldown precision

- [x] Cooldown input accepts any integer second in the API's 60–86,400 range; minute-only browser step validation removed.
- [x] Component test asserts `step="1"` and saves 61 seconds through the existing independent alert-settings form.
- [x] Preserve `logs.manage` gating and do not include destination/retention fields in the alert-settings save.
- [x] PR CI #53126670287 and post-merge CI #53126897749 passed all 7 jobs; Python 3.11/3.12/3.13 each passed 1,636 tests (44 skipped); PostgreSQL restore integration, Dashboard tests/build, security-quality and container builds passed.
- [x] Railway Bot/API/Dashboard/PostgreSQL deployments SUCCESS; 4/4 services online, one replica each, zero warnings/criticals, no pending work. Bot/API/Dashboard verifiers VERIFIED (IDs/evidence in README and AGENT_MEMORY).


## Part 766 — Audit notification delivery diagnostics

- [x] Read-only guild-scoped diagnostics endpoint requires `logs.view`, returns outbox metadata and at most 20 delivery attempts, and never serializes the stored payload.
- [x] Dashboard loads diagnostics on demand and handles loading/error/empty states; cache resets when the selected guild changes.
- [x] Retry/settings controls remain gated by `logs.manage`; no retry semantics or worker behavior changed.
- [x] PR CI #53130446762 and post-merge CI #53130699785 passed all 7 jobs; Python 3.11/3.12/3.13 each passed 1,637 tests (44 skipped), PostgreSQL restore integration, Dashboard tests/build, security-quality and container builds passed.
- [x] Gemini and Nemotron advisory reviews found no actionable findings. Review concerns were checked: actual dashboard access validates current Discord guild membership, `logs.manage` without `logs.view` is denied, and the diagnostics cache is cleared on guild switches (regression added).
- [x] Railway Bot/API/Dashboard/PostgreSQL deployments SUCCESS; 4/4 services online, one replica each, zero warnings/criticals. Bot/API/Dashboard verifiers VERIFIED (IDs/evidence in README and AGENT_MEMORY).


## Part 767 — Harden audit delivery diagnostics
- [x] API and Dashboard normalize failure categories, status/outcome labels and bounded diagnostics history; malformed service results return generic 503 without payload/exception leakage.
- [x] API/UI/service regressions cover unknown labels, malformed shapes, 404/503 behavior, permissions and payload non-disclosure.
- [x] PR CI #53139998726 and post-merge CI #53140266091 passed all 7 jobs; 1,641 passed / 44 skipped on Python 3.11/3.12/3.13, PostgreSQL restore integration, Dashboard tests/build, security-quality and container builds passed.
- [x] Production rollout and runtime verification completed; latest deployment IDs and verifier evidence are recorded in Part 774.

## Part 768 — Dashboard Operations guild isolation
- [x] Clear guild-scoped operations state, drafts, previews and restore authorization on guild switch; ignore stale background loads.
- [x] Add guild-switch and delayed-response regression coverage; preserve lazy loading and permission-scoped API behavior.
- [x] PR CI #53146571383 and post-merge CI #53147018449 passed all 7 jobs; 1,641 passed / 44 skipped on Python 3.11/3.12/3.13, PostgreSQL restore integration, Dashboard tests/build, security-quality and container checks passed.
- [x] Production rollout and runtime verification completed; latest evidence is recorded in Part 774.

## Part 769 — Dashboard Operations in-flight action isolation
- [x] Protect asynchronous backup, scheduled-job and moderation case-note actions with guild ID and generation guards; ignore stale completion/error/finalizer paths.
- [x] Preserve original guild-scoped requests, permissions, restore confirmation and no-auto-replay semantics; cover late success/error and A→B→A transitions.
- [x] PR #357 merged as `7a59c3d7258f1acb2332113926b341edc6876404`; PR CI #53151795760 passed 7/7 jobs, including Python 3.11/3.12/3.13, PostgreSQL restore integration, Dashboard tests/build, security-quality and container builds.
- [x] Production rollout and runtime verification completed; latest evidence is recorded in Part 774.

## Part 770 — Release documentation reconciliation
- [x] Synchronize README, roadmap, release checklist and agent handoff after Part 769; record the earlier deployment pause as historical.
- [x] PR #358 merged as `1225114820eee10163f177feb981133ba5a020a3`; PR CI #53153631933 and post-merge CI #53153846020 passed all 7 jobs.
- [x] Earlier Railway free/trial deployment pause was subsequently lifted; Parts 767–771 are deployed and runtime-verified.

## Part 771 — Dashboard duplicate React key fix
- [x] Give sibling Dashboard Operations and Dashboard Extensions panels distinct stable guild-scoped key namespaces; retain GuildAvatar's key.
- [x] Add console-error regression assertion; Dashboard CI logs recorded zero duplicate-key warnings.
- [x] PR #360 merged as `9b1b6c1bb38b2306edb7099e353c548d5d225ef1`; PR CI #3566 and post-merge CI #3567 passed 7/7 jobs.
- [x] Production rollout and runtime verification completed; latest evidence is recorded in Part 774.

## Part 772 — Moderation-case pagination deduplication
- [x] Deduplicate by stable numeric case ID within each response and across appended pages; preserve ordering, cursor, filters, guild isolation and request-generation guards.
- [x] Add overlap regression test for repeated and new case IDs.
- [x] Implementation PR #362 merged as `c4b4e0afe0274a2280b4385904bdd7b972574c10`; PR CI #3570 and post-merge CI #3571 passed 7/7 jobs. Gemini/Nemotron review feedback was checked against implementation and fixture; no actionable finding remained.
- [x] Production rollout completed with Parts 767–771; the previously open docs-only PR #363 is superseded by this reconciled record.

## Part 773 — Production rollout closeout
- [x] Bot, API and Dashboard production deployments completed successfully; PostgreSQL unchanged.
- [x] Bot traceback verifier, API readiness/database verifier and Dashboard browser verifier passed.
- [x] Final environment check: 4/4 services online, one replica each, zero warnings/criticals/recent failures and no pending work.
- [x] PR CI #53230431350 and post-merge CI #53230649779 passed 7/7 jobs.

## Part 774 — Production status reconciliation and documentation integrity
- [x] Correct stale deployment blockers and malformed/duplicated Part 767–773 release records.
- [x] Incorporate the completed Part 772 pagination-deduplication documentation, CI and advisory review evidence.
- [x] Verify latest production Bot/API/Dashboard deployments and runtime behavior; leave PostgreSQL and infrastructure unchanged.
- [x] Confirm README Phase 16 marker matches the latest fully completed roadmap/checklist part; unique, strictly increasing roadmap headings.
- [x] No application, database, data, secret, billing, service, volume or infrastructure mutation; no deletions or paid agents.


## Part 775 — Moderation pagination cursor progress guard
- [x] Validate moderation next_cursor values as positive safe integers.
- [x] Require strictly decreasing cursors for appended pages; stop pagination on equal/increasing/malformed cursors to prevent repeated-page loops.
- [x] Add regressions for repeated and increasing cursors; retain stable-ID deduplication and request/guild isolation.
- [x] PR CI #53236292569 and post-merge CI #53236520294 passed all 7 jobs. Python 3.11/3.12/3.13 each passed 1,641 tests (44 skipped); PostgreSQL restore integration, Dashboard tests/build, security-quality and container builds passed.
- [x] PR #369 merged as bcbf712a252b6d85dc674a22ed4367f77877af36. Railway Bot a2f27291-1ecc-4bf7-974f-b9c5bff99ece, API 85b845c6-b812-489a-b088-46420e908de2 and Dashboard 3d464aa0-4753-4f9f-a8a9-e8bdc1575e06 deployed successfully to that commit; Bot/API/Dashboard runtime verifiers passed. PostgreSQL 6127b4c1-fd8f-4807-91e6-023b75f6f1e8 unchanged. Environment 4/4 online, 1 replica each, zero warnings/criticals/recent failures, no pending work.


## Part 776 — Audit-history pagination cursor validation
- [x] Shared positive-safe-integer cursor normalization for audit and moderation history.
- [x] Validate workspace, filter/clear and appended audit cursor metadata; stop on invalid or non-decreasing cursors.
- [x] Add invalid initial cursor and repeated-page regressions.
- [x] PR CI and post-merge CI passed 7/7 jobs: Python 3.11–3.13 (1,641 passed, 44 skipped each), PostgreSQL restore integration, Dashboard tests/build (139 tests), security-quality and container builds.
- [x] Merged to main as `59178665e917fe27cb20bc963d020121a83c14c9`; deployed to Railway Bot/API/Dashboard. API `/health/ready` returned HTTP 200 with database connected; Dashboard Discord sign-in entry point rendered; Bot had zero Python traceback matches over 60 seconds.
- [x] Final production status: Bot/API/Dashboard/PostgreSQL 4/4 online, one replica each, zero warnings/criticals/recent failures. PostgreSQL unchanged.


## Part 777 — Moderation clear-filter cursor normalization
- [x] Validate moderation cursor metadata on the clear-filter response using the shared history cursor normalizer.
- [x] Treat malformed/non-array moderation `cases` and audit `events` response collections as empty lists rather than crashing Dashboard rendering.
- [x] Add regressions for negative, fractional, unsafe-integer and string cursors, plus malformed case collections.
- [x] PR CI #53239926996 and post-merge CI #53240198118 passed all 7 jobs. Python 3.11–3.13 each passed 1,641 tests (44 skipped); PostgreSQL restore integration, Dashboard 147 tests/build, security-quality and container builds passed.
- [x] PR #374 merged as `75139090292e409e2eb510de82ee69d81c9d798d`; deployed to Railway Bot `5526ef67-c5ab-4876-aee1-86ed155aad25`, API `acacdef4-ea9b-45e8-a754-7e9129cc9bd6`, Dashboard `bc8dcb66-baac-4154-8e25-cd3dfea5a7da`.
- [x] Runtime verifiers passed: API private `/health/ready` HTTP 200 with database connected (751 ms); Dashboard `Calypsa Dashboard` with `Connect your Discord account` and `Continue with Discord`; Bot zero traceback matches over 60 seconds.
- [x] Final Railway status: Bot/API/Dashboard/PostgreSQL 4/4 online, one replica each, zero warnings/criticals/recent failures and no pending work. PostgreSQL unchanged.
- [x] README Phase 16 production marker advanced through Part 777.


## Part 779 — Dashboard ticket-panel inventory
- [x] Extend the existing authenticated `/community` response with a guild-scoped newest-first panel query capped at 25.
- [x] Serialize only panel ID, channel/message IDs, creator, active state and creation timestamp; do not expose transcript fields.
- [x] Render panel activation state and a validated Discord message link in Extended Management; normalize missing/malformed optional panel arrays.
- [x] Add API query/serializer and Dashboard rendering regression tests.
- [x] Update Dashboard feature map and API contract documentation.
- [x] PR CI #53290442872 passed all 7 jobs; post-merge CI #53290655398 passed. Python 3.11–3.13, PostgreSQL restore/concurrency integration, Dashboard tests/build, security-quality and container builds passed.
- [x] Gemini and Nemotron advisory reviews completed; exact metadata-key and permission-denial regression coverage added; verified existing migration `0072_ticket_panels` and existing `community.manage` guard. No actionable blocker remained.
- [x] PR #380 merged to `main` as `375f4e063d8edda9a8ca05e1f32aeb3171131015`; issue #379 closed.
- [x] Railway API `869eacd3-fc3a-4a31-aa4f-3b322f72f4d8`, Dashboard `7b4f8eb4-a77d-4b28-8f58-08a05ee14d5b`, and Bot `7a2fbc83-b4d8-435e-b222-05a388ebc936` deployed successfully; PostgreSQL unchanged.
- [x] Runtime verifiers passed: API private `/health/ready` HTTP 200/database connected (2,433 ms); Dashboard Discord sign-in entry visible; Bot 0 traceback matches over 60 seconds.
- [x] Final Railway status: Bot/API/Dashboard/PostgreSQL 4/4 online, one replica each, zero warnings/criticals/recent failures, no pending work.
- [x] README Phase 16 production marker, roadmap, shared memory and coordination updated through Part 779.


## Part 780 — Dashboard ticket-panel pagination and status filters
- [x] Add the read-only paginated API endpoint using the shared Dashboard guild-access boundary and `community.manage` guard.
- [x] Validate query parsing, limit/page bounds and `all`/`active`/`inactive` values; serialize only the six panel metadata fields.
- [x] Add API tests for metadata, empty results, pagination arguments, invalid query values and permission denial.
- [x] Add Dashboard Previous/Next controls, status filter, authoritative first-page metadata, stale-request guards and loading/error/empty/malformed-response handling.
- [x] Add Dashboard tests for first-page loading, next/previous navigation, filter reset, genuine empty results and malformed page payloads.
- [x] PR #382 merged as `0874130b4bad617bfc7953bed5ae221e4f1385af`; PR CI #53293285548 and post-merge CI #53293508473 passed 7/7 jobs. Python 3.11/3.12/3.13 each passed 1,655 tests (44 environment-gated skips); PostgreSQL restore integration, Dashboard build, security-quality and container builds passed.
- [x] Deploy Bot/API/Dashboard; all three deployments SUCCESS and PostgreSQL unchanged. Production 4/4 online, one replica each, zero warnings/criticals/recent failures, no pending work.
- [x] API readiness verifier returned HTTP 200/database connected; Bot runtime verifier returned 0 traceback matches over 60 seconds.
- [x] Dashboard public visual browser verifier `19fbd167-5564-4317-bb18-56ec2ca25221` passed and saw `Connect your Discord account` plus `Continue with Discord`.
- [x] Update README Phase 16 release marker, roadmap, release checklist, shared memory and coordination with final production evidence.
- [x] No schema/data changes, deletions, destructive operations, paid Railway Agent/VM/automation dispatch or billing/infrastructure changes. Issue #172 remains open because its acceptance requires a billable Railway Cloud Agent task.

## Part 781 — Dashboard persistent ticket-panel deactivation
- [x] Require `community.manage` before database access and scope panel ID by the requested guild.
- [x] Persist inactive state before attempting to update Discord; retain the panel row and original message.
- [x] Send the exact persistent component custom ID with `disabled: true`; verify that the bot's interaction handler rejects inactive records even when Discord editing fails.
- [x] Write the existing metadata-only `ticket_panel_deactivated` audit event, including `message_updated` outcome.
- [x] Expose Deactivate only for active rows, prevent duplicate actions while busy, invalidate in-flight page reads and refresh the selected guild's inventory after success.
- [x] Test successful message update, Discord 403/404/500/502/503/504 and unexpected timeout failures, RBAC ordering, audit fields, already-inactive idempotency/no PATCH and Dashboard warning/refresh behavior.
- [x] PR CI #53294565203 passed 7/7; Python 3.11/3.12/3.13 each 1,661 passed / 44 skipped; PostgreSQL restore integration, Dashboard 149 tests/build, security-quality and container builds passed.
- [x] PR #385 merged as `8a3339852a2eb612e20e0c4955f5030ace6831c8`; Bot `f3936b98-c83f-4b8b-a558-687e512e9e3c`, API `e6968891-5802-4676-b1f5-cae9f2b681e1`, Dashboard `e2340698-7fdc-454f-bb88-79e5bb26ad18` deployed SUCCESS; PostgreSQL `6127b4c1-fd8f-4807-91e6-023b75f6f1e8` unchanged.
- [x] No panel row, Discord message, ticket or transcript is deleted.
- [x] Runtime verifiers passed: Bot `7a2200ff-7bd0-4a78-90d1-8bd559c106da` (0 tracebacks/60s), API `b010f6c4-1d9b-4921-88ee-b7404ddc6110` (HTTP 200/database connected), Dashboard `7537c1fb-73bc-4457-8be1-e32f164540ce` (public server-management and Discord sign-in controls visible). Production 4/4 online, zero warnings/criticals/recent failures, no pending work.



## Part 782 — Dashboard persistent ticket-panel publishing (release pending)
- [x] Require `community.manage` before DB/Discord access and validate the selected text channel against the requested guild.
- [x] Require existing ticket configuration and a live ticket category.
- [x] Publish an inert placeholder once, persist its binding inactive, then add the persistent component and activate the DB row.
- [x] Keep rows/messages retained and inactive on activation failure; never automatically retry an ambiguous Discord POST.
- [x] Record metadata-only `ticket_panel_published` audit outcome without transcript/message content.
- [x] Add Dashboard channel picker, single-attempt publish action, busy/error feedback and inventory refresh; preserve prefix/slash command behavior.
- [x] Add API and UI regressions for permission ordering, channel validation, stage ordering, audit metadata and ambiguous POST no-retry behavior.
- [x] Update Dashboard API and feature-map docs.
- [x] Gemini final-head review found no actionable findings. PR CI #53298238323 and post-merge CI #53298499489 each passed 7/7 jobs; Python 3.11/3.12/3.13 each passed 1,670 tests / 44 skipped; PostgreSQL restore integration, Dashboard tests/build, security-quality and container builds passed.
- [x] PR #388 merged as `3727b6186075cbb5e70668069fcf99a019c929c7`; Bot `9db09bce-86f3-4834-9ee8-9f6afaf18798`, API `925d6252-618f-49e6-b05b-451e04ab2d5f`, Dashboard `58b12676-60f3-4e3c-a3d3-11fc2dbcc665` deployed SUCCESS; PostgreSQL `6127b4c1-fd8f-4807-91e6-023b75f6f1e8` unchanged.
- [x] Runtime verifiers: Bot `a97ccc8f-cbd5-4f71-a4a8-ec197362c5bd` (0 tracebacks/60s), API `e1f62223-4202-4410-a6f2-3c93c1cd1dc8` (HTTP 200/database connected, 631 ms), Dashboard `07b93920-db8e-41c4-aa0d-07f5680b9cc0` (SERVER MANAGEMENT and Discord sign-in controls visible). Production 4/4 online, zero warnings/criticals/recent failures, no pending work.
- [x] README release marker, roadmap, shared memory and coordination updated with final production evidence.
- [x] No panel/message/ticket/transcript/row/branch/service/resource deletion, no schema/data reset, no paid Railway Agent/model/VM/automation, billing or unrelated infrastructure change.


## Part 783 — Paginated Dashboard ticket inventory and closed-ticket history (completed 2027-01-02)
- [x] Add community.manage-protected guild-scoped ticket inventory API.
- [x] Add bounded pagination, status and opener filters with stable newest-first ordering.
- [x] Return only ticket metadata and a boolean transcript-available marker; never return transcript text.
- [x] Add Dashboard ticket status/opener filters, pagination, busy/error/empty states and stale-request guards.
- [x] Preserve queued bot close behavior and existing prefix/slash ticket commands.
- [x] Add service/API/UI regression coverage and update API/feature docs.
- [x] PR #391 merged as `51a640491d45488aa4f49fb6a6014177cfbc8bdd`; Gemini final-head review found no actionable findings. PR CI #53300563269 and post-merge CI #53300805816 each passed 7/7 jobs; Python 3.11/3.12/3.13 each passed 1,675 tests / 44 skipped; PostgreSQL restore integration, Dashboard 152 tests/build, security-quality and container builds passed.
- [x] Railway Bot `5543c424-f06d-49cc-9820-43a1140a4cbd`, API `29a452be-1031-4912-a31e-2e91221a2c42`, Dashboard `e812c8c3-c7b5-4e14-8356-8428eadd16bb` deployed SUCCESS; PostgreSQL `6127b4c1-fd8f-4807-91e6-023b75f6f1e8` unchanged.
- [x] Runtime verifiers: Bot `16f7d22e-b81b-4b71-86d3-b3bc58356d4a` (0 tracebacks/60s), API `ac8b8950-c193-4705-8fc2-8f7c2bb53f21` (HTTP 200/database connected, 1,000 ms), Dashboard `ee3afa60-04aa-4505-9053-0c9976655f6a` (SERVER MANAGEMENT and Discord sign-in visible). Production 4/4 online, one replica each, zero warnings/criticals/recent failures, no pending work.
- [x] README release marker, roadmap, shared memory and coordination updated with final production evidence.
- [x] No ticket/transcript/message/panel/row/branch/resource deletion, schema/data reset, paid agent/model/VM/automation, billing or unrelated infrastructure change.

## Part 784 — Dashboard ticket settings hydration (released and production-verified)
- [x] Include current ticket category, staff role, transcript destination and safe update metadata in the guild-scoped community response.
- [x] Hydrate selected guild ticket settings before edits so saving one field does not silently clear other stored fields.
- [x] Add API and Dashboard regression coverage for configured/empty state and save preservation.
- [x] Update Dashboard API and feature-map docs.
- [x] PR CI and advisory review pass; resolve all actionable findings.
- [x] Merge and deploy Bot/API/Dashboard; PostgreSQL unchanged.
- [x] Verify Bot runtime logs, API readiness/database connection and public Dashboard.
- [x] Update README release marker, roadmap, shared memory and coordination.
- [x] No ticket/settings/message/panel/row/branch/resource deletion, schema migration/data reset, paid agent/model/VM/automation, billing or unrelated infrastructure change.

## Part 785 — Dashboard ticket operations summary (released and production-verified)
- [x] Add accurate guild-scoped aggregate counts for open/closed/other tickets and active/inactive panels to the `community.manage` response.
- [x] Render summary counts separately from paginated ticket detail rows; do not load transcript content.
- [x] Add API/UI regressions and preserve bot `;ticket stats`/`/ticket stats` behavior.
- [x] Update Dashboard API and feature-map docs.
- [x] PR CI and advisory review pass; resolve all actionable findings.
- [x] Merge and deploy Bot/API/Dashboard; PostgreSQL unchanged.
- [x] Verify Bot runtime logs, API readiness/database connection and public Dashboard.
- [x] Update README release marker, roadmap, shared memory and coordination.
- [x] No ticket/transcript/message/panel/row/branch/resource deletion, schema/data reset, paid agent/model/VM/automation, billing or unrelated infrastructure change.


## Part 786 — Confirmed single-member Dashboard moderation (released and production-verified)
- [x] Action-specific moderation permission gates before DB session access.
- [x] Strict single-target snowflake, action allowlist, 1–1,000 character reason and exact typed confirmation.
- [x] Timeout-only duration validation (1 second–28 days); reject duration on other actions.
- [x] API queues existing durable moderation worker job only; no direct Discord side effects.
- [x] Worker delegates to `ModerationService.execute` for live membership, role hierarchy, Discord permissions, exemptions and RBAC revalidation.
- [x] Dashboard capability flags and confirmed single-member form.
- [x] CI, worker ambiguity regression, and advisory review pass.
- [x] Merge and deploy Bot/API/Dashboard; PostgreSQL unchanged.
- [x] Bot/API/Dashboard Railway verifiers pass.
- [x] Update README release marker, issue state, roadmap and agent handoff.
- [x] No bulk moderation, schema migration, data reset, deletions, paid AI/VM/automation or billing/infrastructure change.


### Part 786 final production evidence
- Merged PR #398 at `01314d68c936968286518419cccf7a4f0ac0c142`; post-merge CI #53308402844 passed 7/7 jobs; Gemini review had no actionable findings.
- Railway Bot/API/Dashboard deployment IDs: `893ffc5c-180f-4d12-87ee-5503d5c42a49`, `ee752b18-c0bc-4e01-a9e2-0b6f224c6ff4`, `898142c1-426f-43e1-ae2c-cb01f6a7bed7`. Verifiers: `a53907eb-65b2-4e6d-a8e7-d7543913e3d7`, `11a0a603-a003-40f8-a250-f3b7312b1a1b`, `31076280-a987-49f6-a014-7079613bdc6b`; all VERIFIED. PostgreSQL unchanged; environment 4/4 online, no warnings/failures/pending work.

## Part 787 — Safe Discord role creation from Extended Management (merged, deployed and verified)
- [x] API checks roles.manage before DB queue access and validates the strict name/color/confirmation payload.
- [x] API only queues one durable role_action job with max_attempts=1; it does not call Discord.
- [x] Worker re-fetches current operator/bot/roles, rechecks RBAC and Discord Manage Roles, rejects duplicate names and creates only a role with no permissions, no hoist and no mentionability.
- [x] Add metadata-only role-created audit event and API/UI/worker regression coverage.
- [x] PR #401 CI passed all 7 jobs; Gemini read-only review found no actionable findings.
- [x] Correct Bot verifier bd097470-4259-4da8-ad1c-9daca0e7bc2a: 0 traceback matches over 60 seconds.
- [x] Correct API verifier 21d63b06-e914-47e2-88c4-217c5a01736e: private /health/ready returned HTTP 200, database connected.
- [x] Correct public Dashboard verifier 07c85341-43d4-4e42-8954-7431649cb2bf: SERVER MANAGEMENT and Continue with Discord visible.
- [x] Merge and deploy Bot/API/Dashboard; PostgreSQL unchanged.
- [x] Update README marker, roadmap, issue state and agent handoff.
- [x] No role deletion, schema migration/data reset, paid AI/VM/automation or billing/infrastructure change.

## Part 788 — Dashboard single-member Discord role assignment and revocation (merged, deployed and verified)
- [x] Require roles.manage before opening the queueing database session.
- [x] Validate canonical ASCII member/role snowflakes, one action, printable reason and exact action-specific confirmation.
- [x] API queues only one role_action job with max_attempts=1; no direct Discord side effects.
- [x] Worker re-fetches actor/target/bot/roles and rechecks RBAC, Discord Manage Roles, role hierarchy and guild/member constraints.
- [x] Serialize same-guild role operations; revalidate state under lock; treat already-satisfied state as a no-op.
- [x] Add metadata-only audit events for actual assignment/revocation; uncertain external effects remain delivery_unknown and are not retried.
- [x] Dashboard exposes only single-member, single-role assignment/revocation with typed confirmation.
- [x] PR #403 CI and post-merge CI passed all 7 jobs; Python 3.11/3.12/3.13, PostgreSQL restore integration, Dashboard tests/build, security-quality and container builds passed.
- [x] Gemini read-only review found no actionable findings.
- [x] Railway Bot/API/public Dashboard verifiers passed; all four services online and PostgreSQL unchanged.
- [x] Update README, roadmap, issue state and agent handoff.
- [x] No role deletion, role permission/position mutation, bulk target, schema/data reset, paid AI/VM/automation, billing or unrelated infrastructure change.


## Part 789 — Dashboard live role picker (release pending)
- [x] Reuse guild-scoped `roles.manage` role catalog and filter out roles the bot cannot safely manage.
- [x] Load lazily and refresh on operations panel reopen/manual refresh; discard stale responses on guild switch.
- [x] Replace manual role ID entry with searchable native select showing role name/color/position; submit only selected ID to existing queue.
- [x] Isolate catalog empty/loading/error states from unrelated operations.
- [x] Frontend tests cover role catalog retrieval, name filtering, selected ID payload and catalog failure.
- [x] Add/confirm stale-guild response test; full CI and advisory review pass.
- [x] Merge and deploy Bot/API/Dashboard; PostgreSQL unchanged.
- [x] Bot/API/Dashboard Railway verifiers pass; all services online.
- [x] Update README, issue state and agent handoff.
- [x] No role deletion, role permission/position mutation, bulk targeting, schema/data reset, paid AI/VM/automation, billing or unrelated infrastructure change.
- [x] Add/confirm stale-guild response regression and empty/error/search/loading coverage.
- [x] PR #406 CI #53319501599 and post-merge CI #53319741303 passed 7/7; Python 3.11/3.12/3.13, PostgreSQL restore integration, Dashboard build, security-quality and container builds all passed.
- [x] Gemini advisory review found no actionable findings.
- [x] Bot verifier: 0 traceback/unhandled-exception matches over 60 seconds. API private /health/ready: HTTP 200, database connected (704 ms). Dashboard public browser verifier: SERVER MANAGEMENT and Continue with Discord visible.
- [x] All four Railway services online, zero warnings/failures/pending work; PostgreSQL unchanged.
- [x] Merge PR #406, close issue #405, update README, roadmap and agent handoff.
- [x] No role deletion, permission/position mutation, bulk assignment, schema/data reset, paid AI/VM/automation, billing or unrelated infrastructure change.
