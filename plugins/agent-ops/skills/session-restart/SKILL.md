---
name: session-restart
description: "Use when open Claude Code sessions on this PC have to be restarted or closed in Herdr, each one once it has finished: 'restart the sessions as each one finishes', 'restart my sessions so they get the new plugin', 'relaunch the open tabs after the update', 'reload the MCP servers everywhere', 'close that session when it is done'. Brings each session back in the same tab with the same conversation, and never interrupts a turn, a question or a draft. Not for /reload-plugins or another command that keeps the session running (session-fanout, references/herdr.md), starting new sessions (session-fanout), watching only (session-watch), or moving sessions to another PC (cross-pc:move-sessions)."
capability: "Restarts or closes named Claude Code sessions in Herdr one at a time (restart.py): finds the terminal by process, waits until the turn has ended and stayed ended, types /exit, confirms that the process ended, types Claude's own resume command in the same terminal and checks the session id, process, name and permission mode. Dry run by default. Never kills a process."
side_effect_level: local_write
approval_required: true
requires_tools: "Python 3.9+ (scripts/restart.py), Herdr (hc), and session-watch next to this skill. Keys are pressed only on Windows, where the script can tell that the user is idle."
output_schema: "One row per session: name, restarted, closed, left open or stopped, with the reason, the new process and version, what background work was stopped, and the resume command for every session that isn't running."
risk_class: medium
---

# Restart sessions as each one finishes

A session keeps the MCP servers, plugins and Claude Code version it started with. After an update, only a restart brings in
the new ones. The conversation is saved and comes back; background commands and a half-typed message don't.

## 1. Find out which sessions need it

1. `watch.py status --herdr --json` of `agent-ops:session-watch` lists the sessions with their terminal. A session without one can't be
   restarted here: give the user `/exit` and `claude --resume <id>` for it.
2. Compare each session's start with the update. `startedAt` is in `~/.claude/sessions/<pid>.json`. A session that started
   after the update already has it. So may one where `/reload-plugins` ran since, for a plugin's own MCP server.
3. Read the last screen of each (`watch.py read <id>`). A session that says its work is done or handed over may be one to
   close instead. Ask the user.

If `/reload-plugins` is enough, offer that: it keeps the session and its background work.

## 2. Get a yes that names the sessions

Show which sessions restart, which close and which stay. "Restart the sessions" covers the ones you listed before it, not
others you find later. Ask separately about:

- **background work**: a restart stops it. Name the command. Only after a yes, pass `--stop-task` for it;
- **closing** a session that the user asked to restart, or the reverse.

## 3. Dry run, then do it

```bash
python <skill-dir>/scripts/restart.py --restart export-crop-fix --close old-review            # presses nothing
python <skill-dir>/scripts/restart.py --restart export-crop-fix --close old-review --apply --timeout 7200
python <skill-dir>/scripts/restart.py --restart recap --stop-task "recap=watch_next.py" --apply
```

Use session ids when a name is shared or contains odd characters. Run `--apply` in the background: it returns when the last
session is done. Better for long waits is a Herdr terminal of its own, which goes on when your session ends:

```bash
hc run --bg --no-parent --no-notify --name restart-runner pwsh -NoProfile -NoExit -Command "python '<skill-dir>/scripts/restart.py' --restart <id> --apply"
hc read restart-runner
```

What it waits for, per session:

- Claude Code's own state is `idle` for 30 seconds (`--settle`). `busy` and `waiting` are never finished, and `shell` (a
  background command runs) only with `--stop-task`. Herdr can say `done` while a background command still runs.
- Nobody has used the keyboard or mouse for 10 seconds.

What it leaves alone, unchanged, while the others go on:

- a draft in the input line. A greyed-out suggestion looks the same in `hc read`, so the script presses `/`, which replaces a
  suggestion but is added to a draft, and takes it back;
- background work that no `--stop-task` names: it presses Esc in Claude's exit dialog;
- a terminal that would end with Claude, or whose folder isn't the one the conversation belongs to.

It stops the whole run when a session has ended and doesn't come back as expected, and prints the command that reopens it.
It doesn't repeat options that skip permission checks, or options it doesn't know: the user types that line.

**Never** answer a question that a restarted session shows, press keys yourself to help the script along, or use `hc kill`.

## 4. Your own session

The script refuses the session it runs in, because it would end halfway. Do it last, after your report:

1. Finish everything, and stop your own background commands.
2. Start the script for your own session id (`CLAUDE_CODE_SESSION_ID`) in a Herdr terminal of its own, as above.
3. End your turn. The script waits for that like for any other session.

## 5. Report

```text
export-crop-fix | restarted | Claude Code 2.1.355 -> 2.1.356, same conversation
old-review      | closed    | reopen with: claude --resume <id>
recap           | left open | background work: npm run dev
```

Then say what each restarted session has to do again, such as a watcher that was stopped. Exit codes: 0 all done, 1 stopped,
3 some never finished, 4 some left open. The record with every resume command is in `~/.claude/session-orchestrator`. Close a
`restart-runner` terminal that you started once you have read it.

## Limits

- This PC only, and Claude Code only. A resumed session starts with today's settings: its name, model options and
  permission mode are checked, but an environment variable set for one launch only counts if its shell still has it.
- A very long conversation can ask how to resume. That question is the user's; the script reports it.
- The checks read Claude Code's screen. If a new version changes it, the script stops before a key instead of guessing: try
  it on a session of your own first.
