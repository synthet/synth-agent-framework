# Receipts

Write one receipt per decision that changed something or was handed back, beside the evidence it
rests on (for example `<run dir>/jev-decision-<topic>.json`). Validate and stamp it with:

```bash
python <decide skill>/scripts/decision_tool.py receipt draft.json --pick <evidence dir>/jev-pick-<topic>.json --out <evidence dir>/jev-decision-<topic>.json
```

Leave out `--pick` when no own choice was recorded before the call, or Jev wasn't asked.

The schema is [../assets/receipt.schema.json](../assets/receipt.schema.json). Every field is required;
use `[]` or `""` when a field doesn't apply. The tool fills in `own_pick` and `own_pick_at`, and `recorded_at` when the draft has none.

| Field | Content |
|---|---|
| `schema_version` | `2` |
| `topic`, `question` | Short slug; the neutral question |
| `options` | Every option offered, without "defer" (the tool accepts `defer` as an answer anyway) |
| `decided_by` | `recommendation`, `check`, `jev`, `review` or `owner`. Always `jev` when Jev was asked, also when it was overruled |
| `model` | The Jev model that answered (`jev-1.13.0`), the reviewer model, or `""` |
| `own_pick`, `own_pick_at` | Your choice before the Jev call and its time, from `--pick`. The tool refuses them in the draft |
| `answer`, `probabilities` | The pick (Jev's own when Jev was asked), and `[{option, p}]` from Jev only. Never copy self-reported confidence here |
| `evidence`, `research` | Paths, PR or issue numbers, commit SHAs; sub-agent or panel reports the decision rested on |
| `action` | What was done, or "left for the user: <command>" |
| `carried_out` | The option that really happened: one of `options`, or `defer` when nothing was done or the item went to the user |
| `approved_by` | See below |

## Does Jev change decisions?

Before the call, write your own choices, one object or a list when the call holds several questions:

```json
[{"topic": "merge-pr-52", "question": "Merge now or wait for the second review?", "options": ["merge", "wait"], "own_pick": "wait"}]
```

```bash
python <decide skill>/scripts/decision_tool.py pick picks.json --out <evidence dir>/jev-pick-<topic>.json
python <decide skill>/scripts/decision_tool.py effect <evidence dir> [more folders or receipts]
```

- Keep your own choice out of Jev's state and out of the question: Jev would see it, and it would steer the answer.
- `topic`, `question` and `options` must be the same in the receipt. `pick` never overwrites a file, so a re-ask keeps the
  first choice.
- `effect` counts only receipts with `decided_by: jev`. `changed_rate` is the share of compared decisions where Jev
  disagreed and the agent then did what Jev said. Receipts without an own choice, such as those of version 1, are counted in
  `without_own_pick` and left out of the rate.
- `own_pick_but_not_jev` counts receipts with an own choice but another `decided_by`. They are most likely decisions where Jev
  was overruled and that carry the wrong label, so the rate is too high while this number isn't 0. Report both.
- The rate shows influence, not quality: a changed decision can be a worse one. The tool can't prove that the choice was
  made before the call, only when it was stored. Give the number of compared decisions with every rate; a handful proves nothing.

## Provenance wording

- `"owner, delegated to Jev (jev-1.14.0 apply_now p=0.96)"` when the user only said "use jev";
- `"owner, explicit approval <date>"` once the user said yes to the exact scope;
- `"owner, /flow:go <date>"` for an item a user-typed `/flow:go` cleared under its own rules;
- `"reviewer <identity>"` for a review verdict recorded by an independent reviewer.

Add a decision-register row or a ticket note when the project keeps one. In agent-flow projects
`agent-flow note <id> "<one line + receipt path>"` is enough.
