# Where each tool keeps its sessions

What `scripts/harvest.py` reads, and the known gaps. These are internal, undocumented formats that change between releases. If a source returns 0 sessions but `--probe` shows the store exists, the format has probably drifted: open one file, compare it with the notes below, and patch the matching `parse_*` function.

`homes()` checks the current user's `~`. To include a Windows profile from WSL,
pass its explicitly authorized path with `--profile-root /mnt/c/Users/<name>`.
Other users' profiles are never discovered automatically.

## Claude Code
- **Path:** `~/.claude/projects/<encoded-cwd>/<session-uuid>.jsonl`. `$CLAUDE_CONFIG_DIR` and `~/.config/claude` are also checked. Subagent logs live under `…/subagents/` and are skipped unless `--include-subagents` is passed.
- **Line format:** one JSON object per line.
  - `type` is `user`, `assistant`, `summary` or `custom-title`.
  - Other fields: `cwd`, `sessionId`, `timestamp`, `isMeta`, `isSidechain`, `isCompactSummary`.
  - `message.content` is a string or a list of blocks: `text`, `tool_use` or `tool_result`.
- **Plans:**
  - The last `TodoWrite` `input.todos[]`, with fields `content` and `status`.
  - `TaskCreate` / `TaskUpdate` calls. The task id is read from the "Task #N created" tool result.
  - `ExitPlanMode` `input.plan`.
- **Exports:** `/export` writes a text transcript. Pass it with `--md`.
  - A three-line banner comes first: `Claude Code v<version>`, the model, then the folder the session ran in, which becomes the project.
  - A prompt starts with `> ` (or `❯ `) at column 0. Assistant text and tool calls start with `●` on Windows and `⏺` on older macOS builds.
  - Indented and `⎿` lines continue the turn. A line ending in `(ctrl+o to expand)` is a collapsed tool call, so it belongs to the assistant.
  - `Referenced file` lines before the first prompt, `✻ … for 1m 2s` status lines and `※ recap` lines are dropped.
  - Tool results are mostly collapsed out of the export, and a pasted earlier export stays inside the prompt that quotes it.

## OpenAI Codex CLI
- **Path:** `$CODEX_HOME` or `~/.codex`, under `sessions/YYYY/MM/DD/rollout-<ts>-<uuid>.jsonl`. `archived_sessions/` is read too.
- **Line format:** `{timestamp, type, payload}`.
  - `session_meta.payload.cwd` gives the project.
  - `response_item` with `payload.type=message` and `role` `user` or `assistant`. The `content[]` entries are `input_text` or `output_text`.
  - `event_msg` with `user_message` or `agent_message` is the fallback when no response items exist.
  - `turn_aborted` means the turn was interrupted.
- **Injected context:** user messages that start with `<environment_context>`, `<user_instructions>` or `# AGENTS.md` are dropped.
- **Plans:** `response_item` with `function_call` and `name=update_plan`. The `arguments` JSON contains `plan[]` with fields `step` and `status`.
- **Legacy files:** older flat lines (no `payload`) and single-JSON `rollout-*.json` files are handled.

## Cursor IDE
- **Path:** the user dir is `~/Library/Application Support/Cursor/User` (macOS), `~/.config/Cursor/User` (Linux) or `%APPDATA%\Cursor\User` (Windows).
- **Global database:** `globalStorage/state.vscdb`, a SQLite database with a `cursorDiskKV` table.
  - `composerData:<composerId>` holds JSON with `name`, `createdAt`/`lastUpdatedAt` (in ms), `fullConversationHeadersOnly[]` (bubble order) and sometimes `todos`. Older builds put messages inline in `conversation[]`.
  - `bubbleId:<composerId>:<bubbleId>` holds one message. `type` is 1 for the user and 2 for the assistant, and the content is in `text`.
- **Project mapping:**
  - `workspaceStorage/<hash>/workspace.json` gives the folder URI.
  - That folder's `state.vscdb` `ItemTable['composer.composerData'].allComposers[]` maps each composer id to its workspace.
- **Locking:** opened with `mode=ro`. If Cursor holds a lock, the DB is copied to a temp dir first.

## Cursor agent transcripts (source `cursor-transcripts`)
- **Path:** `~/.cursor/projects/<workspace-slug>/agent-transcripts/<id>/<id>.jsonl` (older builds: flat `<id>.jsonl`). Written for IDE agent chats.
- **Line format:** `{role, message: {content: [text | tool_use]}}` plus `{type: "turn_ended", status}`. User text is wrapped in `<user_query>` next to injected `<user_info>`, `<rules>`, `<git_status>`… blocks.
- **Project:** the slug is lossy (`D-Projects-my-app`). `slug_to_path` walks the drive to find the folder whose slug matches.
- **Files touched:** `Write`, `StrReplace`, `Delete`, `EditNotebook` inputs (`path`).
- **Dedupe:** the id equals the IDE `composerData` id; the richer of the two sessions is kept.

## cursor-agent (Cursor CLI)
- **Path:** `~/.cursor/chats/<hash>/<id>/store.db`, a SQLite database with `meta` and content-addressed `blobs` tables.
- **Parsing:** best effort only. JSON blobs with a `role` are read; protobuf blobs are skipped. Expect partial coverage.

## Google Antigravity
- **IDE:** `~/.gemini/antigravity/`.
  - Conversations are `conversations/<uuid>.pb`. They are encrypted or compressed and **not readable**.
  - Readable working files are in `brain/<conversation-id>/`: `task.md` (checklist; `[x]` done, `[/]` in progress, `[ ]` open), `implementation_plan.md`, `walkthrough.md`, `*.md.resolved` and `*.metadata.json`.
  - IDE sessions therefore show plan artifacts but no dialogue.
- **CLI (`agy`):** `~/.gemini/antigravity-cli/`. Newer IDE builds also write `~/.gemini/antigravity-ide/brain/`.
  - `conversations/<uuid>.db` (SQLite with protobuf `steps` blobs) is not read.
  - The step log `brain/<id>/.system_generated/logs/transcript_full.jsonl` has one step per line: `{step_index, source, type, status, created_at, content, tool_calls[{name, args}]}`.
    - `USER_EXPLICIT`/`USER_INPUT` is the user. The request is inside `<USER_REQUEST>`; `<ADDITIONAL_METADATA>` and `<USER_SETTINGS_CHANGE>` are injected and dropped.
    - `MODEL`/`PLANNER_RESPONSE` is assistant text plus tool calls (`run_command.CommandLine`, `write_file.Path`, `edit_file.Path`, `read_file.Path`).
    - `MODEL`/`GENERIC` is tool output and `SYSTEM`/`SYSTEM_MESSAGE` is injected context; neither is dialogue.
  - Lines without `step_index` fall back to generic parsing (role from `role`/`type`/`author`/`source`).
- **Project:** steps carry no cwd. It is guessed from absolute paths in tool arguments and `file://` URIs, then collapsed to the git root.
- **Resume:** `agy --conversation <id>` for CLI conversations; IDE conversations are opened in the Agent Manager.
- **Exports:** Antigravity can export a conversation to Markdown (`# Antigravity conversation`, read by `parse_native_export`; see below), and SpecStory (`specstory sync antigravity`) can too. Pass those with `--md` for full dialogue.

## Grok CLI
- **Path:** `$GROK_HOME` or `~/.grok`, under `sessions/<url-encoded-cwd>/<session-id>/`.
- **Files:**
  - `summary.json` is the index: `generated_title`, `session_summary`, `info.cwd`, `created_at`, `last_recap`.
  - `updates.jsonl` is the authoritative ACP log: `params.update.sessionUpdate` is `user_message_chunk` / `agent_message_chunk` (text chunks, concatenated), `tool_call` (`rawInput`, `_meta["x.ai/tool"].{name, kind, read_only}`), `plan` (`entries[]` with `content`/`status`), `turn_completed` (`stop_reason`), `hook_execution`, `session_recap`.
  - `chat_history.jsonl` holds raw model messages (`type` user/assistant/tool_result/reasoning) and is a fallback only.
- **Resume:** `grok --resume <session-id>`. Grok also has a native `/export`; pass such files with `--md`.

## Markdown / text exports
- **Input:** any `.md`, `.markdown` or `.txt` passed with `--md`, plus `<project>/.specstory/history/*.md` for every project found.
- **Speaker markers recognized:**
  - SpecStory: `_**User**_` and `_**Assistant**_`
  - headings: `## User`, `### Assistant`
  - bold labels: `**User:**`
  - plain prefixes: `Human:` and `Assistant:`
  - Claude Code export: `>` and `●` or `⏺`, recognised by its `Claude Code v` banner (see above)
  - A file with no markers is treated as one document.
- **Fenced code:** speaker markers inside ``` fences are content, not turn boundaries.
- **export-chat files** (`# Chat export` header) are parsed by `parse_chat_export`:
  - `- Harness:` sets the tool to `<harness> (export)`; files without it are pre-2026-10-24 exports (Cursor, or Antigravity when tool calls read ``**Tool Call: `name`**``).
  - `- Transcript:` is the session id, `- Workspace:` the project, `- Exported:` the start time, `- Resume:` the native resume command.
  - `**Tool: <name>**` + fenced input blocks are removed from the dialogue; edit-tool inputs (`file_path`, `path`, `Path`, `TargetFile`, apply_patch headers) become files touched.
- **Native Antigravity exports** (`# Antigravity conversation`; the same layout titled `# Codex conversation` is read the same way) are parsed by `parse_native_export`:
  - `- **Conversation ID:**` is the session id, `- **Workspace:**` the project and `- **Exported:**` the start time; the first turn's time is the fallback.
  - `## User (<time>)` and `## Assistant (<time>)` start turns. `## Activity` (a list of tool calls) and `## Reasoning` sections are left out of the dialogue. Headings inside fenced code are content.
- **Look at the content, not the name.** A `.txt` named `…-codex-conversation.txt` was a Claude Code export whose first prompt pasted a Codex conversation, and `…-claude-code-v21347.txt` one that pasted an earlier export. The pasted text stays inside that prompt.
- **Date:** taken from the filename (`2026-10-10_14-30Z-…`), otherwise from mtime.
