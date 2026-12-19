# agent-flow backlog provider

[agent-flow](https://github.com/synthet/synthet-agent-flow) is a tracker built for agents. It provides:
- a dependency-aware ready queue
- **atomic, leased claims**, so parallel agents never take the same item
- acceptance criteria that need evidence
- review gates
- a hash-chained audit log
- a web Kanban dashboard
- an MCP server (`flow_*`) and Claude Code hooks/skills

Use it whenever more than one agent works the backlog, or when you want PR state and the board kept in sync automatically.

## Setup

```bash
npm i -g github:synthet/synthet-agent-flow   # or: clone, npm i, npm link
agent-flow init --dod "<your test command>"
agent-flow install --harness claude          # MCP + hooks + CLAUDE.md block (or install the Claude Code plugin)
agent-flow import-backlog .agent/backlog/items.md   # optional: migrate the Local Markdown backlog
```

State lives in `.agent-flow/`:
- `flow.db` is local and shared by every git worktree.
- `tickets.jsonl` is the committed snapshot.
- `config.json` holds WIP limits, DoD commands, and the GitHub, mailbox and swarm settings.

## Status mapping

agent-flow statuses are exactly the logical states in [README](../README.md):

| Logical state | agent-flow status | How it is entered |
|---|---|---|
| Backlog | `backlog` | `agent-flow create` (no `--ready`) |
| Ready | `ready` | `--ready` or `agent-flow promote`; claimable only when every dependency is done |
| Claimed | `claimed` | `agent-flow claim` (atomic, leased) |
| In Progress | `in_progress` | automatic on the first commit (PostToolUse hook), or `agent-flow start` |
| Blocked | `blocked` | `agent-flow block --reason --until` |
| Review | `review` | `agent-flow submit` (needs a handoff note and a green DoD) |
| Done | `done` | `agent-flow approve` (a reviewer, not the owner), or the PR is merged (`agent-flow github reconcile`) |

## Five-step contract

1. **Pick.** `agent-flow ready [--label agent-ok]`. An empty queue means stop and ask; don't invent work.
2. **Claim.** `agent-flow claim <id>` or `agent-flow claim --next`. This records the owner and a lease.
   - `CLAIM_CONFLICT` means another agent won; pick again.
3. **Start.** The first commit moves the item to `in_progress` (the hook does this). Otherwise run `agent-flow start <id>`.
4. **Block.** `agent-flow block <id> --reason "<why>" --until "<unblock condition>"`.
5. **Reference.** The PR body contains `Refs <id>`, plus `Closes #<n>` when the ticket is mirrored with `agent-flow github push`.
   Then: `agent-flow note <id> --handoff "…"` → `agent-flow submit <id>` → a reviewer runs `agent-flow approve` or `reject`.

`/task-claim <id> --provider agent-flow` corresponds to step 2.

## SDD hand-off

Import `/tasks` output (a `T-n` table with dependencies and `AC-n` coverage) as an epic with tickets:

```bash
agent-flow import-tasks specs/<feature>/tasks.md --spec specs/<feature>/spec.md --dry-run
agent-flow import-tasks specs/<feature>/tasks.md --spec specs/<feature>/spec.md
```

Spec Kit `tasks.md` and OpenSpec `openspec/changes/<name>/` folders are detected automatically.
From then on the tracker owns status. The checkboxes in `tasks.md` become a derived view.

## Publishing the snapshot from a public repository

Tickets pick up machine names, private repository names and local paths. agent-flow can't edit notes, evidence, actor
ids or branch names, so clean the exported copy, not the database. Do this for every snapshot commit:

```bash
agent-flow export                                    # in a worktree, add --out <worktree>/.agent-flow/tickets.jsonl
python scripts/scrub_tracker_snapshot.py             # replaces each private name with neutral wording
python scripts/scrub_tracker_snapshot.py --check     # exits 1 if one is left
agent-flow check-snapshot
```

**Change only the rows that moved.** Import origin's tickets first. Then build the file you commit from origin's version, not
from the export: replace a row only when your tracker has a higher `version`, add the tickets that origin lacks, and keep every
other line as it is. Rows with the same version can still differ, because the published one has neutral wording, and a full
export puts the private names back. `git diff --stat` must show only the rows you meant to change.

The names are read from `~/.config/private-names.json` (or `$TRACKER_PRIVATE_NAMES`, or `--names <file>`), a JSON object
such as `{"my-laptop": "the main PC", "my-server": "peer A", "C:/work/": "<local>/"}`. Keep that file out of every
repository. The check fails without it, so CI can't run it.

**No name list on this PC?** Don't make one up to get past the check. Search the rows you change for machine and user names,
local paths, addresses, email and the names of private repositories (`gh repo list <owner> --visibility private`), and read
every word that is new to the repository. Leave out a finished ticket that names a private machine. Then ask the user before
you push, and say in the pull request that the check did not run and what replaced it.

Give paths a label, never an empty one. Two tickets must not end up with the same `external_key`, or the snapshot can't
be imported. The script refuses to write such a file, and `--check` fails on one.

The next tracker change exports the original names again: never commit a raw export.

## Provider-specific notes

- **IDs** look like `af-k3x9q` (hash-style, so they merge cleanly). The prefix is configurable.
- **Labels:**
  - `agent-ok` marks tickets the autonomous loop may take.
  - `skill:<x>` routes a ticket to agents that advertise skill `<x>`.
  - `needs-human` is added automatically after repeated rejections.
- **WIP:** `wip.perAgent` (default 1) and `wip.columns.in_progress` (default 4), both in config.
- **Dashboard:** `agent-flow serve` → http://127.0.0.1:8790.
