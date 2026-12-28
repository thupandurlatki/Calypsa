# Calypsa Shared Agent Memory

Last verified: 2026-12-28
Primary development and Railway production source branch: `main`
Railway production environment: `production`

## Project
Calypsa is a modular multi-guild Discord management bot with a Python application, PostgreSQL persistence, a Discord bot worker, an API, and a web dashboard.

## Verified repository status
- The maintained default/development branch and Railway production source is `main`. The `feat/core-foundation` branch is an ancestor of `main`; a 2026-12-28 branch comparison confirmed `main` is 23 commits ahead and zero commits behind, with merge base at the former core-foundation tip. Do not deploy the stale feature branch.
- Its README reports Phases 1–13 implemented, Phase 14 Operational Observability Parts 1–14, Phase 15 Production Readiness through Part 463, and Phase 16 Release Verification through Part 704.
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

## Railway Agent coordination status (2026-12-28)
- Railway's model catalogue is readable and currently advertises GPT-6.3 Astra as its default model, alongside Claude Sonnet 5.6 and BYOK models. Model listing alone does not start a task or prove that a model is free.
- The currently exposed Railway MCP tool set includes task listing, status, transcript, response and cancellation operations, but does not expose a task-launch/dispatch operation. No new Cloud Agent task was started in this audit.
- Two historical diagnosis tasks are visible in the production environment; both are completed and are not evidence of live ChatGPT-to-Railway-Agent dispatch.
- Keep GitHub issue #172 open until a real task can be launched, its agent reads `AGENTS.md`, `docs/AGENT_MEMORY.md` and `docs/AGENT_COORDINATION.md`, and a future task demonstrates adherence. Do not claim the acceptance criteria are met prematurely.
- Latest observed Railway billing state during this audit: trial plan, current/projected bill $0, credits balance $3.95, agent usage $0, VM usage $0. Do not infer that advertised model availability is free; verify cost before any agent launch.
- Railway support clarified on 2026-12-28 that `run-cloud-agent-task` is listed by its hosted MCP server and is the only tool that starts a new Cloud Agent; task creation is billable. Support could not identify why the tool is absent from this ChatGPT session and said the report is part of its tracking record. Railway CLI (`railway ca task run`) and the public API `cloudAgentTaskDispatch` mutation are alternative dispatch paths, but they also start billable tasks. Do not use either workaround silently or claim direct dispatch works. Preserve credits and wait for the missing MCP action unless the user explicitly approves a cost-checked paid dispatch.
- Issue #172 remains open: the acceptance criteria requiring an actual new-agent read/adherence test are not yet met.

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


## Part 709 implementation handoff
- Root cause: `massban_execute` was registered as a scheduled worker handler but omitted from `EXTERNAL_EFFECT_JOB_TYPES`. It could therefore miss the durable pre-side-effect marker and the expired-lease `delivery_unknown` guard used to prevent duplicate external actions.
- Fix: classify approved massban execution as an external effect and add it to the existing lease-expiry regression matrix. This preserves the two-person approval gate and makes uncertain post-start execution fail closed for manual inspection.
- Compatibility: no command/prefix/slash parity, help, RBAC, approval semantics, audit schema, database migration, API/Dashboard contract or lifecycle changes. No persisted requests or records were modified.
- Validation/deployment: pending CI and production verification; do not mark complete until all checks pass.
