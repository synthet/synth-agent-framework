---
description: "/run-gemini-review — Run Gemini review (MCP)"
capability: "run-gemini-review agent asset workflow"
side_effect_level: external_export
approval_required: true
requires_tools: "See asset body for tool requirements."
output_schema: "Markdown report or documented command output."
risk_class: high
---

# /run-gemini-review — Run Gemini review (MCP)

Delegate a **review-only** task to **Gemini** (run by Antigravity, `agy`) through the **synth-agent-swarm** MCP server (older entries: `synthet-agent-swarm`). Do **not** run `agy -p` or the retired `gemini -p` directly in the terminal unless the user explicitly asks to bypass the orchestrator.

## Inputs

Everything after `/run-gemini-review` is the **task** description. Reference files with `@` when helpful.

Examples:

- `/run-gemini-review Review the changed API handler for contract drift`
- `/run-gemini-review dry run Summarize risks in the new migration`

## Steps

1. Apply skill **`subagent-review`**.
2. Optionally call **`swarm_search`**; confirm the `agy` row has `available: true`.
3. Collect workspace-relative **files** from `@` paths.
4. Call **`swarm_run`**:

```json
{
  "harnesses": ["agy"],
  "task": "<user task>",
  "files": ["..."],
  "mode": "review",
  "dryRun": false
}
```

Set `"dryRun": true` when the user said "dry run".

5. Read the output in **`outputDir`**; summarize with severity labels.
6. Do **not** apply file changes automatically.

## Guardrails

- Never `allowWrites: true` (v0.1).
- No secrets in prompts.
- If `agy` is unavailable, report its `notes` and stop.

## Related

- Skill: `subagent-review` · Rule: `external-cli-subagents.mdc` · Alternative: `/run-codex-review`
