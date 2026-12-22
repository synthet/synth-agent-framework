---
name: update-checkouts
description: "Use when the user wants to know which git checkouts on all their paired PCs can be updated safely, or to update them: 'which checkouts are safe to update', 'are all my PCs up to date', 'check every checkout on every PC', 'what can I fast-forward on <host>', 'update all my checkouts', 'refresh checkouts'. Fetches on this PC and each configured peer over SSH and prints one table: each checkout as current, safe to update, needing a person with the reason, skipped because an agent session works in it, or not checked. After the user approves the exact plan, it fast-forwards those rows and checks them again. Not for comparing branches, stashes and missing clones between PCs (repo-inventory), updating a checkout on this PC (/git:fast-forward), one repository on one peer (cross-pc:ssh), or saving unfinished work (cross-pc:save-work)."
capability: "Runs repo_inventory.py's search and fast_forward.py's plan on this PC and, over ssh stdin, on every configured peer, leaves out checkouts with a live agent session, and prints one table with a state and a reason for each checkout. With the approval code of a saved plan, runs fast_forward.py's apply for exactly those rows, refuses rows that changed, and compares the result with origin."
side_effect_level: remote_write
approval_required: true
requires_tools: "python 3.9+ (stdlib only) and git on every PC; the repo-inventory and fast-forward skills on this PC only; for peers an OpenSSH client and key-based ssh; gh only for --gh."
output_schema: "check: a Markdown table (PC, checkout, state, reason), counts and warnings per PC, and with --plan-out the plan table and its approval code. apply: a table with updated, skipped, failed or unchecked. --json for both. Exit 0 when everything is current (check) or updated (apply), 1 otherwise, 2 on usage or configuration errors."
risk_class: medium
---

# Check and update the checkouts on every PC

`check` looks at every configured PC and prints one table. It updates nothing. `apply` updates the rows of a plan that
the user has approved.

```bash
S=<skill-dir>/scripts/update_checkouts.py
python -I "$S" check [--plan-out <scratch>/sdlc:plan.json | --gh] [--json] [--timeout 60] [--pc-timeout 900]
python -I "$S" apply --plan <scratch>/sdlc:plan.json --approve <code> [--only <pc>:<checkout>]... [--json]
```

## Before the first run against a peer

Ask the owner, unless they have just asked for a check of the other PCs. Say what it does there:

- It starts Python on the peer over SSH, with the program on stdin. Nothing is installed.
- It runs `git fetch --prune --no-prune-tags origin` in each checkout without a live session. That updates
  remote-tracking refs, and removes those whose branch is gone from origin. It can add tags, but deletes none.
- A checkout that is behind and has only a changed agent-flow snapshot gets a rehearsed ticket import, in a temporary
  folder that is deleted afterwards. Reading the tracker database can leave `flow.db-wal` and `flow.db-shm` beside it.
- It changes no tracked file, index or local branch.

## States

| State | Meaning |
|---|---|
| `current` | On the default branch and level with origin, after a fetch that worked |
| `safe to update` | `fast_forward.py` has an action that loses nothing and ends on the default branch |
| `needs a person` | Local commits, diverged, overlapping edits, an unmerged branch, a detached HEAD, no `origin`, and so on |
| `skipped` | An agent session works in the checkout or one of its linked worktrees. It isn't fetched either |
| `not checked` | The PC, the folder or the fetch failed. Nothing is known: never report it as current |

- A PC that can't be reached, or where Python or the session list can't be read, is one `not checked` row. The other
  PCs are still shown.
- A fetch that fails over SSH often means git's stored login isn't available there. The owner fixes that on that PC.
- `--gh` also recognises a branch whose pull request was squash-merged at this exact commit. Without it, such a
  branch `needs a person`.
- Reasons for unreadable folders are in that PC's language. Show them; don't interpret their wording.

## Live sessions: what it can't see

- **Claude Code** records every running session's folder, so those are reliable. A session that works outside its own
  folder isn't recognised, even when it holds a live ticket claim in another checkout's tracker. Ask the running
  sessions about the rows before an `apply`. One that runs in a parent folder gives a warning.
- **Codex** counts when its session log changed in the last 30 minutes. An idle Codex session isn't seen.
- **Other agents** (Cursor, Antigravity, Gemini, Grok) record no folder. If one runs, that PC gets a warning.
  Repeat the warning to the user before anyone updates a checkout there.

## Which PCs

- Peers and their projects folders come from `~/.config/cross-pc-ssh.json` (`hosts` and `peers`; `self` is this PC).
- `~/.config/repo-inventory.json` can add `depth` and, per peer, the command that starts Python:
  `"ssh_python": {"<peer>": {"python": "py -3", "root": "<projects folder>"}}`. The default is `python`. A Windows path
  with spaces goes in double quotes.
- A configured PC without a projects folder is `not checked`. Don't edit these files yourself; show the owner the line
  to add.

## Update the safe ones

1. Run `check --plan-out` with a file outside every repository: it holds private paths. Besides the table it prints the
   plan (PC, checkout, action, exact commits, backup folder) and an approval code.
2. Show the user the plan, its notes and the session warnings. Ask which rows to update, and wait for a clear yes to
   these rows. A request such as "update everything", or an earlier yes, doesn't approve a plan that came later.
3. Run `apply` with that file and code, and `--only` for each row when the user left some out. Two
   checkouts with the same folder name need the path: `--only <pc>:<path>`. Never take the code from
   anywhere but the check you showed. Changing the file makes the code invalid: check again instead.
4. Show the result table. Name the receipt files: they hold the undo commands.

`apply` handles one checkout at a time on each PC, and different PCs at the same time. Just before each one it reads the
evidence again and leaves the row alone when the commits, branch, changed files, git configuration or sessions differ from
the plan. Changed files are compared by name and status. Contents are compared for the ticket snapshot and for untracked
files that the update would replace. Other local edits stay in place.

| Result | Meaning |
|---|---|
| `updated` | A fresh fetch shows the checkout at the approved commit or later. If origin has moved on, the reason says so |
| `skipped` | Left alone: a session works there, something changed since the plan, or the row wasn't selected |
| `failed` | It stopped with an error, or origin's history was rewritten meanwhile. The reason says what moved. Show it with its receipt; don't retry before a new check |
| `unchecked` | No result came back, or it couldn't be compared again. It may have changed: check again later |

- The checkout where this session itself runs is always skipped. The user can type `/git:fast-forward` there.
- A PC that stops answering may still be working. Wait before you check it again.
- `--gh` is for the table only: a plan never contains a row that rests on a pull request lookup.
- Backups and receipts stay in `~/.update-checkouts-backups` on the PC that holds the checkout. Deleting them is the
  user's call.

## Report

Show the table. If it is long, group the `current` rows into one line per PC with their count, and keep every other row.
Name each PC and checkout that was not checked, and repeat the warnings. A row in the table is not approval to update
anything.

Checkout paths and PC names are private: keep them out of public issues, pull requests and tracker notes.

Tests: `python -I -m unittest discover -s <skill-dir>/scripts -p "test_*.py"`
