# Typed answers from models

Natural-language verdicts get misparsed. Ask every non-Jev judge for a fixed JSON shape and validate
it locally before you use it.

## How each source enforces a schema

| Source | Mechanism | Guarantee |
|---|---|---|
| Jev (`jev_system_one`) | Typed questions | Typed answers with calibrated probabilities |
| `Agent` sub-agents | None native. Put the schema in the brief and ask for one fenced `json` block as the last part of the final message | Whatever you validate: run `decision_tool.py validate` |
| `swarm_structured` | Passes the schema natively where the harness supports it, validates every reply locally, reports `structuredVia` and typed failures | Schema-valid or an explicit failure |
| Claude Code CLI behind the swarm | `claude -p --json-schema`: validates the final answer and re-prompts on mismatch; the agent may use tools first | Validation with retry, not constrained decoding. A missing `structured_output` is a failure |
| Codex CLI behind the swarm | `codex exec --output-schema`: constrains the final message only, not the events | Schema-shaped final message |
| Provider APIs (Claude `output_config.format`, OpenAI `text.format` strict) | Constrained decoding | Valid shape, not a correct or safe answer |

Don't spawn `claude`, `codex`, `agy` or `agent` in a terminal for this: other providers go
through the swarm MCP (`subagent-review`) so the export rules apply.

## Schema rules

Use the portable strict subset, which every route above accepts:

- one `type` per node; every property listed in `required`; `additionalProperties: false`;
- closed `enum`s for every decision field, always including an escalate, defer or none value;
- only `enum`, `const`, `items` and range keywords (`minimum`, `maximum`, `minItems`,
  `maxItems`, `minLength`, `maxLength`).

Check a schema before sending it: `python decision_tool.py check-schema schema.json`.
Ready-made shapes: `decide-review/assets/verdict.schema.json` and
`decide-investigate/assets/recommendation.schema.json`.

## Handling replies

- The orchestrator fills IDs, the question, the options and timestamps. Never trust IDs or option
  names a model echoes back; check membership with `validate --field <f> --options <a,b,...>`.
- A refusal, a timeout, a truncated reply or a missing structured field is a **failed vote**, never a
  default answer. `decision_tool.py tally` counts it as failed.
- Several voters: a strict majority of valid votes wins; a tie or a split escalates.
- Model-reported confidence is not a calibrated probability. Schema-valid approval authorizes nothing.
