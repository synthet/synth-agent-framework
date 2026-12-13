---
description: "/sdlc:promote-memory — Approve dream into active memory"
capability: "promote-memory agent asset workflow"
side_effect_level: local_write
approval_required: false
requires_tools: "See asset body for tool requirements."
output_schema: "Markdown report or documented command output."
risk_class: medium
---

> **Claude Code:** Same intent as Cursor `/sdlc:promote-memory`. Mirror: `.cursor/commands/promote-memory.md`.

# /sdlc:promote-memory — Approve dream into active memory

After human review of a dream proposal, promote it to `.agent-memory/memory.md`.

## Inputs

- Path to reviewed dream file (from `/sdlc:dream-memory` output).

## Steps

```powershell
python scripts/agent-memory/promote_dream.py --dream .agent-memory/dreams/<timestamp>.md
```

Requires matching `*-changelog.md` unless user confirms `--force`.

## Done when

- `memory.md` updated
- Previous memory archived under `.agent-memory/dreams/archive/`

## Skill

The `sdlc:agent-memory` skill
