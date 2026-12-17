---
name: flow-until
description: "Write the condition for Claude Code's /goal mode from this conversation's pinned goal and plan, and print it ready to paste. Use when the user types /flow-until, or asks for a goal for /goal, a /goal condition, 'print me the GOAL', or a stop condition for an unattended run. Read-only: it prints the condition and the /goal line; only the user types /goal. Not for writing the plan (/flow-plan) or carrying it out (/flow-loop)."
capability: "Turn the pinned goal and open plan items into one verifiable, transcript-checkable /goal condition under 4,000 characters, and print it."
side_effect_level: read_only
approval_required: false
requires_tools: "The harness task list when available; git status and the project's test commands only to name the checks, not to run them."
output_schema: "The pinned goal quote, then one fenced block holding the full '/goal <condition>' line, its character count, and at most three lines on what the condition leaves with the user."
risk_class: low
---

# Until

`/flow-until` means: **write the stop condition for `/goal` mode, print it, and stop.** It keeps no state of
its own and runs nothing from the plan.

How this differs from neighbours:
- `/flow-until` writes the condition that keeps Claude Code working until the plan is done.
- `/flow-plan` writes the plan; `/flow-loop` carries it out inside one turn.
- `/flow-status` reports where the work stands against the pinned goal.

## How `/goal` judges a condition

Claude Code's `/goal <condition>` (free text, at most 4,000 characters, one per session) adds a
session-scoped Stop hook. After every turn a small fast model reads **only the conversation** and answers
*not met* (Claude continues, guided by the reason), *met* or *impossible* (the goal clears). The evaluator
runs no command and reads no file. `/goal` alone shows the status; `/goal clear` removes it. It doesn't
change the permission mode: unattended turns need auto mode, or Claude still stops at prompts.

So the condition must be something Claude's own output in the transcript can prove.

## 1. Read what exists

- **Goal:** the task-list item `Goal: <request>`, or the user's first request word for word (see
  `flow-status`). Never reword it.
- **Plan:** the open task-list items, or the latest `A1..An` checklist or plan table. Without one, say so
  and suggest `/flow-plan` first; a condition without steps is only the goal restated.
- **Done and owned:** finished items, and items tagged `[you]`, `[blocked: …]` or `[other session]`.
- **Constraints:** `AGENTS.md`, `CLAUDE.md`, and what the user ruled in or out.

## 2. Write the condition

Write it as one end state plus the evidence that proves it. Include, in this order:

1. **End state:** every open item of yours is done, named by its id or a short title, each with its check
   (a command and its expected result: "`pytest tests -q` exits 0", "PR open with `Refs <id>`", "ticket in
   `review` or `done`"). Name end states the run can reach and keep: a reviewer may approve a ticket before
   the goal ends, so "in review" alone becomes false. Use only checks the available tools can satisfy; a check
   no tool can pass keeps the loop running after the work is finished.
2. **Proof in the transcript:** the last turn prints a status table with one row per item and its evidence,
   and the check output itself appears in the conversation. Say this explicitly; the evaluator can't look.
3. **Constraints:** what must not change, and the actions that stay with the user (merges the merge rule in the
   [interaction rules](../flow-loop/references/interaction-rules.md) doesn't cover, deploys,
   deletes, force-push, permission or shared-config edits, sending messages the plan didn't show). Doing one
   of these doesn't count as progress.
4. **Done-or-stuck clause:** it is also met when every remaining item is the user's, or blocked with the
   blocker named and what unblocks it. An item counts as blocked when its acceptance criteria conflict, when
   the same check still fails after two repair attempts on the same root cause, or when it needs a decision
   only the user can make. Say that the goal counts as met once the table names each remaining item with
   its owner or blocker. This stops the loop from spinning on items it can't finish, or from passing them
   by weakening a check.
5. **Bound:** "or stop after N turns" (default 25; fewer for small plans), and report progress against it
   each turn.

Keep it under 4,000 characters, plain text, no Markdown table. Prefer ids and checks over prose. Don't add
steps the plan doesn't have.

## 3. Print it

````markdown
**Goal:** "<user's words>"

```text
/goal <condition>
```
<N> characters. Leaves with you: <user-owned items, one line>.
````

Then stop. The user pastes the line to start; `/goal clear` ends it early. If the plan changes, run
`/flow-until` again: setting a new goal replaces the old one.
