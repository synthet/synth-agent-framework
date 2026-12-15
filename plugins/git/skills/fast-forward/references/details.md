# fast-forward: details

Load this when a run crosses PCs, hits CI that looks wrong, or runs under Git Bash on Windows.

## Checks that look green or red for the wrong reason

- **Zero check runs is unknown.** A repository can have Actions enabled and active workflows yet no runs at
  all. Look at `gh run list --commit <full sha>` and the repository's runs, not only the PR's check list.
  `gh pr checks` exits non-zero while checks are pending: that means wait.
- **Classify a failure from the job log:** a repository setting (for example dependency review on a
  repository without the dependency graph), an infrastructure error, or a real failure. Only a real
  failure belongs to the PR. If the default branch's own latest run fails the same way, report it as
  already broken on the base; the PR can't fix it.

## Across PCs

- On a peer, run only `inventory` and `plan`, over `cross-pc:ssh` or as a `cross-pc:sync` request.
  The plan goes back to that PC's agent with exact commands; its owner approves its own `apply`.
- Reach peers by hostname and pin the host key alias (`ssh -o HostKeyAlias=<alias> <hostname>`), so a
  stale address doesn't look like "host unreachable".
- The same repository sits under different folders, drive letters or as a shallow clone on each PC. Match
  it by normalized origin and root commits, as `cross-pc:ssh` does, never by folder name.
- After a default branch moves, offer to draft the note telling the peers to fast-forward too. Sending it
  is the user's call.
- Fetch in parallel; move refs one repository at a time, so the report and undo stay in order.

## Windows

- Under Git Bash, `git show origin/<default>:<path>` has its argument rewritten into a Windows path. Set
  `MSYS_NO_PATHCONV=1` for such manual commands; the harness avoids it by never using a shell.
- Compare with carriage returns stripped (`git diff --ignore-cr-at-eol --numstat`); otherwise every mirror
  regenerated on Windows looks modified. The harness reports line-ending-only edits as a note.
- A hung `git.exe` (credential helper) outlives a client timeout. The harness starts each git call in its
  own process group and, on timeout, tries to stop the whole tree (`taskkill /T` or the process group).

## Generated snapshots

A tracker snapshot such as `.agent-flow/tickets.jsonl` that both sides changed is not a merge by
timestamp. Use the tracker's own export or import, within the task's scope; otherwise it is a
`needs-human` item. Build output that appears after a local test run (`*.egg-info/`, `__pycache__/`,
`target/`) is worth one suggested `.gitignore` line, not a listing every run.

**A tracker that origin starts tracking.** agent-flow keeps its store in the git-ignored
`.agent-flow/flow.db`; `tickets.jsonl` is only its export. When origin begins tracking `.agent-flow/`
(`.gitignore`, `config.json`, `tickets.jsonl`) while a checkout still holds those files untracked, the
plan stops with `needs-human`. With the owner's go-ahead:

1. Back up `.agent-flow/` outside the repository.
2. Save `git show origin/<default>:.agent-flow/tickets.jsonl` to a file and run `agent-flow import <file>`
   (the newer `updated_at` wins).
3. Move the three untracked files aside, then `git merge --ff-only origin/<default>`.
4. Run `agent-flow export` and `agent-flow check-snapshot`, and confirm that the tickets in flight kept
   their status.

Why: the store already holds everything, so moving the export aside loses nothing; skipping the import
would let a later export publish a board that lacks origin's tickets.
