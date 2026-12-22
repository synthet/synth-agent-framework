---
name: decide-investigate
description: Use when a decision or research question should be settled by investigation rather than by asking the user, e.g. "run a sub-agent researcher to decide", "research the open questions", "investigate before deciding", "have Opus trace this", "check whether this is safe on every path", "recompute the numbers and decide", or when an open choice needs evidence before Jev can call it. Part of the decide family. It briefs independent read-only Claude sub-agents (Opus or Sonnet by task complexity), has each end with a JSON recommendation, spot-checks the claims the decision rests on, then hands the verified findings to decide for one Jev call and a receipt. Not for approving a plan, PR, ticket or spec (decide-review), bulk labels (decide-classify), or other providers' models (subagent-review).
capability: "Settle decisions and research questions by investigation: complexity-matched read-only sub-agents, typed recommendations, verified claims, a final Jev call through decide."
side_effect_level: remote_write
approval_required: false
requires_tools: "Agent tool (sub-agents with a model override; SendMessage to resume one); MCP jev-rw-systemone; ../decide/scripts/decision_tool.py."
output_schema: "Per decision: investigation summary with file:line or numeric evidence, Jev answer and probability, action taken or item handed back, receipt path."
risk_class: medium
---

# Decide: investigate

Investigate first, then let Jev call it. Sub-agents gather and check evidence; Jev picks from a
closed set; you act only on what is reversible and allowed. Framing, thresholds, hard limits and
receipts come from [`decide`](../decide/SKILL.md).

## 1. Frame

Frame each item as in `decide` step 1: neutral question, closed options plus "defer / none fits",
and what an answer must rest on (files, numbers, a test, a measurement). If a deterministic check
answers it, run the check and stop here.

## 2. Pick the sub-agent model by task complexity

| Task | Model | Examples |
|---|---|---|
| A policy or methodology decision, a review against acceptance criteria, approving a plan, or weighing trade-offs | **Opus** at `xhigh` effort | Which counting rule; whether a floor belongs in a frozen config; approve or reject a ticket |
| Multi-file investigation, analysis over data, or a code-path trace across modules | **Opus** | Is a path safe across every removal route; recompute counts from raw records |
| A narrow fact: one file, one lookup, a public licence or model card | **Sonnet** | Does this checkpoint exist; what does this function return |

- One agent per independent question. Batch questions into one agent when they share the same evidence.
- Pass the model with the `Agent` tool's `model` override, and `effort: "xhigh"` where the table says so.
  `jev_route_task` can recommend a model (use Opus at `xhigh` effort if it names Fable) at this
  boundary; keep its choice for the whole task.
- Run agents in the background when other work can proceed. Never predict their results.
- An approval or acceptance review belongs to `decide-review`.

### In Antigravity

This skill names Claude Code tools and models. In Antigravity use:

| Here | Antigravity |
|---|---|
| `Agent` tool | `invoke_subagent` with an agent type; `define_subagent` makes a temporary one |
| `SendMessage` to an agent's ID | `send_message` to its conversation ID |
| `AskUserQuestion` | `ask_question` (if it is unavailable, as in some non-interactive runs, put the question in the report) |
| **Opus**, with or without `xhigh` | `Model: pro` on `invoke_subagent`, or `model: pro` in the agent's file |
| **Sonnet** | The same with `flash`; `flash_lite` for a plain lookup |

- Antigravity keeps a sub-agent on `inherit`, the caller's model, unless a tier is asked for, so name the tier. For
  signed-in plans its documentation doesn't say which model a tier runs, or how to set one sub-agent's effort.
- For a named model, start the session with `agy --model <id>` and leave the sub-agent on `inherit`. `agy models` lists the ids:
  `gemini-4-neon-high` or `-xhigh` (the flagship), `gemini-4-carbon-high` (deep reasoning), `gemini-4-hydrogen-medium`
  (on every plan).

## 3. Brief the agent

Use [references/brief-template.md](references/brief-template.md). Every brief fixes:

- read-only scope, and a detached worktree instead of switching the shared checkout;
- a scratch folder for anything it writes;
- no GPU or network unless the brief allows it;
- the report as its final message, not a file (the harness refuses report files written by
  sub-agents), with a word cap;
- the project's prohibited terms;
- a closing fenced `json` block matching [assets/recommendation.schema.json](assets/recommendation.schema.json),
  with `choice` one of the options you listed.

Ask for file:line or numbers behind every claim, and an explicit owner-only vs delegable line.

## 4. Check what came back

Agents make confident mistakes. Before relaying a finding:

1. Validate the reply: `python ../decide/scripts/decision_tool.py validate assets/recommendation.schema.json reply.md --field choice --options "A,B,C,none"`.
   A missing or invalid block is a failed investigation, not a default answer: ask the same agent again
   once, then report it.
2. Spot-check the claims the decision rests on: re-run one count, open the cited line.
3. Treat a finding that contradicts your own earlier report as a correction: fix the report and say so.
4. Ask a follow-up by resuming the same agent: `SendMessage` to its ID (a name may not survive a
   restart). It keeps its full history. Spawn a fresh agent only for an independent question.
5. In agent-flow projects, file discovered work as tickets, not as notes in chat.

The agent's own confidence is evidence for Jev, never a threshold.

## 5. Final call and record

Hand the verified findings to `decide` step 4: one `jev_system_one` batch whose state holds the
numbers, reversibility, the owner and the researcher's recommendation, with every option the
investigation left standing plus "defer". Then act, record and report as `decide` says, listing the
agent reports under `research` in the receipt.

## Do not

- Ask Jev a factual question that a file, a count or a test answers.
- Relay a sub-agent's claim you did not check when the decision depends on it.
- Let a sub-agent edit, commit, push, merge or switch the shared checkout.
- Treat Jev's pick or a skill invocation as consent for a removal, a merge to the default branch or a licence.

Resolve helper paths from this skill directory. Run project commands from the target workspace.
