---
name: cross-pc-share-housekeeping
description: "Use when the user wants a synced share that several PCs use (Synth Sync, Resilio, Syncthing) put or kept in order: 'clean up the share', 'the shared folder is a mess', 'move the big files out of Synth Sync', 'what is in the wrong place', 'set up the weekly share cleanup', 'undo that tidy-up', 'do all PCs have the same files'. Checks the share against the layout, size and age limits written in the share itself, moves a reviewed list of files with a hash check and an undo list, archives this PC's own finished messages, and sets up a weekly report. It never deletes a file. Not for writing or closing messages (cross-pc-sync), saving unfinished work to the share (cross-pc-save-work), storing chats (session-store), or cleaning project folders or the disk (housekeeping)."
capability: "Reports misplaced, misnamed, oversized, conflicting, old and missing entries of a synced share; moves reviewed files inside the share or out to a local folder with SHA-256 and undo; runs the sync skill's archive for this PC; compares the share between PCs; installs the weekly task."
side_effect_level: remote_write
approval_required: true
requires_tools: "python 3.9+ (scripts/share_housekeeping.py, stdlib only) and the cross-pc-sync helper for the share root, host table and archive; Windows Task Scheduler for the weekly task."
output_schema: "check: kind, path and note per finding, exit 1 on findings; tidy and undo: one line per file, then the undo list's path; weekly: one Markdown report per PC in the share; compare: the differing paths."
risk_class: medium
---

# Keep a synced share in order

Everything in a synced share is on every PC, and every move reaches every PC. So this skill changes little at a time,
shows it first, and keeps a list to undo it.

```bash
H="<this skill's directory>/scripts/share_housekeeping.py"
python "$H" check                        # read-only; exit 1 when it found something
python "$H" tidy plan.json [--out DIR]   # move reviewed files; dry run until --apply
python "$H" undo LIST                    # put them back; dry run until --apply
python "$H" weekly                       # report, and this PC's own old messages; dry run until --apply
python "$H" snapshot --file FILE         # then: compare FILE FILE
python "$H" schedule show                # install and remove are a dry run until --apply
```

## The rules live in the share

The share's own `AGENTS.md` is the authority for people and agents. The limits that the script checks are in
`private/docs/share-layout.json`: folder map, fixed paths, size limit, review ages, archiving.
[references/settings.md](references/settings.md) explains each field and has an example. When the file is missing, draft
one from the folders that exist, show it to the user and add it only after their yes.

**Fixed paths** are built into other skills or programs. Before you add a folder to a move list, search the installed
skills, the scheduled tasks and the user's scripts for its path. If something uses it, it is fixed: clean up around it.

## Tidy

1. Run `check` and read what the findings are about. Don't open folders that the settings list under `hidden`.
2. Write the move list as JSON in a local folder: `[["private/a.md", "private/research/a-topic-2026-01-31.md"], ["private/big", null]]`.
   `null` moves the entry to `--out`, a folder outside the share, which takes it off the other PCs.
3. Show the user the dry run: how many files, where to, and what leaves the share. Wait for their yes. That yes covers
   this list, not a later one, and never a deletion.
4. Check that the other PCs are connected and that nobody writes to these folders now. Tell their agents (cross-pc-sync).
5. Take a `snapshot` on each PC, apply the list, and give the PCs time. Split a long list: a sync program can hold a mass
   deletion back, and to it a move is a deletion plus a new file.
6. Take the snapshots again and `compare` them. Report a difference; don't repair it by hand while the sync still runs.

`tidy` never replaces a file, refuses files changed in the last 10 minutes, other PCs' message folders, links, fixed and
hidden paths, and writes the old and new path with SHA-256 to `private/archive/manifests/` before the first move.

**Message folders:** each PC moves only its own (`<me>-to-<peer>`), through `archive` in cross-pc-sync, which knows what is
finished. Use `tidy` there only to take a large package out of the share, on the PC that sent it.

## The weekly run

`weekly --apply` writes `<report_dir>/<host>.md`, one file per PC that is replaced each time. It archives this PC's own
threads that are done or older than `older_than_days`, only when the settings have `"auto": true`. Set that only after the
user agreed to archiving without a question each time, and write the same permission into the share's `AGENTS.md`.
Open requests stay.

`schedule install --apply` copies the script and the sync helper to `%LOCALAPPDATA%\share-housekeeping` and registers a task
that runs that copy while the user is signed in, or later if the PC was off. The task doesn't run the share's own copy,
because then any PC could change what the others execute. Run `weekly --apply` once by hand before you install the task,
and install again after the skill was updated: `schedule show` says when the copy differs.

## Findings are questions, not permission

| Finding | What to do |
|---|---|
| `missing` | Look in `private/archive/manifests` and the sync program's version folder first |
| `conflict` | Compare both versions, merge what differs, and ask before one goes |
| `large` | Propose a move out of the share; first check whether it is the only copy |
| `review` | Ask whether it is still needed. Age alone proves nothing: an old backup may be the only copy |
| `misplaced`, `name`, `empty` | Put it on the next move list |
| `stray` | On the PC that owns the folder: turn it into a note or a package |

Delete nothing yourself, in the share or in the folder outside it, unless the user names it and says yes to that deletion.
