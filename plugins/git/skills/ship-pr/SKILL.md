---
name: ship-pr
description: "The full delivery cycle for one change, from local work or an open PR to merged: with no PR yet, commit the intended files, scan them, push a branch and open the PR; then wait for CI, fix its failures at the root cause, wait for green on the exact head commit (in a repository with no CI, or with --no-ci when CI exists but can't run, a local run of its checks on that commit), merge, verify, and fast-forward the local default branch. Runs only when the user types /git:ship-pr, with a PR number, URL or branch and optionally --no-ci; with none it uses the current branch's PR, or the checkout's local work when there is no PR."
capability: "Commit, push and open a pull request for local work when there is none, fix its CI failures, merge it once CI is green on its exact head commit (or, with no CI, or with --no-ci when CI can't run, once its checks pass locally on that commit), and fast-forward the local default branch, within fixed limits."
side_effect_level: remote_write
approval_required: true
requires_tools: "git and gh; the project's own test commands."
output_schema: "What was committed and left out when the run started from local work, one table of each CI failure with its cause, fix and evidence, then the merge commit, the local default branch's final ahead/behind, what was verified, and anything left with the reason and what unblocks it (the user's yes, which you then act on, or the rule that blocks it)."
risk_class: high
disable-model-invocation: true
---

# Ship PR

`/git:ship-pr` means: **take this change all the way to merged, fixing CI on the way.** It starts from an open
PR, or from local work that has no PR yet. Typing it approves, for this one change: committing the
intended files and opening its PR when there is none, pushing fixes to that PR's branch, merging that PR,
and fast-forwarding the local default branch afterwards. Nothing else. It is not standing approval.
Never run this skill on your own initiative.

| Skill | Starts from | Stops at |
|---|---|---|
| `git:commit-and-push` | Local work | A pushed branch: no PR, no merge |
| **`/git:ship-pr`** | Local work or an open PR | Merged, with the local default branch level |
| `/git:merge-pr` | An open PR that needs no fixes | Merged: never commits, pushes or fixes |
| `/git:fast-forward` | A default branch behind its remote | Level: never commits, pushes or merges |

**You act; the user approves.** Every step here, including the ones that need the user's yes, is run by you
with `git` and `gh`. Ask for a yes once, in this session, with the question dialog (`AskUserQuestion`; Cursor: `AskQuestion`):
one action per question, naming the repository, the PR, its state and the action. Then run the command yourself. Never hand the user a command to paste, a `!` line, a script to run or another
terminal to open: once they have said yes, asking them to carry it out as well makes no sense. If a hook or
deny rule still refuses the approved command, stop and name the rule. That is a policy decision, and the
same command run from another shell would only get around it.

One PR per run. If the user names none, use the current branch's PR. If the current branch has no open PR,
start from its local work (step 0). If that's ambiguous, ask in the dialog, one option per candidate.

**Option `--no-ci`** (`/git:ship-pr 27 --no-ci`): the user accepts a local gate when the repository has
CI but it can't run, for example because Actions stopped at a spending limit. It changes only step 2b
and applies only to the PR named in that same command, or to the PR that same run opens from local work. Never infer it from earlier messages, and never
carry it to another PR or a later run.

## 0. No PR yet: start from local work

Skip this step when the target already has an open PR. Uncommitted changes next to an open PR aren't part
of it: leave them alone and list them in the report.

1. **The repository.** Read `gh repo view --json nameWithOwner,defaultBranchRef,visibility` for `origin`. In a
   fork, `gh` defaults to the parent, so name the repository on every call (`--repo <owner>/<name>`). Never
   open the PR against an upstream the project treats as read-only. On a feature branch, look for earlier PRs
   too: `gh pr list --repo <owner>/<name> --head <branch> --state all --json number,state,headRefOid`. If one was
   merged and there is nothing newer than its head, neither commits nor uncommitted changes, report that and
   stop: after a squash merge the old commits still look unshipped. If there is newer work, or a PR was closed
   without merging, ask before opening another.
2. **Other sessions.** If one is active in this checkout (`ListAgents`, a held ticket), ask it before
   committing or switching branches, and wait for "safe".
3. **Decide what belongs.** Take the tracked changes the user's request covers, and the new files that
   request created. **Every other untracked file stays untracked** unless the user names it: those are often
   notes, exports or machine config (`*.local.*`, `.env*`). Fetch `origin`, then list every commit in
   `git log origin/<default>..HEAD` too, pushed or not, because the PR will carry them. Show the files, the
   commits and the diff stat. If you can't tell whose a change or commit is, ask. With commits but
   nothing left to commit (`git:commit-and-push` already ran), do item 4, skip item 5 and go on. With neither, say
   so and stop.
4. **Use a branch.** On a feature branch, stay on it. On the default branch, create one with
   `git switch --no-track -c <branch>`, named by the project's pattern. If the default branch held local
   commits, the new branch keeps them; then `git branch -f --no-track <default> origin/<default>` moves only that
   pointer back. Never use `git reset` for this: it can discard uncommitted work.
5. **Commit.** Stage paths explicitly (never `git add -A`), check that `git diff --cached --stat` lists exactly
   the intended files, and write a Conventional Commit. Keep the commit hooks on.
6. **Run the checks CI will run** (step 2a's way of finding them) when they run on this PC. A failure is
   cheaper to fix before the push.
7. **Secrets gate before the push.** Scan every commit the PR would add, not the net change:
   `git log -p --cc origin/<default>..HEAD` (`--cc` covers edits made in a merge commit). Look for tokens, keys, machine paths and personal identities.
   `git diff` isn't enough: it hides a secret that one commit adds and a later one removes, and the push still
   publishes it. **A hit blocks the push:** stop and report.
8. **Push and open the PR.**

   ```bash
   git push origin <branch>
   gh pr create --repo <owner>/<name> --base <default> --head <branch> --title "<subject>" --body-file <body.md>
   ```

   If the branch is already on `origin` at this commit, skip the push. Push without `-u`: an upstream setting
   writes to `.git/config`. After a failure, check for the commit and the PR before retrying, so neither is
   made twice. The body says what changed and how it was checked, and names the ticket (`Refs <id>`) or issue when the project tracks work.

That PR is now the one this run ships. Go on with step 1.

## 1. Confirm the target

Read `gh pr view` for state, author, base, head commit, draft flag, mergeability, review decision and
linked issues, then `gh repo view` for visibility.

- Already merged: report it and stop.
- Stop and report if it isn't the user's PR, is a draft, has changes requested, or another session is
  working on its branch (`ListAgents`). A PR based on another open PR waits for that one.
- **Read the required checks from both places** they can be set. They are the "required" checks in the steps below.

  ```bash
  gh api --paginate repos/<owner>/<repo>/rules/branches/<base>   # rulesets: contexts in the required_status_checks rules
  gh api repos/<owner>/<repo>/branches/<base>/protection         # classic branch protection
  ```

  From the second call, a 404 "Branch not protected" means only that there is no classic protection: a ruleset
  can still require checks. A 403 or a 404 "Not Found" means the token can't read it. Then
  `gh api repos/<owner>/<repo>/branches/<base> --jq .protection.required_status_checks` usually still lists the
  classic checks. If a source stays unreadable, say so in the report; never read it as "nothing required".

- Check out the PR's branch without disturbing uncommitted work in a shared checkout. If that isn't
  possible, use a temporary worktree.

## 2. Monitor CI

Monitoring CI is a required step. **Never merge until a watch on the exact head commit has finished
and passed,** even when the checks already look green. A new commit on the PR restarts this step.

1. **Wait for checks to register.** A fresh push can show no checks for a minute or two. Wait up to
   five minutes before treating that as no checks.
2. **Watch in the background,** with Bash `run_in_background` (or your harness's equivalent): the session wakes
   when the command ends. Give it a time limit, and don't poll in a loop.

   ```bash
   gh pr checks <number> --watch --interval 30 > /dev/null
   ```

   The exit status is the result, so nothing may follow the watch. A trailing `echo` or a pipe to
   `tail` reports success whatever happened.

   If `gh pr checks` or the check-runs API returns HTTP 403, the token lacks checks access. Watch
   through the Actions runs API instead: `gh run list --commit <sha>`, then
   `gh run watch <id> --exit-status > /dev/null` for each run. Say in the report that this view can't
   see statuses from outside Actions.
3. **Read the results for the exact head commit.**
   - **An empty conclusion is not a pass.** A check with no result is still running.
   - **No checks at all is not green.** Find out which of these it is:
     - **CI exists but didn't run.** The base or head branch has workflow files, recent base commits
       have check runs or commit statuses, or a check is required (step 1). Stop and report:
       the workflow may skip these paths, or be disabled or broken. With `--no-ci`, go to step 2b.
       If `gh api repos/<owner>/<repo>/actions/runs` reports `total_count` 0 while Actions is enabled
       and the workflows are active, the repository has never registered a run (seen in a repo whose
       workflows arrived in its first push). Turning Actions off and on (Settings → Actions, or
       `gh api -X PUT repos/<owner>/<repo>/actions/permissions -F enabled=false`, then `enabled=true`
       with `allowed_actions=all`) and pushing a new commit starts them. It is a repository setting, so
       ask the user first; once they say yes, run it yourself.
     - **The repository has no CI.** Neither branch has workflow files, and neither the head commit
       nor the base branch's latest commits have any check runs or commit statuses. Go to step 2a,
       which takes the place of the watch.
   - **Failed:** read the failing step with `gh run view <run> --job <job> --log-failed`.
   - **Look runs up by the full SHA.** `gh run list --commit <short-sha>` matches nothing, so a
     watcher built on it waits forever. Use `git rev-parse <ref>`. A watcher must also report when it
     finds no runs at all, rather than staying silent.

## 2a. No CI: run the project's checks locally

With no CI, the merge gate is a local run of the project's own checks on the exact head commit.
Typing `/git:ship-pr` on such a repo accepts that gate.

1. **Find the commands.** Use the test command the project documents (`AGENTS.md`, `CLAUDE.md`, the
   README, or a task runner such as `package.json` scripts or a Makefile), plus any documented lint or
   typecheck. If the project documents none, stop and report: there is nothing to gate on.
2. **Run them on a clean checkout of the head commit,** in a temporary worktree
   (`git worktree add --detach <tmp> <sha>`). Ignored or uncommitted files in the main checkout can
   pass a check that the commit itself would fail. Reuse the project's existing environment, such as
   its virtualenv, unless the PR changes dependency files; then install the documented way.
3. **Every command must exit 0.** A failure goes through step 3 like a CI failure, with the local
   command in place of the workflow's. A new commit means a new run.
4. **Rulesets and branch protection still apply.** If either requires a check (step 1), or `gh pr view` shows
   `mergeStateStatus` `BLOCKED`, stop and report: a local run can't report a required check to GitHub.

## 2b. `--no-ci`: CI exists but can't run

Only when the user typed `--no-ci`. The merge gate becomes a local run on the exact head commit, plus
proof that no check ran the PR's code and failed.

1. **Every non-green check must have never run the project's code.** Read each one's annotations
   (`gh api repos/<owner>/<repo>/check-runs/<id>/annotations`) and its steps. It qualifies only if:
   - the job never started, for example "The job was not started because recent account payments
     have failed or your spending limit needs to be increased", or no runner was available; or
   - it failed on a repository setting before any project step, such as "Code scanning is not
     enabled" or "Dependency review is not supported".

   A workflow skipped by its path filter didn't apply. **Any check that built, linted or tested the
   code and failed disqualifies `--no-ci`:** go to step 3 as usual.
2. **Do the one infrastructure rerun first.** If the checks then pass, continue from step 2 without
   the option. If a required check (step 1) still hasn't passed on the head commit, stop and report: a local run
   can't report that check to GitHub.
3. **Gate locally on a clean checkout of the head commit,** as in step 2a: a temporary worktree, every
   command exits 0. Run what the skipped workflows would have run for this PR's paths, taken from the
   workflow files. When no workflow covers the changed files (docs, tracker files), the gate is the
   review in item 4 plus parsing or loading each changed file.
4. **Review the diff yourself:** it holds only the files the PR is meant to change, the added lines
   have no machine paths, identities or credentials, and it merges cleanly onto the base branch.
5. **Rulesets and branch protection still win.** `mergeStateStatus` `BLOCKED` stops the run; never merge with
   admin rights.

## 3. Fix

Handle every failing job, one cause at a time.

1. **Reproduce** with the exact command from the workflow file. CI often runs a different command
   from the one you ran locally, such as with coverage on.
2. **Classify** the failure, and name your evidence:

   | Class | Evidence | Action |
   |---|---|---|
   | Caused by this PR | Fails here, passes on the base branch | Fix the code |
   | Already broken on base | The base branch's latest run fails the same way | Stop and report |
   | Flaky test | Force the timing, and show it fail the same way | Fix the race in the test |
   | Infrastructure | The log shows a runner, network or quota error | One rerun, then stop (with `--no-ci`, step 2b) |
   | Repository setting | The job fails before any project step, for example "Dependency review is not supported on this repository" | Name the setting. With the user's go-ahead, change it (that one: `gh api -X PUT repos/<owner>/<repo>/vulnerability-alerts`, which turns on the dependency graph), then rerun the job once |

3. **Find the root cause before editing.** A test that passes locally and fails in CI is usually a
   race. Force it, for example by delaying a mock, and confirm the same error before changing anything.
4. **Run the steps CI never reached.** A failed step skips everything after it, so more failures can
   be hiding. Run those steps from the workflow file locally before you push.
5. **Treat a local-only failure as unproven.** Ignored files can fail checks that CI would pass.
   Confirm on a clean checkout of the same commit before fixing it.
6. **Fix minimally.** Keep each cause in its own commit, staged by path. Keep unrelated files out.
7. **Push** with `git push origin <branch>`. If the repository is public, first scan the added lines
   for machine paths, identities and credentials. If the branch is behind and needs updating, merge
   the base branch in, because a rebase would need a force-push. Regenerate generated files rather than
   hand-merging them.
8. **Wait for CI on the new head,** then go back to step 2. With no CI, rerun step 2a on the new head.

Stop after **three** fix-and-push rounds, and report what you learned. Don't rerun a job in the hope
that it turns green: a rerun can hide a real race.

## 4. Merge

Merging is the last step. Immediately before it, re-read the PR and confirm all of this:

- the head commit is the one the step 2 watch, or the step 2a or 2b local run, passed on;
- every required check passed on that commit;
- the PR is mergeable with no conflicts, and no review has changed;
- no new commits arrived;
- the local branch, if there is one, has no commits beyond that head (`git log <sha>..<branch>` is empty). If it
  does, stop and report them: someone committed after the push.

**Review sign-off still applies,** also to a PR this run opened. Typing `/git:ship-pr` never stands in for a
review. Stop before the merge when:

- `reviewDecision` is `REVIEW_REQUIRED` or `CHANGES_REQUESTED`, or `mergeStateStatus` is `BLOCKED`; or
- the project tracks work (an `.agent-flow/` folder), the PR body says `Refs <ticket>`, and that ticket isn't
  approved (`done`) by a reviewer other than its author. Submit it for review if it's yours; never approve it.

"PR open, CI green, waiting for review" is then the finished result of the run. Say who has to review. After
the approval, a standing merge rule in the user's instructions lets you merge it; without one, ask in the dialog.

**Stacked PRs.** Before merging, list open PRs whose base is this PR's head branch:
`gh pr list --base <head-branch> --state open`. If there are any:

- Merge without `--delete-branch`. Deleting the branch a child PR is based on closes that child; it
  does not retarget it. Retarget each child with `gh pr edit <child> --base <base>`, then delete the
  branch.
- After a squash merge, each child conflicts with the base: git no longer sees the parent's commits
  as shared. Merge the base into the child, check that the result's tree equals the reviewed head
  (`git diff <base> <reviewed-head>` is empty when the base holds exactly the parent's tree), and
  gate the new head again. Prefer merge commits for a stack when the repository allows them.

Use the merge method the repository's recent PRs used, and pin the commit so nothing newer can slip in.
The flag takes the **full 40-character SHA**; a short one is rejected:

```bash
gh pr merge <number> --repo <owner>/<name> --merge --delete-branch --match-head-commit <sha>
```

Always pass `--repo`. Without it, `gh` also switches this checkout and force-deletes the local branch. With it,
`gh` deletes only the remote branch, and step 5 handles the local side. After an error, read
`gh pr view <number> --json state,mergeCommit` before retrying: the merge may have succeeded.

## 5. Verify and clean up

- Confirm the PR shows as merged and its linked issues closed.
- Monitor CI on the base branch the same way. List the runs for the merge commit, allowing up to five
  minutes for them to start, and watch each with `gh run watch <id> --exit-status > /dev/null`. The
  run isn't finished until they have all completed. Report a failure; don't push a fix without a new
  request. With no CI there is nothing to watch; say so.
- **Fast-forward the local default branch,** in this repository only and never by force. Fetch `origin`, then
  take the first case that matches. With no local default branch there is nothing to do; say so.
  1. **It has local commits or diverged** (`git rev-list --left-right --count <default>...origin/<default>` starts
     with anything but `0`): leave it and report the commits.
  2. **Another worktree holds it** (`git worktree list`): ask the session using it. After it says it is safe, run
     case 4's merge there. Otherwise leave it and report it.
  3. **No worktree holds it:** `git fetch origin <default>:<default>` moves only the ref. Then, if this checkout is
     still on the merged branch, run `git switch --no-overwrite-ignore <default>`. If it's on other work, leave it
     there.
  4. **This checkout holds it:** `git merge --ff-only --no-overwrite-ignore origin/<default>`.

  Unrelated edits stay where they are. Git refuses when an incoming file would overwrite an uncommitted,
  untracked or ignored one; `--no-overwrite-ignore` matters, because without it an ignored file is replaced
  without a warning. On a refusal, leave the files alone and report the ones git names. Never stash, reset or
  discard to get past it. Where the branch moved, the `rev-list` command above must now print `0 0`.
- **Delete the merged local branch** with `git branch -d`, never `-D`. Git refuses after a squash merge, or from
  a checkout on other work: leave the branch and report it. Leave it too when it has an upstream
  (`git config --get branch.<branch>.merge` prints one) and the project forbids changing `.git/config`, because
  deleting it removes that entry.
- For several repositories, or to sort out what blocked the fast-forward, the user can type `/git:fast-forward`.
- **Remove a worktree you created yourself, links first.** Removing a worktree can follow links inside
  its `node_modules` and empty the real folder they point at, including another repository. So delete each
  link itself, never recursing through it (`rm <link>`; on Windows `cmd /c rmdir "<junction>"` from PowerShell with
  a backslash path, or `cmd //c rmdir` from Git Bash, which otherwise rewrites `/c`), confirm none are left
  (`find <wt> -type l`; on Windows also `Get-ChildItem <wt> -Recurse -Force -Attributes ReparsePoint`, where
  `-Force` includes hidden entries). Removal also deletes git-ignored files without a warning, so list them with
  `git -C <wt> status --short --ignored` and compare local settings and notes (`.claude/settings.local.json`,
  `.agent/local/`) with the main checkout, without printing their values. Then run
  `git worktree remove <wt>`. If you can't show that no links are left, or a setting or note exists only there,
  leave the worktree and report its path and why. Caches and build output don't count. Don't hand the user cleanup steps.

## Needs the user's yes, then you run it

Typing `/git:ship-pr` doesn't cover these. Ask once in the question dialog, naming the action and target. On a yes,
run it yourself; on a no, or no answer, leave it out and report it. A hook or deny rule that still refuses
the command is a stop (see When to stop), not a reason to hand the command to the user.

- Changing a CI workflow or a required check, unless that file is the proven cause and the PR is
  about it. A yes never covers removing or loosening a check to get this PR merged; that stays under Never.
- Tagging, releasing or deploying.
- Editing permission policy. That is the user's own rule set, so ask with the exact change.

## Never

Not even with a yes in this run:

- Force-pushing.
- Pushing straight to the default branch.
- Merging with admin rights to get past branch protection.
- Weakening a check to pass it: skipping or deleting tests, loosening assertions, raising timeouts or
  coverage thresholds, or skipping commit hooks. A timeout may change only with evidence that the
  limit itself is the bug.
- Merging any PR other than the one named. That is its own `/git:ship-pr`.
- Handing the user a command to paste, a `!` line, a script or another terminal, for any step.

## When to stop

Stop and report when:

- A hook or deny rule blocks a command. **Never reword a command to get past a block.**
- A review or ticket approval is missing (step 4).
- A failure has no clear fix inside this PR's scope.
- The fix would change what the PR does, or needs a product decision.
- Conflicts need a judgment call about someone else's work.
- The PR's state changes under you, or another session starts working on it.

Stopping is a good result. A blocked PR with a clear reason beats a green one that hides a problem.

## Report

Report once, at the end:

```markdown
| Failure | Class | Fix | Evidence |
|---------|-------|-----|----------|
| KeepOne test | Flaky test | abc1234: wait for the load | Forced the race; same error, then passes |
```

If the run started from local work, open with what was committed, the PR it opened, and the files left out
with the reason. Then give the merge commit (or that the PR waits for review), what ran on the final commit,
the base branch CI result, the local default branch's final ahead/behind, anything
skipped, and each item left with its reason and what unblocks it: the user's yes (ask for it; you
run the command after), or the rule that blocked it. Say plainly what wasn't verified, and any cause you didn't establish.
When step 2a was the gate, say the merge rested on a local run, list each command with its result,
and suggest adding CI. When step 2b was the gate, say the merge was made without CI on the user's
`--no-ci`, list each check that didn't run with the reason from its annotation, each local command
with its result, and what CI would have covered that the local run didn't (other platforms, for
example). Name what would make CI run again.
