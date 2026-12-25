---
name: decide-classify
description: Use when many similar items each need a label, a route, a priority, a keep/cull or merge/hold call, a ranking, or a tie broken inside deterministic code, e.g. "triage these PRs", "classify each item", "use jev on each item", "label these groups", "which of these are duplicates", "rank by risk", "break the ties". Part of the decide family. Deterministic rules label what they can, one batched Jev call with one narrow question per remaining item labels the rest, and code maps labels to actions under decide's thresholds. Not for a single decision (decide), for gathering evidence first (decide-investigate), for approving an artifact (decide-review), or for image judgments (judge-panel).
capability: "Label, triage, route, rank or tie-break many items: rules first, one batched Jev call for the rest, actions from a decision table."
side_effect_level: remote_write
approval_required: false
requires_tools: "MCP server jev-mcp (older name jev-rw-systemone): jev_system_one; ../decide/scripts/decision_tool.py; optional opt-in subagent-review for swarm votes."
output_schema: "Table of item | label | decided by (rule, Jev p, votes) | action, the rule set used, and a receipt per batch."
risk_class: medium
---

# Decide: classify

Many items, one label each. Jev supplies the judgments, code holds the decision table that turns
labels into actions, and the thresholds, hard limits and receipts come from
[`decide`](../decide/SKILL.md).

## 1. Fix the label set and the table

- Write the closed label set with a one-sentence meaning per label, plus "none fits / defer".
- Write the decision table before calling anything: label (and probability band) → action. A
  combination with no action is a design gap; settle it with the user, not with a model.
- Ask Jev for judgments ("Does this PR change public API?"), not for the decision ("Should we
  merge?"). Decisions live in the table.

## 2. Rules first

Label everything a rule can: paths, sizes, CI state, author, regexes, hashes, existing labels.
Record the rule that labelled each item. Only the leftovers go to a model.

## 3. One batched call for the rest

- One narrow question per item, keyed by a stable ID the orchestrator makes (PR number, file path,
  `"|".join(sorted(tie_set))`), never an ID a model produced.
- Shared context goes in `state` once; per-item facts go in the question. Numbers, not adjectives.
- Choice questions need the `criteria` object. Keep about 20–30 questions per `jev_system_one`
  call; more items means more calls, so report the batch count before a large paid run.
- When the batch is about content judgments (near-duplicates, label conflicts), run independent
  judges over the evidence first: read-only Claude sub-agents briefed as in `decide-investigate`.
  Other providers' models join only through the opt-in section below. Then resolve with one Jev call
  over their verdicts plus the measurements. Images go to `judge-panel`; Jev itself sees text.

## 4. Tie-breaks inside an algorithm

When deterministic code needs a judgment, such as two frames tied on every measured quality:

- Export the ties as Choice questions that carry **numbers only**, never images or labels.
- Key each answer by a stable id, for example `"|".join(sorted(tie_set))`.
- Feed the answers back through a flag such as `--tie-answers`, and record each one as `tie_resolution: "jev"`.
- Keep a record file (`model`, `source`, `extends`, answers with confidences) next to the run, so a re-run is
  reproducible.
- Without an answer, the deterministic rank decides. Jev never adds or removes candidates; it only orders a tie.

## 5. Apply

- Map each answer through the table, using `decide`'s thresholds on Jev's probabilities.
- When Jev barely discriminates (all items within a few points), say so; don't present the numbers
  as a ranking.
- Record results as rule, judge or Jev verdicts, **never as owner labels**. Human labels stay a
  separate artifact; surface every disagreement with them for the human to confirm.
- Irreversible steps (hard deletes, culls applied to a catalog) still need the user, item by item or
  as one scoped yes/no (see `decide`'s acting reference).

## Other models (opt-in)

Only when the user asks for multi-model votes: run `swarm_decide` or `swarm_system_one` through
`subagent-review` (export approval first), tally each item with
`python ../decide/scripts/decision_tool.py tally votes.json`, and pass the counts to Jev as evidence.
Votes never meet a threshold on their own.

## Report

```markdown
| Item | Label | Decided by | Action |
|------|-------|------------|--------|
| PR #41 | docs-only | rule: paths under docs/ | merge queue |
| PR #44 | needs-owner | Jev 0.71 | left for you |
| group 3 | hold | Jev 0.51 vs 0.48 (near-tie) | unchanged |
```

Then the rule set, the batch and receipt paths, and anything left for the user with a command.

Resolve helper paths from this skill directory. Run project commands from the target workspace.
