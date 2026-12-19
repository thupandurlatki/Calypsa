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

The initial foundation provides environment validation, a Discord client,
startup logging, and a minimal ping command. Database, migrations, automated
tests, CI, and feature modules remain future work.
