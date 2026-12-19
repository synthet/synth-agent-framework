# Herdr: open and watch the tabs

Used on Windows with herdr-app 0.1.21 and hc 0.1.23 in December 2026. Herdr's own manuals are current, so read them before
anything this page doesn't cover: `herdr-app --skill` for the window, `hc --skill` for the terminals, `herdr-app commands` for
every command and its arguments. If the programs aren't on PATH on Windows, look in `%LOCALAPPDATA%\Programs\herdr-app` and
`%LOCALAPPDATA%\Programs\herdr-core`. The scripts look there themselves.

## Open

```bash
python <skill-dir>/scripts/fanout.py herdr plan.json     # checks the plan again, then STARTS the sessions
python <skill-dir>/scripts/fanout.py verify plan.json    # after about 15 seconds
```

- One space per group, one tab per session. A space with the group's name is reused. A session without a group gets its own.
- The tabs open with `focus` false, so the user's current tab stays in front.
- It prints each session's terminal, such as `gallery | t9 | Photo`. There is no layout file to clean up.
- It refuses a tab name that is already there. That tab can hold a session that waits for folder trust, which no session list
  shows. Look at it with `hc read`, and tell the user. Never close a tab to make room.
- It stops at the first error, and the sessions printed before it run. Use a new plan with only the missing ones.

## By hand

For a single extra tab, or a split:

```bash
herdr-app ls                                                            # spaces, tabs, terminals and their ids
herdr-app do tab.new '{"space":"<id>","name":"logs","folder":"C:/src/gallery","focus":false}'
```

- `space.new` and `tab.new` answer with the new `space`, `tab` and `terminal`. A refused command prints an `error` and exits 1.
- In PowerShell, pipe every `herdr-app` call, for example to `Out-String`. It is a window app, so without a pipe
  PowerShell doesn't wait: the exit code is lost, and the output comes late or not at all. Bash needs no pipe.
- win-gui-mcp's `launch_app` can run the same commands, but it returns no ids and reports `Timeout`. Use it only if the user
  asks for it.
- After any unclear result, run `herdr-app ls` before you try again. A second call makes a second tab and session.

## Other PCs

In "Add a machine", the "Over SSH" tab offers the named `Host` entries from this PC's `~/.ssh/config` and the files it
includes. It skips patterns such as `Host *`, shows machines that are already added separately, and doesn't search the
network. So an empty list doesn't mean that a PC is unreachable.

- If `ssh <name> hostname` works without a password, the user can type that name on that tab, under "Or type how ssh
  reaches it", or run `hc machine add <name>`. No SSH config entry is needed.
- `hc machine ls` shows each machine and its `state`. Check it before you retry an add that timed out: it can have connected since.
- Adding a machine can install herdr-core there, so leave it to the user.

## Watch

Use `agent-ops:session-watch`: `watch.py status --herdr` shows which tab each session is in, `read` prints its screen, and `show` brings it
forward. Its `wait` reports the next question.

- Stop watching when any session stops, and report that one.
- `herdr-app ls` can still name `claude-code` on a tab after Claude has ended there. `hc ls` and `hc get` are right.
- Don't answer for the user. `hc send` and `hc keys` type into the session, and `hc send --force` can answer an open dialog.
- Close only tabs you opened and the user no longer needs. Closing a tab or space ends its sessions. Closing the Herdr
  window doesn't.

## Regroup

Only when the user asks for it. There is no command that moves a tab to another space, and changing the labels of a terminal
that has a pane leaves its tab where it is. Take the pane away first, then relabel it. The program keeps running.

1. Save `herdr-app ls` to a file, and note `foreground.pid` from `hc get <t> --json` for every terminal.
2. Decide the project from `foreground.cwd` in `hc get`, not from the tab name or the starting folder: a session can work in
   another project than the one its tab was opened in.
3. Prefer renaming (`space.rename`, `tab.rename`) to moving. This was tested with idle shells only: ask the user before you
   move a terminal with an agent session, and never move one that is working.
4. To move one: `herdr-app do terminal.park '{"terminal":"t7"}'`, wait until `herdr-app ls` no longer lists it, then
   `hc label t7 herdr.space=<space id> herdr.tab=<new id>`, where a new id is `tb` (a space: `sp`) and 32 random hex digits.
   An unknown space id makes a new space, which `space.rename` can name. An emptied space disappears by itself.
5. Run `herdr-app ls` and `hc get <t> --json` again. Every terminal must be listed, with the same `foreground.pid` and with
   `keep` true: `terminal.park` turns `keep` off, and Herdr turns it on again when it shows the terminal.

Try it on a throwaway terminal first when the Herdr version differs from the one named at the top.
