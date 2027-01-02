# Calypsa Dashboard Feature Map

Updated: 2026-12-31

This document records the user-visible scope of the deployed Dashboard frontend, its API-backed operations, and the remaining bot-only execution boundaries. A feature is listed as available only when the deployed UI and a server-authorized API path exist.

## Available in the dashboard

The signed-in dashboard currently provides:

- Discord OAuth sign-in, manageable-server discovery, server selection, workspace loading and logout.
- Per-server Calypsa first-run initialization and enable/disable controls. A guild without a settings row can be initialized from the Dashboard by a security.manage user; creation is audit-logged.
- Security settings for raid protection, anti-nuke thresholds, honeypot and alert-channel configuration.
- Calypsa RBAC roles, permission grants/revocations and member assignments, with server-side permission enforcement. New grants are restricted to the canonical registered permission catalog; unknown legacy rows remain visible for deliberate cleanup.
- AutoMod settings, keyword/domain rules and rule enable/disable operations.
- Moderation case history, filters and CSV export.
- Audit history, filters, pagination and CSV export.
- Configuration backups: create, verify, list and compare a backup against current server configuration.
- Additive configuration restore with checksum verification, conflict detection, an actor-bound one-time authorization token, expiry and typed final confirmation.
- Scheduled Discord messages: create a scheduled send, require independent staff approval, review requests, cancel eligible jobs, retry eligible failed jobs and resolve ambiguous delivery outcomes.
- Massban approvals: submit up to five member IDs for independent review, inspect per-target results, reject requests or approve them for execution by the live bot worker. Requesters cannot review their own request; approvals require both `moderation.massban.approve` and `moderation.ban`.
- Private moderation case notes: read and add staff-only notes to cases. Note creation is audit-logged without copying the private note body into audit details.
- Carl-bot-style role panels: choose a text/announcement channel and assignable Discord roles from live Dashboard pickers; publish reaction, button and dropdown panels; choose multi-role or one-role-at-a-time selection; inspect and delete published panels. Mappings persist in PostgreSQL, panel management and member role selections are audit-logged, and the live bot revalidates panel/member/bot hierarchy, current elevated Discord permissions and the stored channel binding against the incoming interaction before every assignment. Reaction, button and dropdown changes for the same member/panel are serialized, re-read persisted panel mappings after acquiring the lock and use a fresh Discord member snapshot, preserving one-role-at-a-time behavior under concurrent interactions and rejecting queued events for panels that were deleted. If a role is made privileged after publication, members cannot self-assign it but can still remove an existing assignment. The Dashboard validates non-empty labels, distinct role assignments and unique reaction emojis before publishing; the API independently enforces the same normalized Unicode/custom-emoji identity checks for direct callers and accepts only guild text/announcement channels for panel targets. Panel creation first posts an inert placeholder, persists the mappings under the cross-service exclusive lock, and only then activates components/reactions, so fast member interactions cannot arrive before their mappings exist (Part 626). Button/dropdown emojis remain optional.

### Extended Management

After selecting a server, an operator can open **More server controls** to access the following permission-gated controls. The panel loads data for the selected server and discards late responses from a previously selected server.

- **Community management:** configure suggestion/report destinations, welcome/leave/boost announcements and optional welcome DMs; edit supported welcome placeholders; configure ticket category/staff/transcript settings, with persisted values loaded for the selected guild before editing; queue polls and giveaways; review suggestions; update report statuses; inspect tickets, polls, giveaways and AFK records; queue closure for an open ticket; browse a guild-scoped paginated Dashboard ticket inventory with all/open/closed/other status filters and an optional opener-ID filter; inspect only ticket ID, channel, opener, status, closer, timestamps and a transcript-available flag (never transcript content). The existing bot-only ;ticket list [limit] [page] [member] or /ticket list and ;ticket history [limit] [page] [member] or /ticket history commands remain available with their own navigation. View accurate guild-scoped open/closed/other-status ticket and active/inactive panel counts directly in Extended Management; the existing `;ticket stats` or `/ticket stats` command remains available and returns the same aggregate-only counts without loading ticket or transcript content. Closed-ticket channel cleanup retry remains a bot-only, staff-confirmed command (`;ticket finalize <ticket_id>` or `/ticket finalize`); it is available only for already-closed tickets whose automatic channel deletion failed, uses actor-bound confirmation, revalidates current staff membership/RBAC and Manage Channels at click time, and preserves the ticket record/transcript. The Dashboard provides a guild-scoped persistent ticket-panel lifecycle under Community management, protected by `community.manage`. Operators can publish to a selected text channel after ticket category/staff configuration is complete, browse the newest-first inventory with Previous/Next pagination and `all`/`active`/`inactive` filters, open the original Discord message, and deactivate active panels. Publishing uses `POST /api/v1/guilds/{guild_id}/community/ticket-panels`: it posts an inert placeholder once, persists the message binding as inactive, activates the persistent button only after the row exists, then marks the row active and records a metadata-only `ticket_panel_published` audit event. An ambiguous Discord POST is never automatically retried; operators are told to inspect the channel first. Failed component activation leaves the retained panel row inactive and best-effort removes components. Deactivation marks the row inactive before best-effort disabling the retained Discord button and records the existing metadata-only audit event. The database remains authoritative and the persistent button handler rejects inactive panels. Prefix/slash `;ticket panel` and `/ticket panel` and their deactivation commands remain supported. The full paginated, status-filtered inventory also remains available through `;ticket panels [limit] [page] [status]` or `/ticket panels [limit] [page] [status]`; staff responses include previous/next command hints when available, support an all/active/inactive status filter, and require the page-size `limit` to remain unchanged while navigating. Greeting settings are audit-logged without copying template bodies into audit details. The live bot delivers announcements on member join/leave and first server-boost transitions. This is the staff management surface, not a replacement for member-facing bot commands.
- **Role management:** configure/clear autorole, manage persistent member-role mappings that survive leave/rejoin, grant temporary roles, inspect existing temporary roles and legacy reaction mappings, and publish/delete reaction, button and dropdown role panels. The role/channel pickers use the API's current server role hierarchy and assignability checks, and the API revalidates the selected channel type so direct callers cannot target voice, category, forum or thread channels; the bot repeats the privileged-permission check at every member interaction so later role edits cannot turn a panel into an elevated self-assignment path.
- **Structure recovery:** inspect deleted channel/role snapshots, generate a read-only preview, obtain a short-lived actor-bound authorization and queue an additive restore after a typed confirmation. The live bot performs the Discord resource operation and records the result.
- **New-member quarantine:** inspect quarantine policy/records, queue configuration or disable actions, and queue release of an active record.
- **Audit notification operations:** inspect delivery statistics and failed notifications, configure the audit channel/notification state/history retention, explicitly retry a failed notification, configure reliability-alert enablement plus a 60–86,400 second cooldown (Part 759), and inspect the read-only alert reservation state/age/lease (Part 760). Alert tuning has a separate save path from destination/retention settings; the Dashboard does not reclaim reservations.
- **Moderation policy and blacklist:** configure warning escalation, set the role-based mute role, and add/remove join-blacklist entries.
- **Security allowlist:** inspect and add/remove trusted members used by security detections.
- **Voice support:** inspect the worker voice-runtime report and queue the two-second DAVE/Opus loopback test.
- **Extended bot job queue and moderation statistics:** inspect the status of queued extended operations and view completed/partial moderation statistics.

The backup and scheduled-message controls are loaded only when an operator opens the Operations Center. Extended Management loads only when opened. Every protected API call revalidates the signed-in session, OAuth guild access and the relevant Calypsa RBAC permission. Mutations that need the Discord bot are queued through durable jobs; the standalone API does not pretend it owns a connected discord.py client.

## Important execution boundaries

The following actions are still bot-command workflows and should not be shown as completed web actions:

- **Live member moderation:** Extended Management can queue one confirmed warn, timeout, kick, ban or softban for a single member when the operator has the matching action-specific Calypsa permission. The API only creates a durable `moderation_action` job; the bot worker revalidates current operator/target membership, Discord permissions, role hierarchy, exemptions and Calypsa RBAC through the existing `ModerationService` before any Discord effect. External-effect start markers, one-attempt execution and unknown-outcome quarantine prevent blind retries. The Dashboard also exposes moderation history, case notes, policy configuration, blacklist management and the two-person massban approval workflow. Existing prefix/slash commands remain available.
- **Channel management:** Dashboard users with `channels.lockdown` can queue full-server lock, server-wide slowmode and disable/restore with exact typed confirmation. Operators with the matching per-channel permissions can also queue lock/unlock, ordinary slowmode and text-channel purge (up to 100 messages with exact typed confirmation). Purge and global lockdown remain available through bot commands as well; the live bot rechecks current membership, Calypsa RBAC and Discord permissions before execution.
- **Direct massban bypass:** direct execution without independent approval remains bot-command-only. The Dashboard uses the safer review/approval path.
- **Member-facing community actions:** submit suggestions/reports, set/clear AFK, open a ticket and participate in polls/giveaways remain member-side Discord interactions/commands. The Dashboard provides the staff/configuration and inspection tools listed above.
- **General Discord role administration:** Extended Management can queue safe Discord role creation and confirmed single-member role assignment/revocation for operators with `roles.manage`. The bot re-fetches the operator, target, bot and live role inventory; rechecks Calypsa RBAC, Discord Manage Roles and role hierarchy; rejects owner/bot targets, @everyone and managed/out-of-hierarchy roles; serializes role changes; and writes metadata-only audit events. Uncertain outcomes are quarantined rather than replayed. The Dashboard does not expose role deletion, permission bitfields, role positioning or bulk member assignment. Existing autorole configuration, temporary-role grants and published self-service role panels remain available.
- **Full voice session control:** the Dashboard provides runtime diagnostics and a loopback test, not interactive voice-channel session management.
- **Advanced audit reliability controls:** reliability-alert configuration beyond what the panel currently displays remains outside Extended Management.

These are not inert buttons. They remain bot-command workflows until a secure, audited Dashboard-to-bot operation and result path is implemented for the specific action.

## Permission mapping

Every API operation also validates the authenticated Dashboard session and the operator's OAuth access to the selected Discord server.

| Dashboard operation | Required Calypsa permission |
| --- | --- |
| Security settings, structure recovery, quarantine and security allowlist | `security.manage` |
| RBAC role/permission/member management | Dashboard RBAC management authorization |
| AutoMod configuration | `automod.manage` |
| Moderation case history and staff statistics | `moderation.case.view` |
| Read private moderation case notes | `moderation.case.view` |
| Add private moderation case notes | `moderation.case.note` |
| Create/list/preview/restore configuration backups | `backup.manage` |
| Manage all scheduled jobs and resolve delivery states | `automation.manage` |
| Create an immediately queued scheduled message | `automation.schedule` |
| Submit a scheduled message for staff approval | `automation.schedule.request` |
| Review another member's scheduled-message request | `automation.schedule.approve` |
| Submit a massban request | `moderation.massban` |
| Review and approve another member's massban request | `moderation.massban.approve` and `moderation.ban` |
| Community settings, suggestion/report review, giveaways and ticket operations | `community.manage` |
| Queue a poll | `community.poll` |
| Configure autorole, temporary roles and role panels | `roles.manage` |
| Read audit history and delivery status | `logs.view` |
| Configure audit delivery/history settings and retry failed notifications | `logs.manage` |
| Configure warning escalation | `moderation.warning_policy.manage` |
| Configure the role-based mute role | `moderation.mute_role.manage` |
| Manage the moderation blacklist | `moderation.blacklist.manage` |
| Run voice diagnostics and queue the loopback test | `voice.test` |

The scheduler and extended job list remain guild-scoped. Review decisions are separate from request creation, requesters cannot approve their own requests, and delivery-unknown jobs are never silently retried. An operator must explicitly resolve an ambiguous delivery or accept the duplicate-delivery risk before requeueing.

## Deployment verification

Dashboard frontend, Dashboard API and the Discord worker are separate Railway services. A Dashboard build alone does not prove that bot-backed features execute. Each release should verify all three deployments, API readiness, the bot's startup path and the durable job worker. PostgreSQL remains the persistent source of configuration, job state, role-panel mappings, audit history and recovery records.

## Extended-operation safety

Scheduled and extended Discord actions use the durable job boundary where asynchronous execution is required. Role-panel publication uses the private bot token on the API service, validates the target channel and each role against Calypsa's Manage Roles permission and role hierarchy, then persists the mappings. Self-service role grants are processed by the live bot and revalidate the panel mapping, member, bot permission and role hierarchy before changing roles.

## Latest additions

- Ticket setup/closure, moderation statistics, warning escalation policy, mute-role configuration, moderation blacklist and security allowlist management are available in Extended Management.
- The selected-server state of Extended Management is reset on server changes. In-flight reads from a previous server cannot repopulate the active server's controls (Part 608).
- Transient read-only requests have bounded retry/backoff; mutation requests are not replayed automatically, and Retry-After responses are left to the server's policy (Part 610).

- Reaction-role API routes accept only guild text and announcement channels, independently of the Dashboard picker (Part 621).
- The live bot rejects button, dropdown and reaction-role selections unless the persisted panel mapping belongs to the actual Discord message channel (Part 622).
- Per-member role-panel selections share one lock across reaction, button and dropdown interactions; member roles are refreshed after acquiring the lock before unique-mode changes (Part 623).
- Persisted role-panel mappings are revalidated after a member acquires the selection lock, so queued interactions cannot rely on panel data deleted while they were waiting (Part 624). The bot now holds a PostgreSQL shared transaction advisory lock through role changes while Dashboard panel deletion takes the matching exclusive lock to remove the mappings and commit; only then does it delete the Discord message. If Discord cleanup fails, the remaining message is inert because its mappings are already gone (Part 625).
- Dashboard panel deletion uses the same PostgreSQL advisory lock key as bot-side interactions: member selections take shared locks, and panel deletion takes an exclusive lock (Part 625).
- Role-panel creation publishes an inert placeholder first, persists mappings while holding the matching exclusive panel lock, then activates controls/reactions before releasing the lock (Part 626).
- Role-panel publication cleanup also handles request/task cancellation after Discord activation: database mappings roll back and the partially published Discord message is removed on a best-effort basis (Part 627).
- Regression coverage now exercises cancellation through the authenticated Dashboard API route at both message activation and reaction seeding. It asserts uncommitted mappings are rolled back, the partial Discord message is deleted on a best-effort basis, and cancellation is re-raised even when Discord cleanup fails (Part 629).

- Cleanup interruption is also handled: if a second task cancellation arrives during the compensating Discord DELETE, the Dashboard API logs the cleanup interruption and preserves the original cancellation; any leftover message remains inert because its mappings were rolled back (Part 630).

- Cancellation regression coverage now includes rollback during mapping flush before Discord activation and cleanup failures from HTTP errors, unexpected runtime exceptions and repeated task cancellation; all preserve the original request cancellation (Part 631).

- Dashboard panel deletion retries the idempotent Discord message DELETE once when the request is cancelled after mapping removal commits, then propagates the original cancellation; a failed retry is logged while the panel remains inert because its mappings are gone (Part 632).

- A dedicated PostgreSQL integration test now exercises cancellation after role-panel mappings and the creation audit event are flushed, proving through a fresh session that both roll back on PATCH/PUT cancellation and the partial Discord message receives a compensating DELETE (Part 633).

- A PostgreSQL integration test now proves that cancellation during Dashboard panel deletion still leaves the authoritative mapping removed and one deletion audit event committed; it also verifies the idempotent Discord DELETE retry when the first request is cancelled (Part 634).

- If Discord message removal fails after panel mappings are deleted, the Dashboard can retry its delete action using the original deletion audit record to recover the channel ID; retry does not add another audit event, and the disabled message remains unable to assign roles (Part 635).

- The Dashboard role-panel list keeps a panel and its Delete panel action visible after the API reports that mapping removal succeeded but Discord message cleanup failed; operators can explicitly retry the idempotent delete from the same UI (Part 636).

- When Discord cannot remove a message after panel mappings have been disabled, the error now tells the operator to retry Delete panel first and manually delete the Discord message only if Discord remains unavailable (Part 637).

- PostgreSQL coverage now exercises the complete deletion recovery chain: cancellation during the first Discord DELETE, failed in-handler retry, and a later Dashboard retry that succeeds using the committed deletion audit record without recreating panel mappings or duplicating its audit event (Part 638).


- If Discord rejects panel activation and also cannot remove the temporary placeholder, the API now returns the channel and message IDs with explicit manual-cleanup guidance. The creation transaction rolls back, so the leftover placeholder is inert and has no role mappings (Part 639).


- Published role panels in Extended Management now include a direct, safe "Open in Discord" jump link to the exact channel/message. Malformed IDs are not turned into external links (Part 642).


- The bot's per-member/per-panel interaction lock now retains its registry entry while either a role-selection task holds it or waits for it. The entry is removed after the final holder/waiter exits, including cancellation, preventing an unlocked-but-queued waiter from being separated from later interactions (Part 643).


- Role lifecycle inspection now caps the number of published panels rather than applying a combined 100-row cap to panel options and legacy mappings. All options belonging to each of the newest 100 panels are returned together; up to 100 legacy mappings remain independently visible (Part 644).


- The separate legacy role-mapping query continues to hide every Calypsa-internal `__calypsa_` namespace, including unrecognized future prefixes, so internal panel rows cannot leak into the legacy list (Part 645).


- Extended Management now exposes permission-gated per-channel lock/unlock and text-channel slowmode controls. Requests enter the durable `channel_action` queue, are audit-logged, are not automatically replayed and are rechecked by the live bot against current member presence, Calypsa RBAC and Discord Manage Channels permissions (Part 646).


- Dashboard purge requires the exact phrase `PURGE {amount}` at both the UI and API boundaries. A Discord-side purge rejection with uncertain partial deletion is recorded as `delivery_unknown` and is never automatically retried (Part 647).


- Server-wide full/slow/disable lockdown is available in Extended Management for `channels.lockdown` users with exact phrases `LOCKDOWN FULL`, `LOCKDOWN SLOW {seconds}`, and `LOCKDOWN DISABLE`. The single lockdown permission authorizes the underlying bulk lock/unlock/slowmode operations while Discord Manage Channels is still checked per channel (Part 648).

- Channel lock, unlock, slowmode, purge and bulk lockdown jobs whose Discord-side outcome is uncertain are recorded as `delivery_unknown` and are not automatically replayed. Unexpected transport or persistence errors after a channel-action handler starts are also treated as unknown. Slowmode uncertainty creates a dedicated audit event; operators must inspect actual channel state before manually resolving an operation (Part 649).

- Expired worker leases for any registered external-effect job are now moved to `delivery_unknown` after the durable side-effect marker is set. They are excluded from automatic re-claim even when attempts remain; jobs that never crossed the marker can still be recovered (Part 650).

- Explicit terminal external-action rejections now transition directly to `failed` even when a job has unused attempts; only classified non-terminal failures remain retryable. Ambiguous side effects still stay `delivery_unknown` (Part 651).

- The Scheduled Jobs panel now uses message-specific "Mark delivered"/duplicate-risk actions only for `send_message`; all other ambiguous external actions use "Mark applied" or "Retry (verified not applied)" with action-specific confirmation tokens. The scheduler rejects resolution actions that do not match the job type, and the prefix `schedule resolve` syntax communicates the same choices (Part 652).

- Poll and giveaway creation jobs that fail unexpectedly after the Discord announcement side effect are now recorded as `delivery_unknown` and are not automatically retried. Operators must inspect the target channel before resolving the job; preflight validation failures remain terminal (Part 654).

- Ticket-close jobs with uncertain Discord deletion results now enter `delivery_unknown`. A verified-not-applied retry resumes from the persisted closed ticket without reposting the transcript; an already deleted channel can be marked applied (Part 655).

- Scheduled moderation jobs that receive `ModerationOutcomeUnknown` now remain `delivery_unknown`, preserving the operator inspection gate instead of showing a generic Safe retry. Definite validation and rejected-action failures remain terminal (Part 656).

- Partially completed softban actions now use a dedicated `ModerationPartialOutcome` review signal. Scheduled softban jobs stay `delivery_unknown`, retain the audit trail and do not show the generic Safe retry until staff reconcile the member's ban state (Part 657).

- Timed role-mute and role-unmute operations now raise `ModerationPartialOutcome` when Discord cannot confirm a role mutation. Their existing case, audit and expiry/cleanup records are retained for manual reconciliation (Part 658).
- Prefix and slash moderation commands now distinguish definite denials from unknown and partially completed Discord outcomes, warning staff to inspect the member's Discord state and linked case before retrying (Part 659).
- **Part 660:** Self-service reaction, button and dropdown selections now calculate the final member role set and apply it with one Discord member edit rather than separate add/remove calls. Existing roles outside the panel are retained; exact add/remove audit details, per-member serialization, the PostgreSQL panel lock, RBAC and role hierarchy checks are preserved.
- **Part 661:** Legacy reaction mappings cannot be attached to messages already owned by a reaction-role panel. Their writes serialize against panel publication/deletion, and ambiguous legacy/panel emoji matches fail closed instead of selecting an arbitrary role. Existing Dashboard role-panel UI, API contracts and RBAC remain unchanged.
- **Part 662:** Extended Management surfaces historical legacy-reaction/panel-option collisions with the exact message, emoji and both role IDs, and points operators to the existing Remove mapping action. Detection uses the normalized Unicode/custom-emoji identity shared with panel validation; no schema or migration is required.
- **Part 663:** Conflict detection is independent of the 100-row legacy mapping preview. Older legacy mappings on the selected published reaction-panel messages are still checked, and only those that collide are appended for remediation; unrelated older rows remain outside the bounded preview.
- **Part 664:** Historical conflict detection now prefilters legacy rows in SQL using normalized Unicode candidates (including canonical and VS16 variants) and stable custom-emoji IDs before the existing Python identity check. This prevents unrelated legacy mappings on selected panel messages from being materialized; conflicts outside the 100-row preview remain visible without changing the API contract or Dashboard controls.

- **Part 665:** Historical reaction-role conflict resolution now indexes normalized `(message, channel, emoji)` identities once and resolves candidate legacy rows with keyed lookups. Multiple older conflicting mappings remain individually removable without an O(legacy rows × panel options) scan; the API contract, permissions and existing Dashboard controls are unchanged.

- **Part 666:** Added a regression for a historical legacy row whose message ID and emoji match a published panel but whose stored channel ID differs. The Dashboard conflict index correctly keeps it out of the conflict/remediation list; message/channel identity isolation and existing API fields remain unchanged.

- **Part 667:** Welcome/leave/boost message templates are configured per server in Extended Management. Text/announcement channel IDs are validated against Discord and the active guild, template size is capped at 1,500 characters, welcome DMs are optional, bot joins are excluded by default, and only an explicit member placeholder can ping the event member. Settings changes are audit-logged without recording template bodies.

- **Part 668 — Invite Tracker:** Extended Management lists the most recent 50 join attributions with member ID, inviter ID, invite code, source and timestamps. Attribution is recorded durably and is guild-scoped. The API reports ambiguous or unavailable attribution without guessing an inviter; no invite codes are exposed in audit event payloads.

- **Part 669:** Extended Management adds a top-inviter leaderboard. Only confirmed single-invite-use increases contribute; ambiguous/unknown joins are excluded, and ties are ordered deterministically.

- **Part 671:** Recent invite activity reports account age at join and highlights accounts younger than seven full days. Unknown/future creation timestamps are shown as unavailable, and no automated moderation action is taken.

- Part 672 — Invite Tracker command parity: the bot exposes the same confirmed-attribution metrics through invites and invite-leaderboard on prefix and slash surfaces. Dashboard recent-join history and top-ten leaderboard stay guild-scoped and permission-gated through community.manage; no duplicate Dashboard form or new API route is needed.

- Part 673 — Help metadata now classifies `invites` and `invite-leaderboard` as Community commands in the dynamically generated prefix and slash help pages. No Dashboard route or UI change is required.

- **Part 674:** Extended Management configures live channel counters with bounded metric templates.
- **Part 675:** Extended Management manages safe literal-only custom commands and cooldowns.
- **Part 676:** Extended Management configures starboard destination, emoji and threshold; the bot maintains durable source projections.
- **Part 677:** Extended Management manages persistent sticky messages with per-channel debounce and safe replacement.


## Read-only information commands (Part 679)

- `serverinfo`, `userinfo`, `roleinfo`, `channelinfo` and `membercount` are Discord-side read-only commands available through both prefix and slash interfaces.
- They read public guild/member/role/channel metadata directly from Discord and do not create or mutate persistent configuration. There are intentionally no Dashboard forms or API write routes for these operations.
- Member totals use Discord's guild count; human/bot splits are shown only when the guild member cache is complete.


## Persistent member roles (Part 680)

- Extended Management → Role management exposes the per-guild persistent-role toggle and the count of stored member snapshots.
- The setting is opt-in and uses the existing `roles.manage` permission. Changes are stored through the authenticated Dashboard API and recorded in the audit history.
- Role snapshots are automatic on member departure and restore on rejoin. The Dashboard does not expose raw member role IDs or bulk export of the stored snapshot data.
- @everyone, managed roles, active temporary roles, roles at/above Calypsa's top role, and roles with sensitive administration/moderation permissions are excluded. Quarantined members are not given historical roles.


- **Part 755:** Staff ticket configuration inspection is available as a read-only, permission-gated bot command. It reports category, staff role, transcript destination and update metadata only; no ticket records/transcripts are exposed and no Dashboard/API mutation is added.



- **Part 757:** The open-ticket staff inventory command remains bot-only and now selects only ticket ID, guild ID, channel ID, opener ID, status and creation time. Private transcript and other omitted fields are protected with raiseload; no Dashboard/API action or transcript view is added. PR #329 is merged and production verification passed.



- **Part 758:** Dashboard massban exposes a separate, explicitly confirmed approval-bypass action only to users with `moderation.massban`, `moderation.massban.bypass_approval` and `moderation.ban` (guild owners follow existing owner RBAC). The API atomically creates a marked pre-approved request and queues the existing bot-worker job; the worker revalidates all three permissions and Discord Ban Members permissions. Normal requests still require independent review. PR #331 is merged and CI/Railway verification passed.

- **Part 759:** Extended Management exposes the existing per-guild audit reliability-alert toggle and cooldown (60–86,400 seconds). Current settings hydrate on server selection; a dedicated save path prevents unrelated destination/retention edits from resetting alert reservations. The API validates the cooldown strictly.

- **Part 760:** The audit operations panel surfaces the existing read-only reservation state and age versus lease duration, including expired/reclaim-eligible reservations. It does not add a reclaim action or change worker ownership.


- **Part 761:** Audit notification reliability statistics now calculate the oldest pending and processing queue timestamps in one guild-scoped SQL statement, reducing aggregate round-trips from five to four. Alert thresholds, statistics shape, timezone semantics and guild isolation remain unchanged. No Dashboard/API UI or contract change was required.


- **Part 762:** Audit notification reliability statistics now read status counts, top failure categories, attempt outcomes and pending/processing queue ages in one guild-scoped SQL statement. The empty-guild sentinel and window-function ranking preserve existing behavior; no Dashboard/API UI or contract change was required.


- **Part 763:** Extended Management → Audit notification operations now consumes the API's actual `stats.statuses` shape (fixing the stale top-level counter lookup) and displays pending/processing/failed/delivered counts, total volume, failure rate, oldest pending/processing ages, active reliability alerts, top failure categories and attempt outcomes. All telemetry remains read-only and guild-scoped under `logs.view`; retry/settings mutations remain gated by `logs.manage`. No API contract or database change is needed.


- **Part 763 production:** The Audit notification operations panel now renders actual nested status counters and the API's pre-existing reliability telemetry. It remains read-only under `logs.view`; existing retry/settings actions are still gated by `logs.manage`. PR #341 is merged and production verification passed.


- **Part 766 — Audit notification delivery diagnostics:** Extended Management exposes an on-demand expandable attempt history for each failed audit notification. The API requires `logs.view`, scopes the outbox row to the selected guild, caps attempt history at 20 and returns only delivery metadata (never the stored notification payload). Retry/settings mutations remain gated by `logs.manage`; diagnostic cache is cleared on guild changes. PR #349 is merged and production CI/Railway verification passed.


- **Part 767 — Audit diagnostics hardening (merged, deployed and verified):** The implementation limits failure categories to documented safe labels plus bounded HTTP status labels, normalizes unknown statuses/outcomes, validates diagnostic result/history shapes, supports ORM/mapping records, returns only the newest 20 attempts, and maps database errors to a generic 503 without exposing payloads or raw exceptions. PR #353 and CI passed; the changes shipped in the Part 773 production release and are live.

## Recent Dashboard management additions (Parts 783–788)

- **Part 783 — Ticket inventory:** Extended Management now offers guild-scoped paginated ticket inventory with status and opener filters, metadata-only details, and a transcript-available indicator. Transcript contents are never selected or returned by this inventory API.
- **Part 784 — Ticket configuration hydration:** Ticket category/staff/transcript settings hydrate from persisted values when a server is selected; the Dashboard avoids silently replacing existing settings with defaults.
- **Part 785 — Ticket/panel operation summary:** Extended Management surfaces accurate guild-scoped open/closed/other ticket counts and active/inactive ticket-panel counts without loading transcript bodies.
- **Part 786 — Live single-member moderation:** Operators with the action-specific moderation permission can queue one warn, timeout, kick, ban or softban action with typed confirmation. The API queues a durable job only; the bot worker revalidates live membership, RBAC, Discord permissions, hierarchy and exemptions. No mass moderation is exposed by this form.
- **Part 787 — Safe Discord role creation:** Operators with roles.manage can queue creation of a role with no permissions, no hoist and mentionability disabled. The bot rechecks current actor/bot state and duplicate role names before creating it.
- **Part 788 — Single-member Discord role assignment/revocation:** Operators with roles.manage can queue one role assignment or revocation for one member. The bot re-fetches operator/target/bot/roles, rechecks RBAC, Discord Manage Roles and actor/bot hierarchy, serializes role actions per guild and records metadata-only audit events. Already-satisfied state is a no-op; uncertain Discord outcomes are quarantined and never replayed. Role deletion, permission-bitfield editing, position editing and bulk targeting are not exposed.


- **Part 789 — Live searchable Discord role picker:** The existing `roles.manage`-protected role catalog now powers the single-member role assignment/revocation form. Extended Management loads it lazily and refreshes it on panel reopen/manual refresh, supports name filtering with a native accessible select, and displays role color and position. Only the selected role ID is submitted to the existing durable queue; catalog errors/empty results are isolated from other operations. No new write endpoint, bulk action, role deletion or permission/position editing was introduced.
