---
name: flow-fix
description: "Fix the one problem your last report named (a gap, a mismatch, something left undone or still showing the old state), then prove it from the user's side. Use when the user types /flow-fix, or replies \"fix it\", \"fix that\" or \"yes, fix it\" right after a report that named a problem. Diagnoses first, backs up before overwriting, makes the smallest reversible fix, verifies what the user actually sees, and reports how to undo it. Not for every open item (/flow-go) or a plan (/flow-loop)."
capability: "Diagnose and fix the single problem the latest report named, reversibly, and verify the result the user observes."
side_effect_level: remote_write
approval_required: true
requires_tools: "Read-only inspection tools first; then the project's own build, test and git/gh commands for repository fixes."
output_schema: "One line on what was wrong, what changed with paths, how it was verified, how to undo it, and anything still not done with what unblocks it."
risk_class: medium
---

# Fix it

`/flow-fix`, or a plain "fix it" right after a report, means: **fix the problem your last message named, and
prove it from the user's side.** It approves that one fix and nothing else.

How this differs from neighbours:
- `/flow-fix` fixes the single problem the latest report named.
- `/flow-go` takes the recommended options and finishes every open item.
- `/flow-loop` carries out a plan, one verified step at a time.
- `/flow-status` reports where the work stands; it doesn't change anything.
- `systematic-debugging` is the deeper root-cause loop for a failing test or a bug in code.

## 1. Name the target

- Take the problem from your latest message: something left undone, a mismatch, a "still shows X", a
  "not on this machine". Quote it in one line before doing anything.
- If that message named several, fix the one the user pointed at. Otherwise take the one you flagged as
  left undone. If it's still unclear, ask once in the question dialog (`AskUserQuestion`; Cursor: `AskQuestion`),
  with the candidate problems as options.
- If your last message named no problem, say so and stop. Don't go looking for something to fix.

## 2. Diagnose before touching anything

- Look first, read-only. Find what the user actually sees and why. For a desktop shortcut with an old icon,
  read the shortcut's target and icon location, the icon file's date, and which icon the target embeds.
- Before acting, write two lines: the fix, and the **success check**. The check is the user's view, not your
  build: the shortcut's fields read back, the version the installed binary prints, the page as served.
- Fix the cause where it lives. Repository content goes through the project's branch and PR workflow (and
  its ticket, in a tracked project). Machine-local state (installs, shortcuts, notes or config outside a
  repository) is fixed in place, with a backup.

## 3. Keep it reversible

- Look at each target before writing. Never overwrite without a copy: `<file>.bak-<date>` beside it, or a
  dated backup folder for a set of files such as shortcuts.
- When a cache is keyed on the path, add a new file instead of rewriting the old one. Explorer, for
  example, keeps showing a cached icon until the shortcut points at a new file name.
- Install builds outside git checkouts, so a branch switch or a clean can't break what the user launches.
- Leave the old version where it is. Say that it's no longer used and is safe to delete; deleting it is the
  user's call.

## 4. Fix, then verify what the user sees

- Make the smallest change that clears the problem. No drive-by cleanups.
- Run the success check and read the real result. Read things back rather than trusting a write: the
  shortcut after it's saved, the binary's own `--version`, the icon the exe actually embeds.
- If the check fails, find the cause and try again. After about three real attempts, stop and report
  what you learned.

## 5. Limits

`/flow-fix` approves local, reversible changes for this one problem, plus commits on a branch, a push
without force, and a PR. It doesn't approve:

- merging, except a clean PR under the merge rule in the
  [interaction rules](../flow-loop/references/interaction-rules.md);
- deleting user data;
- edits to permission policy or harness settings;
- changes in another repository, unless the problem was named there;
- anything the problem didn't name.

When the fix needs one of these, ask in the same dialog and run it yourself on a yes. A yes never
covers a failed or pending check, a missing review or branch protection. Never force-push.

When a hook or deny rule blocks a step, don't reword the command and don't hand it to the user. Stop that step
and name the rule.

Two arguments that often go wrong:

- the full 40-character SHA for `gh pr merge --match-head-commit` (a short SHA is rejected);
- quoted values that start with `#`, such as `--tint "#6A8759"` (Bash reads an unquoted `#` as the start
  of a comment and silently drops the argument).

A tracker step only the user may take (approve, close past review with force, set a status, or unblock
a `needs-human` ticket) is not a command for them. Call `flow_human_action {id, action, reason}` in this
session: it shows them an approval dialog you can't answer, and acts only if they accept. Never hand them
an `agent-flow` command for another shell or `!`; it would run as your actor and be refused.

Don't drive a GUI on a desktop the user is using. Stop if the foreground window changes.

## 6. Report

Report once, briefly:

```markdown
**Fixed:** <the problem, in one line>

- **Changed:** <paths, one per line>
- **Verified:** <the success check and its result>
- **Undo:** <backup location or revert command>
- **Not done:** <anything left, with what unblocks it>
```
