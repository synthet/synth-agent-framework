---
description: "/run-subagent-review — Run external sub-agent review (MCP)"
capability: "run-subagent-review agent asset workflow"
side_effect_level: external_export
approval_required: true
requires_tools: "See asset body for tool requirements."
output_schema: "Markdown report or documented command output."
risk_class: high
---

# /run-subagent-review — Run external sub-agent review (MCP)

Delegate a **review-only** task to one or more external CLIs via the **synth-agent-swarm** MCP server (older entries: `synthet-agent-swarm`).

## Inputs

Text after the command is the **task**. Optional leading keywords:

| Prefix | Behavior |
|--------|----------|
| `codex …` | Run Codex only |
| `gemini …` | Run Gemini only, through `agy` |
| `both …` / `panel …` | Run Codex and Gemini **sequentially** with the same task |
| (none) | Call `swarm_search`, then use the best available harness (prefer `codex`, then `agy`) |

Use `@` file paths for context.

Examples:

- `/run-subagent-review Review the autodrive phase planner changes in modules/`
- `/run-subagent-review both Review README for clarity and security wording`
- `/run-subagent-review codex dry run Review the changed API handler`

## Steps

1. Apply skill **`subagent-review`** end-to-end.
2. Parse agent choice from user text (see table above).
3. For **panel/both**: call `swarm_run` twice (`harnesses: ["codex"]`, then `harnesses: ["agy"]`); if one is unavailable, run the other and say so; compare agreements and disagreements in the final summary.
4. For a single agent: one `swarm_run` call with `harnesses: ["codex"]` or `["agy"]` and `mode: "review"`. Never set `allowWrites: true`.
5. Use `dryRun: true` when user says "dry run".
6. Summarize the output in each `outputDir`; do not auto-apply patches.

## Panel summary template

When two agents ran:

```markdown
## Panel review

### Agreement
### Disagreements
### Strongest finding
### Likely false positives
### Recommended next action
```

## Related

- Skill: `subagent-review` · Subagent: `external-cli-reviewer` · [AGENTS.md](../../AGENTS.md)
