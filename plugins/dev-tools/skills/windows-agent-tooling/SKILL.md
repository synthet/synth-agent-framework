---
name: windows-agent-tooling
description: Use for native Windows agent workflows involving PowerShell, winget, Cursor IDE, Docker Desktop, path conventions, and decisions about when WSL is optional. Apply when the environment or user request is Windows-specific.
capability: "windows-agent-tooling agent asset workflow"
side_effect_level: local_write
approval_required: false
requires_tools: "See asset body for tool requirements."
output_schema: "Markdown report or documented command output."
risk_class: medium
---

# Windows agent tooling

## Purpose

Effective agent work on Windows host without unnecessary WSL hops.

## When to Use

- User workspace is native Windows
- Simple search, edit, gh, uv, pnpm tasks
- Docker Desktop on Windows

## Required Tools

PowerShell, `git`, `rg`, `fd`, `gh`, optional Docker Desktop.

## Install

Install blocks are shared — See [install-blocks.md](../cli-tools-overview/references/install-blocks.md).

### Windows PowerShell

Use winget blocks from the reference when provisioning a new machine.

### WSL2 Ubuntu

Use apt/curl blocks from the reference; symlink `fdfind` → `fd` if needed.

### macOS

Use Homebrew blocks from the reference.


## Common Commands

```powershell
git status --short
rg "pattern" . --glob '!node_modules' -n --max-count 30
fd -e md .
Get-Content .\README.md -TotalCount 80
gh pr list --limit 10
```

## Host / WSL split

```text
Windows host:
  Cursor / VS Code / Claude Desktop / Docker Desktop / local LLM apps
  Simple rg/fd, GitHub CLI, uv/pnpm on native paths

WSL2 Ubuntu:
  repositories (optional), ast-grep, MCP stdio servers, CI-like tests
```

When native Windows is enough: simple search, editing, GitHub CLI, Python with `uv`, Node with `pnpm`.

When WSL2 is better: Bash-heavy repos, Docker Compose Linux paths, MCP Unix servers, monorepo CI parity.

Full diagram: [windows-wsl-split.md](../cli-tools-overview/references/windows-wsl-split.md).

## Agent-Safe Patterns

- Avoid mixing `D:\` and `/mnt/d/` in one workflow.
- In Git Bash, prefix `MSYS_NO_PATHCONV=1` when a non-Windows tool takes a Unix-style path that starts with `/`, since MSYS rewrites it into a Windows path (but see the next bullets: Git's own `-C` then needs `D:/...`). For example, `docker exec`/`docker run` with container paths (`-w /app`, `/data/...`) fails with "Cwd must be an absolute path".
  A container path passed as a plain argument fails silently instead: in `docker exec <container> rm -rf /tmp/x`, `/tmp/x`
  becomes a host temp path, so the command exits 0 and changes nothing in the container. Prefix every container-path
  argument, and check a delete or write inside a container with a follow-up `ls` there.
- Use the same prefix for `git show <ref>:<path>`. MSYS can rewrite the argument into something like `origin\main;.agent\...`, and a pipeline can hide the failure behind a plausible result such as a `0` count. With the prefix set,
  write paths in that command as `D:/...`: MSYS no longer translates `/d/...`, so `git -C /d/...` fails.
- MSYS rewrites any argument that starts with `/`, including free text: ticket titles, acceptance criteria, commit
  messages (`/ws` became `C:/Program Files/Git/ws` in a stored ticket). Pass such text through a file
  (`--body-file`, `-F`), prefix `MSYS_NO_PATHCONV=1`, or don't start the argument with `/`.
- From Git Bash, `powershell -NoProfile -Command "... $_ ..."` lets bash expand `$_` and other `$vars` inside the double quotes before PowerShell parses them, which causes parser errors. Use the harness PowerShell tool, single-quote the command (`-Command '...'`), or put it in a `.ps1` file and run it with `-File`.
- **PowerShell 5.1 UTF-8 BOM on config edits:** Whenever generating a PowerShell snippet for a user to edit JSON, TOML, or YAML configs (where Windows' default terminal may be Windows PowerShell 5.1 rather than `pwsh` 7), back up the file first and write via `[IO.File]::WriteAllText($p, $text, [Text.UTF8Encoding]::new($false))` instead of `Set-Content -Encoding utf8` (which writes a UTF-8 BOM that breaks strict JSON loaders); verify by re-parsing with `ConvertFrom-Json`.
- PowerShell splits native output into an array of lines. `... | Set-Content -NoNewline` joins them with no
  separator, and `$b = gh ... --jq .body` then `-join` or `"$b"`
  loses the line breaks. When the bytes matter (a file you hash, a PR body), redirect in cmd
  (`cmd /c "tool > out.txt"`) or write the text to a file and pass it with `--body-file`; check the line
  count afterwards.
- See [bounded-output-patterns.md](../cli-tools-overview/references/bounded-output-patterns.md).

## Commands Requiring Confirmation

See [commands-requiring-confirmation.md](../cli-tools-overview/references/commands-requiring-confirmation.md).

## Troubleshooting

- CLI upgrade still launches an old version, a launcher is blocked, or login differs between
  terminals: follow [CLI resolution and host context](references/cli-resolution.md). Inspect
  shell overrides and installation ownership before reinstalling or proposing policy changes.
- Docker not running: start Docker Desktop before compose commands.
- **An SSH key is ignored and the server asks for a password:** check `%ProgramData%\ssh\sshd_config` for `Match Group administrators`,
  which is there by default. For an administrator account, Windows OpenSSH then reads only
  `%ProgramData%\ssh\administrators_authorized_keys`, so a key that an app or guide added to `~/.ssh/authorized_keys` does
  nothing. A key there gives administrator access, so add one only when the owner asked for that key on that PC. From an
  elevated shell, back the file up, then append the public key on its own line. Don't replace the file: that can lose its
  restricted permissions, which OpenSSH requires, and other keys. Proof is a login with that key, not the file's contents.
- Garbled output from native tools (`schtasks`, `taskkill`, `netsh`) on a non-English Windows console is the OEM code
  page, such as 866 on a Russian system. Run `chcp.com 65001` in the same shell first, then re-run the command. In
  PowerShell, also set `[Console]::OutputEncoding = [Text.Encoding]::UTF8`, which it uses to decode captured output.
- Windows PowerShell 5.1 started from a PowerShell 7 session (or an SSH shell that inherited one) keeps
  PS7's `PSModulePath`, so built-in cmdlets such as `Get-FileHash`, `Select-String` and
  `Get-ExecutionPolicy` fail with "the module could not be loaded". At the top of a 5.1 script, reset it:
  `$env:PSModulePath = "$HOME\Documents\WindowsPowerShell\Modules;$env:ProgramFiles\WindowsPowerShell\Modules;$env:SystemRoot\system32\WindowsPowerShell\v1.0\Modules"`,
  or call the .NET API directly (`[IO.File]::ReadAllText`, `[Security.Cryptography.SHA256]`).
- Git Bash's `/tmp` is not the folder that Windows Python or other native programs see as `/tmp`, so a file written to
  `/tmp/x` in bash shows up as `FileNotFoundError` in `python`. Pipe the data (`cmd | python -c ...`) or use a
  Windows path such as `$LOCALAPPDATA/Temp`.
- Grok updates itself while it runs. A Grok tab opened before the update then never confirms new prompts: the screen
  waits on "Waiting for the agent to accept the prompt" and `~/.grok/logs/unified.jsonl` shows `prompt.ack_timeout`
  from the old version. Restart those tabs; `grok --version` shows the new one.
- `node -e` with a regex, backslashes or nested quotes: PowerShell and Git Bash both mangle the escapes, and Node reports `Unterminated regexp literal` or `Invalid hexadecimal escape sequence`. Write the script to a `.js` or `.mjs` file and run `node` on that file.
- Python in terminal sandboxes: Microsoft Store Python execution aliases (`WindowsApps\python.exe`) fail under process isolation with `ResourceUnavailable`. For sandboxed inspection/scripting, use native PowerShell cmdlets (`Select-String`, `ConvertFrom-Json`, `Get-Content`); invoke `python.exe` with sandbox bypass approval or use standalone Python/uv executables.
- **Antigravity CLI desktop isolation (`WinSta0\exebox-*`):** `run_command` executes on an isolated `WinSta0\exebox-*` desktop even with sandbox bypass; TCP loopback and Docker work, but spawned UIA bridges (`WinGuiMcp.exe`, `LightroomMcp.dll`) return `windows: []` because they cannot enumerate `WinSta0\Default`. Register Windows GUI MCP servers in `~/.gemini/config/mcp_config.json` and reload the harness so they run on the interactive desktop, then verify with `list_windows` or the host MCP's status tool.

## Windows Notes

- Primary environment for this skill.
- Optional fff-mcp at `%LOCALAPPDATA%\fff-mcp\bin\fff-mcp.exe`.

## WSL2 Notes

- Escalate to [wsl2-agent-tooling](../wsl2-agent-tooling/SKILL.md) when tools fail on native Windows.
- See [windows-wsl-split.md](../cli-tools-overview/references/windows-wsl-split.md).

## Verification Checklist

- [ ] Core tools available in PowerShell
- [ ] Chosen Windows vs WSL for this task
- [ ] CLI resolution fixes verified with the bare command in fresh sessions of the affected shells
