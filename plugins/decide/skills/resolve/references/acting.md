# Acting on a decision

## Items the user must clear

Put the items that need the user's go-ahead into **one** question dialog (`AskUserQuestion`; Cursor: `AskQuestion`)
right after the results, up to four questions, one action per question. Each gets the recommended option (Jev's pick), the evidence, and a "not yet" choice. Don't
ask again in prose.

## Re-check before running

Immediately before running an approved action, re-check the state the approval assumed: a fresh
fetch, the target unchanged, containers in the expected state, nobody using the path. If anything
differs, stop, restore what you touched and report.

Before stopping shared resources (containers, databases, folders), ask the other local sessions with
`ListAgents` and `SendMessage` and wait for each one's "safe". For a folder rename or move, also ask whether the session's own
working directory, or a shell it started, is inside the folder: Windows refuses the rename while any process
sits there, and a process scan of command lines can't see a working directory. Sessions that don't "use" a
folder can still block it.

## Jev picks a write that still needs the user

A delegated answer can choose an action the rules or the harness still reserve for the user: catalog
or database writes, deletes, pushes to someone else's branch, permission changes.

- Do the steps common to the top choices first, usually the **dry run**, and report what it found.
- If the permission classifier, a hook or a Stop hook blocks the write, **don't retry it in another
  form**. Ask the user **one** explicit yes/no that names the exact scope: IDs or files, bytes, the
  backup location, how to reverse it, and the manifest hash. That answer is the authorization; Jev's
  pick is not.
- Record the provenance separately from Jev's original decision (see [receipts.md](receipts.md)).
- If the approval text lives inside an immutable package, rebuild the package with the new text
  rather than editing it.
- Hard deletes always get the user's own go-ahead, quoted verbatim into the manifest, even when Jev
  and every earlier step agreed.

## Executing cleared items

Do cleared items through the normal workflow: issue or ticket, branch, tests, PR. Sort by dependency,
do reversible local items before outward-facing ones, and merges last. Stop an item, and report it,
when a hook blocks it, a check fails with no fix inside its scope, the state differs from what the
decision assumed, or another session is working in the target. Carry on with independent items.
