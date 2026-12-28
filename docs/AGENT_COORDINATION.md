# Calypsa Agent Coordination

This file is the durable handoff log shared by ChatGPT, Railway Agents, and human contributors.

## Protocol
- Open/update a GitHub issue for each substantial task. Include owner, scope, acceptance criteria, and status.
- Check existing open issues and recent commits before starting overlapping work.
- Use PRs for reviewable changes. Keep changes isolated and never overwrite another agent's work.
- On completion, record tests, checks, commits/PRs, deployment state, and unresolved risks.
- Update `docs/AGENT_MEMORY.md` when a durable project fact or decision changes.
- Do not assume agents share live sessions, hidden memory, or private chat transcripts. This repository and linked GitHub issues are the explicit shared channel.

## Handoff entries

### 2026-12-28 — Shared context and coordination foundation
- Owner: ChatGPT setup
- Status: Shared-memory files committed and verified on `feat/core-foundation`; Railway GitHub connector reports connected. Railway Agent's future adherence remains to be confirmed.
- Scope: Add repository instructions, durable project memory, and a task handoff protocol so independent agents can reload the same verified context.
- Constraint: No paid Railway agent, VM, or recurring automation is enabled as part of this setup.
- Next: Verify files are committed and visible; establish task-level coordination through GitHub issues/PRs and Railway agent task facilities when available.

### 2026-12-28 — Main/core-foundation reconciliation
- Owner: ChatGPT + Codex integration
- Status: Draft PR #175 opened from `integration/reconcile-main-core-foundation-2026-12-28` into `main`; Railway production remains on `feat/core-foundation`.
- Scope: Preserve the complete production app while reconciling the divergent default branch, AI review workflows/docs, and Discord Developer Portal Terms of Service/Privacy Policy documents. The policy documents are included for bot verification and were not rewritten in this integration.
- Verification: Integration push CI run #3013 passed all 7 jobs. PR-triggered Tests, Gemini review, and on-demand AI review are queued/running; final PR checks are still pending.
- Follow-up: Corrected the stale default-prefix typo in `AGENTS.md` from `;\\` to `;` on the PR branch.
- Coordination: Issue #172 remains open. The shared files are present on `feat/core-foundation` and included in PR #175, but Railway Agent's actual use/adherence has not yet been demonstrated. No paid agent, VM, or automation was enabled.
- PR: https://github.com/thupandurlatki/Calypsa/pull/175

### 2026-12-28 — Part 703 persisted-role mutation serialization
- Owner: ChatGPT implementation
- Status: Completed, merged, and deployed to Railway production.
- Scope: Serialize persisted-role add/remove operations with one deterministic PostgreSQL transaction-scoped advisory lock for each guild/member/role tuple; strengthen regression coverage and release-documentation guard.
- Code PR: #171, merged as `7d75819e2eb7e0ef74d9ecbea4823c3f569c4289`.
- Release documentation PR: #173, merged as `7f7412ad56aac1f50fe841c69f53a240bc796260`.
- Verification: GitHub Actions Tests runs #3007 and #3009 passed, including Python 3.11/3.12/3.13, PostgreSQL integration, Dashboard build/tests, security-quality and container builds. Gemini and Nemotron advisory reviews completed.
- Railway: Production deployments for Calypsa Bot, Calypsa API and Calypsa Dashboard succeeded on the release commit; PostgreSQL remained healthy. Runtime logs confirmed bot login and connection to 2 guilds, API readiness healthcheck success, and Dashboard `/health/ready` returning 200.
- Compatibility: No command syntax, prefix/slash parity, RBAC policy, audit event semantics, Dashboard/API contracts, database schema or migrations changed.
- Risks: No known unresolved Part 703 issues. No paid Railway Agent, VM, or recurring automation was enabled.

### 2026-12-28 — PR #175 advisory-review remediation
- Owner: ChatGPT implementation
- Status: Fixes committed to the integration branch; PR CI/reviews re-running.
- Confirmed and fixed: AI review redaction now catches `mfa.`-prefixed Discord tokens and redacts database connection URLs even when no username/password is embedded. Added self-tests to all duplicated Gemini/Nemotron redactor scripts.
- Confirmed and fixed: Dashboard Nginx already emits `X-Frame-Options: DENY`; added an explicit container-rendered-config regression assertion so it cannot silently disappear.
- False positives / not changed: The on-demand reviewer already compares dropdown options with the static allowlist and verifies every option ends in `:free`; `pip-audit` intentionally audits installed third-party dependencies after removing only the editable local Calypsa package; README's local PostgreSQL URL is a valid example; per-PR cancellation intentionally prevents stale duplicate reviews.
- No application runtime, database, Railway configuration, or production deployment changes.
- Commits: `2b769c7` (Gemini redaction), `8ec3b11` (Nemotron redaction), `b2de367` (Dashboard Nginx security regression guard).



### 2026-12-28 — Production branch reconciliation and Part 704

- Owner: ChatGPT implementation
- Status: Branch graph and Railway source configuration audited; Part 704 implementation prepared on `fix/part-704-b2-version-aware-retention`.
- Branch audit: `main` is the default branch and the configured source for Bot, API and Dashboard. `feat/core-foundation` is an ancestor of `main`; compare reports 23 commits ahead, 0 behind, with merge base equal to the former feature-branch tip. No branch switch, reset, force-push, deletion or destructive database operation was performed.
- Part 704 finding: Backblaze's official S3-compatible API documentation says B2 buckets are always versioned and `GetBucketVersioning` reports `Enabled`; versioning cannot be disabled. The old guard therefore rejected every backup attempt. Official references: https://www.backblaze.com/docs/cloud-storage-s3-compatible-api-bucket-versions and https://www.backblaze.com/apidocs/s3-list-object-versions.
- Scope: list all object versions, include hidden/noncurrent versions in the storage cap, and prune by exact VersionId only after full remote checksum verification. Add fake-client regression tests and synchronize backup docs, roadmap, checklist, README and shared memory.
- Compatibility: no command, RBAC, audit, migration, Dashboard/API contract or scheduler lifecycle changes.
- Railway: no production changes have been applied by this entry; deployment remains gated on CI and PR review.
