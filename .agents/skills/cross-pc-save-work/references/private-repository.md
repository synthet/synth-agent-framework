# Save or move work through a private repository

Use this when a checkout has no remote and `pack` can't save it, or when the user wants a project moved to another PC through a
repository. This is a push, so it needs the user's yes for that repository's name and visibility. Private is the default. If the project's
own rules keep some content out of remote repositories, they win: ask before you push that content anywhere.
`$S` is `scripts/save_work.py`, as in `SKILL.md`.

## 1. Is it safe to push?

```bash
python $S push-check --repo <checkout>       # every commit of every branch and tag, and the open files of each worktree
```

It lists secret-looking file names and credential text by file, line and stored object, and never prints a found value. Each old version of a
file has its own entry, because a real key can sit in an old version of a file that holds a dummy today. `git show <object>` opens a version. A
version that exists under several names is listed under one of them.

- **Exit 2 means that the check isn't complete.** Treat it as "not checked" and don't push. A repository without a commit has nothing to
  push: the user makes the first commit.
- **Exit 1:** look at each entry. A name can be harmless (`secrets.py` with code in it). A key header with no key after it, or a token in a
  test, is usually made up. Read the place in the file without quoting the value. If it's real or you can't tell, **stop**: cleaning the history
  and replacing the key are the user's decisions.
- **Exit 0** covers known credential patterns only. An ordinary password, personal names, home paths and host names need your own look.
- `git status -s --ignored` shows what stays behind. Name the ignored files that the work needs. Stashes stay behind too.

## 2. Push without changing the checkout

Check that no session works there and that the repository doesn't exist yet. Push to the address itself: `git remote add` would change
the checkout's settings, so leave that to the user.

```bash
gh repo create <owner>/<name> --private
git push <url> <branch>:refs/heads/<branch>       # the default branch first, then each other branch by name, and each tag that is needed
```

- A new repository needs its default branch once. If a hook or a rule refuses that push, don't put it into a script or reword it: give
  the user the command, and push the other branches after it.
- `scan` lists a detached worktree with its own commits as `detached:<worktree>`. Push that commit as a branch of its own.

For each worktree with uncommitted or new files:

```bash
python $S snapshot --repo <worktree> --message "wip: <topic>"       # prints the id of a commit that no branch points to
git push <url> <that id>:refs/heads/wip/<topic>
```

- Copy the printed id into the push. Don't pass it through a shell variable: with an empty one, `git push <url> :refs/heads/...` **deletes** the
  branch on the other side.
- `snapshot` prints what it copied and what it left out: secret-looking names, local changes that `git status` hides (skip-worktree,
  assume-unchanged), changes inside a submodule and tracker lines. It refuses credential text, and `--reviewed <file>` accepts a file that you looked at
  in step 1. It also refuses a repository inside the worktree, because only a link to it would travel: `--exclude` it and move it separately.
- No id, no push: read what it says.

## 3. Prove it on the other side

1. Clone it into a folder that doesn't exist yet, and compare each branch's commit id with the source.
2. To get the uncommitted state back, switch to the work branch and run `git restore --source origin/wip/<topic> -- <files>`. A file
   that was deleted in the source has to be deleted here too.
3. Compare `git hash-object <files>` on both PCs. `git status -s` in the source must be the same as before.
4. Run the project's own checks in the clone.

Say which PC the work continues on. The old checkout has no link to the new repository, so work done there won't arrive. The conversation
isn't in the repository: `cross-pc-handoff` moves a session with its history, or put its work log into the new session's first message.
