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
