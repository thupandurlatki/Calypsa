# Calypsa Implementation Roadmap

## Delivery principles

- Implement in reviewable phases; do not claim a feature exists until it is implemented and tested.
- Keep secrets in deployment environment variables, never source control.
- Enforce Discord permissions and hierarchy in addition to Calypsa's own RBAC.
- Persist long-running jobs and important records; do not rely on process memory.
- Prefer safe defaults, audit trails, explicit confirmation, and recoverable operations.
- Preserve existing repository placeholders such as `.gitkeep`.

## Phases

1. **Foundation:** package layout, configuration, startup/shutdown, logging, CI and tests.
2. **Persistence:** PostgreSQL, SQLAlchemy, migrations, repository/service boundaries.
3. **Authorization:** guild configuration, RBAC, trusted roles, exemptions, permission checks.
4. **Moderation:** warn, timeout, mute, kick, ban, softban, massban, cases and staff statistics.
5. **Channel management:** purge, lock, slowmode, lockdown and panic workflows.
6. **Audit logging:** message, member, staff, voice, server and invite events.
7. **AutoMod:** configurable keyword, link, mention, emoji and attachment policies.
8. **Security:** anti-spam, anti-phishing, anti-raid, anti-nuke and honeypot controls.
9. **Role lifecycle:** autorole, reaction roles and temporary roles.
10. **Community utilities:** giveaway, tickets, polls, suggestions, AFK and reports.
11. **Advanced moderation:** warning escalation, private case notes, configurable AutoMod actions and member controls.
12. **Backup/recovery:** server configuration snapshots, validation and restore safeguards.
13. **Automation:** durable scheduler, approval workflows and smart moderation assistance.
14. **Dashboard:** FastAPI API and React/TypeScript web application.
15. **Operations:** health checks, metrics, alerting, safe mode and disaster recovery.
16. **Release:** integration tests, security review, deployment runbooks and production rollout.

## Current milestone

The maintained development and Railway production source is `main`; `feat/core-foundation` is a historical ancestor, not the active source branch. The foundation, async SQLAlchemy persistence, Alembic migrations, guild-scoped RBAC and managed-role hierarchy described below are implemented and maintained on `main`. Phase 4 has its initial moderation service and durable case records in place.
Phase 5 includes purge, reversible channel lock/unlock, slowmode,
confirmation-gated lockdown and emergency panic commands. Guild-only slash
commands for warn, timeout, mute, kick, ban, softban, case history, staff
statistics and bounded massban are implemented. Native Discord timeout remains
the default mute path; the separate configurable role-based mute workflow is
also implemented (Part 219), with restart-safe expiry (Part 220), manual safety
recovery (Part 222), and serialized assignment changes (Part 223). Massban now
uses durable two-person approval by default, with the explicit `moderation.massban.bypass_approval` permission for direct execution (Part 452); live Discord guild/channel
integration testing remains a planned follow-up. The Dashboard API and frontend are deployed, and the Discord OAuth
flow is production-verified: `/health/auth-ready` returns HTTP 200, sign-in
creates a valid session, and manageable server discovery is working.

The moderation service currently supports warn, timeout/mute, kick, ban and softban,
plus staff statistics grouped by moderator and action. Staff statistics include
completed and partial cases. It checks Calypsa RBAC, Discord actor/bot permissions, Discord role hierarchy,
target exemptions, and writes pending/completed/failed case states. Case number
allocation uses a PostgreSQL row lock and upsert.


## Phase 6 progress

The initial audit foundation now persists metadata for message deletion/edit and bulk
deletion, member join/leave/update, voice-state changes, channel and role lifecycle
changes, guild setting changes, and invite creation/deletion. Optional per-guild
notification delivery can be configured with the /audit command group. Audit history
is permission-gated through logs.view; notification configuration requires logs.manage.
Message body text is deliberately not stored. Database migration 0005 is required.
Moderation-case, Discord role and channel staff-action correlation, configurable
per-guild history retention, bounded metadata-only CSV export, and private audit
history lookups are implemented. Live Discord integration verification remains
outstanding.


## Phase 8 progress — Security monitoring

Initial security monitoring is implemented in migration `0008_security`:
- Per-guild anti-raid settings and sliding-window join-burst detection.
- Anti-nuke correlation for channel deletion, role deletion and role permission changes using Discord audit logs.
- Configurable honeypot channel; non-allowlisted messages are deleted and logged.
- Per-guild trusted-member allowlist, alert destination and persistent incident history.
- Permission-gated prefix commands under `security`.

Safety boundaries: anti-raid and anti-nuke currently alert only. They do not automatically
lock the server, ban administrators, or mass-quarantine members. This avoids irreversible
or false-positive actions while audit attribution and recovery workflows mature.
The in-memory event windows are per process and are not distributed across multiple bot
replicas. A shared event store, anti-phishing intelligence feeds, configurable escalation,
and recovery-oriented anti-nuke actions remain future work. Honeypot enforcement requires
Manage Messages; anti-nuke attribution requires View Audit Log. All security controls are
disabled by default and require `security.manage`.


## Phase 10 progress — Community utilities

Migration `0010_community` adds persistent guild community settings, polls, suggestions, reports and AFK statuses.
- Reaction polls support 2–10 options and durations up to seven days, with persisted metadata and result lookup.
- Suggestions route to a configured channel and support staff review states: approved, rejected and considering.
- Member reports route to a configurable staff channel, persist with actor/target/channel/message metadata, and can be resolved by staff with durable resolver/timestamp metadata and audit attribution (Part 738).
- AFK statuses persist across restarts, clear when the member next speaks, and notify users who mention an AFK member.
- All user-facing bot messages and command descriptions remain English.

Trusted members receive community submission permissions; staff configuration and suggestion review require `community.manage`. Report-channel access must be restricted by server administrators. Reaction-based giveaway creation, entrant management, durable drawing and rerolls are implemented in Phase 10 Part 2 and later concurrency/worker-safety Parts. Private ticket setup/open/close and transcript archival are implemented; staff report resolution is implemented in Part 738. Interactive ticket panels are implemented in Part 745; richer poll closing is implemented in Parts 739 and 743.


## Phase 10 Part 2 progress — Giveaways and tickets

Migration `0011_giveaways_tickets` adds persistent giveaway records, entrant/winner
history, ticket configuration and closed-ticket transcripts. Prefix commands:
- `giveaway start <minutes> <winners> <prize>` and `giveaway reroll <id>`.
- `ticket setup <category> <staff_role> [transcript_channel]`,
  `ticket open [reason]`, and `ticket close`.

Giveaways use 🎉 reactions, are drawn by a background worker and resume after restarts.
Rerolls exclude every previous winner, not only the immediately preceding draw.
Tickets create private channels for the opener and configured staff role; closing
stores a bounded transcript and optionally posts it to the staff transcript channel.
All bot-facing text remains English. Live Discord permissions and production
migration execution still require deployment verification.


## Phase 11 — Advanced moderation (Part 1)

Migration `0012_moderation_blacklist` introduces persistent guild-scoped blacklist entries.
Authorized administrators can add, remove and list entries using prefix commands.
Adding a currently present member attempts an immediate ban; listed accounts are
automatically banned on subsequent joins when the bot has Ban Members permission.
All changes are recorded in the audit log. Removing a blacklist entry does not
automatically unban the account. Warning escalation policies and private case notes
are implemented in Phase 11 Part 2; configurable per-rule AutoMod punishment actions
are implemented in Phase 11 Part 3. Additional member-control workflows remain future work.


### Command interface parity

Added slash-command counterparts for prefix-only account-age quarantine, security monitoring and allowlist, Discord role lifecycle, community configuration/review, suggestions, reports, polls, AFK, giveaways, tickets, and server blacklist. Existing moderation, channel, RBAC, audit, and AutoMod commands retain their prefix and slash interfaces. Added registration tests for the new slash groups and nested subcommands.


## Phase 11 — Advanced moderation (Part 2)

Migration `0013_warning_escalation_notes` adds:
- Per-guild warning escalation policies, disabled by default. Administrators can configure a rolling warning threshold, window (1–90 days), and timeout duration (1–40,320 minutes).
- When a completed warning reaches the configured threshold, Calypsa creates a separate durable timeout case and applies the timeout only if the issuing moderator has Calypsa and Discord timeout permissions and the bot has the required permission and role hierarchy. A target receives at most one automatic escalation within the configured rolling window.
- Private staff notes attached to moderation cases, with author and timestamp metadata. Notes are visible only through permission-gated staff commands.
- Prefix commands: `warnings status`, `warnings configure <threshold> <timeout_minutes> [window_days]`, `warnings disable`, `case-note <case_number> <note>`, and `case-notes <case_number>`.
- Slash equivalents: `/warnings status`, `/warnings configure`, `/warnings disable`, `/case-note`, and `/case-notes`.
- Dynamic prefix and slash help categorizes and discovers these commands automatically.

Warning escalation is disabled by default and does not bypass actor permissions, Discord permissions, role hierarchy, or existing moderation exemptions. The policy does not retroactively punish members for existing warnings; a new completed warning must reach the threshold. Apply migration `0013_warning_escalation_notes` before enabling the feature in production.

Configurable per-rule AutoMod punishment actions are implemented in Part 3. Remaining Phase 11 work includes additional member-control workflows and further integration verification.


## Phase 11 — Advanced moderation (Part 3)

Migration `0014_automod_action_policies` adds per-guild, per-violation AutoMod actions.
- Supported violation types: `anti_spam`, `invite_link`, `anti_link`, `keyword`, `blocked_domain`, `mention_spam`, `emoji_spam`, and `attachment_limit`.
- Actions are `delete` (default) or `timeout`. Timeout policies require a duration between 1 and 40,320 minutes.
- Prefix commands: `automod actions` and `automod action-set <rule_type> <delete|timeout> [timeout_minutes]`.
- Slash equivalents: `/automod actions` and `/automod action-set`.
- Automated timeouts create durable moderation cases and audit records. Enforcement checks the bot's Moderate Members permission and role hierarchy. When these checks fail, the incident is recorded as skipped rather than attempting an unauthorized action.
- Existing guilds retain delete-only behavior unless an administrator explicitly configures a policy. AutoMod bypass and exemption rules continue to apply before enforcement.

Apply migration `0014_automod_action_policies` before configuring these actions.

## Phase 12 — Backup & Recovery (Part 1)

Migration `0015_guild_backups` adds immutable, per-guild configuration snapshots with schema version and SHA-256 integrity checksum. The explicit allowlist includes Calypsa configuration for RBAC, AutoMod, security, role lifecycle and community destinations/policies. Message bodies, transcripts, reports, moderation cases/notes and secrets are excluded. Prefix and slash commands provide create, list and verify. Restore is withheld until dry-run previews, confirmation binding, Discord hierarchy checks, non-destructive defaults and audit logging are implemented and tested.

### Phase 12 — Backup & Recovery (Part 2)
- [x] Read-only restore preview for verified snapshots, exposed through prefix and slash commands.
- [x] Per-table counts for rows that could be added, unchanged rows, and conflicting existing records.
- [x] Preview is guild-scoped and performs no writes; conflicting existing records are never overwritten.
- [x] One-time, expiring, actor-bound restore confirmation and audited additive restore (completed in Parts 3–5).
- [x] Supported deleted-channel/role snapshots and manual, actor-bound, confirmation-gated structure recovery (Parts 72–78); automatic anti-nuke remediation remains intentionally alert-only.


### Phase 12 — Backup & Recovery (Part 3)
- [x] Add persistent restore authorization records bound to guild, actor, backup checksum and preview fingerprint.
- [x] Bind confirmation to a canonical digest of every current configuration row, invalidating authorization after any edit, insertion or deletion.

- [x] Generate cryptographically random one-time tokens; persist only token hashes.
- [x] Enforce short expiry (60–900 seconds; 5-minute default) and atomic one-time consumption to prevent replay.
- [x] Audit authorization creation and consumption.
- [x] Implement transaction-scoped additive-only restore service with conflict refusal, generated role-ID remapping, no overwrite/delete behavior and atomic audit/authorization writes (caller-managed transaction).
- [x] Add database integration tests for full rollback, foreign-key remapping, injected mid-restore failure, actor/guild/token/expiry rejection, and concurrent confirmation.
- [x] Expose private request/confirm commands after transaction and permission safeguards were implemented.
- [x] Re-check backup permissions inside restore transactions; enforce prefix token-message deletion and ephemeral slash responses.
- [x] Bound backup payload size and per-guild retention; clean expired restore authorizations in bounded batches.
- [x] Verify unit tests on Python 3.11, 3.12 and 3.13, plus PostgreSQL restore integration tests in CI.

Phase 12 additive configuration restore and opt-in deleted-channel/role structure recovery are implemented. Automatic anti-nuke remediation remains intentionally manual and alert-only.


## Phase 13 — Automation (Part 1)

Migration `0017_scheduled_jobs` adds the durable scheduler persistence layer.
- [x] Guild-scoped scheduled-job model with JSON payload, bounded payload size, attempts, status, timestamps, and optional idempotency key.
- [x] Database-backed job enqueue and due-job claiming with PostgreSQL `FOR UPDATE SKIP LOCKED` for multi-worker safety.
- [x] Expiring worker leases and random lease tokens; stale leases can be reclaimed after a worker crash.
- [x] Lease-token-gated completion/failure so an expired worker cannot finalize a job after another worker has reclaimed it.
- [x] Bounded exponential retries, terminal failure state, and creator/guild-scoped cancellation.
- [x] Unit coverage for due-time filtering, lease recovery, stale-token rejection, retries, cancellation scope and payload validation.
- [x] Register the built-in `send_message` handler from a fixed allowlist; validate guild/channel binding and content length, and disable user/role/everyone mentions.
- [x] Integrate a supervised worker task into the Discord bot's ready/shutdown lifecycle; stop it before disposing the database engine.
- [x] Claim bounded batches, commit leases before dispatch, and finalize each job in a separate transaction.
- [x] Reject unknown job types without importing or executing payload-provided code.
- [x] Document bounded retry semantics and the explicit `delivery_unknown` safety state for ambiguous Discord sends.
- [x] Add worker tests for allowlisted dispatch, unknown job rejection, cross-guild channel binding and message validation.
- [x] Add prefix and slash commands for schedule create/list/cancel.
- [x] Require `automation.schedule` to create/list/cancel; grant cross-creator inspection/cancellation only through `automation.manage`.
- [x] Scope every lookup and cancellation to the current guild; ordinary users can inspect and cancel only their own pending jobs.
- [x] Require explicit timezone-aware ISO-8601 timestamps bounded to 30 seconds–365 days ahead.
- [x] Validate announcement content length (1–2,000 characters) before enqueue and disable mentions at delivery.
- [x] Add tests for timestamp parsing, timezone requirement, scheduling bounds, guild-scoped listing and manager cancellation.
- [x] Add delegated scheduling approval workflow with separate request/review permissions, self-approval prevention, audit events and transactional state transitions.

The worker dispatches only registered handlers. Job payloads are validated data, never executable instructions. Generic handlers retain bounded at-least-once retries; Discord message sends use a durable delivery boundary and stop in `delivery_unknown` rather than risk blind duplicate sends.


### Phase 13 Part 4 — Delegated scheduling approvals

Implemented: delegated request permission, reviewer permission, pending approval state, prefix/slash request listing and approve/reject commands, reviewer metadata, requester self-approval prevention, guild-scoped row-locked single-use transitions, lifecycle audit events, and migration `0018_schedule_approvals`. Approval changes a request to the worker's existing `queued` state; rejection remains terminal and cannot be claimed.

Validation: service-level tests cover self-approval rejection, cross-guild rejection, duplicate review rejection, successful approval, audit event creation, and terminal rejection. Full CI must pass before this part is considered verified.


### Phase 13 Part 5 — Scheduled message delivery safety

Implemented: delivery-start marker committed before the Discord API call; persisted Discord message ID and delivery timestamp on success; terminal `delivery_unknown` state when a started send loses its lease or returns an ambiguous network/server error; audit events; no automatic retry of uncertain message sends; prefix/slash job lists expose receipts and uncertainty. Migration: `0019_schedule_delivery_state`.

Trade-off: Discord API side effects cannot be atomically committed with PostgreSQL. To avoid duplicate announcements, ambiguous sends are not retried automatically; operators must inspect the destination channel before recreating them. Generic registered handlers retain bounded at-least-once retries.



## Phase 14 — Operational Observability (Part 13): Command outcome metrics

- [x] Track prefix and slash command success/error outcomes in a bounded in-memory rolling 60-second window.
- [x] Expose total successful commands, framework-level errors and success rate through the existing `status` prefix and slash commands.
- [x] Keep command outcome metrics process-local and non-persistent; restarting the bot resets the window without adding database load or migrations.
- [x] Preserve existing command latency metrics, status permission checks (`logs.view`), dynamic help discovery and prefix/slash status parity.
- [x] Add tests for rolling-window expiry, success/error totals, success-rate calculation and status rendering.

Outcome semantics: success means the Discord command framework completed the invocation; errors are invocations routed to the prefix or slash error handler. Business-level denials intentionally handled inside a command are counted as completed invocations, not framework errors.



## Phase 14 — Operational Observability (Part 14): Per-command latency breakdown

- [x] Tag rolling command latency samples with the registered prefix/slash command name.
- [x] Preserve compatibility with existing two-field latency samples and existing aggregate count/average/maximum metrics.
- [x] Expose the three slowest command averages (with sample count and maximum) in the existing shared status snapshot.
- [x] Capture command names for both successful and failed prefix/slash invocations.
- [x] Keep samples bounded and process-local; do not persist command arguments, message content, user IDs or guild IDs.
- [x] Test grouping, ordering, rolling-window expiry, legacy sample compatibility and status rendering.


## Phase 14 — Operational Observability (Part 15): Actionable health assessment

- [x] Derive the shared status state from required-service health and conservative runtime warning thresholds.
- [x] Flag severe gateway/database latency, event-loop scheduling delays, database pool overflow, and sustained command framework error rates.
- [x] Require at least five command outcomes before an elevated error-rate warning can affect health state, avoiding misleading alerts from sparse samples.
- [x] Keep health assessment read-only and compatible with older snapshots that omit newer telemetry.
- [x] Surface concise warning reasons in the existing shared prefix/slash status output.
- [x] Add tests for each degradation signal, healthy/legacy snapshots, sparse command errors, and unavailable optional metrics.

Thresholds: gateway and database latency >1,000 ms; event-loop current/average lag >250 ms or 60-second peak >1,000 ms; any database pool overflow; command error rate >=20% after at least five observations. These are conservative status indicators, not paging alerts or automatic remediation.


## Phase 14 — Operational Observability (Part 16): Health transition alerts

- [x] Add opt-in owner-only Discord DM notifications using `HEALTH_ALERT_OWNER_ID`; unset by default.
- [x] Reuse the shared health snapshot and warning thresholds from Part 15.
- [x] Notify on a transition into Degraded and send an immediate recovery notification when health returns to Operational.
- [x] Suppress duplicate degraded notifications with a 15-minute cooldown; failed DM delivery does not mark an alert as sent.
- [x] Keep alerts process-local and read-only: no automatic moderation, lockdown, database writes or migrations.
- [x] Start the monitor with the Discord ready lifecycle and cancel it cleanly during shutdown.
- [x] Validate the optional recipient ID and cover state transitions, cooldown and configuration with tests.

Automatic health DMs are disabled unless an administrator explicitly sets `HEALTH_ALERT_OWNER_ID` to the intended Discord user ID in the deployment environment. Discord DM privacy settings may prevent delivery; failures are logged and do not affect bot operation. Prefix/slash status continues to use the same health calculation and remains permission-gated by `logs.view`.


## Phase 14 — Operational Observability (Part 17): Queued audit notification delivery

- [x] Persist audit events first, then enqueue their Discord notification instead of awaiting a network send inside the event handler.
- [x] Deliver notifications through one serialized worker with a conservative one-second minimum interval to reduce bursts and Discord rate-limit pressure.
- [x] Bound the in-memory queue to 500 pending notifications; count and log overflow drops while retaining the persistent audit record.
- [x] Continue processing after individual channel delivery failures and track delivered, failed, dropped and pending counts in the dispatcher.
- [x] Start the dispatcher once per ready lifecycle and allow a five-second graceful drain during shutdown.
- [x] Preserve the existing audit settings, database history, event payloads, allowed-mentions protections and prefix/slash audit command behavior.
- [x] Add tests for FIFO delivery, bounded-queue overflow and worker resilience after a send failure.

Trade-off: notification delivery is best-effort and process-local; persisted audit history remains the durable source of truth. A process crash can lose queued-but-not-yet-sent notifications, and queue overflow drops only the Discord notification—not the database audit record. The worker intentionally favors a steady send rate over immediate delivery during event bursts.


## Phase 14 — Operational Observability (Part 18): Audit queue visibility

- [x] Include pending, delivered, failed and dropped audit notification counters in the shared health snapshot.
- [x] Display the same queue metrics in prefix `;status` and slash `/status` through the shared health summary.
- [x] Mark health as Degraded when the bounded queue reaches 400/500 pending items or any notification has been dropped.
- [x] Preserve the existing `logs.view` permission gate, owner health transition alerts, audit persistence and notification delivery behavior.
- [x] Add tests for queue metrics, backlog threshold and dropped-notification warnings.

Queue counters are process-local diagnostics. A non-zero dropped counter remains visible for the lifetime of the process and keeps health Degraded, making loss visible rather than silently clearing it. Queue metrics do not expose message content, member data or channel identifiers.


## Phase 14 — Operational Observability (Part 19): Audit worker liveness and queue age

- [x] Report the oldest pending audit notification age in the shared health snapshot.
- [x] Report audit notification worker lifecycle state (starting, running, stopped).
- [x] Degrade health when the worker stops or queued notifications remain pending for at least 60 seconds.
- [x] Preserve the same prefix/slash status output, existing logs.view permission gate, and notification delivery semantics.
- [x] Add tests for queue-age warnings and stopped-worker detection.

Queue age is process-local and measured with a monotonic clock. It is diagnostic only; it does not retry uncertain Discord sends or change the best-effort notification delivery policy.



### Phase 6 — Part 20: Resilient audit notification delivery

- [x] Retry transient Discord HTTP 429 and 5xx responses up to three attempts with bounded exponential backoff; honor Discord's retry delay for rate limits within a 10-second cap.
- [x] Do not retry permanent permission, missing-channel, or other non-retryable client errors.
- [x] Keep delivery serialized and queue capacity bounded; failed notifications remain counted while durable database audit records are preserved.
- [x] Replace the secondary asyncio queue's private internal-buffer inspection with an explicit bounded-by-main-queue timestamp deque for oldest-pending-age telemetry.
- [x] Add tests for successful recovery after a transient server error and no retry for a permanent client error.

Transient retries happen inside the single dispatcher worker, so they intentionally pause later audit notifications rather than creating concurrent Discord send bursts. The retry budget is bounded; exhausted notifications are counted as failed and are not requeued.



### Phase 6 — Part 21: Audit delivery retry observability

- [x] Count transient retry attempts separately from final delivery failures.
- [x] Count notifications that exhaust the bounded retry budget.
- [x] Include retry and retry-exhausted counters in the shared health snapshot and status summary, used by prefix and slash status commands.
- [x] Add dispatcher and health-summary regression tests.
- [x] Preserve existing health warning thresholds: retry activity alone is informational; exhausted retries are already represented in the failed counter.


### Phase 6 — Part 22: Audit delivery in-flight observability

- [x] Track whether the serialized audit dispatcher is actively delivering a notification.
- [x] Measure the age of the active delivery separately from queued notification age.
- [x] Include in-flight count and age in the shared health snapshot and status output used by prefix and slash commands.
- [x] Mark health Degraded when one delivery remains in flight for at least 60 seconds.
- [x] Clear in-flight state in a finally block on success, failure or cancellation.
- [x] Add dispatcher lifecycle and health-summary regression tests.

In-flight telemetry distinguishes an empty queue from an active network send. It is process-local and diagnostic; it does not cancel, duplicate or automatically retry a send whose outcome is uncertain.


### Phase 6 — Part 23: Audit shutdown drain accounting

- [x] Count graceful-drain timeouts during process shutdown.
- [x] Distinguish queued notifications abandoned before delivery from an active send interrupted with an unknown outcome.
- [x] Emit an explicit shutdown warning with both counts before cancelling the dispatcher.
- [x] Expose shutdown timeout and loss counters through the shared health snapshot and status summary.
- [x] Mark health Degraded when shutdown accounting reports abandoned or interrupted notifications.
- [x] Add dispatcher and health regression tests; preserve durable database audit records as the source of truth.

Shutdown delivery counters are process-local diagnostics. Queued notifications counted as abandoned were not sent; an interrupted in-flight send has an unknown remote outcome and is never automatically replayed, avoiding accidental duplicate messages.



### Phase 6 — Part 24: Audit notification latency observability

- [x] Measure time spent waiting in the serialized notification queue separately from active delivery duration.
- [x] Keep rolling latency samples bounded to the most recent 100 observations and report only samples from the last 60 seconds.
- [x] Expose sample count, average and maximum queue-wait and delivery duration through the shared health snapshot.
- [x] Display the same latency metrics in prefix and slash status output without changing command permissions or response behavior.
- [x] Keep latency telemetry process-local and informational; it does not automatically alter retry, cancellation or delivery policy.
- [x] Add dispatcher and health-summary regression tests.

Latency metrics use monotonic time and bounded process-local samples. Queue wait ends when the worker begins processing an item; delivery duration includes the complete attempt sequence, including bounded retries and backoff. No message content, member identifiers or channel identifiers are retained in the metrics.



### Phase 6 — Part 25: Audit queue capacity and saturation telemetry

- [x] Expose the configured notification queue capacity instead of assuming a fixed size in health reporting.
- [x] Track successfully enqueued notifications and the process-lifetime queue high-water mark.
- [x] Report current queue utilization as a percentage and include capacity, peak depth and accepted enqueue count in shared status output.
- [x] Mark health Degraded when current queue utilization reaches 80% of configured capacity, including non-default queue sizes.
- [x] Preserve compatibility with older health snapshots that do not contain capacity telemetry.
- [x] Add dispatcher, health snapshot and threshold regression tests.

Capacity and high-water metrics are process-local. The high-water mark is diagnostic and does not reset when the queue drains; current utilization is calculated from the live pending count and configured capacity.


### Phase 6 — Part 26: Audit delivery failure health assessment

- [x] Treat failed Discord audit-notification deliveries as an actionable health warning, not merely an informational counter.
- [x] Include the process-lifetime failed-delivery count in the existing shared health assessment so prefix and slash `status` remain identical.
- [x] Keep transient retry attempts informational; only a final failed delivery degrades health.
- [x] Preserve compatibility with older snapshots that omit audit failure telemetry and with healthy snapshots reporting zero failures.
- [x] Add regression tests for failed delivery, queue-drop independence, zero failures and legacy snapshots.

A final failed delivery indicates that the Discord notification was not delivered even though its durable audit record remains stored. The process-lifetime counter intentionally keeps health Degraded until the process restarts; inspect the configured audit destination and bot channel permissions before clearing the condition. Retry attempts that later succeed do not increment the failed counter.


### Phase 6 — Part 27: Audit notification worker supervision

- [x] Run the serialized audit dispatcher under a supervisor that restarts it after unexpected exceptions or normal premature exits.
- [x] Propagate cancellation so graceful shutdown still drains and stops the worker cleanly.
- [x] Apply a bounded restart delay to avoid a tight crash loop.
- [x] Count unexpected worker restarts and expose the count in shared health/status output.
- [x] Degrade health when the worker has restarted, preserving visibility of transient instability for the process lifetime.
- [x] Add regression tests proving restart after a simulated crash and health/status reporting.

The supervisor does not replay the notification that was active when an unexpected worker failure occurred: its remote delivery outcome may be unknown. It only protects subsequent queued work from being stranded by a dead worker. Durable audit history remains authoritative.


### Phase 6 — Part 28: Audit notification delivery timeouts

- [x] Bound each Discord notification send attempt with a configurable dispatcher timeout (30 seconds by default).
- [x] Count timed-out deliveries separately while also recording them as final failures.
- [x] Treat timeout outcomes as unknown: do not retry automatically, avoiding duplicate notifications if Discord accepted a request before the client timed out.
- [x] Release the queue item and continue processing later notifications after a timeout.
- [x] Expose timeout counts in shared prefix/slash status and degrade health when any occur.
- [x] Add regression coverage for a hung send, queue continuation and health reporting.

A timeout cancels the local request coroutine but cannot prove whether Discord processed the request. The persistent audit record remains authoritative; operators should inspect the destination before manually resending an uncertain notification.


### Phase 6 — Part 29: Audit delivery failure diagnostics

- [x] Capture the latest final notification failure category, destination channel ID and UTC timestamp.
- [x] Classify permission, missing-destination, timeout, HTTP and unexpected failures without storing exception text or message content.
- [x] Expose the same latest-failure diagnostic through the shared health snapshot and status output used by prefix and slash commands.
- [x] Preserve existing failure counters, retry policy, queue behavior and RBAC.
- [x] Add dispatcher and health snapshot/status regression tests.

The diagnostic is process-local and reports only the latest final failure. It intentionally excludes raw exception text and notification content; the cumulative failure counter remains the health signal.


### Phase 6 — Part 30: Durable audit notification outbox schema

- [x] Add a dedicated PostgreSQL-backed outbox model linked to its durable audit event.
- [x] Store destination guild/channel, serialized notification payload, delivery state, attempt count, availability time, claim/delivery timestamps and bounded failure category.
- [x] Add indexes for efficient pending-work scans and per-guild inspection.
- [x] Add Alembic migration 0021 with a reversible downgrade.
- [x] Add model metadata, foreign-key and index regression tests.

This part establishes the durable storage contract only. The existing in-memory dispatcher remains the active sender until Part 31 wires atomic event/outbox writes, restart recovery, and delivery-state transitions into the worker; no notification behavior changes in this migration.


### Phase 14 — Part 31: Durable audit notification processing

- [x] Persist the audit event and its notification outbox row in one database transaction.
- [x] Replace process-local enqueueing with a PostgreSQL-backed polling worker.
- [x] Claim pending rows with row-level locks and SKIP LOCKED for multi-worker safety.
- [x] Recover expired processing leases after process restarts.
- [x] Persist delivery results and bounded 429/5xx retry scheduling.
- [x] Treat ambiguous send timeouts as terminal failures to avoid blind duplicate retries.
- [x] Preserve allowed-mentions suppression, send timeout bounds and graceful worker shutdown.
- [x] Add regression tests for atomic persistence and expired-lease recovery.

Discord delivery cannot be transactionally committed with PostgreSQL. A crash after Discord accepts a send but before the delivered state commits leaves a narrow at-least-once replay window after lease expiry. Ambiguous in-process timeouts are terminal and are not automatically retried.


### Phase 14 — Part 32: Durable outbox delivery regression coverage

- [x] Verify a claimed pending row is delivered and persisted as delivered.
- [x] Verify Discord sends suppress mentions.
- [x] Verify HTTP 429 is rescheduled with bounded retry delay.
- [x] Verify permanent Forbidden responses are terminal and recorded diagnostically.
- [x] Verify delivery timeouts are terminal to avoid ambiguous duplicate sends.
- [x] Verify a worker started after process restart can claim and complete a persisted pending row.


### Phase 14 — Part 33: Durable audit outbox retention and cleanup operations

- [x] Add configurable retention defaults: delivered notifications are retained for 30 days and failed notifications for 90 days.
- [x] Validate retention periods, cleanup interval and batch size at startup; reject unsafe or inconsistent settings.
- [x] Prune only expired terminal `delivered` and `failed` rows in bounded, row-locked batches.
- [x] Never prune `pending` or `processing` rows; also protect any terminal row that still has a claim timestamp.
- [x] Run cleanup as a supervised-lifecycle-managed background task and cancel it cleanly during shutdown.
- [x] Expose cleanup task state, last successful run/error timestamps and cumulative deletion counts through the shared health snapshot.
- [x] Add regression tests for retention boundaries, active-claim protection and batch-size behavior.

Configuration: `AUDIT_OUTBOX_DELIVERED_RETENTION_DAYS=30`, `AUDIT_OUTBOX_FAILED_RETENTION_DAYS=90`, `AUDIT_OUTBOX_CLEANUP_INTERVAL_SECONDS=3600`, and `AUDIT_OUTBOX_CLEANUP_BATCH_SIZE=500`. Failed rows are retained longer for operator review. Cleanup never alters the parent audit-history table; deleting an outbox row is limited to its notification payload lifecycle.



### Phase 14 — Part 34: Controlled audit outbox manual recovery

- [x] Add a guild-scoped failed-notification listing that exposes metadata only and never returns serialized payload content.
- [x] Add single-item manual retry for failed, unclaimed notifications; reset the attempt counter and make the item immediately eligible for the durable worker.
- [x] Lock the target row during recovery and reject pending, processing, claimed, unknown and cross-guild outbox IDs.
- [x] Append an immutable `audit_outbox_manual_retry` audit event in the same database transaction, recording actor, outbox ID, previous failure category and previous attempt count.
- [x] Expose matching prefix and slash commands: `audit failed [limit]` and `audit retry <outbox_id>`.
- [x] Gate listing with `logs.view` and recovery with `logs.manage`; preserve guild-owner and RBAC policy behavior.
- [x] Update command usage, dynamic help discovery and registration/parity tests.
- [x] Add service regression coverage for successful recovery, audit trail, guild isolation and ineligible row refusal.

Recovery is deliberately single-item and operator-initiated. It does not bulk-retry failures, bypass the existing delivery retry budget, alter the original audit event, or retry uncertain rows unless they are explicitly marked terminal `failed`.



### Phase 14 — Part 35: Audit outbox advanced diagnostics

- [x] Persist one delivery-attempt record for every durable worker claim, including timestamps, attempt number, outcome, failure category and retry delay.
- [x] Close interrupted attempt records when stale processing leases are recovered.
- [x] Record successful, failed and retry-scheduled outcomes alongside outbox state transitions.
- [x] Add guild-scoped notification inspection with newest-first attempt history, without exposing stored Discord embed payloads.
- [x] Add guild-scoped aggregate counts by outbox status and terminal failure category.
- [x] Expose matching prefix and slash commands: `audit inspect <outbox_id>` and `audit stats`.
- [x] Gate diagnostics with `logs.view`, update dynamic usage/help discovery and add prefix/slash parity coverage.
- [x] Add regression tests for persisted attempt outcomes, retry delay, guild isolation and aggregate statistics.

Attempt history stores operational metadata only; it never stores message content, raw exception text or Discord payload JSON.



### Phase 14 — Part 36: Audit notification reliability signals

- [x] Extend guild-scoped audit statistics with failure rate and attempt outcome distribution.
- [x] Measure oldest pending and processing ages without loading notification payloads.
- [x] Detect terminal failures, pending backlog (60 seconds), stalled processing (120 seconds), and elevated failure rate (5% across at least 20 notifications).
- [x] Surface identical reliability signals through prefix and slash `audit stats`.
- [x] Keep diagnostics read-only and protected by `logs.view`; add regression coverage for aggregation and thresholds.
- [x] Update implementation roadmap.

Alerts are operator-visible diagnostic signals; this phase does not automatically post alert messages to Discord channels.



### Phase 14 — Part 37: Durable automatic audit reliability alerts

- [x] Add per-guild opt-in and bounded cooldown configuration for automatic reliability alerts.
- [x] Reserve alert delivery under a PostgreSQL row lock so concurrent replicas do not normally claim the same alert.
- [x] Persist sending/sent state, alert fingerprint, claim timestamp and successful-send timestamp.
- [x] Send alerts to the configured audit channel with mention suppression from a supervised 60-second lifecycle task.
- [x] Expose matching prefix and slash configuration commands: `audit alerts <enabled> [cooldown_seconds]`.
- [x] Require `logs.manage`; preserve guild isolation and update command parity/help usage.
- [x] Record configuration changes as immutable `audit_reliability_alerts_configured` audit events.
- [x] Test configuration validation, audit trail, reservation deduplication, failure recovery and cooldown behavior.

Delivery is not exactly-once: Discord and PostgreSQL do not share a transaction. If Discord accepts a message and the process crashes before persisting the sent state, the expired 180-second reservation can be retried and a duplicate may occur.


### Phase 14 — Part 38: Automatic reliability alert operational status

- [x] Extend prefix `audit status` and slash `/audit status` with automatic reliability alert configuration.
- [x] Show whether alerts are enabled, the configured cooldown, current delivery reservation state and relative time of the last successful alert.
- [x] Preserve the existing `logs.view` permission gate and shared PostgreSQL settings source for both command interfaces.
- [x] Keep the output metadata-only; do not expose alert payloads, message content or internal exception text.

The status view reports the persisted delivery state, not a guarantee that a Discord message was received exactly once. A stale `sending` state may be reclaimed after its reservation lease expires.


### Phase 14 — Part 39: Reliability alert reservation ownership fencing

- [x] Return the exact reservation timestamp from the atomic alert claim.
- [x] Require the same reservation timestamp when completing a send, rejecting stale workers after lease reclamation or reconfiguration.
- [x] Update the supervised delivery lifecycle to pass its claim ownership token.
- [x] Add regression coverage proving an old worker cannot overwrite a newer worker's `sending` state.
- [x] Preserve prefix/slash parity, existing RBAC, audit trail and status output; no new user-facing command is required.

This fencing prevents stale workers from mutating a newer reservation's persisted state. It cannot retract a Discord message already accepted by Discord; the 30-second send timeout remains below the 180-second reservation lease.


### Phase 14 — Part 40: Stuck reliability alert reservation diagnostics

- [x] Expose reservation state as not reserved, active, or expired/reclaim eligible.
- [x] Report reservation age and the 180-second lease in both prefix `audit status` and slash `/audit status`.
- [x] Keep diagnostics read-only; the existing atomic claim path remains the only lease-reclaim mechanism.
- [x] Preserve the `logs.view` permission gate and avoid exposing alert payloads or internal exception details.

An expired reservation is eligible for reclamation on the next normal worker claim. Status inspection does not mutate reservations or race the Part39 ownership-fencing mechanism.


### Phase 14 — Part 41: Reliability alert worker failure isolation

- [x] Isolate processing and reservation finalization per guild.
- [x] Prevent a transient database failure while finalizing an alert from terminating the periodic worker.
- [x] Preserve cancellation propagation and Part39 ownership fencing.
- [x] Leave an unfinalized reservation to expire naturally so the existing atomic claim path can reclaim it.
- [x] Add a regression test proving successful delivery plus failed finalization does not escape the guild processor.
- [x] Keep prefix/slash command parity and existing `logs.view` / `logs.manage` permission boundaries unchanged.

### Phase 14 — Part 42: Reliability alert worker loop regression coverage

- [x] Add a regression test proving an unexpected per-guild processor exception does not prevent later guilds from being checked in the same polling cycle.
- [x] Verify the worker waits for Discord readiness before polling and propagates cancellation during shutdown.
- [x] Preserve sequential guild processing, the 60-second polling interval, database claim fencing and all existing delivery behavior.
- [x] No user-facing commands or permissions changed; existing prefix/slash parity and audit RBAC remain unchanged.

### Phase 14 — Part 43: Reliability alert cooldown regression coverage

- [x] Verify an unchanged alert fingerprint remains suppressed during the configured cooldown.
- [x] Verify a materially changed signal fingerprint can trigger a new alert immediately, without waiting for the previous cooldown.
- [x] Preserve PostgreSQL row-lock reservation, lease recovery and ownership fencing behavior.
- [x] No command surface, prefix/slash parity, RBAC, or audit event schema changes; existing diagnostics remain read-only.


### Phase 14 — Part 44: Reliability alert recovery re-arming regression coverage

- [x] Verify that clearing every reliability signal resets the persisted alert fingerprint and reservation status.
- [x] Verify that the same signal can trigger a fresh alert if it reappears inside the previous cooldown after a fully recovered interval.
- [x] Preserve the existing cooldown for continuously active fingerprints, changed-fingerprint behavior, row-lock reservation and ownership fencing.
- [x] No command surface, prefix/slash parity, RBAC, or audit event schema changes; existing diagnostics remain read-only.


### Phase 14 — Part 45: Reliability alert reconfiguration regression coverage

- [x] Verify disabling automatic reliability alerts clears the fingerprint, active reservation, and prior successful-send timestamp.
- [x] Verify disabled alerts short-circuit before statistics calculation or delivery reservation.
- [x] Verify reconfiguration remains attributable through the immutable audit event and persists the selected cooldown.
- [x] Preserve prefix/slash audit alerts parity, logs.manage authorization, status diagnostics and existing worker lifecycle behavior.


### Phase 14 — Part 46: Reliability alert reconfiguration stale-worker regression coverage

- [x] Verify a worker completing after alerts are disabled cannot restore a stale sent state.
- [x] Verify the late completion cannot repopulate the cleared fingerprint, claim timestamp, or last-sent timestamp.
- [x] Preserve Part39 ownership fencing and the existing atomic claim/finalization lifecycle.
- [x] No command surface, prefix/slash parity, RBAC, or audit event schema changes; existing configuration audit logging remains intact.


### Phase 14 — Part 47: Reliability alert delivery prerequisite regression coverage

- [x] Verify missing guild settings, disabled audit logging, and a missing destination channel all prevent automatic alert reservation.
- [x] Verify invalid delivery prerequisites short-circuit before notification statistics are calculated.
- [x] Verify no fingerprint or sending reservation is persisted when delivery prerequisites are unavailable.
- [x] Preserve existing prefix/slash command behavior, logs.manage configuration authorization, audit events, and supervised worker lifecycle.

### Phase 14 — Part 48: Reliability alert lease-boundary regression coverage

- [x] Verify an alert reservation remains unavailable while its ownership lease is still active.
- [x] Verify the normal atomic claim path can reclaim a reservation at the exact 180-second lease boundary.
- [x] Verify reclamation preserves the configured destination and active alert fingerprint while issuing a fresh sending reservation.
- [x] Preserve Part39 ownership fencing, cooldown semantics, prefix/slash command parity, existing RBAC and supervised worker lifecycle; no command surface or schema changes.

### Phase 14 — Part 49: Reliability signal threshold and guild-isolation regression coverage

- [x] Verify pending backlog and stalled-processing alerts activate only after their configured age thresholds are crossed.
- [x] Verify the elevated failure-rate alert activates at 5% when at least 20 notifications are present.
- [x] Verify reliability signal aggregation remains isolated by guild and does not leak another guild's queue state.
- [x] Preserve existing alert fingerprints, cooldown/recovery behavior, prefix/slash command parity, RBAC and worker lifecycle; no command or schema changes.


### Phase 14 — Part 50: Reliability statistics aggregation bounds and guild isolation

- [x] Verify failure-category diagnostics return only the ten most frequent categories in descending count order.
- [x] Verify attempt-outcome aggregation is scoped to the requested guild and excludes another guild's delivery history.
- [x] Preserve existing notification totals, reliability thresholds, prefix/slash diagnostics, RBAC and worker lifecycle; no command or schema changes.


### Phase 14 — Part 51: Deterministic reliability failure-category ordering

- [x] Add a stable alphabetical secondary sort for failure categories with equal counts.
- [x] Add regression coverage proving tied category counts return in deterministic order.
- [x] Preserve the ten-category bound, descending frequency order, guild scoping, prefix/slash diagnostics, RBAC and worker lifecycle; no command or schema changes.


### Phase 14 — Part 52: Empty-guild reliability statistics regression coverage

- [x] Verify a guild with no notification history receives a complete zeroed statistics snapshot.
- [x] Verify another guild's failed outbox row and attempt history do not create false totals, failure rates, or alerts.
- [x] Preserve bounded deterministic failure-category ordering, threshold behavior, prefix/slash diagnostics, RBAC and worker lifecycle; no command or schema changes.


### Phase 14 — Part 53: Reliability queue-age aggregation regression coverage

- [x] Verify pending and processing age diagnostics use the oldest matching queue records.
- [x] Verify future-dated queue timestamps are clamped to zero rather than producing negative ages.
- [x] Preserve guild isolation, configured alert thresholds, prefix/slash diagnostics, RBAC and worker lifecycle; no command or schema changes.


### Phase 14 — Part 54: Reliability failure-rate alert boundary regression coverage

- [x] Verify a failure rate above 5% does not alert until the minimum 20-notification sample is met.
- [x] Verify a failure rate below 5% does not alert when the sample minimum is met.
- [x] Verify the 5% threshold is inclusive at exactly 20 notifications.
- [x] Preserve guild-scoped aggregation, existing signal thresholds, prefix/slash diagnostics, RBAC and worker lifecycle; no command or schema changes.


### Phase 14 — Part 55: Reliability queue-age alert threshold regression coverage

- [x] Verify pending backlog alerts remain inactive below 60 seconds and activate above the configured threshold.
- [x] Verify stalled-processing alerts remain inactive below 120 seconds and activate above the configured threshold.
- [x] Preserve oldest-record aggregation, future timestamp clamping, guild isolation, prefix/slash diagnostics, RBAC and worker lifecycle; no command or schema changes.


### Phase 14 — Part 56: Reliability queue-age exact-threshold regression coverage

- [x] Freeze the statistics clock to make exact queue-age boundary checks deterministic.
- [x] Verify pending backlog activates at exactly 60 seconds.
- [x] Verify stalled processing activates at exactly 120 seconds.
- [x] Preserve queue-age truncation, guild isolation, existing alert thresholds, prefix/slash diagnostics, RBAC and worker lifecycle; no command or schema changes.


### Phase 14 — Part 57: Reliability queue-age fractional-second regression coverage

- [x] Freeze the statistics clock and exercise queue ages immediately below each alert boundary.
- [x] Verify 59.999 seconds truncates to 59 and does not trigger pending backlog.
- [x] Verify 119.999 seconds truncates to 119 and does not trigger stalled processing.
- [x] Preserve exact-threshold inclusivity, non-negative age handling, guild isolation, prefix/slash diagnostics, RBAC and worker lifecycle; no command or schema changes.


### Phase 14 — Part 58: Reliability failure-category null-handling regression coverage

- [x] Verify failed notifications without a failure category remain included in status totals and failure-rate calculations.
- [x] Verify uncategorized failures are excluded only from the categorized failure breakdown.
- [x] Preserve guild-scoped aggregation, deterministic top-ten category ordering, alert thresholds, prefix/slash diagnostics, RBAC and worker lifecycle; no command or schema changes.


### Phase 14 — Part 59: Reliability alert signal-order fingerprint regression coverage

- [x] Verify alert fingerprints are canonical across different signal ordering.
- [x] Verify reordered but otherwise identical active signals do not bypass the delivery cooldown.
- [x] Preserve changed-fingerprint immediate delivery, recovery re-arming, ownership fencing, prefix/slash diagnostics, RBAC and worker lifecycle; no command or schema changes.


### Phase 14 — Part 60: Reliability alert exact cooldown-boundary regression coverage

- [x] Verify an unchanged alert fingerprint remains suppressed before the configured cooldown expires.
- [x] Verify a new claim is allowed at the exact cooldown boundary (inclusive comparison).
- [x] Preserve changed-fingerprint bypass, canonical signal ordering, recovery re-arming, ownership fencing, prefix/slash diagnostics, RBAC and worker lifecycle; no command or schema changes.



### Phase 14 — Part 61: Reliability alert failed-delivery retry regression coverage

- [x] Verify a failed alert delivery returns the reservation to the idle state and clears its claim timestamp.
- [x] Verify a failed delivery does not record a successful-send timestamp or start the cooldown.
- [x] Verify the same active alert can be claimed again immediately after a failed delivery.
- [x] Preserve ownership fencing, successful-send cooldown behavior, canonical fingerprints, prefix/slash diagnostics, RBAC and worker lifecycle; no command or schema changes.



### Phase 14 — Part 62: Reliability alert stale-worker ownership regression coverage

- [x] Verify a worker holding an older claim timestamp cannot finalize a newer worker's active reservation.
- [x] Verify stale completion cannot mark the newer reservation sent, clear its claim, or mutate its fingerprint.
- [x] Preserve failed-delivery retry, cooldown, recovery re-arming, canonical fingerprints, prefix/slash diagnostics, RBAC and worker lifecycle; no command or schema changes.


### Phase 14 — Part 63: Reliability alert lease-diagnostics boundary regression coverage

- [x] Verify reservation diagnostics remain active immediately below the 180-second lease boundary, including fractional-second truncation.
- [x] Verify diagnostics mark a reservation reclaim-eligible at exactly 180 seconds.
- [x] Verify naive SQLite-style timestamps are interpreted as UTC consistently with reservation handling.
- [x] Preserve ownership fencing, lease reclaim behavior, prefix/slash diagnostics, RBAC and worker lifecycle; no command or schema changes.

### Phase 14 — Part 64: Reliability alert future-timestamp diagnostics regression coverage

- [x] Verify a future-dated reservation timestamp is clamped to zero age rather than producing a negative duration.
- [x] Verify a sending status without a claim timestamp is reported as not reserved.
- [x] Preserve lease-boundary inclusivity, naive timestamp UTC normalization, ownership fencing, prefix/slash diagnostics, RBAC and worker lifecycle; no command or schema changes.

### Phase 14 — Part 65: Reliability alert timezone-offset diagnostics regression coverage

- [x] Verify offset-aware claim timestamps are compared by absolute instant against UTC, not by their displayed wall-clock values.
- [x] Verify a UTC+05:00 timestamp representing the exact 180-second lease boundary is reclaim-eligible.
- [x] Preserve future-timestamp clamping, naive timestamp UTC normalization, ownership fencing, prefix/slash diagnostics, RBAC and worker lifecycle; no command or schema changes.

### Phase 14 — Part 66: Reliability alert offset-aware pre-lease boundary regression coverage

- [x] Verify a UTC-07:00 claim timestamp representing 179.999 seconds remains active after absolute-time comparison.
- [x] Verify fractional-second truncation is consistent across positive and negative UTC offsets.
- [x] Preserve exact-boundary expiry, future-timestamp clamping, naive timestamp UTC normalization, ownership fencing, prefix/slash diagnostics, RBAC and worker lifecycle; no command or schema changes.


### Phase 6 — Part 67: Relational moderation-to-audit correlation

- [x] Add a nullable, indexed foreign key from audit entries to moderation cases; preserve unrelated gateway audit events with a null reference.
- [x] Link completed, failed, partial softban and automatic warning-escalation audit events to their durable moderation case rows.
- [x] Use `ON DELETE SET NULL` so deleting a case cannot erase its independent audit history.
- [x] Add model-level regression coverage for nullable linkage, foreign-key target and lookup index.
- [x] Preserve existing case-number metadata, audit history permission gates, notification outbox behavior, RBAC and prefix/slash command parity.


### Phase 6 — Part 68: Guild-scoped moderation case audit lookup

- [x] Add a shared audit-history query that joins the relational moderation-case reference and filters by both guild ID and case number.
- [x] Expose matching prefix and slash `audit case` commands with bounded result limits and `logs.view` authorization.
- [x] Update prefix usage text and retain dynamically generated help and slash descriptions.
- [x] Add SQLite regression coverage proving same-number cases in different guilds cannot leak audit entries and unlinked events are excluded.
- [x] Extend command-parity tests to require both interfaces to expose the new subcommand.


### Phase 6 — Part 69: Bounded, private audit CSV export

- [x] Export guild-scoped audit metadata within a validated 1–90 day window and a hard maximum of 1,000 rows.
- [x] Include actor/target/channel identifiers, relational moderation-case reference, structured details and timestamps; do not export message bodies or secrets.
- [x] Add matching prefix and slash `audit export` commands protected by `logs.view`; slash delivery is ephemeral and prefix exports are sent by DM only.
- [x] Report empty exports and row-limit truncation; preserve English help, usage text, command parity and existing audit-history behavior.
- [x] Add SQLite regression coverage for guild isolation, time filtering, row caps and CSV metadata serialization.


### Phase 6 — Part 70: Per-guild audit history retention

- [x] Add a per-guild retention policy (default 365 days; 30–3,650 days or 0 to disable) with an Alembic migration.
- [x] Audit retention-policy changes and require `logs.manage` for matching prefix and slash `audit retention` commands.
- [x] Extend the existing bounded retention worker to prune expired audit entries fairly across guilds.
- [x] Preserve pending/processing notification delivery; remove terminal outbox rows and delivery-attempt records before their linked audit entry.
- [x] Expose pruned history totals through operational health diagnostics and show the configured policy in audit status.


### Phase 6 — Part 71: Discord role and channel audit correlation

- [x] Add indexed generic resource type/ID metadata to audit entries and a migration.
- [x] Correlate channel purge/lock/unlock/slowmode actions with their Discord channel IDs.
- [x] Record autorole, reaction-role and temporary-role lifecycle changes with actor/target attribution and Discord role IDs.
- [x] Add guild-scoped resource audit lookup with matching prefix/slash commands and logs.view authorization.
- [x] Include resource correlation fields in CSV exports and add role lifecycle/resource query regression tests.


### Phase 12 — Backup & Recovery (Part 4 / Part 72): Deleted structure snapshot capture

- [x] Persist metadata-only snapshots for deleted text, voice and category channels and unmanaged roles.
- [x] Capture the Discord audit-log actor when available and correlate snapshot/audit records to the deleted channel or role ID.
- [x] Preserve only role-level channel permission overwrites; omit member-specific overwrites, message bodies and channel topics.
- [x] Skip unsupported channel types, managed roles and the @everyone role rather than creating incomplete recovery data.
- [x] Add bounded snapshot listing service and SQLite regression coverage for supported types, privacy boundaries and audit links.

Automatic anti-nuke response remains manual and alert-only; structure recovery is separately opt-in and confirmation-gated (Parts 73–77).


### Phase 12 — Backup & Recovery (Part 5 / Part 73): Recovery preview and authorization requests

- [x] Add matching prefix and slash commands to list available snapshots, preview a deleted structure and request recovery authorization.
- [x] Require the security.manage permission and re-check bot/member Discord permissions, target absence, role hierarchy and Administrator-role ownership restrictions.
- [x] Bind short-lived (five-minute), single-pending authorization tokens to the requesting actor and guild; persist only SHA-256 token hashes.
- [x] Bind requests to a canonical snapshot checksum and preview fingerprint for later confirmation-time revalidation.
- [x] Deliver prefix tokens by DM and cancel the request if DMs are unavailable; slash tokens are ephemeral.
- [x] Keep preview/request operations non-destructive; actual structure recreation remains withheld until the confirmation/restore phase.


### Phase 12 — Backup & Recovery (Part 6 / Part 74): Confirmed structure restoration

- [x] Add a one-time, actor-bound confirmation flow for restoring supported deleted channels and roles.
- [x] Revalidate token expiry, guild/actor binding, snapshot checksum, preview fingerprint, target absence, Discord permissions and role hierarchy before restoration.
- [x] Atomically consume authorization and transition the snapshot into a recover-in-progress state before making Discord API changes.
- [x] Prevent concurrent or repeated restoration attempts and preserve recoverable state after Discord-side failures.
- [x] Record request, cancellation, authorization consumption, restoration and failure audit events.
- [x] Keep cancellation non-destructive and ensure it never marks a snapshot as actively recovering.
- [x] Preserve prefix/slash parity, ephemeral slash token handling, private prefix DM delivery, RBAC and recovery lifecycle tests.


### Phase 12 — Backup & Recovery (Part 7 / Part 75): Recovery authorization integrity regression coverage

- [x] Verify a recovery token cannot be inspected by a different actor or from a different guild.
- [x] Verify snapshot payload mutation after authorization invalidates the checksum/fingerprint-bound token.
- [x] Verify rejected authorization leaves the snapshot available and does not start a recovery attempt.
- [x] Preserve one-time consumption, cancellation, failed-attempt retry, audit events, prefix/slash parity and RBAC; no schema or command changes.


### Phase 12 — Backup & Recovery (Part 8 / Part 76): Per-guild structure snapshot retention

- [x] Bound stored structure snapshots to the newest 500 eligible records per guild.
- [x] Prune only within the guild receiving a new snapshot and retain active recoveries regardless of age.
- [x] Keep snapshot capture and pruning in the same database transaction.
- [x] Add regression coverage for per-guild isolation, retention ordering and active-recovery preservation.
- [x] Preserve audit history independently; no prefix/slash command or RBAC changes.


### Phase 12 — Backup & Recovery (Part 9 / Part 77): Interrupted recovery reconciliation

- [x] Add matching prefix and slash recovery-state resolution operations for interrupted attempts.
- [x] Require security.manage and explicit confirmation before releasing a snapshot for another attempt.
- [x] Allow an administrator to mark a structure recovered only with a validated existing Discord resource ID.
- [x] Audit both release and recovered resolutions; keep guild scoping and active recovery state checks.
- [x] Extend prefix/slash parity tests to include the resolve subcommand and cover audited service state transitions.


### Phase 12 — Backup & Recovery (Part 10 / Part 78): Bounded recovery authorization retention

- [x] Retain consumed/expired recovery authorization records for a bounded 30-day audit window.
- [x] Prune old authorization rows when a new request is created, scoped to the current guild.
- [x] Preserve recent expired requests and every other guild's records; active requests are never eligible for pruning.
- [x] Add deterministic regression coverage for consumed, expired and cross-guild records.


## Phase 14 — Dashboard (Part 79): FastAPI health API foundation

- [x] Add a FastAPI application factory with an isolated, explicit database lifecycle.
- [x] Provide separate liveness and database-readiness endpoints with non-sensitive failure responses.
- [x] Keep the API independent of the Discord bot token; no Discord credential is required to start the health surface.
- [x] Add async API tests for healthy, unconfigured and unavailable database states and verify shutdown disposal.
- [x] Add runtime and development dependencies; no privileged dashboard routes or permissive CORS are exposed.


## Phase 14 — Dashboard (Part 80): Standalone API runtime entrypoint

- [x] Add a dedicated calypsa-api console entrypoint that launches Uvicorn independently of the Discord bot.
- [x] Resolve the bind host from API_HOST and prefer the platform PORT over API_PORT; validate port bounds.
- [x] Keep database readiness based on DATABASE_URL and require no Discord token or bot lifecycle.
- [x] Document separate Railway service deployment, health routes and the requirement for authentication before privileged routes are added.
- [x] Add tests for runtime setting precedence, invalid ports and the Uvicorn entrypoint.
- [x] Preserve liveness/readiness behavior, generic database errors, no permissive CORS and no privileged routes.


## Phase 14 — Dashboard (Part 81): Hardened Discord OAuth session validation

- [x] Require a high-entropy session signing secret and validate Discord token/profile response shapes.
- [x] Verify callback state with constant-time comparison and short-lived signed state; enforce PKCE S256.
- [x] Ensure callback cookies are HttpOnly, SameSite=Lax and Secure for HTTPS deployments.
- [x] Keep OAuth credentials out of browser cookies and JavaScript; identity is exposed through a server-side session lookup, while tokens are encrypted in PostgreSQL (Parts 84–85).
- [x] Test malformed OAuth responses, state mismatch, session expiry, logout and token non-disclosure.


## Phase 14 — Dashboard (Part 82): React dashboard sign-in shell

- [x] Add a React and TypeScript frontend with accessible loading, signed-out and signed-in states.
- [x] Integrate the Discord OAuth login and logout endpoints without exposing tokens to browser JavaScript.
- [x] Add responsive styling and a documented same-origin reverse-proxy/static-host deployment model.
- [x] Add frontend unit tests for unauthenticated, authenticated, logout and API error states.
- [x] Add a dedicated CI job that runs frontend tests and a production TypeScript/Vite build.


## Phase 14 — Dashboard (Part 83): OAuth redirect URI allowlist validation

- [x] Parse and validate redirect URI scheme/host rather than trusting string prefixes.
- [x] Permit HTTPS in deployed environments and exact localhost/127.0.0.1 HTTP origins only for development.
- [x] Reject lookalike localhost domains, user-info URLs, missing hosts and fragments.
- [x] Add regression coverage for malicious localhost lookalikes and legitimate local development.


## Phase 14 — Dashboard (Part 84): Encrypted server-side OAuth session store

- [x] Add a PostgreSQL-backed session record with hashed opaque session IDs and encrypted access/refresh tokens.
- [x] Derive an authenticated-encryption key from the high-entropy dashboard session secret; never store plaintext OAuth credentials.
- [x] Enforce 30-day absolute session expiry, explicit revocation and bounded cleanup of old records.
- [x] Add migration 0030 and regression tests for encryption-at-rest, retrieval, expiry, revocation and pruning.
- [x] Keep token access server-side only; browser cookies contain only opaque session identifiers.


## Phase 14 — Dashboard (Part 85): API integration with opaque database-backed sessions

- [x] Replace signed identity payload cookies with random opaque session identifiers.
- [x] Persist encrypted Discord access/refresh tokens through the session store and request the `guilds` OAuth scope.
- [x] Resolve current-user identity through the server-side session store and revoke sessions on logout.
- [x] Fail closed when database-backed session storage is unavailable; never fall back to client-side token or identity payloads.
- [x] Update OAuth/API tests for opaque cookies, token-free browser state, logout revocation and unavailable storage.


## Phase 14 — Dashboard (Part 86): Discord guild discovery and token refresh

- [x] Add an authenticated guild-list endpoint using the server-side OAuth access token.
- [x] Return only guilds where the user owns the server or has Manage Server/Administrator permissions.
- [x] Refresh expiring access tokens server-side and atomically rotate encrypted access/refresh credentials.
- [x] Handle malformed guild records and Discord/network failures without exposing OAuth credentials.
- [x] Add regression tests for guild filtering, token refresh/rotation and token non-disclosure.


## Phase 14 — Dashboard (Part 87): Manageable server selection UI

- [x] Fetch the authenticated user's server list through the protected API.
- [x] Display only servers where the user has owner, Manage Server or Administrator access.
- [x] Add responsive server cards, selection state and a clear empty state.
- [x] Cover loading, authenticated selection, sign-out and empty server-list behavior in frontend tests.


## Phase 14 — Dashboard (Part 88): Guild overview and access revalidation

- [x] Add a guild overview endpoint that revalidates current Manage Server/Administrator access against Discord before returning data.
- [x] Return only safe server metadata and the existing Calypsa guild-configuration state.
- [x] Hide guilds the user cannot manage with a non-enumerating not-found response.
- [x] Handle unavailable database state without exposing internal details.
- [x] Add regression coverage for authorized, unauthorized and configured guild states.


## Phase 14 — Dashboard (Part 89): Selected server overview

- [x] Load a selected server's configuration state through a fresh permission-checked API request.
- [x] Display whether Calypsa configuration is initialized and enabled without exposing internal database details.
- [x] Handle lost permissions, unavailable storage and transient API failures with safe user-facing messages.
- [x] Add frontend tests for server overview display and failed detail loading.


## Phase 14 — Dashboard (Part 90): Audited core availability control

- [x] Add a strict boolean endpoint to enable/disable Calypsa for a guild.
- [x] Require live Discord Manage Server/Administrator access and Calypsa security.manage; the guild owner uses the built-in RBAC bypass.
- [x] Record actor, previous state and new state in the audit log; avoid emitting audit noise for no-op updates.
- [x] Return safe errors for expired sessions and database failures.
- [x] Add tests for owner success, non-owner denial, strict input validation and audit attribution.


## Phase 14 — Dashboard (Part 91): RBAC-aware availability control UI

- [x] Show the core Calypsa enabled/disabled state for the selected server.
- [x] Expose the toggle only when the server-computed can_manage_settings capability is true; explain RBAC restrictions to other managers.
- [x] Submit strict PATCH requests and update the UI only after server confirmation.
- [x] Handle save failures without optimistic state changes and cover the toggle in frontend tests.


## Phase 14 — Dashboard (Part 92): Calypsa RBAC enforcement for dashboard mutations

- [x] Require both live Discord Manage Server/Administrator access and Calypsa's internal `security.manage` permission for non-owners.
- [x] Preserve the RBAC guild-owner bypass while denying Discord managers without an internal grant.
- [x] Expose a server-computed `can_manage_settings` capability to the UI; never trust client-side role claims.
- [x] Add API tests for RBAC-granted managers and update frontend visibility to use the server capability.


## Phase 14 — Dashboard (Part 93): RBAC-protected audit history API

- [x] Add guild-scoped, cursor-paginated audit history requiring the internal logs.view permission.
- [x] Revalidate Discord guild management access on every request and return a non-enumerating 404 for inaccessible guilds.
- [x] Redact token, secret, password, authorization and session identifiers recursively from event details.
- [x] Bound page size and detail field/list lengths; handle database failures with safe responses.
- [x] Test owner access, missing RBAC access, cursor limits and sensitive-field redaction.


## Phase 14 — Dashboard (Part 94): Audit history viewer

- [x] Return a server-computed logs.view capability alongside security.manage.
- [x] Fetch the first page of guild audit events only when the user has logs.view.
- [x] Render recent events with actor, target and timestamp while never rendering sensitive details or credentials.
- [x] Show restricted, empty, loading and error states.
- [x] Add frontend tests for authorized audit history rendering.


## Phase 14 — Dashboard (Part 95): Cursor-paginated audit history UI

- [x] Consume the API's stable event-ID cursor and append older events without replacing current entries.
- [x] Prevent duplicate load-more requests while a page is in flight.
- [x] Preserve audit access restrictions and show bounded loading/error states.
- [x] Add frontend regression coverage for multi-page history and cursor progression.


## Phase 14 — Dashboard (Part 96): Repair Alembic revision identifier compatibility

- [x] Fix the production migration blocker: PostgreSQL's default `alembic_version.version_num` is VARCHAR(32), while revision 0029 exceeded that limit.
- [x] Shorten revision 0029 to a stable identifier within the 32-character limit and update migration 0030's down-revision reference.
- [x] Add a repository-wide regression test ensuring every migration revision identifier fits the database version column and every down-revision resolves.
- [x] Preserve the existing migration chain and schema operations; no database reset or destructive data migration is required.


## Phase 14 — Dashboard (Part 97): Separate Railway service packaging

- [x] Add an isolated API Dockerfile without changing the existing Discord bot service's build path.
- [x] Add a static frontend container with same-origin reverse proxying for OAuth, API and health routes.
- [x] Add CI image builds for both containers; the corrected Dockerfile-path workflow builds both images successfully.
- [x] Document private API networking, required secrets, health checks and Discord OAuth callback setup.
- [x] Keep the API private and avoid duplicate migration execution against the shared database.


## Phase 14 — Dashboard (Part 98): Security configuration API

- [x] Add RBAC-protected read/update endpoints for anti-raid, anti-nuke and honeypot settings.
- [x] Enforce strict booleans, bounded thresholds/windows and positive Discord snowflake channel IDs.
- [x] Record changed fields, actor and previous/new values in audit history; suppress no-op audit events.
- [x] Keep reads and writes behind Discord guild access plus Calypsa security.manage.
- [x] Add tests for defaults, validation, persistence and audit attribution.


## Phase 14 — Dashboard (Part 99): Security settings editor UI

- [x] Load security settings only when the server-computed security.manage capability is present.
- [x] Provide accessible controls for raid/anti-nuke switches, thresholds, windows and channel snowflake IDs.
- [x] Submit changes to the validated API and update persisted UI state only after server confirmation.
- [x] Preserve channel IDs as strings to avoid JavaScript integer precision loss.
- [x] Add frontend tests for load, edit and save behavior.


## Phase 14 — Dashboard (Part 100): AutoMod settings API

- [x] Add guild-scoped read/update endpoints for AutoMod enablement, spam, mention, emoji, attachment, link and invite controls.
- [x] Require the server-computed Calypsa automod.manage permission plus live Discord guild access.
- [x] Enforce strict booleans and bounded numeric thresholds; never trust client-supplied guild IDs or permissions.
- [x] Persist actor attribution and field-level changes in the audit log; suppress no-op events.
- [x] Add tests for defaults, permission capability, validation, persistence and audit attribution.


## Phase 14 — Dashboard (Part 101): AutoMod settings editor UI

- [x] Load AutoMod controls only when the server-computed automod.manage capability is present.
- [x] Provide accessible controls for enablement, spam windows, mention/emoji limits, attachments, links and invites.
- [x] Persist changes through the validated API and update the form only after server confirmation.
- [x] Keep AutoMod permissions independent from security.manage and logs.view.
- [x] Add frontend tests for capability-gated loading and save behavior.


## Phase 14 — Dashboard (Part 102): Aggregated guild workspace bootstrap

- [x] Add a single guild-scoped workspace endpoint that revalidates Discord access once per dashboard selection.
- [x] Aggregate configuration, security, AutoMod, RBAC capabilities and the first audit page in one database session.
- [x] Return only data permitted by the server-computed capabilities and redact audit secrets before serialization.
- [x] Replace sequential frontend bootstrap calls with the aggregated response while retaining individual mutation/pagination endpoints.
- [x] Add API and frontend regression tests for the combined workspace contract.


## Phase 14 — Dashboard (Part 103): OAuth abuse protection

- [x] Add a bounded per-process sliding-window limiter with deterministic clock support.
- [x] Limit OAuth login and callback attempts by validated client IP, returning 429 and Retry-After.
- [x] Bound limiter key growth and expire stale buckets at the exact window boundary.
- [x] Add unit and API tests for limits, isolation, cleanup and retry metadata.
- [x] Document that in-memory limits are per API replica; use one replica until a shared limiter is configured.


## Phase 14 — Dashboard (Part 104): RBAC role visibility

- [x] Compute the server-side rbac.manage capability independently from security.manage, automod.manage and logs.view.
- [x] Include guild-scoped managed roles, permission grants and assignment counts in the aggregated workspace only when authorized.
- [x] Render a read-only role inventory with priority, system status, permissions and member counts.
- [x] Keep role visibility hidden for users without rbac.manage and test workspace serialization.


## Phase 14 — Dashboard (Part 105): RBAC role mutation API

- [x] Add owner/RBAC-authorized role creation, permission grant/revoke and role deletion endpoints.
- [x] Validate role names, priority bounds and permission keys against the centralized catalog.
- [x] Delegate hierarchy enforcement and audit events to RBACService; do not duplicate policy in the API.
- [x] Prevent system-role deletion and reject cross-guild or above-actor-priority changes.
- [x] Add API tests for create, permission updates, invalid keys and deletion.


## Phase 14 — Dashboard (Part 106): RBAC role editor UI

- [x] Add owner/RBAC-gated role creation with name and priority validation.
- [x] Add catalog-backed permission grant/revoke controls and protect system roles from deletion.
- [x] Delete non-system roles only through the hierarchy-enforcing API.
- [x] Update local role inventory only after server confirmation; isolate stale responses across guild switches.
- [x] Add frontend tests for create, grant, revoke and delete flows.


## Phase 14 — Dashboard (Part 107): Verified RBAC member assignment API

- [x] Require the private bot token to verify target membership before assigning a Calypsa role.
- [x] Add guild-scoped assign and revoke endpoints delegated to RBACService hierarchy checks.
- [x] Permit revocation of departed members without requiring a live Discord membership lookup.
- [x] Include assigned user IDs only in the RBAC-authorized workspace response.
- [x] Document Railway secret references without exposing the bot token; add API tests for verification and assignment lifecycle.


## Phase 14 — Dashboard (Part 108): RBAC member assignment UI

- [x] Display assigned member IDs and assignment counts only to users with rbac.manage.
- [x] Add member assignment input while preserving Discord snowflakes as strings in the browser.
- [x] Verify membership server-side before grant and allow revocation of departed members.
- [x] Require confirmation before revoking an assignment and update counts only after server confirmation.
- [x] Add frontend regression coverage for assignment and revocation.




## Phase 14 — Dashboard (Part 109): Filterable audit API

- [x] Add guild-scoped event-type and numeric actor filters to audit history.
- [x] Support ISO-8601 lower/upper time bounds, normalize naive values to UTC and reject reversed ranges.
- [x] Preserve RBAC checks, recursive detail redaction, bounded payloads and descending cursor pagination.
- [x] Add API regression coverage for combined filters, time bounds and pagination.

## Phase 14 — Dashboard (Part 110): Audit filter UI and pagination

- [x] Add event-type and actor-ID filters to the dashboard audit panel.
- [x] Reset filters and cursors when switching guilds; preserve active filters when loading older pages.
- [x] Add frontend coverage for filtered results and filter-preserving pagination.


## Phase 14 — Dashboard (Part 111): Filter-preserving audit CSV export

- [x] Add a bounded, guild-scoped CSV export that reuses the existing Discord access and internal logs.view authorization path.
- [x] Preserve event type, actor and time filters; cap exports at 5,000 rows and explicitly mark truncated exports.
- [x] Reuse recursive audit-detail redaction and neutralize spreadsheet formula-leading cells.
- [x] Add a dashboard export action that preserves active filters and API/frontend regression tests.

## Phase 14 — Dashboard (Part 112): Safe audit event detail viewer

- [x] Render sanitized audit details in an accessible, collapsed-by-default disclosure for each event.
- [x] Keep details as escaped text rather than HTML and preserve bounded payloads from the API.
- [x] Add frontend regression coverage for disclosure behavior and readable structured details.
- [x] Keep audit visibility gated by the server-computed logs.view capability.

## Phase 14 — Dashboard (Part 113): Audit date/time filter controls

- [x] Add accessible local date/time range inputs to the audit panel.
- [x] Convert browser-local values to ISO-8601 instants and reject invalid or reversed ranges before requests.
- [x] Preserve date/time filters when applying, paginating and exporting audit history.
- [x] Add frontend regression coverage for query serialization and filter preservation.

## Phase 14 — Dashboard (Part 114): Clear audit filters

- [x] Add a clear-filters action that resets event, actor and date/time filters together.
- [x] Reload the first unfiltered audit page and reset the pagination cursor after clearing.
- [x] Keep the CSV export URL synchronized with the cleared filter state.
- [x] Add frontend regression coverage for the clear-and-reload flow.

## Phase 14 — Dashboard (Part 115): Audit export truncation safeguards

- [x] Enforce the 5,000-event export ceiling without unbounded database reads.
- [x] Return an explicit truncation header whenever matching events exceed the ceiling.
- [x] Add API regression coverage for exactly 5,000 exported records plus the CSV header.
- [x] Preserve filter scoping, recursive redaction and spreadsheet-safe cells on truncated exports.

## Phase 14 — Dashboard (Part 116): Audit target filtering

- [x] Add a bounded Discord target snowflake filter to the guild-scoped audit API.
- [x] Apply the target filter consistently to JSON pages and CSV exports.
- [x] Add a target ID input and preserve it through pagination, date filters, export and clear actions.
- [x] Validate positive signed-64-bit snowflakes and add API/frontend regression coverage.

## Phase 14 — Dashboard (Part 117): Audit filter range validation

- [x] Show a clear accessible validation error for reversed date/time ranges.
- [x] Prevent invalid date ranges from triggering audit API requests.
- [x] Add frontend regression coverage for the invalid-range path.

## Phase 14 — Dashboard (Part 118): Audit snowflake input validation

- [x] Validate actor and target IDs as positive signed-64-bit Discord snowflakes before querying.
- [x] Normalize leading zeroes consistently and reject malformed or out-of-range IDs.
- [x] Disable CSV export while an actor or target filter is invalid.
- [x] Add frontend regression coverage for invalid actor/target filters and request suppression.

## Phase 14 — Dashboard (Part 119): Copy redacted audit details

- [x] Add a copy-to-clipboard action for the already-redacted event detail payload.
- [x] Provide short-lived success feedback and a safe failure message.
- [x] Never copy raw database details or bypass the server-side redaction path.
- [x] Add frontend regression coverage for clipboard content and success feedback.

## Phase 14 — Dashboard (Part 120): Refreshable audit history

- [x] Add an explicit refresh action to reload the first audit page without changing the selected server.
- [x] Preserve all active event, actor, target and date/time filters during refresh.
- [x] Reset pagination to the refreshed page's cursor so older pages cannot be mixed with stale results.
- [x] Keep the existing RBAC-protected API path and loading/error behavior.
- [x] Add frontend regression coverage for filter-preserving refresh and cursor availability.


## Phase 14 — Dashboard (Part 121): Audit export date-range safeguards

- [x] Validate the audit export date range independently of the API filter submission path.
- [x] Disable and remove keyboard focus from CSV export when dates are invalid or reversed.
- [x] Avoid serializing invalid timestamps or calling `toISOString()` on invalid dates during render.
- [x] Add frontend regression coverage for reversed-range export suppression without a render crash.
- [x] Preserve existing audit RBAC, filtering, pagination, refresh and CSV endpoint behavior.


## Phase 14 — Dashboard (Part 122): Keyboard-submittable audit filters

- [x] Convert the audit filter controls into a semantic form with a submit handler.
- [x] Apply the current event, actor, target and date/time filters when the form is submitted.
- [x] Keep clear and refresh actions as non-submit buttons so they cannot accidentally submit the form.
- [x] Preserve the existing filter validation, RBAC checks, loading state, pagination and export behavior.
- [x] Add frontend regression coverage for form submission and button semantics.


## Phase 14 — Dashboard (Part 123): Announced audit history updates

- [x] Mark the audit event list as a polite live region so assistive technology is notified when refreshed or filtered results replace the list.
- [x] Limit live announcements to meaningful additions and text changes while preserving paginated append behavior.
- [x] Keep audit event content, redaction, RBAC visibility, loading and error handling unchanged.
- [x] Add frontend regression coverage for the live-region accessibility contract.


## Phase 14 — Dashboard (Part 124): Machine-readable audit timestamps

- [x] Add valid ISO-8601 `dateTime` metadata to audit event `<time>` elements for machine-readable dates.
- [x] Render a safe “Unknown time” fallback for missing or invalid timestamps instead of exposing “Invalid Date”.
- [x] Preserve localized human-readable timestamp display.
- [x] Add frontend regression coverage for the machine-readable timestamp contract.


## Phase 14 — Dashboard (Part 125): Audit timestamp fallback regression coverage

- [x] Add explicit frontend coverage for malformed and missing audit event timestamps.
- [x] Verify both cases render the safe “Unknown time” label without machine-readable `dateTime` metadata.
- [x] Guard against browser-visible “Invalid Date” output.
- [x] Preserve valid timestamp localization and ISO-8601 metadata behavior from Part 124.


## Phase 14 — Dashboard (Part 126): Accessible audit filter validation

- [x] Mark actor and target snowflake inputs invalid when their respective validation fails.
- [x] Mark both date/time inputs invalid when the audit date range is malformed or reversed.
- [x] Associate invalid controls with the existing alert using `aria-describedby` without changing request validation.
- [x] Add frontend regression coverage for field-level invalid state and error association.


## Phase 14 — Dashboard (Part 127): Audit loading state semantics

- [x] Expose the audit panel request lifecycle through `aria-busy` while audit history is loading.
- [x] Clear the busy state after the initial audit request completes.
- [x] Preserve existing live-region announcements, validation messaging, RBAC and pagination behavior.
- [x] Add frontend regression coverage for the idle audit panel state.


## Phase 14 — Dashboard (Part 128): Clear stale audit validation while editing

- [x] Clear actor ID validation feedback as the actor field is edited.
- [x] Clear target ID validation feedback as the target field is edited.
- [x] Clear reversed/malformed date-range feedback when either date boundary changes.
- [x] Preserve unrelated API errors and existing filter, export, RBAC and loading behavior.
- [x] Add frontend regression coverage that stale field-level errors disappear immediately during correction.


## Phase 14 — Dashboard (Part 129): Audit busy-state lifecycle regression coverage

- [x] Verify the audit panel exposes `aria-busy="true"` while a refresh request remains unresolved.
- [x] Verify the panel returns to `aria-busy="false"` after the refresh response completes.
- [x] Keep the test deterministic with a controlled pending response and preserve existing refresh/filter behavior.


## Phase 14 — Dashboard (Part 130): Target validation recovery coverage

- [x] Verify a target snowflake validation error clears as soon as the target ID is edited.
- [x] Verify the target field exits its invalid state and drops the stale error description association.
- [x] Preserve request suppression until the user explicitly reapplies the corrected filters.


## Phase 14 — Dashboard (Part 131): Contextual audit copy controls

- [x] Give each repeated audit-detail copy action an accessible name that identifies its event.
- [x] Preserve the visible Copy JSON/Copied feedback and clipboard redaction boundary.
- [x] Update frontend regression coverage to target the event-specific accessible control.


## Phase 14 — Dashboard (Part 132): Announced audit copy feedback

- [x] Mark the event-specific copy control as a polite live region so its Copied feedback is announced by assistive technology.
- [x] Preserve its stable contextual accessible name and visible short-lived feedback.
- [x] Add frontend regression coverage for the live announcement contract.


## Phase 14 — Dashboard (Part 133): Announced empty audit results

- [x] Expose the no-events audit result as a status message so assistive technology announces empty filtered histories.
- [x] Preserve the existing live event list, loading status, RBAC visibility and filter behavior.
- [x] Add frontend regression coverage for the empty-result announcement.


## Phase 14 — Dashboard (Part 134): Audit pagination control relationship

- [x] Give the audit event list a stable DOM ID.
- [x] Associate the Load more control with the list it appends to using `aria-controls`.
- [x] Preserve the existing cursor pagination, loading disablement and live-region announcement behavior.
- [x] Add frontend regression coverage for the control/list relationship.


## Phase 14 — Dashboard (Part 135): Contextual audit detail disclosures

- [x] Give each repeated redacted-detail disclosure a contextual accessible name derived from its audit event type.
- [x] Preserve the visible summary wording and native disclosure behavior.
- [x] Keep the detail payload on the existing server-redacted response path.
- [x] Add frontend regression coverage for the event-specific disclosure label.


## Phase 14 — Dashboard (Part 136): Contextual audit pagination naming

- [x] Give the audit pagination control a contextual accessible name identifying that it loads more audit events.
- [x] Preserve the existing `aria-controls` relationship, cursor behavior, loading disablement and visible label.
- [x] Add frontend regression coverage for the contextual accessible name.


## Phase 14 — Dashboard (Part 137): Native audit event search input

- [x] Use the browser-native search input semantics for the event-type audit filter.
- [x] Preserve the existing label, filtering query, Enter submission, clear and refresh behavior.
- [x] Add frontend regression coverage for the search input type.


## Phase 14 — Dashboard (Part 138): Audit filter/list relationship

- [x] Associate the audit filter form with the event list it updates using `aria-controls`.
- [x] Keep the same form submission, validation, refresh, clear, export and pagination semantics.
- [x] Add frontend regression coverage for the form/list relationship.


## Phase 14 — Dashboard (Part 139): Named audit filter form

- [x] Give the audit filter form an explicit accessible name describing its purpose.
- [x] Preserve its existing relationship with the audit event list and all filter actions.
- [x] Add frontend regression coverage for the form accessible name.


## Phase 14 — Dashboard (Part 140): Named audit event list

- [x] Give the audit event list a descriptive accessible name so it can be distinguished from other lists by assistive technology.
- [x] Preserve its stable ID, live announcements and pagination relationship.
- [x] Add frontend regression coverage for the named list.

 
## Phase 14 — Dashboard (Part 141): De-duplicate paginated audit events

- [x] Ignore audit event IDs already present when appending a cursor page.
- [x] De-duplicate repeated IDs within the incoming page while preserving the server order of new events.
- [x] Add regression coverage for an overlapping page response without changing cursor handling.

 
## Phase 14 — Dashboard (Part 142): Announced audit pagination loading

- [x] Change the pagination button's accessible name while a cursor page is loading.
- [x] Expose its in-flight state with `aria-busy` while retaining disabled-state protection.
- [x] Add regression coverage for the loading announcement and completion transition.

 
## Phase 14 — Dashboard (Part 143): Guard concurrent audit filter submissions

- [x] Ignore repeated filter-form submissions while an audit request is already in flight.
- [x] Preserve the existing disabled controls, request cancellation guard and filter validation.
- [x] Add regression coverage proving repeated Enter/form submissions do not issue duplicate requests.

 
## Phase 14 — Dashboard (Part 144): Preserve audit history on pagination errors

- [x] Keep already-loaded audit events visible while a page refreshes or when a subsequent page request fails.
- [x] Show loading and error announcements independently from the existing event list.
- [x] Show the empty state only when no events exist and no request or error is active.
- [x] Add regression coverage for retaining the visible history after a pagination failure.

 
## Phase 14 — Dashboard (Part 145): Stop repeated audit cursors

- [x] Stop exposing another-page pagination when the server returns the same cursor as the page just requested.
- [x] Preserve normal numeric cursor progression and null-cursor completion behavior.
- [x] Add regression coverage for a repeated cursor response to prevent an endless pagination loop.


## Phase 14 — Dashboard (Part 146): Associate audit errors with filter form

- [x] Associate active audit error feedback with the named filter form using aria-describedby.
- [x] Keep field-level associations for actor, target and date validation errors.
- [x] Remove the association automatically when the error clears.
- [x] Add regression coverage for server-side pagination errors.


## Phase 14 — Dashboard (Part 147): Associate pagination errors with retry control

- [x] Associate active audit error feedback with the Load more control using aria-describedby.
- [x] Keep the relationship conditional so stale error IDs are not referenced after recovery.
- [x] Add regression coverage for the retry control's error description.


## Phase 14 — Dashboard (Part 148): Verify audit error recovery associations

- [x] Verify a successful refresh clears the audit alert and its filter-form association.
- [x] Verify the pagination retry control also drops its stale error description after recovery.
- [x] Extend the pagination failure regression test through a successful retry.


## Phase 14 — Dashboard (Part 149): Keep audit list relationship mounted

- [x] Keep the named audit event list mounted while loading, empty, or showing an error so filter and pagination controls always reference a real target.
- [x] Keep the empty-state status separate from the list and show it only when no request or error is active.
- [x] Add regression coverage for the stable list/form relationship in an empty history.


## Phase 14 — Dashboard (Part 150): Require monotonic audit cursors

- [x] Stop pagination when the next cursor is equal to or greater than the current cursor, matching descending audit ID order.
- [x] Preserve normal decreasing cursor progression and null-cursor completion.
- [x] Parameterize regression coverage for both repeated and backwards-moving cursors.


## Phase 14 — Dashboard (Part 151): Keep pagination on applied audit filters

- [x] Snapshot the filter query only after a filter request succeeds.
- [x] Build subsequent cursor-page requests from the last successfully applied filter snapshot, not unsubmitted draft inputs.
- [x] Reset the applied snapshot when filters are successfully cleared or a different server is selected.
- [x] Extend pagination regression coverage to prove draft edits do not mix differently filtered pages.


## Phase 14 — Dashboard (Part 152): Preserve audit drafts when clearing fails

- [x] Clear filter input drafts only after the server confirms a successful unfiltered audit request.
- [x] Preserve the prior visible history and applied-filter snapshot when the clear request fails.
- [x] Add regression coverage for failed clear requests retaining the user's draft inputs.


## Phase 14 — Dashboard (Part 153): Verify cleared pagination filter snapshot

- [x] Verify that a successful clear request resets the applied filter snapshot.
- [x] Verify that the next cursor page is requested without stale event, actor, target or date filters.
- [x] Add end-to-end frontend regression coverage across apply, clear and paginate transitions.


## Phase 14 — Dashboard (Part 154): Preserve applied filters after failed apply

- [x] Verify failed filter requests do not replace the last successfully applied pagination query.
- [x] Keep the draft values and currently displayed history intact after a server-side filter failure.
- [x] Add regression coverage proving subsequent pagination continues with the previous applied filter set.


## Phase 14 — Dashboard (Part 155): Lock audit filter drafts during requests

- [x] Disable all five audit filter inputs while an audit request is in flight.
- [x] Prevent draft edits from being overwritten by a successful clear request or diverging during an active submission.
- [x] Add regression coverage for disabling and re-enabling filters around a refresh.


## Phase 14 — Dashboard (Part 156): Clear stale request errors while editing

- [x] Clear request-level audit errors when any filter draft is edited.
- [x] Preserve unrelated actor, target or date validation errors until their corresponding field is corrected.
- [x] Keep form and retry-control error descriptions synchronized with the active alert.
- [x] Add regression coverage for request-error recovery through editing.


## Phase 14 — Dashboard (Part 157): Preserve unrelated field validation errors

- [x] Verify editing the event-type draft does not clear an outstanding actor-ID validation error.
- [x] Preserve the invalid field's aria-invalid and aria-describedby state until that field is corrected.
- [x] Add regression coverage for cross-field error persistence.


## Phase 14 — Dashboard (Part 158): Preserve target and date validation across unrelated edits

- [x] Verify editing the event-type draft does not clear an outstanding target-ID validation error.
- [x] Verify editing the event-type draft does not clear an outstanding date-range validation error.
- [x] Preserve each invalid field's aria-invalid and aria-describedby associations until its own field is corrected.
- [x] Add regression coverage proving unrelated edits do not trigger extra audit requests.


## Phase 14 — Dashboard (Part 159): Cross-field audit validation regression matrix

- [x] Verify actor-ID errors survive edits to target and date drafts.
- [x] Verify target-ID errors survive edits to actor and date drafts.
- [x] Verify date-range errors survive edits to actor and target drafts.
- [x] Assert invalid-field accessibility associations remain intact and no extra requests are issued.


## Phase 14 — Dashboard (Part 160): Recover audit CSV export after filter correction

- [x] Verify invalid actor, target and date filters disable CSV export.
- [x] Verify correcting the corresponding invalid field re-enables export immediately.
- [x] Confirm local validation recovery does not issue an unnecessary audit request.


## Phase 14 — Dashboard (Part 161): Focus the first invalid audit filter

- [x] Move keyboard focus to the invalid actor or target ID field after filter validation fails.
- [x] Move focus to the relevant date field when the date range is invalid.
- [x] Add regression assertions for focus behavior while preserving existing error announcements and ARIA associations.


## Phase 14 — Dashboard (Part 162): Announce validation before moving focus

- [x] Move invalid-filter focus from validation handlers into a React effect after the error state renders.
- [x] Ensure the focused field already references the visible validation alert through aria-describedby.
- [x] Preserve request-level error behavior and existing field-specific focus targets.


## Phase 14 — Dashboard (Part 163): Verify audit validation focus handoff

- [x] Verify actor, target and date validation alerts are mounted before focus moves to the invalid field.
- [x] Verify each focused invalid field references the visible alert through `aria-describedby` and exposes `aria-invalid`.
- [x] Verify request-level API errors do not steal keyboard focus from the filter action or redirect it to an unrelated field.
- [x] Preserve the existing validation messages, request suppression and filter behavior.


## Phase 14 — Dashboard (Part 164): Preserve focus during audit validation recovery

- [x] Verify correcting an invalid actor, target or date filter clears its validation alert immediately.
- [x] Keep keyboard focus on the field being corrected instead of moving focus unexpectedly.
- [x] Verify corrected controls drop stale `aria-invalid` and `aria-describedby` state.
- [x] Confirm local validation recovery does not issue an API request.


## Phase 14 — Dashboard (Part 165): Keep audit validation focus stable during unrelated edits

- [x] Prevent the validation-focus effect from re-running when an unrelated date draft changes.
- [x] Read the latest date draft through a ref while running focus handoff only when the validation error changes.
- [x] Verify actor and target errors remain visible without stealing focus from an edited date field.
- [x] Verify date-range errors remain visible while focus stays on an unrelated field being edited.
- [x] Preserve local validation and request suppression behavior.


## Phase 14 — Dashboard (Part 166): Consistent keyboard focus indicators

- [x] Add a consistent high-visibility `:focus-visible` outline for links, buttons, form controls, summaries and tabindex-enabled controls.
- [x] Keep pointer-only interactions visually unchanged by relying on the browser's `:focus-visible` modality behavior.
- [x] Use an offset outline so focus remains distinguishable from existing borders and component backgrounds.


## Phase 14 — Dashboard (Part 167): Keyboard focus in forced-colors mode

- [x] Preserve the dashboard's visible keyboard focus outline when Windows High Contrast / forced-colors mode is active.
- [x] Use the system `Highlight` color rather than a hard-coded theme color in forced-colors mode.
- [x] Keep the standard focus treatment unchanged for users outside forced-colors mode.


## Phase 14 — Dashboard (Part 168): Keyboard skip navigation

- [x] Add a first-focusable skip link that bypasses the dashboard header and repeated navigation.
- [x] Provide a programmatically focusable main-content target with a stable fragment identifier.
- [x] Keep the skip link visually hidden until keyboard focus and ensure its focus treatment remains visible.
- [x] Add regression coverage for the link destination and accessible target.
- [x] Preserve existing session, guild selection, permissions and audit workflows; no API or command behavior changes.

 
## Phase 14 — Dashboard (Part 169): Announce active server selection

- [x] Expose the in-flight workspace request with `aria-busy` on the selected server card.
- [x] Keep other server cards available so users can change selection while a request is pending.
- [x] Verify that switching servers transfers the busy state and stale responses cannot overwrite the latest selection.
- [x] Preserve existing workspace permissions, loading announcements, API behavior and audit workflows.

 
## Phase 14 — Dashboard (Part 170): Announce empty access and role states

- [x] Expose the no-manageable-servers message as a polite status announcement after session loading.
- [x] Announce an empty managed-role list when a server workspace is selected.
- [x] Add regression coverage for both empty-state announcements.
- [x] Preserve existing empty-state copy, role permissions, API behavior and audit status announcements.

 
## Phase 14 — Dashboard (Part 171): Announce settings and RBAC operations

- [x] Expose server availability changes as a busy state on the server overview region.
- [x] Expose security, RBAC and AutoMod saves as busy states on their corresponding regions.
- [x] Add regression coverage proving the security region enters and exits its busy state around an in-flight save.
- [x] Keep the audit region's independent loading state, permission-gated rendering and existing save controls intact.

 
## Phase 14 — Dashboard (Part 172): Search managed servers

- [x] Add a case-insensitive, whitespace-tolerant local search across manageable server names.
- [x] Announce the number of matching servers and provide a status message when no server matches.
- [x] Keep filtering client-side so search does not issue additional API requests or alter selected-server permissions.
- [x] Add regression coverage for matching, no-results and clearing the search.

 
## Phase 14 — Dashboard (Part 173): Stabilize empty-state announcement tests

- [x] Wait for the exact empty-state copy instead of matching the first generic live status region.
- [x] Assert the intended empty-state element itself exposes `role="status"`.
- [x] Remove timing ambiguity from session and workspace loading announcements without changing production behavior.

 
## Phase 14 — Dashboard (Part 174): Match server names and IDs

- [x] Extend local server search to match Discord guild IDs as well as names.
- [x] Normalize Unicode combining marks so accented names can be found with unaccented queries.
- [x] Preserve case-insensitive matching, whitespace trimming, no-result announcements and zero-request local filtering.
- [x] Add regression coverage for accent-insensitive names and numeric guild-ID lookup.

 
## Phase 14 — Dashboard (Part 175): Display Discord server icons

- [x] Render each available Discord guild icon from the official Discord CDN.
- [x] Retain the existing initial-letter fallback when a guild has no icon.
- [x] Mark icons decorative because the adjacent server name already labels each selection button.
- [x] Lazy-load and asynchronously decode icons to avoid delaying dashboard content.
- [x] Add regression coverage for the CDN URL, decorative alt text and lazy loading.

 
## Phase 14 — Dashboard (Part 176): Recover from unavailable server icons

- [x] Fall back to the server's initial when a Discord CDN icon is missing or cannot be loaded.
- [x] Keep the fallback decorative and preserve the server card's accessible name and selection behavior.
- [x] Add regression coverage for image-load failure and fallback rendering.

 
## Phase 14 — Dashboard (Part 177): Correct icon fallback test setup

- [x] Install the mocked session and guild responses before rendering the dashboard.
- [x] Keep the image-error regression test deterministic under React effect timing.
- [x] Preserve the production icon fallback implementation unchanged.

 
## Phase 14 — Dashboard (Part 178): Refresh managed server access

- [x] Add an explicit refresh action for the current user's manageable Discord servers.
- [x] Reload the selected server workspace after refreshing so configuration and RBAC capabilities stay current.
- [x] Clear a selected workspace when the refreshed server list no longer grants management access.
- [x] Handle expired dashboard sessions by clearing user and server state.
- [x] Expose the refresh operation with a busy state and prevent duplicate refresh requests.
- [x] Add regression coverage for refreshed server discovery, selected-workspace reload and access revocation.

 
## Phase 14 — Dashboard (Part 179): Copy the selected Discord server ID

- [x] Show the selected server's Discord guild ID in its overview.
- [x] Add a one-click copy action using the browser clipboard API.
- [x] Announce successful copying and report clipboard failures through the dashboard alert.
- [x] Add regression coverage for the displayed ID, clipboard payload and completion announcement.

 
## Phase 14 — Dashboard (Part 180): Cover refresh session and error recovery

- [x] Verify a refresh that receives HTTP 401 clears authenticated server state and returns to sign-in.
- [x] Verify a failed server-list refresh preserves the previously loaded server cards.
- [x] Verify refresh controls recover from errors and remain available for another attempt.

 
## Phase 14 — Dashboard (Part 181): Prevent duplicate server refreshes

- [x] Verify the refresh action disables itself while the server-list request is pending.
- [x] Expose the in-flight refresh on the server-selection region through `aria-busy`.
- [x] Verify repeated activation does not issue duplicate API requests and the control recovers afterward.


## Phase 14 — Dashboard (Part 182): AutoMod rule management API

- [x] Add guild-scoped list, create and delete endpoints for keyword and blocked-domain AutoMod rules.
- [x] Reuse canonical AutoMod normalization and reject invalid input and duplicate rules.
- [x] Enforce the server-computed `automod.manage` capability and authenticated actor identity on every operation.
- [x] Record create/delete audit events without exposing secrets or cross-guild rule data.
- [x] Add API regression coverage for normalization, validation, duplicate conflicts, deletion, missing rules and RBAC denial.
- [x] Update dashboard API documentation; frontend rule controls remain the next integration part.


## Phase 14 — Dashboard (Part 183): AutoMod rule controls

- [x] Include guild-scoped AutoMod rules in the permission-checked workspace response to avoid extra client round trips.
- [x] Add accessible keyword/domain creation controls and a configured-rule list with delete actions.
- [x] Handle duplicate, validation, missing-rule and general API failures without optimistic data loss.
- [x] Prevent duplicate in-flight mutations and ignore responses from stale guild selections.
- [x] Add responsive styling and regression tests for list/create/delete and conflict feedback.
- [x] Preserve `automod.manage` gating, API audit logging, and workspace compatibility.


## Phase 14 — Dashboard (Part 184): Toggle individual AutoMod rules

- [x] Add a strict PATCH endpoint for enabling/disabling a guild-scoped AutoMod rule.
- [x] Enforce automod.manage, authenticated actor attribution and guild isolation.
- [x] Audit actual enabled-state changes and suppress no-op audit events.
- [x] Add accessible pressed-state controls and update UI only after server confirmation.
- [x] Test strict boolean validation, missing rules, no-op updates and audit event contents.


## Phase 14 — Dashboard (Part 185): Search and filter AutoMod rules

- [x] Add a keyboard-accessible search field and type filter for configured rules.
- [x] Reuse accent-insensitive, case-insensitive normalization from server search.
- [x] Distinguish an empty ruleset from a search/filter result with no matches.
- [x] Reset filters when switching guild workspaces and test both search and type filtering.


## Phase 14 — Dashboard (Part 186): Filter AutoMod rules by status

- [x] Add enabled/disabled status filtering alongside text and rule-type filters.
- [x] Combine filters consistently without changing the underlying rule collection.
- [x] Reset all filter dimensions when switching guild workspaces.
- [x] Add regression coverage for both enabled and disabled views.


## Phase 14 — Dashboard (Part 187): Moderation case history API

- [x] Add a guild-scoped, read-only moderation case endpoint protected by the existing `logs.view` capability.
- [x] Support bounded cursor pagination and target, action and lifecycle-status filters.
- [x] Serialize Discord snowflakes as strings and bound untrusted reason text.
- [x] Reject unsupported filter values and preserve cross-guild isolation.
- [x] Document the endpoint and extend fake-database query coverage for moderation cases.
- [x] Integrate the case history into the dashboard UI in Part 188.


## Phase 14 — Dashboard (Part 188): Moderation case history UI

- [x] Add a permission-gated moderation case history panel using the Part 187 API.
- [x] Add action, status and target-member filters with bounded cursor pagination.
- [x] Prevent stale workspace responses from overwriting the currently selected server.
- [x] Reuse accessible dashboard form, loading, error and empty-state patterns.
- [x] Add interaction coverage for filtered loading and cursor pagination.
- [x] Verify the complete dashboard flow in CI, including filter query serialization and cursor pagination.


## Phase 14 — Dashboard (Part 189): Reset moderation case filters and workspace state

- [x] Add a server-confirmed clear-filters action that reloads the unfiltered first page.
- [x] Clear moderation case records, pagination, errors and filter drafts immediately when switching workspaces.
- [x] Preserve request-generation checks so late responses cannot repopulate another server's case history.
- [x] Add regression coverage for clearing filters and verifying the unfiltered request.
- [x] Verify dashboard tests and production worker deployment in CI/Railway.


## Phase 14 — Dashboard (Part 190): Show moderation case timing metadata

- [x] Present the recorded duration and expiry alongside each moderation case.
- [x] Format finite durations compactly; distinguish no expiry from malformed expiry timestamps.
- [x] Add semantic datetime metadata to case creation timestamps for assistive technology and browser tooling.
- [x] Add regression coverage for untimed and non-expiring cases.
- [x] Verify dashboard tests, container builds and worker deployment in CI/Railway.


## Phase 14 — Dashboard (Part 191): Moderation case API validation and isolation hardening

- [x] Correct the target Discord snowflake query pattern so valid numeric IDs are accepted.
- [x] Extend the fake query adapter to exercise descending cursor pagination with strict less-than semantics.
- [x] Add API integration coverage for numeric target filtering, action/status normalization, pagination, invalid/out-of-range IDs and guild isolation.
- [x] Add explicit regression coverage proving the endpoint enforces the internal logs.view RBAC capability.
- [x] Verify Python matrix, PostgreSQL restore integration, dashboard build and container builds in CI; verify the worker deployment in Railway.


## Phase 14 — Dashboard (Part 192): Copy complete moderation case details

- [x] Add a keyboard-accessible per-case action to copy a structured JSON record.
- [x] Include case number, action/status, target/moderator IDs, reason, duration and lifecycle timestamps.
- [x] Provide polite copied-state feedback and a visible error if clipboard access is unavailable.
- [x] Add interaction coverage for the copied payload and confirmation state.
- [x] Verify dashboard, Python and PostgreSQL integration CI; verify Railway worker deployment.


## Phase 14 — Dashboard (Part 193): Verify moderation history RBAC and workspace feedback isolation

- [x] Clear copied-case confirmation state whenever a server workspace changes.
- [x] Add a dashboard regression test proving the moderation history loader is hidden without logs.view.
- [x] Keep the server-provided capability as the UI gate and the API RBAC check as the security boundary.
- [x] Re-run dashboard interaction, Python API, PostgreSQL restore and container compatibility checks.
- [x] Verify this part's CI and Railway deployment.


## Phase 14 — Dashboard (Part 194): Distinguish missing and malformed moderation expiry values

- [x] Display "No expiry" only when the API explicitly returns a null expiry.
- [x] Display "Unknown" for malformed or unparseable expiry timestamps instead of misrepresenting them as non-expiring.
- [x] Preserve localized timestamps for valid expiry values and the existing null-duration behavior.
- [x] Add regression coverage for null and malformed expiry metadata.
- [x] Verify dashboard, Python, PostgreSQL integration and container CI; verify Railway worker deployment.


## Phase 14 — Dashboard (Part 195): Accurate moderation history empty states

- [x] Track whether moderation history has been successfully loaded for the current workspace.
- [x] Distinguish the initial not-yet-loaded state from a successful empty result or filters with no matches.
- [x] Reset the loaded marker when changing guilds and set it only after a current-workspace response succeeds.
- [x] Add an interaction regression test for the empty-result state.
- [x] Verify dashboard, Python, PostgreSQL integration and container CI; verify Railway worker deployment.


## Phase 14 — Dashboard (Part 195 follow-up): Await asynchronous workspace initialization in the empty-state test

- [x] Make the interaction test wait for the server workspace response before locating moderation history controls.
- [x] Assert the initial not-yet-loaded message directly, then verify the successful empty-result message after loading.
- [x] Re-run the complete CI matrix and Railway deployment verification.


## Phase 14 — Dashboard (Part 196): Accessible moderation target-filter validation

- [x] Associate the target-ID field with inline validation feedback and expose invalid state to assistive technology.
- [x] Move keyboard focus to the invalid field after rejecting a malformed Discord snowflake.
- [x] Expose the case list as the form's controlled region and announce loading state.
- [x] Add regression coverage proving invalid values do not trigger API requests.
- [x] Verify full CI matrix and Railway worker deployment.


## Phase 14 — Dashboard (Part 197): Moderation case CSV export API

- [x] Add a CSV export endpoint reusing the existing case-history authentication, guild access, RBAC and filters.
- [x] Bound exports to 5,000 records and signal truncation explicitly when additional cases remain.
- [x] Escape spreadsheet formula prefixes in every exported cell.
- [x] Add API integration coverage for filtered export, CSV response headers and formula-injection protection.
- [x] Document the export contract and permission requirements.
- [x] Verify Python matrix, PostgreSQL restore integration, dashboard build and container builds; verify Railway worker deployment.


## Phase 14 — Dashboard (Part 197 follow-up): Preserve the moderation case listing API documentation

- [x] Keep both the read-only paginated case-list endpoint and the CSV export endpoint documented.
- [x] Preserve the case list's target/action/status filters, cursor contract and string snowflake serialization in the reference.
- [x] Verify the export endpoint and full CI matrix.


## Phase 14 — Dashboard (Part 198): Filter-aware moderation case CSV export

- [x] Add an export action to the moderation case panel using the Part 197 API.
- [x] Carry the current target, action and status filters into the export URL.
- [x] Disable keyboard navigation and prevent activation when the target snowflake is invalid or a case request is loading.
- [x] Add interaction coverage for the exact filter-preserving export URL.
- [x] Verify dashboard tests, Python matrix, PostgreSQL integration and container builds; verify Railway worker deployment.


## Phase 14 — Dashboard (Part 199): Verify moderation export permission and invalid-filter gating

- [x] Extend the logs.view RBAC integration test to cover the CSV export endpoint as well as the list endpoint.
- [x] Verify the dashboard export link becomes non-focusable and non-activatable for malformed target IDs.
- [x] Preserve server-side permission enforcement as the authoritative control for direct export requests.
- [x] Verify full CI matrix and Railway worker deployment.


## Phase 14 — Dashboard (Part 198 follow-up): Correct the test fixture's guild identifier

- [x] Align the expected export URL with the managed-guild fixture's actual Discord ID.
- [x] Keep the filter-order assertion intact; production export URL construction was correct.
- [x] Re-run dashboard tests and full CI matrix.


## Phase 14 — Dashboard (Part 200): Bound moderation case exports and signal truncation

- [x] Add an integration test with more than 5,000 matching cases to verify the export cap.
- [x] Verify the CSV contains exactly 5,000 data rows plus its header.
- [x] Verify the response advertises truncation with `X-Export-Truncated: true` when older cases remain.
- [x] Record successful CI and Railway verification for the completed Parts 197–199.
- [x] Verify the new export-boundary test across the full CI matrix and Railway deployment.


## Phase 14 — Dashboard (Part 201): Clipboard failure feedback for moderation case export details

- [x] Add a regression test for browsers or permission contexts where clipboard writes are rejected.
- [x] Verify the dashboard reports a visible, accessible alert instead of silently failing.
- [x] Preserve the existing copy-success feedback and user-initiated-only clipboard behavior.
- [x] Verify dashboard, Python, PostgreSQL and container CI; verify Railway worker deployment.


## Phase 14 — Dashboard (Part 202): Verify export control is absent without logs.view

- [x] Extend the dashboard permission-gating test to verify the CSV export link is not rendered without logs.view.
- [x] Keep the API export endpoint independently protected against direct requests without the capability.
- [x] Mark Parts 198 and 201 verification complete after their full CI matrices and Railway deployments succeeded.
- [x] Verify the updated dashboard regression suite and Railway worker deployment.


## Phase 14 — Dashboard (Part 203): Cross-surface compatibility regression pass

- [x] Confirm the full Python suite continues to cover prefix/slash command inventory parity, nested command registration and dynamic help discovery.
- [x] Confirm shared status/health telemetry and command latency tests remain in the full regression run.
- [x] Confirm RBAC, audit logging, moderation policy, backup/restore, scheduler and role-lifecycle suites remain included.
- [x] Confirm dashboard tests/build, Python 3.11/3.12/3.13, PostgreSQL restore integration and both container builds pass together.
- [x] Confirm the existing Railway Calypsa worker deployment succeeds without creating a duplicate bot service.


## Phase 15 — Production readiness (Part 204): Verify the complete migration chain on PostgreSQL

- [x] Extend migration graph validation to require exactly one head and reject cycles.
- [x] Add a dedicated PostgreSQL CI preflight that applies every Alembic migration from an empty database.
- [x] Run Alembic's schema drift check against current SQLAlchemy metadata after upgrade.
- [x] Keep production data untouched; migration execution is isolated to the ephemeral CI PostgreSQL service.
- [x] Verify migration upgrade, schema check, restore integration, Python matrix and container/dashboard builds.


## Phase 15 — Production readiness (Part 204 follow-up): Supply the migration runner's database URL in CI

- [x] Preserve TEST_DATABASE_URL for the backup restore integration tests.
- [x] Also provide DATABASE_URL to Alembic's existing environment configuration, pointing only at the ephemeral PostgreSQL service.
- [x] Re-run the migration upgrade and schema drift check; both now pass against the fresh PostgreSQL CI database.


## Phase 15 — Production readiness (Part 204 follow-up 2): Reconcile model indexes with the applied migration history

- [x] Preserve the temporary-role expiry index already created by migration 0009 in SQLAlchemy metadata.
- [x] Remove the redundant implicit dashboard-session expiry index from metadata while retaining the explicit migration-backed expiry index.
- [x] Leave historical migrations unchanged so existing deployments do not receive altered migration semantics.
- [x] Re-run Alembic upgrade/check and PostgreSQL restore integration; zero schema drift remains.


## Phase 15 — Production readiness (Part 204 follow-up 4): Match structure recovery expiry index metadata

- [x] Retain the standalone expiry index created by migration 0028 in SQLAlchemy metadata.
- [x] Keep the composite guild/actor/expiry index and the standalone expiry index both represented.
- [x] Remove only the duplicate implicit dashboard-session expiry index, preserving migration 0030's explicit index.
- [x] Re-run the PostgreSQL migration/schema check and restore integration suite.


## Phase 15 — Production readiness (Part 204 verification): Migration chain is clean on fresh PostgreSQL

- [x] Apply all 30 Alembic revisions from an empty PostgreSQL 16 database through head 0030.
- [x] Confirm Alembic reports the expected current revision and no autogenerate schema drift.
- [x] Confirm PostgreSQL backup/restore integration tests pass after migrations.
- [x] Keep the production Railway database untouched; this verification ran only against ephemeral CI PostgreSQL.


## Phase 15 — Production readiness (Part 205): Operational runbook and safe release procedure

- [x] Add an operations runbook covering environment variables, service topology, health checks, backups, migrations, deployment verification and rollback boundaries.
- [x] Correct dashboard deployment documentation: neither the Discord worker nor API automatically applies Alembic migrations.
- [x] Add a release checklist that separates CI verification from production-only approvals and checks.
- [x] Document that the current Railway topology contains the existing Discord worker and PostgreSQL; dashboard API/frontend require separately approved services and OAuth credentials.
- [x] Preserve the single-worker topology and avoid creating duplicate paid services or running concurrent migration jobs.


## Phase 15 — Production readiness (Part 206): Dashboard authentication readiness probe

- [x] Add a separate `/health/auth-ready` endpoint without changing liveness or database-readiness semantics.
- [x] Require an initialized encrypted session store and valid OAuth client ID, client secret, HTTPS redirect URI and session secret.
- [x] Return only generic failure categories; never expose credentials or session secrets.
- [x] Add regression coverage for fully configured, missing OAuth and unavailable session-store states.
- [x] Document the new probe for API operations; keep Railway worker topology unchanged.


## Phase 15 — Production readiness (Part 207): Dashboard frontend security headers and cache policy

- [x] Add a restrictive same-origin Content Security Policy while allowing only the dashboard's required Google Fonts and Discord CDN image origins.
- [x] Add HSTS, nosniff, frame denial, referrer and permissions policies.
- [x] Keep hashed build assets immutable and cacheable while making the HTML entrypoint revalidate on every navigation.
- [x] Repeat security headers in locations that define their own cache headers to avoid Nginx add_header inheritance gaps.
- [x] Verify frontend container build and full CI matrix.


## Phase 15 — Production readiness (Part 208): Validate the rendered Nginx runtime configuration in CI

- [x] Extend container CI beyond image build to execute the unprivileged Nginx entrypoint with a test API upstream.
- [x] Run `nginx -t` after the official template substitution step to catch invalid directives and template/rendering errors.
- [x] Verify the expanded CI matrix and existing Railway worker deployment.


## Phase 15 — Production readiness (Part 209): Assert Nginx security policy and proxy preservation after template rendering

- [x] Verify the configured API upstream survives environment substitution.
- [x] Verify Nginx variables such as `$host` remain intact after template rendering.
- [x] Verify CSP, HSTS and no-store HTML cache policy are present in the generated runtime configuration.
- [x] Keep the actual API private and validate only against a local CI placeholder upstream.
- [x] Verify the expanded CI matrix and Railway worker deployment (GitHub Actions Tests run #1183 passed; Railway worker deployment verified SUCCESS).


## Phase 15 — Production readiness (Part 210): Align migration runbooks with the live Railway pre-deploy configuration

- [x] Inspect the live Railway Calypsa service configuration and confirm its single pre-deploy command is `alembic upgrade head`.
- [x] Verify the latest production worker deployment passed that pre-deploy step and then connected to PostgreSQL and the Discord gateway.
- [x] Correct root README, dashboard deployment guide, operations runbook and release checklist so they do not incorrectly instruct a competing manual migration.
- [x] Preserve one migration runner; the standalone dashboard API does not run Alembic.
- [x] Keep CI's 32-character revision-ID guard, which prevents recurrence of the prior PostgreSQL `varchar(32)` Alembic version-column failure.


## Phase 15 — Production readiness (Part 209 follow-up): Correct shell escaping in the Nginx policy assertions

- [x] Preserve the literal Nginx `$host` variable through the CI shell layer with exactly one escape character.
- [x] Match the quoted no-store cache directive without depending on shell-embedded quote escaping.
- [x] Re-run the rendered Nginx configuration check and full CI matrix (GitHub Actions Tests run #1183 passed).


## Phase 15 — Production readiness (Part 211): Static quality and dependency vulnerability gates

- [x] Add a dedicated CI job for Ruff checks across application source and tests.
- [x] Add a strict Python dependency audit covering the resolved runtime and development dependency graph.
- [x] Keep this job independent of Railway deployment and production credentials.
- [x] Resolve any existing lint or dependency findings and verify the full CI matrix (Ruff/dependency audit and complete GitHub Actions Tests run #1183 passed).


## Phase 15 — Production readiness (Part 211 follow-up 2): Audit installed dependencies and exercise the real Nginx entrypoint

- [x] Exclude the local editable Calypsa package itself from PyPI vulnerability lookup while auditing all installed third-party dependencies.
- [x] Restrict Nginx template substitution to CALYPSA_API_UPSTREAM so built-in Nginx variables cannot be accidentally expanded.
- [x] Run the frontend container normally, allowing its official entrypoint to render templates before inspecting the resulting config with docker exec.
- [x] Verify dependency audit, correctness lint, rendered proxy/security directives and all CI jobs.


## Phase 15 — Production readiness (Part 211 follow-up 3): Exclude the local editable package from the installed-environment audit

- [x] Remove only the repository's editable Calypsa distribution from the audit environment after its dependencies are installed.
- [x] Keep all third-party runtime and development packages installed for pip-audit scanning.
- [x] Avoid relying on pip-audit's editable skip handling for locally installed distributions.
- [x] Verify dependency audit, Ruff correctness checks, Nginx entrypoint rendering and full CI.


## Phase 15 — Production readiness (Part 214): Own dashboard Nginx template rendering explicitly

- [x] Stop relying on implicit template processing in the Nginx Inc unprivileged image.
- [x] Add an explicit envsubst entrypoint that renders only `CALYPSA_API_UPSTREAM` and preserves `$host`, `$scheme` and other Nginx variables.
- [x] Validate that the upstream is an HTTP(S) URL with a restricted character set; fail startup if missing or malformed.
- [x] Ensure the generated configuration directory is writable by the unprivileged UID 101.
- [x] Verify live-container startup, rendered proxy/security directives, fail-closed behavior and complete CI.


## Phase 15 — Production readiness (Part 211 follow-up 5): Upgrade audited Python dependencies

- [x] Raise cryptography to 50.0.0, the first non-vulnerable release identified by the CI advisory database.
- [x] Raise the development pytest floor to 9.0.3, the first non-vulnerable release identified by the CI advisory database.
- [x] Keep all package ranges bounded to the next major version and rerun the full Python compatibility matrix.
- [x] Confirm pip-audit reports no known vulnerabilities and regression suites pass.


## Phase 15 — Production readiness (Part 211 follow-up 6): Preserve warning-policy response data while clearing lint findings

- [x] Restore the policy result assignment in the warning escalation configure command because its confirmation message displays the persisted threshold, window and timeout.
- [x] Remove only the unused return assignment in the disable command, which intentionally sends a fixed confirmation.
- [x] Re-run Ruff F diagnostics and all command regression tests.


## Phase 15 — Production readiness (Part 216): Audit resolved dashboard dependencies

- [x] Add an npm audit gate after npm resolves the frontend dependency graph in CI.
- [x] Fail the release gate on high and critical npm advisories.
- [x] Keep the audit independent of Railway and production credentials.
- [x] Verify npm audit and the full test/build/container matrix (GitHub Actions Tests run #1183 passed).


## Phase 15 — Production readiness (Part 216 follow-up): Upgrade vulnerable Vitest and Tinypool dependency chain

- [x] Update the direct Vitest development dependency to the first npm-advisory fixed release (5.1.2).
- [x] Allow npm to resolve the fixed @vitest/mocker and tinypool versions without forcing unrelated dependency changes.
- [x] Verify npm audit, Vitest suite, dashboard production build and complete CI (GitHub Actions Tests run #1183 passed; production worker deployment succeeded).


## Phase 14 — Operational Observability (Part 13): Container memory-limit utilization

- Read cgroup v2 `memory.current`/`memory.max` and fall back to cgroup v1 memory usage/limit files.
- Report container memory-limit utilization independently from process RSS.
- Treat missing, malformed and unlimited cgroup limits as unavailable; missing telemetry never breaks the status command.
- Raise a conservative health warning at 90% utilization and include the metric in the shared status summary.
- Add cgroup v1/v2 parsing, unlimited-limit, missing-file, threshold and snapshot regression tests.
- Preserve prefix/slash status parity, existing `logs.view` gating, bounded telemetry and the existing worker topology.


## Phase 15 — Production readiness (Part 218): Avoid redundant Discord application-command synchronization

- [x] Hash the complete serialized global or development-guild command tree after all core and prefix-cog commands are registered.
- [x] Persist the last successfully synchronized hash in PostgreSQL, scoped separately for global and development-guild commands.
- [x] Skip Discord command PUT requests when the local definitions are unchanged, including documentation-only deployments.
- [x] Add a validated COMMAND_SYNC_FORCE override for one-off recovery or deliberate forced synchronization.
- [x] Preserve the existing sync-on-change behavior when commands are added, removed, or their descriptions/options/permissions change.
- [x] Verify migration 0031, deterministic fingerprinting, persisted hash behavior, Python 3.11/3.12/3.13 matrix and Railway worker startup (GitHub Actions Tests run #1188 passed; Railway deployment SUCCESS).


## Phase 14 — Operational Observability (Part 14): Database connection-pool utilization

- [x] Report configured SQLAlchemy pool capacity (base pool size plus maximum overflow) in the shared health snapshot.
- [x] Calculate bounded checked-out connection utilization without depending on SQLAlchemy private pool attributes.
- [x] Raise an actionable health warning at 90% utilization while preserving the existing overflow warning.
- [x] Add snapshot, summary and threshold regression tests; retain best-effort behavior when settings or pool telemetry are unavailable.
- [x] Preserve prefix/slash status parity, existing `logs.view` authorization and the single-worker Railway topology.
- [x] Verify Python 3.11/3.12/3.13, PostgreSQL restore integration, dashboard build, security/quality and both container builds (GitHub Actions Tests run #1191 passed); verify the existing Railway worker deployment SUCCESS.


## Phase 15 — Production readiness (Part 219): Configurable timed role-based mutes

- [x] Add per-guild mute-role configuration with role hierarchy, bot/moderator Manage Roles, RBAC and exemption checks.
- [x] Add bounded 1-minute to 30-day role mutes and manual unmute with durable moderation cases and audit events.
- [x] Reuse the existing PostgreSQL temporary-role expiry records and worker so expirations survive bot restarts without another worker.
- [x] Add prefix and slash command parity, RBAC catalog/default role, dynamic help category, dashboard visibility and migration 0032.
- [x] Revalidate role hierarchy for every mute/unmute; reject administrative/moderation permissions at setup and before each new mute while preserving manual unmute as a recovery path.
- [x] Add regression tests for duration bounds, configuration audit, privileged-role rejection and post-configuration permission changes.
- [x] Verify migration 0032, Python 3.11/3.12/3.13, PostgreSQL restore integration, dashboard build, security/quality and both container builds (GitHub Actions Tests run #1194 passed); verify the existing Railway worker deployment SUCCESS.


## Phase 15 — Production readiness (Part 220): Reliable temporary-role expiry for uncached members

- [x] Preserve the zero-network fast path when the target member is already cached.
- [x] Fetch uncached members from Discord before attempting to remove an expired role.
- [x] Retire an expiry record only when the member has departed or the role is no longer present; retain records after transient Discord API failures.
- [x] Add regression tests for cached and uncached member resolution.
- [x] Verify Python 3.11/3.12/3.13, PostgreSQL integration, dashboard/container CI and Railway worker deployment; all seven CI jobs passed and the existing Railway worker reports SUCCESS.


## Phase 14 — Operational Observability (Part 15): Temporary-role expiry backlog

- [x] Report the number of expired temporary-role records awaiting cleanup and the oldest overdue age.
- [x] Report whether the existing temporary-role expiry task is running or stopped.
- [x] Raise a conservative warning for a stopped worker or a backlog at least 120 seconds overdue.
- [x] Add database snapshot, summary and warning-threshold regression tests; preserve best-effort health behavior.
- [x] Verify Python 3.11/3.12/3.13, PostgreSQL restore integration, dashboard build, security/quality and both container builds (GitHub Actions Tests run #1201 passed); verify the existing Railway worker deployment SUCCESS.


## Phase 15 — Production readiness (Part 222): Preserve manual unmute as a safety recovery path

- [x] Reject new role-mute assignments if the configured role gains administrative or moderation permissions after setup.
- [x] Keep manual unmute available when a configured role becomes unsafe, while retaining actor authorization, hierarchy and Manage Roles checks.
- [x] Add a service-level regression test proving unsafe roles cannot be newly assigned but can still be removed immediately.
- [x] Verify Python 3.11/3.12/3.13, PostgreSQL restore integration, dashboard build, security/quality and both container builds (GitHub Actions Tests run #1198 passed); verify the existing Railway worker deployment SUCCESS.


## Phase 15 — Production readiness (Part 223): Serialize timed mute assignment changes

- [x] Acquire the existing per-guild moderation case-counter row lock before reading a timed-role assignment during apply.
- [x] Apply the same serialization before assignment inspection during manual unmute.
- [x] Hold the lock through the existing transaction commit so concurrent timed mute operations cannot both observe an absent assignment.
- [x] Add regression tests asserting lock-before-read ordering for apply and unmute.
- [x] Verify Python 3.11/3.12/3.13, PostgreSQL restore integration, dashboard build, security/quality and both container builds (GitHub Actions Tests run #1203 passed); verify the existing Railway worker deployment SUCCESS.


## Phase 15 — Production readiness (Part 224): Protect timed mute extensions from expiry races

- [x] Re-check each candidate expiry record under a PostgreSQL row lock immediately before Discord role removal.
- [x] Hold the row lock across Discord removal and expiry-record cleanup so a concurrent extension cannot be lost.
- [x] Lock the same assignment row during timed mute apply, manual unmute and generic temporary-role extensions.
- [x] Add regression coverage proving an expiry record extended into the future is no longer considered due.
- [x] Verify Python 3.11/3.12/3.13, PostgreSQL restore integration, dashboard build, security/quality and both container builds (GitHub Actions Tests run #1205 passed); verify the existing Railway worker deployment SUCCESS.


## Phase 15 — Production readiness (Part 225): Race-safe temporary-role grants and failure cleanup

- [x] Use an atomic PostgreSQL upsert on the guild/member/role unique key to serialize concurrent grants and extensions.
- [x] Keep SQLite-compatible upsert behavior for isolated unit tests and local development.
- [x] Make failed Discord-assignment cleanup conditional on the expiry timestamp created by that attempt.
- [x] Preserve a newer concurrent extension and emit expiry audit history only when the matching record was actually deleted.
- [x] Add regression coverage for extension preservation during stale failure cleanup.
- [x] Verify Python 3.11/3.12/3.13, PostgreSQL restore integration, dashboard build, security/quality and both container builds (GitHub Actions Tests run #1210 passed); verify the existing Railway worker deployment SUCCESS.


## Phase 15 — Production readiness (Part 226): Prevent temporary-role expiry backlog starvation

- [x] Replace the fixed first-100 due-record query with stable keyset pagination ordered by expiry timestamp and record ID.
- [x] Continue processing later due records when an earlier record must be retained because its guild/member/role is unavailable or Discord permissions/API conditions prevent cleanup.
- [x] Preserve the per-record PostgreSQL row lock and expiry re-check across Discord role removal; preserve the existing single worker and retry-on-next-cycle behavior.
- [x] Add regression tests for multi-page backlogs with identical expiry timestamps and invalid page-size rejection.
- [x] Verify Python 3.11/3.12/3.13, PostgreSQL restore integration, dashboard build, security/quality and both container builds (GitHub Actions Tests run #1206 passed); verify the existing Railway worker deployment SUCCESS.


## Phase 15 — Production readiness (Part 227): Isolate temporary-role expiry record failures

- [x] Catch unexpected per-record failures inside the existing expiry page loop rather than aborting the entire page.
- [x] Retain the failed record in PostgreSQL for the next cycle and log its record ID without logging sensitive member or guild data.
- [x] Continue processing later records in the same page; preserve keyset cursor advancement, row-lock revalidation and Discord permission checks.
- [x] Add a worker-level regression test proving a failure on the first record does not prevent later records from being visited.
- [x] Verify Python 3.11/3.12/3.13, PostgreSQL restore integration, dashboard build, security/quality and both container builds (GitHub Actions run #1214 passed); verify the existing Railway worker deployment SUCCESS.


## Phase 15 — Production readiness (Part 228): Shut down role lifecycle workers cleanly

- [x] Cancel and await the temporary-role expiry and community giveaway tasks during graceful bot shutdown.
- [x] Perform cancellation before disposing the shared PostgreSQL engine so no worker continues against a closed pool.
- [x] Clear task references after cancellation and retain the existing single-process worker topology.
- [x] Add a lifecycle regression test proving both workers are stopped before database disposal.
- [x] Verify Python 3.11/3.12/3.13, PostgreSQL restore integration, dashboard build, security/quality and both container builds (GitHub Actions Tests run #1215 passed, 7/7 jobs); verify the existing single Railway Calypsa worker and PostgreSQL deployment SUCCESS on commit `2ca3b9d`.


## Phase 15 — Production readiness (Part 229): Make giveaway completion recoverable

- [x] Persist whether an expired giveaway's result has been announced, and index the pending-announcement query.
- [x] Include already-drawn but unannounced giveaways in the existing worker's due queue so a restart or Discord edit failure cannot silently lose the result.
- [x] Reuse persisted winners on retries; update the original giveaway message with a replaceable result field rather than creating duplicate announcement messages.
- [x] Allow the expiry worker to import reaction entrants after the deadline while keeping normal participant joins closed.
- [x] Preserve the single-worker topology and existing command, permission, help, and audit surfaces; no user-facing command or RBAC change.
- [x] Verify migration 0033, Python 3.11/3.12/3.13, PostgreSQL restore integration, dashboard build, security/quality and both container builds (GitHub Actions run #1217 passed, 7/7 jobs); verify the existing single Railway Calypsa worker and PostgreSQL deployment SUCCESS on commit `0b1f690`.


## Phase 15 — Production readiness (Part 230): Prevent giveaway backlog starvation

- [x] Add stable keyset pagination ordered by expiry timestamp and giveaway ID for pending giveaway completion records.
- [x] Continue past unavailable guilds/channels and Discord/API failures so an early pending record cannot starve later giveaways.
- [x] Validate bounded page sizes and retain pending records for retry on the next cycle.
- [x] Serialize both participant joins and leaves with row locks to prevent concurrent JSON entrant-list updates from overwriting one another.
- [x] Add worker regression coverage for pagination across equal expiry timestamps and unavailable early records.
- [x] Verify Python 3.11/3.12/3.13, PostgreSQL restore integration, dashboard build, security/quality and both container builds (GitHub Actions run #1219 passed, 7/7 jobs); verify the existing single Railway Calypsa worker and PostgreSQL deployment SUCCESS on commit `f9072f1`.


## Phase 15 — Production readiness (Part 231): Keep rerolled winners synchronized

- [x] When a completed giveaway is rerolled, reset its durable announcement marker so the existing worker republishes the updated winner list on the original giveaway message.
- [x] Preserve the previous winner history and completed timestamp; exclude previous winners from the reroll candidate pool.
- [x] Reuse the idempotent result-field update and existing pending-announcement retry path; do not create another worker or duplicate result field.
- [x] Add a regression test for winner selection, retained winner history, and announcement re-queueing.
- [x] Preserve the existing community.manage authorization and prefix command usage; no new command or RBAC permission is introduced.
- [x] Verify Python 3.11/3.12/3.13, PostgreSQL restore integration, dashboard build, security/quality and both container builds (GitHub Actions run #1221 passed, 7/7 jobs); verify the existing single Railway Calypsa worker and PostgreSQL deployment SUCCESS on commit `b952152`.


## Phase 15 — Production readiness (Part 232): Fence stale giveaway announcement completions

- [x] Require the announcement completion update to match the exact winner snapshot rendered to Discord.
- [x] Leave the announcement pending if a concurrent reroll changes winners while an older result edit is in flight.
- [x] Preserve row locking and the existing retry loop so the next cycle publishes the latest winner history.
- [x] Add a regression test proving stale winner snapshots cannot mark a newer result as delivered.
- [x] Preserve existing prefix command authorization, help and usage; no new command, permission or migration.
- [x] Verify Python 3.11/3.12/3.13, PostgreSQL restore integration, dashboard build, security/quality and both container builds (GitHub Actions run #1222 passed, 7/7 jobs); verify the existing single Railway Calypsa worker and PostgreSQL deployment SUCCESS on commit `44bd2a3`.


## Phase 15 — Production readiness (Part 233): Audit giveaway rerolls

- [x] Emit a durable giveaway_rerolled audit event after an authorized reroll succeeds.
- [x] Record the actor, giveaway resource, prior winners, newly selected winners and full winner history.
- [x] Route the event through the existing audit notification dispatcher and outbox when configured.
- [x] Preserve the existing community.manage check, prefix usage, and durable original-message resynchronization.
- [x] Verify Python 3.11/3.12/3.13, PostgreSQL restore integration, dashboard build, security/quality and both container builds (GitHub Actions run #1223 passed, 7/7 jobs); verify the existing single Railway Calypsa worker and PostgreSQL deployment SUCCESS on commit `7467986`.


## Phase 15 — Production readiness (Part 234): Prevent duplicate open tickets

- [x] Enforce one open ticket per guild/member with a database-level partial unique index on both PostgreSQL and SQLite.
- [x] Retain existing per-guild and per-member ticket lookup behavior and allow a new ticket after the prior one is closed.
- [x] Create the Discord channel and opening notice before database persistence; remove the channel if persistence loses a concurrent-open race or otherwise fails.
- [x] Return a clear already-open response for the unique-conflict path and keep generic failure cleanup safe.
- [x] Preserve existing ticket opener/staff authorization, command usage and channel overwrites; no new worker or RBAC permission.
- [x] Verify migration 0034, Python 3.11/3.12/3.13, PostgreSQL restore integration, dashboard build, security/quality and both container builds (GitHub Actions run #1224 passed, 7/7 jobs); verify the existing single Railway Calypsa worker and PostgreSQL deployment SUCCESS on commit `81be656`.


## Phase 15 — Production readiness (Part 235): Serialize ticket closure

- [x] Re-fetch and lock an open ticket row inside the close transaction before changing its status or transcript.
- [x] Return a clear already-closed result when another close operation wins the race; never overwrite the first transcript or closer.
- [x] Emit a durable ticket_closed audit event with actor, opener, channel, ticket resource and transcript size after a successful close.
- [x] Preserve opener/staff authorization, transcript archival, channel deletion and existing command usage.
- [x] Verify Python 3.11/3.12/3.13, PostgreSQL restore integration, dashboard build, security/quality and both container builds (GitHub Actions run #1225 passed, 7/7 jobs); verify the existing single Railway Calypsa worker and PostgreSQL deployment SUCCESS on commit `8eaca51`.


## Phase 15 — Production readiness (Part 236): Audit ticket openings

- [x] Emit a durable ticket_opened audit event after the ticket record and Discord channel are successfully created.
- [x] Record the actor/opener, channel, ticket resource ID and reason length without copying user-provided ticket text into audit metadata.
- [x] Route the event through the existing audit outbox and notification dispatcher when configured.
- [x] Preserve duplicate-open protection, cleanup on persistence failure, existing channel overwrites and opener/staff authorization.
- [x] Verify Python 3.11/3.12/3.13, PostgreSQL restore integration, dashboard build, security/quality and both container builds (GitHub Actions run #1229 passed, 7/7 jobs); verify the existing single Railway Calypsa worker and PostgreSQL deployment SUCCESS on commit `9eb4a38`.


## Phase 15 — Production readiness (Part 237): Audit ticket configuration changes

- [x] Emit a durable ticket_settings_configured event after the authorized configuration transaction succeeds.
- [x] Record the acting administrator and category, staff-role and transcript-destination IDs as structured resource metadata.
- [x] Route the event through the existing audit outbox/notification dispatcher without duplicating audit persistence code.
- [x] Preserve community.manage authorization, existing command usage and configured ticket behavior.
- [x] Verify Python 3.11/3.12/3.13, PostgreSQL restore integration, dashboard build, security/quality and both container builds (GitHub Actions run #1230 passed, 7/7 jobs); verify the existing single Railway Calypsa worker and PostgreSQL deployment SUCCESS on commit `821ee2c`.


## Phase 15 — Production readiness (Part 238): Preserve tickets when transcript archival fails

- [x] Archive the transcript before committing ticket closure; a missing destination or Discord permission/API failure leaves the ticket open for retry.
- [x] Hold the open-ticket row lock through archive delivery and final closure to serialize concurrent close attempts.
- [x] Add a stable ticket marker and inspect recent archive history before sending, preventing duplicate transcripts when delivery succeeded but the database commit did not.
- [x] Emit ticket_closed audit only after archive and closure both succeed; retain the full transcript in PostgreSQL.
- [x] Add a regression test proving archive failure does not close or delete the ticket channel.
- [x] Verify Python 3.11/3.12/3.13, PostgreSQL restore integration, dashboard build, security/quality and both container builds (GitHub Actions run #1231 passed, 7/7 jobs); verify the existing single Railway Calypsa worker and PostgreSQL deployment SUCCESS on commit `54b2b97`.


## Phase 15 — Production readiness (Part 239): Handle ticket channel cleanup failures

- [x] Catch Discord permission/API failures when deleting a ticket channel after successful archival and database closure.
- [x] Emit a durable ticket_channel_delete_failed audit event with actor, opener, ticket resource and error category.
- [x] Tell the user the ticket is already closed/archived but the channel requires manual staff cleanup.
- [x] Preserve successful closure and transcript archival state; do not reopen the ticket after a channel deletion failure.
- [x] Verify Python 3.11/3.12/3.13, PostgreSQL restore integration, dashboard build, security/quality and both container builds (GitHub Actions run #1233 passed, 7/7 jobs); verify the existing single Railway Calypsa worker and PostgreSQL deployment SUCCESS on commit `c89e0b0`.


## Phase 15 — Production Readiness (Part 240): Archive complete ticket transcripts

- [x] Replace the truncated 1,800-character transcript excerpt with a UTF-8 text attachment containing the complete retained transcript.
- [x] Keep the stable ticket marker in the archive message so retries can detect an already-delivered transcript.
- [x] Preserve the archive-before-close transaction ordering and leave tickets open when file upload fails.
- [x] Add regression coverage proving the attachment includes content beyond the former message excerpt limit.
- [x] Preserve complete content for every captured message and persist the same transcript without truncation in PostgreSQL TEXT (Part 241 follow-up).
- [x] Verify Python 3.11/3.12/3.13, PostgreSQL restore integration, dashboard build, security/quality and both container builds (GitHub Actions run #1237 passed, 7/7 jobs); verify the existing single Railway Calypsa worker and PostgreSQL deployment SUCCESS on commit `3308251`.


## Phase 15 — Production Readiness (Part 241): Preserve full ticket transcript content in durable storage

- [x] Remove the 1,500-character per-message clipping so the transcript attachment contains each captured message in full.
- [x] Replace the fixed VARCHAR(50000) transcript column with TEXT and remove the 50,000-character persistence truncation.
- [x] Add migration 0035 using a batch column alteration compatible with SQLite-based migration tests and PostgreSQL production.
- [x] Add a persistence regression test for transcripts longer than 50,000 characters and preserve existing transcript rows during migration.
- [x] Keep the existing 200-message history capture bound, stable archive marker, archive-before-close ordering, ticket authorization and audit behavior.
- [x] Verify Python 3.11/3.12/3.13, PostgreSQL restore integration, dashboard build, security/quality and both container builds (GitHub Actions run #1238 passed, 7/7 jobs); verify the existing single Railway Calypsa worker and PostgreSQL deployment SUCCESS on commit `8bb8b38`.


## Phase 15 — Production Readiness (Part 242): Include attachment and embed references in ticket transcripts

- [x] Include every captured message attachment filename, size and CDN URL in the transcript text file.
- [x] Serialize embed payloads into the transcript so diagnostic cards and linked context are not silently omitted.
- [x] Preserve message content, timestamps, authors, mention escaping and the bounded 200-message history scan.
- [x] Keep attachment/embed metadata in the same durable PostgreSQL transcript and archive file; retain archive-before-close and existing authorization/audit behavior.
- [x] Add regression coverage for attachment URL and embed content inclusion.
- [x] Verify Python 3.11/3.12/3.13, PostgreSQL restore integration, dashboard build, security/quality and both container builds (GitHub Actions run #1239 passed, 7/7 jobs); verify the existing single Railway Calypsa worker and PostgreSQL deployment SUCCESS on commit `259409e`.


## Phase 15 — Production Readiness (Part 243): Capture the latest ticket messages in chronological order

- [x] Query Discord history newest-first with the existing 200-message bound so long-running tickets retain their most recent context.
- [x] Reverse the bounded result before rendering so the archived transcript remains chronological.
- [x] Preserve full message content, attachment/embed metadata, mention escaping and durable transcript storage.
- [x] Add regression coverage proving the latest 200 messages are retained and ordered oldest-to-newest.
- [x] Verify Python 3.11/3.12/3.13, PostgreSQL restore integration, dashboard build, security/quality and both container builds (GitHub Actions run #1240 passed, 7/7 jobs); verify the existing single Railway Calypsa worker and PostgreSQL deployment SUCCESS on commit `ee46a04`.


## Phase 15 — Production Readiness (Part 244): Restore idempotent giveaway winner notifications

- [x] Restore the Discord winner notification with user-only allowed mentions while retaining the original giveaway-message result embed.
- [x] Add a stable per-giveaway notification marker and check recent channel history before sending.
- [x] Keep announcement completion fenced by the expected winner snapshot; a database failure after Discord delivery retries without duplicate notifications.
- [x] Add regression coverage for the send-success/DB-failure/retry path and mention restrictions.
- [x] Verify Python 3.11/3.12/3.13, PostgreSQL restore integration, dashboard build, security/quality and both container builds (GitHub Actions run #1241 passed, 7/7 jobs); verify the existing single Railway Calypsa worker and PostgreSQL deployment SUCCESS on commit `a353793`.


## Phase 15 — Production Readiness (Part 245): Audit orphan ticket channels when cleanup fails

- [x] Detect Discord permission/API failures while deleting a newly created ticket channel after a database or duplicate-open failure.
- [x] Emit a durable ticket_channel_cleanup_failed audit event with actor, orphan channel ID, cleanup reason and error category.
- [x] Tell the requester when a temporary channel remains and requires manual staff cleanup.
- [x] Preserve duplicate-open protection, existing ticket creation rollback behavior and the single-worker architecture.
- [x] Add regression coverage for both database creation failures and unique-constraint race cleanup failures.
- [x] Verify Python 3.11/3.12/3.13, PostgreSQL restore integration, dashboard build, security/quality and both container builds (GitHub Actions run #1242 passed, 7/7 jobs); verify the existing single Railway Calypsa worker and PostgreSQL deployment SUCCESS on commit `4272d70`.


## Phase 15 — Production Readiness (Part 246): Prevent spoofed giveaway notification markers

- [x] Treat a giveaway result marker as delivered only when it appears in a message authored by the current Calypsa bot user.
- [x] Ignore user-authored messages that imitate the visible marker so participants cannot suppress legitimate winner notifications.
- [x] Preserve stable marker retries, user-only allowed mentions, expected-winner fencing and the single existing community worker.
- [x] Extend regression coverage with a spoofed user marker followed by the bot-authored delivery marker.
- [x] Verify Python 3.11/3.12/3.13, PostgreSQL restore integration, dashboard build, security/quality and both container builds (GitHub Actions run #1243 passed, 7/7 jobs); verify the existing single Railway Calypsa worker and PostgreSQL deployment SUCCESS on commit `a3cd093`.


## Phase 15 — Production Readiness (Part 247): Prevent spoofed ticket transcript markers

- [x] Treat a ticket transcript marker as delivered only when it appears in a message authored by the current Calypsa bot user.
- [x] Ignore user-authored messages that imitate the ticket marker so staff or participants cannot suppress required transcript archival.
- [x] Preserve archive-before-close ordering, full transcript attachments, retry behavior and the existing ticket row lock.
- [x] Extend transcript archive regression coverage with a spoofed marker authored by a non-bot user.
- [x] Verify Python 3.11/3.12/3.13, PostgreSQL restore integration, dashboard build, security/quality and both container builds (GitHub Actions run #1245 passed, 7/7 jobs); verify the existing single Railway Calypsa worker and PostgreSQL deployment SUCCESS on commit `ffb0f65`.


## Phase 15 — Production Readiness (Part 248): Notify new winners after giveaway rerolls

- [x] Derive the durable result-notification marker from the giveaway ID and winner snapshot fingerprint.
- [x] Keep retry detection idempotent for a repeated delivery of the same winner snapshot.
- [x] Allow a reroll with a changed winner snapshot to publish a fresh notification instead of being suppressed by the prior result marker.
- [x] Preserve spoof-resistant bot-author checks, expected-winner database fencing and user-only allowed mentions.
- [x] Add regression coverage for reroll notification after a previous bot-authored result marker already exists.
- [x] Verify Python 3.11/3.12/3.13, PostgreSQL restore integration, dashboard build, security/quality and both container builds (GitHub Actions run #1246 passed, 7/7 jobs); verify the existing single Railway Calypsa worker and PostgreSQL deployment SUCCESS on commit `01e70b1`.


## Phase 15 — Production Readiness (Part 249): Verify large transcript persistence

- [x] Add a database regression test with a transcript larger than the former 400,000-character application cap.
- [x] Verify exact round-trip equality through ticket close and PostgreSQL-compatible TEXT persistence.
- [x] Preserve the bounded Discord history scan and full attachment/embed transcript generation.
- [x] Verify Python 3.11/3.12/3.13, PostgreSQL restore integration, dashboard build, security/quality and both container builds (GitHub Actions run #1247 passed, 7/7 jobs); verify the existing single Railway Calypsa worker and PostgreSQL deployment SUCCESS on commit `dd9995f`.


## Phase 15 — Production Readiness (Part 250): Resolve uncached giveaway channels

- [x] Resolve an expired giveaway channel from its guild cache first, then the bot-wide cache.
- [x] Fall back to Discord channel fetch when the channel is not cached, rather than leaving the durable giveaway pending indefinitely.
- [x] Preserve the existing channel type validation, per-record failure isolation, pagination and single-worker topology.
- [x] Add regression coverage for a due giveaway whose guild/channel is absent from cache but whose channel can be fetched.
- [x] Verify Python 3.11/3.12/3.13, PostgreSQL restore integration, dashboard build, security/quality and both container builds (GitHub Actions run #1248 passed, 7/7 jobs); verify the existing single Railway Calypsa worker and PostgreSQL deployment SUCCESS on commit `f279525`.


## Phase 15 — Production Readiness (Part 251): Isolate transient giveaway channel-fetch failures

- [x] Add regression coverage where Discord channel fetch fails for an early due giveaway but succeeds for the next record in the same page.
- [x] Verify per-record exception isolation preserves keyset cursor advancement and does not starve later giveaway announcements.
- [x] Preserve retry-on-next-cycle behavior for the failed giveaway and the single existing worker.
- [x] Verify only the later successfully fetched giveaway is announced and marked complete during the test cycle.
- [x] Verify Python 3.11/3.12/3.13, PostgreSQL restore integration, dashboard build, security/quality and both container builds (GitHub Actions run #1249 passed, 7/7 jobs); verify the existing single Railway Calypsa worker and PostgreSQL deployment SUCCESS on commit `a1fa83f`.


## Phase 15 — Production Readiness (Part 252): Fence durable audit outbox completions

- [x] Require the exact claimed attempt number and processing state before an audit outbox row can be finalized.
- [x] Update only the matching unfinished AuditNotificationAttempt rather than whichever attempt happens to be latest.
- [x] Ignore stale workers whose lease expired and whose row has since been reclaimed, preventing them from marking a newer attempt delivered/failed.
- [x] Count delivery/retry/failure metrics only when the current attempt successfully finalizes.
- [x] Add a regression test proving a stale attempt cannot finalize a newer reclaimed attempt.
- [x] Verify Python 3.11/3.12/3.13, PostgreSQL restore integration, dashboard build, security/quality and both container builds (GitHub Actions run #1252 passed, 7/7 jobs); verify the existing single Railway Calypsa worker and PostgreSQL deployment SUCCESS on commit `3697ec4`.


## Phase 15 — Production Readiness (Part 253): Flush stale audit lease recovery before reclaim

- [x] Flush the stale processing-row and interrupted-attempt updates before querying the pending outbox queue.
- [x] Preserve the exact attempt-number fence so a stale worker cannot finalize a newer reclaimed attempt.
- [x] Keep compatibility with the shared SQLAlchemy session factory configured with autoflush disabled.
- [x] Add a dedicated regression test that expires a real lease, calls `_claim`, and verifies the next attempt is reclaimed.
- [x] Verify Python 3.11/3.12/3.13, PostgreSQL restore integration, dashboard build, security/quality and both container builds (GitHub Actions run #1253 passed, 7/7 jobs); verify the existing single Railway Calypsa worker and PostgreSQL deployment SUCCESS on commit `6e1af2f`.


## Phase 15 — Production Readiness (Part 254): Index due giveaway keyset pagination

- [x] Extend the due-announcement composite index with the giveaway primary key used as the stable pagination tie-breaker.
- [x] Align the index order with the query filter and `(ends_at, id)` keyset ordering.
- [x] Add migration 0036 with a reversible index replacement that preserves existing giveaway rows.
- [x] Add model metadata regression coverage for the exact composite index columns.
- [x] Verify Python 3.11/3.12/3.13, PostgreSQL restore integration, dashboard build, security/quality and both container builds (GitHub Actions Tests run #1254 passed, 7/7 jobs); verify the existing single Railway Calypsa worker and PostgreSQL deployment SUCCESS on commit `a0092cc`.


## Phase 15 — Production Readiness (Part 255): Index audit outbox claim ordering

- [x] Extend the ready-outbox composite index with the outbox ID used as the stable claim-order tie-breaker.
- [x] Align the index with the worker filter and `(available_at, id)` ordering.
- [x] Add migration 0037 with a reversible index replacement that preserves outbox and attempt rows.
- [x] Add model metadata regression coverage for the exact composite index columns.
- [x] Verify Python 3.11/3.12/3.13, PostgreSQL restore integration, dashboard build, security/quality and both container builds (GitHub Actions run #1256 passed, 7/7 jobs); verify the existing single Railway Calypsa worker and PostgreSQL deployment SUCCESS on commit `2a20c8f`.


## Phase 15 — Production Readiness (Part 256): Index audit outbox stale-lease recovery

- [x] Add a dedicated composite index on `(status, claimed_at)` for the stale-processing lease recovery filter.
- [x] Keep the ready-row claim index `(status, available_at, id)` separate so both worker query paths retain matching indexes.
- [x] Add reversible migration 0038 without modifying durable outbox or attempt records.
- [x] Add model metadata regression coverage for the exact stale-lease index columns.
- [x] Verify Python 3.11/3.12/3.13, PostgreSQL restore integration, dashboard build, security/quality and both container builds (GitHub Actions run #1257 passed, 7/7 jobs); verify the existing single Railway Calypsa worker and PostgreSQL deployment SUCCESS on commit `6f0eb96`.


## Phase 15 — Production Readiness (Part 257): Deterministic stale audit lease recovery

- [x] Order expired processing leases by `(claimed_at, id)` so bounded 100-row recovery batches are deterministic.
- [x] Extend the stale-lease composite index to `(status, claimed_at, id)` to match the recovery filter and ordering.
- [x] Add reversible migration 0039 replacing only the stale-lease index; preserve all outbox and attempt records.
- [x] Update model metadata regression coverage for the exact composite index columns.
- [x] Verify Python 3.11/3.12/3.13, PostgreSQL restore integration, dashboard build, security/quality and both container builds (GitHub Actions run #1258 passed, 7/7 jobs); verify the existing single Railway Calypsa worker and PostgreSQL deployment SUCCESS on commit `e3c38f5`.


## Phase 15 — Production Readiness (Part 258): Index per-guild audit history retention

- [x] Add a composite `(guild_id, created_at, id)` index matching the retention worker's per-guild filter and stable oldest-first ordering.
- [x] Preserve the existing audit resource-correlation index and individual lookup indexes.
- [x] Add reversible migration 0040 that adds only the index and preserves all audit history.
- [x] Add model metadata regression coverage for the exact composite index columns.
- [x] Verify Python 3.11/3.12/3.13, PostgreSQL restore integration, dashboard build, security/quality and both container builds (GitHub Actions run #1259 passed, 7/7 jobs); verify the existing single Railway Calypsa worker and PostgreSQL deployment SUCCESS on commit `149271d`.


## Phase 15 — Production Readiness (Part 259): Index terminal audit outbox retention scans

- [x] Add `(status, delivered_at, id)` for delivered-notification retention and oldest-first batching.
- [x] Add `(status, created_at, id)` for failed-notification retention and oldest-first batching.
- [x] Add reversible migration 0041 with index-only changes; preserve active delivery and existing retention policy.
- [x] Add model metadata regression coverage for both exact composite index definitions.
- [x] Verify Python 3.11/3.12/3.13, PostgreSQL restore integration, dashboard build, security/quality and both container builds (GitHub Actions run #1260 passed, 7/7 jobs); verify the existing single Railway Calypsa worker and PostgreSQL deployment SUCCESS on commit `01b616f`.


## Phase 15 — Production Readiness (Part 260): Index audit history active-delivery guard

- [x] Add `(audit_log_entry_id, status)` to support the retention worker's correlated pending/processing outbox existence check.
- [x] Preserve the existing foreign-key index and all ready, stale-lease and terminal-retention indexes.
- [x] Add reversible migration 0042 with an index-only change; preserve audit history and outbox records.
- [x] Add model metadata regression coverage for the exact composite index columns.
- [x] Verify Python 3.11/3.12/3.13, PostgreSQL restore integration, dashboard build, security/quality and both container builds (GitHub Actions run #1261 passed, 7/7 jobs); verify the existing single Railway Calypsa worker and PostgreSQL deployment SUCCESS on commit `ed7db1d`.


## Phase 15 — Production Readiness (Part 261): Index guild-scoped audit notification statistics

- [x] Add `(guild_id, status, created_at)` to match guild-filtered status aggregation and oldest-pending-age lookup.
- [x] Preserve all existing outbox claim, lease, retention and active-delivery indexes.
- [x] Add reversible migration 0043 with an index-only change; preserve all outbox and attempt data.
- [x] Add model metadata regression coverage for the exact composite index columns.
- [x] Verify Python 3.11/3.12/3.13, PostgreSQL restore integration, dashboard build, security/quality and both container builds (GitHub Actions run #1262 passed, 7/7 jobs); verify the existing single Railway Calypsa worker and PostgreSQL deployment SUCCESS on commit `6b127c7`.


## Phase 15 — Production Readiness (Part 262): Index guild-scoped processing-age diagnostics

- [x] Add `(guild_id, status, claimed_at)` for the oldest-processing-age lookup in guild-scoped notification reliability statistics.
- [x] Preserve the separate `(guild_id, status, created_at)` pending-age/status aggregation index.
- [x] Add reversible migration 0044 with an index-only change; preserve all outbox and attempt rows.
- [x] Add model metadata regression coverage for the exact composite index columns.
- [x] Verify Python 3.11/3.12/3.13, PostgreSQL restore integration, dashboard build, security/quality and both container builds (GitHub Actions run #1263 passed, 7/7 jobs); verify the existing single Railway Calypsa worker and PostgreSQL deployment SUCCESS on commit `626cc56`.


## Phase 15 — Production Readiness (Part 263): Index guild-scoped audit failure categories

- [x] Add `(guild_id, status, last_failure_category)` for the failed-row category aggregation in reliability diagnostics.
- [x] Preserve the existing guild/status pending-age and processing-age indexes.
- [x] Add reversible migration 0045 with an index-only change; preserve all notification records and attempt history.
- [x] Add model metadata regression coverage for the exact composite index columns.
- [x] Verify Python 3.11/3.12/3.13, PostgreSQL restore integration, dashboard build, security/quality and both container builds (GitHub Actions run #1264 passed, 7/7 jobs); verify the existing single Railway Calypsa worker and PostgreSQL deployment SUCCESS on commit `6b8d7c7`.


## Phase 15 — Production Readiness (Part 264): Index exact audit attempt completion fencing

- [x] Add `(outbox_id, attempt_number, finished_at)` for the worker's exact unfinished-attempt lookup.
- [x] Preserve the existing attempt-history and outcome/time indexes.
- [x] Add reversible migration 0046 with an index-only change; preserve all attempt history.
- [x] Add model metadata regression coverage for the exact composite index columns.
- [x] Verify Python 3.11/3.12/3.13, PostgreSQL restore integration, dashboard build, security/quality and both container builds (GitHub Actions run #1265 passed, 7/7 jobs); verify the existing single Railway Calypsa worker and PostgreSQL deployment SUCCESS on commit `d666b8a`.


## Phase 15 — Production Readiness (Part 265): Index stale audit attempt recovery

- [x] Add `(outbox_id, finished_at, id)` for locating the latest unfinished attempt during stale lease recovery.
- [x] Preserve the separate `(outbox_id, attempt_number, finished_at)` index for exact completion fencing.
- [x] Add reversible migration 0047 with an index-only change; preserve all attempt history.
- [x] Add model metadata regression coverage for the exact composite index columns.
- [x] Verify Python 3.11/3.12/3.13, PostgreSQL restore integration, dashboard build, security/quality and both container builds (GitHub Actions run #1266 passed, 7/7 jobs); verify the existing single Railway Calypsa worker and PostgreSQL deployment SUCCESS on commit `ab607a3`.


## Phase 15 — Production Readiness (Part 266): Index audit attempt outcome aggregation

- [x] Add `(outbox_id, outcome)` for the guild-scoped outbox-to-attempt statistics join and grouped outcome counts.
- [x] Preserve the existing outcome/time index and attempt completion/recovery indexes.
- [x] Add reversible migration 0048 with an index-only change; preserve all attempt history.
- [x] Add model metadata regression coverage for the exact composite index columns.
- [x] Verify Python 3.11/3.12/3.13, PostgreSQL restore integration, dashboard build, security/quality and both container builds (GitHub Actions run #1267 passed, 7/7 jobs); verify the existing single Railway Calypsa worker and PostgreSQL deployment SUCCESS on commit `3e7075e`.


## Phase 15 — Production Readiness (Part 267): Stable guild-scoped failed notification listing

- [x] Extend the guild/status/created index with the outbox ID tie-breaker for deterministic `(created_at DESC, id DESC)` failed-notification listing.
- [x] Retain the index's leading columns for grouped status and pending-age diagnostics.
- [x] Add reversible migration 0049 replacing only the composite index; preserve all notification and attempt rows.
- [x] Update model metadata regression coverage for the exact four-column index.
- [x] Verify Python 3.11/3.12/3.13, PostgreSQL restore integration, dashboard build, security/quality and both container builds (GitHub Actions run #1268 passed, 7/7 jobs); verify the existing single Railway Calypsa worker and PostgreSQL deployment SUCCESS on commit `8901c47`.


## Phase 15 — Production Readiness (Part 268): Index recent audit attempt diagnostics

- [x] Add `(outbox_id, id)` to support descending latest-attempt lookups for stale-lease recovery and the 20-row notification diagnostic history.
- [x] Preserve the independent outcome, finish-time and attempt-number indexes for their existing query paths.
- [x] Add reversible migration 0050 with an index-only change; preserve all audit attempt records.
- [x] Add model metadata regression coverage for the exact composite index columns.
- [x] Verify Python 3.11/3.12/3.13, PostgreSQL restore integration, dashboard build, security/quality and both container builds (GitHub Actions run #1269 passed, 7/7 jobs); verify the existing single Railway Calypsa worker and PostgreSQL deployment SUCCESS on commit `acb1e94`.


## Phase 15 — Production Readiness (Part 269): Stable resource-scoped audit history ordering

- [x] Extend the guild/resource/time audit index with the entry ID tie-breaker used by `recent_for_resource()`.
- [x] Preserve the leading guild, resource-type, resource-ID and timestamp columns for the existing filter/order path.
- [x] Add reversible migration 0051 replacing only the composite index; preserve all audit history rows.
- [x] Add model metadata regression coverage for the exact five-column index.
- [x] Verify Python 3.11/3.12/3.13, PostgreSQL restore integration, dashboard build, security/quality and both container builds (GitHub Actions run #1270 passed, 7/7 jobs); verify the existing single Railway Calypsa worker and PostgreSQL deployment SUCCESS on commit `0262cff`.


## Phase 15 — Production Readiness (Part 270): Index moderation-case audit history

- [x] Add `(moderation_case_id, created_at, id)` for the case-linked audit history filter and stable latest-first ordering.
- [x] Preserve the existing guild-wide, resource-specific and foreign-key lookup indexes.
- [x] Add reversible migration 0052 with an additive index-only change; preserve all audit history rows.
- [x] Add model metadata regression coverage for the exact three-column index.
- [x] Verify Python 3.11/3.12/3.13, PostgreSQL restore integration, dashboard build, security/quality and both container builds (GitHub Actions run #1271 passed, 7/7 jobs); verify the existing single Railway Calypsa worker and PostgreSQL deployment SUCCESS on commit `bd4f50c`.


## Phase 15 — Production Readiness (Part 271): Verify deterministic case and resource audit history

- [x] Add same-timestamp regression fixtures for moderation-case and resource-scoped audit history.
- [x] Assert descending ID tie-breaking and requested result limits for both query paths.
- [x] Preserve guild scoping and existing validation behavior; no command, permission or schema contract changes.
- [x] Update README and Operations Runbook with the ordering verification contract.
- [x] Verify Python 3.11/3.12/3.13, PostgreSQL restore integration, dashboard build, security/quality and both container builds (GitHub Actions run #1272 passed, 7/7 jobs); verify the existing single Railway Calypsa worker and PostgreSQL deployment SUCCESS on commit `e1eab74`.


## Phase 15 — Production Readiness (Part 272): Remove redundant case audit index

- [x] Remove the standalone moderation-case foreign-key index now covered by the `(moderation_case_id, created_at, id)` composite index.
- [x] Preserve case-ID lookup, moderation-case join and deterministic history ordering through the composite index's leading column.
- [x] Add reversible migration 0053 to drop/recreate only the redundant index.
- [x] Add model metadata regression coverage that verifies the composite index and absence of the redundant single-column index.
- [x] Update the existing moderation-model foreign-key regression to assert the composite replacement index rather than the removed standalone index.
- [x] Verify Python 3.11/3.12/3.13, PostgreSQL restore integration, dashboard build, security/quality and both container builds (GitHub Actions run #1274 passed, 7/7 jobs); verify the existing single Railway Calypsa worker and PostgreSQL deployment SUCCESS on commit `32af5c0`.


## Phase 15 — Production Readiness (Part 273): Remove redundant audit indexes

- [x] Remove the standalone audit guild index covered by the guild/time and guild/resource composite indexes.
- [x] Remove the standalone outbox-to-audit-entry index covered by `(audit_log_entry_id, status)`.
- [x] Add reversible migration 0054 to drop/recreate only those redundant indexes.
- [x] Add model metadata regression coverage for retained composite lookup paths and absence of redundant indexes.
- [x] Remove the standalone `guild_id` index declaration specifically from `AuditLogEntry`; retain unrelated guild indexes on other models.
- [x] Preserve the existing `GuildRole.guild_id` index; PostgreSQL autogenerate caught and the migration-chain check exposed the unrelated metadata drift.
- [x] Verify Python 3.11/3.12/3.13, PostgreSQL restore integration, dashboard build, security/quality and both container builds (GitHub Actions run #1277 passed, 7/7 jobs); verify the existing single Railway Calypsa worker and PostgreSQL deployment SUCCESS on commit `2c90600`.


## Phase 15 — Production Readiness (Part 274): Remove standalone audit timestamp index

- [x] Remove the standalone `created_at` index from `AuditLogEntry`; all current timestamp queries are guild-scoped.
- [x] Preserve the `(guild_id, created_at, id)` composite for retention, recent history and CSV export filtering/order.
- [x] Add reversible migration 0055 to drop/recreate only the redundant standalone timestamp index.
- [x] Add model metadata regression coverage for the retained composite and absent standalone index.
- [x] Verify Python 3.11/3.12/3.13, PostgreSQL restore integration, dashboard build, security/quality and both container builds (GitHub Actions run #1278 passed, 7/7 jobs); verify the existing single Railway Calypsa worker and PostgreSQL deployment SUCCESS on commit `2a5f246`.


## Phase 15 — Production Readiness (Part 275): Index dashboard audit keyset ordering

- [x] Add `(guild_id, id)` for the dashboard audit listing's guild filter, descending ID ordering and `before_id` keyset cursor.
- [x] Retain `(guild_id, created_at, id)` for date-bounded retention, recent history and CSV export paths.
- [x] Add reversible migration 0056 with an additive composite index; preserve all audit records and API response behavior.
- [x] Add model metadata regression coverage for the exact composite key.
- [x] Verify Python 3.11/3.12/3.13, PostgreSQL restore integration, dashboard build, security/quality and both container builds (GitHub Actions run #1279 passed, 7/7 jobs); verify the existing single Railway Calypsa worker and PostgreSQL deployment SUCCESS on commit `af45ec4`.


## Phase 15 — Production Readiness (Part 276): Index event-type-filtered audit listing

- [x] Replace the standalone event-type index with `(guild_id, event_type, id)` for the dashboard's guild-scoped event-type filter and descending-ID cursor.
- [x] Preserve `(guild_id, id)` for unfiltered dashboard history and `(guild_id, created_at, id)` for timestamp history.
- [x] Add reversible migration 0057 replacing only the index; preserve audit records and API behavior.
- [x] Add model metadata regression coverage for the exact composite index and absence of the standalone index.
- [x] Verify Python 3.11/3.12/3.13, PostgreSQL restore integration, dashboard build, security/quality and both container builds (GitHub Actions run #1280 passed, 7/7 jobs); verify the existing single Railway Calypsa worker and PostgreSQL deployment SUCCESS on commit `e71c089`.


## Phase 15 — Production Readiness (Part 277): Verify filtered dashboard audit keyset pagination

- [x] Extend dashboard API fixtures with a second matching audit event.
- [x] Assert the first page cursor and the next page under simultaneous event-type, actor, target and date filters.
- [x] Preserve guild isolation, filter metadata, response shape and export behavior.
- [x] Document the filtered cursor contract in README and Operations Runbook.
- [x] Verify Python 3.11/3.12/3.13, PostgreSQL restore integration, dashboard build, security/quality and both container builds (GitHub Actions run #1281 passed, 7/7 jobs); verify the existing single Railway Calypsa worker and PostgreSQL deployment SUCCESS on commit `4000c83`.


## Phase 15 — Production Readiness (Part 278): Index actor- and target-filtered audit listing

- [x] Add `(guild_id, actor_id, id)` for actor-filtered dashboard audit listing and cursor order.
- [x] Add `(guild_id, target_id, id)` for target-filtered listing when the actor filter is absent.
- [x] Preserve the existing guild, date, event-type and unfiltered cursor indexes.
- [x] Add reversible migration 0058 and exact model metadata regression coverage for both composites.
- [x] Verify Python 3.11/3.12/3.13, PostgreSQL restore integration, dashboard build, security/quality and both container builds (GitHub Actions run #1282 passed, 7/7 jobs); verify the existing single Railway Calypsa worker and PostgreSQL deployment SUCCESS on commit `5b65766`.


## Phase 15 — Production Readiness (Part 279): Verify independent actor and target audit filters

- [x] Add independent actor-only and target-only dashboard audit filter requests to API regression coverage.
- [x] Verify first-page and `before_id` continuation results for each filter independently.
- [x] Preserve combined-filter behavior, guild scoping, permission checks and existing response contracts.
- [x] Update README and Operations Runbook with the independent-filter coverage.
- [x] Verify Python 3.11/3.12/3.13, PostgreSQL restore integration, dashboard build, security/quality and both container builds (GitHub Actions run #1297 passed 7/7 jobs); the subsequent Part 280 production Worker deployment succeeded on commit `0cc5a64`, which includes this Part 279 implementation.


## Phase 15 — Production Readiness (Part 280): Verify audit snowflake filter boundaries

- [x] Cover actor and target filters with zero, non-numeric, over-64-bit and overlength inputs.
- [x] Verify the CSV export endpoint shares the same invalid actor/target filter behavior as the JSON listing.
- [x] Preserve valid independent/combined filtering, keyset pagination, guild scoping and response contracts; no schema change.
- [x] Update README and Operations Runbook with the validation contract.
- [x] Verify Python 3.11/3.12/3.13, PostgreSQL restore integration, dashboard build, security/quality and both container builds (GitHub Actions run #1297 passed, 7/7 jobs); verify the existing single Railway worker deployment SUCCESS on commit `0cc5a64`.


## Phase 15 — Production Readiness (Part 281): Bound audit keyset pagination inputs

- [x] Constrain the audit-history route's `before_id` to the positive signed 32-bit range used by PostgreSQL INTEGER IDs, without changing moderation-case pagination.
- [x] Add API regression coverage for zero, negative and over-INTEGER cursors.
- [x] Verify page-size validation rejects values below 1 and above 100.
- [x] Preserve existing descending-ID keyset pagination, filters, guild scoping and export behavior; no schema change.
- [x] Update README and Operations Runbook with the pagination input contract.
- [x] Verify Python 3.11/3.12/3.13, PostgreSQL restore integration, dashboard build, security/quality and both container builds (GitHub Actions run #1319 passed, 7/7 jobs); verify the existing single Railway worker deployment SUCCESS on commit `2c4115d`.


## Phase 15 — Production Readiness (Part 282): Bound moderation-case keyset cursors

- [x] Constrain moderation-case `before_id` to the positive signed 32-bit range used by PostgreSQL INTEGER.
- [x] Verify the maximum supported cursor remains accepted and the first out-of-range value returns HTTP 422.
- [x] Preserve existing moderation-case filters, descending-ID pagination, guild isolation and RBAC behavior; no schema change.
- [x] Update README and Operations Runbook with the route contract.
- [x] Verify Python 3.11/3.12/3.13, PostgreSQL restore integration, dashboard build, security/quality and both container builds (GitHub Actions run #1319 passed, 7/7 jobs); verify the existing single Railway worker deployment SUCCESS on commit `2c4115d`.


## Phase 15 — Production Readiness (Part 283): Index combined audit actor and target filters

- [x] Add composite `(guild_id, actor_id, target_id, id)` for requests filtering by both actor and target.
- [x] Preserve the independent actor-only, target-only, event-type, unfiltered cursor and guild/time index paths.
- [x] Add reversible migration 0059 and model metadata regression coverage for the exact index columns.
- [x] Preserve guild scoping, descending-ID pagination and API response behavior; no audit rows are modified.
- [x] Update README and Operations Runbook with the combined-filter query path.
- [x] Verify Python 3.11/3.12/3.13, PostgreSQL full migration chain and restore integration, dashboard build, security/quality and both container builds (GitHub Actions run #1319 passed, 7/7 jobs); verify the existing single Railway worker deployment SUCCESS on commit `2c4115d`.


## Phase 15 — Production Readiness (Part 284): Verify combined audit actor-target pagination

- [x] Add a dedicated actor-plus-target first-page request without event-type or date filters.
- [x] Verify the next `before_id` page contains only the next row matching both IDs.
- [x] Confirm rows matching only actor or only target are excluded across pages.
- [x] Update README and Operations Runbook with the combined-filter pagination contract.
- [x] Verify Python 3.11/3.12/3.13, PostgreSQL full migration chain and restore integration, dashboard build, security/quality and both container builds (GitHub Actions run #1340 passed, 7/7 jobs); verify the existing single Railway worker deployment SUCCESS on commit `68b02c5`.


## Phase 15 — Production Readiness (Part 285): Verify audit CSV export filter parity

- [x] Add actor-only and target-only CSV export requests alongside the combined actor-target export.
- [x] Assert independent exports include their own matching-only records.
- [x] Assert the combined export excludes rows matching only the actor or only the target.
- [x] Preserve shared guild scoping, filter validation, redaction, CSV safety and response headers.
- [x] Update README and Operations Runbook with the export filter contract.
- [x] Verify Python 3.11/3.12/3.13, PostgreSQL full migration chain and restore integration, dashboard build, security/quality and both container builds (GitHub Actions run #1340 passed, 7/7 jobs); verify the existing single Railway worker deployment SUCCESS on commit `68b02c5`.


## Phase 15 — Production Readiness (Part 286): Verify audit CSV export row-limit boundary

- [x] Add an exact-5,000-row export fixture and verify no truncation header is emitted.
- [x] Preserve the 5,001-row fixture and verify the export remains bounded with `X-Export-Truncated: true`.
- [x] Assert both cases return exactly 5,000 data rows plus the CSV header.
- [x] Update README and Operations Runbook with the export cap contract.
- [x] Verify Python 3.11/3.12/3.13, PostgreSQL full migration chain and restore integration, dashboard build, security/quality and both container builds (GitHub Actions run #1340 passed, 7/7 jobs); verify the existing single Railway worker deployment SUCCESS on commit `68b02c5`.


## Phase 15 — Production Readiness (Part 287): Verify audit CSV export redaction and RBAC parity

- [x] Add a CSV export request to the nested sensitive-detail redaction fixture.
- [x] Assert raw access-token, secret, session, authorization, API-key and refresh-token values never appear in exported CSV.
- [x] Verify a guild without `logs.view` receives HTTP 403 from CSV export.
- [x] Preserve shared guild scoping, JSON/export redaction behavior and CSV response contracts.
- [x] Update README and Operations Runbook with export security guarantees.
- [x] Verify Python 3.11/3.12/3.13, PostgreSQL full migration chain and restore integration, dashboard build, security/quality and both container builds (GitHub Actions run #1353 passed, 7/7 jobs); verify the existing single Railway worker deployment SUCCESS on commit `17251f3`.


## Phase 15 — Production Readiness (Part 288): Verify CSV formula neutralization end to end

- [x] Add a formula-like event type to the audit CSV export integration fixture.
- [x] Assert the exported cell is apostrophe-prefixed and no raw formula-leading CSV row is emitted.
- [x] Preserve existing helper-level coverage for all dangerous formula prefixes.
- [x] Update README and Operations Runbook with the route-level CSV safety guarantee.
- [x] Verify Python 3.11/3.12/3.13, PostgreSQL full migration chain and restore integration, dashboard build, security/quality and both container builds (GitHub Actions run #1353 passed, 7/7 jobs); verify the existing single Railway worker deployment SUCCESS on commit `17251f3`.


## Phase 15 — Production Readiness (Part 289): Verify inclusive audit CSV date boundaries

- [x] Add a later event with the same event type as the exact-boundary event.
- [x] Export with identical UTC `from` and `to` timestamps at the boundary.
- [x] Assert the event exactly at the boundary is included and the later event is excluded.
- [x] Update README and Operations Runbook with the inclusive UTC date-filter contract.
- [x] Verify Python 3.11/3.12/3.13, PostgreSQL full migration chain and restore integration, dashboard build, security/quality and both container builds (GitHub Actions run #1360 passed, 7/7 jobs); verify the existing single Railway worker deployment SUCCESS on commit `6ef322e`.


## Phase 15 — Production Readiness (Part 290): Verify timezone-offset audit export boundaries

- [x] Add an ISO-8601 `+02:00` range representing the same instant as the UTC boundary test.
- [x] URL-encode the offset sign and verify the API receives a valid offset-aware timestamp.
- [x] Assert UTC and offset-equivalent exports include the same boundary event and exclude the later event.
- [x] Update README and Operations Runbook with the timezone-equivalence contract.
- [x] Verify Python 3.11/3.12/3.13, PostgreSQL full migration chain and restore integration, dashboard build, security/quality and both container builds (GitHub Actions run #1367 passed, 7/7 jobs); verify the existing single Railway worker deployment SUCCESS on commit `6cdad3f`.


## Phase 15 — Production Readiness (Part 291): Verify invalid audit CSV date-range parity

- [x] Add a reversed `from`/`to` request to the CSV export regression test.
- [x] Assert both JSON listing and CSV export reject the range with HTTP 422.
- [x] Preserve valid UTC and offset-aware inclusive date filtering.
- [x] Update README and Operations Runbook with the invalid-range contract.
- [x] Verify Python 3.11/3.12/3.13, PostgreSQL full migration chain and restore integration, dashboard build, security/quality and both container builds (GitHub Actions run #1374 passed, 7/7 jobs); verify the existing single Railway worker deployment SUCCESS on commit `c9d43ed`.


## Phase 15 — Production Readiness (Part 292): Verify JSON and CSV audit date-filter parity

- [x] Add a JSON audit request using the same exact UTC date range as CSV export.
- [x] Parse CSV data-row IDs and compare them exactly with JSON event IDs.
- [x] Preserve inclusive timestamp boundaries and offset-aware parsing.
- [x] Update README and Operations Runbook with the shared date-filter contract.
- [x] Verify Python 3.11/3.12/3.13, PostgreSQL full migration chain and restore integration, dashboard build, security/quality and both container builds (GitHub Actions run #1382 passed, 7/7 jobs); verify the existing single Railway worker deployment SUCCESS on commit `6c77a00`.


## Phase 15 — Production Readiness (Part 293): Verify deterministic audit CSV ordering

- [x] Give two combined actor-target matches the same `created_at` timestamp.
- [x] Assert CSV data rows remain ordered by descending audit event ID.
- [x] Preserve combined filters, CSV escaping, redaction and date-range behavior.
- [x] Update README and Operations Runbook with the stable ordering contract.
- [x] Verify Python 3.11/3.12/3.13, PostgreSQL full migration chain and restore integration, dashboard build, security/quality and both container builds (GitHub Actions run #1389 passed, 7/7 jobs); verify the existing single Railway worker deployment SUCCESS on commit `f49377e`.


## Phase 15 — Production Readiness (Part 294): Lock the audit CSV schema contract

- [x] Assert the exact ordered CSV header `id,created_at,event_type,actor_id,target_id,details`.
- [x] Preserve the existing CSV content type, attachment filename and row serialization.
- [x] Update README and Operations Runbook with the downstream compatibility contract.
- [x] Verify Python 3.11/3.12/3.13, PostgreSQL full migration chain and restore integration, dashboard build, security/quality and both container builds (GitHub Actions run #1395 passed, 7/7 jobs); verify the existing single Railway worker deployment SUCCESS on commit `248b719`.


## Phase 15 — Production Readiness (Part 295): Verify audit CSV CRLF line endings

- [x] Assert the export contains CRLF record separators.
- [x] Assert no bare LF separators remain after removing CRLF sequences.
- [x] Preserve the exact header, row order, redaction, escaping and truncation behavior.
- [x] Update README and Operations Runbook with the CSV line-ending contract.
- [x] Verify Python 3.11/3.12/3.13, PostgreSQL full migration chain and restore integration, dashboard build, security/quality and both container builds (GitHub Actions run #1401 passed, 7/7 jobs); verify the existing single Railway worker deployment SUCCESS on commit `6e07ed5`.


## Phase 15 — Production Readiness (Part 296): Verify the combined audit index with PostgreSQL EXPLAIN

- [x] Check migration 0059's composite index exists in PostgreSQL's catalog.
- [x] Run EXPLAIN for guild, actor, target and descending-ID cursor predicates.
- [x] Disable sequential/bitmap scans within a read-only transaction and assert the planner selects the combined index.
- [x] Keep the PostgreSQL-only plan assertion skipped for SQLite fallback environments.
- [x] Update README and Operations Runbook with the query-plan verification.
- [x] Verify Python 3.11/3.12/3.13, PostgreSQL full migration chain and restore integration, dashboard build, security/quality and both container builds (GitHub Actions run #1407 passed, 7/7 jobs); verify the existing single Railway worker deployment SUCCESS on commit `11f2758`.


## Phase 15 — Production Readiness (Part 297): Verify independent audit filter index plans

- [x] Verify the combined actor-target index exists and is selected for its matching keyset query.
- [x] Verify the actor-only index exists and is selected for actor-only pagination.
- [x] Verify the target-only index exists and is selected for target-only pagination.
- [x] Keep planner settings local to the PostgreSQL integration transaction.
- [x] Update README and Operations Runbook with all three query-plan paths.
- [x] Verify Python 3.11/3.12/3.13, PostgreSQL full migration chain and restore integration, dashboard build, security/quality and both container builds (GitHub Actions run #1413 passed, 7/7 jobs); verify the existing single Railway worker deployment SUCCESS on commit `196686a`.


## Phase 15 — Production Readiness (Part 298): Verify unfiltered and event-type audit index plans

- [x] Verify the unfiltered guild-scoped keyset query selects `ix_audit_log_entries_guild_id_order`.
- [x] Verify the event-type-filtered keyset query selects `ix_audit_log_entries_guild_event_type_id`.
- [x] Preserve the existing combined actor-target, actor-only and target-only plan checks.
- [x] Keep all planner settings transaction-local and all plan checks PostgreSQL-only.
- [x] Update README and Operations Runbook with the complete filter-shape coverage.
- [x] Verify Python 3.11/3.12/3.13, PostgreSQL full migration chain and restore integration, dashboard build, security/quality and both container builds (GitHub Actions run #1419 passed, 7/7 jobs); verify the existing single Railway worker deployment SUCCESS on commit `2432f09`.


## Phase 15 — Production Readiness (Part 299): Prevent caching of private dashboard API responses

- [x] Add HTTP middleware that sets `Cache-Control: no-store` on every `/api/v1/` response.
- [x] Add `Pragma: no-cache` for compatibility with older HTTP caches.
- [x] Verify the policy on audit JSON, CSV export and a 403 export response.
- [x] Leave static assets and non-API health/documentation routes unchanged.
- [x] Update README and Operations Runbook with the cache policy.
- [x] Verify Python 3.11/3.12/3.13, PostgreSQL full migration chain and restore integration, dashboard build, security/quality and both container builds (GitHub Actions run #1426 passed, 7/7 jobs); verify the existing single Railway worker deployment SUCCESS on commit `af4eab4`.


## Phase 15 — Production Readiness (Part 300): Add defensive dashboard API response headers

- [x] Set `X-Content-Type-Options: nosniff` on every `/api/v1/` response.
- [x] Set `Referrer-Policy: no-referrer` and `X-Frame-Options: DENY`.
- [x] Verify the headers on audit JSON and CSV responses.
- [x] Preserve the Part 299 no-store policy and leave non-API routes unchanged.
- [x] Update README and Operations Runbook with the response-header contract.
- [x] Verify Python 3.11/3.12/3.13, PostgreSQL full migration chain and restore integration, dashboard build, security/quality and both container builds (GitHub Actions run #1435 passed, 7/7 jobs); verify the existing single Railway worker deployment SUCCESS on commit `cfed83b`.


## Phase 15 — Production Readiness (Part 301): Verify security headers on API error responses

- [x] Verify HTTP 422 validation responses retain no-store and nosniff headers.
- [x] Verify HTTP 401 unauthenticated responses retain no-store, nosniff, no-referrer and frame-denial headers.
- [x] Preserve the existing HTTP 403 permission-denied coverage.
- [x] Update README and Operations Runbook with error-path header behavior.
- [x] Verify Python 3.11/3.12/3.13, PostgreSQL full migration chain and restore integration, dashboard build, security/quality and both container builds (GitHub Actions run #1441 passed, 7/7 jobs); verify the existing single Railway worker deployment SUCCESS on commit `e015783`.


## Phase 15 — Production Readiness (Part 302): Extend security headers to OAuth responses

- [x] Apply the no-store and defensive header policy to `/auth/` routes as well as `/api/v1/`.
- [x] Verify OAuth login redirects carry no-store, nosniff, no-referrer and frame-denial headers.
- [x] Verify OAuth callback redirects carry the same headers.
- [x] Preserve OAuth state, callback, cookie and redirect behavior.
- [x] Update README and Operations Runbook with OAuth cache/security behavior.
- [x] Verify Python 3.11/3.12/3.13, PostgreSQL full migration chain and restore integration, dashboard build, security/quality and both container builds (GitHub Actions run #1449 passed, 7/7 jobs); verify the existing single Railway worker deployment SUCCESS on commit `cf9ce96`.


## Phase 15 — Production Readiness (Part 303): Verify OAuth logout response headers

- [x] Assert the HTTP 204 logout response carries `Cache-Control: no-store` and `Pragma: no-cache`.
- [x] Assert nosniff, no-referrer and frame-denial headers on logout.
- [x] Preserve session revocation and cookie-deletion behavior.
- [x] Update README and Operations Runbook with logout response coverage.
- [x] Verify Python 3.11/3.12/3.13, PostgreSQL full migration chain and restore integration, dashboard build, security/quality and both container builds (GitHub Actions run #1456 passed, 7/7 jobs); verify the existing single Railway worker deployment SUCCESS on commit `4a6a2cc`.


## Phase 15 — Production Readiness (Part 304): Verify OAuth error-path security headers

- [x] Verify invalid OAuth state redirects retain no-store and defensive security headers.
- [x] Verify authentication-not-configured HTTP 503 responses retain the same policy.
- [x] Preserve the invalid-state redirect and OAuth configuration error response bodies.
- [x] Update README and Operations Runbook with OAuth error-path coverage.
- [x] Verify Python 3.11/3.12/3.13, PostgreSQL full migration chain and restore integration, dashboard build, security/quality and both container builds (GitHub Actions run #1463 passed, 7/7 jobs); verify the existing single Railway worker deployment SUCCESS on commit `a567c22`.


## Phase 15 — Production Readiness (Part 305): Lock public health-route header scope

- [x] Verify `/health/live` retains its existing response without private API cache/security headers.
- [x] Verify `/health/ready` retains its existing response without private API cache/security headers.
- [x] Preserve the middleware scope on `/api/v1/` and `/auth/` only.
- [x] Update README and Operations Runbook with the public health-route scope.
- [x] Verify Python 3.11/3.12/3.13, PostgreSQL full migration chain and restore integration, dashboard build, security/quality and both container builds (GitHub Actions run #1468 passed, 7/7 jobs); verify the existing single Railway worker deployment SUCCESS on commit `d95f7f4`.


## Phase 15 — Production Readiness (Part 306): Match private middleware paths on boundaries

- [x] Match `/api/v1` and `/auth` exact prefixes as well as slash-delimited descendants.
- [x] Verify exact-prefix 404 responses still carry `Cache-Control: no-store`.
- [x] Avoid loose-prefix matches against unrelated paths such as `/api/v10` or `/author`.
- [x] Update README and Operations Runbook with the route-boundary behavior.
- [x] Verify Python 3.11/3.12/3.13, PostgreSQL full migration chain and restore integration, dashboard build, security/quality and both container builds; verify the existing single Railway worker deployment.


## Phase 15 — Production Readiness (Part 307): Verify private middleware lookalike path exclusion

- [x] Exercise `/api/v10` and `/author` as unrelated 404 paths alongside exact `/api/v1` and `/auth` prefix requests.
- [x] Assert unrelated paths do not receive any private cache or defensive security headers.
- [x] Preserve exact-prefix no-store behavior and all existing API/OAuth response-header coverage.
- [x] Update README and Operations Runbook with the lookalike-path regression contract.
- [x] Verify Python 3.11/3.12/3.13, PostgreSQL full migration chain and restore integration, dashboard build, security/quality and both container builds; verify the existing single Railway worker deployment.


## Phase 15 — Production Readiness (Part 308): Verify complete health-route header exclusion

- [x] Assert `/health/live` and `/health/ready` preserve their existing status and JSON response bodies.
- [x] Assert both public health routes omit all five private API/OAuth cache and defensive security headers.
- [x] Preserve the middleware's exact API/OAuth path boundaries and the lookalike-path exclusion regression.
- [x] Update README and Operations Runbook with the complete health-route header exclusion contract.
- [x] Verify Python 3.11/3.12/3.13, PostgreSQL full migration chain and restore integration, dashboard build, security/quality and both container builds; verify the existing single Railway worker deployment.


## Phase 15 — Production Readiness (Part 309): Verify complete headers on exact private prefixes

- [x] Exercise exact `/api/v1` and `/auth` prefix requests and preserve their 404 response contracts.
- [x] Assert all five private cache/security headers are present on both exact-prefix responses.
- [x] Preserve descendant, unrelated-lookalike, OAuth, health-route and error-path header behavior.
- [x] Update README and Operations Runbook with the exact-prefix complete-header contract.
- [x] Verify Python 3.11/3.12/3.13, PostgreSQL full migration chain and restore integration, dashboard build, security/quality and both container builds; verify the existing single Railway worker deployment.


## Phase 15 — Production Readiness (Part 310): Cover sibling private-prefix lookalikes

- [x] Add `/api/v1x` and `/authentic` alongside existing `/api/v10` and `/author` negative-path requests.
- [x] Assert all four sibling/lookalike paths return 404 without any private-response headers.
- [x] Preserve complete five-header policy on exact prefixes and private descendants.
- [x] Update README and Operations Runbook with the expanded path-boundary matrix.
- [x] Verify Python 3.11/3.12/3.13, PostgreSQL full migration chain and restore integration, dashboard build, security/quality and both container builds; verify the existing single Railway worker deployment.


## Phase 15 — Production Readiness (Part 311): Verify headers on nested private-route 404s

- [x] Request unknown descendants under `/api/v1/` and `/auth/` and preserve their 404 responses.
- [x] Assert all five private cache/security headers remain present on both nested 404 responses.
- [x] Preserve exact-prefix, lookalike-prefix, successful API/OAuth, health and other error-path contracts.
- [x] Update README and Operations Runbook with nested private-route 404 behavior.
- [x] Verify Python 3.11/3.12/3.13, PostgreSQL full migration chain and restore integration, dashboard build, security/quality and both container builds; verify the existing single Railway worker deployment.


## Phase 15 — Production Readiness (Part 312): Verify complete headers on permission-denied exports

- [x] Preserve the audit CSV export's HTTP 403 permission-denied response.
- [x] Assert all five private cache/security headers on the denied export response.
- [x] Preserve success, validation-error, unauthenticated, exact-prefix and nested-404 header coverage.
- [x] Update README and Operations Runbook with the complete 403 header contract.
- [x] Verify Python 3.11/3.12/3.13, PostgreSQL full migration chain and restore integration, dashboard build, security/quality and both container builds; verify the existing single Railway worker deployment.


## Phase 15 — Production Readiness (Part 313): Verify complete headers on validation errors

- [x] Preserve the audit query's HTTP 422 validation response for an invalid limit.
- [x] Assert all five private cache/security headers on the validation-error response.
- [x] Preserve complete header coverage for 401, 403, 404, success, OAuth and public health routes.
- [x] Update README and Operations Runbook with the complete 422 header contract.
- [x] Verify Python 3.11/3.12/3.13, PostgreSQL full migration chain and restore integration, dashboard build, security/quality and both container builds; verify the existing single Railway worker deployment.

## Phase 15 — Production Readiness (Part 314): Preserve private security headers on unexpected failures

- [x] Convert unexpected exceptions under exact /api/v1 and /auth private paths to a generic HTTP 500 body.
- [x] Preserve all five private cache/security headers on generated 500 responses.
- [x] Add regression coverage proving implementation details are not returned to clients.
- [x] Update README and dashboard security documentation.

## Phase 15 — Production Readiness (Part 315): Prevent client-controlled rate-limit identity spoofing

- [x] Derive rate-limit identity from the ASGI peer address instead of trusting arbitrary X-Real-IP values.
- [x] Add regression coverage proving changing client-supplied headers cannot evade a per-client bucket.
- [x] Document the trusted Railway edge-header option and its private-network trust boundary.

## Phase 15 — Production Readiness (Part 316): Harden sliding-window limiter validation and concurrency

- [x] Reject booleans, floats, empty keys and non-positive rate-limit settings.
- [x] Keep concurrent consumption atomic and timestamp requests only after acquiring the limiter lock.
- [x] Add regression coverage for concurrent requests, invalid configuration and lock-order timestamp correctness.
- [x] Preserve bounded key growth and expired-bucket cleanup.

## Phase 15 — Production Readiness (Part 317): Serialize concurrent Discord OAuth refreshes across workers

- [x] Use a PostgreSQL session-row lock while rotating the single-use refresh token.
- [x] Re-read credentials after lock acquisition so a waiting worker reuses the first worker's rotated tokens.
- [x] Add SQLite unit coverage and a PostgreSQL integration test with two independent database sessions.
- [x] Document the cross-worker guarantee and keep the existing session schema unchanged.

## Phase 15 — Production Readiness (Part 318): Configure explicit Railway edge IP trust

- [x] Add DASHBOARD_TRUST_RAILWAY_X_REAL_IP, defaulting to false and validating its boolean value.
- [x] Use a syntactically valid Railway X-Real-IP only when the trust option is explicitly enabled.
- [x] Document that private-network callers bypass the public edge and must remain inside the trusted environment boundary.
- [x] Keep direct client-supplied IP headers ignored by default.

## Phase 15 — Production Readiness (Part 319): Keep sliding-window timestamps ordered under contention

- [x] Read the monotonic clock inside the limiter critical section.
- [x] Add a deterministic regression test for a request delayed while waiting for the lock.
- [x] Preserve existing sliding-window expiry and retry-after behavior.

## Phase 15 — Production Readiness (Part 320): Normalize dashboard session identity failures

- [x] Centralize session identity lookup and map malformed/expired cookies to HTTP 401.
- [x] Map database lookup failures to HTTP 503 rather than an unhandled internal error.
- [x] Ensure logout clears malformed cookies without treating them as server failures.
- [x] Add malformed-cookie and database-outage route regression tests.

## Phase 15 — Production Readiness (Part 321): Keep logout available without OAuth configuration

- [x] Determine the cookie deletion security flag without requiring OAuth client credentials.
- [x] Preserve Secure cookie deletion for HTTPS requests and configured HTTPS redirect URIs.
- [x] Add a regression test for logout when OAuth is not configured.

## Phase 15 — Production Readiness (Part 322): Strictly validate persisted Discord OAuth credentials

- [x] Require string OAuth tokens, a non-empty username and an integer token lifetime.
- [x] Reject booleans, floats and token lifetimes outside the accepted range in both creation and updates.
- [x] Reject non-string and undersized session identifiers with a domain error rather than a Python type error.
- [x] Add parameterized session-store regression tests.

## Phase 15 — Production Readiness (Part 323): Erase OAuth credentials immediately on revocation

- [x] Overwrite encrypted access and refresh token fields with encrypted empty values when a session is revoked.
- [x] Expire the access token at the revocation time while retaining revoked metadata for bounded cleanup.
- [x] Add a regression test proving the stored ciphertext no longer decrypts to usable credentials.

## Phase 15 — Production Readiness (Part 324): Serialize concurrent session revocations

- [x] Lock the session row during revocation so concurrent logout attempts have exactly one winner on PostgreSQL.
- [x] Preserve immediate token erasure and bounded retention cleanup.
- [x] Extend the PostgreSQL integration test to race two independent revocation calls.

## Phase 15 — Production Readiness (Part 325): Enforce Discord snowflake bounds in session storage

- [x] Reject zero, non-decimal, overlong and out-of-range Discord user IDs before database insertion.
- [x] Align session identity storage with PostgreSQL signed BIGINT range.
- [x] Add parameterized regression coverage.


## Phase 15 — Production Readiness (Part 326): Recover cleanly from revoked Discord refresh tokens

- [x] Detect Discord's explicit OAuth invalid_grant response during refresh.
- [x] Revoke and erase the unusable server-side session instead of returning a persistent HTTP 502.
- [x] Return HTTP 401 with a sign-in-again response for a clean reauthentication path.
- [x] Add an API regression test verifying the revoked session cannot be reused.
- [x] Update README and dashboard API documentation.


## Phase 15 — Production Readiness (Part 327): Keep the PKCE verifier out of the OAuth authorization URL

- [x] Replace the signed state payload containing the verifier with an opaque random state value.
- [x] Store the signed PKCE verifier in a separate HttpOnly, SameSite=Lax cookie with the same short lifetime.
- [x] Bind the verifier cookie to the random state and validate its signature and age before token exchange.
- [x] Clear both state and verifier cookies on callback success and every callback failure path.
- [x] Add regression coverage proving the verifier is absent from the authorization URL and a missing verifier cookie is rejected before token exchange.
- [x] Update README and dashboard API documentation.


## Phase 15 — Production Readiness (Part 328): Bound database-backed dashboard path identifiers

- [x] Enforce PostgreSQL INTEGER bounds for RBAC role IDs and AutoMod rule IDs before workspace or database queries.
- [x] Preserve the positive signed BIGINT range for Discord member IDs.
- [x] Return consistent HTTP 404 responses for oversized IDs rather than driver-level integer errors.
- [x] Add parameterized route tests proving invalid IDs are rejected before authentication or database access.
- [x] Update README and dashboard API documentation.


## Phase 15 — Production Readiness (Part 329): Close whitespace and Unicode CSV formula-injection bypasses

- [x] Detect spreadsheet formula prefixes after leading whitespace, control characters and invisible Unicode prefixes.
- [x] Preserve safe text values and neutralize dangerous values with a leading apostrophe.
- [x] Extend parameterized regression coverage for spaces, newlines, non-breaking spaces, BOM and zero-width characters.
- [x] Keep both moderation-case and audit CSV exports on the shared sanitizer.
- [x] Update README and dashboard API documentation.


## Phase 15 — Production Readiness (Part 330): Normalize Unicode compatibility prefixes in CSV exports

- [x] Detect formula prefixes after Unicode control and format characters, not only ASCII whitespace.
- [x] Apply NFKC normalization for detection while preserving the original exported cell text.
- [x] Add regression coverage for bidi/format marks and full-width formula operators.
- [x] Keep audit and moderation exports on the same sanitizer.
- [x] Update README and dashboard API documentation.


## Phase 15 — Production Readiness (Part 331): Keep malformed Unicode out of CSV response encoding

- [x] Replace lone surrogate code points before UTF-8 CSV serialization.
- [x] Preserve valid Unicode and existing spreadsheet formula neutralization behavior.
- [x] Add regression coverage for invalid surrogate input.
- [x] Update README and dashboard API documentation.


## Phase 15 — Production Readiness (Part 332): Expand nested audit secret redaction

- [x] Redact webhook URLs, bearer credentials, JWT values and signing/access/refresh keys.
- [x] Apply the sensitive-key filter recursively to nested audit detail objects.
- [x] Add API/export regression coverage proving secret values never appear in JSON or CSV responses.
- [x] Preserve existing token, cookie, password, authorization and API-key redaction.
- [x] Update README and dashboard API documentation.


## Phase 15 — Production Readiness (Part 333): Handle OAuth provider denial and incomplete callbacks cleanly

- [x] Accept provider error callbacks without requiring an authorization code.
- [x] Validate the state cookie before handling provider denial and never reflect untrusted error descriptions.
- [x] Clear both state and PKCE verifier cookies on provider denial and missing-code paths.
- [x] Add regression tests proving no token exchange occurs on either path.
- [x] Update README and dashboard API documentation.


## Phase 15 — Production Readiness (Part 334): Distinguish tampered PKCE cookies from expired state

- [x] Map an invalid verifier-cookie signature to HTTP redirect invalid_state, not expired_state.
- [x] Preserve the distinct expired_state response for a valid signature whose age has elapsed.
- [x] Clear both temporary cookies and reject before Discord token exchange.
- [x] Add regression coverage for tampered verifier cookies.


## Phase 15 — Production Readiness (Part 335): Clear browser session cookies after invalid_grant

- [x] Expire the browser session cookie when Discord permanently invalidates its refresh token.
- [x] Preserve the 401 reauthentication response and server-side token erasure.
- [x] Add regression coverage for Max-Age=0, HttpOnly and Secure cookie attributes.
- [x] Derive the Secure attribute from validated OAuth configuration in the guild-refresh path.
- [x] Update README and dashboard API documentation.


## Phase 15 — Production Readiness (Part 336): Redact additional one-time and signature credentials from audit details

- [x] Add recursive redaction for signatures, CSRF values, OTP/MFA codes and one-time verification codes.
- [x] Preserve existing webhook, bearer, JWT, token, cookie and signing-key redaction.
- [x] Extend JSON and CSV export regression tests to prove these values are not emitted.
- [x] Update README and dashboard API documentation.


## Phase 15 — Production Readiness (Part 337): Surface safe OAuth callback errors in the dashboard UI

- [x] Map known OAuth callback error codes to generic, user-readable sign-in messages.
- [x] Render messages with role=alert for accessible announcement.
- [x] Ignore unknown error codes and never display provider-supplied descriptions.
- [x] Add frontend tests for denied, invalid, expired, unavailable and failed OAuth flows.
- [x] Update README and dashboard API documentation.

- [x] Final verification: GitHub Actions run #1552 passed all 7 jobs (Python 3.11/3.12/3.13, PostgreSQL migration/restore integration, dashboard build, security/quality and both container builds); Railway deployment succeeded on commit 483bd8019045e5e9bc302e93e1cf8d6c06178477. The existing worker has no public domain, so DASHBOARD_TRUST_RAILWAY_X_REAL_IP remains false there.


## Phase 15 — Production Readiness (Part 338): Reject cross-origin dashboard mutations

- [x] Validate the exact Origin on unsafe API methods and logout, including scheme, host and effective port.
- [x] Reject browser requests marked cross-site and reject same-site requests without an exact Origin so sibling subdomains are not trusted implicitly.
- [x] Preserve same-origin dashboard writes and non-browser clients that omit browser security metadata.
- [x] Return a generic HTTP 403 with the complete private no-store/security-header policy.
- [x] Add regression coverage for same-origin, cross-origin, sibling-subdomain, Fetch Metadata and logout paths.
- [x] Update README, Dashboard API documentation, Operations Runbook and release checklist.
- [x] Final verification: GitHub Actions run #1554 passed all 7 jobs for Part 338; run #1555 passed all 7 jobs for Parts 338–339 (Python 3.11/3.12/3.13, PostgreSQL migration/restore integration, dashboard build, security/quality and both container builds). Railway deployment succeeded on commit 96bd143749e5b340246deb221fcdc45207619ec0. The existing worker remains private-only and DASHBOARD_TRUST_RAILWAY_X_REAL_IP remains false.


## Phase 15 — Production Readiness (Part 339): Fail closed on ambiguous request origins

- [x] Reject duplicate Origin headers rather than accepting an ambiguous first/last value.
- [x] Handle malformed Host/port parsing as a forbidden request, not an unhandled middleware exception.
- [x] Add regression coverage for invalid Host ports and duplicate Origin headers.
- [x] Preserve the Part 338 same-origin, cross-origin and Fetch Metadata behavior.
- [x] Update README, Dashboard API documentation, Operations Runbook and release checklist.


## Phase 15 — Production Readiness (Part 340): Validate public origins behind private TLS termination

- [x] Use the configured OAuth callback's scheme/host/port as the canonical browser origin when available.
- [x] Avoid trusting arbitrary X-Forwarded-Proto headers from private-network callers.
- [x] Preserve direct-origin fallback for local/test deployments without OAuth configuration.
- [x] Add regression coverage for HTTPS browser requests forwarded over an internal HTTP hop.
- [x] Update README, Dashboard API documentation, Operations Runbook and release checklist.
- [x] Final verification: GitHub Actions run #1556 passed all 7 jobs for Parts 338–339; run #1557 passed all 7 jobs for Part 340 (Python 3.11/3.12/3.13, PostgreSQL migration/restore integration, dashboard build, security/quality and both container builds). Railway deployment succeeded on commit 122ccc8064de72f77e8c8205faffc6e3c6e98bdc.


## Phase 15 — Production Readiness (Part 341): Bind browser Origin to the incoming Host authority

- [x] Require the incoming request Host and effective port to match the configured public OAuth origin.
- [x] Reject same-site sibling-host requests even if they supply the dashboard's canonical Origin.
- [x] Preserve the original Host authority through Nginx with $http_host, including non-default ports.
- [x] Add regression coverage for a sibling-host request traversing the private HTTP proxy.
- [x] Update README, Dashboard API documentation, Operations Runbook and release checklist.
- [x] Final verification: GitHub Actions run #1559 exposed an outdated Nginx Host-header assertion after the intentional $http_host change; the workflow assertion was corrected and run #1560 passed all 7 jobs (Python 3.11/3.12/3.13, PostgreSQL migration/restore integration, dashboard build, security/quality and both container builds). Railway deployment succeeded on commit dfc540a49a54fdfe71f5cd1c301953421ac357aa.


## Phase 15 — Production Readiness (Part 342): Preserve trusted edge IP through the dashboard proxy

- [x] Forward the incoming Railway edge X-Real-IP header from Nginx to the private API instead of replacing it with the proxy peer address.
- [x] Keep API-side trust disabled by default; retain explicit environment opt-in and IP syntax validation.
- [x] Document that only a dedicated public-edge API may enable trust after verifying all private callers are trusted.
- [x] Keep DASHBOARD_TRUST_RAILWAY_X_REAL_IP=false on the existing private-only Discord worker.
- [x] Final verification: run #1562 exposed a malformed workflow-step indentation after adding the Nginx X-Real-IP assertion; fixed in the follow-up commit and run #1563 passed all 7 jobs (Python 3.11/3.12/3.13, PostgreSQL migration/restore integration, dashboard build, security/quality and both container builds). Railway's first attempt hit a transient VM-init timeout during pre-deploy; retry succeeded (deployment 03bf1c36-87b1-4427-a7df-f232b3cce9ee, SUCCESS) on commit df9dd3e2ecaf4aae0c120b30d3e45c4548338211.
- [x] Extend the rendered Nginx configuration CI check and update README, Dashboard API docs, Operations Runbook and release checklist.


## Phase 15 — Production Readiness (Part 343): Lock down Railway edge-IP trust configuration parsing

- [x] Add regression coverage for the unset default (false) and every accepted true/false spelling of DASHBOARD_TRUST_RAILWAY_X_REAL_IP.
- [x] Reject ambiguous or unsupported environment values rather than silently enabling or disabling proxy-header trust.
- [x] Preserve the explicit create_app override and existing syntactic IP validation / private-network trust boundary.
- [x] Keep the existing worker configuration unchanged; do not enable edge-header trust on the private-only worker.
- [x] CI follow-up: treat an explicitly empty environment value as disabled (same safe behavior as unset), retaining rejection of all other unknown values; regression coverage runs on Python 3.11–3.13.
- [x] Final verification: GitHub Actions run #1566 passed all 7 jobs; Railway deployment c83feb80-59a5-4eaf-a4f9-03e86f59ac6b succeeded.


## Phase 15 — Production Readiness (Part 344): Reject ambiguous Railway edge-IP headers

- [x] Read the Railway X-Real-IP header as a multi-value field rather than silently selecting one duplicate.
- [x] Trust the edge address only when exactly one syntactically valid IP header is present; otherwise fall back to the ASGI peer address.
- [x] Add a regression test proving duplicate X-Real-IP headers cannot select an attacker-controlled rate-limit identity.
- [x] Preserve the disabled-by-default trust setting, existing single-header behavior and private-only worker configuration.
- [x] Update README, Dashboard API documentation and Operations Runbook.
- [x] Final verification: GitHub Actions run #1567 passed all 7 jobs; Railway deployment 1e6c0afa-f66e-4618-a98e-55f7ce1e42a4 succeeded.


## Phase 15 — Production Readiness (Part 345): Reject duplicate Host headers on dashboard mutations

- [x] Require exactly one Host authority before accepting cookie-authenticated dashboard mutations or logout.
- [x] Reject duplicate Host headers even when one value matches the configured public origin.
- [x] Preserve exact Origin, effective-port, proxy-origin and Fetch Metadata checks.
- [x] Add regression coverage for duplicate Host headers alongside malformed Host and duplicate Origin cases.
- [x] Update README, Dashboard API documentation and Operations Runbook.
- [x] Final verification: GitHub Actions run #1568 passed all 7 jobs; Railway deployment a4498b79-bbab-45d6-bdc5-2c5c3b9788f8 succeeded.


## Phase 15 — Production Readiness (Part 346): Reject ambiguous Fetch Metadata on dashboard mutations

- [x] Read Sec-Fetch-Site as a multi-value header and reject duplicate values rather than selecting one.
- [x] Preserve cross-site rejection and same-site-without-Origin protection for browser mutations.
- [x] Add regression coverage for conflicting duplicate same-origin/cross-site metadata.
- [x] Preserve exact Host and Origin validation and non-browser clients that omit Fetch Metadata.
- [x] Update README, Dashboard API documentation and Operations Runbook.
- [x] Final verification: GitHub Actions run #1571 passed all 7 jobs; Railway deployment 6f8352fb-a66e-4230-bde6-e48dba203cd3 succeeded.


## Phase 15 — Production Readiness (Part 347): Reject ambiguous authentication cookies

- [x] Reject duplicate session, OAuth state and PKCE verifier cookie names before route handling.
- [x] Detect duplicates both within one Cookie field and across split Cookie header fields.
- [x] Return a generic HTTP 400 with private no-store/security headers; do not choose first/last credentials.
- [x] Add regression coverage for duplicate session, OAuth state, split Cookie fields and an ordinary single session cookie.
- [x] Update README, Dashboard API documentation and Operations Runbook.
- [x] Final verification: GitHub Actions run #1574 passed all 7 jobs after correcting the tampered-PKCE test fixture to replace (not duplicate) its cookie. Railway deployment adfdfd56-38e2-49c9-8bec-94eea8797c71 succeeded; the Discord worker and Postgres are online. The current Railway environment does not run the dashboard API HTTP process (the API verifier received connection refused on the worker's port), so live HTTP verification of this API-only guard remains outstanding until a dashboard API service is deployed.


## Phase 15 — Production Readiness (Part 348): Bound authentication cookie value sizes

- [x] Enforce explicit maximum value lengths for session, OAuth state and signed PKCE verifier cookies before route handling.
- [x] Reject over-limit credentials with a generic HTTP 400 and the private no-store/security-header policy.
- [x] Preserve duplicate-cookie rejection for same-field and split-header duplicates.
- [x] Add boundary tests for each maximum and oversized credentials.
- [x] Update README, Dashboard API documentation and Operations Runbook.
- [x] Final verification: GitHub Actions run #1575 passed all 7 jobs; Railway deployment f13a0635-88d8-4e43-839a-81c87574ab5a succeeded. The Discord worker and Postgres are online; as noted under Part 347, the dashboard API itself is not currently launched as a Railway HTTP service.


## Phase 15 — Production Readiness (Part 349): Reject ambiguous OAuth callback parameters

- [x] Detect repeated code, state and error query parameters on the Discord OAuth callback.
- [x] Reject ambiguous callbacks before token exchange and return a generic invalid-state redirect.
- [x] Clear the temporary OAuth state and PKCE verifier cookies on rejection.
- [x] Add regression coverage for duplicate authorization code, state and provider error parameters.
- [x] Update README, Dashboard API documentation and Operations Runbook.
- [x] Final verification: GitHub Actions run #1576 passed all 7 jobs; Railway deployment b1de008f-8db0-4d86-9eca-365723c650b7 succeeded. The Discord worker and Postgres remained online without pending deployment work. Dashboard API live verification remains unavailable because the current Railway service runs only the Discord worker, not the API HTTP process.


## Phase 15 — Production Readiness (Part 350): Bound OAuth callback query values

- [x] Limit OAuth authorization-code values to 2,048 characters and state/provider-error values to 128 characters.
- [x] Reject oversized values before callback route execution and token exchange.
- [x] Clear temporary OAuth cookies and return the generic invalid-state redirect for oversized values.
- [x] Extend duplicate-parameter regression tests to prove no token exchange occurs with valid state/PKCE cookies.
- [x] Add boundary tests for session, OAuth-state and PKCE-verifier cookie values.
- [x] Update README, Dashboard API documentation and Operations Runbook.
- [x] Final verification: GitHub Actions run #1577 passed all 7 jobs; Railway deployment 5fdaddd3-49c8-4b76-9db9-a83801bf3ce9 succeeded, with the Discord worker and Postgres online.


## Phase 15 — Production Readiness (Part 351): Bound opaque session identifiers in storage

- [x] Enforce a 32–128-character range in the server-side session identifier hash function.
- [x] Reject overlong identifiers before any database query or write.
- [x] Keep the storage-layer limit aligned with the dashboard session cookie limit.
- [x] Add regression coverage for the 128-character maximum and 129-character rejection.
- [x] Update README, Dashboard API documentation and Operations Runbook.
- [x] Final verification: GitHub Actions run #1578 passed all 7 jobs; Railway deployment da30ae77-7c89-4f23-87a8-a645773c7265 succeeded. The Discord worker and Postgres are online with no unresolved deployment work.


## Phase 15 — Production Readiness (Part 352): Rate-limit all dashboard API routes

- [x] Apply a shared per-client-IP sliding-window bucket to every `/api/v1` route.
- [x] Set the baseline limit to 120 requests per 60 seconds while preserving stricter OAuth login/callback buckets.
- [x] Return HTTP 429 with Retry-After and the complete private no-store/security-header policy.
- [x] Keep liveness/readiness health probes outside the application API bucket.
- [x] Add regression coverage for the limiter, Retry-After, response headers and health-probe exemption.
- [x] Document the process-local limitation and single-replica scaling boundary.
- [x] Final verification: GitHub Actions run #1579 passed all 7 jobs; Railway deployment 4f03e508-34a0-47cc-a5d8-29a866983bee succeeded. Both Calypsa and Postgres are online with no pending deployment work.


## Phase 15 — Production Readiness (Part 353): Rate-limit dashboard logout

- [x] Apply a dedicated per-client-IP sliding-window bucket to `POST /auth/logout`.
- [x] Limit logout to 10 requests per 60 seconds without changing OAuth login/callback buckets.
- [x] Return HTTP 429 with Retry-After and all private no-store/security headers.
- [x] Add regression coverage for the dedicated bucket, rejected response and headers.
- [x] Update README, Dashboard API documentation and Operations Runbook.
- [x] Final verification: GitHub Actions run #1580 passed all 7 jobs; Railway deployment 66bce5e9-e4c9-4626-a002-9b510362398a succeeded. Calypsa and Postgres are online with no pending deployment work.


## Phase 15 — Production Readiness (Part 354): Bound dashboard request-body size

- [x] Enforce a 64 KiB limit in the API ASGI boundary for /api/v1 and /auth, including streamed bodies without Content-Length.
- [x] Reject duplicate/malformed Content-Length metadata and declared/actual size mismatches.
- [x] Return HTTP 400 for invalid length metadata and HTTP 413 for oversized bodies with private no-store/security headers.
- [x] Apply the matching 64 KiB client_max_body_size limit in Nginx.
- [x] Add regression coverage for exact-boundary, oversized API/auth requests and duplicate Content-Length headers.
- [x] Extend the container CI check to validate the rendered Nginx body-size policy.
- [x] Final verification: GitHub Actions run #1583 passed all 7 jobs (Python 3.11/3.12/3.13, PostgreSQL restore integration, dashboard build, security/quality and container builds); Railway deployment f144a918-4466-44a9-aaf7-99cb70e1807f succeeded. Calypsa and Postgres are online with no pending deployment work.
- [x] Update README, Dashboard API documentation and Operations Runbook.


- [x] Final verification: GitHub Actions run #1584 passed all 7 jobs; Railway deployment aa526563-6d1a-4553-aa68-5e67b68f65b3 succeeded. Calypsa and Postgres are online with no pending deployment work.


## Phase 15 — Production Readiness (Part 355): Bound dashboard query-string length

- [x] Reject query strings over 4 KiB on /api/v1 and /auth before route/query parsing.
- [x] Return HTTP 414 with the private no-store/security-header policy.
- [x] Preserve existing request-body and authentication-cookie limits.
- [x] Explicitly configure the Nginx 8 KiB request-line/header buffer ceiling.
- [x] Add regression coverage for exact-limit and over-limit query strings.
- [x] Extend the rendered Nginx configuration CI assertions.
- [x] Update README, Dashboard API documentation and Operations Runbook.


## Phase 15 — Production Readiness (Part 356): Bound dashboard request headers

- [x] Limit private API request headers to 64 fields and 16 KiB aggregate bytes before route processing.
- [x] Return HTTP 431 with private no-store/security headers for oversized header sets.
- [x] Preserve request-body, query-string and authentication-cookie limits introduced in Parts 347–355.
- [x] Configure the matching explicit Nginx 8 KiB client-header buffer size.
- [x] Add exact-boundary and over-limit tests for both aggregate header bytes and field count.
- [x] Extend container CI checks for the rendered Nginx header buffer policy.
- [x] Update README, Dashboard API documentation and Operations Runbook.


- [x] Final verification: GitHub Actions run #1585 passed all 7 jobs; Railway deployment 74acaa31-c231-401c-ac05-12c6505760b7 succeeded. Calypsa and Postgres are online with no pending deployment work.

## Phase 15 — Production Readiness (Part 357): Reject ambiguous request content metadata

- [x] Reject duplicate Content-Type and Content-Encoding fields before route/body parsing.
- [x] Accept only absent or identity Content-Encoding; reject unsupported compressed request bodies with HTTP 415.
- [x] Reject duplicate Transfer-Encoding fields and Transfer-Encoding combined with Content-Length.
- [x] Preserve duplicate/malformed Content-Length checks and the bounded body/query/header middleware.
- [x] Add regression coverage for duplicate metadata, identity encoding, unsupported compression and ambiguous transfer framing.
- [x] Update README, Dashboard API documentation and Operations Runbook.
- [x] Final verification: GitHub Actions run #1587 passed all 7 jobs after retaining the existing duplicate-Content-Length error response; Railway deployment a75ee353-6deb-4b5f-92b0-7d7db715abe2 succeeded. Calypsa and Postgres are online with no pending deployment work.


## Phase 15 — Production Readiness (Part 358): Bound slow dashboard request-body reads

- [x] Add a 30-second total read deadline for private API request bodies before route execution.
- [x] Return HTTP 408 with private no-store/security headers when a request body does not finish before the deadline.
- [x] Validate timeout configuration and reject booleans, non-numeric, non-positive, non-finite and overlong values.
- [x] Configure Nginx with a 10-second client-header timeout and 15-second client-body inactivity timeout.
- [x] Add regression coverage for timeout behavior, non-entry into route handlers and response security headers.
- [x] Extend container CI checks for the rendered Nginx timeout policy.
- [x] Update README, Dashboard API documentation and Operations Runbook.
- [x] Final verification: GitHub Actions run #1588 passed all 7 jobs; Railway deployment f14d833e-628d-4e9c-9946-bbfe10b2cf43 succeeded. Calypsa and Postgres are online with no pending deployment work.


## Phase 15 — Production Readiness (Part 359): Reject query-parameter pollution

- [x] Parse API query strings once at the ASGI boundary before FastAPI parameter extraction.
- [x] Reject repeated parameter names after percent decoding, including encoded aliases.
- [x] Reject malformed UTF-8 and more than 64 query fields with HTTP 400.
- [x] Preserve the 4 KiB query-string cap and the dedicated OAuth callback duplicate-parameter behavior.
- [x] Add regression coverage for duplicate keys, encoded duplicates, exact field-count boundary, excess fields and invalid encoding.
- [x] Update README, Dashboard API documentation and Operations Runbook.
- [x] Final verification: GitHub Actions run #1589 passed all 7 jobs; Railway deployment bc19cead-b699-41af-8059-b09b2f2c586d succeeded. Calypsa and Postgres are online with no pending deployment work.


## Phase 15 — Production Readiness (Part 360): Bound dashboard request-path length

- [x] Limit raw private-route path bytes to 2 KiB before FastAPI route matching.
- [x] Count percent-encoded path octets in the limit to prevent encoding-based bypasses.
- [x] Return HTTP 414 with private no-store/security headers for oversized paths.
- [x] Preserve the separate 4 KiB query-string, 16 KiB aggregate-header, 64-field and 64 KiB body boundaries.
- [x] Add regression coverage for exact boundary, over-limit and percent-encoded paths.
- [x] Update README, Dashboard API documentation and Operations Runbook.
- [x] Final verification: GitHub Actions run #1590 passed all 7 jobs; Railway deployment 58cbdcc1-6771-45de-bf7b-b11364a64c85 succeeded. Calypsa and Postgres are online with no pending deployment work.


## Phase 15 — Production Readiness (Part 361): Reject duplicate Host fields on all private routes

- [x] Reject multiple Host header fields at the ASGI boundary for /api/v1 and /auth.
- [x] Apply the rule to GET/read-only requests as well as mutations.
- [x] Preserve the existing mutation Origin and Fetch Metadata protection.
- [x] Return HTTP 400 with private no-store/security headers before route dispatch.
- [x] Update the earlier duplicate-Host mutation test to assert the framing-level rejection response.
- [x] Add regression coverage proving duplicate Host cannot reach a GET route.
- [x] Update README, Dashboard API documentation and Operations Runbook.
- [x] Final verification: GitHub Actions run #1592 passed all 7 jobs; Railway deployment 3b0d3645-a822-4c11-90fb-98ddcdf6e033 succeeded. Calypsa and Postgres are online with no pending deployment work.


## Phase 15 — Production Readiness (Part 362): Validate Host syntax on all private routes

- [x] Validate the single Host field on /api/v1 and /auth before route dispatch for every HTTP method.
- [x] Reject invalid ports, userinfo, comma-joined host values and URI suffixes (path/query/fragment).
- [x] Reject whitespace/control characters, percent-encoded host text and backslashes.
- [x] Preserve the separate duplicate-Host rejection and mutation-specific origin checks.
- [x] Add GET-route regression cases for malformed, zero and out-of-range Host ports.
- [x] Update README, Dashboard API documentation and Operations Runbook.
- [x] Final verification: GitHub Actions run #1593 passed all 7 jobs; Railway deployment 739a0195-b736-4da7-bd76-d490755f223f succeeded. Calypsa and Postgres are online with no pending deployment work.


## Phase 15 — Production Readiness (Part 363): Validate raw HTTP header syntax

- [x] Validate non-empty HTTP token field names at the private API boundary.
- [x] Reject control bytes in header values while retaining permitted horizontal tabs.
- [x] Return HTTP 400 with private no-store/security headers before route dispatch.
- [x] Preserve header-count/aggregate-byte limits and Host uniqueness/syntax validation.
- [x] Add ASGI-level regression coverage for invalid names, CRLF, NUL and DEL bytes.
- [x] Update README, Dashboard API documentation and Operations Runbook.
- [x] Final verification: GitHub Actions run #1594 passed all 7 jobs; Railway deployment 70dc1893-f0ad-422e-934b-6115d893d04a succeeded. Calypsa and Postgres are online with no pending deployment work.


## Phase 15 — Production Readiness (Part 364): Require UTF-8 JSON request bodies

- [x] Require a declared JSON media type for non-empty private-route request bodies.
- [x] Accept application/json and application/*+json with absent or one UTF-8 charset parameter.
- [x] Reject missing/non-JSON Content-Type and non-UTF-8 charset with HTTP 415.
- [x] Reject malformed or repeated charset parameters with HTTP 400.
- [x] Preserve bodyless OAuth/logout operations and all existing body/framing/content-encoding limits.
- [x] Add regression coverage for accepted JSON variants, missing type, text/plain, invalid charset and bodyless requests.
- [x] Update README, Dashboard API documentation and Operations Runbook.
- [x] Final verification: GitHub Actions run #1595 passed all 7 jobs; Railway deployment c3e646a3-4dc1-4228-91e9-62c12a6db61f succeeded. Calypsa and Postgres are online with no pending deployment work.


## Phase 15 — Production Readiness (Part 365): Canonicalize the Discord OAuth callback URI

- [x] Require the exact /auth/discord/callback path and reject query/fragment components.
- [x] Validate the redirect URI port and reject zero, malformed or out-of-range values.
- [x] Reject userinfo, percent-encoded authority, backslashes, commas and whitespace/control characters.
- [x] Preserve HTTPS-only production redirects and exact localhost/127.0.0.1 HTTP development support.
- [x] Add regression coverage for non-canonical path, query, fragment, userinfo and malformed authority forms.
- [x] Update README, Dashboard API documentation and Operations Runbook.
- [x] Final verification: GitHub Actions run #1596 passed all 7 jobs; Railway deployment b9c0554f-a385-4cc8-87c0-6227e370a597 succeeded. Calypsa and Postgres are online with no pending deployment work.


## Phase 15 — Production Readiness (Part 366): Reject empty OAuth URI delimiters

- [x] Reject literal query and fragment delimiters even when their parsed values are empty.
- [x] Preserve exact callback path, authority and port validation from Part 365.
- [x] Add regression cases for trailing empty query and fragment delimiters.
- [x] Update README, Dashboard API documentation and Operations Runbook.
- [x] Final verification: GitHub Actions run #1597 passed all 7 jobs; Railway deployment 33ce38f5-42d4-4e79-87ae-4e7df89eb594 succeeded. Calypsa and Postgres are online with no pending deployment work.


## Phase 15 — Production Readiness (Part 367): Reject padded OAuth redirect URI configuration

- [x] Stop silently trimming DASHBOARD_OAUTH_REDIRECT_URI during authentication configuration.
- [x] Reject leading or trailing whitespace in the redirect URI before constructing the Discord authorization URL.
- [x] Preserve the canonical HTTPS production URI and exact localhost/127.0.0.1 development exceptions.
- [x] Add regression coverage for leading and trailing whitespace.
- [x] Correct the Part 365 and Part 366 verification records to their actual CI runs/deployments.
- [x] Update README, Dashboard API documentation and Operations Runbook.


## Phase 15 — Production Readiness (Part 368): Preserve exact OAuth redirect configuration

- [x] Remove the remaining whitespace normalization from the OAuth callback URI in auth_config.
- [x] Use the raw configured callback value in mutation Origin validation rather than a trimmed substitute.
- [x] Preserve existing canonical path, host, port, scheme and delimiter checks.
- [x] Retain regression coverage for leading and trailing whitespace; these cases must fail closed.
- [x] Update README, Dashboard API documentation and Operations Runbook.
- [x] Final verification: GitHub Actions run #1599 passed all 7 jobs; Railway deployment c8e5aba0-21d4-4a7d-97bc-da12b0f14c2b succeeded. This corrective commit removed the last redirect-URI trimming points exposed by failed run #1598; Calypsa and Postgres are online with no pending deployment work.


## Phase 15 — Production Readiness (Part 369): Parse JSON Content-Type parameters strictly

- [x] Validate media-type type/subtype as HTTP tokens and require exactly one slash.
- [x] Accept only application/json and application/*+json for non-empty private-route bodies.
- [x] Accept only one optional UTF-8 charset parameter, with correctly formed quoted or unquoted values.
- [x] Reject malformed quoting, empty/extra/unknown/duplicate parameters and malformed media-type tokens with HTTP 400.
- [x] Preserve HTTP 415 for syntactically valid but unsupported media types or charset values.
- [x] Add regression coverage for malformed parameters, malformed media types and a valid quoted UTF-8 charset.
- [x] Update README, Dashboard API documentation and Operations Runbook.
- [x] Final verification: GitHub Actions run #1602 passed all 7 jobs; Railway deployment 25abe3d5-2901-4530-89cb-562da5337bf7 succeeded. This run includes the Part 370 parser fix and Part 371 HTAB fixture correction; Calypsa and Postgres are online with no pending deployment work.


## Phase 15 — Production Readiness (Part 370): Correct Content-Type optional-whitespace parsing

- [x] Restrict Content-Type trimming to HTTP optional whitespace (SP and HTAB) instead of broad character-set stripping.
- [x] Preserve the literal charset parameter name, including its terminal character.
- [x] Add a regression case for a quoted UTF-8 charset with horizontal-tab optional whitespace.
- [x] Preserve the Part 369 strict media-type/token/parameter validation and 400-versus-415 behavior.
- [x] Update README, Dashboard API documentation and Operations Runbook.
- [x] Final verification: GitHub Actions run #1602 passed all 7 jobs; Railway deployment 25abe3d5-2901-4530-89cb-562da5337bf7 succeeded after correcting the SP/HTAB trimming set.


## Phase 15 — Production Readiness (Part 371): Correct horizontal-tab Content-Type regression fixture

- [x] Replace the escaped backslash-t test value with an actual Python horizontal-tab escape in the Content-Type fixture.
- [x] Preserve the Part 370 parser's explicit HTTP optional-whitespace handling using space and HTAB only.
- [x] Keep the existing quoted/unquoted UTF-8 charset acceptance and malformed parameter rejection coverage.
- [x] Update the roadmap with the test-fixture correction.
- [x] Final verification: GitHub Actions run #1602 passed all 7 jobs with the corrected horizontal-tab fixture; Railway deployment 25abe3d5-2901-4530-89cb-562da5337bf7 succeeded.


## Phase 15 — Production Readiness (Part 372): Validate OAuth callback hostname syntax

- [x] Accept canonical IP literals and DNS hostnames only.
- [x] Enforce DNS label length (1–63), ASCII alphanumeric/hyphen syntax and alphanumeric label boundaries.
- [x] Enforce the 253-character DNS hostname limit and reject empty labels/trailing-dot variants.
- [x] Reject numeric final labels and malformed IPv4-like host values to avoid parser-dependent numeric host interpretation.
- [x] Preserve explicit localhost/127.0.0.1 HTTP development support and valid hyphenated public DNS names.
- [x] Add regression tests for invalid labels, trailing dots, numeric suffixes, malformed IPv4, oversized labels and a valid hyphenated host.
- [x] Update README, Dashboard API documentation and Operations Runbook.
- [x] Final verification: GitHub Actions run #1603 passed all 7 jobs; Railway deployment 51292a99-7ea5-4743-af56-faf02a06bbc1 succeeded. Calypsa and Postgres are online with no pending deployment work.


## Phase 15 — Production Readiness (Part 373): Share canonical OAuth origin validation with mutation guards

- [x] Extract one canonical redirect URI validator for scheme, raw whitespace, path, authority, port and hostname rules.
- [x] Reuse the validator in auth_config rather than duplicating redirect URI validation.
- [x] Validate the raw configured callback URI again when deriving the expected Origin for cookie-authenticated mutations.
- [x] Fail closed on malformed/padded callback configuration instead of relying on urlsplit normalization or a request-derived fallback.
- [x] Add regression coverage for padded, query-bearing and malformed-host configured callback URIs on dashboard mutations.
- [x] Update README, Dashboard API documentation and Operations Runbook.
- [x] Final verification: GitHub Actions run #1604 passed all 7 jobs; Railway deployment 2fec0178-c3fe-466b-af26-66a0e53c6c68 succeeded. Calypsa and Postgres are online with no pending deployment work.


## Phase 15 — Production Readiness (Part 374): Reject non-canonical private request paths

- [x] Require private API/auth raw paths to match their ASCII-decoded ASGI path exactly.
- [x] Reject percent-encoded path representations, backslashes, duplicate slashes and dot segments.
- [x] Reject trailing slashes when they do not match the documented canonical route.
- [x] Preserve existing request-path/query/header/body size limits and normal query-string percent encoding.
- [x] Add regression tests for a canonical route, percent-encoded equivalent, duplicate slash and trailing slash.
- [x] Update README, Dashboard API documentation and Operations Runbook.
- [x] Final verification: GitHub Actions run #1605 passed all 7 jobs; Railway deployment 7c4ca8d5-d6c7-4b73-a73c-7c2e44eeba31 succeeded. Calypsa and Postgres are online with no pending deployment work.


## Phase 15 — Production Readiness (Part 375): Validate Transfer-Encoding framing

- [x] Accept only a single HTTP/1.1 `Transfer-Encoding: chunked` value on private API/auth routes.
- [x] Reject unsupported and stacked transfer codings before reading the request body.
- [x] Reject Transfer-Encoding outside HTTP/1.1 and preserve the existing Content-Length conflict/duplicate checks.
- [x] Add regression coverage for valid chunked, unsupported gzip and stacked codings.
- [x] Update README, Dashboard API documentation and Operations Runbook.
- [x] Final verification: GitHub Actions run #1607 passed all 7 jobs; Railway deployment f5902ceb-ba77-41b0-8beb-d2e5840e4057 succeeded after supplying application/json metadata in the valid chunked test fixture.


## Phase 15 — Production Readiness (Part 376): Supply valid JSON metadata in chunked transfer tests

- [x] Correct the allowed-chunked regression fixture to include the required application/json Content-Type.
- [x] Ensure unsupported and stacked transfer-coding cases also reach the framing guard rather than failing the earlier JSON media-type requirement.
- [x] Preserve the requirement that non-empty private request bodies declare UTF-8 JSON.
- [x] Update the roadmap with the CI fixture correction.
- [x] Final verification: GitHub Actions run #1607 passed all 7 jobs; Railway deployment f5902ceb-ba77-41b0-8beb-d2e5840e4057 succeeded with corrected JSON metadata on all transfer-coding cases.


## Phase 15 — Production Readiness (Part 377): Validate Host DNS/IP syntax consistently

- [x] Extract a shared canonical DNS/IP hostname validator and reuse it for OAuth callback URI and Host validation.
- [x] Reject empty labels, invalid label boundaries, labels over 63 characters and total names over 253 characters.
- [x] Reject trailing-dot names, numeric final labels and malformed IPv4-like Host values.
- [x] Preserve valid IPv4/IPv6 literals, localhost development traffic and normal hyphenated DNS hostnames.
- [x] Add regression cases for malformed Host DNS labels and numeric hosts.
- [x] Update README, Dashboard API documentation and Operations Runbook.
- [x] Final verification: GitHub Actions run #1609 passed all 7 jobs; Railway deployment e6313b5b-e771-4460-8f8f-3754ae0ba855 succeeded after allowing valid single-label internal Host aliases. Calypsa and Postgres are online with no pending deployment work.


## Phase 15 — Production Readiness (Part 378): Preserve valid single-label internal Host aliases

- [x] Allow syntactically valid single-label internal aliases for request Host validation.
- [x] Keep the stricter OAuth callback policy requiring a multi-label DNS name, IP literal or the explicit localhost development exception.
- [x] Preserve shared DNS label character/length checks and reject malformed Host values.
- [x] Reuse existing API tests that exercise the internal `http://test` Host alias and add documentation clarifying the distinction.
- [x] Update README, Dashboard API documentation and Operations Runbook.
- [x] Final verification: GitHub Actions run #1609 passed all 7 jobs; Railway deployment e6313b5b-e771-4460-8f8f-3754ae0ba855 succeeded. Calypsa and Postgres are online with no pending deployment work.


## Phase 15 — Production Readiness (Part 379): Require Host on every private request

- [x] Require exactly one Host header on every /api/v1 and /auth request before route dispatch.
- [x] Preserve separate duplicate-Host and invalid-Host rejection details.
- [x] Keep canonical DNS/IP syntax validation and the explicitly bounded single-label internal-host allowance.
- [x] Update the direct ASGI body-timeout fixture to include the Host required by the private-route contract.
- [x] Add direct middleware regression coverage for missing Host and all private response security headers.
- [x] Update README, Dashboard API documentation and Operations Runbook.
- [x] Final verification: GitHub Actions run #1610 passed all 7 jobs; Railway deployment 631153d2-cbe5-461e-a9d2-63012f7b6b85 succeeded. Calypsa and Postgres are online with no pending deployment work.


## Phase 15 — Production Readiness (Part 380): Reject malformed query percent escapes

- [x] Validate every percent escape in private API query strings before parse_qsl.
- [x] Reject truncated escapes and non-hexadecimal escape pairs with HTTP 400.
- [x] Preserve valid percent-encoded UTF-8 values and encoded literal percent signs.
- [x] Preserve query-size, field-count, UTF-8 decoding and duplicate-name protections.
- [x] Add regression coverage for valid and malformed percent-escape cases.
- [x] Update README, Dashboard API documentation and Operations Runbook.
- [x] Final verification: GitHub Actions run #1611 passed all 7 jobs; Railway deployment b6d10158-d4f4-488c-bba3-81e0c6376e8d succeeded. Calypsa and Postgres are online with no pending deployment work.


## Phase 15 — Production Readiness (Part 381): Reject empty/control query parameters

- [x] Reject empty decoded query parameter names before route dispatch.
- [x] Reject C0 and C1 control characters in decoded parameter names and values.
- [x] Preserve valid spaces, percent-encoded UTF-8 values and encoded literal percent signs.
- [x] Preserve malformed-percent, field-count, byte-length and duplicate-name checks.
- [x] Add regression coverage for empty names, NUL, CR/LF, DEL, C1 controls and valid spaces.
- [x] Update README, Dashboard API documentation and Operations Runbook.
- [x] Final verification: GitHub Actions run #1612 passed all 7 jobs; Railway deployment d490fe83-0bd5-4d5d-9fa8-6ee96d0f3a0a succeeded. Calypsa and Postgres are online with no pending deployment work.


## Phase 15 — Production Readiness (Part 382): Apply strict query parsing to auth routes

- [x] Apply percent-escape, ASCII transport, UTF-8 decoding, field-count, empty-name and control-character checks to /auth as well as /api/v1.
- [x] Reject duplicate non-security query parameter names on auth routes.
- [x] Preserve the callback-specific invalid-state handling for duplicate code, state and error parameters.
- [x] Preserve temporary OAuth cookie clearing and generic error redirects for ambiguous callback security parameters.
- [x] Add regression coverage for malformed escapes, controls, empty names and duplicate unknown auth parameters.
- [x] Update README, Dashboard API documentation and Operations Runbook.
- [x] Final verification: GitHub Actions run #1613 passed all 7 jobs; Railway deployment def48207-191e-4463-9e97-e6bd983d668f succeeded. Calypsa and Postgres are online with no pending deployment work.


## Phase 15 — Production Readiness (Part 383): Reject bodies on safe dashboard methods

- [x] Reject non-empty request bodies on GET, HEAD and OPTIONS for /api/v1 and /auth before route dispatch.
- [x] Preserve empty-body GET, HEAD and OPTIONS behavior, including OPTIONS preflight.
- [x] Preserve JSON payload support on state-changing methods.
- [x] Return HTTP 400 with the complete private no-store/security-header policy.
- [x] Add regression coverage for GET, HEAD and OPTIONS body rejection plus valid empty-body requests; adapt the HEAD assertion to HTTP's body-suppression semantics.
- [x] Update README, Dashboard API documentation and Operations Runbook.


## Phase 15 — Production Readiness (Part 384): Remediate dashboard test dependency advisory

- [x] Upgrade jsdom from the vulnerable 26.x line to 31.3+ so parse5 resolves to the fixed 8.1.1+ release.
- [x] Align the declared Node.js engine range with jsdom's supported Node.js releases.
- [x] Keep the dashboard CI dependency audit strict; do not suppress the high-severity GHSA-wp8c-jm64-5g84 finding.
- [x] Update README, Dashboard API documentation and Operations Runbook.
- [x] Final verification: GitHub Actions run #1615 passed all 7 jobs, including a clean npm audit and dashboard tests on jsdom 31.3.0; Railway deployment fc5b8cdf-7b1a-46ed-83d4-2f6dbc055061 succeeded.


## Phase 15 — Production Readiness (Part 385): Enforce UTF-8 JSON request bytes

- [x] Validate every non-empty private dashboard request body as strict UTF-8 before route parsing.
- [x] Reject malformed UTF-8 and UTF-16/other alternate byte encodings with HTTP 400.
- [x] Preserve the JSON content-type, charset, size and request-framing protections.
- [x] Add regression coverage for valid UTF-8 JSON, UTF-16 JSON and malformed UTF-8 payloads.
- [x] Update README, Dashboard API documentation and Operations Runbook.
- [x] Final verification: GitHub Actions run #1616 passed all 7 jobs (Python 3.11/3.12/3.13, PostgreSQL restore integration, dashboard build with clean npm audit, security/quality and container builds); Railway deployment d4556701-1167-400b-8f09-36d6e16a6b27 succeeded. Calypsa and Postgres are online with no pending deployment work.


## Phase 15 — Production Readiness (Part 386): Reject ambiguous JSON object members

- [x] Inspect every non-empty UTF-8 JSON body before route parsing.
- [x] Reject duplicate member names at every object depth, including escaped names that decode to the same key.
- [x] Reject non-standard numeric constants NaN, Infinity and -Infinity.
- [x] Preserve normal FastAPI validation behavior for other malformed JSON syntax.
- [x] Preserve valid repeated key names in distinct object scopes.
- [x] Add regression coverage for top-level, nested, escaped-name duplicates and non-standard constants.
- [x] Update README, Dashboard API documentation and Operations Runbook.
- [x] Final verification: GitHub Actions run #1617 passed all 7 jobs; Railway deployment e0fcd630-3d1c-4664-9f9a-65491a8e6471 succeeded. Calypsa and Postgres are online with no pending deployment work.


## Phase 15 — Production Readiness (Part 387): Bound JSON scalar and Unicode values

- [x] Reject unpaired UTF-16 surrogate escapes in JSON object keys, strings and nested arrays.
- [x] Accept valid Unicode surrogate pairs and decode them as their corresponding Unicode scalar.
- [x] Bound JSON integer tokens to 20 digits before integer conversion.
- [x] Reject floating-point numeric tokens that overflow to Infinity or -Infinity.
- [x] Preserve valid signed 64-bit integers and finite JSON numbers.
- [x] Add regression coverage for unpaired surrogates, integer digit limits, float overflow and valid boundaries.
- [x] Update README, Dashboard API documentation and Operations Runbook.
- [x] Final verification: GitHub Actions run #1618 passed all 7 jobs; Railway deployment 848e7654-7cde-41b9-8b17-5d6f27c563d8 succeeded. Calypsa and Postgres are online with no pending deployment work.


## Phase 15 — Production Readiness (Part 388): Enforce canonical query field syntax

- [x] Require every private-route query field to contain an explicit equals sign.
- [x] Reject bare names and empty fields from leading, trailing or repeated ampersands.
- [x] Preserve empty values, additional equals signs inside values and percent-encoded delimiters.
- [x] Preserve percent-escape, UTF-8, control-character, field-count, size and duplicate-name protections.
- [x] Add regression coverage for malformed and valid query field shapes.
- [x] Update README, Dashboard API documentation and Operations Runbook.
- [x] Final verification: GitHub Actions run #1619 passed all 7 jobs; Railway deployment 2d08b779-2509-4dda-bcbc-089fafe87b11 succeeded. Calypsa and Postgres are online with no pending deployment work.


## Phase 15 — Production Readiness (Part 389): Reject whitespace in query parameter names

- [x] Reject decoded whitespace in private-route query parameter names.
- [x] Cover leading/trailing spaces, embedded spaces, tabs and Unicode whitespace.
- [x] Continue allowing whitespace in query values.
- [x] Preserve canonical field, percent-escape, UTF-8, control-character and duplicate-name checks.
- [x] Add regression coverage for encoded key whitespace and valid value whitespace.
- [x] Update README, Dashboard API documentation and Operations Runbook.
- [x] Final verification: GitHub Actions run #1621 passed all 7 jobs; Railway deployment 8a6d9b1a-c851-49bf-82d8-054f19ecd126 succeeded. Calypsa and Postgres are online with no pending deployment work.


## Phase 15 — Production Readiness (Part 390): Restrict query parameter names to ASCII

- [x] Reject decoded non-ASCII characters in private-route query parameter names.
- [x] Preserve UTF-8/Unicode text in query parameter values.
- [x] Preserve percent-encoded ASCII key characters and existing duplicate/control/whitespace checks.
- [x] Add regression coverage for accented and confusable Unicode names plus valid Unicode values.
- [x] Update README, Dashboard API documentation and Operations Runbook.
- [x] Final verification: GitHub Actions run #1622 passed all 7 jobs (container builds, PostgreSQL restore integration, security/quality, dashboard build and dependency audit, and Python 3.11/3.12/3.13 unit tests); Railway deployment `81b0e54b-df2c-453c-bea8-df2848c0b9c0` reached `SUCCESS`. Production environment has no staged changes; Calypsa and Postgres deployments are both `SUCCESS`.


## Phase 15 — Production Readiness (Part 391): Canonicalize trusted Railway client IP identities

- [x] Normalize IPv4-mapped IPv6 values to their equivalent IPv4 address before rate-limit bucketing.
- [x] Reject scoped IPv6 identifiers as client identities and fall back to the ASGI peer.
- [x] Preserve fail-closed behavior for bracketed addresses, comma-separated forwarding lists, malformed values and duplicate headers.
- [x] Add regression coverage proving equivalent IPv4 and IPv4-mapped IPv6 values share one rate-limit bucket.
- [x] Update README, Dashboard API documentation and Operations Runbook.
- [x] Final verification: GitHub Actions run #1629 passed all 7 jobs (container builds, PostgreSQL restore integration, security/quality, dashboard build and dependency audit, and Python 3.11/3.12/3.13 unit tests). Railway deployment `322bfa7d-e3e0-4815-81f7-3d10a0a65c4f` reached `SUCCESS`; production Postgres remains `SUCCESS`. The production worker keeps `DASHBOARD_TRUST_RAILWAY_X_REAL_IP=false`; no public domain or staged Railway changes are configured.


## Phase 15 — Production Readiness (Part 392): Canonicalize ASGI peer IP identities

- [x] Apply IPv4-mapped IPv6 normalization to the final selected client address, not only trusted Railway headers.
- [x] Apply scoped-IPv6 rejection to the ASGI peer fallback as well as the trusted edge header.
- [x] Preserve unknown fallback for malformed or non-global peer identity strings.
- [x] Add regression coverage with explicit ASGI peer addresses for IPv4, mapped IPv6 and scoped IPv6.
- [x] Update README, Dashboard API documentation and Operations Runbook.
- [x] Final verification: GitHub Actions run #1632 passed all 7 jobs (container builds, PostgreSQL restore integration, security/quality, dashboard build and dependency audit, and Python 3.11/3.12/3.13 unit tests). Railway deployment `cfb7a879-b8ee-4173-bb45-b8a6156840c3` reached `SUCCESS`; production Postgres remains `SUCCESS`. The worker's Railway trust flag remains disabled; no public domain or staged changes are configured.


## Phase 15 — Production Readiness (Part 393): Validate rate-limiter clock integrity

- [x] Reject boolean, non-numeric, NaN and infinite clock readings.
- [x] Reject backwards clock movement before mutating any rate-limit bucket.
- [x] Preserve existing buckets and last accepted timestamp after invalid readings.
- [x] Add regression tests for non-finite, boolean and backwards clock values.
- [x] Update README, Dashboard API documentation and Operations Runbook.
- [x] Final verification: GitHub Actions run #1644 passed all 7 jobs (container builds, PostgreSQL restore integration, security/quality, dashboard build and dependency audit, and Python 3.11/3.12/3.13 unit tests). Railway deployment `32fd016e-e0ac-4bb9-9eb6-7fb367916d1f` reached `SUCCESS`; production Postgres remains `SUCCESS`. No staged Railway changes remain.


## Phase 15 — Production Readiness (Part 394): Canonicalize dashboard session inputs

- [x] Restrict opaque session identifiers to 32–128 ASCII URL-safe characters.
- [x] Require Discord user snowflakes to contain ASCII decimal digits at the OAuth boundary and session-store boundary.
- [x] Require timezone-aware timestamps across create, lookup, refresh, revoke and prune operations; normalize accepted timestamps to UTC.
- [x] Reject boolean and fractional retention/batch settings.
- [x] Add regression coverage for Unicode numeric lookalikes, unsafe session IDs and naive timestamps.
- [x] Update README, Dashboard API documentation and Operations Runbook.
- [x] Final verification: GitHub Actions run #1645 passed all 7 jobs (container builds, PostgreSQL restore integration, security/quality, dashboard build and dependency audit, and Python 3.11/3.12/3.13 unit tests). Railway deployment `388a85f7-7efa-4bdf-8afb-8d5a9eb6821c` reached `SUCCESS`; production Postgres remains `SUCCESS`. No staged Railway changes remain.


## Phase 15 — Production Readiness (Part 395): Drain expired session backlog in bounded cycles

- [x] Process up to five 500-row cleanup batches per six-hour background cycle.
- [x] Stop early when a prune batch is shorter than the configured batch size.
- [x] Yield between full batches so API work and graceful shutdown can proceed.
- [x] Stop the current cycle on database errors and retry at the next scheduled interval.
- [x] Add regression coverage for multi-batch draining, bounded batch sizes, yielding and cancellation.
- [x] Update README, Dashboard API documentation and Operations Runbook.
- [x] Final verification: GitHub Actions run #1646 passed all 7 jobs (container builds, PostgreSQL restore integration, security/quality, dashboard build and dependency audit, and Python 3.11/3.12/3.13 unit tests). Railway deployment `e3414508-6829-4f75-ad93-fe7ee572f1b8` reached `SUCCESS`; production Postgres remains `SUCCESS`. No staged Railway changes remain.


## Phase 15 — Production Readiness (Part 396): Start session backlog cleanup immediately

- [x] Run the first background multi-batch cleanup cycle immediately after the startup prune.
- [x] Preserve the six-hour interval between later cleanup cycles.
- [x] Keep the five-batch per-cycle ceiling, early stop on partial batches and cooperative yields.
- [x] Preserve cancellation and retry-on-next-cycle behavior after database errors.
- [x] Update cleanup-loop regression coverage and operational documentation.
- [x] Final verification: GitHub Actions run #1647 passed all 7 jobs (container builds, PostgreSQL restore integration, security/quality, dashboard build and dependency audit, and Python 3.11/3.12/3.13 unit tests). Railway deployment `a067a41c-9edd-447b-885d-3b231e554e35` reached `SUCCESS`; production Postgres remains `SUCCESS`. No staged Railway changes remain.


## Phase 15 — Production Readiness (Part 397): Retry transient session-cleanup failures promptly

- [x] Distinguish a failed cleanup cycle from a successfully drained or partial cycle.
- [x] Retry a failed cycle after five minutes instead of waiting the full six-hour interval.
- [x] Preserve the normal six-hour cadence after successful cycles.
- [x] Keep cancellation propagation and bounded per-cycle batch limits.
- [x] Add regression coverage proving transient database failures recover on the next retry.
- [x] Update README, Dashboard API documentation and Operations Runbook.
- [x] Final verification: GitHub Actions run #1648 passed all 7 jobs (container builds, PostgreSQL restore integration, security/quality, dashboard build and dependency audit, and Python 3.11/3.12/3.13 unit tests). Railway deployment `2c32ab94-47bd-4cf4-b242-1609cd621739` reached `SUCCESS`; production Postgres remains `SUCCESS`. No staged Railway changes remain.


## Phase 15 — Production Readiness (Part 398): Bound and validate Discord OAuth JSON responses

- [x] Stream Discord token and current-user profile responses rather than eagerly buffering unbounded bodies.
- [x] Enforce a 64 KiB cap on identity-encoded response bytes.
- [x] Require strict UTF-8 and reject duplicate JSON object members.
- [x] Reject non-standard numeric constants, oversized integers/floats and invalid Unicode scalar values.
- [x] Add regression tests for oversized token/profile responses and duplicate token fields.
- [x] Update README, Dashboard API documentation and Operations Runbook.
- [x] Final verification: GitHub Actions run #1649 passed all 7 jobs (container builds, PostgreSQL restore integration, security/quality, dashboard build and dependency audit, and Python 3.11/3.12/3.13 unit tests). Railway deployment `134e1233-62ff-4ab2-95bb-76d65d2a7986` reached `SUCCESS`; production Postgres remains `SUCCESS`. No staged Railway changes remain.


## Phase 15 — Production Readiness (Part 399): Bound all Discord API response handling

- [x] Apply bounded streaming JSON parsing to OAuth refresh-token responses.
- [x] Apply bounded streaming JSON parsing to current-user guild-list responses.
- [x] Preserve invalid_grant detection and session revocation behavior for HTTP 400 refresh responses.
- [x] Use status-only streaming for guild-member verification, which does not consume response bodies.
- [x] Add regression coverage for oversized refresh and guild-list responses.
- [x] Update README, Dashboard API documentation and Operations Runbook.
- [x] Final verification: GitHub Actions run #1650 passed all 7 jobs (container builds, PostgreSQL restore integration, security/quality, dashboard build and dependency audit, and Python 3.11/3.12/3.13 unit tests). Railway deployment `db1d3b26-2ae0-4bb9-a7ba-47caa93caba0` reached `SUCCESS`; production Postgres remains `SUCCESS`. No staged Railway changes remain.


## Phase 15 — Production Readiness (Part 400): Verify identity-encoded Discord response limits

- [x] Confirm JSON payloads exactly at the 64 KiB response limit are accepted.
- [x] Confirm compressed payloads are rejected before parsing.
- [x] Exercise the same streaming parser used by token, profile, refresh and guild-list calls.
- [x] Preserve strict UTF-8, duplicate-member and numeric-value validation.
- [x] Update README, Dashboard API documentation and Operations Runbook.
- [x] Final verification: GitHub Actions run #1652 passed all 7 jobs (container builds, PostgreSQL restore integration, security/quality, dashboard build and dependency audit, and Python 3.11/3.12/3.13 unit tests). Railway deployment `2403a33a-aef5-4ba4-8221-fd3a12a82172` reached `SUCCESS`; production Postgres remains `SUCCESS`. No staged Railway changes remain.


## Phase 15 — Production Readiness (Part 401): Prove status-only Discord member verification

- [x] Add a response stream that raises if the endpoint attempts to consume it.
- [x] Verify successful guild-member checks use only status and retry metadata.
- [x] Verify the unused response stream is closed without parsing or buffering its body.
- [x] Preserve existing RBAC hierarchy, permission and audit integration behavior.
- [x] Update README, Dashboard API documentation and Operations Runbook.
- [x] Final verification: GitHub Actions run #1653 passed all 7 jobs (container builds, PostgreSQL restore integration, security/quality, dashboard build and dependency audit, and Python 3.11/3.12/3.13 unit tests). Railway deployment `70f97ed7-fd43-41c8-a48e-3030af19608b` reached `SUCCESS`; production Postgres remains `SUCCESS`. No staged Railway changes remain.


## Phase 15 — Production Readiness (Part 402): Size guild-list responses for Discord pagination

- [x] Keep token, profile and refresh response bodies capped at 64 KiB.
- [x] Give the current-user guild-list endpoint a separate 2 MiB identity-encoded response cap.
- [x] Validate custom response limits as strict positive integers.
- [x] Preserve streaming enforcement with content compression rejected.
- [x] Add regression coverage for payloads larger than 64 KiB but within the guild-list cap.
- [x] Update README, Dashboard API documentation and Operations Runbook.
- [x] Final verification: GitHub Actions run #1654 passed all 7 jobs (container builds, PostgreSQL restore integration, security/quality, dashboard build and dependency audit, and Python 3.11/3.12/3.13 unit tests). Railway deployment b5f89af3-bef4-4f0c-97cf-963007f6f681 reached SUCCESS; production Postgres remains SUCCESS. No staged Railway changes remain.


## Phase 15 — Production Readiness (Part 403): Prevent compressed-response expansion

- [x] Request identity encoding from all Discord API clients.
- [x] Reject non-identity Content-Encoding before reading response bodies.
- [x] Read identity-encoded responses in 16 KiB chunks.
- [x] Preserve the 64 KiB OAuth/refresh and 2 MiB guild-list endpoint limits.
- [x] Add regression coverage for compression rejection and outbound identity headers.
- [x] Update README, Dashboard API documentation and Operations Runbook.
- [x] Final verification: GitHub Actions run #1655 passed all 7 jobs (container builds, PostgreSQL restore integration, security/quality, dashboard build and dependency audit, and Python 3.11/3.12/3.13 unit tests). Railway deployment ef4917d2-fa71-497f-b29e-8d357a8987cc reached SUCCESS; production Postgres remains SUCCESS. No staged Railway changes remain.


## Phase 15 — Production Readiness (Part 404): Verify identity encoding across all Discord paths

- [x] Assert identity encoding for OAuth token and profile requests.
- [x] Assert identity encoding for refresh-token and guild-list requests.
- [x] Assert identity encoding for status-only guild-member verification.
- [x] Preserve the unreadable-body stream regression test for member verification.
- [x] Rename the response-boundary test to match identity-encoded behavior.
- [x] Update README, Dashboard API documentation and Operations Runbook.
- [x] Final verification: GitHub Actions run #1656 passed all 7 jobs (container builds, PostgreSQL restore integration, security/quality, dashboard build and dependency audit, and Python 3.11/3.12/3.13 unit tests). Railway deployment 98bb65dd-5e32-4b6d-8dad-d7dd2bb20858 reached SUCCESS; production Postgres remains SUCCESS. No staged Railway changes remain.


## Phase 15 — Production Readiness (Part 405): Bound Discord Retry-After hints

- [x] Normalize Discord Retry-After values as finite numeric seconds.
- [x] Round fractional delays up to the next whole second.
- [x] Use a five-second fallback for missing, malformed, negative or non-finite values.
- [x] Cap upstream retry hints at 60 seconds.
- [x] Add parameterized regression coverage for edge cases and extremes.
- [x] Update README, Dashboard API documentation and Operations Runbook.
- [x] Final verification: GitHub Actions run #1657 passed all 7 jobs (container builds, PostgreSQL restore integration, security/quality, dashboard build and dependency audit, and Python 3.11/3.12/3.13 unit tests). Railway deployment eec0f44e-79c6-4a8c-8559-51736eec6186 reached SUCCESS; production Postgres remains SUCCESS. No staged Railway changes remain.


## Phase 15 — Production Readiness (Part 406): Align response-limit documentation with identity-only transport

- [x] Update the API helper docstring to describe identity-encoded byte limits.
- [x] Correct README wording for Parts 398–403.
- [x] Correct Dashboard API and Operations Runbook wording about decompression.
- [x] Align roadmap terminology for OAuth and guild-list response ceilings.
- [x] Record verified CI and Railway outcomes for Parts 403–405.
- [x] Final verification: GitHub Actions run #1658 passed all 7 jobs (container builds, PostgreSQL restore integration, security/quality, dashboard build and dependency audit, and Python 3.11/3.12/3.13 unit tests). Railway deployment 3adf5ca9-e81a-49ab-87b2-cf9fedc5b870 reached SUCCESS; production Postgres remains SUCCESS. No staged Railway changes remain.


## Phase 15 — Production Readiness (Part 407): Preflight declared Discord response sizes

- [x] Validate Content-Length as an ASCII decimal integer.
- [x] Reject malformed or oversized declared lengths before consuming response bodies.
- [x] Preserve incremental byte counting for chunked or undeclared responses.
- [x] Add an unreadable-stream regression test proving preflight rejection occurs first.
- [x] Update README, Dashboard API documentation and Operations Runbook.
- [x] Final verification: GitHub Actions run #1659 passed all 7 jobs (container builds, PostgreSQL restore integration, security/quality, dashboard build and dependency audit, and Python 3.11/3.12/3.13 unit tests). Railway deployment `7f4a6899-a748-453f-bceb-3c4d157cfdbc` reached `SUCCESS`; production service is live with no staged changes.

## Phase 15 — Production Readiness (Part 408): Cover malformed Discord response lengths

- [x] Add regression cases for empty, signed, negative, comma-joined, decimal, non-ASCII and overlong response Content-Length values.
- [x] Prove malformed declarations are rejected before the response stream is consumed.
- [x] Preserve valid exact-limit acceptance and preflight rejection of valid oversized declarations.
- [x] Update README, Dashboard API documentation and Operations Runbook.
- [x] Final verification: GitHub Actions run #1666 passed all 7 jobs (container builds, PostgreSQL restore integration, security/quality, dashboard build and dependency audit, and Python 3.11/3.12/3.13 unit tests). Railway deployment `7bc2416d-93b7-4550-83d4-cc244917ef61` reached `SUCCESS`; production service is live with no staged changes.

## Phase 15 — Production Readiness (Part 409): Validate Discord guild identifiers

- [x] Require guild IDs from Discord's guild-list response to be positive ASCII decimal strings.
- [x] Reject Unicode digit lookalikes, signed IDs, zero and values outside PostgreSQL signed BIGINT range.
- [x] Add regression coverage using owner-marked malformed guild records to prove they are not exposed as manageable servers.
- [x] Preserve existing guild ownership/Manage Server checks and downstream RBAC authorization for valid IDs.
- [x] Update README, Dashboard API documentation and Operations Runbook.
- [x] Final verification: GitHub Actions run #1669 passed all 7 jobs (container builds, PostgreSQL restore integration, security/quality, dashboard build and dependency audit, and Python 3.11/3.12/3.13 unit tests). Railway deployment `8fc05aba-e6da-4d29-a09f-4edd7ba3d77b` reached `SUCCESS`; production service is live with no staged changes.

## Phase 15 — Production Readiness (Part 410): Validate Discord permission bitfields

- [x] Require the guild-list `permissions` field to be a bounded ASCII decimal string.
- [x] Reject negative, signed, Unicode-digit, non-string and overlong values before permission-bit checks.
- [x] Add regression cases proving malformed negative bitfields cannot grant Manage Server access.
- [x] Preserve owner-based access and valid Discord Manage Server bit checks for valid guild records.
- [x] Re-check downstream dashboard RBAC and audit behavior; no prefix/slash commands or bot lifecycle hooks are affected.
- [x] Update README, Dashboard API documentation and Operations Runbook.
- [x] Final verification: GitHub Actions run #1676 passed all 7 jobs (container builds, PostgreSQL restore integration, security/quality, dashboard build and dependency audit, and Python 3.11/3.12/3.13 unit tests). Railway deployment `21e9d73f-f79f-4be9-8612-09eb774bd148` reached `SUCCESS`; production service is live with no staged changes.

## Phase 15 — Production Readiness (Part 411): Validate OAuth user IDs before persistence

- [x] Apply the same positive ASCII decimal and PostgreSQL signed BIGINT boundary to Discord OAuth profile IDs.
- [x] Reject zero, Unicode digits, signed forms, 20-digit IDs and values above signed BIGINT before session creation.
- [x] Add callback regression tests proving invalid provider IDs fail as OAuth errors and create no session.
- [x] Share the BIGINT bound with dashboard guild-list validation; preserve valid user/session and guild authorization behavior.
- [x] Update README, Dashboard API documentation and Operations Runbook.
- [x] Final verification: GitHub Actions run #1683 passed all 7 jobs (container builds, PostgreSQL restore integration, security/quality, dashboard build and dependency audit, and Python 3.11/3.12/3.13 unit tests). Railway deployment `6ec62ad9-05ee-470e-a3ea-8186daed4918` reached `SUCCESS`; production service is live with no staged changes.

## Phase 15 — Production Readiness (Part 412): Enforce unsigned 64-bit permission bounds

- [x] Reject Discord permission bitfields above `2^64 - 1`, even when their low bits include Manage Server.
- [x] Preserve valid zero and in-range decimal permission values.
- [x] Add regression coverage for an over-range value whose low bits would otherwise grant Manage Server.
- [x] Preserve strict ASCII decimal validation and the existing guild ownership/RBAC checks.
- [x] Update README, Dashboard API documentation and Operations Runbook.
- [x] Final verification: GitHub Actions run #1690 passed all 7 jobs (container builds, PostgreSQL restore integration, security/quality, dashboard build and dependency audit, and Python 3.11/3.12/3.13 unit tests). Railway deployment `6427ec14-c0f6-49b9-86cc-829cacd76328` reached `SUCCESS`; production service is live with no staged changes.

## Phase 15 — Production Readiness (Part 413): Validate dashboard security channel IDs

- [x] Require honeypot and alert channel IDs to be positive ASCII decimal snowflakes.
- [x] Enforce the shared PostgreSQL signed BIGINT ceiling and reject Unicode digit lookalikes, signs and zero.
- [x] Add model-validation tests for malformed and valid channel identifiers.
- [x] Preserve existing settings RBAC, audit logging, prefix/slash bot commands and service lifecycle behavior.
- [x] Update README, Dashboard API documentation and Operations Runbook.
- [x] Final verification: GitHub Actions run #1697 passed all 7 jobs (container builds, PostgreSQL restore integration, security/quality, dashboard build and dependency audit, and Python 3.11/3.12/3.13 unit tests). Railway deployment `2e4fc588-507b-4c2d-a648-be947d4843d3` reached `SUCCESS`; production service is live with no staged changes.

## Phase 15 — Production Readiness (Part 414): Enforce ASCII snowflake query filters

- [x] Replace Unicode-aware `\\d` query patterns with explicit ASCII `[0-9]` patterns for moderation and audit actor/target filters.
- [x] Cover list and CSV export endpoints for both actor and target IDs.
- [x] Add regression tests proving full-width and Arabic-Indic digits return HTTP 422 before authentication or database access.
- [x] Preserve valid ASCII filters, RBAC checks, audit visibility and export behavior.
- [x] Update README, Dashboard API documentation and Operations Runbook.
- [x] Final verification: GitHub Actions run #1704 passed all 7 jobs (container builds, PostgreSQL restore integration, security/quality, dashboard build and dependency audit, and Python 3.11/3.12/3.13 unit tests). Railway deployment `dc000830-65c4-4625-a563-eb1983a9814d` reached `SUCCESS`; production service is live with no staged changes.

## Phase 15 — Production Readiness (Part 415): Preserve rate-limit windows at large clock origins

- [x] Replace cutoff timestamp comparisons with elapsed-age comparisons for bucket expiry.
- [x] Apply the same precision-safe rule to bounded-key capacity cleanup.
- [x] Preserve the exact sliding-window expiry boundary and retry-after calculation.
- [x] Add regression coverage for a finite monotonic clock at a very large numeric origin and verify active buckets cannot be evicted.
- [x] Re-check OAuth/API rate-limit integration and limiter configuration; no prefix/slash commands, RBAC, audit events or bot lifecycle hooks are changed.
- [x] Update README, Dashboard API documentation and Operations Runbook.
- [x] Final verification: GitHub Actions run #1711 passed all 7 jobs (container builds, PostgreSQL restore integration, security/quality, dashboard build and dependency audit, and Python 3.11/3.12/3.13 unit tests). Railway deployment `f6580772-cfbd-4428-9cf8-d8bb0308aaa0` reached `SUCCESS`; production service is live with no staged changes.

## Phase 15 — Production Readiness (Part 416): Verify the inclusive permission bitfield ceiling

- [x] Add a positive boundary case for the maximum valid unsigned 64-bit permission value.
- [x] Confirm the maximum remains eligible for normal Manage Server bit evaluation.
- [x] Retain the over-range regression case proving values above the ceiling are discarded.
- [x] Preserve owner and RBAC behavior; this part adds boundary coverage without changing runtime logic.
- [x] Update README, Dashboard API documentation and Operations Runbook.
- [x] Final verification: GitHub Actions run #1722 passed all 7 jobs (container builds, PostgreSQL restore integration, security/quality, dashboard build and dependency audit, and Python 3.11/3.12/3.13 unit tests). Railway deployment `698c0f9c-6b25-4247-bc14-53390bd4081e` reached `SUCCESS`; production service is live with no staged changes.

## Phase 15 — Production Readiness (Part 417): Validate OAuth token lifetime before persistence

- [x] Enforce the session store's 1–31,536,000 second `expires_in` range in the OAuth callback.
- [x] Reject zero, negative, over-one-year, boolean and fractional token lifetimes as invalid provider data.
- [x] Add callback tests proving invalid lifetimes fail before session creation and are not mislabeled as storage outages.
- [x] Preserve session-store validation as defense in depth and keep refresh-token lifetime checks aligned.
- [x] Update README, Dashboard API documentation and Operations Runbook.
- [x] Final verification: GitHub Actions run #1725 passed all 7 jobs (container builds, PostgreSQL restore integration, security/quality, dashboard build and dependency audit, and Python 3.11/3.12/3.13 unit tests). Railway deployment `593bbefe-46f0-4f2c-affa-352d0cfb040b` reached `SUCCESS`; production service is live with no staged changes.

## Phase 15 — Production Readiness (Part 418): Validate OAuth refresh token lifetime before persistence

- [x] Enforce the same 1–31,536,000 second `expires_in` range in the refresh callback before returning credentials to the session store.
- [x] Reject zero, negative, over-one-year, boolean and fractional refresh lifetimes as invalid provider data.
- [x] Extend refresh integration coverage for an invalid lifetime and preserve the existing oversized-response regression.
- [x] Preserve atomic session credential replacement and session-store validation as defense in depth.
- [x] Update README, Dashboard API documentation and Operations Runbook.
- [x] Final verification: GitHub Actions run #1736 passed all 7 jobs (dashboard tests/build, dependency audit, Python 3.11/3.12/3.13 unit tests, PostgreSQL migration/restore integration, container builds and Nginx security-policy validation). Railway deployment `cff06ee0-c7ef-4186-bb7b-e2076e1158b5` reached `SUCCESS`; production Calypsa and Postgres services are online with zero warnings, zero critical issues and no pending work.

## Phase 15 — Production Readiness (Part 419): Revalidate dashboard session expiry around OAuth refresh

- [x] Re-check the absolute session expiry after acquiring the session-row lock so lock wait time cannot authorize an expired session.
- [x] Re-check expiry after the remote Discord refresh returns so slow provider calls cannot revive an expired session or persist rotated credentials.
- [x] Add deterministic clock regressions for expiry during row-lock wait and during the provider refresh callback.
- [x] Preserve atomic token rotation, stale-refresh-token reuse, bounded token lifetimes, session revocation and cleanup behavior.
- [x] Compatibility pass: prefix/slash command parity and bot lifecycle are unaffected; dashboard RBAC, permission checks and audit logging are unchanged; session API response shapes and cleanup scheduling remain compatible.
- [x] Update README, Dashboard API documentation and Operations Runbook.
- [x] Final verification: GitHub Actions run #1742 passed all 7 jobs (dashboard tests/build, dependency audit, Python 3.11/3.12/3.13 unit tests, PostgreSQL migration/restore integration, container builds and Nginx security-policy validation). Railway deployment `f4db69a6-ed4d-48d6-88b0-de1456bddb51` reached `SUCCESS`; production Calypsa and Postgres services are online with zero warnings, zero critical issues and no pending work.

## Phase 15 — Production Readiness (Part 420): Enforce actor hierarchy on quarantine release

- [x] Require a non-owner actor to outrank the configured quarantine role before releasing a quarantined member.
- [x] Preserve the guild-owner exception and independently retain the bot's own role-hierarchy check.
- [x] Add a regression test proving a lower-ranked actor cannot remove the quarantine role or commit a release record.
- [x] Preserve the existing `automod.manage` RBAC check and audit event creation on successful release.
- [x] Compatibility pass: prefix/slash command authorization remains aligned through the shared service guard; command names/help/usage and bot lifecycle are unchanged; audit logging and database schemas require no migration.
- [x] Update README, Dashboard API documentation and Operations Runbook.
- [x] Final verification: GitHub Actions run #1762 passed all 7 jobs; Railway deployment `c16fa270-7ef7-4099-8724-608a2143d71f` reached `SUCCESS`; production health reports 2 services, 0 issues, 0 failures and no pending work.

## Phase 15 — Production Readiness (Part 421): Bound security alert embeds

- [x] Bound security alert metadata by Discord's 25-field and 6,000-character embed limits.
- [x] Preserve core actor/target/channel fields, truncate metadata safely, and retain mention suppression.
- [x] Add regression coverage with oversized keys, values and more than 25 metadata entries.
- [x] Compatibility pass: incident persistence/history schema unchanged; alert worker and bot lifecycle interfaces unchanged; prefix/slash security command behavior and RBAC unchanged; audit/incident records remain complete in storage.
- [x] Update README and Operations Runbook.
- [x] Final verification: GitHub Actions run #1751 passed all 7 jobs (Python 3.11/3.12/3.13, dashboard build, security quality, PostgreSQL restore integration, and container builds); Railway deployment `5883eb77-8a13-4f66-b398-00b945d61d24` reached `SUCCESS`; production health reports 2 services, 0 issues, 0 failures and no pending work.

## Phase 15 — Production Readiness (Part 422): Reclaim expired security alert cooldowns

- [x] Store alert cooldown expirations and periodically prune expired per-guild/per-actor keys.
- [x] Preserve caller-specific cooldown duration semantics, including cooldowns longer than the default.
- [x] Reject negative cooldown configuration and add deterministic expiry/pruning regression tests.
- [x] Compatibility pass: anti-raid and anti-nuke call signatures and thresholds unchanged; process-local sliding event windows unchanged; security incident persistence, alert dispatch, command parity, RBAC and bot lifecycle unaffected.
- [x] Update README and Operations Runbook.
- [x] Final verification: GitHub Actions run #1754 passed all 7 jobs across Python 3.11/3.12/3.13, dashboard build, security quality, PostgreSQL restore integration and container builds; Railway deployment `89e55004-e280-404e-a5b3-8ce4c0c12f6c` reached `SUCCESS`; production health reports 2 services, 0 issues, 0 failures and no pending work.

## Phase 15 — Production Readiness (Part 423): Isolate malformed URL parsing failures

- [x] Catch `urlsplit` `ValueError` per URL candidate so malformed input cannot abort the full AutoMod message pass.
- [x] Continue scanning later candidates and preserve valid host extraction and domain matching.
- [x] Add regression coverage with a malformed IPv6-bracket candidate followed by a valid URL.
- [x] Compatibility pass: message-rate tracking, AutoMod policy/action enforcement, prefix/slash command parity, help text, RBAC, audit/incident logging, database schema and bot message lifecycle remain unchanged.
- [x] Update README and Operations Runbook.
- [x] Final verification: GitHub Actions run #1756 passed all 7 jobs; Railway deployment `79bec3d9-4c02-4a08-bd49-f39564abd7d7` reached `SUCCESS`; production health reports 2 services, 0 issues, 0 failures and no pending work.

## Phase 15 — Production Readiness (Part 424): Validate AutoMod settings at the service boundary

- [x] Enforce the same numeric ranges for prefix, slash and internal callers in `AutoModService.configure`.
- [x] Reject booleans masquerading as integers, non-integer values and non-boolean link/invite switches.
- [x] Validate before database access and add parameterized rejection plus boundary-acceptance tests.
- [x] Compatibility pass: prefix/slash command names, descriptions, usage and authorization remain aligned; shared `automod.manage` RBAC remains unchanged; AutoMod message inspection/enforcement, rate tracking, incidents, audit records and lifecycle hooks retain their interfaces.
- [x] Update README and Operations Runbook.
- [x] Final verification: GitHub Actions run #1762 passed all 7 jobs; Railway deployment `c16fa270-7ef7-4099-8724-608a2143d71f` reached `SUCCESS`; production health reports 2 services, 0 issues, 0 failures and no pending work.

## Phase 15 — Production Readiness (Part 425): Audit AutoMod configuration mutations

- [x] Record actor-attributed audit entries for enable/disable, threshold changes, rule additions/removals and punishment-action policy updates.
- [x] Commit each audit entry atomically with its configuration mutation; include rule IDs/types/values and changed settings.
- [x] Pass authenticated actor IDs through prefix and slash rule-removal paths.
- [x] Add regression tests for enable and rule-removal audit attribution.
- [x] Compatibility pass: prefix/slash commands retain shared `automod.manage` authorization and behavior; dynamic help/usage unchanged; AutoMod enforcement, incident history, rate tracking and bot lifecycle unchanged; no schema migration required.
- [x] Update README and Operations Runbook.
- [x] Final verification: GitHub Actions run #1769 passed all 7 jobs (security-quality, Python 3.11/3.12/3.13 unit tests, PostgreSQL restore integration, container builds and dashboard build); Railway deployment `f9ac7b0d-f6a9-4bfc-aa93-553954db0363` reached `SUCCESS`, with both production services online and zero issues/failures. A follow-up regression check in run #1770 caught an inaccurate allowlist-removal validation label; Part 431 corrected it and run #1771 passed all 7 jobs.

## Phase 15 — Production Readiness (Part 426): Harden AutoMod service mutation contracts

- [x] Reject non-boolean AutoMod enable/disable values before database access.
- [x] Reject empty settings updates and boolean/fractional/out-of-range timeout durations at the shared service boundary.
- [x] Add regression tests proving invalid mutation inputs do not read or write database state.
- [x] Compatibility pass: prefix/slash ranges and shared RBAC remain aligned; service-level audit events, rule management, message enforcement, incidents, rate tracking and bot lifecycle remain unchanged.
- [x] Update README and Operations Runbook.
- [x] Final verification: GitHub Actions run #1768 passed all 7 jobs; Railway deployment `cf701cf3-9c38-41af-9254-1463a6874352` reached `SUCCESS`; production health reports 2 services, 0 issues and 0 failures.

## Phase 15 — Production Readiness (Part 427): Bound security tracker key cardinality

- [x] Cap active anti-raid/anti-nuke event keys and alert cooldown keys with a configurable positive-integer capacity.
- [x] Use O(1) least-recently-used eviction for event keys and remove paired cooldown state when an event key is evicted.
- [x] Add regression coverage for eviction, paired-state cleanup and invalid capacity values.
- [x] Compatibility pass: raid/nuke key shapes, thresholds, sliding-window semantics, alert cooldown semantics for retained keys, incident persistence, RBAC, prefix/slash security commands and bot lifecycle remain unchanged.
- [x] Update README and Operations Runbook.
- [x] Final verification: GitHub Actions run #1768 passed all 7 jobs; Railway deployment `cf701cf3-9c38-41af-9254-1463a6874352` reached `SUCCESS`; production health reports 2 services, 0 issues and 0 failures.

## Phase 15 — Production Readiness (Part 428): Refresh cooldown LRU recency on re-arm

- [x] Move a cooldown key to the newest LRU position whenever its expired cooldown is re-armed.
- [x] Prevent a recently refreshed active cooldown from being evicted before an older untouched cooldown key.
- [x] Add deterministic regression coverage for refresh order and subsequent capacity eviction.
- [x] Compatibility pass: alert cooldown duration and threshold behavior unchanged; event-window LRU, alert delivery, incident persistence, RBAC and bot lifecycle unchanged.
- [x] Update Operations Runbook.
- [x] Final verification: GitHub Actions run #1765 passed all 7 jobs; Railway deployment `5286d9bc-8576-411d-8adb-47a7922ce560` reached `SUCCESS`; production health reports 2 services, 0 issues, 0 failures and no pending work.


## Phase 15 — Production Readiness (Part 429): Audit security configuration mutations

- [x] Record actor-attributed audit events for anti-raid, anti-nuke, alert-channel, honeypot and security allowlist changes.
- [x] Write audit rows in the same transaction as each security configuration mutation; audit actual allowlist removals only.
- [x] Pass the authenticated actor ID through the prefix allowlist-removal path.
- [x] Add regression coverage for actor attribution, event details and removal no-op behavior.
- [x] Compatibility pass: prefix security commands retain shared `security.manage` RBAC and usage; no slash security command surface exists to drift; incident history and alert delivery remain separate; model schema and lifecycle hooks are unchanged.
- [x] Update README and Operations Runbook.
- [x] Final verification: GitHub Actions run #1768 passed all 7 jobs; Railway deployment `cf701cf3-9c38-41af-9254-1463a6874352` reached `SUCCESS`; production health reports 2 services, 0 issues and 0 failures.


## Phase 15 — Production Readiness (Part 430): Validate Security configuration at the service boundary

- [x] Require positive integer guild, actor and member IDs; reject booleans and non-integers.
- [x] Require boolean enable flags and bounded integer raid/anti-nuke thresholds and windows.
- [x] Require positive integer channel IDs or `None` and string allowlist reasons within the existing 500-character limit.
- [x] Reject invalid input before database access; add parameterized regression tests.
- [x] Compatibility pass: prefix security commands continue to call the shared service with authenticated actors and existing `security.manage` RBAC; runtime slash security event handlers remain read/detection-only; command usage, audit event contracts, incident tracking, database schema and bot lifecycle remain unchanged.
- [x] Update README and Operations Runbook.
- [x] Final verification: GitHub Actions run #1771 passed all 7 jobs; Railway deployment `129c3cea-8d83-4919-ac53-82a23508dd61` reached `SUCCESS`; both production services are online with zero issues/failures.


## Phase 15 — Production Readiness (Part 431): Validate Security incident and lookup contracts

- [x] Validate guild/member IDs for settings and allowlist reads before database access.
- [x] Validate incident guild/actor/target/channel IDs, event type and metadata before persistence.
- [x] Reject boolean, fractional, non-integer and out-of-range incident-history limits before querying.
- [x] Correct allowlist removal to report invalid member IDs as `Member ID`, matching add/lookup validation.
- [x] Compatibility pass: existing bot event handlers and prefix commands continue using the shared SecurityService; actor attribution, audit transactions, incident alert delivery, RBAC, command usage, schema and lifecycle hooks remain unchanged.
- [x] Add regression tests for invalid read/write inputs and no-database-access guarantees.
- [x] Update README and Operations Runbook.
- [x] Final verification: GitHub Actions run #1771 passed all 7 jobs; Railway deployment `129c3cea-8d83-4919-ac53-82a23508dd61` reached `SUCCESS`; both production services were online with zero issues/failures.


## Phase 15 — Production Readiness (Part 432): Validate Security event tracker inputs

- [x] Validate tracker keys as non-empty hashable tuples before dictionary access.
- [x] Require positive non-boolean integer event thresholds/windows and non-negative integer cooldowns.
- [x] Reject boolean, non-numeric and non-finite injected clock values before tracker state changes.
- [x] Add regression coverage for invalid keys, thresholds, windows, cooldowns and clocks, including no-mutation guarantees and valid zero-cooldown behavior.
- [x] Compatibility pass: confirmed the existing raid detector supplies tuple keys and persisted integer thresholds/windows; alert cooldown callers retain their existing defaults; LRU eviction, paired cooldown cleanup, sliding-window semantics, bot event hooks, alert delivery, RBAC, audit history, command surfaces, schema and lifecycle remain unchanged.
- [x] Update README and Operations Runbook.
- [x] Final verification: GitHub Actions run #1775 passed all 7 jobs (Python 3.11/3.12/3.13, security-quality, PostgreSQL restore integration, container builds and dashboard build). Railway deployment `17444596-e702-44de-a904-7fab0e147512` reached `SUCCESS`; both production services are healthy with zero issues/failures.


## Phase 15 — Production Readiness (Part 433): Bound per-key Security event history

- [x] Bound each active event key to 100 timestamps, matching the maximum supported raid threshold.
- [x] Restrict tracker thresholds to 1–100 and windows to 1–120 seconds before state mutation.
- [x] Preserve sliding-window correctness by retaining the most recent 100 timestamps, sufficient for every supported threshold.
- [x] Add tests for maximum threshold/window boundaries and sustained bursts exceeding the per-key history cap.
- [x] Compatibility pass: verified persisted raid/anti-nuke setting ranges (raid threshold 2–100, anti-nuke threshold 2–20, both windows 3–120), existing bot callsites, cooldown LRU pairing/eviction, alert behavior, prefix/slash interfaces, RBAC, audit and incident contracts, database schema and lifecycle hooks.
- [x] Update README and Operations Runbook.
- [x] Final verification: GitHub Actions run #1775 passed all 7 jobs (Python 3.11/3.12/3.13, security-quality, PostgreSQL restore integration, container builds and dashboard build). Railway deployment `17444596-e702-44de-a904-7fab0e147512` reached `SUCCESS`; both production services are healthy with zero issues/failures.


Part 433 follow-up: CI #1773 exposed that the tracker integer validator still used its earlier minimum-only signature and one legacy test expected the old negative-cooldown wording. The service now enforces both threshold/window upper bounds and the test asserts the stable field label; all validation remains before tracker mutation.


## Phase 15 — Production Readiness (Part 434): Rate-limit honeypot incident floods

- [x] Keep deleting every non-allowlisted message in the configured honeypot channel.
- [x] Rate-limit persistent honeypot incident creation and Discord alert delivery to one per 60 seconds per guild/channel.
- [x] Use a channel-scoped key so multiple users cannot bypass the cooldown by rotating accounts; different guilds/channels remain independent.
- [x] Add regression coverage for shared channel cooldown, isolation across channels/guilds and cooldown expiry.
- [x] Compatibility pass: owner/allowlist bypass and delete-result handling remain unchanged; suppressed events still return as handled so messages do not enter command processing; the first event retains the existing incident details and alert path; no prefix/slash command, RBAC, audit configuration, database schema or lifecycle changes.
- [x] Update README and Operations Runbook.
- [x] Final verification: GitHub Actions run #1777 passed all 7 jobs; Railway deployment `f2e61107-c3ed-44d4-b92b-377cc4f75c31` reached `SUCCESS`; both production services remained healthy with zero issues/failures.


## Phase 15 — Production Readiness (Part 435): Retain Security incident history safely

- [x] Extend the existing hourly audit-retention worker to prune SecurityIncident rows older than 365 days.
- [x] Delete incidents in bounded batches ordered by creation time and ID, using row locks with skip-locked semantics.
- [x] Track last/total incident deletion counts without changing the worker's existing return contract or lifecycle.
- [x] Add SQLite regression tests for bounded multi-pass cleanup and preservation of incidents inside the retention period.
- [x] Compatibility pass: bot setup_hook/on_ready/close continue using the same worker/task; permission-gated incident history naturally returns retained rows; health snapshots/status summaries expose the new deletion counter; no command/RBAC, audit transaction, schema, migration, alert-delivery or scheduler changes.
- [x] Update README and Operations Runbook.
- [x] Final verification: GitHub Actions run #1780 passed all 7 jobs (Python 3.11/3.12/3.13, security-quality, PostgreSQL restore integration, container builds and dashboard build). Railway deployment `270d9c2b-f938-4b41-b9b6-0335ecb27002` reached `SUCCESS`; both production services are healthy with zero issues/failures.


Part 435 follow-up: after the retention tests passed in CI #1779, the cleanup docstring and existing health snapshot/status summary were aligned to expose the new cumulative security-incident deletion metric. The worker's original return tuple and lifecycle remain unchanged.


## Phase 15 — Production Readiness (Part 436): Fail closed on honeypot processing errors

- [x] Track when a non-owner message has been confirmed to target the configured honeypot channel.
- [x] If allowlist lookup or subsequent deletion/incident/alert processing fails, return handled so the message cannot continue into prefix-command dispatch.
- [x] Preserve explicit owner and allowlisted-member bypasses and existing per-channel incident cooldown behavior.
- [x] Add regression tests for allowlist-store and incident-store failures after honeypot channel matching.
- [x] Compatibility pass: on_message still skips AutoMod/AFK/command processing for handled messages; owner/allowlist semantics, deletion attempts, cooldown, incident details and alert delivery remain unchanged; no prefix/slash, RBAC, audit schema or lifecycle changes.
- [x] Update README and Operations Runbook.
- [x] Final verification: GitHub Actions run #1782 passed all 7 jobs; Railway deployment `5dddec61-26a0-487c-b129-3f1467ddd849` reached `SUCCESS`; both production services were healthy with zero issues/failures.


## Phase 15 — Production Readiness (Part 437): Verify honeypot flood control end to end

- [x] Add a bot-level regression test that invokes the real honeypot event handler for multiple users in the same guild/channel.
- [x] Verify every offending message is deleted and marked handled while only the first event persists an incident and sends an alert during the cooldown.
- [x] Compatibility pass: confirms the tracker cooldown is wired to the bot event path, not only tested in isolation; a separate on_message regression test verifies handled honeypot messages bypass AutoMod, AFK handling and prefix-command dispatch; owner/allowlist handling, incident persistence, alert delivery, RBAC, schema and lifecycle remain unchanged.
- [x] Keep README and Operations Runbook contracts aligned with the previously documented 60-second per-channel behavior.
- [x] Final verification: GitHub Actions run #1783 passed all 7 jobs; Railway deployment `6b55238f-9dc8-4c10-a627-5af0566fdf88` reached `SUCCESS`; both production services remained healthy with zero issues/failures.


## Phase 15 — Production Readiness (Part 438): Cover honeypot failure and bypass branches

- [x] Expand fail-closed regression coverage to allowlist-read, message-delete, incident-persistence and alert-delivery failures after channel matching.
- [x] Add explicit tests that guild-owner and allowlisted-member bypasses still return unhandled without deleting messages.
- [x] Compatibility pass: all post-match errors remain handled; successful allowlist bypass and owner bypass remain unaffected; per-channel cooldown, prefix command isolation, alert semantics, RBAC, schema and lifecycle are unchanged.
- [x] Keep the existing README and Operations Runbook fail-closed/bypass contracts unchanged.
- [x] Final verification: GitHub Actions run #1785 passed all 7 jobs (Python 3.11/3.12/3.13, security-quality, PostgreSQL restore integration, container builds and dashboard build). Railway deployment `f61004fb-0c96-455c-947f-d6b5d359bce3` reached `SUCCESS`; both production services remained healthy with zero issues/failures.


## Phase 15 — Production Readiness (Part 439): Alert on audit/security retention worker failure

- [x] Mark health degraded when the shared retention worker is stopped.
- [x] Mark health degraded while the worker retains a last-error timestamp; successful cleanup clears the warning.
- [x] Include the last retention error timestamp in the health summary alongside security-incident deletion counters.
- [x] Add regression tests for stopped-worker and failed-pass health states.
- [x] Compatibility pass: the existing worker lifecycle and metrics remain unchanged; no new tasks, environment variables, commands, RBAC permissions, schema changes or migrations; normal unconfigured/no-database states do not generate false retention warnings.
- [x] Update Operations Runbook.
- [x] Final verification: GitHub Actions run #1787 passed all 7 jobs (Python 3.11/3.12/3.13, security-quality, PostgreSQL restore integration, container builds and dashboard build). Railway deployment `ddcee0b4-a07c-4a1a-a201-c1a56c0971d9` reached `SUCCESS`; both production services are healthy with zero issues/failures.


## Phase 15 — Production Readiness (Part 440): Verify retention health recovery

- [x] Add a worker-level regression test proving a successful cleanup pass clears a previous retention error timestamp.
- [x] Verify the pass still invokes terminal-outbox, audit-history and security-incident pruning while retaining the existing return contract.
- [x] Compatibility pass: the health warning introduced in Part 439 clears naturally after a successful pass; no worker lifecycle, retry interval, metrics, schema, command or RBAC changes.
- [x] Keep Operations Runbook recovery guidance aligned with the tested behavior.
- [x] Final verification: GitHub Actions run #1789 passed all 7 jobs; Railway deployment `6a2d4cba-02fe-4f3e-a248-b978f0d295b7` reached `SUCCESS`; both production services were healthy with zero issues/failures.


## Phase 15 — Production Readiness (Part 441): Detect missing retention worker configuration

- [x] Mark health degraded when the database is connected but the audit/security retention worker is explicitly not configured.
- [x] Preserve non-warning behavior when retention is not configured because the database itself is unavailable/not configured.
- [x] Add regression coverage for the missing-worker state and health-summary output.
- [x] Compatibility pass: stopped-worker and last-error warnings remain intact; the existing worker lifecycle and retry behavior are unchanged; no command, RBAC, schema, migration or environment-variable changes.
- [x] Update Operations Runbook.
- [x] Final verification: GitHub Actions run #1791 passed all 7 jobs (Python 3.11/3.12/3.13, security-quality, PostgreSQL restore integration, container builds and dashboard build). Railway deployment `f6a08564-0e52-427c-8d09-115c6b983ecd` reached `SUCCESS`; both production services are healthy with zero issues/failures.


## Phase 15 — Production Readiness (Part 442): Bound terminal audit-outbox cleanup per pass

- [x] Change delivered/failed outbox pruning from an unbounded loop over all expired rows to one configured batch per status per cleanup pass.
- [x] Preserve deterministic timestamp/ID ordering, SKIP LOCKED, and the guard against deleting claimed rows.
- [x] Add a regression test proving large terminal backlogs drain incrementally across passes.
- [x] Compatibility pass: cleanup_once() return tuple, cumulative/last-pass counters, worker retry interval, audit-history pruning, security-incident retention, and lifecycle remain unchanged; both statuses retain independent per-pass batch budgets.
- [x] Update README and Operations Runbook to describe bounded incremental cleanup.
- [x] Final verification: GitHub Actions run #1793 passed all 7 jobs (Python 3.11/3.12/3.13, security-quality, PostgreSQL restore integration, container builds and dashboard build). Railway deployment `e88ec878-1f1f-474e-acdb-6caf50736827` reached `SUCCESS`; both production services remained healthy with zero issues/failures.


## Phase 15 — Production Readiness (Part 443): Detect stale audit-retention worker passes

- [x] Expose the configured retention interval and age of the last successful pass in the health snapshot.
- [x] Degrade health when a running worker has not completed a successful pass for more than twice its configured interval.
- [x] Avoid false positives before the first successful pass and handle malformed/naive timestamps safely.
- [x] Add tests for stale-pass detection, first-run behavior and interval-aware thresholds.
- [x] Compatibility pass: existing stopped/missing/last-error warnings remain; worker scheduling, retry interval, cleanup behavior, counters, commands, RBAC, schema and lifecycle are unchanged.
- [x] Update README and Operations Runbook.
- [x] Final verification: GitHub Actions run #1794 passed all 7 jobs (Python 3.11/3.12/3.13, security-quality, PostgreSQL restore integration, container builds and dashboard build). Railway deployment `dfa1732d-7d67-4146-a9bb-0396eff0c96a` reached `SUCCESS`; both production services remained healthy with zero issues/failures.


## Phase 15 — Production Readiness (Part 444): Verify retention-age telemetry from real worker snapshots

- [x] Add snapshot-level tests proving aware and naive UTC timestamps calculate a stale age and trigger the expected warning.
- [x] Verify malformed timestamps safely produce n/a without crashing health collection.
- [x] Verify the actual worker-configured interval is surfaced rather than relying on the default.
- [x] Compatibility pass: database-less test/local snapshots remain safe; worker state, retention lifecycle, retry behavior, alert transitions, command surfaces, RBAC and schema remain unchanged.
- [x] Final verification: GitHub Actions run #1795 passed all 7 jobs (Python 3.11/3.12/3.13, security-quality, PostgreSQL restore integration, container builds and dashboard build). Railway deployment `a5994fe2-11ae-42d7-9ae9-9e107b36f542` reached `SUCCESS`; both production services remained healthy with zero issues/failures.


## Maintenance follow-up — RBAC baseline and dependency consistency

- Existing system roles now receive missing baseline permissions during idempotent initialization; custom grants are preserved.
- Same-named non-system roles are deliberately not adopted or modified.
- Added regression coverage for backfill, preservation, non-system collision handling, and repeated initialization.
- Aligned the requirements.txt cryptography constraint with the canonical dependency declaration in pyproject.toml.
- Prefix/slash command surfaces and help text are unchanged; the change is confined to RBAC initialization and dependency metadata.
- CI must pass across the supported Python matrix, PostgreSQL migration/restore integration, security checks, dashboard checks, and container builds before release.


## Maintenance follow-up — voice runtime dependencies and dashboard service provisioning

- [x] Install the `discord.py[voice]` extra consistently in pyproject.toml and requirements.txt so supported voice transport dependencies are present in the worker image.
- [x] Document that package availability does not replace Discord voice permissions or network reachability requirements.
- [x] Deploy the separate Dashboard API using Dockerfile.api, a private Railway endpoint, shared Postgres and bot-token references, and a private session secret; API healthcheck `/health/ready` passes.
- [x] Deploy the dashboard frontend from /dashboard using its Nginx Dockerfile and private API upstream; expose it at `https://calypsa-dashboard-production.up.railway.app` after API health checks pass.
- [x] Configure API `DISCORD_CLIENT_SECRET` as a Railway reference to the existing Worker secret (`${{Calypsa.DISCORD_CLIENT_SECRET}}`); the secret value was not read or exposed.
- [x] Register `https://calypsa-dashboard-production.up.railway.app/auth/discord/callback` in the Discord Developer Portal (owner confirmed saved; the Redirects field displays the exact URI).
- [x] Verify `/health/auth-ready` returns HTTP 200 and complete an end-to-end Discord OAuth login and dashboard session; the signed-in dashboard now lists the user's manageable servers.
- [x] Compatibility/integration pass: preserve the existing single Discord worker and its pre-deploy migration command; keep dashboard API at one replica while its process-local OAuth limiter is used; do not expose API secrets or the API service publicly; verify frontend same-origin /auth, /api and /health proxying through the successful `/health/ready` check.


## Maintenance follow-up — Dashboard API Uvicorn entrypoint

- [x] Fix the standalone API entrypoint to pass an explicitly constructed ASGI application to Uvicorn; the module exports create_app() and does not define a module-level app.
- [x] Add a regression test asserting the entrypoint passes the created application instance, not an unresolved module import string.
- [x] Require the normal CI suite to validate the runtime image and all supported Python versions before deployment.
- [x] Compatibility pass: preserve API bind settings, FastAPI lifespan, database/session cleanup lifecycle, OAuth configuration, route behavior, and the existing single worker migration owner.
- [x] Redeploy API (`96fd74c5-a36b-413c-976e-268fe7df7771` SUCCESS; `/health/ready` returned 200), then redeploy dashboard frontend (`36e8bc56-6d34-4a9c-a33f-2857f151c38c` SUCCESS); Nginx `/health/ready` returned 200 and the API logs confirmed the same-origin proxy request.


## Discord voice dependency support

The worker installs Discord voice runtime dependencies explicitly rather than
using `discord.py[voice]`. The published voice extra currently constrains
PyNaCl below 1.6, which would select the older 1.5.0 line. Calypsa instead
requires `PyNaCl>=1.6.2,<1.7` (includes the libsodium update addressing
CVE-2025-69277) and `davey>=0.1.4,<0.2.0`, while retaining the existing
`discord.py` dependency. This keeps the required imports available without
allowing the voice extra to downgrade PyNaCl.

Voice support is dependency-enabled only after deployment; an actual Discord
voice join/playback test is still required before declaring end-to-end voice
support verified. Audio playback additionally requires an Opus-capable source
or a system Opus library and FFmpeg when using FFmpeg-backed audio sources.


## Discord voice support — runtime verification

- [x] Pin the DAVE-capable discord.py 2.7.1 line, patched PyNaCl 1.6.2 line, and newest davey 0.1.x line compatible with discord.py 2.7.1.
- [x] Add startup-only dependency/codec diagnostics without exposing secrets.
- [x] Add administrator-gated prefix and slash `voice-test` commands with RBAC permission, Connect/Speak checks, existing-session protection, generated Opus playback, and guaranteed disconnect cleanup.
- [x] Run `/voice-test` in a standard Discord voice channel and verify DAVE connection establishment, successful two-second Opus tone playback, and clean disconnect. Live production voice loopback passed on 2026-12-22; end-to-end voice transport and playback are verified.


## Phase 15 — Production Readiness (Part 445): Expose global scheduled-job queue health

- [x] Extend the staff health snapshot with aggregate due-queued, pending-approval, expired-running, failed, and delivery-unknown job counts across all guilds.
- [x] Report the age of the oldest overdue queued job and oldest pending approval without exposing job payloads, guild IDs, or user IDs.
- [x] Degrade health for overdue queued work (120 seconds), expired worker leases, and delivery-unknown outcomes; keep pending approvals informational.
- [x] Compatibility pass: preserve the existing per-guild `schedule health` command, dynamic help/usage, RBAC, approval and manual recovery flows, audit events, worker lifecycle/lease behavior, and 90-day bounded retention; no schema, migration, prefix/slash, or permission changes.
- [x] Update README and Operations Runbook with the global queue-health contract.
- [x] Verify Python 3.11/3.12/3.13, PostgreSQL restore integration, dashboard build, security/quality and both container builds: GitHub Actions run #1854 passed all 7/7 jobs. Production deployment succeeded for Worker (`6859dc5f-931e-42f1-9ab1-f8c7f58b25f3`), API (`2a3ff9f4-fd15-43f1-b1c2-74e0d2918f79`) and Dashboard (`424c6662-53a3-4cf4-b2ab-63a6a1bc8693`); Postgres remained online. Verified one running replica per service, bot connected to 2 guilds, scheduled job worker started, and no Railway warnings.


## Maintenance follow-up — current project status reconciliation (Part 446)

- [x] Reconcile the milestone summary with completed role-based mute implementation (Part 219), durable temporary-role expiry (Part 220), manual safety recovery (Part 222), and serialized assignment changes (Part 223).
- [x] Remove stale README and roadmap claims that the mute-role workflow and production migration verification are still outstanding.
- [x] Record the remaining multi-staff massban approval and broader channel-management integration-test gaps without implying they are implemented.
- [x] Record the owner-confirmed Discord OAuth callback registration, HTTP 200 auth readiness, successful end-to-end OAuth session, and verified manageable-server discovery.
- [x] Compatibility pass: no runtime code, command registration, prefix/slash parity, help, RBAC, audit, database schema, or worker lifecycle changed; verified the existing `/mute-role` group and `mute-role` prefix group remain registered, and all four production services remain healthy.
- [x] Validation: documentation-only diff; current baseline CI run #1859 passed all jobs. No new application build or migration is required for this documentation reconciliation.


## Phase 16 — Release verification (Part 447): channel-management service integration coverage

- [x] Exercise channel lock and unlock against a real SQLite-backed SQLAlchemy session while retaining Discord permission-overwrite objects at the service boundary.
- [x] Verify the exact original overwrite is restored, saved lock state is deleted only after a successful unlock, and both transitions create correlated audit events.
- [x] Verify Discord lock failure removes the provisional saved state without emitting a success audit event.
- [x] Verify Discord unlock failure preserves the saved state and prior lock audit so an operator can retry safely.
- [x] Verify channel lock requires both Discord channel permission and Calypsa RBAC authorization before mutating Discord or persistence.
- [x] Verify unlock-all retains saved lock state when the channel is absent from the guild cache.
- [x] Compatibility pass: no runtime behavior, prefix/slash command registrations, dynamic help, RBAC catalog, audit schema, migration, or worker lifecycle changed; existing command surfaces continue to call the same ChannelManagementService.
- [x] Final validation: GitHub Actions run #1866 passed all 7 jobs (Python 3.11/3.12/3.13, PostgreSQL restore integration, dashboard build, security/quality and container builds). Live Discord guild/channel integration testing remains separate and is not claimed by these service-level tests.


## Phase 16 — Release verification (Part 449): reconcile dashboard OAuth and guild discovery documentation

- [x] Close the stale OAuth checklist item using production evidence: `/health/auth-ready` returned HTTP 200, the user completed Discord OAuth sign-in, and the dashboard successfully displayed manageable servers after the permission-format fix.
- [x] Correct the Dashboard API and Operations Runbook descriptions of Discord guild permissions: prefer `permissions_new`; otherwise accept legacy `permissions` as a non-negative JSON integer or ASCII decimal string; recognize owners independently; retain strict uint64 and Manage Server/Administrator checks for non-owners.
- [x] Ensure the troubleshooting guidance no longer instructs operators to reject valid integer permission fields or repeat OAuth authorization without evidence.
- [x] Compatibility pass: documentation-only; no OAuth/session implementation, API response contract, prefix/slash parity, dynamic help, RBAC, audit, schema/migrations, or Worker lifecycle changes.
- [x] Production baseline at reconciliation: all four Railway services online with zero reported issues and zero recent failures; Part 448 documentation deployment completed successfully.


## Phase 16 — Release verification (Part 450): reconcile current milestone summaries

- [x] Update the README and roadmap opening summaries to reflect the production-verified Discord OAuth/session flow and working manageable-server discovery.
- [x] Keep the genuinely outstanding multi-staff massban approval and live Discord guild/channel integration work explicitly marked as planned rather than claiming completion.
- [x] Compatibility pass: documentation-only; no commands, dynamic help, RBAC, audit, API/session behavior, database schema/migrations, or Worker lifecycle changed.
- [x] Cross-check against the Part 449 production verification record and the user's confirmation that the server list is now correct.


## Phase 16 — Release verification (Part 451): unify strict massban member-ID validation

- [x] Add one shared parser for prefix and slash massban input: 1–5 unique positive ASCII decimal snowflakes within PostgreSQL signed BIGINT range.
- [x] Reject Unicode decimal lookalikes, signs, zero, non-canonical leading-zero forms, empty comma-separated entries, duplicates, excessive list sizes and out-of-range IDs before member lookup or moderation.
- [x] Preserve explicit confirmation, `moderation.massban` RBAC, Discord permission/hierarchy checks, exemptions, durable moderation cases and audit behavior.
- [x] Compatibility pass: both command surfaces use the same parser; dynamic help remains generated from registered command metadata; no permission catalog, audit schema, database schema/migration or Worker lifecycle changes.
- [x] Add parser boundary and malformed-input regression tests; update README and Operations Runbook.

- [x] Final verification: GitHub Actions run #1920 (`51088630576`) passed all 7/7 jobs on the final PR head. PR #63 merged as `1ac7bf6ae00815ac0a3312d5f499e4f770c5122d`; Railway Worker (`31c6fdf0-d29d-4c09-aa9f-6956d50e908c`), API (`cf71275b-6a4c-4d31-9576-2f2db0ce1605`) and Dashboard (`dc512953-0f04-4c6b-ae57-579f41260b68`) deployments reached `SUCCESS`; Postgres remained online. Final environment health reported all four services online with one running replica each and zero warnings, critical issues or recent failures.


## Phase 16 — Release verification (Part 452): durable multi-staff massban approval

- [x] Add a guild-scoped durable approval request with bounded target list, reason, 24-hour expiry, reviewer metadata, execution state and per-target results.
- [x] Require a different staff member to review; serialize approval and execution claims with row locks and single-use state transitions.
- [x] Add dedicated `moderation.massban.approve` and opt-in `moderation.massban.bypass_approval` permissions; grant review to built-in Moderator but do not grant direct-bypass to Moderator; Admin wildcard and guild-owner RBAC bypass include it.
- [x] Route prefix and slash massban through durable approval by default; holders of `moderation.massban.bypass_approval` plus `moderation.massban` can execute directly through ModerationService, with a dedicated bypass audit event.
- [x] Add prefix/slash pending-request listing, private request inspection, requester cancellation and approve/reject commands; execute as the reviewer through the existing ModerationService so Discord permissions, Calypsa RBAC, role hierarchy, exemptions, cases and audit remain enforced.
- [x] Fail closed on interrupted execution: persist `started` and terminal state per target, allow the approving reviewer to resume only an approved-but-unclaimed request, and never automatically replay a batch left in `executing`; require manual reconciliation against Discord and moderation cases.
- [x] Add service tests for guild scoping, requester self-review prevention, expiry, rejection, single-use review/claim, per-target result recording and cancellation; add model, RBAC and command-registration tests.
- [x] Compatibility pass: prefix/slash massban and review commands are both registered; dynamic help derives from command metadata; the existing `moderation.massban` and `moderation.ban` checks remain; audit events and moderation cases are preserved; no scheduler or unrelated worker lifecycle changes.
- [x] Verify all CI jobs, PostgreSQL migration/restore integration and production deployment (GitHub Actions run #2196 passed all 7 jobs; Part 465 production deployment completed on all three app services). Non-production Discord massban end-to-end checks remain in the release checklist.



## Phase 16 — Release verification (Part 464): strict massban approval service input contracts

- [x] Validate guild, requester, reviewer and target IDs as positive PostgreSQL BIGINT values before database access.
- [x] Validate request and case IDs against PostgreSQL INTEGER bounds; reject booleans and other integer lookalikes.
- [x] Require strict boolean approval decisions, integer list limits, bounded string notes/results and timezone-aware injected timestamps.
- [x] Add regression coverage across every shared MassbanApprovalService entry point, proving malformed inputs fail before any session/database method is reached.
- [x] Compatibility pass: valid approval/rejection, reviewer-only execution claims, per-target state persistence, audit attribution, timeout/unknown handling, prefix/slash command registration, dynamic help, RBAC grants, schema and worker lifecycle remain unchanged.
- [x] No migration or new permission is required.


## Phase 16 — Release verification (Part 465): concurrent massban capacity enforcement

- [x] Serialize pending-request capacity checks with a PostgreSQL transaction-scoped advisory lock keyed by guild.
- [x] Keep both the 50-per-guild and 5-per-requester limits inside the same serialized critical section; release the lock automatically at transaction end.
- [x] Preserve SQLite unit-test behavior and all existing approval/review/execution state transitions.
- [x] Add PostgreSQL concurrency integration tests that race request creation beyond each limit and assert the persisted pending count never exceeds the configured cap.
- [x] Add the PostgreSQL concurrency suite to the dedicated PostgreSQL CI job.
- [x] Reconcile release documentation with the deployed four-service Railway topology; retain live Discord massban e2e checks as pending and test-guild-only.

## Phase 16 — Release verification (Part 466): enforce requester/reviewer separation at the command boundary

- [x] Add a command-level regression test in which the massban requester also has `moderation.massban.approve`, `moderation.ban`, and Discord Ban Members permission.
- [x] Prove that the requester cannot approve their own pending request, the request remains pending, no approval audit is written, and the approved-execution path is never called.
- [x] Preserve the existing independent-review rule and the same-reviewer-only resume path for requests already approved by a different staff member.

## Phase 16 — Release verification (Part 467): fail closed on malformed persisted massban results

- [x] Validate persisted target ID lists and per-target JSON rows before recording outcomes or completing an execution.
- [x] Reject non-list rows, non-object entries, duplicate target rows, targets outside the request, invalid statuses, malformed case numbers, and oversized/non-string result messages without advancing the request.
- [x] Keep incomplete, malformed, or ambiguous execution records in the `executing` manual-review state; do not replay or silently repair a possibly executed ban.
- [x] Add regression coverage for corrupted result payloads at both result-recording and completion boundaries; no database migration or permission change is required.

## Phase 16 — Release verification (Part 468): validate persisted massban content before staff review

- [x] Revalidate stored target IDs as 1–5 unique positive PostgreSQL BIGINT values before approving or rejecting a pending request.
- [x] Revalidate the persisted reason as non-empty, trimmed text within the existing 1,000-character contract.
- [x] Leave malformed pending requests untouched and emit no approval/rejection audit event; valid request creation and review behavior remain unchanged.
- [x] Add parameterized regression coverage for malformed JSON target lists, duplicate/boolean/out-of-range IDs, and invalid reasons.

## Phase 16 — Release verification (Part 469): revalidate massban content at the execution-claim boundary

- [x] Repeat the persisted target-list and reason validation immediately before changing an approved request to `executing`.
- [x] Keep malformed records in `approved` for operator inspection; do not create an execution-start audit event or invoke moderation.
- [x] Add regression coverage proving corrupted stored content cannot cross the single-use execution claim even when the record was previously approved.
- [x] No schema, migration, command, permission or worker-lifecycle changes.

## Phase 16 — Release verification (Part 470): require a durable send boundary before message completion

- [x] Require every `send_message` job to have a persisted delivery-start marker and a valid positive PostgreSQL BIGINT Discord message ID before it can transition to `succeeded`.
- [x] Reject boolean, zero, negative and out-of-range message IDs without completing the job.
- [x] Keep non-message handler return values separate from Discord message metadata in the worker finalization path.
- [x] Add service and worker regressions for pre-send completion attempts, invalid IDs and custom handler results.

## Phase 16 — Release verification (Part 471): restrict delivery-unknown to ambiguous started Discord sends

- [x] Allow `delivery_unknown` only for a running `send_message` job that has crossed the persisted delivery-start boundary.
- [x] Reject attempts to label other job types or not-yet-started messages as delivery-unknown.
- [x] Preserve the existing lease requirement, explicit manual resolution, duplicate-risk confirmation and automatic lease-expiry handling.
- [x] Add regression coverage for message and non-message jobs before and after the external side-effect marker.

## Phase 16 — Release verification (Part 472): enforce strict scheduled-job enqueue contracts

- [x] Validate guild/creator snowflakes, job-type ASCII syntax, creator identity, attempt bounds, idempotency keys and strict approval booleans before persistence.
- [x] Require a timezone-aware scheduled timestamp and reject JSON non-finite numeric values instead of serializing non-standard NaN/Infinity tokens.
- [x] Preserve the existing payload-size bound, supported job types, retry policy and database transaction ownership.
- [x] Add parameterized pre-database regression coverage for malformed enqueue inputs.

## Phase 16 — Release verification (Part 473): validate scheduled-job claim options

- [x] Reject boolean/non-integer claim limits and lease durations instead of treating booleans as integers.
- [x] Require an explicitly supplied claim clock to be a timezone-aware datetime.
- [x] Preserve the existing valid ranges, UTC normalization and lease/claim semantics.
- [x] Add parameterized tests proving invalid claim options fail before database access.

## Phase 16 — Release verification (Part 474): validate scheduled-job lease identities and clocks

- [x] Require lease operations to receive positive PostgreSQL INTEGER job IDs and canonical 64-character lowercase hexadecimal lease tokens.
- [x] Reject malformed or missing lease tokens and naive/non-datetime injected clocks before database access.
- [x] Preserve generated `secrets.token_hex(32)` lease format, lease-expiry comparisons and stale-token behavior.
- [x] Add parameterized pre-database coverage across start, unknown, complete and fail transitions.

## Phase 16 — Release verification (Part 475): validate scheduler review and manual recovery requests

- [x] Validate guild/job/actor identities as positive PostgreSQL-range integers before database access.
- [x] Require a strict boolean decision for pending-job review and a strict boolean manage override for cancellation.
- [x] Reject non-string review/retry/resolution notes and non-string/unhashable action or confirmation values with stable service errors.
- [x] Require timezone-aware retry and delivery-resolution timestamps.
- [x] Add parameterized no-database regression tests across review, retry, resolve and cancellation entry points.

## Phase 16 — Release verification (Part 476): validate scheduler list, lookup and health query inputs

- [x] Validate guild IDs, creator filters and job IDs against their PostgreSQL column ranges before querying.
- [x] Reject boolean/non-integer pagination limits and require timezone-aware injected health snapshot clocks.
- [x] Preserve guild-scoped list/get queries and aggregate health response shapes.
- [x] Add parameterized tests proving malformed query inputs fail before database access.

## Phase 16 — Release verification (Part 477): enforce strict scheduled-job retention bounds

- [x] Reject boolean/non-integer cleanup batch sizes and retention periods.
- [x] Require timezone-aware injected cleanup clocks before calculating the retention cutoff.
- [x] Preserve the existing terminal-state allowlist, deterministic ordering, bounded batch deletion and retained audit history.
- [x] Add pre-database regression coverage for malformed cleanup options.

## Phase 16 — Release verification (Part 478): reject non-integer channel operation amounts

- [x] Require purge amount and slowmode seconds to be true integers rather than accepting booleans or fractional values.
- [x] Preserve the existing 1–100 purge and 0–21,600-second slowmode bounds.
- [x] Add pre-database regression tests for boolean and fractional inputs; no command or permission changes.

## Phase 16 — Release verification (Part 479): fail closed on malformed saved channel overwrites

- [x] Validate the saved overwrite is exactly an object containing integer `allow` and `deny` permission bitfields before attempting a Discord restore.
- [x] Reject booleans, negative values, values above unsigned 64-bit range, missing/extra fields and non-object JSON.
- [x] Preserve the corrupt saved record and do not call Discord or emit a successful unlock audit when the record is malformed.
- [x] Add parameterized regression coverage; no migration is required.

## Phase 16 — Release verification (Part 480): serialize channel lock and unlock transitions

- [x] Add a PostgreSQL transaction-scoped advisory lock keyed by guild and channel for both lock and unlock state transitions.
- [x] Retain row-level locking when loading a saved unlock record; keep SQLite behavior unchanged.
- [x] Prevent two staff commands from applying the same channel overwrite twice or racing the saved lock state.
- [x] Add PostgreSQL-backed concurrent lock/unlock integration coverage and run it in the dedicated database CI job.

## Phase 16 — Release verification (Part 481): prove concurrent channel transitions are single-use

- [x] Race two lock attempts for one channel and assert exactly one persisted lock and one Discord overwrite call.
- [x] Race two unlock attempts and assert exactly one saved overwrite restoration and one unlock audit.
- [x] Confirm the original permission overwrite is restored exactly; no schema migration or additional permission is required.

## Phase 16 — Release verification (Part 482): bound expired massban approval backlog processing

- [x] Limit each pending-list expiry sweep to 100 expired requests.
- [x] Process expired requests in deterministic expiry-time/ID order while retaining PostgreSQL `SKIP LOCKED` concurrency behavior.
- [x] Keep expired rows excluded from capacity counts and pending results; repeated staff list calls continue draining old backlog.
- [x] Add a regression with 105 expired records proving bounded first-pass work and complete second-pass drainage with one expiry audit per row.

## Phase 16 — Release verification (Part 483): enforce request expiry during requester cancellation

- [x] Evaluate the original 24-hour expiry deadline while holding the pending-request row lock.
- [x] Convert an overdue cancellation attempt to the audited `expired` terminal state instead of incorrectly reporting it as requester-cancelled.
- [x] Preserve the existing requester-only cancellation rule for unexpired pending requests.
- [x] Add regression coverage for the expiry/cancel race, including exact audit attribution and terminal state.

## Phase 16 — Release verification (Part 484): enforce an allowlisted schema for persisted massban result rows

- [x] Require each per-target result JSON row to contain `target_id` and `status`, with only the known optional `case_number` and `message` fields.
- [x] Reject unexpected persisted keys so staff inspection cannot surface unknown internal metadata or secret-bearing fields.
- [x] Preserve existing status, target identity, case-number and message validation.
- [x] Add pure regression coverage for missing required keys and unrecognized extra fields; no schema migration is required.

## Phase 16 — Release verification (Part 485): enforce status-specific massban result fields

- [x] Require `started` rows to contain only the target ID and status; they cannot carry a message or case number before the moderation action.
- [x] Permit case numbers only on `completed` results; failed/skipped/unknown rows cannot masquerade as completed moderation cases.
- [x] Preserve bounded result messages for terminal outcomes and the existing allowlisted JSON keys.
- [x] Add pure parameterized regression coverage for incompatible status/field combinations.

## Phase 16 — Release verification (Part 486): prevent ambiguous scheduled sends from becoming retryable failures

- [x] Serialize scheduled-job completion and failure transitions with row-level locks.
- [x] Reject generic failure/requeue for a send_message job after its durable delivery-start marker; ambiguous sends must transition to delivery_unknown.
- [x] Preserve normal bounded failure/retry behavior for non-message jobs and pre-send failures.
- [x] Add a worker-service regression proving an already-started message becomes delivery_unknown after lease expiry, not requeued.
- [x] Add PostgreSQL integration coverage racing completion against failure and proving only one terminal transition can win.

## Phase 16 — Release verification (Part 487): preserve channel recovery state after ambiguous Discord responses

- [x] Distinguish definite Discord 4xx rejections from ambiguous 408/5xx or unclassified HTTP outcomes for channel lock/unlock.
- [x] On an ambiguous lock result, retain the original overwrite snapshot and emit a dedicated channel_lock_outcome_unknown audit event.
- [x] On an ambiguous unlock result, retain the saved restore state and emit channel_unlock_outcome_unknown; do not claim a confirmed rejection.
- [x] Keep definite client-side lock rejections eligible for cleanup; add regression coverage for 403 vs 408/500 outcomes.

## Phase 16 — Release verification (Part 488): harden quarantine service input and guild boundaries

- [x] Require account-age thresholds to be true integers within 1–365 days.
- [x] Validate guild/member/actor/role IDs as positive Discord snowflakes before database access.
- [x] Require timezone-aware Discord member creation timestamps at the quarantine event boundary.
- [x] Reject actor/target guild mismatches in configure/release before RBAC or persistence operations.
- [x] Add pre-database regression coverage for invalid IDs, threshold types, naive timestamps and cross-guild objects.

## Phase 16 — Release verification (Part 489): make account-age quarantine assignment and release recoverable

- [x] Persist a pending quarantine record and start audit before calling Discord to assign the quarantine role.
- [x] Distinguish definite role-assignment rejection from ambiguous timeout/5xx outcomes; ambiguous cases retain an unknown recovery record and audit.
- [x] Allow staff release to resolve active, pending or unknown quarantine records, including a no-op removal when Discord never applied the role.
- [x] Preserve unknown recovery state when a role-removal outcome is ambiguous; never mark the record released without a confirmed result.
- [x] Add SQLite-backed regressions for ambiguous assignment, pending/unknown release and ambiguous removal.

## Phase 16 — Release verification (Part 490): serialize concurrent account-age quarantine joins

- [x] Serialize member quarantine creation using a PostgreSQL transaction-scoped advisory lock keyed by guild and member.
- [x] Refuse to repeat a role assignment while an existing record is active, pending or unknown; allow a later retry only after a definite failed state.
- [x] Retain row-level locking on the member's quarantine record and keep SQLite behavior unchanged.
- [x] Add PostgreSQL integration coverage proving two simultaneous join events produce one role assignment and one start/success audit pair.
- [x] Correct the existing hierarchy regression fixture to include its real actor/target guild membership, now required by the stricter service boundary.

## Phase 16 — Release verification (Part 491): enforce quarantine-disable RBAC at the service boundary

- [x] Require the quarantine disable service to receive guild/member objects so it can verify same-guild identity and recognize the guild owner.
- [x] Enforce `automod.manage` inside the service before loading or mutating settings, rather than relying only on the prefix command.
- [x] Preserve the owner bypass and remove the duplicate command-layer permission query.
- [x] Add regressions for unauthorized rejection before DB access, owner bypass, and cross-guild actor rejection.

## Phase 16 — Release verification (Part 492): validate persisted quarantine settings and recovery records

- [x] Require stored account-age settings to have a strict boolean enabled flag, integer threshold in 1–365 days, and positive configured role snowflake before member screening.
- [x] Reject malformed stored record states rather than reassigning a role from an unknown state.
- [x] Validate the saved quarantine role ID and record status before any Discord lookup or release action.
- [x] Add regressions for corrupt settings, corrupt role IDs and unexpected stored record states; no schema migration is required.


### Phase 16 — Release verification (Part 537): validate backup service inputs before database access

The shared BackupService now validates guild and actor IDs as positive
PostgreSQL BIGINT values, backup/restore identifiers as canonical UUIDs, and
restore tokens as bounded ASCII URL-safe strings before database access.
Backup listing, restore authorization lifetime and cleanup bounds reject
booleans and other non-integer lookalikes. Cleanup clocks must be timezone
aware. Malformed non-object backup payloads return a controlled integrity
failure instead of raising an attribute error. Prefix and slash backup commands
continue to share the same service; no schema, permission or command change
is introduced.


### Phase 16 — Release verification (Part 538): preserve channel and massban recovery boundaries

Channel purge now translates Discord HTTP failures into the existing
ChannelManagementError contract and cannot emit a success audit for a rejected
Discord operation. The channel-lock insert also rolls back and returns the
normal already-locked service error when the database uniqueness constraint
wins a concurrent race, before changing Discord permissions. Regression tests
cover purge/slowmode audit outcomes, cross-guild rejection for channel actions,
unlock-all state retention, duplicate lock claims, and the existing approved
massban retry rule that only the original reviewer may claim execution.
Prefix/slash command syntax and permissions remain unchanged; no migration or
dependency change is introduced.


## Historical roadmap reconciliation — previously completed Parts 493–536

The following entries were already present in the production source branch but
were not yet summarized in this roadmap. They are recorded here to keep the
implementation history aligned with the current code.

### Parts 493–498 — quarantine release and warning-policy safety
- Part 493: serialize quarantine release with an in-flight role assignment.
- Part 494: serialize concurrent automatic warning escalations.
- Part 495: prevent automatic replay after an ambiguous warning-escalation outcome.
- Part 496: audit explicit warning-escalation rejection outcomes.
- Part 497: cover duplicate quarantine joins after the in-flight role operation.
- Part 498: enforce authorization and audit warning-policy configuration changes.

### Parts 499–510 — warning policy, structure recovery and AutoMod
- Part 499: serialize concurrent warning-policy configuration.
- Part 500: retain the locked recovery state after an ambiguous structure-recovery attempt.
- Part 501: preserve ambiguous AutoMod timeout outcomes rather than treating them as definite failures.
- Part 502: validate persisted AutoMod timeout policy before execution.
- Parts 503–505: add AutoMod member/recovery-state, warning-policy authorization/audit, and structure-recovery timestamp regression coverage.
- Part 506: serialize warning escalation with concurrent policy changes.
- Part 507: serialize concurrent AutoMod configuration writes.
- Parts 508–510: complete recovery/warning-policy invalid-input coverage, validate structure-recovery service inputs and audit state, and validate saved structure snapshots before Discord restore.

### Parts 511–518 — recovery preflight, quarantine and backup concurrency
- Parts 511–514: complete strict recovery fixtures, serialize quarantine policy changes with join screening, support bounded full-channel recovery warning sets, and align recovery/quarantine checks with row-locked settings reads.
- Part 515 (recovery): validate guild and limit inputs in recovery-service listing.
- Part 516 (recovery): validate recovery preflight and reconciliation inputs.
- Part 517 (RBAC): make all catalog permissions discoverable through bounded Discord autocomplete search.
- Part 518 (recovery): complete strict structure-recovery preflight imports.
- Part 515 (backup): serialize guild backup creation and retention.
- Part 516 (backup): reject malformed stored backup payloads safely.
- Part 517 (backup): add the PostgreSQL lock-expression helper import.
- Part 518 (backup): validate backup unique-key values before set comparisons.

### Parts 519–536 — RBAC and service-level concurrency/input contracts
- Part 519: validate permission-catalog pagination and permission-key sequences.
- Part 520: serialize concurrent RBAC role-permission updates.
- Part 521: serialize concurrent managed-role creation.
- Part 522: serialize concurrent guild security configuration and allowlist writes.
- Part 523: serialize role-lifecycle configuration and validate expiry cursors.
- Parts 524 and 529: repair RBAC/ticket test-session and fixture helpers, including SQLite expiry normalization.
- Part 525: serialize ticket-settings updates and open-ticket creation.
- Part 526: serialize moderation-blacklist updates and validate its service inputs.
- Part 527: validate giveaway state and serialize duplicate registrations.
- Part 528: validate ticket-lifecycle identities and reconcile concurrent settings updates.
- Part 530: validate role-lifecycle identifiers and expiry actions.
- Part 531: verify atomic ticket-settings replacement outcomes.
- Part 532: repair PostgreSQL role-lifecycle lock helpers.
- Part 533: classify ambiguous AutoMod message-deletion outcomes.
- Part 534: attach role-lifecycle validators to the service boundary.
- Part 535: serialize giveaway draw and reroll against concurrent entrant changes.
- Part 536: preserve AutoMod delete diagnostics and normalize its SQLite expiry fixture.

Historical note: Parts 515–518 were used in two overlapping change streams
(recovery/RBAC and backup hardening). Both sets of changes are present in the
current branch; the duplicate historical labels are retained here rather than
silently renumbering already-published commits.


### Phase 16 — Release verification (Part 539): revalidate Discord massban permissions at execution

Both massban execution paths now re-check that the acting reviewer/requester
and Calypsa still hold Discord Ban Members permission in the target server at
the shared execution boundary. Direct bypass requests fail before writing the
bypass audit event when permissions are missing or the actor belongs to a
different guild. Approved requests retain their approved, unclaimed state if
the bot's Discord permission was removed after review; the one-shot execution
claim is not consumed. Prefix and slash command preflight checks remain in
place, with no permission-catalog, migration or command syntax change.


### Phase 16 — Release verification (Part 540): validate direct massban batches before audit

The direct massban execution service now validates the full target collection
before writing the bypass audit: it must contain 1–5 unique positive Discord
member IDs, and each target must belong to the requested guild. The reason
must be a non-empty string of at most 1,000 characters. Invalid batches and
reasons are rejected without creating a bypass audit row or starting any
moderation action. This closes the gap between command parsing and the shared
service boundary; no command syntax, permission key, schema or migration is
changed.


### Phase 16 — Release verification (Part 541): revalidate massban RBAC at execution

- Re-check the direct-execution actor's `moderation.ban` permission at the shared service boundary before writing the approval-bypass audit event.
- Re-check the approved executor's `moderation.massban.approve` and `moderation.ban` permissions immediately before consuming the one-shot execution claim.
- Keep expired approvals terminal even when the executor's permissions have been removed; an unexpired request remains approved and unclaimed when RBAC no longer allows execution.
- Preserve guild-owner semantics, Discord Ban Members checks, existing command preflight, prefix/slash parity, and per-target recovery behavior.
- Add regressions proving missing direct-ban permission creates no bypass audit and missing approved-execution permission does not consume the request.


### Phase 16 — Release verification (Part 542): enforce RBAC for massban requests and reviews

- Enforce `moderation.massban` inside the shared request-creation service before a pending request or audit record is written.
- Enforce `moderation.massban.approve` inside the shared review service before either approval or rejection is persisted.
- Additionally require `moderation.ban` when the review decision is approval, so an approver cannot create an executable request without current ban authorization.
- Validate that the guild, actor and explicit requester/reviewer IDs describe the same server and identity.
- Preserve guild-owner permission semantics, existing command preflight, self-approval rejection, expiry handling, audit events and prefix/slash shared-service behavior.
- Add regressions for unauthorized request creation/review and guild-owner authorization.


### Phase 16 — Release verification (Part 543): bind massban cancellation to the Discord actor

- Require the shared cancellation service to receive the Discord guild and actor, and verify guild membership plus actor/requester identity before querying or changing a request.
- Keep requester ownership, pending-only cancellation, expiry-first transition and audit semantics unchanged.
- Retain a clearly private unchecked state-transition helper for internal tests/fixtures; command entry points must use the authorized public method.
- Update both prefix and slash command call sites and add regressions proving cross-guild and spoofed requester identities cannot cancel a request.
- No schema, permission catalog, dependency or command syntax changes.


### Phase 16 — Release verification (Part 544): authorize massban request reads

- Require moderation.massban.approve at the shared pending-list boundary before listing or processing expiry transitions.
- Restrict request inspection to the original requester or an actor with current reviewer permission; validate actor/guild identity before returning request data.
- Update prefix and slash call sites to pass Discord actor and guild context.
- Preserve guild-scoped lookup, requester self-inspection, bounded expiry processing and existing reviewer recovery behavior.
- Add regression coverage for unauthorized staff reads and requester-owned inspection; no schema, dependency, permission catalog or command syntax changes.


### Phase 16 — Release verification (Part 545): validate massban list inputs before authorization lookup

- Validate the guild ID and bounded list limit at the public pending-list service boundary before invoking RBAC or any database lookup.
- Preserve service-level reviewer authorization, expiry processing, bounded results and command behavior.
- Add a regression proving malformed list limits fail before RBAC lookup.
- No schema, dependency, permission catalog or command syntax changes.


### Phase 16 — Release verification (Part 546): enforce permissions at the massban execution-claim boundary

- Replace caller-supplied permission booleans on the public execution-claim method with Discord guild/actor context.
- Validate actor membership, guild identity and request ID before permission lookup.
- Re-check Calypsa reviewer/ban RBAC and Discord Ban Members for both reviewer and bot immediately before consuming the one-shot claim.
- Keep the raw state transition in a private helper for trusted internal tests; update the execution orchestrator to use the authorized service method.
- Add regressions for denied RBAC leaving approvals unclaimed, cross-guild actor rejection, and invalid request IDs failing before RBAC.
- Preserve expiry-first behavior, reviewer-bound recovery, per-target manual recovery and audit events; no schema, migration, dependency, permission-catalog or command syntax changes.


### Phase 16 — Release verification (Part 547): bind massban result persistence to the reviewer actor

- Require Discord guild and reviewer context for public per-target result writes and terminal completion.
- Validate actor guild membership, guild ID and reviewer identity before any database lookup or state mutation.
- Keep the low-level result/completion transitions private for trusted internal fixtures; update the execution orchestrator to pass its validated guild/reviewer context.
- Add regressions for cross-guild actor and reviewer-ID spoofing.
- Preserve result persistence after Discord moderation calls, one-shot reviewer binding, ambiguous outcome handling and manual recovery; no schema, migration, permission catalog or command syntax changes.


### Phase 16 — Release verification (Part 548): validate direct massban context before permission checks

- Validate guild and actor snowflakes and actor guild membership at the direct massban service boundary.
- Validate target batch and reason before inspecting Discord permissions, querying RBAC/DB, persisting the bypass audit, or invoking moderation.
- Add regressions proving malformed IDs, cross-guild actors, empty/foreign target sets and blank reasons fail before permission or database access.
- Preserve the existing 1–5 unique target rule, ban permission checks, bypass audit and per-target outcome handling; no schema, migration, dependency, permission catalog or command syntax changes.


### Phase 16 — Release verification (Part 549): acknowledge database-bound slash commands early

- Defer the initial Discord interaction before database-backed RBAC checks in lockdown, status and voice-test commands.
- Defer massban before RBAC lookups and remote member fetches; send permission errors and the confirmation view through the deferred follow-up.
- Preserve preflight validation, ephemeral visibility, command permissions, massban confirmation controls and moderation behavior.
- Add a regression guard that checks each affected command acknowledges before opening its database session.
- No schema, migration, permission catalog, dependency or prefix-command behavior changes.


### Phase 16 — Release verification (Part 550): make AutoMod authorization self-acknowledging

- Harden the shared AutoMod authorization helper so it defers an interaction before its database-backed RBAC lookup when the caller has not already acknowledged it.
- Preserve already-deferred callers without attempting a second initial response.
- Keep denial responses ephemeral and retain the existing automod.manage policy and shared authorization boundary.
- Extend the interaction-order regression test to cover this helper as well as the Part 549 commands.
- No schema, migration, permission catalog, dependency, command syntax or prefix behavior changes.


### Phase 16 — Release verification (Part 551): enforce early acknowledgement across registered slash commands

- Add a registry-driven regression that traverses top-level application commands and nested command groups.
- For every registered callback that directly opens a database session, require an initial interaction defer before that access.
- Keep the focused Part 549/550 tests and include the global guard so future database-backed commands cannot silently reintroduce late acknowledgements.
- Synchronize the README release status, operations runbook and release checklist.
- No runtime behavior, schema, migration, permission, dependency or prefix-command changes.


### Phase 16 — Release verification (Part 552): make massban confirmation one-shot

- Add an in-memory atomic processing claim to the moderator-bound massban confirmation view.
- Reject repeated confirmation clicks while request submission or direct execution is in flight.
- Serialize confirmation against cancellation so a racing cancel cannot falsely report success after execution has begun, and a racing confirm cannot proceed after cancellation claims the view.
- Add asynchronous regressions for duplicate staff-approval submission, duplicate direct-bypass execution, and confirm/cancel races while persistence or execution is paused.
- Preserve requester identity binding, approval/bypass checks, durable request creation and execution audit behavior; no database schema, migration, permission catalog, dependency or command syntax changes.



### Phase 16 — Release verification (Part 553): make expired massban confirmations visibly expire

- Retain the ephemeral confirmation message returned by Discord and edit it when its 60-second view expires.
- Disable both confirmation controls and state clearly that no bans were executed after an untouched view expires.
- Do not expire or edit a view while its one-shot processing claim is already active; long-running request submission/direct execution can finish normally.
- Add regressions for expiry rendering, disabled controls, active-operation protection and retention of the sent message handle.
- No schema, migration, permission catalog, dependency or command syntax changes.


### Phase 16 — Release verification (Part 554): align lockdown command descriptions and documentation

- Correct the slash `/panic` description to state that it immediately invokes the same guarded full-server lockdown as `/lockdown`.
- Clarify that both slash commands run after Discord Manage Channels and Calypsa RBAC checks, without an additional button confirmation.
- Historical Part 554 prefix syntax was `;lockdown full` / `;lockdown CONFIRM` and `;panic CONFIRM`. This was superseded by Part 595 and Part 597: current prefix syntax is `;lockdown full`, `;lockdown slow [seconds|disable]`, `;lockdown disable`, and argument-free `;panic`; the retired confirmation forms are rejected. Prefix massban remains explicitly confirmation-gated.
- Add a regression that command descriptions and the panic callback match the established immediate slash behavior, preserving the existing no-confirmation UI test.
- No channel mutation policy, permission rules, schema, migration, dependency or command syntax changes.


### Phase 16 — Release verification (Part 556): serialize scheduled-job cancellation against worker claims

- Lock the guild-scoped scheduled-job row while verifying ownership and pending state before cancellation.
- Prevent the scheduler worker's `FOR UPDATE SKIP LOCKED` claim from crossing the cancellation read/update boundary.
- Preserve creator/manager authorization, queued/pending-approval eligibility and the existing cancellation audit event.
- Add unit coverage for rejecting cancellation after a worker has claimed a job, plus a PostgreSQL regression that pauses between the cancellation read and update while a worker attempts to claim.
- No command syntax, RBAC catalog, schema, migration, dependency or lifecycle changes.



### Phase 16 — Release verification (Part 557): enforce global lockdown permission for server-wide slowmode

- Require `channels.lockdown` before prefix `;lockdown slow [seconds|disable]` enumerates or changes any server text channel.
- Preserve the shared per-channel authorization for `channels.slowmode` and Discord Manage Channels on every channel update.
- Keep ordinary `;slowmode <seconds>` channel-scoped with its existing `channels.slowmode` grant; do not expand built-in Moderator permissions.
- Add a regression that denies the global command before it reaches the channel sweep, and verify dynamic prefix help describes both required permissions.
- Correct README restoration wording: `;lockdown slow disable` only disables text-channel slowmode; `;lockdown disable` restores saved channel permission overwrites.
- No schema, migration, catalog, command syntax, or lifecycle changes.



### Phase 16 — Release verification (Part 558): audit scheduler retries and failure transitions

- Record a durable audit event when a handler failure schedules a bounded retry or moves the job to terminal failure.
- Record successful recovery of an expired worker lease as a new attempt.
- Replace the bulk terminal lease-expiry update with row-locked, skip-locked transitions so each exhausted job gets exactly one audit event alongside the failed state.
- Keep raw exception text out of audit details; retain the existing scrubbed job diagnostic.
- Add SQLite unit regressions for retry/failure/recovery events and PostgreSQL concurrency coverage for one-time attempt-exhaustion auditing.
- No schema, migration, permission, command syntax, or lifecycle changes.



### Phase 16 — Release verification (Part 559): race-safe community settings and AFK writes

- Replace select-then-insert community destination setup with PostgreSQL/SQLite upserts that update only explicitly supplied fields.
- Prevent concurrent first-time AFK creation from violating the guild/member unique constraint by using a conflict-safe upsert.
- Make AFK clearing a single idempotent DELETE and validate caller IDs/reason types before persistence.
- Add SQLite unit coverage for independent patch semantics, AFK update/clear behavior and malformed inputs.
- Add PostgreSQL concurrency coverage for simultaneous first-time updates to distinct community destinations and AFK state.
- Add the PostgreSQL concurrency suite to the main integration workflow.
- Preserve prefix/slash command syntax and current RBAC requirements; no permission catalog, schema, migration, or new lifecycle task.


### Phase 16 — Release verification (Part 560): multi-worker giveaway announcement claims

- Persist a ten-minute claim lease and unique worker token for each pending giveaway announcement.
- Atomically claim only unannounced giveaways whose prior claim is absent or expired; exclude active claims from due-page scans.
- Fence announcement completion and claim release by the active token so a stale worker cannot finalize or clear a replacement worker's lease.
- Recover abandoned claims automatically after lease expiry and preserve the existing original-message edit, winner notification, and retry marker behavior.
- Add PostgreSQL concurrency coverage for exclusive claims, lease recovery, stale-token rejection, and successful completion.
- Preserve giveaway command syntax, permissions, message IDs, and existing reroll behavior; add only nullable persistence fields and an index.


### Phase 16 — Release verification (Part 561): renewable giveaway worker leases

- Renew the active giveaway announcement lease during long-running reaction imports and before Discord side effects.
- Only the current claim token may extend the lease; replacement/stale workers stop before further announcement operations.
- Add PostgreSQL concurrency coverage for successful lease renewal and stale-token rejection.
- Preserve the 10-minute crash-recovery lease window, database schema, command syntax, and RBAC behavior.


### Phase 16 — Release verification (Part 562): community persistence input boundaries

- Validate positive BIGINT/INTEGER IDs before community database reads or writes.
- Validate poll questions/options/durations, suggestion content, report reasons, review statuses, destination clear flags, and AFK lookup member lists at the shared service boundary.
- Lock suggestion rows during staff review updates so concurrent reviews serialize consistently.
- Add focused unit tests for malformed inputs and SQLite persistence/lookup behavior.
- Preserve existing prefix command syntax, community permissions, message formats, and schema; no migration is required.


### Phase 16 — Release verification (Part 563): accurate audit outbox pending counts

- Flush the audit outbox row's processing transition and attempt record before querying the remaining pending count.
- Prevent a claimed row from being counted as pending when the shared SQLAlchemy session factory has autoflush disabled.
- Add a regression using an autoflush-disabled worker with two records; one claim must leave exactly one pending record in the metric.
- Preserve delivery order, lease recovery, attempt fencing, retries, audit events, and schema; no migration is required.


### Phase 16 — Release verification (Part 564): validate giveaway lookup identifiers

- Validate guild and giveaway IDs at the shared giveaway lookup boundary before database access.
- Reject booleans, non-integers, zero/negative values, BIGINT overflow and giveaway IDs outside the SQL INTEGER range.
- Add a regression proving malformed identifiers are rejected before the database query.
- Preserve guild scoping, row locking, command syntax, permissions and existing data; no migration is required.


### Phase 16 — Release verification (Part 565): refresh locked community workflow reads

- Refresh identity-map objects on row-locked giveaway and open-ticket lookups.
- Prevent long-lived SQLAlchemy sessions from returning stale values after another transaction commits updates.
- Add a regression that loads both rows, updates them from a second session, and verifies the locked lookups return refreshed values.
- Preserve guild scoping, open-ticket filtering, workflow state transitions, command syntax, permissions and schema; no migration is required.



### Phase 16 — Release verification (Part 566): enforce the complete RBAC gate for direct massban bypass

- Revalidate `moderation.massban`, `moderation.massban.bypass_approval`, and `moderation.ban` inside the shared direct-execution service before recording the bypass audit or performing any ban.
- Retain early prefix/slash checks and confirmation-time revalidation; the shared service remains the final authority if another entry point calls it.
- Add parameterized regressions proving omission of any one of the three grants rejects before the bypass audit.
- Preserve two-person approval, Discord permission checks, target validation, audit and moderation-case semantics; no schema, migration, dependency or command-syntax changes.


### Phase 16 — Release verification (Part 567): bounded test execution and CI hang diagnostics

- Add the development-only `pytest-timeout` plugin and set a conservative 180-second timeout per test, including fixture setup and teardown.
- Use concise `-q -ra --tb=short --durations=20` output in unit and PostgreSQL jobs; timeout reports still identify the failed node and print a stack dump without the full-suite `-vv` log volume.
- Make a genuinely stuck test fail with a stack dump instead of consuming the full runner window without identifying the active case.
- Keep the plugin out of production dependencies; no runtime behavior, application config, schema, migration, command, RBAC or Railway variable changes.


### Phase 16 — Release verification (Part 568): preserve independent massban review

- Exercise the public reviewer service with a requester who is also the Discord guild owner; owner-level RBAC must not override the independent-reviewer identity rule.
- Assert self-review leaves the request pending, reviewer ID unset, and no approval audit event written.
- Verify a persisted/legacy approved row with matching requester and reviewer IDs cannot claim execution.
- Preserve the current two-person approval and explicit direct-bypass permissions; no runtime logic, schema, migration, dependency or command-syntax changes.


### Phase 16 — Release verification (Part 569): freeze direct massban targets before authorization awaits

- Snapshot the caller-provided mutable target list synchronously before any awaited permission or database operation.
- Validate the snapshot and use it for all later moderation calls; audit target IDs and actual ban targets must remain identical under concurrent caller mutation.
- Add a regression that mutates the original list during the async RBAC gate and asserts only the audited snapshot is executed.
- Preserve the direct-bypass permission contract, target validation, audit semantics, per-target outcomes, commands, and schema; no migration is required.


### Phase 16 — Release verification (Part 570): correct target-snapshot validation scope

- Keep the shared direct-massban input validator independent of executor-local state; it iterates the validated sequence passed to it.
- Make the direct executor use its frozen target snapshot both for validation and for all later moderation calls.
- Run the Part 569 input-mutation regression through the complete validator, RBAC gate, audit write and moderation loop.
- Preserve target uniqueness/guild checks, authorization, audit content and result semantics; no schema or migration change.


### Phase 16 — Release verification (Part 571): explicit direct-bypass grant regression

- Add a real RBAC-backed regression for a non-owner member assigned all three required direct-massban permissions.
- Verify the direct service executes the target without creating a pending approval request.
- Verify the bypass audit event records the actor and exact target batch.
- Preserve the separate two-person approval invariant: a requester cannot review their own pending request.
- Confirm both prefix and slash massban handlers still route a bypass-authorized actor to the direct path; no schema migration is required.


### Phase 16 — Release verification (Part 572): remove duplicate prefix bypass lookup

- Keep the early `moderation.massban` check before Discord member resolution.
- Remove the unused early `moderation.massban.bypass_approval` query; its result was overwritten later.
- Preserve the post-resolution recheck of both permissions immediately before route selection.
- Confirm direct execution, approval submission, slash command behavior, audit records and the Part 571 explicit-grant regression remain unchanged.
- No schema migration is required.


### Phase 16 — Release verification (Part 573): report known direct-bypass denials

- Catch `MassbanApprovalError` separately from unexpected failures in the slash confirmation view and prefix command.
- Return the concrete permission/validation reason to the command user.
- Keep unexpected exceptions logged with the generic failure response.
- Test both prefix and slash behavior with a simulated expected RBAC/Discord denial.
- Verify direct bypass still audits successful execution and the approval workflow is unaffected.
- No schema migration is required.


### Phase 16 — Release verification (Part 574): prevent stale CI backlog and bound jobs

- Add a concurrency group keyed by workflow and Git ref, cancelling superseded runs when a newer commit/PR update arrives.
- Bound unit-test matrix jobs to 45 minutes and PostgreSQL integration to 30 minutes.
- Bound security-quality to 15 minutes, dashboard build to 20 minutes, and container builds to 20 minutes.
- Keep the 180-second per-test pytest timeout; job caps are an additional whole-job safety net, not a replacement.
- Verify the newest branch run executes while older same-ref runs are cancelled, and ensure each job has an explicit timeout.
- No application behavior, production dependencies, schema, migrations, command, RBAC or Railway config changes.


### Phase 16 — Release verification (Part 575): exercise the prefix direct-bypass route

- Add a command-level regression using a non-owner actor with explicit Massban bypass authorization.
- Verify the prefix handler rechecks `moderation.massban` and `moderation.massban.bypass_approval` after member resolution and invokes the direct executor.
- Verify the command does not fall through to create a two-person approval request.
- Synchronize the README current-status marker to Part 575.
- Preserve the slash confirmation path, explicit audit, independent approval invariant and service-boundary validation; no schema migration is required.


### Phase 16 — Release verification (Part 576): preflight the direct-ban grant

- Require `moderation.ban` as well as `moderation.massban` and `moderation.massban.bypass_approval` only when choosing the direct path.
- Recheck all three permissions when a slash confirmation is submitted; fail before any bypass audit or ban if one is missing.
- Keep normal request creation available to `moderation.massban` requesters who do not have `moderation.ban`; the independent reviewer retains the ban-permission requirement.
- Add prefix and slash-confirmation regression tests for a missing/revoked `moderation.ban` grant.
- Preserve the shared service-level revalidation and audit semantics; no migration is required.


### Phase 16 — Release verification (Part 577): align direct-bypass route regression with the full grant contract

- Update the positive prefix route regression to expect `moderation.massban`, `moderation.massban.bypass_approval`, and `moderation.ban`.
- Keep the negative preflight regression proving a missing ban grant stops the direct route.
- Verify request-only users still reach the two-person workflow without needing the ban grant.
- Synchronize README status to Part 577; no schema or migration change.


### Phase 16 — Release verification (Part 578): preserve request-only Massban permissions

- Add a command-level regression for a requester who has `moderation.massban` but no `moderation.massban.bypass_approval`.
- Verify the handler submits the durable two-person request and does not call the direct executor.
- Verify it does not require the requester's `moderation.ban` grant; the independent reviewer remains responsible for approving with `moderation.ban`.
- Preserve direct-bypass three-grant checks and requester/reviewer identity isolation.
- Synchronize README status to Part 578; no schema migration is required.


### Phase 16 — Release verification (Part 579): reduce CI test-log volume

- Replace `pytest -vv` with `pytest -q -ra --tb=short --durations=20` in the Python unit-test and every PostgreSQL integration command.
- Preserve the 180-second per-test `pytest-timeout` ceiling and its stack dump for a genuinely stalled test.
- Keep failed-node summaries and the 20 slowest tests visible without printing every test's full verbose detail.
- Investigate previous Python jobs whose GitHub log retrieval exceeded the 64 MB response limit (reported log size approximately 908 MB); do not assume the underlying test assertions failed solely from an oversized log.
- No production dependencies, runtime code, schema or migration changes.


### Phase 16 — Release verification (Part 580): reconcile timeout documentation with bounded CI output

- Replace the remaining Part 567 reference to verbose node-by-node output.
- Align roadmap instructions with `-q -ra --tb=short --durations=20`.
- Preserve the 180-second test timeout, failed-node report and timeout stack dump.
- Confirm the runbook/checklist no longer prescribe `pytest -vv`.


### Phase 16 — Release verification (Part 581): batch Massban command RBAC reads

- Replace sequential `RBACService.check` calls in Prefix Massban, Slash Massban and the slash confirmation view with one `check_many` call per decision point.
- Preserve confirmation-time revalidation of all three direct-path grants.
- Verify a user without bypass can still submit a two-person approval request even when `moderation.ban` is denied; that decision is not required on the requester path.
- Keep the service-level `check_many` authorization as the final execution boundary.
- Update command tests to assert the complete checked permission set and both direct/request-only paths.
- No schema, migration or production dependency changes.


### Phase 16 — Release verification (Part 582): cover Slash Massban route selection

- Add slash command callback tests proving the three-key RBAC batch determines the confirmation view's bypass flag.
- Verify a request-only user without `moderation.ban` still receives the independent-approval route.
- Verify bypass without `moderation.ban` is denied before Discord member resolution.
- Preserve Prefix parity, confirmation-time revalidation, service-level checks and audit behavior.
- Synchronize README status to Part 582; no schema migration is required.


### Phase 16 — Release verification (Part 583): exercise guild-owner direct Massban authorization

- Strengthen the end-to-end direct-bypass service regression with a guild owner whose Discord Ban Members flag is false, while Calypsa itself retains the required bot permission.
- Verify the owner policy grants the three RBAC permissions and Discord's implicit owner authority is honored by the shared executor.
- Keep the independent self-approval prohibition intact; owner privilege must not turn a pending request into a self-reviewed request.
- No runtime, schema, migration, dependency or command syntax change.


## Phase 16 release-verification continuation — Parts 584–587

### Part 584 — Discord Linked Roles foundation
Added the separate confidential `role_connections.write` authorization-code
flow, a short-lived signed state cookie, bounded Discord API responses,
server-side metadata registration and account-age metadata. The normal
dashboard PKCE sign-in flow remains independent.

### Part 585 — Linked Roles callback and integration hardening
Integrated the routes into the API request middleware, callback rate limiting,
response headers and cookie-clearing behavior. Metadata registration and
role-connection update are covered by mocked Discord API tests.

### Part 586 — Linked Roles metadata module
Moved snowflake-derived account-age validation and string-valued metadata
serialization into a focused module with unit coverage.

### Part 587 — OAuth issuer validation and operator setup
Require Discord's `iss=https://discord.com` callback parameter before token
exchange, reject malformed authorization codes, and validate callback issuer
uniqueness/size in middleware. Updated the environment template, API guide,
dashboard deployment guide, runbook, checklist and main README. Server admins
can define Linked Role criteria using the published `account_age_days`
integer-greater-than-or-equal metadata value.


### Phase 16 — Release verification (Part 588): Linked Roles cancellation, replay and registration regressions

Added end-to-end API regressions for provider-denied consent, callback replay
after state-cookie deletion, duplicate issuer parameters, one-time metadata
schema registration and deriving the Linked Roles callback from the existing
Dashboard OAuth origin. These complement the Part 587 issuer/code validation
tests and preserve the separate dashboard PKCE cookies and callback.


### Part 589 — prevent OAuth query secrets from entering reverse-proxy access logs

The Dashboard Nginx access-log format records only the client address, request
method, normalized path, HTTP protocol, status and response byte count. It
deliberately excludes the raw request line, query string and Referer header so
Discord authorization codes, OAuth state values and issuer parameters are not
copied into Railway access logs. The container-build job validates the rendered
Nginx configuration and guards against reintroducing query-bearing log fields.


### Part 590 — repair Nginx privacy-check shell quoting

The Part 589 container validation runs inside a single-quoted remote shell
script. Its new grep assertions now use double-quoted patterns and escaped
Nginx variables, preventing premature shell termination while preserving
literal checks for the query-free access-log format.


### Part 591 — verify lockdown permission maps across Discord channel families

Added parameterized lock regressions for text, announcement-compatible text,
forum, media (when supported by the installed Discord library), stage, voice
and category channels, plus the conservative fallback path for other guild
channel classes. Each test verifies the expected deny set, preserves unrelated
overwrites, and confirms the original permission pair and audit event are saved.


### Part 592 — close embedded-chat and Stage video lockdown gaps

Discord Voice and Stage channels include embedded text chat, and Stage
channels support video and screen sharing. The previous channel-family lock
set denied voice participation in those channels but did not disable all
embedded text-chat permissions; Stage locks also left video/streaming
available. The service now shares explicit text-chat and voice permission
sets across Voice, Stage and Category overwrites. Channel-family tests require
every named permission to exist and be denied rather than silently skipping
unavailable names.


### Part 593 — preserve channel overwrite absence and category sync

A channel with no explicit @everyone overwrite is not equivalent to a channel
with an explicit all-neutral overwrite. Lock snapshots now retain a presence
marker alongside the allow/deny bitfields. When the original overwrite was
absent, unlock calls Discord with overwrite=None to remove the generated
override and restore category inheritance/sync. Existing pre-Part-593 rows
lacking the marker retain the old explicit-overwrite restore behavior, and
malformed marker types fail closed. No database migration is needed because
the snapshot is stored in the existing JSON column.

### Part 594 — restore permission-catalog parity

Added `;permission-catalog [page]` to the prefix command surface as the
counterpart to `/permission-catalog page:`. Both routes use the centralized
20-per-page formatter and expose the complete 40-key RBAC catalog, while role
permission autocomplete remains within Discord's 25-choice response cap.

### Part 595 — remove the last legacy lockdown confirmation path

The unused Discord confirmation view and the old prefix `panic <confirmation>`
argument were removed. Prefix `panic` is now argument-free and executes the
same immediate full-server lockdown as slash `/panic`; `lockdown confirm`
is no longer accepted. This keeps the command surface aligned with the
immediate-lockdown behavior requested for the current moderation flow.

### Part 596 — remove duplicate permission-catalog command registration

The permission catalog already had a richer prefix implementation earlier in the
Cog (including aliases `permissioncatalog` and `perm-catalog`). A later
duplicate definition caused Ruff F811 and could also register the same command
twice. The duplicate block was removed; the earlier implementation remains the
single source for prefix catalog pagination.

### Part 597 — bring slash lockdown into full prefix parity

The slash `/lockdown` command now accepts `mode=full|slow|disable` and an
optional slowmode duration, while keeping the zero-argument invocation as the
same immediate full lockdown. Global slowmode and disable use the same
permission gates and per-channel service checks as the prefix flow; no
confirmation UI or legacy `confirm` mode is exposed.


### Part 598 — close the category-inheritance regression-test gap

Updated the Part 591 channel-family snapshot assertion to account for the
Part 593 `present` marker. Added a complementary case for an explicitly
present but neutral @everyone overwrite, proving unlock restores an explicit
neutral overwrite rather than removing it and accidentally inheriting the
category. Together, the absent and explicit-neutral cases cover both sides of
the Discord category-sync boundary.


### Part 599 — categorize the permission catalog in dynamic help

The permission-catalog command was already registered on both command surfaces,
but its root was not assigned to the Role & Permission Management category.
Dynamic prefix and slash help now group it with `role` and `permissions`,
and regression tests verify both renderers expose it in that category.


### Part 600 — assert the actual slash lockdown option contract

Extended the parity regression beyond function signatures: it now verifies the
published `mode` choices are exactly `full`, `slow`, and `disable`, that
`full` is the default, and that the optional slowmode duration is bounded
from 0 through 21,600 seconds. This catches a mismatch between the Python
annotation and the choices/limits Discord receives.


### Part 601 — align slash lockdown with channel-scoped Discord permissions

Removed the extra guild-wide `manage_channels` precondition from slash
`/lockdown`. It incorrectly rejected moderators who have channel-specific
Manage Channels access even though the shared service authorizes the actor and
bot separately in each target channel. Full lockdown, global slowmode and
unlock now use the same per-channel Discord permission checks as the prefix
commands, while preserving the Calypsa RBAC gates.


### Part 602 — remove the remaining guild-wide gate from /unlock-all

The standalone slash `/unlock-all` command had retained a guild-wide
Manage Channels precheck even though its shared service already validates the
actor and bot per channel. Removed that inconsistent gate so channel-scoped
moderators can restore locks on the channels they manage, with Calypsa
`channels.lockdown` still required for the bulk operation.


### Part 603 — snapshot massban approval targets before awaited checks

The public request path previously held a caller-owned mutable target list
across its awaited RBAC check, then validated and stored it after the await.
The internal creation path also reused that list across awaited capacity-lock
and database-count operations. Both entry points now copy the list before
their first await and validate/store only that snapshot. Regression tests
mutate the original list during both awaits and prove the durable request
retains the original validated target IDs.


### Part 604 — correct the Part 603 snapshot implementation

The first Part 603 patch contained two incorrect local substitutions in the
internal request-creation method. Corrected the snapshot source to the
method's `target_user_ids` argument and restored the ORM field name
`target_user_ids` in the insert. The persisted payload is now the copied,
validated snapshot at both entry points.


### Part 605 — audit non-HTTP lockdown transport failures as ambiguous

The lock/unlock service previously retained recovery state for ambiguous
Discord HTTP responses but allowed non-HTTP transport/runtime exceptions to
escape without an audit event. Those failures can occur after Discord has
received the request. Both transitions now fail closed: the saved state is
preserved, an `*_outcome_unknown` audit event records the exception type
(without exception text), and the caller receives a recovery-oriented error.


### Part 606 — make lockdown modes explicit in generated help

Updated the prefix command docstring and slash command description to state
the accepted `full`, `slow`, and `disable` modes, the optional seconds
argument, required slowmode permission and the removal of confirmation prompts.
Added help-rendering regressions for both prefix and slash documentation.


### Part 607 — align prefix lockdown mode naming and operator documentation

Renamed the shared prefix lockdown helper argument from `confirmation` to
`mode`, matching the public `full`, `slow` and `disable` interface. Added a
signature regression so a confirmation-token parameter cannot accidentally
return. Updated the README, operations runbook and release checklist to remove
retired `CONFIRM` lockdown/panic examples and describe argument-free `;panic`.
The separate confirmation-gated massban workflow is unchanged. No migration,
permission, dependency or Dashboard API change is required.


### Part 608 — isolate Extended Management state by selected server

Extended Management now binds its loaded capabilities and records to the selected
Discord server. Switching servers clears the previous server's settings, role
catalogue, channels, records, form drafts, recovery preview and one-time recovery
token before loading the new server. Each refresh has a monotonic request version;
late reads and mutation completions from a previous server cannot overwrite the
currently selected server's state or status messages. A dedicated Dashboard test
holds the old server's role response, switches servers, and proves the late
response cannot replace the new server's role state.


### Part 609 — correct the Dashboard feature map and operation boundaries

Updated the Dashboard feature map to match the routes and controls already
available in Extended Management: community staff operations, autorole and
temporary roles, role panels, structure recovery, quarantine, audit notification
operations, moderation policy/blacklist, security allowlist, voice diagnostics,
job queue and moderation statistics. Moved only genuinely bot-only workflows to
the remaining-boundaries section and documented the RBAC permission required by
each web operation. This is a documentation correction; it does not imply that
member-facing Discord commands or immediate moderation/channel actions have
become web controls.


### Part 610 — retry transient Dashboard reads without replaying mutations

The Extended Management request helper now retries a bounded number of
transient GET/HEAD failures (502/503/504 and browser network TypeErrors) with
short backoff. It does not retry responses carrying Retry-After, preserving the
server's rate-limit instruction. POST/PUT/DELETE operations are never retried,
so an ambiguous mutation cannot be duplicated by the client. Dashboard tests
cover one successful read after a transient 502 and assert that a failed role
mutation is sent exactly once.


### Part 611 — correct permission catalog page navigation

Both `/permission-catalog` and the prefix `permission-catalog` now show a
forward hint only when another page exists. On the final page they show a
working previous-page hint instead of pointing back to the current page; a
single-page catalog reports that it is at the end. Shared formatting logic
keeps both command surfaces consistent and has direct boundary tests.


### Part 612 — validate RBAC grants against the canonical catalog

Role-permission mutations now accept only one of the 40 registered Calypsa
permission keys. The built-in global `*` wildcard remains seeded on the Admin
system role but cannot be newly assigned to arbitrary roles. Unknown, retired
or non-assignable keys are rejected before a database lookup, so misspellings
such as `moderation.case` cannot become new grants. Prefix, slash and Dashboard role-permission mutation paths
share the same RBAC service boundary; catalog/autocomplete coverage and
permission checks remain unchanged. Existing legacy rows are not deleted
automatically; administrators can revoke them deliberately, and those
explicit revocations continue to be audited.


### Part 613 — explain the role permission picker count

The Dashboard role editor now shows how many registered permission keys remain
available for each role and explicitly explains that existing grants are
omitted from the add-permission picker. It points operators to the complete
paginated permission catalog and explains Discord's 25-choice autocomplete
limit and the need to search by namespace or text. A UI regression verifies
the available count decreases after a permission is granted.


### Part 614 — initialize new servers from the Dashboard

A guild without a GuildSettings row previously showed "Not initialized" and
"Awaiting setup" but had no Dashboard action, because the enable/disable button
was hidden while the saved state was null. The settings API supports creating
that row and writes an audit event with the previous value set to null. The
Dashboard now shows an explicit "Initialize Calypsa" action for users with
security.manage; it creates the settings row with is_enabled=true, then
transitions the overview to Initialized/Enabled. Existing enable/disable
behavior and RBAC checks are unchanged. UI and API tests cover initialization,
state refresh and the audit record.


### Part 615 — retain actionable Python CI failure reports

The Python 3.11/3.12/3.13 unit-test job now writes a JUnit XML report and
publishes a bounded GitHub Actions job summary containing each failed test
node and its failure detail. The XML file is uploaded for seven days even
when the test command fails, so an oversized workflow log is no longer the
only way to identify a regression. Quiet pytest output, short tracebacks,
slowest-test timing, per-test timeout behavior and the separate PostgreSQL,
Dashboard, security and container checks remain in place. This adds
diagnostics only; it does not change the exit code or bypass a failed test.


### Part 616 — avoid duplicate CI matrices for pull-request branches

The workflow now runs push validation on `main` and the production/base
branch `feat/core-foundation`; feature and fix branches are validated through
their pull-request event. This removes duplicate Python, PostgreSQL, Dashboard,
security and container jobs for the same pull-request commit while retaining
full validation on production/base pushes and every PR update. Existing
concurrency cancellation still removes superseded runs.


### Part 617 — revalidate self-service role permissions at interaction time

A published self-service role can become privileged later if a server
administrator edits its Discord permissions. The bot now checks the live
permission bits on every reaction, button and dropdown selection before
adding a role, using the same shared policy as Dashboard configuration.
A newly elevated role cannot be self-assigned, while members retain the
ability to remove a role they already hold. The legacy single-reaction
Dashboard route now performs the same current channel, bot hierarchy and
privilege validation as role-panel creation. Tests cover every blocked
permission bit, invalid permission values and both bot handler paths;
RBAC and audit behavior remain unchanged.

### Part 618 — validate reaction-role panel options before publishing

The Extended Management role-panel form now validates all options before sending
the creation request. Every option must have a non-empty label and a distinct
assignable role. Reaction panels require a non-empty, unique emoji for each
option; duplicate Unicode presentations and different custom-emoji mentions
that reference the same Discord emoji ID are treated as duplicates. Button and
dropdown panel emojis remain optional. The UI reports the offending option and
does not submit invalid forms. The shared validation helper and Dashboard
integration tests cover duplicate roles, duplicate emojis, empty rows, the
25-option limit, and optional button/dropdown emojis. The API remains the
authoritative validation boundary; no API contract, database migration,
permission, dependency or Railway variable changes are required.

### Part 619 — restore release-history numbering and checklist formatting

The release documentation had labeled the retained Python CI failure-report
work as Part 618, while the Dashboard role-panel validation was also recorded
as Part 618. Restored the CI diagnostics to Part 615 and placed the Dashboard
validation after Parts 616–617. Corrected the escaped newline in the release
checklist so OAuth verification items render as separate checkboxes. This is
documentation-only and changes no runtime behavior or deployment settings.

### Part 620 — enforce reaction emoji identity at the API boundary

The Dashboard API now canonicalizes emoji identity before duplicate checks,
using NFC normalization, variation-selector removal and lowercase normalization for
Unicode emoji, and Discord custom emoji IDs for custom mentions. This mirrors
the client validator while keeping server-side validation authoritative for
direct API callers. Tests cover presentation variants, canonically equivalent
Unicode and custom emoji names/animation markers. Button and dropdown
behavior is unchanged; there is no schema migration or new dependency.


### Part 621 — validate reaction-role panel channel types at the API boundary

The Dashboard picker already limits role-panel targets to guild text and announcement
channels, but direct API callers could submit a voice, stage, category, forum or
thread channel ID and reach the Discord message-creation request. The shared
server-side target validator now checks Discord's channel type and guild ownership
before either a multi-option panel or the legacy single-reaction mapping can be
created. Unsupported channel types fail with HTTP 422 and a clear message before
any Discord message or reaction is created. Regression coverage accepts channel
types 0 and 5 and rejects unsupported, malformed and cross-guild targets. Existing
RBAC, role hierarchy, elevated-role exclusions, persistence and audit behavior
remain unchanged; no migration or new dependency is required.


### Part 622 — bind self-service role selections to the actual Discord channel

The bot already looked up self-service role mappings by guild and message ID, but it
also needs to enforce the channel ID stored with each mapping. The component and raw
reaction handlers now compare the persisted channel binding with the actual Discord
interaction/event channel before changing member roles. Reaction sibling lookups are
also restricted to the same channel. This is defense in depth for legacy or direct
API-created mappings with a mismatched channel/message pair; it does not alter valid
published panels, RBAC, hierarchy checks, elevated-role exclusions, selection modes,
persistence or audit behavior. Regression coverage protects both component and
reaction paths. No migration or new dependency is required.


### Part 623 — serialize self-service role-panel selections across interaction types

The bot previously serialized button and dropdown interactions for the same member
and panel, but raw reaction-role events used a separate, unlocked path. Concurrent
reactions could therefore race while removing sibling roles in a unique-selection
panel, and component interactions could evaluate a stale member-role snapshot after
waiting for another selection. A shared per-guild/message/member lock now covers
reaction, button and dropdown flows. Each flow refreshes the Discord member after
acquiring the lock before deciding which roles to add or remove. This preserves
multi/unique semantics, owner/component behavior, role hierarchy and live elevated-
permission checks, persistence and audit events. Tests cover lock identity/isolation
and ensure both handlers refresh state inside the critical section. No migration or
new dependency is required.


### Part 624 — revalidate persisted role panels after acquiring the selection lock

Parts 622–623 bound interactions to the actual channel, serialized changes per
member/panel and refreshed Discord member state. A remaining race allowed a queued
button, dropdown or reaction event to retain mapping rows read before it waited for
the lock; a manager could delete the panel while it waited, yet the stale event
could still change the member's roles. Component and reaction handlers now load
panel mappings only after acquiring the shared lock and re-check the selected role,
message and channel before applying any role changes. A deleted panel or removed
option therefore fails closed. Existing valid multi/unique behavior, role hierarchy,
Manage Roles, elevated-permission checks, persistence and audit events remain intact.
No schema change, migration or new dependency is required.


### Part 625 — coordinate panel deletion with live selections across Railway services

Parts 623–624 serialized role selections inside the bot process and revalidated
persisted panel rows after acquiring the per-member lock. The Dashboard API runs in
a separate Railway service, so that in-process lock could not prevent the API from
deleting a panel while the bot was applying a role. A shared helper now acquires a
PostgreSQL transaction-level advisory lock using the same guild/message key in both
services. Reaction, button and dropdown handlers use the same database session for the shared
transaction lock, current mapping reads and audit emission, keeping the lock through
Discord role changes without allocating a second connection just for lock ownership. Dashboard panel deletion takes the
matching exclusive transaction lock, removes the mappings and writes the audit event,
then commits and releases the lock before attempting Discord message cleanup. This
ordering means a Discord cleanup failure can leave a visible but inert message, never
an active panel with stale mappings. Deletion waits for in-flight selections; later
queued interactions see no mapping and fail closed. SQLite/non-PostgreSQL tests skip
the PostgreSQL-only lock while retaining the existing in-process lock. Tests cover shared/exclusive
lock pairing, rollback on errors, backend compatibility, audit emission inside the
caller transaction, bot lock scope and Dashboard delete ordering. No schema change, migration, dependency or Railway variable is required.


### Part 626 — persist role-panel mappings before exposing interactive controls

The Dashboard previously created the fully interactive Discord message, seeded
reaction emojis and only then committed the corresponding `ReactionRole` rows. A
member who clicked a button/dropdown or reacted immediately after publication could
reach the bot before the mapping existed; the bot correctly failed closed, but the
first valid interaction was lost. The API now creates an inert placeholder message
without embeds, buttons, dropdowns or reaction seeds. It then opens a database
transaction and acquires the same exclusive guild/message advisory lock used by
panel deletion. While holding that lock it inserts the mapping and creation-audit
rows, flushes to catch persistence failures, patches the message with the complete
panel, and seeds reaction emojis where applicable. Only after those steps does the
transaction commit and release the lock. Bot interactions emitted immediately after
Discord activation block on the shared lock and then see the committed mapping.
Any failure rolls back the transaction and triggers best-effort placeholder/message
cleanup; if cleanup itself fails, no mapping exists, so the leftover message is
inert. No schema change, migration, new dependency or Railway variable is required.


### Part 627 — clean up role panels when API activation is cancelled

Part 626 rolls back the database transaction and removes the placeholder/activated
Discord message when ordinary exceptions occur during message patching or reaction
seeding. Python task cancellation raises `BaseException` rather than `Exception`, so
a cancelled API request could previously bypass that cleanup after Discord controls
had been activated. The panel-creation compensation now also runs for cancellation,
then re-raises the original cancellation. The transaction context rolls back the
uncommitted mappings, and the cleanup request removes the Discord message; if
Discord cleanup itself fails, the message is still inert because the mappings were
never committed. A regression guard ensures cancellation is covered by the same
cleanup path. No migration, dependency or Railway configuration change is needed.

### Part 628 — verify advisory-lock conflicts across independent PostgreSQL sessions

The Part 625 cross-service lock helper had unit coverage for SQL generation and
transaction cleanup, but a mocked session cannot prove PostgreSQL actually blocks
conflicting modes when the bot and Dashboard API use separate connections. The
PostgreSQL concurrency suite now holds the helper's shared lock in one AsyncSession
and verifies `pg_try_advisory_xact_lock` fails from a second session for the exact
same guild/message key. After releasing the shared lock, the exclusive try-lock must
succeed. The test then reverses the modes: an exclusive helper lock must prevent a
shared try-lock from a different session, and the shared try-lock must succeed after
release. This validates the cross-process coordination primitive against the real
PostgreSQL engine used in production. The test skips locally without
`TEST_DATABASE_URL`; the dedicated PostgreSQL CI job executes it. No runtime code,
schema, migration, dependency or Railway variable changes are required.


### Part 629 — behavior-test role-panel cancellation compensation

Part 627 expanded role-panel creation compensation to include Python task
cancellation, but its regression guard inspected source text rather than
executing the endpoint. Add asynchronous tests that call the registered
Dashboard API route and cancel during both the message PATCH activation and
reaction PUT seeding steps. The tests prove that the route requests deletion of
the partial Discord message, the session context discards flushed but
uncommitted mappings, and the original cancellation is propagated. A second
parameter verifies that a Discord cleanup HTTP error is logged without
swallowing or replacing the cancellation. No runtime code, schema, migration,
dependency or Railway configuration change is required.


### Part 630 — preserve cancellation when role-panel cleanup is interrupted

Part 627 correctly entered compensation for task cancellation, but a second
cancellation could arrive while the best-effort Discord DELETE was awaited and
replace the original cancellation before the handler reached its re-raise.
Treat cancellation during cleanup like a cleanup HTTP failure: log it, preserve
the inert-message guarantee from the rolled-back mapping transaction, and
re-raise the original exception. Extend Part 629's endpoint-level tests to cover
both an HTTP failure and a second cancellation during DELETE. No schema,
migration, dependency or Railway variable changes are needed.


### Part 631 — cover pre-activation cancellation and arbitrary cleanup errors

Part 629 tested cancellation during Discord PATCH and reaction PUT; Part 630
covered HTTP cleanup errors and repeated cancellation during DELETE. Extend the
endpoint tests to cancel during the mapping flush before the message is made
interactive, proving the placeholder is still deleted and the transaction rolls
back. Broaden the best-effort cleanup handler to log any ordinary exception as
well as a second `asyncio.CancelledError`, then re-raise the original failure.
This prevents an unexpected runtime/transport bug during cleanup from replacing
the cancellation that triggered compensation. No schema, migration, dependency
or Railway variable changes are required.


### Part 632 — retry Discord panel deletion after API cancellation

The Dashboard deletes the panel's PostgreSQL mappings under the exclusive
cross-service lock, commits them, and then deletes the Discord message. If the
API task is cancelled during that external DELETE, the mappings are safely gone
and the message is inert, but the requested cleanup may be incomplete. Retry
the idempotent Discord DELETE once after catching cancellation, with
`allow_not_found=True`, then re-raise the original cancellation. If the retry
fails, log it and preserve the same inert-message guarantee. Endpoint tests
cover both a successful retry and a failed retry. No schema, migration,
dependency or Railway variable changes are required.


### Part 633 — prove panel cancellation rollback against PostgreSQL

The endpoint-level unit tests model session rollback with a fake context manager.
Add a second layer that runs the real Dashboard route, SQLAlchemy AsyncSession,
PostgreSQL transaction and cross-service advisory lock against the dedicated CI
PostgreSQL service. Inject cancellation during Discord PATCH and reaction PUT
after the mappings and audit event have been flushed. Query PostgreSQL from a
new session to prove both row sets were rolled back, and assert the compensating
Discord DELETE was attempted. Wire the test into the PostgreSQL integration
job after Alembic upgrade/check. No production schema or runtime configuration
changes are needed.


### Part 634 — prove committed inert state after panel-deletion cancellation

Add the PostgreSQL counterpart to Part 632's fake-session endpoint test. Seed
a real ReactionRole mapping, call the registered Dashboard delete route with
the production exclusive advisory lock, and cancel the first Discord DELETE.
The endpoint must retry the idempotent external delete once while preserving
the original cancellation. From a fresh database session, verify the role
mapping is gone and exactly one `reaction_role_panel_deleted` audit event is
committed, both when retry succeeds and when it raises an unexpected error.
Wire this test into the PostgreSQL integration job. No schema, migration,
runtime dependency or Railway variable changes are required.


### Part 635 — make failed Discord panel deletion retryable from the Dashboard

The panel deletion flow intentionally commits mapping removal before calling
Discord, so an external DELETE failure leaves an inert message and returns an
actionable 502. The Dashboard keeps the failed panel visible after a mutation
error, but a second click previously returned 404 because the authoritative
ReactionRole rows were already deleted. Use the existing
`reaction_role_panel_deleted` audit event (guild, message ID and channel ID)
as a durable retry locator when no mappings remain. Retry the idempotent Discord
DELETE without writing a second audit event. Preserve 404 when there is no
mapping and no prior deletion event, and keep legacy mappings protected. No
schema, migration, dependency or Railway configuration changes are required.


### Part 636 — cover Dashboard retry UX after a partial role-panel deletion

Part 635 makes the API retryable through the existing Dashboard Delete panel
action after a first Discord message DELETE fails. Add a frontend interaction
test that loads a published panel, returns the API's actionable 502 on the
first delete, verifies the panel and its delete action remain visible, then
clicks again and verifies a successful response/notice. The test also asserts
exactly two one-shot DELETE requests were made. No frontend production behavior,
API contract, permissions, schema, dependency or Railway variable changes are
needed; this protects the current UI mutation semantics against regressions.


### Part 637 — make failed role-panel cleanup guidance match the retry path

Part 635 made a failed Discord DELETE retryable from the Dashboard, but the
502 detail still told operators to manually delete the Discord message
immediately. Update the error to recommend clicking Delete panel again first,
and retain manual deletion only as a fallback if Discord remains unavailable.
Extend both the API retry test and Dashboard interaction test to assert the
guidance is visible and actionable. No request/response shape, permission,
schema, dependency or Railway variable changes are required.


### Part 638 — verify user retry after cancellation and failed compensation

Parts 632 and 634 preserve the inert database state when cancellation occurs
during Discord panel deletion and the one best-effort DELETE retry also fails.
Part 635 lets the Dashboard recover the channel from the prior deletion audit
event when the panel mapping is already gone. Extend the real PostgreSQL
integration test to exercise these together: cancel the first Discord DELETE,
make the compensating retry fail, then issue a second Dashboard DELETE request.
The second request must use the committed audit record, finish the idempotent
Discord DELETE, leave zero ReactionRole rows and keep exactly one
`reaction_role_panel_deleted` audit event. No runtime behavior, schema,
migration, dependency or Railway variable changes are required.


### Part 639 — surface orphaned role-panel placeholders after failed cleanup

When Discord rejected role-panel activation and the compensating message DELETE
also failed, the API logged the message ID but returned only the original
activation error. Operators could not reliably identify the inert placeholder
to remove. Preserve request cancellation semantics and best-effort cleanup,
but return an actionable 502 for ordinary failures that includes the target
channel/message IDs and states that no role mappings were committed. Add an
API regression test proving the DB transaction rolls back and both Discord
requests are attempted. Add a Dashboard interaction test proving that the
error detail reaches the operator without automatically replaying the
mutation. Existing authorization, channel/role validation, audit behavior,
bot-side role selection, deletion retry, slash/prefix commands and database
schema remain unchanged.


### Part 640 — make the RBAC autocomplete choice limit explicit

Discord permits at most 25 autocomplete choices in one response, while Calypsa
has 40 registered permission keys. The autocomplete already searches the full
catalog as the user types and the prefix/slash `permission-catalog` commands
browse every key in two pages. Clarify this directly in the `/role permission`
option description so the initial 25-item dropdown is not mistaken for an
incomplete catalog. Extend the command-parity regression test to pin the
description to the actual Discord limit and the full-catalog command. No
authorization logic, permission key, role behavior, API, Dashboard route,
schema or migration changes.


### Part 641 — do not swallow cancellation during role-panel compensation

Part 639 returned actionable manual-cleanup details when an ordinary Discord
DELETE failure followed a failed panel activation. The compensation handler
also caught `asyncio.CancelledError`, but only checked whether the *original*
activation error was cancellation. If activation had failed normally and the
cleanup DELETE was then cancelled, the handler incorrectly converted that
cancellation into HTTP 502. Preserve cancellation raised by the cleanup request
as well as cancellation that triggered the outer handler. Add an API regression
test verifying the cancellation reaches the caller and the uncommitted mapping
transaction still rolls back. Existing normal-cleanup-failure guidance,
original-cancellation behavior, Dashboard no-auto-replay behavior, RBAC,
audit, prefix/slash commands and schema remain unchanged.


### Part 642 — add direct Discord links to published Dashboard role panels

The Dashboard listed each published role panel by channel/message IDs, but
operators had to copy those IDs and navigate to Discord manually to inspect
the actual post. Add an "Open in Discord" link that opens the exact
`/channels/{guild}/{channel}/{message}` location in a new tab. Build the URL
only when all three identifiers are numeric snowflakes; invalid API data must
not become an arbitrary external link. Add a Dashboard interaction test for
both the valid deep link and malformed message-ID rejection. Deletion remains
an explicit, separate mutation. No API contract, role behavior, RBAC, audit,
schema, prefix/slash command or Railway variable changes.


### Part 643 — retain per-member role-panel locks across waiter hand-off

The bot pruned entries from its in-process per-member/panel `asyncio.Lock`
registry whenever `lock.locked()` was false. During `asyncio.Lock` hand-off,
the flag becomes false as the old owner releases it, before a woken waiter has
necessarily resumed. A concurrent interaction could prune that entry and
create a second lock for the same member/panel, allowing overlapping role
selections in the same process. Replace opportunistic pruning with an async
guard that increments a reference count before awaiting acquisition and
decrements it in `finally`. Remove the entry only after the final holder or
waiter exits, including cancelled waiters. Use the guard for both reaction
events and button/dropdown interactions. Add regression coverage for queued
waiters, waiter cancellation, lock identity and final cleanup. PostgreSQL
shared/exclusive advisory locks, role mutation, audit, authorization, panel
deletion, prefix/slash commands and schema remain unchanged.


### Part 644 — return complete role panels from Dashboard lifecycle inspection

The role lifecycle API applied a single 100-row limit to all reaction-role
mappings before grouping them into panels. Since one panel can contain up to
25 options, this could split a panel or hide newer panels whenever a guild
contained more than 100 total mappings. Separate panel and legacy queries:
first select at most 100 newest panel groups, then fetch every option belonging
to those groups; query up to 100 legacy mappings independently. Add an
end-to-end SQLite/API regression test covering six 25-option panels (150
mappings) plus a legacy mapping, verifying every panel remains complete and
the legacy entry remains visible. Existing Dashboard payload shape, role
panel ordering, RBAC, audit, bot interactions, prefix/slash commands, schema
and Railway environment remain unchanged.


### Part 645 — keep unknown internal role-panel rows out of the legacy list

Part 644 split panel groups and legacy reaction mappings into separate
queries. Its first version classified legacy rows as every mapping that did
not match one of the six currently recognized panel prefixes. That differed
from the previous API contract, which hid every `__calypsa_` internal row.
An unknown/future internal prefix could therefore be exposed as a manually
configured legacy mapping in the Dashboard. Keep the legacy query limited to
rows whose emoji does not start with the Calypsa internal namespace, and
extend the Part 644 end-to-end test with an unknown internal-prefix row.
Complete panel grouping, the 100-panel cap, legacy 100-row cap, RBAC,
authorization, audit, bot selection, prefix/slash commands and schema remain
unchanged.


### Part 646 — add audited per-channel lock, unlock and slowmode controls to Dashboard

The Dashboard previously left all channel management in bot commands even
though the durable worker already had a trusted `channel_action` handler.
Add a permission-gated channel catalogue and controls for reversible
per-channel lock/unlock plus text/announcement-channel slowmode. The API
validates server ownership and channel types, then queues one non-auto-replayed
durable job with an audit record. The live bot rechecks current membership,
Calypsa permission and Discord Manage Channels permission at execution time.
If the operator is missing from the member cache, fetch the member once before
declaring the action unavailable. Add API tests for authorization, channel
binding, bounds and durable job/audit persistence; add Dashboard interaction
tests proving supported actions are queued exactly once and controls are
capability-gated. Purge, unlock-all and full/slow/disable server-wide lockdown
remain bot-command workflows pending separate typed-confirmation and
multi-channel recovery design. Prefix/slash command behavior and schema remain
unchanged.


### Part 647 — add typed-confirmation purge to Dashboard channel management

Extend the Part646 channel controls with a permission-gated text/announcement
channel purge limited to 1–100 messages. Require the exact dynamic phrase
`PURGE {amount}` in the UI and independently validate it at the API boundary;
never store the confirmation text in the durable job payload. Preserve
single-attempt, no-auto-replay mutation semantics. Purge is destructive, so
the live bot still rechecks current membership, the `channels.purge` Calypsa
permission, Discord Manage Messages and Read Message History at execution.
Discord may reject after part of a purge has already happened; classify that
specific worker error as `delivery_unknown` instead of an ordinary retryable
or terminal failure, and keep the job out of the due queue. Add API, Dashboard
and worker regression tests for exact confirmation, range/channel-type
rejection and ambiguous outcomes. Existing lock/unlock/slowmode, prefix/slash
commands, role-management compatibility and database schema remain unchanged.


### Part 648 — expose full/slow/disable server-wide lockdown in Dashboard

Add server-wide lockdown controls to Extended Management. Full lockdown,
global text-channel slowmode and disable/restore each require a distinct exact
typed phrase: `LOCKDOWN FULL`, `LOCKDOWN SLOW {seconds}` or
`LOCKDOWN DISABLE`. The API validates the phrase and bounds before queueing
one single-attempt `channel_action` job; the typed phrase is not stored in
the job. The live worker already rechecks current membership and
`channels.lockdown`, then operates across supported channels with bounded
concurrency and reports partial/ambiguous outcomes as `delivery_unknown`.

A compatibility review also found that global lockdown checked
`channels.lockdown` before invoking the per-channel service, but the service
then independently required `channels.lock`, `channels.unlock` or
`channels.slowmode`. This meant the advertised lockdown permission alone
could still fail. Add an explicit `allow_lockdown` authorization path for
bulk operations only; per-channel operations continue to require their
specific permissions. Preserve Discord Manage Channels checks, saved overwrite
restoration and audit behavior. Update the existing slash-command lockdown
callback and add unit/API/Dashboard regression coverage. Prefix/slash
command parity and database schema remain unchanged.


### Part 649 — classify ambiguous lock, unlock and slowmode outcomes safely

Extend the Part 647 purge safeguard to every channel mutation submitted
through the durable channel-action worker. A Discord lock, unlock or slowmode
request can time out or return a server error after Discord may already have
applied it. Preserve saved lock-overwrite recovery state, write a dedicated
slowmode unknown-outcome audit event, and mark the queued action
`delivery_unknown` rather than failed/retryable. Unexpected non-domain
exceptions after an action starts are also treated as unknown because Discord
may have applied the change before a transport or persistence error surfaced.
Bulk lockdown partial completion remains ambiguous. Definite Discord 4xx
rejections remain ordinary terminal failures. Add service and worker regression
tests proving ambiguous outcomes are audited and never automatically replayed.
The Dashboard must direct operators to inspect the affected channel state
before any manually confirmed follow-up; the database schema and ordinary
per-channel RBAC contract remain unchanged.


### Part 650 — quarantine expired external-effect leases

The scheduler already persisted a `delivery_started_at` marker for every
registered external-effect handler, but lease recovery only treated
`send_message` as non-repeatable. Other external handlers could be reclaimed
after a worker crash and executed again even when Discord or another remote
service may already have applied the first request. Generalize lease-expiry
recovery to every job type in `EXTERNAL_EFFECT_JOB_TYPES`: once the marker is
present, transition the expired job to `delivery_unknown`, write the existing
audit event and exclude it from automatic claims regardless of remaining
attempts. Jobs whose external-effect marker was never committed remain
recoverable. Add a parameterized test for every registered external-effect
type. No schema change is required.


### Part 651 — make explicit terminal worker failures final

The scheduler's `fail(terminal=True)` flag already allowed a worker to close
a job after a known definite external rejection, but the status transition
still re-queued the job whenever its attempt budget had not been exhausted.
Honor the terminal flag when selecting the final status: a classified
permanent failure becomes `failed` immediately regardless of remaining
attempts. Keep non-terminal failures on bounded exponential retry, and keep
started external actions protected from non-terminal failure/requeue.
Add scheduler and worker tests proving definite channel-action rejections
are terminal while ambiguous outcomes remain `delivery_unknown`.


### Part 652 — distinguish message delivery from action resolution in Dashboard

The shared scheduled-job panel previously labeled every `delivery_unknown`
job with message-specific controls ("Mark delivered" and "Retry (duplicate
risk)"). Reuse the existing scheduler resolution API with job-type-aware
Dashboard controls: messages retain `sent`/`retry` and delivery-specific
confirmation strings; other external actions use `applied`/`not_applied`
with explicit inspection prompts and confirmation strings. Enforce the same
job-type/action pairing in the scheduler service and update prefix
`schedule resolve` usage and outcome messages for parity. This prevents
operators from seeing or submitting message-only semantics for channel, role,
moderation or other external actions. Add Dashboard and scheduler regression
tests for both resolution paths and reject cross-type actions.

### Part 654 — quarantine ambiguous community announcement creation outcomes

The scheduled worker previously treated every exception from `community_poll_create` and
`community_giveaway_create` as a terminal failure. Both handlers publish the Discord
announcement before adding reactions and persisting the poll/giveaway record. If a
reaction request or database write failed after the message was sent, the worker
cleared the external-effect marker and exposed the failed job to the generic safe-retry
path. Retrying could create a duplicate announcement.

Classify unexpected exceptions from these two job types as `delivery_unknown` after
the durable start marker, preserving the audit record and excluding the job from
automatic claims until an operator inspects Discord. Keep `SchedulerError` preflight
validation failures terminal. Add worker regression tests for both job types, proving
ambiguous outcomes are audited and never re-claimed while preflight failures become
terminal `failed` jobs. No database schema, prefix/slash command, RBAC, or Railway
configuration change is required.

### Part 655 — resume ticket closure after an ambiguous Discord deletion

Ticket closure archives the transcript and commits the ticket's closed state before
requesting Discord channel deletion. Previously every worker exception was forced
to terminal `failed`; a transient Discord deletion error therefore exposed a generic
Safe retry even though the closed database record caused the retry handler to reject
the ticket as no longer open. The operator could not finish the pending channel
deletion from the Dashboard.

Load ticket records in either open or closed state for the trusted close worker.
An open ticket follows the existing transcript/archive/close sequence; a closed ticket
resumes at channel deletion without rebuilding or reposting the transcript. If the
channel is already absent, treat the close as complete. Non-validation failures after
the worker start marker become `delivery_unknown`; an operator can mark an already
deleted channel as applied or, after verifying the channel still exists, requeue the
resumable delete. `SchedulerError` preflight failures remain terminal. Add worker
regressions for both ambiguous outcomes. No migration or permission change is required.

### Part 656 — preserve ambiguous moderation outcomes in the scheduler

`ModerationService` already raises the dedicated `ModerationOutcomeUnknown` subclass
after recording a Discord timeout or server error as an unknown moderation-case state.
The scheduled worker treated every `ModerationError` as a definite terminal failure;
because `ModerationOutcomeUnknown` inherits from `ModerationError`, the durable job was
incorrectly set to `failed`, its external-effect marker cleared, and the Dashboard showed
a generic Safe retry path despite the warning in the moderation case.

Handle `ModerationOutcomeUnknown` before the generic `ModerationError` branch. Keep the
scheduled job in `delivery_unknown`, preserve the start marker and audit event, and
exclude it from automatic claims. Definite authorization, validation and Discord 4xx
moderation failures remain terminal `failed` outcomes. Add worker regression coverage
proving that an unknown moderation exception is never exposed as a safe retry.
No schema, migration, permission or command contract change is required.

### Part 657 — quarantine partially completed softban jobs

A softban first bans the member and then unbans them. When the ban succeeded but
Discord rejected or failed to confirm the unban, `ModerationService` persisted a
`partial` moderation case but raised the generic `ModerationError`. The worker
classified that as a terminal failure, cleared the external-effect marker and
allowed the Dashboard's generic Safe retry even though the member was already banned.

Introduce `ModerationPartialOutcome` as a specialized `ModerationOutcomeUnknown`
so direct and scheduled moderation flows preserve the partial/manual-review signal.
The scheduled worker therefore leaves the job `delivery_unknown` and out of automatic
claims. The case details explicitly direct staff to reconcile the member's ban state
before marking the job complete or re-queuing it. Regression tests cover both unknown
and partial moderation outcomes. Definite validation and rejection failures remain
terminal. No schema, permission or command-contract change is required.

### Part 658 — preserve partial timed mute outcomes for manual reconciliation

Timed role-mute and role-unmute operations persist a `partial` moderation case
when Discord cannot confirm the role change. They previously raised the generic
`ModerationError`, losing the same explicit review signal added for softban in
Part 657. A caller could mistake the result for a definite rejection even though
the expiry record is intentionally retained or an immediate cleanup retry is queued.

Raise `ModerationPartialOutcome` for both timed-role mutation paths. Preserve the
existing case/audit/expiry behavior, but make the partial state visible to every
caller through the shared moderation outcome type. Add regressions for an uncertain
role assignment and uncertain removal, verifying the partial case, audit event and
retained/expedited expiry record. No schema or permission change is required.

### Part 659 — explain unknown and partial results in prefix and slash moderation

Prefix moderation commands and the shared slash moderation callback previously
caught every `ModerationError` as a definite denial. `ModerationOutcomeUnknown` and
`ModerationPartialOutcome` inherit from it, so an action that may have applied could
be reported as merely blocked. This invites staff to repeat a moderation action
without checking Discord or the linked case.

Add a shared response formatter that distinguishes definite denials, unknown
outcomes and partially completed actions. Wire it into the prefix moderation
handlers and the slash moderation callback. Unknown/partial responses explicitly
tell staff to inspect Discord and the case before retrying; definite validation
and authorization errors keep their existing denial meaning. Add command-level
regressions for both prefix and slash surfaces and for both outcome types.

### Part 660 — apply self-service role-panel selections atomically

Button, dropdown and reaction role-panel handlers previously issued separate
Discord add-role and remove-role requests. A unique-mode selection could
therefore add the new role successfully but fail while removing its previous
selection, leaving the member with a partial result. The handlers now compute
the complete intended role set from the freshly fetched member state and apply
it with one Discord member edit. Existing non-panel roles are preserved;
missing/stale role objects fail closed instead of being silently dropped.

Audit details continue to record the exact added and removed role IDs, and the
existing per-member/per-panel serialization, PostgreSQL shared panel lock,
permission/hierarchy checks and dashboard panel lifecycle are unchanged. Add a
regression proving both reaction and component paths use a single bulk member
edit while keeping the mutation inside the shared panel lock. No schema,
migration, permission, command syntax or Railway variable change is required.

### Part 661 — prevent legacy reaction mappings from colliding with role panels

Legacy single-reaction mappings and the newer reaction-role panel format both
consume the same raw Discord reaction events. Because the database stores
panel emojis with an internal prefix, the same visible emoji could previously
match both a raw legacy mapping and a panel option. The bot's lookup had no
deterministic winner, so a member could be granted the wrong role or the event
could behave differently across query plans.

Legacy mapping writes now acquire the same exclusive PostgreSQL advisory-lock
key used by Dashboard panel creation/deletion, then reject messages that already
contain a Calypsa-internal panel mapping. Prefix and slash commands perform the
same validation before adding the bot's visible reaction, and the service
rechecks under the write lock. Reaction lookup also fails closed when old or
directly written data contains multiple matches instead of choosing arbitrarily.

Regression coverage includes existing-panel rejection, ambiguous historical
rows, command preflight ordering and a PostgreSQL concurrency test proving a
legacy write waits for panel publication and then rejects the collision. No
schema, migration, permission, command syntax or Railway variable change is
required.

### Part 662 — surface historical reaction-role conflicts in Dashboard

Part 661 makes the bot fail closed when a legacy reaction mapping and a
published reaction panel resolve the same visible emoji on one message. Older
or directly-written rows can still contain that collision, and an operator
previously had to discover it from bot logs and compare IDs manually.

The role-lifecycle API now returns a bounded, explicit conflict list alongside
the existing legacy mappings and published panels. It compares the same
normalized Unicode/custom-emoji identity used by panel validation and includes
the message/channel, emoji, legacy mapping ID and both role IDs. Extended
Management displays an actionable warning and points managers to the existing
Remove mapping control. The underlying panel remains listed and can still be
deleted normally.

Add API and Dashboard regressions for conflict detection/display, while
preserving the existing response fields, role-panel actions and RBAC boundary.
No schema, migration, permission, command syntax or Railway variable change
is required.

### Part 663 — detect reaction-role conflicts beyond the legacy preview window

Part 662 returned historical legacy/panel emoji collisions to Extended
Management, but candidate detection reused the legacy-mapping list's 100-row
preview query. A conflict created earlier than the newest 100 unrelated
legacy mappings was therefore still invisible, even though bot interaction
correctly failed closed for it.

Keep the regular legacy list capped at 100, while independently loading legacy
mappings attached to the at-most-100 panel messages already selected for this
Dashboard response. Compare those candidates against the normalized reaction
panel option identities; append only conflicting older mappings to the
response so the existing Remove mapping action can remediate them. Unrelated
older legacy mappings remain outside the bounded preview.

Regression coverage creates more than 100 newer unrelated mappings and verifies
that the older collision is still returned. No API route, schema, migration,
RBAC, or command contract changes are required.

### Part 664 — prefilter historical reaction-role conflicts in the database

Part 663 made older legacy/panel conflicts visible even when they fall outside
the normal 100-row legacy preview. Its candidate query still loaded every
legacy mapping attached to up to 100 selected panel messages and filtered
unrelated emoji values in Python. A message with a large volume of stale or
directly-written mappings could therefore inflate database transfer and API
memory use without adding any actionable conflicts.

Build database-side candidate predicates from the selected reaction-panel
options before loading legacy rows. Unicode candidates preserve canonical
equivalence and optional VS16 behavior; custom emoji candidates use the stable
Discord emoji ID, independent of name or animated/static presentation. Keep
the existing Python identity comparison as the final confirmation and retain
the same guild/message isolation, 100-row preview, conflict response fields,
and Remove mapping remediation.

Add regression coverage for VS16 variants, canonically equivalent Unicode,
renamed/animated custom emoji and unrelated legacy mappings. No schema,
migration, RBAC, API contract, Dashboard control, or prefix/slash command
change is required.


### Part 665 — index reaction-panel conflicts for bounded Dashboard work

Part 664 moved historical legacy/panel conflict filtering into SQL, but the
remaining response assembly compared each candidate legacy row with every
published reaction panel and option. With up to 100 selected panels and many
historical mappings across their distinct options, this repeated the same emoji
normalization and made CPU work grow as the product of candidate rows and
panel options.

Build a per-response index keyed by message ID, channel ID and the normalized
reaction emoji identity. Normalize each published reaction option once, then
resolve each SQL-filtered legacy candidate through a dictionary lookup. Keep
all matches across historical mapping rows/options, existing ordering,
the 100-row public preview, and the final conflict/remediation fields unchanged.
Add an API regression with multiple historical mappings across distinct
reaction-panel emoji options and an identity-call counter proving option
normalization is linear in the panel-option and candidate counts. No schema, migration, RBAC, API contract,
Dashboard control, command, or Railway variable change is required.


### Part 666 — verify channel isolation in historical reaction conflicts

Part 665 indexes conflicts by `(message_id, channel_id, emoji_identity)`. Its
integration regression already covers multiple distinct historical reaction
mappings, but it did not prove that a malformed legacy row with the same
message ID and emoji but a different stored channel cannot be reported as a
collision. Such inconsistent rows can exist after manual or legacy database
writes even though Discord message IDs are globally unique.

Extend the Dashboard lifecycle API test with that deliberately inconsistent
row. Confirm SQL candidate filtering can find it by its message/emoji values,
while the final indexed identity lookup rejects it because the channel differs.
Keep it out of the conflict list and the appended remediation rows. No runtime
code, schema, migration, RBAC, API contract, Dashboard control, command, or
Railway variable changes are required.


### Part 667 — configurable welcome, leave and boost messages

The community settings record now stores per-guild welcome, leave and server
boost destinations/templates, an optional welcome DM, and an explicit
include-bots toggle. Extended Management edits these fields through the
existing `community.manage` boundary; the API validates text/announcement
channels against the active Discord guild and caps each template at 1,500
characters. The shared service atomically upserts the supplied settings fields
and writes a metadata-only `community_greetings_configured` audit event.

The bot renders a small, non-executable placeholder set for member/server
identity, member count and account creation date. Join greetings run after
blacklist/quarantine/security/autorole processing; leave announcements use
the existing member-remove event; boost messages fire only on a new
`premium_since` transition. Bot joins are excluded by default. Channel sends
permit only the event member mention for welcome/boost, suppress role/everyone
mentions, and never ping a departed member; welcome DMs suppress all mentions.
Delivery failures are isolated and logged without interrupting other lifecycle
hooks.

No new slash/prefix command, RBAC key, scheduler job type or Railway variable
is introduced. Existing community destinations, tickets, suggestions,
reports, polls, giveaways and AFK flows remain compatible.


### Part 668 — durable invite attribution and Dashboard activity

Add guild-scoped invite-use snapshots and one durable attribution row per
member join. The bot warms snapshots when a guild becomes available, updates
them on invite creation/deletion, and compares invite uses during member-join
processing before blacklist/quarantine early exits. The shared service locks
observed snapshots, records only a single unambiguous +1 increase as an
attributed invite, and marks multiple-use or competing increments as
`ambiguous`. Missing Manage Guild access or unavailable invite reads create
an `unknown` attribution; they never invent an inviter. Snapshot use counts
are monotonic so an older concurrently fetched result cannot roll the
baseline backward. A guild/member unique constraint makes duplicate join
dispatch idempotent.

Extended Management exposes the newest 50 attribution rows to existing
`community.manage` users. A reversible migration stores snapshots and
attributions; no invite metadata or member attribution is written into audit
event details. The bot needs Manage Server permission to read invite lists.
Vanity URL attribution and exact attribution during simultaneous join bursts
remain explicitly out of scope: uncertain deltas are presented as ambiguous
instead of assigning the wrong inviter. No prefix/slash command or Railway
variable is added.


### Part 669 — confirmed invite leaderboard

Expose a guild-scoped top-inviter leaderboard through the existing community
management API and Dashboard. Count only attribution records classified as
`invite` with a non-null inviter ID. Unknown/ambiguous joins never contribute.
Order by count descending, then inviter ID ascending for deterministic ties;
cap the query at 25 and the Dashboard at the top 10. No new permission, command,
table, or Railway variable is introduced.


### Part 670 — receive invite create/delete gateway events

The durable invite tracker already reads active invite snapshots and records
member joins conservatively, but the Discord client had not enabled the
`invites` gateway intent required for `on_invite_create` and
`on_invite_delete` dispatch. Enable `Intents.invites` explicitly and add a
constructor regression proving the invite intent remains on alongside the
existing guild/member intents. This keeps snapshots synchronized as invite
codes are created or deleted, without changing permissions, data schema,
prefix/slash commands, or Dashboard contracts.


### Part 671 — surface new-account age as an invite review signal

Use the existing member account-creation timestamp and join timestamp to
calculate account age at the time of joining. Extended Management highlights
accounts younger than seven full days as a review signal, while showing
unavailable for missing or future timestamps. The classification does not
assert that an account is fake, change invite attribution, or automatically
punish a member. No new schema, permission, command, or configuration value is
required.

### Part 672 — Invite Tracker prefix/slash command access

Expose the durable invite data already collected by Parts 668–671 through
matching prefix and slash commands. invites reports the caller's confirmed
invite total and up to five recent joins; inspecting another member requires
the existing community.manage permission. invite-leaderboard shows the top ten
inviters, using the existing guild-scoped confirmed-attribution query. Both
commands exclude ambiguous and unknown records and clearly label the tracking
boundary. No new permission, table, migration, or Railway variable is introduced.

The compatibility pass keeps automatic help discovery and the full prefix /
slash command inventory parity test authoritative. Dashboard Invite Tracker
history and its leaderboard remain available to community.manage users; this
part adds a command surface rather than duplicating Dashboard controls.

### Part 673 — Invite Tracker dynamic Help integration

The new invite commands are automatically discovered by the existing Help
builders, but the two command roots also need explicit Community category
metadata. Add both names to `CATEGORY_LABELS` and verify the generated prefix
and slash help pages show the commands under the Community section. This is a
compatibility/documentation fix only: aliases, command permissions, query
semantics and the Dashboard API are unchanged.


### Part 674 — ServerStats-style live channel counters

Add guild-scoped channel counters for members, humans, bots, boosts, channels, roles and online members. Managers configure bounded channel-name templates through prefix, slash and Extended Management. A supervised worker updates only changed channel names and isolates Discord failures per guild.

### Part 675 — safe custom commands and autoresponders

Add bounded per-guild custom commands with canonicalized ASCII triggers, literal-only responses and per-user/per-trigger cooldowns. Built-in command names cannot be shadowed; supported placeholders are substituted without evaluating expressions or code. Prefix, slash and Dashboard management share one service validation boundary.

### Part 676 — threshold-based starboard

Add durable per-guild starboard settings and source-message projections. Reaction add/remove events update or remove the projection idempotently when the threshold changes; source deletion cleans the projection. Exclude starboard destination messages to prevent feedback loops.

### Part 677 — per-channel sticky messages

Add one durable sticky message per guild/channel with bounded content, serialized refresh and debounce. The bot safely replaces the prior sticky post and isolates missing-message/permission failures without disrupting normal message processing.

### Part 678 — Community social hardening

Harden Parts 674–677 after independent review: use database-native atomic starboard projection upserts when concurrent reaction events target the guild/message unique key; make prefix counter removal return clean validation like the slash surface; and add a starboard settings channel lookup index in a new migration (0065), preserving the already-released 0064 migration.


### Part 679 — read-only server information commands

Expose `serverinfo`, `userinfo`, `roleinfo`, `channelinfo` and `membercount` as matching prefix and slash commands. Use shared embed builders, current guild metadata, clear timestamp formatting and safe guild scoping. Cached bot/human splits are only shown when the guild member cache is complete; otherwise show the authoritative Discord member total without guessing. These read-only public metadata commands do not need RBAC mutations, audit writes, database tables or Dashboard settings.


### Part 680 — persistent member roles

Add durable guild-scoped member/role mappings that are restored when a member rejoins. Prefix and slash commands expose `roles persist add|remove|list`, the Dashboard Extended Management surface can create/remove mappings, Discord permissions and bot/member role hierarchy are revalidated before any external role change, and configuration changes are audit-logged. Migration `0066_persisted_roles` adds the persistent mapping table with bounded lookup indexes and a unique guild/member/role key.


### Part 681 — persistent-role lifecycle and release-gate repair

Close the Part 680 integration gaps discovered by the full CI matrix. Restore saved
roles on member rejoin only when the bot has Manage Roles and the target role still
exists, is not managed/default, is not already assigned, and remains below the bot's
current top role. Audit each successful restoration. Normalize older Dashboard role
lifecycle responses so newly added arrays remain backward-compatible, import the
Discord exception types used by the persisted-role API, and align migration 0066's
guild lookup index with SQLAlchemy metadata. Keep prefix/slash parity, Dashboard
management, audit semantics, lifecycle safety, migration checks and release
documentation in the same verification pass.

Part 681 follow-up: the persisted-role Dashboard test now opens the collapsible
Extended Management panel before asserting the role mapping, matching the
actual interaction contract instead of querying controls while the panel is closed.


### Part 682 — reversible server-wide slowmode across message-capable channels

Extend global lockdown slowmode to Discord text, announcement, forum and media
channels. A dedicated guild/channel backup stores the original channel slowmode
and (for forum/media channels) the default slowmode applied to newly-created
threads. Repeated global slowmode changes never overwrite the first backup;
the existing per-channel slowmode command remains an independent, non-global
operation. The scheduled Dashboard action, prefix command and slash command use
the same lifecycle service and permission checks. Disabling lockdown restores
both saved channel permission locks and saved global slowmode values. Missing
channels and ambiguous Discord responses retain their backups for inspection;
successful restorations are audit-logged and delete only the restored record.
A new additive migration follows 0067; no released migration is rewritten.


Part 682 review follow-up: an existing per-channel emergency slowmode backup
now blocks a second non-zero override. Use global slowmode zero or lockdown
disable to restore the initial saved values before applying a new override.
Global slowmode zero restores saved settings rather than wiping a channel's
pre-existing slowmode value.


Part 682 concurrency follow-up: saved global slowmode backups now carry an
explicit `applying` state until the Discord edit has returned. A concurrent
`lockdown disable` cannot restore and delete the recovery point while that
edit is still in flight. A process interrupted during the external call leaves
the backup fail-closed; after five minutes, a later restore can recover the
saved original values. Completed and ambiguous responses transition the
backup out of the in-flight state, while definite Discord rejection removes
the unused backup. Regression tests cover both the live race and stale-state
recovery.


### Part 683 — persistent member role snapshots

Add an opt-in per-guild persistent-role policy. When enabled, capture a member's currently assignable, non-temporary roles at departure and restore them on rejoin. Exclude @everyone, integration-managed roles, temporary role assignments, roles at or above Calypsa's top role, and roles with administrative/moderation-sensitive permissions. Do not restore roles while a member is quarantined or while the quarantine decision cannot be verified. Persist snapshots in a guild/member-scoped table, keep one latest snapshot per member, provide a staff clear operation, and record capture/restore/configuration/clear audit events. Expose enable/disable/status/clear through prefix and slash commands plus the Dashboard role lifecycle controls. Reuse `roles.manage` and Discord Manage Roles; no broader RBAC grant is introduced.


Part 683 safety follow-up: persistent member-role snapshots now exclude both
the guild's configured quarantine role and the member's historical quarantine
role, including records already marked released. The same exclusion set also
contains temporary-role assignments and is used for both snapshot capture and
rejoin restoration.


Part 683 concurrency follow-up: the rejoin restore path now takes the same
PostgreSQL per-member quarantine advisory lock used by QuarantineService,
rechecks the persisted quarantine status, and holds that transaction through
the Discord role edit. Active, pending, unknown, or malformed states fail
closed. This closes the gap between the initial join-screening check and the
later role reapplication.


Part 683 command compatibility follow-up: the existing `roles persist add|remove|list`
commands remain reserved for staff-managed per-member role mappings (Part 681).
Guild-wide departure/rejoin snapshots use the separate `roles snapshots
status|enable|disable|clear` group in both prefix and slash interfaces, so
the two role lifecycle features do not register duplicate Discord commands.


### Part 684 — fail closed on non-free AI review model IDs

Harden the owner-only `/ai-review` comment parser so it rejects model IDs without the explicit `:free` suffix before returning a parsed request. Add a regression self-test for a well-formed but non-free model ID and retain a separate malformed-command test. Extend the repository test workflow to fail when the parser guard or its regression case is removed. Keep the runtime static model allowlist and second suffix check as independent controls. This remains an internal GitHub Actions engineering-review workflow: no runtime bot command, Dashboard UI, RBAC permission, audit event, or database migration is introduced.


### Part 685 — quarantine-gate staff-managed persisted role reapplication

The staff-managed per-member persisted-role restore path now acquires the same durable per-member quarantine lock used by quarantine assignment and departure-snapshot restoration. Active, pending, unknown, or malformed quarantine states fail closed before staff mappings are read or applied. The transaction remains open through Discord role edits to prevent a concurrent quarantine race. Regression coverage verifies the lock is acquired for normal restoration and that a denied/quarantined member never loads or receives staff-managed role mappings. Prefix/slash commands, help, RBAC, dashboard controls, and schema are unchanged; this is a lifecycle safety correction to an existing feature.


### Part 686 — handle exhausted free AI-review quota without failing CI

The on-demand OpenRouter reviewer now recognizes the provider's explicit `openrouter_free_tier_daily` quota response, posts a clearly labeled skipped-review status to the PR, and exits successfully without retrying an exhausted daily quota or purchasing credits. Other HTTP errors continue to fail normally. A repository CI static contract protects the quota branch and its no-paid-credits status text. This changes only the optional internal reviewer workflow; it does not weaken required application tests or release gates.


### Part 687 — release documentation status correction

The README phase-status marker now reflects the completed Part 686 release verification work. This is a documentation-only consistency correction; no application code, Dashboard behavior, API contract, database schema, or runtime configuration changes are included.


### Part 688 — complete Part 687 release-documentation alignment

Synchronize the README release marker, implementation roadmap and release checklist so the Part 687 documentation correction is recorded consistently. This part is documentation-only and does not change application behavior.



### Part 689 — automated release-documentation consistency guard

Add a CI-discovered regression test that parses the latest numbered roadmap part, checks that the README Phase 16 status marker matches it, and checks that the release checklist contains the same part. Future release parts must update all three tracking documents together.


### Part 690 — close release-history numbering gap

Record Part 688 explicitly in all release-tracking documents and advance the Phase 16 status marker through Part 690. Retain the automated consistency guard from Part 689 so future numbered parts cannot silently leave the README and release checklist behind the roadmap.


### Part 691 — enforce roadmap part ordering and uniqueness

Strengthen the release-documentation regression guard so numbered roadmap parts must be unique and strictly increasing, not merely have a maximum that matches the README. The guard exposed a historical ordering defect where Part 628 preceded Part 627; reorder those two existing entries and preserve their original descriptions. This prevents duplicate headings and out-of-order history from passing CI while the latest marker appears correct. The change is test/documentation-only; no bot runtime, Dashboard/API, RBAC, audit, schema, migration or Railway configuration behavior changes.


### Part 692 — validate permission autocomplete catalogs consistently

Harden the shared RBAC permission autocomplete helper to reject malformed catalog inputs using the same contract as paginated catalog rendering. Keep Discord's 100-character choice-value limit explicit, while retaining longer keys in the full paginated catalog, and replace repeated linear index lookups during ranking with a stable precomputed order map. Add regression tests for string/bytes catalogs, malformed entries, oversized choices and stable ranking. The helper serves slash-command role-permission autocomplete. Prefix and slash permission-catalog commands both use the same canonical catalog and paginated formatter; prefix commands do not expose Discord autocomplete. No database schema, migration, RBAC policy, audit event or deployment variable changes.


### Part 693 — clarify permission-command compatibility scope

Correct the Part 692 integration wording to distinguish slash-command autocomplete from prefix-command parsing. The slash `/role permission` autocomplete uses the hardened shared matching helper; prefix and slash permission-catalog commands share the canonical permission catalog and pagination formatter, but prefix commands do not provide Discord autocomplete. This keeps release verification precise without changing runtime behavior.


### Part 694 — synchronize README release history with the roadmap

The README previously advertised the Part 693 release marker while its numbered release history stopped at Part 690. Add the missing Parts 691–693 summaries and extend the release-documentation regression test to require the latest numbered roadmap part to appear in the README as well as the existing marker/checklist checks. Keep the three release-tracking documents synchronized; no runtime, Dashboard, API, RBAC, audit, schema or migration behavior changes.


### Part 695 — make dashboard rate-limit bucket eviction window-aware

The bounded per-process Dashboard rate limiter previously used the current request's `window_seconds` to decide whether every other key's bucket was expired. If the key cap was reached, a request using a short window could therefore evict an active bucket belonging to a route with a longer window, allowing that route's limit to be bypassed. Store the longest configured window for each key, use the corresponding window during capacity cleanup, and remove the metadata when its bucket is evicted. Add regression tests for mixed-window eviction and metadata cleanup. The change preserves existing endpoint limits and request semantics; no auth/session, RBAC, audit, schema, migration or environment-variable changes.


### Part 696 — synchronize default-branch AI review quota handling

The owner-triggered /ai-review workflow executes the definition on the repository's default branch rather than the development branch. The default-branch copy had missed the free daily quota handling from Part 686, so the exhausted OpenRouter quota still failed the workflow. Restore the explicit openrouter_free_tier_daily handling on the default branch, post a clearly labeled skip comment without paid credits, and preserve failures for unrelated HTTP errors. Update the AI review documentation to explain the default-branch workflow source. Strengthen the development CI static contract to verify that the quota skip is nested in the HTTP 429 handler, occurs before generic provider failure handling, and explicitly states that no paid credits were used. The default-branch validation workflow passed and a live owner-triggered run confirmed the exhausted-quota path exits successfully as a skip. No bot runtime, Dashboard/API, RBAC, audit, database schema or migration behavior changes.


### Part 697 — remove invalid escapes from AI quota status formatting

The default-branch quota-skip handler added in Part 696 emitted Python SyntaxWarning because Markdown backticks were unnecessarily escaped inside a Python string. The backslashes could also appear literally in the posted GitHub status comment. Remove the invalid escapes, add a workflow-validation assertion that rejects backslash-backtick sequences, and compile embedded Python with SyntaxWarning treated as an error. Mirror the guard in development CI so both workflow copies stay safe. The quota decision remains unchanged: only the explicit free daily quota is skipped; unrelated errors still fail, and no paid credits are used. No bot runtime, Dashboard/API, RBAC, audit, database schema or migration behavior changes.


### Part 698 — require latest release checklist completion

The release-documentation guard previously checked that the latest roadmap part appeared in the checklist, but it did not ensure that all tasks in that latest checklist section were complete. Extend the test to extract the latest numbered checklist section and reject any unchecked task in that section. Mark Part 697's default-branch workflow validation and full development CI verification complete based on the successful validation and CI runs. This closes the gap between a part's README/roadmap status and its release checklist. Documentation/test-only; no bot runtime, Dashboard/API, RBAC, audit, schema, migration or Railway configuration changes.



### Part 699 — bound Dashboard guild rate-limit session state

The Dashboard API previously pruned guild cache and lock state mainly after a
successful Discord refresh. Repeated rate-limit responses from distinct
sessions could therefore leave expired cooldown metadata and orphaned locks
resident longer than necessary. Prune stale cache entries, expired cooldowns
and orphaned unlocked locks on every guild-list lookup, including rate-limit
paths. Bound cooldown metadata to 1,000 entries; when capacity is exceeded,
retain the cooldowns with the most time remaining and discard soonest-expiring
entries first. Keep active locks and their queued waiters intact. Add
regressions for expiry, lock safety and the metadata cap. Full Python, Dashboard,
PostgreSQL, security-quality and container CI passed; Bot, API and Dashboard
deployments succeeded. This is an API memory-retention correction: no command
surface, RBAC policy, audit event, frontend behavior, database schema or
migration changes.


### Part 700 — preserve Dashboard guild locks with queued waiters

A follow-up concurrency audit found that asyncio.Lock.locked() is false in the
brief interval after release() wakes a queued waiter and before the waiter
resumes. The Part 699 pruning helper could therefore discard a lock that still
had a queued waiter, allowing a concurrent request to create a second lock for
the same session. Keep lock objects while their waiter queue is non-empty and
add a regression test for this scheduling window. This corrects the Part 699
lock-safety guarantee; no command, RBAC, audit, frontend, schema or migration
behavior changes.



### Part 701 — preserve synced child-channel overwrites during full lockdown

A compatibility audit found a recovery-order hazard in full-server lockdown:
Discord propagates category permission overwrites to synchronized children.
If a category is locked before its children, a child's saved original overwrite
may capture the temporary lockdown state. Process ordinary channels first and
categories last in both prefix and scheduled/Dashboard execution paths. Add a
shared ordering helper and regression coverage. No database schema or migration
change.

### Part 702 — serialize quarantine disable with configuration updates

A concurrency audit found that quarantine `configure()` acquired the
guild-scoped configuration advisory lock, but `disable()` did not. A disable
could therefore race first-time configuration or another settings mutation
without participating in the documented serialization boundary. Make disable
acquire the same transaction-scoped lock before reading the settings row and
add a regression test that verifies lock-before-read ordering. Existing
quarantine RBAC checks, audit events, member-level locks and database schema
remain unchanged. CI, PostgreSQL integration and production verification passed.

### Part 703 — serialize persisted role assignment mutations

A concurrency audit found that persisted-role add used an atomic upsert while
remove queried and deleted the same guild/member/role tuple without sharing a
serialization boundary. Both mutations now acquire the same PostgreSQL
transaction-scoped advisory lock before accessing the row. The lock remains
held in the shared SQLAlchemy AsyncSession transaction until the mutation and
audit write commit. Regression coverage verifies the deterministic lock key
and lock-before-query ordering. Python 3.11/3.12/3.13, PostgreSQL integration,
Dashboard tests/build, security-quality and container CI passed. Railway Bot,
API and Dashboard deployments succeeded; bot and API startup were verified.
Existing audit events, command interfaces, RBAC and schema remain unchanged.



### Part 704 — make PostgreSQL backup retention compatible with Backblaze B2 versioning

Backblaze B2 S3-compatible buckets are always versioned; the API reports
versioning as enabled and does not support disabling it. The previous backup
worker rejected every B2 upload for this reason, so no encrypted database
backup could ever complete. Enumerate all object versions, include noncurrent
versions in the storage safety calculation, and prune expired backups by exact
key plus VersionId only after a new encrypted object has passed full remote
SHA-256 verification. Preserve the fail-closed storage cap and never delete
existing recovery points before the replacement upload is verified. Add
regression coverage for version-aware retention and hidden-version capacity.
Compatibility pass: no command/prefix/slash, help, RBAC, audit, Dashboard/API
contract, database schema, migration or service-lifecycle changes; the existing
single-flight bot backup scheduler remains the only caller.




### Part 705 — audit Railway Agent coordination and production state

After Part 704, recheck the repository default/production branch, open pull requests, CI, Railway production health, billing and the currently exposed Railway Agent MCP surface. `main` remained the production source; no open PRs were present at audit start; Tests workflow run #3049 on commit `917e195aacf56b64a291b4550d19c9134c8c6f94` passed. Bot, API, Dashboard and PostgreSQL were online; Bot/API/Dashboard deployments were SUCCESS; no pending work, recent failures, warnings or critical notifications were reported. Trial current/projected bill was $0, credits were $3.95, and Agent/VM usage was $0. Model listing and historical task inspection were available, but no task-launch operation was exposed; no task was dispatched and issue #172 remained open pending a real dispatch/instruction-adherence test. Documentation-only; no runtime, DB, migration, command, RBAC, audit or Dashboard/API contract changes.

### Part 706 — document Railway Cloud Agent dispatch support clarification

Railway support confirmed that `run-cloud-agent-task` exists on its hosted MCP
server and is the only operation that starts a new Cloud Agent, but it is absent
from this ChatGPT session. Task creation is billable; Railway CLI and public API
dispatch alternatives are billable as well. Do not use those alternatives as a
silent workaround. Preserve credits and keep issue #172 open until direct MCP
dispatch is available and a real agent task demonstrates that the repository
instructions and shared GitHub handoff process are followed. This is a
coordination/documentation part only; no bot runtime, commands, permissions,
audit behavior, database schema/data, Dashboard UI/API or Railway resources
were changed. The support clarification, CI/review evidence and production
verification are recorded in the shared agent memory and coordination log.

### Part 707 — preserve security alert cooldowns during event-window eviction

The bounded process-local security tracker now evicts burst-window history
without deleting the corresponding independent alert cooldown. This prevents
key-pressure traffic from prematurely resetting anti-raid/anti-nuke alert
suppression. Both state maps remain independently bounded. Regression tests
cover the eviction/cooldown interaction, exact expiry, cleanup, bounds and
input validation. No automatic moderation, command surface, RBAC, audit event,
Dashboard/API contract, database schema, migration or service lifecycle
changes.


### Part 708 — improve security audit actor attribution during action bursts

Increase the bounded Discord audit-log lookup from six to twenty recent entries so bursts of unrelated structure events do not hide the matching actor record. Preserve the 15-second recency boundary and existing permission/error behavior. Regression coverage proves lookup beyond the former cap and rejection of stale entries. No automatic moderation, command surface, RBAC, audit schema, database, API/Dashboard contract or lifecycle changes. All seven CI jobs passed; all four Railway production services reached SUCCESS and Bot login was confirmed.


### Part 709 — prevent replay of approved massban jobs after uncertain delivery

Approved Dashboard massban execution is an external Discord side effect. Register `massban_execute` in the scheduler's external-effect job set so the worker persists its delivery-start marker before banning and moves an expired started lease to `delivery_unknown` rather than automatically replaying the batch. Extend the existing lease-expiry regression matrix to cover this handler. PR #190 and post-merge CI passed all seven jobs; production Bot, API and Dashboard deployments reached SUCCESS. No command surface, prefix/slash parity, RBAC policy, approval workflow, audit schema, database migration, API/Dashboard contract, or service lifecycle changes.


### Part 710 — quarantine uncertain approved massban execution outcomes

A follow-up audit found that approved massban execution could throw after Discord accepted a target ban but before the per-target result was durably recorded. Add `MassbanExecutionOutcomeUnknown` for execution-stage transitions that may have occurred, preserve it through `ScheduledJobWorker`, and classify it as `delivery_unknown` rather than a retryable failure. Ordinary approval/preflight `MassbanApprovalError` remains a terminal `SchedulerError`. Keep the two-person approval workflow and reviewer permissions unchanged. Add a bidirectional invariant test requiring worker handlers and external-effect job types to remain synchronized, plus regression coverage for ambiguous persistence errors, terminal preflight rejection, and no automatic reclaim. No schema, migration, command, RBAC, audit-contract, or API change.

### Part 711 — preserve Dashboard audit-filter keyboard focus during requests

Keep the audit Apply/Clear/Refresh controls focusable while loading by using `aria-disabled` and a matching visual busy style. Preserve explicit `auditLoading` guards in Apply/Refresh and Clear to block overlapping requests, and add a deferred-response regression test proving repeated activation does not create duplicate requests while keyboard focus remains on the active action. No API contract, permission, audit persistence, database, or service lifecycle change.


### Part 712 — redact credentials embedded in scheduled-job diagnostic URLs

Harden the shared scheduler diagnostic sanitizer to remove URL userinfo (including percent-encoded credentials) from database, Redis and HTTP-style connection strings before persistence. Preserve scheme, host, port and path for useful troubleshooting. Extend the existing failure-diagnostic persistence regression to cover PostgreSQL and Redis URLs while retaining token/secret redaction checks. No command, prefix/slash, help, RBAC, audit semantics, schema/migration, API/Dashboard contract or service lifecycle changes.

### Part 713 — preserve the latest Dashboard server selection during list refresh

A server-list refresh must not restore a guild ID captured by an older render after the user has selected another guild while the request is pending. Track the latest selection and request generation, reload the workspace only if selection is unchanged, and still clear access that the refreshed list revokes. Add a deferred-response regression test. No bot command, prefix/slash, help, RBAC, audit, API schema, database migration, or service lifecycle changes. PR #196 merged as `ed6aae381d15348af6a9b8e4cf698ea971c2c4e4`; merged-main CI run #52313943118 passed. The fix is included in the current `main` production release. Railway production health currently reports Bot, API, Dashboard and PostgreSQL online (4/4 services, one running replica each, zero warnings/criticals and zero recent failures).

### Part 714 — use the supported discord.py message deletion API

AutoMod, honeypot, sticky refresh, starboard-threshold cleanup, and starboard source cleanup passed an unsupported `reason=` keyword to `discord.Message.delete()`. discord.py 2.7.1 accepts only `delay`, so those paths raised `TypeError` instead of deleting messages. Starboard source cleanup also called `.delete()` on the coroutine returned by `fetch_message()` without awaiting the fetch. Use the supported no-argument delete method and await the message fetch before deletion. Add strict-signature regression coverage across all five paths. Preserve existing failure classification, incident/audit persistence, honeypot fail-closed command blocking, cooldown behavior, and starboard projection cleanup. PR #199 merged as `772bed5222a88ca29226555f6736c7fe8b577c56`; CI #52316541906 passed all 7 jobs, review found no actionable issues, and production Bot/API/Dashboard deployments were verified healthy. No commands, prefix/slash parity, help, RBAC policy, database schema, API/Dashboard contract, or lifecycle behavior changes; discord.py's `Message.delete()` wrapper does not expose an audit-log reason parameter.

### Part 715 — restore actual line breaks in prefix command responses

Three prefix command responses used double-escaped `\\n` string literals, so Discord displayed literal backslash-n characters instead of line breaks: private moderation case notes, structure-recovery completion warnings, and pending schedule requests. Replace them with actual newline escapes and add an AST-based regression guard for those three command callbacks. The corresponding slash-command responses already used real newlines and remain unchanged. No permission, audit, database, API/Dashboard contract, or lifecycle behavior changes.


### Part 716 — synchronize Part 713 release documentation

Reconcile the Part 713 Dashboard server-selection race closeout across README, roadmap, release checklist and shared agent handoff files. PR #196 merged as `ed6aae381d15348af6a9b8e4cf698ea971c2c4e4`; merged-main CI #52313943118 passed and Railway production currently reports all four services online with no warnings or recent failures. Documentation-only; no application code, database data, configuration or service resources changed.


### Part 717 — fail closed when security alert cooldown capacity is exhausted

A security review found that the bounded alert-cooldown map evicted its oldest entry when full. Under high-cardinality key churn, this could discard a still-active anti-raid, anti-nuke or honeypot cooldown and allow a duplicate alert before the configured expiry. Reclaim expired cooldown entries before admitting a new key; when every slot is still active, fail closed by suppressing the new alert rather than evicting active security state. Preserve independent event-window eviction and bounded memory. Regression coverage verifies active cooldowns survive capacity pressure, existing keys remain suppressed until expiry, and expired entries free capacity. The three bot call sites already treat False as suppression; honeypot message deletion remains enforced before alert delivery. No command, prefix/slash parity, help, RBAC, audit schema, database, API/Dashboard contract or service lifecycle change. PR #204 merged as `0028b719d146945774a90cea05d0e0041e1780bf`; PR CI run #52322498184 and post-merge CI run #52322925133 both passed all 7 jobs, including Python 3.11/3.12/3.13, PostgreSQL integration, Dashboard build, security-quality and container builds. Gemini and Nemotron reviews succeeded. Railway Bot `8655f939-6f95-496a-b597-097dc058c0c2`, API `013ff2c9-55b9-4758-84c9-1178fee53bac`, and Dashboard `1bd74021-c7b3-421a-821e-b5f2c2aba94a` all reached SUCCESS; PostgreSQL `6127b4c1-fd8f-4807-91e6-023b75f6f1e8` remains SUCCESS. Environment health: 4/4 services online, one replica each, zero warnings/criticals, zero recent failures and no pending work.


### Part 718 — restore omitted release-history entry

A release-history audit found that Part 705 had been completed in documentation PR #181 (`f86613fb56aaaee29b8387af23c0cbfdcc09b4b4`) and remained recorded in shared agent memory/coordination, but was absent from the README, implementation roadmap and release checklist. Restore its verified production/Agent coordination audit record in chronological order and add this documentation-consistency guard closeout. No runtime code, database, secrets, Railway configuration or service changes. Original Part 705 docs PR #181 merged as `f86613fb56aaaee29b8387af23c0cbfdcc09b4b4`. Part 718 PR #208 merged as `da482673663cf1810b6e54584edc6072037a55c9`; PR CI #52324662561 and post-merge CI #52325028758 passed all seven jobs, with Gemini and Nemotron reviews successful. Railway Bot `f093e420-ebe8-4e0b-89a6-f2a3be58f96c`, API `8bc43c4a-a19f-40f8-92d8-5cf85e8c4aff`, Dashboard `423f2517-4b59-4f1e-81a0-c215f6dd87fa`, and PostgreSQL `6127b4c1-fd8f-4807-91e6-023b75f6f1e8` all reached SUCCESS; production health is 4/4 online with zero warnings/criticals or recent failures.


### Part 719 — repair the slash quarantine-disable service contract

A compatibility audit found that the `/quarantine disable` slash adapter passed `guild.id` and `actor.id` into `QuarantineService.disable()`, whose contract requires `discord.Guild` and `discord.Member` objects. This could raise an attribute error before the intended RBAC/configuration logic ran. Pass `guild, actor` to match the prefix adapter and add a regression guard preventing the raw-ID call from returning. Preserve the service's existing `automod.manage` check, actor-attributed audit event, guild-scoped transaction lock and persistence behavior. No command semantics, database schema/migration, API/Dashboard contract or service lifecycle changes beyond repairing the slash adapter.

Part 719 closeout: code PR #212 merged as `fa038307f9a0732fc4c07bbecdf5807da57c9ef3`; PR CI #52326596097 and post-merge CI #52326944159 passed all seven jobs, with Gemini and Nemotron reviews successful. Railway Bot `ed79939b-ae9c-4d52-8267-4a6a51ed85f6`, API `61b69d89-3877-4cce-ad72-be66509ac23c`, Dashboard `fe08a374-2098-41ab-9383-3b0ca4c06ee5`, and PostgreSQL `6127b4c1-fd8f-4807-91e6-023b75f6f1e8` reached SUCCESS; all four services were online with zero warnings/criticals or recent failures.


### Part 720 — align slash quarantine-disable error handling with prefix

After Part 719 corrected the slash adapter's Guild/Member arguments, a second compatibility gap remained: `QuarantineError` was not caught in the slash callback. The prefix command and slash setup/release adapters translate this domain error into actionable user feedback. Catch `QuarantineError` and send the same `Action denied: ...` response ephemerally, preserving the existing success response and all service-side `automod.manage`, audit, transaction-lock and persistence behavior. No schema/migration/API/Dashboard/lifecycle changes.


Part 720 closeout: PR #214 merged as `b401b67b32f78e9cfc028a3b2173b8af31a43c29`; PR CI #52328360880 passed all seven jobs, and Gemini review reported no actionable findings. Railway Bot `1b08d622-34ec-4857-8c47-7af12fb54456`, API `67e0b5b0-5166-4c05-a554-7080354115ff`, Dashboard `ee556a95-889b-412b-9eea-d822add78c93`, and PostgreSQL `6127b4c1-fd8f-4807-91e6-023b75f6f1e8` all reached SUCCESS; 4/4 services online, one replica each, zero warnings/criticals, zero recent failures and no pending work.


### Part 721 — repair slash security allowlist removal actor attribution

A prefix/slash contract audit found that the prefix command called `SecurityService.remove_allowlist(guild.id, target.id, actor.id)`, but the slash adapter discarded the actor and supplied only guild/member IDs. The service requires the actor ID for validation and actor-attributed audit logging, so `/security allow remove` raised `TypeError`. Pass `actor.id` from the slash context and add a regression guard. Preserve the existing `security.manage` RBAC check, guild-scoped allowlist lock, audit event and persistence. No schema/migration, API/Dashboard or lifecycle changes.


### Part 722 — quarantine ambiguous slash structure-recovery outcomes

A safety-critical prefix/slash mismatch was found in structure recovery. The prefix command classifies external Discord errors and preserves the snapshot as recovering when the create outcome is ambiguous. The slash command instead called record_failure with the default outcome_unknown=False, making the snapshot available for another attempt. If Discord created the structure but the response was lost, a retry could create a duplicate. The slash adapter now uses recovery_outcome_is_ambiguous(), passes outcome_unknown, and gives explicit no-retry guidance for unknown outcomes; definite rejections remain retryable. Preserve the existing reconciler and recovery state machine. No schema/migration, RBAC, audit, API/Dashboard or lifecycle redesign.


Part 721 closeout: PR #216 merged as `70d55290ddbd799cccff9b5327d5c93b6e97b7eb`; PR CI #52329566279 and post-merge CI #52330062665 passed all seven jobs, and Gemini review found no actionable issues. Part 722 closeout: PR #220 merged as `e9e6cedc86d1e0c6853c3b570cef29ec8d932030`; PR CI #52330253898 and post-merge CI #52330736006 passed all seven jobs, and Gemini review found no actionable issues. Railway after Part 722: Bot `881da08f-5d46-4cc4-bf5f-0d869f860558`, API `3619618b-0041-4677-b070-854c0a79400c`, Dashboard `d29df9fa-7ef2-47e0-b332-456ad17adc8e`, PostgreSQL `6127b4c1-fd8f-4807-91e6-023b75f6f1e8` all SUCCESS; 4/4 online, one replica each, zero warnings/criticals, zero recent failures and no pending work.


### Part 723 — preserve actor attribution in slash role lifecycle removals

A compatibility audit found two slash adapters discarding the actor even though their prefix counterparts pass it: disabling autorole called `clear_autorole(guild.id)` and removing a reaction-role mapping called `remove_reaction_role(guild.id, message_id, emoji)`. Both service methods accept optional actor IDs and persist audit events, so slash invocations were recorded with `actor_id=None`. Pass `actor.id` in both adapters and add regression guards. Preserve `roles.manage`, guild-scoped locks, audit event types, and persistence; no schema/migration, API/Dashboard or lifecycle redesign.


### Part 724 — align slash ticket creation cleanup and audit with prefix

A lifecycle-safety audit found that slash ticket creation created a Discord channel and then persisted the ticket, but its broad exception handler only logged and returned a generic error. Unlike the prefix adapter, it did not delete the newly created channel on DB/message failure, did not distinguish an open-ticket IntegrityError race, did not record cleanup-failure audit events, and did not emit the successful ticket_opened audit event. The slash adapter now defers the interaction, cleans up only the channel created by the failed invocation, reports duplicate-open races, records actor-attributed cleanup-failure and ticket-opened audit events, and provides the channel ID for manual reconciliation if cleanup fails. Preserve ticket permission overwrites, actor ownership and DB constraints. No schema/migration or Dashboard/API contract changes.


### Part 725 — make slash ticket closure transcript-safe

A lifecycle/data-retention audit found that slash ticket closure archived only a short inline excerpt of message text, omitted attachments and embeds, silently skipped an unavailable configured archive channel, closed the database ticket anyway and deleted the source channel. The prefix adapter instead builds a complete transcript, archives it as an idempotent text file, and leaves the ticket open if the archive channel is unavailable or Discord rejects archival. The slash adapter now follows that safety ordering, includes attachment metadata and serialized embeds, checks the archive destination, emits actor-attributed ticket_closed audit, and deletes the channel only after archive and DB closure succeed. If channel deletion fails after closure, it reports the ID for manual cleanup without reopening the ticket. No schema/migration or API/Dashboard contract changes.


Part 723 closeout: PR #223 merged as `01e384440d1b67a570df19a323ec33e29de80e01`; PR CI #52331627170 and post-merge CI #52332247193 passed all seven jobs; Gemini review found no actionable findings. Part 724 closeout: PR #225 merged as `6b84ebe2efe32851a50ad1a28d08d680807d9cb0`; PR CI #52333098634 and post-merge CI #52333604364 passed all seven jobs; Gemini review found no actionable findings. Part 725 closeout: PR #227 merged as `189d535d4040238fb976401f67d3deb564acff75`; PR CI #52334102682 and post-merge CI #52334626598 passed all seven jobs; Gemini review found no actionable findings. Final Railway production deployment for the combined main state: Bot `93dd887b-3d65-48a2-a98f-75000365a072`, API `8723d417-cd0f-48e9-9364-db97307f6ffd`, Dashboard `19bc7cf0-09b3-42fc-954a-edc437064fa3`, PostgreSQL `6127b4c1-fd8f-4807-91e6-023b75f6f1e8` all SUCCESS; 4/4 online, one replica each, zero warnings/criticals, zero recent failures and no pending work.


### Part 726 — complete shared ticket transcript and deletion-failure audit parity

The previously interrupted ticket-close parity PR #218 contained useful integration work beyond the Part 725 safety repair. Port its shared `build_ticket_transcript()` helper and use it from both prefix and slash adapters to prevent transcript serialization drift. Add helper-level tests for escaped mentions, attachment metadata/URLs, embed serialization and long content without truncation. Also mirror the prefix adapter's actor-attributed `ticket_channel_delete_failed` audit event in the slash adapter. Preserve Part 725's archive-before-close, marker idempotency, archive-failure protection and post-close deletion ordering. No schema/migration, RBAC, API/Dashboard or lifecycle redesign.


Part 726 closeout: PR #228 merged as `26a313b3525a5696206e702f4e4ae6cac546d46a`; PR CI #52336180248 and post-merge CI #52336694292 passed all seven jobs, with Gemini review reporting no actionable findings after the @everyone/@here escaping coverage was added. The useful unfinished changes from PR #218 / issue #217 were ported: shared transcript formatter used by both prefix and slash, helper-level tests for mention escaping/attachments/embeds/long content, and slash ticket_channel_delete_failed audit parity. PR #218 was closed as superseded without deleting its branch. Railway Bot `69a54902-28e7-45ad-a8ff-e9ca1074298c`, API `244bdfc0-2f8c-4003-8611-67811eead9c3`, Dashboard `53c391b3-e3b8-4ebd-9509-04207737cb87`, PostgreSQL `6127b4c1-fd8f-4807-91e6-023b75f6f1e8` all SUCCESS; 4/4 online, one replica each, zero warnings/criticals, zero recent failures and no pending work.


### Part 727 — reconcile shared agent memory and release state (Phase 16 Release Verification)

- [x] Re-read repository instructions, shared memory, coordination log, README, roadmap and release checklist from `main` before editing.
- [x] Reconcile the shared-memory release counter with the completed Parts 720–726 and current README state.
- [x] Replace stale Railway Cloud Agent availability claims with verified automation/task evidence: automation disabled; Claude Sonnet 5.6 task attempts failed with HTTP 402 Agent usage limit reached.
- [x] Preserve issue #172 as open and blocked until an actual Cloud Agent task completes the shared-memory onboarding acceptance test.
- [x] Pass PR CI #52398156349 and post-merge CI #52398491897 (7/7 jobs each); Gemini review found no actionable findings.
- [x] Merge PR #230 as `77e61834f2bc1702a071b21173db36c74fa8c3a6`.
- [x] Deploy and verify Bot `99fa75b1-b0a4-4612-b6a4-a28999618b5f`, API `109dc2fd-436c-46a9-9b98-3e67035fe2c6`, Dashboard `ea989713-778f-411d-8a0e-aaf9a25c676e`, PostgreSQL `6127b4c1-fd8f-4807-91e6-023b75f6f1e8`; all SUCCESS, 4/4 online, zero warnings/criticals/recent failures, no pending work.


### Part 728 — Invite-fetch failure isolation

- [x] Move Discord invite metadata fetches inside the best-effort exception boundaries for member attribution and guild snapshot synchronization.
- [x] Ensure unexpected invite-fetch failures cannot abort the remaining member-join lifecycle.
- [x] Preserve unavailable-data behavior, confirmed-only attribution, ambiguity handling, monotonic snapshot counts and guild isolation.
- [x] Add regression coverage for both helper paths.
- [x] Verify no command/RBAC/audit/API/Dashboard/schema/lifecycle contract changes beyond protecting the existing member-join lifecycle.
- [x] Pass PR and post-merge CI (7/7 jobs each), Gemini and Nemotron reviews, and production deployment/health verification.

Production: Bot `018bb28f-8ac6-458d-be95-83b0b36021fa`, API `f0baab75-a048-4bec-bc60-3510f06a88d0`, Dashboard `7712ff0f-b850-4c10-9b70-145aa0a7dba2`, PostgreSQL unchanged `6127b4c1-fd8f-4807-91e6-023b75f6f1e8`; all SUCCESS and 4/4 services online.
### Part 729 — keep all new-member role assignment paths behind quarantine safety

The member-join lifecycle now gates snapshot restoration, autorole and staff-managed persisted-role restoration on a successful quarantine screening result. The autorole path acquires the same member-scoped quarantine lock as persistent-role restoration and holds it through the Discord role edit, preventing autorole from racing quarantine assignment. Regression coverage verifies quarantined autorole denial, lock lifetime and member-join gating. Prefix/slash commands, help, RBAC, audit semantics, API/Dashboard contracts and database schema are unchanged.

PR #236 merged as `b96977181ea6c735ecb64bfd6ed4ee1e35179bb7`. PR CI #52521772184 and post-merge CI #52522183870 passed all seven jobs; Python 3.11/3.12/3.13 each passed 1,517 tests with 39 PostgreSQL-only tests skipped in the non-PostgreSQL suite. Gemini 3.5 Flash-Lite and Nemotron 3.5 Lightning reviews found no blocking or actionable remediation.

Production: Bot `22b746ce-6344-4b8c-97be-e83cba2719f9`, API `9edd747a-52cb-497b-a646-6f46eb5b69b0`, Dashboard `a901529f-9997-4512-a1fd-6be9697b1f4e`, PostgreSQL unchanged `6127b4c1-fd8f-4807-91e6-023b75f6f1e8`; all SUCCESS, 4/4 online, one replica each, zero warnings/criticals/recent failures and no pending work. Runtime confirmed bot database connection, Discord login, 2 guilds, scheduler startup and encrypted backup upload; API healthcheck succeeded and Dashboard `/health/ready` returned HTTP 200. No traceback or application ERROR messages were found in the new Bot/API/Dashboard deployments.


### Part 730 — fail closed when enabled quarantine cannot be enforced

- [x] Preserve the existing `quarantine_failed` audit event when the configured quarantine role is missing, Calypsa lacks Manage Roles, or the role is above Calypsa's highest role.
- [x] Raise `QuarantineError` after the audit commit so the existing `on_member_join` fail-closed handler skips snapshot restoration, autorole and staff-managed persisted-role restoration.
- [x] Add regression tests for all three enforcement prerequisite failures and assert no Discord role assignment occurs.
- [x] Compatibility review: prefix/slash commands, help/usage, RBAC, audit event schema, database schema/migrations, API/Dashboard contracts and worker lifecycle remain unchanged; Part 729's quarantine gate consumes the propagated failure.
- [x] Code PR #239 merged as `e1f02d7025de7ff5f636ad3ab10a0934ed94aac9`; PR CI #52528295590 and post-merge CI #52528621502 passed all seven jobs. Python 3.11/3.12/3.13 each passed 1,520 tests with 39 PostgreSQL-only tests skipped in the unit matrix; PostgreSQL restore integration passed. Gemini and Nemotron review jobs succeeded without actionable findings.
- [x] Code deployments Bot `524f689d-f350-4475-af6f-9b5718682010`, API `dc90862b-539a-46a1-a3a2-41c2e2a6baed`, Dashboard `18bc3ef9-e747-41e2-966e-c66e19718b8b`, PostgreSQL unchanged `6127b4c1-fd8f-4807-91e6-023b75f6f1e8` all SUCCESS. Docs PR #240 deployments Bot `e812556d-5cfa-47a7-ace8-3ac36e10713e`, API `1c6ae18e-bc17-4724-ab06-e9ef6cde2089`, Dashboard `50511685-9a09-4986-a10e-128337d02b7d`, PostgreSQL unchanged; all SUCCESS. PR CI #52529488110 and post-merge CI #52529902206 passed 7/7; Gemini and Nemotron reviews succeeded. Final production state after Part 731 documentation reconciliation (PR #244): Bot `a7aa53e6-7147-45a9-a43b-f9d8ed11ac19`, API `9785cee6-48a2-4531-81f5-5268a2f595f7`, Dashboard `7f163376-8840-4d8b-98b9-f27cb3cf2a16`, PostgreSQL unchanged `6127b4c1-fd8f-4807-91e6-023b75f6f1e8`; all SUCCESS, 4/4 online, one replica each, zero warnings/criticals/recent failures, no pending work.
- [x] No database data, backups, branches, services or existing database records were deleted.


### Part 731 — block role grants after definite quarantine assignment rejection

- [x] Preserve the durable `failed` quarantine record and existing `quarantine_failed` audit event when Discord rejects role assignment with Forbidden or a non-ambiguous 4xx response.
- [x] Raise `QuarantineError` after commit so the existing member-join fail-closed handler suppresses snapshot restoration, autorole and staff-managed persisted-role restoration.
- [x] Preserve ambiguous outcomes as `unknown`, successful outcomes as `active`, and retry only on a later distinct join while the policy remains enabled.
- [x] Add regression coverage for Forbidden and definite 4xx rejection, verifying the failed record, audit reason and absence of a successful return.
- [x] Compatibility review: no prefix/slash commands, help/usage, RBAC, audit event schema, DB schema/migrations, API/Dashboard contracts or worker lifecycle changes.
- [x] Code PR #242 CI #52530046540 passed all seven jobs; Gemini and Nemotron reviews succeeded without actionable findings. Post-merge CI #52530426314 passed all seven jobs.
- [x] Production code deployments Bot `be788d46-0c70-4a7f-9b08-6633dd3155ba`, API `73610245-1b61-49a9-b037-cd4a4fd0d7e7`, Dashboard `1c224ffe-a7b5-4f4b-a459-1f1aea0e95b7`, PostgreSQL `6127b4c1-fd8f-4807-91e6-023b75f6f1e8` reached SUCCESS. Production docs rollout (PR #243): Bot `c8e9250c-c3de-4f31-9ee9-4c259998e5ab`, API `7536485b-fd3e-4138-8b0f-3d757beb0f34`, Dashboard `87b90827-7522-438e-9acb-106b6f952e4a`, PostgreSQL unchanged `6127b4c1-fd8f-4807-91e6-023b75f6f1e8`; all SUCCESS. Final health: 4/4 online, one replica each, zero warnings/criticals/recent failures, no pending work.
- [x] No data, backups, branches, services or database records deleted.


### Part 732 — temporary-role grant, rollback and expiry coordination

- [x] Persist/update the expiry row before the Dashboard worker calls Discord; share a PostgreSQL transaction advisory lock between grant, failed-grant rollback and expiry processing.
- [x] Recheck the expiry row under the same lock before Discord role removal, preventing an extension from racing an expiry worker.
- [x] Retain expiry tracking for ambiguous Discord 408/5xx/missing-status outcomes; on definite rejection restore the previous expiry/actor or remove only a first-time record.
- [x] Record `temporary_role_grant_failed` separately from actual expiry; recheck Dashboard `roles.manage` at execution and reject bot/server-owner targets.
- [x] Regression coverage: 1,537 passed / 40 skipped on Python 3.11/3.12/3.13; PostgreSQL integration proves grant/expiry advisory-lock coordination across sessions. PR #247 and follow-up #248 plus post-merge CI #52541132315/#52542248568 passed 7/7; Gemini and Nemotron reviews succeeded.
- [x] Production deployments Bot `be715155-6a6b-45e0-ad1e-20f8f14c58da`, API `f8f40a86-794b-44c7-aa76-61220dff09db`, Dashboard `03d0f3a9-401d-4f4f-b86d-16d1c68a92b3`, PostgreSQL unchanged all SUCCESS at the code rollout. No schema/migration or Dashboard API contract change.

### Part 733 — protect pre-existing permanent roles from temporary expiry

- [x] Reject prefix/slash/Dashboard temporary-role grants when the member already has the role but no tracked temporary expiry exists.
- [x] Continue allowing new assignments and extensions of an existing tracked temporary grant.
- [x] Return a clear ephemeral slash-command response; Dashboard worker enforces the same policy before creating or extending expiry tracking.
- [x] Regression tests: 1,543 passed / 40 skipped on Python 3.11/3.12/3.13; PostgreSQL restore integration, Dashboard build, security-quality and container builds passed. PR #250 CI #52542442179 and post-merge #52542876868 passed 7/7; Gemini and Nemotron reviews succeeded.
- [x] Production deployments Bot `cbfbd09f-bcb7-466b-bdd1-48cc09f3ade5`, API `7b49464b-22c9-43a9-833c-326cd62e5ec8`, Dashboard `8d1dccbe-2a45-46ff-a327-6537ae2f0ac0`, PostgreSQL unchanged `6127b4c1-fd8f-4807-91e6-023b75f6f1e8` all SUCCESS; 4/4 online, zero warnings/criticals/recent failures, no pending work. API and Dashboard readiness verifiers passed; Bot login/2-guild/scheduler/backup and zero runtime-error logs verified.
- [x] No schema/migration, prefix/slash syntax, help/usage, RBAC key, audit schema or Dashboard API contract changes. No data, backups, branches, services or existing records deleted.

### Part 734 — make temporary-role expiry deletion concurrency-safe

- [x] Capture the observed expiry version before waiting for the shared guild/member/role PostgreSQL advisory lock; re-read under `FOR UPDATE` and delete only if the exact version is unchanged.
- [x] Pass the observed expiry from the expiry worker; retain the lock through Discord role removal and record deletion.
- [x] Roll back on stale-version/zero-rowcount exits and on unexpected query/delete/audit/commit errors; handle task cancellation by rolling back and re-raising, without catching process-level exits.
- [x] Add SQLite unit coverage for stale timer preservation and query failure/cancellation rollback; add PostgreSQL cross-session integration coverage proving a concurrent extension wins, stale deletion returns false, and the advisory lock is released.
- [x] Compatibility pass: no prefix/slash command, dynamic help/usage, RBAC, audit-event semantics, schema/migration, API/Dashboard contract or service lifecycle changes.
- [x] PR #253 merged as `a063a838895d6918833fb7ed5f397d5fa3ce0aba`; follow-up PR #254 merged as `ecb0f816dcb641223d0467c5bf23cf98e6ed051e`. PR CI #52547590117 and #52549049739, post-merge CI #52548067139 and #52549511629 passed 7/7. Python 3.11/3.12/3.13 each passed 1,546 tests / 41 skipped; PostgreSQL role-lifecycle concurrency suite passed 6/6. Gemini and Nemotron reviews completed; actionable review feedback was addressed before final merge.
- [x] Production deployments Bot `ccbb31eb-9b5d-437c-8165-830129bef4c9`, API `14b58d83-3ab5-4342-a53d-ddd602c4509d`, Dashboard `61752030-ab5f-4847-8685-bd35b898fd30`, PostgreSQL unchanged `6127b4c1-fd8f-4807-91e6-023b75f6f1e8`: all SUCCESS, 4/4 online, one replica each, zero warnings/criticals/recent failures and no pending work. API and Dashboard readiness verifiers passed; Bot temporary-role worker verifier observed zero cleanup-failure matches over 60 seconds.
- [x] No data, backups, branches, services or existing database records deleted.


### Part 735 — temporary-role failed-grant rollback lock cleanup

#### Phase 16 — Release Verification

- [x] Ensure `cancel_temporary_role_grant()` rolls back and returns `False` when its expected expiry version is stale after acquiring the shared assignment lock.
- [x] Ensure query, mutation, audit, commit failures and task cancellation roll back and re-raise, releasing the transaction-scoped advisory lock for reusable sessions.
- [x] Preserve successful rollback semantics, including restoration of a prior expiry timestamp and granting actor.
- [x] Test stale-version, unexpected query failure and cancellation paths; Python 3.11/3.12/3.13 each passed 1,549 tests / 42 skipped; PostgreSQL integration passed.
- [x] Compatibility pass: temporary-role prefix/slash/Dashboard paths, expiry worker, shared advisory lock, audit event, RBAC, help/usage and service lifecycle remain consistent.
- [x] No schema/migration or public API/command contract changes.
- [x] PR #258 merged as `dbee5d4d86e232344dbaee2735276c061f4971c1`; CI #52554724317 passed 7/7; Gemini and Nemotron reviews completed, feedback addressed.
- [x] Post-merge release-documentation guard exposed a missing canonical numbered Part 735 heading; follow-up docs PR #259 merged as `c6cfb1b1905be8a9016161555b9efc03c6b34b08`. PR CI #52556969303 and post-merge CI #52557465796 passed 7/7, including the previously failing roadmap/checklist/README consistency assertion.
- [x] Railway Bot `5ca37cd3-7c9c-465c-a133-e4beb768806b`, API `47cbed6a-4ea1-4110-9466-55897157608b`, Dashboard `e64eea6a-fc81-4981-98c7-a54db0cc9a6f`, PostgreSQL unchanged `6127b4c1-fd8f-4807-91e6-023b75f6f1e8`: all SUCCESS, 4/4 online, zero warnings/criticals/recent failures and no pending work.
- [x] API and Dashboard readiness verifiers returned HTTP 200 with database connected; Bot runtime verifier found zero ERROR/Traceback matches over 60 seconds.
- [x] No data, backups, branches, services or existing database records deleted.


### Part 736 — cancellation-safe structure recovery outcome audit

#### Phase 16 — Release Verification

- [x] Catch `asyncio.CancelledError` during the Discord structure restore/mark-recovered window, persist `structure_recovery_outcome_unknown`, keep the snapshot `recovering` for manual reconciliation, then re-raise cancellation.
- [x] Add regression coverage proving cancellation propagation, durable unknown-outcome audit, and preservation of the recovery lock.
- [x] Python 3.11/3.12/3.13 each passed 1,550 tests / 42 skipped; PostgreSQL restore integration, Dashboard build, security-quality and container builds passed.
- [x] Gemini 3.5 Flash-Lite and Nemotron 3.5 Lightning independent reviews found no actionable findings.
- [x] Compatibility pass: existing prefix/slash structure-recovery commands, help/usage, RBAC, audit event contract, scheduler worker lifecycle, manual recovery reconciliation, API/Dashboard contracts and services remain aligned; no schema/migration or public API change.
- [x] Code PR #262 merged as `be16ce386d28192e157e67385e6c987211b92f29`; PR CI #52560013055 passed 7/7 jobs.
- [x] Post-merge CI #52560398485 passed 7/7 jobs. Railway Bot `ed493a9b-b6a0-4002-8870-4b9ffb8e00ab`, API `ec7e9bb2-c7eb-4f28-b7c9-d1ab8f2ab684`, Dashboard `2d5aad3e-292d-449a-b1f2-deb8ca31388c`, PostgreSQL unchanged `6127b4c1-fd8f-4807-91e6-023b75f6f1e8`: all SUCCESS; 4/4 online, zero warnings/criticals/recent failures. API readiness HTTP 200 with DB connected; Dashboard readiness HTTP 200; Bot logged in, connected to 2 guilds, started scheduled worker, uploaded encrypted PostgreSQL backup, and passed a 60-second zero-ERROR/Traceback verifier. One superseded Bot deployment remained in Railway's automatic REMOVING cleanup; no manual deletion.
- [x] No data, backups, branches, services or existing database records deleted.


### Part 737 — reconcile top-level roadmap status with implemented community and moderation workflows

A documentation audit found that the Phase 10 and Phase 11 overview paragraphs still described features as future work even though later roadmap sections and the live command/service implementations documented them as shipped. The summaries now correctly state that reaction-based giveaways and core private-ticket workflows are implemented; interactive ticket panels are implemented in Part 745; richer poll closing is implemented in Part 739 and report resolution is implemented in Part 738. Warning escalation, private case notes and configurable per-rule AutoMod punishment actions are implemented; additional member-control workflows remain future work.

- [x] Correct Phase 10 and Phase 11 overview wording without overstating the remaining roadmap.
- [x] Add regression coverage preventing the stale summaries from returning.
- [x] Synchronize README, release checklist and shared agent handoff.
- [x] PR #265 merged as a944478320c444724dc27aee1296d9e8e77b3b84; PR CI #52668761984 and post-merge CI #52669073730 passed 7/7 jobs. Python 3.11/3.12/3.13 each passed 1,551 tests / 42 skipped; PostgreSQL restore integration, Dashboard build, security-quality and container builds passed. Gemini and Nemotron reviews found no actionable findings.
- [x] Railway Bot 6ade0339-2e65-45cb-9f57-1cf90577ad92, API 7b6e7161-ecd7-4fe7-9827-d60d0c4a00be, Dashboard f443d0ac-2984-40ec-8a50-bd960fad32f4 and PostgreSQL unchanged 6127b4c1-fd8f-4807-91e6-023b75f6f1e8 all SUCCESS; 4/4 services online, no warnings/criticals/recent failures and no pending work.
- [x] Railway verifiers: Dashboard homepage displays SERVER MANAGEMENT and Connect your Discord account; API /health/ready returned HTTP 200 with database connected; Bot connected to two guilds and had zero ERROR/Traceback matches over 60 seconds.
- [x] No runtime code, schema/migration, command, RBAC, audit, API/Dashboard contract or lifecycle changes. No data, backups, branches, services or existing records deleted.


### Part 738 — audited community report resolution (completed 2026-12-30)

A staff-only report-resolution workflow is implemented with the existing community.manage permission. CommunityReport stores nullable resolved_by/resolved_at metadata through additive Alembic migration 0070, preserving all existing report rows. CommunityService.resolve_report validates IDs before database access, locks the guild-scoped report row, resolves it once, and writes community_report_resolved audit metadata with actor, target, channel and resource attribution while excluding the private reason. Report creation also writes a metadata-only community_report_created audit event. Both prefix ;report-resolve and slash /report-resolve use the same service and RBAC, appear in Community help, and update the staff embed best-effort after durable persistence. Slash responses are acknowledged before RBAC/database work; failed persistence is distinguished from failed Discord footer refresh; unrecorded messages are marked when possible; embed refresh preserves all embeds. Repeated resolution is safe and does not create duplicate audit events.

- [x] Alembic 0070 upgraded PostgreSQL from 0069; the full migration/restore integration suite passed.
- [x] Report resolution is guild-scoped, actor-attributed and idempotent; PostgreSQL concurrent resolution proves one resolver and one audit event; commit failures roll back state and audit together; private report reasons are excluded from audit details.
- [x] Prefix/slash parity, dynamic help/usage, community.manage RBAC, custom-command reserved triggers, audit event behavior and Discord message-refresh failure handling are covered by tests.
- [x] PR #268 merged as 2f1060e7b7b0fd9beb03d375835365e6d0991f50. PR CI #52673724360 and post-merge CI #52674113182 passed 7/7 jobs. Python 3.11/3.12/3.13 each passed 1,562 tests / 43 skipped; PostgreSQL integration, Dashboard build, security-quality and container builds passed. Gemini and Nemotron reviews found no actionable findings.
- [x] Railway Bot b9e6e721-a5fd-4664-934e-c3af184369a5, API 91afb561-2e5c-4563-9a9a-b4a176d32078, Dashboard f6d5af7b-e354-46fd-a574-12d49d3d07b7 and PostgreSQL unchanged 6127b4c1-fd8f-4807-91e6-023b75f6f1e8 all SUCCESS. Alembic logged upgrade 0069_member_role_snapshots -> 0070_community_report_resolution. All 4 services online, one replica each, zero warnings/criticals/recent failures, no pending work.
- [x] Dashboard homepage, API readiness HTTP 200 with PostgreSQL connected, Bot two-guild connection, and zero ERROR/Traceback matches for Bot/API/Dashboard over 60 seconds all verified on the latest deployments.
- [x] No report, audit record, existing data, backup, branch, service or resource was deleted. No Dashboard API contract change.



### Part 739 — freeze and audit community poll closure (completed 2026-12-30)

Calypsa now supports a staff-authorized poll closure workflow that freezes reaction totals at the moment of durable closure. CommunityPoll stores nullable closed_by, closed_at and final_results metadata through additive Alembic 0071; existing polls remain intact. CommunityService.close_poll validates IDs, locks the guild-scoped poll row, closes it exactly once and writes one metadata-only community_poll_closed audit event. Poll creation also records community_poll_created metadata without message content. Prefix ;poll-close <poll_id> and slash /poll-close share the existing community.poll permission and service. poll-results prefers frozen results after closure, so later reaction changes or unavailable source messages cannot alter the recorded outcome. After durable closure, Calypsa best-effort updates the poll embed and clears reactions; Discord failures are disclosed without rolling back the saved result.

- [x] Add nullable closed_by, closed_at and final_results via additive Alembic 0071; preserve all existing poll rows.
- [x] Add transaction-safe, guild-scoped, idempotent CommunityService.close_poll with one closure audit event and rollback on commit failure; audit poll creation metadata without storing message content.
- [x] Add prefix ;poll-close <poll_id> and slash /poll-close, guarded by community.poll, with deferred slash response handling and best-effort Discord message update/reaction clearing.
- [x] Make prefix/slash poll-results prefer frozen totals after closure; reserve poll-close from custom autoresponders and expose it in dynamic Community help.
- [x] Add SQLite service tests, command/help parity tests and PostgreSQL concurrent closure coverage; run the full migration/restore, Dashboard, security-quality and container gates plus Gemini/Nemotron reviews.
- [x] PR #270 merged as `f476821a24835fb0a9ec3c8f936c77c611d6514f`; Railway Bot `fc32e141-efd1-4e50-8d75-036ba7ce580b`, API `7447802d-137a-4130-88fa-f897ef9faf51`, Dashboard `80b7a022-cc07-4e61-acc2-8410c001edd4`, PostgreSQL unchanged `6127b4c1-fd8f-4807-91e6-023b75f6f1e8` all reached SUCCESS. Alembic 0071 upgrade logged; 4/4 services online with no warnings/criticals/recent failures. API readiness HTTP 200 with PostgreSQL connected; Dashboard browser verifier passed; Bot log confirmed `Connected to 2 guild(s).`.
- [x] No poll, reaction, message, report, audit record, backup, branch, service or existing database row is deleted; no Dashboard API contract change.



### Part 740 — cancellation-safe community poll persistence (completed 2026-12-30)

Community poll creation and closure now treat task cancellation as a transaction failure. create_poll rolls back if cancellation or another BaseException occurs during flush, audit insertion or commit; close_poll does the same after acquiring the guild-scoped row lock or mutating frozen results. This prevents a cancelled worker/request from leaving a pending transaction or an audit/result mismatch in a reusable session.

- [x] Verify poll creation rollback on cancellation after the INSERT is flushed but before flush returns; confirm neither poll nor community_poll_created audit row persists.
- [x] Verify poll closure rollback on cancellation during commit; confirm closed_by/closed_at/final_results and community_poll_closed audit row all remain unchanged.
- [x] Regression tests prove no partial poll/audit state persists and the session transaction is closed after cancellation; no-op and malformed-input paths also leave the session clean.
- [x] Python 3.11/3.12/3.13 each passed 1,568 tests / 44 skipped; PostgreSQL restore integration, Dashboard build, security-quality and container gates passed (CI #52763385415, 7/7 jobs).
- [x] Gemini independent review completed with no actionable findings; Nemotron static review raised no blocking concern. Manual source inspection confirmed the reviewer’s dead-code observation was inaccurate: the success-path return statements are reachable.
- [x] Compatibility pass: existing prefix/slash poll commands, dynamic help/usage, community.poll RBAC, audit event contract, migration chain, Dashboard/API contracts and service/session lifecycle remain unchanged.
- [x] PR #274 merged as 9b2ba9ac6ba1e1ef5d34a34e322e45d8bf74f65a; production Bot 64dabf74-6fd5-48b6-9a27-d8200737f2ad, API 41bddc87-c55b-4174-b6bb-2916206eab41, Dashboard 387ce963-05dc-49f2-b496-a91b3313e719 all SUCCESS; PostgreSQL unchanged 6127b4c1-fd8f-4807-91e6-023b75f6f1e8.
- [x] Railway verifiers: API /health/ready returned HTTP 200 with database connected; Dashboard browser saw SERVER MANAGEMENT; Bot log recorded zero Traceback/Unhandled exception matches over 60 seconds and confirmed Connected to 2 guild(s).
- [x] No poll, reaction, message, report, audit record, existing data, backup, branch, service or resource is deleted. No Dashboard API contract change.



### Part 741 — resilient poll command interaction and failure feedback (completed 2026-12-30)

The poll-close prefix and slash commands now catch ordinary persistence failures after the shared service rolls back and report that closure could not be confirmed; staff are directed to check frozen results before retrying. asyncio cancellation is not swallowed. Slash poll-results defers its interaction before database and Discord I/O and uses followup responses for every outcome.

- [x] Verify both prefix and slash poll-close disclose uncertain closure outcomes and direct staff to check frozen results before retrying; ensure BaseException cancellation still propagates.
- [x] Verify slash poll-results acknowledges before RBAC/database/Discord work and uses followups on all paths.
- [x] Run Python 3.11/3.12/3.13, PostgreSQL restore integration, Dashboard build, security-quality and container CI; all passed (1,570 passed / 44 skipped per Python version; CI #52766136559 passed 7/7).
- [x] Gemini and Nemotron independent reviews completed with no actionable findings.
- [x] Compatibility pass: prefix/slash parity, dynamic help/usage, community.poll RBAC, audit contract, API/Dashboard compatibility and lifecycle remain aligned.
- [x] PR #277 merged as 87e80057648a1bed9ad193b4248c69f881f18e6e; Railway Bot e28eddf3-45ab-46ca-b8d2-d2b93b10877c, API b394be3d-10b7-4ac8-9ce1-eca5bcf82f70, Dashboard 3708f715-aaf8-49c1-a8a7-7cf82d82cd30 all SUCCESS; PostgreSQL unchanged 6127b4c1-fd8f-4807-91e6-023b75f6f1e8.
- [x] Railway verifiers: API readiness HTTP 200 with database connected; Dashboard browser saw SERVER MANAGEMENT; Bot verifier recorded zero Traceback/Unhandled exception matches over 60 seconds and logs confirmed Connected to 2 guild(s).
- [x] No poll, reaction, message, report, audit record, existing data, backup, branch, service or resource is deleted; no Dashboard API contract change.


### Part 742 — compensate unconfirmed poll creation messages (completed 2026-12-30)

Poll creation defers slash interactions before database or Discord work. Prefix and slash creation mark a posted message as having an unknown creation status and clear its reactions when persistence cannot be confirmed; successful persistence updates the message footer with its durable poll ID. Cancellation is re-raised after shielded best-effort compensation.

- [x] Verify failed creation in both interfaces clears reactions and marks the posted message as unconfirmed without deleting it; Discord cleanup remains best-effort if the edit fails.
- [x] Verify successful creation persists one poll/audit record and updates the message footer; footer-edit failure reports the saved poll ID.
- [x] Verify slash poll creation defers before context/database/Discord I/O and all response paths use followups.
- [x] Verify cancellation propagates after best-effort cleanup; nested cleanup cancellation is logged and the original cancellation remains propagated.
- [x] Python 3.11/3.12/3.13 each passed 1,575 tests / 44 skipped; PostgreSQL restore integration, Dashboard build, security-quality and container CI passed (CI #52768835122, 7/7).
- [x] Gemini independent review found no actionable findings. Nemotron's earlier findings were reviewed and addressed/triaged; its latest re-review was skipped because OpenRouter's shared free-model daily quota was exhausted. No paid review or credit use.
- [x] Compatibility pass: prefix/slash parity, dynamic help/usage, community.poll RBAC, audit contract, API/Dashboard compatibility and lifecycle remain aligned.
- [x] PR #279 merged as 5c1844db4bb83cbca8c7fc87561822c721d33018; Railway Bot 690dec28-7154-45fd-9c63-6a8d08cf1957, API c6e8e706-fd48-4c8c-b81d-0fbb5aa890f5, Dashboard c7a1190c-5c9b-4acd-8762-8f37909b460a all SUCCESS; PostgreSQL unchanged 6127b4c1-fd8f-4807-91e6-023b75f6f1e8.
- [x] Railway verifiers: API readiness HTTP 200 with database connected; Dashboard browser saw SERVER MANAGEMENT; Bot verifier recorded zero Traceback/Unhandled exception matches over 60 seconds and logs confirmed Connected to 2 guild(s).
- [x] No poll, reaction, message, report, audit record, existing data, backup, branch, service or resource is deleted; no schema/migration or Dashboard API contract change.



### Part 743 — show frozen poll totals in the original message embed (completed 2026-12-30)

After a poll is durably closed, both command interfaces update the first existing embed's description with frozen vote totals using real newline characters and attribute the resolver in its footer. Other embeds, fields and metadata are preserved. Discord message edit failure is best-effort and cannot roll back the durable close transaction.

- [x] Verify embed builder renders every frozen option total with real newline characters and handles inconsistent/missing/oversized results safely.
- [x] Verify all existing embeds and fields are preserved; only the first embed description/footer change.
- [x] Verify prefix/slash close handlers update the embed only after CommunityService.close_poll commits; Discord edit failures do not roll back state and are disclosed.
- [x] Python 3.11/3.12/3.13 each passed 1,578 tests / 44 skipped; PostgreSQL restore integration, Dashboard build, security-quality and container CI passed (CI #52771272610, 7/7).
- [x] Gemini independent review found no actionable findings. Nemotron review unavailable due exhausted shared free-tier quota; no paid credits used.
- [x] Compatibility pass: prefix/slash parity, dynamic help/usage, community.poll RBAC, audit contract, API/Dashboard compatibility and lifecycle remain aligned.
- [x] PR #282 merged as 3579f12d9a22d406d5587d2f4425a6f44123b893; Railway Bot 37d99992-25fa-4450-b459-01f377683ffe, API 70315722-2227-4cad-a271-475ccdafcfb7, Dashboard 6725fea8-4dbc-4329-abe6-74f4cdabfdc7 all SUCCESS; PostgreSQL unchanged 6127b4c1-fd8f-4807-91e6-023b75f6f1e8.
- [x] Railway verifiers: API readiness HTTP 200 with database connected; Dashboard browser saw SERVER MANAGEMENT; Bot verifier recorded zero Traceback/Unhandled exception matches over 60 seconds and logs confirmed Connected to 2 guild(s).
- [x] No poll, reaction, message, report, audit record, existing data, backup, branch, service or resource is deleted; no schema/migration or Dashboard API contract change.



### Part 744 — permission-gated staff ticket queue (completed 2026-12-30)

Add a bounded staff queue view to the existing ticket workflow. `;ticket list [limit]` and `/ticket list [limit]` share the CommunityWorkflowService query, show only open tickets in the current guild, order oldest-first with ticket ID as a deterministic tie-break, and cap output at 25 entries. The staff view exposes ticket ID, channel, opener and relative creation time only; stored transcript content remains private.

- [x] Validate guild IDs and strict integer limits (1–25) before database access.
- [x] Query only open tickets for the requested guild; order by created_at then ID and apply the database-side limit.
- [x] Add matching prefix and slash subcommands gated by community.manage; defer slash interactions before authorization/database access and use ephemeral responses.
- [x] Update prefix root usage and rely on dynamic help discovery; register slash command through the existing ticket command group.
- [x] Add service tests for guild isolation, open-only filtering, oldest-first ordering, result bounds and malformed inputs; add prefix rendering and slash/prefix parity regressions.
- [x] Compatibility pass: existing ticket setup/open/close, transcript archival, ticket lifecycle audit events, RBAC catalog, dynamic help, migration chain, Dashboard/API contract and worker lifecycle remain unchanged.
- [x] PR #288 merged as `cc40f93bd0f5119adac0ad50de8cffe79272956c`; PR CI #52779999510 and post-merge CI #52780414763 passed all seven jobs (Python 3.11/3.12/3.13, PostgreSQL restore integration, Dashboard build, security-quality and container builds).
- [x] Gemini review found no actionable findings; Nemotron review workflow completed successfully. No paid review or Railway Agent usage.
- [x] Railway Bot `984d502b-f461-4218-aa7c-b49c83de8e89`, API `51271823-054c-4130-94b4-6d77dc37e5fe`, Dashboard `f50b8aa9-4dbb-4058-840f-93573e137643`, PostgreSQL `6127b4c1-fd8f-4807-91e6-023b75f6f1e8`: all SUCCESS. API `/health/ready` returned HTTP 200 with database connected; Dashboard browser verifier saw SERVER MANAGEMENT; Bot runtime verifier recorded zero Traceback/Unhandled exception matches over 60 seconds.
- [x] No schema/migration, database record, ticket, transcript, audit record, backup, branch, service or resource deleted.


### Part 745 — persistent interactive support-ticket panels (completed 2026-12-30)

Add staff-published persistent ticket-opening buttons. `;ticket panel` and `/ticket panel` publish an inert placeholder, persist its guild/channel/message binding, then activate a database-bound button. The bot routes raw component interactions after restarts, validates the exact stored binding and live ticket configuration, and creates a private ticket channel for the clicking member.

- [x] Add additive Alembic 0072 and `CommunityTicketPanel` with guild/channel/message binding, creator, activation state and timestamp; existing ticket/settings/transcript rows remain untouched.
- [x] Add service methods to create inactive panels, activate a persisted panel and look up only active exact guild/channel/message matches.
- [x] Add matching staff-only prefix/slash publication commands using `community.manage`; defer slash interaction before authorization/database/Discord work and keep the confirmation ephemeral.
- [x] Publish inert placeholder first, persist the binding, then attach the persistent button and activate the row. Failed publication leaves the message inert; it is not deleted.
- [x] Route persistent custom IDs through the raw interaction handler, so the button works after process restart without an in-memory View registry.
- [x] Validate panel binding, guild ticket settings, member/bot state, category/staff role and Manage Channels; private channel overwrites grant access only to opener, configured staff and bot.
- [x] Use the existing database uniqueness rule as the final concurrent-open guard; compensate only the just-created unpersisted duplicate/failed channel, audit cleanup failures, propagate cancellation, and write metadata-only ticket_opened audit attribution.
- [x] Compatibility pass: existing ticket setup/list/open/close, transcript archival, ticket RBAC, dynamic prefix help/usage, slash group registration, ticket lifecycle audit and Dashboard/API contracts remain compatible. Dashboard feature map documents panel publishing as a bot-command action.
- [x] Add tests for persistent custom IDs, malformed IDs, view/embed properties, inactive-before-activation, exact guild/channel/message binding and invalid-ID prevalidation.
- [x] PR #291 merged as e8e67d22029c6cfd05b979396f6415ab5f84dd10; PR CI #52784694597 and post-merge CI #52785066265 passed all seven jobs. Gemini review found no actionable findings; Nemotron review completed successfully.
- [x] Railway Bot 9486d1bc-7653-4c11-ad1d-ee9232620ff7, API 041bb20e-eff8-45b8-a7ea-90bd917026a9, Dashboard 575b9c80-a2cb-4754-8cc5-58de1c099ad4, PostgreSQL 6127b4c1-fd8f-4807-91e6-023b75f6f1e8 all SUCCESS. API readiness HTTP 200/database connected; Dashboard browser saw SERVER MANAGEMENT; Bot 60-second log verifier recorded zero Traceback/Unhandled exception matches. Railway runtime logs confirmed Alembic applied 0071_community_poll_closure -> 0072_ticket_panels; Bot log confirmed connection to 2 guilds.
- [x] No existing ticket, transcript, message, audit record, branch, backup, service or resource is deleted. Migration is additive only.


### Part 746 — safe ticket-panel deactivation (completed 2026-12-30)

Give staff a reversible, non-destructive way to retire a published ticket panel.

- [x] Add idempotent, guild-scoped service deactivation with row locking; retain the panel record.
- [x] Add ;ticket panel-disable <panel_id> and /ticket panel-disable <panel_id>, both gated by community.manage.
- [x] Commit the inactive state before editing Discord, so a failed message update cannot leave the button operational.
- [x] Best-effort edit the original message to show a disabled button; retain the message and report if it cannot be updated.
- [x] Audit deactivation metadata without ticket transcript content.
- [x] Update root usage/dynamic help and verify slash/prefix command parity; existing panel interaction handler already rejects inactive DB records.
- [x] Add tests for guild isolation, idempotency and disabled view state.
- [x] PR #293 merged as cbc911c2b85b343f5c239ec37b02ac2b1cae5fbe; PR CI #52785867344 and post-merge CI #52786194799 passed all seven jobs. Gemini review found no actionable findings; Nemotron review completed successfully.
- [x] Railway Bot 161e5294-2a7e-4663-bbae-76d9775dd845, API dcc5a419-0f04-4609-aef3-38267f731dce, Dashboard d3aee636-6957-47ed-b93b-048382457e9f, PostgreSQL 6127b4c1-fd8f-4807-91e6-023b75f6f1e8 all SUCCESS. API readiness HTTP 200/database connected; Dashboard browser saw SERVER MANAGEMENT; Bot 60-second log verifier recorded zero Traceback/Unhandled exception matches.
- [x] No panel message, panel record, ticket, transcript, audit record, backup, branch, service or resource was deleted. No migration required.


### Part 747 — staff ticket-panel inventory (completed 2026-12-30)

Add a staff-only inventory so server managers can discover published panel IDs and current activation state without searching old command replies.

- [x] Add a guild-scoped query ordered newest-first with deterministic panel-ID tie-breaking and a database-side 1–25 result cap.
- [x] Add `;ticket panels [limit]` and `/ticket panels [limit]`, both gated by `community.manage`; slash acknowledges before RBAC/database work and responds ephemerally.
- [x] Render only panel ID, channel, active/inactive status and relative creation time; never include transcript or private ticket content.
- [x] Update root usage/dynamic help and verify slash/prefix parity with bounded input handling.
- [x] Add tests for guild isolation, ordering, limits, invalid inputs, output privacy and command parity.
- [x] Existing publish/deactivate interactions, ticket lifecycle, transcript archive, RBAC, audit behavior and Dashboard/API contracts remain unchanged; no migration required.
- [x] PR #296 merged as `70db3e0bd71d2369357b35958d974b7411325a6f`; PR CI #52787465727 and post-merge CI #52787942722 passed all seven jobs. Gemini found no actionable findings; Nemotron review completed successfully.
- [x] Railway Bot `873932f6-8838-48e2-9b5f-2ca36991603a`, API `d6840e88-517d-47ba-a35f-d8bed51aefa2`, Dashboard `64fb2c7f-43ce-431c-9122-cc6a07b96c42`, PostgreSQL `6127b4c1-fd8f-4807-91e6-023b75f6f1e8` all SUCCESS. API readiness HTTP 200/database connected; Dashboard browser saw SERVER MANAGEMENT; Bot 60-second log verifier recorded zero Traceback/Unhandled exception matches and runtime logs confirmed connection to 2 guilds.
- [x] No panel, message, ticket, transcript, audit record, backup, branch, service or resource was deleted. No schema migration required.



### Part 748 — paginate staff ticket and ticket-panel inventories

- [x] Extend the guild-scoped oldest-first open-ticket query and newest-first panel inventory query with bounded one-based pagination; preserve the 1–25 page size and default page 1.
- [x] Validate page values as strict integers from 1 to 1,000 before database access; reject booleans and malformed values.
- [x] Add matching `;ticket list [limit] [page]`, `/ticket list [limit] [page]`, `;ticket panels [limit] [page]` and `/ticket panels [limit] [page]`; preserve `community.manage`, early slash defer and ephemeral slash responses.
- [x] Show page context in staff output without exposing transcript or private ticket content; document that the per-page `limit` must remain stable while navigating.
- [x] Add regression coverage for page 2 ordering/isolation, invalid page bounds, output rendering and prefix/slash parameter parity.
- [x] PR #300 merged as `c380757b758d0de54a8eeec6d88a389acdc81982`; PR CI #52893862919 and post-merge CI #52894148235 passed all 7/7 jobs (Python 3.11/3.12/3.13, PostgreSQL restore integration, Dashboard build, security-quality and container builds). Gemini and Nemotron reviews reported no actionable findings.
- [x] Railway Bot `47e1ba1d-0887-4612-bb63-29aeff80dd6c`, API `e7a0854c-f61c-4dc1-a6e0-75ca6aec80a6`, Dashboard `3685afab-28a3-4384-add1-a911efd06021`, PostgreSQL unchanged `6127b4c1-fd8f-4807-91e6-023b75f6f1e8` all SUCCESS; all four services online with zero warnings, criticals or recent failures.
- [x] Railway verifiers: API readiness HTTP 200 with database connected (`13ce6496-fa16-4769-9187-76e49fc0b984)); Dashboard browser saw SERVER MANAGEMENT (`f5d5b527-f0f6-4149-b7b9-06b303aa8c1c)); Bot 60-second log verifier found zero Traceback/Unhandled exception matches (`813c2047-d637-4a18-8612-4bb4aa322f6d`).
- [x] No schema migration, Dashboard/API contract change or destructive data/resource operation.


### Part 749 — page continuation guidance for staff ticket inventories

- [x] Add backward-compatible page-aware service methods for open-ticket and ticket-panel inventories; fetch at most `limit + 1` records to determine `has_more` without a COUNT query.
- [x] Preserve existing list-only service methods, guild scoping, deterministic ordering, 1–25 page size and 1–1,000 page bounds.
- [x] Add exact previous/next prefix and slash command hints to both staff inventories; explain when additional records exist beyond the page-1,000 cap.
- [x] Preserve `community.manage`, slash early defer/ephemeral responses, metadata-only output, transcript privacy and read-only audit semantics.
- [x] Add regression tests for continuation detection, final pages, list-only compatibility, navigation output and prefix/slash parity.
- [x] PR #305 merged as `ced82f88de8f612977e315efab806f75badaffab`; PR CI #52897484450 passed all 7/7 jobs (Python 3.11/3.12/3.13, PostgreSQL restore integration, Dashboard build, security-quality and container builds). Gemini review found no actionable issues; Nemotron's low-severity edge-case feedback was triaged and the empty-result next-page guard/test were added.
- [x] Railway Bot `092620a9-1dd4-4e16-b2d0-acc8bba8ca17`, API `6c74bb82-086b-4013-97a2-799ea2829225`, Dashboard `563bfca3-e5d3-4689-9219-33ad2b0b40ba`, PostgreSQL unchanged `6127b4c1-fd8f-4807-91e6-023b75f6f1e8` all SUCCESS; all four services online, zero warnings/criticals/recent failures.
- [x] Verifiers: API readiness HTTP 200/database connected (`afad46bb-81e4-46b2-9c79-12f31da5b87f`); Dashboard browser saw SERVER MANAGEMENT (`5d171311-00a1-4b9b-a7fa-7903ac073a7b`); Bot 60-second log window had zero Traceback/Unhandled exception matches (`541e88d7-cf93-4770-b077-1edd503723d7`).
- [x] No schema migration, Dashboard/API contract change or destructive operation.


### Part 750 — filter staff ticket queue by opener

- [x] Add optional validated opener-ID filtering to the shared open-ticket page query while retaining guild isolation, oldest-first deterministic ordering and `limit + 1` continuation detection.
- [x] Keep the existing list-only service API and unfiltered command behavior backward-compatible.
- [x] Add optional Discord member arguments to `;ticket list` and `/ticket list`; preserve the selected member in previous/next navigation hints and display filter context.
- [x] Preserve `community.manage`, prefix/slash parity, slash early defer and ephemeral output, bounded pagination and transcript privacy.
- [x] Add tests for opener-filtered pagination, cross-guild isolation, invalid opener IDs, legacy unfiltered calls and filtered navigation.
- [x] PR #309 merged as `133a65f69c5ba413ea566c91887688ac930bb057` (implementation commit `7570e4c9ab9b4c7d782cb68762a6c4c35c76aec0`); PR CI #52899538792 passed all 7/7 jobs across Python 3.11/3.12/3.13, PostgreSQL restore integration, Dashboard build, security-quality and container builds. Gemini and Nemotron reviews completed with no unresolved actionable findings.
- [x] Railway Bot `aa2f59a8-0f34-4e80-90b6-d15c188c8049`, API `80a1bbfb-4304-4082-8f76-af588cf2e8a6`, Dashboard `61a302d3-14b8-46df-94e3-c658ece9a357`, PostgreSQL unchanged `6127b4c1-fd8f-4807-91e6-023b75f6f1e8` all SUCCESS; all four services online, zero warnings/criticals/recent failures.
- [x] Verifiers: API readiness HTTP 200/database connected in 680ms (`c4d97015-79cf-428b-92d4-fe9a333418fd`); Dashboard browser saw SERVER MANAGEMENT (`5331d6cd-abab-41ae-9718-01e9d971ea4b`); Bot 60-second log window had zero Traceback/Unhandled exception matches (`f3dd1737-137b-404d-affb-e821f66d56fb`). Bot logs confirmed 60 global commands synced and 2 guilds connected.
- [x] No schema migration, Dashboard/API contract change or destructive operation.


### Part 751 — filter ticket-panel inventory by activation state

- [x] Add validated `all|active|inactive` filtering to the guild-scoped panel page query before newest-first ordering and `limit + 1` continuation detection.
- [x] Preserve existing list-only service signatures and the default all-panels behavior.
- [x] Add matching optional status arguments/choices to `;ticket panels` and `/ticket panels`; preserve status in previous/next hints.
- [x] Show the selected filter in headings and empty states; suppress impossible next-page hints on empty pages.
- [x] Preserve `community.manage`, prefix/slash parity, slash early defer/ephemeral output, bounded pagination and transcript privacy.
- [x] Add active/inactive filtering, cross-guild isolation, continuation, invalid-status, formatter and command-parity tests.
- [x] PR #314 merged as `db0bb5ac9482e18e7190791adcf1e6ca572db19d` (implementation commit `c32c9b3dcf1873722d3f89af402f578689cb62d9`); PR CI #52902018070 passed all 7/7 jobs across Python 3.11/3.12/3.13, PostgreSQL restore integration, Dashboard build, security-quality and container builds. Gemini and Nemotron reviews completed; low-severity robustness/documentation suggestions were triaged with no unresolved actionable findings.
- [x] Railway Bot `a1d9e96b-704e-4ed5-befc-35fed885dcd6`, API `f26c91f9-7865-4a39-b77a-dc9130db9927`, Dashboard `5cabf616-c985-4fe4-84d6-ebfeece2afda`, PostgreSQL unchanged `6127b4c1-fd8f-4807-91e6-023b75f6f1e8` all SUCCESS; all four services online, zero warnings/criticals/recent failures.
- [x] Verifiers: Bot 60-second log window had zero Traceback/Unhandled exception matches (`c3af1713-4570-4be6-b8bc-6980a09e670c`); API readiness HTTP 200/database connected in 862ms (`b43554ba-7af4-42ee-898f-8bc4570657e4`); Dashboard browser saw SERVER MANAGEMENT (`1b167280-b0ee-45fa-95f8-d27695c9c647`). Bot logs confirmed 60 global commands synced and 2 guilds connected.
- [x] No schema migration, Dashboard/API contract change or destructive operation.


### Part 752 — paginated staff closed-ticket history

- [x] Add a guild-scoped closed-ticket history query with strict guild/limit/page/opener validation, newest-closure-first deterministic ordering and bounded `limit + 1` continuation detection.
- [x] Add `;ticket history [limit] [page] [member]` and `/ticket history`, gated by `community.manage`; slash acknowledges before database work and replies ephemerally.
- [x] Preserve the opener filter in previous/next navigation; show only ticket ID, channel, opener, closer and closure time. Never expose the stored transcript.
- [x] Add tests for guild isolation, ordering, pagination, opener filtering, invalid values, transcript privacy and prefix/slash parity.
- [x] PR #317 merged as `9cb7cee928995983db796266a9d1871c5c00dc88`; PR CI #52906851775 and post-merge CI #52907150985 passed all 7/7 jobs across Python 3.11/3.12/3.13, PostgreSQL restore integration, Dashboard build, security-quality and container builds. Gemini and Nemotron reviews completed; suggestions were triaged and no actionable blocker remains.
- [x] Railway Bot `0fe5c490-b0da-4cd7-80fa-2508f1a9a0f4`, API `cce4d701-dbca-4150-97dc-08bd588c88ac`, Dashboard `1aa40e28-71ab-49dd-8306-c818117cb4dc`, PostgreSQL unchanged `6127b4c1-fd8f-4807-91e6-023b75f6f1e8` all SUCCESS; all 4 services online, 0 warnings/criticals/recent failures, no pending work.
- [x] Verifiers: API readiness HTTP 200/database connected in 683ms (`c1d219e8-8266-4f66-b437-00ea2357a8fa`); Dashboard browser saw SERVER MANAGEMENT (`7679ebda-3881-4fab-9d7a-f0c5c3efb18c`); Bot 60-second log verifier found zero Traceback/Unhandled exception matches (`806c9ff9-e92b-47ce-bf0e-28e725d1421b`). Bot logs confirmed 60 global commands synced, 2 guilds connected and backup upload success.
- [x] No migration, Dashboard UI/API contract change, ticket/transcript mutation or destructive data/resource operation.
- [x] No schema migration, API contract change, ticket/transcript mutation or destructive operation.


### Part 753 — confirmed retry for failed ticket-channel cleanup

- [x] Add a guild-scoped, row-locked lookup for closed tickets by ticket ID that loads metadata only and rejects open/foreign-guild tickets.
- [x] Add matching `;ticket finalize <ticket_id>` and `/ticket finalize <ticket_id>`, both gated by `community.manage`.
- [x] Require a one-shot, actor-bound confirmation; prefix sends confirmation by DM and slash uses ephemeral output. Other actors/guilds cannot confirm.
- [x] Revalidate ticket status/ID/channel, requester guild membership/current `community.manage` RBAC and bot Manage Channels permission immediately before deletion; reject missing/unsupported channels and preserve ticket rows/transcripts.
- [x] Audit retry intent, success and Discord deletion failures without including transcript content.
- [x] Add tests for closed-only/guild-scoped lookup, unloaded transcript, actor binding, DM confirmation, unsupported channel types and prefix/slash parity.
- [x] PR #320 merged as `18940066f1ea709b73ad987e9b3f144d631446aa` (implementation commit `2359e844fc0a5160e70201a9150a4c5e48c4535e`); CI #52961727783 passed 7/7 jobs across Python 3.11/3.12/3.13, PostgreSQL restore integration, Dashboard build, security-quality and container builds. The initial CI failure caught unsupported discord.py View helper; replaced it with the stable Item API and added a regression assertion; all matrix jobs then passed. Gemini and Nemotron reviews completed and were triaged.
- [x] Railway Bot `bf847666-b45f-4678-8752-8416a25a6e59`, API `ef218b27-7e78-40b9-9ea9-f76f5b264301`, Dashboard `28916128-b50b-4340-a8fa-e249822e81be` SUCCESS; PostgreSQL unchanged; all four services online with zero warnings/criticals/recent failures.
- [x] Verifiers: Bot 60-second logs had zero Traceback/Unhandled exception matches (`e0bd3e97-a207-41aa-a5fc-0560c6b5976e`); API readiness HTTP 200/database connected in 690ms (`baa16bcd-ca39-4eef-afd9-fc3b88ec52f5`); Dashboard browser saw SERVER MANAGEMENT (`5a3edee1-179d-4e3b-859d-6c8050120555`). Bot logs confirmed 60 global commands synced, 2 guilds connected, scheduled worker started and encrypted PostgreSQL backup uploaded.
- [x] No schema migration. No channel, ticket, transcript, backup, branch, service or resource is deleted during implementation/deployment; channel deletion requires the explicit confirmation button.



### Part 754 — staff ticket operations summary

- [x] Add guild-scoped aggregate counts for open/closed/other-status tickets and active/inactive ticket panels using grouped SQL queries; preserve unknown/legacy ticket statuses in totals without loading individual tickets or transcripts.
- [x] Add matching `;ticket stats` and `/ticket stats` commands gated by `community.manage`; slash responses are deferred and ephemeral.
- [x] Add formatter validation, guild isolation, zero-count, invalid-input and prefix/slash parity tests.
- [x] Update README, Dashboard feature map, roadmap, release checklist and agent handoff. The command remains bot-only; no Dashboard UI/API contract change.
- [x] PR #323 merged as `22387600976696398463bb71102764e3fcf97724` (implementation commit `4e2d3540baba05b5a4d05e248650aa6017a88f5e`); PR CI #52964431650 and post-merge CI #52964727115 passed 7/7. Gemini and Nemotron reviews completed with no actionable findings after the aggregate included unexpected/legacy ticket statuses in totals.
- [x] Railway Bot `18296f89-4dec-4a66-ab4c-2a29e5aceab0`, API `1843ba1b-b9f8-4acd-9c1c-f151c1eacaca`, Dashboard `97d22068-7273-4cd3-a838-6f153dd60084` SUCCESS; PostgreSQL unchanged; all four services online, one replica each, zero warnings/criticals/recent failures.
- [x] Verifiers: Bot 60-second logs had zero Traceback/Unhandled exception matches (`e92bc9bb-2fa7-4636-99b2-1b48c4ed5b8c`); API readiness HTTP 200/database connected in 772ms (`7abdeb96-f231-499e-a8e7-92d1bb464c97`); Dashboard browser saw SERVER MANAGEMENT (`7f7060fb-7330-43cd-87cb-53e86ffae454`). Bot logs confirmed 60 global commands synced, 2 guilds connected, scheduled worker and encrypted PostgreSQL backup.
- [x] No schema migration, transcript access, record mutation or destructive operation.


### Part 755 — staff ticket configuration inspection

- [x] Add a guild-scoped read-only formatter for ticket category, staff role, transcript destination and update metadata; never expose ticket records or transcript content.
- [x] Add ;ticket config and /ticket config, both gated by community.manage, preserving hybrid prefix/slash parity.
- [x] Render a safe unconfigured state and cover configured/unconfigured formatting with regression tests.
- [x] Update README, Dashboard feature map, roadmap, release checklist and agent handoff. No Dashboard/API mutation or schema migration is required.
- [x] PR #325 merged as `edc607778faaf132559e7018a15e81fe283b9d95`; CI #52976878588 passed all 7/7 jobs across Python 3.11/3.12/3.13, PostgreSQL restore integration, Dashboard build, security-quality and container builds. Gemini/Nemotron reviews completed with no actionable findings.
- [x] Railway Bot `fa06006a-5523-48da-8469-b703752df36c`, API `30dd7262-eecd-4ccf-ae01-766c91b66449`, Dashboard `7c26682c-6ff9-4f0a-837a-979bb64d35a0`, PostgreSQL unchanged all SUCCESS; all four services online with zero warnings/criticals/recent failures.
- [x] Verifiers: Bot 60-second log window had zero Traceback/Unhandled exception matches (`1d56209c-4018-42d5-8bb0-e5ca2276589d`); API readiness HTTP 200/database connected in 744ms (`cbdfd127-d551-4f7f-a7ee-3d14db59452f`); Dashboard browser saw SERVER MANAGEMENT (`e8ee8fda-2cd5-44c6-ae96-95b8617ae243`). Bot logs confirmed 60 global commands synced, 2 guilds connected, scheduled worker started and encrypted PostgreSQL backup uploaded.
- [x] No schema migration, Dashboard/API mutation or destructive data/resource operation.



### Part 756 — consistent ticket operations summary snapshot

- [x] Replace the two independently timed aggregate queries with one SQL statement containing guild-scoped scalar count subqueries for open, closed, other-status tickets and active/inactive ticket panels.
- [x] Preserve NULL/unknown ticket statuses in the existing “other tickets” aggregate; load no individual ticket rows or transcript content.
- [x] Add a regression asserting exactly one database statement and correct aggregate mapping; retain the existing SQLite integration coverage for guild isolation and counts.
- [x] No command signature, prefix/slash behavior, help text, RBAC permission, audit semantics, Dashboard/API contract, schema, migration or lifecycle changes.
- [x] PR #327 merged as `47fed624d0db3e691b5c112521306356070ae9e4`; PR CI #52984360665 and post-merge push CI #52984730495 passed all 7/7 jobs across Python 3.11/3.12/3.13, PostgreSQL restore/concurrency integration, Dashboard build, security-quality and container builds. Gemini and Nemotron advisory reviews succeeded with no actionable findings.

- [x] Railway production: Bot deployment `dd36ce50-1c91-4f7c-8471-f84b896a01e4`, API `442202c8-3fd0-4d9c-9d1d-18c99413aa50`, Dashboard `99b3a980-71e2-4ddd-9f75-fcc3a3268928` all SUCCESS; PostgreSQL `6127b4c1-fd8f-4807-91e6-023b75f6f1e8` unchanged and SUCCESS. Environment reports 4/4 services online, zero warnings/criticals/recent failures and no pending work.
- [x] Bot runtime verifier `940f1ae1-5aa5-45ea-9aaa-978de7f2d131` VERIFIED: zero `Traceback|Unhandled exception` log matches over 60 seconds (18 total log lines).
- [x] No schema migration, Dashboard/API contract change, data mutation or destructive operation.



### Part 757 — open ticket staff queue metadata-only query

- [x] Restrict the open-ticket staff inventory query to the metadata required by its formatter: ticket ID, guild ID, channel ID, opener ID, status and creation time.
- [x] Use SQLAlchemy `load_only(..., raiseload=True)` so transcript and other private/non-display fields are neither selected nor lazily fetched.
- [x] Preserve guild/status/opener filters, oldest-first deterministic ordering, page bounds and limit+1 continuation.
- [x] Add a regression proving queue metadata remains available while transcript access raises instead of triggering a second query.
- [x] PR #329 merged as `6156146b83f69f9f6a65f881c7d8e154d3dcf0c1`; issue #328 completed.
- [x] PR CI #52986232954 and post-merge push CI #52986487210 passed all 7/7 jobs across Python 3.11/3.12/3.13, PostgreSQL restore/concurrency integration, Dashboard build, security-quality and container builds. The post-merge security audit had one transient PyPI metadata lookup failure for FastAPI 0.170.9; the failed job was rerun and passed with `pip-audit --strict` reporting no known vulnerabilities and Ruff passing.
- [x] Gemini review completed with no actionable findings. Nemotron free review was rate-limited (HTTP 429, free daily quota exhausted); no paid model/agent fallback was used.
- [x] Railway production Bot `0de3205a-ab21-4a8e-bfab-93b9eb76f0af`, API `f00dd0ec-a97b-4ebf-a938-5b825cc241de`, Dashboard `a9d3e18e-31de-4287-863e-7579e110f8ee` all SUCCESS; PostgreSQL `6127b4c1-fd8f-4807-91e6-023b75f6f1e8` unchanged and SUCCESS. Environment reports 4/4 online, one replica each, zero warnings/criticals/recent failures and no pending work.
- [x] Bot runtime verifier `e4954abf-7c05-443a-8409-0b2c64df6351` VERIFIED: zero `Traceback|Unhandled exception` matches over 60 seconds (18 log lines).
- [x] API readiness verifier `b784ca7a-e229-440a-aaaa-0b5887402300` VERIFIED: GET `/health/ready` returned HTTP 200 with database connected (685 ms).
- [x] Dashboard browser verifier `ecab71ae-faf8-4471-8507-8ce228392840` VERIFIED: page loaded and displayed `SERVER MANAGEMENT`.
- [x] No schema migration, Dashboard/API contract change, data mutation or destructive operation.
- [x] No schema migration, command signature, prefix/slash, help, RBAC, audit, Dashboard/API contract or lifecycle change.



### Part 758 — Dashboard massban approval bypass

- [x] Expose `can_bypass_massban` only when `moderation.massban`, `moderation.massban.bypass_approval` and `moderation.ban` are all granted; owner access follows existing RBAC.
- [x] Add an explicit Dashboard toggle and distinct `EXECUTE MASSBAN` typed confirmation; preserve the independent `REQUEST MASSBAN` path.
- [x] Persist a pre-approved request with an exact internal bypass marker and enqueue the existing `massban_execute` job atomically; no direct Discord action from the API service.
- [x] Bot worker claim revalidates all three Calypsa permissions, the exact marker, actor membership, actor Discord permissions and bot Ban Members permission.
- [x] Keep ordinary self-approval denied; only the exact bypass marker permits requester-as-reviewer. Preserve one-shot claim, per-target result persistence and no-auto-replay.
- [x] Add service, worker-claim, API permission/queue and Dashboard UI regression coverage.
- [x] Issue #330 / PR #331 merged as `8bb980cc2feba31ab7bf16169cc512e606f7f47a`.
- [x] PR CI #52988867345 and post-merge CI #52989181913 passed 7/7 jobs; Python 3.11–3.13 each passed 1,633 tests (44 skipped); Dashboard, PostgreSQL, security-quality and container checks passed.
- [x] Gemini review found no actionable findings; no paid agent/model was used.
- [x] Railway Bot/API/Dashboard/PostgreSQL all online (4/4, one replica each, zero warnings/criticals); deployments and verifier IDs are recorded in README and AGENT_MEMORY.
- [x] No schema migration, data deletion or infrastructure change.

### Part 759 — Dashboard audit reliability-alert tuning

- [x] Hydrate audit destination, retention, alert enabled state and cooldown from the selected guild; reset/hydrate state across guild switches.
- [x] Add a separate logs.manage-gated alert settings form with a 60–86,400 second cooldown.
- [x] Keep alert configuration saves separate from destination/retention saves so ordinary audit settings edits do not reset reliability reservations.
- [x] Enforce strict cooldown bounds at the API payload boundary; use 900 seconds only when the field is omitted.
- [x] Add backend payload validation and Dashboard component tests for hydration, save isolation and permission gating.
- [x] Issue #332 / PR #333 merged as `db501341e8e49c028e75b94cb30cf67ebdfa5ec2`.
- [x] PR CI #52994966933 and post-merge CI #52995287397 passed all 7 jobs. Python 3.11/3.12/3.13 each passed 1,634 tests (44 skipped); Dashboard tests/build, PostgreSQL integration, security-quality and container builds passed.
- [x] Gemini review found no actionable findings; free Nemotron workflow completed without paid fallback.
- [x] Railway Bot/API/Dashboard/PostgreSQL all online, one replica each, zero warnings/criticals; Bot/API/Dashboard verifiers all VERIFIED (IDs and evidence in AGENT_MEMORY/README).
- [x] No schema migration, data deletion or infrastructure mutation.

### Part 760 — Audit reliability-alert reservation diagnostics

- [x] Display the existing read-only per-guild reservation state in Extended Management.
- [x] Show reservation age against lease duration when present, including expired/reclaim-eligible state.
- [x] Keep the control diagnostic-only; do not expose reclaim or mutation actions and do not change worker behavior.
- [x] Explain that alert delivery requires audit notifications enabled and an audit log destination.
- [x] Add Dashboard component tests for not-reserved, active and expired states.
- [x] Issue #334 / PR #335 merged as `d68f6648d6303f2c7c00b7e11495fe13c2accbab`.
- [x] PR CI #52996574376 and post-merge CI #52996877493 passed 7/7 jobs. Python 3.11/3.12/3.13 each passed 1,634 tests (44 skipped); Dashboard tests/build, PostgreSQL integration, security-quality and container builds passed.
- [x] Gemini and Nemotron reviews found no actionable issues; no paid fallback used.
- [x] Railway Bot/API/Dashboard/PostgreSQL all online, one replica each, zero warnings/criticals; Bot/API/Dashboard verifiers all VERIFIED (IDs and evidence in AGENT_MEMORY/README).
- [x] No API contract, schema, migration, data deletion or infrastructure change.


### Part 761 — audit notification queue-age snapshot

- [x] Replace two separate queue-age scalar queries with one guild-scoped SELECT using conditional MIN(CASE...) aggregates.
- [x] Preserve the notification statistics response, guild scoping, 60s/120s inclusive thresholds, fractional-second flooring and timezone behavior.
- [x] Add a regression asserting four total aggregate statements and one shared queue-age statement; remove the SQLAlchemy event listener in a finally block.
- [x] No command signature, prefix/slash parity, dynamic help, RBAC, audit event, Dashboard/API contract, schema, migration or lifecycle change.
- [x] Issue #336 / PR #337 merged as `20765de05d2e3a3ceaf72e4d70cfdbdf9e315e66`.
- [x] PR CI #53000255337 and post-merge CI #53000576627 passed all 7 jobs. Python 3.11/3.12/3.13 each passed 1,634 tests (44 skipped); PostgreSQL integration, Dashboard, security-quality and container jobs passed.
- [x] Gemini review found no actionable findings. Nemotron free endpoint was rate-limited (HTTP 429); no paid fallback used.
- [x] Railway Bot/API/Dashboard/PostgreSQL 4/4 online, one replica each, zero warnings/criticals. Bot/API/Dashboard verifiers VERIFIED; deployment IDs and evidence are recorded in README/AGENT_MEMORY.
- [x] No schema migration, data deletion or infrastructure mutation.


### Part 762 — unified audit notification reliability snapshot

- [x] Consolidate status counts, top-ten failure categories, attempt outcomes and pending/processing ages into one guild-scoped SQL statement.
- [x] Preserve the response shape, guild isolation, failure-category ordering, alert thresholds, timezone normalization, fractional-second flooring and empty-guild defaults.
- [x] Use a summary sentinel for empty guilds and a portable `row_number()` subquery for top-ten failure ranking.
- [x] Add one-statement and empty-guild regressions; retain existing reliability threshold/category/timezone tests.
- [x] Initial CI exposed SQLite's restriction on an ordered/limited branch inside a compound UNION. Replaced it with window-function ranking before merge; final matrix passed.
- [x] Issue #338 / PR #339 merged as `41e649c72905bbfd70292245aa5b57e7c9e55d8c`.
- [x] PR CI #53001761748 and post-merge CI #53002096857 passed all 7 jobs. Python 3.11/3.12/3.13 each passed 1,635 tests (44 skipped); PostgreSQL integration, Dashboard tests/build, security-quality and container builds passed.
- [x] Gemini review found no actionable findings. Nemotron free endpoint was rate-limited (HTTP 429); no paid fallback used.
- [x] Railway Bot/API/Dashboard/PostgreSQL 4/4 online, one replica each, zero warnings/criticals and no pending work. Bot/API/Dashboard verifiers VERIFIED; deployment IDs and evidence are recorded in README/AGENT_MEMORY.
- [x] No command, Dashboard/API contract, schema, migration, data deletion or infrastructure change.


### Part 763 — Dashboard audit notification reliability telemetry

- [x] Fix the stale Dashboard counter mapping: the API returns `stats.statuses.{pending,processing,failed,delivered}`, not top-level `stats.pending/processing/failed`; the old UI silently rendered zero for all three.
- [x] Type the existing reliability statistics response and display status counts, total volume, failure rate, oldest pending/processing age, active alert signals, top failure categories and attempt outcomes.
- [x] Keep all telemetry read-only, guild-scoped and visible only through the existing `logs.view` gate. Keep retry and configuration actions under `logs.manage`; no serialized payloads are exposed.
- [x] Add Dashboard tests using the exact API response shape, non-zero metrics and empty-guild defaults.
- [x] No command/prefix/slash/help/RBAC/audit-event/API contract/schema/migration/lifecycle change. No deletion or infrastructure mutation.


- **Part 763 production closeout:** Issue #340 / PR #341 merged as `75ecb7e43370dc848f4d6fb6c29464e46501bfd4`. PR CI #53119741540 and post-merge CI #53120004895 passed 7/7 jobs; Python 3.11/3.12/3.13 each passed 1,635 tests (44 skipped), PostgreSQL restore integration, Dashboard build/tests, security-quality and container builds passed. Gemini and Nemotron reviews found no actionable issues.
- Railway Bot `43f90639-74f4-4124-a1bc-348f524456c0`, API `bb1fc974-5c46-46d7-9452-5172ca43d9a4`, Dashboard `2bf81ead-c06a-43a0-b85b-4eb91b500fec`, PostgreSQL `6127b4c1-fd8f-4807-91e6-023b75f6f1e8`: 4/4 online, one replica each, zero warnings/criticals, no pending work. Bot verifier `8e608b07-fcba-4c56-aedd-b9d2380661ff` found zero exception matches/60s; API verifier `c3c287df-7300-4ef6-93d2-79fd6b92c40a` returned HTTP 200/database connected (712 ms); Dashboard verifier `c2f35c4f-36ed-45c8-b0e5-780d6c57c19b` displayed SERVER MANAGEMENT.


### Part 764 — Dashboard audit operations API contract regression

- [x] Add an authenticated FastAPI route-level regression for `GET /api/v1/guilds/{guild_id}/audit/operations` using the exact nested reliability statistics shape consumed by the Dashboard.
- [x] Verify status/failure/attempt maps, total, failure rate, queue ages and alert signals are passed through unchanged.
- [x] Verify failed-notification metadata retrieval remains bounded to 25 rows, default settings/reservation fields remain stable, and guilds without `logs.view` are denied.
- [x] Stub only the database-backed statistics and failed-row service calls; exercise the real app routing, OAuth session and RBAC path.
- [x] No endpoint/schema/migration/command/Dashboard behavior change; no data deletion or infrastructure mutation.


- **Part 764 production closeout:** Issue #342 / PR #343 merged as `b74c1d750bb3afe4be9a0855200caaf18c77387e`. PR CI #53121026609 and post-merge CI #53121277461 passed 7/7 jobs; Python 3.11/3.12/3.13 each passed 1,636 tests (44 skipped), PostgreSQL restore integration, Dashboard tests/build, security-quality and container builds passed. Gemini and Nemotron reviews found no actionable findings.
- Railway Bot `a334daa2-446b-438e-b306-0a3a21168b92`, API `4c7f46bf-8a7d-400c-b600-549ee484334c`, Dashboard `39e2946b-08d7-40f1-9655-f045434ec6a5`, PostgreSQL `6127b4c1-fd8f-4807-91e6-023b75f6f1e8`: 4/4 online, one replica each, zero warnings/criticals, no pending work. Bot verifier `1b1bcfad-f42c-4852-937b-9a27dada3063` found zero exception matches/60s; API verifier `6be1849b-204a-443d-b869-4d5b06529972` returned HTTP 200/database connected (676 ms); Dashboard verifier `6caeebf7-3bae-4e37-814b-6506bd35600e` displayed SERVER MANAGEMENT.


### Part 765 — Dashboard audit cooldown precision

- [x] Align the reliability-alert numeric input with the API's inclusive 60–86,400 second range by using one-second steps instead of minute-only steps.
- [x] Add a Dashboard component regression asserting `step="1"` and saving a valid 61-second cooldown.
- [x] Preserve the existing `logs.manage` gate and isolated alert-settings save payload; destination and retention remain untouched.
- [x] No backend validation, audit service, API contract, schema, migration, command, RBAC or worker lifecycle change. No data/resource deletion or infrastructure mutation.
- [x] PR CI #53126670287 and post-merge CI #53126897749 passed all 7 jobs; Python 3.11/3.12/3.13 each passed 1,636 tests (44 skipped); PostgreSQL restore integration, Dashboard tests/build, security-quality and container builds passed.
- [x] Railway Bot/API/Dashboard/PostgreSQL deployments SUCCESS; 4/4 services online, one replica each, zero warnings/criticals, no pending work. Bot/API/Dashboard verifiers VERIFIED (IDs/evidence in README and AGENT_MEMORY).


### Part 766 — Audit notification delivery diagnostics

- [x] Add a guild-scoped read-only diagnostics endpoint backed by the existing `notification_diagnostics` query; preserve the 20-attempt bound and serialize only metadata (never outbox payload).
- [x] Require `logs.view` for inspection; keep retry/settings mutations under `logs.manage`.
- [x] Add on-demand expandable delivery-attempt history to Extended Management with loading, error and empty states; clear cached details on guild switch.
- [x] Add API route regression for guild scope, read-only permission, timestamps, attempt metadata and payload non-disclosure; add Dashboard component regression for on-demand loading and logs.view-only access.
- [x] PR CI #53130446762 and post-merge CI #53130699785 passed all 7 jobs; Python 3.11/3.12/3.13 each passed 1,637 tests (44 skipped), PostgreSQL restore integration, Dashboard tests/build, security-quality and container builds passed.
- [x] Gemini and Nemotron advisory reviews found no actionable findings. Review concerns were checked: actual dashboard access validates current Discord guild membership, `logs.manage` without `logs.view` is denied, and the diagnostics cache is cleared on guild switches (regression added).
- [x] Railway Bot/API/Dashboard/PostgreSQL deployments SUCCESS; 4/4 services online, one replica each, zero warnings/criticals. Bot/API/Dashboard verifiers VERIFIED (IDs/evidence in README and AGENT_MEMORY).


### Part 767 — Harden audit delivery diagnostics
- [x] Normalize failure categories, HTTP status labels, outbox statuses and attempt outcomes to documented bounded labels in API and Dashboard output.
- [x] Validate diagnostics result/history shapes, support ORM and mapping rows, sort newest-first and cap serialized history at 20; return generic 503 for malformed/service failures without leaking payloads or internal exceptions.
- [x] Add API/UI/service regressions for unknown values, malformed results, 404/503 behavior, permission boundaries and payload non-disclosure.
- [x] PR CI #53139998726 and post-merge CI #53140266091 passed all 7 jobs; Python 3.11/3.12/3.13 each 1,641 passed (44 skipped), PostgreSQL restore integration, Dashboard tests/build, security-quality and container builds passed. Gemini/Nemotron reviews found no actionable findings.
- [x] Deployed and runtime-verified as part of the Part 773 production release; see Part 774 for the latest deployment IDs and verifier evidence.

### Part 768 — Dashboard Operations guild isolation
- [x] Reset guild-scoped operations data, drafts, previews and one-time restore authorization when the selected guild changes.
- [x] Guard asynchronous loads so stale responses from an earlier guild or superseded refresh cannot overwrite current state.
- [x] Preserve lazy loading, per-guild API URLs and existing permission checks; add guild-switch and delayed-response regressions.
- [x] PR CI #53146571383 and post-merge CI #53147018449 passed all 7 jobs; Python 3.11/3.12/3.13 each 1,641 passed (44 skipped), PostgreSQL restore integration, Dashboard tests/build, security-quality and container checks passed. Gemini/Nemotron reviews found no actionable findings.
- [x] Deployed and runtime-verified as part of the Part 773 production release; see Part 774 for the latest deployment IDs and verifier evidence.

### Part 769 — Dashboard Operations in-flight action isolation
- [x] Guard asynchronous backup, scheduled-job and moderation case-note actions with selected guild ID and monotonic guild-generation token.
- [x] Ignore stale success/error/finalizer updates from old guild generations; invalidate pending operations on guild switch/unmount and reset busy state.
- [x] Preserve original guild-scoped request URLs, permissions, restore confirmation and no-auto-replay semantics; add late-response and A→B→A regressions.
- [x] PR #357 merged as `7a59c3d7258f1acb2332113926b341edc6876404`; PR CI #53151795760 passed 7/7 jobs; Python 3.11/3.12/3.13 each 1,641 passed (44 skipped), PostgreSQL restore integration, Dashboard tests/build, security-quality and container builds passed. Gemini/Nemotron reviews found no actionable findings.
- [x] Deployed and runtime-verified as part of the Part 773 production release; see Part 774 for the latest deployment IDs and verifier evidence.

### Part 770 — Release documentation reconciliation
- [x] Reconcile README milestone metadata, Dashboard isolation summary, roadmap and shared agent handoff after Part 769.
- [x] PR #358 merged as `1225114820eee10163f177feb981133ba5a020a3`; PR CI #53153631933 and post-merge CI #53153846020 passed 7/7 jobs.
- [x] Earlier free/trial deployment pause was lifted before the Part 773 production release; the old blocked-deploy status is historical and superseded by Parts 773–774.

### Part 771 — Dashboard duplicate React key fix
- [x] Use distinct stable guild-scoped key namespaces for sibling Dashboard Operations and Dashboard Extensions panels; preserve the GuildAvatar key.
- [x] Add a regression assertion for duplicate-key console warnings; Dashboard CI logs confirmed zero duplicate-key warnings.
- [x] PR #360 merged as `9b1b6c1bb38b2306edb7099e353c548d5d225ef1`; PR CI #3566 and post-merge CI #3567 passed 7/7 jobs.
- [x] Deployed and runtime-verified as part of the Part 773 production release; see Part 774 for the latest deployment IDs and verifier evidence.

### Part 772 — Moderation-case pagination deduplication and release-marker reconciliation
- [x] Deduplicate moderation cases by stable numeric ID within each API page and across appended pages, preserving current order, cursor, filters, guild isolation and request-generation guards.
- [x] Add overlapping-page regression coverage (repeated case ID plus new case ID); ensure the repeated case is rendered once and the new case is appended.
- [x] Implementation PR #362 merged as `c4b4e0afe0274a2280b4385904bdd7b972574c10`; PR CI #3570 and post-merge CI #3571 passed 7/7 jobs. Gemini/Nemotron advisory review feedback was checked against code and fixtures; no actionable findings remained.
- [x] Closeout documentation from the originally open PR #363 is incorporated here; its outdated free/trial rollout blocker is superseded by Parts 773–774.
- [x] Production rollout and runtime verification completed with Parts 767–771; see Part 774 for the latest production deployment and verifier evidence.

### Part 773 — Production rollout and runtime verification
- [x] Deploy Parts 767–771 to the existing Railway production Bot, API and Dashboard services; PostgreSQL remains unchanged.
- [x] Initial release commit `dd98cb6f1810e0dc0112ebbef4156912662b3322` deployed successfully; documentation closeout commit `34f1052af54f1b3778d273c6464e843905dbe939` was subsequently deployed to all three application services.
- [x] Bot, API and Dashboard runtime verifiers passed; latest deployment-specific verifier evidence is recorded under Part 774.
- [x] Final environment checks reported 4/4 services online, one replica each, zero warnings/criticals/recent failures and no pending work.

### Part 774 — Production status reconciliation and documentation integrity
- [x] Reconcile stale blocked-deployment notes and duplicated/malformed Part 767–773 entries across README, roadmap, release checklist and shared agent handoff.
- [x] Record the previously open Part 772 pagination-deduplication closeout from merged PR #362, including CI and review evidence.
- [x] Verify latest production Bot/API/Dashboard deployments and runtime behavior; preserve PostgreSQL and all existing infrastructure.
- [x] Ensure roadmap part headings are unique/increasing and README Phase 16 marker equals the latest fully completed release-checklist part.
- [x] No application code, schema/data, secrets/variables, billing, service/volume or infrastructure mutation; no deletion or paid agent dispatch.


### Part 775 — Moderation pagination cursor progress guard
- [x] Validate moderation history cursors as positive safe integers and require each appended page cursor to be strictly lower than the cursor used for that request.
- [x] Stop pagination when the API returns an equal, increasing, null or malformed cursor; retain the cases already loaded and their stable-ID deduplication.
- [x] Add a Dashboard regression for an increasing cursor; existing pagination regression is extended to cover a repeated cursor.
- [x] Preserve case ordering, filters, guild/request-generation isolation, permission checks and the existing API contract. No schema, migration, command, RBAC, audit-event or lifecycle changes.


### Part 776 — Audit-history pagination cursor validation
- [x] Add a shared positive-safe-integer cursor normalizer.
- [x] Apply validation to workspace audit cursor, audit filter/clear responses and appended audit pages.
- [x] Stop audit pagination on invalid, equal or increasing cursors; preserve already loaded events and ID deduplication.
- [x] Reuse the same validator for moderation cursor handling from Part 775.
- [x] Add regression coverage for invalid initial audit cursors and repeated appended cursors.

- [x] PR CI and post-merge CI passed 7/7 jobs; Python 3.11–3.13 each passed 1,641 tests (44 skipped), PostgreSQL restore integration, Dashboard 139 tests/build, security-quality and container builds.
- [x] Deployed production application commit `59178665e917fe27cb20bc963d020121a83c14c9` to Railway Bot/API/Dashboard; API readiness/database, Dashboard sign-in and Bot traceback verifiers passed. PostgreSQL unchanged.


### Part 777 — Moderation clear-filter cursor normalization
- [x] Reuse `normalizeHistoryCursor()` when moderation filters are cleared; do not store unvalidated API cursor values.
- [x] Defensively normalize clear-filter `cases` and initial/filter/clear audit `events` payloads to arrays, preventing malformed API shapes from crashing Dashboard history rendering.
- [x] Add regressions for negative, fractional, unsafe-integer and string cursors, and malformed/non-array case collections.
- [x] PR #374 merged as `75139090292e409e2eb510de82ee69d81c9d798d`; PR CI #53239926996 and post-merge CI #53240198118 passed 7/7 jobs. Python 3.11–3.13 each passed 1,641 tests (44 skipped); PostgreSQL restore integration, Dashboard 147 tests/build, security-quality and container builds passed.
- [x] Deployed application commit `75139090292e409e2eb510de82ee69d81c9d798d` to Railway Bot `5526ef67-c5ab-4876-aee1-86ed155aad25`, API `acacdef4-ea9b-45e8-a754-7e9129cc9bd6`, and Dashboard `bc8dcb66-baac-4154-8e25-cd3dfea5a7da`. API readiness HTTP 200/database connected; Dashboard Discord sign-in rendered; Bot zero traceback matches/60s.
- [x] Final Railway environment: Bot/API/Dashboard/PostgreSQL 4/4 online, one replica each, zero warnings/criticals/recent failures, no pending deployment work. PostgreSQL unchanged. README Phase 16 marker advances through Part 779.


### Part 779 — Dashboard ticket-panel inventory (complete)

- [x] Expose a read-only inventory of up to 25 persistent ticket panels through the authenticated, guild-scoped `/community` route using `community.manage`.
- [x] Return exactly panel ID, channel ID, message ID, creator ID, active state and creation timestamp; do not expose ticket transcript/content.
- [x] Render active/inactive state and a validated Discord message link; normalize missing/malformed optional panel arrays. Keep publish/deactivate/full paginated inventory bot-only.
- [x] Add API guild-scope/order/limit/metadata/403 tests and Dashboard rendering regression; verify the existing `0072_ticket_panels` migration and pre-query permission guard.
- [x] PR #380 merged as `375f4e063d8edda9a8ca05e1f32aeb3171131015`; PR CI #53290442872 and post-merge CI #53290655398 passed 7/7 jobs; Gemini/Nemotron reviews triaged with no remaining actionable blocker.
- [x] Deploy API `869eacd3-fc3a-4a31-aa4f-3b322f72f4d8`, Dashboard `7b4f8eb4-a77d-4b28-8f58-08a05ee14d5b`, Bot `7a2fbc83-b4d8-435e-b222-05a388ebc936`; PostgreSQL unchanged.
- [x] API, Dashboard sign-in and Bot runtime verifiers passed; Railway production 4/4 online, one replica each, zero warnings/criticals/recent failures and no pending work.




### Part 780 — Dashboard ticket-panel pagination and status filters (completed 2027-01-02)

- [x] Add the `community.manage`-protected `GET /api/v1/guilds/{guild_id}/community/ticket-panels` page endpoint backed by `CommunityWorkflowService.list_ticket_panels_page`; validate limit 1–25, page 1–1000 and `all`/`active`/`inactive` status values.
- [x] Extend Extended Management with authoritative first-page loading, Previous/Next controls, status filtering, stale-request guards, and loading/error/empty/malformed-response handling.
- [x] Keep the route read-only and metadata-only; preserve guild isolation and bot-only publish/deactivate lifecycle. No transcript exposure, schema migration or data mutation.
- [x] Add API tests for metadata, empty results, pagination, invalid query values and permission denial; add Dashboard tests for first-page loading, next/previous, filter reset, valid empty results and malformed responses.
- [x] PR #382 merged as `0874130b4bad617bfc7953bed5ae221e4f1385af`. PR CI #53293285548 and post-merge CI #53293508473 passed 7/7 jobs; Python 3.11/3.12/3.13 each passed 1,655 tests / 44 environment-gated skips. PostgreSQL restore integration, Dashboard build, security-quality and container builds passed.
- [x] Railway Dashboard `b5af5ecb-7346-4cc7-a183-e65db4759b5c`, API `1b6a3df8-b14f-49d3-9d19-784a60b21995`, Bot `33108e91-1aa6-4716-aa60-3859f1591218` deployed successfully; PostgreSQL `6127b4c1-fd8f-4807-91e6-023b75f6f1e8` unchanged. Production is 4/4 online, one replica each, zero warnings/criticals/recent failures, no pending work.
- [x] Initial Bot/API deployments and verifiers passed; the first Dashboard browser check used a private address and was UNDECIDABLE. A later public browser check used an incorrect expected page-text assertion and was corrected. On latest main commit `abd16f863f1a13111d6ba3ac7cef1c4b5dc449a6`, corrected verifiers passed: Bot `f049ac3d-ec28-4536-9a82-bfe3c69537ba` (0 traceback matches/60s), API `f66b9583-3ef7-4d8f-aca3-746f57bf00e7` (`/health/ready` HTTP 200/database connected), and public Dashboard `90f94c77-e7f9-49ac-87cb-e249ecd5846d` (SERVER MANAGEMENT, Connect your Discord account, Continue with Discord).
- [x] Update README Phase 16 marker, API/feature docs, release checklist, shared memory and coordination handoff with final evidence.
- [x] No deletions, destructive DB operations, schema/data changes, paid Railway agents, VMs or automations. Issue #172 remains open pending a separately approved, billable Railway Agent dispatch.


### Part 781 — Dashboard persistent ticket-panel deactivation (completed 2027-01-02)

- [x] Add the guild-scoped `DELETE /api/v1/guilds/{guild_id}/community/ticket-panels/{panel_id}` endpoint with `community.manage` checked before database access.
- [x] Persist the inactive state first through the existing `CommunityWorkflowService`; retain both the database panel record and Discord message.
- [x] Best-effort disable the exact persistent button custom ID on the original Discord message. The existing component handler remains database-authoritative if Discord denies, rate-limits or cannot complete the edit.
- [x] Record the existing metadata-only `ticket_panel_deactivated` audit event and include whether Discord message editing succeeded.
- [x] Add an active-only Dashboard action, stale-request invalidation, reload after mutation and clear feedback when the retained Discord message cannot be updated.
- [x] Add API tests for guild scope, permission-before-DB, component payload, audit metadata, Discord 403/404/500/502/503/504 responses, unexpected transport timeout and already-inactive idempotency/no PATCH; add a Dashboard test for post-action refresh, inactive action hiding and warning state.
- [x] Final PR CI #53295465601 and post-merge CI #53295732680 each passed 7/7 jobs. Python 3.11/3.12/3.13 each passed 1,665 tests (44 environment-gated skips); PostgreSQL restore integration, Dashboard 149 tests/build, security-quality and container builds passed. The earlier run #53295190922 caught a missing README Part 781 release-history heading; the heading was added and the final matrix passed.
- [x] Gemini advisory review of the final code head found no actionable findings. Nemotron review suggestions were triaged: unreachable response combinations and guild-reset behavior were checked against the service/React effect; unexpected transport exceptions are now logged and handled; already-inactive idempotency is explicitly tested. The final on-demand free Nemotron review was skipped because the shared daily free quota was exhausted; no paid fallback was used.
- [x] PR #385 merged as `8a3339852a2eb612e20e0c4955f5030ace6831c8`; Railway Bot `f3936b98-c83f-4b8b-a558-687e512e9e3c`, API `e6968891-5802-4676-b1f5-cae9f2b681e1`, Dashboard `e2340698-7fdc-454f-bb88-79e5bb26ad18` deployed SUCCESS on the same commit; PostgreSQL `6127b4c1-fd8f-4807-91e6-023b75f6f1e8` unchanged. All four services online, one replica each, zero warnings/criticals/recent failures and no pending work.
- [x] Runtime verifiers passed: Bot `7a2200ff-7bd0-4a78-90d1-8bd559c106da` (0 traceback matches/60s), API `b010f6c4-1d9b-4921-88ee-b7404ddc6110` (`/health/ready` HTTP 200/database connected, 739 ms), Dashboard `7537c1fb-73bc-4457-8be1-e32f164540ce` (public page showed SERVER MANAGEMENT, Connect your Discord account and Continue with Discord).
- [x] No ticket/panel/message deletion, transcript exposure, schema migration, data reset, unrelated infrastructure/billing change or paid agent dispatch.


### Part 782 — Dashboard persistent ticket-panel publishing (completed 2027-01-02)

- [x] Add guild-scoped `POST /api/v1/guilds/{guild_id}/community/ticket-panels`, requiring `community.manage` before database or Discord access.
- [x] Validate the selected channel against the requested guild's live channel list, require a text channel and an existing configured ticket category.
- [x] Publish one inert placeholder, persist the panel binding inactive, activate the persistent component only after persistence, then activate the DB row and record metadata-only audit details.
- [x] On component activation failure, retain the row/message, best-effort remove components and enforce inactive state. Ambiguous Discord POST outcomes are never automatically retried.
- [x] Add the Dashboard text-channel picker, busy/validation state, single-attempt POST, success feedback and inventory refresh while preserving existing prefix/slash publishing commands.
- [x] Add API payload, guild/RBAC, invalid-channel, staged-activation, audit and no-retry tests; add Dashboard success and uncertain-outcome/no-retry tests.
- [x] Update Dashboard API and feature-map documentation.
- [x] Gemini final-head review on `bfdbaf62896e4380b0959f8b5dd8684d145c56a4` found no actionable findings. Optional review feedback about future snowflake-length changes was checked; current validation intentionally matches the backend's signed-BIGINT contract.
- [x] PR #388 merged as `3727b6186075cbb5e70668069fcf99a019c929c7`. PR CI #53298238323 and post-merge CI #53298499489 each passed 7/7 jobs. Python 3.11/3.12/3.13 each passed 1,670 tests / 44 skipped; PostgreSQL restore integration, Dashboard tests/build, security-quality and container builds passed. An earlier run caught the missing README Part 782 release-history heading; it was added and the final matrix passed.
- [x] Railway Bot `9db09bce-86f3-4834-9ee8-9f6afaf18798`, API `925d6252-618f-49e6-b05b-451e04ab2d5f`, Dashboard `58b12676-60f3-4e3c-a3d3-11fc2dbcc665` deployed SUCCESS on the merged commit; PostgreSQL `6127b4c1-fd8f-4807-91e6-023b75f6f1e8` unchanged. Production 4/4 online, one replica each, zero warnings/criticals/recent failures and no pending work.
- [x] Runtime verifiers passed: Bot `a97ccc8f-cbd5-4f71-a4a8-ec197362c5bd` (0 traceback matches/60s), API `e1f62223-4202-4410-a6f2-3c93c1cd1dc8` (`/health/ready` HTTP 200/database connected, 631 ms), Dashboard `07b93920-db8e-41c4-aa0d-07f5680b9cc0` (public server-management and Discord sign-in controls visible).
- [x] No panel/message/ticket/transcript/row/branch/service/resource deletion, schema migration, DB reset, paid Railway Agent/model/VM/automation, billing or unrelated infrastructure change. Issue #172 remains open because its Railway Cloud Agent dispatch acceptance is billable and blocked by HTTP 402.


### Part 783 — Paginated Dashboard ticket inventory and closed-ticket history (completed 2027-01-02)

- [x] Add guild-scoped GET /api/v1/guilds/{guild_id}/community/tickets guarded by community.manage before DB access.
- [x] Add bounded newest-first pagination, all/open/closed/other status filters and optional opener-ID filtering.
- [x] Select only safe ticket metadata plus a SQL transcript-availability boolean; never select transcript text.
- [x] Add Dashboard status/opener filters, pagination, stale-request invalidation, loading/error/empty/malformed handling and metadata-only ticket rows.
- [x] Preserve existing close-ticket durable job path and prefix/slash ticket commands.
- [x] Add service/API/UI regression coverage for guild scope, filters, pagination, transcript privacy and malformed/unauthorized requests.
- [x] Update Dashboard API and feature-map docs.
- [x] Final PR CI #53300563269 and post-merge CI #53300805816 each passed 7/7 jobs. Python 3.11/3.12/3.13 each passed 1,675 tests / 44 skipped; PostgreSQL restore integration, Dashboard 152 tests/build, security-quality and container builds passed. Gemini final-head review found no actionable findings.
- [x] PR #391 merged as `51a640491d45488aa4f49fb6a6014177cfbc8bdd`; issue #390 closed. Railway Bot `5543c424-f06d-49cc-9820-43a1140a4cbd`, API `29a452be-1031-4912-a31e-2e91221a2c42`, Dashboard `e812c8c3-c7b5-4e14-8356-8428eadd16bb` deployed SUCCESS; PostgreSQL `6127b4c1-fd8f-4807-91e6-023b75f6f1e8` unchanged.
- [x] Runtime verifiers passed: Bot `16f7d22e-b81b-4b71-86d3-b3bc58356d4a` (0 traceback matches/60s), API `ac8b8950-c193-4705-8fc2-8f7c2bb53f21` (`/health/ready` HTTP 200/database connected, 1,000 ms), Dashboard `ee3afa60-04aa-4505-9053-0c9976655f6a` (public server-management page and Discord sign-in action visible). Production 4/4 online, one replica each, zero warnings/criticals/recent failures and no pending work.
- [x] README release marker, release checklist, shared memory and coordination updated with final production evidence.
- [x] No ticket/transcript/message/panel/row/branch/service/resource deletion, schema migration or data reset; no paid agent/model/VM/automation dispatch, billing or unrelated infrastructure change.

### Part 784 — Dashboard ticket settings hydration (complete; merged, CI-verified and deployed)
- [x] Include the selected guild's existing ticket category, staff role, transcript destination and safe update metadata in the existing `community.manage`-protected `/community` response.
- [x] Return only string IDs/nulls and update metadata; do not expose ticket or transcript content. No new endpoint or schema migration.
- [x] Hydrate the Dashboard ticket-settings form from the selected guild response during load/refresh/server switch, so saving an edit preserves the other persisted fields.
- [x] Add API permission/guild-scope/metadata and Dashboard hydration/save-preservation regressions.
- [x] Update Dashboard API and feature-map documentation.
- [x] Complete PR CI and advisory review; resolve actionable findings.
- [x] Merge and deploy Bot/API/Dashboard; verify runtime health; PostgreSQL unchanged.
- [x] Update README release marker, release checklist, shared memory and coordination with final production evidence.
- [x] No ticket/settings/message/panel/row/branch/resource deletion, schema/data reset, paid agent or billing/infrastructure change.

### Part 785 — Dashboard ticket operations summary (complete; merged, CI-verified and deployed)
- [x] Expose the existing `CommunityWorkflowService.ticket_operations_summary` aggregate in the guild-scoped `community.manage` response.
- [x] Return only five aggregate counts: open/closed/other tickets and active/inactive panels. The existing service uses one aggregate SQL statement and never loads ticket rows or transcript content.
- [x] Render labelled aggregate counts separately from the paginated ticket inventory in Extended Management.
- [x] Add API and Dashboard regression coverage; preserve existing bot `;ticket stats` and `/ticket stats` behavior.
- [x] Update Dashboard API and feature-map documentation.
- [x] Complete PR CI and advisory review; resolve actionable findings.
- [x] Merge and deploy Bot/API/Dashboard; verify runtime health; PostgreSQL unchanged.
- [x] Update README release marker, release checklist, shared memory and coordination with final production evidence.
- [x] No ticket/transcript/message/panel/row/branch/resource deletion, schema/data reset, paid agent or billing/infrastructure change.


### Part 786 — Confirmed single-member Dashboard moderation (complete; merged, CI-verified and deployed)
- [x] Add strict guild-scoped queue API for one warn/timeout/kick/ban/softban durable job.
- [x] Require action-specific Calypsa RBAC before DB access, exact typed confirmation, valid target snowflake, bounded reason and timeout-only duration.
- [x] Persist authenticated actor/target/action/reason/duration in existing `moderation_action` job with one attempt; API never calls Discord.
- [x] Expose action-specific capability flags in guild overview and add Dashboard form with guild-scoped stale-response handling.
- [x] Preserve worker-side membership, hierarchy, Discord permission, exemption and RBAC revalidation through existing `ModerationService`.
- [x] Add API/UI regression coverage and update Dashboard API/feature map.
- [x] Add/confirm worker regression coverage for live execution and ambiguous-outcome behavior.
- [x] Complete CI and advisory review; resolve actionable findings.
- [x] Merge, deploy Bot/API/Dashboard and verify runtime; PostgreSQL unchanged.
- [x] Close out Parts 784–786 README/release checklist/shared memory/coordination with verified production evidence.
- [x] No mass targeting, schema/data reset, deletion, paid agent/model/VM/automation, billing or unrelated infrastructure change.


### Part 786 production evidence (2027-01-02)
- PR #398 merged as `01314d68c936968286518419cccf7a4f0ac0c142`; PR CI and post-merge CI run #53308402844 passed all 7 jobs; Gemini final-head review had no actionable findings.
- Railway Bot `893ffc5c-180f-4d12-87ee-5503d5c42a49`, API `ee752b18-c0bc-4e01-a9e2-0b6f224c6ff4`, Dashboard `898142c1-426f-43e1-ae2c-cb01f6a7bed7` SUCCESS; PostgreSQL unchanged. Verifiers: Bot `a53907eb-65b2-4e6d-a8e7-d7543913e3d7`, API `11a0a603-a003-40f8-a250-f3b7312b1a1b`, Dashboard `31076280-a987-49f6-a014-7079613bdc6b` all VERIFIED.
- Environment: 4/4 online, zero warnings/criticals/recent failures, no pending work. No schema/data/resource deletion or paid agent/billing/infrastructure changes.

### Part 787 — Safe Discord role creation from Extended Management (merged, deployed and verified)
- [x] Add strict guild-scoped API to queue one durable role_action create job with roles.manage checked before DB access.
- [x] Accept only a bounded printable role name, optional #RRGGBB colour and exact CREATE DISCORD ROLE confirmation; reject reserved names/control characters/invalid colours.
- [x] Expose action-specific roles.manage capability and add the Dashboard safe-default role creation form.
- [x] Worker re-fetches operator/bot membership and live roles, rechecks Calypsa RBAC and Discord Manage Roles, serializes per-guild creation, rejects duplicate names and creates no-permissions/non-hoisted/non-mentionable role.
- [x] Record metadata-only discord_role_created audit event; no direct Discord side effects from API.
- [x] Add API/UI/worker regression coverage and update Dashboard API/feature-map docs.
- [x] PR #401 merged; CI passed 7/7 and Gemini review found no actionable findings.
- [x] Correct service-targeted Bot, API and public Dashboard verifiers passed; live Railway service mapping was corrected in shared documentation.
- [x] README release marker, release checklist, shared memory and coordination updated with corrected production evidence.
- [x] No role deletion, schema/data reset, paid agent/model/VM/automation, billing or unrelated infrastructure change.

### Part 788 — Dashboard single-member Discord role assignment and revocation (merged, deployed and verified)
- [x] Add strict guild-scoped API to queue one assign/revoke action under roles.manage before DB access.
- [x] Validate canonical ASCII member/role snowflakes, action-specific typed confirmation, bounded printable reason and no extra payload fields.
- [x] Queue one existing role_action external-effect job with max_attempts=1; API never calls Discord.
- [x] Worker re-fetches actor, target, bot and roles; rechecks RBAC, Discord Manage Roles, live role hierarchy and target constraints; serializes same-guild role changes and rechecks live state under lock.
- [x] Add one-role assignment/revocation with metadata-only audit events and idempotent no-op behavior; uncertain Discord outcomes remain delivery_unknown and are never replayed.
- [x] Add Dashboard form, action-specific confirmation and guild-switch-safe response handling.
- [x] Add API, worker and UI regressions; update API/feature/roadmap/release/README/agent handoff docs.
- [x] Compatibility fix: reject control characters in Dashboard moderation reasons at API, UI and worker layers; update regression tests.
- [x] PR #403 merged; PR and post-merge CI each passed all 7 jobs; Gemini review found no actionable findings.
- [x] Railway Bot, API and public Dashboard verifiers all passed; all four services online, no warnings/failures/pending work; PostgreSQL unchanged.
- [x] No role deletion, role permission/position mutation, bulk targeting, schema/data reset, paid agent/model/VM/automation, billing or unrelated infrastructure change.


### Part 789 — Searchable live role picker for Dashboard member-role changes (implementation submitted; CI/release pending)
- [x] Reuse the existing `roles.manage`-protected guild role catalog; no new API route or Discord write path.
- [x] Load role catalog lazily when Extended Management opens and refresh on reopen/manual refresh; guard stale responses by operation generation and clear state on guild switch.
- [x] Replace manual role-ID entry with name search plus accessible native select displaying name, color and position; submit only the selected ID to the existing durable assignment/revocation endpoint.
- [x] Isolate catalog loading, empty and failure states from backups, scheduled jobs and other operations; clarify no-match results.
- [x] Add frontend regression coverage for catalog loading, search/selected-ID payload and catalog failure.
- [x] Add/confirm stale-guild response regression and complete full CI/advisory review; resolve actionable findings.
- [x] Merge, deploy Bot/API/Dashboard and verify runtime; PostgreSQL unchanged.
- [x] Close out issue, README, release checklist and agent handoff with verified production evidence.
- [ ] No new write route, bulk assignment, role deletion, permission/position editing, schema/data reset, paid agent/model/VM/automation, billing or unrelated infrastructure change.
- [x] Add/confirm stale-guild response regression; full CI 7/7 and Gemini advisory review passed with no actionable findings.
- [x] PR #406 merged as 28e0ce9332138113e82885c76895cfb192a30f6b; PR CI #53319501599 and post-merge CI #53319741303 passed all 7 jobs.
- [x] Railway production: Bot e43490e5-7859-4528-851d-1fb93fedfbb9 (0 traceback matches/60s), API 726ec650-fa01-44dc-9aba-c1aa94ac37c4 (/health/ready HTTP 200, DB connected), Dashboard 36670458-4530-4b23-a349-ffee8445ea7f (public landing/sign-in verifier passed). All 4 services online; no warnings, failures or pending work; PostgreSQL unchanged.
- [x] Close issue #405 and update README, release checklist and agent handoff with verified production evidence.
- [x] No new write route, bulk assignment, role deletion, permission/position editing, schema/data reset, paid agent/model/VM/automation, billing or unrelated infrastructure change.
