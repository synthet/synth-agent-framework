---
name: fast-forward
description: "Bring the default branch of the current repository (or each repository the work touched) level with its remote: a deterministic inventory, a plan, and a fast-forward-only apply. It only moves the local default branch to what origin already has; it never commits, pushes, opens a PR or merges one, and it leaves untracked and unrelated files alone. Runs only when the user types /git:fast-forward. To get local work merged, use /git:ship-pr; for a PR that is ready, /git:merge-pr."
capability: "Sync a checkout's default branch with origin, fast-forward only. Never commits, pushes, opens or merges a pull request, and never uses force."
side_effect_level: local_write
approval_required: true
requires_tools: "python 3.9+ (stdlib only) for scripts/fast_forward.py, and git; gh, authenticated for the repository's own remote, to confirm the default branch and for --gh."
output_schema: "The harness plan table and receipt JSON, then the default branch's position before and after (ahead/behind counts and short SHAs), the final ahead/behind of 0/0, and every file left untouched with the reason."
risk_class: medium
disable-model-invocation: true
---

# Fast-forward

`/git:fast-forward` means: **make my default branch match the remote.** Typing it approves a fetch and
fast-forward-only moves of the local default branch, and nothing else. It is not standing approval. It never
commits, pushes, opens or merges a PR, rewrites history or uses force.

**Asked for more?** A request such as "commit, push, merge and fast-forward" is more than this
skill covers, and that request is the go-ahead for those steps. Don't send the user to a slash command. Do the
sync here if it stands on its own. Then do the rest as ordinary work, outside this skill: commit on a branch, push, open the PR, wait for
CI, and merge only a green PR under the user's standing merge rule or after a yes in the question dialog. When
they asked only for the sync, leave the local work as it is and list it. Permission to fast-forward a checkout is never permission to push to its default
branch. Merged branches and leftover worktrees are only listed in the report; deleting them is housekeeping,
on its own request.

How this differs from neighbours:
- `git:commit-and-push` takes local work to a pushed branch. `/git:ship-pr` takes it, or an open PR, all the way to
  merged. `/git:merge-pr` merges a PR that needs no fixes. This skill comes after a merge, whoever made it.
- Syncing an upstream repository **into** a fork is a different job (some projects have their own
  skill for it). `/git:fast-forward` only talks to the repository's own `origin`.
- `cross-pc:repo-inventory` compares checkouts across PCs and prints a plan it never runs. This skill is the
  local executor; on a peer it only runs `inventory` and `plan`, except for rows that the owner approved in a
  `cross-pc:update-checkouts` run (see [references/details.md](references/details.md)).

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
  with work in progress, ask in the question dialog (`AskUserQuestion`; Cursor: `AskQuestion`) and name
  the branch; it isn't yours to move.
- **Another session may share this checkout.** If one is active here (`ListAgents`, a held tracker ticket,
  a running build), ask before switching branches.

## 2. Fetch and fast-forward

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
| `tracker-ff` | `.agent-flow/tickets.jsonl` is the only tracked change, and a rehearsed import on a copy of the tracker keeps every ticket: back up the snapshot and database, import both sides' tickets, `ff`, export, compare each ticket | apply, with `--backup-dir` |
| `switch` | The current branch is merged (in origin's history, or with `--gh` a PR merged into the default branch at this exact head) and clean | apply |
| `needs-human` | Diverged, local commits, overlapping edits, a different untracked or ignored file, the default branch checked out elsewhere, an operation in progress, a fetch that failed or timed out, or a fetch setting (`remote.origin.fetch`) that writes to local tags or branches | you, with the user |

- Show the plan table before `apply`. `apply` re-reads every repository first and refuses a row whose
  HEAD, SHAs, holder, tracked changes or collision hashes moved since planning; re-plan instead of forcing.
- It compares the git configuration digest after each action and stops all writes on drift. Report a
  drift; never restore or "fix" the configuration yourself.
- `tracker-ff` writes to the tracker, so ask any session that uses it first. The plan's notes name tickets that take a
  newer status or origin's wording, or stay open though origin closed them; show them. A failed row gives the backup path: stop there and show the user.
- A timed-out fetch usually waits on a credential prompt. Report it as `needs-human: auth`.
- Without the harness (no Python), the manual rules are:

```bash
git config --get-all remote.origin.fetch   # a target outside refs/remotes/: don't fetch, show the setting to the user
git fetch --no-prune-tags origin
git rev-list --left-right --count HEAD...origin/<default>   # "<ahead> <behind>"
```

- **Behind only (`0 N`):** `git merge --ff-only --no-overwrite-ignore origin/<default>`; without that last flag git
  replaces an ignored file without a warning. Dirty tracked files are fine when the
  incoming commits don't touch them. Check with `git log HEAD..origin/<default> -- <dirty paths>` first.
  If they do touch them, stop and report the overlap; don't stash, reset or merge over someone's edits.
- **Ahead (`N 0` or `N M`):** local commits exist on the default branch. Leave them where they are and report
  them: list the commits, and offer to move them to a branch and open a PR. Never push, reset or
  rebase them.
- **Never** `git pull` without `--ff-only`, and never `--rebase` or `--force` on the default branch.
- **The default branch is checked out in another worktree:** fast-forward it there, only after its owner
  says it is safe. Don't move a checked-out branch's ref behind its worktree's back.

## 3. After the fast-forward

- `0 0` proves the refs match. It doesn't prove a clean tree, a rebuilt binary or a running new version.
  Check what the repository deploys (a `dist/` the harness flags, binaries copied out of a build folder,
  skills installed at user level, an npm-linked CLI) and report "source at X, installed at Y". Rebuild or
  reinstall only within the request; for skills, hand the user the installer's plan.
- If the checkout has a `.venv`, compare its Python (`.venv/Scripts/python.exe --version`, or `.venv/bin/python`)
  with the minimum in `pyproject.toml` or the README, and run the project's smallest check with it. Git shows
  nothing wrong when the new commits need a newer Python, and launchers often reuse the old `.venv`. Report a
  mismatch; rebuild only within the request.
- Replacing a binary that live sessions hold open fails until they exit: make it a "close sessions" item.
- Branches whose remote is `[gone]` and squash-merged branches (`gh pr list --state merged --head <b>`)
  go in the report as a list. Deleting them is cleanup, the user's call.
- **Retries:** after any failure, read the state (`git log`, the receipt) before trying again, then re-plan.

## Report

One row per repository (and per PC), same columns everywhere; rows with nothing to do collapse into one line
("9 repos already at origin"):

| Repo | PC | Before | After | Action | Left for you |
|---|---|---|---|---|---|

Then, for each repository that moved or needs the user:

```markdown
**<default>** is level with origin at <sha> (was <ahead> ahead, <behind> behind).

- Left untouched: <untracked or unrelated files, one line each, with why>.
- Archived: <path -> backup>; config digest unchanged; deploy: <source vs installed>.
```

## Never

- Commit, push, or open or merge a PR. That is `/git:ship-pr`.
- Rebase, reset or force-move a branch.
- Stash or discard files, including untracked ones.
- Delete a branch.
- Edit `.git/config`: no upstream tracking, no `git config`, no `remote set-url` for a moved
  repository ("This repository moved" is harmless: GitHub redirects).
- Retry a command a permission layer refused in another form. Finish the rest and name the rule
  that blocked it.
