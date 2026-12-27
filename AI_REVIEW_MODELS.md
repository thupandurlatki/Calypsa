# Calypsa AI Review Models

This repository provides a browser-operated, on-demand AI code reviewer through GitHub Actions and OpenRouter. No terminal, local IDE, JavaScript SDK, or separate provider account is required.

## Internal agent boundary

These models are internal engineering collaborators for code review and development analysis only. They are not Calypsa runtime agents or user-facing product features. Do not add AI commands, bot responses, Dashboard pages, agent-management panels, or per-server AI controls for them. Review existing Dashboard behavior only for compatibility when a change touches its current contracts.

## How to run it

After this change is merged into the repository's default branch:

1. Open the repository's **Actions** tab.
2. Select **On-demand AI Review**.
3. Click **Run workflow**.
4. Enter the pull-request number.
5. Select one model from the dropdown and start the workflow.
6. Read the generated advisory review in the pull request's conversation.

The workflow first verifies that both the PR head and base belong to this repository; fork-originated PRs are rejected before the OpenRouter key is exposed to a step. It then validates the selected model against an allowlist that CI checks against the dropdown options, and independently rejects any model ID that does not end in `:free`. It reads the PR diff, applies best-effort secret redaction, sends a text-only review request to OpenRouter, and posts the response as a PR comment. OpenRouter retries once for transient 429/5xx or network errors, then reports a failure without looping or retrying indefinitely.

## Delegate a review directly from the PR conversation

After this workflow is merged into the repository's default branch, the repository owner can ask an internal reviewer to inspect a PR by adding this comment to that PR:

```text
/ai-review model=<free-model-id> task=<optional focus>
```

For example:

```text
/ai-review model=nvidia/nemotron-3.5-lightning:free task=Check RBAC, prefix/slash parity, and cancellation safety
```

The workflow accepts this command only from the repository owner and only on an open pull request from the same repository. It validates the model against the free-only allowlist, caps the optional focus at 500 characters, treats that focus as untrusted data, and posts an advisory review comment. ChatGPT can submit the comment through its connected GitHub integration, so there is no need to copy the task into a separate AI website. GitHub must have this workflow on the default branch before comment-triggered runs are available. The manual Actions selector remains available too.

## Available free model endpoints

| Provider / family | Model ID | Suggested use |
|---|---|---|
| NVIDIA Nemotron 3.5 Lightning | `nvidia/nemotron-3.5-lightning:free` | Quick second opinion |
| NVIDIA Nemotron 3 Ultra | `nvidia/nemotron-3-ultra-550b-a55b:free` | Complex reasoning and cross-file review |
| NVIDIA Nemotron 3.5 Super VL | `nvidia/nemotron-3.5-super-vl:free` | Multimodal classification and rubric-grading model; this workflow sends text diffs only |
| NVIDIA Nemotron 3 Nano Omni | `nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free` | Multimodal reasoning; this workflow sends text diffs only |
| Google Gemma 4 26B A4B | `google/gemma-4-26b-a4b-it:free` | General instruction and reasoning review |
| Google Gemma 4 31B | `google/gemma-4-31b-it:free` | Dense 30.7B model for coding, reasoning, and document review; 262K context |
| Particle AI Particle-1 | `particle-ai/particle-1:free` | Coding-oriented review |
| Z.ai GLM 5.3 | `z-ai/glm-5.3:free` | Independent code and reasoning review |
| Recursive Flint 1.1 | `recursive/flint-v1.1:free` | Coding-focused review |
| Recursive Flint Latest | `~recursive/flint-latest:free` | Automatically routes to the latest free Flint-family model |
| Prime Intellect INTELLECT-4 | `prime-intellect/intellect-4:free` | Long-context and reasoning review |

Model IDs and free availability may change. The workflow intentionally accepts only the model IDs listed in its input allowlist.

## Required GitHub secret

The only required repository Actions secret for this workflow is:

- `OPENROUTER_API_KEY`: the OpenRouter key already used by the other Calypsa review workflow.

One OpenRouter key works across all supported models. Do not place API keys in workflow files, PR comments, or source code. Do not create a separate key for every model.

## Cost and rate limits

The `:free` model variants are listed at $0 input/output on OpenRouter. OpenRouter's free-tier rules currently list a limit of 20 requests per minute and 50 requests per day per account. These limits and model availability can change. The workflow is manual by design so heavier models do not consume requests on every PR update.

No credit purchase is required for the free endpoints. Do not buy credits just to increase these limits.

## Security and limitations

- The workflow is an advisory reviewer only. It cannot push source changes, approve or merge PRs, or deploy Railway.
- The manual review refuses fork-originated PRs before the OpenRouter key is available to the model-calling step.
- The workflow's GitHub token can read the requested PR and write a comment; it has no source-content write permission.
- PR diffs are treated as untrusted input. The workflow applies best-effort redaction for common API-key formats, Bearer tokens, database URLs, PEM private keys, and quoted secret-like assignments before sending text to an external model.
- Redaction is not a guarantee. Credential-bearing database URLs are redacted even when shown in documentation or examples, and secret-looking assignments may mask example values. Never commit credentials, private user data, private messages, or confidential production information to a PR diff.
- NVIDIA's free Nemotron endpoint terms restrict uploading confidential information or personal data. Check the current terms on the provider's model page before using those models.
- The on-demand workflow enforces a static allowlist and a runtime `:free` suffix check; paid OpenRouter model IDs are rejected even if accidentally added to the dropdown.
- The workflow currently sends a text diff only. It does not attach screenshots, image files, audio, or video to multimodal models.
- PR diffs are capped at 120,000 characters and truncated at the last complete line before the limit where possible. If one line alone exceeds the cap, that line is cut with an explicit `[TRUNCATED]` marker. Review comments link to the full PR diff so omitted changes can be inspected.
- Empty, malformed, or unavailable model responses fail the review. The provider's explicit `openrouter_free_tier_daily` quota response is handled as a clearly labeled skipped review: the workflow posts a status comment and exits successfully without using paid credits. Other HTTP errors, including unrelated rate limits, still fail normally.
- AI findings can be wrong. Verify each finding against the actual code and tests before changing anything.

## Validation

Pull requests that modify this workflow or this document run a validation-only job. It checks the workflow YAML, compiles the embedded Python review script, and executes the secret-redaction self-tests. It does not call an AI model or consume OpenRouter quota.

## Default-branch workflow behavior

Owner-triggered `/ai-review` comments execute the workflow definition from the repository's default branch, not from the pull request's source branch. Keep the default-branch workflow's free-quota handling and validation guard synchronized with the maintained `feat/core-foundation` workflow. When the explicit free daily quota is exhausted, the result is a skip—not a review, approval, or release signal—and required CI remains independent.
