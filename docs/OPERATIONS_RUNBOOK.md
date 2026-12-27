# Calypsa Operations Runbook

This runbook describes the implemented deployment topology and a conservative release procedure. It does not authorize infrastructure provisioning or production database changes.

## 1. Current service topology

- **Discord worker:** existing Railway service; start command is `python src/main.py` through the `Procfile`.
- **PostgreSQL:** shared persistence service.
- **Dashboard API:** separate container entrypoint (`Dockerfile.api`, `calypsa-api`); not part of the existing worker process.
- **Dashboard frontend:** separate Nginx container under `dashboard/Dockerfile`; proxies same-origin `/auth`, `/api` and `/health` requests to the private API.

Production currently runs four Railway services: the existing Discord worker, PostgreSQL, a private Dashboard API, and a public Dashboard frontend. The worker remains the only bot process and retains its pre-deploy command `alembic upgrade head`; Railway runs it before each worker deployment. The Python bot startup hook checks database connectivity, registers the command tree, and synchronizes Discord application commands only when the persisted definition hash changes. Do not create another bot worker or another migration runner. The API runs one replica on the private endpoint `calypsa-api.railway.internal:8000`; the frontend runs one replica and is exposed at `https://calypsa-dashboard-production.up.railway.app`. The frontend proxies same-origin `/auth`, `/api`, and `/health` routes to the private API. Both worker and API keep `DASHBOARD_TRUST_RAILWAY_X_REAL_IP=false` because the API receives private-network traffic from Nginx, not the public edge directly.

## 2. Required and optional configuration

### Discord worker

| Variable | Requirement | Purpose |
| --- | --- | --- |
| `DISCORD_TOKEN` | Required | Bot token; secret |
| `DATABASE_URL` | Required for persistence | PostgreSQL URL; use asyncpg-compatible URL |
| `COMMAND_PREFIX` | Optional; default `;` | Prefix command trigger |
| `LOG_LEVEL` | Optional; default `INFO` | Logging threshold |
| `DEV_GUILD_ID` | Optional | Guild-scoped slash-command sync for development |
| `COMMAND_SYNC_FORCE` | Optional; default `false` | Force application-command synchronization even when the persisted command definition hash is unchanged |
| `HEALTH_ALERT_OWNER_ID` | Optional | Discord user receiving configured health alerts |
| `DB_POOL_SIZE` | Optional; default `5` | SQLAlchemy pool size |
| `DB_MAX_OVERFLOW` | Optional; default `10` | Additional pool connections |
| `DB_POOL_TIMEOUT` | Optional; default `30` | Pool checkout timeout in seconds |

Audit outbox retention can be tuned with `AUDIT_OUTBOX_DELIVERED_RETENTION_DAYS` (30), `AUDIT_OUTBOX_FAILED_RETENTION_DAYS` (90), `AUDIT_OUTBOX_CLEANUP_INTERVAL_SECONDS` (3600), and `AUDIT_OUTBOX_CLEANUP_BATCH_SIZE` (500). The settings loader validates their ranges.

Application commands are synchronized only when their serialized definitions change; the successful hash is stored in PostgreSQL to avoid unnecessary Discord global-command PUT requests on documentation-only or operational restarts. Set `COMMAND_SYNC_FORCE=true` for a one-off forced synchronization, then return it to `false`. Without a database, synchronization runs on every startup.

The Discord application must have the privileged intents required by enabled features (members and message content). Grant only the bot permissions needed for its configured moderation, channel, role and community features.

Discord voice dependencies are installed explicitly because the published `discord.py[voice]` extra still constrains PyNaCl below 1.6:
- `discord.py>=2.7.1,<2.8` — DAVE-capable stable release line.
- `PyNaCl>=1.6.2,<1.7` — patched libsodium build.
- `davey>=0.1.7,<0.2.0` — newest 0.1.x line compatible with discord.py 2.7.1. Do not upgrade to davey 0.2.x until discord.py updates its DAVE transition handling; davey 0.2.0 changed commit/welcome key-transition semantics.

At worker startup, the runtime preflight logs package versions, PyNaCl/DAVE import readiness, Opus-library status and FFmpeg availability without logging secrets. An administrator with Calypsa `voice.test` permission (granted to the built-in Admin role; guild owners bypass RBAC) can join a standard voice channel and run `/voice-test` or `<prefix>voice-test`. The command verifies the bot's Connect/Speak permissions, refuses to interrupt an existing voice session, joins the caller's channel, plays a generated two-second Opus tone through FFmpeg, and disconnects in a `finally` cleanup path. The existing voice-state audit event captures join/leave activity.

A successful command verifies a real Discord voice handshake (including DAVE negotiation) and outbound Opus playback. Stage channels are intentionally excluded. If FFmpeg is unavailable, the command reports that explicitly; install an FFmpeg build with libopus support before retrying.

The Dashboard API imports `httpx` at runtime for Discord OAuth and member-verification requests; keep `httpx` in the main runtime dependency set (not only the development extra) so the production API image can start.

### Dashboard API

- `DATABASE_URL` — shared PostgreSQL database.
- `DISCORD_CLIENT_ID`, `DISCORD_CLIENT_SECRET` — OAuth application credentials.
- `DASHBOARD_OAUTH_REDIRECT_URI` — set to `https://calypsa-dashboard-production.up.railway.app/auth/discord/callback`; register this exact URL in the Discord Developer Portal.
- `DISCORD_CLIENT_SECRET` — required on the Calypsa API service before OAuth login can become ready. Prefer a Railway variable reference to the existing Worker secret (`${{Calypsa.DISCORD_CLIENT_SECRET}}`) when both services use the same Discord application; otherwise set the secret in the API service's Railway Variables. Never expose the value to the frontend, chat, logs or source control.
- `DASHBOARD_SESSION_SECRET` — high-entropy secret of at least 32 characters.
- `DISCORD_BOT_TOKEN` — private shared-variable reference to the existing bot token, required for member verification during RBAC role assignment.
- `PORT=8000` — container listener; Railway may provide this automatically.
- `DASHBOARD_TRUST_RAILWAY_X_REAL_IP` — optional boolean, default false; enable only when trusting the Railway public edge's overwritten X-Real-IP and all private-network callers in that Railway environment.

Keep the API private/internal. Never expose OAuth client secrets, bot tokens, session secrets or database URLs to the frontend. Keep the API at one replica while its bounded OAuth limiter is process-local. Leave DASHBOARD_TRUST_RAILWAY_X_REAL_IP false unless requests pass through Railway's public edge and all services with private-network access are trusted; private callers can bypass the edge's header sanitization. Even when enabled, duplicate or malformed X-Real-IP headers fall back to the ASGI peer address.

### Dashboard frontend

- Build from `dashboard/Dockerfile`, with service root `/dashboard`.
- Set `CALYPSA_API_UPSTREAM` to the private API URL, including the API port.
- Production public domain: `calypsa-dashboard-production.up.railway.app` (container port 8080).
- The API is private; frontend upstream is `http://calypsa-api.railway.internal:8000`.
- API and frontend healthchecks use `/health/ready`; the API is healthy and the frontend same-origin health proxy has passed.
- The API `DISCORD_CLIENT_SECRET` is linked to the existing Worker secret and the exact callback URI is registered. OAuth is not considered production-verified until `/health/auth-ready` returns HTTP 200 and a complete Discord login establishes a dashboard session.

## 3. Health and smoke checks

For the API service:
- `GET /health/live` must return HTTP 200 and `{"status":"ok"}`.
- `GET /health/ready` must return HTTP 200 only when PostgreSQL is reachable; otherwise it returns HTTP 503 with a generic state.
- `GET /health/auth-ready` must return HTTP 200 only when OAuth settings and the encrypted session store are usable; otherwise it returns HTTP 503 without disclosing secret values.
- Do not expose readiness details beyond their intended operational use.

For the Discord worker:
- Confirm the Railway deployment is successful and the process remains running.
- Confirm logs show a successful Discord login and expected guild connection.
- In Discord, use the staff-only prefix `<prefix>status` and slash `/status` to inspect gateway, database, scheduler, queue and process telemetry, including container memory-limit utilization when cgroup data is available.
- Confirm a representative read-only command works, then verify one low-risk operation in a test guild before production use.
- Verify both prefix and slash forms for any command family changed in the release.

A successful container build does not prove live Discord permissions, OAuth configuration, dashboard reachability or production database health.

## 4. Database migration procedure

**Production migrations are applied by the existing Railway Calypsa worker service's pre-deploy command: `alembic upgrade head`.** Railway runs this one command before the new worker starts. The Python bot startup hook itself does not run migrations, and the dashboard API does not run migrations.

For a release containing schema changes:

1. Review migration files and their `down_revision` chain. Confirm there is exactly one head.
2. Ensure every revision ID and `down_revision` fits Alembic's default 32-character `alembic_version.version_num` column; CI enforces this limit.
3. Confirm the latest production backup/snapshot is successful and its recovery path is understood.
4. Schedule a maintenance window if the migration may lock large tables or affect availability.
5. Confirm the existing Railway worker service still has exactly one pre-deploy command, `alembic upgrade head`. Do not add a second runner to the API or another service.
6. Deploy the intended commit and watch the pre-deploy logs. The deployment must not proceed to worker startup unless the migration command exits successfully.
7. Confirm the new worker starts, logs a successful database connection and Discord gateway login, and the Railway deployment reaches `SUCCESS`.
8. Record the migration revision, deployment commit, CI run and verification outcome without recording secrets.

Do not manually run `alembic upgrade head` while a Railway deployment may be running its pre-deploy command. If the pre-deploy command fails, inspect the migration error and fix the migration/code before retrying the deployment; do not launch a competing manual migration. Do not use `alembic downgrade` as an automatic rollback: a downgrade may be destructive or unsupported. Prefer application rollback only when the previous application version is compatible with the already-applied schema.

CI applies the complete migration chain against an ephemeral PostgreSQL 16 database, runs `alembic current` and `alembic check`, and executes restore integration tests. This verifies migration reproducibility in CI; Railway pre-deploy logs and deployment success verify the production migration step.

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
- Keep the API private and the frontend as the only public dashboard origin. The frontend Nginx layer renders its private API upstream through an explicit entrypoint before starting Nginx and applies a restrictive CSP, HSTS, frame denial, nosniff, referrer and permissions policies; its HTML entrypoint is no-store while fingerprinted assets are immutable. CI renders the Nginx template with a placeholder upstream, runs `nginx -t`, and checks that the proxy target, Nginx variables and security/cache headers survive substitution.
- For suspected moderation abuse or anti-nuke events, preserve audit evidence before changing permissions or restoring server structure.
- Record incident time, deployment commit, affected service and non-sensitive symptoms.

## 7. Explicitly gated actions

Provisioning new Railway services (which may incur cost), creating public domains, changing Discord OAuth redirects, rotating credentials, applying production migrations, changing PostgreSQL plans, and restoring production data require deliberate owner approval. They are not ordinary code-commit actions.


### Database connection-pool pressure

The worker status snapshot reports checked-out connections, active overflow,
configured pool capacity and utilization. Investigate sustained utilization at
or above 90% before increasing pool limits: inspect slow queries, leaked or
long-lived sessions, and worker concurrency first. Pool limits multiply across
processes, so do not raise them or add worker replicas without checking the
PostgreSQL connection budget. Missing pool telemetry is non-fatal and appears
as unavailable rather than being interpreted as zero usage.


### Timed role-based mutes

Configure one ordinary, unmanaged role per guild with `mute-role setup <role>`
(or `/mute-role setup`). Ensure that role has channel-specific overwrites
that deny Send Messages, Send Messages in Threads, Add Reactions and Speak as
appropriate for the server. Calypsa validates the role hierarchy and rejects
administrative/moderation permissions, but does not automatically edit every
channel overwrite. Apply a timed mute with `mute-role apply <member> <minutes>
<reason>`; durations are bounded from 1 minute to 30 days. Use
`mute-role remove <member> [reason]` for early removal. Every operation creates
a moderation case and audit record. Expiry is processed by the existing
single-worker temporary-role lifecycle loop; do not add another expiry worker.
If Discord rejects an add/remove operation, inspect the case and retained
expiry record before manually changing the member's role.


### Temporary-role expiry recovery

The expiry worker checks the local guild member cache first, then fetches an
uncached member from Discord before removing an expired role. A confirmed
member-not-found response means the member has left and the expiry record can
be retired. Other Discord API failures leave the record in PostgreSQL for a
later retry; inspect worker logs and bot Manage Roles/hierarchy if an expiry
remains overdue. The existing single worker owns this lifecycle.


### Temporary-role expiry telemetry

The staff-only status command reports overdue temporary-role records, the age
of the oldest overdue record and the existing expiry worker state. A stopped
worker or a backlog whose oldest record is at least two minutes overdue raises
a health warning. Check the worker logs, Discord Manage Roles permission and
role hierarchy before intervening manually; the durable records remain the
source of truth for retry.


If the configured role's permissions are later changed to include privileged
capabilities, Calypsa blocks new mute assignments. Manual unmute remains
available (subject to role hierarchy and Manage Roles) so an unsafe role can
still be removed immediately rather than waiting for its expiry.


When a configured mute role becomes privileged after setup, do not wait for
its expiry: use the authorized manual mute-role remove command or its slash
command equivalent to remove it. New role-mute assignments remain blocked
until the role's permissions are corrected and revalidated.


### Concurrent timed mute operations

Timed mute apply and manual unmute serialize per guild using the existing
moderation case-counter row lock before inspecting the temporary-role record.
If an operation is rejected after acquiring the lock, allow its database
session to roll back normally; do not manually edit case-counter rows.


### Timed mute expiry races

The expiry worker rechecks the due timestamp under a PostgreSQL row lock and
holds that lock through Discord role removal and record cleanup. Apply and
manual unmute lock the same assignment row, so an extension cannot be silently
removed by a stale expiry batch. Do not manually delete or edit temporary-role
records to resolve a race; inspect the moderation case and let the serialized
lifecycle complete.


### Temporary-role grant failure during concurrent extension

Temporary-role grants use an atomic upsert, and failed Discord role additions
remove only the exact expiry version created by that attempt. If another
moderator extends the same assignment concurrently, the newer expiry record
is retained. Do not manually delete the record after a failed command; inspect
the current expiry and moderation/audit history first.


### Temporary-role expiry backlog pagination

The existing worker scans due temporary-role records in keyset pages ordered by
(expiry timestamp, record ID), so a small set of records that cannot currently
be cleaned up does not starve later records. Each candidate is still checked
again under its database row lock immediately before Discord mutation. Do not
manually edit or delete stuck rows; investigate the guild availability,
member state, role hierarchy and Discord API failure while allowing later pages
to continue.


### Temporary-role expiry per-record failures

An unexpected failure while processing one expiry record is isolated to that
record. The worker logs its record ID, leaves the durable PostgreSQL row intact,
and continues with later records in the current page. Inspect repeated failures
using the worker logs and the existing temporary-role backlog status; correct
the underlying guild/member/role or database condition and let the next worker
cycle retry. Do not manually delete the expiry row or start a second worker.


### Graceful shutdown of role lifecycle workers

During a normal Calypsa shutdown, the temporary-role expiry and community
giveaway tasks are cancelled and awaited before the shared database engine is
disposed. If shutdown is interrupted, rely on the process supervisor to restart
the single existing bot service; do not start a second worker manually.


### Giveaway completion recovery

The existing community worker keeps expired giveaways pending until the original giveaway message is successfully updated and the completion timestamp is persisted. If Discord rejects the edit or the process restarts, the same stored winner list is reused on a later cycle. Check worker logs and the original giveaway message before intervening; do not reroll or create a second announcement manually. Reaction entrants are imported at expiry by the worker, while normal joins close at the deadline.


### Giveaway backlog monitoring

The existing community worker pages pending giveaway completions by expiry timestamp and giveaway ID. It advances past unavailable guilds/channels and per-giveaway Discord failures while retaining those records for the next cycle. Investigate repeated failures from logs, but do not delete pending giveaway records to unblock later work.


### Giveaway reroll recovery

A successful reroll reopens the existing durable announcement marker. The community worker updates the original giveaway message with the expanded winner history and retries that edit if Discord or the database is temporarily unavailable. The reroll command's existing result message remains in place; do not manually create additional winner records.


### Concurrent giveaway rerolls

The worker compares the winner list it rendered with the current persisted winner list before clearing the pending-announcement state. If a reroll overlaps an edit, the stale completion is rejected and the next cycle republishes the latest result. Do not clear the marker manually.


### Giveaway reroll audit trail

Successful rerolls create a giveaway_rerolled audit event with the actor, giveaway ID, prior winner list, newly selected winners and resulting history. When the guild has audit notifications enabled, delivery uses the existing durable audit outbox. Inspect audit history before manually reconciling a reroll.


### Duplicate ticket-open requests

The database now permits only one open ticket per guild/member pair. If two requests race, only one persists; the losing request removes its temporary Discord channel and receives an already-open response. A new ticket can be opened after the existing ticket has been closed.


### Concurrent ticket closure

The close operation locks and revalidates the open ticket record before persisting the transcript. If another close request has already completed, the later request exits without replacing the original transcript or closer. Successful closure is recorded in the audit log.


### Ticket opening audit trail

Successful ticket creation is recorded as ticket_opened with actor/opener, channel and ticket resource identifiers. The audit event stores the reason length only; the full user-provided reason remains in the ticket channel/topic and is not copied into audit metadata.


### Ticket configuration audit trail

Successful ticket setup changes are recorded as ticket_settings_configured with the administrator and category, staff-role and transcript-destination IDs. Review this event when investigating ticket visibility or archive-routing issues.


### Ticket transcript archival failures

Ticket closure is committed only after the transcript archive succeeds. If the configured destination is missing or Discord denies history/send access, the ticket stays open and the channel is not deleted. Restore the archive channel permissions and retry the normal ticket-close command. The worker checks for the stable ticket marker before sending again, avoiding duplicate transcripts after an interrupted database commit.


### Failed ticket channel deletion

If Discord rejects deletion after a ticket has been archived and closed, inspect the ticket_channel_delete_failed audit event and restore the bot's channel-management permission or remove the leftover channel manually. The ticket remains closed; do not reopen it solely because channel deletion failed.


### Complete ticket transcript attachments

Archived ticket transcripts are attached as UTF-8 text files named with the ticket ID. The message content retains the stable marker used for retry detection. If file upload fails, the ticket remains open and the channel is preserved until archival can be retried.


Ticket transcript retention uses PostgreSQL TEXT and stores the full captured transcript without the previous 50,000-character cap. The history scan remains bounded to 200 messages. Migration 0035 widens the existing transcript column while preserving current records.


Ticket transcript attachments and embeds are represented by filename/size/URL metadata and serialized embed payloads. Attachment binaries are not copied into the transcript file; their Discord CDN URLs are retained as references and may follow Discord link availability/retention behavior.


The ticket transcript scan is bounded to the latest 200 Discord messages and reverses the newest-first API result before rendering, keeping the retained window chronological. Older messages beyond that window are not included.


### Giveaway winner notification retries

The community worker sends a winner notification with user-only mentions and records a stable giveaway-result marker. Before retrying, it checks recent channel history for that marker; if the notification already exists, it reuses it and only retries the durable database completion. Winner snapshots remain fenced against concurrent rerolls.


If ticket creation fails after the Discord channel is created, Calypsa attempts to delete the temporary channel. If Discord rejects deletion, inspect the durable `ticket_channel_cleanup_failed` audit event (including channel ID, failure category and cleanup reason), then remove the orphan channel manually after confirming it is not the active ticket channel for another member.


### Giveaway notification marker integrity

The worker trusts a giveaway result marker only in a message authored by the current Calypsa bot user. Ignore user-authored messages that imitate the marker; they do not count as successful delivery and cannot suppress a real notification.


### Ticket transcript marker integrity

The archive retry path trusts a ticket transcript marker only in a message authored by the current Calypsa bot user. User-authored messages that imitate the marker do not count as successful archival; the worker/close command will still deliver the transcript.


Giveaway result markers contain a short fingerprint of the winner snapshot and count as delivered only when authored by Calypsa. A reroll with changed winners receives a new marker and notification; retries of the same winner snapshot do not duplicate the message.


### Large transcript persistence verification

The ticket service stores the full captured transcript in the TEXT column without a fixed application-level truncation. A regression test verifies exact persistence beyond the former 400,000-character cap; the Discord history scan remains bounded to 200 messages.


If a giveaway channel is not present in the guild or bot cache, the existing worker attempts a direct Discord channel fetch before deciding the channel is unavailable. Persistent permission/not-found failures remain logged and the giveaway record stays pending for a later retry.


A transient Discord channel-fetch failure is isolated to that giveaway record. The worker continues through the current due page; inspect logs by giveaway ID and allow the next cycle to retry the retained record. Do not create a second worker.


### Stale audit outbox worker recovery

Audit outbox finalization must match the row's current processing attempt number and its unfinished attempt record. If a lease expires and another worker reclaims the row, the old worker's completion is rejected; inspect the latest attempt record rather than trusting a stale worker log.


Calypsa uses `autoflush=False` for database sessions. The audit outbox worker explicitly flushes stale lease recovery before claiming a pending row; if a lease remains stuck, inspect `claimed_at`, row status and attempt history before changing data manually.


Migration 0036 extends `ix_community_giveaways_announcement_due` to `(announcement_sent_at, ends_at, id)` so the existing due-announcement keyset query can filter and order using the same composite index. The migration changes only the index and preserves giveaway records.


Migration 0037 extends `ix_audit_outbox_status_available` to `(status, available_at, id)` to match the durable audit worker claim filter and ordering. It changes only the index; outbox records and attempt history are preserved.



### Audit outbox stale-lease recovery index

Migration 0038 adds `ix_audit_outbox_status_claimed` on `(status, claimed_at)` for the worker's expired-processing-lease scan. The ready-row claim query continues to use the separate `(status, available_at, id)` index. The migration changes indexes only and preserves outbox and attempt records.



### Deterministic audit lease recovery batches

Expired audit outbox leases are recovered in stable `(claimed_at, id)` order, 100 rows per claim cycle. This prevents large stale backlogs from relying on an unspecified database row order. The matching index is `(status, claimed_at, id)`; ready-row delivery still uses `(status, available_at, id)`.



### Audit history retention query index

Migration 0040 adds `ix_audit_log_entries_guild_created` on `(guild_id, created_at, id)` to support the retention worker's per-guild oldest-first bounded scan. The existing resource-correlation index is preserved; this migration adds an index only and does not delete or rewrite audit history.



### Audit outbox retention indexes

Migration 0041 adds separate composite indexes for the delivered and failed retention scans: `(status, delivered_at, id)` and `(status, created_at, id)`. These match each worker filter and oldest-first batch order. The indexes do not change retention windows, active-delivery protection or durable outbox contents.



### Audit history active-delivery guard index

Migration 0042 adds `ix_audit_outbox_entry_status` on `(audit_log_entry_id, status)` for the history-retention worker's correlated check that prevents deletion of events with pending or processing notifications. The existing foreign-key index and all delivery/retention indexes remain intact; no audit data is changed.



### Guild-scoped audit notification statistics index

Migration 0043 adds `ix_audit_outbox_guild_status_created` on `(guild_id, status, created_at)`. It supports the guild-filtered status aggregation and oldest-pending-age query used by notification reliability diagnostics. Existing guild-created, delivery and retention indexes remain unchanged.



### Guild-scoped processing-age diagnostics index

Migration 0044 adds `ix_audit_outbox_guild_status_claimed` on `(guild_id, status, claimed_at)` for the minimum claimed-at lookup used by stalled-processing diagnostics. It is separate from the pending-age index and does not change alert thresholds or lease recovery behavior.



### Guild-scoped audit failure-category diagnostics index

Migration 0045 adds `ix_audit_outbox_guild_status_failure` on `(guild_id, status, last_failure_category)` for the failed-notification category breakdown. It complements the guild/status/age indexes without changing diagnostic limits, category normalization or alert thresholds.



### Audit attempt completion-fence index

Migration 0046 adds `ix_audit_attempt_outbox_number_finished` on `(outbox_id, attempt_number, finished_at)` for the worker's exact unfinished-attempt lookup during completion fencing. This does not change lease ownership rules or attempt outcomes; existing attempt history is preserved.



### Stale audit attempt recovery index

Migration 0047 adds `ix_audit_attempt_outbox_finished_id` on `(outbox_id, finished_at, id)` for locating the latest unfinished attempt while recovering an expired outbox lease. The attempt-number completion-fence index remains separate; both migrations preserve attempt history and do not alter lease semantics.



### Audit attempt outcome statistics index

Migration 0048 adds `ix_audit_attempt_outbox_outcome` on `(outbox_id, outcome)` for the guild-scoped notification-statistics join and attempt-outcome aggregation. The existing `(outcome, started_at)` index remains available for outcome/time reporting; no attempt records are changed.



### Stable failed-notification listing index

Migration 0049 extends `ix_audit_outbox_guild_status_created` to `(guild_id, status, created_at, id)`. This matches the guild-scoped failed-notification listing's descending `(created_at, id)` order and retains the leading columns used by status aggregation and pending-age diagnostics. The migration changes only the index and preserves all outbox rows.



### Audit attempt diagnostic-history index

Migration 0050 adds `ix_audit_attempt_outbox_id` on `(outbox_id, id)`. It supports the latest-attempt lookup used during stale-lease recovery and the bounded 20-row descending history returned by notification diagnostics. Existing outcome, finish-time, and attempt-number indexes remain unchanged; this is an index-only migration and does not modify attempt records.



### Stable resource audit history index

Migration 0051 extends `ix_audit_log_entries_guild_resource_created` to `(guild_id, resource_type, resource_id, created_at, id)`. This matches `recent_for_resource()` filtering and its deterministic descending `(created_at, id)` ordering. The leading guild/resource columns remain unchanged; only the index is replaced and audit history rows are preserved.



### Moderation-case audit history index

Migration 0052 adds `ix_audit_log_entries_case_created` on `(moderation_case_id, created_at, id)`. It supports `recent_for_case()` when joining a moderation case to its audit history and returning the latest entries in deterministic timestamp/ID order. The existing single-column foreign-key index and other audit indexes remain available; the migration adds an index only and preserves audit records.



### Audit history ordering verification

The audit-history test suite includes same-timestamp case and resource records and verifies descending ID tie-breaking plus bounded result limits. This guards the ordering contract that the `ix_audit_log_entries_case_created` and `ix_audit_log_entries_guild_resource_created` indexes are designed to support.



### Remove redundant moderation-case audit index

Migration 0053 removes the standalone `ix_audit_log_entries_moderation_case_id` index. The `(moderation_case_id, created_at, id)` composite index added in migration 0052 has the same leading key and continues to support case-ID lookups, the moderation-case audit join, and ordered history retrieval. Downgrade recreates the standalone index before the composite index is removed by the preceding migration.


The legacy moderation-model metadata regression also asserts that the composite case-history index replaces (rather than coexists with) the standalone foreign-key index, preventing accidental reintroduction of duplicate write overhead.



### Remove redundant audit foreign-key and guild indexes

Migration 0054 drops the standalone `ix_audit_log_entries_guild_id` and `ix_audit_notification_outbox_audit_log_entry_id` indexes. The existing `(guild_id, created_at, id)`, `(guild_id, resource_type, resource_id, created_at, id)`, and `(audit_log_entry_id, status)` indexes all retain the corresponding leading-column lookup paths. The migration changes indexes only; downgrade recreates both standalone indexes.


The `AuditLogEntry.guild_id` model declaration no longer requests an implicit standalone index; guild-only lookups remain covered by the leading `guild_id` column of both retained audit composites. This keeps ORM metadata aligned with migration 0054.


Compatibility note: the guild-role lookup index remains unchanged. The index cleanup is limited to `AuditLogEntry.guild_id`; PostgreSQL migration autogenerate checks guard against removing unrelated model indexes.



### Remove standalone audit timestamp index

Migration 0055 drops `ix_audit_log_entries_created_at`. Audit retention, guild history and CSV export all constrain `guild_id` together with `created_at`, and use the retained `(guild_id, created_at, id)` index for filtering and stable ordering. Downgrade recreates the standalone timestamp index. No audit rows are modified.



### Dashboard audit event keyset index

Migration 0056 adds `ix_audit_log_entries_guild_id_order` on `(guild_id, id)`. The dashboard audit listing filters by guild, optionally applies `id < before_id`, and orders by `id DESC`; this index replaces the standalone guild lookup index's role in that path without reintroducing a duplicate single-column index. The guild/time index remains responsible for retention, history and CSV date-range paths.



### Event-type-filtered dashboard audit index

Migration 0057 replaces `ix_audit_log_entries_event_type` with `ix_audit_log_entries_guild_event_type_id` on `(guild_id, event_type, id)`. The only production event-type filter is in the guild-scoped dashboard audit listing, which orders by descending ID and supports a before-ID cursor. The new composite covers that query and avoids retaining an event-type-only index; downgrade restores the prior index.



### Filtered audit keyset pagination verification

The dashboard API tests cover a two-page audit listing with event type, actor, target and date filters all active. The first page returns the newest matching event and the `before_id` continuation returns the next matching event only, guarding the `(guild_id, event_type, id)` index/query contract.



### Actor- and target-filtered audit listing indexes

Migration 0058 adds `(guild_id, actor_id, id)` and `(guild_id, target_id, id)` indexes. The dashboard audit endpoint accepts actor and target filters independently and orders/paginates by descending ID; separate composites support either selective filter while retaining guild scoping and cursor order. Existing guild/time, guild/event-type and unfiltered cursor indexes remain unchanged.



### Independent actor and target audit filter verification

The dashboard API regression suite verifies actor-only and target-only queries independently, including the next `before_id` page for each. This protects the separate `(guild_id, actor_id, id)` and `(guild_id, target_id, id)` query paths rather than only testing when both filters are supplied together.


### Audit actor and target snowflake validation

The dashboard audit JSON listing and CSV export share one filter-validation path. Actor and target IDs must be decimal Discord snowflakes within the signed 64-bit range; zero, non-numeric input, values above `2147483647`, and strings longer than 19 digits are rejected with HTTP 422. Regression coverage exercises invalid actor and target values through both endpoints so export cannot silently diverge from the interactive listing. No schema or migration change is required.


### Audit keyset cursor and page-size bounds

The dashboard audit history accepts `before_id` only from 1 through `2147483647`, matching the PostgreSQL INTEGER primary-key range. This upper bound prevents an oversized cursor from reaching the database and causing a driver-level integer overflow. Page size remains constrained to 1–100. Regression tests cover zero, negative and over-BIGINT cursors plus page sizes outside the supported range; FastAPI returns HTTP 422 for each invalid request.


The BIGINT cursor ceiling applies specifically to the dashboard audit-history endpoint. The moderation-case listing retains its existing cursor contract; keep the route-specific constraints separate when changing dashboard pagination.


### Moderation-case keyset cursor bounds

The moderation-case history endpoint applies the same PostgreSQL BIGINT cursor ceiling as audit history: `before_id` must be between 1 and `2147483647`. This prevents oversized cursor values from reaching PostgreSQL while preserving valid maximum-range IDs. Regression coverage verifies the maximum value is accepted and the next integer is rejected with HTTP 422.


### Combined actor-and-target audit filter index

Migration 0059 adds `ix_audit_log_entries_guild_actor_target_id` on `(guild_id, actor_id, target_id, id)`. It supports the dashboard audit request when actor and target are both supplied: guild, actor and target are equality predicates, followed by the descending-ID keyset cursor. The independent actor-only and target-only composites remain unchanged because their shorter prefixes preserve efficient single-filter ordering. Downgrade drops only the new index; no audit rows or API response fields change.


### Combined actor-and-target audit pagination regression

The dashboard API test now exercises actor-plus-target filtering without event-type or date filters, then follows the `before_id` cursor. It asserts that the first page contains the newest row matching both IDs and the next page contains the next row matching both IDs, excluding records that match only the actor or only the target. This directly protects the combined-filter query path supported by migration 0059.


### Audit CSV export filter parity

CSV export delegates to the same guild-scoped audit filter path as the JSON listing. Regression coverage now checks actor-only, target-only, and combined actor-plus-target exports separately. The fixtures deliberately include rows matching only one side of the combined filter, and assertions ensure those rows appear in the appropriate independent export but never in the combined export.


### Audit CSV export truncation boundary

The export endpoint returns at most 5,000 data rows and queries one additional row to detect truncation. Regression coverage verifies exactly 5,000 matches produce 5,000 data rows without `X-Export-Truncated`, while 5,001 matches produce the same bounded row count and set `X-Export-Truncated: true`. This protects the off-by-one boundary without changing the export cap.


### Audit CSV export redaction and permission parity

CSV export delegates to the same audit-history handler as JSON, so it must retain guild scoping, the `logs.view` permission gate, and recursive sensitive-detail redaction. Regression coverage exports nested access-token, secret, session, authorization, API-key and refresh-token fields and asserts none of their raw values appear in CSV. It also verifies a guild member without `logs.view` receives HTTP 403 from the export endpoint.


### End-to-end CSV formula neutralization

The audit CSV export integration fixture includes an event type beginning with `=`. The exported CSV must contain the apostrophe-prefixed safe cell and must not contain a new row beginning with the raw formula marker. The existing helper-level tests continue to cover all supported dangerous prefixes; this route-level check guards against accidentally omitting `_safe_csv_cell` from a future export column.


### Audit CSV export date-boundary verification

The CSV export applies the same inclusive `from` and `to` timestamps as the JSON listing. Regression coverage sets both to the exact event timestamp, verifies that boundary event is included, and verifies a later event is excluded. Timestamps are supplied as explicit UTC ISO-8601 values to avoid local-time ambiguity.


### Audit CSV export timezone-offset equivalence

In addition to UTC boundary coverage, the API regression suite supplies an equivalent `+02:00` ISO-8601 range (URL-encoded as `%2B02:00`). It must return the same exact-boundary event as the UTC range. This verifies offset-aware datetime parsing compares instants rather than wall-clock strings.


### Invalid audit export date-range handling

The CSV export endpoint shares date-range validation with the JSON audit listing. A request whose `from` timestamp is later than `to` must return HTTP 422 for both routes; export must not silently drop one bound or return a partial file.


### JSON and CSV audit date-filter parity

For an exact UTC date range, the API regression test compares the JSON listing's event IDs with the IDs parsed from the CSV data rows. The two sets must match exactly, protecting against future divergence between the listing and export query paths.


### Stable audit CSV export ordering

The combined actor-target export regression uses two matching events with the same `created_at` timestamp and asserts CSV rows are ordered by descending event ID. This protects deterministic ordering and keeps exported history aligned with the API's ID-based keyset cursor.


### Audit CSV schema compatibility

The audit CSV header is a compatibility contract for downstream spreadsheet and ingestion workflows. Its exact ordered columns are `id,created_at,event_type,actor_id,target_id,details`; regression coverage asserts the header string so accidental renames or reordering are caught before release.


### Audit CSV line-ending compatibility

The export writer uses CRLF (`\r\n`) record terminators. Regression coverage verifies the response contains CRLF separators and no bare LF separators, protecting compatibility with common spreadsheet and CSV import tools.


### Combined audit index PostgreSQL plan check

The PostgreSQL integration suite checks that migration 0059 created `ix_audit_log_entries_guild_actor_target_id` in the database catalog. It then disables sequential and bitmap scans within a read-only transaction and runs EXPLAIN for the guild/actor/target equality filters plus descending-ID cursor. The plan must name the combined index, proving the production query shape can use the intended access path. SQLite fallback runs skip this PostgreSQL-specific check.


### Independent audit filter PostgreSQL plan checks

The PostgreSQL integration plan test covers all three selective audit keyset paths: combined actor+target, actor-only and target-only. For each query it verifies the corresponding index exists in the catalog, disables sequential/bitmap scans locally, and asserts EXPLAIN selects that exact composite index. This ensures the combined index did not replace or regress the independent filter paths.


### Unfiltered and event-type audit PostgreSQL plan checks

The PostgreSQL EXPLAIN suite additionally covers the unfiltered guild cursor through `ix_audit_log_entries_guild_id_order` and the event-type cursor through `ix_audit_log_entries_guild_event_type_id`. Together with the actor-only, target-only and combined actor-target plans, these checks cover every selective keyset filter shape currently exposed by the dashboard audit listing.


### Dashboard API cache-control policy

Every `/api/v1/` response receives `Cache-Control: no-store` and `Pragma: no-cache` after route handling. This applies to successful JSON responses, CSV attachments and authorization/validation errors, so session-bound dashboard data is not retained by browser or intermediary caches. The middleware intentionally does not change caching behavior for static assets or non-API health/documentation routes.


### Dashboard API defensive response headers

Every `/api/v1/` response also sets `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`, and `X-Frame-Options: DENY`. The policy applies to JSON, CSV and error responses; static assets and non-API routes retain their existing headers.


### Security headers on dashboard API error responses

Regression coverage verifies the cache and defensive headers are present not only on successful JSON/CSV responses, but also on HTTP 403, 422 and 401 responses. This prevents error paths from bypassing the no-store policy or returning a weaker response-header set.


### OAuth response cache and security headers

The same `Cache-Control: no-store`, `Pragma: no-cache`, `X-Content-Type-Options`, `Referrer-Policy` and `X-Frame-Options` policy applies to `/auth/` OAuth login, callback and logout responses as well as `/api/v1/`. This protects transient OAuth state and session-cookie transitions from browser/intermediary caching. Tests assert the headers on both login redirects and callback redirects.


### OAuth logout response header verification

The OAuth security-header regression also covers the logout endpoint's HTTP 204 response, including no-store, no-cache, nosniff, no-referrer and frame-denial headers. This ensures cookie/session teardown responses receive the same protection as login and callback redirects.


### OAuth error-response header verification

OAuth state-mismatch redirects and authentication-not-configured HTTP 503 responses must carry the same no-store and defensive security headers as successful login/callback/logout responses. This keeps error and misconfiguration paths from exposing state-bearing redirects or weakening the response policy.


### Public health-route header scope

The cache/security middleware intentionally covers `/api/v1/` and `/auth/`, not `/health/live` or `/health/ready`. Regression coverage verifies the public liveness/readiness endpoints remain outside the private-response header policy while retaining their existing status and response bodies.


### Private response middleware path boundaries

The middleware matches `/api/v1` and `/auth` as exact paths or as slash-delimited descendants. Exact-prefix 404 responses retain the no-store policy, while unrelated paths such as `/api/v10` and `/author` are not accidentally included by a loose string-prefix match.


### Lookalike route exclusion regression

The middleware regression exercises `/api/v10` and `/author` as unrelated 404 paths and asserts none of the private-response cache/security headers are added. This guards against accidental widening of the exact-prefix/slash-boundary policy.


### Complete public health-route header exclusion

The liveness and readiness regression asserts the absence of all five private-response headers (`Cache-Control`, `Pragma`, `X-Content-Type-Options`, `Referrer-Policy`, and `X-Frame-Options`) on both public health endpoints, while retaining their existing status and JSON bodies.


### Exact-prefix complete security-header contract

Requests to the exact `/api/v1` and `/auth` prefixes return their existing 404 responses with all five private-response headers: no-store, no-cache, nosniff, no-referrer, and frame denial. This complements descendant-route and lookalike-path tests.


### Sibling-prefix exclusion cases

In addition to `/api/v10` and `/author`, regression coverage checks `/api/v1x` and `/authentic`. All four are unrelated 404 paths and must omit every private cache/security header.


### Nested private-route 404 header behavior

Unknown descendants under `/api/v1/` and `/auth/` must return 404 while retaining all five private-response headers. This ensures the policy is applied to route errors as well as successful endpoints and exact-prefix errors.


### Complete security headers on permission-denied exports

A guild-scoped audit CSV export denied with HTTP 403 must retain all five private-response headers: no-store, no-cache, nosniff, no-referrer, and frame denial. This prevents authorization failures from weakening the API response policy.


### Complete security headers on validation errors

Invalid audit query parameters that return HTTP 422 must retain all five private-response headers. The regression checks no-store, no-cache, nosniff, no-referrer and frame denial together, rather than checking only a subset.


### Dashboard OAuth session safeguards

The OAuth PKCE verifier is held only in a separate signed HttpOnly cookie and is never included in the browser-visible authorization URL state. The state and verifier cookies are both short-lived and cleared on callback completion or failure. If Discord denies consent or omits the authorization code, the callback validates state, clears both temporary cookies and redirects with a generic error without reflecting provider-supplied text. The dashboard frontend displays an accessible generic message for each known OAuth callback error code and ignores unknown values. The dashboard session store hashes opaque browser session IDs and encrypts OAuth credentials. PostgreSQL row locks serialize refresh-token rotation and concurrent logout/revocation across API workers. Revocation immediately overwrites the encrypted access and refresh tokens; bounded cleanup later removes revoked metadata. Malformed/expired cookies are treated as unauthenticated, session database outages return HTTP 503, and logout remains available even if OAuth client configuration is unavailable. Keep these guarantees covered by the SQLite session tests and PostgreSQL cross-worker integration tests. If Discord returns OAuth invalid_grant during refresh, revoke and erase the unusable session and return HTTP 401 so the user can authenticate again instead of receiving a persistent HTTP 502. RBAC role and AutoMod rule path IDs are rejected above PostgreSQL INTEGER range before database access. Audit and moderation CSV exports neutralize spreadsheet formulas even when dangerous prefixes are preceded by whitespace, control characters or invisible Unicode. Unicode compatibility forms are normalized for detection, and lone surrogates are replaced before UTF-8 serialization. Audit detail redaction also masks signatures, CSRF values, OTP/MFA codes and one-time verification codes.


Dashboard security: keep the frontend and API same-origin through the Nginx reverse proxy. The API rejects cross-origin Origin values and cross-site Fetch Metadata on mutation routes and logout. Do not add wildcard or permissive credentialed CORS configuration; if a custom frontend domain is introduced, configure the API and reverse proxy so browser requests still use one exact origin and validate it in staging before production.
 The mutation guard also rejects malformed Host/port values, duplicate Host headers, duplicate Origin headers and duplicate Sec-Fetch-Site values; retain this behavior when changing reverse-proxy Host forwarding. Keep DASHBOARD_OAUTH_REDIRECT_URI on the same public origin as the frontend: the dashboard mutation guard uses that configured origin when the API is behind the private HTTP reverse-proxy hop, rather than trusting arbitrary forwarded-protocol headers. Keep Nginx forwarding the original Host authority with $http_host on /api and /auth. The API compares that authority to the configured OAuth public origin, including non-default ports, and rejects sibling-host requests even when they are same-site. Nginx forwards the incoming X-Real-IP value to the private API. Enable DASHBOARD_TRUST_RAILWAY_X_REAL_IP only on the dedicated Dashboard API after confirming that public requests pass through Railway's sanitizing edge and every private caller is trusted. Keep it false on the existing worker.
Dashboard authentication requests containing duplicate session, OAuth-state or PKCE-verifier cookie names are rejected with HTTP 400. Investigate browser extensions, reverse proxies or clients that duplicate these cookie fields; do not work around the guard by selecting the first or last credential.

Requests with oversized dashboard credentials are rejected with HTTP 400: session and OAuth-state values are limited to 128 characters; signed PKCE-verifier values are limited to 1,024. Do not increase these limits without checking the token formats emitted by the OAuth flow and updating the boundary tests.

OAuth callback requests with repeated `code`, `state` or `error` query parameters are treated as invalid state. The callback clears the temporary state and PKCE cookies and does not contact Discord's token endpoint. Do not configure an intermediary to merge or rewrite duplicate callback query parameters.

The Discord OAuth callback allows `code` up to 2,048 characters and `state`/`error` up to 128 characters each. Oversized or duplicated values are treated as invalid state before any token exchange. Check upstream URL rewriting if valid Discord callbacks unexpectedly exceed these bounds.

The dashboard session store rejects identifiers shorter than 32 or longer than 128 characters before database access. Keep the HTTP cookie cap and storage-layer cap aligned when changing the generated session token format.

Dashboard API traffic is limited to 120 requests per client IP per minute, in addition to the stricter OAuth login/callback buckets. HTTP 429 responses include `Retry-After`. The limiter is process-local (not distributed across multiple API replicas); retain a single API replica or introduce shared storage before horizontally scaling the dashboard API.

Logout requests are limited to 10 per client IP per minute and use a separate bucket from dashboard API and OAuth login/callback requests. Repeated HTTP 429 responses on logout should be investigated alongside client retry loops or browser automation rather than by disabling the limiter.

The dashboard API and Nginx frontend enforce a 64 KiB maximum request body for /api/v1 and /auth. HTTP 400 indicates duplicate, malformed or mismatched Content-Length metadata; HTTP 413 indicates the declared or streamed body exceeds the limit. Keep the API and Nginx limits synchronized when adjusting this boundary. Current endpoints send small JSON payloads and do not support file uploads.

Dashboard query strings are limited to 4 KiB in the API (HTTP 414 when exceeded). Nginx explicitly configures 8 KiB large client header buffers, so very long request lines or individual headers may be rejected at the frontend before the API. Keep these outer and inner limits coordinated when changing endpoint query requirements.

Dashboard API requests are limited to 64 header fields and 16 KiB aggregate header bytes; violations return HTTP 431. Nginx uses 8 KiB client header buffers and allows up to four large buffers, but the application-level aggregate ceiling is intentionally stricter for private API routes. Watch for 431 spikes after adding authentication cookies or custom frontend headers.

Dashboard API requests must not contain duplicate Content-Type or Content-Encoding fields. Compressed request bodies are unsupported (identity only); HTTP 415 indicates a non-identity Content-Encoding. HTTP 400 with an invalid-framing detail indicates duplicate Transfer-Encoding metadata or simultaneous Transfer-Encoding and Content-Length. These guards protect against intermediary/parser disagreement; do not work around them by merging headers.

Slow dashboard uploads are bounded at two layers: the API drains each private-route body within a 30-second total deadline (HTTP 408 when exceeded), while Nginx rejects clients that pause longer than 15 seconds between body reads and limits header receipt to 10 seconds. Investigate recurring 408/timeout logs as slow-client or network issues; do not raise these limits without a demonstrated upload requirement.

Dashboard API query parameters are scalar and must not be repeated. The ASGI boundary rejects duplicate names after percent decoding (so encoded aliases cannot bypass the check), malformed UTF-8 and more than 64 query fields with HTTP 400. If a future endpoint needs array-valued query parameters, explicitly redesign this guard and document that endpoint rather than silently allowing duplicate names.

The dashboard API rejects private-route raw paths longer than 2 KiB with HTTP 414. Percent-encoded octets count at their raw length, preventing encoded path forms from bypassing the limit. The query string has its own 4 KiB bound; when investigating 414 responses, distinguish the two components of the request target.

A request with multiple Host fields is invalid and now returns HTTP 400 across all private dashboard methods, not only mutations. For HTTP 400 `Ambiguous Host header.`, inspect reverse-proxy configuration for duplicate Host forwarding; do not resolve the ambiguity by picking a first or last value.

Private dashboard requests with malformed Host values return HTTP 400 `Invalid Host header.`. Check reverse-proxy Host forwarding for malformed ports, userinfo, appended paths or whitespace. Duplicate Host fields return `Ambiguous Host header.`. Never pass raw client-controlled Host text into redirects or choose among multiple values.

HTTP 400 `Invalid request header.` indicates malformed raw ASGI header syntax: empty/non-token field names or control bytes in values (other than HTAB). Check any private proxy or custom middleware that constructs headers; do not fold additional header lines into a value.

Dashboard API clients sending request bodies must declare JSON (`application/json` or an `application/*+json` type) with UTF-8 encoding. HTTP 415 indicates missing/non-JSON Content-Type or unsupported charset; HTTP 400 `Invalid request content metadata.` indicates malformed/repeated charset parameters. Bodyless endpoints remain valid without Content-Type. Check frontend fetch wrappers and custom integrations before changing this contract.

OAuth configuration failures now include non-canonical redirect URIs: the path must be exactly `/auth/discord/callback`, with no query/fragment, userinfo, invalid/zero/out-of-range port, percent-encoded authority or backslash. Production must use HTTPS; local HTTP is permitted only for exact localhost or 127.0.0.1. Correct the environment value rather than loosening validation.

Remove empty trailing `?` or `#` delimiters from `DASHBOARD_OAUTH_REDIRECT_URI`; even an empty query/fragment marker is non-canonical and disables OAuth at startup/request validation.

Do not include leading or trailing spaces around `DASHBOARD_OAUTH_REDIRECT_URI`. The API rejects padded values instead of trimming them, so correct the environment variable itself and keep it byte-for-byte canonical.

Set `DASHBOARD_OAUTH_REDIRECT_URI` without leading or trailing whitespace. Calypsa validates the raw configured value rather than trimming it; padded values fail OAuth setup with HTTP 503 and must be corrected at the environment-variable source.

Dashboard JSON bodies must use a syntactically valid `application/json` or `application/*+json` Content-Type. The only optional parameter is a single UTF-8 charset (quoted or unquoted). Malformed quotes, extra parameters and malformed media types return HTTP 400; valid but unsupported type/charset values return HTTP 415. Avoid clients that append arbitrary Content-Type parameters.

The API parser accepts only HTTP optional whitespace (space and horizontal tab) around Content-Type parameters. Unexpected whitespace characters should be corrected in the calling client, not normalized by a proxy.

`DASHBOARD_OAUTH_REDIRECT_URI` must use a valid IP literal or canonical DNS hostname. DNS labels must be 1–63 ASCII alphanumeric/hyphen characters, with no leading/trailing hyphen or empty labels; total hostname length must be at most 253 characters. Trailing-dot FQDN forms, numeric final labels and malformed IPv4-like hosts are rejected. Correct the environment variable rather than relying on URL parser normalization.

A malformed or non-canonical `DASHBOARD_OAUTH_REDIRECT_URI` also blocks cookie-authenticated dashboard mutations with HTTP 403. Correct the raw environment value; the Origin guard intentionally does not fall back to parser-normalized or request-derived origins when a configured callback URI is invalid.

Dashboard API callers must use the literal canonical route path. HTTP 400 with `Non-canonical request path.` indicates percent-encoded path characters, backslashes, duplicate slashes, dot segments or trailing slashes. Do not rely on Nginx or a client library to normalize these path forms; update the caller to send the documented exact path.

When Transfer-Encoding is present on a private dashboard request, it must be exactly `chunked` over HTTP/1.1. HTTP 400 with an invalid-framing detail indicates unsupported/stacked codings, a conflicting Content-Length or repeated Transfer-Encoding fields. HTTP/2 traffic should not send Transfer-Encoding.

Dashboard `Host` headers are checked for canonical DNS/IP syntax as well as authority/port framing. Requests using empty labels, leading/trailing hyphens, labels over 63 characters, trailing-dot names, numeric final labels or malformed IPv4-like values return HTTP 400. Correct the client Host header rather than normalizing it in an intermediary.

A single-label Host such as an internal service alias is accepted when it is syntactically valid; this does not relax OAuth callback URI rules, which require a public-style DNS name or IP literal (with exact localhost development support). Invalid label characters, lengths or boundaries remain rejected.

Dashboard API requests must include exactly one valid Host header. HTTP 400 with `Host header is required.` indicates the ingress or client omitted Host; HTTP 400 with an ambiguous/invalid Host detail indicates duplicate or malformed authority metadata. Confirm the reverse proxy forwards the original Host as one field.

HTTP 400 with `Invalid query string.` can indicate a truncated or malformed percent escape in an API query. Ensure clients encode literal percent signs as `%25` and encode non-ASCII query values as valid UTF-8 percent sequences.

HTTP 400 with `Invalid query string.` may indicate empty query parameter names or decoded control characters, in addition to malformed percent escapes and invalid UTF-8. Correct the client query encoding; do not strip or rewrite control characters in an intermediary.

OAuth and dashboard API query strings share the same strict percent/UTF-8/control parser. HTTP 400 on `/auth` may indicate malformed encoding, empty names or duplicate non-security parameters. Repeated OAuth `code`, `state` or `error` values intentionally receive the generic invalid-state redirect instead, and the callback clears the temporary cookies.

A HTTP 400 response stating that a request body is not allowed for the method indicates a non-empty GET, HEAD or OPTIONS request to a private dashboard route. Check browser clients and intermediaries for accidental body attachment; do not loosen this guard to accommodate malformed read requests.

The dashboard test environment requires Node.js 22.22.2+, 24.15+, or 26+ and uses jsdom 31.3+ so its parse5 dependency includes the upstream fix for GHSA-wp8c-jm64-5g84. Do not downgrade jsdom to the 27.x line or override parse5 to an incompatible ESM major in the CommonJS jsdom dependency chain.

HTTP 400 with `Request body must be UTF-8 JSON` indicates a non-empty private API body contains malformed UTF-8 or an alternate encoding. Dashboard clients must send UTF-8 JSON; changing Content-Type charset alone does not enable UTF-16 or legacy encodings.

Dashboard JSON requests containing duplicate object member names (including percent/Unicode-escape-equivalent keys) or non-standard numeric constants are rejected with HTTP 400 before route logic. Fix the client payload rather than relying on downstream JSON parser behavior. The recursive check is bounded by the existing 64 KiB body cap.

HTTP 400 for strict JSON scalar validation indicates an unpaired surrogate escape, an integer token over 20 digits, a float outside the finite parser range, a duplicate object member or a non-standard numeric constant. Use well-formed Unicode strings and bounded finite JSON numbers; proper surrogate pairs remain accepted.

HTTP 400 `Invalid query string` for a query-shape violation indicates a bare parameter without `=` or an empty field created by a leading, trailing or repeated `&`. Serialize API query parameters using URLSearchParams-style `name=value` pairs; blank values must be explicit (`name=`).

If private dashboard requests receive HTTP 400 for `Invalid query string`, check for whitespace in parameter names. Encode spaces in values normally; do not place spaces or tabs in the key portion before `=`.

HTTP 400 `Invalid query string` also applies when a query parameter name decodes to non-ASCII text. Keep parameter names in the documented ASCII API vocabulary; encode international text in the value portion instead.


### Trusted client IP rate-limit identity

For the dedicated dashboard API only, enable
`DASHBOARD_TRUST_RAILWAY_X_REAL_IP` after confirming Railway's public edge
overwrites the header and all private callers are trusted. The API requires one
valid IP literal, canonicalizes IPv4-mapped IPv6 to IPv4, and ignores scoped
IPv6, bracketed, comma-separated or malformed values by falling back to the
ASGI peer. This avoids separate rate-limit buckets for equivalent IPv4 and
IPv4-mapped IPv6 identities. Keep the flag false on the existing worker.


Rate-limit client identity is canonicalized after selecting either the trusted
Railway edge address or the ASGI peer. IPv4-mapped IPv6 is collapsed to IPv4
from either source. A scoped IPv6 peer is classified as unknown; do not
configure interface-scoped addresses as externally meaningful client IDs.


The dashboard limiter relies on a finite, non-decreasing monotonic clock. The
built-in `time.monotonic` provider is used by default. If a custom clock is
injected for tests or embedding, non-numeric, boolean, non-finite or backwards
readings raise a configuration/runtime error before bucket state is changed.
Do not replace the monotonic clock with wall-clock time.


### Dashboard session input validation

Session IDs are generated as URL-safe opaque tokens and the store rejects
non-ASCII or non-URL-safe identifiers. Discord user IDs must be ASCII decimal
snowflakes, not Unicode digit lookalikes. All explicit session timestamps must
be timezone-aware; the store normalizes them to UTC. Retention days and prune
batch sizes are strict integers, so booleans and fractional values are rejected.


### Session-retention backlog

The API prunes up to five batches of 500 expired or long-revoked session rows
per six-hour background cycle. It stops when a batch is shorter than 500 and
yields between full batches. If a database error occurs, the current cycle
stops and the worker retries after five minutes. Startup still performs one
bounded 500-row prune before the worker begins.


The session-retention worker begins its first bounded multi-batch pass
immediately after the startup prune. It does not wait six hours before
continuing a larger backlog; later cleanup cycles retain the six-hour interval.


### Discord OAuth response boundary

The OAuth callback streams the token and current-user profile responses with a
64 KiB identity-encoded response-body limit. Strict UTF-8 JSON parsing rejects duplicate
object members, non-standard numeric constants, invalid Unicode scalar values
and oversized provider payloads. Failed responses do not create a session.


The refresh-token and current-user guild-list endpoints share the OAuth
callback's 64 KiB bounded JSON reader. Guild-member verification does not need
a response body and therefore uses status-only streaming, avoiding eager
buffering of unused Discord response payloads.


Discord API clients request identity encoding and compressed provider responses
are rejected before body parsing. The boundary test confirms that an
identity-encoded response exactly at the configured limit is accepted.


Guild-member verification is tested with a response stream that fails if
consumed. The endpoint must rely only on status and retry metadata and close
the unused body stream.


The guild-list response uses a dedicated 2 MiB identity-encoded response-body ceiling because
Discord can return substantially more guild metadata than the token/profile
endpoints. OAuth token, user-profile and refresh responses remain capped at
64 KiB. Both limits are enforced while streaming, without content compression.


Discord API clients send Accept-Encoding: identity; the bounded response
reader rejects compressed responses and consumes identity-encoded bodies in
16 KiB chunks. This prevents compression expansion from allocating a large
decoded chunk before the endpoint-specific body limit is enforced.


Integration tests verify that all four Discord API request paths explicitly
send Accept-Encoding: identity, including the status-only member verification
path.


The member-verification endpoint clamps Discord Retry-After hints to 1–60
seconds, rounds fractional delays up, and uses a five-second fallback for
missing, malformed, negative or non-finite values.


The bounded Discord response reader checks a valid Content-Length header before
reading the stream and immediately rejects bodies declared larger than the
endpoint limit. Responses without Content-Length are still capped incrementally.

For Discord OAuth/API response failures, distinguish malformed `Content-Length` from an oversized response: both are rejected before reading the stream. The reader accepts only bounded ASCII decimal length metadata; signs, non-ASCII digits, comma-joined duplicates and overlong values are invalid. Investigate upstream/proxy response framing rather than relaxing this check.

If a Discord guild is missing from the dashboard server list, inspect the upstream guild ID format. Calypsa intentionally ignores IDs that are not positive ASCII decimal snowflakes representable by PostgreSQL BIGINT; do not loosen this validation to accept Unicode digits, signs or out-of-range values.

If a Discord guild is unexpectedly omitted from dashboard discovery, inspect the privacy-safe aggregate guild diagnostics in the API logs (`total`, `invalid_permissions`, and `manageable`) before asking the user to repeat OAuth. Discord may serialize legacy `permissions` as either a non-negative JSON integer or an ASCII decimal string, and may supply `permissions_new` as a decimal string; Calypsa prefers `permissions_new` and otherwise parses `permissions`. Owner guilds are accepted independently of permission metadata. Non-owners still require Administrator or Manage Server. Booleans, negative values, malformed/non-ASCII strings, overlong values and values above `18446744073709551615` fail closed. Never weaken these checks.

If OAuth redirects with `auth_error=oauth_failed` immediately after Discord returns a profile, inspect the provider user ID. Calypsa requires a positive ASCII decimal ID representable by PostgreSQL signed BIGINT and rejects invalid identities before attempting to create a session. This is distinct from a database/session-store outage.

Calypsa treats Discord permission values as unsigned 64-bit bitfields. A 20-digit decimal string can still be invalid when it exceeds `18446744073709551615`; check the exact upstream value rather than truncating it or testing only its low permission bits.

If a security-settings update returns HTTP 422 for a channel ID, send a positive ASCII decimal snowflake within PostgreSQL signed BIGINT range. Full-width/Arabic-Indic digits, signs, zero and out-of-range IDs are intentionally rejected.

When a moderation or audit filter returns HTTP 422 for `actor_id` or `target_id`, ensure the value contains only ASCII digits `0`–`9` and is within the 19-digit snowflake bound. Do not replace the strict pattern with Unicode-aware `\d`.

If a custom rate-limiter clock uses a large monotonic origin, active buckets remain active until their elapsed age reaches the configured window. Expiry and capacity cleanup use elapsed-age comparisons, not a rounded `now - window` cutoff. Keep custom clocks finite and non-decreasing.

When diagnosing permission parsing, the exact unsigned 64-bit maximum `18446744073709551615` is valid. Values above it are invalid even if their low bits appear to include Manage Server.

If Discord OAuth redirects with `auth_error=oauth_failed` after token exchange, inspect the returned `expires_in` field. It must be an integer (not a boolean or float) from 1 to 31,536,000 seconds. Invalid lifetimes are rejected before session persistence; do not classify them as a database outage.

If a dashboard API request returns `Discord authentication could not be refreshed`, inspect the OAuth refresh response's `expires_in`. Calypsa accepts only a non-boolean integer from 1 through 31,536,000 seconds and rejects invalid values before updating the stored access/refresh-token pair. Treat this as invalid upstream token metadata, not a database outage.

If a dashboard session refresh is delayed near the 30-day absolute session deadline, Calypsa rechecks expiry after the database row lock and after the provider request. A request that crosses the deadline is rejected; it must not revive the session or persist the rotated credentials. Users must authenticate again after absolute expiry.

If a quarantine release is denied with a role-hierarchy message, verify that the acting moderator outranks the configured quarantine role and that Calypsa also outranks it. Guild owners are exempt from the actor-side hierarchy check; the bot-side hierarchy requirement always applies when the role is assigned to the target.

### Oversized security incident alerts

Security alert delivery limits untrusted incident metadata to Discord's embed limits (25 fields and 6,000 aggregate characters). If an incident contains more metadata than can fit, the alert includes the core identity fields and the earliest metadata fields that fit; the complete incident remains available in the database-backed incident history. Mention parsing remains disabled for alert delivery.

### Security monitor memory maintenance

The process-local anti-raid/anti-nuke tracker periodically removes expired alert-cooldown keys as well as stale sliding-window event buckets. Custom cooldown durations are retained until their own expiry; a negative cooldown is rejected.

### AutoMod malformed URL handling

Malformed URL candidates are ignored individually during host extraction. A malformed bracketed host must not abort the full AutoMod message pass or prevent later valid URLs in the same message from being evaluated.

### AutoMod configuration validation

AutoMod setting validation is enforced by the shared service for both prefix and slash commands: spam threshold 2–15, spam window 3–60 seconds, mention limit 1–20, emoji limit 0–50, and attachment limit 0–10. Link/invite switches must be actual booleans. Invalid values are rejected before any database read or write.

### AutoMod configuration audit trail

AutoMod enable/disable, threshold changes, keyword/domain rule additions and removals, and punishment-action policy changes write actor-attributed audit records in the same transaction as the configuration mutation. Prefix and slash commands share this service-level audit path; no separate command-specific logging path is needed.

AutoMod's service boundary also rejects non-boolean enable/disable values, empty configuration updates, and boolean/fractional/out-of-range timeout durations before reading or writing database records.

### Security tracker capacity

The process-local security tracker bounds active event keys and alert cooldown keys (default 50,000 each). When capacity is reached, the least-recently-used event key is evicted and its paired cooldown is removed; the tracker continues monitoring new actors without unbounded key growth. Capacity must be a positive integer.

When an expired alert cooldown is re-armed, its key is moved to the newest position in the bounded LRU cache so active/recently refreshed cooldown state is not evicted ahead of older untouched entries.


### Security configuration audit trail

Changes made through the shared security service (anti-raid and anti-nuke settings, alert and honeypot channels, and security allowlist additions/removals) create actor-attributed `audit_log_entries` rows atomically with the configuration change. A failed configuration transaction therefore cannot leave an orphaned audit event. Removing a member who is not allowlisted does not create a removal event. Prefix security commands retain the shared `security.manage` RBAC guard; runtime incident events remain in the separate security incident history.


Security configuration inputs are validated at the shared service boundary: IDs must be positive integers (not booleans), enable flags must be booleans, thresholds/windows must be bounded integers (not booleans or fractions), and allowlist reasons must be strings up to 500 characters. Invalid requests are rejected before database access, independent of command adapter.


### Security incident service input contracts

Security settings and allowlist lookups reject invalid guild/member IDs before querying. Incident writes validate positive guild and optional actor/target/channel IDs, a 1–40 character event type, and dictionary metadata. Incident-history queries require a non-boolean integer limit from 1 to 25. Prefix and event-handler callsites continue to use the same shared service and retain existing authorization and incident delivery behavior.


### Security event tracker input validation

The in-process anti-raid/anti-nuke tracker validates event keys, thresholds, windows, cooldowns and optional test clock values before touching its bounded LRU state. Keys must be non-empty hashable tuples; thresholds/windows are positive integers; cooldowns are non-negative integers; boolean/fractional values are rejected; and injected times must be finite numbers. These checks protect internal callers and tests in addition to the validated guild settings. Invalid inputs raise `ValueError` without mutating tracker state.


### Security tracker event-history capacity

Each active tracker key retains at most 100 event timestamps, the maximum supported event threshold. The tracker rejects thresholds outside 1–100 and windows outside 1–120 seconds before updating state. This bounds memory even when one guild/actor generates a sustained burst; the retained most-recent events preserve correct sliding-window decisions for every supported threshold.


### Honeypot incident/alert flood control

Every non-allowlisted honeypot message is still processed for deletion (or recorded as a delete failure). To prevent a message burst from generating unbounded database writes and Discord notifications, incident persistence and alert delivery share a 60-second cooldown keyed by guild and configured honeypot channel. During the cooldown, later messages are still deleted but do not create additional incident rows or alerts. Each guild/channel has an independent budget; owner and allowlist bypass behavior is unchanged.


### Security incident retention

The existing hourly audit-retention worker deletes security incidents older than 365 days, processing at most one configured batch per pass. Cleanup is transactional and ordered by incident timestamp/ID; recent records remain available through the permission-gated `security incidents` command. The retention worker already starts and stops with the bot's existing audit-retention lifecycle, so no additional service or scheduler is required.


The `status` health summary also reports the cumulative number of security incident rows removed by retention, alongside delivered/failed outbox rows and audit history events. This uses the existing retention-worker telemetry; it does not add another background task.


Honeypot handling fails closed after a non-owner message is confirmed to target the configured honeypot channel. If allowlist lookup or subsequent deletion/incident/alert processing raises unexpectedly, the event remains marked handled and is not passed to prefix-command processing. Guild owners and members successfully found on the allowlist still bypass honeypot handling.


The health summary degrades if the audit-retention worker is stopped or its most recent cleanup pass failed. A subsequent successful pass clears the error timestamp and restores normal health, while cumulative deletion counters remain visible.


If the database is connected but the retention worker is explicitly reported as `not configured`, health also degrades. The `not configured` state remains non-warning when the database itself is not configured, avoiding false alarms in local/test modes.


Terminal audit-outbox retention is bounded to one configured batch per status (delivered and failed) per hourly pass. Larger backlogs drain over subsequent passes rather than keeping the worker in repeated delete transactions; active/claimed rows and rows inside their retention window remain protected.


The health summary also detects a retention worker that remains marked running but has not completed a successful pass for more than twice its configured interval. The snapshot reports the age of the last successful pass and the configured interval; a first pass that has not yet completed is shown as unavailable and does not create a false stale-worker warning.


### Discord voice loopback — production verification (2026-12-22)

The live `/voice-test` completed successfully in a standard Discord voice channel:

- DAVE voice connection established.
- Generated two-second Opus tone played successfully.
- Calypsa disconnected cleanly after playback.

This confirms the deployed worker's Discord voice handshake and outbound Opus playback path, not merely package installation. If a future deploy changes `discord.py`, PyNaCl, davey, FFmpeg, or voice transport code, rerun the loopback test before treating voice as verified. The worker's Railpack FFmpeg installation is configured with `RAILPACK_DEPLOY_APT_PACKAGES` including `ffmpeg`; keep this runtime package on the Calypsa Worker service.


## Scheduled-job queue health

The staff health/status summary includes aggregate scheduled-job telemetry across all guilds without returning job payloads or per-guild identifiers:

- Due queued jobs and the age of the oldest overdue job.
- Pending approvals and their oldest age (informational; approval queues are not automatically treated as failures).
- Expired running leases, terminal failed jobs, and delivery-unknown message outcomes.

Health degrades when a due queued job has waited at least 120 seconds, when a running lease has expired, or when a Discord message delivery outcome is unknown. Delivery-unknown jobs require operator inspection and explicit resolution; do not retry them automatically because Discord may already have accepted the message. The service only permits this state after a `send_message` job has persisted its delivery-start marker. A message job can be marked succeeded only after that marker and a valid Discord message ID have been recorded. The existing per-guild `schedule health` command, RBAC checks, approval workflow, worker lease semantics, audit events, and bounded 90-day retention remain unchanged. Scheduler request creation also enforces strict integer identifiers, a timezone-aware schedule time, strict approval flags, ASCII job-type syntax and standard finite JSON values before writing.


### Dashboard guild discovery — current permission format

For a missing server, first check the API's aggregate `Discord dashboard guild list processed` diagnostic. A positive `total` with `invalid_permissions` equal to `total` points to an upstream permission-format mismatch; `manageable` reports how many guilds passed the permission filter. The log intentionally excludes guild names, guild IDs, user IDs and tokens. Current code accepts integer or string legacy `permissions`, prefers string `permissions_new`, and recognizes owners before permission parsing. Only non-owners with Administrator or Manage Server are listed. Do not ask the user to reauthorize repeatedly unless diagnostics indicate a scope/session problem.


### Massban member-ID validation

Prefix and slash massban share one parser. Supply one to five unique positive ASCII decimal Discord snowflake IDs, separated by commas. IDs must fit PostgreSQL's signed BIGINT range. Unicode digit lookalikes, signs, zero, leading-zero forms, empty list entries, duplicates and out-of-range values are rejected before any member fetch or moderation action. The existing explicit confirmation, Calypsa `moderation.massban` RBAC check, Discord permissions, role hierarchy, target exemptions, case creation and per-target audit behavior remain in force.


### Multi-staff massban approval (Part 452)

Massban is a two-person workflow. A requester with `moderation.massban` submits one to five unique member IDs; the prefix form requires `CONFIRM`, while slash uses a requester-bound ephemeral confirmation button. Submission stores a guild-scoped request for 24 hours and does not ban anyone. The pending queue is bounded to 50 requests per guild and five per requester; expired rows are transitioned and audited when staff list pending requests. Staff with `moderation.massban.approve` can inspect pending requests using `massban-requests` / `/massban-requests` (prefix details are delivered by DM; slash output is ephemeral), and inspect request status/results with `massban-inspect REQUEST_ID` / `/massban-inspect` (the requester may inspect their own request without reviewer permission), then approve or reject using `massban-review REQUEST_ID approve|reject [note]` / `/massban-review`. The requester cannot review their own request. Approval also requires the reviewing staff member and Calypsa to have Discord Ban Members; each ban is revalidated through the normal moderation service, including `moderation.ban`, hierarchy and exemptions.

The approval transition and execution claim are row-locked and single-use. Both transitions revalidate the persisted target list and reason, not only the values originally submitted. A malformed record is left in its current state and is not approved or executed; inspect the database record and audit history rather than editing it or forcing a retry. The reviewer who approves is the only actor allowed to claim that request for execution. If the approval transaction committed but the command stopped before claiming it, that same reviewer can run `massban-review REQUEST_ID approve` again to resume the approved-but-unclaimed request within the original 24-hour request lifetime; a different reviewer cannot take it over. An approved-but-unclaimed request expires at its original deadline and cannot be executed afterward; the expiry transition is audited. Each target gets the existing durable moderation case and audit event; the approval record stores per-target outcomes. A request left in `executing` after a process crash is intentionally not replayed automatically because Discord may already have accepted a ban. Inspect Discord's ban state and moderation cases before any manual recovery. A target result of `unknown` (including a moderation case with status `unknown`) means a Discord 5xx/408 response or transport timeout occurred after submission; inspect the server ban list and case/audit history before any retry. Do not treat `unknown` as a definite failure. Explicit Discord rejections such as permission/not-found errors remain `failed`. `partial` means at least one target did not complete; review each stored result rather than resubmitting the whole batch. Requests expire at their original 24-hour deadline, including approvals that were committed but not yet claimed; the requester may cancel only while a request is still pending using `massban-cancel REQUEST_ID` / `/massban-cancel`. The shared service independently validates signed PostgreSQL BIGINT snowflakes, signed INTEGER request/case IDs, strict boolean decisions, integer list limits, bounded text and timezone-aware injected timestamps before database access; command-side parsing is not the only validation boundary.


## Massban approval and direct bypass

Massban requires a second staff reviewer by default. To grant an explicitly trusted role direct execution, assign both `moderation.massban` and `moderation.massban.bypass_approval` through the RBAC role-permission controls. Do not grant the bypass permission to the general Moderator role. Direct executions still pass through `ModerationService`, Discord Ban Members and hierarchy checks, exemptions, case creation and per-target audit; the separate `massban_approval_bypassed` audit event records the bypass actor and target IDs. Reviewers still need `moderation.massban.approve` and `moderation.ban` to approve requests created by other staff.


### Concurrent pending-request limits

Massban request creation serializes its pending-capacity check with a
PostgreSQL transaction-scoped advisory lock keyed by guild. The lock covers
both the server-wide limit (50 pending requests) and the per-requester limit
(5 pending requests), and is released automatically when the surrounding
database transaction commits or rolls back. If request creation is rejected
for capacity, review or expire existing requests rather than bypassing the
limit. The PostgreSQL CI integration suite verifies concurrent callers cannot
oversubscribe either cap; SQLite unit tests do not model PostgreSQL lock
semantics.

Manual retry/recovery and staff review inputs are validated at the scheduler service boundary; malformed IDs, decisions, confirmation values, notes or naive timestamps are rejected before the job row is loaded.

When unlocking a channel, Calypsa validates the saved `allow`/`deny` overwrite bitfields as unsigned 64-bit integers before calling Discord. A malformed row is retained and no unlock audit is emitted; inspect it manually rather than forcing a restore.
### Concurrent channel lock state

Lock and unlock transitions serialize on a PostgreSQL transaction-scoped advisory lock keyed by guild and channel. Concurrent duplicate lock or unlock commands result in at most one Discord overwrite operation and one corresponding audit event. A missing saved state after another staff member completes an unlock is a normal already-unlocked outcome.

### Massban approval expiry maintenance

Each `massban-requests` listing expires at most 100 old pending requests in ascending expiry-time/ID order. Larger expired backlogs drain on subsequent list calls; the list response continues to exclude expired rows and expiry audit events remain one per transitioned request.

A requester cancellation also checks the original 24-hour deadline under the request row lock. An overdue request transitions to `expired` with an expiry audit event; it is never recorded as a requester cancellation after its approval window has elapsed.

Per-target massban result JSON is allowlisted to `target_id`, `status`, and the optional `case_number` / `message` fields. Unknown persisted keys are treated as corrupt execution state; keep the request in manual review and inspect it without exposing or reusing the unexpected fields.

Massban result rows are also status-aware: `started` entries contain only target/status, and only `completed` entries may carry a moderation case number. A failed, skipped or unknown result with a case number is malformed and remains in manual review.

For scheduled Discord messages, once the worker commits the delivery-start marker, the generic failure path is no longer allowed to clear that marker or requeue the message. An ambiguous post-send result must remain running until lease expiry and then become delivery_unknown for explicit operator resolution; it must never be automatically retried as though delivery had not started.

Channel lock/unlock HTTP failures are classified by outcome certainty. Definite 4xx rejection permits the existing failed-lock cleanup. HTTP 408, 5xx, or an unclassified response is treated as ambiguous: Calypsa retains the original overwrite snapshot and emits a channel_*_outcome_unknown audit event. Operators must inspect the actual Discord overwrite before retrying or restoring; never discard the saved state on an ambiguous response.

Account-age quarantine service methods enforce positive snowflake IDs, a strict integer age threshold and same-guild actor/target boundaries before querying or mutating records. Join screening also requires an aware Discord account-creation timestamp.

Account-age quarantine persists a pending record before attempting a Discord role assignment. HTTP 408/5xx and unexpected transport failures leave an unknown record with an audit event rather than silently losing the member's quarantine state. Staff can use the quarantine release command to remove the configured role from active, pending or unknown records; if a release response is ambiguous, the record stays unknown for inspection and safe reconciliation.

Quarantine join processing is serialized per guild/member on PostgreSQL. Active, pending and unknown records suppress duplicate Discord role assignments; a known failed record can be retried on a subsequent screening pass. The PostgreSQL CI integration suite races two join events and verifies one role assignment and one start/success audit pair.

Quarantine disable is authorized inside QuarantineService, not only in the prefix command. It verifies the actor belongs to the selected guild, applies guild-owner bypass correctly, and checks automod.manage before loading or changing settings.

Before account-age screening uses a stored setting, the worker validates the enabled flag, 1–365 integer threshold, configured guild and quarantine-role snowflake. Before release, it validates the saved role ID and recovery status. Corrupt rows fail closed before Discord API calls and are preserved for operator inspection.


## Backup and restore service input contract (Part 537)

Backup operations reject malformed guild/actor IDs, backup/request UUIDs and
restore tokens before database access. List limits, restore authorization
lifetimes and cleanup batch/retention values must be true integers within
their documented bounds; a boolean is not treated as an integer. Any injected
cleanup clock must be timezone-aware. If verification reports an invalid
payload, do not attempt a restore; preserve the record and investigate the
stored payload/checksum through the normal database incident process.


## Channel and massban recovery boundaries (Part 538)

A purge rejected by Discord is surfaced as a ChannelManagementError and must
not be recorded as a successful purge audit event. If concurrent channel-lock
requests collide at the database unique constraint, the losing transaction
is rolled back before the bot changes Discord permissions; report the channel
as already locked and inspect the saved lock state before retrying. Channel
actions reject actors from a different guild, and unlock-all preserves saved
state when an actor/guild mismatch is found. An approved-but-unclaimed massban
request can only be resumed by the reviewer who approved it; a different
reviewer must not take over the execution claim.


## Operational safeguards from Parts 493–536

Warning escalation and warning-policy updates are serialized so automatic
escalation cannot race a policy change. Ambiguous warning-escalation outcomes
must not be replayed automatically; inspect the warning record, audit history
and Discord state before manual recovery. Warning-policy changes remain
authorized and audited at the service boundary.

Quarantine release is coordinated with in-flight role assignment, and
quarantine policy updates are serialized with join screening. Validate stored
quarantine settings and recovery records before acting on them. A failed or
ambiguous structure-recovery attempt retains its saved recovery state for
inspection; validate the snapshot before issuing Discord restore operations.

AutoMod validates persisted timeout policy before execution and preserves
ambiguous timeout/message-deletion outcomes as unknown rather than assuming
the Discord side effect failed. Inspect the recorded outcome before retrying.
RBAC grants, managed-role creation, security allowlist/configuration, role
lifecycle, ticket settings/open-ticket creation, moderation blacklist and
giveaway entrant/draw state are protected against concurrent updates by their
service-level serialization and validation paths.


## Massban execution permission drift (Part 539)

The shared execution functions re-check Discord Ban Members permission for
both the acting member and Calypsa in the target guild. A direct bypass attempt
is rejected before the bypass audit is written if either side lacks permission
or the actor belongs to another guild. If the bot loses Ban Members after an
approval is recorded, the approved request remains unclaimed; restore the
required Discord permission, inspect the approval and then retry with the
original reviewer. Do not create a second request just to bypass the retained
approval record.


## Direct massban batch validation (Part 540)

Direct massban validates the complete target list and reason before recording
the permission-bypass audit event. Only 1–5 unique positive member IDs from
the target guild are accepted, with a trimmed reason of 1–1,000 characters.
Malformed, duplicated, oversized or cross-guild target batches are rejected
without an audit event or Discord side effect. Do not retry a rejected batch
until the target list and reason have been corrected.


## Massban execution permission revalidation (Part 541)

The shared execution service rechecks Calypsa RBAC immediately before the
direct-bypass audit write or approved-request claim. Direct execution requires
`moderation.ban` in addition to the command's `moderation.massban` and
`moderation.massban.bypass_approval` preflight. Approved execution requires
`moderation.massban.approve` and `moderation.ban`. If an approved request
loses either permission before claim, it remains approved and unclaimed for
operator review; expiry is still processed first. Discord Ban Members and bot
permissions remain separate mandatory checks.


## Massban request and review authorization (Part 542)

The shared request-creation service checks `moderation.massban` immediately
before persisting a pending request. The shared review service checks
`moderation.massban.approve` for both approve and reject decisions, and also
requires `moderation.ban` for approval. Guild and actor identities are checked
against the explicit request/reviewer IDs. Existing command-layer checks remain
as early user feedback; the service checks are the authoritative last boundary.
Guild owners retain the RBAC owner bypass. If authorization fails, no request
or review decision is written.


## Massban cancellation actor binding (Part 543)

The shared cancellation entry point validates that the Discord actor belongs to
the requested guild and that the actor ID matches the explicit requester ID
before it reads or changes a request. Cancellation remains requester-owned and
pending-only; an expired request is marked expired and audited rather than
cancelled. If identity validation fails, no database transition or audit event
is written. Prefix and slash commands use the same authorized service method.


## Massban request read authorization (Part 544)

The shared pending-list operation requires current moderation.massban.approve
permission before listing requests or persisting expiry transitions. Request
inspection is available to the original requester or a member with current
review permission. Both operations validate actor membership and guild identity;
do not bypass these service methods from new command or API callers.


## Massban pending-list input validation (Part 545)

The pending-list service validates the guild ID and 1–100 limit before its
RBAC lookup. Invalid caller input must fail without issuing an authorization
query or processing expired requests. Reviewer authorization remains required
after validation and before listing or expiry transitions.


## Massban execution claim authorization (Part 546)

The public execution-claim service requires the actual Discord guild and reviewer
object. It validates reviewer membership and identifiers, then re-checks
Calypsa reviewer/ban RBAC and Discord Ban Members for both reviewer and bot
before transitioning an approved request to executing. Missing permissions
leave an unexpired approval approved and unclaimed. Do not call the private
unchecked transition from command, API or other untrusted entry points.


## Massban result persistence identity (Part 547)

Per-target result writes and final completion now require the Discord guild and
original reviewer actor. The service rejects a cross-guild actor or mismatched
reviewer identity before touching execution state. Result persistence is not
re-authorized against current RBAC after a Discord action, so an already-started
target outcome can still be recorded for recovery even if permissions change.


## Direct massban preflight order (Part 548)

The direct bypass service validates the guild ID, actor ID and actor's guild
membership, then validates the full target batch and reason before checking
Discord Ban Members or querying Calypsa RBAC. Invalid input must not trigger a
permission lookup, database access, bypass audit or moderation request.


## Database-bound slash interaction acknowledgement (Part 549)

Lockdown, status, voice-test and massban acknowledge their Discord interaction
before database-backed RBAC checks. Massban also defers before fetching members
from Discord. Permission failures and the massban confirmation view are delivered
as ephemeral follow-ups after the defer. This protects the initial three-second
interaction acknowledgement window without changing authorization or moderation
policy.


## AutoMod authorization interaction guard (Part 550)

The shared AutoMod authorization helper checks whether the Discord interaction
has already been acknowledged. If not, it defers ephemerally before opening a
database session for the automod.manage RBAC check. Existing callers that already
defer are left unchanged, and denied access remains an ephemeral follow-up.


## Slash-command acknowledgement regression coverage (Part 551)

CI now traverses registered top-level slash commands and nested command groups.
Every callback that directly opens a database session must defer its Discord
interaction first. This complements the targeted AutoMod and Part 549 checks,
while leaving command authorization and response visibility unchanged.


## Massban confirmation one-shot guard (Part 552)

The short-lived slash massban confirmation view claims its action before its
first await. Repeated confirmation clicks are rejected while request creation or
direct execution is running. The same guard arbitrates against the cancel button,
so concurrent component callbacks cannot both submit and cancel the same view.
This in-memory guard is scoped to the originating bot process; durable approval
and execution-claim services remain authoritative for cross-process safety.


## Massban confirmation expiry behavior (Part 553)

The slash massban command keeps the returned ephemeral message handle. When the
60-second confirmation window expires without an action, the view disables its
controls and edits the message to say that the confirmation expired and no bans
were executed. The timeout handler does nothing while a confirmation is already
being processed, so it cannot interrupt a request or direct execution in flight.


## Full-server lockdown command surfaces (Part 554)

Slash `/lockdown` and `/panic` immediately start the full-server channel sweep
after checking the actor and bot Discord Manage Channels permissions and both
Calypsa grants, `channels.lockdown` and `channels.lock`. They do not display an
additional confirmation button. Prefix callers use `;lockdown full`,
`;lockdown slow [seconds|disable]`, or `;lockdown disable`; `;panic` is an
argument-free alias for full lockdown. Retired `CONFIRM` arguments are rejected.
Every path continues to use the shared channel-management service, which
rechecks the actor and bot permissions and records each channel's saved
overwrite/audit state.


## Scheduled-job cancellation concurrency (Part 556)

Cancellation locks the matching job row while checking its guild, creator or
manager scope and pending state. The scheduler worker claims jobs with
`FOR UPDATE SKIP LOCKED`, so a job cannot be claimed in the gap between
cancellation's read and status update. If a worker already owns a running
lease, cancellation is rejected; it never revokes a worker-owned lease or
attempts to interrupt an external Discord side effect. The existing audit
event is committed with the cancelled state.



## Server-wide slowmode authorization and recovery (Part 557)

Prefix `;lockdown slow [seconds|disable]` is a server-wide operation and
requires `channels.lockdown` before it enumerates or updates channels. Each
text-channel change still independently checks the actor's Discord Manage
Channels permission, the bot's Discord Manage Channels permission, and
Calypsa's `channels.slowmode` grant. An ordinary `;slowmode <seconds>`
remains scoped to the current channel and does not require `channels.lockdown`.

Do not confuse `;lockdown slow disable` with `;lockdown disable`: the former
turns off text-channel slowmode, while the latter restores the saved
`@everyone` permission overwrites from full-server channel lockdown. Slash
`/unlock-all` is the equivalent of the latter.



## Scheduled-job retry and failure audit events (Part 558)

The audit history records `scheduled_job_retry_scheduled` when a handler failure
queues another bounded attempt, `scheduled_job_failed` when attempts are
exhausted, and `scheduled_job_lease_reclaimed` when a worker recovers an
expired lease for another attempt. When an expired lease has already reached
the maximum attempt count, the worker locks the row and atomically records
`scheduled_job_failed` with the terminal state. Concurrent workers skip the
locked row, preventing duplicate terminal events. Audit details contain job
type and attempt metadata only; inspect the job record for its scrubbed
diagnostic, and do not expect raw exception text or payload contents in audit
history.



## Community destination and AFK persistence (Part 559)

Community suggestion/report destination settings are patched through an atomic
guild-keyed upsert. Supplying only one destination leaves the other destination
unchanged, including when two first-time configuration commands arrive together.
Setting AFK uses an upsert on the guild/member unique key, so repeated or
concurrent `;afk` commands update one persistent row instead of racing a
select-then-insert. AFK clearing is an idempotent database delete. No manual
recovery or migration is required; existing community configuration and AFK
rows remain compatible.


## Giveaway announcement worker claims (Part 560)

The giveaway worker now claims each pending result announcement with an atomic
database update and a unique worker token. Only one bot replica can hold the
active ten-minute lease for a giveaway. Completion and release are token-fenced,
so an older worker cannot finish or clear a newer worker's lease. If a worker
stops unexpectedly, the claim becomes eligible again after ten minutes; the
existing original-message edit and result marker keep normal retries idempotent.
The migration is applied by the normal Alembic pre-deploy command. No manual
database action is required.


## Long-running giveaway claim renewal (Part 561)

The giveaway worker refreshes its existing claim while importing entrants and
before Discord announcement operations. Renewal is accepted only for the
current claim token; a stale worker stops before performing further side
effects. This prevents a large reaction list or delayed Discord operation from
outliving its lease and allowing another replica to start the same announcement.
No additional database migration or manual action is required.


## Community service input validation (Part 562)

Community persistence methods now reject malformed IDs and payloads before
opening database operations. Polls enforce the existing question, option and
duration bounds; suggestions and reports enforce their stored text limits;
staff suggestion reviews validate reviewer/status inputs and serialize updates
with a row lock. AFK lookups validate their guild and requested member IDs.
This is a service-layer hardening change only: no migration, manual recovery,
or deployment setting change is required.


## Audit outbox pending-count accuracy (Part 563)

The durable audit worker now flushes a row's processing transition before
querying the remaining pending queue size. This matters because production
sessions disable autoflush: without the explicit flush, the metric could count
the row already claimed by the worker as still pending. Delivery, retry and
lease recovery behavior are unchanged; no migration or manual operation is
required.


## Giveaway lookup identifier validation (Part 564)

The shared giveaway lookup now validates the guild snowflake and 32-bit
giveaway primary key before querying. Malformed values are rejected without a
database call. Normal guild-scoped retrieval and row locking are unchanged; no
migration, manual recovery, or deployment setting change is required.


## Refreshing locked community workflow reads (Part 565)

Giveaway and open-ticket lookup queries now use SQLAlchemy's
`populate_existing` execution option alongside their existing row locks.
When a service session already has the row in its identity map, a new lookup
refreshes it from the database rather than returning stale attributes. No
migration, command change, permission change, or manual recovery is required.



## Direct massban bypass authorization (Part 566)

A direct massban bypass is authorized only when the actor currently has all
three Calypsa grants: `moderation.massban`,
`moderation.massban.bypass_approval`, and `moderation.ban`. The shared
execution service checks this complete set again immediately before recording
the bypass audit event. The prefix and slash commands retain their earlier
checks and slash confirmation revalidation; these are not substitutes for the
shared service gate. A missing grant must prevent both the bypass audit and
every ban. Discord Ban Members permissions, target validation, role hierarchy
and exemption checks remain independently enforced. The ordinary two-person
approval route remains available when the requester does not hold the bypass
grant; the independent reviewer still needs the appropriate approval and ban
permissions. No database migration or manual recovery is required.


## Test-suite timeout and CI hang diagnostics (Part 567)

The development extra installs `pytest-timeout`, and the shared pytest
configuration limits one test—including its fixture setup and teardown—to
180 seconds. CI uses `-q -ra --tb=short --durations=20` rather than
full-suite `-vv` output: failed-node summaries identify the test, and completed
runs list the 20 slowest cases. On POSIX runners the plugin uses its signal-based
handler by default and prints thread stacks when timing out; on platforms where
that handler is unavailable it uses the plugin's supported fallback. Reproduce
a timeout by running the reported node ID alone, then inspect the stack dump
before changing application code. The plugin is development-only and is not
installed into the bot, API or dashboard production images.


## Independent massban reviewer identity (Part 568)

A requester must never review or execute their own approval request. This is an
identity invariant separate from RBAC: even a Discord guild owner who passes
permission checks is rejected when their ID matches the requester's ID. The
shared review transition leaves the request pending and writes no approval
audit event. The execution-claim transition also fails closed for a persisted
record with matching requester/reviewer IDs, including legacy or corrupted
state. Do not weaken the identity comparison when adding new command or API
entry points.


## Direct massban input snapshot (Part 569)

The direct-bypass service copies the validated target-member list before its
first asynchronous authorization/database boundary. It records IDs from that
snapshot and later executes only those same member objects. Do not iterate the
caller-owned list after awaiting RBAC: a mutable input could otherwise drift so
the bypass audit names one batch while the bot bans another. The regression
mutates the original list during the RBAC await and verifies the audited and
executed IDs stay identical.


## Direct massban snapshot validation scope (Part 570)

The shared input validator receives and checks the target sequence explicitly;
it must not reference the executor's local snapshot variable. The direct
executor first copies caller input, passes that copy to the validator, records
its IDs in the bypass audit, then executes that same copy. The Part 569
concurrency regression covers the entire path, including the authorization
await between validation and execution.


## Explicit Massban approval-bypass grant regression (Part 571)

A member who is not the guild owner can take the direct Massban path when an
assigned Calypsa role grants all three permissions:
`moderation.massban`, `moderation.massban.bypass_approval`, and
`moderation.ban`. The direct service records `massban_approval_bypassed`
and does not create a `pending_approval` row. This is intentionally separate
from the two-person review workflow: the bypass permission does not convert a
pending request into a self-approved request. Discord actor/bot ban permissions,
target membership, role hierarchy and normal moderation validation still apply.


## Prefix Massban permission revalidation (Part 572)

The prefix handler performs an early `moderation.massban` authorization before
resolving requested member IDs, then checks `moderation.massban` and
`moderation.massban.bypass_approval` again immediately before selecting its
execution path. The earlier standalone bypass lookup had no effect because the
value was overwritten after member resolution; it was removed. Do not remove the
early authorization or the final two-permission recheck.


## Direct Massban rejection messages (Part 573)

`execute_massban_without_approval` deliberately revalidates the full permission
contract and Discord prerequisites at the service boundary. A late denial is
an expected `MassbanApprovalError`, not an application crash. Both the prefix
handler and slash confirmation view now display that precise reason and close
the confirmation flow; truly unexpected exceptions remain logged and retain
the generic failure message.


## GitHub Actions backlog and job timeout controls (Part 574)

The test workflow uses a concurrency group based on workflow name and Git ref,
with `cancel-in-progress: true`. A new push or PR update supersedes an older
run for the same ref; this is appropriate because only the latest commit is
the branch's current candidate. It does not cancel runs for other branches.
Whole-job timeouts are 45 minutes for Python unit tests, 30 minutes for the
PostgreSQL integration suite, 15 minutes for security/dependency checks, and
20 minutes each for dashboard and container builds. The pytest 180-second
per-test timeout remains separate and should identify an individual hanging
test. When diagnosing CI, inspect the newest run for the ref first; old runs
may be cancelled automatically after a new commit.


## Prefix direct-bypass command regression (Part 575)

The prefix Massban regression exercises the command callback with an explicit
bypass grant and confirms it selects `execute_massban_without_approval`
after rechecking both RBAC permissions. This protects the user-facing command
route in addition to the direct service test: having the permission must not
silently route the user into the two-person approval queue. The independent
request-review identity check is still a separate invariant.


## Direct Massban RBAC preflight (Part 576)

The direct path requires all three Calypsa grants at both the command preflight
and shared service boundary: `moderation.massban`,
`moderation.massban.bypass_approval`, and `moderation.ban`. The slash view
rechecks all three at confirmation time to catch revocation while the view is
open. Prefix Massban checks the third grant after the post-member-resolution
recheck. This requirement applies only to direct execution; a requester who
has `moderation.massban` but not `moderation.ban` can still submit a normal
two-person request, where the independent reviewer must have the ban grant.


## Direct-bypass route regression alignment (Part 577)

The Part 575 prefix direct-route assertion must include all three permissions
checked after Part 576: `moderation.massban`,
`moderation.massban.bypass_approval`, and `moderation.ban`. Keep both the
positive test (all grants present, direct executor invoked) and negative test
(missing ban grant, direct executor not invoked). The direct execution service
continues to revalidate all three independently.


## Request-only Massban permission path (Part 578)

A user with `moderation.massban` but without
`moderation.massban.bypass_approval` must still be able to submit a request
for independent review. Do not require the requester's `moderation.ban`
permission on this path; the reviewing staff member must hold
`moderation.massban.approve` and `moderation.ban` to approve and execute.
The new command-level regression guards against accidentally applying the
direct-execution permission contract to ordinary request submission.


## Bounded pytest output and timeout diagnostics (Part 579)

Use `python -m pytest -q -ra --tb=short --durations=20` for unit and
PostgreSQL integration jobs. Avoid `-vv` for the entire suite: recent job-log
retrieval reported approximately 908 MB, exceeding the endpoint's 64 MB limit
and making failures difficult to inspect. The 180-second per-test timeout
remains configured in `pyproject.toml`; its timeout failure report identifies
the node and prints thread stacks. `-ra` summarizes failures and skips,
`--tb=short` keeps tracebacks compact, and `--durations=20` identifies the
slowest cases on a completed run.


## CI pytest output documentation correction (Part 580)

The original Part 567 text recommending verbose node output was superseded by
Part 579. Use the concise invocation `-q -ra --tb=short --durations=20` in
CI, while relying on the per-test timeout failure report and stack dump to
identify hangs. Do not restore full-suite `-vv` output.


## Batched Massban command RBAC checks (Part 581)

The three direct-path permissions are evaluated through
`RBACService.check_many` once at each command decision point. The slash view
repeats that batch after the user confirms, so revocation while the confirmation
is open is still detected. Prefix Massban performs its early standalone
`moderation.massban` authorization before member resolution, then does the
three-key batch before selecting direct execution or approval submission.
For request-only users the third decision may be false, but it is deliberately
not required unless `moderation.massban.bypass_approval` is true. The shared
direct executor remains authoritative and performs its own final recheck.


## Slash Massban route-selection regression (Part 582)

The slash command tests now exercise the initial command callback, not only the
confirmation view. The full three-permission decision determines whether the
confirmation view is created with direct bypass enabled. A request-only member
without bypass and without `moderation.ban` still reaches the two-person
approval preview. A bypass holder lacking `moderation.ban` is rejected before
member resolution, so no misleading confirmation appears.


## Guild-owner direct Massban authorization (Part 583)

A guild owner has Discord's implicit moderation authority even when a test or
mock member's explicit `guild_permissions.ban_members` flag is false. The
shared direct-bypass executor must still require Calypsa's bot Ban Members
permission and revalidate the owner-scoped RBAC decision. Do not confuse this
with request review: the requester is still prohibited from approving their
own pending request, including when the requester is the guild owner.


The Linked Roles verification flow uses a short-lived signed state cookie
scoped to the verification route. It is cleared on success, provider denial,
invalid state, expiry and malformed or duplicate callback parameters. Provider
error text is never reflected, and the user OAuth access token is held only in
request memory.


## Discord Linked Roles production setup

The public verification entry point is the Dashboard frontend origin, which
proxies `/auth/` to the private API. For the current Railway production domain,
register these exact URLs in Discord Developer Portal:

- OAuth2 redirect: `https://calypsa-dashboard-production.up.railway.app/auth/discord/callback`
- Linked Roles OAuth2 redirect: `https://calypsa-dashboard-production.up.railway.app/auth/linked-role/callback`
- Linked Roles Verification URL:
  `https://calypsa-dashboard-production.up.railway.app/auth/linked-role`

The API service must retain its private `DISCORD_CLIENT_ID`,
`DISCORD_CLIENT_SECRET`, `DASHBOARD_SESSION_SECRET` and `DISCORD_BOT_TOKEN`
variables. The current production API already has these variable names
configured. The separate callback URI can be supplied as
`DISCORD_LINKED_ROLE_REDIRECT_URI`; otherwise the API derives it from
`DASHBOARD_OAUTH_REDIRECT_URI`.

Calypsa registers the metadata schema on the first verification request using
the bot token, then updates each consenting user's Discord role connection
with `account_age_days`. This value is derived only from Discord's authenticated
user ID; user access tokens are transient and are not stored. To test the
feature, configure a role's Links requirement in Discord and choose the
integer-greater-than-or-equal comparison with a minimum account age. The
normal dashboard OAuth callback continues to use PKCE; Linked Roles uses a
separate confidential OAuth callback because Discord does not permit PKCE with
`role_connections.write`.

Do not add a public API domain or copy bot/client secrets into the dashboard
frontend. If the Developer Portal callback or verification URL is not saved
exactly, Discord cannot complete the role connection flow.

### Linked Roles operational regression checks (Part 588)

A Discord consent denial must clear the route-scoped Linked Roles state cookie
without exchanging a token. Replaying that callback must fail. Duplicate
`iss` parameters are rejected by callback middleware and also clear the
Linked Roles cookie. The metadata schema is registered once per API process,
even when several users start verification concurrently. The callback URI
defaults to the same origin as `DASHBOARD_OAUTH_REDIRECT_URI`; set the
explicit override only when Discord Developer Portal uses a distinct origin.

### OAuth access-log privacy (Part 589)

Do not restore Nginx's default `$request` or `$request_uri` access-log fields.
Discord OAuth callback URLs contain one-time authorization codes and signed
state values. The Dashboard access log therefore uses `calypsa_safe`, which
records only the normalized path and operational status fields; it omits the
query string and Referer header. The API's Uvicorn access log remains disabled.

The CI Nginx log-format assertions must remain inside the Docker exec script's
single-quoted shell payload. Use double-quoted grep patterns and escape
literal Nginx variables (for example, `"\$uri"`) so the inner shell sees
the intended strings without premature quote termination.

### Lockdown channel-family verification (Part 591)

The lock service uses distinct deny sets for text/forum/media, stage, voice and
category channels, while keeping unrelated permission overwrites unchanged.
Threads inherit their parent channel's permission overwrites. Run the parameterized
channel-management tests when upgrading discord.py or adding another guild
channel type; new types must be assigned to an explicit family or the fallback
set must remain conservative.


### Complete Voice and Stage channel lockdown (Part 592)

Full lockdown denies both the embedded text-chat paths and the voice/video
paths on Voice channels. Stage lockdown additionally denies embedded chat,
speaker participation, requests to speak and video/screen sharing. Category
locks cover the corresponding text, voice and Stage permission sets for child
channels. Unlock restores the exact saved original @everyone allow/deny pair;
do not manually delete `ChannelLockState` records while a channel is locked.


### Restore category-synced channel overwrites safely (Part 593)

A child channel that inherits its category's @everyone permissions must not
receive a permanent explicit overwrite just because Calypsa temporarily locks
it. New lock records preserve whether the @everyone overwrite existed before
the lock. Unlock removes the temporary overwrite when it did not exist
originally; this returns the child to category inheritance. Older rows without
the presence marker remain supported and are restored using their saved
allow/deny bitfields.

### Permission catalog interface parity (Part 594)

The full permission catalog is available via both `;permission-catalog <page>`
and `/permission-catalog page:<page>`. Keep the central formatter as the
single source of ordering/pagination truth; autocomplete still uses Discord's
25-choice maximum and searches the whole catalog.

### Lockdown confirmation cleanup (Part 595)

The old confirmation view is intentionally gone. `/lockdown`,
`;lockdown full` and `/panic` / `;panic` execute immediately after the
same permission checks; there is no interactive confirmation state to expire
or replay. Keep `lockdown slow` and `lockdown disable` confirmation-free as
well.

### Permission-catalog duplicate guard (Part 596)

Keep exactly one `permission_catalog_prefix` command in the Cog. The existing
implementation near the help commands is the canonical one and includes the
compatibility aliases. Duplicate command methods can trigger Ruff F811 and
confuse command registration.

### Lockdown prefix/slash parity (Part 597)

`/lockdown` supports `mode: full|slow|disable`. `mode=full` remains the
default for existing invocations, `mode=slow` applies global text-channel
slowmode (default 5 seconds), and `mode=disable` restores saved Calypsa lock
overwrites. Prefix `;lockdown slow/disable/full` remains equivalent. Neither
surface accepts the retired confirmation mode.

### Explicit-neutral overwrite regression (Part 598)

Do not infer category inheritance from empty allow/deny bits. The persisted
`present` marker distinguishes a missing @everyone override from an explicit
neutral one. The channel-management suite must cover both: unlock passes
`overwrite=None` for an originally absent override, but restores an explicit
`PermissionOverwrite` when the override was present with neutral bitfields.

### Dynamic help categorization (Part 599)

The permission catalog belongs under Role & Permission Management in both
prefix and slash help. Keep `CATEGORY_LABELS` synchronized with the actual
registered root commands; add a help UI regression whenever a new top-level
permission-management command is introduced.

### Slash lockdown option contract (Part 600)

Keep the slash `mode` choices exactly `full`, `slow`, and `disable`,
with `full` as the default. The optional `seconds` parameter is valid only
for slowmode and must remain bounded from 0 to 21,600 seconds. The parity test
checks the Discord command parameter metadata, not only source annotations.

### Channel-scoped lockdown permissions (Part 601)

Slash and prefix lockdown deliberately authorize Discord `manage_channels`
inside `ChannelManagementService` for each channel. Do not add a guild-wide
`guild_permissions.manage_channels` gate: it would deny moderators who have
the required channel-scoped permission overwrites. The service continues to
check the bot's permission separately for each channel and records each
successful or ambiguous side effect in audit history.

### Bulk unlock permission parity (Part 602)

`/unlock-all` must not impose a guild-wide `manage_channels` requirement.
The bulk command checks `channels.lockdown`; each individual unlock then
checks the actor and bot's actual channel-scoped `manage_channels` access and
the `channels.unlock` RBAC permission via `ChannelManagementService`.

### Massban request input snapshot (Part 603)

The durable request target list is snapshotted before RBAC and pending-capacity
database awaits. Do not move caller-list copying below either await or use the
original mutable list after validation. Both public and internal request
creation paths keep this defensive boundary.

Part 604 corrected the internal snapshot copy and restored the ORM
`target_user_ids` keyword. Keep the input variable (`target_user_ids`),
local immutable snapshot (`target_snapshot`) and database field name
(`target_user_ids`) distinct.

### Ambiguous non-HTTP lockdown failures (Part 605)

A network timeout or transport/runtime error during Discord `set_permissions`
is an unknown side-effect outcome, not proof that Discord rejected the update.
Calypsa preserves the saved lock state and writes a
`channel_lock_outcome_unknown` or `channel_unlock_outcome_unknown` audit event
with only the exception type. Inspect the live overwrite before retrying or
unlocking; do not remove the recovery record just because the command failed.

### Lockdown help text (Part 606)

Keep generated `;help lockdown` and slash help aligned with the implemented
modes: `full`, `slow [seconds]`, and `disable`. State that commands run
without an extra confirmation step and that global slowmode requires both
`channels.lockdown` and per-channel `channels.slowmode` grants.


## Reaction-role panel validation (Parts 618 and 620)

When creating a role panel in Dashboard → Extended Management → Role management,
fill every option with a label and a distinct role. Reaction panels additionally
require a unique emoji for each option; the Dashboard checks normalized Unicode
emoji and the Discord custom emoji ID before submitting. The API independently
normalizes and checks those same identities, so direct API callers cannot bypass
the duplicate constraint by changing a variation selector, custom emoji name or
animated marker. Buttons and dropdown menus may omit emojis. Invalid Dashboard
options are reported inline and no panel-creation request is sent. Preserve
both client and server checks when changing the workflow.


## RBAC permission grant validation (Part 612)

New role-permission grants are restricted to the canonical 40-key Calypsa
permission catalog. The built-in global `*` wildcard remains on the seeded
Admin role but cannot be newly assigned to arbitrary roles. Unknown, retired
or non-assignable permission strings are rejected when granting, with a
validation error from the shared RBAC service across prefix, slash and Dashboard
API paths. Existing unknown rows are preserved and displayed so an
administrator can review and revoke them; those explicit revocations remain
audited. The application does not silently rewrite stored role policy.


## First-run server initialization (Part 614)

When a selected server shows "Not initialized" / "Awaiting setup", an operator
with security.manage can use the Dashboard's "Initialize Calypsa" action.
The API creates the per-guild settings row with Calypsa enabled and writes an
audit event recording the previous value as null. This does not run a database
migration or alter other guild configuration. Users without security.manage
do not receive the initialization/toggle action.


## Reaction-role panel channel targets (Part 621)

Role panels and legacy Dashboard reaction-role mappings can be created only in
guild text channels (Discord type 0) or announcement channels (type 5). The API
checks the live channel object and guild ownership before writing the Discord
message or adding reaction seeds. Voice, stage, category, forum and thread
channels are rejected with HTTP 422; do not weaken this server-side check when
changing the Dashboard channel picker.


## Self-service role panel channel binding (Part 622)

The bot checks the stored channel ID against the incoming Discord interaction or
raw reaction event before applying a self-service role. Keep this check in both
component and reaction handlers, and keep sibling reaction-role lookups scoped to
the same channel. A mapping with a mismatched message/channel pair must never grant
or remove a role. The check is defense in depth; operators should still correct any
legacy mapping that references the wrong message or channel.


## Concurrent role-panel selections (Part 623)

Reaction, button and dropdown interactions for one member on one panel must share
the same per-member lock. Refresh the member from Discord after acquiring that lock,
then evaluate the current role set and apply the selected change. This is required
for unique-mode panels: simultaneous reaction events must not leave multiple
mutually exclusive roles assigned. Keep the lock scoped by guild, message and user
so unrelated panels and members can still proceed independently.


## Revalidating panel state while processing interactions (Part 624)

Both component and reaction handlers load the persisted panel mappings only after
they acquire the shared per-member selection lock. Keep the active message/channel
binding and selected role checks in this critical section. Do not cache mapping rows
before waiting for the lock and then apply them later: a manager may delete the
panel or remove an option while an interaction is queued. Stale interactions must
fail closed without adding or removing roles.


## Cross-service reaction-role panel deletion locking (Part 625)

The bot's role-selection handlers use one database session for the PostgreSQL
shared transaction advisory lock, current mapping reads and audit emission. The
lock remains held while Discord roles are changed, without reserving a second
connection solely for lock ownership. The Dashboard deletion endpoint takes
the matching exclusive transaction lock while removing mappings and committing the
deletion audit event. It deletes the Discord message only after that commit. If
Discord cleanup fails, the visible message is inert because its mappings are already
gone. Keep the lock name/key identical in both paths. Do not replace the PostgreSQL
transaction-level lock with an in-process `asyncio.Lock`: the bot and Dashboard API
are separate Railway services and do not share Python memory. Non-PostgreSQL test
backends skip the advisory lock.


## Publishing reaction-role panels safely (Part 626)

The Dashboard API must never publish a Discord message with active buttons,
dropdowns or reaction options before its `ReactionRole` mappings are committed.
Create an inert placeholder first. Under the matching exclusive guild/message
advisory lock, insert mappings and the creation audit event, flush to detect DB
errors, then patch the message with its full content/components and seed reactions.
Commit/release the lock only after the interactive message is ready. Bot-side
interactions take a shared lock and therefore wait until the committed mappings are
visible. On failure, roll back and remove the placeholder/partially activated
message; if Discord cleanup fails, the remaining message must be inert because no
mapping was committed.


## Verify cross-service role-panel locks against PostgreSQL (Part 628)

Unit tests that inspect generated SQL are not a substitute for a real PostgreSQL
lock-conflict check. The PostgreSQL integration suite now uses two independent
sessions to prove that a held shared panel lock blocks an exclusive lock attempt,
and that a held exclusive panel lock blocks a shared lock attempt, both using the
same guild/message key. Re-run this integration test when changing the advisory-lock
helper, key construction, transaction scope or driver/session configuration.


## Role-panel creation cancellation (Part 627)

Do not narrow the panel-creation compensation handler to `Exception`. Async task
cancellation can arrive after the Discord message has been activated but before the
PostgreSQL transaction commits. The handler must also cover `BaseException`, attempt
to delete the placeholder/partially activated Discord message, and then re-raise the
cancellation. The database transaction rolls back; if Discord cleanup fails, the
uncommitted mappings still ensure the message is inert.


## Role-panel cancellation regression checks (Part 629)

When changing the role-panel creation sequence or its compensation handler,
run `tests/test_dashboard_reaction_panel_cancellation.py`. The endpoint-level
tests inject cancellation during Discord message activation (PATCH) and
reaction seeding (PUT), then assert that a DELETE is attempted, flushed
uncommitted session work is discarded, and cancellation is re-raised. The
cleanup-failure cases inject an HTTP error for DELETE and verify the cleanup
failure is logged without replacing the original cancellation. A local fake
session checks the route's context-manager rollback contract; the PostgreSQL
integration suite remains the authority for actual database lock semantics
(Part 628).


## Repeated cancellation during role-panel cleanup (Part 630)

The creation compensation path must preserve the original failure/cancellation
even if the best-effort Discord DELETE itself is cancelled. The handler logs
cleanup interruption and re-raises the exception that triggered rollback.
Re-run the Part 629 endpoint tests with `cleanup_error="cancel"` as well as
the HTTP cleanup-error case. If DELETE cannot finish, uncommitted role mappings
remain rolled back, so any leftover Discord message is inert.


## Role-panel cancellation before activation and unexpected cleanup errors (Part 631)

Run `tests/test_dashboard_reaction_panel_cancellation.py` across its FLUSH,
PATCH and PUT cancellation points. FLUSH verifies that a placeholder is removed
even when mappings cannot be persisted and Discord controls were never
activated. The cleanup-error matrix also injects an unexpected runtime
exception in addition to HTTP failure and repeated cancellation. All cleanup
failures must be logged while the original request cancellation remains the
propagated exception.


## Cancellation while deleting a role panel (Part 632)

The delete endpoint commits the removal of panel mappings before calling
Discord. If cancellation occurs during the message DELETE, it retries that
idempotent operation once and then propagates the original cancellation. A
failed retry is logged; the role mappings are already removed, so the remaining
message cannot grant roles. Run
`tests/test_dashboard_reaction_panel_deletion_cancellation.py` when changing
this sequence. Confirm the test covers both successful and failed retries.


## Real PostgreSQL role-panel rollback test (Part 633)

Run `tests/test_dashboard_reaction_panel_cancellation_postgres.py` in the
PostgreSQL CI job after migrations are upgraded. The test uses a real
AsyncSession and advisory lock, cancels after the mappings and creation audit
event have been flushed, then queries through a new session to verify both
sets of rows were rolled back. It covers cancellation during message PATCH
and reaction PUT. The local fake-session test remains a fast unit-level
guard; this integration test is the proof of the actual production database
transaction behavior.


## PostgreSQL verification for role-panel deletion cancellation (Part 634)

Run `tests/test_dashboard_reaction_panel_deletion_cancellation_postgres.py`
after the migration chain is applied. It seeds a real panel mapping, calls the
actual Dashboard DELETE route under the PostgreSQL exclusive advisory lock,
cancels the first Discord request and checks the second attempt. A fresh
session must observe zero remaining ReactionRole mappings and one committed
deletion audit event, regardless of whether the retry succeeds. This confirms
that interrupted external cleanup cannot reactivate the panel.


## Retry a role-panel message after mapping removal (Part 635)

If the first Discord DELETE fails after role mappings are committed as deleted,
the Dashboard can retry the same delete action. The API uses the existing
`reaction_role_panel_deleted` audit event to recover the original channel ID
when no mappings remain, then repeats the idempotent Discord DELETE without
adding another audit row. This keeps the UI retry button useful while the panel
remains inert. A request for a message with neither mappings nor a deletion
audit record still returns 404.


## Dashboard retry interaction for failed panel deletion (Part 636)

Run the DashboardExtensions interaction test that simulates a first DELETE
response of 502 followed by success. The published panel should remain visible
after the error, keep its Delete panel action enabled once the request finishes,
and accept a second explicit click. The test checks exactly two DELETE calls;
the Dashboard must not automatically replay a mutation.


## Operator guidance after a failed role-panel message DELETE (Part 637)

A 502 after mapping removal now explains the correct recovery order: click
Delete panel again to retry the idempotent Discord DELETE; manually delete the
Discord message only if Discord continues to be unavailable. The API unit test
and Dashboard interaction test assert the retry instruction is present.


## Follow-up retry after cancelled panel deletion (Part 638)

The PostgreSQL deletion-cancellation integration test also exercises the full
recovery sequence: first Discord DELETE is cancelled, the handler's immediate
retry fails, and a later Dashboard DELETE call uses the committed deletion
audit event to recover the channel and finish cleanup. Check that the final
database state has no panel mapping and exactly one deletion audit record.


## Failed role-panel publication with failed placeholder cleanup (Part 639)

If panel activation fails and Discord also rejects the compensating DELETE,
the Dashboard API returns HTTP 502 with the target channel ID and temporary
message ID. Open that channel and manually delete the identified placeholder.
The database transaction has rolled back, so no role mappings were committed
and the leftover message cannot grant roles. Do not retry Publish blindly
until the placeholder is removed; use the explicit error details to clean it
up first. Cancellation continues to propagate unchanged after best-effort
cleanup.


## RBAC permission selection (Part 640)

The `/role permission` autocomplete returns no more than 25 suggestions
because Discord caps autocomplete responses at 25 choices. This does not mean
the RBAC catalog is missing entries. Type a namespace (for example
`moderation.`) or additional permission text to filter across all registered
keys. For the complete catalog, use `/permission-catalog` or
`;permission-catalog`; each command displays 20 keys per page. The slash
option description now calls out this distinction.


## Cancellation during failed role-panel publication cleanup (Part 641)

If the initial Discord activation PATCH fails and the compensating DELETE is
cancelled, the API now propagates that cancellation instead of converting it
to the Part 639 HTTP 502 manual-cleanup response. The uncommitted database
transaction still rolls back. A normal Discord HTTP/runtime cleanup failure
continues to return channel/message IDs and manual-cleanup instructions. This
distinction prevents task cancellation from being silently swallowed.


## Open a published role panel from Extended Management (Part 642)

Each published role panel now has an "Open in Discord" link next to its
channel/message details. It opens the exact message in a new browser tab so
an operator can inspect the live reactions, buttons or dropdown before
choosing Delete panel. The link is generated only when the guild, channel and
message identifiers are numeric snowflakes. Delete panel remains an explicit
separate action; opening the link never mutates the server.


## Per-member role-panel selection lock lifecycle (Part 643)

The bot serializes button, dropdown and reaction events for the same
member/panel key. Its in-process lock registry tracks both the active holder
and queued waiters. A waiter cancelled before acquisition decrements its
reference count; the registry entry remains until the final holder/waiter
exits. This is required because `asyncio.Lock.locked()` alone does not report
queued waiters during the owner-to-waiter hand-off. PostgreSQL advisory locks
remain the cross-service boundary against Dashboard panel deletion.


## Complete panel listings in Dashboard role lifecycle (Part 644)

The roles/lifecycle API limits the list to 100 newest panel groups, not 100
individual mapping rows. It fetches every option for each selected panel, so
a panel with 25 options is never partially displayed. Legacy reaction-role
mappings are queried separately with their own 100-row cap. The API regression
test covers more than 100 panel mappings and confirms complete options plus
legacy visibility.


## Legacy reaction mapping visibility guard (Part 645)

The Dashboard legacy reaction-mapping list excludes the entire
`__calypsa_` internal namespace, not only the panel prefixes currently
recognized by the frontend. This prevents unknown or future internal panel
rows from appearing as if they were manually configured legacy mappings.


## Dashboard channel management (Part 646)

Extended Management can queue per-channel lock/unlock and text-channel
slowmode for operators with the corresponding `channels.lock`,
`channels.unlock` or `channels.slowmode` permission. The API verifies the
channel belongs to the selected server and is a supported Discord channel
type, then creates one `channel_action` job and audit event. Mutation
requests are not retried by the Dashboard and jobs are created with one
attempt: operators should inspect job status before taking any manual action.
The bot rechecks current membership, Calypsa RBAC and Discord Manage Channels
permissions before the Discord operation. The original overwrite is saved
before locking and restored by unlock. Server-wide lockdown, unlock-all and
purge remain bot-command workflows.


## Dashboard message purge (Part 647)

Operators with `channels.purge` can queue a purge of 1–100 messages from a
text or announcement channel. The UI and API both require the exact phrase
`PURGE {amount}` (for example, `PURGE 10`). The phrase is validated but is
not persisted in the queued job. The bot rechecks membership, Calypsa RBAC,
Discord Manage Messages and Read Message History before deletion. Jobs have
one attempt and are never automatically replayed. If Discord rejects a purge
after an uncertain partial deletion, the worker marks the job
`delivery_unknown`; inspect the channel and job record before considering
any manual follow-up.


## Dashboard server-wide lockdown (Part 648)

Operators with `channels.lockdown` can queue three server-wide actions from
Extended Management:
- Full: type `LOCKDOWN FULL`.
- Global slowmode: choose 0–21600 seconds and type
  `LOCKDOWN SLOW {seconds}`.
- Disable/restore: type `LOCKDOWN DISABLE`.

These are durable single-attempt jobs. The phrase is validated at the API
boundary but is not persisted. The live bot rechecks current server membership
and `channels.lockdown`, and still checks Discord Manage Channels on each
channel. The bulk operation uses the lockdown permission as an explicit
alternative to the underlying per-channel lock/unlock/slowmode permission;
that alternative is not available for ordinary per-channel actions. Inspect
the queued job before manual intervention; partial or ambiguous bulk outcomes
are marked `delivery_unknown` rather than automatically replayed.


## Ambiguous channel mutation outcomes (Part 649)

Discord can apply a channel lock, unlock or slowmode change even when the
request times out or returns a server error. Calypsa records these as
`delivery_unknown`; slowmode uncertainty also writes a
`channel_slowmode_outcome_unknown` audit entry. Unexpected non-domain
exceptions after a channel-action handler starts (including transport or
persistence errors) are also treated as unknown because the Discord change
may already have been applied. Bulk lockdown operations with partial
completion are likewise marked unknown. These jobs are never automatically
replayed. Inspect the affected channels and their saved lock state before
taking any manual action. A definite Discord 4xx rejection is recorded as a
terminal failure, not as an unknown outcome. Only resolve or retry an unknown
job after independently confirming whether Discord applied the requested
change.


## Expired external-action worker leases (Part 650)

The worker records a durable `delivery_started_at` marker before invoking
registered external-effect handlers. If a worker lease expires after that
marker is present, Calypsa records the job as `delivery_unknown` and will not
automatically claim it again. This applies to messages, moderation, channel
mutations, role/security actions, structure recovery, voice tests, poll and
giveaway creation, and ticket closure. Inspect the remote state and job audit
record before resolving the job. An expired job whose external-effect marker
was never committed remains safe for worker recovery because the handler had
not crossed the recorded side-effect boundary.


## Definite external-action failures (Part 651)

When the worker classifies a response as a definite terminal rejection (for
example, a Discord 4xx permission rejection), the job is now marked
`failed` immediately even when its configured attempt budget is greater than
one. It is not re-queued. This differs from `delivery_unknown`, which means
the remote side may have applied the change and requires inspection before
manual resolution. Only transient errors explicitly classified as
non-terminal remain eligible for bounded retries.


## Resolve ambiguous jobs in Dashboard (Part 652)

The Scheduled Jobs panel uses message-specific resolution choices only for
`send_message` jobs: mark delivered after verifying the message exists, or
accept duplicate risk before retrying. For every other external-effect job,
the panel instead offers "Mark applied" or "Retry (verified not applied)".
Choose the first only after independently verifying the action was applied;
choose the second only after verifying it was not applied. The scheduler
service enforces this job-type/action pairing and records the operator
resolution in the audit log. Prefix users can use
`<prefix>schedule resolve <job_id> sent|retry|applied|not_applied <confirmation>`;
choose `sent`/`retry` only for messages and `applied`/`not_applied` only
for other external actions. Do not use an unknown-outcome retry simply as a
generic retry button.

## Ambiguous poll and giveaway creation (Part 654)

Dashboard-created polls and giveaways publish the announcement to Discord before
the worker finishes adding reactions and persisting the corresponding database
record. A worker error after the durable external-effect start marker can therefore
mean that the announcement exists even when the job did not complete. Calypsa now
records unexpected errors for these job types as `delivery_unknown`; it will not
automatically retry them. Inspect the target channel and the job/audit record before
manually resolving the outcome. Mark the action applied only when the announcement
exists; queue it again only after verifying that no announcement was created.
Preflight `SchedulerError` validation failures remain terminal `failed` jobs.

## Ambiguous ticket-close outcomes (Part 655)

Ticket closure commits the closed ticket record before deleting the Discord channel.
If Discord times out or returns an unexpected error, the job is `delivery_unknown`.
Inspect both the persisted ticket and the Discord channel before resolving it:
- If the channel is already absent, mark the action applied.
- If the channel still exists, resolve as not applied; the worker will resume the
  persisted closed ticket at channel deletion and will not post the transcript again.
An open ticket still follows the normal archive-and-close sequence. Validation errors
before the external operation remain terminal `failed` jobs.

## Ambiguous scheduled moderation outcomes (Part 656)

The moderation service records a case as unknown when Discord times out or returns
a server error that may have arrived after the action was applied. The worker preserves
that state as `delivery_unknown`; it does not clear the start marker or expose the job
as a generic failed-job Safe retry. Inspect the member's current Discord state and the
linked moderation case before any manual resolution. Definite authorization, validation
and rejected-action failures remain terminal `failed` jobs.

## Partially completed softban actions (Part 657)

A softban consists of a Discord ban followed by an unban. If the ban succeeds but
the unban is rejected or cannot be confirmed, Calypsa records the moderation case
as `partial` and raises `ModerationPartialOutcome`. Scheduled jobs remain
`delivery_unknown`; do not use a generic retry. Inspect the linked moderation case
and the member's current ban state. Complete the necessary manual reconciliation
before marking the scheduled job applied. Only re-queue after verifying that the
original operation is safe to repeat. The outcome and operator decision remain in
the moderation and scheduler audit trails.

## Partial timed mute outcomes and direct-command recovery (Parts 658–659)

Timed role-mute and role-unmute operations may persist a `partial` moderation case
when Discord cannot confirm the role update. Calypsa raises `ModerationPartialOutcome`
for these cases. The expiry record remains available for safe cleanup, or an immediate
expiry retry is queued for an unmute that could not be confirmed. Inspect the member's
current role state and the linked moderation case before manually repeating the action.

Prefix and slash moderation commands now report definite denials separately from
unknown and partially completed outcomes. An unknown result is not evidence that
Discord rejected the action. Always inspect the Discord state and moderation case
before deciding whether another moderation attempt is safe.


## Community greetings

Extended Management users with `community.manage` can configure per-guild
welcome, leave and first-boost announcements, plus an optional welcome DM.
Set a destination channel and a non-empty template to enable that message;
clear either field to disable it. Only guild text and announcement channels
are accepted. The live bot role needs View Channel and Send Messages in each
destination, and members must allow DMs for the optional private greeting.

Supported placeholders are `{user}`, `{mention}`, `{username}`,
`{display_name}`, `{server}`, `{member_count}`, `{user_id}`,
`{server_id}`, and `{account_created}`. Only `{mention}` creates a
member ping for welcome/boost; role, everyone and here mentions are suppressed.
Leave announcements never ping the departed member. Welcome DMs suppress all
mentions. Bot accounts are excluded from public welcome messages by default.
Delivery failures are logged and do not block the rest of the member lifecycle
processing.


## Invite tracking

Invite attribution appears in Extended Management under Community management.
The Calypsa bot needs Discord's **Manage Server** permission to fetch invite
use counts. Without it, joins are still recorded as `unknown`; the Dashboard
does not guess an inviter. A join is attributed only when exactly one invite
code increases by exactly one since the previous snapshot. Multiple invite
increments or a delta greater than one are shown as `ambiguous`, which can
occur during simultaneous joins or after a gateway/API interruption.

The tracker stores invite codes, inviter IDs, use-count snapshots, the joined
member ID and account-creation/join timestamps in guild-scoped tables. It does
not put invite codes or member-to-inviter mappings in the audit event details.
Vanity invite attribution is not included in this initial implementation.


The Community management panel also shows a top-inviter leaderboard. It counts
only confirmed single-use invite increases; ambiguous/unknown events are
excluded, so leaderboard counts may be lower than total member joins.


Invite create/delete events are received through the Discord invite gateway
intent, which Calypsa enables automatically. The bot still needs Manage Server
permission for the REST invite-use list; the gateway intent does not replace
that permission.


The Invite activity list also flags accounts created fewer than seven full
days before joining. This is an informational review signal, not proof that an
account is fake; it never triggers automatic moderation. Missing or
inconsistent timestamps are reported as unavailable.

## Invite Tracker command behavior (Part 672)

- invites (or /invites) shows the caller's confirmed invite count and up to five recent joins.
- Supplying another member is restricted to users with community.manage.
- invite-leaderboard (or /invite-leaderboard) shows the top ten inviters for the current guild.
- Only confirmed single-use invite increments count. Ambiguous and unavailable invite reads are deliberately excluded; the command does not reconstruct historical counts from Discord.
- Invite counts begin when Calypsa's durable invite tracker is enabled and a valid baseline exists. A zero count does not imply that a member has never invited anyone before tracking started.

## Invite Tracker help discovery (Part 673)

- `;help` lists `;invites` and `;invite-leaderboard` under Community.
- `;help invites` shows the invite statistics usage and description; `;invite-stats` remains an alias for the stats command.
- Slash help lists `/invites` and `/invite-leaderboard` under Community.

## Community social hardening (Part 678)

- Starboard reaction processing uses a database-native atomic upsert for the guild/message key, avoiding broad IntegrityError recovery and lost insert races.
- Prefix `;counter remove <id>` rejects non-numeric and non-positive IDs cleanly.
- Starboard settings has a dedicated channel lookup index added by migration `0065_starboard_channel_index`.


## Read-only information commands (Part 679)

- `;serverinfo` / `/serverinfo` shows server owner, creation time, members, channels, roles, boosts, verification and available server features.
- `;userinfo [member]` / `/userinfo [member]` shows account creation, server join time, bot status and current roles for a member of the current server.
- `;roleinfo <role>` / `/roleinfo <role>` shows role position, managed/hoisted/mentionable flags, cached member count and enabled permissions.
- `;channelinfo <channel>` / `/channelinfo <channel>` shows channel type, category, creation time and applicable channel settings.
- `;membercount` / `/membercount` shows Discord's current guild member total. Human/bot splits are displayed only when the gateway member cache is fully chunked.
- These commands are read-only, guild-scoped and do not expose private account information or require Dashboard configuration.


### Persistent member roles (Part 680)

Use `;roles persist add @member @role` to remember a member/role assignment across a leave and later rejoin. Use `;roles persist remove @member @role` to stop restoring it and `;roles persist list [@member]` to inspect the current mappings; the slash equivalents are under `/roles persist`.

Persistent mappings are configuration, not a live role-grant bypass. Calypsa rechecks the target guild, Manage Roles, bot hierarchy and the actor's role hierarchy when configuring a mapping, and rechecks the bot hierarchy again when restoring a role after a rejoin. Deleted or unmanageable roles are retained as mappings but skipped during reapplication so the record remains auditable and can be repaired later.


## Persistent member roles (Part 680)

- This opt-in feature is disabled by default. Enable it with `;roles snapshots enable`, `/roles snapshots enable`, or Extended Management → Role management → Persistent member roles.
- Check configuration and stored snapshot count with `;roles snapshots status` or `/roles snapshots status`.
- Disable capture/restoration with `;roles snapshots disable` or `/roles snapshots disable`. Disabling retains existing snapshots; it does not delete member data.
- Remove one stored member snapshot with `;roles snapshots clear <member_id>` or `/roles snapshots clear <member_id>`.
- Only normal roles below Calypsa's highest role are eligible. @everyone, managed/integration roles, temporary roles, and roles carrying administrative or moderation-sensitive permissions are never restored.
- Members with an active quarantine decision, or whose quarantine lookup failed, do not receive their historical roles. Blacklisted members are still handled by the existing blacklist enforcement path before role restoration.
- Audit events: `persistent_roles_enabled`, `persistent_roles_disabled`, `persistent_member_roles_captured`, `persistent_member_roles_restored`, `persistent_member_roles_cleared`.
- Migration `0069_persistent_member_role_snapshots` (down-revision `0068_lockdown_slowmode_backups`) creates only the setting and snapshot tables. It does not modify existing role, moderation or community data.


- Persistent member-role snapshots exclude the configured quarantine role and the member's historical quarantine role, even if the quarantine record has been released. Temporary role assignments remain excluded from capture and restoration too.
