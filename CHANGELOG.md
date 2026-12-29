# Changelog — synthet-code-framework

All notable changes to this framework are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/); versions follow
[Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added

- `app-icons`: sync golden macOS 824/832 px SVG templates (`mark-macos-1024.svg`, `mark-macos-32.svg`), the macOS icon
  rollout & golden template guide (`references/macos-icons.md`), and the current `Synth Code` / `Synth Term` / `Synth Mux`
  fleet marks from `synth-brand` `0d0bff3`. dev-tools 0.5.16.
- `cross-pc-remote-session`: the send step is one command that reads the state and sends at most once, the message comes from a file, and the
  skill covers empty ids, tool time limits, the state fields and a first message that didn't arrive (scf-gcq98). cross-pc 0.9.17.
- Skill lessons: `verification-before-completion` keeps a command's own exit code instead of the one of a pipe, `validate-implementation` marks a
  criterion Verified only when every part was shown, `cross-pc-update-checkouts` shows a peer's real error behind ssh's post-quantum warning, and
  `remote-ops.md` covers programs that must keep running and when Herdr may stand in for ssh (scf-r5n81). cross-pc 0.9.16, sdlc 0.5.17.
- Four lessons in existing skills (scf-30wn4). `flow-resume` looks for the work on the user's other PCs when nothing is found here, names the PC,
  and offers to open the session. `cross-pc-save-work` has a way on after a refused item: a private repository. `save_work.py push-check` looks
  through all history and open files without printing a found value, and `snapshot` copies uncommitted files into a commit without a branch.
  `test-driven-development` asks for fakes that copy the real program's text, stream and exit code. `skill-authoring` asks for a
  separate "unknown" answer in helpers that say "free" or "safe". flow 0.8.3, cross-pc 0.9.15, sdlc 0.5.16.
- `session-reconcile` compares the open agent sessions of all PCs that Herdr has connected. `reconcile.py scan` lists shared folders, branches,
  tickets and double claims with their evidence, and `check` says whether a ticket, branch or checkout is free before new work starts. The user
  picks the steps, and a duplicate closes only after the other session has picked up its work. `session-fanout` and
  `cross-pc-coordination` point to it (scf-0iwm2). agent-ops 0.8.42, cross-pc 0.9.13.
- `cross-pc-remote-session` starts an agent session on a connected paired PC through Herdr and messages it: it looks for a session in that
  checkout first, puts the whole task into the first message, sends follow-ups only to a session that has stopped, never answers a prompt there, and
  checks the result itself (scf-gpjci). cross-pc 0.9.12.
- `cross-pc-sync archive` keeps a question that was sent after the archived done note, and `cross-pc-share-housekeeping` removes its own
  partial copy after a failed move to another drive (scf-32peb). cross-pc 0.9.10.
- `cross-pc-share-housekeeping` keeps a synced share in order: `share_housekeeping.py check` compares it with the layout, size and age
  limits stored in the share, `tidy` moves a reviewed list of files with SHA-256 and an undo list, `weekly` writes one report per PC and
  archives that PC's own finished threads when the share allows it, `compare` checks that all PCs hold the same files, and `schedule`
  sets up the weekly task. It never deletes a file. `cross-pc-sync archive` (version 7) also moves this PC's replies in threads
  that their sender has archived (scf-f5ue1). cross-pc 0.9.9.
- `session-shutdown` always begins with `session-wrapup`: `shutdown.py arm` takes over the wrap-up that this session began and refuses a folder
  without one, and `wrapup.py start --idle` leaves working sessions alone. `session-wrapup` backs up unfinished work with
  `cross-pc-save-work` and records it (`wrapup.py saved`); `finish` refuses to shut down without that (scf-pkjfa). agent-ops 0.8.37.
- `decide` can show whether Jev changes decisions. `decision_tool.py pick` stores the agent's own choice before the Jev call,
  `receipt --pick` puts it next to Jev's answer and the option that was carried out, and `effect` counts how often Jev
  disagreed and was followed. Receipts are now version 2; `effect` still reads version 1 (scf-lbfyy). decide 0.6.0.
  A receipt names Jev as the decider also when it was overruled, and `effect` counts receipts with another label
  (scf-54jvg). decide 0.6.1.
- `session-shutdown` checks whether another program in a Herdr terminal makes progress. New output, processor time, file
  traffic, or a process that starts or ends holds the shutdown. A program with none of these for the stale time, such
  as an idle server, no longer keeps the PC on, and the watcher names it in its log (scf-nk991). agent-ops 0.8.29.
- `session-names` computes a Herdr space's color from its name, so a repository has the same color on every PC: `names.py colors`, and
  `apply` after it renamed a space. A small mod sets the colors in the open window. `session-fanout` colors its new spaces, and
  Synth Term groups, by their name too. Both skills use Synth Mux before Herdr (scf-ac1lt). agent-ops 0.8.28.
  `names.py colors <id>` colors only those spaces. `apply` and `session-fanout` use that, so a color picked by hand stays on the
  other spaces, and both work with the window that is open (scf-g5obt). agent-ops 0.8.30.
- `session-shutdown`: one watcher session per PC wraps up each Claude Code session once it is idle or stale, then writes and stores the
  summary and shuts Windows down (`shutdown.py arm`, `next`, `stand-in`, `finish`, `cancel`). Any input during the countdown stops it,
  no program is forced to close, and an armed shutdown works once. `session-wrapup` accepts sessions that join later (scf-3oqic).
  agent-ops 0.8.26.
- `session-store` keeps exported chats, `session-wrapup` folders and session ids of every PC in the private `session-logs` folder of
  the synced share, and finds them there: `store.py exports`, `wrapup`, `ids` and `find`. Dry run by default; originals stay.
  `session-wrapup`, `session-fanout` and `export-chat` point to it (scf-i3l3r). agent-ops 0.8.20.
- `session-wrapup` is the counterpart of `session-fanout`: it asks each running Claude Code session on this PC to pause and write a
  work log, closes the finished ones through `session-restart`, closes the Herdr spaces that then hold only idle shells
  (`spaces.py`), and writes one private summary with open work, questions,
  unsaved changes and resume commands. A session without a complete log, or one that waits for the user, stays open
  (scf-fwdgt). agent-ops 0.8.17.
- `session-fanout` and `session-wrapup` save the id of every session in `~/.claude/session-orchestrator/sessions.jsonl`.
  `fanout.py saved` lists them with the command that reopens each one, and a fan-out plan can reopen saved Claude Code and Codex
  conversations with `"resume"`. `fanout.py herdr` also works when the open window is Synth Mux (scf-fwdgt).
- `session-names` names a tab and its session `<project>-<topic>`, for example `gallery-crop-fix`, because lists of sessions
  don't show the space. `names.py list` reports a tab whose first word doesn't fit its repository; a usual short name is
  still accepted (scf-eag8g). agent-ops 0.8.16.
- `session-restart` restarts or closes open Claude Code sessions in Herdr, each one after its turn has ended, so they pick up
  new plugins, MCP servers and Claude Code versions. Its script types `/exit` and Claude's own resume command into the same
  terminal and checks that the same conversation is back in a new process. It is a dry run without `--apply`, keeps drafts,
  leaves questions to the user, stops background work only when it is named, and never kills a process. `session-fanout` and
  `session-watch` point to it (scf-v6u6n). agent-ops 0.8.15.
- `memory-watch` tells an agent when enough RAM and Windows commit memory are free for a heavy job: one reading per tick of a
  loop, or a wait that ends after several free readings in a row. A value it can't read never counts as free, and it never
  ends a program or starts the job by itself (scf-ht10s). agent-ops 0.8.14.
- `cross-pc-update-checkouts` says to pass `--only` for each approved row whenever a row is left out, also when a session's
  answer took it out, because `apply` alone updates every row. It also tells a crash from exit code 1, and says how long
  to wait after an `apply` that was cut off (scf-t1pru). cross-pc 0.9.3.
- `cross-pc-update-checkouts` tells the agent to run `check` and `apply` in the background and wait for them, to ask the
  running sessions before the user decides, and what to do with a stale row, a half-done checkout and the undo commands.
  Its plugin copy named the plan file `sdlc:plan.json`: the sync no longer rewrites a file name such as `/plan.json` into
  a command name (scf-2wutf). cross-pc 0.9.2.
- `session-names` holds one naming rule for Herdr spaces, tabs and agent sessions: a space is the repository's current GitHub
  name, and a tab and its session share one name for the work. Its script lists this PC's names, renames the chosen ones by
  id after saving an undo plan, and reads the result back. `session-fanout`, `session-watch` and `cross-pc-move-sessions` point to
  it (scf-6y1pq). agent-ops 0.8.13, cross-pc 0.9.1.
- `cross-pc-update-checkouts` has an `apply` command. `check --plan-out` saves the safe rows and prints an approval code;
  `apply` needs both and fast-forwards only those rows, on this PC and its peers. A row whose commits, branch, changed files
  or sessions differ from the plan is left alone. Then a fresh check reports each checkout as updated, skipped, failed or
  unchecked. `fast-forward` now names this as the only way to run `apply` on a peer (scf-8kkec). `fast-forward` gives
  a merge or branch switch 30 minutes, not one, so a large update isn't stopped halfway. cross-pc 0.9.0, git 0.5.11.
- `cross-pc-update-checkouts` checks every configured PC and prints one table: each checkout as current, safe to update,
  needing a person with the reason, skipped because an agent session works there, or not checked. It fetches and updates
  nothing else. A PC that can't be reached or a failed fetch is never counted as current (scf-51tlq). cross-pc 0.8.0.
- `cross-pc-move-sessions` moves all open agent sessions from this PC to paired PCs and closes them here. It shows what
  exists only on this PC, parks busy sessions, copies and resumes each Claude Code session, briefs new ones for other
  harnesses, and closes an original only after the moved session has answered (scf-ydkp3). The steps for one session in
  `cross-pc-handoff` now say which folder and file to use, name the lookups on the peer, and compare every copied file
  (scf-nca4d). cross-pc 0.7.0.
- `session-watch` has `wait --stopped [names]`: it returns when a session that was working has finished, asks something or
  has closed, and stayed so for 30 seconds. Plain `wait` is unchanged. The skill also says not to describe the pages of a
  dialog that can't be seen, and `session-fanout` says how to move a running tab to another Herdr space (scf-ncp2s).
  agent-ops 0.8.7.
- `flow-review-sessions` reviews each old agent session on this PC once, decides with evidence whether it was finished,
  and keeps its open items in a local index. A hash of the conversation prevents a second review until the session
  changes. It files only what the user picks. It shares `flow-resume`'s reader, whose output is unchanged (scf-p27e4).
  flow 0.7.0.
- `cross-pc-save-work` has a `restore` command. It verifies a saved set, prints every step, and with `--apply` rebuilds it
  in new branches and worktrees. An existing branch name or path refuses the restore before anything is written, and tracker
  lines are listed, not imported. Saved manifests name this command instead of git commands. `verify` also checks the
  manifest's file names, branch names, commit ids and hashes before git uses them (scf-1ke3e). cross-pc 0.6.0.
- `repo-inventory` reads a peer that doesn't have the skill: an `ssh_python` entry in the config names that peer's
  Python, and the script goes over ssh stdin, so nothing is written there. A link or folder that can't be read is now
  skipped and reported, and no longer stops the snapshot (scf-nk8be). cross-pc 0.5.15.

### Changed

- `cross-pc-handoff` says what to do when no session on the other PC can pick the work up: tell the user, offer to start one with
  `cross-pc-remote-session`, and don't wait. An automatic reply is never a pickup. `subagent-review` proves the Cursor sign-in with a command that
  makes no model call before a live run, for the older and the merged CLI. cross-pc 0.9.19.
- `cross-pc-remote-session` sends nothing when the message file is missing, unreadable or blank. It also keeps Git Bash from rewriting paths in the
  message, uses a new file per message, and says what a time limit after a send, a task left unsent in the input line, and `done` versus `finished`
  mean. A test runs the send block with a stand-in for `hc` (scf-1a6sj). cross-pc 0.9.18.
- `systematic-debugging` ties a sign-in, a reinstall or a bug report to the failing command's own error text and version, not to what
  another command said. `fast-forward` compares an existing `.venv`'s Python with the project's minimum after an update (scf-xkqgi).
  sdlc 0.5.18, git 0.5.14.
- `flow-tracks` looks for a newer handoff note before it lists another PC's work as open or waiting, and `session-fanout` checks
  sign-ins and limits before it proposes a session that needs them (scf-5ld0o). flow 0.8.2, agent-ops 0.8.41.
- The review agents, commands and `subagent-review` know the MCP server `synth-agent-swarm` and its older name `synthet-agent-swarm`, and
  the setup guides register `synth-agent-mail` and `synth-agent-swarm` and say to rename an older entry. `check_mcp_config.py` accepts
  `synth-agent-mail`, `synth-agent-flow` and `synth-agent-swarm` as write-capable servers (scf-6y9o5). cross-pc 0.9.11,
  dev-tools 0.5.15, sdlc 0.5.15.
- The spec workflow has four stricter checks, adapted from Liatrio's Spec-Driven Development Workflow. `/clarify` always asks who may
  approve, where something runs, whether it may act, which system is the source of truth and which access it gets. `/tasks` wants a
  visible result per task group and no vague verification. `/analyze` warns when only the happy path is verified.
  `validate-implementation` fails when a core file changed that no criterion covers (scf-h476x). sdlc 0.5.14.
- The installer of the permission gate's hooks (`infra/jev/scripts/install.ps1`) only adds the two hooks to Claude Code's settings. It no
  longer registers the dropped MCP server `jev-engineering` in the clients, and it writes no instructions for that server's tools. The
  prompt hook doesn't name them either. `rollback` still takes older installations back (scf-gqc1k).
- The skills know the wiki and Jev MCP servers under their new names, `synth-agent-wiki` and `jev-mcp`, and under the older ones,
  `llmwiki-ro-core` and `jev-rw-systemone`. Either name is enough, so PCs can switch their client entries one after the other.
  `check_mcp_config.py` accepts the new names, `everypixel-mcp` included, and checks their access class (scf-4j7hu).
- `decide` no longer uses the dropped server `jev-engineering` (`jev_assess_risk`, `jev_decide`, `jev_route_task`,
  `jev_select_context`). Whether an action may run is not a Jev question: hooks, permission rules, the hard limits and the user
  decide it (scf-4j7hu). decide 0.7.0, flow 0.8.1, knowledge 0.5.4.
- `git-and-diff-workflows` says to check for a background Windows session before it asks for a new `gh` login: a session that was
  started over SSH may not be able to read a saved login that is fine (scf-ma1dt). dev-tools 0.5.14.
- MCP across clients: `mcp-server-design` asks for a stable tool list, safe repeated calls and workflows that need only tools and
  plain text. The multi-harness MCP guide has a table for moving a server entry between seven clients. `agent-setup` and
  `threat-modeling-agentic-tools` cover approval in `codex exec`, MCP servers that Codex agents inherit and the auth status (scf-p8dj7).
  dev-tools 0.5.11, agent-ops 0.8.36, sdlc 0.5.13.
- Antigravity and MCP: `mcp-server-design` adds text beside structured results, server names without spaces and the default timeouts;
  `agent-setup` asks for one real read-only tool call per client and removal of unused entries; `centralized-permissions` lists the
  `mcp(...)` rule forms. The multi-harness MCP guide now has the project scope and `cwd` of `agy` right (scf-dfq44).
  dev-tools 0.5.10, agent-ops 0.8.35.
- `mcp-server-design` covers MCP 2026-07-28 (state behind handles, `server/discover`, asking the user through results, deprecated
  features), local HTTP and stdio servers, and the text limits of clients. `agent-setup` covers entries of the same name when a
  server moves from `command` to `url`, and header helpers. `threat-modeling-agentic-tools` covers headless runs on untrusted
  code (scf-sq2pz). dev-tools 0.5.9, agent-ops 0.8.34, sdlc 0.5.12.
- `app-icons` lists the current product names and marks: Synth Photo, Synth Photo Engine, Synth Photo Gallery and Synth Video Gallery
  replace the retired letter marks. It also states the one limit for the 32 px drawing, x/y 192..832 (vault-fnhve). dev-tools 0.5.12.
  Two examples and the old name of Synth Agent Wiki are corrected (vault-ndtfc). dev-tools 0.5.13.
- `app-icons` draws the 24 px icon sharp: it shows the 32 px drawing pixel for pixel with a narrower margin instead of scaling it.
  Icons must now also differ at 24 and 32 px and when mirrored. Copied from synth-brand c36bdc3 (vault-cy0bo). dev-tools 0.5.8.
- `cross-pc-update-checkouts` says not to run `apply` when no row is approved, which rows a session that was started by the
  question can hold back and not to repeat the question then, and that only agents with a recorded folder are skipped in
  their own checkout (scf-tf9nj). cross-pc 0.9.8.
- `cross-pc-update-checkouts` treats a live ticket claim in a checkout's agent-flow tracker as a working session: `check` lists
  the checkout as `skipped` and names the ticket, and `apply` leaves the row alone when a claim appeared after the plan. The
  check after an update no longer fetches checkouts that `apply` left alone (scf-2vl73). cross-pc 0.9.7.
- `session-names` leaves the name of a space that holds several repositories, because any one name would be wrong for the
  other tabs. It names the repositories and offers to move tabs out. It also leaves a tab or space without a repository,
  such as a shell in the home folder (scf-lqsln). agent-ops 0.8.22.
- `fast-forward` doesn't fetch when the setting `remote.origin.fetch` writes to local tags or branches, because `--prune` would
  delete those that exist only here. The row names the setting. `cross-pc-update-checkouts` says that the local default
  branch is missing, where it gave the reason "on topic ()" (scf-vr97e). git 0.5.13, cross-pc 0.9.6.
- `fast-forward --gh` counts a branch as merged only when its pull request was merged into the default branch. Before, a pull
  request into another feature branch was enough for a `switch` row. `apply` now reads the evidence with the plan's
  `--timeout`, so a slow ticket rehearsal isn't refused as changed. `cross-pc-update-checkouts` passes that limit on and
  still refuses `--plan-out` with `--gh` (scf-sugts). git 0.5.12, cross-pc 0.9.5.
- `cross-pc-update-checkouts` refuses a `fast_forward.py` that is too old, before it contacts any PC. It names the copy that it
  found, other copies, and the git plugin that brings a current one. Before, a PC without that plugin used an old copy from
  the user's skills folder: `apply` crashed, and `check` fetched in a way that can delete local-only tags (scf-64x6m).
  cross-pc 0.9.4.
- `app-icons` matches synth-brand again. `render_icons.py --macos` writes a macOS `.icns` and PNGs on Apple's smaller icon
  plate, and `--check` rejects macOS files that use the family plate. The skill no longer says to link `favicon.svg`, and
  the list of fleet marks is current (scf-bljdq). dev-tools 0.5.7.
- A generated agent without a shell tool now has none in Codex either: its file sets `features.shell_tool = false`. A
  `read_only` agent stays without shell and edit tools in Antigravity even when its `tools:` list names them.
  `session-option-reviewer` sets `readonly: true` for Cursor, which has no per-agent tool list (scf-p61bg). agent-ops 0.8.12.
- `fast-forward` and `cross-pc-update-checkouts` no longer delete tags that exist only locally when git's `pruneTags` is set.
  For a branch that stays checked out they now say why: not merged, uncommitted changes, or the default branch is checked
  out in another worktree (scf-opzzj). git 0.5.10, cross-pc 0.8.1.
- `decide-review` and `decide-investigate` use Opus at `xhigh` effort for plan reviews and policy decisions, not Fable
  (scf-c849m). decide 0.5.6.
- Antigravity 1.6 and Gemini 4 (scf-yzwfy). Generated agents use Antigravity's own tool names, and a read-only agent gets no
  shell, edit or MCP tool. The permission gate answers `auto_approve`, so an approved command no longer prompts; the rendered
  rules drop Claude's `:*` suffix, and repeating regex grants are removed. The global rule is written once, to
  `~/.gemini/GEMINI.md`, and an unedited second copy is deleted on the next install. Antigravity's own MCP fields are kept.
  The harness registry lists `agy acp` and all six hook events. `judge-panel` takes `--model` for `agy` and sends large
  Windows prompts through stdin. The external review agents call `swarm_search` and `swarm_run`.
- `decide-investigate`, `decide-review` and the global instructions name Antigravity's tools (`invoke_subagent`,
  `send_message`, `ask_question`) and model tiers next to the Claude Code ones. `subagent-review` also names
  `gemini-4-hydrogen-medium` (scf-hhq4g). decide 0.5.7.
- Lessons from a Herdr session review (scf-xisrw). `cross-pc-message`: clear an agent-mail backlog before starting several
  sessions, because each new session gets all of it and the `Stop` hook adds a turn. `session-fanout`'s Herdr page: review
  and tidy Codex, Grok and Pi tabs (`hc ls --all`, the Codex session index, `keep --off` before `kill`). `move-session`:
  check each moved tab's `cwd`. `windows-agent-tooling`: Git Bash's `/tmp` isn't Windows Python's, and Grok tabs opened
  before a self-update stop confirming prompts. agent-ops 0.8.10, cross-pc 0.6.2, dev-tools 0.5.6.
- `flow-review-sessions` compares a ticket with the published tracker before calling it open, sends incomplete batches back,
  and drops items another session has. `verification-before-completion` compares what a check covered with the claim.
  `session-fanout`'s steps for moving a Herdr tab say how to tell which project a tab belongs to, and to compare every
  terminal before and after (scf-jnzd1). agent-ops 0.8.9, flow 0.7.3, sdlc 0.5.11.
- `session-fanout`'s Herdr page has checked steps for running a UI command, such as `/reload-plugins`, in other open sessions
  when the user asks; `session-watch` and the plugin-update page point to it. Answering for the user stays forbidden. The
  agent-flow provider page says to publish only the ticket rows that changed, and what to do when the private-name list is
  missing (scf-bpmwj). agent-ops 0.8.8, cross-pc 0.6.1.
- `session-fanout` groups tabs by project instead of by theme. Its prompts tell a session to carry on after the plan when
  the user allowed that, and the closing text fits every scope. `lesson-to-skill` finds the repository that owns a skill,
  and looks for the same lesson in other sessions, before it proposes one (scf-f1h2a, scf-a7czx). agent-ops 0.8.6,
  flow 0.7.2, sdlc 0.5.10.
- `/check-subagents`, `/run-codex-review` and `/run-subagent-review` call `swarm_search` and `swarm_run` instead of the old
  `detect_subagents` and `run_subagent`, and name the Antigravity row `agy` (scf-yzwfy).
- `centralized-permissions` says how to allow Antigravity MCP tools: list the read-only tools, and add them again after
  `manage_permissions apply`, which replaces the allow list. It used to advise mirroring them in `permission-policy.json`,
  which writes them as shell commands (scf-19qaq). agent-ops 0.8.25.
- `session-fanout` asks at the pick how far the sessions may go, and checks the user's ask rules before it writes the
  prompts. The flow skills report finished results before they open a question dialog. `flow-review-sessions` no longer
  offers an item that an open ticket already tracks (scf-9lm0i). flow 0.7.1, agent-ops 0.8.5.
- `skill-authoring` changes a skill's frontmatter first, as one whole-block edit, and checks what was saved after a refused
  edit (scf-spf39). sdlc 0.5.9.
- `llm-wiki` lists the steps that turn an ingested note into searchable claims, with the errors each step can give, and names
  the option that shows unreviewed claims (scf-1pzfa).
- `windows-agent-tooling` says where an administrator's SSH key goes on Windows, and what to keep when adding one
  (scf-z42dy). dev-tools 0.5.5.
- `session-watch` on a timer writes one line when nothing changed. It also says what to check before waiting again, and
  to look for the timer after a resume (scf-aalni). agent-ops 0.8.3.
- `fast-forward` has a `tracker-ff` row for a checkout that is behind and whose only tracked change is the agent-flow
  ticket snapshot. The plan rehearses the import on a copy and stops for a person when ticket content would be lost.
  Apply backs up the snapshot and database, merges both sides' tickets and compares every ticket (scf-7pk2i). git 0.5.9.
- `flow-tracks` compares a ticket with the copies on paired PCs before it lists the ticket as waiting on the user, so
  work already closed on another PC isn't handed back to them. flow 0.6.10.
- The shared global instructions tell every agent to use the question dialog for approvals and for any closing question
  that expects a yes/no or a pick from a few options. Skills said this only while they were loaded (scf-mxwr9).
- `agent_setup.py` leaves plugin-shipped skills, commands and agents to the Claude Code plugins: no copy under
  `~/.claude`, and deletes for unedited copies it wrote. Other harnesses keep flat copies, taken from the owning
  repository's checkout for `external` skills. Projects get no new copy of a plugin-shipped skill. `apply` refuses to
  delete a copy its plugin can't replace yet. An edit merged with a library update is kept by later updates and never
  planned as a delete (scf-cq2oq).
- The flow skills look for an earlier answer in a ticket's newest notes before they ask the user to approve or decide
  something on it. `cross-pc-coordination` has a tested way to update installed plugins on paired PCs
  (`references/plugin-update.md`). `cross-pc-message` describes the mail hook and the same-PC session tools as they are
  now (scf-s7xie). flow 0.6.9, cross-pc 0.5.10.
- Instruction files have one shared source: the template's `CLAUDE.md` imports `AGENTS.md`, which now holds the
  backlog, architecture and permission text once. The always-on `karpathy-coding` rule is three lines in `sdlc-core`;
  the `karpathy-guidelines` skill stays. fff and Graphify setup moved to `docs/guides/optional-search-mcp.md`.
  `agent_setup.py` no longer writes "commands were not detected", and `detect_commands.py` recognises a single .NET
  solution. sdlc 0.5.7.
- The flow skills read the whole review before they merge, and no script merges on the approval status alone.
  `cross-pc-handoff` has steps for moving a Claude session with its history to another PC
  (`references/move-session.md`). flow 0.6.10, cross-pc 0.5.13 (scf-oih65).
- `cross-pc-ssh` tests a peer at its Tailscale address when the alias times out, with the pinned host key still checked.
  cross-pc 0.5.12 (scf-8fyuw, scf-ri718).
- Four skill lessons: `merge-pr`, `ship-pr` and `bg-status` check git-ignored files before a worktree is removed;
  `skill-authoring` and `lesson-to-skill` run the eval fixtures and tests, and `skill-authoring` covers a plugin version
  conflict between two PRs; `cross-pc-message` reads the thread before a reply. git 0.5.7, agent-ops 0.8.2, sdlc 0.5.8
  (scf-iydu4).
- The confirmation rule accepts the owner's standing instructions for side-effecting operations they name. Destructive
  operations still always need confirmation.
- Skills: `fast-forward` explains how to update a checkout whose only change is the agent-flow snapshot without losing
  tickets, and to publish tracker changes before updating checkouts. `cross-pc-ssh` covers private repositories a peer
  can't fetch over ssh. `session-fanout` explains Herdr's "Add a machine" list. Plugins: git 0.5.8, cross-pc 0.5.14,
  agent-ops 0.8.4. (scf-nooyb)

### Added

- `cross-pc-save-work` skill: save a checkout's unfinished work (unpushed branches, uncommitted and untracked
  files, stashes, unpublished tracker lines) to the shared folder as git bundles and binary patches with
  `SHA256SUMS` and a manifest. `scripts/save_work.py` scans, packs without changing the checkout, and verifies
  every item in a temporary clone; the set goes to `private/backups/git/` or, with a peer named, a cross-pc-sync
  package (scf-xu7o6).

- `session-watch` and `session-recommend`, the Observe and Recommend modes of a session orchestrator for Claude Code
  sessions in Synth Term. `watch.py` lists live sessions with their run state and what they wait for, from Claude
  Code's session files, waits for the next question and checks that the user is idle before any click.
  `recommend.py` classifies a waiting question (permission and trust prompts, persistent options, hard-risk words and
  free text go to the user), builds a bounded, redacted evidence packet, checks the rows of the new read-only
  `session-option-reviewer` agent and Jev's pick, discards stale results and journals digests only. Neither skill
  has a write path: the user answers in the tab. `sync_assistant_trees.py` can now ship an agent in a family other
  than sdlc (`AGENT_FAMILIES`). agent-ops 0.7.0.
- The session skills work in Herdr through its command line (scf-z3ry1). `session-fanout` opens a checked plan there with
  `fanout.py herdr`, behind the user's current tab. `session-watch` finds a session's tab by process (`status --herdr`),
  reads its screen as text (`read`) and brings it forward when the user is idle (`show`). `session-recommend` reads the
  question that way, without a screenshot. They still never type an answer. agent-ops 0.8.0.
- `fanout.py verify` refuses a JSON file that isn't a plan or lists no sessions, instead of a traceback or a pass
  (scf-ewyba). agent-ops 0.7.3.
- `flow-tracks` reads a blocked ticket's newest notes before it lists the ticket as waiting on the user, so a decision
  recorded after the block isn't asked for again. `session-fanout` says how to check a paired PC
  (`find_peer_session.py`, and `fetch_inbox` with a limit above the unread count) and to name the repository in `gh` calls (scf-8o1bm).
  flow 0.6.8, agent-ops 0.7.2.
- `session-fanout` can open its sessions in Herdr, one space per group (`references/herdr.md`), and `fanout.py verify`
  accepts the plan file, so it needs no Synth Term layout. It now searches shared notes of any age for each ticket id,
  names only files that exist in a prompt, and reports the first session that stops (scf-hkbj6). agent-ops 0.7.1.
- `session-fanout` says how to check that a "ready" ticket is still open: search the repository's pull requests, in any
  state, for the ticket id (scf-les67). agent-ops 0.8.1.
- `session-fanout`: starts several Claude Code sessions for unfinished work, one per repository. It drops work that a live
  session, a tracker claim or a paired PC already has, lets the user pick, writes a prompt per session and opens them as
  named, grouped tabs from one Synth Term layout file. `scripts/fanout.py` checks the plan, writes, opens and removes the
  layout, verifies that each session got its whole prompt, and lists running sessions. agent-ops 0.6.0.
- `scripts/scrub_tracker_snapshot.py` replaces private names (PCs, private repositories, local paths) in an exported
  agent-flow snapshot with neutral wording, and `--check` exits 1 when one is left. The name list stays outside the
  repository. Steps: `.agent/backlog/providers/agent-flow.md`.
- `flow-retro` also lists conflicts (both sides cited) and ambiguities (each reading named), and proposes a resolution
  for every open item before it asks once what to file. The retro note gains a conflicts section and a resolution
  column. flow 0.6.3.
- Permission policy: `native.claude` gives Claude Code its own `ask`, `deny` and `deny_read` entries on top of the shared
  lists, so narrow push and `curl` prompts, `git -C` rules and `//**/` secret paths survive `manage_permissions apply`.
  Rules for the other harnesses are unchanged. Claude Code no longer asks before `gh pr create`.
- `/ship-pr` runs the full delivery cycle. With no PR yet, it commits the intended files on a branch, scans
  everything the PR would add, pushes and opens the PR; then, as before, it waits for CI, fixes failures and merges.
  It ends with a fast-forward of the local default branch. Before merging it now also stops for a missing review
  or ticket approval, as `/merge-pr` does. git 0.5.4.

- Family plugins (skill-plugins T-2): each live library skill names a `family`, or an `external` `{repo, source}` when another repo owns it. `sync_assistant_trees.py` generates `plugins/<family>` for every family: names lose the family prefix (`decide` becomes `/decide:resolve`), and skill, command and `../<id>/` references are rewritten from the library. `sdlc` also carries the framework commands and the review agents, except the swarm-owned ones. Every plugin keeps its own version, and a test fails when a plugin's files change without a version bump. The family field does not change what the installer delivers (that is T-3).

- `flow-recap` (`/flow:recap`): tells a returning user what happened in this conversation: what they asked, what
  got done and its evidence, who decided what, what went wrong and what waits on them. Read-only; it recommends no
  next step and writes no tasks or tickets. flow 0.5.5.

- `flow-tracks` counts a Claude Code session for every repository it worked in, not only the one it ended in, and for
  worktrees that were since removed. One odd session file no longer stops the recap, and the digest says how many
  scripted or untitled sessions were left out and which session folders no longer exist. flow 0.5.8.

- `flow-tracks` lists the project's recent interactive Claude Code sessions (title, date, branch and linked PRs, never
  the conversation) and chats exported to the checkout's root folder. It also reads every separate clone of a
  repository, so work that exists only in a second clone is counted; before, it was dropped without notice. flow 0.5.7.

- `flow-tracks` (`/flow:tracks`): recaps recent work in the current project, or in all projects when asked: working
  tracks, epics with progress, features in progress, what landed and what waits on the user. It works from any
  subfolder, worktree or workspace folder, with or without a tracker. A bundled read-only collector reads git,
  `gh` and `agent-flow list`, reports worktrees, clones and renamed remotes of a repository once, flags tickets
  whose PR already merged, and names every source it could not read. flow 0.5.6.

- `flow-explain` (`/flow:explain`): spells out what a planned step will do before it runs: the actions in order, what
  changes and who sees it, risks and undo, the check, and what it needs from the user. It looks up the real targets,
  runs nothing from the step, and is never an approval. flow 0.5.9.

- `flow-until` (`/flow:until`): writes a paste-ready condition for Claude Code's `/goal` mode from the pinned goal and
  plan (one end state, checks shown in the transcript, user-owned stops, a turn bound, under 4,000 characters) and
  prints it. Read-only. `VERSION` moves to 0.5.1, which every plugin manifest reads, so installed `flow` plugin
  caches pick it up.

### Changed

- `/merge-pr` and `/ship-pr` read the required checks from rulesets as well as classic branch protection, and no longer
  take a 404 from the classic endpoint to mean that nothing is required. The local gates of `/ship-pr` stop when a
  required check can't report. git 0.5.6.
- Lessons from a retro on 2026-12-16. `verification-before-completion`: a setting that needs a restart is done only
  after a check of the live state, and a lost command result is unknown until you read what it changed. The flow
  interaction rules: a question about an install or update names the version it will really install. flow 0.6.5,
  sdlc 0.5.6.
- `flow-until` asks for end states the run can reach and keep ("review or done") and for checks the available tools can
  satisfy, and says the goal is met once every remaining item names its owner or blocker. `decide` treats a relayed
  owner decision as a claim until its source is checked, and never marks a criterion Verified on a Jev pick or an
  agent's decision. flow 0.6.4, decide 0.5.5.
- `flow-loop` shows the whole diff in the chat, in parts when it's long, and waits for a yes before a push when the
  user asked to see it first. A summary, a file list or a command to run no longer counts. flow 0.6.2.
- Skills that stop for the user ask in the question dialog (`AskUserQuestion`; Cursor: `AskQuestion`) and then run
  the step themselves. The changed skills no longer hand over a command or ask for a typed "merge", except
  `remote-build` for an install that would end its own session. Waits for CI and jobs use a
  background run that wakes the session. `flow-loop` and `flow-next` merge a clean PR without a stop when the user
  has a standing merge rule or the list showed the merge when they started it. Force-push is never offered. The shared rules are in
  `flow-loop/references/interaction-rules.md`. flow 0.6.0, git 0.5.5, decide 0.5.4, sdlc 0.5.4, agent-ops 0.5.8,
  cross-pc 0.5.5, dev-tools 0.5.3.
- Seeded `.claude/settings.json` denies force pushes, and reading or editing `.env`, `.env.*` (except
  `.env.example`) and `secrets.json`. `settings.write.example.json` has the same deny rules and lists the `gh pr`
  subcommands it allows, so it no longer approves `gh pr merge` or `gh pr close`.
- `/mine` compares candidates with the current default branch instead of the checkout, and names the search behind every
  "not found". sdlc 0.5.5.
- `/audit-instructions` sorts hard rules into deny rule, hook, CI check or judgment. `/decompose` keeps parallel
  subtasks off the same files. `/pr-ready` reports decisions made and how to revert. `test-driven-development` adds
  differential and property tests. sdlc 0.5.3.
- `hook-loopback-safety`: Claude Code `Stop` hook exit codes. `centralized-permissions`: a narrow allow rule is
  applied before the auto-mode classifier. agent-ops 0.5.7.
- Permission gate in Cursor: the installer now writes the `version` that Cursor needs to load `hooks.json`, the gate takes
  the folder from `workspace_roots` when `cwd` is empty, and it no longer hooks MCP calls, which it can't judge.
  Cursor's own rules cover those.

- `flow-resume`: a session whose recorded folder can't be found (a renamed or moved checkout) is marked
  `folder missing` in the digest and `project_missing` in `candidates.json`, and its resume command no longer
  changes into that folder. flow 0.5.11.
- `flow-loop`: a command that may raise a permission prompt runs in its own script with a short timeout, never
  bundled with read-only checks. flow 0.5.10.
- `accidental-data-loss-prevention`: look inside a worktree, branch, stash or folder before running or
  recommending its deletion; the description now covers those. agent-ops 0.5.6.
- `cross-pc-sync` v6: asks that write to a database, library or shared config, or that merge, are marked as
  needing the owner's OK on the peer. Publish the v6 manifest to the share before installing. cross-pc 0.5.4.
- `centralized-permissions`: warns that `manage_permissions apply` replaces Claude's whole rule lists, and adds notes
  on `//` path anchors, deny hooks that fail closed, combined short flags and testing rules. agent-ops 0.5.5.
- **Breaking: `/fast-forward` only syncs.** Its land mode (commit, push, PR, merge) moved to `/ship-pr`, so each
  delivery job has one owner: `commit-and-push` stops at the pushed branch, `/ship-pr` runs the whole cycle,
  `/merge-pr` merges a PR that needs no fixes, `/fast-forward` levels the local default branch. The table is in
  `docs/skill-ownership.md`. No skill is renamed.
- Skills: a tracker step only the user may take (approve, close with force, set a status, unblock a
  `needs-human` ticket) goes through `flow_human_action`, an in-session approval dialog, never an `agent-flow`
  command for the user's shell (flow-fix, flow-check, flow-go, flow-status, flow-loop, decide). flow 0.5.4.
- `flow-goal` (`/flow:goal`, shipped in 0.5.1) is renamed `flow-until` (`/flow:until`), so typing `/flow:go` no
  longer autocompletes to two skills. `VERSION` moves to 0.5.2 so installed `flow` plugins pick up the rename.
- **Breaking: the conversation-loop skills are one family, `flow-<verb>`, and also ship as the Claude Code
  plugin `flow` (`/flow:<verb>`).** They keep no state and work from the conversation, earlier transcripts
  and the task list. Renamed: `next-steps` → `flow-status`, `step-by-step` → `flow-loop`, `step-back` →
  `flow-check`, `go` → `flow-go`, `fix-it` → `flow-fix`, `retro` → `flow-retro`, `resume-task` →
  `flow-resume`. New: `flow-next` (do one step, verify, stop) and `flow-plan` (write the plan into the task
  list, no execution). `flow-retro` gains a this-conversation scope that lists open questions, gaps and
  action items and asks before filing anything. The old names are removed, not aliased.
- **Breaking: the agent-flow skill copies are now `task-<verb>`**, matching agent-flow's plugin rename to
  `task` (`/task:<verb>`): `flow-next`, `flow-work`, `flow-plan`, `flow-status`, `flow-loop`, `flow-review`,
  `flow-land` and `flow-complete` become `task-*`, refreshed from agent-flow, plus `task-triage` and
  `task-request-review`.
- `sync_assistant_trees.py` generates `plugins/flow/skills/<verb>` from `.claude/skills/flow-*` (bare
  names, `/flow:<verb>` links) and checks it with `--check`. `build_plugin_manifests.py` writes the `flow`
  plugin manifest and lists it in the marketplace.
- `agent_setup.py`: a library entry with `plugin` set is not installed into `~/.claude/skills`, and an
  earlier copy there is pruned, so Claude doesn't list a plugin skill twice. Old ids stay in the library as
  `pack: retired`, `global: false` entries, so installs remove the old copies.

### Added

- `scripts/skill_inventory.py`: read-only report of every installed skill per harness (Claude Code flat skills, enabled
  plugins and synced skills; Codex; Gemini; Cursor), its source (framework library, repo plugin, repo skill), ledger
  ownership, links, duplicates within a harness and orphans, plus each project's own versus seeded skills (scf-vvmqa).
- `cross-pc-handoff` skill: hand work from this session to a named Claude Code session on a paired PC. It finds
  the session read-only (`scripts/find_peer_session.py` reads `~/.claude/sessions` over SSH), writes one standalone
  brief to the shared folder, pings that session through agent-mail `to_session`, moves tracker ownership and
  reports pickup only from the peer's reply (scf-h2w1k).

- `decide` skill family, replacing `use-jev` and `decide-with-agents`. `decide` is the entry point ("use jev", "you decide",
  "use jev" typed as an answer): it frames open decisions, settles facts by deterministic check, routes the rest, makes
  one batched Jev call and owns the thresholds, hard limits and receipt wording. `decide-classify` labels, triages, ranks
  or tie-breaks many items (rules first, then Jev, actions from a decision table). `decide-investigate` briefs read-only
  sub-agents chosen by task complexity that end with a typed JSON recommendation. `decide-review` approves, rejects or
  escalates a plan, PR, ticket or spec from an independent reviewer's per-criterion JSON verdict, aggregated by rule.
  Thresholds apply to Jev probabilities only, never to self-reported confidence; the swarm stays opt-in behind export
  approval. A stdlib helper, `decide/scripts/decision_tool.py`, checks schemas against the portable strict subset,
  validates replies, tallies votes (strict majority or escalate) and writes receipts.
- `/fast-forward` skill (user-typed only): levels the default branch with `origin` and lands the intended
  tracked changes through a small PR. It fetches, fast-forwards with `--ff-only`, commits explicitly staged
  paths on a branch, pushes without `-u`, and merges pinned to the full SHA under the same all-green gate as
  `/merge-pr`. It ends at 0 ahead, 0 behind and deletes the branch. It never pushes, forces or resets the
  default branch, and leaves untracked files alone. Its sync mode (the default) runs a stdlib harness,
  `scripts/fast_forward.py inventory | plan | apply`: rule-based rows (ff, ff-ref, archive-ff, switch,
  needs-human), apply re-checks the planned evidence, never edits `.git/config` (digest checked) and
  writes a receipt with undo commands.
- `repo-inventory` skill: snapshots every checkout under a projects folder with read-only git (remote
  key, default branch and origin SHA, HEAD, branches with ahead/behind/gone/unpushed, worktrees, dirty
  counts, stashes, merge or rebase in progress), exchanges snapshots through the cross-PC share, over
  ssh or as a digest under 16 KB, compares hosts per repo (exit 1 on drift) and prints a per-host plan
  of safe fetch / fast-forward steps and items that need a human. It never runs the plan. Repos match
  by normalized remote, with an alias map for renamed repos.
- `/build` and `/deploy` skills: `/build` builds the current project for this OS with its own
  procedure and checks each artifact by running it. `/deploy` (user-typed only) installs that build
  on this machine only: the project's own procedure first, else a per-user install folder with a
  backup of the previous version, CLI tools in the user's PATH folder, and desktop shortcuts with new
  icon file names, then reads back the version, shortcut and icon. It stops on running or locked
  targets and never touches MCP registrations, scheduled tasks, settings or PATH. Per-project details
  live in `.agent/deploy.json`.
- `/merge-pr` skill: merges one PR whose CI exists but cannot start (Actions billing, spending limit,
  used-up minutes). It proves that no job ran a step, runs every workflow `run:` step in a clean
  detached worktree on the head commit, requires the review sign-off, and merges pinned to that
  commit. A job that ran and failed sends the PR back to `/ship-pr`. A repository with no CI at all
  (no workflows, no runs, no outside checks on the head commit) is handled here too: it runs the
  project's declared checks in that worktree instead of sending the user to `/ship-pr`. When CI already
  passed on the head commit, `/merge-pr` merges after the same re-checks instead of sending the user to
  `/ship-pr`.
  In every case it reads check runs and commit statuses outside Actions and stops on a failing or
  pending one, stops on `mergeStateStatus` `BLOCKED`, and does at most one infrastructure rerun
  first. Unlike `/ship-pr`, it removes the fresh worktree it made when no step created links in it.
  A mix of passed and not-started runs is its own case (only the not-started workflows are replayed);
  "no CI" also requires the base branch to have no workflows and no checks; and every case waits for
  runs to register after a fresh push.
- `/ship-pr`: when `gh pr checks` returns HTTP 403, watch through the Actions runs API instead. This
  fallback lived only in hand-edited installed copies; those copies are now reviewed adoptions in
  `library.json`, so `agent_setup.py` can update them to the current skill.
- `/ship-pr <n> --no-ci`: for a repository whose CI exists but can't run (for example, Actions stopped
  at a spending limit). It merges only when no failing check ran the project's code, after the one
  infrastructure rerun and a local run on a clean checkout of the head commit, and it reports the
  merge as made without CI. The option is typed per PR and never inferred.
- `/step-back` skill: mid-task check against the contract. It takes the goal, acceptance criteria and
  scope from the agent-flow ticket, spec, backlog item or pinned goal, and gives each criterion a
  Verified, Failed or Unknown verdict with evidence. It maps every change back to a criterion and flags
  drift outside `scope_paths`, then re-plans through `next-steps`.
- `decide-with-agents` skill: settles a decision, research question or plan approval by investigation. It runs independent sub-agents with the model chosen by task complexity (Fable for decisions and reviews, Opus for multi-file analysis, Sonnet for narrow facts), checks what they claim, lets Jev make the final call in one batched request, and writes a provenance receipt. It links to `use-jev` for Jev's thresholds and hard limits.
- agent-flow skills in the global tier: `agent-flow`, `flow-next`, `flow-work`, `flow-complete`, `flow-plan`, `flow-review`, `flow-status`, `flow-land` and `flow-loop`. They apply only in projects with an `.agent-flow/` folder.
- `/ship-pr` skill: takes one PR from open to merged. It fixes CI failures at the root cause, runs the
  steps CI skipped after a failure, waits for green on the exact head commit, then merges and
  verifies. It runs only when the user types it, and it never weakens a check to pass it.
- `agent_setup.py plan --overlay <manifest>`: installs extra user-level skills from a local manifest,
  with the same ledger, receipts and rollback. The manifest and its skills stay outside this library.

- `/constitution` command and spec-layer vocabulary, folded in from agent-sdlc.
- `synthet-repos` skill: maps a task to the public repository that owns it.

- `scripts/ci/check_skill_portability.py`: CI now fails on mismatched skill names, overlong
  descriptions and machine paths. `--deny-file` adds a local list of names to reject.

- `agent_setup.py tracked-retire`: lists tracked copies of retired skills that are safe to remove from a
  repository with no ownership ledger. It changes nothing; removal goes through a normal PR.

### Changed

- `use-jev` and `decide-with-agents` are retired: the library manifest keeps them as tombstones (`pack: retired`,
  `retired_for` `decide` and `decide-investigate`) so installs prune them; `flow-go`, `flow-check` and the decision-making guide
  now point to `decide`. `/use-jev` is gone; its trigger phrases moved to `decide`, except "use Jev to make decision on
  each item", which now goes to `decide-classify`. Content judges are Claude sub-agents by default; other providers' models
  (Codex, Gemini, Cursor) run only through `subagent-review` on request. Image judgments still go to `judge-panel`.
- `cross-pc-messages` is renamed `cross-pc-sync` (v5): the helper is `scripts/cross_pc_sync.py` and
  releases live under the share's `private/guides/cross-pc-sync/v<N>/`. It still reads
  `~/.config/cross-pc-mail.json` and `CROSS_PC_SHARE`. `new` refuses a topic that ends in a date, which
  used to get a second date and split the thread. Every skill that named the old skill or script is updated.
- The `agent-mailbox` skill is renamed `cross-pc-message`. Only the skill changes: the Rust `agent-mail`
  binaries, its MCP server and the synthet-agent-mailbox repo keep their names.
- `cross-pc-sync` and `repo-inventory` look for the share under `Synth Sync` (home, `C:/`, `D:/`) before
  `Resilio Sync`, because the share folder is renamed with the move to Synth Sync. Without `CROSS_PC_SHARE`
  or a config file they would otherwise lose the share.
- `cross-pc-coordination`: `send_message` needs a UUID `message_id`, topics carry no date, and
  `cross_pc_ssh.py status` exiting 2 with "no checkout" means the peer has nothing to receive.
- `commit-and-push`: the leak scan before a public push must block the push. A hit exits non-zero, and
  a warning followed by `scan; git push` is not a gate.
- `test-driven-development`: when a bug writes to the wrong place, the RED run performs that write.
  The test asserts the resolved target before the write, and fixtures stay away from real user state.
- `windows-agent-tooling`: `node -e` escape problems also happen in Git Bash, so use a script file.
- `/next-steps` keeps every open item from its report as an action item in the harness task list, with
  the owner in the title, or as an `A1..An` checklist when there is no task list. `/step-by-step` takes
  its steps from those items. It keeps one item in progress at a time, closes each only after its check
  passes, and loops until no item of its own is pending. It also asks another session with `SendMessage`
  before making a small change in a checkout that session holds.
- `bg-status` finds repositories from `PROJECTS_ROOT` or the current repository, not a fixed path.
- Shorter descriptions for the five longest skills, which reduces listing cost in every harness.
- `use-jev` and `ship-pr` gain refinements first made in installed copies, including a required CI watch before merging.
- `next-steps`, `step-by-step` and `go` no longer loop. All three quote a pinned goal in the user's words,
  and none re-lists, re-checks or re-asks an unchanged item. If nothing has changed they answer in one
  line. `next-steps` gives one next step, and it marks an item as the user's only when nobody else can do
  it. `step-by-step` takes the typed command as the go-ahead for the shown list. It does the items it can,
  waits on running jobs instead of stopping, asks open decisions once at the start, and runs to the end.

### Fixed

- `session-shutdown` copes with a locked screen, on which Windows refuses to shut down. `arm` says so in advance, and `finish` stops before the
  countdown and stays armed (exit 6). With the new option `arm --force-if-locked`, which is off by default and needs the user's yes, it
  forces the shutdown when Windows refuses for that reason, and in no other case (scf-comt2). agent-ops 0.8.40.
- `session-restart` finds the shell of a tab again. It relied on the program that Herdr reports as in front, which is Claude itself in a tab
  where someone typed `claude`, and the first shell in a tab with a longer start command, so it refused every such session. It now
  takes the shell from the process tree, and also checks the options in the command line of Claude itself. `session-shutdown` shares the function
  that reads a command line, now in `session-watch` (scf-ncvaz). agent-ops 0.8.39.
- `bg-status` runs the script in its own folder. The plugin called the copy under `~/.claude/skills`, which is missing for anyone who
  only has the plugin. The portability check now fails when a plugin skill names such a path (scf-k4919). agent-ops 0.8.38.
- The installer no longer writes script paths that don't exist. It turned `~/.claude/skills/<name>/scripts/` into `~/scripts/` in every
  installed copy of `bg-status` and `judge-panel`; it now writes `scripts/`. Copies with the old path still count as unedited (scf-pe4ny).
- The permission gate asks about `rm -f` and `rm -rf` instead of denying them, also when a script only mentions them. The usual
  ways to delete a whole drive or home folder are still denied, such as `rm -rf ~/`, `rm -rf /*` and `rm -r -f /`; rarer ones ask (scf-3swya).
- The permission gate approves a command without a model only when it is proven to only read. Before, options, variables, quotes
  and shell keywords could hide a write or a program start, for example `git diff --output=F`. Only plainly written commands
  pass now. Variables, loops, redirects into files and most PowerShell go to the user, also when they are harmless. Git commands
  also need a repository without settings that start programs, and the model no longer decides about git: `git commit` and `git add`
  go to the user. A repository whose settings, `.git` file or index
  lead to a network share or outside it asks too; other ways to a share are a documented limit. The Claude
  Code hook command now starts under Git Bash, the Codex hook has the right shape, and `--no-jev` turns the model off
  (scf-apevn). agent-ops 0.8.33.
- The global setup no longer copies `github`, `openaiDeveloperDocs` and `jev-engineering` from one tool's user-level MCP settings to
  the others. Only some projects need them, so they came back after they had been removed on purpose. Existing entries stay (scf-8tvk5).
- `session-watch` brings a tab forward in the window that is open, Synth Mux first. Before, `watch.py show` used Herdr's window only
  (scf-ei0xp). agent-ops 0.8.31.
- `session-recommend` says that it can't confirm a question when a status timestamp or session-watch is missing, and leaves
  it to the user, instead of saying that the session moved on or that the question doesn't escalate (scf-9pf3o).
  agent-ops 0.8.23.
- `session-recommend` can journal a question that the user must answer. `journal --prompt` takes the reason from the classify
  verdict and writes digests with no eligible options; before, `journal` needed a packet, which such a question never gets
  (scf-fu1s1). agent-ops 0.8.19.
- `session-recommend` never treats a question as the same one when its status timestamp is missing. Two missing timestamps used
  to match, so an old recommendation could pass as fresh (scf-8lhf2). agent-ops 0.8.18.
- The Gemini review commands and agents pass `antigravity` to `run_subagent`, which rejects `gemini`. `cross-pc-sync`,
  `subagent-review` and `managing-python-dependencies` no longer carry stale notes.
- `flow-resume` reads Claude Code `/export` text files again. Current exports mark assistant turns with `●`, not `⏺`,
  so a whole export was read as one document with no prompts. Prompts, assistant turns and collapsed tool calls are
  now split, status and recap lines dropped, and the project taken from the export's banner. flow 0.6.6.
- `flow-resume` reads Antigravity's own Markdown export (`# Antigravity conversation`) and the same layout titled
  `# Codex conversation`: session id, workspace and time from its header, and turns without the `## Activity` and
  `## Reasoning` sections. It was labelled a Codex export with no id or workspace. `flow-tracks` lists these exports
  too and names the tool that wrote each one. `archive-session-transcripts` records the export names and repeats seen
  across three PCs. flow 0.6.7, knowledge 0.5.3.
- `cross-pc-save-work`: `pack` runs the credential check on changed tracker lines too, on the raw line and on its decoded
  text, and refuses the `tickets` item on a hit. Those lines were packed unchecked. cross-pc 0.5.7 (scf-4oo3p).
- `cross-pc-save-work`: the credential check also finds a token right after an escape such as `\n` in JSON or source text, so
  `pack` refuses that patch or bundle. It was packed before. cross-pc 0.5.8 (scf-jtveu).
- `task-plan` states the framework importer's limits again (`T-n` ids, `T-n` dependencies, exact `AC-n` cells). The
  paragraph was lost when the skill was renamed from `flow-plan`.
- `cross-pc-ssh`: parallel runs no longer crash in the location cache. Each process writes its own temp file,
  and a failed cache write no longer fails the command. The skill now says why an agent on the peer can't fetch
  (expired claude login, codex `workspace-write` without network). `cross-pc-coordination` gives a one-call
  SSH script for fast-forwarding a peer's repos when the owner asks, since each ssh call is its own prompt.
- Python project starter: the seeded `project-ci.yml` now sets up Python 3.11 and installs ruff and pytest
  before linting (the first run used to fail with `ruff: command not found`), and lints only `src` and
  `tests` instead of the copied agent scaffolding. Other stacks' workflows are unchanged.
- `cross-pc-messages` v4: `new --print` no longer crashes on a cp1252 console; `new` and `reply` refuse
  an empty or untitled draft; the skill warns that an unquoted heredoc can mangle a draft. Folds in the
  2026-11-19 agent-mail rollout lessons (agent-mailbox, mail-dispatch: install and upgrade steps never
  edit `policy.json`).
- `/resume-task` no longer marks a session as waiting for a reply when it ends on a harness command
  such as `/export` or `/model`. Those get no reply in the transcript, so the turn before them counts.
  The skill also documents the layout of `candidates.json`.
- `/resume-task` clears a Claude Code session's interrupted flag once the agent replies after the
  interruption, so one early interruption no longer marks the whole session as interrupted.
- Credential checks no longer match hyphenated words that contain `sk-`, which blocked planning.
- `framework-*` aliases point at installed skills instead of keeping a command's relative paths.
- Installed skills no longer nest copies of sibling `SKILL.md` files under `references/shared/`.
- Links that resolve to nothing once installed keep only their label.
- Plans remove files an installed skill no longer ships, if the installer wrote them and they are unedited. Files wait until the installed `SKILL.md` matches, so a held copy keeps what it links to.

### Removed

- The framework no longer carries copies of the agent-flow skills (agent-flow, task-complete, task-land, task-loop,
  task-next, task-plan, task-request-review, task-review, task-status, task-triage, task-work) or their `.agents` and
  `.cursor` mirrors. synthet-agent-flow is their only source: the library already points at its `plugin/skills/`, so
  the installer builds flat copies from that checkout, and without it keeps installed copies as they are. The eval
  fixture that read the framework copies goes too; the plugin text still meets it (scf-kkxwt).
- The aggregate `agent-workflow` Claude plugin: the marketplace lists the family plugins instead, and `.claude/.claude-plugin/plugin.json` is gone. Cursor still installs `.cursor` as one plugin. `flow` 0.5.3 picks up the rewritten cross-family references.

## [0.5.0] — 2026-11-04

### Added

- `/go` skill: takes the recommended options, settles the rest with Jev, works through open items in
  order and reports once. It runs only when the user types it, and it keeps a fixed list of actions
  it never approves. It can merge a PR it opened only when CI is green on that exact commit,
  and a PR already shown to the user in a private repository with no CI after a local check passes.
- `use-jev` skill: hands open decisions and blocked steps to Jev in one batched call, then acts only
  on what Jev clears.
- `app-icons` skill: designs Synth-family icons and favicons, renders every size from vector masters
  and wires web, Gradio, FastAPI, Electron and Expo surfaces.
- `bg-status` skill: a read-only snapshot of background tasks, workers, peer sessions and machine
  resources.

### Changed

- Skill tiers: shared skills install at user level, and repositories keep only their own skills and
  opted-in stack packs. `agent_setup.py plan` retires unmodified, unreferenced repository copies and
  reports collisions with global names. See `docs/skill-tiers.md`.
- `use-jev` is now in the library manifest, so it installs for every harness.
- `release-bump` covers repositories with no tag, changelog reconciliation and sub-package versions.
- `commit-and-push` no longer writes branch-tracking entries: its harness pushes without `-u`, and
  the skill says to use `--no-track`. It also checks repository visibility before a push and
  regenerates generated files in a clean worktree.
- `verification-before-completion` ties CI evidence to the exact commit and checks that a PR is still
  open before pushing to it.
- `windows-agent-tooling` covers `git show <ref>:<path>` in Git Bash, and `agent-setup` explains why
  raw hashes and empty plans don't prove installed copies match.
- Skills gained guidance on shared checkouts, read-only WAL access, Git Bash, native addons, harness
  hooks and adopting a foreign skill tree.

### Fixed

- `commit-and-push` harness: the path list no longer loses the first character of the first path. `_git` stripped the leading space from the `git status --short` output, so a `.agent-flow/...` path came back as `agent-flow/...`.
- NTFS junctions are treated as links on Python 3.11, so a junction is no longer a second project.
- `agent_setup.py rollback` restores the ownership ledger along with the files.
- The Jev hook returns a valid `ask` to Cursor. Cursor rejected the empty response and blocked the
  tool.
- `okf_lint.py` skips git-ignored `_local/` notes by default, so local runs match CI.
- The frontmatter check skips contract checks for generated command and rule aliases, which failed
  in every adopting project.

## [0.4.0] — 2026-10-25

### Added

- Centralized AI agent permission governance control plane with Git-backed hosting in
  `infra/jev/` (46 tracked files), managed via `scripts/manage_permissions.py` (`bootstrap`,
  `sync-infra`, `plan`, `apply`, `rollback`, `audit`, `verify`).
- Cross-harness permission inventory, live telemetry audit, and October 2026 lightweight model
  matrix in `docs/permissions-full-inventory.md` and `docs/centralized-permissions.md`.
- Two-stage T3 auto-permission gate with calibrated per-question Noul thresholds
  (`in_scope >= 0.88`, `local_effects >= 0.80`, `recoverable >= 0.75`) and Tier-2 Coin-Flip
  Adjudication (`0.45 <= min(scores) < threshold`) calling `synthet-agent-swarm decide`.
- Enriched `subagent-review` skill with `swarm_decide` structured decision support and
  synchronous `PATHEXT` discovery (~34ms startup).
- Enforced explicit `--harness` selection across all 5 harnesses in `export-chat` and enriched
  transcript format parsing in `resume-task`.
- Claude Code and Cursor marketplaces for the `agent-workflow` plugin. Manifests point at
  the existing `.claude` and `.cursor` trees and are refreshed by
  `scripts/build_plugin_manifests.py`.

### Fixed

- Antigravity Windows terminal sandbox compatibility: expanded tilde paths in `deny_read`
  rules to absolute Windows paths (`%USERPROFILE%\.ssh`) and enforced
  `allowNonWorkspaceAccess: true` on Windows to eliminate `readonly /: non-absolute file path`.
- Claude Code `PermissionRequest` hook ordering: placed the Jev gate hook (`timeout: 15s`)
  at index 0 ahead of notification hooks.
- Closed T4 regex classification blindspots for `git -C <repo>` and Antigravity brain scratchpad
  paths (`~/.gemini/antigravity-cli/brain/<id>/scratch/`).

### Changed

- `consume` examples use the user Downloads directory and no longer name personal
  filename patterns.

## [0.3.0] — 2026-10-11

### Added

- Explicit multi-harness inventory, reviewed plan, apply, receipt verification and rollback
  for user/global and project agent setups, with ownership tracking and per-file backups.
- A portable library of 55 core and specialist skills, including `resume-task`, transcript
  archiving, native setup, database/container workflows and evaluation panels.
- Generated Antigravity rules and subagents alongside the existing Claude, Cursor and Codex
  assets; preserve each adopted project's canonical source and native sync conversions.
- `/mine`, `/compile-skill`, `/audit-instructions` and expanded decomposition workflows,
  plus `lesson-to-skill` and `autonomous-run-contract` skills.
- Restored the `rust` bootstrap stack (`cargo build` / `cargo test` / `cargo fmt` + clippy),
  including command detection, starter boilerplate, and a lint-router stack.
- Generic `rust-testing` skill for cargo/nextest unit tests beside modules.
- `bootstrap.py --adopt` merges the scaffold into an existing repo without overwriting product
  files; imports project skills from a `.claude/skills` symlink; defaults to `--no-include-ci`.
- Rust command detection uses `./script/clippy` when `script/clippy` or `script/clippy.ps1` exists.

### Fixed

- Portable helpers resolve bundled runtimes from their skill directory; mirror generation
  and comparison exclude Python interpreter caches without relaxing content checks.
- Preserve live harness configuration when applying reviewed additive MCP registrations;
  retain existing credentials, permissions, model settings, hooks and provider packages.
- Restore protected acceptance-verification wording in `pr-ready` and
  `validate-implementation` assets.
- `--adopt --auto-detect` only rewrites commands inside the AGENTS.md scaffold block, so an
  existing engineering guide is not rewritten (for example `cargo test --doc`).
- `--adopt` skips instruction-file pointers (`AGENTS.md` / `CLAUDE.md` / `GEMINI.md` whose
  entire contents are a sibling path such as `.rules`), so Zed-style shared `.rules` files
  are not rewritten.

### Security

- Resume recovery uses explicit profile scope, redacts serialized report fields and rejects
  output inside harness stores or on input transcripts.
- Agent frontmatter validation requires supported model aliases; evaluation panels require
  explicit export authorization, and MCP adapters exclude unsupported literal credentials.

## [0.2.0] — 2026-07-21

### Added

- Compiled skill harnesses (`scripts/harness.py`) for procedural workflows: `release-bump`,
  `commit-and-push`, `eval`, `lint-format-security`, `task-env-package-tools`,
  `search-tool-selection`, `validate-implementation`, and `verification-before-completion`.
- Spec-kit quality gates and a spec-driven task gate in the agent workflow.
- Bootstrap stack boilerplate generator (`--dry-run` / combinatorial coverage retained).
- Skill authoring guidance plus disciplined development skills (TDD, systematic debugging).
- Codex project infrastructure (`.codex/` agents/config) alongside Claude/Cursor mirrors.
- Agent memory metadata, static agent eval fixtures, and an agent export policy validator.
- MCP config examples/validation and starter GitHub workflows seeded by bootstrap.
- Provider-oriented backlog structure and docs; generated agent-assets inventory.

### Changed

- Consolidated duplicate skills and clarified skill conflict resolution / authoring guidance.
- Hardened default Claude permissions and GitHub Actions pin/dependency hygiene.
- Strengthened assistant-tree sync drift detection (directory drift, stale generated files).

### Fixed

- Dropped accidental plop contamination from bootstrap tests.
- Removed conflicting skill-authoring duplicate; normalized inventory drift diagnostics.
- Narrowed subagent eval forbidden-export check; avoided secret-like MCP test fixtures.

### Security

- Reject likely secrets in export validation; tighten secret placeholder allowances.
- Harden bootstrap source enumeration against unintended path inclusion.

## [0.1.0] — 2026-07-04

### Added

- GitHub Actions CI (`.github/workflows/ci.yml`): assistant-tree drift check, OKF docs lint,
  agent frontmatter contract, committed-secrets scan, script compilation, and tests.
- Stdlib CI validators: `scripts/ci/check_agent_frontmatter.py` and `scripts/ci/check_secrets.py`.
- `validate-implementation` skill: per-acceptance-criterion Verified/Failed/Unknown verdicts with
  evidence, separate from merge readiness.
- `release-bump` skill: semver bump rubric with Keep-a-Changelog promotion.
- `commit-and-push` skill: stage, commit, and push workflow with git safety rules (pairs with release-bump).
- Combinatorial bootstrap tests (`tests/test_bootstrap.py`) covering every supported stack.
- `--dry-run` flag for `bootstrap.py`; seeded projects now receive a fresh `CHANGELOG.md`.
- `env.example` documenting the env-var contract pattern.
- `.agent/SKILL_INVENTORY.md` with the frontmatter invariants contract.
- RCA / Failure Log section in `AGENTS.md`; SDD phase-gate map in `docs/ai-workflow/README.md`.
- `requirements-dev.txt` (PyYAML, pytest).
- Thirteen flat CLI tooling skills under `.claude/skills/` with shared references, `search-tool-selection`
  router, `scripts/validate_cli_skills.py`, and optional fff MCP templates in `.mcp.json` /
  `.cursor/mcp.example.json`.
- `install-tiers.md` and `agent-environment.md` references: tiered install order (Tier 0 → Block A →
  Block B → deferred), operator scopes, and Cursor PATH/restart contract for agent shells.
- `VERSION` file at repo root for framework semver tracking.

### Changed

- `/spec` now requires EARS-form acceptance criteria with stable `AC-n` IDs.
- `/pr-ready` (command, workflow, and `pr-ready-hygiene` agent) is an explicit definition-of-done
  gate, referencing `validate-implementation` for spec satisfaction.
- Subagent-review command headings normalized to the `# /<name>` convention.
- `cli-tools-overview` and `install-checklist` skills link install tiers and agent-environment
  references; `validate_cli_skills.py` enforces all six shared reference files.
