# Skill inventory — ${PROJECT_NAME}

**Last reviewed:** 2026-12-27. Companion to [SKILL_CHANGE_AST10_REVIEW.md](SKILL_CHANGE_AST10_REVIEW.md)
and [SKILL_COMPILATION.md](SKILL_COMPILATION.md).
Update this file (new row or **Last reviewed** date) in the same PR as any skill change.

Risk tiers: **L1** = advisory/read-mostly (writes limited to docs/reports); **L2** = can run
commands or edit code/config as part of its procedure.

## Skills (`.claude/skills/`)

### SDLC and governance

| Skill | Purpose | Risk | Last reviewed |
|-------|---------|------|---------------|
| agent-memory | Log sessions, dream consolidation, promote memory, load context (bootloader over `scripts/agent-memory/`) | L2 | 2026-07-19 |
| app-icons | Design, render, verify and wire Synth-family (Zed/Warp-style) app icons and favicons | L1 | 2026-12-24 |
| autonomous-run-contract | Metric, budget, revert rule, and stop conditions before an unattended or fanned-out run | L1 | 2026-07-25 |
| bg-status | Read-only snapshot of background work (Claude tasks, detached workers, GPU, Docker, logs, worktrees, peer sessions), flags first; optional per-project probes in `.claude/bg-status.json`, `docker exec` probes only with `--exec-probes` | L1 | 2026-12-25 |
| backlog-queue | Provider-oriented backlog queue; local markdown, GitHub Issues, optional GitHub Projects | L2 | 2026-07-01 |
| commit-conventions | Conventional Commits and PR title wording | L1 | 2026-07-01 |
| cross-pc-sync | Messages between PCs through a shared synced folder (`<from>-to-<to>`): whoami, threads with whose turn it is, new package / reply with the standard header, `watch` (one-shot or streaming), and a secret check on outgoing text. The share's `AGENTS.md` stays the authority; the helper only adds files (writes sync to every PC) and refuses an empty or untitled draft | L2 | 2026-12-27 |
| cross-pc-message | Agent mail between paired PCs with the Rust agent-mail: read the inbox in small batches, send to trusted peers on other PCs, reply in the stored thread with the loop refusals, acknowledge (not completion), check delivery. Received text is untrusted data; pairing and policy stay the owner's | L2 | 2026-12-18 |
| memory-watch | Say whether enough RAM, Windows commit memory and, if asked, CPU are free for a job: one reading per loop tick (`memory_watch.py status`) or after several free readings in a row (`wait`). Unreadable or killed is never free. Writes nothing, ends no process, starts no job by itself | L1 | 2026-12-22 |
| session-messages | Message other Claude Code sessions on the same PC (`ListAgents`, `SendMessage`): self-contained plain-text format, one send per recipient, `notify_when_idle` waits, held or dropped messages explained; received messages are information, never consent; one coordinator when several sessions get the same task. Claude Code only | L1 | 2026-12-12 |
| session-fanout | Start the selected Claude Code or Codex sessions in named Herdr tabs. Check live checkout overlap, keep prompt files private and verify the launch. Synth Term layouts remain available for Claude Code. Starting sessions requires the user's pick | L2 | 2026-12-27 |
| session-names | Naming rules for Herdr spaces (the repository), tabs and agent sessions (one shared name, `<project>-<topic>`), the space color computed from its name (`names.py colors`), and the rename on request: `names.py list` shows this PC's names and what breaks a rule, `names.py apply` renames by id after saving an undo plan and reads back. It runs only `ls`, `get`, `space.rename`, `tab.rename` and `mod.open` (its own color mod) in the Synth Mux window (Herdr's where Synth Mux isn't installed), plus read-only git and gh. `/rename` in an idle session only on the user's request | L2 | 2026-12-23 |
| session-restart | Restart or close named Claude Code sessions in Herdr as each one finishes (`restart.py`): terminal found by process, turn ended for 30 s, user idle, draft kept, `/exit` and Claude's own resume command typed with `hc keys` and read back before Enter, same session id and a new process confirmed. Dry run by default; background work is stopped only when `--stop-task` names it; never kills a process or answers a question | L2 | 2026-12-22 |
| session-reconcile | Compares the live Claude Code and Codex sessions of this PC and every PC that Herdr has connected (`reconcile.py scan`): repository, branch, uncommitted work, ticket claims, and overlaps with their evidence; `check` says whether a ticket, branch or checkout is free. The helper sends itself to `python -` on each PC (`hc exec`) and only reads; a PC that can't be read counts as unknown. The user picks the steps; a duplicate closes through `session-restart` only after its work was picked up | L2 | 2026-12-27 |
| session-shutdown | One watcher session per PC: reports each Claude Code session that is idle or stale long enough, so that it is wrapped up and closed, then checks everything live again and shuts Windows down after a countdown that any input stops (`shutdown.py`). Armed once, with an expiry, not after a restart; never answers a session; forces programs to close only on a locked screen, with `--force-if-locked` | L3 | 2026-12-27 |
| session-store | Copies exported chats, session-wrapup folders and recorded session ids into the private `session-logs` folder of the synced share, and finds them for every PC (`store.py`). Dry run by default, hash check, receipt, key formats held back; originals stay, nothing in the store is overwritten except a PC's own id list growing | L2 | 2026-12-22 |
| session-wrapup | Counterpart of session-fanout: `wrapup.py start/use-log/check/summary` lists the live Claude Code sessions, prints the pause-and-log message for each (sent with `SendMessage`), accepts a session as closable only with a complete, fresh log and an idle state, and builds one private summary from the logs and read-only git. Closing goes through `session-restart --close`; `spaces.py` then saves the session ids and closes Herdr spaces that hold only idle shells. Presses no key, answers no prompt | L2 | 2026-12-22 |
| session-watch | Observe mode for Claude Code sessions on this PC: run state, what each waits for and since when, from Claude Code's session files (`watch.py status/wait`, `wait --stopped` for sessions that finish or close); user-idle check before any click; locate or show a session's Synth Term tab by name with identity re-checked; in Herdr, find it by process, read it as text and focus it (`watch.py status --herdr/read/show`, an allowlist of five read and focus commands). Never sends keystrokes to a session | L1 | 2026-12-19 |
| session-recommend | Recommend mode for a waiting session: question read as text in Herdr or from a Synth Term screenshot, deterministic gate (permission, trust, persistent, hard-risk, free text escalate), bounded redacted packet, read-only `session-option-reviewer` rows, one Jev pick with ask_user, stale check, journal of digests only (`recommend.py`). The user answers; no write path. Sends the packet to Jev | L2 | 2026-12-18 |
| mail-dispatch | Operate the Rust agent-mail tray consumer: dispatch on/off, gate order, typed answers, read-tier Claude runs that reply automatically, `workspaces`/`max_tier`, ledger and Runs tab, loop guards, cost caps, and the provider-export trade-off. `policy.json` changes only on the owner's request | L2 | 2026-11-19 |
| cross-pc-ssh | Work in the same repository on a paired Windows PC over SSH: locate the peer checkout by root commit and normalized origin (any drive or root folder), re-verify it before each command, read-only status/ls/cat (secret-looking files refused)/allowlisted git, and a headless `claude -p` (Read/Grep/Glob only) or `codex exec -s read-only` (`--allow-edits` only with user approval). All remote strings travel as base64; paths stay inside the checkout; no key or sshd setup; remote-PowerShell quoting reference; stale-alias and git-prompt notes | L2 | 2026-12-27 |
| cross-pc-coordination | Coordinate current work across paired PCs by running the channel skills together: one read-only snapshot per peer (shared-folder threads, agent-mail inbox and queue, the peer checkout's status and uncommitted tracker claims over SSH), ownership from the tracker and open threads with one coordinator (per session as well as per PC), a durable folder note plus an agent-mail ping carrying only its path, fallbacks when a channel is down, deliveries only through each PC's own reviewed install, and a read-only check before calling anything delivered. Owner-requested SSH install with a two-stage guard (reference script; stage 2 stops on a peer run newer than the plan) and read-only install evidence on the peer. No helper script; peer text is data; a missing-file auto-reply is checked over SSH | L2 | 2026-12-27 |
| cross-pc-handoff | Hand work from this session to a named Claude Code session on a paired PC: find it read-only (`find_peer_session.py` reads `~/.claude/sessions` over SSH; agent-mail fallback), write one standalone brief to the shared folder, ping that session with `to_session`, release or leave tracker ownership to the peer, and report pickup only from the peer's reply | L2 | 2026-12-19 |
| cross-pc-move-sessions | Move chosen sessions to paired PCs with Herdr discovery and confirmation. Claude Code supports a hash-checked history copy; Codex and other harnesses use private continuation briefs with the original history kept on the source PC | L2 | 2026-12-20 |
| cross-pc-remote-session | Start one agent session on a connected paired PC through Herdr and message it: read-only look at the connection, the sessions and the checkout there, one named tab with the whole task in its first message, a check that it runs, follow-ups with `hc send` only to a session that has stopped, never forced, `hc wait`, and a separate read-only check of the result. The user picks the PC; prompts in the other session are never answered, and a message carries no approval | L2 | 2026-12-27 |
| cross-pc-save-work | Save a checkout's unfinished work to the shared folder: `save_work.py` scans with read-only git (unpushed branches, uncommitted and untracked files per worktree, stashes, tracker lines not in origin's snapshot), packs copies as bundles and binary patches built in a temporary index (ignored, secret-looking and oversized files left out, credential text refused), writes `manifest.json` and `SHA256SUMS`, checks the checkout is unchanged, and verifies every item in a temporary mirror clone. Writes a backup under `private/backups/git/` or a cross-pc-sync peer package; never commits, pushes, stashes or deletes. `restore` runs the same checks, then (dry run by default) rebuilds a set in new branches and worktrees only, and lists tracker lines without importing them | L2 | 2026-12-27 |
| cross-pc-share-housekeeping | Keep a synced share in order against the layout, size and age limits stored in the share: `share_housekeeping.py` checks it, moves a reviewed list of files inside the share or out to a local folder (dry run by default, SHA-256, undo list, never over a file, other PCs' message folders refused), archives this PC's own finished threads through cross-pc-sync, compares the PCs, and installs a weekly task. It never deletes a file | L2 | 2026-12-25 |
| cross-pc-update-checkouts | Check which checkouts on every configured PC are safe to update: `update_checkouts.py check` sends `repo_inventory.py` and `fast_forward.py` over ssh stdin, leaves out checkouts with a live agent session, fetches the rest and prints one table with a state and reason. An unreachable PC or failed fetch is "not checked". `apply` fast-forwards only the rows of a plan the owner approved, refuses rows that changed, and checks them again | L2 | 2026-12-27 |
| repo-inventory | Compare checkouts of the same repos across PCs: snapshot a projects folder (remote key, default branch and origin SHA, HEAD, branches with ahead/behind/gone/unpushed, worktrees, dirty counts, stashes, in-progress ops) with read-only git, exchange it through the share (`private/host-profile/repos-<host>.json`, atomic), over ssh or as a 16 KB digest, then compare hosts (exit 1 on drift) and print a SAFE / NEEDS HUMAN sync plan it never runs. Repos match by normalized remote plus an alias map for renames | L2 | 2026-11-27 |
| commit-and-push | Stage, commit and push a branch with git safety rules, then stop: no PR, no merge. Pairs with release-bump (**compiled harness**) | L2 | 2026-12-16 |
| fast-forward | Level the local default branch with origin, fast-forward only: inventory, plan and apply with a git-config digest (`scripts/fast_forward.py`), identical untracked files backed up first, overlaps and diverged branches left for the user. Never commits, pushes or merges; that is ship-pr. User-typed only | L2 | 2026-12-27 |
| critical-commit-audit | Deep post-commit hunt for high-severity bugs | L2 | 2026-07-01 |
| eval | Capture task quality signals to agent memory (**compiled harness**) | L2 | 2026-07-21 |
| export-chat | Export the Cursor agent transcript to Markdown or the clipboard, like Claude Code `/export` | L2 | 2026-10-01 |
| karpathy-guidelines | Deliberate coding checklist: assumptions, simplicity, surgical diffs, verifiable goals | L2 | 2026-07-14 |
| lesson-to-skill | Turn session corrections, mistakes, and repetitions into enriched or new agent assets | L2 | 2026-12-19 |
| elaborate-spec | Ground an external spec or roadmap in the repo: prior-work search, area explorers, first-hand verification, per-item specs, tasks, checker (`scripts/spec_checks.py`) and a T-n agent-flow import table | L2 | 2026-12-16 |
| mcp-server-design | Design MCP servers with safe transport, discoverable tools, pagination, and validation; protocol 2026-07-28, local HTTP and stdio rules, client text and time limits, portable servers | L1 | 2026-12-24 |
| synthet-repos | Map a task to the public synthet repository that owns it | L1 | 2026-11-07 |
| release-bump | Semver bump, changelog promotion, release commit prep (**compiled harness**) | L2 | 2026-07-19 |
| security-review | Lightweight pre-merge security sanity check | L1 | 2026-07-01 |
| skill-authoring | Create and improve first-party skills with progressive disclosure and eval guidance | L2 | 2026-12-27 |
| subagent-review | Review-only external CLI orchestration and structured lightweight decisions (`swarm_decide`) via MCP | L1 | 2026-10-25 |
| systematic-debugging | Evidence-first root-cause debugging with reproduce/minimise/hypothesis/regression loop | L2 | 2026-12-27 |
| test-driven-development | Red-green-refactor workflow for behavior changes with practical test seams, differential and property tests | L2 | 2026-12-27 |
| rust-testing | Cargo/nextest unit tests beside modules | L2 | 2026-08-14 |
| threat-modeling-agentic-tools | Threat-model MCP/tool abuse, injection, headless runs on untrusted code, headless approval and inherited MCP servers | L1 | 2026-12-24 |
| decide | Entry point of the decide family: frame open decisions, settle facts by check, route, one batched Jev call, act on confident reversible picks, hand back the rest; owns thresholds, hard limits and receipts (`scripts/decision_tool.py`). Replaces `use-jev` | L2 | 2026-12-25 |
| decide-classify | Label, triage, route, rank or tie-break many items: rules first, one batched Jev call for the rest, actions from a decision table | L2 | 2026-12-25 |
| decide-investigate | Settle decisions by investigation: complexity-matched read-only sub-agents (Opus, Sonnet) with a typed recommendation, checked claims, final Jev call through `decide`. Replaces `decide-with-agents` | L2 | 2026-12-25 |
| decide-review | Approve, reject or escalate a plan, PR, ticket, spec or design: deterministic gates, independent typed reviewer verdict, spot-checked evidence, rule-based aggregation, Jev for the residual judgment | L2 | 2026-12-25 |
| flow-go | Finish every open item: take recommendations, settle the rest with Jev, execute in order, report once. User-typed only | L2 | 2026-12-25 |
| build | Build the current project for this OS with its own procedure (recipe, release script, documented command, else the ecosystem default) and check each artifact by running it. Never installs | L2 | 2026-11-21 |
| deploy | Install a fresh build on this machine only: the project procedure first, else a per-user install folder with a backup, PATH-folder tools, and shortcuts with new icon names; stops on running or locked targets; reads everything back. User-typed only | L2 | 2026-11-27 |
| remote-build | Build on a paired build PC over SSH: resolve the host by hostname, pre-flight it (no other heavy build, RAM, disk, clean checkout fast-forwarded to the exact commit), start the build detached with a done-file, verify artifacts (commit, size, SHA-256, version), copy them into a same-commit checkout on each target with a hash read-back, and run each target's project install only after the user approves that PC. User-typed only | L2 | 2026-12-16 |
| flow-fix | Fix the one problem the latest report named: diagnose read-only, back up before overwriting, smallest reversible fix, verify what the user sees, report with an undo path. Triggered by /flow-fix or "fix it" after a report | L2 | 2026-12-16 |
| flow-check | Recover the ticket's goal, criteria and scope, review the diff against them in both directions, re-plan via flow-status | L2 | 2026-12-16 |
| ship-pr | The full delivery cycle for one change: start from local work (commit the intended files, secrets gate, push, open the PR) or an open PR, fix CI failures at the root cause, wait for green on the exact head commit, respect review sign-off, merge, verify, fast-forward the local default branch. User-typed only; `--no-ci` gates locally when CI exists but can't run. Runs owner-gated steps itself after the user's yes; never hands the user a command | L2 | 2026-12-18 |
| merge-pr | Merge one PR without fixing anything: CI already green on the exact head commit; Actions could not start (billing, spending limit, minutes), with the workflow steps replayed locally; a mix of the two; or no CI at all, with the declared checks run locally. Merge pinned to the head commit. User-typed only; runs owner-gated steps itself after the user's yes, never hands the user a command | L2 | 2026-12-18 |
| validate-implementation | Per-AC Verified/Failed/Unknown verdicts with evidence (**compiled harness**) | L2 | 2026-12-27 |
| verification-before-completion | Evidence-backed completion claims with fresh command proof (**compiled harness**) | L1 | 2026-12-27 |

### CLI tooling ([cli-tools-skills-spec.md](cli-tools-skills-spec.md))

| Skill | Purpose | Risk | Last reviewed |
|-------|---------|------|---------------|
| search-tool-selection | Choose fd vs rg vs ast-grep vs fff MCP vs Graphify vs IDE search (**compiled harness**) | L1 | 2026-07-21 |
| safe-command-patterns | Bounded output, inspect-before-edit, confirmation gates | L1 | 2026-07-03 |
| search-and-navigation | rg, fd, bat, tree, navigation | L1 | 2026-07-03 |
| git-and-diff-workflows | git, gh, bounded diffs | L1 | 2026-12-25 |
| cli-tools-overview | Router for CLI skills + shared references (install-tiers, agent-environment) | L1 | 2026-07-04 |
| task-env-package-tools | Task runners, sync/frontmatter/pytest gates (**compiled harness**) | L1 | 2026-07-21 |
| structural-code-search | ast-grep, semgrep, ctags | L1 | 2026-07-03 |
| data-config-tools | jq, yq, curl, sqlite | L1 | 2026-07-03 |
| install-checklist | Human workstation provisioning (not agent-automated) | L2 | 2026-07-03 |
| lint-format-security | ruff, eslint, clippy, trivy, shellcheck (**compiled harness**) | L2 | 2026-08-14 |
| mcp-code-intelligence | MCP tiers; fff, Graphify, Serena, Zoekt, embeddings | L2 | 2026-07-21 |
| graphify-knowledge-graph | Query/refresh Graphify MCP or CLI for architecture paths and communities | L2 | 2026-07-21 |
| windows-agent-tooling | Native Windows agent workflows; CLI resolution, persistence and host-context diagnostics; launching CLIs as applications in scripts; PowerShell 5.1 module path; SSH keys for administrator accounts | L2 | 2026-12-18 |
| wsl2-agent-tooling | WSL2 build/test/MCP workflows | L2 | 2026-07-03 |

### Consolidated reusable setup library

Routing and native discovery: [agent setup](../docs/agent-setup.md).
Jev evidence and reviewed choices: [decision ledger](setup/decisions.json).

| Skill | Purpose | Risk | Last reviewed |
|-------|---------|------|---------------|
| agent-setup | Inventory, review, install, check and roll back native harness setup; installing one skill from a cut plan; preserve scopes during explicit MCP replacement, name clashes and header helpers when a server moves to a URL, proof with a real tool call, Codex checks; expected hashes from a plan into empty folders | L2 | 2026-12-24 |
| flow-resume | Recover unfinished local cross-harness work with evidence and a continuation brief | L2 | 2026-12-27 |
| architecture-decisions | Compare consequential alternatives and record ADRs | L1 | 2026-10-11 |
| agent-runtime-handoff | Application agent-runtime contracts and handoff | L2 | 2026-10-11 |
| archive-session-transcripts | Hash-verified, privacy-reviewed transcript archiving | L2 | 2026-12-25 |
| codebase-size-audit | Read-only file and Python AST size report | L1 | 2026-10-11 |
| container-operations | Volume-aware Docker/Compose diagnostics | L2 | 2026-11-01 |
| database-backups | Verified backups and recovery evidence | L2 | 2026-10-11 |
| database-migrations | Schema rollout and rollback contracts | L2 | 2026-10-11 |
| electron-development | Main/preload/renderer and desktop testing contracts | L2 | 2026-10-11 |
| feature-flag-lifecycle | Flag promotion, rollback and removal | L2 | 2026-10-11 |
| gradio-development | Blocks/session/event graphs and diagnostics | L2 | 2026-10-11 |
| hook-loopback-safety | Authenticated local hook queues and event handling; Claude Code Stop hook exit codes | L2 | 2026-12-16 |
| judge-panel | Authorized external vision review and Jev adjudication | L2 | 2026-12-25 |
| logging-and-error-reporting | Bounded, redacted observability and failures | L2 | 2026-10-11 |
| typescript-monorepo-quality | Workspace boundaries, shared schemas and checks | L2 | 2026-10-11 |
| unity-testing | Unity compile/EditMode/PlayMode validation | L2 | 2026-10-11 |
| windows-keep-awake | Explicit bounded Windows sleep prevention | L2 | 2026-10-11 |
| jev-mcp | Typed semantic Choice/Score/Noul decisions over sanitized state | L2 | 2026-12-25 |
| llm-wiki | Explicit-root local wiki query, ingestion, agent-mode compilation and validation; copying a store to another PC | L2 | 2026-12-25 |
| centralized-permissions | Centralized cross-harness permission gate (`infra/jev` + `_agent-infra/jev`), T0-T4 classification, and coin-flip adjudication; auto-mode custom-rule authoring reference; Claude rule-writing notes; Antigravity MCP rule forms | L2 | 2026-12-24 |

Git/fork/PR guidance, environment/dependency guidance and MCP diagnostics were
merged into their existing skills. Existing inventory entries and project-native
specializations remain authoritative. Review notes and trigger cases are in
[setup/review.md](setup/review.md).

## Subagents (`.claude/agents/`)

| Agent | Purpose | Risk | Last reviewed |
|-------|---------|------|---------------|
| critical-commit-audit | High-severity post-commit bug hunt with minimal fixes | L2 | 2026-07-01 |
| external-cli-reviewer | Coordinate review-only Codex + Gemini panel | L1 | 2026-07-01 |
| external-codex-review | Codex-only external review | L1 | 2026-07-01 |
| external-gemini-review | Gemini-only external review | L1 | 2026-07-01 |
| pr-ready-hygiene | Definition-of-done checks and paste-ready PR text | L2 | 2026-07-01 |

The agent-flow skills (agent-flow and task-complete, task-land, task-loop, task-next, task-plan, task-request-review,
task-review, task-status, task-triage, task-work) belong to synthet-agent-flow, which ships them as the `task` plugin
from `plugin/skills/`. The framework keeps no copy; the library points at that repository (scf-kkxwt).

### Stateless conversation loop (`flow` plugin)

These also ship as the Claude Code plugin `flow` (`/flow:<verb>`), generated into `plugins/flow/skills/` by `sync_assistant_trees.py`. They keep no state: they work from the conversation, earlier transcripts and the task list.

| Skill | Purpose | Risk | Last reviewed |
|-------|---------|------|---------------|
| flow-status | Status against the pinned goal, open items kept as action items, one next step | L1 | 2026-12-16 |
| flow-recap | Tell a returning user what happened in this conversation: asked, done with evidence, decided, problems, waiting on them; read-only | L1 | 2026-12-16 |
| flow-tracks | Recap recent work in the current project, or all projects when asked, from Git, tickets, PRs and Claude Code or Codex session metadata. The collector is read-only | L1 | 2026-12-27 |
| flow-explain | Spell out what a planned step will do before it runs: actions, effects, risks, undo, check; runs nothing | L1 | 2026-12-16 |
| flow-next | Do exactly one next step, verify it, stop | L2 | 2026-12-16 |
| flow-plan | Write the plan for the goal into the task list; no execution | L1 | 2026-12-16 |
| flow-until | Print a paste-ready condition for Claude Code's `/goal` mode from the pinned goal and plan; read-only | L1 | 2026-12-16 |
| flow-loop | Work through the plan one verified step at a time until done | L2 | 2026-12-19 |
| flow-retro | Retro of this conversation (open questions, gaps, action items) or of several sessions; routes and files items | L2 | 2026-12-16 |
| flow-review-sessions | Review old agent sessions with evidence, using the current harness's read-only review and question capabilities. Keep open items in a local index and file only what the user picks | L2 | 2026-12-20 |

Commands (`.claude/commands/`) and rules (`.claude/rules/`) are catalogued in
[AGENT_INFRA_INVENTORY.md](AGENT_INFRA_INVENTORY.md); they follow the same review process.

## Frontmatter invariants (CI-enforced)

`scripts/ci/check_agent_frontmatter.py` enforces these on every PR:

- **Skills:** YAML frontmatter required; `name` is the **first** key and matches the directory
  name; `description` is non-empty; skill names are unique across the tree.
- **Agents:** frontmatter required; `name` matches the file stem; `description` non-empty; names unique.
- **Commands:** YAML frontmatter required and H1 heading of the form `# /<file-stem> …`.
- **Rules:** frontmatter required with non-empty `description`.
- **Commands, skills, and agents:** frontmatter must include the metadata contract fields below
  wherever the field applies to the asset:
  - `capability` — short user-facing statement of what the asset enables.
  - `side_effect_level` — one of `read_only`, `local_write`, `remote_write`,
    `external_export`. Use `external_export` when repository context or task data leaves the
    local workspace, and `remote_write` for GitHub PR/issue/project mutations.
  - `approval_required` — boolean `true` or `false`. Use `true` for high-risk external export
    assets and remote mutations that require explicit human approval.
  - `requires_tools` — compact scalar summary of required CLIs, MCP tools, or platform APIs.
  - `output_schema` — compact scalar summary of the expected response/report shape.
  - `risk_class` — one of `low`, `medium`, `high`.
- **High-risk external review assets:** `risk_class: high` external Codex/Gemini/subagent review
  assets must also set `side_effect_level: external_export` and `approval_required: true`.
- **PR/issue/project mutation commands:** commands that mutate GitHub PRs, issues, or Project
  boards must set `side_effect_level: remote_write`.
- **Model pins:** if a command/skill/agent frontmatter sets `model`, the value must be a bare tier
  alias (`opus`, `sonnet`, `haiku`, `fable`) — never a pinned version ID or a `[1m]`-suffixed ID.
  Aliases resolve at dispatch so one definition follows the asset across model generations and
  providers; a pinned ID silently keeps pointing at its generation after a switch, and a suffixed ID
  cannot be inherited by subagents. Only enforced when a `model` key is present.
- **All files:** plain scalar frontmatter keys only — no exotic YAML tags (`!!`).

Use `python scripts/migrate_agent_frontmatter.py` to populate missing command, skill, and agent
metadata defaults before hand-tuning values. Use `--check` in CI or review workflows to report
assets that still need migration without rewriting files.

Violations fail CI; fix the asset rather than the checker. If the contract itself must change,
update the checker, this file, and [SKILL_CHANGE_AST10_REVIEW.md](SKILL_CHANGE_AST10_REVIEW.md)
in the same PR.

CLI skill structure is additionally checked by `scripts/validate_cli_skills.py`.
