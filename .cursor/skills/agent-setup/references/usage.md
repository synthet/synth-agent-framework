# Explicit setup synchronization

Run these commands from a maintained checkout of synthet-code-framework with Python 3.11+; use the locally configured Python runner on Windows. The installer itself is stdlib-only.

```sh
python scripts/agent_setup.py inventory --projects-root <projects> --user-root <profile>
python scripts/agent_setup.py plan --projects-root <projects> --user-root <profile> --project <name> --out .agent/local/setup/pilot.json
python scripts/agent_setup.py apply --projects-root <projects> --user-root <profile> --input .agent/local/setup/pilot.json
python scripts/agent_setup.py check --input <receipt.json>
python scripts/agent_setup.py rollback --input <receipt.json> --projects-root <projects> --user-root <profile>
```

Omit --project to include eligible maintained roots. --scope global or projects limits the plan. Inventory includes upstream checkouts and archives; installation excludes them, linked aliases and duplicate worktrees. Remotes identify synthet-owned roots; local source/config evidence identifies projects without remotes. Review eligibility before apply.

Plans contain exact content and before/after hashes. Receipts, baselines and backups live under ignored .agent/local/setup and may contain existing private configuration. Never commit or export them. Changed-after-plan destinations and unmanaged conflicts are preserved. Rollback restores only unchanged installer writes and verifies backup hashes.

Claude uses .claude assets and CLAUDE.md; Codex uses .agents/skills, .codex/agents and AGENTS.md; Cursor discovers shared skills and uses .cursor rules/commands/agents; Antigravity uses .agents/skills/rules/agents and native mcp_config.json. User deployments additionally use .gemini/config for Antigravity. Existing legacy installations are retained.

The library manifest assigns skills to tiers: shared skills install at user level and stack packs only into repositories that opt in. Plans delete a retired repository copy only when its whole bundle is unmodified and unreferenced; otherwise they report `tier-collision` or `tier-review`. Refresh the user tier before pruning repositories. Project-native skills take precedence in packaging. MCP adapters add missing validated registrations, never replace a conflicting user entry or copy literal credentials. Missing executables, paths, disabled sources and unsupported auth are diagnostics, not successful activation.

Use the local receipt and subsequent plan as evidence; file installation alone does not prove a remote MCP is healthy or an IDE has reloaded it.

For an MCP handoff between clients, verify each server in the destination client's native configuration and confirm its executable or launch command resolves. Reload the destination client, check that it exposes the expected tools, and call a read-only status or discovery tool on each server. Record the registration and live check separately in the handoff.

When a handoff depends on specific features of a locally built server, confirm the checkout contains them before building. Record the full commit SHA, working tree state, and registered executable or launch command in the handoff. After reload, check that the destination client exposes the required tool names.

## Installing one skill

`plan` has no per-skill option. To take in one skill (for example after its PR merges), make the full plan, then keep only that skill's operations:

1. `plan --scope global --state <state> --out <state>/plan-full.json`. Use **the `--state` folder your earlier installs used**: the one holding `targets/*.json`, by default `.agent/local/setup` in the checkout that ran them. A scratch worktree has its own default and no ownership ledger, so its plan shows hundreds of unrelated creates and conflicts. When several checkouts or worktrees hold a ledger, use the one whose `targets/*.json` contains the skill's relative path (for example `.claude/skills/<skill>/SKILL.md`). A ledger without the skill plans every copy as a conflict.
2. Write a copy of the plan that keeps only the operations whose `relative` path is under `<tree>/<skill>/` for the four user skill trees (`.claude/skills`, `.agents/skills`, `.gemini/config/skills`, `.gemini/antigravity-cli/skills`). Update `summary` to match.
3. Have the user review that list, then `apply --input <cut plan>` and `check --input <receipt>`.

A cut plan can show `conflict` ("unmanaged or overlapping edit") for a skill you never edited. That
usually means another `--state` folder's ledger owns those files: a machine can collect several, for
example one in the checkout and one in a long-lived setup worktree. Plan again with each folder that has
`targets/*.json`. Apply each skill's operations from the ledger where they are clean updates, then
`check` every receipt. Never force past the conflict.

This is safe because `apply` checks every operation it is given (library and installer hashes, the target root, the destination folder, the content hashes) without requiring the full list. Conflicts are skipped and recorded in the receipt. The ownership ledger merges, so other skills' entries stay.

**A conflict that isn't a local edit.** `apply` skips a copy with no ledger entry ("unmanaged or overlapping edit"), even when it equals an earlier library version. For each conflicting file in the skill's folder, `SKILL.md` and `references/` alike, compare it with that file's history (`git log -p -- .claude/skills/<skill>/<file>`), ignoring line endings. Note that the installer rewrites the frontmatter `name` for a renamed install. If every file matches a past version, it's a stale install, not the user's edit. Keep it in the ledger by going through `apply`:

- Record it in `.agent/setup/library.json` in a reviewed PR, so `apply` adopts it with a backup, a receipt and a ledger entry. `SKILL.md` goes in `reviewed_global_adoptions`. Every other file (`references/`, scripts) goes in `reviewed_resource_adoptions`, one entry per installed path (`relative`, `sha256`, reason) in each tree that holds it. Or:
- with the user's approval, move the stale folder to a backup under `<state>` (for example `<state>/stale-backups/<skill>-<date>/`); `apply` creates its own run folder later. The re-plan then reads `create`, and `apply` writes the files and records ownership.

Writing the plan's content to the file by hand leaves it unmanaged, with no receipt or rollback, so the next library change to that skill conflicts again. Anything that matches no past version is the user's edit: leave it and report it.

## Explicit MCP replacement

Use this procedure when the user asks to replace one harness's MCP registrations with another's. The named harness is the source for that request, not a permanent default for future tasks. Replacement requires explicit user intent; ordinary synchronization stays additive.

1. Inventory source and destination by scope: user/global, project, and project-local registrations or enable/disable overrides. Include plugin-provided servers and account connectors as separate provider-managed sources. A merged `mcp list` proves availability, not where registrations belong.
2. Map each source scope to its supported destination equivalent. Keep user/global servers global, project servers in that project, and local overrides local. In Claude Code, check both `.mcp.json` and the matching `projects` entry in `~/.claude.json`; a user server disabled only for one project must stay enabled elsewhere. If a destination lacks a scope equivalent, report it before broadening scope.
3. Plan exact MCP-table replacement at each authorized destination, including stale registrations to remove, with before/after hashes and private backups. The setup CLI's MCP adapters only add missing entries; an additive plan is not a replacement. Do not widen the write set to unrelated settings, projects, or harnesses.
4. Resolve source-specific path syntax for the destination, preserve environment references, and adapt harness/actor identity rather than copying another agent's identity. Preserve tool policies and provider-managed runtimes. Do not edit provider packages or copy literal credentials; record any separate authentication required for account connectors or HTTP servers.
5. Apply only the reviewed replacement, refusing changed-after-plan targets. Compare per-scope server sets, resolved transports, effective enabled/disabled state, and unchanged unrelated settings. Check the receipt, rerun the plan for zero drift, and load the native destination client's MCP list. Report registration validation separately from live connection/authentication checks and client reload requirements.

**Before a server moves from `command` to `url`,** look for the same server name in every scope, including each project's own file. The two kinds of entry do not combine:

- Codex merges its config layers field by field. A `url` in the user config and a `command` in a trusted project's `.codex/config.toml` become one invalid entry, and Codex does not start in that project (seen with Codex 0.179.0). Change or remove the project entry in the same reviewed plan, then start Codex in that project.
- Claude Code uses one whole entry: local, then project, then user. An approved `.mcp.json` entry therefore wins, and the old command keeps running. Look for the warning: `claude mcp list` prints `[Conflicting scopes]` (seen with Claude Code 2.1.358), and `/mcp` shows it too. In Grok Build an entry in a project's `.grok/config.toml` replaces the user entry of the same name, while `.mcp.json` ranks below `config.toml`.

**Give a local HTTP server its bearer through a header helper,** a command that prints a JSON object of headers when the client connects: `headersHelper` in Claude Code, `http_headers_helper` in Codex, `headers_helper` in Grok Build (described in the guide it installs). In Codex an explicit bearer or OAuth login wins over the helper, so remove the old setting. The helper reads the protected store; the config holds only the command. Never write the bearer into `headers`, a URL or a command argument. If a client documents only fixed headers, as Antigravity does, report that and leave its registration as it is until the user decides. Check one connection with the helper, and one refusal without the bearer.

**Prove each server in each client with one real read-only tool call.** A list of servers or tools is not proof: users of Antigravity CLI reported tools that were listed while every call failed ([issue 71](https://github.com/google-antigravity/antigravity-cli/issues/71), closed after fixes). Report a client where you could not make the call as not checked.

**Check three more things in Codex** before you report a server as ready:

- **Approval in `codex exec`.** It cannot ask, so a tool call that needs approval fails. With the user's agreement, set `approval_mode = "approve"` under `[mcp_servers.<server>.tools.<tool>]` for each reviewed tool, then test with `codex exec` (tested with 0.172.0 by a Codex contributor, [issue 16685](https://github.com/openai/codex/issues/16685)). The settings of a plugin server need the full plugin id with its marketplace ([issue 29857](https://github.com/openai/codex/issues/29857)). Do not use `--dangerously-bypass-approvals-and-sandbox` for this.
- **Subagents.** A custom agent gets every MCP server of the parent session, and its own file cannot change that. An empty `mcp_servers` table was reported not to clear them ([issue 20135](https://github.com/openai/codex/issues/20135)). Limit the servers and tools in the parent session.
- **Auth status.** `Bearer token` in `codex mcp list` means only that a variable name is configured. Codex 0.180.0 does not check that the variable is set ([issue 30125](https://github.com/openai/codex/issues/30125)). Prove it with the real call.

**Remove an entry that nobody uses instead of disabling it.** Antigravity documents `disabled` as suspending the connection, but users report that `agy` still starts the process ([issue 2355](https://github.com/google-antigravity/antigravity-cli/issues/2355), open, last confirmed there with 1.5.31). Put the removal in the reviewed plan with a backup.

Sources: [Claude Code MCP](https://code.claude.com/docs/en/mcp), [Codex MCP](https://learn.chatgpt.com/docs/extend/mcp), [Codex subagents](https://learn.chatgpt.com/docs/agent-configuration/subagents), [Grok Build MCP](https://docs.x.ai/build/features/mcp-servers), [Antigravity MCP](https://antigravity.google/docs/mcp/).

Qualitative verification cases for this guidance:

- Replace from a named source containing two global servers and one project server: only the corresponding destination scopes change, and stale entries in the authorized scopes are removed.
- A global server is disabled for project A: the destination keeps the global registration enabled and carries the disable only into A; project B is unaffected.
- A user-level server moves to a URL while one project still has a `command` entry of that name: the plan lists the project entry, and the client starts in that project afterwards.
- The user asks to add one project server: use additive synchronization, preserve other entries, and do not perform a full replacement. A source account connector's credential is not copied as part of either operation.

## Tracked repository copies

`plan` needs an ownership ledger, so it can't remove tracked copies from a repository that has none. `tracked-retire --project <name> --out <report.json>` lists them instead and changes nothing. A skill is listed only if every copy, in every tree, is committed, unedited, unreferenced by the repository, and equal to some past library version. The report says why anything else stays.

Remove the listed files with `git rm` on a branch and open a PR, so history is the rollback. Check that the shared skills are installed at user level first.

## Private overlay

`plan --overlay <manifest.json>` adds skills that must not live in this library. They install at user level with the same ledger, receipts and rollback. The manifest is `{"skills": [{"id": "<name>", "source": "<path>"}]}`, each source sits beside the manifest, and a name that clashes with the library stops the plan. Keep the manifest and its skills in a private location. Plans and receipts then hold their content, so keep those under ignored state too.

## State folder

`--state` decides where the ownership ledger and receipts live, and its default is the running checkout's own `.agent/local/setup`. A plan made from a worktree or a temporary folder must pass `--state <main checkout>/.agent/local/setup` on `plan`, `apply` and `rollback`. Otherwise the ledger lands outside the main checkout, and the next plan treats the installed files as unmanaged conflicts. Check that the receipt path `apply` prints is under the main checkout.

## Comparing installed copies

- Use the ownership ledger in `.agent/local/setup/targets/`, not raw hashes. Installation rewrites skill content (placeholders, shared reference links, a footer), so an unedited copy hashes differently from its source.
- To check a PC whose ledger you can't read (a peer over SSH), get the expected bytes from a plan into empty folders: `plan --scope global --framework <checkout at the commit> --user-root <empty> --projects-root <empty> --state <empty> --out expected.json`. Each operation's `after_sha256` is what an install writes, so compare the installed files' SHA-256 to it. Nothing outside the empty folders is written.
- An empty plan doesn't prove a copy matches the framework. The 3-way merge keeps a local edit when the framework side hasn't changed, and plans it as `unchanged`.
- Before adding a skill to the library, compare it with any existing user copy, which may be newer than the framework's. Keep the newer text, or the install replaces it.

## Adopting a foreign skill tree

Copying another repository's `.agents` or `AGENTS.md` adds skills and operating rules. It does not replace the destination project's contract, toolchain, or a ban on sibling links.

Author the new skills under the destination's `.claude/skills/`. If that project has `scripts/sync_assistant_trees.py`, run it so `.agents/skills` and `.cursor/skills` match. If it does not, copy the same skill directories into `.claude/skills`, `.agents/skills`, and `.cursor/skills`. Leave existing skills in place.

From a foreign `AGENTS.md`, keep rules that apply in the destination, such as evidence handling, provider authority, and setup approval. Leave that repository's package manager, generated guidance blocks, and links to files that exist only there.
