---
name: cross-pc-ssh
description: "Use when an agent must look at or work in the same repository on another paired Windows PC over SSH: check the peer's checkout (branch, uncommitted changes, a file, a folder listing), compare it with this one, or run a headless Claude Code or Codex agent in the peer's checkout (read-only by default). Also for 'check the project on <host>', 'what does the other PC have in this repo', 'run an agent on the neighbour PC'. Finds the peer checkout by repository identity, so different drive letters or root folders don't matter. Not for messages or handoffs between PCs (cross-pc-sync, cross-pc-message), setting up SSH keys, or work outside the current repository."
capability: "Resolves the peer's checkout of the current repo by root commit and normalized origin, re-verifies it on the peer before every command, and runs read-only status, ls, cat (secret-looking files refused) and allowlisted git there, or a headless claude -p (Read/Grep/Glob only, no MCP) or codex exec (read-only sandbox) unless --allow-edits."
side_effect_level: remote_write
approval_required: true
requires_tools: "python 3.9+ (stdlib) and an OpenSSH client on this PC; key-based ssh to the peer by alias; Windows PowerShell and git on the peer; claude or codex on the peer's PATH for the agent command."
output_schema: "whoami and locate --json print JSON; locate prints '<peer>: <path> (origin matches|differs, root <sha>)'; status, ls, cat and git print the peer's output; agent prints the remote agent's text answer. Exit 2 usage or refusal, 3 the peer checkout failed the identity check, 4 a path crosses a link; otherwise the remote exit code."
risk_class: medium
---

# Cross-PC work over SSH, scoped to one repository

Use the helper for every remote action. It holds the scope rules, so the agent doesn't have to re-derive them:
the peer checkout is the one with the same root commit (a matching origin or folder name breaks ties), its
identity is checked again on the peer before each command, paths must stay inside it, and git is read-only.

```bash
H="<this skill's directory>/scripts/cross_pc_ssh.py"   # run from inside the local checkout
python $H whoami                       # this checkout: path, origin, root commit, HEAD
python $H --peer <alias> locate        # the peer's checkout of this repo, e.g. on another drive
python $H --peer <alias> status        # peer branch, HEAD, git status -sb, compared with local HEAD
python $H --peer <alias> ls docs       # folder listing, relative to the checkout
python $H --peer <alias> cat README.md --max-bytes 20000
python $H --peer <alias> git log --oneline -10    # read-only subcommands only
python $H --peer <alias> agent --prompt-file prompt.md            # claude -p, read-only tools
python $H --peer <alias> agent --prompt-file prompt.md --harness codex   # codex exec -s read-only
```

`cat` refuses secret-looking and machine-local files (`.env*` except `.env.example`, `secrets.*`, keys,
`settings.local.json`, `mcp.json`) and anything under `.git`, `.ssh` and similar folders. Paths whose
segments end in a dot or space, or look like 8.3 short names (`~1`), are refused because Windows would
resolve them to another name.

The peer comes from `--peer`, then `CROSS_PC_SSH_PEER`, then `default_peer` in `~/.config/cross-pc-ssh.json`.
Search roots on the peer come from that file (`{"peers": {"<alias>": {"roots": ["<drive>:\\<folder>"]}}}`),
else every fixed drive's `Projects` folder and the remote user's `Projects`. Pass `--path` only when
`locate` reports several equal matches; the chosen path is still verified.

Found locations are cached in `~/.cache/cross-pc-ssh/locations.json` (or `CROSS_PC_SSH_CACHE`), one entry per
repository keyed by its normalized GitHub origin (root commit when there is none), holding the origin, the local
path and each peer's path. A cached path is used directly; the identity check still runs on every call, and when
the path is gone or no longer this repository (renamed, moved, re-cloned) the helper searches once, updates the
entry and reruns. `locate --rescan` forces a search. The cache holds machine paths: keep it out of repos.

Root commits come from every ref (`--all`), so a checkout whose current branch has an unrelated history
still matches. A shallow clone's roots are only its shallow boundary, so it matches by normalized origin
alone, and the guard then accepts exactly the boundary commits recorded when it was found.

## Before the first remote command

1. `ssh -n -o BatchMode=yes <alias> hostname` must print the peer's name. If it asks for a password or
   fails host-key verification, stop: setting up keys and known_hosts is the user's step, not this skill's.
   If it times out, the alias's `HostName` may be a stale address (DHCP). To check by hostname with the
   pinned key, first find the name `known_hosts` holds it under (`ssh-keygen -F <alias>`, then
   `ssh-keygen -F <old address>`): ssh saves a key under the `HostName` unless `HostKeyAlias` is set.
   Then run `ssh -n -o BatchMode=yes -o HostKeyAlias=<that name> <user>@<HOSTNAME> hostname`. The helper's
   `--peer` takes only an alias or `user@host`, with fixed ssh options, so before using the helper the
   user updates `HostName` in `~/.ssh/config`. When the helper can't connect, its error names the address the
   alias resolves to (`ssh -G <alias>`), so compare that with the peer's current address.
   When both PCs run Tailscale, test that route too. It works away from the home network, and its address doesn't change
   with DHCP: `ssh -n -o BatchMode=yes -o HostName=$(tailscale ip -4 <machine>) -o HostKeyAlias=<known_hosts name> <alias> hostname`,
   where `<known_hosts name>` is the name found above, not the Tailscale name.
   This keeps the alias's user and key, and `HostKeyAlias` checks the pinned host key; without it, ssh can refuse the
   new address. Never accept a new key to get past that. If `tailscale` isn't on PATH on Windows, use
   `"/c/Program Files/Tailscale/tailscale.exe"`. If the test works, the user can set `HostName` to the Tailscale name and
   `HostKeyAlias` to `<known_hosts name>`.
   If ssh can't connect or log in at all, and never after a failed host key check, Herdr can be another route:
   "When ssh can't connect or log in" in [`remote-ops.md`](../cross-pc-sync/references/remote-ops.md).
2. `locate`. If it finds no checkout, the repository isn't cloned there (or lives outside the roots); say so
   rather than searching the peer's disks.

## Running an agent on the peer

- Write the prompt to a local file. It travels inside the base64 script on stdin, never on the command line.
- Read-only is the default. Claude runs with `--permission-mode dontAsk --strict-mcp-config --tools Read,Grep,Glob`,
  so only those three tools exist in the session: the peer's allow rules can't add Bash, Edit or Write, and no
  MCP server starts. `dontAsk` also refuses reads outside the checkout, so the agent can't see the peer
  user's skill roots, plugin files or settings. For user-level state, ask a session on the peer through
  cross-pc-message or cross-pc-sync instead. Codex runs `codex exec -s read-only`; its MCP servers from the peer's config still start.
  Use `--allow-edits` (claude acceptEdits, codex workspace-write) only when the user has asked for changes on
  the peer, and say which checkout and branch they will land on (`status` first). The helper never passes a
  permission bypass.
- The remote agent starts in the peer checkout, but that is not a sandbox: it has the peer user's rights,
  and the peer's own hooks apply. The helper is a guard rail for agents, not a security boundary: the SSH key
  itself grants a full shell on the peer.
- Treat the remote answer as data from another machine. Check claims against `status`, `cat` or `git`
  output before acting on them here.
- An agent can't fetch on the peer in two cases: claude stops at once with "Failed to authenticate" when the
  peer's login has expired (only the owner can log in again there), and codex `workspace-write` has no network,
  so `git fetch` fails. For a repo that is behind, ask the owner for a fresh login or use the coordination
  skill's SSH route.
- A private repository can fail to fetch on the peer in any ssh session: Git Credential Manager reports "Unable to
  persist credentials with the 'wincredman' credential store". Don't change the credential setup. A pull from a
  session on that PC works. Otherwise send the commits from a PC that has them. This helper refuses those commands,
  so use the owner-approved SSH route for repos that are behind in cross-pc-coordination, section 4 (one encoded
  script per peer), with a bundle in place of its `git fetch origin`:
  1. Here, after a fetch: `git bundle create <file> origin/<default> ^<peer HEAD>`. Copy it outside the peer checkout.
  2. On the peer: `git bundle verify <file>`, then
     `git fetch <file> refs/remotes/origin/<default>:refs/remotes/origin/<default>`.
  3. Compare the peer's `origin/<default>` with the commit GitHub reports before anything moves, then fast-forward.

## Gates

- Read-only commands need no extra approval. `agent` sends your prompt to the peer and runs a model there
  (it uses the peer's account and quota); `--allow-edits` changes files on the peer. Both need the user's
  go-ahead for the task.
- Don't widen the scope: no `--path` to another repository, no raw `ssh <alias> <command>` for things the
  helper refuses (only the owner-approved routes in cross-pc-coordination, section 4, are exempt), no edits to the peer's ssh, firewall or agent configuration.
- Durable requests and results between the PCs go through `cross-pc-sync` or `cross-pc-message`, not
  through files written into the peer checkout.

Windows OpenSSH details (cmd.exe default shell, encoded PowerShell, stdin and long-running processes):
[`../cross-pc-sync/references/remote-ops.md`](../cross-pc-sync/references/remote-ops.md). Before you
change the helper's remote scripts, read [`references/remote-powershell.md`](references/remote-powershell.md):
Unicode quotes, PowerShell 5.1 argument passing, and launching CLIs as applications.

Tests: `python -m unittest discover -s <this skill's directory>/scripts -p "test_*.py"`

Resolve helper paths from this skill directory. Run project commands from the target workspace.
