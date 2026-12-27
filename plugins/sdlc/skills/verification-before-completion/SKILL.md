---
name: verification-before-completion
description: Use before claiming work is complete, fixed, passing, ready to commit, or ready for PR. Apply to ensure fresh command output supports every success claim and to report warnings or failures honestly.
capability: "Completion verification evidence workflow"
side_effect_level: read_only
approval_required: false
requires_tools: "python .claude/skills/verification-before-completion/scripts/harness.py; project test/build/lint; git status"
output_schema: "Verification summary listing each claim, exact command, result, and any limitations"
risk_class: low
---

# Verification before completion (compiled harness)

Do not claim done/fixed/passing/ready until fresh command output supports the claim.

## Invoke

```bash
# List catalog
python .claude/skills/verification-before-completion/scripts/harness.py --json

# Run selected proofs
python .claude/skills/verification-before-completion/scripts/harness.py \
  --claim tests_pass --claim assets_synced --run --json

# Framework self-verify suite
python .claude/skills/verification-before-completion/scripts/harness.py --framework --run
```

## LLM judgment slots

1. **Name the claim** and pick the falsifying proof (catalog ids or custom command).
2. **Interpret output** after the final edit — exit code, warnings, skipped tests, scope. The exit code must be the command's own: after a pipe
   (`| tail`) or a trailing `echo` you get that last command's, so a failed test run looks like a pass. Write the output to a file, and read the
   summary line too (`2 failed, 15 errors`): `<command> > <scratch>/out.txt 2>&1; rc=$?; tail -n 20 <scratch>/out.txt; echo "exit $rc"; (exit $rc)`.
3. Report ✅ / ⚠️ / ❌ with the exact command; never upgrade incomplete verification to pass.
4. **Prove the real path, not a proxy.** A native addon can import fine and still fail on first use (bindings load lazily): check it with a real call, run by the same interpreter the launcher uses, e.g. `node -e "new (require('better-sqlite3'))(':memory:')"` with the `node` an MCP config starts. An import or `--version` alone does not prove it works.
5. **Tie CI to the exact commit.** A CI result only proves the commit it ran on, and `gh pr checks --watch` can show an earlier run right after a push. Run `gh run list --commit <sha> --json headSha,status,conclusion` for the commit you're claiming. No run yet means not passed. Before pushing to a PR, check `gh pr view <n> --json state`, because commits pushed after a merge never reach the base branch.
6. **Treat on-screen state as a proxy in desktop apps.** An app can show an edit it hasn't saved. Before saying a change is applied, trigger the app's save, then read the stored file or database and compare the values. If you can't read them, report the change as visible on screen only.
7. **A saved setting is not a working one.** When a change takes effect only after a restart, reload or new login, report it as configured, not done, and name the check to run afterwards. Then read the live state, not the setting: a pagefile can be listed in the Windows settings and still be missing from `Win32_PageFileUsage`. Why: a setting that never took effect goes unnoticed until the protection is needed.
8. **A lost result is unknown.** After a crash, timeout or restart swallowed a command's output, read what it would have changed (a version, a file, a PR, a row) before you say it ran or didn't, and before you run it again.
9. **A check proves only what it covered.** Before you act on a pass, compare the number of things it checked with the number in the claim. If they differ, explain the difference first. Why: a comparison can match 14 distinct hashes and say nothing yet about the 43 entries it was meant to cover.

## Use with

- `sdlc:validate-implementation` when an AC matrix is required
- `git:commit-and-push` before an actual commit
