---
type: Source-of-Truth Map
title: Canonical Sources
description: Authority map — the single source of truth for each contract, convention, and config in this project.
resource: CANONICAL_SOURCES.md
tags: [docs, governance, authority]
timestamp: 2026-06-16T00:00:00Z
okf_version: 0.1
---

# Canonical sources

Agents and contributors must check this map before inventing API paths, schema names, config keys, or
status values. Fill in the right column as your project grows; the left column is the reusable
question.

| Contract / convention | Source of truth (fill in) |
|-----------------------|---------------------------|
| Public API shape | `<path to API contract / OpenAPI>` |
| Data model / schema | `<path to schema / migrations>` |
| Config keys | `<path to config module / schema>` |
| Status / state enums | `<path to the enum definition>` |
| Domain vocabulary | `<path to a terminology doc>` |
| Build / test / lint commands | [`../AGENTS.md`](../AGENTS.md) |
| Local install (deploy) details | `.agent/deploy.json` in each project, when present; format in [`.claude/skills/deploy/references/recipe.md`](../.claude/skills/deploy/references/recipe.md) |
| Codex project configuration | [`.codex/config.toml`](../.codex/config.toml) and [`.codex/README.md`](../.codex/README.md) |
| Optional file-search MCP (fff) | [fff repo](https://github.com/dmtrKovalenko/fff); template keys `fff-mcp` / `${MCP_PREFIX}-fff` in [`.cursor/mcp.example.json`](../.cursor/mcp.example.json) |
| CLI tooling skills spec | [`.agent/cli-tools-skills-spec.md`](../.agent/cli-tools-skills-spec.md) |
| CLI install tier order | [`.claude/skills/cli-tools-overview/references/install-tiers.md`](../.claude/skills/cli-tools-overview/references/install-tiers.md) |
| Agent CLI environment (PATH, Cursor restart) | [`.claude/skills/cli-tools-overview/references/agent-environment.md`](../.claude/skills/cli-tools-overview/references/agent-environment.md) |
| Agent assets (rules/commands/skills/agents) | [`ai-workflow/README.md`](ai-workflow/README.md) |
| Skill and plugin ownership (which repository owns and ships each skill) | [`skill-ownership.md`](skill-ownership.md) |
| Safety rules | [`../.agent/SAFETY.md`](../.agent/SAFETY.md) |
| Agent harness ids, CLIs, config/hook paths | [`../.agent/harnesses/registry.json`](../.agent/harnesses/registry.json) (contract: [`registry.schema.json`](../.agent/harnesses/registry.schema.json), loader: [`../scripts/harness_registry.py`](../scripts/harness_registry.py)) |
| Wiki conventions | [`WIKI_SCHEMA.md`](WIKI_SCHEMA.md) |

**Rule:** code and the written contract must never disagree. If you change one, change the other in
the same PR (see [`../.agent/workflows/cross_repo_contract_change.md`](../.agent/workflows/cross_repo_contract_change.md)).
