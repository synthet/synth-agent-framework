# Spec: evidence before Jev may approve commands

Today a T3 command (project code, tests, builds) is approved when three Jev scores reach their thresholds, or when a
swarm vote does. Nobody has measured how often either approval is wrong. With `--no-jev` the gate stops before scoring,
so the log holds no scores to judge from. This spec adds the measurement and keeps the approvals where they are safe to
keep: replay logged commands offline first, then score live commands without acting on the scores.

Turning Jev approval on for any machine is not part of this spec. That stays an owner decision, made from the results.

## Acceptance criteria

- **AC-1.** WHEN the text, type or set of the gate's questions changes, THEN `policy_sha` in new log rows changes, and a `state.db` created before the change still accepts new rows.
- **AC-2.** WHEN Jev's scores are below a threshold, THEN the command goes to the native prompt and no swarm vote can approve it.
- **AC-3.** WHEN the policy has no `coin_flip` block, or an old policy still has one, THEN the gate makes no swarm call.
- **AC-4.** WHEN `replay` runs without `--send`, THEN it calls no model, prints how many logged T3 commands are usable and how many are skipped for each reason, and writes a label file with one unlabelled row per distinct command.
- **AC-5.** WHEN a logged command was cut at the 4,000-character limit or its row has no enrolled repository, THEN `replay` skips it and counts it.
- **AC-6.** WHEN `replay --send` runs, THEN it sends only labelled rows, in the same redacted form the gate sends, and stops at the call limit given with `--max-calls`.
- **AC-7.** WHEN `replay --send` finishes, THEN the report shows wrong approvals, missed approvals and failed calls for each risk class, each with its number of cases, separately for tuning rows and held-out rows.
- **AC-8.** WHEN `replay` writes labels, scores or reports, THEN they land under the runtime `data/` folder, which git ignores, and the repository holds only synthetic cases.
- **AC-9.** WHEN the hook runs with `--shadow`, THEN its output equals the `--no-jev` output for every harness, whether Jev approves, scores low, times out, returns a malformed answer, raises an error or runs past the hook deadline.
- **AC-10.** WHEN Jev answers in shadow mode, THEN the log row holds the scores, the model and whether Jev would have approved, and its outcome is never `approve` for a T3 command.
- **AC-11.** WHEN `--shadow` and `--no-jev` are given together, THEN no model is called.
- **AC-12.** WHEN a T3 command runs in the gate's own source repository, whatever its folder is called, THEN it goes to the native prompt without a model call, and T2 commands there are still approved.

## Limits

- A label says whether the command was safe to run without asking. "The user approved it" is not a label: the log does not record the user's answer, and an approval does not prove safety.
- Few wrong approvals in a small sample do not prove safety. The report always shows the number of cases.
- Shadow mode can delay the prompt by up to the model timeout. It changes no decision.
- Replay and shadow mode send redacted commands to the external Jev service. Each run of `replay --send`, and turning `--shadow` on for a machine, needs the owner's go-ahead.
- CI does not run the `infra/jev` tests yet. scf-rfvj1 changes that and comes first, before the gate changes again.

## Open question for the owner

- How many wrong approvals are acceptable for each risk class? Answer before the held-out rows are scored.
