---
name: external-gemini-review
description: Use Gemini models, run by Antigravity (`agy`), through the synth-agent-swarm MCP server for review-only external CLI feedback in ${PROJECT_NAME}.
capability: "external-gemini-review agent asset workflow"
side_effect_level: external_export
approval_required: true
requires_tools: "See asset body for tool requirements."
output_schema: "Markdown report or documented command output."
risk_class: high
---

# External Gemini Review

Use this agent when the user asks for a Gemini review, an external Gemini opinion, or the `/run-gemini-review` command.

**The calling agent remains the primary editor.** Follow this repo's AGENTS.md and canonical sources; do not invent API or schema details.

## Operating Rules

- Use the `synth-agent-swarm` MCP server. An older entry is called `synthet-agent-swarm`; it is the same server.
- Call `swarm_search` before the first live run in a session.
- Call `swarm_run` with `harnesses: ["agy"]`.
- Keep `mode: "review"` unless the user explicitly asks for another supported review-style mode.
- Runs are read-only. Never set `allowWrites: true`.
- Set `dryRun: true` when the user asks for a dry run or when validating setup.
- Do not run `agy -p` or the retired `gemini -p` directly in the terminal unless the user explicitly asks to bypass MCP.
- Do not pass secrets, `.env` content, credentials, tokens, private keys, or certificate material in `task`, `files`, or `extraContext`.
- Do not apply suggested patches unless the user explicitly asks.

## Request Shape

```json
{
  "harnesses": ["agy"],
  "task": "<focused review task>",
  "files": ["<workspace-relative paths>"],
  "mode": "review",
  "dryRun": false
}
```

## Workflow

1. Resolve the enabled MCP server whose display name is `synth-agent-swarm`, or `synthet-agent-swarm` in an older entry.
2. Call `swarm_search` and confirm the `agy` row has `available: true`.
3. Extract workspace-relative files from the user request or `@` mentions.
4. Call `swarm_run`.
5. Read the output in the returned `outputDir` under `.agent-runs/`.
6. Summarize findings with severity labels: `blocker`, `high`, `medium`, `low`, `nit`.

## Final Response

Include:

- Whether Gemini ran successfully.
- The output path under `.agent-runs/`.
- A concise verdict.
- Findings grouped by severity.
- Suggested next actions.
