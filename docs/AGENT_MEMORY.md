# Calypsa Shared Agent Memory

Last verified: 2027-01-02
Primary development and Railway production source branch: `main`
Railway production environment: `production`

## Project
Calypsa is a modular multi-guild Discord management bot with a Python application, PostgreSQL persistence, a Discord bot worker, an API, and a web dashboard.

## Verified repository status
- The maintained default/development branch and Railway production source is `main`. The `feat/core-foundation` branch is an ancestor of `main`; a 2026-12-28 branch comparison confirmed `main` is 23 commits ahead and zero commits behind, with merge base at the former core-foundation tip. Do not deploy the stale feature branch.
- Its README reports Phases 1–13 implemented, Phase 14 Operational Observability Parts 1–14, Phase 15 Production Readiness through Part 463, and Phase 16 Release Verification through Part 789. Parts 767–789 are merged, CI-verified and deployed to Railway production; current source is 28e0ce9332138113e82885c76895cfb192a30f6b. Parts 720–726 include slash/prefix contract repairs, recovery safety, role/ticket audit parity and ticket transcript safety; Part 727 reconciles shared agent memory with verified Railway Agent and production state.
- The README describes prefix commands using `COMMAND_PREFIX`, default `;`.
- Local startup is documented as `python src/main.py`; migrations are managed with Alembic.
- Railway deployment guidance says to run the bot as a worker and configure `DISCORD_TOKEN` and `DATABASE_URL`.
- The repository README documents PostgreSQL, SQLAlchemy async sessions, Alembic migrations, RBAC, moderation, audit, AutoMod, quarantine, security monitoring, scheduled jobs, dashboard management, and extensive regression coverage.
- Part 703 serializes persisted-role add/remove operations with a shared PostgreSQL transaction-scoped advisory lock keyed by guild/member/role. Both mutations use the same SQLAlchemy AsyncSession transaction through the mutation/audit commit; CI and production deployment verification passed on 2026-12-28. Part 704 corrects PostgreSQL backup retention for B2's always-versioned S3 API by listing all object versions, counting noncurrent data against the storage cap, and deleting exact VersionIds only after full remote checksum verification. It passed the full CI matrix and was deployed to production on 2026-12-28; encrypted B2 backup uploads passed full remote download/SHA-256 verification.

## Verified Railway layout
Workspace: `thupandurlatki's Projects`
Project: `resourceful-rejoicing`
Environment: `production`
Services: `Calypsa Dashboard`, `Calypsa API`, `Postgres`, `Calypsa`.
A second project named `thorough-blessing` exists but currently has no services. Do not assume it is the production project.

## Durable development requirements
- Keep prefix and slash command behavior aligned wherever both interfaces are supported.
- Update dynamic help and usage text when command behavior changes.
- Review RBAC/permissions, audit events, tests, docs/roadmap, and service lifecycle integration for every affected feature.
- Keep bot-facing text in English.
- Inspect existing code and tests before changing anything; preserve unrelated work.
- Do not perform destructive database operations.
- Avoid paid Railway resources, paid model usage, recurring agent runs, or unnecessary compute. Check cost implications first.
- Production deployment is allowed after appropriate checks, but verify deployment success and service health before reporting completion.
- Never automatically retry ambiguous non-idempotent Discord actions.

## Railway Agent coordination status (verified 2026-12-30)
- Railway project automation `Calypsa PR review and integration checks` (automation ID `575ada66-06ae-4a68-9d8c-37a3c46e10c4`) is disabled. The connected MCP exposes `run_automation`, but running it starts a billable Cloud Agent task.
- The latest task records using Claude Sonnet 5.6 failed before useful agent execution with HTTP 402 `Agent usage limit reached`. The same limit is recorded on recent attempts; do not retry repeatedly or bypass it through Railway CLI/public API, create a paid VM, or change billing/plan settings.
- The latest application-code release on `main` is Part 747 commit `70db3e0bd71d2369357b35958d974b7411325a6f`; Railway production Bot `873932f6-8838-48e2-9b5f-2ca36991603a`, API `d6840e88-517d-47ba-a35f-d8bed51aefa2`, Dashboard `64fb2c7f-43ce-431c-9122-cc6a07b96c42`, and PostgreSQL `6127b4c1-fd8f-4807-91e6-023b75f6f1e8` all reached SUCCESS. API `/health/ready` returned HTTP 200 with `database=connected`; the Dashboard browser verifier saw `SERVER MANAGEMENT`; the Bot runtime verifier recorded zero `Traceback|Unhandled exception` matches over 60 seconds and runtime logs confirmed connection to 2 guilds. Railway logs confirmed Alembic applied `0071_community_poll_closure -> 0072_ticket_panels` during Part 745. Parts 746 and 747 required no migrations. Successful Gemini/Nemotron review workflows are per-PR advisory checks.
- Keep GitHub issue #172 open until a real Cloud Agent task successfully starts, reads `AGENTS.md`, `docs/AGENT_MEMORY.md` and `docs/AGENT_COORDINATION.md` from `main`, and demonstrates the GitHub issue/PR handoff protocol. Do not mark the acceptance criteria met based on task records that failed with HTTP 402.
- No billing/plan changes or CLI/API dispatch workaround were made during the 2026-12-29 reconciliation. Treat agent availability and cost as separate from the model catalogue; verify the actual task limit before any future run.
- Issue #172 is the sole pre-existing open project issue and remains blocked on Railway's Agent usage limit / successful task dispatch; issue #229 tracks this Part 727 documentation reconciliation.

## Important implementation notes
- The README documents massban as capped at five members, with independent staff approval by default and an explicit RBAC bypass permission.
- The README documents server-wide lockdown modes `full`, `slow`, and `disable`, and per-channel lock/unlock/slowmode.
- The README documents persistent audit history in PostgreSQL, with optional Discord channel notifications.
- The README notes some anti-raid detection windows are process-local and multi-replica deployments need a shared event store before relying on cross-replica thresholds.

## Context boundaries
This file is a shared project memory, not a copy of any user's private ChatGPT Memory or full conversation history. Do not add secrets, account identifiers, private conversations, or sensitive personal details. When uncertain, verify against code, tests, Railway state, or linked GitHub issues.


## Part 706 production closeout (2026-12-28)
- PR #182 merged as `7b62d1cd5bc6c16cfe865be62146bc76921e17c0` after all seven required CI jobs passed and Gemini/Nemotron advisory review completed successfully.
- Railway deployments for that commit: Bot `6e9e9581-215e-4aeb-a36b-7447e4783121`, API `723758d9-1360-4deb-bbca-ede5140e5f9b`, Dashboard `bb3200c4-817e-498f-9b85-933b730d4b9e`; all SUCCESS. PostgreSQL remained online.
- Bot startup logs show PostgreSQL backup scheduler initialization. Alembic informational lines appeared tagged as error in Railway's log metadata, but their message text was informational; no migration failure was observed.
- Part 706 is documentation-only. No runtime behavior, database state, or Railway resources were changed beyond normal GitHub-triggered app deployments. Issue #172 remains open pending real direct dispatch/adherence proof.

## Part 707 implementation handoff (2026-12-28)
- Issue #185 / PR #186: fix independent security alert cooldown preservation under event-window key eviction.
- Root cause: SecurityEventTracker.hit() evicted the least-recent event-window key and also removed the same key from _alert_expiry, prematurely resetting a still-active cooldown under key pressure.
- Implementation on branch fix/part-707-security-alert-cooldown-eviction: event-window eviction now mutates only _events; _alert_expiry retains its independent bounded-LRU lifecycle. Updated the existing prefix-security regression that encoded the old coupling and added focused tracker tests.
- No command, help, RBAC, audit semantics, Dashboard/API contract, schema, migration, dependency or service lifecycle changes. Anti-raid and anti-nuke remain alert-only.
- CI initially exposed the expected obsolete assertion in the existing prefix-security suite; it was corrected on the same PR branch. Final PR and push CI passed all seven jobs, and both Gemini and Nemotron advisory reviews found no actionable defect after confirming the existing independent cooldown-capacity guard.

## Part 707 production closeout (2026-12-28)
- PR #186 merged to main as 6d2ae8fa9892775504488c6e4b7e9dd16705ad17; issue #185 closed automatically.
- Validation: PR Tests run #52283149784 and post-merge push Tests run #52283560933 passed all seven jobs: Python 3.11/3.12/3.13, PostgreSQL restore integration, Dashboard build, security-quality and container builds. Gemini review run #52283149768 completed successfully; Gemini and Nemotron advisory reviews reported no actionable code findings. Nemotron's bounded-memory question was checked against the existing alert_ready() capacity guard and a direct independent-LRU-capacity regression was added.
- Railway production: Bot deployment c71fc094-4949-49a4-b7b9-9548f6325d98 SUCCESS and Discord login confirmed in logs at 2026-12-28 11:17:15 UTC; API deployment 54b35646-2814-4fa8-a474-3b92b0e00922 SUCCESS with /health/ready healthcheck; Dashboard deployment 7750f91b-da02-45b6-b07f-e3d0fc01bd61 SUCCESS with /health/ready HTTP 200; PostgreSQL deployment 6127b4c1-fd8f-4807-91e6-023b75f6f1e8 remains SUCCESS. Environment health reports all four services online, one replica each, zero warnings/criticals and zero recent failed deployments.
- Railway also continued to report removal/cleanup operations for older deployments from earlier releases in pendingWork; the current active deployments are healthy and these are not staged configuration changes. Recheck on the next operational audit.
- Cost: current/projected bill $0, credits balance $3.95, agent usage $0 and VM usage $0. No Cloud Agent, paid model, VM, Automation or CLI/API dispatch workaround was used.
- Compatibility: prefix/slash commands, dynamic help, RBAC, audit/incident semantics, Dashboard/API contracts, database schema/migrations and service lifecycle remain unchanged. No database records, backups, branches or services were deleted.


## Part 708 implementation and production closeout (2026-12-28)
- PR #188 merged to main as 21d6f3b4a52b7bb3dbd8dcfa0da4b71f7dc89b81. Root cause: _security_audit_actor() inspected only six newest Discord audit-log entries; during a burst, unrelated entries could push the matching actor beyond that cap. Lookup is now bounded at 20 while preserving the 15-second recency guard and existing permission/error handling.
- Regression tests in tests/test_security_audit_attribution.py verify actor discovery beyond the old cap and rejection of stale matches. No command, help, RBAC, audit schema, database, API/Dashboard contract, dependency or lifecycle changes; security response remains attribution-only.
- PR CI run #52288049403 and post-merge push run #52288470641 passed all seven jobs: Python 3.11/3.12/3.13, PostgreSQL restore integration, Dashboard build, security-quality and container builds. Gemini and Nemotron reviews found no actionable issues; no unresolved review threads.
- Railway production deployments from main: Bot dd310517-6f32-4c1c-b8ce-b1a4b9cbce79 SUCCESS; API 6a30546a-5185-4395-9ae3-dd8ff21cac1d SUCCESS; Dashboard c96d4e46-020f-407d-9899-77849126a1fd SUCCESS; PostgreSQL 6127b4c1-fd8f-4807-91e6-023b75f6f1e8 SUCCESS. Environment status: all four services online, one replica each, zero warnings/criticals, zero recent failures and no pending work. Bot logs confirm Discord login as Calypsa#3430, connection to two guilds, scheduled worker startup and successful encrypted PostgreSQL backup upload.
- Cost audit after deployment: current/projected bill $0, credits $3.95, agent and VM usage $0. No paid Cloud Agent, VM, Automation, or CLI/API dispatch was used. No database data, backups, branches or services were deleted.


## Part 709 implementation and production closeout (2026-12-28)
- PR #190 merged to main as `72ec3c34846eb863529b3dc4d890ed312866616e`. Root cause: `massban_execute` was registered as a worker handler but omitted from `EXTERNAL_EFFECT_JOB_TYPES`, bypassing the durable pre-side-effect marker and expired-lease ambiguity guard.
- Fix: classify approved massban execution as an external effect and add the job type to the existing expired-started-external-job lease regression matrix. Two-person approval and reviewer RBAC remain unchanged.
- Validation: PR Tests #52295315371 and post-merge push Tests #52297334969 passed all seven jobs (Python 3.11/3.12/3.13, PostgreSQL integration, Dashboard build, security-quality and container builds). Gemini review completed successfully; no actionable code findings were recorded.
- Railway deployment for Part709: Bot `5238f622-c6bf-4f52-a4af-ef8f3d25b5ea`, API `dd123e44-d79f-4a94-9faa-54c708bf008e`, Dashboard `45d4e15e-3533-46f9-8182-7a398f1c81ed` all reached SUCCESS; PostgreSQL remained healthy. These were superseded by the Part710/711 deployment below.
- No database records, backups, branches or services were deleted.

## Part 710 and Part 711 implementation and production closeout (2026-12-28)
- PR #191 merged to main as `71c27350942129d9ce305701cf96434713b3ffab`.
- Part710: the follow-up audit found that `_execute_approved_massban` translated every `MassbanApprovalError` into `SchedulerError`, even when the error arose after a target action and failed result persistence. Added `MassbanExecutionOutcomeUnknown` for execution-stage uncertainty; the worker preserves it and marks the scheduled job `delivery_unknown`. Ordinary approval/preflight `MassbanApprovalError` still becomes terminal `SchedulerError`. `massban_execute` is in both the external-effect and terminal/ambiguous failure classifications. Bidirectional registry parity is now regression-tested.
- Part711: Dashboard audit Apply/Clear/Refresh controls remain focusable while loading using `aria-disabled`; handler-level guards prevent overlapping requests; CSS gives the controls a matching busy appearance. A deferred-response test proves repeated activation cannot create duplicate requests, and the existing API-error test confirms focus remains on Apply.
- CI: PR Tests run #52303868602 and post-merge push Tests run #52304277842 both passed all seven jobs: Python 3.11/3.12/3.13, PostgreSQL restore/concurrency integration, Dashboard build, security-quality and container builds. Gemini review #52303868464 completed with no actionable findings. Nemotron's free-model quota was exhausted on the final review request; no paid fallback or credits were used. Earlier Nemotron findings were checked against the actual callers and handler guards and were either addressed by tests or found not applicable.
- Railway production deployments from main: Bot `a37cffcc-a43f-4d83-8528-00bb8343f890` SUCCESS; API `a5a919db-fd1d-462d-91f6-82874d850b4d` SUCCESS; Dashboard `88b13ded-6bf7-4191-b4a5-0632a2bb9963` SUCCESS; PostgreSQL remains SUCCESS. Environment status reports all four services online, one replica each, zero warnings/criticals and zero recent failed deployments. Bot logs confirm PostgreSQL connection, Discord login as Calypsa#3430, connection to two guilds and scheduled worker startup. API healthcheck succeeded; Dashboard `/health/ready` returned HTTP 200.
- Railway cost after deployment: current/projected bill $0, credits $3.95, resource usage $0.18, projected usage $0.24, agent/VM usage $0. No paid Cloud Agent, model, VM, Automation or CLI/API dispatch was used.
- Railway still reports removal cleanup for three older deployments from the previous release in `pendingWork`; the new active deployments are SUCCESS. These are platform cleanup operations, not changes to live configuration.
- Compatibility: no command/prefix/slash, help, RBAC, approval workflow, audit semantics/schema, database schema/migrations, API contract or service lifecycle changes. No database records, backups, branches or services were deleted.


## Part 712 production closeout (2026-12-28)

- PR #194 merged into main as 7620a16a6cc305e2cccaa87c48ac37de20b26d03; issue #193 tracks the finding and closeout.
- Root cause: scheduler failure diagnostics sanitized token-like strings and key/value secrets, but left credentials embedded in URI userinfo untouched. Those diagnostics are persisted to scheduled-job state and can be surfaced to operators.
- Fix: _safe_error() now redacts URI userinfo, including percent-encoded passwords, while preserving scheme, host, port and path. Tests cover PostgreSQL and Redis URLs and retain existing token/secret assertions.
- PR CI run #52306732995 passed all seven jobs; post-merge run #52307125888 passed all seven jobs. Gemini advisory review found no actionable findings. Nemotron's free-model review returned HTTP 429 due to the free daily quota; no paid fallback was used.
- Railway deployments triggered from main: Bot 89bf3cee-4e69-45bb-bd86-0c6c65e4390a SUCCESS; API d04647a2-692c-45ff-94d7-4a0b3ee5bd23 SUCCESS; Dashboard 4f3dbd63-23ea-4435-882e-72ee7daa73bd SUCCESS; PostgreSQL 6127b4c1-fd8f-4807-91e6-023b75f6f1e8 remained SUCCESS. Bot logs confirmed PostgreSQL connection, login as Calypsa#3430, two guilds, scheduler startup and a successful encrypted backup upload. API readiness succeeded; Dashboard /health/ready returned HTTP 200.
- Railway billing after deployment: current/projected bill $0; credits $3.95; resource usage $0.18; projected usage $0.24; Agent/VM usage $0.
- Compatibility: no commands, prefix/slash parity, help, RBAC, audit semantics, schema/migrations, API/Dashboard contracts or lifecycle hooks changed. No database data, backups, branches or services were deleted.

## Part 713 completed (2026-12-28)

- Finding: a delayed Dashboard guild-list refresh could override a newer server selection made while the request was pending.
- PR #196 merged as `ed6aae381d15348af6a9b8e4cf698ea971c2c4e4`.
- Fix tracks the latest selected guild and selection request generation, avoids reloading stale selection, and still clears selection when refreshed access is revoked.
- Deferred-response regression test covers selecting guild B while refresh for guild A is pending.
- Merged-main CI run #52313943118 passed. Current Railway production health reports Bot, API, Dashboard and PostgreSQL online (4/4, one replica each), zero warnings/criticals and zero recent failures.
- No command/prefix/slash/help, RBAC, audit persistence, API schema, database migration or service lifecycle changes.

## Part 714 completed (2026-12-28)

- Finding: five message-deletion paths in AutoMod, honeypot, sticky refresh, starboard threshold cleanup and starboard source cleanup passed unsupported `reason=` to `discord.Message.delete()`; discord.py 2.7.1 accepts only `delay`. Starboard source cleanup also failed to await `fetch_message()` before deletion.
- PR #199 merged as `772bed5222a88ca29226555f6736c7fe8b577c56`.
- Added strict-signature regression coverage for all five paths and verified starboard fetch-before-delete ordering.
- CI #52316541906 passed all 7 jobs; Gemini review #52316541896 found no actionable findings and Nemotron review completed successfully.
- Production Bot/API/Dashboard deployments succeeded; Bot connected to 2 guilds, scheduler started, encrypted backup upload succeeded; API healthcheck succeeded; Dashboard `/health/ready` returned HTTP 200.
- No commands, RBAC policy, audit schema, API/Dashboard contract, database schema or lifecycle behavior changed.

## Part 715 completed (2026-12-28)

- Finding: three existing prefix command callbacks contained double-escaped newline literals and displayed literal `\\n` in Discord responses: `case_notes_prefix`, `security_recovery_confirm_prefix`, and `schedule_requests_prefix`.
- PR #198 merged as `3370c24cfa061e40e561697e3e12da2f901ca2a0`.
- The corresponding slash-command responses in `command_parity.py` already used actual newlines and were unchanged; AST regression coverage was added in `tests/test_bot_commands.py`.
- CI run #52315034808 passed all 7 jobs; Gemini review run #52315034746 reported no actionable findings.
- Production Bot/API/Dashboard deployments from `3370c24` succeeded. Bot connected to 2 guilds, scheduler started, encrypted backup upload succeeded; API healthcheck passed; Dashboard `/health/ready` returned HTTP 200.

## Part 716 completed (2026-12-28)

- Documentation-only reconciliation of the Part 713 closeout after discovering stale pending status in README, roadmap, release checklist and shared handoff files.
- Tracking issue #201; this PR synchronizes the merge SHA, merged-main CI run and current Railway production health. No application code, database data, service configuration or Railway resources changed.
- Railway Cloud Agent attempts using `claude-sonnet-5-6` currently fail before agent work begins with HTTP 402 `Agent usage limit reached`. Do not repeatedly retry or raise usage limits without a separate cost review. The repository remains the shared durable project context.


## Part 717 completed (2026-12-28)

- Tracking issue #203; code PR #204 merged as `0028b719d146945774a90cea05d0e0041e1780bf`.
- Finding: SecurityEventTracker.alert_ready() previously evicted the oldest active cooldown when the bounded map was full. High-cardinality key churn could reset a still-active anti-raid, anti-nuke or honeypot alert suppression window.
- Fix: reclaim expired entries only; if all slots remain active, return False and suppress the new alert. Existing active cooldowns remain intact. Event-window LRU eviction remains independent.
- Caller audit: all three bot.py call sites treat False as no alert; honeypot message deletion occurs before the alert check and still returns True to block the offending message.
- PR CI #52322498184 and post-merge CI #52322925133 passed all 7 jobs. Gemini and Nemotron reviews succeeded.
- Railway Bot `8655f939-6f95-496a-b597-097dc058c0c2`, API `013ff2c9-55b9-4758-84c9-1178fee53bac`, Dashboard `1bd74021-c7b3-421a-821e-b5f2c2aba94a`, and PostgreSQL `6127b4c1-fd8f-4807-91e6-023b75f6f1e8` all SUCCESS; 4/4 online, one replica each, zero warnings/criticals, zero recent failures and no pending work.
- No command, RBAC, audit schema, database migration, API/Dashboard contract or lifecycle changes. No data, backups, branches or services were deleted.


## Part 705 historical record restored (2026-12-28)

- Original documentation PR #181, titled `docs: audit Railway Agent dispatch and production state (Part 705)`, merged as `f86613fb56aaaee29b8387af23c0cbfdcc09b4b4`.
- Verified main CI #3049, four Railway production services healthy, trial current/projected bill $0, credits $3.95 and Agent/VM usage $0. The available MCP registry could inspect models/tasks but could not launch a task; issue #172 remained open.
- The historical record was present in shared handoff notes but had been omitted from README, implementation roadmap and release checklist. Part 718 restores it; no runtime or infrastructure changes.

## Part 718 completed (2026-12-28)

- Tracking issue #206; docs PR #208 merged as `da482673663cf1810b6e54584edc6072037a55c9`.
- Restored the verified Part 705 record between Parts 704 and 706 in README, implementation roadmap and release checklist. Original PR #181 merged as `f86613fb56aaaee29b8387af23c0cbfdcc09b4b4`; its capability/production audit details were already present in shared agent memory/coordination.
- PR CI #52324662561 and post-merge CI #52325028758 passed all seven jobs. Gemini and Nemotron reviews succeeded.
- Railway Bot `f093e420-ebe8-4e0b-89a6-f2a3be58f96c`, API `8bc43c4a-a19f-40f8-92d8-5cf85e8c4aff`, Dashboard `423f2517-4b59-4f1e-81a0-c215f6dd87fa`, and PostgreSQL `6127b4c1-fd8f-4807-91e6-023b75f6f1e8` all SUCCESS; production health 4/4 online, one replica each, zero warnings/criticals and zero recent failures.
- No runtime code, database, secrets, Railway configuration or service resources changed. Issue #172 remains open because direct Railway Cloud Agent dispatch and instruction-adherence verification are still blocked by the Agent usage limit/tooling boundary.


## Part 719 completed (2026-12-28)

- Tracking issue #205; runtime fix is on main as `fa038307f9a0732fc4c07bbecdf5807da57c9ef3`.
- Finding: `/quarantine disable` passed raw `guild.id`/`actor.id` to `QuarantineService.disable()`, but the service requires `discord.Guild` and `discord.Member` objects. The prefix adapter already passed the correct objects.
- Fix: pass `guild, actor` from the slash adapter and add a regression guard. Preserve `automod.manage` RBAC, actor-attributed audit event, guild-scoped transaction lock, persistence and the existing response.
- Post-merge CI #52326944159 passed all 7 jobs; Gemini review succeeded. Railway Bot/API/Dashboard/PostgreSQL all SUCCESS, 4/4 online, one replica each, zero warnings/criticals and zero recent failures.
- No schema/migration/API/Dashboard/lifecycle changes. Issue #205 completed; no data, backups, branches or services were deleted.


## Part 720 completed (2026-12-28)

- Tracking issue #213; PR #214 merged as `b401b67b32f78e9cfc028a3b2173b8af31a43c29`.
- Finding: after Part 719 fixed slash adapter Guild/Member arguments, the slash callback still let `QuarantineError` escape unlike the prefix command and slash setup/release.
- Fix: catch `QuarantineError` and send the same actionable `Action denied: ...` response ephemerally. Preserve success response and service-side `automod.manage` RBAC, audit, transaction lock and persistence.
- PR CI #52328360880 passed all 7 jobs; Gemini review reported no actionable findings.
- Railway Bot `1b08d622-34ec-4857-8c47-7af12fb54456`, API `67e0b5b0-5166-4c05-a554-7080354115ff`, Dashboard `ee556a95-889b-412b-9eea-d822add78c93`, PostgreSQL `6127b4c1-fd8f-4807-91e6-023b75f6f1e8` all SUCCESS; 4/4 online, zero warnings/criticals/recent failures and no pending work.
- No schema/migration/API/Dashboard/lifecycle changes. Issue #213 completed; no data, backups, branches or services were deleted.


## Part 721 completed (2026-12-28)

- Tracking issue #215; PR #216 merged as `70d55290ddbd799cccff9b5327d5c93b6e97b7eb`.
- Finding: `/security allow remove` discarded the invoking actor and called `SecurityService.remove_allowlist(guild.id, member.id)`, but the service requires `guild_id, user_id, actor_id`; this caused `TypeError`.
- Fix: retain `actor` from `_context()` and pass `actor.id`; regression coverage added. Preserve `security.manage`, guild-scoped allowlist serialization, actor-attributed audit and persistence.
- PR CI #52329566279 and post-merge CI #52330062665 passed all 7 jobs; Gemini review found no actionable issues.
- No schema/migration/API/Dashboard/lifecycle changes. Issue #215 completed.


## Part 722 completed (2026-12-28)

- Tracking issue #219; PR #220 merged as `e9e6cedc86d1e0c6853c3b570cef29ec8d932030`.
- Finding: slash structure-recovery confirmation passed default `outcome_unknown=False` to `record_failure()` after external exceptions, making ambiguous create outcomes retryable. A lost Discord response could allow duplicate server resources.
- Fix: apply `recovery_outcome_is_ambiguous()`, pass `outcome_unknown`, preserve the recovering lock for uncertain outcomes and tell operators not to retry. Definite rejections remain available. Existing recovery reconciler/state machine preserved.
- PR CI #52330253898 and post-merge CI #52330736006 passed all 7 jobs; Gemini review found no actionable issues.
- Railway Bot `881da08f-5d46-4cc4-bf5f-0d869f860558`, API `3619618b-0041-4677-b070-854c0a79400c`, Dashboard `d29df9fa-7ef2-47e0-b332-456ad17adc8e`, PostgreSQL `6127b4c1-fd8f-4807-91e6-023b75f6f1e8` all SUCCESS; 4/4 online, one replica each, zero warnings/criticals/recent failures and no pending work.
- No schema/migration/RBAC/audit/API/Dashboard/lifecycle changes. Issue #219 completed; no data/backups/branches/services deleted.


## Part 723 completed (2026-12-28)

- Tracking issue #222; PR #223 merged as `01e384440d1b67a570df19a323ec33e29de80e01`.
- Finding: slash autorole-disable and reaction-role-remove adapters discarded the invoking actor ID while prefix adapters pass it, causing audit events to persist with actor_id=None.
- Fix: pass actor.id in both slash calls and add regression coverage. Preserve `roles.manage`, guild-scoped serialization, audit event types and persistence.
- PR CI #52331627170 and post-merge CI #52332247193 passed all 7 jobs; Gemini review found no actionable issues.
- Included in verified combined production deployment Bot `93dd887b-3d65-48a2-a98f-75000365a072`, API `8723d417-cd0f-48e9-9364-db97307f6ffd`, Dashboard `19bc7cf0-09b3-42fc-954a-edc437064fa3`, PostgreSQL `6127b4c1-fd8f-4807-91e6-023b75f6f1e8`; 4/4 online, zero warnings/criticals/recent failures.
- No schema/migration/API/Dashboard/lifecycle changes. Issue #222 completed.


## Part 724 completed (2026-12-28)

- Tracking issue #224; PR #225 merged as `6b84ebe2efe32851a50ad1a28d08d680807d9cb0`.
- Finding: slash ticket-open left newly created channels orphaned after message/DB failures, did not handle duplicate-open IntegrityError races, and omitted ticket_opened / ticket_channel_cleanup_failed audit events.
- Fix: defer interaction, clean up only the invocation-created channel, report races, audit failed cleanup with channel ID, and emit actor-attributed ticket_opened after persistence. Regression coverage added.
- PR CI #52333098634 and post-merge CI #52333604364 passed all 7 jobs; Gemini review found no actionable issues.
- Included in verified combined production deployment Bot `93dd887b-3d65-48a2-a98f-75000365a072`, API `8723d417-cd0f-48e9-9364-db97307f6ffd`, Dashboard `19bc7cf0-09b3-42fc-954a-edc437064fa3`, PostgreSQL `6127b4c1-fd8f-4807-91e6-023b75f6f1e8`; 4/4 online, zero warnings/criticals/recent failures.
- Preserve ticket permissions/ownership and DB constraints; no schema/API/Dashboard changes. Issue #224 completed.


## Part 725 completed (2026-12-28)

- Tracking issue #226; PR #227 merged as `189d535d4040238fb976401f67d3deb564acff75`.
- Finding: slash ticket-close omitted attachments/embeds, skipped unavailable archive destinations, closed the DB ticket despite archive failure and deleted the source channel. Prefix adapter already enforced archive-before-close.
- Fix: complete transcript serialization, idempotent transcript file, destination validation, archive-before-close, actor-attributed ticket_closed audit, then channel deletion; report deletion failure with channel ID.
- PR CI #52334102682 and post-merge CI #52334626598 passed all 7 jobs; Gemini review found no actionable issues.
- Railway Bot `93dd887b-3d65-48a2-a98f-75000365a072`, API `8723d417-cd0f-48e9-9364-db97307f6ffd`, Dashboard `19bc7cf0-09b3-42fc-954a-edc437064fa3`, PostgreSQL `6127b4c1-fd8f-4807-91e6-023b75f6f1e8` all SUCCESS; 4/4 online, one replica each, zero warnings/criticals/recent failures and no pending work.
- No schema/migration/API/Dashboard changes. Issue #226 completed.


## Part 726 completed (2026-12-28)

- Tracking issue #217; PR #228 merged as `26a313b3525a5696206e702f4e4ae6cac546d46a`.
- Ported shared `build_ticket_transcript()` into both prefix and slash ticket-close adapters; added helper tests for escaped @everyone/@here mentions, attachment metadata/URLs, embed payloads and long content.
- Added slash `ticket_channel_delete_failed` audit parity. Preserved Part 725 archive-before-close, marker idempotency and archive-failure protection. Also corrected ticket-open/ticket-close newline escaping.
- PR CI #52336180248 and post-merge CI #52336694292 passed all 7 jobs; Gemini review no actionable findings.
- Railway Bot `69a54902-28e7-45ad-a8ff-e9ca1074298c`, API `244bdfc0-2f8c-4003-8611-67811eead9c3`, Dashboard `53c391b3-e3b8-4ebd-9509-04207737cb87`, PostgreSQL `6127b4c1-fd8f-4807-91e6-023b75f6f1e8` all SUCCESS; 4/4 online, zero warnings/criticals/recent failures and no pending work.
- PR #218 closed as superseded without deleting its branch; issue #217 completed. No schema/migration/RBAC/API/Dashboard/lifecycle redesign.


## Part 727 completed (2026-12-29)

- Tracking issue #229; PR #230 merged as `77e61834f2bc1702a071b21173db36c74fa8c3a6`.
- Reconciled the README/roadmap/release-checklist counters and shared memory after Parts 720–726. Updated Railway Agent coordination notes to reflect the disabled PR-review automation and repeated Claude Sonnet 5.6 task failures with HTTP 402 `Agent usage limit reached`.
- PR CI #52398156349 and post-merge push CI #52398491897 passed all seven jobs: Python 3.11/3.12/3.13, PostgreSQL restore integration, Dashboard build, security-quality and container builds. Gemini PR review completed successfully with no actionable findings. Nemotron's free-model review path was rate-limited (HTTP 429) and was not retried with paid credits.
- Railway production deployments on the merged main commit: Bot `99fa75b1-b0a4-4612-b6a4-a28999618b5f`, API `109dc2fd-436c-46a9-9b98-3e67035fe2c6`, Dashboard `ea989713-778f-411d-8a0e-aaf9a25c676e`, PostgreSQL `6127b4c1-fd8f-4807-91e6-023b75f6f1e8`; all SUCCESS. Environment health: 4/4 online, zero warnings/criticals/recent failures, no pending work.
- Issue #172 remains open because no Cloud Agent task has successfully completed the shared-memory onboarding/handoff acceptance test. No paid dispatch workaround, plan/billing change, database mutation, data/backup deletion, branch deletion or service deletion was performed.


## Part 728 — Invite-fetch failure isolation (verified 2026-12-29)
- `_record_member_invite()` and `_sync_guild_invite_snapshots()` now include the Discord invite-fetch operation inside their existing best-effort exception handlers. A transient/unexpected invite fetch failure cannot escape into `on_member_join` and prevent subsequent blacklist, quarantine, role restoration/assignment or welcome handling.
- The existing `_invite_records()` normalization for Discord Forbidden/HTTP failures remains unchanged. A `None` result still returns without mutating or deleting invite snapshots. Confirmed-only attribution, ambiguous multi-use handling, monotonic usage snapshots and guild isolation are unchanged.
- Regression test: `test_invite_fetch_failure_does_not_escape_member_attribution_or_snapshot_sync`.
- PR #233 merged as `b92c9fc1df5cffdddfd1151d650972daaffbd652`; PR CI #52402367824 and post-merge CI #52402669164 passed 7/7 jobs. Gemini and Nemotron reviews both succeeded without actionable findings.
- Current production deployments: Bot `018bb28f-8ac6-458d-be95-83b0b36021fa`, API `f0baab75-a048-4bec-bc60-3510f06a88d0`, Dashboard `7712ff0f-b850-4c10-9b70-145aa0a7dba2`, PostgreSQL `6127b4c1-fd8f-4807-91e6-023b75f6f1e8`. All SUCCESS; 4/4 online; no warnings, criticals, recent failures or pending work. Bot runtime confirmed DB connection, Discord login, 2 guilds and scheduler startup; API readiness succeeded.
## Part 729 completed (2026-12-29)

- Tracking issue #235; PR #236 merged as `b96977181ea6c735ecb64bfd6ed4ee1e35179bb7`.
- Finding: `on_member_join` gated snapshot restoration but still called autorole and staff-managed persisted-role restoration when quarantine was active or screening failed. Autorole also lacked the shared member-scoped quarantine lock.
- Fix: gate all three role-reapplication paths on successful non-quarantined screening; make autorole acquire and hold `lock_persistent_role_restore()` through the Discord role edit. `Database.session()` closes the session on early returns and exceptions, releasing the transaction-scoped advisory lock.
- Regression coverage: quarantined autorole denial, lock lifetime through Discord role edit and member-join guard.
- PR CI #52521772184 and post-merge CI #52522183870 passed all seven jobs. Python 3.11/3.12/3.13 each passed 1,517 tests; 39 PostgreSQL-only cases were skipped in the unit-test matrix and covered by the PostgreSQL integration job. Gemini and Nemotron reviews found no actionable remediation.
- Production deployments: Bot `22b746ce-6344-4b8c-97be-e83cba2719f9`, API `9edd747a-52cb-497b-a646-6f46eb5b69b0`, Dashboard `a901529f-9997-4512-a1fd-6be9697b1f4e`, PostgreSQL `6127b4c1-fd8f-4807-91e6-023b75f6f1e8`; all SUCCESS. Environment health 4/4 online, one replica each, zero warnings/criticals/recent failures and no pending work. Bot runtime confirmed DB connection, Discord login, 2 guilds, scheduler and encrypted backup upload; API readiness succeeded; Dashboard `/health/ready` returned HTTP 200.
- No command/RBAC/audit/schema/migration/API/Dashboard contract changes. Issue #235 completed. No data, backup, branch, service or database content was deleted.


## Part 730 completed (2026-12-29)

- Follow-up audit of Part 729 found that missing quarantine role, missing Calypsa Manage Roles, or an unmanageable quarantine role caused `quarantine_if_new()` to write `quarantine_failed` but return `False`. The member-join handler then treated the screening as cleared and could continue role reapplication.
- Fixed by committing the existing audit event and raising `QuarantineError`; the existing `on_member_join` broad fail-closed boundary sets `quarantine_check_failed` and skips snapshot restore, autorole and staff-managed persisted roles. Definite Discord rejection and ambiguous outcomes retain their existing failed/unknown records.
- Regression coverage: missing role, missing Manage Roles, and role hierarchy; all assert no role assignment and preserved audit reason.
- PR #239 merged as `e1f02d7025de7ff5f636ad3ab10a0934ed94aac9`. PR CI #52528295590 and post-merge CI #52528621502 passed 7/7; Python 3.11/3.12/3.13 each passed 1,520 tests with 39 PostgreSQL-only tests skipped; PostgreSQL restore integration passed. Gemini and Nemotron reviews succeeded with no actionable findings.
- Code deployments: Bot `524f689d-f350-4475-af6f-9b5718682010`, API `dc90862b-539a-46a1-a3a2-41c2e2a6baed`, Dashboard `18bc3ef9-e747-41e2-966e-c66e19718b8b`, PostgreSQL unchanged. Docs PR #240 deployments: Bot `e812556d-5cfa-47a7-ace8-3ac36e10713e`, API `1c6ae18e-bc17-4724-ab06-e9ef6cde2089`, Dashboard `50511685-9a09-4986-a10e-128337d02b7d`, PostgreSQL unchanged; all SUCCESS. PR CI #52529488110 and post-merge CI #52529902206 passed 7/7; Gemini and Nemotron reviews succeeded. Final production state after Part 731 documentation reconciliation (PR #244): Bot `a7aa53e6-7147-45a9-a43b-f9d8ed11ac19`, API `9785cee6-48a2-4531-81f5-5268a2f595f7`, Dashboard `7f163376-8840-4d8b-98b9-f27cb3cf2a16`, PostgreSQL unchanged `6127b4c1-fd8f-4807-91e6-023b75f6f1e8`; all SUCCESS, 4/4 online, one replica each, zero warnings/criticals/recent failures, no pending work.
- No prefix/slash command, help, RBAC, audit schema, database schema/migration, API/Dashboard contract changes. No data, backup, branch, service or database content deleted.


## Part 731 completed (2026-12-29)

- Follow-up to Part 730 found that a Discord Forbidden or non-ambiguous 4xx during quarantine-role assignment committed a `failed` record and `quarantine_failed` audit event but returned `False`. The member-join handler could then mistake failed enforcement for successful screening and continue role reapplication.
- Fixed by raising `QuarantineError` after committing the failed record/audit event. The existing member-join fail-closed exception boundary suppresses snapshot restoration, autorole and staff-managed persisted-role restoration. Ambiguous outcomes remain `unknown`; successful assignment remains `active`; a later distinct join may retry while policy remains enabled.
- Regression tests cover Forbidden and definite 4xx responses and verify the persisted failed state and audit reason.
- PR #242 merged as `6a0e9233d8d8cad808ecf58ac1910d314afa3c01`; PR CI #52530046540 passed 7/7 jobs; Gemini and Nemotron reviews succeeded without actionable findings. Post-merge CI #52530426314 passed all seven jobs.
- Production code deployments Bot `be788d46-0c70-4a7f-9b08-6633dd3155ba`, API `73610245-1b61-49a9-b037-cd4a4fd0d7e7`, Dashboard `1c224ffe-a7b5-4f4b-a459-1f1aea0e95b7`, PostgreSQL `6127b4c1-fd8f-4807-91e6-023b75f6f1e8` reached SUCCESS. Production docs rollout (PR #243): Bot `c8e9250c-c3de-4f31-9ee9-4c259998e5ab`, API `7536485b-fd3e-4138-8b0f-3d757beb0f34`, Dashboard `87b90827-7522-438e-9acb-106b6f952e4a`, PostgreSQL unchanged `6127b4c1-fd8f-4807-91e6-023b75f6f1e8`; all SUCCESS. Final health: 4/4 online, one replica each, zero warnings/criticals/recent failures, no pending work.
- No command/RBAC/audit schema/database schema/migration/API/Dashboard contract changes. No data, backups, branches, services or database content deleted.


## Part 732 completed (2026-12-29)

- Tracking issue #246; code PR #247 merged as `211be84bfa1e649c110f21943b6243adcdaa5a15`; PostgreSQL concurrency regression follow-up PR #248 merged as `c17046a073f5c0dc62ad2b7ed6a1c25b8ae7c216`.
- Dashboard scheduled temporary-role grant now persists expiry tracking before Discord `add_roles`; grants, rollback and expiry share a PostgreSQL transaction advisory lock keyed by guild/member/role. Expiry rechecks the row under that same lock.
- Prefix/slash/Dashboard paths distinguish definite 4xx rejection from ambiguous 408/5xx/missing-status outcomes. Ambiguous outcomes retain expiry tracking. Definite failed extensions restore the previous expiry and actor; first-time failed grants remove only their own new record. A dedicated `temporary_role_grant_failed` audit event replaces the misleading expiry event.
- Dashboard worker rechecks `roles.manage` at execution and rejects bot/server-owner targets.
- PR CI #52540631759 and #52541477027 passed 7/7; Gemini/Nemotron reviews #52540631761 and #52541477031 succeeded. Python 3.11/3.12/3.13 each passed 1,537 tests with 40 PostgreSQL-only cases skipped; the dedicated PostgreSQL concurrency test confirmed grant/expiry advisory-lock coordination. Post-merge CI #52541132315 and #52542248568 passed 7/7.
- Code deployment: Bot `be715155-6a6b-45e0-ad1e-20f8f14c58da`, API `f8f40a86-794b-44c7-aa76-61220dff09db`, Dashboard `03d0f3a9-401d-4f4f-b86d-16d1c68a92b3`, PostgreSQL unchanged; all SUCCESS.

## Part 733 completed (2026-12-29)

- Tracking issue #249; PR #250 merged as `9deeb61e1d668934cd00ae8e394d6e8f7e20ede6`.
- Prefix, slash and Dashboard temporary-role grants reject attaching an expiry to a role the member already has without a tracked temporary timer. This prevents expiry processing from stripping a pre-existing permanent role. Existing tracked temporary-role extensions and new assignments remain allowed. Slash returns an actionable ephemeral response.
- PR CI #52542442179 and post-merge CI #52542876868 passed all seven jobs; Gemini and Nemotron review #52542442159 succeeded. Python 3.11/3.12/3.13 each passed 1,543 tests with 40 PostgreSQL-only cases skipped; PostgreSQL restore integration, Dashboard build, security-quality and container builds passed.
- Production deployment: Bot `cbfbd09f-bcb7-466b-bdd1-48cc09f3ade5`, API `7b49464b-22c9-43a9-833c-326cd62e5ec8`, Dashboard `8d1dccbe-2a45-46ff-a327-6537ae2f0ac0`, PostgreSQL unchanged `6127b4c1-fd8f-4807-91e6-023b75f6f1e8`. All 4 services SUCCESS/online; API and Dashboard readiness verifiers passed; Bot logs confirmed DB connection, Discord login, 2 guilds, scheduler and encrypted backup upload with zero ERROR/Traceback/Exception matches.
- No database schema/migration or Dashboard API contract changes. No data, backups, branches, services or existing database records were deleted.

## Part 734 completed (2026-12-29)

- Finding: temporary-role expiry record deletion relied on the caller already holding the guild/member/role advisory lock. The public service method could be called without that precondition and could delete a timer extended concurrently.
- Fix: capture the observed expiry before waiting for the shared PostgreSQL transaction advisory lock, re-read under `FOR UPDATE`, and delete only the exact expiry version. The scheduler passes the observed expiry while preserving its existing lock across Discord role removal.
- Lock hygiene: stale-version/zero-rowcount exits roll back. Unexpected query/delete/audit/commit exceptions and task cancellation also roll back and propagate, releasing the transaction-scoped lock without catching process-level exits.
- Tests: SQLite regression tests cover stale timer preservation, query failure rollback and cancellation rollback. PostgreSQL integration test uses separate sessions to prove an extension wins while expiry waits, stale deletion returns false, and the advisory lock is released. Python 3.11/3.12/3.13 each passed 1,546 tests with 41 PostgreSQL-only tests skipped in the unit matrix; PostgreSQL role-lifecycle concurrency suite passed 6/6.
- GitHub: issue #252; PR #253 merged as `a063a838895d6918833fb7ed5f397d5fa3ce0aba`; follow-up PR #254 merged as `ecb0f816dcb641223d0467c5bf23cf98e6ed051e`. PR/post-merge CI #52547590117, #52549049739, #52548067139 and #52549511629 all passed 7/7. Gemini and Nemotron reviews completed; actionable findings were addressed before final merge.
- Railway: Bot `ccbb31eb-9b5d-437c-8165-830129bef4c9`, API `14b58d83-3ab5-4342-a53d-ddd602c4509d`, Dashboard `61752030-ab5f-4847-8685-bd35b898fd30`, PostgreSQL unchanged `6127b4c1-fd8f-4807-91e6-023b75f6f1e8`; all SUCCESS, 4/4 online, zero warnings/criticals/recent failures and no pending work. API and Dashboard readiness verifiers passed; Bot worker verifier found zero cleanup-failure matches over 60 seconds.
- Compatibility: no prefix/slash commands, help/usage, RBAC keys, audit event schema, DB schema/migrations, API/Dashboard contract or lifecycle startup changes. No data, backups, branches, services or database records deleted.


## Part 735 implementation handoff (2026-12-29)
- Issue #256 tracks a stale/exception/cancellation transaction leak in `cancel_temporary_role_grant()`.
- The method now rolls back on stale expiry-version exits and on query/mutation/audit/commit exceptions or cancellation after acquiring the shared guild/member/role advisory lock. Successful prior-expiry/actor restoration semantics are preserved.
- Added focused regression coverage for stale-version, query failure and task cancellation. No schema, migration, command, RBAC or Dashboard API changes.
- Branch: `fix/part-735-temporary-role-cancel-lock-cleanup`; do not mark complete until CI, PostgreSQL integration, AI review and Railway production verification pass.


## Part 735 completed (2026-12-29)
- `cancel_temporary_role_grant()` now rolls back stale expected-expiry transactions before returning `False`, and rolls back then re-raises both `asyncio.CancelledError` and ordinary exceptions after acquiring the shared temporary-role assignment advisory lock.
- Successful rollback still restores the previous expiry timestamp and actor when a definite Discord grant rejection occurs.
- PR #258 merged as `dbee5d4d86e232344dbaee2735276c061f4971c1`; final PR CI #52554724317 passed 7/7. Python 3.11/3.12/3.13 each passed 1,549 tests / 42 skipped; PostgreSQL integration passed. Gemini and Nemotron reviews completed; review feedback was addressed.
- Railway: Bot `5ca37cd3-7c9c-465c-a133-e4beb768806b`, API `47cbed6a-4ea1-4110-9466-55897157608b`, Dashboard `e64eea6a-fc81-4981-98c7-a54db0cc9a6f`, PostgreSQL unchanged `6127b4c1-fd8f-4807-91e6-023b75f6f1e8`. All 4 services online, zero warnings/criticals/recent failures, no pending work. API and Dashboard readiness verifiers returned HTTP 200 with DB connected; Bot verifier recorded zero ERROR/Traceback matches over 60 seconds.
- No schema/migration, command, RBAC, audit schema, API/Dashboard contract or service lifecycle changes. No data, backups, branches, services or database records deleted.

- Documentation follow-up: the post-merge release guard caught the missing numbered Part 735 roadmap heading. PR #259 merged as `c6cfb1b1905be8a9016161555b9efc03c6b34b08`; PR CI #52556969303 and post-merge CI #52557465796 passed 7/7. Railway Bot/API/Dashboard deployments `5aa65dd2-c50e-483c-a369-8b356172bc69` / `391d01f5-f020-4eb4-afa6-8f626b8c9984` / `53d275ee-ac52-41b5-be31-7efffad3f92f` all SUCCESS; PostgreSQL unchanged; production 4/4 online, zero warnings/criticals/recent failures.

## Part 736 completed — code verification (2026-12-29)

- Issue #261; code PR #262 merged as `be16ce386d28192e157e67385e6c987211b92f29`.
- Finding: `_execute_structure_restore()` caught ordinary exceptions but not `asyncio.CancelledError`. Cancellation after Discord may have created a role/channel but before `mark_recovered()` left the snapshot safely locked as `recovering` but without the explicit unknown-outcome audit event.
- Fix: cancellation now records `structure_recovery_outcome_unknown` with `outcome_unknown=True`, preserves the snapshot for manual reconciliation, and re-raises cancellation to preserve worker shutdown semantics.
- Regression test simulates cancellation during restore and verifies the snapshot remains `recovering` and exactly one unknown-outcome audit entry is durable.
- PR CI #52560013055 passed 7/7 jobs; Python 3.11/3.12/3.13 each passed 1,550 tests / 42 skipped. PostgreSQL restore integration, Dashboard build, security-quality and container builds passed. Gemini and Nemotron reviews found no actionable findings.
- Post-merge CI #52560398485 passed 7/7 jobs. Railway Bot `ed493a9b-b6a0-4002-8870-4b9ffb8e00ab`, API `ec7e9bb2-c7eb-4f28-b7c9-d1ab8f2ab684`, Dashboard `2d5aad3e-292d-449a-b1f2-deb8ca31388c`, PostgreSQL unchanged `6127b4c1-fd8f-4807-91e6-023b75f6f1e8`: all SUCCESS; 4/4 online, zero warnings/criticals/recent failures. API readiness HTTP 200 with DB connected; Dashboard readiness HTTP 200; Bot logged in, connected to 2 guilds, started scheduled worker, uploaded encrypted PostgreSQL backup, and passed a 60-second zero-ERROR/Traceback verifier. One superseded Bot deployment remained in Railway's automatic REMOVING cleanup; no manual deletion.
- No schema/migration, prefix/slash command, help/usage, RBAC, audit schema, API/Dashboard contract or service lifecycle changes.


## 2026-12-30 production and coordination audit
- Verified `main` at `4fd8487b5d6167c994c7d816255592db3373cc3b`; latest push workflow #52562169292 (run 3273) completed successfully.
- Railway production is sourced from `main` with no staged changes. Bot `8a83474b-39d7-4121-966f-88cdf06c0ac5`, API `05018f09-5899-42c2-8d21-cd8222479c3e`, Dashboard `d8056a21-6f08-402b-89db-dc06cfec280e`, and PostgreSQL `6127b4c1-fd8f-4807-91e6-023b75f6f1e8` all report SUCCESS. API readiness HTTP 200 with DB connected; Dashboard readiness HTTP 200; Bot connected to two guilds and produced zero ERROR/Traceback matches in a 60-second verifier. Dashboard browser verifier confirmed the server-management landing page and Discord sign-in option.
- A one-hour RailQL search returned no `level=error` log rows for Bot, API or Dashboard. This is bounded log evidence, not a claim that no historical errors exist.
- GitHub open-issue/PR search found only issue #172; no open code PR or other open project issue. The implementation roadmap remains complete through Part 736. Issue #172 remains open because no successful Cloud Agent task dispatch has been demonstrated.
- Cloud Agent task inventory still records repeated HTTP 402 `Agent usage limit reached` failures. The dispatch action is not exposed among the current session's Railway MCP tools. No CLI/API workaround, paid dispatch, billing change, automation enablement, or resource creation was attempted.
- No code change or new implementation Part was warranted by this read-only audit: no actionable runtime error, CI failure, unfinished roadmap entry or open implementation issue was found. No database, backups, branches, services or records were deleted.


## Part 737 completed — roadmap summary consistency (2026-12-30)
- Corrected Phase 10/11 overview wording that incorrectly described implemented reaction-based giveaways, private ticket setup/open/close/transcript archival, warning escalation, private case notes and configurable per-rule AutoMod actions as future work. Interactive ticket panels, richer poll closing and additional member-control workflows remain future work; report resolution was added in Part 738.
- Added regression assertions in tests/test_release_documentation.py to prevent the stale claims returning.
- PR #265 merged as a944478320c444724dc27aee1296d9e8e77b3b84. PR CI #52668761984 and post-merge CI #52669073730 passed 7/7 jobs; Python 3.11/3.12/3.13 each passed 1,551 tests / 42 skipped. PostgreSQL restore integration, Dashboard build, security-quality and container builds passed. Gemini and Nemotron reviews found no actionable findings.
- Production at main commit a944478320c444724dc27aee1296d9e8e77b3b84: Bot 6ade0339-2e65-45cb-9f57-1cf90577ad92, API 7b6e7161-ecd7-4fe7-9827-d60d0c4a00be, Dashboard f443d0ac-2984-40ec-8a50-bd960fad32f4, PostgreSQL unchanged 6127b4c1-fd8f-4807-91e6-023b75f6f1e8 all SUCCESS. 4/4 services online, zero warnings/criticals/recent failures, no pending work. Dashboard browser, API readiness, Bot two-guild connection and Bot zero-error verifiers passed.
- Documentation/test-only. No runtime, schema/migration, command, RBAC, audit, API/Dashboard contract or lifecycle changes; no data, backups, branches, services or existing records deleted.


## Part 738 completed — audited community report resolution (2026-12-30)
- Issue #267 / PR #268: added nullable resolved_by/resolved_at metadata via additive Alembic 0070; existing report records preserved.
- CommunityService validates IDs, locks guild-scoped reports, resolves once, rolls back state/audit on failure, and writes metadata-only creation/resolution audit events with actor/target/channel/resource attribution; private report reasons are excluded.
- Prefix ;report-resolve and slash /report-resolve share community.manage authorization, dynamic Community help and usage; slash responses are acknowledged before RBAC/database work. Staff embed updates preserve all embeds and are best-effort after commit. Submission failures are distinguished from footer-refresh failures; unpersisted messages are marked Not recorded when possible.
- PR #268 merged as 2f1060e7b7b0fd9beb03d375835365e6d0991f50. PR CI #52673724360 and post-merge CI #52674113182 passed 7/7. Python 3.11/3.12/3.13 each passed 1,562 tests / 43 skipped. PostgreSQL migration/restore and concurrent report-resolution integration, Dashboard build, security-quality and container builds passed. Gemini and Nemotron reviews found no actionable findings.
- Railway production at main commit 2f1060e7b7b0fd9beb03d375835365e6d0991f50: Bot b9e6e721-a5fd-4664-934e-c3af184369a5, API 91afb561-2e5c-4563-9a9a-b4a176d32078, Dashboard f6d5af7b-e354-46fd-a574-12d49d3d07b7, PostgreSQL unchanged 6127b4c1-fd8f-4807-91e6-023b75f6f1e8 all SUCCESS. Alembic upgrade 0069 -> 0070 observed. 4/4 services online, zero warnings/criticals/recent failures, no pending work. Dashboard browser, API readiness, Bot two-guild and Bot/API/Dashboard zero-error verifiers passed.
- No data, reports, audit records, backups, branches, services or database records deleted; no Dashboard API contract change.


## Part 739 closeout — 2026-12-30
- Part 739 implements audited community poll closure. Alembic 0071 adds nullable closed_by, closed_at and final_results to CommunityPoll; existing poll rows remain intact.
- CommunityService.close_poll validates IDs, uses a guild-scoped PostgreSQL row lock, is idempotent, freezes final results and writes one community_poll_closed audit event. Poll creation writes metadata-only community_poll_created audit data without message content.
- Prefix ;poll-close and slash /poll-close use community.poll; poll-results prefers frozen results; dynamic help and custom-command reservation were updated. Discord embed update/reaction clearing is best-effort after durable persistence.
- PR #270 merged as f476821a24835fb0a9ec3c8f936c77c611d6514f. Python 3.11/3.12/3.13 each passed 1,566 tests / 44 skipped; PostgreSQL migration/restore and concurrent closure integration, Dashboard build, security-quality and container builds passed. Gemini/Nemotron reviews completed.
- Railway production: Bot fc32e141-efd1-4e50-8d75-036ba7ce580b, API 7447802d-137a-4130-88fa-f897ef9faf51, Dashboard 80b7a022-cc07-4e61-acc2-8410c001edd4 all SUCCESS; PostgreSQL unchanged 6127b4c1-fd8f-4807-91e6-023b75f6f1e8. Alembic logged 0070 -> 0071. API readiness HTTP 200 with database connected; Dashboard browser verifier passed; Bot log confirmed Connected to 2 guild(s).
- No data, polls, reactions, messages, reports, audit records, backups, branches, services or existing database rows were deleted. No Dashboard API contract changed.


## Part 740 production closeout — 2026-12-30
- Part 740 is complete. Issue #273 closed; PR #274 squash-merged as 9b2ba9ac6ba1e1ef5d34a34e322e45d8bf74f65a.
- Implementation: cancellation-safe rollback guards around complete community poll creation and row-locked closure transactions. Regression coverage cancels creation after INSERT flush has reached the database, and cancels closure commit; both prove poll/result metadata and paired audit events roll back together and the AsyncSession transaction is closed. Repeated/no-op closure also releases the transaction safely.
- CI #52763385415 passed 7/7 jobs. Python 3.11/3.12/3.13 each passed 1,568 tests / 44 skipped; PostgreSQL restore integration, Dashboard build, security-quality and container builds passed. Gemini review on the final commit found no actionable findings. Nemotron's earlier static review had no blocking concern; its isolated unreachable-return observation was checked against source and was inaccurate.
- Railway production at merged main commit: Bot 64dabf74-6fd5-48b6-9a27-d8200737f2ad, API 41bddc87-c55b-4174-b6bb-2916206eab41, Dashboard 387ce963-05dc-49f2-b496-a91b3313e719 all SUCCESS; PostgreSQL unchanged 6127b4c1-fd8f-4807-91e6-023b75f6f1e8. API /health/ready verifier returned HTTP 200 and database=connected; Dashboard browser verifier saw SERVER MANAGEMENT; Bot verifier recorded zero Traceback/Unhandled exception matches over 60 seconds, and RailQL logs confirmed Connected to 2 guild(s).
- Compatibility pass: prefix/slash commands, help/usage, community.poll RBAC, audit contract, migration chain, API/Dashboard contracts and lifecycle remain unchanged. No schema migration, data mutation outside the poll transactions, or destructive resource change.
- No polls, reactions, messages, reports, audit records, backups, branches, services or existing database rows were deleted. No paid Railway Agent, VM or automation was used.



## Part 741 production closeout — 2026-12-30
- Part 741 complete; issue #276 closed; PR #277 merged as 87e80057648a1bed9ad193b4248c69f881f18e6e.
- Prefix/slash poll-close now reports uncertain persistence outcomes and directs staff to verify frozen results before retrying; only Exception is caught, preserving asyncio.CancelledError propagation. Slash poll-results defers before database/Discord I/O and uses followups consistently.
- CI #52766136559 passed 7/7; Python 3.11/3.12/3.13 each passed 1,570 tests / 44 skipped; PostgreSQL restore integration, Dashboard build, security-quality and container builds passed. Gemini and Nemotron reviews found no actionable findings.
- Railway Bot e28eddf3-45ab-46ca-b8d2-d2b93b10877c, API b394be3d-10b7-4ac8-9ce1-eca5bcf82f70, Dashboard 3708f715-aaf8-49c1-a8a7-7cf82d82cd30 all SUCCESS; PostgreSQL unchanged 6127b4c1-fd8f-4807-91e6-023b75f6f1e8. API readiness HTTP 200 with database connected; Dashboard browser saw SERVER MANAGEMENT; Bot zero traceback verifier and 2-guild connection passed.
- No schema/migration, audit, permission, API/Dashboard contract or lifecycle change; no data/resources deleted.


## Part 742 production closeout — 2026-12-30
- Part 742 complete; issue #278 closed; PR #279 merged as 5c1844db4bb83cbca8c7fc87561822c721d33018.
- Slash poll creation defers before RBAC/database/Discord work. Both prefix and slash commands mark a posted message as creation status unknown and clear reactions when persistence cannot be confirmed; successful persistence updates the embed footer with the durable poll ID. Cancellation triggers shielded best-effort compensation and is re-raised.
- CI #52768835122 passed 7/7; Python 3.11/3.12/3.13 each passed 1,575 tests / 44 skipped; PostgreSQL restore integration, Dashboard build, security-quality and container builds passed. Gemini found no actionable findings. Nemotron's prior findings were triaged; latest re-review skipped due OpenRouter free quota exhaustion, no paid credits used.
- Railway Bot 690dec28-7154-45fd-9c63-6a8d08cf1957, API c6e8e706-fd48-4c8c-b81d-0fbb5aa890f5, Dashboard c7a1190c-5c9b-4acd-8762-8f37909b460a all SUCCESS; PostgreSQL unchanged 6127b4c1-fd8f-4807-91e6-023b75f6f1e8. API readiness HTTP 200/database connected; Dashboard browser SERVER MANAGEMENT; Bot zero traceback and two-guild connection verifiers passed.
- No schema/migration, audit/RBAC, API/Dashboard contract change or data/resource deletion.


## Part 743 production closeout — 2026-12-30
- Part 743 complete; issue #280 closed; PR #282 merged as 3579f12d9a22d406d5587d2f4425a6f44123b893.
- Shared build_closed_poll_embeds copies all original embeds, replaces the first description with frozen option totals using actual newline characters, and adds resolver attribution. Invalid/missing or >10-option metadata is safely rejected. Prefix/slash poll-close call it after durable commit; Discord edit errors are logged and best-effort.
- CI #52771272610 passed 7/7; Python 3.11/3.12/3.13 each passed 1,578 tests / 44 skipped; PostgreSQL restore integration, Dashboard build, security-quality and container builds passed. Gemini no actionable findings; Nemotron unavailable due shared free-tier quota exhaustion, no paid credits used.
- Railway Bot 37d99992-25fa-4450-b459-01f377683ffe, API 70315722-2227-4cad-a271-475ccdafcfb7, Dashboard 6725fea8-4dbc-4329-abe6-74f4cdabfdc7 all SUCCESS; PostgreSQL unchanged. API readiness HTTP 200/database connected; Dashboard browser SERVER MANAGEMENT; Bot zero traceback and 2-guild connection verifiers passed.
- No schema/migration, audit/RBAC, API/Dashboard contract change or data/resource deletion.



## Superseded poll-closure PR reconciliation — 2026-12-30
- PR #271 was closed as superseded, not merged and not deleted. Its branch feat/part-739-poll-closure remains preserved.
- Core Part 739 poll closure is already shipped through PR #270. The remaining useful improvements from #271 were reviewed and independently ported into PR #277 (Part 741: poll-close persistence feedback and early poll-results defer), PR #279 (Part 742: poll-creation compensation), and PR #282 (Part 743: frozen totals and resolver in the original embed).
- Literal escaped-newline defects in the superseded branch were not copied; Part 743 uses actual newline characters and includes regression tests.
- Repository open-PR inventory is empty after closure; issue #172 remains open solely for the blocked/billable Railway Cloud Agent coordination acceptance criteria. No branch deletion, data deletion, paid Agent dispatch, or billing change.



## Part 744 production closeout — 2026-12-30
- Part 744 complete; issue #287 closed automatically; PR #288 squash-merged to main as `cc40f93bd0f5119adac0ad50de8cffe79272956c`.
- Added `CommunityWorkflowService.list_open_tickets()`: strict guild ID and 1–25 integer validation before DB access, guild/open filters, deterministic oldest-first ordering, and SQL-side limit. Prefix `;ticket list [limit]` and slash `/ticket list [limit]` both require `community.manage`; slash acknowledges before authorization/database work and responds ephemerally. The queue reveals only ticket ID/channel/opener/time, never transcripts.
- PR CI #52779999510 and post-merge CI #52780414763 both passed all seven jobs: Python 3.11/3.12/3.13, PostgreSQL restore integration, Dashboard build, security-quality and container builds. Gemini review reported no actionable findings; the Nemotron review workflow completed successfully.
- Railway production deployments for the code commit: Bot `984d502b-f461-4218-aa7c-b49c83de8e89`, API `51271823-054c-4130-94b4-6d77dc37e5fe`, Dashboard `f50b8aa9-4dbb-4058-840f-93573e137643`, PostgreSQL `6127b4c1-fd8f-4807-91e6-023b75f6f1e8` all SUCCESS. API readiness verifier returned HTTP 200 with database connected; Dashboard browser verifier saw SERVER MANAGEMENT; Bot verifier recorded zero Traceback/Unhandled exception matches over 60 seconds.
- Compatibility pass: prefix/slash parity, dynamic help/usage, community.manage RBAC, existing ticket setup/open/close, transcript archival and audit behavior, migration chain, Dashboard/API contracts and worker lifecycle remain aligned. No migration, data, ticket, transcript, audit record, backup, branch, service or resource deleted.


## Part 745 implementation handoff — 2026-12-30
- Issue #290 / branch `feat/part-745-interactive-ticket-panels`; implementation PR pending.
- Added additive `0072_ticket_panels` migration and `CommunityTicketPanel` persistent guild/channel/message binding. Publication posts an inert placeholder, persists it inactive, attaches a database-bound button, then marks it active. Failed activation leaves the message inert rather than deleting it.
- Staff publication commands are `;ticket panel` and `/ticket panel`, both using `community.manage`; slash command defers before RBAC/database/Discord work. Members press the persistent button to open a private ticket after exact guild/channel/message validation.
- Ticket channel overwrites grant access to the opener, configured staff role and bot only. Existing unique-open-ticket DB constraint guards concurrent clicks; the new flow compensates only its just-created unpersisted channel, propagates cancellation and writes metadata-only audit events.
- Compatibility scope includes existing ticket setup/list/open/close, transcript archive, RBAC, help, slash parity, Dashboard/API contract and bot component router. No existing record/resource is deleted. CI/review/deployment still pending at handoff.


## Part 745–746 production closeout — 2026-12-30
- Part 745 code PR #291 merged as e8e67d22029c6cfd05b979396f6415ab5f84dd10. Additive migration 0072_ticket_panels creates persistent exact guild/channel/message bindings. Staff use ;ticket panel or /ticket panel; members open private tickets via persistent buttons. Inactive-before-activation publication and ambiguous ticket commit verification prevent unsafe activation or deletion.
- Part 745 PR CI #52784694597 and post-merge CI #52785066265 passed 7/7 jobs; Gemini found no actionable findings and Nemotron review completed. Railway Bot 9486d1bc-7653-4c11-ad1d-ee9232620ff7, API 041bb20e-eff8-45b8-a7ea-90bd917026a9, Dashboard 575b9c80-a2cb-4754-8cc5-58de1c099ad4, PostgreSQL 6127b4c1-fd8f-4807-91e6-023b75f6f1e8 all SUCCESS. API readiness 200/database connected, Dashboard SERVER MANAGEMENT, Bot zero Traceback/Unhandled exception matches in 60 seconds; Railway logs confirmed migration 0072 and 2 connected guilds.
- Part 746 code PR #293 merged as cbc911c2b85b343f5c239ec37b02ac2b1cae5fbe. Added idempotent guild-scoped panel deactivation with ;ticket panel-disable <panel_id> and /ticket panel-disable <panel_id>. Database deactivation happens before the best-effort disabled-button edit, so the button is inert even if Discord cannot update the message. The panel row and original message are retained.
- Part 746 PR CI #52785867344 and post-merge CI #52786194799 passed 7/7 jobs; Gemini found no actionable findings and Nemotron review completed. Railway Bot 161e5294-2a7e-4663-bbae-76d9775dd845, API dcc5a419-0f04-4609-aef3-38267f731dce, Dashboard d3aee636-6957-47ed-b93b-048382457e9f, PostgreSQL 6127b4c1-fd8f-4807-91e6-023b75f6f1e8 all SUCCESS; API readiness 200/database connected, Dashboard SERVER MANAGEMENT, Bot zero Traceback/Unhandled exception matches in 60 seconds.
- Compatibility: existing ticket setup/panel/list/open/close, transcript archive, RBAC, help, slash/prefix parity, metadata audit, migration chain, Dashboard/API contract and worker lifecycle remain intact. No ticket, transcript, panel message/row, audit record, backup, branch, service or resource deleted. No paid Railway agent, VM or automation.


## Part 747 production closeout — 2026-12-30
- Part 747 PR #296 merged as 70db3e0bd71d2369357b35958d974b7411325a6f. Added a guild-scoped newest-first ticket-panel inventory with 1–25 cap and `;ticket panels [limit]` / `/ticket panels [limit]`, both protected by community.manage. Output includes only panel ID, channel, activation state and relative creation time.
- PR CI #52787465727 and post-merge CI #52787942722 passed 7/7 jobs (Python 3.11/3.12/3.13, PostgreSQL restore integration, Dashboard build, security-quality and container builds). Gemini found no actionable findings; Nemotron review completed successfully.
- Railway Bot 873932f6-8838-48e2-9b5f-2ca36991603a, API d6840e88-517d-47ba-a35f-d8bed51aefa2, Dashboard 64fb2c7f-43ce-431c-9122-cc6a07b96c42, PostgreSQL 6127b4c1-fd8f-4807-91e6-023b75f6f1e8 all SUCCESS. API readiness HTTP 200/database connected; Dashboard SERVER MANAGEMENT; Bot zero Traceback/Unhandled exception matches over 60 seconds and connected to 2 guilds.
- Compatibility: panel publish/deactivate, ticket setup/list/open/close, transcript archive, RBAC, help, slash/prefix parity, audit behavior and Dashboard/API contracts unchanged. No migration, panel/message/ticket/transcript/audit record/backup/branch/service/resource deleted.

## Legacy branch audit — reaction-role panel work
- The preserved branch `feat/carlbot-reaction-role-panels` is highly diverged from current main (32 commits ahead and hundreds behind at audit time; no associated open PR). Its functional scope is already represented on main: Dashboard reaction/button/dropdown panel builder, Discord role and channel pickers, privileged/managed role exclusions, hierarchy validation, persistent bot component handling, audit attribution, partial-publish cleanup and regression tests.
- Do not merge this stale branch wholesale; it would reintroduce old-base code and duplicate already-shipped behavior. Keep the branch intact as requested; no branch deletion or force update was performed.


## Part 748 implementation handoff (2026-12-31)
- Issue #298 / branch `feat/part-748-ticket-inventory-pagination`.
- Added strict bounded page support to guild-scoped open-ticket and ticket-panel list services; prefix/slash commands now accept `limit` and `page` while retaining community.manage, slash early defer and ephemeral output.
- Added regression coverage for page 2 ordering/isolation, invalid page validation, panel page rendering and command parameter parity. Documentation/roadmap/release checklist/Dashboard feature map updated. Help documents that the page-size `limit` must stay constant while navigating.
- PR #300 merged as `c380757b758d0de54a8eeec6d88a389acdc81982`; PR CI #52893862919 and post-merge CI #52894148235 passed all 7 jobs. Gemini and Nemotron reviews found no actionable findings.
- Railway Bot `47e1ba1d-0887-4612-bb63-29aeff80dd6c`, API `e7a0854c-f61c-4dc1-a6e0-75ca6aec80a6`, Dashboard `3685afab-28a3-4384-add1-a911efd06021`, PostgreSQL `6127b4c1-fd8f-4807-91e6-023b75f6f1e8` all SUCCESS, 4/4 online, zero warnings/criticals/recent failures. API readiness 200/database connected; Dashboard browser saw SERVER MANAGEMENT; Bot 60-second verifier found zero Traceback/Unhandled exception matches.
- PR #299 was closed as superseded by #300; both implementation branches are preserved. No schema migration, API contract change, data deletion or resource deletion.


## Part 749 implementation handoff (2026-12-31)
- Issue #302 / branch `feat/part-749-ticket-page-guidance`.
- Add backward-compatible page-aware service methods returning bounded records plus `has_more`, using one extra row rather than COUNT queries.
- Both prefix/slash staff ticket queue and ticket-panel inventory show exact previous/next commands and page-1,000 cap guidance while preserving RBAC, guild isolation and transcript privacy.
- PR #305 merged as `ced82f88de8f612977e315efab806f75badaffab`; CI #52897484450 passed 7/7; Gemini/Nemotron reviews completed and minor empty-result navigation feedback was addressed.
- Railway Bot/API/Dashboard/PostgreSQL all SUCCESS, 4/4 online, zero warnings/criticals/recent failures. API readiness HTTP 200/database connected; Dashboard browser saw SERVER MANAGEMENT; Bot 60-second verifier found zero Traceback/Unhandled exception matches (IDs in IMPLEMENTATION_ROADMAP).
- No migration, API contract change, data deletion or resource deletion.


## Part 750 implementation handoff (2026-12-31)
- Issue #307 / branch `feat/part-750-ticket-opener-filter`.
- Add optional validated opener-ID filtering to the paginated staff open-ticket query; keep the list-only service API and unfiltered defaults backward-compatible.
- Prefix/slash ticket-list commands accept an optional Discord member, show the filter context and preserve it in previous/next navigation.
- Preserve community.manage, guild isolation, deterministic ordering, bounded pagination and transcript privacy.
- PR #309 merged as `133a65f69c5ba413ea566c91887688ac930bb057`; CI #52899538792 passed 7/7; Gemini and Nemotron reviews completed with no unresolved actionable findings.
- Railway Bot/API/Dashboard/PostgreSQL all SUCCESS, 4/4 online, zero warnings/criticals/recent failures. API readiness HTTP 200/database connected; Dashboard browser saw SERVER MANAGEMENT; Bot 60-second verifier found zero Traceback/Unhandled exception matches. Bot logs confirmed 60 global commands synced and 2 guilds connected (verifier IDs in IMPLEMENTATION_ROADMAP).
- No migration, data deletion or resource deletion.


## Part 751 implementation handoff (2026-12-31)
- Issue #311 / branch `feat/part-751-ticket-panel-status-filter`.
- Add validated all/active/inactive filtering to the guild-scoped ticket-panel page query before newest-first ordering and continuation detection.
- Prefix/slash panel inventory commands accept the same status values, render filter context and preserve it in previous/next hints.
- Preserve list-only service compatibility, all-panels default, community.manage, early slash defer/ephemeral output and transcript privacy.
- PR #314 merged as `db0bb5ac9482e18e7190791adcf1e6ca572db19d`; CI #52902018070 passed 7/7; Gemini/Nemotron reviews completed, low-severity feedback triaged, no unresolved actionable findings.
- Railway Bot/API/Dashboard/PostgreSQL all SUCCESS, 4/4 online, zero warnings/criticals/recent failures. API readiness HTTP 200/database connected; Dashboard browser saw SERVER MANAGEMENT; Bot 60-second verifier found zero Traceback/Unhandled exception matches; Bot logs confirmed 60 global commands synced and 2 guilds connected (verifier IDs in IMPLEMENTATION_ROADMAP).
- No migration, data deletion or resource deletion.


## Part 752 implementation handoff (2026-12-31)
- Issue #316 / branch `feat/part-752-closed-ticket-history`.
- Add read-only closed-ticket history with strict guild/page/limit/opener validation, newest-closed-first ordering and `limit + 1` pagination.
- Prefix and slash `ticket history` commands require `community.manage`; optional opener filter is retained while navigating.
- Output contains ticket ID/channel/opener/closer/closure time only; transcript content remains private and untouched.
- PR #317 merged as `9cb7cee928995983db796266a9d1871c5c00dc88`; PR CI #52906851775 and post-merge CI #52907150985 passed 7/7. Gemini/Nemotron reviews completed; low-severity suggestions were triaged and no actionable blockers remain.
- Railway Bot/API/Dashboard/PostgreSQL all SUCCESS, 4/4 online, zero warnings/criticals/recent failures and no pending work. API readiness HTTP 200/database connected; Dashboard browser saw SERVER MANAGEMENT; Bot 60-second verifier found zero Traceback/Unhandled exception matches. Bot logs confirmed 60 global commands synced and 2 guilds connected (deployment/verifier IDs in IMPLEMENTATION_ROADMAP).
- No schema migration, data deletion or resource deletion.


## Part 753 implementation handoff (2026-12-31)
- Issue #319 / branch `feat/part-753-confirmed-ticket-finalization`.
- Recovery path for closed tickets whose Discord channel deletion previously failed.
- Service lookup is guild-scoped, closed-only, row-locked and uses `load_only(..., raiseload=True)` to keep transcripts unloaded.
- Prefix/slash `ticket finalize <ticket_id>` requires `community.manage`; prefix confirmation is DM-only, slash confirmation ephemeral, and the one-shot view is bound to the requesting actor.
- Revalidate closed ticket/channel, requester guild membership/current `community.manage` RBAC and Manage Channels before deletion; audit retry intent/outcome. Ticket rows/transcripts remain untouched.
- PR #320 merged as `18940066f1ea709b73ad987e9b3f144d631446aa`; CI #52961727783 passed 7/7. Fixed the discord.py View helper incompatibility caught by the first CI attempt; Gemini/Nemotron reviews completed and triaged.
- Railway Bot/API/Dashboard SUCCESS, PostgreSQL unchanged, 4/4 services online, zero warnings/criticals/recent failures. API readiness, Dashboard browser and Bot 60-second log verifiers passed; Bot logs confirmed 60 global commands, 2 guilds, scheduled worker and encrypted backup. Verifier/deployment IDs are in IMPLEMENTATION_ROADMAP.
- No migration, Dashboard UI/API contract change, ticket/transcript mutation or destructive operation.



## Part 754 implementation handoff (2026-12-31)
- Issue #322 / branch `feat/part-754-ticket-operations-summary`.
- Read-only guild-scoped ticket/panel aggregate: open tickets, closed tickets, other/legacy ticket statuses, active panels, inactive panels.
- Prefix/slash `ticket stats` require `community.manage`; slash response deferred/ephemeral.
- SQL groups counts only; no ticket records, transcripts, member IDs or channel content are returned. Unknown/legacy ticket statuses are counted in the total. No migration or destructive action.
- PR #323 merged as `22387600976696398463bb71102764e3fcf97724`; PR CI #52964431650 and post-merge CI #52964727115 passed 7/7; Gemini/Nemotron reviews completed with no actionable findings.
- Railway Bot/API/Dashboard SUCCESS, PostgreSQL unchanged, 4/4 services online, zero warnings/criticals/recent failures. API readiness, Dashboard browser and Bot 60-second log verifiers passed; Bot logs confirmed 60 global commands, 2 guilds, scheduled worker and encrypted backup. IDs are in IMPLEMENTATION_ROADMAP.
- No Dashboard UI/API contract change, migration, ticket/transcript mutation or destructive operation.

- Part 755 adds read-only ticket configuration inspection; preserve guild scoping, community.manage, hybrid prefix/slash parity and the bot-only Dashboard/API boundary.

- Part 755 production closeout: PR #325 merged; CI 7/7; Gemini/Nemotron no actionable findings; Railway Bot/API/Dashboard/PostgreSQL SUCCESS and online; API readiness, Dashboard browser and Bot 60-second runtime verifiers passed. No schema migration or destructive operation.


## Part 756 implementation handoff (2026-12-31)
- Branch `feat/part-756-ticket-summary-single-snapshot`: ticket operations summary now reads all five guild-scoped counters in one SQL statement using scalar count subqueries. This provides one statement snapshot and avoids loading ticket rows/transcripts.
- Preserved the previous classification of NULL/unknown ticket statuses as “other”; existing command, RBAC, prefix/slash and Dashboard boundary remain unchanged.
- Added a regression asserting one database execution and exact aggregate mapping. Full CI and production verification remain pending until PR review/merge.


## Part 756 production closeout (2026-12-31)
- PR #327 merged to main as `47fed624d0db3e691b5c112521306356070ae9e4`. Ticket summary now returns all five guild-scoped aggregate counters from one SQL statement/snapshot and does not load ticket or transcript rows. NULL/unknown ticket statuses retain their previous “other” classification.
- PR CI #52984360665 and post-merge CI #52984730495 passed all seven jobs. Gemini and Nemotron advisory reviews succeeded with no actionable findings.
- Railway production Bot `dd36ce50-1c91-4f7c-8471-f84b896a01e4`, API `442202c8-3fd0-4d9c-9d1d-18c99413aa50`, Dashboard `99b3a980-71e2-4ddd-9f75-fcc3a3268928` all SUCCESS; PostgreSQL `6127b4c1-fd8f-4807-91e6-023b75f6f1e8` unchanged. All four services online, zero warnings/criticals/recent failures. Bot verifier `940f1ae1-5aa5-45ea-9aaa-978de7f2d131` VERIFIED: zero unhandled exception matches over 60 seconds.
- No command/help/RBAC/audit/API/Dashboard contract, schema/migration or lifecycle changes. No data or infrastructure resources deleted.



## Part 757 completed (2026-12-31)

- PR #329 merged to main as `6156146b83f69f9f6a65f881c7d8e154d3dcf0c1`; issue #328 closed.
- The open-ticket staff queue now selects only ticket ID, guild ID, channel ID, opener ID, status and creation time. `load_only(..., raiseload=True)` excludes transcript and all other non-display fields, and prevents accidental deferred loads.
- Regression test verifies metadata remains available and accessing transcript raises `InvalidRequestError`. Existing filters, oldest-first ordering, page bounds, continuation and prefix/slash adapters remain unchanged.
- PR CI #52986232954 and post-merge CI #52986487210 passed all seven jobs. Post-merge security-quality first hit a transient pip-audit/PyPI metadata lookup failure for FastAPI 0.170.9; the job was rerun successfully, reporting no known vulnerabilities and clean Ruff checks.
- Gemini review reported no actionable findings. Nemotron free daily quota was exhausted (HTTP 429); no paid fallback was used.
- Railway Bot `0de3205a-ab21-4a8e-bfab-93b9eb76f0af`, API `f00dd0ec-a97b-4ebf-a938-5b825cc241de`, Dashboard `a9d3e18e-31de-4287-863e-7579e110f8ee`, PostgreSQL `6127b4c1-fd8f-4807-91e6-023b75f6f1e8`: 4/4 online, one replica each, zero warnings/criticals/recent failures and no pending work.
- Verifiers: Bot runtime `e4954abf-7c05-443a-8409-0b2c64df6351` (zero unhandled exception matches/60s), API readiness `b784ca7a-e229-440a-aaaa-0b5887402300` (HTTP 200, database connected), Dashboard browser `ecab71ae-faf8-4471-8507-8ce228392840` (SERVER MANAGEMENT visible).
- No schema/migration, API/Dashboard behavior, data or infrastructure changes; no destructive operations.



## Part 758 completed (2026-12-31) — Dashboard massban approval bypass

- Issue #330 / PR #331 merged to main as `8bb980cc2feba31ab7bf16169cc512e606f7f47a`.
- Dashboard exposes bypass only when `moderation.massban`, `moderation.massban.bypass_approval` and `moderation.ban` are all granted; guild owners receive the existing owner-RBAC allowance.
- The UI distinguishes `REQUEST MASSBAN` (independent review) from a bypass toggle requiring typed `EXECUTE MASSBAN`.
- The API atomically stores a pre-approved request with the exact internal marker and enqueues the existing `massban_execute` job. Worker claim revalidates all three Calypsa permissions, the marker, actor membership, actor Ban Members permission and bot Ban Members permission. Ordinary self-review remains denied.
- Tests cover bypass audit state, owner claim, permission revocation, end-to-end worker result persistence, API queue/denial and Dashboard UI confirmation.
- PR CI #52988867345 and post-merge CI #52989181913 passed 7/7. Python 3.11–3.13 each passed 1,633 tests (44 skipped); Dashboard, PostgreSQL, security-quality and container jobs passed. Gemini review had no actionable findings.
- Railway Bot `a7178e55-1a5c-4ce1-9f55-533bc689319f`, API `a9c9957f-8aa8-4cee-aa4b-4a3003d64712`, Dashboard `f3846ad8-fd68-4bd9-9957-92899c3e5b22`, PostgreSQL `6127b4c1-fd8f-4807-91e6-023b75f6f1e8`: 4/4 online, one replica each, zero warnings/criticals.
- Verified Bot runtime `fe7be899-23ac-4560-a210-75bf511149b5` (zero exception matches/60s), API readiness `754f5288-9389-48cc-b7c2-2973d81b6b78` (HTTP 200, database connected, 758 ms), Dashboard browser `fd3e5b05-7d00-446b-bbec-20214f58981b` (SERVER MANAGEMENT visible). The browser smoke check verified page load; the permission-specific toggle is covered by the Dashboard component test.
- No schema migration, data deletion or infrastructure change.

## Part 759 completed (2026-12-31) — Dashboard audit reliability-alert tuning

- Issue #332 / PR #333 merged to main as `db501341e8e49c028e75b94cb30cf67ebdfa5ec2`.
- Extended Management now hydrates selected-guild audit destination, retention, reliability-alert enabled state and cooldown; all values reset and reload when the selected guild changes.
- Added a separate `logs.manage`-gated reliability-alert form with 60–86,400 second cooldown. Destination/retention saves do not submit alert fields, preventing unrelated edits from resetting alert reservation state.
- API uses strict cooldown validation; only an omitted field defaults to 900 seconds.
- Backend payload validation and Dashboard component regressions cover boundaries, hydration, isolated save payload and permission gating.
- PR CI #52994966933 and post-merge CI #52995287397 passed 7/7. Python 3.11/3.12/3.13 each passed 1,634 tests (44 skipped); Dashboard tests/build, PostgreSQL integration, security-quality and container builds passed. Gemini had no actionable findings; free Nemotron workflow completed without paid fallback.
- Railway Bot `c84337a5-2152-4647-9033-50d79c99ab4f`, API `61677ac3-327e-4311-8681-5b1687a37963`, Dashboard `5ac59373-4f95-4367-ab23-e91a3a58cbbd`, PostgreSQL `6127b4c1-fd8f-4807-91e6-023b75f6f1e8`: 4/4 online, one replica each, zero warnings/criticals. Bot verifier `6b91129b-36c6-437c-bf89-6e217c0846d6` zero exception matches/60s; API verifier `3c6af855-d0fb-4fb0-8d30-c34a2784fe6f` HTTP 200/database connected (771 ms); Dashboard verifier `e28e8006-efee-4188-8d2d-1cf987155810` displayed SERVER MANAGEMENT.
- No schema migration, worker behavior change, data deletion or infrastructure mutation.

## Part 760 completed (2026-12-31) — Audit reliability-alert reservation diagnostics

- Issue #334 / PR #335 merged to main as `d68f6648d6303f2c7c00b7e11495fe13c2accbab`.
- Extended Management displays the existing per-guild reservation state and age against its lease (not reserved, active, expired/reclaim eligible). It remains strictly read-only; no reclaim action or worker/API contract change.
- Alert delivery prerequisites (audit notifications enabled and audit log destination) are now explicit in the UI.
- Component tests cover all three reservation states and assert no reclaim action is offered.
- PR CI #52996574376 and post-merge CI #52996877493 passed 7/7. Python 3.11/3.12/3.13 each passed 1,634 tests (44 skipped); Dashboard tests/build, PostgreSQL integration, security-quality and container builds passed. Gemini and Nemotron reviews found no actionable issues; no paid fallback used.
- Railway Bot `26cf1106-4125-437d-93d4-d418e4c60502`, API `c368d901-da7c-4ce4-afe8-ef3355bb8e70`, Dashboard `45d4dee6-99f0-451f-888d-84b892b28bcf`, PostgreSQL `6127b4c1-fd8f-4807-91e6-023b75f6f1e8`: 4/4 online, one replica each, zero warnings/criticals. Bot verifier `b6cbd3fe-5ea9-4e52-9ed8-ba903403035f` zero exception matches/60s; API verifier `d31fcbe6-2665-4d15-a50f-bf590ede4556` HTTP 200/database connected (702 ms); Dashboard verifier `71fb9fa8-98ee-45f5-ba07-a808e2d0df27` displayed SERVER MANAGEMENT.
- No API contract, schema, migration, data deletion or infrastructure mutation.


## Part 761 completed (2026-12-31) — audit notification queue-age snapshot

- Issue #336 / PR #337 merged to main as `20765de05d2e3a3ceaf72e4d70cfdbdf9e315e66`.
- `AuditLogService.notification_statistics` now calculates oldest pending and processing timestamps together using one guild-scoped conditional-aggregate SELECT, reducing five aggregate round-trips to four.
- Response fields, guild isolation, 60s/120s inclusive thresholds, fractional-second flooring and timezone behavior are unchanged. Test asserts query count and shared queue-age statement; event listener cleanup is protected by `finally`.
- PR CI #53000255337 and post-merge CI #53000576627 passed 7/7. Python 3.11/3.12/3.13 each passed 1,634 tests (44 skipped); PostgreSQL integration, Dashboard tests/build, security-quality and container builds passed.
- Gemini review of final commit found no actionable findings. Nemotron free OpenRouter endpoint returned HTTP 429 because the daily free quota was exhausted; paid fallback was skipped.
- Railway Bot `21875bf1-9b97-44d6-af2f-86b800fa43bd`, API `8cc9cd6d-5ac0-4a3b-8815-a6a76998db62`, Dashboard `d8998104-22aa-4ee2-afe5-2aedcc054840`, PostgreSQL `6127b4c1-fd8f-4807-91e6-023b75f6f1e8`: 4/4 online, one replica each, zero warnings/criticals. Bot verifier `4bca0fdb-f0e8-4a93-9a1e-190719d952d4` zero exception matches/60s; API verifier `39bafa6d-e90d-4423-ac8e-ec24aecc223c` HTTP 200/database connected (846 ms); Dashboard verifier `2f1f5e16-dc86-405f-a10f-3ff3ca7294e8` displayed SERVER MANAGEMENT.
- No command, prefix/slash, help, RBAC, audit-event, Dashboard/API contract, schema, migration, lifecycle, data deletion or infrastructure mutation. Dashboard was redeployed and verified; no UI change was required.


## Part 762 completed (2026-12-31) — unified audit notification reliability snapshot

- Issue #338 / PR #339 merged to main as `41e649c72905bbfd70292245aa5b57e7c9e55d8c`.
- `AuditLogService.notification_statistics` now calculates status counts, top-ten failure categories, attempt outcomes and pending/processing queue ages in one guild-scoped SQL statement, reducing five aggregate round-trips to one and giving the returned diagnostics a consistent statement snapshot.
- Preserved response fields, guild isolation, top-ten ordering, alert thresholds, timezone normalization, fractional-second flooring and empty-guild defaults. The summary sentinel yields a result row for empty guilds; `row_number()` ranks failure categories portably.
- First CI run caught SQLite's compound-query syntax restriction when an ordered/limited SELECT was used as a UNION branch. Replaced it with window-function ranking; final CI passed.
- PR CI #53001761748 and post-merge CI #53002096857 passed 7/7. Python 3.11/3.12/3.13 each passed 1,635 tests (44 skipped); PostgreSQL integration, Dashboard tests/build, security-quality and container builds passed.
- Gemini review of final commit found no actionable findings. Nemotron free OpenRouter endpoint returned HTTP 429 because the daily free quota was exhausted; paid fallback was skipped.
- Railway Bot `2d64ab83-8729-4ae4-8f4d-e18bc0482591`, API `ea8b8e9d-0978-4516-98d7-7d65f3fcc96e`, Dashboard `4ed865b4-cff9-4888-bb17-e8898ae68846`, PostgreSQL `6127b4c1-fd8f-4807-91e6-023b75f6f1e8`: 4/4 online, one replica each, zero warnings/criticals, no pending work. Bot verifier `4db71047-a8f5-4dcd-ba8d-cf944b831ea9` zero exception matches/60s; API verifier `19205573-ad4e-44bf-b940-96f28368c621` HTTP 200/database connected (669 ms); Dashboard verifier `b5055120-1e82-4dce-ada2-33a202f1da66` displayed SERVER MANAGEMENT.
- No command/prefix/slash/help/RBAC/audit-event/Dashboard/API contract/schema/migration/lifecycle change, data deletion or infrastructure mutation. Dashboard was redeployed and verified; no UI change was required.


## Part 763 completed (2027-01-01) — Dashboard audit notification reliability telemetry

- Issue #340 / PR #341 merged to `main` as `75ecb7e43370dc848f4d6fb6c29464e46501bfd4`.
- Fixed a verified Dashboard defect: the audit operations API returns nested `stats.statuses`, while the UI read non-existent top-level `stats.pending/processing/failed` properties and silently displayed zero. Dashboard now reads the actual response shape.
- Extended the existing read-only panel with delivered/total counts, failure rate, oldest pending/processing ages, alert signals, top failure categories and attempt outcomes. Existing `logs.view` visibility and `logs.manage` retry/settings gates remain unchanged; no serialized audit payloads are exposed.
- Regression tests use the actual API shape and cover populated metrics plus empty-guild zero/null defaults.
- PR CI #53119741540 and post-merge CI #53120004895 passed 7/7. Python 3.11/3.12/3.13 each passed 1,635 tests (44 skipped); PostgreSQL restore integration, Dashboard tests/build, security-quality and container builds passed.
- Gemini and Nemotron reviews of the final commit found no actionable findings.
- Railway Bot `43f90639-74f4-4124-a1bc-348f524456c0`, API `bb1fc974-5c46-46d7-9452-5172ca43d9a4`, Dashboard `2bf81ead-c06a-43a0-b85b-4eb91b500fec`, PostgreSQL `6127b4c1-fd8f-4807-91e6-023b75f6f1e8`: 4/4 online, one replica each, zero warnings/criticals, no pending work. Bot verifier `8e608b07-fcba-4c56-aedd-b9d2380661ff` zero exception matches/60s; API verifier `c3c287df-7300-4ef6-93d2-79fd6b92c40a` HTTP 200/database connected (712 ms); Dashboard verifier `c2f35c4f-36ed-45c8-b0e5-780d6c57c19b` displayed SERVER MANAGEMENT.
- No API contract, schema, migration, command, prefix/slash/help, RBAC, audit-event or lifecycle change. No data/resource deletion or infrastructure mutation.


## Part 764 completed (2027-01-01) — audit operations API contract regression

- Issue #342 / PR #343 merged to `main` as `b74c1d750bb3afe4be9a0855200caaf18c77387e`.
- Added an authenticated FastAPI route-level regression for `GET /api/v1/guilds/{guild_id}/audit/operations`. It protects the nested `statuses/failures/attempts` maps, total/failure rate/queue ages/alerts, failed metadata limit of 25, default settings/reservation fields, and `logs.view` denial.
- The test stubs only database-backed statistics and failed-row service methods while exercising real FastAPI routing, OAuth session and access checks. A representative failed row includes a serialized payload sentinel; the response asserts that sentinel is not leaked.
- PR CI #53121026609 and post-merge CI #53121277461 passed 7/7. Python 3.11/3.12/3.13 each passed 1,636 tests (44 skipped); PostgreSQL restore integration, Dashboard tests/build, security-quality and container builds passed.
- Gemini and Nemotron reviews of the final commit found no actionable findings.
- Railway Bot `a334daa2-446b-438e-b306-0a3a21168b92`, API `4c7f46bf-8a7d-400c-b600-549ee484334c`, Dashboard `39e2946b-08d7-40f1-9655-f045434ec6a5`, PostgreSQL `6127b4c1-fd8f-4807-91e6-023b75f6f1e8`: 4/4 online, one replica each, zero warnings/criticals, no pending work. Bot verifier `1b1bcfad-f42c-4852-937b-9a27dada3063` zero exception matches/60s; API verifier `6be1849b-204a-443d-b869-4d5b06529972` HTTP 200/database connected (676 ms); Dashboard verifier `6caeebf7-3bae-4e37-814b-6506bd35600e` displayed SERVER MANAGEMENT.
- No production endpoint/API contract/schema/migration/command/Dashboard behavior change. No data/resource deletion or infrastructure mutation.


## Part 765 implementation handoff (2027-01-01)

- Issue #344 / PR #345: align the Dashboard reliability-alert cooldown input with the API's existing integer range. The UI previously used `step="60"`, which rejected valid values such as 61 seconds even though the API accepts every integer from 60 to 86,400.
- Changed only the input step to one second and extended the component test to assert the attribute and save a 61-second value. Existing min/max/required validation, `logs.manage` gating, isolated save payload and backend behavior remain unchanged.
- CI run #53126182144 completed 7/7 jobs on the initial code commit: Python 3.11/3.12/3.13, PostgreSQL restore integration, Dashboard tests/build, security-quality and container builds all passed. Gemini review found no actionable findings; its optional suggestion confirmed the API's matching inclusive range.
- PR CI #53126670287 and post-merge CI #53126897749 passed all 7 jobs; Python 3.11/3.12/3.13 each passed 1,636 tests (44 skipped), PostgreSQL restore integration, Dashboard tests/build, security-quality and container builds passed.
- Gemini review of the final commit found no actionable findings.
- Railway Bot `d420af5a-7229-4795-9232-843128336f60`, API `59ac4bf7-bc83-48c4-b7c9-5d56020fc28d`, Dashboard `6bd29c61-700e-4200-a8ce-4edd1ecbea3d`, PostgreSQL `6127b4c1-fd8f-4807-91e6-023b75f6f1e8`: 4/4 online, one replica each, zero warnings/criticals, no pending work. Bot verifier `ce4faf89-f62f-42c8-b9f2-33ddc4f6cd1e` zero exception matches/60s; API verifier `dc2740da-5602-45e9-b6ff-b0fd81250246` HTTP 200/database connected (758 ms); Dashboard verifier `e9349b8e-f5ac-4850-8b1a-aee4b51f8fa8` displayed SERVER MANAGEMENT.
- Part 765 is complete and deployed. No schema/migration, service/API contract, command/prefix/slash/help/RBAC/audit service or worker lifecycle change; no data/resource deletion or infrastructure mutation.
- No schema/migration, command/prefix/slash/help/RBAC/audit service/API contract or lifecycle change; no data/resource deletion or infrastructure mutation. No paid agent/model/VM/automation used.


## Part 766 implementation handoff (2027-01-01)

- Issue #348 / PR #349: add per-notification audit delivery diagnostics to Extended Management.
- Reuse `AuditLogService.notification_diagnostics`, which already scopes the outbox row to guild + ID and bounds history to 20 attempts. New API route requires only `logs.view` and explicitly serializes attempt IDs/numbers/outcomes/failure categories/retry delays/timestamps; never serializes the outbox payload.
- Dashboard loads details on demand and clears cached details on guild change. Retry and settings actions remain under `logs.manage`; no mutation behavior changed.
- API and Dashboard component regressions added, including a 404 for missing or no-longer-failed rows, a logs.manage-only 403, and a cache-isolation test for guild switches. Retry button now has a descriptive accessible label.
- PR CI #53130446762 and post-merge CI #53130699785 passed 7/7; Python 3.11/3.12/3.13 each passed 1,637 tests (44 skipped), PostgreSQL restore integration, Dashboard tests/build, security-quality and container builds passed. Gemini/Nemotron reviews found no actionable findings.
- Verified actual `dashboard_operation_access` checks current Discord guild membership before per-guild RBAC. The `audit_notification_attempts` table has an existing index on `outbox_id`; no migration required.
- Railway Bot `5fd49ed8-4f61-43df-9923-02aa98504b6a`, API `3d7bab7d-887e-40cd-a0ef-ae800a9e440f`, Dashboard `4664352a-c321-4f39-a5c3-ddd136c14ff6`, PostgreSQL `6127b4c1-fd8f-4807-91e6-023b75f6f1e8`: 4/4 online, one replica each, zero warnings/criticals. Bot verifier `d6379449-81ab-4983-b8e4-7d35f4c05b5b` zero exception matches/60s; API verifier `e038b1f6-1230-4148-99e5-00bacd45ae34` HTTP 200/database connected (1,013 ms); Dashboard verifier `b33d45d4-c781-4fac-9fbf-6b488e8123fd` displayed SERVER MANAGEMENT.
- Part 766 complete and deployed. No schema/migration, data deletion or infrastructure mutation.
- No schema/migration, command/prefix/slash/help, RBAC catalog, audit worker, or lifecycle changes. No data/resource deletion or infrastructure mutation. No paid agent/model/VM/automation used.


## Part 767 implementation handoff (2027-01-01)

- Issue #350 / Part 767 hardens the Part 766 audit delivery diagnostics surface against arbitrary database labels and malformed service results.
- API defines documented failure categories plus bounded `http_100`–`http_599` and optional `_retry_exhausted` labels. Unknown categories/outbox statuses/attempt outcomes normalize to `unknown` in both audit operations and per-notification diagnostics. Statistics maps are normalized and duplicate unknown counts are merged.
- Diagnostics serialization validates IDs, counts, timestamps, retry delays and history shape; accepts ORM or Mapping attempt records; sorts newest-first and caps at 20. SQLAlchemy errors and malformed service results return generic 503; no payload/raw exception details are exposed. Dashboard independently normalizes categories/statuses/outcomes before rendering.
- Added service test for newest 20 order; API tests for unknown category/status/outcome aggregation, mixed ORM/mapping history, 404, logs.view-only access, generic 503 and malformed results; Dashboard test for defensive normalization.
- PR #353 merged to `main` as `4696f29af5617cc0aef9071a984a6725804b315a`; Issue #350 closed. PR CI #53139998726 and post-merge CI #53140266091 passed 7/7. Python 3.11/3.12/3.13 each passed 1,641 tests (44 skipped); PostgreSQL restore integration, Dashboard tests/build, security-quality and container builds passed. Gemini/Nemotron reviews found no actionable findings.
- Additional integration fixes before merge: preserve the valid `rate_limited` label in both Python and TypeScript allowlists; reject malformed Dashboard statistic counts instead of silently dropping them; invalidate diagnostics cache on refresh and reject late guild/refresh responses; project only safe metadata columns in SQLAlchemy queries and return mapping records (tests updated accordingly).
- Railway deploy attempt for latest commit was rejected with: `Deploys on free and trial plans are paused temporarily. Please try again later.` No new deployment was created. Current live Bot `a14190d4-d300-471b-b678-8cd13f226b19`, API `26903d95-c4a3-4c15-bee7-7d12c5ac841e`, Dashboard `f65580f6-2add-43ee-8869-7f7cc0425479` remain on `f2bf1332b283d5ae4afdc28d75b4d02f93e99b76`; PostgreSQL `6127b4c1-fd8f-4807-91e6-023b75f6f1e8` unchanged. All 4 services are online, 1/1 each, zero warnings/criticals and no pending work.
- PR #352 was closed as superseded by #353; its branch was retained. Part 767 is merged and CI-verified, but not production-verified until Railway deploys resume. No schema/migration, retry behavior, data deletion or infrastructure mutation. No paid agent/model/VM/automation used.


## Part 768 implementation handoff (2027-01-01)

- Issue #354 / Part 768 fixes a concrete Extended Management isolation bug: `DashboardOperations` retained its `loaded` flag and guild-scoped arrays when `guildId` changed, so the next server could continue displaying the previous server's backups/jobs/massban requests. In-flight requests could also resolve late and overwrite the current server's data.
- Implementation on `fix/part-768-dashboard-operations-guild-isolation` resets guild-specific data, drafts, previews and one-time restore authorization on guild changes, and uses a monotonic request generation to ignore stale load results/errors/finalizers.
- Added component regressions for switching guilds and an earlier guild's delayed backup response. Lazy loading and existing API permission boundaries remain unchanged.
- Issue #354 / PR #355 merged to `main` as `4fe3a9795da3223fd46c50b2ad227b401e17919c`. Final PR CI #53146571383 and post-merge CI #53147018449 passed 7/7; Python 3.11/3.12/3.13 each passed 1,641 tests (44 skipped), PostgreSQL restore integration, Dashboard tests/build, security-quality and container builds passed. Gemini and Nemotron reviews found no actionable findings. Railway latest-commit redeploy was rejected with `Deploys on free and trial plans are paused temporarily. Please try again later.` Production remains on `f2bf1332b283d5ae4afdc28d75b4d02f93e99b76`; all 4 services online, 1/1 each, zero warnings/criticals. Part 768 is merged and CI-verified but awaits production rollout/runtime verification. No schema/migration, command/RBAC, data deletion or infrastructure change.


## Part 768 final CI and production status correction (2027-01-01)
- Main is `e35a914b9f125005b7a4353cb3c8125648de4217`. Documentation-sync CI #53147360052 passed all 7/7 jobs, including Python 3.11/3.12/3.13, PostgreSQL restore integration, Dashboard tests/build, security-quality and container builds. This closes the previously pending CI note for Part 768.
- Railway rejected a latest-commit redeploy request for main with `Deploys on free and trial plans are paused temporarily. Please try again later.`; no new deployment was created. Production app services remain on `f2bf1332b283d5ae4afdc28d75b4d02f93e99b76`.
- Current production read-back: Dashboard `f65580f6-2add-43ee-8869-7f7cc0425479`, API `26903d95-c4a3-4c15-bee7-7d12c5ac841e`, Bot `a14190d4-d300-471b-b678-8cd13f226b19`, PostgreSQL `6127b4c1-fd8f-4807-91e6-023b75f6f1e8`; all four online, one replica each, zero warnings/criticals/recent failures and no pending work. Parts 767/768 remain production-pending until rollout and API/Dashboard runtime verification.


## Part 769 implementation handoff (2027-01-01)

- Issue #356 / branch `fix/part-769-dashboard-operations-action-isolation` extends Part 768's stale-response protection to all asynchronous action handlers in `dashboard/src/DashboardOperations.tsx`.
- The UI tracks both active guild ID and a monotonic guild generation. Every operation action captures its generation and ignores late success, error and finally updates after the user changes servers (including switching away and back) or the component unmounts. Guild changes reset the shared busy indicator; effect cleanup invalidates pending action generations.
- Requests already submitted remain addressed to the original guild endpoint. No cancellation or automatic replay is introduced; restore and delivery confirmation semantics remain unchanged.
- Added Dashboard tests for delayed backup creation success, delayed preview failure and a guild A→B→A round trip. Issue #356 / PR #357 merged as `7a59c3d7258f1acb2332113926b341edc6876404`. Final PR CI #53151795760 passed all 7 jobs; Python 3.11/3.12/3.13 each passed 1,641 tests (44 skipped), PostgreSQL restore integration, Dashboard tests/build, security-quality and container builds passed. Gemini/Nemotron reviews found no actionable findings. Railway deployment remains pending due to the free/trial deployment pause.
- No schema/migration, command/prefix/slash/help/RBAC/audit-worker semantics, data deletion or infrastructure mutation. Railway deployment remains subject to the free/trial plan pause; no paid agents/models/VMs/automations used.


## Part 769 / Part 770 current handoff (2027-01-01)
- Part 768 (`DashboardOperations` guild data isolation) and Part 769 (all in-flight Dashboard Operations action isolation) are merged to `main`; Part 769 PR #357 merged as `7a59c3d7258f1acb2332113926b341edc6876404`. Final CI #53151795760 passed all 7/7 jobs; Python 3.11/3.12/3.13 each passed 1,641 tests with 44 skipped, plus PostgreSQL restore integration, Dashboard tests/build, security-quality and container builds. Documentation-sync CI #53152170894 also passed 7/7.
- Latest source branch remains `main`. At the start of Part 770, Railway production's Bot/API/Dashboard were healthy but still deployed at application commit `f2bf1332b283d5ae4afdc28d75b4d02f93e99b76` (Part 766); PostgreSQL remained SUCCESS. Thus Parts 767–769 were merged and CI-verified but not yet production-deployed. Current environment read reported 4/4 services online, one replica each, no staged changes and no pending work.
- Part 770 reconciles this distinction across project docs and removes only the duplicated unchecked Railway rollout line. Production rollout must be verified independently after the final documentation commit; do not infer deployment from a successful CI run.
- Issue #172 remains open: no paid Railway Cloud Agent task may be dispatched or bypassed while the usage limit is blocked. Free GitHub Gemini/Nemotron review workflows remain advisory; no paid model, VM, agent or automation was started.


## Part 770 final CI / Railway status (2027-01-01)
- Part 770 PR #358 merged to `main` as `1225114820eee10163f177feb981133ba5a020a3`. PR CI #53153631933 and post-merge CI #53153846020 both passed all 7/7 jobs. Python 3.11/3.12/3.13, PostgreSQL restore integration, Dashboard tests/build, security-quality and container builds all passed. Free Gemini and Nemotron reviews reported no actionable findings.
- Redeploy requests for the existing Bot, API and Dashboard services using the merged `main` commit were all rejected by Railway: `Deploys on free and trial plans are paused temporarily. Please try again later.` No paid plan, billing, Cloud Agent, VM or automation changes were made.
- Production recheck: Bot `a14190d4-d300-471b-b678-8cd13f226b19`, API `26903d95-c4a3-4c15-bee7-7d12c5ac841e`, Dashboard `f65580f6-2add-43ee-8869-7f7cc0425479` remain SUCCESS on Part 766 application commit `f2bf1332b283d5ae4afdc28d75b4d02f93e99b76`; PostgreSQL `6127b4c1-fd8f-4807-91e6-023b75f6f1e8` remains SUCCESS and unchanged. Environment status: 4/4 services online, one replica each, zero warnings/criticals/recent failures and no pending work.
- Parts 767–769 remain merged and CI-verified but production-pending. README's shipped Phase 16 marker correctly remains at Part 766 until deployment and API/Dashboard/Bot runtime verification can be completed.


## Part 771 Dashboard key-collision fix (2027-01-01)
- Root cause confirmed from Dashboard CI logs: sibling `DashboardOperations` and `DashboardExtensions` components both used `key={selectedOverview.guild.id}`, causing repeated React duplicate-key warnings for guild IDs `10` and `20` during workspace selection. The nested `GuildAvatar` key was not the cause and was retained.
- PR #360 merged to `main` as `9b1b6c1bb38b2306edb7099e353c548d5d225ef1`. Both panels now use distinct stable namespaces (`dashboard-operations-<guildId>` and `dashboard-extensions-<guildId>`), preserving remount-on-guild-change semantics. The async guild-switch regression test spies on `console.error` and fails on duplicate-key warnings; `vi.restoreAllMocks()` ensures isolation.
- PR CI #3566 and post-merge CI #3567 passed all 7/7 jobs: Python 3.11/3.12/3.13, PostgreSQL restore integration, Dashboard tests/build, security-quality and container builds. Dashboard CI log inspection found zero duplicate-key warnings. Gemini and Nemotron reviews completed with no remaining actionable findings.
- Railway deployment remains blocked by the free/trial pause; the production Bot/API/Dashboard commit remains Part 766 `f2bf1332b283d5ae4afdc28d75b4d02f93e99b76`. All four services remain online and healthy; no code deployment, schema/data change, secret/variable change, billing change, or infrastructure change was made.


## Part 770 / Part 771 final handoff correction (2027-01-02)
- Part 770 has two related documentation PRs: PR #358 (`1225114820eee10163f177feb981133ba5a020a3`) reconciled the release docs; follow-up PR #359 (`8b921e9e17d5669756c9adfafddf27efa7d636fe`) recorded the final Railway pause and post-merge production baseline. PR #359 post-merge CI #53154392038 passed.
- Part 771 PR #360 merged as `9b1b6c1bb38b2306edb7099e353c548d5d225ef1`; PR CI #3566 and post-merge CI #3567 passed all 7/7 jobs, and Dashboard logs confirmed zero duplicate-key warnings.
- README's implementation marker now aligns with roadmap/release checklist at Part 771. This is source/CI status only: Railway production Bot/API/Dashboard still run Part 766 application commit `f2bf1332b283d5ae4afdc28d75b4d02f93e99b76`; PostgreSQL unchanged. Railway free/trial deployment pause remains the sole blocker to rolling out Parts 767–771.
- No application changes, DB/schema/data changes, deletions, environment changes, service/volume changes, billing changes or paid agents/models/VMs/automations were made in this documentation reconciliation.

- Part 772 CI contract correction: `tests/test_release_documentation.py` defines the Phase 16 marker as the latest fully completed release-checklist part, not the latest merged source part. Parts 767–771 retain open production rollout items, so README must intentionally stay at Part 766 until Railway deployment/runtime checks are complete. A first CI run caught the temporary Part 771 marker; it was corrected and a new full CI run is in progress.


## Part 773 — Production rollout completed (2027-01-02)
- Railway resumed free/trial deployments. Main commit `dd98cb6f1810e0dc0112ebbef4156912662b3322` is now live on all three application services.
- Bot deployment `8b46f279-54bb-4be5-9bdb-f52f7ce7081a` SUCCESS; verifier `039eff1d-ec67-4834-86ec-7d737f23be40` VERIFIED with 0 lines matching `Traceback (most recent call last)` over 60 seconds.
- API deployment `3793b7f9-d541-4b88-b84b-03787fc7cac9` SUCCESS; verifier `dd1753bc-9902-4d1b-8654-fd538dfbc0fc` VERIFIED: private `GET /health/ready` returned HTTP 200, `status=ready`, `database=connected`, 734 ms.
- Dashboard deployment `0da7a518-8370-4808-b9a5-5adcdd6e216f` SUCCESS; verifier `7053a169-ec58-4cdc-9f82-1524eccaefde` VERIFIED: browser opened `/`, title `Calypsa Dashboard`, saw `Connect your Discord account` and `Continue with Discord`. Public URL: `https://calypsa-dashboard-production.up.railway.app/`.
- PostgreSQL deployment `6127b4c1-fd8f-4807-91e6-023b75f6f1e8` unchanged. Final environment status: 4/4 services online, one replica each, zero warnings/criticals/recent failures, no pending work.
- Parts 767–771 are now production-deployed and runtime-verified; Part 772 documentation is complete. README Phase 16 marker advances through Part 773. No DB/schema/data, secrets/variables, service/volume, billing or infrastructure changes.
- Part 772 PR CI #53229651708 and post-merge CI #53229891788 passed 7/7 jobs; Python 3.11/3.12/3.13 each 1,641 passed, 44 skipped; PostgreSQL restore integration, Dashboard tests/build, security-quality and container builds passed. Gemini/Nemotron advisory reviews passed.


## Part 774 — Authoritative release status reconciliation (2027-01-02)
- This entry supersedes earlier historical notes in this file claiming the Railway free/trial pause still blocks Parts 767–771. Railway resumed deployments and all Parts 767–771 are deployed and runtime-verified.
- Current production application commit at the time of this check: `34f1052af54f1b3778d273c6464e843905dbe939`. Bot deployment `c7c5e0df-d2a7-4048-a997-66f4b41d4f68`; API `ff1700cc-6f78-4485-a823-e4c2f1a0f896`; Dashboard `38408bdc-8e92-4278-bd9d-d26e4da51ddc`; all three deployments SUCCESS on the same commit. PostgreSQL `6127b4c1-fd8f-4807-91e6-023b75f6f1e8` unchanged.
- Latest production runtime verifiers: Bot `dfa3227f-fb8e-4aa7-a973-24b28ee2f439` VERIFIED (0 traceback matches / 60 seconds); API `8528e81b-b405-46b9-922d-961763082bfd` VERIFIED (private `/health/ready` HTTP 200, `database=connected`, 683 ms); Dashboard `f2984069-0cf8-4cc6-9b02-112dbdcd12aa` VERIFIED (title `Calypsa Dashboard`, Discord sign-in entry point visible).
- Final environment status: 4/4 services online, one replica each, zero warnings/criticals/recent failures and no pending work.
- Part 772 moderation pagination deduplication was implemented in PR #362, merged as `c4b4e0afe0274a2280b4385904bdd7b972574c10`; PR CI #3570 and post-merge CI #3571 passed 7/7. Deduplication uses stable case IDs within a response and across appended pages while preserving order, cursor, filters and guild/request-generation guards. Gemini/Nemotron review notes were verified against the implementation and fixture; no actionable finding remained.
- The documentation-only PR #363 is superseded by Part 774's reconciled records; it must not be merged as-is because its branch contains stale deployment-blocker statements and predates the production closeout.
- No DB/schema/data, secrets/variables, service/volume, billing or infrastructure changes; no deletions or paid agent dispatch.


## Part 775 implementation handoff (2027-01-02)
- Issue #368 / branch fix/part-775-moderation-cursor-progress hardens Dashboard moderation-case pagination. Before this part, loadModerationCases(append=true) deduplicated IDs but assigned payload.next_cursor without verifying progress. An equal or increasing cursor could leave the Load more action available indefinitely and repeat the same/overlapping API page.
- Implementation validates the cursor as a positive safe integer. Initial loads accept a valid cursor; appended pages accept it only when it is strictly less than the previous cursor. Invalid, null, equal or increasing cursors terminate pagination while preserving already loaded cases.
- Added a Dashboard regression where an appended page returns an increasing cursor. Existing pagination regression is updated to return the same cursor and assert that Load more disappears. Ordering, filters, stable-ID deduplication, guild/request-generation guards and permissions remain unchanged.
- Current production main baseline before Part 775: 8751bf618d18ec937d263c39165f7ca6c975ed72; production Bot/API/Dashboard were deployed to this commit, PostgreSQL unchanged. Part 775 remains unmerged and not production-deployed until CI, merge and runtime verification complete.
- No schema/migration, data deletion, secrets/variables, service/volume, billing or infrastructure changes. No paid agent/model/VM/automation dispatch.


## Part 775 production closeout (2027-01-02)
- PR #369 merged as bcbf712a252b6d85dc674a22ed4367f77877af36. PR CI #53236292569 and post-merge CI #53236520294 passed 7/7 jobs. Python 3.11/3.12/3.13 each passed 1,641 tests / 44 skipped; PostgreSQL restore integration, Dashboard tests/build, security-quality and container builds passed. Gemini and Nemotron reviews found no actionable findings.
- Railway Bot deployment a2f27291-1ecc-4bf7-974f-b9c5bff99ece, API 85b845c6-b812-489a-b088-46420e908de2 and Dashboard 3d464aa0-4753-4f9f-a8a9-e8bdc1575e06 all SUCCESS on commit bcbf712a252b6d85dc674a22ed4367f77877af36. Verifiers: Bot 28d9dd44-d084-450d-9b37-52a6504c7a80 VERIFIED (0 traceback matches / 60s); API 3b99cf5c-1980-4119-8254-24ee66c8291a VERIFIED (private /health/ready HTTP 200, database connected, 714 ms); Dashboard d15cc3b3-9358-48e4-9d84-a2f4ee1a0f48 VERIFIED (Dashboard title and Discord sign-in visible).
- PostgreSQL 6127b4c1-fd8f-4807-91e6-023b75f6f1e8 unchanged. Final Railway status: 4/4 services online, one replica each, zero warnings/criticals/recent failures and no pending work.
- README Phase 16 release marker advances through Part 775 after this closeout. No database/schema/data, secrets/variables, billing, services/volumes or infrastructure changes; no deletions or paid agent dispatch.


## Part 776 implementation handoff (2027-01-02)
- Issue #372 / branch `fix/part-776-audit-cursor-validation` validates audit-history cursor metadata at every Dashboard ingress point: initial workspace, filter results, clear-filter results and appended pages.
- `normalizeHistoryCursor` accepts only positive safe integers. Appended audit pages must return a strictly lower cursor than the one used for the request; invalid, equal, increasing, fractional, negative or unsafe cursors terminate pagination while preserving already loaded events.
- The same normalizer now backs moderation pagination from Part 775, eliminating duplicate validation logic.
- Added tests for invalid initial audit cursors and a repeated cursor on an appended audit page.
- Part 775 production baseline is `bf4a6e776a53b892cb3edadbf64653ca0d051423`; Bot/API/Dashboard deployments reported SUCCESS and PostgreSQL remains unchanged. Part 776 is unmerged and not production-deployed pending CI.
- No data/schema/migration, secrets/variables, deletion, billing or infrastructure changes. No paid agent/model/VM/automation dispatch.


## Part 776 production closeout — authoritative snapshot (2027-01-02)
- This entry supersedes earlier Part 776 implementation-handoff statements that it was unmerged or not production-deployed, and supersedes older rollout-pending notes for Parts 767–775.
- Part 776 PR #372 merged as `59178665e917fe27cb20bc963d020121a83c14c9`. Dashboard now validates audit-history cursors from initial workspace data, filter/clear responses and appended pages with a shared positive-safe-integer normalizer. Appended cursors must strictly decrease; invalid, equal or increasing cursors stop pagination without discarding loaded events. The same normalizer is used for Part 775 moderation pagination.
- PR CI run `53237457148` and post-merge CI run `53237742721` each passed 7/7 jobs. Python 3.11/3.12/3.13 each passed 1,641 tests (44 skipped); PostgreSQL restore integration, Dashboard 139 tests/build, security-quality and container builds passed. CI shows existing dependency/framework deprecation warnings; no new actionable warning or failure.
- Railway production app commit `59178665e917fe27cb20bc963d020121a83c14c9`: Bot deployment `25e6c392-d6ef-4cab-8470-e5e3c8715508`, API `2d75c85e-6061-4156-ba89-fd94bfc63682`, Dashboard `b9281ea3-3269-4b0d-83c0-a2dfca52bb39`, PostgreSQL `6127b4c1-fd8f-4807-91e6-023b75f6f1e8`. API readiness returned HTTP 200 and database connected; Dashboard sign-in entry point rendered; Bot verifier matched zero Python tracebacks over 60 seconds. Final environment check: all four services online, one replica each, zero warnings/criticals/recent failures.
- No schema/migration/data changes, deletion, secrets/variables, billing, services/volumes or infrastructure mutation. No paid agent/model/VM/automation dispatch.


## Part 777 implementation handoff (2027-01-02)
- Issue #374 / PR #374 / branch `fix/part-777-moderation-clear-cursor`.
- Found a missed moderation cursor ingress in `dashboard/src/App.tsx::clearModerationFilters()`: unlike `loadModerationCases()`, it assigned `payload.next_cursor` directly. This allowed negative, fractional, unsafe-integer or string cursor values to bypass Part 775/776's shared validation and later be sent as `before_id`.
- The clear-filter path now uses `normalizeHistoryCursor(payload.next_cursor)` and normalizes `payload.cases` with `Array.isArray`. Audit workspace, filter and clear-filter ingress points also normalize `events` collections before state update.
- Added parameterized invalid-cursor regressions and malformed-cases regression. First CI attempt exposed test setup racing the guild workspace load; tests were corrected to wait for the moderation-history empty state before clicking Clear filters. Re-run CI on updated head.
- Part 775 verification issue #370 remained open despite its PR/CI/production evidence already being complete; Part 777 documentation closeout will reconcile and close it after the final production release.
- No schema/data/migration, deletion, secrets/variables, billing or infrastructure changes; no paid agent/model/VM/automation dispatch.


## Part 777 production closeout — authoritative snapshot (2027-01-02)
- Part 777 PR #374 merged as `75139090292e409e2eb510de82ee69d81c9d798d`. Fixed the missed moderation clear-filter cursor ingress by applying shared `normalizeHistoryCursor()`; malformed moderation `cases` and audit `events` collections from workspace, filter and clear responses are normalized to empty arrays before rendering.
- Added regression coverage for moderation cursors `-1`, fractional, unsafe integer and string values; malformed case collection; malformed audit events in workspace/filter/clear responses. Dashboard tests now total 147 passed across 6 files.
- PR CI #53239926996 and post-merge CI #53240198118 each passed 7/7 jobs. Python 3.11/3.12/3.13 each passed 1,641 tests (44 skipped); PostgreSQL restore integration, Dashboard 147 tests/build, security-quality and container builds passed. Gemini and Nemotron reviews found no actionable findings after final review.
- Railway production app commit `75139090292e409e2eb510de82ee69d81c9d798d`: Bot `5526ef67-c5ab-4876-aee1-86ed155aad25`, API `acacdef4-ea9b-45e8-a754-7e9129cc9bd6`, Dashboard `bc8dcb66-baac-4154-8e25-cd3dfea5a7da`, PostgreSQL `6127b4c1-fd8f-4807-91e6-023b75f6f1e8` unchanged. API readiness HTTP 200/database connected in 751 ms; Dashboard sign-in entry point visible; Bot zero Python traceback matches over 60 seconds.
- Final environment: 4/4 services online, one replica each, zero warnings/criticals/recent failures, no pending deployments. No schema/data/migration, secrets/variables, billing, service/volume or infrastructure changes; no deletion or paid agent dispatch.
- Part 775 verification follow-up issue #370 closed as completed with its original CI/deployment evidence. README Phase 16 release marker advances through Part 777.


## Part 777 README consistency follow-up (2027-01-02)
- Corrected a stale final README paragraph that still claimed the Phase 16 release marker was at Part 776, despite the authoritative top-level status, release checklist and Part 777 production closeout all advancing it through Part 777.
- Documentation-only reconciliation; no application, Dashboard/API contract, schema/data, secrets, billing or infrastructure changes. Production remains on `main` commit `2d3662577b1a216b7038195af9c4f1c1bdfe7127`.
- Latest Part 777 production verifiers remain VERIFIED: Bot `97615820-fdfa-4a93-8c1d-edbbaf532621` (0 traceback matches/60s), API `27dda043-12c8-40d5-a0e8-7f66aee44a74` (HTTP 200/database connected, 710 ms), Dashboard `4b6a7862-ee3e-497b-9bc5-40f4109eaafe` (Discord sign-in entry point visible). PostgreSQL unchanged; no deletion or paid agent dispatch.


## Part 778 production and legacy-branch audit (2027-01-02)
- Audited the current GitHub default branch, open PRs/issues, recent commits, legacy feature-branch divergence and Railway production after Part 777. `main` remains the only active development/production source; no open PRs were present and issue #172 remains the sole open project issue.
- Railway production is healthy on documentation commit `0baa5f22c2ae63b9f1a54d2f62e201fa4b92001b`: Bot `b40f25ed-af52-4a64-9526-7ac975966302`, API `eaf9612d-1c5d-4c0b-857a-b695c6c6fccb`, Dashboard `f5565eb5-f1a5-492d-ab1a-086b91b5a79a`, PostgreSQL `6127b4c1-fd8f-4807-91e6-023b75f6f1e8`. All 4/4 services are online with one running replica each, zero warnings/criticals/recent failures and no pending Railway work.
- New Railway runtime verifiers on the current deployments all VERIFIED: Bot `005f1266-a27a-4bb3-9fb5-68709b3c72ea` (0 traceback matches/60s); API `f4dc1627-d2a7-48e7-8a35-f8ba62c13a7a` (private `/health/ready` HTTP 200, database connected, 746 ms); Dashboard `e1a718e3-122f-43a0-a8e0-e69c81da6e1c` (page title Calypsa Dashboard; Discord sign-in entry visible).
- Reviewed preserved feature branches without merging or deleting them. Legacy branches are materially behind/diverged from `main`: reaction-role panels (32 ahead/512 behind), complete permission catalog (21/714), dashboard live operations (20/510), guild-list diagnostics (3/727), encrypted B2 backups (14/396), Dashboard DNS/loading (6/726), and Dashboard deployment/voice dependencies (19/740). The main branch already contains the corresponding current implementation/documentation surfaces for reaction-role panels, the 40-key RBAC catalog, Dashboard operations, guild discovery diagnostics, encrypted PostgreSQL B2 backups, Nginx DNS/loading, and runtime voice dependencies. These stale branches are retained as historical references; do not merge their divergent histories or delete them without explicit review.
- Issue #172 remains blocked: the only Railway Cloud Agent dispatch path is billable and previous attempts hit HTTP 402 agent usage limit. No Cloud Agent, VM, paid model, recurring automation, CLI/API dispatch workaround, billing change or new spend was initiated. GitHub advisory reviews remain supplementary and do not satisfy Railway Agent acceptance criteria.
- No application code, Dashboard/API contract, database schema/data, secrets, Railway variables/services/volumes or billing configuration changed during this audit. No deletions or destructive operations.


## Part 779 production closeout — authoritative snapshot (2027-01-02)
- Part 779 adds a read-only inventory of up to 25 persistent ticket panels to Dashboard Extended Management. The authenticated `/api/v1/guilds/{guild_id}/community` response is guild-scoped, newest-first and bounded; it serializes exactly panel ID, channel ID, message ID, creator ID, active state and creation timestamp. No transcript/content is returned. The Dashboard renders activation state and a validated Discord message link; missing/malformed optional arrays normalize to `[]`. Publish/deactivate/full paginated inventory remain bot-only.
- API tests cover guild scope/order/limit, exact metadata keys, and 403 when `community.manage` is false or absent; Dashboard test covers rendering and Discord deep-link navigation. The existing Alembic migration `0072_ticket_panels` already creates the table and was previously applied to production; no schema change was required. The route's production access guard checks `community.manage` before opening the database session.
- PR #380 merged as `375f4e063d8edda9a8ca05e1f32aeb3171131015`; issue #379 closed. PR CI #53290442872 and post-merge CI #53290655398 passed all 7 jobs. Python 3.11–3.13, PostgreSQL restore/concurrency integration, Dashboard tests/build, security-quality and container builds passed. Gemini and Nemotron reviews completed; advisory findings were triaged, and exact-key/permission-denial tests were added. No actionable blocker remained.
- Railway production on application commit `375f4e063d8edda9a8ca05e1f32aeb3171131015`: Bot `7a2fbc83-b4d8-435e-b222-05a388ebc936`, API `869eacd3-fc3a-4a31-aa4f-3b322f72f4d8`, Dashboard `7b4f8eb4-a77d-4b28-8f58-08a05ee14d5b`, PostgreSQL `6127b4c1-fd8f-4807-91e6-023b75f6f1e8` unchanged.
- Runtime verifiers VERIFIED: API `b5b8dd8a-5819-4245-b0c3-6f5d320abcd2` (private `/health/ready` HTTP 200, database connected, 2,433 ms); Dashboard `34e1d1b6-c7c6-4437-a108-9395f482a8cf` (Discord account connection and sign-in action visible); Bot `a055f22d-374e-4762-9664-9d7d1b8b61fe` (0 Python traceback matches/60s). An initial Dashboard verifier had a bad body-text expectation for the page title; the page was healthy, and a corrected verifier passed on the same deployment.
- Final Railway environment: 4/4 services online, one replica each, zero warnings/criticals/recent failures and no pending work. No schema/data, secrets/variables, services/volumes, billing or infrastructure changes; no deletions or paid Railway Agent/VM/automation dispatch.
- Issue #172 remains open because Railway Cloud Agent dispatch is billable and blocked by the previous HTTP 402 usage limit. Do not bypass via CLI/API or enable paid automation.


## Part 780 completed — Dashboard ticket-panel pagination (2027-01-02)
- Issue #381 closed by PR #382; branch `feat/part-780-dashboard-ticket-panel-pagination`; merge commit `0874130b4bad617bfc7953bed5ae221e4f1385af`.
- Added `GET /api/v1/guilds/{guild_id}/community/ticket-panels` using `CommunityWorkflowService.list_ticket_panels_page`, shared authenticated guild access and `community.manage`. Limit 1–25, page 1–1000, status `all|active|inactive`; response contains six metadata fields plus pagination metadata.
- Dashboard Extended Management now uses authoritative page-1 metadata, Previous/Next, status filtering, stale-request guards, loading/error/empty and malformed-response handling. Ticket transcripts are not exposed; publish/deactivate remain bot-only. No schema migration, data mutation or worker lifecycle changes.
- API tests cover valid/empty/invalid/RBAC paths; Dashboard tests cover first page, next/previous, filter reset, genuine empty results and malformed responses. The initial CI run found the API/test double referenced the wrong class; fixed to the existing `CommunityWorkflowService`. The first-page lookahead was also corrected so exactly 25 records do not falsely enable Next.
- PR CI #53293285548 and post-merge CI #53293508473 passed 7/7 jobs. Python 3.11/3.12/3.13 each passed 1,655 tests / 44 environment-gated skips; PostgreSQL restore integration, Dashboard build, security-quality and container builds passed. Gemini review found no actionable findings; Nemotron's valid empty-page test gap was closed and its false-positive guild/stale-request notes were checked against the shared access callback and captured request-version closure.
- Railway production deployments on main commit `0874130b4bad617bfc7953bed5ae221e4f1385af`: Dashboard `b5af5ecb-7346-4cc7-a183-e65db4759b5c`, API `1b6a3df8-b14f-49d3-9d19-784a60b21995`, Bot `33108e91-1aa6-4716-aa60-3859f1591218`; PostgreSQL `6127b4c1-fd8f-4807-91e6-023b75f6f1e8` unchanged. 4/4 online, one replica each, zero warnings/criticals/recent failures, no pending work.
- On the latest main commit `abd16f863f1a13111d6ba3ac7cef1c4b5dc449a6`, corrected runtime verifiers passed on the current production deployments: Bot `f049ac3d-ec28-4536-9a82-bfe3c69537ba` (0 traceback matches over 60 seconds), API `f66b9583-3ef7-4d8f-aca3-746f57bf00e7` (`/health/ready` HTTP 200/database connected, 635 ms), and public Dashboard `90f94c77-e7f9-49ac-87cb-e249ecd5846d` (SERVER MANAGEMENT, Connect your Discord account and Continue with Discord visible). Earlier Dashboard checks used a private address or an incorrect expected page-text assertion; the corrected public verifier passed.
- No deletions, destructive DB operations, schema/data changes, secrets/variables, services/volumes, billing or infrastructure changes. No paid Railway Agent/VM/automation dispatch. Issue #172 remains open because Railway Cloud Agent dispatch is billable and blocked by the previous HTTP 402 usage limit.

## Part 781 completed — Dashboard persistent ticket-panel deactivation (2027-01-02)
- Branch: `feat/part-781-dashboard-ticket-panel-deactivation`; PR #385. Adds `DELETE /api/v1/guilds/{guild_id}/community/ticket-panels/{panel_id}` guarded by `community.manage` before DB access and guild-scoped by the existing `CommunityWorkflowService.deactivate_ticket_panel`.
- The API persists inactive state first, retains the panel row and Discord message, then best-effort PATCHes the original message to disable the exact `calypsa_ticket_open:{panel_id}` component. The existing interaction handler checks the DB, so an unsuccessful Discord edit cannot re-enable ticket creation. The API records the existing metadata-only `ticket_panel_deactivated` audit event with the message-update result.
- Dashboard exposes Deactivate only for active panels, invalidates in-flight page reads, refreshes the selected guild after mutation and warns when the database state is inactive but Discord could not update the retained button. No ticket transcripts or message content are returned.
- API tests cover permission-before-DB, guild scoping, component payload, audit metadata, Discord 403/404/500/502/503/504 responses, unexpected transport timeout and already-inactive idempotency/no PATCH. Dashboard regression verifies the warning, refresh to inactive state and absence of a Deactivate action for inactive rows. Unexpected non-HTTP Discord client errors are logged and treated as `message_updated=false`; cancellation remains unsuppressed.
- Final PR CI #53295465601 and post-merge CI #53295732680 passed 7/7 jobs. Python 3.11/3.12/3.13 each passed 1,665 tests / 44 environment-gated skips; PostgreSQL restore integration passed; Dashboard 149 tests/build, security-quality and container builds passed. Gemini final-head review found no actionable issues. Nemotron's earlier observations were triaged; unexpected transport handling and already-inactive tests were added. The final on-demand free Nemotron review was skipped because the shared daily quota was exhausted; no paid fallback was used.
- PR #385 merged as `8a3339852a2eb612e20e0c4955f5030ace6831c8`. Production Bot `f3936b98-c83f-4b8b-a558-687e512e9e3c`, API `e6968891-5802-4676-b1f5-cae9f2b681e1`, Dashboard `e2340698-7fdc-454f-bb88-79e5bb26ad18` deployed SUCCESS on the same commit; PostgreSQL `6127b4c1-fd8f-4807-91e6-023b75f6f1e8` unchanged. Runtime verifiers: Bot `7a2200ff-7bd0-4a78-90d1-8bd559c106da` (0 tracebacks/60s), API `b010f6c4-1d9b-4921-88ee-b7404ddc6110` (HTTP 200/database connected, 739 ms), Dashboard `7537c1fb-73bc-4457-8be1-e32f164540ce` (public page and Discord sign-in controls visible). Production 4/4 online, one replica each, zero warnings/criticals/recent failures, no pending work.
- No panel/message/ticket/transcript deletion, schema migration, data reset, secrets/variables, service/volume, billing or infrastructure changes. No paid Railway Agent/VM/automation dispatch. Issue #172 remains open because Railway Cloud Agent dispatch is billable/blocked by the prior HTTP 402 usage limit.



## Part 782 completed — Dashboard persistent ticket-panel publishing (2027-01-02)
- Issue #387 closed after implementation and production verification; branch `feat/part-782-dashboard-ticket-panel-publishing`; PR #388 merged as `3727b6186075cbb5e70668069fcf99a019c929c7`.
- Adds a `community.manage`-guarded Dashboard API publish route and text-channel picker in Extended Management. The endpoint validates the guild channel list and configured category, posts one inert placeholder, persists the binding inactive, adds the existing persistent button custom ID, then activates the database row and records metadata-only `ticket_panel_published` audit details.
- Failure handling preserves all rows/messages. Component activation failure best-effort removes components and enforces inactive DB state. An ambiguous Discord message POST is never retried; the response instructs the operator to inspect the channel before another attempt.
- Existing prefix/slash `;ticket panel` and `/ticket panel` commands are unchanged. No migration/schema changes.
- API tests cover strict payload, permission-before-DB/Discord, guild channel validation, successful staging/audit and ambiguous POST no-retry. Dashboard tests cover successful publish and no retry on uncertain API outcome.
- PR CI #53298238323 and post-merge CI #53298499489 each passed 7/7 jobs. Python 3.11/3.12/3.13 each passed 1,670 tests / 44 environment-gated skips; PostgreSQL restore integration passed; Dashboard tests/build, security-quality and container builds passed. Gemini final-head review found no actionable findings. An earlier test run caught the missing README Part 782 history heading; it was added and the final matrix passed.
- Production Bot `9db09bce-86f3-4834-9ee8-9f6afaf18798`, API `925d6252-618f-49e6-b05b-451e04ab2d5f`, Dashboard `58b12676-60f3-4e3c-a3d3-11fc2dbcc665` deployed SUCCESS on the merged commit; PostgreSQL `6127b4c1-fd8f-4807-91e6-023b75f6f1e8` unchanged. Runtime verifiers: Bot `a97ccc8f-cbd5-4f71-a4a8-ec197362c5bd` (0 traceback matches/60s), API `e1f62223-4202-4410-a6f2-3c93c1cd1dc8` (`/health/ready` HTTP 200/database connected, 631 ms), Dashboard `07b93920-db8e-41c4-aa0d-07f5680b9cc0` (SERVER MANAGEMENT and Discord sign-in entry visible). Production 4/4 online, one replica each, zero warnings/criticals/recent failures, no pending work.
- No existing panel/message/ticket/transcript/row/branch/service/resource was deleted. No schema/data reset, paid Railway Agent/model/VM/automation dispatch, billing or unrelated infrastructure change. Issue #172 remains open because its Railway Agent acceptance requires a billable dispatch blocked by HTTP 402.


## Part 783 completed — Paginated Dashboard ticket inventory and closed-ticket history (2027-01-02)
- Issue #390 closed; branch `feat/part-783-dashboard-ticket-inventory`; PR #391 merged as `51a640491d45488aa4f49fb6a6014177cfbc8bdd`.
- Adds guild-scoped `GET /api/v1/guilds/{guild_id}/community/tickets`, requiring `community.manage` before DB access, with bounded newest-first pagination, all/open/closed/other status filters and optional opener ID filter. The service query selects metadata columns plus SQL transcript `IS NOT NULL`; transcript text is never selected or returned.
- Dashboard adds ticket history/inventory filters, Previous/Next navigation, stale-request protection, clearing of stale rows while loading, and metadata-only rows. Open-ticket closure still uses the existing durable bot job path.
- Prefix/slash ticket list/history/close/finalize behavior remains supported. No schema migration.
- Final PR CI #53300563269 and post-merge CI #53300805816 each passed 7/7 jobs. Python 3.11/3.12/3.13 each passed 1,675 tests / 44 skipped; PostgreSQL restore integration, Dashboard 152 tests/build, security-quality and container builds passed. Gemini final-head review found no actionable findings.
- Production Bot `5543c424-f06d-49cc-9820-43a1140a4cbd`, API `29a452be-1031-4912-a31e-2e91221a2c42`, Dashboard `e812c8c3-c7b5-4e14-8356-8428eadd16bb` deployed SUCCESS on the merged commit; PostgreSQL `6127b4c1-fd8f-4807-91e6-023b75f6f1e8` unchanged. Runtime verifiers: Bot `16f7d22e-b81b-4b71-86d3-b3bc58356d4a` (0 traceback matches/60s), API `ac8b8950-c193-4705-8fc2-8f7c2bb53f21` (`/health/ready` HTTP 200/database connected, 1,000 ms), Dashboard `ee3afa60-04aa-4505-9053-0c9976655f6a` (server-management page and Discord sign-in visible). Production 4/4 online, one replica each, zero warnings/criticals/recent failures, no pending work.
- No ticket/transcript/message/panel/row/branch/service/resource deletion, schema/data reset, paid agent/model/VM/automation dispatch, billing or unrelated infrastructure change.

## Part 784 complete — Dashboard ticket settings hydration (2027-01-02)
- Issue #393; branch `fix/part-784-dashboard-ticket-settings-hydration`.
- Found a data-preservation bug: Extended Management rendered ticket category/staff-role/transcript-channel inputs as blank on load because the existing `/community` response omitted `GuildTicketSettings`. Saving any one field could overwrite the other stored values with null.
- The `/community` serializer now includes `ticket_settings` metadata (`category_id`, `staff_role_id`, `transcript_channel_id`, `updated_by`, `updated_at`) through the existing guild-scoped `community.manage` route; the Dashboard hydrates all three inputs from the selected guild response.
- API tests cover configured metadata; serializer tests cover explicit nulls; Dashboard tests cover hydration and saving one field while retaining the others. No schema/migration, ticket lifecycle or prefix/slash behavior changes.
- PR #394 merged; PR CI #53302469738 and Gemini review #53302469752 passed, post-merge CI #53302769591 passed 7/7, and production source `30c3ff57a00f5963696f017cce1b2b4534b16fcc` deployed. No schema/data changes or deletions.

## Part 785 complete — Dashboard ticket operations summary (2027-01-02)
- Issue #395; branch `feat/part-785-dashboard-ticket-operations-summary`.
- Reuses `CommunityWorkflowService.ticket_operations_summary`, which returns open/closed/other ticket counts and active/inactive panel counts from one aggregate SQL statement without loading ticket rows or transcript content.
- Adds the summary to the existing `community.manage`-protected `/community` response and renders the five counts in Extended Management, separate from paginated ticket details. Existing bot `;ticket stats` and `/ticket stats` commands remain unchanged.
- API/UI regression coverage and Dashboard API/feature-map documentation added. PR #396 merged; PR CI #53303305953 and Gemini review #53303305983 passed, post-merge CI #53306509859 passed 7/7, and Bot/API/Dashboard production rollout completed with runtime verifiers.
- No ticket/transcript/message/panel/row/branch/resource deletion, schema/data reset, paid agent/model/VM/automation dispatch, billing or infrastructure change.


## Part 786 complete — Confirmed single-member Dashboard moderation (2027-01-02)
- Issue #397; branch `feat/part-786-dashboard-live-moderation`.
- API endpoint `POST /api/v1/guilds/{guild_id}/moderation/actions` requires the action-specific permission before DB access, validates a single ASCII snowflake, bounded reason, exact `EXECUTE MODERATION` phrase and timeout-only duration, and enqueues one `moderation_action` job with max_attempts=1. It never calls Discord.
- Dashboard guild overview returns five action-specific capability flags; Extended Management adds a single-member confirmed form. Worker-side execution still rechecks membership, RBAC, Discord permissions, hierarchy and exemptions via existing `ModerationService`.
- PR #398 merged as `01314d68c936968286518419cccf7a4f0ac0c142`; PR CI and post-merge CI #53308402844 passed 7/7, Gemini final-head review had no actionable findings, and Bot/API/Dashboard production verifiers all passed. No bulk actions, schema migration, data reset, deletions, paid agent/model/VM/automation, billing or infrastructure changes.


## Production closeout — Parts 784–786 (2027-01-02)
- Current production source: `01314d68c936968286518419cccf7a4f0ac0c142`. PRs #394, #396 and #398 merged; Part 786 post-merge CI #53308402844 passed 7/7 jobs.
- Railway Bot `893ffc5c-180f-4d12-87ee-5503d5c42a49`, API `ee752b18-c0bc-4e01-a9e2-0b6f224c6ff4`, Dashboard `898142c1-426f-43e1-ae2c-cb01f6a7bed7` are SUCCESS; PostgreSQL `6127b4c1-fd8f-4807-91e6-023b75f6f1e8` unchanged. Verifiers: Bot `a53907eb-65b2-4e6d-a8e7-d7543913e3d7` (0 traceback matches/60s), API `11a0a603-a003-40f8-a250-f3b7312b1a1b` (ready, DB connected, HTTP 200), Dashboard `31076280-a987-49f6-a014-7079613bdc6b` (public sign-in entry visible), all VERIFIED.
- Production environment 4/4 online, one replica each, zero warnings/criticals/recent failures and no pending work. No schema/data/resource deletion or paid agent/model/VM/automation/billing/infrastructure changes.

## ## Part 787 completed — Safe Discord role creation from Extended Management (2027-01-02)
- Issue #400; PR #401 merged as 08eec335.
- Adds POST /api/v1/guilds/{guild_id}/discord-roles guarded by roles.manage before DB access. Strict payload: printable name (1–100 chars), optional #RRGGBB, exact CREATE DISCORD ROLE; API queues one role_action job and never calls Discord.
- Dashboard adds a safe role creation form and capability flag. Worker re-fetches actor/bot/current roles, rechecks RBAC and Discord Manage Roles, rejects duplicate case-insensitive names, serializes creation within the guild worker and creates only a no-permissions/non-hoisted/non-mentionable role. Records discord_role_created audit metadata.
- Correct Railway service mapping: Bot service Calypsa (26baf8ea), Dashboard service Calypsa Dashboard (3ce88b49), API service Calypsa API (ad7856f0). Correct Part 787 verifiers: Bot bd097470-4259-4da8-ad1c-9daca0e7bc2a, API 21d63b06-e914-47e2-88c4-217c5a01736e, Dashboard public entry 07c85341-43d4-4e42-8954-7431649cb2bf; all passed. Earlier swapped verifier attribution is superseded.
- No role deletion, permission/position editing, schema/data reset, paid agent/model/VM/automation or billing/infrastructure change.

## Part 788 completed — Dashboard single-member Discord role assignment and revocation (2027-01-02)
- Issue #402; PR #403 merged as bb73fdc4789624a4a982bec5c49152f67aa2a853.
- API POST /api/v1/guilds/{guild_id}/discord-roles/assignments requires roles.manage before DB access, accepts only canonical ASCII target/role snowflakes, assign/revoke action, printable bounded reason and action-specific typed confirmation, then queues one role_action job with max_attempts=1. API never calls Discord.
- Dashboard adds a one-member/one-role form with explicit action confirmation and guild-switch stale-response protection.
- Worker re-fetches actor/target/bot/roles, rechecks RBAC, Discord Manage Roles and actor/bot role hierarchy, rejects owner/bot targets and default/managed/out-of-hierarchy roles, serializes per-guild role operations and revalidates under lock. Actual changes create metadata-only audit events; already-satisfied state is a no-op; uncertain outcomes remain delivery_unknown.
- Compatibility fix also rejects control characters in Dashboard moderation reasons at API, UI and worker layers.
- PR CI 53313707418 and post-merge main CI 53314002363 each passed all 7 jobs; Gemini review found no actionable findings. Railway deployments: Bot be697407-0e54-4714-82f9-2112ef0d58a3, API f20762b6-60f9-405a-a31c-e42e2f1a78ff, Dashboard 247c6716-59e8-4ae4-93dc-3f3f0356f0c8; verifiers 2ad6f2b0-fa1c-468a-8f91-ae96a56a61b4, 78f8ad52-b681-469f-84fa-6aaca09bbb1c, 992be69d-42e2-4fcd-8e1d-aac108f95423 all VERIFIED. All 4 services online; PostgreSQL unchanged.
- No role deletion, permission/position mutation, bulk targeting, schema/data reset, paid agent/model/VM/automation, billing or unrelated infrastructure change.


## Part 789 completed — Dashboard live Discord role picker (2027-01-02)
- Issue #405; branch `feat/part-789-dashboard-role-picker`.
- Reuses the existing `GET /api/v1/guilds/{guild_id}/roles/catalog` endpoint guarded by `roles.manage`; no new API route or direct Discord write path.
- Extended Management replaces the manual role ID input with name search and a native select displaying name/color/position. The selected ID is sent to the existing single-member role assignment/revocation queue.
- Catalog fetch is lazy, refreshes on reopen/manual refresh, is generation-guarded, and has isolated loading/empty/error/no-match states. Frontend tests added for search, selected-ID payload and catalog failure.
- PR #406 merged as 28e0ce9332138113e82885c76895cfb192a30f6b; PR CI #53319501599 and post-merge CI #53319741303 passed 7/7; Gemini review found no actionable findings. Railway Bot/API/public Dashboard verifiers passed; all 4 services online, PostgreSQL unchanged. No role deletion, permission/position mutation, bulk assignment, schema/data reset, paid agent/model/VM/automation, billing or infrastructure change.
## Part 789 completed — Dashboard searchable live Discord role picker (2027-01-02)
- Issue #405 closed; PR #406 merged to main as 28e0ce9332138113e82885c76895cfb192a30f6b; branch feat/part-789-dashboard-role-picker.
- Extended Management now replaces manual role-ID entry with a name-searchable native select displaying role name, color and position. It reuses the existing roles.manage-protected safe role catalog and sends only the selected ID to the existing single-member assignment/revocation queue. No new write route or direct Discord side effect.
- Catalog loads lazily and refreshes on operations panel reopen/manual refresh. Empty, loading, error and no-match states are isolated; stale requests are discarded on refresh/guild switch, and selected role is cleared before refreshing.
- Frontend tests cover catalog load/search/selected ID, empty and failed catalogs, and stale guild response. A CI failure caught an old role-creation test whose mock returned no role catalog shape; fixed both the mock and runtime response-shape validation before merge.
- PR CI #53319501599 and post-merge main CI #53319741303 passed all 7 jobs. Gemini review found no actionable findings.
- Correct Railway service mapping: Bot=26baf8ea (Calypsa), API=ad7856f0 (Calypsa API), Dashboard=3ce88b49 (Calypsa Dashboard). Production commit 28e0ce9332138113e82885c76895cfb192a30f6b; Bot deployment e43490e5-7859-4528-851d-1fb93fedfbb9, API 726ec650-fa01-44dc-9aba-c1aa94ac37c4, Dashboard 36670458-4530-4b23-a349-ffee8445ea7f. Verifiers: Bot 345534f8-2162-472e-8fcd-9806f38f57a0 (0 traceback/unhandled-exception matches/60s), API ef203bea-51b8-4098-aaad-c919dfc2c8e5 (private /health/ready HTTP 200, database connected, 704ms), Dashboard 9f65f322-d7f8-4ccc-8271-d44660bf8d70 (public page shows SERVER MANAGEMENT and Continue with Discord); all VERIFIED.
- All 4 services online, zero warnings/failures/pending work; PostgreSQL 6127b4c1-fd8f-4807-91e6-023b75f6f1e8 unchanged. No schema migration, data reset, deletion, paid agent/model/VM/automation, billing or infrastructure change.
