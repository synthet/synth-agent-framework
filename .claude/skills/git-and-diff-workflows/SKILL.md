---
name: git-and-diff-workflows
description: "Use for safe Git and GitHub workflows: status, diffs, logs, branches, staging, commits, PR/issue inspection, and secret checks. Always apply before committing or when the user asks about git state, PRs, issues, or reviewing repository changes."
capability: "git-and-diff-workflows agent asset workflow"
side_effect_level: local_write
approval_required: false
requires_tools: "See asset body for tool requirements."
output_schema: "Markdown report or documented command output."
risk_class: medium
---

# Git and diff workflows

## Purpose

Repository operations with bounded diffs and explicit confirmation for history rewrites.

## When to Use

- Before/after edits (`status`, `diff`)
- PR/issue work (`gh`)
- Secret scanning (`gitleaks` read-only)

## Required Tools

`git`, `gh`; optional `delta`, `gitleaks`, `git-filter-repo` (human-only).

## Install

Install blocks are shared — See [install-blocks.md](../cli-tools-overview/references/install-blocks.md).

### Windows PowerShell

Use winget blocks from the reference when provisioning a new machine.

### WSL2 Ubuntu

Use apt/curl blocks from the reference; symlink `fdfind` → `fd` if needed.

### macOS

Use Homebrew blocks from the reference.


## Common Commands

```bash
git status --short
git diff --stat
git diff -- path/to/file
git log --oneline -n 20
gh pr view 123 --json title,state,url
gh issue list --limit 20
gitleaks detect --source . --no-git -v 2>/dev/null | head -50
```

## Agent-Safe Patterns

- Always `git status --short` before staging.
- Show `git diff --stat` before commit messages.
- **Comparing against a baseline** ("do these failures exist without my change?"): check out the base in a
  separate temporary worktree. Don't stash: `git stash` + `git stash pop` drops what you staged, including
  `git rm` deletions, so the next commit can come out empty. If you must stash, use `git stash pop --index`.
  Either way, confirm `git diff --cached --stat` shows your change before you commit.
- **Moving uncommitted changes to another worktree:** `git diff --output=<file>`, then `git apply --3way <file>`.
  A shell redirect can re-encode the patch (PowerShell 5.1 writes UTF-16) or mix in `2>&1` warnings.
- **"Untracked working tree files would be overwritten":** back them up outside the repo, `cmp` each copy
  (recopy if a live writer changed it), then remove and switch. Never `git clean` or `--force`: it may be the only copy.
- See [bounded-output-patterns.md](../cli-tools-overview/references/bounded-output-patterns.md).

- **Bringing a checkout up to date:** `git pull --ff-only` fails with "no tracking information" when the
  branch has no upstream. Run `git fetch origin`, then `git merge --ff-only origin/<default>`; don't set an
  upstream, because that writes `.git/config`. To move a local `main` that isn't checked out (for example
  while you're on a feature branch), run `git fetch origin main:main`, which refuses anything but a
  fast-forward. Afterwards, check whether something runs from this checkout's build output: a global npm
  link or junction, or a plugin read from the folder. An untracked `dist/` is still the old build, so offer
  the project's build command.

## Commands Requiring Confirmation

See [commands-requiring-confirmation.md](../cli-tools-overview/references/commands-requiring-confirmation.md). — especially reset, clean, force-push, filter-repo.

Removing a leaked file or folder from published history: only with the user's explicit approval, following
[references/history-scrub.md](references/history-scrub.md).

## Troubleshooting

- Detached HEAD: ask user before checkout.
- `gh` needs a login: the user runs `gh auth login`. If it reports an invalid token on Windows, first run
  `(Get-Process -Id $PID).SessionId` in PowerShell. `0` means a background session, for example one started over SSH, which may not be
  able to read saved logins. Move the work to a desktop session instead of logging in again.

## Windows Notes

- Line endings: watch for CRLF noise in diffs.
- See [windows-wsl-split.md](../cli-tools-overview/references/windows-wsl-split.md).

## WSL2 Notes

- Commit from same environment as tests ran.
- See [windows-wsl-split.md](../cli-tools-overview/references/windows-wsl-split.md).

## Verification Checklist

- [ ] `git status` clean or changes understood
- [ ] Diff reviewed before commit

## Integrating a pull-request stack or upstream fork

Verify the repository, default branch, clean/understood working state and task authority.
Determine dependency order from actual diffs; identify already-landed changes before merging.
Preserve unrelated work without automatically stashing or committing it. Never weaken required
checks, use admin bypass, or make failed deployment checks optional merely to unblock a merge.

For an upstream fork, record the fork's behavioral boundaries before integration. Resolve
signature/rename/module-move conflicts using upstream's new structure while preserving intentional
fork behavior. Inspect clean auto-merges for duplicate methods, removed types, stale variants and
silently restored upstream features. Verify those boundaries and the affected tests after merging.
Fetch a verified upstream URL when needed; never change `.git/config` to add remotes.
