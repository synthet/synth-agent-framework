---
name: flow-plan
description: "Build or refresh the plan for the current conversation's goal as task-list action items, without executing anything. Use when the user types /flow-plan, or says \"plan this\", \"make a plan\", \"break it down\" or \"what are the steps\" for work in this conversation. Reads the pinned goal, what is already done and the open items, writes ordered steps each with a success check, and shows them. Not for ticket planning in an agent-flow project (task-plan) or doing the steps (/flow-next, /flow-loop)."
capability: "Turn the conversation's goal and open items into an ordered, checkable plan kept in the task list."
side_effect_level: read_only
approval_required: false
requires_tools: "git status and git log for what is already done; the harness task list when available."
output_schema: "Pinned goal quote, then a numbered plan: step, owner, success check, dependency; kept as task-list items (or an A1..An checklist)."
risk_class: low
---

# Plan

`/flow-plan` means: **write down the steps to the goal, and stop.** It keeps no state of its own and files
nothing outside the conversation. The plan lives in the task list, where `/flow-next` and `/flow-loop` pick
it up.

How this differs from neighbours:
- `/flow-plan` writes the plan. It doesn't execute any step.
- `/flow-explain` spells out what one step will do before it runs.
- `/flow-next` does one step; `/flow-loop` does them all.
- `/flow-status` reports where the work stands against the plan.
- `task-plan` turns a feature into agent-flow tickets in a tracked project.

## 1. Read what exists

- **Goal:** the task list item `Goal: <request>`, or the user's first request word for word. Create the
  item if it is missing (see `flow-status`). Never reword it.
- **Done:** completed task-list items, commits, merged PRs and checks that passed in this conversation.
- **Open:** pending task-list items, the latest report's open rows, and anything the user asked for since.
- **Constraints:** the project's `AGENTS.md` and `CLAUDE.md`, and what the user ruled in or out.

## 2. Write the steps

Each step is one item someone can start without rereading the chat:

- **Action** first, naming the file, command, PR or ticket.
- **Success check:** an objective test (a command and its expected output, a passing test, a number).
- **Owner:** yours untagged; `[you]` only for what only the user can do (their judgement, their yes
  for a delete or deploy, something outside your access). What needs a yes, and which merges don't:
  [interaction rules](../flow-loop/references/interaction-rules.md).
- **Order:** dependencies first, then reversible local steps, then outward-facing ones, merges last.

Keep it to the steps the goal needs. Don't add speculative work. If a step needs a decision, make it a
`[you]` item with the options and a recommendation.

## 3. Keep it in the task list

Update, don't duplicate: match existing items by title, keep their status, drop items the user dropped,
and add only new steps. Without a task list, print a numbered `A1. [ ] <action> (owner)` checklist.

In a project with `.agent-flow/`, don't file tickets from here: a step that is new work outside the current
ticket becomes a step that recommends `task-plan` or `agent-flow create`.

## 4. Show it

```markdown
**Goal:** "<user's words>"

| # | Step | Owner | Check |
|---|------|-------|-------|
| 1 | … | me | `pytest tests/x.py` passes |
```

Then stop. Run `/flow-next` or `/flow-loop` to carry it out.
