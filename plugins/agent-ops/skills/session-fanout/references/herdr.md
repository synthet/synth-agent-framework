# Herdr: open and watch the tabs

The window is Synth Mux (`synth-mux`) or Herdr (`herdr-app`), from which it was forked. Both take the same commands and show the
same spaces, so the examples name only `synth-mux`: where only Herdr's window is open, write `herdr-app` instead.

Used on Windows with version 0.1.21 of both and hc 0.1.23 in December 2026. Their own manuals are current, so read them before
anything this page doesn't cover: `synth-mux --skill` for the window, `hc --skill` for the terminals, `synth-mux commands` for
every command and its arguments. If the programs aren't on PATH on Windows, look in the folders `synth-mux`, `herdr-app` and
`herdr-core` of `%LOCALAPPDATA%\Programs`. The scripts look there themselves.

## Open

```bash
python <skill-dir>/scripts/fanout.py herdr plan.json     # checks the plan again, then STARTS the sessions
python <skill-dir>/scripts/fanout.py verify plan.json    # after about 15 seconds
```

- The script talks to the window that is open, and to Synth Mux when both are.
- One space per group, one tab per session. A space with the group's name is reused. A session without a group gets its own.
- It gives each space it made the color of its name (`names.py colors <id>` of `agent-ops:session-names`), also when a later tab failed. The
  other spaces keep theirs. A `note:` means that this failed: the sessions run, so only run that command again.
- The tabs open with `focus` false, so the user's current tab stays in front.
- It prints each session's terminal, such as `gallery-crop-fix | t9 | gallery`. There is no layout file to clean up.
- It refuses a tab name that is already there. That tab can hold a session that waits for folder trust, which no session list
  shows. Look at it with `hc read`, and tell the user. Never close a tab to make room.
- It stops at the first error, and the sessions printed before it run. Use a new plan with only the missing ones.
- Add `"agent": "codex"` to a plan entry to start a Codex CLI session in its named tab. The plan checks for live Herdr agents in that checkout.
- `verify plan.json` checks that the matching tab runs Codex in the checkout and that its process received the prompt. If the launch argument cannot be inspected, use `hc read` to check the first message.

## By hand

For a single extra tab, or a split:

```bash
synth-mux ls                                                            # spaces, tabs, terminals and their ids
synth-mux do tab.new '{"space":"<id>","name":"server-logs","folder":"C:/src/gallery","focus":false}'
```

- `space.new` and `tab.new` answer with the new `space`, `tab` and `terminal`. A refused command prints an `error` and exits 1.
- In PowerShell, pipe every `synth-mux` call, for example to `Out-String`. It is a window app, so without a pipe
  PowerShell doesn't wait: the exit code is lost, and the output comes late or not at all. Bash needs no pipe.
- win-gui-mcp's `launch_app` can run the same commands, but it returns no ids and reports `Timeout`. Use it only if the user
  asks for it.
- After any unclear result, run `synth-mux ls` before you try again. A second call makes a second tab and session.

## Move a tab to another space

Only when the user asks for it. `tab.move` stays inside one space, and a new `herdr.space` label does nothing while the
terminal has a pane. So take the pane away, then set the label. The program keeps running.

```bash
hc get t9                                             # note "pid" and the status; leave a working session alone
synth-mux do terminal.park --terminal t9              # its tab goes; repeat `synth-mux ls` until t9 isn't listed
hc label t9 herdr.space=<space id> herdr.tab=         # it comes back in a new tab of that space
synth-mux do tab.rename --id <new tab id> --name gallery-crop-fix   # the tab name is lost on the way
hc get t9                                             # the same "pid", and "keep": true again
```

- Decide the project from `foreground.cwd` in `hc get`, not from the tab name or the starting folder: a session can work in
  another project than the one its tab was opened in.
- Prefer renaming to moving (`agent-ops:session-names`). That programs survive a move was checked with idle shells only, so
  ask the user before you move a terminal with an agent session.
- Save `synth-mux ls` and every `foreground.pid` before the first move. At the end, every terminal must be listed with the
  same one: `pid` alone is the shell, which stays even when the program in it has ended.
- Move one terminal at a time, and stop at the first that doesn't arrive: it still runs, but without a tab. Set the label
  again, or show it with `terminal.keep`.
- `space.new` also starts a shell in a first tab. Name that tab, use `focus` false, and close it once the moved tabs are there.
- Try it on a terminal of your own first when the Herdr version is newer than the one above.
- Herdr lists the spaces of every connected PC. Change only this PC's, unless the user names another: a session there may
  be sorting its own at the same time.
- Run `synth-mux ls` again right before each change. A space can be renamed or gone since the last look.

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
forward. Its `wait` reports the next question, and `wait --stopped <names>` also a session that finished.

- Stop watching when any session stops, and report that one.
- `synth-mux ls` can still name `claude-code` on a tab after Claude has ended there. `hc ls` and `hc get` are right.
- Don't answer for the user. `hc send` and `hc keys` type into the session, and `hc send --force` can answer an open dialog.
- Close only tabs you opened and the user no longer needs. Closing a tab or space ends its sessions. Closing the Herdr
  window doesn't.

## Codex, Grok and Pi tabs

`agent-ops:session-watch` reads Claude Code's own files only. For other agents in Herdr:

- `hc ls --all` gives each terminal's `status.app` and `status.state`. `error` is often a provider usage limit, so read
  the screen before you call it a fault. `hc read <t>` prints the screen and a little history, not the whole conversation.
- Codex history: `~/.codex/session_index.jsonl` maps each thread id to the name that Herdr shows as the tab title, and
  the conversation is in `~/.codex/sessions/<yyyy>/<mm>/<dd>/*<id>.jsonl`. Grok logs to `~/.grok/logs/unified.jsonl`.
- A tab that the user asks to tidy up: save `hc read <t>` to a private file, note the thread id for `codex resume <id>`,
  and list uncommitted work in its checkout. Then run `hc keep <t> --off`, `hc kill <t>` and `hc rm <t>`. Kept
  terminals are recovered after their program dies, so a kill without `keep --off` can come back. Do one terminal first
  and check that `hc get <t>` shows it `finished` with reason `killed`. Herdr removes the empty tab itself.

## Run a UI command in open sessions

Only when the user asks for it and names the command, such as `/reload-plugins`. A request to rename sessions counts for
`/rename`, under the conditions in `agent-ops:session-names`. Never use this to answer a question or a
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

- The key for a space is `space`: `/ r e n a m e space e x p o r t - f i x`.
- Leave out your own session: it is busy while you work. The user types the command there.
- For a command that ends a session or drops its conversation, such as `/exit` or `/clear`, get a yes that names the sessions.
  To close or restart sessions, use `agent-ops:session-restart`: its script does these checks and brings the conversation back.
