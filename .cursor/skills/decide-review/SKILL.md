---
name: decide-review
description: Use when something must be approved or rejected against criteria, e.g. "approve the plan", "review by opus sub-agent to decide", "should this PR be approved", "accept or reject this spec", "is this design ready", "check the acceptance criteria and decide", "run reviewers then use jev". Part of the decide family. Deterministic gates run first (CI, tests, lint, evidence present). An independent reviewer that never worked on the artifact returns a per-criterion approve/reject/escalate verdict in a fixed JSON shape. Cited evidence is spot-checked, the verdict is aggregated by rule, and Jev settles only the judgment left. Approval is a recorded verdict, never a merge. Not for hunting bugs in a diff (code-review), agent-flow tickets in review (task-review and task:reviewer, which this routes to), or other providers' opinions without an explicit request (subagent-review).
capability: "Approve, reject or escalate a plan, PR, ticket, spec or design: deterministic gates, an independent typed reviewer verdict, checked evidence, rule-based aggregation, Jev for the residual judgment."
side_effect_level: remote_write
approval_required: false
requires_tools: "Agent tool (independent reviewer sub-agents; task:reviewer in agent-flow projects); git worktree; MCP server jev-mcp (older name jev-rw-systemone); ../decide/scripts/decision_tool.py."
output_schema: "Per-criterion table (criterion | verdict | evidence | checked), overall approve/reject/escalate with how it was decided, where the verdict was recorded, receipt path."
risk_class: medium
---

# Decide: review

Approve or reject something against criteria. Thresholds, hard limits and receipts come from
[`decide`](../decide/SKILL.md). A verdict here records a judgment; it never merges, deploys or
publishes anything.

## 1. Pin the artifact and the criteria

- The artifact at an exact ref: a fetched commit SHA, a PR head, a plan file at a revision.
- The criteria, each with an ID: acceptance criteria, the spec's requirements, the plan's goal and
  constraints, the project rules that bind it. No written criteria: derive them from the request,
  show them in the report, and say they were derived.

## 2. Keep the reviewer independent

The author never approves its own work.

| Artifact | Reviewer |
|---|---|
| An agent-flow ticket in review | `task-review`, or the `task:reviewer` agent, which records verdicts under its own identity |
| A plan, spec or design | An **Opus** sub-agent at `xhigh` effort |
| A large or multi-module diff | An **Opus** sub-agent (add a second one at `xhigh` effort for policy trade-offs) |
| A narrow factual criterion ("does the file exist", "is the licence MIT") | A deterministic check, else **Sonnet** |

Set the model and `xhigh` effort with the `Agent` tool's `model` and `effort` parameters. If you wrote
the artifact in this session, a sub-agent reviews it, not you.

In Antigravity, start the reviewer with `invoke_subagent`, resume it with `send_message` to its conversation ID, and ask the
user with `ask_question`. For **Opus** pass `Model: pro`, for **Sonnet** `Model: flash` (or `flash_lite` for one plain
fact). For a named model, such as Gemini 4 Neon, Carbon or Hydrogen, see "In Antigravity" in
[`decide-investigate`](../decide-investigate/SKILL.md).

## 3. Deterministic gates first

CI on the exact head commit, tests, lint, link and frontmatter checks, and evidence present for each
acceptance criterion. A failed gate is a **reject** with the failing output; no model call. A gate
that couldn't run is **unknown**, not passed.

## 4. Brief the reviewer

Use [references/review-brief.md](references/review-brief.md): read-only, a detached worktree at the
pinned ref, the criteria list, the report as the final message, and a closing fenced `json` block
matching [assets/verdict.schema.json](assets/verdict.schema.json): `decision`
(approve, reject or escalate), one `criteria` row per ID with `met`, `not_met` or `unknown` and its
evidence, `risks`, `owner_only` and `reason`.

## 5. Check the verdict

1. Validate it: `python ../decide/scripts/decision_tool.py validate assets/verdict.schema.json reply.md`.
   An invalid or missing block is a failed review: resume the same reviewer once with `SendMessage`,
   then escalate.
2. Every criterion ID in the brief appears exactly once. A missing one is `unknown`.
3. Spot-check the evidence behind each `met`: open the cited line, re-run the named test. A claim that
   fails the check turns that criterion to `unknown` and is reported as a reviewer error.

## 6. Aggregate by rule

- Any `not_met` → **reject**, listing what would make it pass.
- Otherwise any `unknown` → **escalate**.
- All `met` → **approve**.
- Several reviewers: `python ../decide/scripts/decision_tool.py tally votes.json`. No strict majority
  → escalate.

Jev handles only what the rules leave open, through `decide` step 4. One example is a Noul per
disputed criterion: "the evidence shows criterion X is met". Another is a Choice between approve,
reject and escalate when reviewers split on a judgment. A reviewer's own confidence is evidence for
Jev, never a threshold.

## 7. Record the verdict where it belongs

- agent-flow: the reviewer approves or rejects the ticket under its own identity. Never approve your
  own ticket.
- Plan or spec approval: a receipt (`decided_by: "review"`) plus a ticket note or decision-register row.
- A GitHub PR review or approval is a remote write that notifies people: ask the user in the
  question dialog (`AskUserQuestion`; Cursor: `AskQuestion`; Antigravity: `ask_question`) before posting.
- Approval is not a merge. Merging follows `decide`'s hard limits and `/flow-go`'s merge rules.

Optional extra opinions, only on request: `flow_review_jev` (an advisory Jev comment on a ticket),
`agent-flow review <id> --swarm` or `subagent-review` (other providers; export approval first).

## Report

```markdown
**Verdict: reject** (rule: AC-2 not met)

| Criterion | Verdict | Evidence | Checked |
|-----------|---------|----------|---------|
| AC-1 | met | tests/test_x.py::test_y passes | re-ran |
| AC-2 | not_met | link to docs/guide.md#install is broken | opened |
```

Then where it was recorded, the receipt path, and anything that still needs the user.

Resolve helper paths from this skill directory. Run project commands from the target workspace.
