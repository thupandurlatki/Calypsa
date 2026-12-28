# Calypsa AI Review Models

This page documents the optional, read-only AI reviewers available to the repository. All reviews run in GitHub Actions: Gemini uses Google's Generative Language API directly, while Nemotron and the generic free-model fallback use OpenRouter. No local terminal, IDE, or JavaScript SDK is required.

## Internal agent boundary

These models are internal engineering collaborators for code review and development analysis only. They are not Calypsa runtime agents or user-facing product features. Do not add AI commands, bot responses, Dashboard pages, agent-management panels, or per-server AI controls for them. Review existing Dashboard behavior only for compatibility when a change touches its current contracts.

## Automatic review

| Reviewer | Model | Use |
|---|---|---|
| Gemini primary | `gemini-3.5-flash-lite` via `GEMINI_API_KEY` | Lightweight first-pass review when this project has free-tier quota |
| Nemotron secondary | `nvidia/nemotron-3.5-lightning:free` | Fast independent text review |
| OpenRouter fallback | `openrouter/free` | Dynamic free-model fallback if Gemini fails |

The automatic workflow is advisory only. It must not push code, approve, merge, or deploy.

Gemini and Nemotron each retry once for transient provider/network errors. A failure from one reviewer does not fail the overall AI-review workflow when another reviewer has posted successfully. The generic OpenRouter fallback runs only when neither primary reviewer posts a result. The fallback also uses a bounded retry and is non-blocking if the provider remains unavailable; application tests and build checks run independently.

## Delegate a review directly from the PR conversation

After this workflow is merged into the repository's default branch, the repository owner can request a read-only AI review by commenting on an open, same-repository pull request:

```text
/ai-review model=<free-model-id> task=<optional focus>
```

Example:

```text
/ai-review model=nvidia/nemotron-3.5-lightning:free task=Check RBAC, prefix/slash parity, and cancellation safety
```

ChatGPT can submit this command through its connected GitHub integration; the workflow then runs the chosen free reviewer and posts its advisory result on the PR. Only the repository owner can trigger it. The task focus is limited to 500 characters and is treated as untrusted input. The manual Actions selector remains available too.

## On-demand model selector

After the workflow is present on the repository's default branch:

1. Open the repository's **Actions** tab.
2. Select **On-demand AI Review** and click **Run workflow**.
3. Enter the pull-request number.
4. Select a model from the dropdown and start the workflow.
5. Read the advisory result in the pull request conversation.

Before exposing the OpenRouter key to the model-calling step, the workflow verifies that both the pull request's head and base belong to this repository. It checks the selected model against a static allowlist and independently rejects IDs without the `:free` suffix. The review request contains the text diff and prompt after best-effort redaction; the model does not receive the key value. Transient network and provider errors receive one bounded retry.

| Provider / family | Model ID | Suggested use |
|---|---|---|
| NVIDIA Nemotron 3.5 Lightning | `nvidia/nemotron-3.5-lightning:free` | Quick second opinion |
| NVIDIA Nemotron 3 Ultra | `nvidia/nemotron-3-ultra-550b-a55b:free` | Complex reasoning and cross-file review |
| NVIDIA Nemotron 3.5 Super VL | `nvidia/nemotron-3.5-super-vl:free` | Multimodal classification and rubric-grading model; this workflow sends text diffs only |
| NVIDIA Nemotron 3 Nano Omni | `nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free` | Multimodal alternative for document, image, video, and audio understanding; this workflow sends text diffs only |
| Google Gemma 4 26B A4B | `google/gemma-4-26b-a4b-it:free` | General instruction model with image/video input support; this workflow sends text diffs only |
| Google Gemma 4 31B | `google/gemma-4-31b-it:free` | Dense 30.7B model for coding, reasoning, and document review; 262K context |
| Particle AI Particle-1 | `particle-ai/particle-1:free` | Coding-focused agentic model for codebase and test-oriented review |
| Z.ai GLM 5.3 | `z-ai/glm-5.3:free` | Independent code and reasoning review |
| Recursive Flint 1.1 | `recursive/flint-v1.1:free` | Coding-focused review |
| Recursive Flint Latest | `~recursive/flint-latest:free` | Automatically routes to the latest free Flint-family model |
| Prime Intellect INTELLECT-4 | `prime-intellect/intellect-4:free` | Long-context and agentic-oriented review; tool execution is not enabled in this workflow |

All reviewers receive the PR diff as untrusted text after best-effort secret redaction. Gemini receives the `GEMINI_API_KEY`; the OpenRouter jobs receive the `OPENROUTER_API_KEY`. The model receives only the diff and review prompt, not the key values or other repository secrets. GitHub tokens are scoped to reading the PR and posting a comment; reviewers cannot write source files, approve PRs, merge, or deploy. Their output is advisory and must be checked by a human.

## Secrets

Only these existing repository Actions secrets are required:

- `GEMINI_API_KEY` for the Gemini primary reviewer. This key is passed only to the Gemini API request step and is never included in the diff or model prompt.
- `OPENROUTER_API_KEY` for Nemotron and the other OpenRouter-hosted models.

Do not paste API keys into workflow files, PR comments, or chat. Do not create a new key for each model: one OpenRouter key is shared across supported models.

## Free-tier limits and privacy

OpenRouter's current free-variant rules state a limit of 20 requests/minute and 50 requests/day per account; failed attempts count toward the daily cap. These limits can change, and individual providers/models may impose additional availability or rate limits. This repository intentionally uses on-demand selection for heavier models to conserve quota. Do not purchase credits just to raise the limit.

Never send credentials, private user data, tokens, private messages, or confidential production data to free model endpoints. The workflows now redact common API-key/token formats, secret-like assignments, database URLs, and PEM private-key blocks from PR diffs before external review. This is best-effort filtering, not a guarantee: credential-bearing database URLs are redacted even when shown in documentation or examples, and secret-looking assignments may mask example values. Do not commit secrets or include confidential material in a PR diff. In particular, NVIDIA's free Nemotron endpoints have data-use terms that prohibit uploading confidential information or personal data; review each model's endpoint terms before use.

## Current limitations

- The on-demand workflow file is on the PR branch. GitHub's manual `workflow_dispatch` control is available only when the workflow file is present on the repository's default branch. The file must reach `main` before it can be launched from the Actions UI.
- The owner-comment parser rejects any model ID that does not end in `:free` before returning a parsed request. The runtime review step independently checks the static allowlist and repeats the `:free` suffix check, so paid IDs and unknown free-looking IDs are rejected at separate boundaries.
- The on-demand workflow currently submits PR diffs as text. It does not attach screenshots or other images to Super VL, Nano Omni, Gemma 4, or Particle-1 even though some of these models accept multimodal inputs.
- Decision/scoring-only models (for example Perplexity Decider), tool-call-only models (for example ScaleDown Toolcall), and trajectory graders (for example LangChain Raven) are intentionally not offered in the text-review selector because they do not return a normal prose code review through this chat workflow.
- PR diffs are capped at 120,000 characters and truncated at the last complete line before the limit where possible. If one line alone exceeds the cap, that line is cut with an explicit `[TRUNCATED]` marker. Review comments link to the full PR diff so omitted changes can be inspected.
- Model availability, free quotas, output formats, and provider response times may change. Empty or malformed model responses are treated as failed reviews, not successful approvals.
- AI findings are suggestions, not proof. Confirm each issue against the repository and tests before changing code.


## Daily free quota exhaustion

The on-demand reviewer recognizes OpenRouter's explicit `openrouter_free_tier_daily` response. It posts a clearly labeled **review skipped** status to the PR and exits successfully without producing a review, retrying an exhausted daily quota, or purchasing credits. Other HTTP errors still fail the workflow normally. This skip is not a review, approval, or release signal; required application tests and build checks remain independent.


## Default-branch workflow source

Owner-triggered /ai-review comments execute the workflow definition from the repository's default branch, not the development branch that contains the application code. Keep both copies synchronized. The default-branch workflow now handles only the explicit openrouter_free_tier_daily response as a successful skipped review, posts a no-paid-credits status, and preserves failure behavior for unrelated provider errors. Its pull-request validation checks the embedded script and quota guard; the main development CI additionally verifies the guard's ordering inside the HTTP 429 handler.


## Quota status formatting

The free-quota status comment uses literal Markdown backticks around the model identifier. The workflow validation rejects unnecessary backslash-backtick escapes, and embedded Python compilation treats SyntaxWarning as an error so formatting regressions are caught before merge.
