# Spec: every skill set ships as a plugin, one source per skill

Approved plan (2026-12-12). Today only `flow` and `task` are Claude Code plugins; every other skill reaches
Claude Code as a loose copy, often from several sources (framework library, ~15 seeded project repos, stale
installed copies). Goal: each repo ships the skills it owns as Claude Code plugins from its own marketplace,
every skill has exactly one source, Claude Code sees each skill once as `<plugin>:<skill>`, project repos keep
only their own skills and declare the plugins they need, and Codex, Gemini and Cursor keep getting flat
copies generated from the same plugin sources.

Rule: a skill used outside its repo ships as a plugin from that repo; a skill used only inside its repo stays
a project skill. MCP repos (agent-mail, agent-swarm, jev, llm-wiki, win-gui-mcp) ship one plugin that bundles
the server (`.mcp.json`) and its skill, replacing the separate `claude mcp add` registration. Skills over MCP
(server-delivered skills, public beta since Claude Code 2.1.331) is off in `claude -p`, the Agent SDK, cloud
sessions and gateway setups, so it is piloted on one server before any server uses it; each skill keeps
exactly one delivery path (plugin or server), never both. A server-only plugin (T-30..T-33) replaces only the Claude Code
user-scope registration; Codex, Gemini and Cursor keep their installer-managed MCP entries. Per the docs, a skill that is the same for every user belongs in the plugin; a server serves a skill only when its content depends on the user's account.

Framework families: `flow` (exists), `sdlc` (framework commands, review agents, process skills), `git`,
`decide`, `cross-pc`, `dev-tools`, `agent-ops`, `knowledge` (transcript archiving and consumption), and one
opt-in plugin per specialist pack (containers, database, electron, gradio, maintenance, observability, rollout,
rust, threejs, typescript, unity, windows). Each live library skill names its `family` or, for a skill another
repo owns, an `external` `{repo, source}`. The family only says which plugin ships the skill; it does not
activate anything: the installer decides delivery (T-3), because a populated `plugin` field already drops the
loose Claude copy. Inside a plugin the family prefix is stripped from skill names (`decide-classify` ->
`/decide:classify`) and the entry point `decide` is `/decide:resolve`; flat copies keep full names. Each
plugin carries its own version, bumped whenever its files change. Target names (switched together after T-4,
before T-12, with no alias plugin): `flow` becomes `chat` and `task` becomes `ticket`; until then both keep
their names. Owning repos: `synthet-agent-flow` (task-*, agent-flow), `synthet-agent-mailbox`
(cross-pc-message, mail-dispatch into `agent-mail`), `synthet-agent-swarm` (subagent-review, judge-panel,
external review agents and commands), `jev-mcp` (jev-mcp), `synthet-llm-wiki` (llm-wiki, wiki-operations,
wiki-db-backup), `win-gui-mcp` (win-gui-mcp-usage), `image-scoring-skills` (photo skills).

## Acceptance criteria

AC-1: WHEN `scripts/skill_inventory.py` runs THEN it lists every skill in the user roots, plugin caches and project skill trees with its level, link target if any, source repo (matched by content ignoring CRLF and the installer footer), ledger ownership, duplicates and orphans, without writing anything.
AC-2: WHEN `python scripts/sync_assistant_trees.py --check` runs on main THEN every framework family plugin under `plugins/<family>` matches its library skills (prefix stripped), `sdlc` carries the framework commands and review agents, and the `agent-workflow` (`./.claude`) marketplace entry is gone.
AC-3: WHEN any file under `plugins/<family>` differs from `origin/main` THEN the tests fail unless that plugin's version changed too.
AC-4: WHEN the installer plans the global scope THEN plugin-shipped skills, commands and agents get no `~/.claude/{skills,commands,agents}` copy, ledger-owned copies there are planned as deletes, and the other harnesses get flat copies from the plugin sources, including skills sourced from owning repos.
AC-5: WHEN the installer plans a project THEN it seeds no plugin-shipped skill into that project.
AC-6: WHEN an owning repo's change merges THEN the repo has `.claude-plugin/marketplace.json` and a plugin under `plugin/` that ships its skills (and, for an MCP repo, its server via `.mcp.json`), `claude plugin validate` (or the manifest schema check) passes, the framework library points those skills at the owning repo instead of carrying a copy, and every permission rule, hook matcher and skill text naming the server's old `mcp__<server>__` tools is updated to the `mcp__plugin_<plugin>_<server>__` names.
AC-7: WHEN the orphan skills (enshrouded-*, tourbox-preset, clean-room-handoff, open-pr) are traced THEN each has a recorded owning repo or an owner decision to adopt or retire it.
AC-8: WHEN the main-PC install is done THEN `skill_inventory.py` reports 0 orphans and 0 duplicate names inside any one harness, `~/.claude/skills` holds no plugin-shipped copy, installer `check` is ok with a converged re-plan, a fresh `claude -p` from `~` lists packaged skills only as `<plugin>:<skill>`, and Codex and Gemini still list the flat copies.
AC-9: WHEN a project repo's change merges THEN it keeps only its own skills in `.claude/skills`, `.agents/skills` and `.cursor/skills`, its committed `.claude/settings.json` declares the marketplaces and enabled plugins it needs, and a fresh session in that repo shows its skills plus those plugins with no duplicate names; where the repo is used in cloud sessions, a cloud session shows the declared plugins too (plugins enabled only in user settings don't load there).
AC-10: WHEN a peer PC is done THEN its `skill_inventory.py` output, installer receipt and `check` output are attached to the ticket and meet AC-8.
AC-11: WHEN the Skills-over-MCP pilot ends THEN one server serves its skill through `skills/list` / `skills/get` with `skill://` resources, it loads in an interactive session (`/mcp` shows it) while `claude -p` is shown to lack it, the same skill is not also shipped by a plugin, and the ticket records a go or no-go for the other servers.
AC-12: WHEN an MCP server repo's change merges THEN its plugin declares the server in `.mcp.json` with no machine path or secret committed (paths and tokens come from `userConfig` through `${user_config.KEY}`), a fresh install of the plugin on the main PC starts it (`claude mcp list` shows `plugin:<plugin>:<server>` connected), the old user-scope registration is removed with its command line recorded on the ticket for rollback, permission rules, hooks and docs use `mcp__plugin_<plugin>_<server>__*` names, and `claude plugin validate` passes.
