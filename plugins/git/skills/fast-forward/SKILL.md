---
name: fast-forward
description: "Bring the default branch of the current repository (or each repository the work touched) level with its remote with a deterministic inventory, plan and fast-forward-only apply (sync), and, when the user also asks to commit, push and merge, land the local work that belongs there (land): commit the intended tracked changes on a short-lived branch, push it, open a PR against the repository's own default branch, merge it pinned to the pushed commit, fast-forward the local default branch to the merge, and delete the branch. Leaves untracked and unrelated files alone. Runs only when the user types /git:fast-forward."
capability: "Sync a checkout's default branch with origin, fast-forward only; in land mode, also land its intended tracked changes through a pinned PR merge. Never by force or a direct push to the default branch."
side_effect_level: remote_write
approval_required: true
requires_tools: "python 3.9+ (stdlib only) for scripts/fast_forward.py, git, and gh authenticated for the repository's own remote."
output_schema: "The harness plan table and receipt JSON, then the default branch's position before and after (ahead/behind counts and short SHAs), what was committed (paths and the commit), the PR and its merge commit, the final ahead/behind of 0/0, and every file left untouched with the reason."
risk_class: medium
disable-model-invocation: true
---

# Fast-forward

`/git:fast-forward` means: **make my default branch match the remote** (sync). Typed alone, it approves only
the sync: a fetch and fast-forward-only moves. When the typed request also says commit, push or merge
(land), it also approves one commit of the intended tracked changes, one push of a new branch, one PR and
its merge. It is not standing approval, and it never force-pushes, rewrites history or pushes straight to the
default branch.

| Mode | What it does | Runs when |
|---|---|---|
| **sync** (default) | Inventory, plan, fast-forward-only apply (steps 0–2, then 7) | `/git:fast-forward` alone, or with "catch up" or "bring my checkouts up to date" |
| **land** | sync, then commit, push, PR, pinned merge, sync again (steps 3–6) | The typed request also says commit, push or merge |
| cleanup | Not run here: merged branches and worktrees are listed in the report only | Housekeeping, on its own request |

A compound request ("fetch, pull, commit, push, merge, fast-forward") authorizes both modes for this run.
Permission to fast-forward a checkout is never permission to push to its default branch.

How this differs from neighbours:
- `git:commit-and-push` commits and pushes a branch; it doesn't merge or fast-forward the default branch.
- `/git:merge-pr` and `/git:ship-pr` merge an existing PR on CI evidence. `/git:fast-forward` opens its own small PR
  and merges it in the same run, so keep it for changes that need no review: tracker snapshots,
  generated files, docs the user already approved.
- Syncing an upstream repository **into** a fork is a different job (some projects have their own
  skill for it). `/git:fast-forward` only talks to the repository's own `origin`.
- `cross-pc:repo-inventory` compares checkouts across PCs and prints a plan it never runs. This skill is the
  local executor; on a peer it only runs `inventory` and `plan` (see [references/details.md](references/details.md)).

## 0. Scope and other sessions

- **Scope:** the current repository, plus each repository this conversation changed, or the list the user
  names. Never sweep a whole projects folder unasked.
- **Other sessions:** before any write, ask the live sessions working in these checkouts (`ListAgents`,
  then `SendMessage`) and wait for "safe". If another session already took the same request, split the
  repositories and send it what you found (EOL-only files, junk names, identical copies) so it doesn't redo it.

## 1. Confirm the target

- **The repository and its default branch.** Read `gh repo view --json nameWithOwner,defaultBranchRef`
  for `origin`. In a fork, `gh` defaults to the parent repository, so name the repository on every
  `gh` call (`--repo <owner>/<name>`). If the project's notes name a read-only upstream, never write to it.
- **This checkout is on the default branch,** or can switch to it cleanly. If it's on another branch
  with work in progress, stop and ask; that branch isn't yours to move.
- **Another session may share this checkout.** If one is active here (`ListAgents`, a held tracker ticket,
  a running build), ask before switching branches.

## 2. Fetch and fast-forward (sync)

Use the harness. It calls git with argument lists (no shell, so no MSYS path rewriting), with prompts off
and a per-repo timeout, and it never edits `.git/config`:

```bash
FF="<this skill's directory>/scripts/fast_forward.py"
python -I "$FF" plan --repo <path> [--repo <path>]... --fetch [--gh] --out <scratch>/ff-plan.json
python -I "$FF" apply --plan <scratch>/ff-plan.json [--backup-dir <folder outside the repo>] --receipt <scratch>/ff-receipt.json
```

| Row | Meaning | Who acts |
|---|---|---|
| `noop` | Already level, or nothing this skill may do | – |
| `ff` | `merge --ff-only` to the fetched SHA in the checkout holding the default branch; unrelated edits stay | apply |
| `ff-ref` | No worktree holds the default branch: `update-ref` with the expected old SHA | apply |
| `archive-ff` | Untracked or ignored files identical (git-normalized) to incoming ones: backed up, verified, removed, then `ff` | apply, with `--backup-dir` |
| `switch` | The current branch is merged (in origin's history, or with `--gh` a PR merged at this exact head) and clean | apply |
| `needs-human` | Diverged, local commits, overlapping edits, a different untracked or ignored file, the default branch checked out elsewhere, an operation in progress, a fetch that failed or timed out | you, with the user |

- Show the plan table before `apply`. `apply` re-reads every repository first and refuses a row whose
  HEAD, SHAs, holder, tracked changes or collision hashes moved since planning; re-plan instead of forcing.
- It compares the git configuration digest after each action and stops all writes on drift. Report a
  drift; never restore or "fix" the configuration yourself.
- A timed-out fetch usually waits on a credential prompt. Report it as `needs-human: auth`.
- Without the harness (no Python), the manual rules are:

```bash
git fetch origin
git rev-list --left-right --count HEAD...origin/<default>   # "<ahead> <behind>"
```

- **Behind only (`0 N`):** `git pull --ff-only origin <default>`. Dirty tracked files are fine when the
  incoming commits don't touch them. Check with `git log HEAD..origin/<default> -- <dirty paths>` first.
  If they do touch them, stop and report the overlap; don't stash, reset or merge over someone's edits.
- **Ahead (`N 0` or `N M`):** local commits exist on the default branch. Don't push them directly. Move
  them to the step-3 branch, or stop and ask if they aren't clearly the user's. `git switch -c <branch>`
  keeps the commits and the working tree, then `git branch -f --no-track <default> origin/<default>` moves only the
  default branch's pointer back. Never use `git reset` for this: it can discard the dirty tracked files
  this step allows.
- **Never** `git pull` without `--ff-only`, and never `--rebase` or `--force` on the default branch.
- **The default branch is checked out in another worktree:** fast-forward it there, only after its owner
  says it is safe. Don't move a checked-out branch's ref behind its worktree's back.

## 3. Commit the intended changes on a branch

- **Decide what belongs.** List `git status --short`. Commit only tracked changes the user's request
  covers, or that this run produced: a tracker snapshot, a regenerated file. Show the diff stat.
- **Untracked files stay untracked** unless the user names them. They are often local notes, exports,
  device presets or machine config (`mcp_config.json`, `*.local.*`, `.env*`). List them in the report.
- **Secrets gate before the push:** scan the staged diff (`git diff --cached`) for tokens, keys,
  machine-local paths and personal identities. A hit blocks the push. For a PUBLIC repository
  (`gh repo view --json visibility`), follow `git:commit-and-push`'s public-repo checks too.
- Create the branch with `git switch --no-track -c <branch>`: `branch.autoSetupMerge=always` would otherwise
  write tracking into `.git/config`. Name it `chore/<topic>-<YYYY-MM-DD>` (or the project's pattern, such as `af/<ticket>-<slug>`). Stage
  paths explicitly (`git add <path>`, never `git add -A`), and commit with a Conventional Commit message
  and the attribution lines the session asks for.
- Nothing to commit? Skip steps 3–5 and report that the default branch only fast-forwarded.

## 4. Push and open the PR

```bash
git push origin <branch>
gh pr create --repo <owner>/<name> --base <default> --head <branch> --title "<subject>" --body-file <body.md>
```

Push without `-u`: an upstream setting writes branch tracking into `.git/config`. The body says what
changed and why it needs no review. Reference the ticket (`Refs <id>`) when the
project tracks work.

## 5. Merge pinned to the pushed commit

- **Same gate as `/git:merge-pr`.** Poll the check state after the push (bounded, about ten minutes) rather than
  sleeping a fixed time; zero runs on a repository with workflows is unknown, not green. Then
  **every** run and check on the pushed SHA (`gh run list --commit <full sha>`, plus the commit's
  check-runs and status) must have completed green. Anything pending, failing or skipped-only, a
  `mergeStateStatus` of `BLOCKED`, or a conflict means stop: hand it to `/git:ship-pr` or the user. If the
  repository has CI but no run registered, or no CI at all, hand the merge to `/git:merge-pr`, which proves
  that case and runs the checks locally. Don't merge on a guess.
- Check that the PR's `headRefOid` equals `git rev-parse HEAD`, so the merge lands exactly the commit
  you checked.
- Use the method the repository's recent PRs used, pinned to the **full 40-character SHA** (a short SHA
  is rejected):

  ```bash
  gh pr merge <n> --repo <owner>/<name> --merge --delete-branch --match-head-commit $(git rev-parse HEAD)
  ```
- **"The merge commit cannot be cleanly created":** the default branch moved. Fetch, merge
  `origin/<default>` into the branch, and resolve the conflicts. Regenerate generated files rather than
  hand-merging them. Re-run the checks, push (no force), then merge again on the new head.

## 6. Fast-forward the local default branch

```bash
git switch <default>
git pull --ff-only origin <default>
git rev-list --left-right --count HEAD...origin/<default>   # must print "0 0"
git branch -d <branch>                                      # -d, not -D: it must be merged
```

Compare `python -I "$FF" inventory`'s `config_digest` from before step 3 with one taken now; a change is a drift to
report, not to repair. `gh pr merge --delete-branch` removes the remote branch, often switches the local checkout, and may
already have deleted the local branch, so a failing `git branch -d` there is harmless. Check
`gh pr view <n> --json state,mergeCommit` rather than trusting its exit code.

## 7. After the fast-forward

- `0 0` proves the refs match. It doesn't prove a clean tree, a rebuilt binary or a running new version.
  Check what the repository deploys (a `dist/` the harness flags, binaries copied out of a build folder,
  skills installed at user level, an npm-linked CLI) and report "source at X, installed at Y". Rebuild or
  reinstall only within the request; for skills, hand the user the installer's plan.
- Replacing a binary that live sessions hold open fails until they exit: make it a "close sessions" item.
- Branches whose remote is `[gone]` and squash-merged branches (`gh pr list --state merged --head <b>`)
  go in the report as a list. Deleting them is cleanup, the user's call.
- **Retries:** after any failure, read the state (PR state, `git log`, the receipt) before trying again; a
  remote merge can succeed while local cleanup fails. Re-plan, and never repeat a commit, a PR or a merge.

## Report

One row per repository (and per PC), same columns everywhere; rows with nothing to do collapse into one line
("9 repos already at origin"):

| Repo | PC | Before | After | Action | Left for you |
|---|---|---|---|---|---|

Then, for land:

```markdown
**<default>** is level with origin at <sha> (was <ahead> ahead, <behind> behind).

- Committed <paths> as <sha> on <branch>; PR #<n> merged as <merge sha>; branch deleted.
- Left untouched: <untracked or unrelated files, one line each, with why>.
- Archived: <path -> backup>; config digest unchanged; deploy: <source vs installed>.
```

## Never

- Push directly to the default branch, force-push, rebase or reset a branch with others' work.
- Stash, discard or commit files the user didn't ask for, including untracked ones.
- Merge past a pending or failing required check, a `BLOCKED` state or a requested change.
- Open the PR against an upstream or parent repository the project treats as read-only.
- Delete a branch with `-D`, or delete a branch that isn't merged.
- Edit `.git/config`: no upstream tracking, no `git config`, no `remote set-url` for a moved
  repository ("This repository moved" is harmless: GitHub redirects).
- Retry a command a permission layer refused in another form. Finish the rest and hand it over as a `!` command.
