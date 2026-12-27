# Remote operations between Windows PCs

Lessons from setting up one PC from another over SSH, SMB and agent-mail. Open this file when a message asks
you to act on the other PC directly rather than through the shared folder.

## PowerShell over SSH

- Windows OpenSSH often starts `cmd.exe` as the default shell, so nested quoting breaks. Send scripts as
  `powershell -NoProfile -EncodedCommand <base64 of UTF-16LE text>`.
- Pipe secrets in on **stdin**, never as arguments: arguments show up in process lists and logs.
- PowerShell progress records come back as `#< CLIXML` noise on stderr. That's not an error; set
  `$ProgressPreference = 'SilentlyContinue'` in the script to drop it.
- `python` over SSH may be the Microsoft Store alias (`...\WindowsApps\python.exe`), which fails with
  "Access is denied" outside an interactive logon. Don't rely on Python on the other PC: do the remote step in
  PowerShell, or pull the files and run Python locally. Don't search the disk for an interpreter; a recursive
  search over SSH runs for minutes. The exception is `cross-pc-update-checkouts`, which needs Python there: the owner names a Python that isn't
  the Store's in its `ssh_python` setting.

## Long-running processes

- Windows OpenSSH kills the session's child processes on disconnect. For a listener or other long-running
  process, register a scheduled task instead of starting it from the SSH session.
- Build the principal with `New-ScheduledTaskPrincipal -UserId ((whoami).Trim()) -LogonType Interactive`.
  `"$env:USERDOMAIN\$env:USERNAME"` fails over SSH with "No mapping between account names and security IDs".
  Tools that register their own task hit the same error (`agent-mail service install`): re-enable the
  existing task over SSH instead, and leave re-registration to a local session.
- A task without a logon trigger doesn't come back after a reboot. Say so in your message, or ask the user
  to add the trigger.
- A program started in a Herdr terminal (`hc run`) can end with that terminal too, even after it printed that it is running.
  If it must keep running, use a scheduled task as above, once the user has agreed to that task. For a one-off start of a program with a window or
  a tray icon, `hc exec --on <peer> explorer.exe <full path of its start script>` opens it on that PC's desktop.
- Then look for the process or its port, after the start command has ended. `explorer.exe` can return exit code 1 for a start that worked, so
  look before you start it a second time.

## When ssh can't connect or log in

If `hc machine ls` shows the peer as connected, `hc exec --on <peer> <program> <arguments>` can run a command there through Herdr. It starts a
program without a shell, so send PowerShell encoded, as above.

- **Only for a connection or login that fails** ("Connection refused", "Connection timed out", "Permission denied (publickey)"), and only for work
  that the user asked for on that PC. The limits and approvals of the skill that sent you here stay the same. Tell the user which route you took.
- **Never after a failed host key check.** The PC at that address may be another one: stop and tell the user.
- **Never after a refusal** by the user, a hook, a permission check or a helper such as `cross_pc_ssh.py`. Another route doesn't change that answer.

## agent-mail pairing

- Swap fingerprints over a channel you already trust (SSH, in person). Never over agent-mail itself.
- Builds differ in what `trust --file` accepts. Older builds reject the newer `origin`/`agent` keys, so pass
  `{name, signing_key, encryption_key}` only, plus `--fingerprint` and `--endpoint http://<ip>:47832` when
  discovery isn't available.
- A receipt means the other side stored the message, not that an agent read it.

## Files and paths

- Git Bash rewrites UNC paths: `\\host\share` arrives as `\host\share`, and writes land on the local disk.
  Use PowerShell for SMB paths, and read the copy back to confirm it went where you meant.
- `robocopy` exit codes 0–7 are success (1 = files copied). Compare file counts and sizes per path afterwards.
  Watch for tracked repo files it overwrote with different line endings.
- `scp` uses the SFTP protocol by default, so the remote path is not parsed by a shell. Quotes inside it are
  taken literally and give "No such file or directory". Pass `host:C:/path with spaces/file` unquoted as one
  argument, and compare SHA-256 on both ends afterwards.
- Copying an app's SQLite database while the app runs: use the SQLite backup API when the other PC has a
  working interpreter. Otherwise copy only when the `-wal` file is 0 bytes and the `.db`, `-wal` and `-shm`
  timestamps are the same before and after the copy, and never copy `-wal`/`-shm` on their own. On the
  receiving PC, `pragma integrity_check` must return `ok`.

## What stays with the user

- Harness hooks may block reading `.env`, `secrets.json` or `~/.ssh/config` even for a presence check, and may
  refuse to generate credentials. Make those steps the user's: a small script they run themselves
  (`! pwsh -File <script>`), which never prints the secret, works well.
- Firewall rules, service installs and anything needing elevation: hand the user one script, scoped to the
  other PC's address, and say what it opens.
