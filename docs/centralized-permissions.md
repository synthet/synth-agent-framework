---
type: Technical Reference
title: "Centralized Permission Auto-Approval & Harness Governance"
description: "Unified permission auto-approval gate, command classification tiers and cross-harness hook contracts."
resource: centralized-permissions.md
tags: [permissions, hooks, governance]
timestamp: 2026-12-24T00:00:00Z
okf_version: 0.1
---
# Centralized Permission Auto-Approval & Harness Governance

This document specifies the unified permission auto-approval gate, command classification tiers, cross-harness hook contracts, and operational workflows across Claude Code, OpenAI Codex, Cursor Agent/IDE, Google Antigravity, and Grok CLI.

---

## 1. Context & Motivation

A 30-day audit of cross-harness session transcripts and configuration files in `D:\Projects` revealed significant security and operational issues:
- **Codex:** Accumulated 1,111 persisted one-off `prefix_rule`s in `rules/default.rules` (including `git push`, `Remove-Item`, and destructive SQL calls).
- **Cursor CLI:** Defaulted to `approvalMode: "unrestricted"` with sandbox disabled on Windows.
- **Cursor IDE (`state.vscdb`):** 683 `yoloCommandAllowlist` entries, including dangerous tokens like raw `cmd`, `powershell`, and parse noise (`}`, `$_`).
- **Antigravity CLI:** 1,069 allow rules (including wildcards `python:*`, `pwsh -Command:*`, `git:*`), with `trustedWorkspaces` extending to the user's home root `%USERPROFILE%`.
- **Grok CLI:** Global `permission_mode = "always-approve"`.
- **Project Repos:** Accumulated gitignored and committed `.claude/settings.json` allowlists containing `gh pr:*`, `docker exec *`, and scratchpad paths.

The centralized permission architecture replaces disparate, ever-expanding local allowlists with a single, verifiable, audited decision path.

---

## 2. Decision Pipeline Architecture

```
harness hook ──► adapter.normalize ──► gate.decide ────────────────────────────────────────► adapter.encode
 (per harness)    Operation{harness,     1 Hard screen  (policy.screen: deny/ask)              approve  │ fallback
                  tool, command, cwd,    2 Segment classify (T0..T4)                            (native  │ (ask /
                  mode, session,         3 Enrollment  (repo under D:\Projects)                 allow)   │ abstain)
                  dialect}                 T2: the repository's own git settings
                                         4 Tier-1 Jev: per-question Noul >= (0.88/0.80/0.75)
                                         5 Tier-2 Coin-Flip (0.45 <= min < thresh):
                                           synthet-agent-swarm decide (Flash/Mini <= 4.5s)
                                         6 Audit write (SQLite WAL) — failure ⇒ fallback
```

> **Full Cross-Harness Inventory & Live Telemetry Audit:** See [`docs/permissions-full-inventory.md`](permissions-full-inventory.md) for the complete 5-harness configuration reference, 63-project matrix, live `state.db` audit analysis, and October 2026 lightweight model matrix.

### Invariants & Non-Negotiables
1. **Errors and Timeouts Fail Closed:** Any network failure, credential absence, timeout (>8s), or SQLite audit write failure immediately falls back to the native user prompt. Nothing on the error path ever auto-approves.
2. **Deterministic Screen Overrides AI:** If a command matches a T0 deny or T1 human-ask rule, Jev is never called. Jev cannot soften or override a deterministic denial.
3. **Data Protection / Redaction:** Only the redacted command, enrolled repo path, and approved scope are passed to Jev. Secrets (`.env`, `secrets.json`, tokens, private keys) are scrubbed before evaluation.
4. **Audit Immutability:** Every decision (approved, denied, asked, or fallen back) is recorded in `data/state.db` under the `permission_audit` table.

---

## 3. Command Classification Tiers

Compound commands are split on `&&`, `||`, `;`, `|`, and newlines for both bash and PowerShell. The riskiest segment determines the overall tier.

| Tier | Meaning | Native Floor | Jev Called? | Representative Operations |
|---|---|---|---|---|
| **T0** | **Deny** | Native deny rule | No | `git push --force`, `sudo`, `drop table`, `kubectl delete`, `terraform destroy`, `chmod 777`, `mkfs`, `curl` or `wget` piped to a shell, the usual ways to delete a whole drive or home folder (`rm -rf /`, `~/`, `C:/`), `diskpart`, `format`, `reg delete`, `Set-ExecutionPolicy`, `.git/config` mutations, credential folders such as `.ssh`. |
| **T1** | **Human Ask** | Native prompt | No | Other deletes, also `rm -rf build`, `git push`, `gh pr create/merge`, `git reset --hard`, `git clean`, `docker compose down`, dependency installs (`npm/pip/uv install`), remote network requests (`curl` to external hosts), process termination (`Stop-Process`, `taskkill`). |
| **T2** | **Static-Safe** | Broad native allow | No | Plainly written commands [proven to only read](#how-t2-is-proven): `git status/diff/log/show/branch/rev-parse/merge-base/check-ignore`, `rg`, `grep`, `netstat`, `ls`, `cat`, `head`, `tail`, `wc`, `sed -n 1,20p`, `Get-Content`, `Get-ChildItem`, `Test-Path`. |
| **T3** | **Jev-Eligible** | Native prompt | **Yes** (at least 0.88 / 0.80 / 0.75 per question) | Project code execution within workspace: `python <script>`, `pytest`, `npm test`, `dotnet build/test`, `cargo check/test`, `uv run`, local file creation/moving in repo/scratch. |
| **T4** | **Unclassified** | Native prompt | No | Unknown commands or custom binaries, and T2 candidates that can't be proven. Abstains and prompts the user; mined for future classification. |

### How T2 is proven

The T2 patterns in the policy look at how a segment starts, so they only name candidates. `readonly.py` must then read the whole
command. Anything it doesn't read with certainty becomes T4 and goes to the native prompt.

- **Plain commands only:** bare words and whole quoted words with a space between them, joined by `&&`, `||`, `;`, `|` or a line
  break. `2>&1` and `2>/dev/null` (`2>$null` in PowerShell) may stand at the end of a command. `cd 'D:/x' && git show HEAD:a | head -5`
  passes.
- **What asks:** variables, `$(...)`, assignments, loops, `if`, comments, heredocs, redirects into files, glued quotes such as
  `'a'b`, a `*` outside a folder path such as `src/*.py`, nested shells, and every PowerShell expression or script block. Many of
  these are harmless. Asking for them is on purpose, because a reader that understood them was wrong three times.
- **Commands and options:** listed in `readonly.py`, with exact option names. `git diff --output=F`, `git diff --outp=F`, `sort -oF`,
  `rg --pre=X` and `sed 's/a/b/w F'` ask. `sed` passes only as `sed -n 1,20p file`. `awk`, `jq` and `docker logs` always ask.
- **Shell:** Claude Code's tool name says which shell reads the command. Other harnesses don't say it, and Codex calls every shell
  `Bash`. Then the command must be proven for both shells, so most programs other than `git`, `gh` and `rg` ask.
- **Paths:** network shares, `/proc`, `/dev` and PowerShell drives such as `env:` ask, wherever they stand in a word. A path with a
  `*` can't contain `..` or a part such as `.*`, which also stands for `..`.
- **Secrets:** each word is compared with usual names such as `.env`, `id_rsa`, `.netrc` and `*.key`, also behind an option letter
  and with a `*` (`./s*` could be `secrets.json`). Bash commands that only list names, such as `ls` and `find`, are exempt. A secret in
  a file with another name isn't recognized.
- **Repository:** before a git command is approved, `gitrepo.py` reads the settings of every folder that a `cd` or `git -C` in the
  command may lead to. Settings and hooks that can start a program (`core.fsmonitor`, `diff.*.textconv`, `pager.*`, `filter.*`,
  `post-index-change`) or that aren't known send the command to the prompt. So do folder names with quotes or outer spaces, `..`
  behind a junction or symbolic link, and a repository that keeps
  objects elsewhere (`objects/info/alternates`). Some paths that the repository stores are checked too: a network share in its settings,
  `.git` file, `commondir` or worktree list asks, and so does an index that names a file outside. Addresses of remotes are exempt, because
  reading doesn't contact them. Reason in the log: `git-repo:...` or `not-proven:folder...`.
  Git itself writes `core.worktree` into the settings of a submodule, so `git status` and `git diff` ask in a repository with submodules.
- **Accepted limit: a prepared project can make git contact another computer.** Git follows paths in more places than the gate reads,
  such as a `.git` file in a subfolder (`git status`) or file names inside a commit (`git show`). If such a path names a network share,
  Windows may send the user's sign-in data (a password hash) to that computer. Git does the same without the gate. Unpack
  archives from others outside your repositories. A symbolic link or junction that leads to a share isn't recognized either.
- **Git and the model:** Jev never decides about git. `git commit`, `git fetch` and any command that mixes git with a T3 part, such as
  `pytest && git status`, go to the prompt. Git calls inside a script or test run aren't visible to the gate.
- **Settings of your own** (user git config, shell profile, programs on `PATH`) are trusted.

T2 means "changes nothing". It doesn't mean "shows nothing private": a search through a whole folder can print secrets.
A list of files that a program reads itself, as in `sha256sum -c list`, can still point to a secret file or a network share.

To let another command pass, add it to `readonly.py` with a test for its harmful options. A policy pattern alone isn't enough. Don't
teach the reader more shell syntax without adding its pieces to `tests/test_permission_shells.py`, which compares it with real Bash
and PowerShell.

The `native.allow` prefixes are not checked this way. A harness applies them itself, before the hook, so `git diff:*`
there still allows `git diff --output=F`.

### Claude-only rule lists

The `native` lists are shared by every harness and written as plain prefixes. Claude Code can match patterns,
so `native.claude` adjusts the shared lists for Claude alone: `drop` removes shared entries and `add` appends
its own. It can't change `allow` or drop a shared `deny`. An entry that contains `*` is used as written; any other entry is a prefix. A misspelled list or a
`drop` entry that isn't in the shared list is an error.

For example, Claude drops the plain `git push` prompt and asks only for pushes that delete or overwrite a remote
branch. The other harnesses keep the plain prompt. Secret paths use `//**/`, which covers the whole disk in user
settings.

These are text patterns, so they cover the usual spellings, not every one. Known gaps: `-f` hidden in a longer
flag group (`push -uqf`), `curl` data flags grouped with flags other than `s` and `sS`, and commands built at run
time. `git merge`, `gh pr create` and `gh pr merge`, including `--admin`, don't ask. Branch protection on the
server is the real limit.

`apply` still replaces Claude's `allow`, `ask` and `deny` lists. Read the plan diff first, and add any hand-made
rule you want to keep to `native.claude`. MCP tool rules can't be listed there, so `apply` removes them.

### Container & Wrapper Unwrapping
- Wrappers (`cmd /c`, `pwsh -Command`, `bash -c`) are unwrapped up to two levels deep so inner commands inherit their proper tier.
- Container executions (`docker exec <container> <cmd>`) unwrap `<cmd>` without host path restrictions:
  - Inner static-safe inspection (`ls`, `cat`) is elevated from T2 to **T3** (shared state requires Jev approval).
  - Inner test runners (`pytest`, `python scripts/...`) evaluate as **T3**.
  - Unknown or mutating inner tools evaluate as **T1** (prompting human review).

---

## 4. Per-Harness Hook Wire Contracts

| Harness | Intercept Point | Approve Wire Signal | Ask / Fallback Wire Signal |
|---|---|---|---|
| **Claude Code** | `PermissionRequest` (`Bash\|PowerShell`) | `{"decision": {"behavior": "allow"}}` | `{}` (abstain to native auto mode prompt) |
| **Codex** | `PermissionRequest` | `{"decision": {"behavior": "allow"}}` | `{}` (abstain to native reviewer prompt) |
| **Cursor** | `beforeShellExecution` | `{"permission": "allow"}` | `{"permission": "ask"}` |
| **Antigravity** | `PreToolUse` (`run_command\|ask_permission`) | `{"decision": "auto_approve"}` | `{"decision": "force_ask"}` (T1) / `{"decision": "ask"}` |
| **Grok** | `PreToolUse` | *(Cannot approve directly; allow = "not blocked")* | `{"decision": "ask"}` (T1) / defer |

Antigravity notes:

- `"allow"` only hands the call to the normal permission checks, so an approved command would still prompt. `"auto_approve"`
  skips the default prompt and still honors the user's own deny and ask rules.
- `~/.gemini/config/hooks.json` has no top-level `hooks` key. Its top-level keys are hook names, and each holds events:
  `SessionStart`, `PreToolUse`, `PostToolUse`, `PreInvocation`, `PostInvocation` or `Stop`.
- The rendered rules use `command(<prefix>)`. Claude's `:*` suffix is not valid there. On Windows such a rule matches only
  the exact command, so the hook, which splits chained commands, decides commands with arguments. Don't replace it with
  `command(regex:<prefix>.*)`: that would also allow `<prefix>; <anything>`.

---

### Hook commands and the switch for Jev

`installer.hook_command` builds the command line for each harness.

- Python starts with `-I`. Without it, `python -m` imports from the project folder first, so a `json.py` in a project would
  run on every request.
- Claude Code runs hook commands in Git Bash on Windows. Unquoted backslashes disappear there, so the path is quoted and
  uses forward slashes. The earlier unquoted `uv run` command never started the gate: the dialog appeared and nothing was logged.
- Codex needs the level `{"hooks": [...]}` under `PermissionRequest`. A flat entry isn't loaded.
- The hook only runs when Claude Code is about to ask. In auto mode its classifier answers most commands first; those never reach
  the gate and aren't in its log. In `plan`, `dontAsk` and bypass modes the gate leaves the decision to Claude Code.
- The session's folder must be in an enrolled repository, a direct child of the projects folder. Sessions elsewhere, such as in a
  `*.worktrees` folder, keep asking (`unenrolled-cwd`).
- Don't add `"onFailure": "block"` to a `PermissionRequest` hook. A failure would then deny the request instead of asking.

`hook --harness <name> --no-jev` never calls a model. T2 is still approved and T3 goes to the native prompt
(`jev-disabled` in the log). Use it for the first stage on a machine.

---

## 5. Option Routing (Implementation Choices)

When an agent prompts with architectural or implementation choices (e.g., Antigravity `ask_question`, Claude option prompts), the request can be evaluated through Jev Choice:
1. The question and options are sanitized.
2. Jev evaluates the options against project conventions, `AGENTS.md`, and acceptance criteria.
3. If Jev returns a choice with confidence $\ge 0.90$, the option is selected automatically.
4. If confidence is below threshold or options are ambiguous, the prompt falls back to the user.

---

## 6. Management & Operational Commands

The unified CLI `scripts/manage_permissions.py` coordinates all operations:

```bash
# 0. Bootstrap D:\Projects\_agent-infra\jev from git-tracked infra/jev (first-time machine setup)
python -m scripts.manage_permissions bootstrap

# 1. Sync stateless infra/jev code with D:\Projects\_agent-infra\jev (or --check for SHA-256 parity)
python -m scripts.manage_permissions sync-infra --direction to-runtime
python -m scripts.manage_permissions sync-infra --direction from-runtime
python -m scripts.manage_permissions sync-infra --check

# 2. Preview changes across global configs and D:\Projects repos without touching disk
python -m scripts.manage_permissions plan

# 3. Apply reviewed changes with automatic backups and receipt.json
python -m scripts.manage_permissions apply

# 4. Roll back changes byte-identically if needed
python -m scripts.manage_permissions rollback

# 5. View recent audited decisions and latency
python -m scripts.manage_permissions audit --since 7d

# 6. Mine command catalog from transcripts across all harnesses
python -m scripts.manage_permissions catalog --since 30d --out catalog.json

# 7. Test how a specific command classifies (the gate itself also accepts --shell bash|powershell)
python -m scripts.manage_permissions classify -- "docker exec db psql -c 'select 1'"

# 8. Run full verification test suite and infra/jev parity check
python -m scripts.manage_permissions verify
```

---

## 7. Policy Reconfiguration & Remote-Backed Git Hosting (`infra/jev/`)

The canonical Git-tracked source tree for `_agent-infra/jev` lives at:
`D:\Projects\synthet-code-framework\infra\jev\`

And the active runtime installation (holding `.venv/`, `data/state.db`, and `backups/`) lives at:
`D:\Projects\_agent-infra\jev\`

To adjust policy or gate logic:
1. Edit `infra/jev/config/permission-policy.json` (or `D:\Projects\_agent-infra\jev\config\permission-policy.json`).
2. Run `python -m scripts.manage_permissions sync-infra --direction to-runtime` (or `from-runtime`) so both trees match.
3. Run `python -m scripts.manage_permissions plan` to review rendered diffs across all harnesses.
4. Run `python -m scripts.manage_permissions verify` to verify all unit tests and SHA-256 parity.
5. Run `python -m scripts.manage_permissions apply` to deploy updates.

---

## 8. Architecture & Location Rationale (`_agent-infra`)

`D:\Projects\_agent-infra\jev` is placed outside both `synthet-code-framework` and `jev-mcp` by architectural design:

1. **Separation of Concerns & Lifecycles:**
   - **`synthet-code-framework`** is a portable, clean repository template and specification monorepo for project scaffolding, agent rules, and workflow playbooks. It is designed to be committed, reviewed, and synced across repositories without machine-specific state.
   - **`jev-mcp`** is a dedicated Model Context Protocol tool server library providing semantic judgment primitives (`jev_choice`, `jev_score`, `jev_noul`, `jev_box`). It is an API tool provider, not a security or access enforcement engine.
   - **`_agent-infra\jev`** is the machine's central agent governance control plane, managing command classification, deterministic screening, audit logging, and cross-harness hook adapters across all projects.

2. **State & Backup Isolation:**
   - `_agent-infra\jev` stores mutable, machine-local operational data:
     - `data/state.db`: SQLite WAL database auditing every command decision, approval, latency, and session ID across all harnesses on the machine.
     - `backups/<timestamp>/`: Byte-for-byte snapshots of user settings (`~/.claude/settings.json`, `~/.codex/config.toml`, Cursor `state.vscdb`, etc.) generated before every apply.
   - Housing this state in a clean framework or library repo would risk committing private session logs, sensitive commands, or host snapshots into Git.

3. **Tamper Resistance & Authority Boundary:**
   - The permission gate intercepts and governs operations executed inside `synthet-code-framework` and `jev-mcp`.
   - If the gate code and policies resided inside `synthet-code-framework`, an agent modifying the framework could inadvertently mutate, bypass, or break the active security gate that monitors its own session.
   - Keeping the authority plane in `_agent-infra` preserves a strict boundary between the governor and the governed.

4. **Underscore Prefix (`_agent-infra`):**
   - The leading underscore visually and programmatically excludes the folder from project discovery tools, worktree enumerators, Graphify indexers, and backlog claims in `D:\Projects`.

---

## 9. Windows Hook Execution & Timeout Rules

On Windows workstations, cross-harness lifecycle and permission hooks have specific execution constraints:

1. **Process Startup Overhead:**
   - Spawning `pwsh -NoProfile` on Windows requires 1.5–2.5s for .NET CLR initialization.
   - Invoking Python afterwards adds 0.5–1.0s. Under disk I/O or background CPU load (e.g. running test suites), total execution time reaches 2.5–3.5s.
   - **Rule:** Hook timeouts in harness configurations (`~/.claude/settings.json`, etc.) must be set to at least **12–15 seconds** (e.g., `UserPromptSubmit: 15s`, `PreToolUse: 15s`). A 3s or 5s timeout will intermittently fail and discard hook output under normal development workloads.

2. **GUI Environment PATH Boundaries:**
   - GUI desktop applications (Cursor IDE, Antigravity) do not run shell profile scripts (such as PowerShell `$PROFILE`) on startup. Consequently, binaries located in WinGet or Cargo paths (such as `uv.exe`) may not be on their `PATH`.
   - **Rule:** Hook definitions for GUI harnesses must invoke Python directly via the resolved virtual environment path (`D:\Projects\_agent-infra\jev\.venv\Scripts\python.exe`) rather than relying on bare `uv run`. Claude Code needs the same direct path, quoted and with forward slashes, because it runs hooks in Git Bash. The Cursor and Codex entries still use `uv run`; where `uv` isn't on their `PATH`, change them to the direct path.
