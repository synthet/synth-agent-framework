---
name: framework-check-subagents
description: "Explicit framework workflow: check-subagents"
disable-model-invocation: true
---

# Check external CLI sub-agents

Detect which external coding CLIs are available on PATH via the **synth-agent-swarm** MCP server (older entries: `synthet-agent-swarm`).

## Goal

Report availability of **codex**, **agy** (Antigravity, with Gemini models), and **claude** before delegating a review.

## Steps

1. Follow skill **`subagent-review`** (Step 1–2 only).
2. Call MCP tool **`swarm_search`** on that server.
3. Present a table: agent | available | transports | notes.
4. If none are available for review, say which installs/auth steps the user likely needs (without inventing API keys).

## Output format

```markdown
## Sub-agent detection

| Agent | Available | Transports | Notes |
|-------|-----------|------------|-------|
| codex | … | … | … |
| agy | … | … | … |
| claude | … | … | … |

**Ready for review:** codex, agy (example)
```

## Related

- Skill: `subagent-review` · Rule: `external-cli-subagents.mdc` · [AGENTS.md](../../AGENTS.md)
