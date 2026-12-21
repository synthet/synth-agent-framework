# Move a Claude Code session to another PC

Use this when the owner asks to move the session itself, with its history, to another PC. For all or several open
sessions, start with `cross-pc-move-sessions`, which uses these steps for each one. To pass on only the work, use
the brief in `SKILL.md`. The request covers this one move: copying this session's files, starting it there and closing
its tab here. It is no standing permission to close sessions or to type into them.

**Another session does the move.** A session can't move itself: it isn't idle, it writes to its own history during the
copy, and it would close its own tab before the report. If the owner asks a session to move itself, say so and suggest
asking from another session.

## 1. Check, read-only

- The session is idle: `status` in `~/.claude/sessions/<pid>.json`, or `hc get <terminal> --json` in Herdr.
- It has no background work. The session file doesn't show that, so read the last screen of its tab for running shells or
  agents. If you can't tell, ask the owner.
- The peer has the same project, Claude Code is at least as new there, and no session with this id exists there.
- List what stays behind: uncommitted files, stashes, worktrees, unpushed branches and scratch folders.
- **An open question about files on this PC:** tell the owner before you move. After the move, a "yes" would apply to the
  peer's copies.

## 2. Copy and compare

Copy `~/.claude/projects/<folder>/<id>.jsonl` and the folder `<id>/` beside it, if there is one. `<folder>` is made from
the checkout's path, so it differs when the peer's checkout has another path. Don't work the name out: on the peer, find
the folder whose session files have that checkout as their `cwd`. If several match, take the one with the newest session
file. With none, stop and ask the owner to start Claude Code there once. If the same history file is in two folders here,
copy the one written last. Never overwrite a session that was on the peer before this move. Your own copy may be replaced
until the session has started there.

The move needs three read-only lookups on the peer: the `cwd` search, a search for the id in `~/.claude/projects`, and the
hashes of the copied files. Run them with `hc exec --on <machine>` or one `ssh` call each, and read nothing else there.

Compare the SHA-256 of every file on both PCs, and hash the local files again after the copy. If one changed, the session
was still active: see what was added, then copy again. Keep the hash of the last copy for step 4.

The `cross-pc-ssh` helper stays inside the checkout, so it can't copy these files. Use `scp` with the peer's existing SSH
alias, for these files only: the owner's request for the move covers that copy and the lookups above, and nothing else on the peer. If `scp` is
refused, stop and tell the owner. The history can hold private text, so copy it only between the owner's own PCs, never
through a shared folder or a service.

## 3. Start it there

Run `claude --resume <id>` in the peer's checkout with a first message that says:

- it moved, from which PC to which, and where the checkout is now;
- paths, worktrees, stashes and uncommitted files mentioned earlier are on the old PC;
- earlier approvals covered the old PC, so it must ask again before it changes, deletes, merges or publishes anything;
- it should check the checkout read-only, say what differs and what is still open, then wait.

Leave quotes and apostrophes out of that message, because it passes through several shells. In Herdr,
`hc run --on <machine> --bg --keep --no-parent --outlive-parent --cwd <checkout> --label herdr.space=<space id> -- <command>`
opens it as a new tab in that space.

Check that the same id and the history show, and that it answered the message. Then check that the tab runs in that
session's own checkout: `hc get <t>` must show its `cwd`. When several sessions move at once, a tab can end up in another
session's folder, and its next command then changes the wrong repository. If it stops at a trust or permission
question, leave that to the owner.

## 4. Close the original last

Compare every copied file, the folder beside the history too, with its hash from step 2. If one changed, read what was added. An automatic recap is fine. With a new
message or new work, stop: close nothing, and **don't copy again**, because the session on the peer has its own new turns
by now and a copy would erase them. Tell the owner what each side has and let them choose which one continues.

Otherwise close the session's tab, after checking that nothing else is in it. In Herdr, closing the last tab of a space
also closes the space, and Herdr asks first. `"confirmed": true` skips that question, so get the owner's yes for closing
the space before you pass it.

Keep the old history file as a backup. Tell the owner not to resume it there too, because the two copies would diverge.

## 5. Report

Say where the session runs now, what stayed on the old PC, and what differs on the new one.
