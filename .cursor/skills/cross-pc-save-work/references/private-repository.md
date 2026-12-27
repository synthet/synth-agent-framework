# Save or move work through a private repository

Use this when a checkout has no remote and `pack` can't save it, or when the user wants a project moved to another PC through a
repository. This is a push, so it needs the user's yes for that repository's name and visibility. Private is the default.

## 1. Is it safe to push?

`pack` refuses an item for text that looks like a credential. That can be a real key, or a made-up value in the tests of a program that
filters keys. Look at every hit, in all history and in the uncommitted and untracked files:

```bash
git grep -nE "<pattern>" $(git rev-list --all) -- | cut -c1-200     # every commit, not only the newest
git grep -nE --untracked "<pattern>" | cut -c1-200                  # the files as they are now
git status -s --ignored                                             # what a push would and wouldn't carry
```

- **All hits are obviously made up** (`hunter2`, a key header with no key after it): carry on, and list them in the report.
- **One is real, or you can't tell:** stop, and don't repeat it anywhere. Cleaning the history and replacing the key are the user's decisions.
- Look for personal names, home paths and host names too. Ignored files stay behind: name the ones the work needs.

## 2. Push without changing the checkout

Check that no session works there and that the repository doesn't exist yet. Push to the address itself: `git remote add` would change
the checkout's settings, so leave that to the user.

```bash
gh repo create <owner>/<name> --private
git push <url> <branch>:refs/heads/<branch>       # the default branch first, then each other branch by name, and each tag that is needed
```

A new repository needs its default branch once. If a hook or a rule refuses that push, don't put it into a script or reword it: give
the user the command, and push the other branches after it.

Uncommitted files go as their own branch, built in a temporary index. The checkout, its index and its branches stay as they are:

```bash
export GIT_INDEX_FILE="$(mktemp -d)/index"
git read-tree HEAD && git add -A && tree=$(git write-tree)          # -A takes untracked files too: read that list first
unset GIT_INDEX_FILE
wip=$(git commit-tree "$tree" -p HEAD -m "wip: uncommitted work on <topic>")
git push <url> "$wip":refs/heads/wip/<topic>
```

Do the same in each worktree with changes. Stashes don't travel this way.

## 3. Prove it on the other side

1. Clone it into a folder that doesn't exist yet, and compare each branch's commit id with the source.
2. To get the uncommitted state back, switch to the work branch and run `git restore --source origin/wip/<topic> -- <files>`. A file
   that was deleted in the source has to be deleted here too.
3. Compare `git hash-object <files>` on both PCs. `git status -s` in the source must be the same as before.
4. Run the project's own checks in the clone.

Say which PC the work continues on. The old checkout has no link to the new repository, so work done there won't arrive. The conversation
isn't in the repository: `cross-pc-handoff` moves a session with its history, or put its work log into the new session's first message.
