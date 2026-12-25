---
name: llm-wiki
description: Use when searching, asking, ingesting, compiling, reviewing, refreshing, validating, or answering from the shared local LLM Wiki (CLI `llmwiki` or MCP server `synth-agent-wiki`, older name `llmwiki-ro-core`).
capability: "evidence-bound LLM Wiki workflow"
side_effect_level: local_write
approval_required: false
requires_tools: "llmwiki CLI or MCP server synth-agent-wiki (older name llmwiki-ro-core)"
output_schema: "Cited answer or structured operation result"
risk_class: medium
---

# LLM Wiki (shared)

Use the installed `llmwiki` CLI or the MCP server `synth-agent-wiki`, which is called `llmwiki-ro-core` where the
client still has the older name. Both names offer the same tools. Do **not** edit
`.llmwiki/wiki.db`, object files, or generated `wiki/pages/*.md` directly.

Select the existing wiki root from the connected MCP configuration, an explicit user path,
or `LLMWIKI_ROOT`. Do not initialize or relocate it implicitly. In examples below,
`<wiki-root>` denotes that resolved path.

## Find and answer

1. Prefer the MCP tools when the server is connected under either name.
2. Start with reviewed-only search/ask. Non-reviewed states need an explicit filter (`--include-status candidate`, repeatable)
   and visible labels. A fact ingested and compiled today is a candidate, so default search doesn't show it.
3. Return exact source-revision/evidence citations. If support is inadequate, say so; do not invent facts.

CLI fallback:

```bash
llmwiki --root "<wiki-root>" search "query" --json
llmwiki --root "<wiki-root>" ask "question" --json
llmwiki --root "<wiki-root>" sources --json
```

## Ingest / compile / review

Writes and review require elevated MCP flags (`--allow-writes` / `--allow-review`) or explicit CLI
commands with the user's reviewer identity. Generated facts stay `candidate` until human review.
After canonical changes: `llmwiki --root "<wiki-root>" validate` then `render`.

Ingesting stores a source; only compiling makes claims that search and ask can return. In agent mode you write the claims. If
the target wiki has its own skill for this (such as `wiki-operations`), follow that one. Otherwise:

1. **Ingest** the note and compare the returned `digest` with the file's SHA-256. The path must be under `allowed_roots` in the
   wiki's config (`path_outside_allowed_roots`). Adding a root is the owner's decision.
2. **Export** the request for the returned `revision_id`:
   `llmwiki --root "<wiki-root>" --mode agent --json compile --revision-id <id> --export-request <request.json>`
3. **Write the result file** in the request's `expected_response_schema`, with its `run_id` and `state_version`. Make one claim
   per fact, and reuse an existing entity's name or id where one fits.
   Compute each locator in code: find the quote in the source, require exactly one match, and set `char_start`, `char_end`
   and the line numbers to the quote alone. The request's locators span a whole block, and a quote that isn't exactly the
   text at its locator is refused (`evidence_quote_mismatch`).
4. **Apply** it with `compile --apply-result <result.json>`. Any other canonical write after the export refuses it
   (`stale_compilation_result`): export again, put the new `run_id` and `state_version` in the file, and apply at once.
5. **Check:** `validate` reports 0 errors, `render` completes (add `--include-unreviewed` to show candidates), and a search with
   `--include-status candidate` finds a new claim. Tell the user that the claims wait for their review.

## Copy a store to another PC

- `export` is read-only. Move the file over SMB or SSH, with its size and SHA-256, never through a synced chat folder.
- `import` only works on an **empty** store (`import_target_not_empty`), so it can't merge. On the receiver: stop anything using the store, back up the whole store folder, import into a fresh store, then re-ingest or refresh the sources only that PC had.
- Different drive letters: rewrite paths only in `sources.original_uri` and `sources.source_key` on a copy of the export, never inside objects. Check that the keys stay unique.
- Until the import orders it, sort `claim_revisions` so a row comes after the row it supersedes (`supersedes_revision_id`); otherwise the import fails with `FOREIGN KEY constraint failed`.
- Check with `stats` (compare the counts with the exporter's) and `validate`, then `index`.

Consult the target wiki's `AGENTS.md`, `docs/schema.md` and current CLI help for its schema and modes.
