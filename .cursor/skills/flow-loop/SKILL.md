---
name: flow-loop
description: Use when executing an approved plan, the action items left by /flow-status, or a complex task incrementally, one verifiable step at a time, tracking each step in the task list and looping until every feasible step is done. Apply when the user says "step by step", "one step at a time", "execute plan incrementally", "work through the list", "do the action items", or types /flow-loop.
capability: "Execute multi-step plans and /flow-status action items to completion, one tracked step at a time, with a success check per step, surgical edits and one final evidence table."
side_effect_level: remote_write
approval_required: false
requires_tools: "git status, git diff, project build/test/lint commands; the harness task list when available."
output_schema: "One line per finished step, then a final table of step, status and evidence."
risk_class: medium
---

# Step-by-step

Carry the plan all the way to done, proving each step as you go. The user can walk away and come back to
finished, verified work, not a checklist that stopped after step 1.

How this differs from neighbours:
- `/flow-loop` carries out a plan to completion, one verified step at a time.
- `/flow-next` does only the next step, then stops.
- `/implement` carries out an approved plan in a single pass.
- `/flow-status` reports what's finished and what's left.
- `/flow-go` decides open questions and finishes the items without asking.
- `/flow-fix` fixes the one problem the latest report named.

## 1. Find the plan

Use the first that exists:
1. a list in the user's message;
2. the open action items in the task list (left by `/flow-status`, `/flow-go` or an earlier run of this skill);
3. a plan in this conversation;
4. a plan or checklist file;
5. the latest `/flow-status` report or its `A1..An` checklist.

With none, write a short plan from the request.

Quote the pinned goal (the task list item `Goal: <request>`, or the user's first request word for word; see
`flow-status`). Never reword it.

**The user typing `/flow-loop` on a list is their go-ahead for it.** Claim every item you can do
yourself, including ones the list handed to the user that you could do:

- "Reply X and I'll do it", "say 'check replay'" or a paste-ready `!` command you're allowed to run: these
  are your steps. Do them.
- A tracker step only the user may take (approve, close past review with force, set a status, or unblock a `needs-human` ticket): call
  `flow_human_action {id, action, reason}`. It asks them in a dialog in this session; continue if they accept.
  Never hand them an `agent-flow` command for another shell or `!`.
- Committing on a branch, pushing a non-default branch without force and opening a PR, when the list showed
  that item: your steps. So is merging a clean PR, under the merge rule in
  [interaction rules](references/interaction-rules.md). Deploying, deleting data and editing permission policy
  always need the user's yes, listed or not: ask in the question dialog. Never force-push.
- If the user asked to see the diff before a push, show the whole diff in the chat first, in parts when it's
  long, then ask in the question dialog and push that branch only on their yes. A summary, a file list or a
  command to run doesn't count, and don't upload the diff to an outside service to show it.
- A decision with a recommended, reversible option: take it, note "chose X (recommended)", carry on. In
  notes, mail or files other agents read, write "chosen by the agent (recommended); owner to confirm",
  never "the owner approved": peers treat owner approval as authority.
- A decision with no recommendation, or one that's irreversible: ask it **once, before you start**, in one
  question dialog (`AskUserQuestion`; Cursor: `AskQuestion`), then do every step that doesn't depend on the
  answer.
- Waiting on a job or CI: don't stop. Do the independent steps first, then wait with Bash
  `run_in_background` on a command that exits when the job ends or fails, with a time limit. Use `Monitor`
  only when every output line matters. For a wait over about 15 minutes, say when it'll fire.
- Waiting on the user's own step (an install, a setting on their PC) is not a job: don't poll for
  it. Report what waits on them and stop. Watchers are for CI and jobs that finish on their own.
- Items held by another session aren't yours. Mention them once at the end. The exception is a small,
  reversible change of yours that's blocked only because another session is working in that checkout.
  Ask that session with `SendMessage`: name the exact change and command, and ask for "safe" or
  "wait". Do it on "safe", leave it on "wait", and tell the session when it's done.

Stop with "nothing to do" only when every item really is the user's own judgement or someone else's work,
and then say in one line what would make it actionable. Don't re-check or reprint the list.

For each step, write down before doing it:
- **Action:** what you'll do, and the files it touches.
- **Success check:** an objective test, such as a command and its expected exit code or output, a test
  that should pass, or a number that should match. "Looks right" isn't a check.

**Every step is a task-list item.** The list is how progress survives a long run, a compaction or an
interruption. Reuse the action items that already exist; don't create duplicates. When you claim an item
tagged for the user that you can do, drop the `[you]` tag. Add the steps you wrote yourself as new items.
Without a task list, keep the numbered `A1..An` checklist and tick items in your one-line records.

## 2. The loop

Repeat until no pending item of yours is left:

1. **Pick** the next pending item of yours in dependency order and mark it `in_progress`. Only one item is
   in progress at a time; never start a second before the first is closed.
2. **Do it.** Touch only this step's files. No drive-by formatting, renames or refactors. Run a command
   that may raise a permission prompt (a delete, a merge, a branch removal) in its own script with a short
   timeout, never bundled with read-only checks: an unanswered prompt blocks everything after it, and a
   timeout can leave the step half done.
3. **Validate.** Run the success check and read the real output. A command that didn't crash hasn't
   passed.
4. **Record.** Mark the item `completed`, with the check and its result in its description, and print one
   line: `Step 2/5 done: 12/12 tests pass`. Only a passed check completes an item. Don't reprint the
   checklist or narrate.
5. **Decide:**
   - Passed: go back to step 1 without waiting for the user.
   - Failed: find the cause, fix it, check again. If the same fix fails twice, try a different approach.
     After about 3 real attempts, retitle the item `[blocked: <what you learned>]`, leave it pending, and
     carry on with items that don't depend on it.
   - The check itself was wrong: fix the check and say so. Don't quietly lower the bar.
6. **Re-read the list** before picking again. Work you discovered becomes a new item rather than being done
   silently. Items the user added or dropped count. When a later step could have broken an earlier one,
   reopen that item and re-run its check.

## 3. When to stop

Keep going through every feasible step. Pause only for:
- **Deploys, deletes and permission edits**, always, and **outward-facing actions the list didn't show**: a
  merge that lacks only the user's go-ahead, sending messages, spending money, or changing shared config. Prepare everything up to that point, ask in the question dialog, and hold that step only. On a yes,
  run it yourself.
- **Real ambiguity**, where a wrong guess would waste substantial work: ask in the same dialog.
- **Missing access**: credentials, files or permissions you don't have.

How to ask, wait, merge and message: [references/interaction-rules.md](references/interaction-rules.md).

A blocked step doesn't end the run. Skip it, finish the independent steps, and report it.

## 4. Finish

Run an end-to-end check of the whole result, then report once. Build the table from the task list, not
from memory. Leave the items that aren't done open in the list, so the next `/flow-status` picks them up:

```markdown
**Goal:** "<user's words>"

| # | Step | Status | Evidence |
|---|------|--------|----------|
| 1 | … | Done | tests 12/12 |
| 2 | … | Blocked | needs API key |

**Needs you:** … (one line per item; unchanged items from earlier reports as one line in total)
**Next step:** <one, if any>
```

Clean up scratch files and temporary hacks you added, or list the ones that must stay.
