# Herdr: open and watch the tabs

Used on Windows with herdr-app 0.1.21 in December 2026. Herdr's own manuals are current, so read them first:
`herdr-app --skill` for the window, `hc --skill` for the terminals. If the commands aren't on PATH on Windows, look in
`%LOCALAPPDATA%\Programs\herdr-app` and `%LOCALAPPDATA%\Programs\herdr-core`.

## Open

One space per group, one tab per session. Run `herdr-app ls` first: a space with the group's name may already exist.

```powershell
herdr-app do space.new '{"name":"Photo","tab":"gallery","folder":"C:/src/gallery","focus":false,"argv":["pwsh","-NoExit","-Command","claude -n gallery (Get-Content -Raw -Encoding utf8 -LiteralPath ''C:/src/notes/.local/gallery.md'')"]}' | Out-String
```

- The first tab of a group comes from `space.new`. Add the others with `tab.new`, which takes `"name"` for the tab and
  `"space"` for the space id that `space.new` or `ls` printed.
- The doubled quotes around the prompt path are PowerShell quoting. In a POSIX shell, build the JSON with a script instead.
- `"focus": false` keeps the user's current tab in front. Without it, the new tab takes over while they may be typing.
- Start one session, see it in `fanout.py status`, then start the rest. A quoting mistake then costs one tab, not six.
- In PowerShell, pipe every `herdr-app` call, for example to `Out-String`. It is a window app, so without a pipe
  PowerShell doesn't wait: you get no output and no exit code, even when the command failed. Bash needs no pipe.
- The answer is JSON: the new ids (*manual*, not seen here), or an `error` with exit code 1. If the user asks for
  win-gui-mcp, its `launch_app` can run the same command, but it returns no ids and reports `Timeout`, because the command
  opens no window of its own. The first run here used that route.
- After any unclear result, run `herdr-app ls` before you try again. A second call makes a second tab and session.

Then run `fanout.py verify plan.json`. There is no layout file to clean up.

## Watch

`herdr-app ls` shows each tab's terminal, such as `t4`, and its status. `hc read t4` prints what is on its screen, so you
can report the question a session asked. Both only read.

- Stop watching when any session stops, and report that one.
- Don't answer for the user. `hc send` and `hc keys` type into the session, and `hc send --force` can answer an open dialog.
- Closing a tab or space ends its sessions. Closing the Herdr window doesn't.
