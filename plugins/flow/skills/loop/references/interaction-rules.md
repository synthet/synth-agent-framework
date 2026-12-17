# Interaction rules for the flow skills

Which tool to use when a flow skill has to ask, wait, schedule or message. Tool names are Claude Code's;
in another harness use its equivalent.

## 1. Ask the user

Use the question dialog (`AskUserQuestion`; Cursor: `AskQuestion`) only when the skill stops for input that
only the user can give: a real choice between options, or a yes for one outward or irreversible action. Never
add it as an extra stop, and never use it for a step the user's own standing rule already covers.

- **Each question stands alone.** The user may see only the dialog. Name the repository and the PR, file or
  ticket, its state, and what the action does.
- Up to four questions in one dialog, and **one write per question**. With more items of one kind, use a
  multi-select question that lists them.
- Put the recommended option first and end its label with "(Recommended)".
- A picked option is the yes for that one action only. No answer is a no.
- After the yes, run it yourself. Never ask the user to type "merge" or a slash command, and never hand over a
  command to paste.
- A local write doesn't stop. Ask first only when it would lose work that no git history keeps: uncommitted
  edits, an untracked file, a delete.
- A confirmation the project wants typed, such as a production token, stays typed.
- Tracker steps only the user may take go through `flow_human_action`, which shows its own dialog.
- **No dialog** (a headless run, or a harness without one): finish every step that doesn't depend on the
  answer, then end the report with the open decisions, one per line with your recommendation.

A hook, deny rule or permission prompt still applies after a yes. If one refuses the action, stop and name it.

## 2. Merge a pull request

Merge it yourself, without a stop, when the user's instructions hold a standing merge rule whose conditions the PR
meets, or the list the user started shows that merge, and all of these are true:

- it is the user's own PR in their own repository, and no other session is working on it;
- every check passed on its exact head commit (with no CI, the project's own checks passed locally on it);
- there is no conflict, no requested change and no block from branch protection, and any review the project
  requires is done, such as an approved ticket.

Pin the merge to that commit. In every other case ask with the dialog, and say which condition isn't met. A yes
never covers merging past a failed or pending check, a missing review or branch protection.

## 3. Wait

- For CI, a job or a file: run a command that exits when the wait is over with Bash `run_in_background`. The
  harness wakes the session when it ends. The command must also end on failure and after a time limit, so a
  wait can't hang in silence.
- Use `Monitor` only when every output line matters, such as a log tail.
- Don't wait for the user's own step. Report it and stop.

## 4. Schedule and stop

- `ScheduleWakeup` and `CronCreate`: only inside a `/loop` the user started. Never to poll work the harness
  already tracks.
- `TaskStop`: only for a waiter this skill started. Never stop the user's own task.

## 5. Other sessions

Follow the `agent-ops:session-messages` skill. Claim first, message only the owner of a claim that overlaps yours, and
don't poll `ListAgents`.

## 6. Not used here

- `ReportFindings`, outside a code review whose instructions ask for it.
- The harness task list as the only record. Some models don't have it, so the numbered checklist in the
  conversation must be enough.
- `ExitPlanMode` as an approval step, published artifacts for reports, and output styles.
