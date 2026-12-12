# Decision tools

What each tool returns and how far to trust it. Check that a server is connected before you plan
around it; an installed server can still be down.

| Tool | Returns | Calibrated? | Cost and reach | Use for |
|---|---|---|---|---|
| `jev_system_one` (`jev-rw-systemone`) | Typed Choice, Score, Noul (and Box on images) answers with probabilities | **Yes**: the only source the thresholds in `decide` apply to | Paid TypeSafe API. One call per batch | The final call over framed, sanitized evidence |
| `jev_choice`, `jev_score`, `jev_noul` | One typed answer each | Yes | Paid, one call per question | Only when a single question can't wait for a batch |
| `jev_assess_risk` (`jev-engineering`) | deny, ask or defer, **never allow** | Advisory | Jev-backed | Whether a concrete action is acceptable |
| `jev_decide` | Task type, complexity, whether it needs clarification | Advisory | Jev-backed | Classifying the task itself |
| `jev_route_task` | A model recommendation | Advisory | Jev-backed | A model at a task or sub-agent boundary; keep it for the whole task |
| `jev_select_context` | hide, short, long or full per evidence chunk | Advisory | Jev-backed | Trimming large evidence before a call |
| `Agent` sub-agents (Fable, Opus, Sonnet) | Free text; ask for a final fenced JSON block | No | In-harness; can read files and run read-only commands | Investigations and reviews (`decide-investigate`, `decide-review`) |
| `swarm_decide`, `swarm_system_one`, `swarm_choice`, `swarm_score`, `swarm_noul` | Jev-shaped answers from fast models on local harnesses, validated locally | **No**: votes, not probabilities | Exports state to other providers. Opt-in through `subagent-review` | Cheap multi-model votes when the user asks |
| `swarm_structured` | One reply per harness matching your JSON Schema, with `structuredVia` and typed failures | No | Same export rule | Typed verdicts from other providers |
| `swarm_run`, `swarm_panel` | Read-only reviews or frozen-manifest panels with strict-majority agreement | No | Same export rule. Up to 15 minutes | Second opinions, blind panels |
| `flow_review_jev` (agent-flow) | An advisory comment on a ticket in review | — | Calls Jev; needs `jev.path` in `.agent-flow/config.json` | Evidence check on acceptance criteria. Never approves or rejects |

## Rules of thumb

- Facts go to deterministic checks, judgments to models, decisions to code and the user.
- Jev is the final caller. Sub-agents and the swarm produce evidence that goes **into** Jev's state.
- Agreement is evidence, not ground truth and not a human label.
- A server that is down is reported in one line. Never invent its output.
- Swarm and other providers need the export check before any file list leaves the machine:
  `python scripts/agent_policy/validate_export.py --external-export --approval-marker APPROVED_EXTERNAL_EXPORT <files...>`
  where the project has it, plus the user's approval for the export.
