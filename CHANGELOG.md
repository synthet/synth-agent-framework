# Changelog — synthet-code-framework

All notable changes to this framework are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/); versions follow
[Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added

- `session-wrapup` is the counterpart of `session-fanout`: it asks each running Claude Code session on this PC to pause and write a
  work log, closes the finished ones through `session-restart`, closes the Herdr spaces that then hold only idle shells
  (`spaces.py`), and writes one private summary with open work, questions,
  unsaved changes and resume commands. A session without a complete log, or one that waits for the user, stays open
  (scf-fwdgt). agent-ops 0.8.17.
- `session-fanout` and `session-wrapup` save the id of every session in `~/.claude/session-orchestrator/sessions.jsonl`.
  `fanout.py saved` lists them with the command that reopens each one, and a fan-out plan can reopen saved Claude Code and Codex
  conversations with `"resume"`. `fanout.py herdr` also works when the open window is Synth Mux (scf-fwdgt).
- `session-names` names a tab and its session `<project>-<topic>`, for example `gallery-crop-fix`, because lists of sessions
  don't show the space. `names.py list` reports a tab whose first word doesn't fit its repository; a usual short name is
  still accepted (scf-eag8g). agent-ops 0.8.16.
- `session-restart` restarts or closes open Claude Code sessions in Herdr, each one after its turn has ended, so they pick up
  new plugins, MCP servers and Claude Code versions. Its script types `/exit` and Claude's own resume command into the same
  terminal and checks that the same conversation is back in a new process. It is a dry run without `--apply`, keeps drafts,
  leaves questions to the user, stops background work only when it is named, and never kills a process. `session-fanout` and
  `session-watch` point to it (scf-v6u6n). agent-ops 0.8.15.
- `memory-watch` tells an agent when enough RAM and Windows commit memory are free for a heavy job: one reading per tick of a
  loop, or a wait that ends after several free readings in a row. A value it can't read never counts as free, and it never
  ends a program or starts the job by itself (scf-ht10s). agent-ops 0.8.14.
- `cross-pc-update-checkouts` says to pass `--only` for each approved row whenever a row is left out, also when a session's
  answer took it out, because `apply` alone updates every row. It also tells a crash from exit code 1, and says how long
  to wait after an `apply` that was cut off (scf-t1pru). cross-pc 0.9.3.
- `cross-pc-update-checkouts` tells the agent to run `check` and `apply` in the background and wait for them, to ask the
  running sessions before the user decides, and what to do with a stale row, a half-done checkout and the undo commands.
  Its plugin copy named the plan file `sdlc:plan.json`: the sync no longer rewrites a file name such as `/plan.json` into
  a command name (scf-2wutf). cross-pc 0.9.2.
- `session-names` holds one naming rule for Herdr spaces, tabs and agent sessions: a space is the repository's current GitHub
  name, and a tab and its session share one name for the work. Its script lists this PC's names, renames the chosen ones by
  id after saving an undo plan, and reads the result back. `session-fanout`, `session-watch` and `cross-pc-move-sessions` point to
  it (scf-6y1pq). agent-ops 0.8.13, cross-pc 0.9.1.
- `cross-pc-update-checkouts` has an `apply` command. `check --plan-out` saves the safe rows and prints an approval code;
  `apply` needs both and fast-forwards only those rows, on this PC and its peers. A row whose commits, branch, changed files
  or sessions differ from the plan is left alone. Then a fresh check reports each checkout as updated, skipped, failed or
  unchecked. `fast-forward` now names this as the only way to run `apply` on a peer (scf-8kkec). `fast-forward` gives
  a merge or branch switch 30 minutes, not one, so a large update isn't stopped halfway. cross-pc 0.9.0, git 0.5.11.
- `cross-pc-update-checkouts` checks every configured PC and prints one table: each checkout as current, safe to update,
  needing a person with the reason, skipped because an agent session works there, or not checked. It fetches and updates
  nothing else. A PC that can't be reached or a failed fetch is never counted as current (scf-51tlq). cross-pc 0.8.0.
- `cross-pc-move-sessions` moves all open agent sessions from this PC to paired PCs and closes them here. It shows what
  exists only on this PC, parks busy sessions, copies and resumes each Claude Code session, briefs new ones for other
  harnesses, and closes an original only after the moved session has answered (scf-ydkp3). The steps for one session in
  `cross-pc-handoff` now say which folder and file to use, name the lookups on the peer, and compare every copied file
  (scf-nca4d). cross-pc 0.7.0.
- `session-watch` has `wait --stopped [names]`: it returns when a session that was working has finished, asks something or
  has closed, and stayed so for 30 seconds. Plain `wait` is unchanged. The skill also says not to describe the pages of a
  dialog that can't be seen, and `session-fanout` says how to move a running tab to another Herdr space (scf-ncp2s).
  agent-ops 0.8.7.
- `flow-review-sessions` reviews each old agent session on this PC once, decides with evidence whether it was finished,
  and keeps its open items in a local index. A hash of the conversation prevents a second review until the session
  changes. It files only what the user picks. It shares `flow-resume`'s reader, whose output is unchanged (scf-p27e4).
  flow 0.7.0.
- `cross-pc-save-work` has a `restore` command. It verifies a saved set, prints every step, and with `--apply` rebuilds it
  in new branches and worktrees. An existing branch name or path refuses the restore before anything is written, and tracker
  lines are listed, not imported. Saved manifests name this command instead of git commands. `verify` also checks the
  manifest's file names, branch names, commit ids and hashes before git uses them (scf-1ke3e). cross-pc 0.6.0.
- `repo-inventory` reads a peer that doesn't have the skill: an `ssh_python` entry in the config names that peer's
  Python, and the script goes over ssh stdin, so nothing is written there. A link or folder that can't be read is now
  skipped and reported, and no longer stops the snapshot (scf-nk8be). cross-pc 0.5.15.

### Changed

- `fast-forward --gh` counts a branch as merged only when its pull request was merged into the default branch. Before, a pull
  request into another feature branch was enough for a `switch` row. `apply` now reads the evidence with the plan's
  `--timeout`, so a slow ticket rehearsal isn't refused as changed. `cross-pc-update-checkouts` passes that limit on and
  still refuses `--plan-out` with `--gh` (scf-sugts). git 0.5.12, cross-pc 0.9.5.
