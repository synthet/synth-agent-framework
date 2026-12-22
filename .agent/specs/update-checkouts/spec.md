# Spec: update every safe checkout on every paired PC with one command

**Problem.** `repo-inventory` compares checkouts across PCs but never acts. `fast-forward` updates checkouts on
one PC, and only the repositories it is given. Keeping several PCs current takes hand-written steps: run the
snapshot on peers that lack the skill, import tracker snapshots before pulling, skip checkouts where a session
is working, and compare again afterwards.

**Goal.** One command checks every configured PC, shows one plan, and after one approval updates every checkout
that can be updated without losing anything. Everything else is listed with its reason.

**Design.** Reuse both helpers. `fast_forward.py` stays the only code that moves a branch; the new command runs
it on each PC and adds no git write of its own. This changes one written rule: fast-forward runs only
`inventory` and `plan` on a peer today. It may also run `apply` there for rows the owner approved in that run.

**Out of scope.** Pushing, merging, stashing, deleting branches or worktrees, cloning missing repositories,
rebuilding or reinstalling anything, scheduled runs, and the tracker export fix itself (agent-flow af-q4c6f).

## Acceptance criteria

- **AC-1.** WHEN the projects folder holds a link that cannot be read THEN the snapshot skips it, reports it as skipped, and still lists every other checkout.
- **AC-2.** WHEN a peer has no repo-inventory skill installed THEN its snapshot still runs over ssh with the interpreter configured for that peer, and nothing is written on the peer.
- **AC-3.** WHEN a checkout is only behind and `.agent-flow/tickets.jsonl` is its only tracked change THEN the plan offers a `tracker-ff` row, and apply backs up the snapshot and the database outside the repository, imports origin's snapshot, fast-forwards and exports again.
- **AC-4.** WHEN a `tracker-ff` row has run THEN no ticket id is missing and no ticket has an older version than in the backup or in origin's snapshot; otherwise the row is reported as failed with the backup path.
- **AC-5.** WHEN agent-flow is missing, the import fails, or another tracked file also changed in a way that overlaps THEN the row is `needs-human` or `failed`, and the local tickets are still in the checkout.
- **AC-6.** WHEN the check runs THEN it fetches, prints one table for every configured PC with each checkout as current, safe to update, or needing a person with the reason, and changes no working tree or local branch.
- **AC-7.** WHEN a PC is unreachable or a fetch fails for lack of a login THEN the report names it as not checked, and never counts it as current.
- **AC-8.** WHEN an agent session is working in a checkout THEN that checkout is listed as skipped and is never updated.
- **AC-9.** WHEN apply runs THEN it needs the plan the owner approved, acts only on that plan's rows, and refuses a row whose commits, branch, changed files or sessions differ from the plan.
- **AC-10.** WHEN apply ends THEN a fresh check compares each updated checkout with origin, and the report lists updated, skipped, failed and unchecked ones per PC.
- **AC-11.** WHEN a checkout has local commits on its default branch, has diverged, is on an unmerged branch or has overlapping edits THEN it is never changed.
- **AC-12.** WHEN the rehearsed import would lose a ticket, comment, criterion, evidence or edit from the local tickets or from origin's (an edit on origin counts when the committed snapshot shows that origin made it) THEN the row is `needs-human` and names what would be lost, and the branch, files and tickets stay unchanged.
