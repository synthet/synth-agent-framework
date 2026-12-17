---
name: commit-and-push
description: "Use when the user asks to commit, push, or commit and push local work, or to commit a finished release bump. Guides staging only intended changes, writing a Conventional Commit, committing, and pushing the branch to origin after verifying status and diff. Stops at the pushed branch: it opens no PR and merges nothing. For the full cycle to a merged PR see /git:ship-pr; to merge a ready PR, /git:merge-pr; to catch up with the remote, /git:fast-forward."
capability: "commit-and-push agent asset workflow"
side_effect_level: remote_write
approval_required: false
requires_tools: "python .claude/skills/commit-and-push/scripts/harness.py; git; gh optional"
output_schema: "Inspect/verify report; commit/push only when explicitly executed"
risk_class: medium
---

# Commit and push (compiled harness)

Commit and push local work only when the user explicitly asks, and stop at the pushed branch. Opening and
merging a PR is outside this skill. If the user asked for the whole cycle, that request is the go-ahead for it, so
don't send them to a slash command: after the push, open the PR, wait for CI, and merge only a green PR under their
standing merge rule or after a yes in the question dialog (`AskUserQuestion`; Cursor: `AskQuestion`). Pair with `git:release-bump` when
`VERSION` / `CHANGELOG.md` were promoted.

## Invoke

```bash
# Dry-run inspect (default)
python .claude/skills/commit-and-push/scripts/harness.py --json

# Release prep: list + run framework verify
python .claude/skills/commit-and-push/scripts/harness.py --release --run-verify --json

# Only after explicit user request to commit/push:
python .claude/skills/commit-and-push/scripts/harness.py \
  --execute --commit -m "feat(scope): summary" --json
python .claude/skills/commit-and-push/scripts/harness.py --execute --push --json
```

## LLM judgment slots

- Draft Conventional Commit subject/body (`git:commit-conventions`).
- Prefer explicit path staging when unrelated dirty files exist (inspect `paths` first).
- **Never silence `git add` in a commit chain** (no `2>/dev/null`, `2>$null` or `|| true`), and check that `git diff --cached --stat` lists exactly the intended files before `git commit`. Why: a transient index lock made a silenced `git add <paths> 2>/dev/null && git commit` skip the commit without a word, and only a later tracker commit was pushed.
- **Shared checkouts:** before writing in a repo, `git fetch` and check `HEAD..origin/<default>` and peer sessions; commit on a branch but return the checkout to its default branch; stage only your hunks when a file also holds someone else's edits; regenerate generated files in a clean worktree. Recipes: [references/shared-checkouts.md](references/shared-checkouts.md). Why: other sessions merge, switch branches and commit in the same checkout.
- **Multi-line messages in PowerShell:** don't pipe a here-string into `git commit -F -`. Write the message to a file, run `git commit -F <file>`, and check that `git log -1` shows the new commit before pushing. Why: in PowerShell the pipe can leave the commit unmade while the chain carries on, and on two PCs that pushed a branch with no commit on it.
- **Repository visibility:** before pushing or recommending a push, run `gh repo view --json visibility`. If it's `PUBLIC`, first scan the added lines for machine paths and identities. Why: a public push can be copied at once, so deleting it later doesn't undo it.
  The scan must block the push, not just report on it. Run it as its own step that exits non-zero on a hit, or in Bash with `set -e` and `exit 1` on a match, and push only after it passes. In PowerShell, `scan; git push` still runs the push after a hit. A printed warning followed by a push is not a gate.

## Human / safety (enforced)

- Harness **defaults to dry-run**; `--execute` required for commit/push.
- Secret-looking paths (`.env`, `secrets.json`, keys) block staging.
- Never modify `.git/config`, never `--no-verify` unless user asked.
- Branch-tracking entries count as `.git/config` writes: push with `git push origin <branch>`, never `-u`, and add `--no-track` when a new branch starts from a remote ref.
- Never force-push.
- Do not amend after a failed hook — new commit instead.
