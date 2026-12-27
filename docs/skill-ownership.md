---
type: Reference
title: Skill and plugin ownership
description: What each repository that ships agent skills or plugins is for, what it may and may not ship, the rules that place any skill, and who owns every skill today.
resource: skill-ownership.md
tags: [agents, skills, plugins, ownership]
timestamp: 2026-12-13T00:00:00Z
okf_version: 0.1
---

# Skill and plugin ownership

This page is the boundary charter for every repository that ships agent skills or Claude Code plugins.
It complements two other documents:

- [`.agent/specs/skill-plugins/spec.md`](../.agent/specs/skill-plugins/spec.md) (epic `scf-d94q7`)
  decides *how* skills ship: one plugin per family, one source per skill.
- [`skill-tiers.md`](skill-tiers.md) decides *where* a copy lands per harness.

This page decides *who owns what*. Where it differs from the approved spec, the difference is listed under
[Owner decisions](#owner-decisions); the owner has confirmed each one, and the spec follows through the tickets named there.

## Placement rules

Apply the rules in order. The first rule that matches names the single owner of a skill.

1. **Provider-managed stays with the provider.** Skills synced from claude.ai (`anthropic-skills:*`,
   `resume-task`, `next-steps`, `step-by-step`), Gemini's bundled Google Cloud skills, Cursor's bundled
   skills (and the copies of them Codex lists), Codex `.system` and third-party plugins (`typesafe`, `claude-plugins-official`) are never copied, edited or re-shipped.
2. **Private stays private.** A skill that can't be published ships only from the owner's private
   marketplace or from the private repository that builds its tool. Its name, its placement and its
   tickets are recorded in the owner's private workspace, never in a public repository, this page or the
   framework library.
3. **A skill about a tool ships with the tool.** When a repository builds the server, CLI or binary that a
   skill documents or drives, that repository owns the skill and ships it in its own plugin, together with
   the MCP server (`.mcp.json`) when there is one.
4. **Tracker state belongs to agent-flow.** A skill that claims, transitions, verifies, reviews or files
   agent-flow tickets belongs to `synthet-agent-flow` (plugin `task`).
5. **The current conversation belongs to `flow`.** A skill whose only state is the conversation and the
   harness task list belongs to the framework's `flow` plugin.
6. **Repository-only skills stay in the repository.** A skill used only inside one repository is a project
   skill there, named with a project prefix (`<project>-`), and is never seeded elsewhere.
7. **Everything else that is public and stack-neutral** belongs to a framework family plugin (`sdlc`,
   `git`, `decide`, `cross-pc`, `dev-tools`, `agent-ops`, `knowledge`, or a specialist pack).

Invariants that hold for every owner:

- **One source per skill.** Codex, Gemini, Antigravity and Cursor flat copies are generated from the
  owner's source by the installer; nobody edits them in place.
- **One delivery path per skill:** a plugin or a server (Skills over MCP), never both.
- **No re-shipping.** A repository never carries a copy of a skill another repository owns. A seeded copy
  is a defect to retire, not a fork.
- **Stable names.** A marketplace name is an install key, such as `flow@synthet-code-framework`. No other
  repository may publish a marketplace under a name it doesn't own.

## Repository charters

| Repository | Purpose | Ships | Must not ship |
|---|---|---|---|
| `synthet-code-framework`, marketplace `synthet-code-framework` (GitHub `synthet/synth-agent-framework`) | Reusable agent infrastructure for any project: the skill library (`.agent/setup/library.json`), the installer (`agent_setup.py`), project bootstrap, SDLC commands, review agents, safety rules and OKF docs tooling | The `flow` plugin and the family plugins built from the library; flat copies for other harnesses through the installer | Copies of skills owned elsewhere (`task-*`, `agent-flow`, mail, swarm, jev, wiki, win-gui, ssh); private or personal skills; domain skills; tracker runtime; MCP servers |
| `flow` plugin, inside the framework | The stateless conversation loop: `status`, `next`, `plan`, `until`, `loop`, `go`, `check`, `fix`, `retro`, `resume`, `recap`, `tracks`, `explain`, `review-sessions` | Those fourteen skills, generated from `.claude/skills/flow-*` | Any tracker write performed by its own text (see [flow and task](#flow-and-task)); repository-specific rules |
| `synthet-agent-flow`, marketplace `synthet-agent-flow` | The agent-flow tracker: CLI, MCP server, REST and dashboard, and the ticket lifecycle in agent sessions | Plugin `task`: `agent-flow`, `next`, `work`, `complete`, `request-review`, `review`, `plan`, `loop`, `land`, `status`, `triage`, `retro`, its hooks, the reviewer and planner agents, and the agent-flow MCP server. Plugin `agent-flow-mod`: the in-session pane | Generic process skills (TDD, debugging, git), conversation-only verbs, cross-PC messaging |
| `synthet-agent-mailbox`, marketplace `synthet-agent-mailbox` | Encrypted agent mail between paired PCs | Plugin `agent-mail`: server, monitor, inject, gate and ledger hooks, and its skill. Absorbs `cross-pc-message` and `mail-dispatch` | Shared-folder sync, SSH access, session-to-session messaging on one PC |
| `synth-agent-ssh` | Read-only, repository-scoped access to a paired PC over SSH | A plugin bundling its MCP server with `cross-pc-ssh` (D1) | A marketplace named `synthet-code-framework` or an `agent-workflow` plugin (its current manifests are seed leftovers) |
| `synthet-agent-swarm` | Multi-harness read-only judgements and votes | Plugin `swarm`: server, `subagent-review`, `judge-panel`, external review agents, `run-*-review` and `check-subagents` commands | Single-model decision skills (`decide` stays in the framework) |
| `jev-mcp` | TypeSafe Jev judgements over MCP | Plugin `jev`: server and `jev-mcp` | The `decide` workflow skills, which use Jev but belong to the framework |
| `synthet-llm-wiki` | The local evidence-bound knowledge store | Plugin `llm-wiki`: read-only server, `llm-wiki`, `wiki-operations`, `wiki-db-backup` | Write-mode registration by default; project OKF docs tooling (framework) |
| `win-gui-mcp` | Windows GUI automation over MCP | Plugin `win-gui`: server and `win-gui-mcp-usage` (or the server serves it, after the `scf-1ofxw` pilot) | Both delivery paths at once |
| `everypixel-mcp` | MCP server for the Everypixel Labs API | Plugin `everypixel`: server and `everypixel-mcp` (rule 3; follow-up `scf-qx3b0`) | Copies of its skill elsewhere |
| `lightroom-mcp`, `lightroom-classic-mcp` | MCP servers for Adobe Lightroom (cloud) and Lightroom Classic | A server-only plugin each: the server through `.mcp.json` with `userConfig`, and no skill (spec T-31 and T-33; `scf-ex4iw`, `scf-vmo73`) | Skills about other tools: the tracked `skills/memory` in `lightroom-classic-mcp` documents a different server and is held under rule 6 until `scf-i9h2c` decides its home; framework copies |
| Private repositories and the owner's private marketplace | Skills and tools that can't be public | Their own skills, listed in the owner's private workspace | Anything referenced from a public repository |
| Product and template repositories | Their own product | Only project-prefixed skills used inside the repository, plus, in a public fork, the skills inherited from its upstream project ([details](#ownership-map)) | Any plugin or marketplace manifest, except a server-only plugin the spec gives an MCP server repository (rows above); seeded copies of library or plugin skills |

The table keeps the repository names used in the spec. Four of them have a different name on GitHub:
`synthet-agent-flow` is `synth-agent-flow`, `synthet-agent-mailbox` is `synth-agent-mail`,
`synthet-agent-swarm` is `synth-agent-swarm`, and `synthet-llm-wiki` is `synth-agent-wiki`.
Their MCP servers are registered under the GitHub name. Older entries are called `agent-flow`, `agent-mail`,
`synthet-agent-swarm` and `llmwiki-ro-core`; they are the same servers.

## flow and task

The two plugins split on state, not on verb. Both have `status`, `next`, `plan`, `loop` and `retro`
because the same verb applies at two scopes.

| | `flow` | `task` |
|---|---|---|
| Scope | This conversation | A ticket, an epic or the board |
| State it reads | The conversation, the harness task list, and the repository read-only | The agent-flow tracker, plus the conversation |
| State it writes | The harness task list only | Tracker state (claims, criteria, notes, transitions) |
| Works without `.agent-flow/` | Yes, always | No; it reports `NOT_INITIALIZED` |
| Hand-off | To a `task` skill, when a tracker write is needed | Never calls `flow` |

`flow:tracks` is the exception on scope: it recaps the current project's recent work across sessions, and
all projects when asked. It reads git, pull requests, the titles and dates of local Claude Code sessions and,
where they exist, agent-flow boards. It writes nothing, works without a tracker and never reads a session's
conversation, which stays with `flow:resume`. One board in detail stays with `task:status`.

The dependency runs one way: `flow` may name a `task` skill to hand off to, and `task` never depends on
`flow`. Reading a ticket's acceptance criteria (`flow:check`) counts as a read. Filing tickets from
`flow:retro` is a tracker write, so it must go through `task:plan` or `agent-flow create` named as a
hand-off, not through rules restated in the `flow` text (follow-up `scf-1aw9e`). `flow:go` settles
decisions through the `decide` family, which is a framework dependency, not a tracker one.

Prefix names stay `flow:` and `task:`. The `chat`/`ticket` rename in the spec is withdrawn by the
owner's decision (D2).

## Delivery skills

The `git` plugin's skills split on where they start and stop. Each job has one owner, so no two of them
commit, open a PR or merge for the same request.

| Skill | Starts from | Does | Stops at | Who starts it |
|---|---|---|---|---|
| `release-bump` | Unreleased changelog entries | Edits the version and changelog | Edited files, not committed | User or agent |
| `commit-and-push` | Local work | Commits and pushes a branch | A pushed branch | User or agent, on the user's request |
| `ship-pr` | Local work or an open PR | The full cycle: commit, push, PR, wait for CI, fix CI, merge, fast-forward | Merged, local default branch level; or PR open and green, waiting for review | User only |
| `merge-pr` | An open PR that needs no fixes | Judges the evidence, local when CI can't run, and merges | Merged | User only |
| `fast-forward` | A default branch behind its remote | Moves local default branches, in one repository or several | Local default branch level | User only |

`pr-ready` (plugin `sdlc`) only checks the branch and writes the PR text. `task:land` ends a tracker session;
it merges nothing.

## Ownership map

Checked against `scripts/skill_inventory.py --json` on the main PC and the library on `main` (2026-12-19).
Every inventoried skill has one row group.

| Owner | Plugin or tier | Skills |
|---|---|---|
| Framework | `flow` | flow-resume, flow-status, flow-recap, flow-tracks, flow-explain, flow-next, flow-plan, flow-loop, flow-go, flow-check, flow-fix, flow-retro, flow-review-sessions, flow-until |
| Framework | `sdlc` | agent-memory, architecture-decisions, autonomous-run-contract, backlog-queue, critical-commit-audit, elaborate-spec, eval, karpathy-guidelines, lesson-to-skill, security-review, skill-authoring, systematic-debugging, test-driven-development, threat-modeling-agentic-tools, validate-implementation, verification-before-completion; the framework commands (and their `framework-<command>` flat aliases, such as framework-constitution) and review agents (pr-ready-hygiene, critical-commit-audit), except the swarm review commands and agents listed under synthet-agent-swarm |
| Framework | `git` | commit-and-push, commit-conventions, fast-forward, merge-pr, release-bump, ship-pr |
| Framework | `decide` | decide, decide-classify, decide-investigate, decide-review |
| Framework | `cross-pc` | cross-pc-sync, cross-pc-coordination, cross-pc-handoff, cross-pc-move-sessions, cross-pc-remote-session, cross-pc-save-work, cross-pc-share-housekeeping, cross-pc-update-checkouts, repo-inventory; cross-pc-ssh until `scf-n3i75` moves it (D1) |
| Framework | `agent-ops` | accidental-data-loss-prevention, agent-runtime-handoff, agent-setup, bg-status, centralized-permissions, export-chat, hook-loopback-safety, housekeeping, memory-watch, session-fanout, session-messages, session-names, session-recommend, session-reconcile, session-restart, session-shutdown, session-store, session-watch, session-wrapup, synthet-repos; agent session-option-reviewer |
| Framework | `knowledge` | archive-session-transcripts, consume |
| Framework | `dev-tools` | app-icons, build, cli-tools-overview, data-config-tools, deploy, git-and-diff-workflows, graphify-knowledge-graph, install-checklist, lint-format-security, managing-python-dependencies, mcp-code-intelligence, mcp-server-design, remote-build, safe-command-patterns, search-and-navigation, search-tool-selection, structural-code-search, task-env-package-tools, windows-agent-tooling, wsl2-agent-tooling |
| Framework | specialist packs | codebase-size-audit (maintenance), container-operations (containers), database-backups and database-migrations (database), electron-development (electron), feature-flag-lifecycle (rollout), gradio-development (gradio), logging-and-error-reporting (observability), rust-testing (rust), threejs-frame-conventions (threejs), typescript-monorepo-quality (typescript), unity-testing (unity), windows-keep-awake (windows) |
| synthet-agent-flow | `task` | agent-flow, task-complete, task-land, task-loop, task-next, task-plan, task-request-review, task-review, task-status, task-triage, task-work (flat names), plus task retro |
| synthet-agent-mailbox | `agent-mail` | cross-pc-message (was agent-mailbox), mail-dispatch |
| synthet-agent-swarm | `swarm` | subagent-review, judge-panel, the external-*-review agents, and the run-codex-review, run-gemini-review, run-subagent-review and check-subagents commands with their `framework-*` aliases; the framework holds copies only until `scf-6hf2c` |
| jev-mcp | `jev` | jev-mcp |
| synthet-llm-wiki | `llm-wiki` | llm-wiki, wiki-operations, wiki-db-backup |
| win-gui-mcp | `win-gui` | win-gui-mcp-usage |
| everypixel-mcp | `everypixel` (`scf-qx3b0`) | everypixel-mcp |
| synth-agent-ssh | its plugin (D1) | cross-pc-ssh |
| Owner, private | private marketplace or private repository | Every skill the inventory reports that this table doesn't name; listed in the owner's private workspace |
| Retired | none | use-jev (now decide), decide-with-agents (now decide-investigate), go, step-back, fix-it and retro (now flow-*; the synced next-steps, step-by-step and resume-task are under Provider), flow-complete, flow-land, flow-review and flow-work (now task-*), flow-goal (now flow-until), agent-mailbox (now cross-pc-message), cross-pc-messages (now cross-pc-sync) |
| Provider | claude.ai synced, Gemini and Cursor bundles, third-party plugins | anthropic-skills:*, the synced resume-task, next-steps and step-by-step plugins (the owner removes all three in claude.ai; T-12 names only resume-task), Gemini's bigquery-*, dataform-bigquery, dbt-bigquery, gcp-*, data-autocleaning, building-data-apps, discovering-gcp-data-assets, enforcing-resource-attribution, google-cloud-auth-verification, ml-best-practices, notebook-guidance, schema-mapping, cursor-bridge, skill-repair; Cursor's autopilot, canvas, create-hook, create-rule, create-skill, create-subagent, goal, loop, migrate-to-skills, new-repo, origin, rename-chat, review, review-bugbot, review-security, sdk, share, shell, split-to-prs, statusline, update-cli-config, update-cursor-settings; typesafe:typesafe-ai |

Project-owned skills in product repositories stay with those repositories under rule 6.
`skill_inventory.py` lists them per project.

A public fork also carries the skills inherited from its upstream project. Today these are `synth-term` (from
`warpdotdev/warp`), for example under `resources/bundled/`; `synth-code` (from `zed-industries/zed`), for
example `crates/agent_skills/builtin/create-skill`; and `herdr-app` (from `herdrdev/herdr-app`), `src/SKILL.md`.
Those skills belong to the upstream project, as in rule 1. They ship only as part of the fork's product, any
change the fork needs stays in the fork, and they are never copied into the framework library or another plugin.
This covers only inherited skills: a skill the fork adds itself follows the placement rules, and a seeded copy of
a library skill is still a defect to retire.

Some MCP server repositories also carry `plugins/*.plugin.json` files. Those are the server's own
declarative alias packs (tool and field aliases), not Claude Code plugins, and these rules don't cover them.

## Owner decisions

The owner confirmed both decisions on 2026-12-13 (ticket `scf-r9j58`). The spec changes they imply land through the tickets named below.

| ID | Question | Recommended | Alternative |
|---|---|---|---|
| D1 | Who owns `cross-pc-ssh`? The spec puts it in the framework `cross-pc` family, but `synth-agent-ssh` builds the MCP server on the same helper. | `synth-agent-ssh`, bundled with its server (rule 3). Confirmed by the owner. Ticket `scf-n3i75` moves it | Keep it in the framework `cross-pc` family |
| D2 | The spec (PR #207) renames `flow` to `chat` and `task` to `ticket`. The owner decided on 2026-12-13 to keep `flow:` and `task:` and not rename them. | Keep `flow:` and `task:`. Confirmed by the owner. Ticket `scf-2412p` drops the rename from the spec after PR #207 merges | Rename as the spec says |

Decisions about private skills are kept in the owner's private workspace.

## Follow-up tickets

Filed under epic `scf-d94q7` with this charter (`scf-r9j58`):

- `scf-1aw9e`: `flow:retro` hands tracker writes to `task:plan` or `agent-flow create` instead of restating
  them.
- `scf-7twqs`: `synth-agent-ssh` and `synthet-project-template` drop their seeded
  `.claude-plugin` / `.cursor-plugin` manifests named `synthet-code-framework` and their seeded skill
  copies, and bootstrap stops copying them.
- `scf-n3i75`: `cross-pc-ssh` moves to `synth-agent-ssh`, bundled with its server (D1).
- `scf-2412p`: the spec drops the `chat`/`ticket` rename after PR #207 merges (D2).
- `scf-hycqk`: the `housekeeping` skill names its harness generically, with no private path.
- `scf-qx3b0`: `everypixel-mcp` ships its skill as a plugin bundling its MCP server (rule 3).
- `scf-i9h2c`: the home of `lightroom-classic-mcp`'s tracked `memory` skill, which documents a different server.

Existing tickets already cover the rest: `scf-kkxwt` (task copies), `scf-i50go` (mail), `scf-6hf2c`
(swarm), `scf-gzyu8` (jev), `scf-odyd5` (wiki), `scf-zbz2i` (win-gui), and the per-project tickets
(seeded copies), and `scf-nymks` (main-PC install).
