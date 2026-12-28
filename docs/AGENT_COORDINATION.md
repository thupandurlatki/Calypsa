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
