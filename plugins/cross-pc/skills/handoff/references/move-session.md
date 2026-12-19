# Move a Claude Code session to another PC

Use this when the owner asks to move the session itself, with its history, to another PC. To pass on only the work, use
the brief in `SKILL.md`. The request covers this one move. It is no standing permission to close sessions or to type
into them.

## 1. Check, read-only

- The session is idle and has no background work (`~/.claude/sessions/<pid>.json`, or `hc get <terminal> --json` in Herdr).
- The peer has the same project, Claude Code is at least as new there, and no session with this id exists there.
- List what stays behind: uncommitted files, stashes, worktrees, unpushed branches and scratch folders.
- **An open question about files on this PC:** tell the owner before you move. After the move, a "yes" would apply to the
  peer's copies.

## 2. Copy and compare

Copy `~/.claude/projects/<folder>/<id>.jsonl` and the folder `<id>/` beside it, if there is one. `<folder>` is the
checkout's path with `:`, `\` and `/` turned into `-`, so it differs when the peer's checkout has another path. Use the
existing folder of the peer's checkout, and never overwrite a session that is already there.

Compare the SHA-256 of every file on both PCs, and hash the local files again after the copy. If one changed, the session
was still active: see what was added, then copy again. Keep the hash of the last copy for step 4.

The history can hold private text. Copy it only between the owner's own PCs, straight over SSH.

## 3. Start it there

Run `claude --resume <id>` in the peer's checkout with a first message that says:

- it moved, from which PC to which, and where the checkout is now;
- paths, worktrees, stashes and uncommitted files mentioned earlier are on the old PC;
- earlier approvals covered the old PC, so it must ask again before it changes, deletes, merges or publishes anything;
- it should check the checkout read-only, say what differs and what is still open, then wait.

Leave quotes and apostrophes out of that message, because it passes through several shells. In Herdr,
`hc run --on <machine> --bg --keep --no-parent --outlive-parent --cwd <checkout> --label herdr.space=<space id> -- <command>`
opens it as a new tab in that space.

Check that the same id and the history show, and that it answered the message. If it stops at a trust or permission
question, leave that to the owner.

## 4. Close the original last

Compare the local file with the hash from step 2. If it grew, read what was added. An automatic recap is fine; a message or
new work means copying again. Then close the session's tab, after checking that nothing else is in it. In Herdr, closing
the last tab of a space also closes the space and needs `"confirmed": true`.

Keep the old history file as a backup. Tell the owner not to resume it there too, because the two copies would diverge.

## 5. Report

Say where the session runs now, what stayed on the old PC, and what differs on the new one.
