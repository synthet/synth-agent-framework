---
name: cross-pc-update-checkouts
description: "Use when the user wants to know which git checkouts on all their paired PCs can be updated safely: 'which checkouts are safe to update', 'are all my PCs up to date', 'check every checkout on every PC', 'what can I fast-forward on <host>', 'update all my checkouts'. Fetches on this PC and each configured peer over SSH and prints one table: each checkout as current, safe to update, needing a person with the reason, skipped because an agent session works in it, or not checked. It updates nothing. Not for comparing branches, stashes and missing clones between PCs (repo-inventory), updating a checkout on this PC (/fast-forward), one repository on one peer (cross-pc-ssh), or saving unfinished work (cross-pc-save-work)."
capability: "Runs repo_inventory.py's search and fast_forward.py's plan on this PC and, over ssh stdin, on every configured peer, leaves out checkouts with a live agent session, and prints one table with a state and a reason for each checkout. Fetches; never changes a working tree or a local branch."
side_effect_level: remote_write
approval_required: true
requires_tools: "python 3.9+ (stdlib only) and git on every PC; the repo-inventory and fast-forward skills on this PC only; for peers an OpenSSH client and key-based ssh; gh only for --gh."
output_schema: "A Markdown table (PC, checkout, state, reason), counts and warnings per PC, or --json (schema update-checkouts-check). Exit 0 when everything is current, 1 when anything else is listed, 2 on usage or configuration errors."
risk_class: medium
---

# Which checkouts are safe to update

One command checks every configured PC and prints one table. **It applies nothing**: there is no apply command here.

```bash
python -I <skill-dir>/scripts/update_checkouts.py check [--gh] [--json] [--timeout 60] [--pc-timeout 900]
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
  folder isn't recognised. One that runs in a parent folder gives a warning.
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

## Report

Show the table. If it is long, group the `current` rows into one line per PC with their count, and keep every other row.
Name each PC and checkout that was not checked, and repeat the warnings. The table is a snapshot: check again before
acting on it.

To update a safe checkout on this PC, the user types `/fast-forward`. On a peer, its owner does that there. A row here
is not approval to update anything.

Checkout paths and PC names are private: keep them out of public issues, pull requests and tracker notes.

Tests: `python -I -m unittest discover -s <skill-dir>/scripts -p "test_*.py"`
