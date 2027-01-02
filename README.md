# Calypsa

A modular, multi-guild Discord management bot built in reviewable phases.

## Current status

**Phases 1–13 implemented; Phase 14 Operational Observability Parts 1–14, Phase 15 Production Readiness through Part 463, and Phase 16 Release Verification through Part 789 implemented.**

Parts 767–788 are merged, CI-verified and deployed to Railway production. Current production source is `bb73fdc4789624a4a982bec5c49152f67aa2a853`; Bot deployment `be697407-0e54-4714-82f9-2112ef0d58a3`, API `f20762b6-60f9-405a-a31c-e42e2f1a78ff` and Dashboard `247c6716-59e8-4ae4-93dc-3f3f0356f0c8` are successful. Railway's live service list confirms Bot=`Calypsa` (26baf8ea), API=`Calypsa API` (ad7856f0), Dashboard=`Calypsa Dashboard` (3ce88b49). Parts 783–785 complete paginated ticket inventory, ticket-settings hydration and ticket/panel operation summaries; Part 786 adds the confirmed single-member moderation queue; Part 787 adds safe default Discord role creation; Part 788 adds confirmed single-member Discord role assignment/revocation; Part 789 adds the searchable live role picker. PR #403 CI run `53313707418` and post-merge main run `53314002363` both passed all 7 jobs; Gemini review found no actionable findings. Correctly targeted Railway verifiers passed: Bot had 0 traceback/unhandled-exception matches over 60s; API `/health/ready` returned HTTP 200 with `database=connected` in 706ms; public Dashboard loaded and displayed `SERVER MANAGEMENT`, `Your servers.` and `Continue with Discord`. All four services are Online with zero warnings/critical issues/recent failures. PostgreSQL `adaf26a7-1a7b-48f5-beba-7d761bce03dc` is unchanged. No schema migration, data reset or resource deletion was performed.

- Python package layout, environment validation, Discord client and graceful shutdown
- Async SQLAlchemy 2.x engine/session factory and PostgreSQL/asyncpg support
- Alembic migrations for guild settings, RBAC and moderation case history
- Guild-scoped RBAC with role hierarchy, overrides and exemptions
- Discord Linked Roles verification through confidential OAuth, state/issuer validation and verifiable account-age metadata (Parts 584–587)
- Slash-command management of Calypsa roles: list, create, delete, assign,
  revoke and permission grants, with actor-vs-target priority enforcement
- Slash massban confirmation is requester-bound and one-shot against concurrent confirm/cancel callbacks (Part 552)
- The ephemeral massban confirmation view marks itself expired and disables both controls when its 60-second window ends; it does not interrupt an action already in progress (Part 553)
- Scheduled-job cancellation takes a row lock before changing a queued/approval-pending job, so it cannot race a worker's `SKIP LOCKED` claim and leave a cancelled job executing (Part 556)
- Scheduled-job retry, terminal failure, lease recovery and attempt-exhaustion transitions now write atomic audit events without copying error text into the audit record (Part 558)
- Moderation service: warn, timeout/mute, kick, ban, softban, bounded massban with independent second-staff approval or explicit RBAC bypass; direct bypass revalidates `moderation.massban`, `moderation.massban.bypass_approval`, and `moderation.ban` at the shared service boundary before audit or execution (Part 566), alongside Discord permissions, hierarchy, exemptions, batch/reason validation (Parts 539–548), and staff statistics
- Moderation actions distinguish definite denials from ambiguous Discord outcomes; partial softban/timed-role changes remain visible as partial cases and direct commands require state inspection before retrying (Parts 657–659).
- Durable per-guild case numbers and pending/completed/failed/partial case states
- Database-bound slash command callbacks acknowledge interactions before RBAC/database work; CI checks this ordering across registered commands.
- Moderation checks include Calypsa permission, actor and bot Discord permissions,
  Discord role hierarchy and target exemptions
- Channel management: service-level numeric validation, normalized Discord failures, guild isolation and concurrent lock-claim rollback (Parts 465–468); bot-command and Dashboard per-channel lock/unlock/slowmode, typed-confirmation purge, and server-wide full/slow/disable lockdown. Bulk lockdown is authorized by `channels.lockdown` plus Discord Manage Channels checks; ordinary per-channel actions retain their specific Calypsa permissions. Ambiguous Discord outcomes are audited as `delivery_unknown` and never automatically replayed (Parts 646–651).
- Persistent audit metadata for message, member, voice, channel, role, guild and invite events
- Invite attribution is best-effort: unexpected Discord invite-fetch failures are isolated so member-join blacklist, quarantine, role and greeting workflows continue (Part 728).
- New-member role assignment is fail-closed across snapshot restoration, staff-managed persisted roles and autorole when quarantine is active/unknown or screening fails; autorole shares the member-scoped quarantine lock through its Discord edit (Part 729).
- Temporary-role grant, rollback and expiry share a PostgreSQL advisory lock; ambiguous Discord outcomes retain expiry tracking, failed extensions restore the prior timer, and Dashboard execution rechecks `roles.manage` (Part 732).
- Temporary-role expiry cannot be attached to an untracked role the member already has, protecting pre-existing permanent roles across prefix, slash and Dashboard grants while allowing tracked temporary-role extensions (Part 733).
- Per-guild audit notification destination and RBAC-protected /audit status, channel, disable and recent commands
- Database-backed AutoMod settings, keyword/domain rules, spam/mention/emoji/attachment checks and incident history
- Configurable account-age screening with a dedicated quarantine role, persistent quarantine records, manual staff release and audit events
- Phase 8 security monitoring: join-burst detection, audit-log-based channel/role deletion and permission-change detection, honeypot channel, trusted-member allowlist and persistent security incidents
- Prefix command interface with dynamic paginated help, moderation, massban, channel management, RBAC role management, audit, AutoMod, quarantine, security, community workflows (including staff report resolution), giveaways, staff ticket queue, tickets and blacklist management
- Phase 11: warning escalation policies, private moderation case notes and configurable per-rule AutoMod punishment actions, with prefix and slash command interfaces
- Phase 12: guild-scoped configuration backups, checksum verification, read-only restore preview, actor-bound one-time authorization, and transaction-scoped additive restore with role-ID remapping; BackupService validates IDs, UUIDs, tokens and cleanup bounds before database access (Part 537)
- Full PostgreSQL database backups are available as an opt-in bot lifecycle worker: custom-format `pg_dump`, client-side AES-256-GCM encryption, private Backblaze B2 upload, full remote SHA-256 verification, 14-copy, version-aware retention using exact B2 object VersionIds, and an 8 GiB per-bucket safety ceiling. The feature remains disabled until its B2 credentials and separately stored encryption key are configured; it never restores to production automatically (see `docs/postgres-backups.md`).
- Phase 13: durable scheduled jobs, supervised worker, delegated approval, at-most-once external-effect safeguards for messages, moderation, channel changes, community announcements and ticket closure, job-type-specific manual outcome resolution, bounded retention, operational health diagnostics, and failed-job recovery (Parts 649–657)
- Dashboard Extended Management: permission-gated channel controls and lockdown; Carl-bot-style reaction/button/dropdown role panels; durable scheduled-operation review; configurable welcome/leave/boost announcements; and a durable invite tracker showing recent member-to-inviter attribution (Parts 642–657, 667–668).
- Dashboard Community management includes a guild-scoped, paginated persistent ticket-panel inventory with active/inactive filtering, safe Discord message links and a database-first Deactivate action. Deactivation keeps the panel record/message for audit/history and disables the Discord button when the API can update it; publishing remains bot-only (Parts 779–781).
- Dashboard Operations isolates all guild-scoped data and in-flight actions across server switches, including A→B→A transitions and component cleanup (Parts 768–769); sibling Dashboard panels use distinct stable React key namespaces to prevent duplicate-key warnings (Part 771).
- Reaction-role conflict diagnostics keep older collisions discoverable outside the 100-row preview, filter candidates in SQL, index normalized identities once per response, and isolate conflicts by both message and channel (Parts 663–666).
- Phase 14: staff-gated runtime status with gateway latency, database and process telemetry, event-loop lag, container-memory utilization, and scheduler-worker state; it now also reports global scheduled-job backlog, oldest due age, pending approvals, expired leases, failed jobs and delivery-unknown outcomes without exposing job payloads.

Prefix commands use `COMMAND_PREFIX` (default `;`; for example `;help`).
The prefix interface mirrors the slash-command feature groups. Browse all 40 registered RBAC keys with `/permission-catalog` or `;permission-catalog [page]`; Discord's autocomplete limit is 25 suggestions per query, so the catalog command provides the complete list. New role-permission grants accept only the 40 registered catalog keys; the special global `*` grant remains restricted to the seeded Admin role. Existing legacy keys can still be removed, with an audit event, so stale grants can be cleaned safely. Massban request, cancellation, review, inspection and listing services validate actor identity and enforce requester/reviewer access at the shared service boundary; execution also revalidates Discord Ban Members and validates direct target batches before bypass audit.
- General: `help`, `ping`, `status`, `permissions [@member]`, `permission-catalog [page]`
- Moderation: `warn`, `timeout`/`mute`, `kick`, `ban`, `softban`, `massban`, `massban-cancel`, `massban-requests`, `massban-inspect`, `massban-review`, `case`, `case-note`, `case-notes`, `modstats`, `warnings status/configure/disable`
- Channels: `purge`, `lock`, `unlock`, `unlock-all`, `slowmode`, `lockdown full/slow/disable`, `panic`
- RBAC: `permissions [@member]` (effective permission inspection), `permission-catalog [page]` (all registered keys), `role list/create/delete/assign/revoke/permission`
- Role lifecycle: `roles autorole`, `roles reaction add/remove`, `roles temp`, `roles persist add/remove/list`
- Audit: `audit status/channel/disable/recent`
- AutoMod: `automod status/enable/disable/configure/keyword-add/keyword-remove/domain-add/domain-remove/rules/incidents/actions/action-set`
- Quarantine: `quarantine setup/release/disable`
- Security: `security status/raid/nuke/alert/honeypot/allow/incidents`
- Community: `community config`, `suggest`, `report`, `report-resolve`, `poll`, `poll-results`, `afk`; report resolution requires `community.manage` and writes actor-attributed audit metadata.
- Automation: `schedule create/list/cancel/requests/approve/reject/inspect/resolve/health`
- Backup & Recovery: `backup create/list/verify/preview/restore-request/restore-confirm`

Use `;help <command>` for syntax. Prefix massban requires the explicit `CONFIRM` argument. Prefix lockdown uses `;lockdown full`, `;lockdown slow [seconds|disable]`, or `;lockdown disable`; `;panic` is an argument-free alias for full lockdown. The retired `CONFIRM` forms are rejected for lockdown and panic. Slash `/lockdown` exposes the same `full`, `slow`, and `disable` modes, while `/panic` is also argument-free. All paths retain their Discord and Calypsa permission checks plus per-channel safety validation. AutoMod punishment actions remain delete-only unless explicitly configured. Use `;automod actions` to inspect policies and `;automod action-set <rule_type> delete` or `;automod action-set <rule_type> timeout <minutes>` to configure one. Supported rule types: `anti_spam`, `invite_link`, `anti_link`, `keyword`, `blocked_domain`, `mention_spam`, `emoji_spam`, `attachment_limit`. Message deletion requires Manage Messages; automatic timeouts additionally require Moderate Members and a higher bot role than the target. Warning escalation is disabled by default; configure it with `;warnings configure <threshold> <timeout_minutes> [window_days]`. It requires `moderation.warning_policy.manage` and automatically times out a member after the configured number of completed warnings, only when the issuing moderator and bot both have the required timeout permission and role hierarchy. Staff can add private notes with `/case-note` (or `;case-note` when Calypsa can delete the invoking message) and view them with `/case-notes` or `;case-notes` (sent by DM). Massban accepts only 1–5 unique positive ASCII decimal Discord snowflake IDs
within PostgreSQL BIGINT range; Unicode digit lookalikes, signs, zero, leading-zero forms, duplicates,
empty list entries and out-of-range values are rejected identically by prefix
and slash commands.
When AutoMod is disabled, its per-guild state is briefly cached to avoid opening a
PostgreSQL session for every ordinary message; changes made through bot commands
invalidate that cache immediately.

Security configuration is disabled by default and requires the Calypsa `security.manage`
permission. Use `;security status`, `;security raid on 8 10`, `;security nuke on 3 10`,
`;security alert #security-logs`, `;security honeypot #new-members`, and
`;security allow add @member reason`. Use `;security allow remove @member` and
`;security incidents` to manage trusted members and review detections. If you customize `COMMAND_PREFIX`, replace `;` in these examples with your configured prefix.

Anti-raid detects join bursts and sends an alert; it does not automatically lock channels
or mass-quarantine members. Anti-nuke correlates recent Discord audit-log events for
channel deletion, role deletion and role permission changes; it alerts staff but does not
automatically punish administrators. Honeypot messages from non-allowlisted members are
deleted and logged. Detection windows are process-local, so multi-replica deployments
should use a shared event store before relying on cross-replica thresholds. Configure an
alert channel and grant the bot View Audit Log for anti-nuke and Manage Messages in the
honeypot channel. Apply migration `0008_security` with `alembic upgrade head`.

Guild-only slash commands are available for `/purge`, `/lock`, `/unlock`,
`/slowmode`, `/lockdown`, `/unlock-all`, `/panic`, `/warn`, `/timeout`, `/mute`,
`/kick`, `/ban`, `/softban`, `/massban`, `/massban-cancel`, `/massban-requests`, `/massban-inspect`, `/massban-review`, `/case`, `/modstats`, `/audit`, `/report`, `/report-resolve`, `/poll`, `/poll-results`, `/suggest`,
`/permissions [member]`, `/permission-catalog`, `/ticket setup/panel/panel-disable/panels/list/open/close`, and `/automod` subcommands.
Mute uses Discord's native timeout feature. Massban is capped at five members and records request and per-target execution results durably. A separate staff approval is required by default; users granted both `moderation.massban` and the explicit `moderation.massban.bypass_approval` permission can execute directly after requester confirmation. Direct execution still enforces `moderation.ban`, Discord Ban Members, hierarchy and exemption checks, and writes an explicit bypass audit event. The configurable
role-based mute workflow is implemented with prefix and slash commands, durable
moderation cases, audit events and restart-safe temporary-role expiry. The dashboard OAuth flow is production-verified: `/health/auth-ready` returns HTTP 200, Discord sign-in creates a valid session, and manageable server discovery is working. Extended Management data is now cleared and reloaded when switching servers, and late responses from a previous server cannot overwrite the active server's UI state (Part 608). Transient read-only requests retry brief upstream failures, while non-idempotent mutations are never automatically replayed (Part 610). Live Discord guild/channel integration testing remains a planned follow-up.

Audit records intentionally exclude message body text. Events are retained in PostgreSQL; an optional text channel mirrors new events. Configure it with `/audit channel`, inspect it with `/audit recent`, and disable only Discord notifications with `/audit disable`. Existing deployments must apply `alembic upgrade head` before using audit logging. The bot needs the relevant gateway intents and permission to send messages in the configured log channel.

## Requirements

- Python 3.11+
- PostgreSQL 14+ (required for durable moderation case allocation)
- A Discord application and bot token

## Local setup

1. Create and activate a virtual environment.
2. Install dependencies: `python -m pip install -r requirements.txt`
3. Copy `.env.example` to `.env` and configure `DISCORD_TOKEN`.
4. Configure `DATABASE_URL` with a PostgreSQL connection URL.
5. Apply schema migrations: `alembic upgrade head`
6. Start the bot: `python src/main.py`

Example local URL: `postgresql://calypsa:password@localhost:5432/calypsa`

The application converts standard PostgreSQL URLs to the asyncpg SQLAlchemy dialect.

## Environment variables

See `.env.example`. Never commit `.env`, Discord tokens, database credentials, or other secrets.

## Database workflow

- Create a migration: `alembic revision --autogenerate -m "describe change"`
- Review generated migration scripts before applying them.
- Apply migrations: `alembic upgrade head`
- Roll back one revision: `alembic downgrade -1`

Migrations are separate from bot startup. Production deployments should run migrations as
a controlled release step, not automatically from every bot replica.

## Moderation service notes

Import `ModerationService` from `calypsa.moderation` and call it with an active
SQLAlchemy async session plus Discord guild/member objects. The service commits a
pending case before invoking Discord, then persists the final outcome. This means
a case left in `pending` after an unexpected process stop must be reviewed manually.
Case numbering uses PostgreSQL upsert and row locking.

Warn is currently an internal case record. Timeout is limited to Discord's 28-day
maximum. Softban is a ban followed by an unban; a failed unban is recorded as
`partial` and requires staff review. Massban is limited to five members. By default, the requester confirms the batch and a different staff member approves and executes it; the explicit `moderation.massban.bypass_approval` permission (together with `moderation.massban`) skips only the second-staff approval, not the confirmation or moderation safety checks. Prefix and slash commands expose request listing, private inspection (also available to the requester), review and requester cancellation; requests expire after 24 hours and interrupted approved executions require manual reconciliation.

## Railway

Deploy the bot as a worker service. Set `DISCORD_TOKEN` and `DATABASE_URL`
in Railway Variables. Provision PostgreSQL and use its private connection URL where available.

## Architecture

Application code lives in `src/calypsa`. Database models inherit from the shared
declarative `Base`; database access uses the async session factory. Feature modules
must not create their own engines or run schema creation at runtime.


## Phase 7 AutoMod (initial)

AutoMod is disabled by default. A server administrator with the Calypsa
`automod.manage` permission can enable it with `/automod enable`, inspect
configuration with `/automod status`, and adjust thresholds with
`/automod configure`.

The initial rule engine supports message-rate spam detection, Discord invite
blocking, optional external-link blocking, custom blocked keywords and domains,
mention limits, emoji limits, and attachment limits. Violations are deleted
when the bot has Discord permission; metadata-only incidents are retained in
PostgreSQL and can be inspected with `/automod incidents`. Message bodies are
never copied into AutoMod incident records. Moderators receive the
`automod.bypass` permission by default; server owners and Admin wildcard
permissions also bypass checks.

Spam rate windows are process-local in this first iteration and are intended
for the current single-replica deployment. A shared distributed rate store,
new-member quarantine/account-age verification, staff review workflows,
retention controls, and richer phishing intelligence are planned follow-up
work within Phase 7/8.


## Prefix commands

The bot accepts `COMMAND_PREFIX` from Railway (default `;`) and direct bot mentions.
Examples: `;ping`, `;warn @member reason`, `;timeout @member 30 reason`,
`;kick @member reason`, `;ban @member reason`, `;purge 25`, `;lock`,
`;unlock`, `;automod status`, `;automod enable`, and `;automod disable`.
The prefix interface uses the same RBAC and service-layer validation as the slash commands.

## Account-age quarantine

Configure a quarantine role below Calypsa's highest Discord role, then run
`;quarantine setup @Quarantine 7` (or use the configured `COMMAND_PREFIX`
instead of `;`). Members whose Discord account is younger than the configured
number of days receive that role on joining. Staff with `automod.manage` can
release a member with `;quarantine release @member` or disable new-member
screening with `;quarantine disable`. Disabling screening does not automatically
release members already quarantined. The bot needs Manage Roles permission,
and the quarantine role should deny access to the server's normal channels while
allowing access to a staff-controlled review channel. This is account-age
screening, not proof that an account is malicious.


## Discord role lifecycle (Phase 9)

All role lifecycle commands use the configured prefix and require the Calypsa `roles.manage` permission. Calypsa also needs Discord's **Manage Roles** permission, and every managed role must be below the bot's highest role.

- `;roles autorole @Member` — configure the role granted to new human members.
- `;roles autorole` — disable autorole.
- `;roles reaction add <message_id> <emoji> @Role` — map a reaction on a message in the current channel to a role.
- `;roles reaction remove <message_id> <emoji>` — remove a reaction-role mapping.
- `;roles temp @Member @Role <minutes>` — grant a role for 1 minute to 30 days.

Use the configured `COMMAND_PREFIX` (default `;`). Temporary role expiries are stored in PostgreSQL and processed by the bot's background worker after restarts. Reaction-role mappings are persistent and use Discord raw reaction events. These features require database migration `0009_role_lifecycle`.


## Community utilities (Phase 10)

Community utilities require database migration `0010_community`. Trusted members receive the `community.suggest`, `community.report`, and `community.poll` permissions by default. Staff configuration and suggestion review require `community.manage` (included in the Admin wildcard permission).

- `;community config suggestions #channel` — set the suggestion destination.
- `;community config reports #channel` — set the private staff report destination.
- `;suggest <idea>` — submit a suggestion for staff review.
- `;community review <id> <approved|rejected|considering>` — review a suggestion.
- `;report @member <reason>` — privately route a member report to the configured staff channel.
- `;poll <duration_minutes> <question> | <option 1> | <option 2>` — create a reaction poll (2–10 options, up to 7 days).
- `;poll-results <poll_id>` — view current poll totals.
- `;afk [reason]` — set a persistent AFK status; it clears when you next speak.
- Community destination updates preserve fields not included in a patch, and concurrent first-time settings/AFK writes use conflict-safe PostgreSQL/SQLite upserts (Part 559).

If you customize `COMMAND_PREFIX`, replace `;` in these examples with your configured prefix. Configure the report destination as a staff-only channel and restrict its visibility to trusted moderators. Report reasons are stored in PostgreSQL for case follow-up; avoid putting sensitive personal information in reports. Polls and AFK statuses are persistent across bot restarts. Giveaways and private support tickets are available through the Phase 10 Part 2 commands below.


## Giveaways and support tickets (Phase 10 Part 2)

Migration `0011_giveaways_tickets` is required.

- `;giveaway start <minutes> <winners> <prize>` — create a reaction-entry giveaway (1–43,200 minutes; 1–10 winners). Requires `community.manage`.
- `;giveaway reroll <giveaway_id>` — draw replacement winners from entrants who have not already won. Requires `community.manage`.
- `;ticket setup <category> <staff_role> [transcript_channel]` — configure private ticket channels and optional transcript destination. Requires `community.manage`.
- `;ticket panel` / `;ticket panel-disable <panel_id>` / `;ticket panels [limit]` — publish, deactivate or list persistent ticket panels. All require `community.manage`.
- `;ticket open [reason]` — create one private ticket per member.
- `;ticket close` — close a ticket as its opener or configured staff; stores up to 200 messages in a bounded transcript and deletes the channel after 10 seconds.

The bot needs Manage Channels and permission to read ticket history. Giveaways are processed by a background worker and are recovered after restarts; the bot needs reaction/member access to identify entrants. Ticket channels are private to the opener, configured staff role and bot. Restrict the transcript destination to staff. Use the configured `COMMAND_PREFIX` (default `;`).


## Advanced moderation — Phase 11

Migration `0012_moderation_blacklist` adds a persistent per-guild account blacklist.
- `;blacklist add <user> <reason>` — add or update a blacklist entry; if the user is currently in the server, Calypsa attempts to ban them immediately.
- `;blacklist remove <user_id>` — remove an entry. Removing the entry does not automatically unban the account.
- `;blacklist list` — show the latest 20 entries.
- Listed accounts are automatically banned when they rejoin, provided the bot has the Discord Ban Members permission.
- All blacklist management requires the Calypsa permission `moderation.blacklist.manage` (Admin role by default). Entries and changes are audited.

The blacklist is guild-specific. Removing an entry only disables future automatic enforcement; staff must unban the account separately if desired. Ensure the bot has Ban Members permission.

## Command interface parity

Calypsa exposes the implemented feature families through both prefix and slash commands. Prefix commands use the configured `COMMAND_PREFIX` (for example `;`). Slash command groups include `/quarantine`, `/security`, `/roles`, `/community`, `/giveaway`, `/ticket`, and `/blacklist`, alongside moderation, channel management, RBAC, audit logging, and AutoMod. Community standalone commands include `/suggest`, `/report`, `/poll`, `/poll-results`, and `/afk`. All slash commands are synchronized by the bot during startup.

## Phase 12 — Backup & Recovery (Part 1)

Migration `0015_guild_backups` adds immutable, guild-isolated configuration snapshots.
- `;backup create` / `/backup create` — capture supported configuration tables.
- `;backup list` / `/backup list` — list the latest 10 backups for this server.
- `;backup verify <backup_id>` / `/backup verify` — validate schema version, guild binding, table manifest and SHA-256 checksum.
- Requires Calypsa permission `backup.manage` (Admin wildcard permission by default).
- Snapshots exclude message bodies, ticket transcripts, reports, moderation history, private case notes and credentials/secrets.
- Restore uses a private two-step authorization flow. It is additive only and never overwrites or deletes existing configuration.

### Backup storage limits and retention
- Each serialized configuration snapshot is limited to 1,000,000 UTF-8 bytes. Oversized snapshots are rejected before insertion.
- Each server retains its newest 25 backups. Creating a 26th backup prunes only older backups belonging to that same server, in the same database transaction.
- Expired, unused restore authorizations are cleaned in batches when a new restore authorization is created. Consumed authorization rows are retained for 30 days; audit log entries are not removed by this cleanup.

### Backup restore preview
- `;backup preview <backup_id>` / `/backup preview <backup_id>` performs a read-only comparison against current server configuration.
- The preview reports rows that could be added, unchanged rows, and conflicts. It does not modify or delete anything; conflicting existing records are never overwritten.
- `;backup restore-request <backup_id>` / `/backup restore-request` creates a 5-minute, single-use authorization bound to the requesting moderator, server, backup checksum and exact preview. Slash commands reveal the token ephemerally; prefix commands send it by DM only. `;backup restore-confirm <request_id> <token>` / `/backup restore-confirm` executes the restore in one database transaction. Prefix confirmation deletes the message containing the token before processing it and refuses to continue if deletion fails.


### Backup restore authorization groundwork (Phase 12 Part 3)
Migration `0016_backup_restore_requests` adds short-lived, actor- and guild-bound restore authorization records. The service issues a cryptographically random token, stores only its SHA-256 hash, binds it to the selected backup checksum and exact read-only preview, and atomically consumes it once. Authorization expires after 5 minutes by default (60–900 seconds supported), cannot be replayed, and is invalidated if the backup or preview changes. The guarded restore commands are exposed through both prefix and slash interfaces. The additive restore service refuses conflicts and uses regenerated-ID mapping for role permissions. Confirmation is executed transactionally so failures roll back token consumption, restored rows and audit entries.

Restore authorization is additionally bound to a canonical digest of every current configuration row (not just preview totals), so edits, additions, or deletions between preview and confirmation invalidate the request. Confirmation is bound to the actor and server, expires after five minutes, is single-use, and is invalidated by any intervening configuration change.


### Additive restore service groundwork

The backup service now contains a transaction-scoped additive restore operation. It refuses any conflicting snapshot rows, never overwrites or deletes existing configuration, restores guild roles before their permission children, and remaps generated role IDs. The caller must run it inside one database transaction and roll back on every exception; the authorization consumption, restored rows and completion audit entry must commit together. The prefix and slash request/confirmation commands now expose this guarded flow. SQLite async integration tests cover role ID remapping and transaction rollback. CI also exercises PostgreSQL restore transactions, injected mid-restore failure, and concurrent confirmation; the latest verified workflow passed.


### Backup restore security hardening

Both slash and prefix restore-request/restore-confirm flows re-check `backup.manage`
inside the same database transaction that creates or consumes the authorization.
This prevents a permission revocation between the initial command check and the
database operation from being treated as valid authorization. Prefix confirmation
requires message deletion before processing the token; if deletion is rejected,
the restore is not attempted. Users should remove the exposed command message
manually if the bot lacks Manage Messages permission.

Automated integration coverage verifies transaction rollback, successful retry,
single-use replay rejection, role ID remapping, and authorization binding to the
requesting actor, server, and exact token, including expiry. CI remains the source
of truth for the latest test result; live Railway migration and Discord runtime
verification are separate deployment checks.


## Phase 13 — Automation (Part 1)

Migration `0017_scheduled_jobs` introduces a durable, guild-scoped job queue.
The scheduler service supports JSON payload validation (64 KiB maximum), per-guild
idempotency keys, bounded retry counts, exponential retry delays, expiring worker
leases, stale-lease recovery, and creator-scoped cancellation. Job claiming uses
database row locking with `SKIP LOCKED` on PostgreSQL so multiple workers can
safely share the queue. A lease token is required to complete or fail a claimed
job, preventing an expired worker from finalizing a job reclaimed by another
worker. The scheduler stores job metadata only; workers must dispatch explicitly
registered job types and must never execute arbitrary database payloads.


## Phase 13 — Automation (Part 2)

The bot now starts a supervised scheduled-job worker after Discord becomes ready
and stops it before disposing the database engine. The worker claims bounded
batches, commits leases before invoking Discord handlers, and records success
or retryable failure in a separate transaction. Its built-in handler allowlist
currently includes `send_message`, which validates the guild/channel binding,
limits content to Discord's 2,000-character message limit, and disables all
mentions. Unknown job types are rejected and retried; database payloads are
never imported or executed as code.

Scheduled delivery for generic registered handlers uses bounded at-least-once
retries. Discord message delivery has an additional duplicate-safety boundary:
the worker commits a delivery-start marker before calling Discord and stores the
returned message ID/time after success. If a process crashes after that marker,
or a network/API error leaves acceptance ambiguous, the job moves to
`delivery_unknown` and is never automatically resent. This avoids blind duplicate
announcements, but can require manual inspection because a crash immediately
before the API call can also leave the outcome unknown.
Prefix and slash interfaces now expose `schedule create`, `schedule list` and
`schedule cancel`. Creating a job requires `automation.schedule`; the guild
owner and Admin role have this permission by default. Users can list and cancel
their own pending jobs, while `automation.manage` can inspect and cancel any
pending job in that guild. Times must be explicit ISO-8601 timestamps with a
timezone offset, at least 30 seconds and no more than 365 days in the future.
Messages are limited to 2,000 characters and all mentions are disabled at send
time. Delegated/non-admin scheduling requests can use the approval workflow described in Part 4.


## Phase 13 — Automation (Part 3)

The bot now exposes matching prefix and slash scheduling commands:
- `schedule create` queues a message for a server text channel using an explicit timezone-aware ISO-8601 timestamp.
- `schedule list` shows the caller's jobs; members with `automation.manage` can inspect all jobs in their guild.
- `schedule cancel` cancels pending jobs owned by the caller; `automation.manage` permits cancellation of another creator's pending job in the same guild.
- `automation.schedule` gates scheduling access. The guild owner and built-in Admin role are allowed by default; no broader member role receives this permission automatically.
- Schedule times are bounded to 30 seconds–365 days ahead. Message length is bounded to 2,000 characters and mentions are disabled when sent.
- Slash responses are ephemeral; prefix commands do not expose secrets or authorization tokens.

Examples:
- Prefix: `;schedule create #announcements 2026-12-21T18:30:00+07:00 Server maintenance starts soon.`
- Slash: `/schedule create`

Delegated approval commands and permissions are described in Phase 13 Part 4.

## Phase 13 — Automation (Part 4): delegated approval

Migration `0018_schedule_approvals` adds reviewer metadata to scheduled jobs. Members granted `automation.schedule.request` can submit announcements for review without receiving direct scheduling privileges. These requests remain in `pending_approval` and are never eligible for worker claims until an authorized reviewer approves them.

- Prefix: `;schedule requests`, `;schedule approve <job_id> [note]`, `;schedule reject <job_id> [note]`.
- Slash: `/schedule requests`, `/schedule approve`, `/schedule reject`.
- Review requires `automation.schedule.approve`. The requester cannot approve their own request, even if they also hold the review permission.
- Approval transitions the request to `queued`; rejection is terminal. Review actions are guild-scoped, row-locked, single-use state transitions and are recorded in the persistent audit log.
- Members with `automation.schedule` continue to create immediately queued jobs. If a member has both direct scheduling and request permission, direct scheduling takes precedence.
- Optional review notes are limited to 500 characters. Pending requests are visible only to authorized reviewers.

Grant the two delegated permissions explicitly through Calypsa RBAC; neither is assigned to ordinary roles by default. The built-in Admin wildcard can review requests, but cannot approve a request that they personally created.


## Phase 13 — Automation (Part 5): delivery safety

Migration `0019_schedule_delivery_state` adds a durable delivery-start timestamp, delivered Discord message ID, and delivery timestamp to scheduled jobs.

- Before a `send_message` handler calls Discord, the worker commits `delivery_started_at` in a separate transaction. It refuses to send if the lease is no longer valid.
- On success, the job records `delivered_message_id` and `delivered_at`, transitions to `succeeded`, and writes a delivery audit event.
- If the worker crashes after delivery starts and its lease expires, the job transitions to terminal `delivery_unknown`. It is excluded from automatic claims. Ambiguous network errors and server-side HTTP errors follow the same rule.
- Definite validation and client-side HTTP errors retain the bounded retry policy. Other registered handler types retain their existing at-least-once behavior.
- Prefix and slash `schedule list` output displays the delivered message ID or warns when the outcome is unknown. Inspect the destination channel before manually recreating an unknown delivery.

This is deliberately not described as exactly-once delivery: Discord message creation and the database cannot participate in one atomic transaction. The design chooses duplicate avoidance over automatic retry when the external side effect may already have happened. A later recovery workflow can add privileged, explicitly acknowledged resolution actions.


## Phase 13 — Automation (Part 6): delivery recovery and operations

Migration `0020_delivery_resolution` stores who resolved an ambiguous
scheduled-message delivery, when it was resolved, the selected action, and an
optional operator note.

- `schedule inspect <job_id>` is restricted to `automation.manage` and displays
  the guild-scoped job state, destination channel, delivery-start timestamp,
  message ID (if known), and sanitized diagnostic.
- `schedule resolve <job_id> sent I_VERIFIED_DELIVERY [note]` marks an
  `delivery_unknown` job as succeeded after an operator has checked the
  destination channel and verified that the message was delivered. The
  verification timestamp is retained separately from the original send attempt.
- `schedule resolve <job_id> retry I_ACCEPT_DUPLICATE_RISK [note]` requeues
  the job only after an operator explicitly accepts the possibility of a
  duplicate announcement. Manual retry resets the attempt counter and is
  audited; it is never automatic.
- Both operations require `automation.manage`, are scoped to the current
  server, accept only jobs in `delivery_unknown`, and can be applied once.
  Each resolution writes an audit event with the operator and decision.
- Slash equivalents: `/schedule inspect` and `/schedule resolve`.
- Prefix and slash bot responses remain English-only. Inspect/resolve slash
  responses are ephemeral.

The delivery recovery workflow is covered by scheduler unit tests for confirmation, guild isolation, one-time resolution, audit metadata, and duplicate-risk acknowledgement.


## Phase 13 — Automation (Part 7): retention and maintenance

The scheduled worker performs a bounded retention pass every six hours. It
removes at most 100 terminal jobs per pass after 90 days, using the job's
last-updated timestamp. Only `succeeded`, `failed`, `cancelled`, and
`rejected` jobs are eligible. Queued, running, pending-approval, and especially
`delivery_unknown` jobs are retained for operational safety. Audit log entries
are never deleted by scheduler retention. The service supports explicit bounds
of 1–500 rows per batch and 7–3,650 retention days for controlled maintenance.


## Phase 13 — Automation (Part 8): operational health

Staff with `automation.manage` can run `schedule health` or
`/schedule health` to view a guild-scoped aggregate snapshot: total jobs by
state, overdue queued jobs and their age, expired worker leases, pending
approvals and the age of the oldest request, unknown message-delivery outcomes,
and failed jobs. The command flags overdue work that has waited at least five
minutes and approval requests waiting at least 24 hours. It does not expose
message payloads, user content, or data from other servers. It is a point-in-time
database diagnostic, not a guarantee that Discord or the worker is reachable.


## Phase 13 — Automation (Part 9): backlog diagnostics

The scheduler health commands are available as `<prefix>schedule health` and
`/schedule health`. They show guild-scoped counts, the age of the oldest overdue
job, expired worker leases, the age of the oldest pending approval, unknown
delivery outcomes, and failed jobs. A warning is raised when overdue work has
waited at least five minutes or an approval request has waited at least 24 hours,
or when an expired lease or unknown delivery exists. The command is read-only,
requires `automation.manage`, and does not expose scheduled message payloads.
The dynamic prefix and slash help categorize the entire schedule command group
under Automation. Regression tests assert that both interfaces expose the same
schedule operations and that the health command remains discoverable.

## Phase 13 — Automation (Part 10): failed-job recovery

Staff with `automation.manage` can inspect a failed job and manually re-queue it
with `<prefix>schedule retry <job_id> I_CONFIRM_SAFE_RETRY [note]` or
`/schedule retry`. The explicit confirmation is required because the operator
must review the failure diagnostic and decide that another attempt is safe.
Only jobs in the current server with terminal `failed` status can be retried;
unknown delivery outcomes remain on the separate inspect-and-resolve workflow
and cannot be retried through this command. A retry resets the attempt counter,
clears the previous failure diagnostic, queues the job immediately, and records
the actor and optional sanitized note in the audit log. The operation is
transactional, guild-scoped, and single-use for each failed state.

### Role permission command picker

Use `/role permission` to update a Calypsa internal role. The `permission`
option opens autocomplete suggestions from the application's permission
catalog (the first 25 are shown initially, and typing filters the full catalog).
The following `enabled` option is an explicit dropdown with **True** and
**False** choices (True grants, False removes). Prefix users can continue to
use `<prefix>role permission <role_id> <permission> <true|false>`.


## Phase 14 — Operational Observability (Part 1): runtime status

Staff with the Calypsa `logs.view` permission can run `<prefix>status` or
`/status` to inspect a read-only runtime snapshot. The response reports gateway
latency, connected server count, process uptime, PostgreSQL connectivity, and
the scheduled-job worker state. The command is available through both prefix
and slash interfaces and appears in dynamic help. It does not expose connection
strings, credentials, exception details, scheduled message payloads, or data
from other servers. A database or worker problem is summarized as **Degraded**;
the diagnostic does not attempt to restart services or mutate application state.
The existing `ping` command remains public and unchanged.


## Phase 14 — Operational Observability (Part 2): database pool telemetry

The existing staff-only `<prefix>status` and `/status` diagnostics now also report
the number of checked-out PostgreSQL connections and the pool's current overflow
count. These values help identify connection pressure without exposing database
URLs, credentials, SQL, or exception text. Pool telemetry is best-effort: if the
driver or pool implementation does not expose these counters, the status response
shows `n/a` or `unavailable` and continues to report the other health signals.
The feature is read-only, uses the existing `logs.view` permission, and is shared
by prefix and slash commands through the same health snapshot helper. No schema
migration or additional dependency is required.


## Phase 14 — Operational Observability (Part 3): database response latency

The staff-only `<prefix>status` and `/status` snapshot now measures the elapsed time of its lightweight PostgreSQL connectivity check and reports the result in milliseconds. The measurement is best-effort and appears as `n/a` when the database is not configured or unavailable. It is a point-in-time probe, not a database performance benchmark; it does not expose SQL, connection details, credentials, or exception text. Prefix and slash commands share the same helper and existing `logs.view` permission. No migration or dependency change is required.


## Phase 14 — Operational Observability (Part 4): process memory telemetry

The staff-only `<prefix>status` and `/status` snapshot now reports the bot process's resident memory usage in MiB when the host exposes Linux procfs. This is a point-in-time RSS measurement, not total container memory or a memory limit indicator. On hosts without the expected procfs field, the value safely falls back to `n/a`; the status command continues to return the remaining diagnostics. The value contains no user or message data, adds no dependency or database migration, and is shared by both command interfaces through the existing health snapshot and `logs.view` permission.


## Phase 14 — Operational Observability (Part 5): process CPU time

The staff-only `<prefix>status` and `/status` snapshot now reports cumulative CPU time consumed by the bot process (user plus system time), in seconds, when Linux procfs is available. This is process CPU time since startup, not instantaneous CPU utilization or a container-wide CPU percentage. The value is best-effort and falls back to `n/a` when procfs or the platform clock-tick metadata is unavailable. It adds no dependency or database migration and uses the existing shared health helper and `logs.view` permission for both command interfaces.


## Phase 14 — Operational Observability (Part 6): open file descriptor count

The staff-only `<prefix>status` and `/status` snapshot now reports the number of file descriptors currently open by the bot process when Linux procfs is available. This can help identify descriptor leaks or unexpectedly growing socket/file usage. The count is process-scoped, is not a container-wide limit or utilization percentage, and falls back to `n/a` when the host does not expose the required procfs path. It adds no dependency or database migration and uses the shared health snapshot and existing `logs.view` permission for both command interfaces.


## Phase 14 — Operational Observability (Part 7): active thread count

The staff-only `<prefix>status` and `/status` snapshot now reports the number
of currently active Python threads in the bot process. This process-wide count
can help identify unexpected thread growth, but does not identify individual
threads or measure CPU usage. It uses Python's standard library, works across
supported platforms, adds no dependency or database migration, and is exposed
through the existing shared health snapshot and `logs.view` permission.


## Phase 14 — Operational Observability (Part 8): active asyncio task count

The staff-only `<prefix>status` and `/status` snapshot now reports the number
of unfinished asyncio tasks in the current event loop. This process-local
snapshot can help identify unexpected background-task growth; it does not
identify task contents or prove that a task is making progress. The count is
collected from the running event loop and safely falls back to `n/a` when no
loop is available. It adds no dependency or migration and uses the existing
shared health helper and `logs.view` permission.


### Phase 14 — Operational Observability (Part 9): event-loop lag

The runtime status command now reports event-loop scheduling delay in milliseconds. A single named background sampler starts when the bot becomes ready, avoids catch-up bursts after long stalls, and is cancelled during shutdown. The metric is best-effort and reports `n/a` until the first sample is available. No database schema or additional dependency is required.


### Phase 14 — Operational Observability (Part 10): Discord gateway reconnects

The staff-only runtime status snapshot now includes process-local counters for Discord gateway disconnect events and successful session resumptions. These counters help distinguish transient gateway interruptions from sustained uptime, reset when the process restarts, and do not expose session tokens or connection details. Both `;status` and `/status` use the same health snapshot and retain the existing `logs.view` permission. No schema migration or additional dependency is required.


## Full-server lockdown across channel types

The slash `/lockdown` and `/panic` commands execute immediately after their
permission checks. Prefix `;lockdown full` and argument-free `;panic` use the
same full-server channel sweep. `;lockdown` also supports `slow [seconds]` and
`disable`; retired `CONFIRM` arguments are rejected. These flows target every channel returned by the Discord
guild channel collection, with no 25-channel cap and no exclusion for the
invocation channel. This includes categories, text/news, voice, stage, forum,
and media channels supported by the installed discord.py version. Each channel
stores its original @everyone overwrite before the lock is applied. Text-like
channels deny message and thread creation/sending; voice and stage channels
deny connection and relevant speaking/streaming permissions. Threads inherit
their parent channel's permissions and are covered by the parent lock. The
existing per-channel lock state remains the source of truth for restoration.


### Full-server lockdown restoration
Use `;lockdown disable` to restore the original saved `@everyone` permission overwrites for every channel locked by Calypsa. The equivalent slash command is `/unlock-all`. Failed or deleted-channel restorations are reported, and saved state is retained whenever restoration fails. Use `;lockdown slow disable` separately to turn off server-wide slowmode on text channels; this does not change channel permission overwrites.


### Phase 14 — Operational Observability (Part 12): command execution latency

The staff-only `<prefix>status` and `/status` snapshot now includes a rolling
60-second count, average duration, and maximum duration for completed prefix
and slash commands. Measurements include command callback execution and
completion handling, are kept in a bounded process-local buffer, and reset on
restart. Failed commands are measured as well. No command arguments, message
content, interaction payloads, user identifiers, or guild identifiers are
stored in the metrics. The telemetry is read-only and uses the existing
`logs.view` permission and shared health snapshot; no migration or dependency
is required.


## Operations and release

Before changing production, follow [the operations runbook](docs/OPERATIONS_RUNBOOK.md) and [the release checklist](docs/RELEASE_CHECKLIST.md). Production database migrations are run by the existing Railway Calypsa worker service's single pre-deploy command (`alembic upgrade head`); the dashboard API does not run migrations. Follow the documented release procedure and do not add a parallel migration runner.


### Phase 14 — Operational Observability (Part 14): database connection-pool utilization

The staff-only `<prefix>status` and `/status` snapshot reports the configured
SQLAlchemy connection-pool capacity and current checked-out utilization. A
warning is raised at 90% utilization, alongside the existing overflow signal,
so operators can spot connection pressure before requests begin timing out.
Pool telemetry is best-effort, read-only, and unavailable values do not affect
command execution. Prefix/slash parity and the existing `logs.view` gate remain
unchanged; no schema migration is required.


### Phase 15 — Production readiness (Part 219): configurable timed role-based mutes

Calypsa supports a per-server mute role configured with `mute-role setup`,
then applied with `mute-role apply` for 1 minute through 30 days and removed
with `mute-role remove`. The equivalent slash command group is
`/mute-role`. Each action creates a durable moderation case and audit event;
PostgreSQL-backed temporary-role expiry is handled by the existing role-expiry
worker after restarts. The configured role must sit below the bot and
moderator roles and must not grant administrative or moderation permissions.
Discord channel overwrites must explicitly deny the relevant send, thread,
reaction and voice permissions for the role; setup does not silently rewrite
all server channel permissions.


### Phase 15 — Production readiness (Part 220): reliable temporary-role expiry for uncached members

The temporary-role expiry worker now falls back to Discord's member-fetch API
when an expired assignment's user is not present in the local guild cache.
A confirmed departed member can be safely retired; transient Discord fetch
failures retain the durable expiry record for retry instead of silently
forgetting the assignment. Cached members still use the fast local path.


### Phase 14 — Operational Observability (Part 15): temporary-role expiry backlog

The shared status snapshot now reports the count and oldest age of expired
PostgreSQL temporary-role assignments plus the lifecycle worker state. A
warning is raised when an overdue record remains for at least 120 seconds, or
when a previously configured expiry worker is stopped. This makes delayed
mute/temporary-role cleanup visible without adding another worker or migration.


### Phase 15 — Production readiness (Part 222): manual unmute safety recovery

If a configured mute role is later changed to grant privileged permissions,
Calypsa blocks new assignments but still permits authorized moderators to
remove that role. This avoids trapping a member in an unsafe role until its
scheduled expiry.


### Phase 15 — Production readiness (Part 223): serialize timed mute assignment changes

Timed mute apply and manual unmute now acquire the existing per-guild
moderation case-counter row lock before reading the temporary-role assignment.
This serializes concurrent changes for the same guild through the transaction,
preventing two simultaneous first-time mutes from both observing a missing
expiry row and racing on its unique constraint.


### Phase 15 — Production readiness (Part 224): protect timed mute extensions from expiry races

The temporary-role expiry worker now rechecks and row-locks each due database
record before calling Discord, holding that lock through role removal and
record cleanup. Timed mute apply/unmute paths also lock the same assignment
row. If a moderator extends a mute while the expiry worker is preparing to
remove it, the operations serialize: either expiry finishes first and the new
mute is applied afterward, or the extension commits first and the worker sees
that the record is no longer due. No second worker or migration is required.

The generic temporary-role grant/extension service also locks the assignment
row, so other Calypsa temporary-role workflows cannot race the expiry worker.


### Phase 15 — Production readiness (Part 225): make temporary-role grant and cleanup race-safe

Temporary-role grants now use an atomic PostgreSQL upsert against the
(guild, member, role) unique key, so simultaneous first-time grants extend one
record instead of racing into a uniqueness error. If Discord rejects an add,
cleanup deletes the record only when its expiry still matches the failed
attempt; a newer concurrent extension is preserved. The existing expiry worker
continues to own cleanup and audit history.


### Phase 15 — Production readiness (Part 226): prevent temporary-role expiry backlog starvation

The existing temporary-role expiry worker now reads due records in stable,
100-row keyset pages ordered by expiry timestamp and record ID. A record that
must remain pending because its guild is unavailable, Discord is temporarily
failing, or the bot cannot currently manage the role no longer blocks later
records from being examined. Each record is still re-locked and revalidated
before the Discord mutation, preserving concurrent extension safety and the
single existing worker.


### Phase 15 — Production readiness (Part 227): isolate temporary-role expiry record failures

Unexpected guild-cache, member-resolution, role-inspection or database errors are now isolated to the individual temporary-role expiry record being processed. The existing worker logs the record ID, retains its durable expiry row, and continues through the rest of the current page; the next cycle retries the retained row. Expected Discord permission/API failures keep their existing retry behavior. This does not add another worker or change expiry ordering.


### Phase 15 — Production readiness (Part 228): Shut down role lifecycle workers cleanly

Calypsa now cancels and awaits its temporary-role expiry and community giveaway background tasks before disposing the shared PostgreSQL engine. This prevents those workers from attempting database operations against a disposed connection pool during graceful shutdown. Both task references are cleared, and no additional worker process or service is introduced.


### Phase 15 — Production readiness (Part 229): Recover giveaway announcements

Expired giveaways now retain a durable pending-announcement state after their winner draw. The existing single worker retries updating the original giveaway message until Discord accepts the edit and PostgreSQL records the announcement as delivered. The result field is replaced rather than appended, so retries do not duplicate winners. Reaction entrants are imported through an expiry-only path before the draw; ordinary joins remain closed at the configured end time. No additional worker or Discord message-send side effect is introduced.


### Phase 15 — Production readiness (Part 230): Prevent giveaway backlog starvation

The existing giveaway worker now processes pending completion announcements with stable keyset pagination ordered by expiry timestamp and giveaway ID. A missing guild/channel, deleted message, or transient Discord failure no longer pins the first page and prevents later giveaways from completing. Participant join and leave mutations use row locks to prevent concurrent reaction changes from overwriting each other.


### Phase 15 — Production readiness (Part 231): Keep rerolled winners synchronized

Completed giveaway rerolls now mark the original-message result as pending again. The existing worker updates the result field with the full winner history while preserving prior winners and the completed timestamp. The same durable retry path is used; no new command, permission or worker is added.


### Phase 15 — Production readiness (Part 232): Fence stale giveaway announcement completions

The giveaway worker now records announcement completion only when the persisted winner list still matches the snapshot rendered to Discord. A concurrent reroll therefore cannot be accidentally marked as announced by an older in-flight edit; the latest result remains queued for the next worker cycle.


### Phase 15 — Production readiness (Part 233): Audit giveaway rerolls

Successful giveaway rerolls now emit a durable audit event with the acting moderator, giveaway resource, prior winners, newly selected winners and resulting winner history. Configured audit destinations receive the event through the existing outbox dispatcher.


### Phase 15 — Production readiness (Part 234): Prevent duplicate open tickets

Open tickets are now protected by a database-level partial unique index on guild and opener, so simultaneous ticket-open requests cannot create multiple active tickets for one member. If a request loses that race or persistence fails, Calypsa removes the newly created Discord channel instead of leaving an orphan.


### Phase 15 — Production readiness (Part 235): Serialize ticket closure

Ticket closure now re-locks the open ticket row inside the final transaction. Concurrent close requests cannot overwrite the first closer or transcript; losing requests receive an already-closed response. Successful closures emit a durable ticket_closed audit event through the existing audit outbox.


### Phase 15 — Production readiness (Part 236): Audit ticket openings

Successful ticket creation now emits a durable ticket_opened event with actor, opener, channel and ticket resource identifiers. The audit metadata records only the reason length rather than copying the user's ticket text; configured audit destinations receive the event through the existing outbox.


### Phase 15 — Production readiness (Part 237): Audit ticket configuration changes

Authorized ticket setup changes now emit a durable ticket_settings_configured event with the actor and configured category, staff-role and transcript-channel identifiers. The existing audit outbox handles optional delivery to configured audit channels.


### Phase 15 — Production readiness (Part 238): Preserve tickets when transcript archival fails

Ticket closure now archives the transcript before marking the ticket closed. If the archive channel is missing or Discord rejects history access/message delivery, the ticket remains open and the channel is preserved for retry. A stable ticket marker prevents duplicate archive messages across a retry after a successful send.


### Phase 15 — Production readiness (Part 239): Handle ticket channel cleanup failures

If Discord rejects deletion of an already closed ticket channel, Calypsa now records ticket_channel_delete_failed and tells the user the ticket is already closed and archived but needs manual channel cleanup. It does not reopen or discard the archived ticket.


### Phase 15 — Production Readiness (Part 240): Archive complete ticket transcripts

Ticket transcript archival now uploads the complete UTF-8 transcript as a text attachment instead of truncating it to a short message excerpt. The stable ticket marker remains in the message content, so retry detection and archive-before-close behavior are preserved.


Ticket transcript capture now preserves each message in full and stores the same complete captured history in PostgreSQL TEXT, without the former 1,500-character-per-message or 50,000-character database caps. History capture remains bounded to the latest 200 messages.


Ticket transcripts also record attachment filenames, sizes and CDN URLs, along with serialized embed payloads, so staff can see references to files and rich diagnostic cards in the archived text file and retained database transcript.


Ticket closure captures the latest 200 messages (rather than the oldest 200 on long-running tickets) and writes them oldest-to-newest in the transcript for easier review.


### Phase 15 — Production Readiness (Part 244): Restore idempotent giveaway winner notifications

Expired giveaways notify winners with user-only mentions while the original giveaway message is updated with the result field. A stable result marker in recent channel history prevents duplicate notification messages if Discord accepts a send but the following database commit fails.


If a ticket channel is created but ticket persistence fails and Discord also refuses the cleanup deletion, Calypsa records a durable `ticket_channel_cleanup_failed` audit event and tells the requester that staff must remove the orphan channel manually.


### Phase 15 — Production Readiness (Part 246): Prevent spoofed giveaway notification markers

Giveaway notification retry detection now accepts a result marker only when the message author is the Calypsa bot. A participant cannot suppress a winner notification by posting a message that imitates the marker.


### Phase 15 — Production Readiness (Part 247): Prevent spoofed ticket transcript markers

Ticket transcript retry detection now trusts a marker only when it appears in a message authored by the current Calypsa bot. A user-authored message cannot suppress a required transcript upload.


Giveaway result notifications are idempotent per winner snapshot: retries do not duplicate the same result, rerolls that change the winner list produce a fresh notification, and user-authored messages cannot spoof a successful delivery marker.


### Phase 15 — Production Readiness (Part 249): Verify large transcript persistence

A regression test now verifies that ticket closure stores a transcript larger than the former 400,000-character cap without truncation. The bounded history capture remains the control on transcript size.


The giveaway expiry worker now falls back to Discord channel fetch when an expired giveaway channel is missing from both guild and bot caches, preventing cache misses from leaving durable announcements pending indefinitely.


The giveaway expiry worker isolates transient channel-fetch failures to the affected giveaway record and continues processing later due records in the same page; the failed record remains pending for a later retry.


### Phase 15 — Production Readiness (Part 252): Fence durable audit outbox completions

Durable audit outbox completion is now fenced by the exact attempt number and processing state. A worker whose lease expired cannot update the status or attempt record of a newer worker that reclaimed the same outbox row.


Expired audit outbox leases are now explicitly flushed before the worker selects a pending row, so lease recovery works with Calypsa’s shared SQLAlchemy session factory (`autoflush=False`) as well as normal sessions.


The due-giveaway announcement query now has a composite index covering announcement status, expiry timestamp and ID tie-breaker, matching its keyset pagination order for large backlogs.


The durable audit outbox ready-row index now includes the outbox ID tie-breaker, matching the worker’s `(available_at, id)` claim order for large pending queues.


The durable audit outbox also has a dedicated `(status, claimed_at)` index for bounded stale-lease recovery scans, separate from the ready-row claim-order index.


Stale audit outbox lease recovery processes the oldest claimed rows first, using `(claimed_at, id)` as a stable bounded-batch order and a matching `(status, claimed_at, id)` index.


Per-guild audit-history retention uses a composite `(guild_id, created_at, id)` index matching its bounded oldest-first cleanup query; existing resource-correlation indexes remain intact.


Audit outbox retention scans have dedicated `(status, delivered_at, id)` and `(status, created_at, id)` indexes for bounded oldest-first pruning of delivered and failed notifications respectively.


The audit-history retention worker's correlated active-delivery guard is backed by `(audit_log_entry_id, status)`, so pending/processing outbox checks remain efficient while preserving events with active deliveries.


Guild-scoped audit notification status summaries and pending-backlog age checks are backed by `(guild_id, status, created_at)`, matching the grouped status and oldest-pending queries.


The per-guild oldest-processing-age diagnostic uses `(guild_id, status, claimed_at)`, keeping stalled-delivery age lookups aligned with the guild/status filter and minimum claim timestamp.


Guild-scoped audit notification failure-category breakdowns use `(guild_id, status, last_failure_category)`, matching the failed-row filter and category grouping used by reliability diagnostics.


Audit outbox completion fencing has a composite `(outbox_id, attempt_number, finished_at)` index matching the exact unfinished attempt lookup, keeping delivery finalization aligned with its stale-worker safety check.


Stale audit lease recovery has a dedicated `(outbox_id, finished_at, id)` index for locating the latest unfinished attempt when reclaiming an expired outbox lease.


Guild-scoped audit attempt outcome statistics are backed by `(outbox_id, outcome)`, matching the outbox join and grouped attempt-outcome count while retaining the separate outcome/time reporting index.


The guild-scoped failed-notification listing uses a stable `(created_at DESC, id DESC)` order; the shared `(guild_id, status, created_at, id)` index now covers that tie-breaker as well as status and pending-age statistics.


Audit notification diagnostics and stale-lease recovery read attempts for one outbox row in descending attempt-ID order. The `(outbox_id, id)` index supports those bounded latest-attempt lookups without scanning and sorting the full attempt history.


Guild-scoped audit history for a Discord channel or role is ordered by `(created_at DESC, id DESC)`. The resource-history composite index includes the ID tie-breaker, preserving deterministic ordering for entries with identical timestamps.


Moderation-case audit history filters audit entries by their case foreign key and orders by `(created_at DESC, id DESC)`. A dedicated `(moderation_case_id, created_at, id)` index supports this bounded history query while retaining the existing guild-wide and resource-specific indexes.


Audit history regression coverage verifies that case- and resource-scoped listings remain newest-first with a deterministic ID tie-breaker when timestamps are identical, and that caller-supplied bounds are honored.


The case-history composite index begins with `moderation_case_id`, so it also serves foreign-key lookups by case ID. The redundant single-column index is removed to reduce write and storage overhead without losing the lookup path.


The audit schema avoids standalone indexes that duplicate the leading columns of existing composites: guild-scoped audit history uses its guild/time and guild/resource indexes, while outbox-to-entry lookups use `(audit_log_entry_id, status)`. This keeps the same lookup paths with fewer index writes and less storage.


Audit retention, recent-history and CSV export queries all scope timestamps to a guild. Their `(guild_id, created_at, id)` index covers those timestamp filters and ordering, so the unused standalone `created_at` index is removed.


The dashboard audit-event listing is guild-scoped, paginates with `id < before_id`, and orders by descending ID. Its `(guild_id, id)` index provides an ordered keyset path after removing the standalone guild index, while `(guild_id, created_at, id)` remains dedicated to timestamp history and export queries.


When the dashboard audit listing filters by event type, `(guild_id, event_type, id)` supports the guild/type equality filters and descending-ID cursor order. It replaces the standalone event-type index; the unfiltered listing continues to use `(guild_id, id)`.


Dashboard audit listing regression coverage now exercises keyset pagination while event type, actor, target and date filters are active, ensuring the next page stays within the same filtered result set.


Dashboard audit actor and target filters each have a guild-scoped composite index ending in `id`, allowing equality filtering and descending-ID keyset pagination without relying on a broad guild scan.


Dashboard audit actor-only and target-only filters are separately regression-tested across `before_id` pages, ensuring either filter independently preserves guild scope and descending-ID pagination.


Audit dashboard actor and target filters validate Discord snowflake boundaries consistently for both JSON history and CSV export. Regression tests cover non-numeric values, zero, values above the signed 64-bit snowflake ceiling, and values exceeding the accepted decimal length; invalid filters return HTTP 422 before audit data is queried.


The dashboard audit history cursor (`before_id`) is constrained to the positive signed 32-bit range used by PostgreSQL INTEGER IDs. Values outside that range are rejected as HTTP 422 before reaching the database; page size remains bounded to 1–100.


Dashboard moderation-case keyset cursors are also limited to the positive signed 32-bit range used by PostgreSQL INTEGER IDs. This keeps moderation-case history pagination from passing oversized cursor values into the database.


When dashboard audit history filters by both actor and target, the query can use the guild/actor/target/ID composite index to satisfy both equality predicates and descending-ID keyset order together. Separate actor-only and target-only indexes remain in place for their independent filter paths.


Regression coverage now checks combined actor-and-target audit pagination separately from the all-filters query: the first page returns the newest matching event and the `before_id` continuation returns the next matching event while excluding rows that match only one of the two filters.


CSV audit export regression coverage now exercises actor-only, target-only, and combined actor-plus-target filters independently. The tests verify that each export includes only matching records and does not leak events that match just one side of a combined filter.


Audit CSV export boundary tests cover exactly 5,000 matching events and 5,001 matching events. The exact-limit export contains all 5,000 data rows without a truncation header; only the 5,001-row case sets `X-Export-Truncated: true`.


Audit CSV export uses the same permission and sensitive-detail redaction path as the JSON audit history. Regression coverage verifies secret-like values nested in audit details never appear in exported CSV and that users without `logs.view` cannot export another guild's audit history.


The CSV export integration test includes an event type beginning with a spreadsheet formula marker and verifies the exported cell is prefixed with an apostrophe. This confirms formula neutralization is applied by the actual export route, not only by its helper unit test.


CSV audit exports also honor inclusive UTC date boundaries. Regression coverage requests a range whose start and end are the same timestamp and verifies the event exactly at that timestamp is included while a later event is excluded.


Audit CSV export date filtering accepts equivalent timezone-offset timestamps: a local-offset ISO-8601 range representing the same instant as UTC returns the same boundary event. Offset signs are URL-encoded in query strings so the timestamp reaches the API unchanged.


Invalid date ranges are rejected consistently by both the JSON audit history and CSV export endpoints with HTTP 422. The export path does not silently ignore a reversed `from`/`to` range.


The JSON audit listing and CSV export are regression-tested against the same exact UTC date range. The test compares the event IDs returned by JSON with the IDs parsed from CSV, ensuring both representations apply identical date filters.


Combined actor-target CSV export is checked for deterministic descending-ID order even when matching audit events share the same creation timestamp. This makes export ordering stable and consistent with keyset pagination.


The audit CSV export column contract is explicitly regression-tested as `id,created_at,event_type,actor_id,target_id,details`, preserving column names and order for downstream tools.


Audit CSV rows use CRLF line endings. Regression coverage verifies the export contains CRLF separators and no bare LF separators, preserving compatibility with spreadsheet and CSV-import tools.


The PostgreSQL integration suite verifies the combined audit actor-target composite index exists after migrations and is selected by an EXPLAIN plan for the guild/actor/target/keyset query path.


PostgreSQL integration now verifies that the combined actor-target, actor-only and target-only audit keyset queries can each use their dedicated guild-scoped composite index.


PostgreSQL EXPLAIN coverage also verifies the unfiltered guild-scoped audit cursor and event-type-filtered cursor use their dedicated indexes, completing plan checks for all dashboard audit filter shapes.


All dashboard `/api/v1/` responses carry `Cache-Control: no-store` and `Pragma: no-cache`, including private audit JSON/CSV and authorization-denied responses, preventing shared or browser caches from retaining session-bound data.


Dashboard API responses also include `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`, and `X-Frame-Options: DENY`, alongside the no-store cache policy.


The dashboard API security-header policy is regression-tested on success, forbidden, validation-error (422), and unauthenticated (401) responses. Error paths retain the same no-store and defensive headers as successful responses.


The no-store and defensive security-header policy also covers OAuth login, callback and logout routes, protecting temporary authorization state and session-cookie transitions from caching.


OAuth logout responses are also checked for the no-store and defensive security headers, alongside login and callback redirects.


OAuth state-mismatch redirects and authentication-not-configured (503) responses are also checked for the no-store and defensive response headers, covering OAuth error paths as well as normal login/callback/logout flows.


Public `/health/live` and `/health/ready` responses remain outside the private API/OAuth no-store and defensive-header middleware; regression coverage locks that route scope.


The private-response middleware uses path-boundary matching for both `/api/v1` and `/auth`, including requests to the exact prefixes, without accidentally matching similarly named paths such as `/api/v10` or `/author`.


Private-response middleware regression coverage also checks that lookalike paths (`/api/v10` and `/author`) do not inherit API/OAuth cache or security headers.


Health-route isolation tests assert that neither `/health/live` nor `/health/ready` receives any of the five private API/OAuth cache and defensive security headers.


Exact-prefix 404 regression coverage (`/api/v1` and `/auth`) asserts the complete five-header private-response policy, not only `Cache-Control`.


The private middleware path-boundary regression also excludes sibling prefixes `/api/v1x` and `/authentic`, in addition to `/api/v10` and `/author`.


Nested unknown API and OAuth routes are regression-tested as 404 responses that still carry the complete five-header private-response policy.


Authorization-denied audit CSV exports are checked for the complete five-header private-response policy, matching successful, validation-error and unauthenticated API responses.


Dashboard API validation failures (HTTP 422) are verified against the complete five-header private-response policy, including no-cache, no-referrer and frame denial.


Dashboard private-route unexpected internal errors are converted to a generic HTTP 500 response and retain the complete no-store and defensive security-header policy. Regression coverage verifies that implementation details are not exposed in the response body.



Dashboard rate limiting uses an in-memory sliding window per API process, so limits are not shared across multiple replicas and reset when a process restarts. It derives its client key from the ASGI peer address and ignores client-supplied `X-Real-IP` headers by default. On Railway, the public HTTP edge overwrites `X-Real-IP` with the visitor address, while its proxy peer addresses have no published stable range. To use that edge-provided address, set `DASHBOARD_TRUST_RAILWAY_X_REAL_IP=true`. Enable it only when the Railway environment is a trusted boundary: same-environment services can connect directly over private networking and bypass the edge's header sanitization, so do not place untrusted workloads or alternate TCP ingress in that environment. The setting defaults to false outside explicitly configured deployments.



Concurrent dashboard requests serialize Discord OAuth refreshes with a PostgreSQL session-row lock. A waiting worker re-reads the session after acquiring the lock and reuses the rotated credentials instead of submitting the same single-use refresh token again. Session creation and token updates strictly validate token types and lifetimes. SQLite unit tests cover token reuse and validation, and a PostgreSQL integration test exercises the cross-worker row-lock behavior. A shared identity resolver maps malformed or expired session cookies to HTTP 401 and database outages to HTTP 503; logout still clears malformed cookies. Discord invalid_grant refresh failures revoke the unusable session and return HTTP 401 so the user can sign in again. The response also expires the browser session cookie immediately. Revoking a dashboard session is serialized with a PostgreSQL row lock, so concurrent logout requests have one winner; it immediately overwrites encrypted access and refresh tokens before the metadata row is retained for bounded cleanup.


The Discord OAuth PKCE verifier is stored only in a separate signed HttpOnly cookie bound to the random state value; it is never embedded in the authorization URL or browser-visible state parameter. Provider-denial and missing-code callback paths clear both temporary cookies and redirect with a generic error without reflecting provider-supplied text.


Dashboard RBAC role IDs and AutoMod rule IDs are bounded to PostgreSQL INTEGER before any database lookup; oversized path IDs return the same not-found response rather than reaching the driver.


Audit CSV export neutralizes spreadsheet formulas even when formula prefixes are preceded by whitespace, control characters, byte-order marks or zero-width characters.


CSV formula detection also skips Unicode control/format prefixes and applies NFKC normalization for compatibility-form formula characters before deciding whether to prefix the cell.

CSV cell serialization also replaces invalid lone Unicode surrogates with a UTF-8-safe question mark so one malformed audit value cannot fail the full export.


Audit-detail redaction also covers Discord webhook URLs, bearer credentials, JWT values and signing/access/refresh keys, including nested objects.


The nested audit redaction filter also masks signatures, CSRF values, OTP/MFA codes and one-time verification codes.


The dashboard sign-in screen maps known OAuth callback errors to accessible, generic messages; provider-supplied error descriptions are never reflected into the UI.


Dashboard browser mutations are protected by exact Origin validation and Fetch Metadata checks on API write methods and logout. Cross-origin and cross-site browser requests are rejected with HTTP 403, including requests originating from sibling subdomains; the dashboard frontend should continue to proxy the API same-origin.
 The Origin parser also rejects malformed Host/port values, duplicate Host headers and duplicate Origin headers fail-closed. Duplicate Sec-Fetch-Site values on browser mutations are also rejected. Origin comparison uses the configured OAuth callback's public origin when available, so HTTPS termination at the private Nginx proxy works without trusting caller-controlled forwarded-protocol headers. The API also verifies the incoming Host authority against the configured public origin; the frontend proxy preserves it with Nginx $http_host to prevent same-site sibling-host requests from being treated as same-origin. The frontend proxy preserves the Railway edge's X-Real-IP header for optional API-side rate-limit identity, but the API ignores it unless DASHBOARD_TRUST_RAILWAY_X_REAL_IP is explicitly enabled within a trusted environment boundary. When enabled, the API accepts the edge address only if exactly one X-Real-IP header is present and valid; duplicate or malformed values fall back to the ASGI peer address.
Dashboard authentication rejects duplicate session, OAuth-state and PKCE-verifier cookie names (including across split Cookie header fields) rather than relying on parser-specific first/last-value behavior.

Dashboard session and OAuth cookie values are size-bounded before route handling: 128 characters for the session and OAuth state cookies, and 1,024 for the signed PKCE verifier. Oversized credentials are rejected with HTTP 400.

Discord OAuth callbacks reject duplicate code, state or error query parameters, return the generic invalid-state redirect, and clear temporary OAuth cookies without exchanging the authorization code.

OAuth callback query values are bounded before processing: authorization codes may contain at most 2,048 characters, while state and provider error values are limited to 128 characters. Oversized or duplicate values are rejected through the generic invalid-state flow.

The server-side dashboard session store independently validates opaque session identifiers at 32–128 characters, matching the HTTP cookie boundary, before hashing or querying the database.

All dashboard `/api/v1` requests now share a per-client-IP sliding-window limit of 120 requests per minute. Rate-limited responses retain the private no-store/security headers; liveness checks are excluded, and OAuth login/callback retain their stricter dedicated limits.

The cookie-authenticated `/auth/logout` endpoint has its own per-client-IP limit of 10 requests per minute, separate from the stricter OAuth login/callback limits and the general dashboard API limit.

Dashboard API and authentication request bodies are limited to 64 KiB at both the API ASGI boundary and the Nginx frontend. Duplicate or malformed Content-Length headers and declared/actual length mismatches are rejected; oversized bodies return HTTP 413 with private no-store/security headers.

Dashboard API and authentication query strings are limited to 4 KiB; oversized requests receive HTTP 414 with private no-store/security headers. Nginx explicitly caps individual request-line/header buffers at 8 KiB, while the API applies the stricter query-string limit.

Dashboard `/api/v1` and `/auth` requests are also bounded to 64 header fields and 16 KiB of aggregate header bytes at the API boundary. Oversized header sets return HTTP 431 with the private no-store/security headers; Nginx uses explicit 8 KiB client-header buffers as an outer limit.

Dashboard private routes reject duplicate Content-Type or Content-Encoding fields, unsupported request content encodings (only identity is accepted), duplicate Transfer-Encoding fields, and requests that combine Transfer-Encoding with Content-Length. Invalid metadata returns HTTP 400; unsupported content encoding returns HTTP 415 with private no-store/security headers.

Dashboard request bodies have a 30-second total ASGI read deadline (HTTP 408 on timeout); the Nginx frontend enforces a 10-second header-read timeout and 15-second body inactivity timeout to reduce slow-client resource exhaustion.

Dashboard API query strings reject repeated parameter names (including percent-encoded aliases), malformed UTF-8 and more than 64 fields. These checks run before FastAPI route parsing and return HTTP 400 with private no-store/security headers; OAuth callback `code`/`state`/`error` retains its dedicated invalid-state handling.

Dashboard `/api/v1` and `/auth` request paths are capped at 2 KiB of raw path bytes (including percent-encoding) before route matching; larger paths return HTTP 414 with private no-store/security headers. This complements the separate 4 KiB query-string limit.

All private `/api/v1` and `/auth` requests now reject duplicate Host fields with HTTP 400 before route dispatch, including safe/read-only methods; mutation-specific Origin and Fetch Metadata checks remain in place.

Private dashboard routes validate the single Host field's syntax as well as its uniqueness. Invalid ports, userinfo, commas, path/query/fragment suffixes, control/whitespace, percent-encoding and backslashes are rejected with HTTP 400 before route dispatch.

The private API ASGI boundary validates raw header syntax before route dispatch: field names must use HTTP token characters, and values cannot contain control bytes other than horizontal tab. Malformed fields return HTTP 400 with private no-store/security headers.

Non-empty `/api/v1` and `/auth` request bodies must declare `application/json` or an `application/*+json` media type and may use only UTF-8 charset. Missing or non-JSON content types and non-UTF-8 JSON return HTTP 415; malformed or repeated charset parameters return HTTP 400. Bodyless operations remain allowed without a Content-Type header.

The Discord OAuth redirect URI must be an absolute HTTPS URI targeting the exact `/auth/discord/callback` path, with no query or fragment, userinfo, malformed/zero/out-of-range port, percent-encoded authority or backslash. Exact `localhost`/`127.0.0.1` HTTP callback URIs remain available for development.

The OAuth redirect URI validator also rejects empty `?` and `#` delimiters; URI components are forbidden even when they carry no query or fragment value.

OAuth redirect URI configuration is no longer silently trimmed; leading or trailing whitespace is rejected so the deployed Discord callback value must match the intended canonical URI exactly.

The configured Discord OAuth callback URI is validated exactly as supplied; Calypsa never trims leading or trailing whitespace from it (or from the value used for dashboard Origin checks). Padded configuration is rejected instead of silently normalized.

Dashboard JSON Content-Type parameters are parsed strictly: only a well-formed optional UTF-8 charset parameter is accepted. Malformed quotes, extra/unknown parameters, empty parameters and malformed media-type tokens are rejected with HTTP 400 before route dispatch.

The strict Content-Type parser treats only HTTP optional whitespace (space and horizontal tab) as whitespace around parameters; it does not use broad character-set stripping that could corrupt parameter names or accidentally normalize other characters.

Discord OAuth callback hosts are validated as either IP literals or canonical DNS names: labels must be 1–63 ASCII alphanumeric/hyphen characters, cannot begin/end with a hyphen, and the full DNS name is capped at 253 characters. Empty labels, numeric final labels, trailing dots and malformed IPv4-like hosts are rejected.

The cookie-authenticated dashboard Origin guard now validates the raw configured OAuth callback URI using the same canonical validator as the login flow. Invalid or padded redirect configuration causes mutations to fail closed instead of relying on URL-parser normalization.

Dashboard `/api/v1` and `/auth` routes require canonical ASCII request paths. Percent-encoded path bytes, backslashes, duplicate slashes, dot segments and trailing slashes are rejected with HTTP 400 before route dispatch, preventing proxy/router path-normalization disagreement.

If a private API request includes Transfer-Encoding, Calypsa accepts only the single HTTP/1.1 `chunked` coding. Unsupported or stacked transfer codings and Transfer-Encoding on other HTTP versions are rejected with HTTP 400; Transfer-Encoding cannot be combined with Content-Length.

Private-route Host headers now use the same canonical DNS/IP validator as Discord OAuth callback hosts. Empty DNS labels, invalid label boundaries, overlong labels, trailing-dot names, numeric final labels and malformed IPv4-like hosts are rejected before GET or mutation route handling.

Private Host validation permits single-label internal aliases (for example, a private service hostname) while OAuth callback configuration still requires a canonical public DNS hostname or IP literal. Both share the same label-character and length rules.

All private `/api/v1` and `/auth` requests must include exactly one Host header. Missing Host is rejected with HTTP 400 before route handling; duplicate and syntactically invalid Host values retain their existing fail-closed responses.

Private dashboard API query strings now reject malformed percent escapes (missing or non-hex digits) with HTTP 400 before query parsing. Correct percent-encoded UTF-8 values and literal percent signs encoded as `%25` remain supported.

The private API query parser rejects empty parameter names and decoded C0/C1 control characters (including NUL, CR/LF, DEL and C1 controls) with HTTP 400. Ordinary spaces and valid UTF-8 percent-encoded query values remain supported.

The same strict query-string parser now applies to `/auth` as well as `/api/v1`, rejecting malformed percent escapes, invalid UTF-8, empty names, decoded controls and duplicate parameter names before auth route dispatch. Duplicate OAuth `code`, `state` and `error` values are passed to the callback-specific guard, which returns the generic invalid-state redirect and clears temporary cookies.

Dashboard `/api/v1` and `/auth` reject non-empty request bodies on GET, HEAD and OPTIONS methods with HTTP 400. Empty-body reads and preflight requests continue to work; state-changing routes retain their JSON-body support.

The dashboard test DOM dependency is pinned to the maintained jsdom 31 line and the supported Node.js engine range is explicit, preventing vulnerable older parse5 versions from re-entering through jsdom.

Non-empty dashboard API/auth JSON request bodies are now byte-validated as strict UTF-8 before route parsing. UTF-16, malformed UTF-8 and other invalid byte sequences are rejected with HTTP 400 instead of being interpreted differently by downstream JSON parsers.

The dashboard API also rejects duplicate JSON object member names (including keys that become duplicates after escape decoding) and non-standard numeric constants such as NaN and Infinity. Validation applies recursively before route handling; identical member names in separate nested objects remain valid.

Dashboard JSON validation additionally rejects unpaired UTF-16 surrogate escapes, integers longer than 20 digits and numeric values that overflow to non-finite floats. Valid surrogate pairs and supported 64-bit integer values remain accepted.

Dashboard private-route query strings require canonical non-empty `name=value` fields. Bare names and empty `&`-separated fields are rejected with HTTP 400; empty values and encoded delimiters remain valid.

Private dashboard query parameter names may not contain whitespace (including encoded spaces, tabs or Unicode whitespace). Query values may still contain spaces and other valid UTF-8 characters.

Private dashboard query parameter names are restricted to ASCII after percent-decoding; Unicode remains supported in parameter values. This prevents Unicode lookalike names from being interpreted inconsistently by route handlers and intermediaries.


### Phase 15 — Production readiness (Part 391): canonicalize trusted Railway client IP identities

When the dedicated dashboard API explicitly trusts Railway's sanitized
`X-Real-IP`, IPv4-mapped IPv6 values are normalized to their equivalent IPv4
address before rate-limit bucketing. This prevents one client from receiving
separate rate-limit buckets by switching between IPv4 and IPv4-mapped IPv6
notation. Scoped IPv6 identifiers, bracketed addresses, comma-separated
forwarding lists and malformed values are not accepted as client identities;
the limiter falls back to the ASGI peer address. The trust flag remains disabled
on the existing worker unless the complete ingress/private-caller trust
boundary has been verified.


### Phase 15 — Production readiness (Part 392): canonicalize peer IP rate-limit identities

Client IP rate-limit keys are canonicalized regardless of source. This includes
the ASGI peer address when Railway header trust is disabled or an untrusted
header is ignored. IPv4-mapped IPv6 peers share the equivalent IPv4 bucket;
scoped IPv6 peers are treated as unknown rather than receiving a distinct,
interface-dependent identity.


### Phase 15 — Production readiness (Part 393): validate rate-limiter clock integrity

The dashboard sliding-window limiter validates its injected monotonic clock on
every consume operation. Non-numeric, boolean, NaN, infinite and backwards
readings are rejected before any bucket is mutated, preventing corrupted
window ordering or unbounded/incorrect retry calculations if a custom clock
provider fails.


### Phase 15 — Production readiness (Part 394): enforce canonical dashboard session inputs

Dashboard session IDs must use the same ASCII URL-safe alphabet as the generated
opaque browser tokens. Discord user IDs are accepted only as ASCII decimal
snowflakes; Unicode digit lookalikes are rejected at both the OAuth boundary
and persistent session store. Every injected session timestamp must be
timezone-aware and is normalized to UTC. Session-prune retention and batch
limits require strict integers, excluding booleans and fractional values.


### Phase 15 — Production readiness (Part 395): drain expired session backlog in bounded cycles

The dashboard session-retention worker processes up to five 500-row prune batches
per six-hour cycle, stopping early when fewer than 500 rows are removed. It
yields between full batches so request handling and graceful shutdown are not
starved; failures stop the current cycle and retry after five minutes.


### Phase 15 — Production readiness (Part 396): start session backlog cleanup immediately

After the one-batch startup prune, the background retention worker now runs its
first bounded multi-batch cycle immediately instead of waiting six hours. It
then sleeps for the normal six-hour interval between subsequent cycles. This
prevents a large pre-existing backlog from remaining mostly untouched until
the first scheduled interval while preserving bounded work and cooperative yields.


### Phase 15 — Production readiness (Part 398): bound and validate Discord OAuth JSON responses

The OAuth callback streams Discord's token and profile responses with a 64 KiB
identity-encoded response-body ceiling. Both responses must be strict UTF-8 JSON with unique
object member names, finite standard numbers and valid Unicode scalar values.
Oversized or ambiguous provider payloads fail closed without creating a session.


### Phase 15 — Production readiness (Part 399): bound all Discord API response handling

The 64 KiB streaming JSON boundary now also covers OAuth refresh responses
and the current-user guild list. Guild-member verification uses status-only
streaming because it does not need the response body. This prevents large
provider responses from being eagerly buffered in the remaining dashboard
Discord API paths.


### Phase 15 — Production readiness (Part 400): verify identity-encoded Discord response limits

Regression coverage now verifies that a valid identity-encoded JSON response
exactly at the 64 KiB boundary is accepted, while any gzip response is rejected.
The size ceiling therefore applies to the bytes read by the parser, and no
compressed payload is decompressed before enforcement.


### Phase 15 — Production readiness (Part 401): prove status-only Discord member verification

A regression test now supplies a response stream that raises if read. The
guild-member verification path still succeeds because it consumes only the
HTTP status and retry metadata, then closes the unused response stream.


### Phase 15 — Production readiness (Part 402): size guild-list responses for Discord pagination

The token, profile and refresh JSON responses remain capped at 64 KiB. The
current-user guild-list endpoint has a separate 2 MiB identity-encoded response ceiling to
accommodate Discord's larger paginated guild payloads without removing the
bounded-memory guarantee. All limits are applied to identity-encoded response bytes.


### Phase 15 — Production readiness (Part 403): prevent compressed-response expansion

All Discord API clients now request identity encoding, and the bounded JSON
reader rejects any compressed response rather than allowing an upstream
compression ratio to allocate a large decoded chunk before the byte cap
can run. It also reads identity-encoded data in 16 KiB chunks while retaining
the 64 KiB and 2 MiB endpoint-specific limits.


### Phase 15 — Production readiness (Part 404): verify identity encoding across all Discord paths

Integration coverage now asserts identity encoding on OAuth token/profile,
refresh-token, guild-list and guild-member verification requests. The member
verification test also confirms that the response body remains unread.


### Phase 15 — Production readiness (Part 405): bound Discord Retry-After hints

Discord member-verification 429 responses now return a normalized numeric
Retry-After value. Missing, malformed, negative or non-finite values fall back
to five seconds; fractional values are rounded up and all hints are capped at
60 seconds so an upstream header cannot impose an unreasonable client delay.


### Phase 15 — Production readiness (Part 407): preflight declared Discord response sizes

The bounded response reader now validates Content-Length before consuming a
body. Invalid declarations and known-oversized identity-encoded responses are
rejected immediately; responses without a declared length remain protected by
the streaming byte counter.

Discord OAuth response `Content-Length` metadata is validated before the response stream is read. Non-ASCII digits, signs, comma-joined duplicates, malformed numbers and excessively long declarations are rejected; valid declared sizes above the endpoint cap are rejected without consuming the body.

Dashboard guild discovery accepts only positive ASCII decimal guild IDs within PostgreSQL's signed BIGINT range. Malformed, Unicode-digit, signed and out-of-range IDs from an upstream guild-list response are ignored rather than exposed as manageable servers.

Dashboard guild discovery validates Discord permission bitfields as bounded unsigned 64-bit values. It prefers `permissions_new` when Discord supplies it and otherwise accepts the legacy `permissions` field as either an ASCII decimal string or a non-negative JSON integer. Booleans, negative values, signed or Unicode-digit strings, malformed values, overlong strings and values above `2^64 - 1` are rejected. Guild owners are recognized independently of permission metadata; non-owners still require the Administrator or Manage Server bit.

Discord OAuth profile IDs are validated as positive ASCII decimal values within PostgreSQL signed BIGINT range before session creation. Invalid IDs fail the OAuth callback as invalid provider data, rather than surfacing later as a session-storage failure.

Discord permission bitfields are additionally capped to unsigned 64-bit range; a 20-digit decimal value above `2^64 - 1` is rejected even if its low bits appear to grant Manage Server.

Dashboard security settings accept channel IDs only as positive ASCII decimal snowflakes within PostgreSQL signed BIGINT range. Unicode digit lookalikes, signed forms, zero and out-of-range values are rejected during request validation.

Dashboard moderation and audit query filters (`target_id` and `actor_id`) accept only ASCII decimal snowflakes. Unicode digit lookalikes are rejected with HTTP 422 rather than being coerced into numeric database identifiers.

The dashboard rate limiter computes elapsed age directly instead of comparing timestamps to a subtracted cutoff. This preserves active windows even when an injected finite monotonic clock has a very large numeric origin and subtraction of the window would lose precision.

Regression coverage also confirms the unsigned 64-bit maximum (`18446744073709551615`) remains accepted, while values above it are rejected.

The Discord OAuth callback validates `expires_in` as a non-boolean integer from 1 through 31,536,000 seconds before attempting session creation. Invalid provider lifetimes are reported as OAuth failures, not session-storage outages.

OAuth refresh responses are validated before session persistence: `expires_in` must be a non-boolean integer from 1 through 31,536,000 seconds. Invalid lifetimes are rejected as an upstream authentication failure without replacing the stored session credentials.

Dashboard OAuth refresh now revalidates the absolute 30-day session deadline after acquiring the session-row lock and again after the Discord refresh request. A request delayed across expiry cannot refresh or revive an expired session.

Quarantine release operations enforce both Calypsa's `automod.manage` permission and Discord role hierarchy: a non-owner cannot release a member when the configured quarantine role is at or above the actor's highest role. The bot's own role hierarchy is checked independently before removing the role.

Security incident alerts bound metadata to Discord's embed field and aggregate-character limits, preserving the core incident details and preventing oversized metadata from causing the entire alert delivery to be rejected.

Security monitoring reclaims expired per-key alert cooldown entries during periodic tracker maintenance, preventing stale guild/actor keys from accumulating indefinitely in a long-running bot process.

AutoMod URL host extraction skips malformed URL candidates safely (including invalid bracketed hosts) and continues processing later valid URLs and other message checks instead of aborting the message's AutoMod pass.

AutoMod configuration validates thresholds and switch types inside the shared service, not only at the Discord slash-command boundary. Prefix commands and any internal callers therefore enforce identical ranges and reject booleans masquerading as integers before touching the database.

AutoMod configuration changes are written to the guild audit history in the same database transaction as the setting, rule or punishment-policy update. Records include the acting moderator and the changed configuration details for enable/disable, thresholds, rules and action policies.

AutoMod service mutations reject invalid boolean states, empty settings updates and non-integer/out-of-range timeout durations before database access, keeping prefix, slash and internal callers under the same validation contract.

The anti-raid/anti-nuke tracker now caps both active event-window keys and alert-cooldown keys, using bounded least-recently-used eviction and clearing an evicted key's paired cooldown state to protect long-running processes from high-cardinality event floods.


Security configuration changes are recorded as actor-attributed audit events in the same database transaction as anti-raid, anti-nuke, alert-channel, honeypot and allowlist mutations. Allowlist removal is audited only when a matching entry was actually removed.


Security configuration service methods reject malformed actor/guild/member/channel IDs, non-boolean enable flags, boolean/fractional/out-of-range thresholds and windows, and non-string allowlist reasons before database access. This validation applies equally to every command path that uses the shared service.


Security incident and lookup service methods validate guild/member/actor/target/channel identifiers before database access. Incident event types must be 1–40 character strings, metadata must be a dictionary, and incident-history limits must be integers from 1 to 25 (booleans and fractional values are rejected).


The anti-raid/anti-nuke event tracker validates its internal API before mutating state: keys must be non-empty hashable tuples, thresholds and windows must be positive non-boolean integers, cooldowns must be non-negative non-boolean integers, and injected clock values must be finite numbers. Invalid tracker calls fail closed without creating or changing event/cooldown entries.


Security tracker event histories are bounded per key to the maximum supported burst threshold (100 timestamps). Event thresholds are restricted to 1–100 and windows to 1–120 seconds, matching the persisted anti-raid/anti-nuke configuration contracts. High-volume bursts therefore cannot grow one key's timestamp deque without limit.


Honeypot messages continue to be deleted individually, but incident persistence and alert delivery are rate-limited to one event per minute per guild/channel. This prevents a burst of messages in the honeypot from generating an unbounded stream of incident rows and Discord alerts; other guilds/channels retain independent cooldowns.


The existing hourly audit-retention worker also prunes security incidents older than 365 days in bounded batches (up to the worker's configured batch size). Recent incidents remain available to the permission-gated history command, while long-running deployments cannot accumulate incident rows indefinitely. The cleanup shares the existing worker lifecycle and does not alter the security schema or alert delivery.


Once a non-owner message is confirmed to be in the configured honeypot channel, processing fails closed: database/allowlist, deletion, incident-persistence or alerting errors do not allow the message to continue into prefix-command dispatch. Owner and allowlisted-member bypasses remain intact.


Audit retention drains terminal outbox rows in bounded per-status batches each pass; active delivery rows are not eligible for pruning.


The operational health summary reports the age of the last successful audit-retention pass and warns if a running worker exceeds twice its configured cleanup interval without completing.


### Phase 15 — Production readiness (Part 448): Discord guild permission serialization compatibility

The dashboard's current-user guild discovery accepts both Discord permission serialization forms: legacy `permissions` as a non-negative JSON integer or ASCII decimal string, and the newer `permissions_new` decimal string (preferred when present). Owner guilds are recognized before permission parsing; other guilds still require Administrator or Manage Server. Boolean, negative, malformed, non-ASCII, overlong and out-of-range values fail closed. Regression tests cover both formats and owner records without permission metadata. This corrects the older Part 407 implementation note above, which described the initial string-only parser rather than the current production behavior.

### Phase 15 — Production readiness (Part 453): complete RBAC permission catalog

The canonical 40-key RBAC permission catalog is available through
`/permission-catalog` and `;permission-catalog [page]`, with 20 entries per
page. This avoids Discord's 25-choice autocomplete ceiling while keeping the
role-permission autocomplete searchable. Both command interfaces render the
same sorted catalog; no database migration or permission grant is introduced.

### Phase 15 — Production readiness (Part 454): batch effective-permission inspection

The `/permissions` and `;permissions [@member]` inspection commands now
load active managed-role assignments, role grants and relevant user/role
overrides in a bounded set of database reads, then evaluate every catalog key
in memory. The result preserves guild-owner bypass, explicit-deny precedence,
explicit allows and wildcard role grants. The number of database reads no
longer grows with the 40 catalog entries. Prefix/slash output ordering,
dynamic help, authorization policy and read-only behavior are unchanged; no
migration or additional dependency is required.

### Phase 15 — Production readiness (Part 455): prevent RBAC catalog drift

A regression test now parses the source-level authorization calls used by the
dashboard API, AutoMod, bot commands, channel management, prefix commands and
security service. It also includes the channel-management permission map and
built-in role grants. Every literal permission key used by those protected
paths must exist in the canonical RBAC catalog, so a future feature cannot
silently add a permission that is missing from permission discovery. This is
a test-only guard: no production behavior, grants, database schema or runtime
dependency changes.

### Phase 15 — Production readiness (Part 456): strict RBAC service input contracts

RBAC role creation, assignment, revocation, permission updates, permission
evaluation and exemption persistence now validate their shared-service inputs
before database access. IDs must be positive and fit their PostgreSQL BIGINT
or INTEGER columns; role priorities and permission flags reject booleans and
non-integer lookalikes; permission strings, exemption scopes/reasons and role
ID collections are bounded and type checked. Temporary role-assignment
deadlines must be timezone-aware. This keeps prefix, slash and internal callers
on the same fail-fast contract without changing valid grants, hierarchy policy,
audit events or database schema.

### Phase 15 — Production readiness (Part 457): audit only real RBAC state transitions

RBAC permission updates, managed-role assignments and revocations now emit
audit records only when the persisted state actually changes. Repeating an
already-applied grant, disabling an absent permission, reassigning an identical
expiry/actor pair, or revoking a member who has no assignment no longer creates
a misleading change event. Real changes retain their existing actor, target,
event type, details and transaction boundary. No schema migration or
permission-policy change is introduced.

### Phase 15 — Production readiness (Part 458): prove RBAC checks remain guild-scoped

A regression test constructs a foreign-guild managed role with permission grants
and role overrides, then supplies that role ID to a subject in another guild.
The batch evaluator must ignore those foreign records while continuing to honor
a user-specific override belonging to the subject's own guild. This protects
the tenant boundary for both the optimized multi-permission lookup and the
single-permission wrapper, without changing runtime policy or the database
schema.

### Phase 15 — Production readiness (Part 459): verify expiration of assigned RBAC roles

A database-backed regression test covers three managed-role assignment states:
a non-expiring assignment, a future-expiring assignment and an assignment
whose expiry is already past. The batch evaluator grants only the first two;
the single-permission wrapper also denies the expired role. This locks in the
shared RBAC service's expiry boundary so stale assignments cannot retain
permissions after their deadline. No production code, migration or permission
grant changes are introduced.

### Phase 15 — Production readiness (Part 460): isolate user permission overrides by guild

An additional regression test reuses the same Discord user ID across two guilds.
A user-level allow override stored for the foreign guild must not grant the
permission in the subject's current guild, while a user-level override in the
current guild still takes effect. This complements Part 458's foreign-role
grant and role-override test and protects the guild boundary for both subject
types accepted by the RBAC override model. Test and documentation only.

### Phase 15 — Production readiness (Part 461): isolate RBAC management authority by guild

A regression test gives a subject in one guild the ID of a high-priority role
from another guild, where that foreign role holds `rbac.manage`. The subject
must not be able to mutate a local managed role, create a local permission grant
or produce a local RBAC audit event. This covers the management-authority and
role-hierarchy path in addition to the permission-read isolation tests from
Parts 458 and 460. No runtime code, schema or grant changes.

### Phase 15 — Production readiness (Part 462): validate guild IDs before RBAC role listing

The shared `RBACService.list_roles` read path now applies the same positive
PostgreSQL BIGINT validation as RBAC mutations and permission checks. Boolean,
negative, zero, non-integer, string and out-of-range guild identifiers are
rejected before the ORM is queried. Valid guild role ordering and prefix/slash
role-list output remain unchanged. Regression coverage proves invalid values
fail before database access; no schema or permission changes are introduced.

### Phase 15 — Production readiness (Part 463): isolate RBAC exemptions by guild

A regression test creates a moderation exemption for a user in a foreign guild
and confirms it does not exempt the same user ID in the current guild. Adding an
exemption for that user in the current guild then permits the expected result.
This protects the exemption lookup from cross-server leakage, complementing the
permission grant, override and role-management isolation tests in Parts 458,
460 and 461. Test and documentation only.


### Phase 16 — Release verification (Part 464): strict massban approval service input contracts

The shared massban approval service now validates guild, requester, reviewer
and target snowflakes against PostgreSQL's signed BIGINT range, and request
and moderation-case identifiers against the signed INTEGER range. List limits
must be real integers; approval decisions must be booleans; review notes and
result messages must be strings within their existing bounds; injected times
must be timezone-aware. Invalid values fail before database access, including
for internal callers that bypass Discord command parsing. Existing approval,
execution, audit and recovery state transitions are unchanged; no schema,
permission or command change is introduced.


### Phase 16 — Release verification (Part 465): serialize concurrent massban request capacity

PostgreSQL now takes a guild-scoped transaction advisory lock before checking
the pending massban request limits. Concurrent request creation in the same
guild therefore observes committed capacity changes in sequence instead of
racing past the 50-per-guild or 5-per-requester limits. The lock is held only
for the surrounding transaction and does not change approval, review, or
execution state transitions. Dedicated PostgreSQL integration tests race
multiple request creators against both limits; SQLite unit behavior remains
unchanged.


### Phase 16 — Release verification (Part 556): serialize scheduled-job cancellation against worker claims

Scheduled-job cancellation now locks the matching guild-scoped job row before
changing its state. The worker's `FOR UPDATE SKIP LOCKED` claim therefore
cannot take a job in the interval between cancellation's read and update.
Cancellation still applies only to queued or approval-pending jobs, retains
creator/manager checks, and writes the existing cancellation audit event.
Unit and PostgreSQL concurrency regressions cover claimed-job rejection and the
read-before-update race. No command syntax, RBAC permission, schema or migration
change is introduced.



### Phase 16 — Release verification (Part 557): enforce global lockdown permission for server-wide slowmode

Prefix `;lockdown slow [seconds|disable]` now requires the actor's
`channels.lockdown` grant before it touches the server's text-channel list.
Each channel operation still goes through the shared channel-management service
and separately requires `channels.slowmode` plus Discord Manage Channels.
Ordinary `;slowmode <seconds>` remains channel-scoped and requires only its
existing per-channel permission. The help output and restoration documentation
now distinguish disabling global slowmode from restoring saved lockdown
permission overwrites.



### Phase 16 — Release verification (Part 558): audit scheduler retries and failure transitions

The scheduled-job service now records an audit event when a worker failure
schedules a retry or reaches the terminal failed state. Expired worker leases
that are recovered for another attempt are recorded, and leases that expire
after the attempt limit are failed with an atomic audit event. PostgreSQL
concurrency coverage verifies two workers cannot create duplicate
attempt-exhaustion events. Audit records include job identifiers and bounded
attempt metadata, not raw exception text or payload content.



### Phase 16 — Release verification (Part 559): race-safe community settings and AFK writes

Community destination configuration now uses atomic PostgreSQL/SQLite upserts.
A concurrent first-time suggestion-channel and report-channel update can no
longer fail on the guild primary key or overwrite the other command's
independent field. AFK creation/update also uses an upsert against its
guild/member unique key, and clearing is a single idempotent DELETE. Existing
prefix/slash command syntax, `community.manage` authorization, and AFK message
behavior are unchanged. SQLite unit tests and PostgreSQL concurrent first-write
tests cover patch semantics and one-row-per-member state.


### Phase 16 — Release verification (Part 560): multi-worker giveaway announcement claims

Giveaway result announcements use a durable ten-minute database claim with a
unique worker token. Concurrent bot replicas can no longer race the marker
history scan and send duplicate winner notifications for the same pending
result. Expired claims recover automatically after a worker interruption, and
token-fenced completion prevents stale workers from clearing a replacement
claim. Existing giveaway commands, permissions, reroll flow and retry marker
remain unchanged. PostgreSQL concurrency tests cover claim exclusivity,
recovery and stale-token rejection.


### Phase 16 — Release verification (Part 561): renewable giveaway worker leases

Long-running giveaway reaction imports now refresh the active ten-minute
announcement claim, and the worker revalidates ownership before Discord
message edits and winner notifications. A stale worker cannot renew a replaced
claim and stops before additional side effects. The renewal is covered by
PostgreSQL concurrency assertions and requires no additional migration.


### Phase 16 — Release verification (Part 562): community persistence input boundaries

The community service now validates identifiers and payloads before database
access for polls, suggestions, reports, staff reviews, destination settings
and AFK lookups. Existing text/duration limits remain enforced at the shared
persistence boundary. Suggestion reviews use a row lock to serialize concurrent
staff updates. Prefix command syntax, current community permissions and stored
data remain unchanged; no migration is required.


### Phase 16 — Release verification (Part 563): accurate audit outbox pending counts

The durable audit worker now flushes the claimed row's processing state
before refreshing its pending-count metric. With production's autoflush-
disabled sessions, this prevents the row currently being delivered from being
counted as pending a second time. A regression test covers a two-row queue;
delivery and retry semantics are unchanged and no migration is required.


### Phase 16 — Release verification (Part 564): validate giveaway lookup identifiers

The giveaway lookup service now validates both the guild ID and the giveaway
primary key before building its database query. Boolean, non-integer,
non-positive, and out-of-range IDs fail at the service boundary. Guild scoping,
row locking, command syntax and permissions remain unchanged; no migration is
required.


### Phase 16 — Release verification (Part 565): refresh locked community workflow reads

Guild-scoped giveaway and open-ticket lookups now refresh already-loaded ORM
objects while acquiring their row locks. This prevents a long-lived database
session from returning stale workflow state after another transaction commits
an update. Existing filters, guild scoping, command syntax, permissions and
stored data are unchanged; no migration is required.



### Phase 16 — Release verification (Part 566): enforce all direct massban bypass grants

The shared direct-massban execution service now rechecks all three required
Calypsa grants—`moderation.massban`,
`moderation.massban.bypass_approval`, and `moderation.ban`—immediately before
writing the bypass audit event. Prefix and slash command checks remain in place
for early feedback, but the shared service is the final authorization boundary
for every caller. A parameterized regression proves that missing any one grant
is rejected before the bypass audit or ban execution. No schema or migration
change is required.


### Phase 16 — Release verification (Part 567): bounded test execution and CI hang diagnostics

The Python test environment includes the development-only `pytest-timeout`
plugin with a conservative 180-second per-test ceiling. CI uses concise
`-q -ra --tb=short --durations=20` output rather than printing every test
detail at high verbosity; failures list the affected node and the duration
report highlights slow cases. A timeout still produces a thread stack dump.
This avoids the very large log volume produced by full `-vv` runs while
preserving actionable timeout diagnostics. Runtime dependencies, application
behavior, database schema and production configuration are unchanged.


### Phase 16 — Release verification (Part 568): preserve independent massban review

The public massban review service is regression-tested to reject a requester
trying to approve their own request, including when that requester is the
Discord guild owner and therefore passes normal RBAC authorization. The test
also verifies that no approval audit event or reviewer assignment is written.
A second regression proves a legacy or corrupted record whose requester and
reviewer IDs match cannot consume an execution claim. The independent
second-staff approval requirement remains unchanged; no application logic,
schema or migration changes are needed.


### Phase 16 — Release verification (Part 569): freeze direct massban targets before authorization awaits

Direct massban now snapshots its caller-supplied target list before the first
await. The exact member objects validated and recorded in the bypass audit are
also the only objects later passed to moderation, even if another coroutine
mutates the original list while RBAC/database authorization is in progress.
A regression mutates the input at the authorization boundary and verifies the
executed member IDs still match the audit record. No schema or migration change
is required.


### Phase 16 — Release verification (Part 570): correct target-snapshot validation scope

The Part 569 target snapshot is now used only in the direct executor after it
has been created, while the shared input validator correctly iterates the
sequence passed to it. This keeps the validator reusable and ensures the
executor validates and bans the same frozen list. The concurrency regression
from Part 569 exercises the complete path. No schema or migration change is
required.


### Phase 16 — Release verification (Part 571): explicit direct-bypass grant regression

A non-owner member with the three required RBAC grants
(`moderation.massban`, `moderation.massban.bypass_approval`, and
`moderation.ban`) is covered through the public direct-execution service
boundary. The regression verifies that the batch executes directly, emits the
`massban_approval_bypassed` audit event, and creates no pending approval
request. This distinguishes an authorized approval bypass from self-approving
a two-person request. Prefix and slash command handlers were checked to retain
the direct-bypass branch. No schema or migration change is required.


### Phase 16 — Release verification (Part 572): remove duplicate prefix bypass lookup

The prefix Massban command still checks `moderation.massban` before member
resolution, then re-reads both `moderation.massban` and
`moderation.massban.bypass_approval` immediately before choosing direct
execution versus independent staff approval. Removed the earlier bypass lookup,
whose result was overwritten and never used. This avoids a redundant RBAC
database query without weakening the early authorization gate or the
post-resolution permission revalidation. Slash behavior and the shared direct
execution boundary are unchanged. No schema or migration change is required.


### Phase 16 — Release verification (Part 573): report known direct-bypass denials

The prefix and slash Massban direct-bypass paths now distinguish expected
`MassbanApprovalError` authorization/validation denials from unexpected
runtime failures. Users receive the concrete reason (for example, a missing
`moderation.ban` grant or Discord Ban Members permission) rather than a
misleading generic unexpected-failure message. Both command surfaces have
regression coverage. Unexpected exceptions retain the existing error logging
and operator-facing message. No schema or migration change is required.


### Phase 16 — Release verification (Part 574): prevent stale CI backlog and bound jobs

The GitHub Actions test workflow now keeps only the newest run for each
workflow/ref combination. A newer push or pull-request update cancels its
superseded run, so multiple commits on the same branch cannot leave duplicate
Python matrices competing with the newest validation. Every job also has an
explicit wall-clock cap: 45 minutes for the Python matrix, 30 minutes for
PostgreSQL integration, 15 minutes for dependency/security checks, and
20 minutes each for dashboard and container builds. The 180-second per-test
pytest timeout remains in force. These limits distinguish a slow suite from a
hung job and keep the latest branch validation from being buried under stale
runs. No application runtime, command, RBAC, database schema or Railway
configuration changes are introduced.


### Phase 16 — Release verification (Part 575): exercise the prefix direct-bypass route

A command-level regression now exercises the prefix Massban path for a
non-owner actor with the bypass grant. It verifies the handler rechecks
`moderation.massban` and `moderation.massban.bypass_approval` after member
resolution, then calls the direct executor instead of creating a two-person
approval request. The top-level project status is also synchronized to Part
575 so it no longer understates the completed release-verification work.


### Phase 16 — Release verification (Part 576): preflight the direct-ban grant

Both command surfaces now check `moderation.ban` when a requester selects
the direct-bypass route, before target resolution/confirmation is completed.
The confirmation view rechecks all three RBAC grants immediately before
execution. Ordinary two-person requesters are not required to hold
`moderation.ban`; their independent reviewer remains responsible for that
permission. Regression tests cover revoked/missing `moderation.ban` on both
prefix and slash confirmation paths. The shared service still performs its
own final authorization check, so the command checks are not trusted as the
security boundary. No schema or migration change is required.


### Phase 16 — Release verification (Part 577): align direct-bypass route regression with the full grant contract

The earlier prefix command-route test now asserts all three direct-path
permissions, including `moderation.ban`. This keeps the Part 575 positive
route test aligned with Part 576's new preflight check rather than leaving a
stale two-permission expectation. The direct service boundary remains the
final authority, and two-person request submission remains available without
the requester's own `moderation.ban` grant.


### Phase 16 — Release verification (Part 578): preserve request-only Massban permissions

A regression verifies that a user with `moderation.massban` but without the
direct-bypass grant still submits a normal two-person approval request. The
requester is not required to hold `moderation.ban`; that permission remains
the independent reviewer's requirement. This protects the ordinary approval
workflow from the new direct-path preflight introduced in Part 576.


### Phase 16 — Release verification (Part 579): bound CI log volume without losing failure diagnostics

The full `pytest -vv` output caused extremely large workflow logs (the GitHub
job-log retrieval endpoint reported approximately 908 MB for affected Python
jobs, above its 64 MB response limit). CI now uses
`pytest -q -ra --tb=short --durations=20` for unit and PostgreSQL integration
runs. The 180-second per-test timeout and stack dump remain enabled; failed
node IDs appear in the short summary, and the slowest 20 tests are listed.
This replaces the log-heavy verbosity setting without weakening the timeout
or test coverage.


### Phase 16 — Release verification (Part 580): reconcile timeout documentation with bounded CI output

Updated the earlier Part 567 roadmap, runbook and release checklist so they
describe the Part 579 concise pytest output rather than the superseded `-vv`
setting. This removes contradictory operator instructions: CI now summarizes
failures and slowest tests while retaining the 180-second timeout and stack
dump.


### Phase 16 — Release verification (Part 581): batch Massban command RBAC reads

Prefix and slash Massban entry points now use the existing
`RBACService.check_many` policy API to evaluate the direct-execution grants in
one batched database read instead of three sequential single-permission
checks. Slash confirmation repeats the same three-key check when the button
is pressed, and the shared direct-execution service continues to revalidate
independently. The request-only path still requires only
`moderation.massban`; a false `moderation.ban` decision does not block
submitting a two-person request when bypass is not granted. Command tests
were updated to verify the complete permission set and routing behavior.


### Phase 16 — Release verification (Part 582): cover Slash Massban route selection

Slash Massban now has command-level regression coverage for both supported
routes: an actor holding all three direct-path grants gets a confirmation view
marked for direct bypass; an actor with only the request grant gets a normal
independent-approval view even when `moderation.ban` is false. A separate
negative regression verifies that a bypass-granted actor missing
`moderation.ban` is rejected before any member lookup or confirmation is
created. This complements the Prefix command tests and the final service
authorization tests.


### Phase 16 — Release verification (Part 583): exercise guild-owner direct Massban authorization

The direct-bypass integration regression now covers a guild owner who does not
have the explicit Discord Ban Members flag in the test object. The shared
executor must still recognize the owner's implicit Discord authority and the
RBAC owner policy, while continuing to require Calypsa's own Ban Members
permission. This does not weaken the separate rule that a requester cannot
approve their own pending two-person request.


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


### Part 615 — retain actionable Python CI failure reports

The Python unit-test matrix now writes a JUnit XML report, publishes a bounded
failure summary in the GitHub Actions job summary, and uploads the XML report
for seven days even when tests fail. This makes the failing test node and
assertion available without downloading the full, potentially oversized
pytest log. The test command remains quiet with short tracebacks and slowest
test timing; per-test timeouts, the Python 3.11–3.13 matrix, PostgreSQL
integration, Dashboard tests, security checks and container builds are
unchanged. This is diagnostics only and does not mark a failed test run as
successful.


### Part 616 — avoid duplicate CI matrices for pull-request branches

The test workflow now runs push validation on the production/base branches
(`main` and `feat/core-foundation`) and validates feature/fix branches through
their pull-request event. A branch update that already has a pull request no
longer starts a second full Python matrix, Dashboard build, container build and
PostgreSQL integration run for the same commit. The pull-request check remains
required; production-branch pushes still run the full workflow. Concurrency
cancellation continues to discard superseded runs.


### Part 617 — revalidate self-service role permissions at interaction time

Reaction-role panels and the legacy single-reaction mapping now recheck live
Discord role permissions when a member attempts to add a role. A server
administrator can change a role's permissions after publication; elevated
roles are therefore refused at use time as well as at configuration time.
Members can still remove a role they already hold if its permissions were
later elevated. Dashboard creation of legacy mappings now shares the same
current channel, bot hierarchy and elevated-permission validation as panel
creation. The shared policy is used by the Dashboard API and both bot
interaction paths, with regression coverage for every blocked permission bit,
fail-closed malformed values and handler integration. Existing RBAC,
audit events, multi/unique selection behavior and command surfaces are
unchanged.


### Part 618 — validate Dashboard reaction-role panel options before publishing

The Extended Management role-panel form now validates every option before
sending the creation request. Each option requires a non-empty label and a
distinct assignable role. Reaction panels additionally require a unique,
non-empty emoji; equivalent Unicode presentation variants and custom emoji
mentions with the same Discord emoji ID are treated as duplicates. Button and
dropdown emojis remain optional. Invalid forms show an inline error and do not
submit a request. Unit and Dashboard interaction tests cover these boundaries;
the API remains the authoritative validation layer.


### Part 619 — restore release-history numbering and checklist formatting

Restored the original Part 615 CI-diagnostics heading, kept Parts 616–618 in
their correct sequence, and removed a duplicate/misplaced Part 618 summary.
Corrected a literal escaped newline in the release checklist so its two OAuth
verification items render as separate Markdown checkboxes. Documentation-only;
no runtime behavior, API contract, database migration, dependency or Railway
configuration changes.


### Part 620 — enforce reaction emoji identity at the API boundary

The Dashboard API now normalizes reaction-panel emoji identities before
checking for duplicates, matching the Dashboard's client-side validation.
Unicode NFC-equivalent spellings and emoji-presentation variants share an
identity, and Discord custom emoji mentions are compared by emoji ID rather
than name or animated marker. Direct API callers can no longer bypass the
duplicate-emoji constraint by changing presentation selectors or custom
emoji names. Regression tests cover Unicode normalization, variation
selectors and custom emoji IDs. Button and dropdown emoji behavior is
unchanged; no migration, new dependency or Railway variable is required.


### Part 627 — cancellation-safe role-panel cleanup

Dashboard role-panel creation now runs its rollback and Discord message cleanup
compensation on task cancellation as well as ordinary exceptions. The original
cancellation is re-raised after cleanup, and an uncommitted mapping set leaves any
message that could not be deleted inert.


### Part 629 — exercise role-panel cancellation cleanup

Add asynchronous API-route regression tests for cancellation during Discord
message activation and reaction seeding. The tests verify the request propagates
its original cancellation, the uncommitted session work is rolled back, the
partial Discord message is deleted on a best-effort basis, and a cleanup error
does not replace the cancellation. This is test/documentation coverage only;
runtime behavior, schema, dependencies and Railway variables are unchanged.


### Part 630 — preserve the original cancellation during cleanup

Harden role-panel compensation against a second task cancellation arriving while
the best-effort Discord DELETE is running. The cleanup failure is logged, then
the original cancellation is re-raised so cleanup cannot replace the triggering
request outcome. Regression cases cover HTTP cleanup errors and cancellation
during cleanup.


### Part 631 — cover cancellation during persistence and unexpected cleanup errors

Extend the role-panel cancellation behavior tests to exercise cancellation during
the database flush (before Discord activation), in addition to message activation
and reaction seeding. The compensation handler now also preserves the original
cancellation when the cleanup request raises an unexpected ordinary runtime
exception, not only an HTTP error or a second cancellation.


### Part 632 — finish role-panel deletion after request cancellation

If the Dashboard request is cancelled while the database mappings have already
been committed as deleted but Discord's message DELETE is in flight, retry the
idempotent Discord DELETE once. This makes the best-effort external cleanup
finish when possible, including when the first response was unknown. Preserve
the original cancellation after the retry; log a retry failure while keeping
the deleted mappings authoritative so the leftover message remains inert.


### Part 633 — verify role-panel cancellation rollback on real PostgreSQL

Add a dedicated PostgreSQL integration test that exercises the registered
Dashboard API endpoint with a real SQLAlchemy AsyncSession and the production
cross-service advisory lock helper. Cancellation during PATCH or reaction PUT
must roll back both the persisted ReactionRole mappings and the panel-created
audit event, then attempt to delete the partial Discord message. The
PostgreSQL CI job runs this test after applying the full migration chain.


### Part 634 — verify cancellation-safe panel deletion on PostgreSQL

Add a real PostgreSQL integration test for Dashboard panel deletion when the
first Discord DELETE is cancelled. The test verifies that the mapping removal
and deletion audit event are committed before external cleanup, a second
idempotent Discord DELETE is attempted, and the database remains in the safe
inert state whether that retry succeeds or fails. Run it in the PostgreSQL CI
job after the migration chain is applied.


### Part 635 — let Dashboard retry a previously disabled role panel

When Discord cannot remove the message after the role mappings have been
committed as deleted, keep the deletion audit record as the durable lookup for
the channel. A repeated Dashboard delete request can use that record to retry
the idempotent Discord DELETE instead of returning 404 because the mappings
are already gone. It does not create a duplicate audit event and still returns
404 when neither a panel mapping nor a prior deletion record exists.


### Part 636 — test the Dashboard retry interaction for failed panel deletion

Add a frontend interaction regression that makes the first panel-delete request
return the actionable 502 response, verifies the panel stays visible with its
Delete panel action, then retries and receives success. This locks down the
existing mutation behavior that keeps failed operations on screen instead of
silently hiding or replaying them.


### Part 637 — explain how to retry a failed role-panel message cleanup

When a panel's mappings are already disabled but Discord cannot remove the
message, the API error now explicitly tells the operator to retry Delete panel
first and only manually delete the Discord message if Discord remains
unavailable. API and frontend regression tests assert this actionable guidance.


### Part 638 — prove a later Dashboard retry recovers from cancelled cleanup

Extend the real PostgreSQL deletion-cancellation test: when the compensating
Discord DELETE is also interrupted, a later Dashboard Delete panel request
must recover the channel from the committed deletion audit event and finish
the idempotent Discord DELETE. Verify it leaves no role mappings and does not
create a second deletion audit event.

## Phase 16 continuation — Dashboard and external-action safety (Parts 639–663)

- **Part 639:** Failed role-panel activation now returns actionable channel/message identifiers when compensating Discord cleanup also fails; uncommitted mappings remain rolled back and the inert placeholder can be removed manually.
- **Part 640:** The `/role permission` description explains Discord's 25-choice autocomplete limit and directs staff to the complete two-page 40-key permission catalog.
- **Part 641:** Cancellation raised by the cleanup DELETE during role-panel compensation propagates to the caller instead of being converted into an HTTP 502 response.
- **Part 642:** Published Dashboard role panels include a safe direct Discord jump link, generated only from valid guild, channel and message snowflakes.
- **Part 643:** Per-member/per-panel interaction locks retain their registry entry while active or queued waiters exist, including cancellation, preventing concurrent selections from splitting across two locks.
- **Part 644:** Role-panel lifecycle listings cap panels rather than cutting through a panel's option set; legacy mappings retain an independent bound.
- **Part 645:** The legacy role-mapping view excludes every internal `__calypsa_` namespace, including unknown future internal prefixes.
- **Part 646:** Extended Management can queue audited per-channel lock/unlock/slowmode actions. The bot rechecks membership, Calypsa RBAC, channel type and Discord permissions before execution.
- **Part 647:** Dashboard purge is limited to 1–100 messages, requires the exact `PURGE {amount}` phrase, and is never automatically replayed after an ambiguous Discord result.
- **Part 648:** Dashboard exposes full lockdown, global slowmode and restore controls with distinct typed confirmations. Bulk actions use `channels.lockdown` while retaining Discord Manage Channels checks; ordinary per-channel permission rules remain unchanged.
- **Part 649:** Ambiguous lock/unlock/slowmode/purge/lockdown outcomes are audited and held as `delivery_unknown`, not retried. Definite Discord 4xx rejections remain terminal failures.
- **Part 650:** Expired leases after a durable external-effect start marker move to `delivery_unknown` for every registered external-action job type.
- **Part 651:** Explicitly classified terminal worker failures become `failed` immediately, even when attempts remain; ambiguous outcomes stay protected from automatic replay.
- **Part 652:** Scheduled-job resolution is job-type-aware: messages use delivered/duplicate-risk choices, while other external actions use applied/verified-not-applied choices. The scheduler enforces the same pairing and records the operator decision.

### Part 654 — prevent duplicate poll and giveaway announcements after uncertain failures

Unexpected worker errors after a poll or giveaway announcement has been sent now move the job to `delivery_unknown` instead of clearing its external-effect marker and exposing a safe-retry action. Staff must inspect Discord before choosing whether the job was applied or not applied. Preflight `SchedulerError` failures remain terminal. Worker regressions cover both community job types and verify that ambiguous jobs are audited and never automatically reclaimed.

### Part 655 — make interrupted ticket closure resumable

Ticket-close worker failures after the external-action start marker now become `delivery_unknown` instead of an unsafe terminal retry. The worker can resume a previously closed ticket by retrying only the Discord channel deletion, without duplicating the archived transcript; an already missing channel is reconciled as completed. Staff must verify channel state before resolving the outcome.

### Part 656 — keep ambiguous moderation actions out of Safe retry

The scheduler now recognizes `ModerationOutcomeUnknown` before its generic `ModerationError` handling. Discord timeouts/server errors recorded by the moderation service remain `delivery_unknown` with their durable start marker and audit trail; they are not exposed as failed jobs eligible for Safe retry. Definite authorization/validation/4xx failures remain terminal.

### Part 657 — protect partially completed softban operations

When a softban bans a member but Discord rejects the follow-up unban, Calypsa now raises `ModerationPartialOutcome`, preserving the case's partial/manual-review state. Scheduled jobs remain `delivery_unknown` instead of becoming failed jobs eligible for generic Safe retry. Staff must reconcile the member's ban state before resolving or re-queuing the action.

### Part 658 — retain manual review for partial timed mute changes

Timed role-mute and role-unmute failures that persist a `partial` case now raise `ModerationPartialOutcome`. Existing expiry records are retained, or the immediate cleanup retry is kept queued, and the caller is told to reconcile Discord's current role state before repeating the action.

### Part 659 — report uncertain moderation outcomes accurately

Prefix and slash moderation commands now distinguish definite denials from unknown and partially completed Discord actions. Unknown/partial responses include the moderation case context and explicitly tell staff to inspect Discord before retrying, rather than incorrectly saying that the action was denied.

### Part 660 — apply self-service role-panel selections atomically

Reaction, button and dropdown role panels now compute the complete role set
from the freshly fetched member state and apply it through one Discord member
edit. This avoids a half-applied unique selection when a separate add-role
request succeeds but the following remove-role request fails. Existing roles
outside the panel are preserved, and the existing audit, RBAC, hierarchy and
cross-service panel-lock behavior remains intact.

### Part 661 — prevent legacy reaction mappings from colliding with role panels

Legacy reaction-role configuration now rejects messages already used by
interactive Calypsa role panels. The check shares the panel's PostgreSQL
advisory lock with Dashboard publication/deletion, and prefix/slash commands
validate before seeding a visible bot reaction. Ambiguous legacy-plus-panel
rows left by older/direct writes fail closed rather than randomly selecting
one of the mapped roles. No database migration is needed.

### Part 662 — show legacy reaction-role conflicts in Dashboard

Extended Management now warns when a historical legacy reaction mapping
overlaps a published reaction-role panel option. The warning identifies the
message, emoji and both role IDs, and directs the manager to remove the
conflicting legacy mapping using the existing Dashboard control. The API
compares normalized Unicode/custom-emoji identities; existing panel and legacy
mapping data remains visible, and no database migration is required.

### Part 663 — find older reaction-role conflicts outside the 100-row preview

Dashboard conflict detection now checks legacy mappings attached to the
published panel messages independently of the normal 100-row legacy preview.
It appends only older conflicting mappings to the API response, preserving
the bounded list while ensuring every detected collision remains removable
from Extended Management.

- Invite tracking stores active invite-use snapshots and per-join attribution, plus a leaderboard based only on confirmed single-use attributions. Simultaneous/multiple-use changes are marked ambiguous and unavailable invite reads are recorded as unknown rather than guessed (Parts 668–669).

- **Part 670:** Enable the Discord invite gateway intent so invite-create/delete events keep active invite-use snapshots current; no new privileged intent or command is introduced.

- **Part 671:** Invite activity highlights accounts created fewer than seven full days before joining; the signal is informational only and does not auto-punish or label an account as fake.

- Part 672 — Invite Tracker command parity: add invites / slash invites for personal confirmed invite stats (staff may inspect another member with community.manage) and invite-leaderboard / slash invite-leaderboard for the top ten. Both views count only confirmed single-use invite attribution; ambiguous and unknown joins are never credited.

- Part 673 — Dynamic Help categorization: place `invites` and `invite-leaderboard` in the existing Community section for both prefix and slash help, and add regression coverage that verifies both command surfaces render the commands in that section.


### Parts 674–677 — community/social tooling

Calypsa adds ServerStats-style live channel counters, safe custom commands/autoresponders, a threshold-based starboard, and persistent sticky messages. These features use the existing community.manage permission, supervised Discord workers, bounded literal-only templates, matching prefix/slash command groups, and Extended Management controls.

- Part 678 — Community social hardening: starboard projections use atomic PostgreSQL/SQLite conflict updates, prefix counter removal validates IDs explicitly, and the additive Alembic 0065 migration adds a starboard settings channel lookup index.


- Part 679 — Read-only server information commands: add `serverinfo`, `userinfo`, `roleinfo`, `channelinfo` and `membercount` on both prefix and slash surfaces. Shared embeds use current Discord metadata, keep cached member splits explicitly labelled, and are discoverable under Info & Statistics help.


- Part 683 — Persistent member roles: opt-in, guild-scoped snapshots retain safe assignable roles across departures and restore them on rejoin. Temporary, managed and privileged moderation/administration roles are excluded; settings are controlled by `roles.manage`, audited, and available in Extended Management.


### Part 684 — reject non-free AI review model IDs at the parser boundary

The owner-only `/ai-review` comment parser now rejects a model identifier that does not end in `:free` before returning a parsed request. A dedicated self-test covers a syntactically valid non-free identifier, while the existing runtime static allowlist and suffix check remain in place. The GitHub Actions test workflow guards both the parser rule and its regression case. This is an internal engineering-review workflow only; it adds no Calypsa bot command, Dashboard control, RBAC permission, or database migration.


### Part 685 — quarantine-gate staff-managed persisted role reapplication

The staff-managed per-member persisted-role restore path now acquires the same durable per-member quarantine lock used by quarantine assignment and departure-snapshot restoration. Active, pending, unknown, or malformed quarantine states fail closed before staff mappings are read or applied. The transaction remains open through Discord role edits to prevent a concurrent quarantine race. Regression coverage verifies the lock is acquired for normal restoration and that a denied/quarantined member never loads or receives staff-managed role mappings. Prefix/slash commands, help, RBAC, dashboard controls, and schema are unchanged; this is a lifecycle safety correction to an existing feature.


### Part 686 — handle exhausted free AI-review quota without failing CI

The on-demand OpenRouter reviewer now recognizes the provider's explicit `openrouter_free_tier_daily` quota response, posts a clearly labeled skipped-review status to the PR, and exits successfully without retrying an exhausted daily quota or purchasing credits. Other HTTP errors continue to fail normally. A repository CI static contract protects the quota branch and its no-paid-credits status text. This changes only the optional internal reviewer workflow; it does not weaken required application tests or release gates.


### Part 687 — release documentation status correction

Correct the README phase-status marker to reflect the completed Part 686 release verification work. No application code, Dashboard behavior, API contract, database schema, or runtime configuration changes are included.


### Part 688 — complete Part 687 release-documentation alignment

Synchronize the README release marker, implementation roadmap and release checklist so the Part 687 documentation correction is recorded consistently. This part is documentation-only and does not change application behavior.



### Part 689 — automated release-documentation consistency guard

Add a regression test that compares the newest numbered Phase 16 roadmap entry with the README release-status marker and requires the release checklist to include that same part. This prevents the three release-tracking documents from silently drifting apart. No runtime behavior, Dashboard/API contract, RBAC, audit behavior, schema, or migration changes are introduced.


### Part 690 — close release-history numbering gap

Record Part 688 explicitly in all release-tracking documents and advance the Phase 16 status marker through Part 690. Retain the automated consistency guard from Part 689 so future numbered parts cannot silently leave the README and release checklist behind the roadmap.


### Part 691 — enforce roadmap part ordering and uniqueness

The release-documentation test now rejects duplicate or out-of-order numbered roadmap headings, and the historical Part 627/628 entries are kept in ascending order.

### Part 692 — validate permission autocomplete catalogs consistently

The shared slash-command permission autocomplete helper now rejects malformed catalogs, filters values that exceed Discord's 100-character choice limit, and preserves stable ranking. Prefix and slash catalog commands continue to share the canonical catalog and pagination formatter.

### Part 693 — clarify permission-command compatibility scope

The release notes now distinguish Discord slash-command autocomplete from prefix parsing: only slash `/role permission` exposes autocomplete, while both command surfaces share the permission catalog and pagination formatter.

### Part 694 — synchronize README release history with the roadmap

The README now records Parts 691–693 instead of advancing only its status marker. The release-documentation regression test also verifies that the latest roadmap part has a corresponding README entry.


### Part 695 — make dashboard rate-limit bucket eviction window-aware

Fix a rate-limit capacity-cleanup edge case: the limiter previously evaluated every existing bucket with the incoming request's window, so a short-window request could evict a still-active bucket belonging to a longer-window route. Track each key's longest configured window and use that value during capacity cleanup, removing its metadata together with expired buckets. Add regression coverage for mixed windows and metadata cleanup. No endpoint policy, authentication, session, RBAC, audit, database schema or migration behavior changes.


### Part 696 — synchronize default-branch AI review quota handling

The owner-triggered /ai-review workflow runs from the repository's default branch, which had lagged behind the maintained development branch and still failed on exhausted free-model daily quota. Restore the explicit openrouter_free_tier_daily skip behavior on the default branch, keep unrelated HTTP errors failing, and document the workflow-source distinction. Extend the development CI contract to verify the quota branch is inside the HTTP 429 handler, exits before generic failures, and explicitly states that no paid credits were used. The default-branch workflow validation passed, and a live owner-triggered run confirmed the exhausted free quota is reported as skipped with a successful workflow exit. No application runtime or paid usage changes.


### Part 697 — remove invalid escapes from AI quota status formatting

Fix the default-branch AI review workflow's quota-status message, which used unnecessary backslashes before Markdown backticks. Python emitted SyntaxWarning and retained the slashes in the comment text. Remove the invalid escapes, add an explicit validation guard, and compile embedded review scripts with SyntaxWarning treated as an error. Synchronize the same guard and strict compilation in the maintained development workflow and CI. No model selection, quota policy, paid usage, application runtime, Dashboard/API, database or Railway configuration changes.


### Part 698 — require latest release checklist completion

Strengthen the release-documentation regression test so the newest numbered roadmap part cannot be treated as implemented while its own release checklist still contains unchecked tasks. Close the remaining Part 697 verification item after confirming default-branch workflow validation and the full development CI matrix passed. This prevents the README/roadmap status from advancing ahead of final verification. No runtime, Dashboard/API, RBAC, audit, database or deployment behavior changes.



### Part 699 — bound Dashboard guild rate-limit session state

Prune stale per-session guild cache and expired Discord cooldown entries on every
Dashboard guild-list lookup, including error paths. Bound rate-limit metadata
to 1,000 entries by dropping the soonest-expiring cooldowns first when capacity
is exceeded, while preserving active locks and removing orphaned unlocked
locks. Regression tests cover expiry, lock safety and capacity. No Dashboard
frontend, command, RBAC, audit, database schema or migration changes.


### Part 700 — preserve Dashboard guild locks with queued waiters

A follow-up concurrency audit found that an asyncio lock can be temporarily
unlocked after release() wakes a queued waiter but before that waiter resumes.
The Part 699 cleanup checked only lock.locked(), so it could remove that lock
from the registry and allow a second lock to be created for the same session.
Retain lock objects while their waiter queue is non-empty and add a regression
test for the wake-up scheduling window. No command, RBAC, audit, frontend,
schema or migration behavior changes.



### Part 701 — preserve synced child-channel overwrites during full lockdown

Process regular channels before category channels in both prefix lockdown and
Dashboard/scheduled lockdown execution. Discord propagates category permission
overwrites to synchronized children; locking a category first could cause a
child's recovery snapshot to capture the temporary lockdown overwrite instead
of its original permissions. Add a shared ordering helper and regression test.
No database migration or schema change.

### Part 702 — serialize quarantine disable with configuration updates

Quarantine configuration and disable operations now acquire the same
guild-scoped PostgreSQL transaction advisory lock before reading or changing
settings. This prevents a disable operation from racing first-time setup or
overlapping configuration updates. A regression test verifies the lock is
acquired before the settings read. No command syntax, RBAC policy, audit
semantics, schema or migration changes.

### Part 703 — serialize persisted role assignment mutations

Persisted-role add and remove operations now acquire the same PostgreSQL
transaction-scoped advisory lock for a guild/member/role tuple before accessing
the row. The lock and mutation share the SQLAlchemy AsyncSession transaction,
which remains open until the mutation and its audit write commit. Regression
coverage verifies the deterministic lock key and lock-before-query ordering.
Python 3.11/3.12/3.13, PostgreSQL integration, Dashboard tests/build,
security-quality and container CI passed. Railway Bot, API and Dashboard
deployments succeeded; the bot logged in, the API started, Dashboard Nginx
workers started, and PostgreSQL remained healthy. No command syntax, RBAC
policy, audit semantics, schema or migration changes.

### Part 704 — Backblaze B2 version-aware PostgreSQL backup retention

Backblaze B2 buckets are always versioned, so the previous versioning guard
prevented every backup upload. The worker now accounts for all object versions,
includes noncurrent data in the storage cap, and prunes old backups by exact
VersionId only after the replacement upload is fully verified. Python 3.11,
3.12 and 3.13 tests, PostgreSQL integration, Dashboard build/tests,
security-quality checks and container builds passed. Production Bot, API and
Dashboard deployments succeeded, and the first encrypted B2 backup was
uploaded and verified by downloading it and matching its complete SHA-256.




### Part 705 — audit Railway Agent coordination and production state

Audit the shared ChatGPT/Railway Agent handoff and production state after Part 704. Confirm `main` is the Railway source branch, CI run #3049 passed, Bot/API/Dashboard/PostgreSQL were online with successful deployments and no pending work or recent failures, and the Railway trial bill/projected bill were $0 with $3.95 credits and $0 Agent/VM usage. The exposed MCP tools could inspect models and historical tasks but could not launch a new Cloud Agent, so issue #172 remained open. Documentation-only; no application, database, configuration or deployment changes.

### Part 706 — Railway Cloud Agent dispatch support clarification

Railway support confirmed that its hosted MCP server exposes `run-cloud-agent-task`,
the only operation that starts a new Cloud Agent, but the operation is missing
from this ChatGPT session. Task creation is billable; Railway CLI and public API
dispatch alternatives are billable too. The alternatives were not used, credits
were preserved, and GitHub issue #172 remains open until direct dispatch and a
real shared-instructions adherence test can be verified. This is a coordination
and documentation-only change; no bot, API, Dashboard, database or command
runtime behavior changed.

### Part 707 — preserve security alert cooldowns during event-window eviction

A bounded anti-raid/anti-nuke event-window eviction previously also removed the
same key's independent alert cooldown. Under key pressure, that could allow a
duplicate security alert before its cooldown expired. Event-window eviction
now leaves cooldown state intact; both maps retain their own capacity bounds.
Regression coverage updates the previous eviction contract and tests cooldown
suppression, exact expiry, independent bounds, clear behavior and validation.
No command, help, RBAC, audit semantics, Dashboard/API contract, database
schema, migration or worker lifecycle behavior changes.


### Part 708 — improve security audit actor attribution during action bursts

Discord structure-event attribution now scans up to 20 recent audit-log entries instead of only six, while retaining the strict 15-second recency check and existing permission/error handling. This prevents unrelated bursts of channel or role actions from pushing the matching actor entry outside the lookup window. Regression tests cover a matching entry beyond the former six-entry cap and reject stale matches. No command, help, RBAC, audit schema, database, API, Dashboard contract or lifecycle behavior changed. CI passed all seven jobs; production Bot, API, Dashboard and PostgreSQL deployments reached SUCCESS, and the Bot logged in and connected to both guilds.


### Part 709 — prevent replay of approved massban jobs after uncertain delivery

Approved Dashboard massban execution is an external Discord side effect. Register `massban_execute` in the scheduler's external-effect job set so the worker persists its delivery-start marker before banning and moves an expired started lease to `delivery_unknown` rather than automatically replaying the batch. Extend the existing lease-expiry regression matrix to cover this handler. PR #190 and post-merge CI passed all seven jobs; Bot, API and Dashboard deployments reached SUCCESS. No command surface, prefix/slash parity, RBAC policy, approval workflow, audit schema, database migration, API/Dashboard contract, or service lifecycle changes.


### Part 710 — quarantine uncertain approved massban execution outcomes

A follow-up audit found that approved massban execution could throw after a target's ban had been accepted but before its per-target result was durably saved. The worker previously treated some such failures as ordinary terminal errors rather than ambiguous external delivery. Introduce `MassbanExecutionOutcomeUnknown` for post-claim execution/result-persistence failures, preserve it through the worker, and route it to `delivery_unknown`. Keep ordinary approval/preflight failures mapped to terminal `SchedulerError`. Add bidirectional registry parity and failure-state regression coverage. The two-person approval flow, RBAC, audit schema, database schema/migrations, commands, and API/Dashboard contracts remain unchanged.

### Part 711 — preserve Dashboard audit-filter focus during requests

Audit Apply/Clear/Refresh controls remain keyboard-focusable while requests are in flight, exposing `aria-disabled` and a matching visual busy state instead of disabling the focused button and dropping focus to the document body. Their handlers guard against overlapping requests, and regression coverage proves repeated activation does not issue duplicate fetches. No API, RBAC, audit data, database, or service lifecycle changes.


### Part 712 — redact credentials embedded in scheduled-job diagnostic URLs

Scheduled-job failure diagnostics now redact URI userinfo before persisting errors, preventing database/Redis/HTTP connection-string usernames and percent-encoded passwords from appearing in stored job diagnostics. Scheme, host, port and path remain available for troubleshooting. Regression coverage verifies PostgreSQL and Redis URL credentials alongside existing token/secret redaction. No command, RBAC, audit contract, schema/migration, API/Dashboard contract or lifecycle changes.

### Part 713 — preserve Dashboard server selection during refresh

Prevent a delayed server-list refresh from switching the dashboard back to a previously selected guild after the user has already selected another server. The refresh now checks the latest selection generation, retains current access revocation handling, and has a deferred-response regression test. PR #196 merged as `ed6aae381d15348af6a9b8e4cf698ea971c2c4e4`; merged-main CI run #52313943118 passed. The fix is included in the current `main` production release. Railway production health currently reports Bot, API, Dashboard and PostgreSQL online (4/4 services, one running replica each, zero warnings/criticals and zero recent failures).

### Part 714 — use the supported discord.py message deletion API

Fix five AutoMod, honeypot, sticky and starboard deletion paths that passed unsupported `reason=` to `discord.Message.delete()`; also await the starboard source-message fetch before deleting its projection. Add strict-signature regression tests while preserving incident/audit outcomes and honeypot fail-closed behavior. PR #199 merged as `772bed5222a88ca29226555f6736c7fe8b577c56`; CI #52316541906 passed all 7 jobs and review found no actionable issues. Production Bot/API/Dashboard deployments succeeded, with Bot connected to 2 guilds, scheduler and encrypted backup active, API healthcheck successful, and Dashboard `/health/ready` returning HTTP 200. No command, RBAC, schema, API/Dashboard contract or lifecycle changes.

### Part 715 — restore actual line breaks in prefix command responses

Fix three prefix command responses that displayed literal `\\n` text instead of line breaks: private moderation case notes, structure-recovery warnings, and pending schedule requests. Add an AST regression guard; slash-command counterparts already render proper newlines. No permission, audit, database, API/Dashboard or lifecycle changes.

### Part 716 — synchronize Part 713 release documentation

Reconcile the Part 713 Dashboard server-selection race closeout across the README, implementation roadmap, release checklist, shared agent memory and coordination log. PR #196 merged as `ed6aae381d15348af6a9b8e4cf698ea971c2c4e4`; merged-main CI #52313943118 passed, and the current Railway production environment reports all four services online with no warnings or recent failures. Documentation-only; no application code, database data, configuration or service resources changed.


### Part 717 — fail closed when security alert cooldown capacity is exhausted

Preserve every active anti-raid, anti-nuke and honeypot alert cooldown when the bounded tracker reaches capacity. Reclaim expired cooldowns first; if all slots remain active, suppress admission of a new alert instead of evicting an active cooldown and permitting duplicate notifications before expiry. Event-window LRU eviction remains independent. All three bot call sites already treat a suppressed alert as a no-send result (the honeypot still deletes/blocklists the offending message). Regression tests cover active-cooldown preservation, fail-closed capacity and expired-slot reclamation.


### Part 718 — restore omitted release-history entry

Restore the verified Part 705 shared-agent capability and production-state audit to the README, implementation roadmap and release checklist. The original documentation PR #181 merged as `f86613fb56aaaee29b8387af23c0cbfdcc09b4b4`; its details already existed in shared agent memory/coordination but were missing from the release-history sequence. Documentation-only; no runtime or production configuration changes.


### Part 719 — repair the slash quarantine-disable service contract

The `/quarantine disable` slash adapter passed raw guild/member IDs to `QuarantineService.disable()`, whose contract requires the `discord.Guild` and `discord.Member` objects. This could raise before RBAC/configuration logic ran. Pass `guild, actor`, matching the working prefix adapter, and add a regression guard. Existing `automod.manage` authorization, audit event, transaction lock, persistence behavior and user-facing semantics remain unchanged.


### Part 720 — align slash quarantine-disable error handling with prefix

The `/quarantine disable` slash adapter now translates `QuarantineError` into the same actionable `Action denied: ...` response as the prefix command, delivered ephemerally. Missing `automod.manage` permission or an unconfigured screening state no longer escapes as a generic interaction failure. Success text and service-side authorization, audit, transaction locking and persistence are unchanged.


### Part 720 closeout — slash quarantine-disable error feedback parity

The `/quarantine disable` slash adapter now catches `QuarantineError` and returns the same actionable `Action denied: ...` feedback as the prefix command, ephemerally. This prevents missing `automod.manage` permission or an unconfigured screening state from becoming a generic interaction failure. Existing success text and service-side authorization, audit, guild-scoped transaction lock and persistence remain unchanged.


### Part 721 — repair slash security allowlist removal actor attribution

The `/security allow remove` slash adapter now passes the invoking actor ID to `SecurityService.remove_allowlist()`, matching the prefix command and service signature. This prevents a missing-argument `TypeError` and preserves actor validation, guild-scoped serialization and audit attribution. No permission policy, database schema, API/Dashboard contract or lifecycle behavior changed.


### Part 722 — quarantine ambiguous slash structure-recovery outcomes

The slash structure-recovery confirmation now uses the same conservative Discord/transport ambiguity classifier as the prefix command. Ambiguous outcomes keep the snapshot in the recovering/quarantined state and tell operators not to retry; only definite Discord rejections return it to available. This prevents duplicate server resources when Discord may have completed creation but its response was lost. Existing reconciler/state-machine behavior is preserved.


### Part 723 — preserve actor attribution in slash role lifecycle removals

The slash autorole-disable and reaction-role-remove adapters now pass the invoking actor ID to their service methods, matching the prefix commands. This keeps audit events attributed to the moderator instead of recording a null actor. Existing `roles.manage` RBAC, guild-scoped serialization, command results, database schema, API/Dashboard contracts and lifecycle behavior remain unchanged.


### Part 724 — align slash ticket creation cleanup and audit with prefix

The slash ticket-open adapter now defers the interaction, handles duplicate-open database races separately, deletes only the channel created by the failed invocation when persistence/message delivery fails, records a cleanup-failure audit event if Discord refuses cleanup, and emits the same ticket-opened audit event as the prefix command. This prevents orphaned private channels and restores actor-attributed workflow audit parity. Existing permission overwrites and ticket ownership rules remain unchanged.


### Part 725 — make slash ticket closure transcript-safe

The slash ticket-close adapter now matches the prefix safety contract: it captures message text, attachments and embeds; archives a transcript file with an idempotency marker before closing the database ticket; leaves the ticket/channel intact if the archive destination is missing or archival fails; records actor-attributed ticket_closed audit; and only deletes the channel after successful archive and DB closure. Failed channel deletion is reported with its ID for manual cleanup.


### Part 726 — complete shared ticket transcript and deletion-failure audit parity

Finish the earlier ticket-transcript parity work by using one shared formatter in both prefix and slash ticket-close commands. The formatter preserves complete escaped message content, attachment metadata/URLs and embed payloads without truncation. Slash channel deletion failures now emit the same actor-attributed `ticket_channel_delete_failed` audit event as prefix. Part 725's archive-before-close, idempotency and archive-failure protection remain intact.


### Part 727 — reconcile shared agent memory and release state

Reconcile the shared agent memory, release counters and Railway coordination records after Parts 720–726. The repository now records the actual production source branch, disabled Railway PR-review automation, and repeated Claude Sonnet 5.6 Cloud Agent task failures with HTTP 402 `Agent usage limit reached`; issue #172 remains open until a real agent successfully reads and follows the shared-memory handoff. PR #230 merged; PR and post-merge CI passed all seven jobs, Gemini review found no actionable findings, and Railway Bot/API/Dashboard/PostgreSQL deployments succeeded with 4/4 services online and zero warnings or recent failures.

### Part 728 — isolate invite-fetch failures from member lifecycle

Move invite snapshot fetches inside the existing best-effort exception boundaries for member attribution and guild snapshot synchronization. Unexpected invite-fetch errors no longer escape these helpers or interrupt the remainder of member-join processing. Added regression coverage for both helpers. PR #233 merged as `b92c9fc1df5cffdddfd1151d650972daaffbd652`; PR and post-merge CI passed all seven jobs; Gemini and Nemotron reviews completed without actionable findings. Bot/API/Dashboard/PostgreSQL deployments succeeded and production health verified 4/4 online.
### Part 729 — keep all new-member role assignment paths behind quarantine safety

The member-join lifecycle now gates snapshot restoration, autorole and staff-managed persisted-role restoration on a successful quarantine screening result. The autorole path acquires the same member-scoped quarantine lock as persistent-role restoration and holds it through the Discord role edit, preventing autorole from racing quarantine assignment. Regression coverage verifies quarantined autorole denial, lock lifetime and member-join gating. Prefix/slash commands, help, RBAC, audit semantics, API/Dashboard contracts and database schema are unchanged.

PR #236 merged as `b96977181ea6c735ecb64bfd6ed4ee1e35179bb7`. PR CI #52521772184 and post-merge CI #52522183870 passed all seven jobs; Python 3.11/3.12/3.13 each passed 1,517 tests with 39 PostgreSQL-only tests skipped in the non-PostgreSQL suite. Gemini 3.5 Flash-Lite and Nemotron 3.5 Lightning reviews found no blocking or actionable remediation.

Production: Bot `22b746ce-6344-4b8c-97be-e83cba2719f9`, API `9edd747a-52cb-497b-a646-6f46eb5b69b0`, Dashboard `a901529f-9997-4512-a1fd-6be9697b1f4e`, PostgreSQL unchanged `6127b4c1-fd8f-4807-91e6-023b75f6f1e8`; all SUCCESS, 4/4 online, one replica each, zero warnings/criticals/recent failures and no pending work. Runtime confirmed bot database connection, Discord login, 2 guilds, scheduler startup and encrypted backup upload; API healthcheck succeeded and Dashboard `/health/ready` returned HTTP 200. No traceback or application ERROR messages were found in the new Bot/API/Dashboard deployments.


### Part 730 — fail closed when enabled quarantine cannot be enforced

When an enabled account-age quarantine policy matches an underage member but its configured role is missing, Calypsa lacks Manage Roles, or role hierarchy prevents assignment, the service preserves the `quarantine_failed` audit event and raises a screening error. The member-join fail-closed gate then suppresses snapshot restoration, autorole and staff-managed persisted-role restoration. Existing definite Discord rejection and ambiguous-outcome handling is unchanged.


### Part 731 — block role grants after definite quarantine assignment rejection

When Discord definitively rejects an enabled quarantine policy's role assignment, Calypsa preserves the durable `failed` record and `quarantine_failed` audit event, then raises a screening error. The existing member-join fail-closed boundary skips snapshot restoration, autorole and staff-managed persisted-role restoration. Ambiguous Discord outcomes remain `unknown`; successful enforcement remains `active`. A later distinct join can retry enforcement while the policy remains enabled; no automatic replay of the rejected Discord action is introduced.


### Part 732 — preserve temporary-role expiry across grants and ambiguous Discord outcomes

Temporary-role grants now serialize with expiry processing using a shared PostgreSQL transaction advisory lock keyed by guild/member/role. The Dashboard scheduled worker persists the expiry before calling Discord. Prefix, slash and Dashboard paths retain expiry tracking when Discord returns an ambiguous timeout/5xx/no-status result; a definite rejection restores a previous successful timer on extension, or removes only the newly-created timer. Failed grants write a distinct `temporary_role_grant_failed` audit event. The Dashboard worker also rechecks `roles.manage` at execution and rejects bot/server-owner targets.

PR #247 merged as `211be84bfa1e649c110f21943b6243adcdaa5a15`; PostgreSQL concurrency regression follow-up PR #248 merged as `c17046a073f5c0dc62ad2b7ed6a1c25b8ae7c216`. PR CI #52540631759 and #52541477027 passed all seven jobs; Gemini/Nemotron reviews #52540631761 and #52541477031 succeeded without actionable findings. Python 3.11/3.12/3.13 each passed 1,537 tests with 40 PostgreSQL-only cases skipped in the unit matrix. The dedicated PostgreSQL integration run exercised `test_temporary_role_grant_and_expiry_share_advisory_lock_across_sessions` successfully. Post-merge CI #52541132315 and #52542248568 passed all seven jobs.

### Part 733 — protect pre-existing permanent roles from temporary expiry

Prefix, slash and Dashboard temporary-role grants now reject a member who already has the selected role but has no tracked temporary-role expiry. This prevents the expiry worker from stripping a permanent role that existed before the temporary grant. Extending a role with an existing tracked temporary timer remains supported; new assignments remain unchanged. The slash command returns an actionable ephemeral response rather than bubbling a domain error.

PR #250 merged as `9deeb61e1d668934cd00ae8e394d6e8f7e20ede6`. PR CI #52542442179 and post-merge CI #52542876868 passed all seven jobs; Gemini and Nemotron review #52542442159 succeeded. Python 3.11/3.12/3.13 each passed 1,543 tests with 40 PostgreSQL-only cases skipped in the unit matrix; PostgreSQL restore integration, Dashboard build, security-quality and container builds passed.

Production after Part 733: Bot `cbfbd09f-bcb7-466b-bdd1-48cc09f3ade5`, API `7b49464b-22c9-43a9-833c-326cd62e5ec8`, Dashboard `8d1dccbe-2a45-46ff-a327-6537ae2f0ac0`, PostgreSQL unchanged `6127b4c1-fd8f-4807-91e6-023b75f6f1e8`. All four services reached SUCCESS and 4/4 replicas online with zero warnings, criticals, recent failures or pending work. API readiness verifier returned HTTP 200 with database connected; Dashboard public readiness verifier returned HTTP 200 with database connected. Bot logs confirmed database connection, Discord login as Calypsa#3430, 2 guilds, scheduler startup and encrypted backup upload; no ERROR, Traceback or Exception messages were found. No schema/migration or Dashboard API contract changes. No data, backups, branches, services or existing records were deleted.


### Part 734 — concurrency-safe temporary-role expiry deletion

Temporary-role expiry cleanup now acquires the same PostgreSQL advisory lock as grant/extension operations, re-reads the timer under a row lock, and deletes only the exact expiry version it observed. Stale-version returns and unexpected query/commit failures roll back the transaction so the advisory lock is released; cancellation also rolls back while propagating normally. Regression coverage includes stale timer preservation, real cross-session PostgreSQL contention, lock release on stale returns, and rollback on query failure/cancellation.

PRs #253 and #254 merged as `a063a838895d6918833fb7ed5f397d5fa3ce0aba` and `ecb0f816dcb641223d0467c5bf23cf98e6ed051e`. PR CI #52547590117 and #52549049739 plus post-merge CI #52548067139 and #52549511629 passed all seven jobs. Python 3.11/3.12/3.13 each passed 1,546 tests with 41 PostgreSQL-only tests skipped in the unit matrix; the dedicated PostgreSQL integration run passed six role-lifecycle concurrency tests.

Production after Part 734: Bot `ccbb31eb-9b5d-437c-8165-830129bef4c9`, API `14b58d83-3ab5-4342-a53d-ddd602c4509d`, Dashboard `61752030-ab5f-4847-8685-bd35b898fd30`, PostgreSQL unchanged `6127b4c1-fd8f-4807-91e6-023b75f6f1e8`. All four services are online with one replica each, zero warnings/criticals/recent failures and no pending work. API readiness returned HTTP 200 with database connected; Dashboard public readiness returned HTTP 200 with database connected; the Bot expiry-worker verifier found zero matching cleanup failures over 60 seconds. No schema/migration, command, RBAC, audit event, API or Dashboard contract changes. No data, backups, branches, services or existing records were deleted.


### Part 735 — temporary-role failed-grant rollback lock cleanup

- `cancel_temporary_role_grant()` now ends its transaction when the expected expiry version is stale and rolls back/re-raises on query, mutation, audit, commit failures or task cancellation, releasing transaction-scoped advisory locks when an `AsyncSession` is reused.
- Regression tests cover stale-version, database failure and cancellation paths. No schema, migration, command syntax, RBAC key or Dashboard API contract changes.


Part 735 closeout: PR #258 merged as `dbee5d4d86e232344dbaee2735276c061f4971c1`. Follow-up documentation PR #259 merged as `c6cfb1b1905be8a9016161555b9efc03c6b34b08` after the post-merge release-documentation guard caught the missing numbered roadmap heading; PR CI #52556969303 and post-merge CI #52557465796 passed all seven jobs. The final PR CI run #52554724317 passed all 7 jobs; Python 3.11/3.12/3.13 each passed 1,549 tests with 42 skipped, and PostgreSQL integration passed. Gemini and Nemotron reviews completed successfully; Nemotron's requested clarity and stale-lock integration coverage were addressed. Railway production deployments: Bot `5ca37cd3-7c9c-465c-a133-e4beb768806b`, API `47cbed6a-4ea1-4110-9466-55897157608b`, Dashboard `e64eea6a-fc81-4981-98c7-a54db0cc9a6f`, PostgreSQL unchanged `6127b4c1-fd8f-4807-91e6-023b75f6f1e8`; all SUCCESS, 4/4 online, zero warnings/criticals/recent failures and no pending work. API readiness returned HTTP 200 with database connected; public Dashboard readiness returned HTTP 200 with database connected; Bot verifier found zero ERROR/Traceback matches over 60 seconds. No schema/migration, command, RBAC, audit or Dashboard API contract changes. No data, backups, branches, services or database records deleted.


### Part 736 — audit cancelled structure recovery as an unknown outcome

When a scheduled structure-recovery task is cancelled during Discord resource recreation, Calypsa now writes the same `structure_recovery_outcome_unknown` audit event used for ambiguous Discord responses. The original snapshot remains in `recovering` for manual reconciliation, preventing an unsafe duplicate restore, and `asyncio.CancelledError` is re-raised so worker shutdown semantics are preserved.

PR #262 merged as `be16ce386d28192e157e67385e6c987211b92f29`. PR CI #52560013055 passed all seven jobs; Python 3.11/3.12/3.13 each passed 1,550 tests with 42 skipped. PostgreSQL restore integration, Dashboard build, security-quality and container builds passed. Gemini and Nemotron reviews found no actionable findings. Post-merge CI #52560398485 passed all seven jobs. Railway Bot `ed493a9b-b6a0-4002-8870-4b9ffb8e00ab`, API `ec7e9bb2-c7eb-4f28-b7c9-d1ab8f2ab684`, Dashboard `2d5aad3e-292d-449a-b1f2-deb8ca31388c`, PostgreSQL unchanged `6127b4c1-fd8f-4807-91e6-023b75f6f1e8`: all SUCCESS; 4/4 online, zero warnings/criticals/recent failures. API readiness HTTP 200 with DB connected; Dashboard readiness HTTP 200; Bot logged in, connected to 2 guilds, started scheduled worker, uploaded encrypted PostgreSQL backup, and passed a 60-second zero-ERROR/Traceback verifier. One superseded Bot deployment remained in Railway's automatic REMOVING cleanup; no manual deletion.


### Part 737 — reconcile roadmap summaries with shipped features

Corrected stale Phase 10/11 overview text that incorrectly described implemented giveaway, core private-ticket, warning-escalation, private-case-note and AutoMod-action workflows as future work. Interactive ticket panels are implemented in Part 745; richer poll closing was implemented in Part 739; report resolution was implemented in Part 738. Additional member-control workflows remain planned. PR #265 merged as a944478320c444724dc27aee1296d9e8e77b3b84; PR CI #52668761984 and post-merge CI #52669073730 passed 7/7 jobs. Python 3.11/3.12/3.13 each passed 1,551 tests / 42 skipped; PostgreSQL restore integration, Dashboard build, security-quality and container builds passed. Gemini and Nemotron reviews found no actionable findings. Railway Bot 6ade0339-2e65-45cb-9f57-1cf90577ad92, API 7b6e7161-ecd7-4fe7-9827-d60d0c4a00be, Dashboard f443d0ac-2984-40ec-8a50-bd960fad32f4 and PostgreSQL 6127b4c1-fd8f-4807-91e6-023b75f6f1e8 all reached SUCCESS; 4/4 services online, zero warnings/criticals/recent failures and no pending work. Dashboard browser verifier confirmed SERVER MANAGEMENT and Connect your Discord account; API readiness returned HTTP 200 with database connected; Bot verifier confirmed connection to two guilds and zero ERROR/Traceback matches over 60 seconds. Documentation/test-only; no runtime, schema or API contract change.


### Part 738 — audited community report resolution

Staff can resolve a member report with `;report-resolve <report_id>` or `/report-resolve`. The shared service locks the guild-scoped report row, records the resolving staff member and timestamp once, and writes actor/target/channel/resource-attributed audit events without copying the private report reason into audit details. Report creation and resolution transactions explicitly roll back on failure; generated IDs are verified after flush. PostgreSQL concurrency tests prove only one resolver/audit event wins. Prefix and slash commands use the existing `community.manage` permission, appear in Community help, defer slash responses before RBAC/database access, and preserve all embeds when refreshing the staff message. If initial persistence fails after a message was posted, the message is marked Not recorded when possible; if persistence succeeds but footer refresh fails, the command reports the saved report ID and the refresh failure. PR #268 merged as `2f1060e7b7b0fd9beb03d375835365e6d0991f50`. PR CI #52673724360 and post-merge CI #52674113182 passed 7/7 jobs; Python 3.11/3.12/3.13 each passed 1,562 tests / 43 skipped. PostgreSQL migration/restore and concurrent report-resolution integration passed; Dashboard build, security-quality and container builds passed. Gemini and Nemotron reviews found no actionable findings. Railway Bot `b9e6e721-a5fd-4664-934e-c3af184369a5`, API `91afb561-2e5c-4563-9a9a-b4a176d32078`, Dashboard `f6d5af7b-e354-46fd-a574-12d49d3d07b7`, PostgreSQL unchanged `6127b4c1-fd8f-4807-91e6-023b75f6f1e8` all SUCCESS at the merged main commit. Alembic logged upgrade `0069_member_role_snapshots -> 0070_community_report_resolution`. All 4 services online, one replica each, zero warnings/criticals/recent failures, no pending work. Dashboard homepage verifier passed; API readiness HTTP 200 with database connected; Bot connected to 2 guilds; Bot/API/Dashboard each recorded zero `ERROR|Traceback` matches over 60 seconds. No Dashboard API contract change.

### Part 739 — freeze and audit community poll closure

Staff can close a reaction poll with ;poll-close <poll_id> or /poll-close using the existing community.poll permission. Closure stores the resolver, timestamp and frozen vote totals through additive Alembic 0071 and emits one community_poll_closed audit event; poll creation now emits metadata-only community_poll_created. Repeated closure is idempotent, and poll-results uses the frozen totals after closure. Calypsa best-effort updates the poll embed and clears reactions after the durable transaction and discloses Discord refresh failures without losing the saved outcome. PR #270 merged as f476821a24835fb0a9ec3c8f936c77c611d6514f; Python 3.11/3.12/3.13 each passed 1,566 tests / 44 skipped, PostgreSQL migration/restore and concurrent closure integration passed, and Gemini/Nemotron reviews found no actionable findings. Railway Bot fc32e141-efd1-4e50-8d75-036ba7ce580b, API 7447802d-137a-4130-88fa-f897ef9faf51, Dashboard 80b7a022-cc07-4e61-acc2-8410c001edd4, PostgreSQL unchanged 6127b4c1-fd8f-4807-91e6-023b75f6f1e8 all reached SUCCESS; Alembic 0071 upgraded; API readiness and Dashboard homepage verifiers passed and Bot connected to two guilds. No data, polls, reactions, messages, reports, audit records, backups, branches, services or existing database rows were deleted.


### Part 740 — cancellation-safe community poll persistence

Community poll creation and closure now roll back their complete SQLAlchemy transaction when cancellation interrupts flush, row locking, audit insertion or commit. The create-poll regression test simulates cancellation after the INSERT has been flushed to the database but before flush returns, then proves the poll and creation audit both roll back. The close-poll test proves frozen results and the closure audit roll back together, and every cancellation/no-op path leaves the reusable session transaction closed. PR #274 merged as 9b2ba9ac6ba1e1ef5d34a34e322e45d8bf74f65a. CI #52763385415 passed 7/7 jobs; Python 3.11/3.12/3.13 each passed 1,568 tests / 44 skipped, PostgreSQL restore integration, Dashboard build, security-quality and container builds all passed. Gemini review found no actionable findings. Railway Bot 64dabf74-6fd5-48b6-9a27-d8200737f2ad, API 41bddc87-c55b-4174-b6bb-2916206eab41, Dashboard 387ce963-05dc-49f2-b496-a91b3313e719 all reached SUCCESS on the merged commit; PostgreSQL unchanged 6127b4c1-fd8f-4807-91e6-023b75f6f1e8. API readiness returned HTTP 200 with database connected; Dashboard browser verifier saw SERVER MANAGEMENT; Bot log confirmed Connected to 2 guild(s) and recorded zero traceback/unhandled-exception matches over 60 seconds. No schema, command, RBAC, audit contract, API or Dashboard contract change; no data or resources deleted.



### Part 741 — resilient poll command interaction and failure feedback

The poll-close prefix and slash commands now report uncertain persistence outcomes accurately and direct staff to check frozen results before retrying, without swallowing task cancellation. Slash poll-results acknowledges the interaction before database and Discord network operations and uses followup responses consistently. PR #277 merged as 87e80057648a1bed9ad193b4248c69f881f18e6e. CI #52766136559 passed 7/7 jobs; Python 3.11/3.12/3.13 each passed 1,570 tests / 44 skipped, PostgreSQL restore integration, Dashboard build, security-quality and container builds all passed. Gemini and Nemotron reviews found no actionable findings. Railway Bot e28eddf3-45ab-46ca-b8d2-d2b93b10877c, API b394be3d-10b7-4ac8-9ce1-eca5bcf82f70, Dashboard 3708f715-aaf8-49c1-a8a7-7cf82d82cd30 all reached SUCCESS; PostgreSQL unchanged 6127b4c1-fd8f-4807-91e6-023b75f6f1e8. API readiness returned HTTP 200 with database connected; Dashboard browser verifier saw SERVER MANAGEMENT; Bot verifier recorded zero Traceback/Unhandled exception matches over 60 seconds and logs confirmed Connected to 2 guild(s). No schema, migration, audit contract, API or Dashboard contract change; no data or resources deleted.


### Part 742 — compensate unconfirmed poll creation messages

Poll creation now defers slash interactions before database or Discord work. Prefix and slash creation mark a posted message as having an unknown creation status and clear its reactions when persistence cannot be confirmed; successful persistence updates the message footer with its durable poll ID. Cancellation is re-raised after shielded best-effort compensation. PR #279 merged as 5c1844db4bb83cbca8c7fc87561822c721d33018. CI #52768835122 passed 7/7 jobs; Python 3.11/3.12/3.13 each passed 1,575 tests / 44 skipped, PostgreSQL restore integration, Dashboard build, security-quality and container builds all passed. Gemini review found no actionable findings. Nemotron's previous review findings were triaged: nested cleanup cancellation is logged while original cancellation propagates; original exception tracebacks remain available in logs via log.exception; reaction cleanup intentionally precedes footer editing to prevent vote accumulation if the edit fails, and this behavior has regression coverage. Latest Nemotron re-review was skipped because the shared OpenRouter free quota was exhausted; no paid credits were used. Railway Bot 690dec28-7154-45fd-9c63-6a8d08cf1957, API c6e8e706-fd48-4c8c-b81d-0fbb5aa890f5, Dashboard c7a1190c-5c9b-4acd-8762-8f37909b460a all reached SUCCESS; PostgreSQL unchanged 6127b4c1-fd8f-4807-91e6-023b75f6f1e8. API readiness returned HTTP 200 with database connected; Dashboard browser verifier saw SERVER MANAGEMENT; Bot verifier recorded zero Traceback/Unhandled exception matches over 60 seconds and logs confirmed Connected to 2 guild(s). No schema, migration, audit/RBAC, API or Dashboard contract change; no data or resources deleted.



### Part 743 — show frozen poll totals in the original message embed

After a poll is durably closed, both command interfaces update the original embed's option list with the frozen vote totals and resolver attribution. Existing embeds and fields are preserved, and Discord message refresh remains best-effort after the database commit. PR #282 merged as 3579f12d9a22d406d5587d2f4425a6f44123b893. CI #52771272610 passed 7/7; Python 3.11/3.12/3.13 each passed 1,578 tests / 44 skipped, PostgreSQL restore integration, Dashboard build, security-quality and container builds passed. Gemini review found no actionable findings; Nemotron review was unavailable because the shared free-tier quota was exhausted, with no paid credits used. Railway Bot 37d99992-25fa-4450-b459-01f377683ffe, API 70315722-2227-4cad-a271-475ccdafcfb7, Dashboard 6725fea8-4dbc-4329-abe6-74f4cdabfdc7 all reached SUCCESS; PostgreSQL unchanged 6127b4c1-fd8f-4807-91e6-023b75f6f1e8. API readiness returned HTTP 200 with database connected; Dashboard browser verifier saw SERVER MANAGEMENT; Bot verifier recorded zero Traceback/Unhandled exception matches over 60 seconds and logs confirmed Connected to 2 guild(s). No schema, migration, audit/RBAC, API or Dashboard contract change; no data or resources deleted.



### Part 744 — permission-gated staff ticket queue

Staff can inspect the oldest open tickets in their current server with `;ticket list [limit] [page]` or `/ticket list [limit] [page]`. The shared service filters by guild and open status, orders by creation time with a deterministic ticket-ID tie-break, and caps each response at 25 entries per page (up to page 1,000). Both command surfaces require `community.manage`; the slash command defers before authorization/database work and responds ephemerally. The queue exposes only ticket ID, channel, opener and relative creation time—never transcript content. PR #288 merged as `cc40f93bd0f5119adac0ad50de8cffe79272956c`; PR CI #52779999510 and post-merge CI #52780414763 passed all seven jobs. Gemini review found no actionable findings and the Nemotron review workflow completed successfully. Railway Bot `984d502b-f461-4218-aa7c-b49c83de8e89`, API `51271823-054c-4130-94b4-6d77dc37e5fe`, Dashboard `f50b8aa9-4dbb-4058-840f-93573e137643`, and PostgreSQL `6127b4c1-fd8f-4807-91e6-023b75f6f1e8` all reached SUCCESS. API readiness returned HTTP 200 with database connected; the Dashboard browser verifier saw SERVER MANAGEMENT; the Bot verifier found zero Traceback/Unhandled exception matches over 60 seconds. No schema/migration, audit event, RBAC catalog, Dashboard/API contract or worker lifecycle change; no data or resources deleted.


### Part 745 — persistent interactive ticket panels

Staff can publish a persistent support-ticket button panel with `;ticket panel` or `/ticket panel` after configuring the ticket category and staff role. The panel is bound to its exact guild, channel and message in PostgreSQL, survives bot restarts, and is activated only after its database binding is committed. Members can press the button to create a private channel visible to themselves, configured staff and Calypsa. The existing one-open-ticket-per-member database uniqueness remains the final concurrent-click guard. Panel publication and ticket opening are metadata-audited; transcript content is never exposed by the panel.


### Part 746 — safe ticket-panel deactivation

Staff can retire a published panel with ;ticket panel-disable <panel_id> or /ticket panel-disable <panel_id>. The database is deactivated first, so the button immediately stops creating tickets even if Discord cannot update the original message. When possible, Calypsa edits the retained message to show a disabled button. The panel record and message remain available for audit/history; deactivation is idempotent and guild-scoped.


### Part 747 — staff ticket-panel inventory

Staff can inspect the published panels in the current server with `;ticket panels [limit] [page]` or `/ticket panels [limit] [page]`. The list is newest-first, guild-scoped and capped at 25 entries per page (up to page 1,000). It shows only panel ID, channel, active/inactive state and relative creation time, making it easier to find the ID needed by `ticket panel-disable` without exposing ticket transcripts or member-private content.



### Part 748 — paginated staff ticket inventories

Staff can browse beyond the first 25 records in both the open-ticket queue and published-panel inventory. Use `;ticket list [limit] [page]`, `/ticket list [limit] [page]`, `;ticket panels [limit] [page]` or `/ticket panels [limit] [page]`. Both commands retain a 1–25 page size, default to page 1, accept pages 1–1,000, preserve their existing guild-scoped deterministic ordering, and continue to require `community.manage`. Prefix and slash responses show the selected page; private ticket transcripts remain excluded. Keep the same `limit` while moving between pages to avoid overlaps or skipped entries. Part 749 adds explicit previous/next command hints and indicates when more records exist, using one extra fetched row rather than a separate count query. PR #300 merged as `c380757b758d0de54a8eeec6d88a389acdc81982`; PR CI #52893862919 and post-merge CI #52894148235 passed all 7 jobs. Gemini and Nemotron reviews found no actionable issues. Railway Bot `47e1ba1d-0887-4612-bb63-29aeff80dd6c`, API `e7a0854c-f61c-4dc1-a6e0-75ca6aec80a6`, Dashboard `3685afab-28a3-4384-add1-a911efd06021` and PostgreSQL `6127b4c1-fd8f-4807-91e6-023b75f6f1e8` are SUCCESS; API readiness, Dashboard browser and Bot runtime verifiers all passed.



### Part 749 — ticket inventory continuation guidance

Staff ticket queues and ticket-panel inventories now indicate whether another page exists and show exact previous/next commands for both prefix and slash interfaces. The queries fetch at most one extra row to determine continuation without an additional count query. Existing list-only service APIs remain compatible; guild isolation, ordering, `community.manage`, bounded page sizes and transcript privacy are unchanged. PR #305 merged as `ced82f88de8f612977e315efab806f75badaffab`; PR CI run #52897484450 passed all 7 jobs (Python 3.11/3.12/3.13, PostgreSQL restore integration, Dashboard build, security-quality and container builds). Gemini review found no actionable issues; Nemotron's low-severity edge-case suggestions were triaged and the empty-result next-page guard plus regression assertions were added. Railway Bot `092620a9-1dd4-4e16-b2d0-acc8bba8ca17`, API `6c74bb82-086b-4013-97a2-799ea2829225`, Dashboard `563bfca3-e5d3-4689-9219-33ad2b0b40ba` and unchanged PostgreSQL `6127b4c1-fd8f-4807-91e6-023b75f6f1e8` all reached SUCCESS; all four services are online with zero warnings, criticals or recent failures. API readiness returned HTTP 200 with `database=connected`; Dashboard browser saw `SERVER MANAGEMENT`; Bot 60-second log verifier found zero `Traceback|Unhandled exception` matches. Verifier IDs: API `afad46bb-81e4-46b2-9c79-12f31da5b87f`, Dashboard `5d171311-00a1-4b9b-a7fa-7903ac073a7b`, Bot `541e88d7-cf93-4770-b077-1edd503723d7`. No schema migration or destructive data/resource operation.


### Part 750 — filter staff ticket queues by opener

Staff can optionally filter the paginated open-ticket queue by the member who opened the ticket: `;ticket list [limit] [page] [member]` or `/ticket list limit:<limit> page:<page> member:<member>`. The filter is applied inside the guild-scoped database query before ordering, pagination and continuation detection; previous/next hints preserve the selected member. Omitting the member keeps the existing unfiltered behavior. The existing list-only service API remains backward-compatible, and the command still requires `community.manage`. PR #309 merged as `133a65f69c5ba413ea566c91887688ac930bb057` (implementation commit `7570e4c9ab9b4c7d782cb68762a6c4c35c76aec0`). PR CI #52899538792 passed all 7 jobs across Python 3.11/3.12/3.13, PostgreSQL restore integration, Dashboard build, security-quality and container builds. Gemini and Nemotron review workflows completed with no unresolved actionable findings. Railway Bot `aa2f59a8-0f34-4e80-90b6-d15c188c8049`, API `80a1bbfb-4304-4082-8f76-af588cf2e8a6`, Dashboard `61a302d3-14b8-46df-94e3-c658ece9a357` and unchanged PostgreSQL `6127b4c1-fd8f-4807-91e6-023b75f6f1e8` all reached SUCCESS; all four services are online with zero warnings, criticals or recent failures. API readiness returned HTTP 200 with `database=connected` in 680ms; Dashboard browser saw `SERVER MANAGEMENT`; Bot 60-second log verifier found zero `Traceback|Unhandled exception` matches. Bot runtime logs also confirmed database connection, synchronization of 60 global commands, connection to 2 guilds and scheduled-worker startup. Verifier IDs: API `c4d97015-79cf-428b-92d4-fe9a333418fd`, Dashboard `5331d6cd-abab-41ae-9718-01e9d971ea4b`, Bot `f3dd1737-137b-404d-affb-e821f66d56fb`. The existing partial unique index still permits only one open ticket per opener per guild; the new filter narrows the active queue without changing that invariant. No migration or destructive data/resource operation.

### Part 751 — filter ticket-panel inventory by activation state

Staff can narrow the published ticket-panel inventory to all panels, active panels or inactive panels using `;ticket panels [limit] [page] [status]` or the matching `/ticket panels` status choice. Filtering occurs inside the guild-scoped query before newest-first ordering, pagination and continuation detection. Previous/next hints preserve the selected status; omitting it retains the existing all-panels view. The command remains read-only and requires `community.manage`. PR #314 merged as `db0bb5ac9482e18e7190791adcf1e6ca572db19d` (implementation commit `c32c9b3dcf1873722d3f89af402f578689cb62d9`). PR CI #52902018070 passed all 7 jobs across Python 3.11/3.12/3.13, PostgreSQL restore integration, Dashboard build, security-quality and container builds. Gemini and Nemotron review workflows completed; their low-severity robustness/documentation suggestions were triaged, explicit status validation is enforced at both service and formatter boundaries, and no unresolved actionable findings remain. Railway Bot `a1d9e96b-704e-4ed5-befc-35fed885dcd6`, API `f26c91f9-7865-4a39-b77a-dc9130db9927`, Dashboard `5cabf616-c985-4fe4-84d6-ebfeece2afda` and unchanged PostgreSQL `6127b4c1-fd8f-4807-91e6-023b75f6f1e8` all reached SUCCESS; all four services are online with zero warnings, criticals or recent failures. API readiness returned HTTP 200 with `database=connected` in 862ms; Dashboard browser saw `SERVER MANAGEMENT`; Bot 60-second log verifier found zero `Traceback|Unhandled exception` matches. Bot logs confirmed database connection, synchronization of 60 global commands, connection to 2 guilds, scheduled-worker startup and a successful encrypted PostgreSQL backup. Verifier IDs: Bot `c3af1713-4570-4be6-b8bc-6980a09e670c`, API `b43554ba-7af4-42ee-898f-8bc4570657e4`, Dashboard `1b167280-b0ee-45fa-95f8-d27695c9c647`. The Dashboard feature map explicitly identifies this as a bot-command feature; no Dashboard UI control or API contract was added. No schema migration or destructive data/resource operation.


### Part 752 — paginated staff closed-ticket history

- Add a guild-scoped, newest-closed-first staff history query with bounded 1–25 page size, pages 1–1,000, deterministic closure-time/ID ordering and `limit + 1` continuation detection.
- Add matching `;ticket history [limit] [page] [member]` and `/ticket history` commands gated by `community.manage`; preserve the optional opener filter in navigation.
- Render only ticket ID, channel, opener, closer and closure time; stored transcript text is never included in the inventory response.
- Add tests for guild isolation, closure ordering (including legacy rows without a closure timestamp), pagination, opener filtering, invalid inputs, output privacy and prefix/slash parity. No migration or destructive operation.
- PR #317 merged as `9cb7cee928995983db796266a9d1871c5c00dc88`; PR CI #52906851775 and post-merge CI #52907150985 passed all 7/7 jobs (Python 3.11/3.12/3.13, PostgreSQL restore integration, Dashboard build, security-quality and container builds). Gemini and Nemotron advisory reviews completed; no blocking or actionable security findings remained after triage.
- Railway Bot `0fe5c490-b0da-4cd7-80fa-2508f1a9a0f4`, API `cce4d701-dbca-4150-97dc-08bd588c88ac`, Dashboard `1aa40e28-71ab-49dd-8306-c818117cb4dc`, PostgreSQL unchanged `6127b4c1-fd8f-4807-91e6-023b75f6f1e8` all SUCCESS; 4/4 services online, zero warnings/criticals/recent failures and no pending work. API readiness HTTP 200/database connected in 683ms; Dashboard browser saw SERVER MANAGEMENT; Bot 60-second log verifier found zero Traceback/Unhandled exception matches. Bot logs confirmed database connection, 60 global commands synced, 2 guilds connected, scheduled worker started and encrypted PostgreSQL backup uploaded.
- Railway verifiers: Bot `806c9ff9-e92b-47ce-bf0e-28e725d1421b`, API `c1d219e8-8266-4f66-b437-00ea2357a8fa`, Dashboard `7679ebda-3881-4fab-9d7a-f0c5c3efb18c`.
- No Dashboard UI/API contract or schema migration; Dashboard feature map records this as bot-only. No ticket, transcript, backup, branch, service, resource or existing database row was deleted or modified.


### Part 753 — confirmed retry for failed ticket-channel cleanup

- Add a staff-only `;ticket finalize <ticket_id>` and `/ticket finalize <ticket_id>` recovery command for already-closed tickets whose Discord channel deletion previously failed.
- Resolve only closed ticket rows in the current guild and load metadata only; never fetch or expose transcript content.
- Require an actor-bound, one-shot confirmation button. Prefix confirmation is delivered by DM; slash confirmation is ephemeral. Other users, other guilds, open tickets, stale ticket/channel IDs and unsupported channel types are rejected.
- Recheck the closed ticket, channel identity, requester guild membership, current `community.manage` RBAC and bot Manage Channels permission at confirmation time. Audit retry intent, success and failure. Ticket rows and transcripts are preserved.
- Add service, actor-binding, channel-type and command-parity tests. No schema migration. No channel is deleted during implementation or deployment.

PR #320 merged as `18940066f1ea709b73ad987e9b3f144d631446aa` (implementation commit `2359e844fc0a5160e70201a9150a4c5e48c4535e`). CI run #52961727783 passed all 7/7 jobs: Python 3.11/3.12/3.13, PostgreSQL restore integration, Dashboard build, security-quality and container builds. Gemini and Nemotron advisory reviews completed; findings were triaged. The first CI attempt exposed an actual discord.py compatibility bug (View.disable_all_items is not available); fixed by disabling each child via the stable Item API and adding an assertion, then all three Python versions passed. Railway Bot deployment `bf847666-b45f-4678-8752-8416a25a6e59`, API `ef218b27-7e78-40b9-9ea9-f76f5b264301`, Dashboard `28916128-b50b-4340-a8fa-e249822e81be` all reached SUCCESS; PostgreSQL was unchanged. All four services are online, zero warnings/criticals/recent failures. API readiness returned HTTP 200 with database connected in 690ms; Dashboard browser verifier saw `SERVER MANAGEMENT`; Bot 60-second log verifier found zero `Traceback|Unhandled exception` matches. Bot logs confirmed database connection, 60 global commands synchronized, 2 guilds connected, scheduled worker startup and encrypted PostgreSQL backup upload. Verifier IDs: Bot `e0bd3e97-a207-41aa-a5fc-0560c6b5976e`, API `baa16bcd-ca39-4eef-afd9-fc3b88ec52f5`, Dashboard `5a3edee1-179d-4e3b-859d-6c8050120555`. No schema migration, Dashboard UI/API contract change, ticket/transcript mutation or destructive operation.



### Part 754 — staff ticket operations summary

- Add a read-only, guild-scoped aggregate summary for open/closed/other-status tickets and active/inactive ticket panels.
- Add matching `;ticket stats` and `/ticket stats` commands, both gated by `community.manage`.
- Return only grouped counts; never load individual ticket records, transcript content, member identifiers or channel content.
- Keep the summary bot-only; Dashboard feature map documents the existing command/API boundary. No schema migration or destructive action.

PR #323 merged as `22387600976696398463bb71102764e3fcf97724` (implementation commit `4e2d3540baba05b5a4d05e248650aa6017a88f5e`). PR CI #52964431650 passed all 7/7 jobs and post-merge CI #52964727115 passed. Gemini and Nemotron reviews completed with no actionable findings after preserving unknown/legacy ticket statuses in the aggregate total. Railway Bot deployment `18296f89-4dec-4a66-ab4c-2a29e5aceab0`, API `1843ba1b-b9f8-4acd-9c1c-f151c1eacaca`, Dashboard `97d22068-7273-4cd3-a838-6f153dd60084` all reached SUCCESS; PostgreSQL was unchanged. All four services are online with one running replica each and zero warnings, criticals or recent failures. API readiness returned HTTP 200 with `database=connected` in 772ms; Dashboard browser verifier saw `SERVER MANAGEMENT`; Bot 60-second log verifier found zero `Traceback|Unhandled exception` matches. Bot logs confirmed database connection, 60 global commands synchronized, 2 guilds connected, scheduled worker started and encrypted PostgreSQL backup uploaded. Verifier IDs: Bot `e92bc9bb-2fa7-4636-99b2-1b48c4ed5b8c`, API `7abdeb96-f231-499e-a8e7-92d1bb464c97`, Dashboard `7f7060fb-7330-43cd-87cb-53e86ffae454`. No schema migration, Dashboard UI/API contract change, ticket/transcript mutation or destructive operation.


### Part 755 — staff ticket configuration inspection

- Read-only `ticket config` inspection is implemented for prefix and slash; it shows ticket category, staff role, transcript destination and update metadata only.
- PR #325 is merged and production verification is complete; CI and Railway verifier evidence is recorded in the implementation roadmap.


### Part 756 — consistent ticket operations summary snapshot

- Ticket operations summary now obtains ticket and panel aggregate counts in one SQL statement, so all displayed counters share one database statement snapshot and no ticket/transcript rows are loaded.
- Added a regression proving the service issues exactly one aggregate query and returns all five counts.
- Existing guild scoping, read-only `community.manage` command behavior, prefix/slash parity and Dashboard bot-only boundary are unchanged.
- PR #327 merged; PR CI #52984360665 and post-merge CI #52984730495 passed all 7/7 jobs. Gemini and Nemotron reviews succeeded; Railway Bot/API/Dashboard/PostgreSQL are online and the Bot runtime verifier passed.



### Part 757 — metadata-only open-ticket staff queue

- The open-ticket staff inventory query now selects only ticket ID, guild ID, channel ID, opener ID, status and creation time. The private transcript column and other non-display fields are excluded from the SQL projection.
- SQLAlchemy `load_only(..., raiseload=True)` prevents accidental access to omitted fields from silently issuing deferred queries.
- Guild/status/opener filters, oldest-first ordering, bounded pagination and continuation detection are unchanged.
- PR #329 merged as `6156146b83f69f9f6a65f881c7d8e154d3dcf0c1`. PR CI #52986232954 and post-merge CI #52986487210 passed all 7 jobs. Gemini review found no actionable findings; Nemotron's free daily quota returned HTTP 429 and no paid fallback was used.
- Railway Bot/API/Dashboard/PostgreSQL are all online; Bot runtime, API readiness and Dashboard browser verifiers passed. The ticket inventory remains bot-only; no Dashboard/API behavior was added.



### Part 758 — Dashboard massban approval bypass

- Dashboard projects `can_bypass_massban` only when `moderation.massban`, `moderation.massban.bypass_approval` and `moderation.ban` are all granted; guild owners receive the existing owner-RBAC allowance.
- Authorized users can explicitly choose the typed `EXECUTE MASSBAN` flow. The normal `REQUEST MASSBAN` path still requires independent review.
- The API atomically creates a pre-approved request with an exact internal bypass marker and queues the existing `massban_execute` bot-worker job. The API process never performs Discord bans.
- Worker claim revalidates all three Calypsa permissions, the exact marker, actor membership, actor Ban Members permission and the bot's Ban Members permission. Only the exact bypass marker allows requester-as-reviewer; normal self-approval remains denied. Existing one-shot claims, per-target result persistence and no-auto-replay protections remain intact.
- Issue #330 / PR #331 merged as `8bb980cc2feba31ab7bf16169cc512e606f7f47a`. PR CI #52988867345 and post-merge CI #52989181913 passed all 7 jobs. Each Python 3.11–3.13 unit-test job passed 1,633 tests (44 skipped); Dashboard tests/build, PostgreSQL integration, security-quality and container builds passed. Gemini review found no actionable findings.
- Railway production Bot `a7178e55-1a5c-4ce1-9f55-533bc689319f`, API `a9c9957f-8aa8-4cee-aa4b-4a3003d64712`, Dashboard `f3846ad8-fd68-4bd9-9957-92899c3e5b22` and PostgreSQL `6127b4c1-fd8f-4807-91e6-023b75f6f1e8` are all online (4/4, one replica each, zero warnings/criticals).
- Railway verifiers: Bot `fe7be899-23ac-4560-a210-75bf511149b5` (zero unhandled-exception matches/60s), API `754f5288-9389-48cc-b7c2-2973d81b6b78` (GET `/health/ready` → HTTP 200, database connected, 758 ms), Dashboard `fd3e5b05-7d00-446b-bbec-20214f58981b` (page loaded and displayed `SERVER MANAGEMENT`). Dashboard's bypass control is covered by the component test; the production browser smoke check verified the page load, not a permissioned user's toggle interaction.
- No schema migration, destructive data operation or infrastructure change.

### Part 759 — Dashboard audit reliability-alert tuning

- Extended Management hydrates the selected guild's audit destination, retention, reliability-alert enabled state and cooldown, resetting and reloading these values when the selected guild changes.
- A separate logs.manage-gated form configures reliability alerts with a 60–86,400 second cooldown. Alert tuning is saved independently from destination/retention, so routine audit edits do not reset alert reservation state.
- The API strictly validates cooldown bounds and uses the 900-second default only when omitted; invalid zero values are rejected.
- Issue #332 / PR #333 merged as `db501341e8e49c028e75b94cb30cf67ebdfa5ec2`. PR CI #52994966933 and post-merge CI #52995287397 passed 7/7 jobs; Python 3.11/3.12/3.13 each passed 1,634 tests (44 skipped), Dashboard tests/build, PostgreSQL integration, security-quality and container builds passed. Gemini review found no actionable findings; free Nemotron review workflow succeeded without paid fallback.
- Railway Bot `c84337a5-2152-4647-9033-50d79c99ab4f`, API `61677ac3-327e-4311-8681-5b1687a37963`, Dashboard `5ac59373-4f95-4367-ab23-e91a3a58cbbd`, PostgreSQL `6127b4c1-fd8f-4807-91e6-023b75f6f1e8`: all 4/4 online, one replica each, zero warnings/criticals. Bot runtime verifier `6b91129b-36c6-437c-bf89-6e217c0846d6` found zero exception matches/60s; API verifier `3c6af855-d0fb-4fb0-8d30-c34a2784fe6f` returned HTTP 200/database connected (771 ms); Dashboard verifier `e28e8006-efee-4188-8d2d-1cf987155810` loaded SERVER MANAGEMENT.
- No schema migration, worker behavior change, data deletion or infrastructure mutation.

### Part 760 — Audit reliability-alert reservation diagnostics

- Extended Management displays the persisted per-guild reservation state returned by the existing read-only audit operations API: not reserved, active, or expired/reclaim eligible. When a reservation exists, it shows age against the 180-second reclaim lease.
- The diagnostic is read-only: the Dashboard does not reclaim, mutate or send alerts. The UI also explains that alert delivery requires audit notifications enabled and an audit log destination.
- Issue #334 / PR #335 merged as `d68f6648d6303f2c7c00b7e11495fe13c2accbab`. PR CI #52996574376 and post-merge CI #52996877493 passed 7/7 jobs; Python 3.11/3.12/3.13 each passed 1,634 tests (44 skipped), Dashboard tests/build, PostgreSQL integration, security-quality and container builds passed. Gemini and Nemotron reviews found no actionable issues; no paid fallback used.
- Railway Bot `26cf1106-4125-437d-93d4-d418e4c60502`, API `c368d901-da7c-4ce4-afe8-ef3355bb8e70`, Dashboard `45d4dee6-99f0-451f-888d-84b892b28bcf`, PostgreSQL `6127b4c1-fd8f-4807-91e6-023b75f6f1e8`: all 4/4 online, one replica each, zero warnings/criticals. Bot verifier `b6cbd3fe-5ea9-4e52-9ed8-ba903403035f` found zero exception matches/60s; API verifier `d31fcbe6-2665-4d15-a50f-bf590ede4556` returned HTTP 200/database connected (702 ms); Dashboard verifier `71fb9fa8-98ee-45f5-ba07-a808e2d0df27` loaded SERVER MANAGEMENT.
- No schema/API contract/worker change, migration, data deletion or infrastructure mutation.


### Part 761 — audit notification queue-age snapshot

- Combined the oldest pending-notification timestamp and oldest processing-claim timestamp into one guild-scoped SQL statement using conditional `MIN(CASE...)` aggregates. This reduces `notification_statistics` from five aggregate round-trips to four while preserving the statistics payload, threshold semantics and timezone handling.
- Added a regression asserting the method executes four statements and computes both queue-age aggregates in the same statement; the SQLAlchemy event listener is always removed in `finally`.
- Issue #336 / PR #337 merged as `20765de05d2e3a3ceaf72e4d70cfdbdf9e315e66`; PR CI #53000255337 and post-merge CI #53000576627 passed 7/7 jobs. Python 3.11/3.12/3.13 each passed 1,634 tests (44 skipped); PostgreSQL restore/integration, Dashboard tests/build, security-quality and container builds passed.
- Gemini review of the final commit found no actionable findings. Nemotron's free OpenRouter endpoint was rate-limited (HTTP 429, daily free quota exhausted); paid fallback was skipped.
- Railway Bot `21875bf1-9b97-44d6-af2f-86b800fa43bd`, API `8cc9cd6d-5ac0-4a3b-8815-a6a76998db62`, Dashboard `d8998104-22aa-4ee2-afe5-2aedcc054840`, PostgreSQL `6127b4c1-fd8f-4807-91e6-023b75f6f1e8`: 4/4 online, one replica each, zero warnings/criticals. Bot verifier `4bca0fdb-f0e8-4a93-9a1e-190719d952d4` found zero exception matches/60s; API verifier `39bafa6d-e90d-4423-ac8e-ec24aecc223c` returned HTTP 200/database connected (846 ms); Dashboard verifier `2f1f5e16-dc86-405f-a10f-3ff3ca7294e8` displayed SERVER MANAGEMENT.
- No schema/API contract/command/RBAC/help/audit-event/lifecycle change, migration, data deletion or infrastructure mutation. Dashboard was redeployed and verified; no Dashboard UI change was required for this backend optimization.


### Part 762 — unified audit notification reliability snapshot

- Consolidated notification status counts, the top ten failure categories, attempt outcomes, and oldest pending/processing timestamps into one guild-scoped SQL statement. The result is a consistent statement snapshot and reduces the reliability-statistics path to one database round-trip instead of five.
- Preserved the statistics response shape, guild scoping, top-ten ordering (count descending, category ascending), alert thresholds, fractional-second flooring, timezone normalization, and empty-guild defaults. A summary sentinel ensures an empty guild still returns one row; a portable `row_number()` window ranks failure categories without SQLite-incompatible ORDER BY/LIMIT compound-query syntax.
- Added regressions for exactly one SQL statement, empty-guild zero defaults, and existing category/threshold/timezone behavior. The first CI run exposed SQLite's compound-query syntax restriction around an ordered/limited UNION branch; it was corrected before merge by moving ranking into a window-function subquery.
- Issue #338 / PR #339 merged as `41e649c72905bbfd70292245aa5b57e7c9e55d8c`. Final PR CI #53001761748 and post-merge CI #53002096857 passed 7/7 jobs. Python 3.11/3.12/3.13 each passed 1,635 tests (44 skipped); PostgreSQL integration, Dashboard tests/build, security-quality and container builds passed.
- Gemini review of the final commit found no actionable findings. Nemotron's free OpenRouter endpoint was rate-limited (HTTP 429, daily free quota exhausted); paid fallback was skipped.
- Railway Bot `2d64ab83-8729-4ae4-8f4d-e18bc0482591`, API `ea8b8e9d-0978-4516-98d7-7d65f3fcc96e`, Dashboard `4ed865b4-cff9-4888-bb17-e8898ae68846`, PostgreSQL `6127b4c1-fd8f-4807-91e6-023b75f6f1e8`: 4/4 online, one replica each, zero warnings/criticals, zero pending operations. Bot verifier `4db71047-a8f5-4dcd-ba8d-cf944b831ea9` found zero exception matches/60s; API verifier `19205573-ad4e-44bf-b940-96f28368c621` returned HTTP 200/database connected (669 ms); Dashboard verifier `b5055120-1e82-4dce-ada2-33a202f1da66` displayed SERVER MANAGEMENT.
- No command/prefix/slash/help/RBAC/audit-event/Dashboard/API contract/schema/migration/lifecycle change, data deletion or infrastructure mutation. Dashboard was redeployed and verified; no UI change was required for this backend optimization.

### Part 763 — Dashboard audit notification reliability telemetry

- Fixed the Dashboard's stale audit-statistics mapping: queue counters now read the nested API status counts, and the panel displays delivered/total counts, failure rate, oldest queue ages, active alert signals, top failure categories and attempt outcomes. No serialized audit payloads or new mutation controls are exposed. PR #341 merged; CI and production verification passed.


### Part 764 — Dashboard audit operations API contract regression

- Added an authenticated FastAPI route-level regression for `GET /api/v1/guilds/{guild_id}/audit/operations`. It verifies the exact nested reliability-statistics contract, bounded failed-notification metadata (limit 25), default settings/reservation diagnostics, `logs.view` denial and absence of serialized payload leakage. PR #343 merged; PR and post-merge CI passed.


### Part 765 — Dashboard audit cooldown precision

- Corrected the Extended Management reliability-alert cooldown input to accept every integer second in the API's existing 60–86,400 range. The previous HTML `step="60"` silently rejected valid API values such as 61 seconds.
- Added a component regression for the one-second input step and a 61-second save, while preserving the separate alert-settings payload and existing permission gate. Issue #344 / PR #345.

- **Part 765 production closeout:** Issue #344 / PR #345 merged as `bcb743e7bbed6efcff845742ef4aed0ffb2a5a01`. PR CI #53126670287 and post-merge CI #53126897749 passed all 7/7 jobs; Python 3.11/3.12/3.13 each passed 1,636 tests (44 skipped), PostgreSQL restore integration, Dashboard tests/build, security-quality and container builds passed. Gemini review found no actionable findings.
- Railway Bot `d420af5a-7229-4795-9232-843128336f60`, API `59ac4bf7-bc83-48c4-b7c9-5d56020fc28d`, Dashboard `6bd29c61-700e-4200-a8ce-4edd1ecbea3d`, PostgreSQL `6127b4c1-fd8f-4807-91e6-023b75f6f1e8`: 4/4 online, one replica each, zero warnings/criticals, no pending work. Bot verifier `ce4faf89-f62f-42c8-b9f2-33ddc4f6cd1e` found zero exception matches/60s; API verifier `dc2740da-5602-45e9-b6ff-b0fd81250246` returned HTTP 200/database connected (758 ms); Dashboard verifier `e9349b8e-f5ac-4850-8b1a-aee4b51f8fa8` displayed SERVER MANAGEMENT.


### Part 766 — Audit notification delivery diagnostics (implementation awaiting release verification)

- Added a guild-scoped read-only endpoint for one failed audit notification, reusing the existing bounded 20-attempt diagnostic query. It requires `logs.view` and serializes only attempt metadata; the stored notification payload is never returned.
- Extended Management now loads attempt history on demand with loading/error/empty states. Retry and settings mutations remain independently gated by `logs.manage`.
- Issue #348 / PR #349. API route and Dashboard component regressions added. CI and production verification pending; Part 765 remains the last fully release-verified part.

- **Part 766 production closeout:** Issue #348 / PR #349 merged as `78753c0cbb62231f61ba98a63e8dc6bcf88dd19b`. PR CI #53130446762 and post-merge CI #53130699785 passed all 7/7 jobs; Python 3.11/3.12/3.13 each passed 1,637 tests (44 skipped), PostgreSQL restore integration, Dashboard tests/build, security-quality and container builds passed. Gemini and Nemotron advisory reviews reported no actionable findings.
- Railway Bot `5fd49ed8-4f61-43df-9923-02aa98504b6a`, API `3d7bab7d-887e-40cd-a0ef-ae800a9e440f`, Dashboard `4664352a-c321-4f39-a5c3-ddd136c14ff6`, PostgreSQL `6127b4c1-fd8f-4807-91e6-023b75f6f1e8`: 4/4 online, one replica each, zero warnings/criticals. Bot verifier `d6379449-81ab-4983-b8e4-7d35f4c05b5b` found zero exception matches/60s; API verifier `e038b1f6-1230-4148-99e5-00bacd45ae34` returned HTTP 200/database connected (1,013 ms); Dashboard verifier `b33d45d4-c781-4fac-9fbf-6b488e8123fd` displayed SERVER MANAGEMENT.
- The production `dashboard_operation_access` helper independently verifies the requested guild is present in the user's current Discord guild list before calculating per-guild permissions; `logs.manage`-only access does not bypass `logs.view`. The attempt-history table already has an index on `outbox_id`; no migration is needed.


### Part 767 — Harden audit delivery diagnostics (merged; production rollout blocked)

- Issue #350 / PR #353 merged to `main` as `4696f29af5617cc0aef9071a984a6725804b315a`.
- Project only delivery metadata columns for outbox rows and attempt history; the stored JSON notification payload is not hydrated or serialized by this diagnostics path. History is newest-first and capped at 20.
- Normalize documented failure categories (including the legacy-safe `rate_limited` label) and bounded HTTP 100–599 categories; unknown failure categories, outbox statuses and attempt outcomes become `unknown` in API and Dashboard. Validate statistics counts and diagnostics result/history shape; SQLAlchemy and malformed-result failures return generic 503 responses without raw details.
- Dashboard diagnostic details are invalidated on refresh and selected-guild changes; late responses are rejected by guild and refresh-version guards. `logs.view` remains read-only; retry/settings mutations remain separately gated by `logs.manage`.
- PR CI #53139998726 and post-merge CI #53140266091 passed all 7/7 jobs. Python 3.11/3.12/3.13 each passed 1,641 tests (44 skipped); PostgreSQL restore integration, Dashboard tests/build, security-quality and container builds passed. Gemini and Nemotron reviews found no actionable findings.
- **Production deployment is not yet applied:** Railway rejected the three latest-commit deploy requests with `Deploys on free and trial plans are paused temporarily. Please try again later.` No deployment was created. Current live Bot `a14190d4-d300-471b-b678-8cd13f226b19`, API `26903d95-c4a3-4c15-bee7-7d12c5ac841e`, Dashboard `f65580f6-2add-43ee-8869-7f7cc0425479` remain on commit `f2bf1332b283d5ae4afdc28d75b4d02f93e99b76`; PostgreSQL `6127b4c1-fd8f-4807-91e6-023b75f6f1e8` is unchanged. All 4 services remain online (1/1 each), zero warnings/criticals and no pending work.
- Part 766 remains the last fully production-verified part; Part 767 is merged and CI-verified but awaits Railway rollout and API/Dashboard runtime verification. PR #352 was closed as superseded by #353; its branch was retained. No migration, data/resource deletion or infrastructure configuration change.


### Part 768 — Dashboard operations guild isolation (merged; production rollout blocked)

- Fixed Extended Management retaining guild-scoped backups, scheduled jobs, massban requests and sensitive in-progress operation state after switching Discord servers.
- Reset guild-specific data, drafts, case-note state, previews and one-time restore authorization when the selected guild changes. Monotonic request generations reject late success/error/finalizer paths from earlier guilds or superseded refreshes.
- Added Dashboard regressions for guild switching and delayed responses from the previous guild. Issue #354 / PR #355.
- Initial CI caught missing Part 768 entries in the release checklist and README release history; both documentation gates were added. Final PR CI #53146571383 and post-merge CI #53147018449 passed all 7/7 jobs; Python 3.11/3.12/3.13 each passed 1,641 tests (44 skipped), PostgreSQL restore integration, Dashboard tests/build, security-quality and container builds passed. Gemini and Nemotron reviews reported no actionable findings.
- No schema/migration, command/RBAC, data deletion or infrastructure mutation. Railway rejected the latest-commit deploy attempt with `Deploys on free and trial plans are paused temporarily. Please try again later.` Current production remains on `f2bf1332b283d5ae4afdc28d75b4d02f93e99b76`; all four services remain online, 1/1 replicas, zero warnings/criticals. Part 767 and Part 768 await production rollout and API/Dashboard runtime verification.


### Part 769 — Dashboard Operations in-flight action isolation (merged; production rollout pending)

- Extended the Part 768 guild-switch isolation to all in-flight Operations actions, not only the initial refresh: backup create/preview/restore, scheduled-message create/cancel/review/retry/resolve and moderation case-note read/write.
- A guild-generation token prevents stale success/error/finalizer updates from an earlier selection or an unmounted component; guild changes reset the shared busy indicator and cleanup invalidates pending actions. The already-submitted request remains scoped to its original guild; no request is replayed or cancelled.
- Added component regressions for delayed backup action success, delayed preview error and a guild A→B→A round trip after switching servers. Issue #356 / PR #357 merged as `7a59c3d7258f1acb2332113926b341edc6876404`. Final PR CI #53151795760 passed all 7/7 jobs; Python 3.11/3.12/3.13 each passed 1,641 tests (44 skipped), PostgreSQL restore integration, Dashboard tests/build, security-quality and container builds passed. Gemini/Nemotron reviews found no actionable findings. **Historical snapshot before Part 773 (superseded):** Railway rollout and API/Dashboard runtime verification were still pending.
- No schema/migration, command, RBAC, audit worker, data deletion or infrastructure mutation.


## Part 770 — Release documentation reconciliation

- Reconciles the README, implementation roadmap, release checklist and shared agent handoff after Part 769.
- Removes a duplicated unchecked Railway rollout entry without changing the underlying deployment state or historical records.
- PR #358 merged as `1225114820eee10163f177feb981133ba5a020a3`; PR CI #53153631933 and post-merge CI #53153846020 passed all 7/7 jobs. Free GitHub Gemini/Nemotron reviews found no actionable findings.
- **Historical deployment-pause snapshot before Part 773 (superseded):** Railway rejected redeploys of the existing Bot/API/Dashboard services with `Deploys on free and trial plans are paused temporarily. Please try again later.` At that time production remained on Part 766 commit `f2bf1332b283d5ae4afdc28d75b4d02f93e99b76`; Parts 767–769 were production-pending. Part 773/774 later completed the rollout without a paid upgrade or infrastructure workaround.


### Part 771 — Fix duplicate React keys in Dashboard panel siblings
- Corrected duplicate sibling keys on `DashboardOperations` and `DashboardExtensions` by giving each component a distinct guild-scoped key namespace, preserving remount-on-guild-change behavior.
- Retained the stable `GuildAvatar` key; it was not the source of the warning.
- Added a regression assertion to the async guild-switch test. Dashboard CI build/test logs now contain zero `Encountered two children with the same key` warnings.
- PR #360 merged as `9b1b6c1bb38b2306edb7099e353c548d5d225ef1`; PR CI #3566 and post-merge CI #3567 passed 7/7 jobs.
- Production rollout completed on `dd98cb6f1810e0dc0112ebbef4156912662b3322`; Bot/API/Dashboard runtime verifiers passed and all four services are online. The release marker is advanced in Part 773.


### Part 772 — README milestone reconciliation

- Keep the README release marker at Part 766 until Parts 767–771 have completed their production-release checklist; distinguish merged/CI-verified implementation from deployed release.
- **Historical note before Part 773 (superseded):** distinguish source status from production status; at that time Parts 767–771 still awaited Railway rollout and Bot/API/Dashboard runtime verification because free/trial deployments were temporarily paused. Part 773/774 records the completed deployment and runtime verification.
- Correct the Part 770 follow-up merge attribution and record the successful Part 770/771 CI runs.
- No application code, database, data, infrastructure, billing or service configuration changed.


### Part 773 — Production rollout and runtime verification

- Deployed Parts 767–771 to Railway production from `main` commit `dd98cb6f1810e0dc0112ebbef4156912662b3322`.
- Bot verifier passed: zero uncaught Python traceback matches over 60 seconds.
- API verifier passed: private `/health/ready` returned HTTP 200 with `database=connected` in 734 ms.
- Dashboard browser verifier passed: page title `Calypsa Dashboard`, `Connect your Discord account`, and `Continue with Discord` were visible.
- Final Railway status: Bot, API, Dashboard and PostgreSQL all online with one running replica each; zero warnings, critical issues or recent failures; no pending work. PostgreSQL deployment/volume and application data were not changed.
- Part 772 README/release-marker correction is complete; the Phase 16 marker reflects the latest fully completed release-checklist part.


### Part 774 — Production record reconciliation and Part 772 closeout

- Reconciled contradictory historical release notes and removed stale unchecked deployment blockers for Parts 767–773 from the current release checklist and roadmap.
- Recorded Part 772 moderation-case pagination deduplication from PR #362 (`c4b4e0afe0274a2280b4385904bdd7b972574c10`): deduplicate by stable case ID within each page and across appended pages while preserving order, cursor, filters and guild/request-generation guards. PR CI #3570 and post-merge CI #3571 passed 7/7 jobs; Gemini/Nemotron advisory reviews were checked against implementation and fixture with no actionable findings.
- Latest production baseline before this documentation-only closeout: application source commit `34f1052af54f1b3778d273c6464e843905dbe939`; Bot `c7c5e0df-d2a7-4048-a997-66f4b41d4f68`, API `ff1700cc-6f78-4485-a823-e4c2f1a0f896`, Dashboard `38408bdc-8e92-4278-bd9d-d26e4da51ddc`, PostgreSQL `6127b4c1-fd8f-4807-91e6-023b75f6f1e8`. - Latest production runtime verifiers: Bot `dfa3227f-fb8e-4aa7-a973-24b28ee2f439` VERIFIED (0 traceback matches / 60 seconds); API `8528e81b-b405-46b9-922d-961763082bfd` VERIFIED (private `/health/ready` HTTP 200, `database=connected`, 683 ms); Dashboard `f2984069-0cf8-4cc6-9b02-112dbdcd12aa` VERIFIED (title `Calypsa Dashboard`, Discord sign-in entry point visible).
- Final health read: 4/4 Railway services online, one replica each, zero warnings/criticals/recent failures and no pending work. No DB/schema/data, secrets/variables, billing, services/volumes or infrastructure changes.


Part 774 follow-up: the earlier README deployment-pause statements are explicitly labelled as historical snapshots superseded by the verified Part 773/774 production rollout; they are retained for audit history, not current release status.


### Part 775 — Moderation pagination cursor progress guard

- Validate API-provided moderation pagination cursors as positive safe integers.
- On appended pages, accept only a strictly decreasing cursor; equal, increasing or malformed cursors terminate pagination instead of repeatedly fetching the same/overlapping page.
- Preserve stable-ID deduplication, current item ordering, filters, guild isolation and request-generation guards.
- Add a regression for an increasing cursor; release checklist tracks CI and production rollout separately.


### Part 776 — Audit-history pagination cursor validation

- Dashboard audit history accepts only positive safe-integer cursors from workspace, filter, clear-filter and appended-page responses.
- Appended pages must return a strictly decreasing cursor; invalid, repeated or increasing cursors stop pagination while retaining loaded events and stable-ID deduplication.
- The shared cursor normalizer is also used by moderation history (Part 775).
- PR and post-merge CI passed 7/7 jobs; Python 3.11–3.13 each passed 1,641 tests (44 skipped), PostgreSQL restore integration, Dashboard 139 tests/build, security-quality and container builds. Railway Bot/API/Dashboard deployments and runtime verifiers passed; PostgreSQL unchanged.


### Part 777 — Moderation clear-filter cursor normalization

- Fixed a missed Part 775/776 ingress path: clearing moderation filters previously assigned the API's `next_cursor` directly to Dashboard state, bypassing the shared positive-safe-integer cursor validator.
- The clear-filter response now normalizes its cursor and defensively treats malformed `cases` as an empty list. The same release also guards malformed `events` collections from initial workspace, audit-filter and clear-filter responses so bad API shapes cannot crash history rendering.
- Added regressions for negative, fractional, unsafe-integer and string cursors, plus a malformed cases collection.
- Part 777 is complete: PR #374 and its release-closeout PR #376 are merged, all 7 CI jobs passed on both implementation and post-merge runs, and the production Bot/API/Dashboard deployments plus runtime verifiers passed. The Phase 16 production release marker advances through Part 777.


### Part 779 — Dashboard ticket-panel inventory (2027-01-02)

- Added a read-only inventory of the latest 25 persistent ticket panels to Extended Management's Community section. The existing `/api/v1/guilds/{guild_id}/community` route now queries only the requested guild, newest-first, bounded to 25, and returns exactly six metadata fields: panel ID, channel ID, message ID, creator ID, active state and creation timestamp. Ticket transcripts/content are not exposed.
- Dashboard renders active/inactive state and a validated Discord message link. Missing or malformed optional `ticket_panels` arrays normalize to an empty list. Publishing/deactivation and full paginated/status-filtered inventory remain bot-only; no ticket lifecycle or prefix/slash behavior changed.
- API tests cover guild scoping, limit/order, exact metadata shape and denial when `community.manage` is false or missing; Dashboard regression covers panel rendering and Discord message navigation. Existing migration `0072_ticket_panels` already exists and was previously applied in production; no schema change was needed.
- PR #380 merged to `main` as `375f4e063d8edda9a8ca05e1f32aeb3171131015`; issue #379 closed. PR CI run #53290442872 and post-merge CI run #53290655398 passed. All 7 CI jobs passed, including Python 3.11–3.13, PostgreSQL restore/concurrency integration, Dashboard tests/build, security-quality and container builds. Gemini and Nemotron advisory reviews completed; their actionable suggestions were triaged, with exact-key and permission-denial regressions added. No actionable blocker remained.
- Railway production deployments on the merged commit: API `869eacd3-fc3a-4a31-aa4f-3b322f72f4d8`, Dashboard `7b4f8eb4-a77d-4b28-8f58-08a05ee14d5b`, Bot `7a2fbc83-b4d8-435e-b222-05a388ebc936`; PostgreSQL `6127b4c1-fd8f-4807-91e6-023b75f6f1e8` unchanged.
- Runtime verifiers: API `b5b8dd8a-5819-4245-b0c3-6f5d320abcd2` VERIFIED (private `/health/ready` HTTP 200, database connected, 2,433 ms); Dashboard `34e1d1b6-c7c6-4437-a108-9395f482a8cf` VERIFIED (Discord account connection and sign-in action visible); Bot `a055f22d-374e-4762-9664-9d7d1b8b61fe` VERIFIED (0 Python traceback matches over 60 seconds). The first Dashboard verifier used an incorrect body-text expectation for the page title; the page itself loaded correctly, and the corrected verifier passed on the same deployment.
- Final Railway environment: Bot/API/Dashboard/PostgreSQL 4/4 online, one replica each, zero warnings/criticals/recent failures, no pending work. No DB/schema/data, secrets/variables, services/volumes, billing or infrastructure changes; no deletions or paid Railway Agent/VM/automation dispatch. Issue #172 remains open because Railway Cloud Agent dispatch is still billable/blocked by the prior HTTP 402 usage limit.


### Part 780 — Dashboard ticket-panel pagination and status filters (completed 2027-01-02)

- Added `GET /api/v1/guilds/{guild_id}/community/ticket-panels`, protected by the shared Dashboard guild-access boundary and `community.manage`; bounded pages (limit 1–25, page 1–1000), `all`/`active`/`inactive` filters, newest-first service ordering and `has_more` lookahead.
- Extended Community management with authoritative first-page loading, Previous/Next navigation, status filtering, stale-request protection across guild/page changes, loading/error/empty states and malformed-response handling. Only six panel metadata fields are returned; ticket transcripts are never exposed and publish/deactivate remain bot-only.
- PR #382 merged as `0874130b4bad617bfc7953bed5ae221e4f1385af`. PR CI #53293285548 and post-merge CI #53293508473 each passed 7/7 jobs; Python 3.11/3.12/3.13 each passed 1,655 tests (44 environment-gated skips). PostgreSQL restore integration, Dashboard build, security-quality and container builds passed.
- Railway production deployments on the merged commit: Dashboard `b5af5ecb-7346-4cc7-a183-e65db4759b5c`, API `1b6a3df8-b14f-49d3-9d19-784a60b21995`, Bot `33108e91-1aa6-4716-aa60-3859f1591218`; PostgreSQL unchanged `6127b4c1-fd8f-4807-91e6-023b75f6f1e8`. Final environment: 4/4 services online, one replica each, zero warnings/criticals/recent failures and no pending work.
- Runtime evidence: API `12120e18-18dd-4f33-b978-7e088351c347` VERIFIED (`/health/ready` HTTP 200, database connected, 581 ms); Bot `fcc9ddb7-58d4-44e6-b789-2f3eb1b7f1f1` VERIFIED (0 traceback matches over 60 seconds). Dashboard deployment and CI build succeeded, but its browser verifier `b1e46ce9-9e74-4b4f-bc02-cf6861575151` was UNDECIDABLE because it attempted the private internal address and received connection refused; this is not evidence of an application failure, but a public visual check remains unproven.
- No schema/data changes, deletions, secrets/variables, infrastructure or billing changes. No paid Railway Agent/VM/automation dispatch. Issue #172 remains open because Railway Cloud Agent dispatch is still billable/blocked by the prior HTTP 402 usage limit.

### Part 781 — Dashboard persistent ticket-panel deactivation

- Extended Management now lets users with `community.manage` deactivate an active persistent ticket panel without deleting its database record or Discord message. The API marks it inactive first, then best-effort disables the original Discord button and records the existing metadata-only audit event.
- If Discord cannot update the retained message, the Dashboard explains that the panel is still inactive and the bot will reject button interactions from it. Already-inactive panels are idempotent; publishing remains available through the existing prefix/slash bot command.
- API and Dashboard regressions cover guild-scoped permission checks, audit metadata, Discord HTTP/network failures, already-inactive state and UI refresh. PR #385 merged as `8a3339852a2eb612e20e0c4955f5030ace6831c8`; PR and post-merge CI passed 7/7 jobs, and Bot/API/Dashboard are deployed and runtime-verified on Railway.



### Part 782 — Dashboard persistent ticket-panel publishing

- Extended Management adds a text-channel picker and a publish action alongside the existing persistent panel inventory, pagination, status filters and deactivation controls.
- The guild-scoped `POST /api/v1/guilds/{guild_id}/community/ticket-panels` endpoint requires `community.manage`, validates the selected channel against the requested guild and verifies the configured ticket category.
- Publication is staged: post one inert placeholder, persist the panel binding inactive, add the persistent button only after the row exists, then activate the database row. The bot's existing component handler remains database-authoritative.
- Component activation failures retain the row/message, best-effort clear components and preserve inactive state. Ambiguous Discord POST outcomes are not automatically retried; staff are told to inspect the channel before retrying. Successful publication writes metadata-only `ticket_panel_published` audit metadata.
- Existing prefix/slash `;ticket panel` and `/ticket panel` commands remain supported. No ticket transcript, panel, message or database row is deleted; no schema migration is required.
- API tests cover strict payloads, permission-before-DB/Discord, guild text-channel validation, staged persistence/activation, audit metadata and ambiguous POST no-retry. Dashboard tests cover successful publication and no retry after an uncertain API response.
- PR #388 merged as `3727b6186075cbb5e70668069fcf99a019c929c7`. PR CI #53298238323 and post-merge CI #53298499489 each passed 7/7 jobs; Python 3.11/3.12/3.13 each passed 1,670 tests / 44 skipped, PostgreSQL restore integration, Dashboard tests/build, security-quality and container builds passed. Gemini's final-head review found no actionable findings.
- Railway production deployments on the merged commit: Bot `9db09bce-86f3-4834-9ee8-9f6afaf18798`, API `925d6252-618f-49e6-b05b-451e04ab2d5f`, Dashboard `58b12676-60f3-4e3c-a3d3-11fc2dbcc665`; PostgreSQL `6127b4c1-fd8f-4807-91e6-023b75f6f1e8` unchanged. All four services online, zero warnings/criticals and no pending work.
- Runtime verifiers passed: Bot `a97ccc8f-cbd5-4f71-a4a8-ec197362c5bd` (0 traceback matches/60s), API `e1f62223-4202-4410-a6f2-3c93c1cd1dc8` (`/health/ready` HTTP 200/database connected, 631 ms), Dashboard `07b93920-db8e-41c4-aa0d-07f5680b9cc0` (SERVER MANAGEMENT, Connect your Discord account, Continue with Discord visible).


### Part 783 — Paginated Dashboard ticket inventory and closed-ticket history

- Adds a guild-scoped GET /api/v1/guilds/{guild_id}/community/tickets endpoint with community.manage, bounded newest-first pagination, all/open/closed/other status filters and an optional opener snowflake filter.
- The query selects only ticket metadata plus a SQL boolean indicating whether a transcript exists; transcript text is never loaded or returned.
- Extended Management adds ticket status/opener filters, Previous/Next navigation, stale-request guards and metadata-only rows showing opener, closer, timestamps and transcript availability. Existing open-ticket closure continues through the durable bot job path.
- Prefix/slash ;ticket list, ;ticket history, close and finalization commands remain supported.
- PR #391 merged as `51a640491d45488aa4f49fb6a6014177cfbc8bdd`; issue #390 closed. PR CI #53300563269 and post-merge CI #53300805816 each passed 7/7 jobs. Python 3.11/3.12/3.13 each passed 1,675 tests / 44 skipped; PostgreSQL restore integration, Dashboard 152 tests/build, security-quality and container builds passed. Gemini final-head review found no actionable findings.
- Railway production Bot `5543c424-f06d-49cc-9820-43a1140a4cbd`, API `29a452be-1031-4912-a31e-2e91221a2c42`, Dashboard `e812c8c3-c7b5-4e14-8356-8428eadd16bb` deployed SUCCESS on the merged commit; PostgreSQL unchanged. Runtime verifiers passed: Bot `16f7d22e-b81b-4b71-86d3-b3bc58356d4a` (0 traceback matches/60s), API `ac8b8950-c193-4705-8fc2-8f7c2bb53f21` (`/health/ready` HTTP 200/database connected, 1,000 ms), Dashboard `ee3afa60-04aa-4505-9053-0c9976655f6a` (SERVER MANAGEMENT and Continue with Discord visible). Production 4/4 online, one replica each, zero warnings/criticals/recent failures and no pending work.
- No ticket/transcript/message/panel/row/branch/service/resource deletion, schema migration or data reset; no paid Railway Agent/model/VM/automation dispatch, billing or unrelated infrastructure change.

### Part 784 — Dashboard ticket settings hydration (complete; deployed to Railway production)

- Fixes a data-preservation gap in Extended Management: the ticket category, staff role and transcript destination fields were initialized blank instead of loading the selected guild's persisted configuration. Saving the form could therefore unintentionally clear values the operator had not seen.
- The existing guild-scoped `/community` response now includes metadata-only `ticket_settings`; the Dashboard hydrates the fields on initial load, refresh and server switch. No transcript content or new schema is involved.
- Issue #393; PR #394 merged. PR CI and Gemini review passed; post-merge production source `30c3ff57a00f5963696f017cce1b2b4534b16fcc` passed runtime rollout. The ticket settings hydration regression is fixed without schema or transcript changes.

### Part 785 — Dashboard ticket operations summary (complete; deployed to Railway production)

- Exposes the existing one-query aggregate ticket/panel statistics through the authenticated, guild-scoped `community.manage` response and displays open/closed/other ticket plus active/inactive panel counts in Extended Management.
- Uses only five aggregate counts; it does not load ticket rows or transcript content. Existing `;ticket stats` and `/ticket stats` remain supported.
- Issue #395; PR #396 merged. PR CI and Gemini review passed; post-merge production source `5fbe7a4e7ac5fbbe6fa88247bd6391c0ae7e6954` passed Bot/API/Dashboard runtime verification. The summary remains aggregate-only and does not load transcript contents.


### Part 786 — Confirmed single-member Dashboard moderation (complete; deployed to Railway production)

- Adds a guild-scoped API to queue one warn, timeout, kick, ban or softban as an existing durable `moderation_action` job; action-specific RBAC is required before DB access.
- Dashboard offers member ID, action, reason, timeout duration and exact `EXECUTE MODERATION` confirmation. It queues the job only; no Discord request is made from the API.
- The bot worker revalidates operator/target membership, Calypsa RBAC, Discord permissions, role hierarchy and moderation exemptions at execution; existing audit/case and ambiguous-outcome protections remain in force.
- Prefix/slash moderation commands remain unchanged. PR #398 merged as `01314d68c936968286518419cccf7a4f0ac0c142`; PR and post-merge CI passed 7/7, Gemini review found no actionable findings, and Bot/API/Dashboard deployments all passed Railway runtime verifiers.

### Part 787 — Safe Discord role creation from Extended Management (merged, deployed and verified)

- Adds a roles.manage-protected API to queue a single durable role_action job; the API never calls Discord.
- Dashboard accepts only a role name, optional #RRGGBB colour and exact CREATE DISCORD ROLE confirmation. The worker re-fetches the operator/bot/current role list, rechecks RBAC and Discord Manage Roles, rejects duplicate names and creates a role with no permissions, no hoist and mentionability disabled.
- Records a metadata-only discord_role_created audit event. No role deletion, elevated permission bitfields or role positioning is exposed; existing prefix/slash and role-panel workflows remain unchanged.
- PR #401 merged as 08eec335. Correct service-targeted verifiers: Bot bd097470-4259-4da8-ad1c-9daca0e7bc2a (0 traceback matches/60s), API 21d63b06-e914-47e2-88c4-217c5a01736e (HTTP 200/database connected), Dashboard 07c85341-43d4-4e42-8954-7431649cb2bf (public sign-in page visible). An earlier verifier had Bot and Dashboard deployment IDs swapped; the correct verifier IDs above supersede that mistaken attribution. No schema migration, data reset, deletion or paid agent/billing/infrastructure change.

### Part 788 — Dashboard single-member Discord role assignment and revocation (merged, deployed and verified)

- Adds a roles.manage-protected endpoint that queues exactly one assign/revoke action as a durable role_action job; the API never calls Discord.
- Dashboard accepts one target member ID, one role ID, one action, a bounded printable reason and exact action-specific ASSIGN DISCORD ROLE / REVOKE DISCORD ROLE confirmation.
- Worker re-fetches operator, target, bot and live roles; rechecks Calypsa RBAC, Discord Manage Roles and actor/bot hierarchy; serializes role actions per guild; and records metadata-only audit events. Already-satisfied state is a no-op; uncertain Discord outcomes are quarantined and never replayed.
- Compatibility pass also hardened Dashboard moderation reasons against control characters; existing bot prefix/slash and role-panel flows remain unchanged.
- PR #403 merged as bb73fdc4; PR and post-merge CI each passed all 7 jobs; Gemini review found no actionable findings. Correctly targeted Railway Bot/API/public Dashboard verifiers all passed. No role deletion, permission/position mutation, bulk targeting, schema migration, data reset, deletion or paid agent/billing/infrastructure change.


### Part 789 — Dashboard live Discord role picker (merged, deployed and verified)

- Extended Management reuses the existing `roles.manage`-protected safe role catalog for single-member role assignment/revocation.
- Operators can filter role names and select from an accessible native list showing role color and position; only the selected role ID is submitted to the existing durable queue endpoint.
- The catalog loads on demand and refreshes when the operations panel is reopened/refreshed. Empty/error/loading states are isolated from other operations, and stale guild responses are discarded.
- PR #406 merged as 28e0ce93; PR and post-merge CI passed 7/7; Gemini review found no actionable findings. Bot/API/public Dashboard Railway verifiers passed; all four services online, PostgreSQL unchanged. No new write route, role deletion, permission/position mutation or bulk assignment.
- Part 789 — Dashboard role assignment now uses a live, searchable, accessible role picker. It reuses the existing roles.manage-protected safe role catalog, shows role name/color/position, submits only the selected ID, refreshes on panel reopen/manual refresh, and discards stale guild responses. Catalog loading/empty/error/no-match states are isolated from other operations.
- PR #406 merged as 28e0ce93. PR CI #53319501599 and post-merge CI #53319741303 passed all 7 jobs (Python 3.11/3.12/3.13, PostgreSQL restore integration, Dashboard build, security-quality and container builds). Gemini review found no actionable findings.
- Railway production source is 28e0ce9332138113e82885c76895cfb192a30f6b. Bot deployment e43490e5-7859-4528-851d-1fb93fedfbb9, API 726ec650-fa01-44dc-9aba-c1aa94ac37c4 and Dashboard 36670458-4530-4b23-a349-ffee8445ea7f all SUCCESS; correct public Dashboard verifier passed, Bot had 0 traceback/unhandled-exception matches over 60s, and API /health/ready returned HTTP 200 with database connected in 704ms. All 4 services online, zero warnings/failures/pending work; PostgreSQL unchanged. No deletion, schema migration or data reset.
