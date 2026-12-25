---
name: agent-setup
description: "Use when inventorying, unifying, installing, synchronizing or replacing local Claude Code, Codex, Cursor or Antigravity skills and MCP setup."
capability: "Use when inventorying, unifying, installing or synchronizing local Claude Code, Codex, Cursor or Antigravity skills and setup."
side_effect_level: local_write
approval_required: false
requires_tools: "Project-documented tools; see body."
output_schema: "Evidence, changes and verification report."
risk_class: medium
---

# agent setup

Use the framework's stdlib setup CLI. Read [references/usage.md](references/usage.md) for arguments, native paths, inventory boundaries, backups and conflict handling.
Inventory and plan first. Review destination eligibility and conflicts; preserve project contracts and provider-managed packages. Use Jev only for bounded semantic routing with sanitized evidence; deterministic validation and user authority decide writes.
Before acting on plan conflicts, look in `runs/` for a receipt newer than your plan: another session may have applied in the meantime, so re-plan. Call a conflict a stale copy only when its whole content matches an earlier library version (same hash, or every full line found in a framework ref); a prefix comparison hides local edits. A reviewed adoption records the conflict's `before_sha256` from the plan, never the hash of the live file after an apply.
Apply an exact reviewed plan. Check its receipt, run applicable validation and rerun plan to identify drift. Roll back only exact writes whose current hashes still match. Never replace credentials, permissions, models or .git/config.
For an explicit MCP replacement, follow [scope-preserving replacement](references/usage.md#explicit-mcp-replacement): use the named source, preserve each registration's scope and local overrides, and distinguish replacement from additive synchronization.

When a server moves from `command` to `url`, or a local HTTP server needs a bearer, read the last part of the same section: it covers entries of the same name in other scopes, header helpers, the proof with a real tool call, the Codex checks and unused entries.
Installation is explicit. Do not add startup self-update hooks.
