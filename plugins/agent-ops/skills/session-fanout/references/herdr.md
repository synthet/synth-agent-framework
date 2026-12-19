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

## Run a UI command in open sessions

Only when the user asks for it and names the command, such as `/reload-plugins`. Never use this to answer a question or a
permission prompt, or to send a task. A message goes through `agent-ops:session-messages`, where a slash command is only text.

Press keys, don't use `hc send`: text that an agent sends can arrive wrapped as `<hc from="...">`. The session then reads the
command as a chat message and starts a turn. Do one session to the end before the others:

1. `watch.py status --herdr --json` gives its terminal and state. Go on only when it is `idle`. For a busy one, run
   `hc wait <t>` first. Leave a waiting one to the user.
2. `hc read <t>`: the input line must be empty. Text in it is the user's draft, so leave that session and report it.
3. Press the keys one by one. Without the prefix, Git Bash turns the `/` into a Windows path:

   ```bash
   MSYS_NO_PATHCONV=1 hc keys t9 / r e l o a d - p l u g i n s
   ```

4. `hc read <t>` again: the input line must hold exactly the command. If it holds anything else, don't press Enter. Say what
   is there.
5. `hc keys <t> enter`, then read the result on the screen and check that the session is `idle` again.

- Leave out your own session: it is busy while you work. The user types the command there.
- For a command that ends a session or drops its conversation, such as `/exit` or `/clear`, get a yes that names the sessions.
