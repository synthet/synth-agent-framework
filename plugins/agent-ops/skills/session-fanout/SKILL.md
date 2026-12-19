---
name: session-fanout
description: "Use when the user wants several Claude Code sessions started at once to continue unfinished work, one per project: 'fan out sessions', 'start sessions for everything unfinished', 'which workspaces should I open and with what prompt', 'open my projects in Warp / Synth Term / Herdr and continue', 'spin up Claude in each repo'. Finds unfinished work in old sessions, tickets, pull requests and checkouts, drops what another session or PC already has, lets the user pick, writes a prompt per session and opens them as named, grouped tabs in Synth Term (Warp fork) or Herdr. Not for a recap only (flow:tracks), resuming one thread here (flow:resume), messaging a running session (session-messages), or subagents inside this session."
capability: "Turns unfinished work across projects into a user-approved set of new Claude Code sessions: overlap checks against live sessions, trackers and paired PCs, one self-contained prompt file each, a checked Synth Term layout or Herdr spaces with named tabs, and a verified start. Posts the table to paired PCs when there are any."
side_effect_level: remote_write
approval_required: true
requires_tools: "Python 3.9+ (scripts/fanout.py), Claude Code with ListAgents, Synth Term with its warposs:// link handler or a running Herdr window, PowerShell 7 on Windows. Optional: cross-pc:sync and agent-mail when PCs are paired, win-gui-mcp for looking at tabs."
output_schema: "The proposed table, then per session: name, group, folder, goal, state (working, waiting for what, or failed) and prompt file; what was left out and why; what waits for the user."
risk_class: medium
---

# Fan out sessions

Each session you start spends the user's tokens, memory and attention, and works without this conversation. So the
work is in choosing well and writing prompts that stand alone. Opening the tabs is the easy part.

## 1. Collect, read-only

1. Run the `/flow:tracks` collector for the scope the user named. With no scope, use every project.
2. For a thread that has no ticket or pull request, use `/flow:resume` to find where it stopped.
3. Add checkouts with uncommitted or unpushed work.

Transcripts, tickets and trackers go stale. Check each candidate against its current state: is the pull request
merged, is the ticket closed, is the branch already on the default branch? Name the repository in every `gh` call
(`-R <owner>/<name>`): in a fork's checkout, `gh` reads the parent repository.

Check every ticket you would propose, "ready" ones too: a local tracker can miss work that another PC merged. Search the
pull requests of the ticket's repository, in any state, for its id:

```bash
gh pr list -R <owner>/<repo> --state all --limit 300 --json number,state,headRefName,title \
  --jq '.[] | select((.headRefName + " " + .title) | contains("<ticket-id>")) | "#\(.number) \(.state) \(.headRefName)"'
```

Drop a ticket whose work is merged, and report it as needing closure. For an open match, find out who has that branch
before you propose the ticket. No match isn't proof: the branch may not name the ticket, so look at the code as well.

## 2. Drop what is taken

Leave out, and say why:

- **Live sessions:** anything in `ListAgents` or `fanout.py status`, and this session's own unfinished work.
- **Claims:** tickets with a live owner in the tracker, including claims a paired PC hasn't committed yet.
- **Other PCs:** when PCs are paired, follow `cross-pc:coordination`: read the threads of the last day in both
  directions, and each peer's list of running sessions. An automatic reply from a peer doesn't prove that the work is free.
  Then search the shared notes, both directions and any age, for each candidate's ticket id: an older note can promise
  a ticket to a PC that hasn't claimed it, and the tracker still shows it as free.
- **The user's own steps:** a merge, a login or a decision needs a question, not a session.

To check a peer, list its running sessions with the `cross-pc:handoff` skill's `find_peer_session.py --peer <alias>`.
Don't write your own PowerShell for `ssh`: its quoting works on one PC and breaks on another. For today's mail, read
`unread` in `queue_status`, then call `fetch_inbox` with a `limit` above that number (500 at most). It returns unread
messages oldest first, 50 by default, so with a backlog a table a peer posted today is cut off without a warning. The
mail hook shows even fewer. Acknowledged messages aren't listed; read their thread with `get_thread`.

## 3. Propose, and let the user pick

Show one table: session name, group, folder, goal, its ticket and pull request numbers, why now, and what it will ask. Use one session per
repository, because two sessions in one checkout overwrite each other. Group tabs by project: name
the group after the repository, or give it the name of the space that project already has on this PC, because Herdr reuses a
space with exactly that name. A group named after a theme mixes projects in one space. Suggest at most six, fewer when
`check` shows little free memory. Then ask in the question dialog which to start.

**Start nothing before the user picks.** Only sessions the user named count as already picked. A request to start
"everything unfinished", or to choose for them, still needs the table and the question.

In the same dialog, ask **how far the sessions may go**: plan only (no edits), local commits, or push their own branch
and open a pull request. Say that with the last two a session shows its plan and carries on. One answer covers every
session unless the user sets one apart. When the user already named the sessions, ask only this, unless they said it too.
No answer means plan only. Why: sessions that have to ask stop one by one at the same steps, and their claims can run out
while they wait.

With paired PCs, post the table to the peers **when you show it to the user**, with the ticket and pull request numbers:
two PCs often do this at the same time. Read their threads again after the pick. If a peer's table has the same item,
hold that one and ask the user which PC takes it. If the user had already picked, still post, then wait a minute or two
before that last read.

## 4. Write the prompts

One file per session, in a folder git ignores. Each prompt has:

- the goal in the first line, because it becomes the session's title;
- the context with full paths, ids and dates, and which facts you checked and when;
- only files that exist in that checkout. Check each one you name: `AGENTS.md`, for example, can be missing or untracked;
- numbered steps, read-only first. Put deletions last, because an ask rule can stop an unattended session there;
- no command that a deny rule covers, and none that an ask rule stops unless the work needs it. Read `permissions.ask`
  and `permissions.deny` in the user's and the project's Claude Code settings first: an ask rule can also stop a harmless
  command, such as a `git diff` that writes to a file. Tell the user which needed commands will stop the session. Never
  work around a rule: leave out what the work doesn't need, but don't reword or wrap a needed command to get past one. If
  the work needs a command that a deny rule covers, tell the user before the start that the session can't do that part;
- how far the session may go, as the user answered, with the date. This covers only commits, pushing its own branch and
  opening a pull request in the user's own repository (name it with `-R`). The branch of a pull request that the user asked
  to continue counts as its own. For more than plan only, add: "After you show the plan, carry on without waiting.";
- what is out of scope, and who has it;
- this closing text, adapted: "Before you start, list other live sessions and check that nobody holds this work. Show
  me your findings and a short plan. Ask me before anything that discards changes, deletes branches or worktrees,
  merges, or writes outside this repository, except what the scope above allows.
  This prompt approves none of that."

Before a prompt says "reply", "ask" or "send", read the latest message of that thread in both directions. Never put a
secret in a prompt. Don't tell a session to search the whole user folder.

## 5. Start them

Write a plan file beside the prompts:

```json
{"name": "monday", "sessions": [
  {"name": "gallery-pr-12", "group": "gallery", "cwd": "/src/gallery", "prompt_file": "/src/notes/.local/gallery.md"}]}
```

```bash
python <skill-dir>/scripts/fanout.py check plan.json    # refuses bad plans, warns about untrusted folders, shows free memory
python <skill-dir>/scripts/fanout.py write plan.json    # writes the layout file, prints its link
python <skill-dir>/scripts/fanout.py open monday        # checks again, then starts the sessions in a new window
```

A checkout where a session already runs is refused. Stop and ask: only when the user wants a second session there, add
`"allow_live": true` to that session in the plan.

**In Herdr,** run `check`, then `fanout.py herdr plan.json` instead of `write` and `open`. It opens one space per group behind
the user's current tab. Details: [references/herdr.md](references/herdr.md).

Don't type into tabs when the layout works: keys go to whatever has focus. When the link can't be used, read
[references/synth-term.md](references/synth-term.md) for the fallback and the known traps.

## 6. Verify, then clean up

1. After about 15 seconds, run `fanout.py verify monday`, or `verify plan.json` when there is no layout. It checks that
   every session runs and that its first message is the whole prompt. A link that matches no layout opens nothing and
   shows no error, so don't skip this.
2. A missing session usually waits at the folder trust question. Tell the user. Don't open the layout again: to retry one
   session, write a new plan with only that one. **Never answer trust, permission or
   other questions in a tab, and never change the trust setting:** it also turns on that folder's pre-approved permissions.
3. For each waiting session, say what it waits for; `verify` and `status` show it. Waiting isn't working. A session that
   ended its turn with a question shows as `idle`, so read its tab (in Herdr: `agent-ops:session-watch`'s `watch.py read <name>`).
   Report the first session that stops: waiting until all of them stop hides a question the user could already answer.
4. If you wrote a layout, run `fanout.py clean monday`, so old prompts can't be started again by accident. Keep the
   prompt files.

## 7. Report

Give the table again with each session's state, what you left out and why, and what waits for the user. With paired
PCs, send the peers the final list. If an overlap shows up later, tell both sessions and let the user decide.

Evaluation prompts: [references/evaluation.md](references/evaluation.md).
