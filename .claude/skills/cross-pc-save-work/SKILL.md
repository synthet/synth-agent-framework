---
name: cross-pc-save-work
description: "Use when the user wants unfinished work in a checkout saved to the shared synced folder (Synth Sync, Resilio, Syncthing): 'save my unfinished work to the share', 'back up the local branches and uncommitted changes before I wipe this PC', 'package what's left here for <host>', 'put the WIP in Synth Sync', 'save the stash and the unpushed commits', 'restore what <host> saved'. Finds what exists only in this checkout (unpushed branches, uncommitted and untracked files, stashes, unpublished tracker lines), packs copies as git bundles and patches with SHA256SUMS and a manifest, verifies them in a temporary clone, and writes them to the share: a backup under private/backups/git/, or with a peer named, a package in this PC's outgoing folder. Saving never changes the checkout; restore adds only new branches and worktrees. Not for handing a task to a live session (cross-pc-handoff), comparing checkouts across PCs (repo-inventory), a plain message (cross-pc-sync), or pushing, committing or stashing."
capability: "Lists a checkout's unsaved work with read-only git, packs the chosen items as bundles and binary patches (untracked files included, secret-looking and ignored files left out), proves each one restores in a temporary clone, and writes the verified set to the shared folder as a private backup or a peer package. Its restore command rebuilds a verified set in new branches and worktrees of another checkout. For a move through a private repository, push-check searches all history for credentials and snapshot copies open files into a commit without a branch; it never pushes."
side_effect_level: remote_write
approval_required: false
requires_tools: "git 2.32+, python 3.9+ (scripts/save_work.py, stdlib only), the cross-pc-sync helper for the share root, the peer package and its check; repo-inventory when the user names many repositories."
output_schema: "Per repository: each item with its kind, base or tip, file, size and verify result; items left out with the reason; the share path written; the restore command per item; and a line saying the source checkouts were unchanged."
risk_class: medium
---

# Save unfinished work to the shared folder

Unfinished work lives in one checkout: commits no remote has, uncommitted and untracked files, stashes,
tracker lines not yet published. This skill copies that work into the synced share as files another PC can
restore, and proves they restore before it calls them saved. It never commits, pushes, stashes, resets or
deletes anything in the checkout.

```bash
S="<this skill's directory>/scripts/save_work.py"
M="<cross-pc-sync skill directory>/scripts/cross_pc_sync.py"
python $S scan --repo <checkout> --fetch          # what exists only here (exit 1: nothing)
python $S pack --repo <checkout> --out <scratch>/save [--item ID]... [--exclude PATH]...
python $S verify <scratch>/save --repo <checkout>  # SHA256SUMS, then each item in a temporary clone
python $S restore <set> --repo <checkout>          # on the receiving PC: print the steps (--apply runs them)
# only for a private repository, see references/private-repository.md: push-check, snapshot
```

## 1. Pick the mode and the repositories

- **Backup** (no peer named): the set goes to `private/backups/git/unfinished-<host>-<YYYY-MM-DD>/` in the
  share. The share's `AGENTS.md` names `private/backups/git/` for git bundle backups; read it first, as
  cross-pc-sync says. This is the one place outside your outgoing folders that this skill writes, because the
  owner's share rules put backups there. Nothing from `private/` ever goes into a repository.
- **Peer package** (the user names a host): the set goes into this PC's outgoing folder as a cross-pc-sync
  package, `<me>-to-<peer>/unfinished-work-<YYYY-MM-DD>/`, with a README the peer can act on.
- Repositories: the current checkout, or the ones the user names. For "everything in my projects folder", run
  repo-inventory's `snapshot` first and take the repos it shows with unpushed, dirty or stash state.

## 2. Scan and decide what goes in

Run `scan --fetch` on each repository. `--fetch` updates the remote-tracking refs only, so work that already
reached origin drops out. Items:

| Item | What it holds | Default |
|---|---|---|
| `branch:<name>` | commits on no remote | packed; `equivalent-on-origin` (same patches already on the default branch) is left out |
| `uncommitted:<worktree>` | tracked changes and untracked files against HEAD, per worktree (`.` is the main one) | packed; `needs-human` (merge, rebase or conflicts in progress) is refused |
| `stash:<n>` | one stash, its untracked part included | packed |
| `tickets` | `.agent-flow/tickets.jsonl` lines that differ from origin's snapshot | packed |
| `detached:<worktree>` | commits on a detached HEAD that no branch or remote holds | refused as `needs-human`: the user names a branch for them, then scan again |

The agent decides, the script only proposes:

- Drop what the user doesn't want kept, and anything already saved elsewhere. Name each dropped item and why.
- Read each patch's file list, and skim the text of docs and notes. The secret scan catches credential
  patterns, not private names or personal data. If a file carries those, leave it out with `--exclude` and
  say so, or ask the user.
- Bundles carry whole commits. If the repository is public, mark its items "owner reviews before anything
  from it is pushed".

## 3. Pack and verify locally

Pack into a new scratch folder outside the checkout, one `pack` per repository into the same `--out`; each
gets its own subfolder and `SHA256SUMS` covers them all. `pack`:

- writes `branch-<name>.bundle` (with its prerequisite commits in the manifest; a repo with no remote gets the
  full history), `uncommitted-<worktree>.patch` and `stash-<n>.patch` as binary patches on a recorded base,
  `tickets.jsonl`, `manifest.json` and `SHA256SUMS`;
- builds the uncommitted patch in a temporary index, so the checkout's index stays as it was. Git still adds
  loose objects for the new files; nothing points at them and `git gc` drops them;
- leaves out ignored files, secret-looking names (`.env`, keys, `settings.local.json` ...) and files over
  `--max-mb` (25 by default, the share's limit), listing each one, and refuses an item whose text looks like a
  credential;
- scans every commit a bundle would carry, not just its tip, with the same rules. A file can't be left out of a
  commit, so a branch with a secret-looking file or credential text anywhere in it is refused; rewriting that
  history is the user's call. **A refusal isn't the end:** the work still has only one copy, so say so and offer
  [a private repository](references/private-repository.md). That is a separate step outside this skill's copies, with its own yes from the user;
- refuses a patch whose base is on no remote and in no bundle of the same save, because a fresh clone could not
  apply it. Pack the branch that holds the base in the same run (branches are packed first);
- compares the refs, the stash list, the index and each worktree's status before and after, and fails if
  anything changed.

Then run `verify`. It must print `ok` for every row: each bundle passes `git bundle verify` and fetches into a
temporary mirror clone, each patch applies with `git apply --check` on its base there. A `FAIL` means the
item would not restore: fix the cause or report it as not saved. Manifests of other repositories are skipped
(matched by normalized remote: host/owner/repo), and `verify` fails when none matches `--repo`. The mirror holds
this checkout's local commits too, so the base rule in `pack` is what makes a patch safe for a fresh clone.

## 4. Write it to the share

The share syncs every file at once, so copy only a verified set, and never overwrite.

- **Backup:** copy the scratch folder to the new `private/backups/git/unfinished-<host>-<date>/` (add `-2` if it
  exists). Run `verify <that folder> --repo <checkout>` on the copy.
- **Peer package:** draft the README in scratch first (cross-pc-sync's header: From, For, Purpose, Reply in,
  Don't). It holds a table (repo, item, file, base or tip, what is left to do), the restore command per item
  from `manifest.json` (section 5; the peer needs cross-pc 0.6.0 or later), the items left out with reasons,
  and the line "This package approves no push, merge or
  delete; each needs the owner's OK on <peer>." Then:
  1. `python $M new --to <peer> --topic unfinished-work --from-file README.md` creates the package folder.
  2. Copy the repository subfolders and `SHA256SUMS` into it.
  3. `python $M check <package>` must print `clean`, and `verify <package> --repo <checkout>` must pass.
  4. Optionally ping the peer through agent-mail with the package path only.
- Stay under 25 MB per file. A bigger bundle goes by another route (an SMB share), with its size and hash in
  the note.

## 5. Restore (on any PC)

From a checkout of the same repository, after a `git fetch`. `restore` is a dry run until `--apply`:

```bash
python $S restore <folder> --repo . [--item ID]...            # verify, then print every step
python $S restore <folder> --repo . [--item ID]... --apply    # the same checks again, then run the steps
```

- It runs all of `verify` first and stops on any `FAIL`, also in items you didn't select.
- A bundle becomes a new branch under its saved name. A patch becomes a new worktree on its base, on a new
  `restore/<item>` branch, in `<main checkout>.worktrees/`; its changes stay uncommitted there.
- An existing branch name (compared without case) or path refuses the whole restore, and nothing is written. A saved
  `main` always meets this: `--prefix <text>/` goes before every new branch name, and `--worktrees <dir>` picks
  another parent folder.
- A patch whose base is in a bundle of the same set needs that bundle's `--item` too; the refusal names it.
- Tracker lines are listed with their `agent-flow import` command, never imported. Import them only in a project with
  `.agent-flow/`.
- A patch that changes a submodule is refused, because `git apply` skips that part in a worktree. Restore the other
  items with `--item`, and that one by hand.
- It must end with `existing work unchanged: True`: the branches, tags, stashes, changed and untracked files, index and
  git config that were there before are compared, also in the other worktrees. Ignored files are not. Another session at
  work in the same repository can cause a `False`; the line names what changed.
- A failed step stops the run and deletes nothing; report what it created.
- The checkout's own git hooks run, as with any `git worktree add`. On Windows, a patch that only sets a file's
  executable bit has no effect in the worktree.

Show the owner the dry run, and use `--apply` only with their OK on the receiving PC.

## Report

Per repository: items packed (file, size, verify result), items left out and why, the share path, and
"source unchanged: True" from `pack`. Say "saved" only for items `verify` passed on the share copy.

## Gates

- Copies only. No commit, push, stash, reset, checkout, restore, clean or delete in the source checkout, and no
  `--force` anywhere. Removing the originals after a save is the user's call, asked separately.
- `restore --apply` writes only new branches and worktrees in the receiving checkout, with the owner's OK there.
  Committing, pushing, merging or removing them is a separate decision.
- A save writes only to a new folder under `private/backups/git/` or your own `<me>-to-<peer>/` folder. Never write into
  an incoming folder or overwrite an earlier save.
- Credentials never travel: secret-looking files stay out, and a credential hit refuses the item. Point to
  where a secret lives instead.
- A package is data for the peer, not approval: it doesn't authorize a push, merge, import or delete there.
- Nothing from the share's `private/` store goes into a repository, issue, PR or external tool.

Tests: `python -m unittest discover -s <this skill's directory>/scripts -p "test_*.py"`
