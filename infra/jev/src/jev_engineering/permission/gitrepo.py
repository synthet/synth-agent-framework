"""Can the repository itself start a program, or name another host in the usual places, when git only reads?

Settings in a repository's own configuration name programs that git starts for a plain ``git status`` or
``git diff``, and one hook runs when git refreshes its index. A clone brings neither, but an unpacked archive can.
Git finds the repository and reads the settings here, so worktrees are covered. ``git config`` and ``git rev-parse``
start none of these programs. Settings from the user's own configuration are trusted.

A repository also stores paths that git follows: in ``.git`` files, ``commondir``, worktree entries, settings and the
index. A network share there would make git, or this check, contact another host. So the usual places are read as text first.
Git follows more paths than these, such as a ``.git`` file in a subfolder: an accepted limit, see docs/centralized-permissions.md.
"""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

TIMEOUT_SECONDS = 3.0
REFRESHES_INDEX = {"status", "diff", "describe", "stash"}  # these also look into submodules
MAX_SUBMODULES = 5
MAX_PLACES = 200

# Settings that cannot start a program when git reads local data. Credential, ssh and http settings only matter for the
# network; a partial clone (remote.*.promisor), which loads missing data over the network, is not in the list.
SAFE_KEYS = re.compile(
    r"^(?:core\.(?:repositoryformatversion|filemode|bare|logallrefupdates|symlinks|ignorecase|precomposeunicode|autocrlf|eol|safecrlf|"
    r"longpaths|abbrev|quotepath|hookspath|untrackedcache|preloadindex|fscache|compression|checkstat|trustctime|commentchar|whitespace|"
    r"bigfilethreshold|protectntfs|protecthfs|sshcommand|editor)|"
    r"remote\..*\.(?:url|pushurl|fetch|push|mirror|prune|prunetags|tagopt|gh-resolved|skipdefaultupdate)|"
    r"branch\..*|user\.(?:name|email|signingkey)|lfs\.(?:repositoryformatversion|(?:.*\.)?access|(?:.*\.)?locksverify)|"
    r"submodule\.(?:active|recurse)|submodule\..*\.(?:url|active|branch)|"
    r"(?:gui|init|pull|push|fetch|rebase|color|column|advice|status|commit|tag|gc|maintenance|pack|index|feature|merge|blame|rerere)\.(?!recentobjectshook$)[^.]+|"
    r"diff\.(?:algorithm|renames|renamelimit|colormoved|mnemonicprefix|noprefix|context)|"
    r"extensions\.(?:worktreeconfig|objectformat|refstorage)|credential\..*|http\..*)$", re.I | re.S)
SHARE = re.compile(r"[\\/]{2}|\?\?")  # anywhere, because git allows a prefix such as ":(optional)"
ADDRESS_KEYS = re.compile(r"^(?:remote\..*\.(?:url|pushurl)|submodule\..*\.url|http\..*|credential\..*)$", re.I | re.S)  # not used for local data
# Git never writes such names into an index, but it follows them.
OUTSIDE_NAME = re.compile(r"^/|^[A-Za-z]:|\\|//|(?:^|/)\.\.(?:/|$)")
LFS_FILTERS = {"filter.lfs.clean": "git-lfs clean -- %f", "filter.lfs.smudge": "git-lfs smudge -- %f",
               "filter.lfs.process": "git-lfs filter-process", "filter.lfs.required": "true"}


def _find_git() -> str | None:
    """Only absolute PATH entries. A plain search on Windows also looks in the current folder, which is the project."""
    names = ("git.exe",) if os.name == "nt" else ("git",)
    for entry in os.environ.get("PATH", "").split(os.pathsep):
        folder = entry.strip('"')
        for name in names:
            if os.path.isabs(folder) and os.path.isfile(os.path.join(folder, name)):
                return os.path.join(folder, name)
    return None


def _run(git: str, folder: Path, *args: str) -> str | None:
    try:
        done = subprocess.run([git, "--no-pager", "-C", str(folder), *args], capture_output=True, timeout=TIMEOUT_SECONDS,
                              stdin=subprocess.DEVNULL, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout.decode("utf-8", "replace") if done.returncode == 0 else None


def _setting_risk(key: str, value: str) -> bool:
    key = key.lower() if key.count(".") == 1 else key
    if key == "core.fsmonitor":
        return value.lower() not in ("true", "false")
    if key.lower() in LFS_FILTERS:
        return value != LFS_FILTERS[key.lower()]
    return not SAFE_KEYS.match(key) or bool(SHARE.search(value) and not ADDRESS_KEYS.match(key))


def _pointer(path: Path) -> str | None:
    """The path stored in this file, or None if there is no such file."""
    if not path.is_file():
        return None
    with path.open("rb") as file:
        return file.read(8192).decode("utf-8", "replace").strip().removeprefix("gitdir:").strip()


def _leads_to_a_share(folder: Path) -> bool:
    """Look at the files that tell git where a repository is, in this folder and all above it."""
    todo = [place for start in (folder, folder.resolve()) for level in (start, *start.parents) for place in (level, level / ".git")]
    seen: set[Path] = set()
    while todo:
        place = todo.pop()
        if place in seen:
            continue
        seen.add(place)
        if len(seen) > MAX_PLACES:
            raise ValueError("too many stored paths")
        # A .git file leads to a git folder, and its commondir to the shared one.
        for file in (place, place / "commondir", *place.glob("worktrees/*/gitdir")):
            target = _pointer(file)
            if target is not None and SHARE.search(target):
                return True
            if target and file.name != "gitdir":  # that one only leads back to a work tree
                todo.append(file.parent / target)
    return False


def repo_risk(folder: Path, subcommand: str, _depth: int = 0) -> str | None:
    """Why git may start a program for ``subcommand`` in ``folder``, or None. Every doubt is a reason."""
    git = _find_git()
    if git is None:
        return "git-not-found"
    try:
        if _leads_to_a_share(folder):
            return "network-path"
    except (OSError, ValueError):
        return "unreadable-repository"
    # Without includes, so that this doesn't open an included file. Such a setting is refused below.
    listing = _run(git, folder, "config", "--list", "--no-includes", "--show-scope", "-z")
    if listing is None:
        return "no-readable-repository"
    fields = listing.split("\0")[:-1]
    if len(fields) % 2:
        return "unreadable-settings"
    for scope, setting in zip(fields[::2], fields[1::2]):
        key, _, value = setting.partition("\n")
        if scope not in ("system", "global", "command") and _setting_risk(key, value):
            return "setting:" + re.sub(r"[^\w.*-]", "_", key)[:60]
    places = _run(git, folder, "rev-parse", "--absolute-git-dir", "--git-path", "hooks", "--git-path", "objects/info/alternates")
    if places is None or len(places.splitlines()) != 3:
        return "no-readable-repository"
    if (folder / places.splitlines()[2]).exists():
        return "objects-elsewhere"  # possibly on another host
    hooks = folder / places.splitlines()[1]
    try:
        names = {p.name.lower() for p in hooks.iterdir()} if hooks.is_dir() else set()  # Windows ignores case
    except OSError:
        return "unreadable-hooks"
    if names & {"post-index-change", "post-index-change.exe"}:
        return "hook:post-index-change"
    inside = _run(git, folder, "rev-parse", "--is-inside-work-tree")
    if inside is not None and inside.strip() == "false" and subcommand not in REFRESHES_INDEX:
        return None  # a bare repository: git doesn't open the files that the index names
    top = _run(git, folder, "rev-parse", "--show-toplevel")
    if top is None:
        return "no-work-tree"
    root = Path(top.rstrip("\r\n"))
    entries = _run(git, root, "ls-files", "--stage", "-z")
    if entries is None:
        return "unreadable-index"
    names = [(e[:7], e.split("\t", 1)[1]) for e in entries.split("\0") if e]
    if any(OUTSIDE_NAME.search(name) for _, name in names):
        return "index-names-a-file-outside"
    if subcommand not in REFRESHES_INDEX:
        return None
    inner = [name for mode, name in names if mode == "160000 "]
    inner = [root / name for name in inner if (root / name / ".git").exists()]
    if len(inner) > MAX_SUBMODULES or (inner and _depth):
        return "many-submodules"
    for submodule in inner:
        if risk := repo_risk(submodule, subcommand, _depth + 1):
            return f"submodule:{risk}"
    return None
