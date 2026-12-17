---
name: flow-next
description: "Do exactly one next step of the current conversation's work, verify it, and stop. Use when the user types /flow-next, or says \"do the next step\", \"just the next one\" or \"one step\". Takes the first pending action item of yours from the task list (or the Next step of the latest /flow-status report), does it, runs its check and reports in one line. Not for the whole plan (/flow-loop) or every open item (/flow-go)."
capability: "Execute and verify the single next action item from the conversation's task list, then stop."
side_effect_level: remote_write
approval_required: false
requires_tools: "The harness task list when available; the project's own build, test and git commands for the step's check."
output_schema: "One line: the step, its check and the result; then the next pending item, or 'nothing left of yours'."
risk_class: medium
---

# Next

`/flow-next` means: **do the one next step, prove it, and stop.** It keeps no state of its own. The step
comes from this conversation: the task list, the latest report or the user's message.

How this differs from neighbours:
- `/flow-next` does one step and stops.
- `/flow-explain` describes the step in detail without doing it.
- `/flow-loop` works through every step of the plan.
- `/flow-status` reports and recommends a step without doing it.
- `/flow-plan` writes the plan and does nothing else.

## 1. Pick the step

Use the first that exists:
1. a step the user named after `/flow-next`;
2. the first pending task-list item of yours (untagged, not `[you]`, `[blocked: …]` or
   `[other session]`), in dependency order;
3. the **Next step** line of the latest `/flow-status` report;
4. the first open item of the latest plan in this conversation.

With none, say so in one line and suggest `/flow-plan` or `/flow-status`. Don't invent work.

Quote the pinned goal (the task list item `Goal: <request>`; see `flow-status`) in the report's first
line. Never reword it.

## 2. Do it

Write down the **action** (what you'll do and the files it touches) and its **success check** (a command
and its expected result) before you start. Mark the item `in_progress`, do only that step, then run the
check and read its real output.

The same limits as `flow-loop` apply. Merge a clean PR without a stop, under the merge rule in the
[interaction rules](../flow-loop/references/interaction-rules.md). For a delete, deploy or permission
edit, and for a sent message or shared-config edit the list didn't show, prepare up to that point and ask in the
question dialog (`AskUserQuestion`; Cursor: `AskQuestion`). On a yes, run it yourself. Never force-push.

## 3. Record and stop

- Passed: mark the item `completed` with the check and its result in its description.
- Failed: leave it pending with what you learned in its title (`[blocked: …]` after about 3 real
  attempts) and report the failure with its output.

Report in two lines at most:

```markdown
**Goal:** "<user's words>"
Done: <step> · <check> → <result>. Next: <next pending item of yours, or "nothing left of yours">.
```

Then stop. Don't start the next item.
