---
description: "/sdlc:pr-ready — Prepare for pull request"
capability: "pr-ready agent asset workflow"
side_effect_level: remote_write
approval_required: true
requires_tools: "See asset body for tool requirements."
output_schema: "Markdown report or documented command output."
risk_class: medium
---

> **Claude Code:** Same intent as Cursor `/sdlc:pr-ready`. When customizing, keep in sync with `.cursor/commands/pr-ready.md`.

# /sdlc:pr-ready — Prepare for pull request

Use when implementation is complete and you want a merge-ready PR.

This is the **definition-of-done** check: merge readiness (checks green, hygiene, issue linkage).
Spec satisfaction is a separate question — run the `sdlc:validate-implementation` skill first for
per-criterion verification; do not conflate "meets spec" with "mergeable".

## Inputs

- Diff or branch state; **AGENTS.md**; optional issue link.
- Validation report from `sdlc:validate-implementation` if a spec with acceptance criteria exists.
- Optional sanitized JSONL trace artifact; see [`docs/agent-observability.md`](../../docs/agent-observability.md).

## Output

1. **Summary** — User-facing description of the change (not the commit list).
2. **Risk / rollout** — Breaking changes, migrations, config, and how to revert the change.
3. **Decisions** — Choices made without asking the user, each with its reason; say "none" if there were none.
4. **Testing** — Commands run and results.
5. **Trace evidence (optional)** — Link to any sanitized JSONL trace artifact that supports the validation story.
6. **Suggested commit message** — Prefer [Conventional Commits](https://www.conventionalcommits.org/); use skill `git:commit-conventions` if present.
7. **PR description** — Paste-ready Markdown that includes the decisions and how to revert; align with `templates/pull_request_template.md` if the repo uses it.

## Self-review

- Scan diff for **debug code**, **TODOs** that should be issues, and **accidental files**.
- Confirm no secrets or large binaries.

## Definition of done

- Lint/test commands from **AGENTS.md** ran and are green (state actual results; never "probably green").
- Spec ACs are Verified per `sdlc:validate-implementation`, or open Unknowns/Failures are listed explicitly. Only claim the spec is satisfied when **every** AC is Verified.
- Optional trace artifacts are sanitized, referenced by path, and summarized rather than pasted wholesale.
- PR references its backlog item using the selected provider's convention (`Refs <ID>` or `Closes #<N>`); if the provider tracks status, the item is marked review-ready; providers without status fields only need the PR reference.
- No GitHub Projects board/card status is required unless GitHub Projects is the selected provider.
- Diff is clean: no debug code, secrets, large binaries, or unrelated refactors.

## Done when

- Maintainer can open a PR without rewriting the description.

## Optional

- For long-running PR hygiene (comments, CI loops), use a dedicated “babysit PR” skill in your personal skills directory if configured.
