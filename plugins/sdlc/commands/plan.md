---
description: "/sdlc:plan — Implementation plan"
capability: "plan agent asset workflow"
side_effect_level: local_write
approval_required: false
requires_tools: "See asset body for tool requirements."
output_schema: "Markdown report or documented command output."
risk_class: medium
---

> **Claude Code:** Same intent as Cursor `/sdlc:plan`. When customizing, keep in sync with `.cursor/commands/plan.md`.

# /sdlc:plan — Implementation plan

Use after a spec exists (or for small tasks, a verbal agreement). Prefer **plan mode** or explicit user approval before large edits. Keep the Spec Kit separation of concerns: the spec states what/why, while this plan records how the approved behavior will be built and verified.

## Inputs

- Approved spec or tight task description.
- Relevant files the user pointed at.

## Output

1. **Goal** — What “done” means.
2. **Files / areas to touch** — Paths or components.
3. **Approach** — Steps in order; call out risky changes.
4. **Constitution check** — Confirm alignment with `AGENTS.md`, `.agent/SAFETY.md`, security rules, package boundaries, and project-specific principles.
5. **Tests** — Failing test stubs to write *before* touching implementation, derived from spec
   acceptance criteria. List the test file paths and the assertion names.
6. **Task breakdown handoff** — Note whether `/sdlc:tasks` is required before implementation; use it for multi-step or multi-agent work.
7. **Rollback / flags** — If feature-flagged or migratory.

## Done when

- Another developer could execute the plan without guessing.
- Failing test stubs are identified and ready to write before implementation begins.
- Test plan maps back to `AC-n` IDs and project conventions.
- Any skipped `/sdlc:tasks` gate is explicitly justified as trivial/single-step work.

## Note

If the user has not approved implementation, **do not** apply code changes until they confirm. Ask for that yes
once in the question dialog (`AskUserQuestion`; Cursor: `AskQuestion`), naming the plan and what it changes. Plan mode has its own approval.
