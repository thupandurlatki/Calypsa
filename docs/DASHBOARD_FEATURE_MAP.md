# Calypsa Dashboard Feature Map

Updated: 2026-12-24

This document distinguishes features that are already operable from features that still need a bot-side execution bridge. A deployed frontend is not considered complete merely because the API service is deployed.

## Available in the dashboard

The signed-in dashboard currently provides:

- Discord OAuth sign-in, managed-server discovery, workspace selection and logout.
- Per-server Calypsa enable/disable controls.
- Security configuration for raid protection and anti-nuke thresholds, honeypot and alert-channel settings.
- Calypsa RBAC roles, permission assignments and member assignments, with server-side permission enforcement.
- AutoMod settings, keyword/domain rules and rule enable/disable operations.
- Moderation case history, filters and CSV export.
- Audit history, filters, pagination and CSV export.
- Configuration backups: create, verify, list and compare a backup against current server configuration.
- Additive configuration restore with checksum verification, conflict detection, an actor-bound one-time authorization token, an expiry and a typed final confirmation.
- Scheduled Discord messages: create a scheduled send, require independent staff approval, review requests, cancel eligible jobs, retry eligible failed jobs and resolve ambiguous delivery outcomes.
- Massban approvals: submit up to five member IDs for independent review, inspect target-by-target results, reject requests or approve them for execution by the live bot worker. Requesters cannot review their own request; approvals require both `moderation.massban.approve` and `moderation.ban`.
- Private moderation case notes: read and add staff-only notes to cases; creation is audit-logged without copying the private note body into audit details.
- Carl-bot-style role panels: choose a text/announcement channel and assignable Discord roles from live Dashboard pickers; publish reaction, button and dropdown panels; choose whether members can collect multiple roles or only one role from a panel. Reaction embeds include an emoji-to-role legend. The Dashboard validates labels, distinct roles and unique reaction emojis before publishing; button/dropdown emojis remain optional. Panel mappings persist in PostgreSQL, and panel creation/deletion plus member role selections are audit-logged. The live bot handles persistent component and reaction interactions with role-hierarchy checks.

The new backup and scheduled-message controls are loaded only when an operator opens the Operations Center. Every API call rechecks the signed-in Discord session, OAuth server access and the relevant Calypsa RBAC permission. Message payloads are not returned wholesale by the scheduled-job list; only a bounded preview is exposed.

## Important execution boundaries

Some Calypsa features operate on live Discord objects through the bot process. The standalone dashboard API does not own a connected discord.py client. These controls must not be presented as working web actions until a secure API-to-bot command path, result handling and audit trail have been implemented.

The following areas still require that integration work:

- Live moderation actions: warn, timeout/mute, kick, ban, softban, warning escalation and moderation blacklist management.
- Channel operations: purge, lock/unlock, slowmode, unlock-all and full/slow/disable lockdown modes.
- Direct massban bypass without independent approval remains bot-command-only; the dashboard intentionally uses the safer two-person approval path.
- Deleted-channel/role recovery: snapshot browsing can be read-only, but restoration needs the bot to recreate Discord resources and verify the resulting state.
- Community workflows: polls, suggestions, reports, AFK, tickets and giveaways.
- Advanced role lifecycle administration outside published self-service panels, including autorole configuration and temporary-role expiry management.
- Voice testing and voice-session controls.
- Audit notification routing, retry/inspection and reliability-alert configuration beyond the history already displayed.
- Additional moderation and security configuration such as mute-role setup, warning policy, quarantine and allowlist management.

These are not represented by inert buttons. They remain bot-command workflows until the relevant dashboard endpoint can invoke or enqueue a validated bot operation and return its final status.

## Permission mapping

The Operations Center uses the existing permission catalog:

| Dashboard operation | Required permission |
| --- | --- |
| Create/list/preview/restore configuration backups | `backup.manage` |
| Manage all scheduled jobs and resolve delivery states | `automation.manage` |
| Create an immediately queued scheduled message | `automation.schedule` |
| Submit a scheduled message for staff approval | `automation.schedule.request` |
| Review another member's scheduled-message request | `automation.schedule.approve` |
| Read private moderation case notes | `moderation.case.view` |
| Add a private moderation case note | `moderation.case.note` |
| Submit a massban request | `moderation.massban` |
| Review and execute another member's massban request | `moderation.massban.approve` and `moderation.ban` |
| Publish and delete reaction-role, button and dropdown panels | `roles.manage` |
| Read private moderation case notes | `moderation.case.view` |
| Add a private moderation case note | `moderation.case.note` |
| Submit a massban request | `moderation.massban` |
| Review another member's massban request | `moderation.massban.approve` plus `moderation.ban` to approve and execute |

Schedule approval is a separate decision from request creation. A requester cannot approve their own request. Delivery-unknown jobs are not silently retried: an operator must explicitly mark delivery as completed or accept the duplicate-delivery risk before requeueing.

## Deployment verification

Dashboard and API are separate Railway services that build from the same Git branch. The bot is a third service and must also be healthy for bot-backed features to execute. Each release should verify all three deployments, check API readiness and exercise the bot startup path; a green Dashboard deployment alone does not prove that Discord commands or bot-side execution are healthy.


### Extended-operation safety

Scheduled and extended Discord actions use the durable job boundary where asynchronous execution is required. Role-panel publication uses the private bot token on the API service, validates the target channel and each role against Calypsa's Manage Roles permission and role hierarchy, then persists the mappings. Self-service role grants are processed by the live bot and revalidate the panel mapping, member, bot permission and role hierarchy before changing roles.


### Latest additions

The extended Dashboard also covers ticket setup and closure, moderation statistics, warning escalation policy, mute-role configuration, moderation blacklist and security allowlist management. Ticket closure preserves the bot's transcript/archive and permission checks before scheduling Discord channel deletion.
