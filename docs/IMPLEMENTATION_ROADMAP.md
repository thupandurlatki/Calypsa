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
11. **Backup/recovery:** server configuration snapshots, validation and restore safeguards.
12. **Automation:** durable scheduler, approval workflows and smart moderation assistance.
13. **Dashboard:** FastAPI API and React/TypeScript web application.
14. **Operations:** health checks, metrics, alerting, safe mode and disaster recovery.
15. **Release:** integration tests, security review, deployment runbooks and production rollout.

## Current milestone

Phases 1–3 are implemented on the `feat/core-foundation` branch: project
foundation, async SQLAlchemy persistence and Alembic migrations, and the
guild-scoped RBAC service with slash-command role administration and enforced
managed-role hierarchy. Phase 4 has its initial moderation service and
durable case records in place. Phase 5 now has initial purge, reversible channel
lock/unlock, slowmode, confirmation-gated lockdown and emergency panic commands. Guild-only slash commands for warn, timeout, mute, kick, ban, softban,
case history, staff statistics and a bounded massban command are implemented.
Mute uses Discord's native timeout; massban is limited to five members and
requires confirmation by the requesting moderator. A separate mute-role
workflow, multi-staff massban approval, integration tests, and live database
migration verification remain outstanding. Channel-management integration
testing and production migration verification also remain outstanding.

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
Moderation/role/channel staff-action correlation, retention controls, audit export,
and live Discord integration verification remain future work.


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


## Phase 9 progress — Role lifecycle

Initial Discord role lifecycle support is implemented in migration `0009_role_lifecycle`:
- One configurable autorole per guild, applied to new human members.
- Persistent reaction-role mappings handled through raw reaction add/remove events.
- Temporary Discord role grants with a 1-minute to 30-day duration and durable expiry records.
- A background expiry worker resumes after bot restarts and retries when Discord role removal fails.
- Role hierarchy and Manage Roles checks are enforced; bots and the server owner are excluded from automatic assignment.
- English-only prefix commands are grouped under `roles` and require `roles.manage`.

All role lifecycle configuration requires the Calypsa `roles.manage` permission. Migration and runtime deployment must complete before these features work against the live database. Button-based self-roles, multiple autoroles, and cross-replica worker coordination remain future improvements.
