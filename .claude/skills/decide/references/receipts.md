# Receipts

Write one receipt per decision that changed something or was handed back, beside the evidence it
rests on (for example `<run dir>/jev-decision-<topic>.json`). Validate and stamp it with:

```bash
python <decide skill>/scripts/decision_tool.py receipt draft.json --out <evidence dir>/jev-decision-<topic>.json
```

The schema is [../assets/receipt.schema.json](../assets/receipt.schema.json). Every field is required;
use `[]` or `""` when a field doesn't apply.

| Field | Content |
|---|---|
| `schema_version` | `1` |
| `topic`, `question` | Short slug; the neutral question |
| `options` | Every option offered, without "defer" (the tool accepts `defer` as an answer anyway) |
| `decided_by` | `recommendation`, `check`, `jev`, `review` or `owner` |
| `model` | The Jev model that answered (`jev-1.13.0`), the reviewer model, or `""` |
| `answer`, `probabilities` | The pick, and `[{option, p}]` from Jev only. Never copy self-reported confidence here |
| `evidence`, `research` | Paths, PR or issue numbers, commit SHAs; sub-agent or panel reports the decision rested on |
| `action` | What was done, or "left for the user: <command>" |
| `approved_by` | See below |

## Provenance wording

- `"owner, delegated to Jev (jev-1.14.0 apply_now p=0.96)"` when the user only said "use jev";
- `"owner, explicit approval <date>"` once the user said yes to the exact scope;
- `"owner, /flow-go <date>"` for an item a user-typed `/flow-go` cleared under its own rules;
- `"reviewer <identity>"` for a review verdict recorded by an independent reviewer.

Add a decision-register row or a ticket note when the project keeps one. In agent-flow projects
`agent-flow note <id> "<one line + receipt path>"` is enough.
