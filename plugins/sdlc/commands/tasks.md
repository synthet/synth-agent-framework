---
description: "/sdlc:tasks — Generate implementation tasks from a plan"
capability: "tasks agent asset workflow"
side_effect_level: local_write
approval_required: false
requires_tools: "See asset body for tool requirements."
output_schema: "Markdown report or documented command output."
risk_class: medium
---

> **Claude Code:** Same intent as Cursor `/sdlc:tasks`. When customizing, keep in sync with `.cursor/commands/tasks.md`.

# /sdlc:tasks — Generate implementation tasks from a plan

Use after `/sdlc:spec` and `/sdlc:plan` are approved, before `/sdlc:implement`. This Spec Kit-inspired gate turns a product spec and technical plan into a traceable, ordered task list that another developer or coding agent can execute without reinterpreting requirements.

## Inputs

- Approved spec with stable `AC-n` acceptance criteria.
- Approved implementation plan.
- Relevant backlog item, issue, or project-tracking reference, when available.

## Output

Create an implementation task list with:

1. **Traceability matrix** — Map every `AC-n` to one or more task IDs and planned verification commands.
2. **Task table** — Numbered `T-n` tasks with:
   - owner role or agent role,
   - files / areas to touch,
   - dependency IDs,
   - exact acceptance criteria covered,
   - verification command or evidence.

   Use this header, so backlog providers can import the table without guessing
   (`agent-flow import-tasks tasks.md --spec spec.md` reads it as an epic plus tickets with dependency edges):

   ```markdown
   | ID | Task | Owner role | Files / areas | Depends on | ACs | Verification |
   |----|------|------------|---------------|------------|-----|--------------|
   | T-1 | … | backend | `src/…` | - | AC-1 | `npm test -- …` |
   ```
3. **Execution order** — Group tasks into setup, test-first scaffolding, implementation, integration, validation, and documentation.
   With more than one user-visible behavior, order the work as slices that each work end to end, and use these groups inside a slice.
4. **Parallelization notes** — Identify tasks that can run concurrently and tasks that must stay serialized.
5. **Definition of done** — Checks that must be green before `/sdlc:pr-ready`.

## Task quality rules

- Every `AC-n` from the spec must appear in the traceability matrix.
- Every implementation task must name at least one concrete file/path area or explain why discovery is required.
- Test or validation tasks must precede implementation tasks for the same behavior whenever feasible.
- Every group must end in a result a reviewer can run or see, such as a failing test, a working command or a rendered page. Name that result.
- Verification must name the check and what it shows. A command alone is enough only when its pass or fail proves the criterion.
  Rewrite entries such as “works as expected” or “tested manually”.
- Do not create vague tasks such as “improve UI” or “handle edge cases”; rewrite them as observable work.
- If a task would broaden scope beyond the spec, move it to **Out-of-scope follow-up**.

## Done when

- Another developer can execute the task list in order without guessing.
- No acceptance criterion is orphaned.
- Verification commands or evidence are listed for every acceptance criterion.

Sources: Liatrio's *Spec-Driven Development Workflow* (github.com/liatrio-labs/spec-driven-workflow) for demoable task groups and observable verification.
