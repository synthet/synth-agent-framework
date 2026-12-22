# fast-forward: details

Load this when a run crosses PCs, runs under Git Bash on Windows, or meets a generated snapshot.

## Across PCs

- On a peer, run only `inventory` and `plan`, over `cross-pc:ssh` or as a `cross-pc:sync` request.
  The plan goes back to that PC's agent with exact commands; its owner approves its own `apply`.
- One exception: `cross-pc:update-checkouts` may run `apply` on a peer, only for the rows that the owner approved in
  that run. It reads the evidence and the live sessions again just before each checkout. Never start `apply` on a peer
  any other way.
- Reach peers by hostname and pin the host key alias (`ssh -o HostKeyAlias=<alias> <hostname>`), so a
  stale address doesn't look like "host unreachable".
- The same repository sits under different folders, drive letters or as a shallow clone on each PC. Match
  it by normalized origin and root commits, as `cross-pc:ssh` does, never by folder name.
- After a default branch moves, offer to draft the note telling the peers to fast-forward too. Sending it
  is the user's call.
- Publish tracker changes first and update checkouts last: every merged tracker PR puts the checkouts you just
  updated behind again. Finish with a fresh fetch and comparison, because other sessions push too.
- Fetch in parallel; move refs one repository at a time, so the report and undo stay in order.

## Windows

- Under Git Bash, `git show origin/<default>:<path>` has its argument rewritten into a Windows path. Set
  `MSYS_NO_PATHCONV=1` for such manual commands; the harness avoids it by never using a shell.
- Compare with carriage returns stripped (`git diff --ignore-cr-at-eol --numstat`); otherwise every mirror
  regenerated on Windows looks modified. The harness reports line-ending-only edits as a note.
- A hung `git.exe` (credential helper) outlives a client timeout. The harness starts each git call in its
  own process group and, on timeout, tries to stop the whole tree (`taskkill /T` or the process group).
  The merge and the branch switch get 30 minutes, because stopping them halfway leaves a half-written checkout.

## Generated snapshots

A tracker snapshot such as `.agent-flow/tickets.jsonl` that both sides changed is not a merge by
timestamp. Use the tracker's own export or import, within the task's scope; otherwise it is a
`needs-human` item. Build output that appears after a local test run (`*.egg-info/`, `__pycache__/`,
`target/`) is worth one suggested `.gitignore` line, not a listing every run.

**A checkout that is behind, with only the tracker snapshot changed.** The harness does this as a `tracker-ff` row,
after any session that writes to this tracker says it is safe. `plan` rehearses the import with agent-flow on a
temporary copy, and offers the row only when no ticket, comment or criterion from either side, and no local evidence
or edit, would be lost. An edit on origin that a higher local version would hide also blocks the row, if the committed
snapshot shows that origin changed it. Every other value that one side holds and the result lacks is named in the
plan's notes, ticket by ticket: a status, owner, block reason or branch, a withdrawn verdict, or an edit with no
committed version to compare with. Two things are left out: a value that equals the committed snapshot and was
replaced by a higher version, and bookkeeping (leases, counters, claim, close and update times). `plan` changes no
ticket data, but reading the database can leave SQLite's `flow.db-wal` and `flow.db-shm` beside it.
`apply` does steps 1 to 6 and reports `failed` with the backup path if anything is missing. A comment counts as the
same when its kind and time match, and its author or text does, because published snapshots can have names masked.

The row is `needs-human` when agent-flow is missing, when another tracked file changed too, in a linked worktree, or
when something would be lost. Then use the list in the row, and these steps by hand with the owner's go-ahead:

1. Before any other tracker command, copy `tickets.jsonl` outside the repository: it can hold tickets the store
   doesn't know. Back up `flow.db` with SQLite's backup, because a plain file copy can miss `flow.db-wal`.
2. Save `git show origin/<default>:.agent-flow/tickets.jsonl` to a second file. You will import both files, and an
   import replaces a whole ticket when the incoming version is higher, or equal with a later time. So first list the
   tickets each file would replace, and look for local work that the incoming copy lacks:
   - a comment, criterion or evidence;
   - an edit to any other field, such as the title, description, labels, scope or links: the local value differs both
     from the incoming one and from `git show HEAD:.agent-flow/tickets.jsonl`.

   If there is any, stop and show it to the owner. Three differences are normal, but name them: evidence that a later check
   replaced, text with private names masked, and status, owner or lease taken from the newer version.
3. Run `agent-flow import <file>` for your copy from step 1, then for origin's file.
4. Only then run `git checkout -- .agent-flow/tickets.jsonl`, and
   `git merge --ff-only --no-overwrite-ignore origin/<default>`.
5. Run `agent-flow export`, also when step 4 failed: it puts the local tickets back in the snapshot.
6. Compare by ticket id with both files. Every ticket must still be there, at the same or a newer version, and
   everything step 2 looks for must be intact, apart from what it settled. Otherwise stop and report the backup path.
   A matching version alone proves nothing: two PCs can give the same ticket different edits.

When a ticket has the same version and time on both sides, import keeps the local text, even where origin's was
cleaned of private names. Compare the text too before you publish that tracker.

Why: the store doesn't know origin's new tickets until the import, so an export before it drops them from the snapshot.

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
