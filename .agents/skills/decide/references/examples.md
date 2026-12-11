# Examples from past sessions

Carried over from the retired `use-jev` skill. Each shows a threshold or
limit from `decide` in practice.


- "use Jev to make decision on each item" over PR merges and dirty-tree groups: one `jev_system_one` batch. Adding issue evidence raised several picks from about 0.3 to 0.6–0.9 confidence.
- "use jev" while blocked:
  - `jev_assess_risk` returned deny on merges and defer on a settings allowlist edit, so those were handed back.
  - `jev_decide` cleared a docs and typecheck fix, which was implemented and opened as a PR in the same turn.
- "use jev" over a production rollout (a photo project, 2026-10-31):
  - first ask, PR still open: "merge first" (0.62, confidence 0.43), the plan's own next step;
  - re-asked after the merge: "continue into shadow" (0.79);
  - activation was never offered, because its qualification gate was unmet.
- "use jev" to triage saved work groups: noul per group. One group cleared at 0.60, three stayed
  put at 0.10–0.43, and a 0.31-confidence choice for the rest was not acted on.
- "use jev" as the answer to "apply the soft-cull?" and "keeper swap?" (2026-11-01):
  - Jev chose `apply_now` (p 0.96) and `swap_only_6_mixed` (p 0.60).
  - The dry runs passed, but the permission classifier blocked `--apply`.
  - One explicit yes/no that named the IDs, bytes and backup got approval. The package was rebuilt so it recorded
    that approval, then applied and verified against the DB and XMP.
- An earlier delegated question there: Jev picked `soft_cull_now` at confidence 0.35. That was too low to act on,
  so the dry run (common to the top two choices) ran first, and the write waited for the user.
- Algorithm tie-breaks (keep-one near-duplicates): 23 tie sets answered in one `jev_system_one` batch, numbers only,
  then fed back with `--tie-answers` and recorded per proposal.
- "use jev" with `jev-engineering` down:
  - `jev_system_one` chose "issue first, then a small PR" and the fix route.
  - The hook still blocked the force-push, so the user got the exact `!` command.
- "use jev" over hub cleanup leftovers (a photo project, 2026-11-01):
  - moving drafts with prohibited terms into an ignored folder, rather than deleting them, won at
    0.97 and was done;
  - a commit-or-keep-local bundle tied 0.51/0.48 and was held;
  - pushes had an advisory 0.85, and `jev_assess_risk` said ask, so both went into one clickable
    question and were approved there;
  - a folder rename the user had approved was aborted: Docker had come back up and another
    session was working in the folder;
  - the later retry waited for three peer sessions' "safe", then rolled back cleanly because
    terminals had the folder as their working directory.
