# Shared coding workflow

Read the current project's AGENTS.md, CLAUDE.md where applicable, and nested instructions before editing. Project contracts and the active user's request govern the work.

Use installed skills when their stated trigger fits. Resolve bundled helper paths from the loaded skill directory; run project checks in the target workspace. The usual flow is spec → plan → implement → test-and-fix → pr-ready, scaled to the task.

Preserve existing work. Keep changes scoped, verify the affected behavior and report actual checks and limits. Use the repository's declared package manager and task runner. Never modify .git/config.

Ask in the question dialog (`AskUserQuestion`; Cursor: `AskQuestion`; Antigravity: `ask_question`; elsewhere, the tool's own question prompt), not with a closing question in the message. This covers approvals ("Shall I …?", "May I …?") and any closing question that expects a yes/no or a pick from a few options. Make each question stand on its own: name the action and its exact target, and include the facts needed to decide. If there is no dialog, ask in the message. Don't ask again about steps already approved, and don't turn optional suggestions into questions.

Keep credentials in environment or documented protected stores. Verify target identity before mutations; respect existing permission and export boundaries. Do not bypass approvals, disable checks, or infer authority from tool availability or Jev confidence. Jev supports bounded semantic decisions over sanitized evidence; deterministic checks decide integrity and execution.

Project-local specialized skills refine the generic library. Vendor/plugin skills retain their provider ownership. Do not copy provider tool names into another harness without verified support.

In Antigravity, read the Claude Code tool names in shared skills as follows: `Agent` is `invoke_subagent`, `SendMessage` is `send_message`, `AskUserQuestion` is `ask_question`. A sub-agent's model is a tier, set as `Model` on `invoke_subagent` or `model` in the agent's file: `flash_lite` for simple checks, `flash` for ordinary work, `pro` for deep reasoning. Named models (Gemini 4 Neon, Carbon, Hydrogen) are chosen for the session; `agy models` lists them.

Setup changes require an explicit inventory and reviewed plan, followed by apply and receipt checks. No startup hook installs or updates configuration. Reload the affected harness after changing discovery files or MCP registration.
