# Calypsa Agent Instructions

This file is the shared operating contract for ChatGPT, Railway Agents, and human contributors working in this repository.

## Before starting any task
1. Read this file and `docs/AGENT_MEMORY.md` plus `docs/AGENT_COORDINATION.md`.
2. Inspect the current branch, working tree, recent commits, and the exact files involved before editing.
3. Treat the checked-out repository and its latest commits as the source of truth for code. Treat the shared memory and coordination log as context, not as a substitute for inspecting implementation.
4. Do not assume a feature is absent from its description; search the code and tests first.
5. Never expose, commit, or copy secrets, tokens, credentials, private user data, or production database contents into shared files, issues, logs, or prompts.

## Development rules
- Keep user-facing bot text in English.
- Default prefix is `;\` unless the configured `COMMAND_PREFIX` says otherwise. Preserve prefix/slash parity for supported commands.
- After every new feature or meaningful behavior change, perform an integration pass across affected command surfaces, dynamic help/usage, RBAC, audit logging, tests, documentation/roadmap, and service/lifecycle hooks.
- Do not mark a phase or part complete until relevant checks pass and documentation is synchronized.
- Read files before editing. Prefer small, reviewable changes. Do not delete or rewrite unrelated context.
- Preserve existing database data. Never perform destructive database operations or schema resets without explicit approval.
- Do not introduce paid external services, model usage, Railway agents/VMs, or recurring automations without explicit cost approval. Prefer existing free integrations and avoid unnecessary scheduled agent runs.
- Do not automatically replay non-idempotent Discord or external side effects after ambiguous outcomes.
- Verify commands/tests and deployment health before claiming success. Do not claim a Railway deployment succeeded unless the deployment and service health are confirmed.

## Coordination protocol
- Use GitHub issues as the durable task queue and decision log. Each task should state scope, acceptance criteria, owner/agent, status, and links to relevant PRs/commits.
- Use pull requests for reviewable code changes when practical. Do not silently overwrite another agent's branch or uncommitted work.
- Before editing, check open issues and recent commits for overlapping work. If another agent is working on the same area, coordinate in the issue before proceeding.
- When finishing, report: summary, files changed, tests/checks and results, commit/PR links, deployment status (if applicable), risks/blockers, and recommended next task.
- Update `docs/AGENT_MEMORY.md` when durable project decisions, verified status, architecture constraints, or important operational findings change.
- Append task handoffs and completion notes to `docs/AGENT_COORDINATION.md`; keep entries concise and link to GitHub issues/PRs.
- Do not claim access to ChatGPT's private conversation history or Memory. Only information explicitly committed to this repository or written in an issue is shared across agents.
