---
type: Guide
title: Decision making with Jev, the swarm and sub-agents
description: Which MCP tool, skill or command settles which kind of decision, with the thresholds, hard limits and receipts that apply.
resource: guides/decision-making.md
tags: [docs, agents, decisions, jev, synthet-agent-swarm, mcp]
timestamp: 2026-12-11T00:00:00Z
okf_version: 0.1
---

# Decision making with Jev, the swarm and sub-agents

This page is a map. It says which tool or skill to reach for and links to the page that owns the
details. When this page and a linked skill disagree, the skill wins.

## The layers

Settle each open item at the first layer that can answer it:

1. **Deterministic check.** If a file, a count, a hash, a test or a status answers the question, use it. No model call.
2. **Investigation.** Built-in sub-agents (the `Agent` tool) gather evidence for questions that need reading or analysis.
3. **Votes (opt-in).** When the user asks for other models, `synthet-agent-swarm` runs the same read-only judgement on several local harnesses and reports agreement. It exports state to other providers, so it needs the export check and approval.
4. **Final call.** Jev picks from a closed set of options and returns calibrated probabilities.
5. **The user.** Hard limits (below) stay with the user, whatever the layers above say.

Jev makes judgments. Code and the workflow decide what to do with them. Keep arithmetic, tests,
permissions and execution in normal code.

## MCP servers

| Server | Tools | Cost | Never |
|---|---|---|---|
| `jev-rw-systemone` | `jev_system_one` (batch), `jev_choice`, `jev_score`, `jev_noul`, `jev_box` | Paid TypeSafe API. Batch questions into one call. | A chat model or a coder. `state` is text or JSON. Images and Box are experimental: they need `allow_images` and Jev 1.13+ (Box 1.14+). |
| `jev-engineering` | `jev_decide` (classify a task), `jev_route_task` (model at a task or sub-agent boundary), `jev_select_context` (evidence visibility), `jev_assess_risk` | Jev-backed | `jev_assess_risk` returns deny, ask or defer, never allow. It is advisory; deterministic deny and ask rules win. |
| `synthet-agent-swarm` | `swarm_decide`, `swarm_system_one`, `swarm_choice`, `swarm_score`, `swarm_noul`, `swarm_structured` (structured judgements over fast models); `swarm_run`, `swarm_panel` / `run_judge_panel` (reviews and frozen panels); `swarm_search`, `swarm_sessions` | Local harnesses. Not the paid Jev service. | Writes (`allowWrites: true` is rejected), calling Jev, rendering images. Votes and agreement are evidence, not ground truth or human labels. |
| agent-flow | `flow_review_jev` | Paid (calls Jev) | Approving, rejecting or verifying. It records an advisory review comment only, and needs `jev.path` set in `.agent-flow/config.json`. |

Choice questions, on both Jev and the swarm, need a non-empty `criteria` object
(`{option: one-line meaning}`). Always include a "defer / none fits" option.

The `jev-mcp` default model pin is `jev-1.13.0`. Receipts record the model that actually answered.

## Skills and commands: which one when

| Situation | Use | What it does |
|---|---|---|
| "use jev", "you decide", `/decide`, or "use jev" typed as the answer to your question | [`decide`](../../.claude/skills/decide/SKILL.md) | Entry point of the decide family. Settles facts by check, routes the rest, makes one batched Jev call, acts on confident reversible picks, hands the rest back with exact commands. Owns the thresholds, hard limits and receipts. |
| Many items need a label, route, rank or tie-break | [`decide-classify`](../../.claude/skills/decide-classify/SKILL.md) | Rules first, one batched Jev call for the rest, actions from a decision table. |
| A decision or research question needs evidence first | [`decide-investigate`](../../.claude/skills/decide-investigate/SKILL.md) | Briefs read-only `Agent` sub-agents (Opus at `xhigh` effort for policy, Opus for multi-file analysis, Sonnet for narrow facts) that end with a JSON recommendation, spot-checks their claims, then one Jev call through `decide`. Does not use the swarm. |
| Approve or reject a plan, PR, ticket, spec or design | [`decide-review`](../../.claude/skills/decide-review/SKILL.md) | Deterministic gates, an independent reviewer's per-criterion JSON verdict, checked evidence, rule-based aggregation, Jev for what is left. Approval is never a merge. |
| The user types `/flow-go` (plugin: `/flow:go`) | [`flow-go`](../../.claude/skills/flow-go/SKILL.md) | Settles every open item in this order: recommendation, deterministic check, Jev, else leave it. Never runs on the agent's own initiative. |
| Read-only external review, a judge panel, or fast structured votes | [`subagent-review`](../../.claude/skills/subagent-review/SKILL.md), `/run-subagent-review`, `/run-codex-review`, `/run-gemini-review`, `/check-subagents` | Runs the `synthet-agent-swarm` tools. Exports code to other providers, so it needs approval and the export check in [External CLI reviews](../EXTERNAL_CLI_REVIEWS.md). |
| Visual judgements over rendered images | [`judge-panel`](../../.claude/skills/judge-panel/SKILL.md) | Blind CLI vision judges, then Jev adjudicates over their text votes. Never overwrites human labels. |
| Writing code or questions for Jev | [`jev-mcp`](../../.claude/skills/jev-mcp/SKILL.md), the `typesafe-ai` plugin skill | Tool contract and integration craft: Jev supplies judgments, code holds the decision table. |
| Whether a tool call may run without a prompt | [`centralized-permissions`](../../.claude/skills/centralized-permissions/SKILL.md) | The hook gate described below. |
| Recording a consequential architecture choice | [`architecture-decisions`](../../.claude/skills/architecture-decisions/SKILL.md) | An ADR in the project's own format. |
| An acceptance review in an agent-flow project | `task-review`, the `task:reviewer` agent | Checks each acceptance criterion against the diff. Never approve your own ticket. |

## Acting on an answer

The table in [`decide`](../../.claude/skills/decide/SKILL.md#5-act-on-the-answer) is canonical. It applies to Jev's probabilities only, never to confidence a sub-agent or swarm harness reports about itself. In short:

- Act on a Choice or Score at confidence 0.5 or more when the action is reversible and low-risk.
- Below that, or a Noul between 0.4 and 0.6: re-ask **once** with more evidence, then leave the item.
- A near-tie where one option is "keep as is": hold. A split between reversible and destructive: take the reversible one.
- An answer holds only for the state it was given. Ask again after that state changes.
- Before acting, check that the pick is feasible (the target exists, the tool is installed). Never act on an infeasible pick.

## Hard limits

These hold whatever Jev, the swarm or a sub-agent says:

- Deterministic deny rules and hooks win. Never reword a blocked command to get past a hook.
- Always the user's explicit go-ahead: force-push, merging to the default branch or another session's PR, edits to
  permission policy (`.claude/settings*.json`), deleting user data, production deploys. A user-typed `/flow-go` covers
  only the merges its own rules allow.
- Jev can't stand in for a documented gate: a runbook prerequisite, a qualification receipt, a review sign-off.
- Sub-agents and swarm runs are read-only. They don't edit, commit, push, merge or switch the shared checkout.
- Never send secrets, credential files, `.env` or a full config to Jev or the swarm.

## The permission gate

[Centralized permissions](../centralized-permissions.md) applies the same layers to tool calls:

```
harness hook -> deterministic screen (T0 deny / T1 ask) -> tier classify -> Jev Noul (>= 0.88 / 0.80 / 0.75)
  -> coin-flip band (0.45 to threshold): synthet-agent-swarm decide -> SQLite audit -> approve | ask
```

Errors, timeouts and a failed audit write all fail closed to the native prompt. Jev is never called
for a command the deterministic screen already denied. The canonical code is `infra/jev`; the full
inventory is [permissions-full-inventory.md](../permissions-full-inventory.md).

## Provenance

Write a receipt beside the evidence, for example `jev-decision-<topic>.json`, with the question, the
options, the model, the choice, the probabilities and the research it rested on. The agent stores its own choice before the
call (`decision_tool.py pick`), so `decision_tool.py effect` can count how often Jev changed one. Record who approved:

- `approved_by: "owner, delegated to Jev (<model> <choice> p=<p>)"` when the user only delegated;
- `approved_by: "owner, explicit approval <date>"` once the user said yes.

This repo's own Jev-reviewed choices are in the decision ledger
[`.agent/setup/decisions.json`](../../.agent/setup/decisions.json) (`judgments_are_advisory: true`).

## Projects

| Project | Role |
|---|---|
| `jev-mcp` | The MCP server behind `jev-rw-systemone` (TypeSafe Jev). |
| `synthet-agent-swarm` | The `agent-orchestrator` stdio server. Setup: [synthet-agent-swarm setup](../synthet-agent-swarm-setup.md), [user MCP cookbook](synthet-agent-swarm-user-mcp-2026-10-18.md). |
| `synthet-agent-flow` | Tickets, acceptance criteria and `flow_review_jev`. |
| `infra/jev` in this repo | Stateless source of the permission gate, synced to a runtime copy under `<projects-root>/_agent-infra/jev`. |
