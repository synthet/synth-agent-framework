"""Can the repository itself start a program when git only reads?

Settings in a repository's own configuration name programs that git starts for a plain ``git status`` or
``git diff``, and one hook runs when git refreshes its index. A clone brings neither, but an unpacked archive can.
Git finds the repository and reads the settings here, so includes and worktrees are covered. ``git config`` and
``git rev-parse`` start none of these programs. Settings from the user's own configuration are trusted.
"""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

TIMEOUT_SECONDS = 3.0
REFRESHES_INDEX = {"status", "diff", "describe", "stash"}  # these also look into submodules
MAX_SUBMODULES = 5

# Settings that cannot start a program when git reads local data. Credential, ssh and http settings only matter for the
# network; a partial clone (remote.*.promisor), which loads missing data over the network, is not in the list.
SAFE_KEYS = re.compile(
    r"^(?:core\.(?:repositoryformatversion|filemode|bare|logallrefupdates|symlinks|ignorecase|precomposeunicode|autocrlf|eol|safecrlf|"
    r"longpaths|abbrev|quotepath|hookspath|untrackedcache|preloadindex|fscache|compression|checkstat|trustctime|commentchar|whitespace|"
    r"bigfilethreshold|protectntfs|protecthfs|sshcommand|editor)|"
    r"remote\..*\.(?:url|pushurl|fetch|push|mirror|prune|prunetags|tagopt|gh-resolved|skipdefaultupdate)|"
    r"branch\..*|user\.(?:name|email|signingkey)|lfs\.(?:repositoryformatversion|(?:.*\.)?access|(?:.*\.)?locksverify)|"
    r"submodule\.(?:active|recurse)|submodule\..*\.(?:url|active|branch)|"
    r"(?:gui|init|pull|push|fetch|rebase|color|column|advice|status|commit|tag|gc|maintenance|pack|index|feature|merge|blame|rerere)\.[^.]+|"
    r"diff\.(?:algorithm|renames|renamelimit|colormoved|mnemonicprefix|noprefix|context)|"
    r"extensions\.(?:worktreeconfig|objectformat|refstorage)|credential\..*|http\..*)$", re.I | re.S)
# For git commands that do more than read: these start programs for the network, an editor or a submodule.
STRICT_KEYS = re.compile(r"^(?:core\.(?:sshcommand|editor)|credential\..*|http\..*|submodule\..*|lfs\.(?!repositoryformatversion$).*)$", re.I | re.S)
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


def _setting_risk(key: str, value: str, strict: bool) -> bool:
    if strict and (STRICT_KEYS.match(key) or "::" in value):  # an address such as ext::program
        return True
    key = key.lower() if key.count(".") == 1 else key
    if key == "core.fsmonitor":
        return value.lower() not in ("true", "false")
    if key.lower() in LFS_FILTERS:
        return value != LFS_FILTERS[key.lower()]
    return not SAFE_KEYS.match(key)


def repo_risk(folder: Path, subcommand: str, _depth: int = 0) -> str | None:
    """Why git may start a program for ``subcommand`` in ``folder``, or None. Every doubt is a reason.

    ``any`` stands for a command that does more than read: every hook counts and fewer settings are fine."""
    strict = subcommand == "any"
    git = _find_git()
    if git is None:
        return "git-not-found"
    listing = _run(git, folder, "config", "--list", "--show-scope", "-z")
    places = _run(git, folder, "rev-parse", "--absolute-git-dir", "--git-path", "hooks")
    if listing is None or places is None or len(places.splitlines()) != 2:
        return "no-readable-repository"
    fields = listing.split("\0")[:-1]
    if len(fields) % 2:
        return "unreadable-settings"
    for scope, setting in zip(fields[::2], fields[1::2]):
        key, _, value = setting.partition("\n")
        if scope not in ("system", "global", "command") and _setting_risk(key, value, strict):
            return "setting:" + re.sub(r"[^\w.*-]", "_", key)[:60]
    hooks = folder / places.splitlines()[1]
    try:
        active = {p.name for p in hooks.iterdir() if p.is_file() and p.suffix != ".sample"} if hooks.is_dir() else set()
    except OSError:
        return "unreadable-hooks"
    if active if strict else active & {"post-index-change", "post-index-change.exe"}:
        return "hook:" + re.sub(r"[^\w.-]", "_", min(active))[:40]
    if not strict and subcommand not in REFRESHES_INDEX:
        return None
    top = _run(git, folder, "rev-parse", "--show-toplevel")
    if top is None:
        return "no-work-tree"
    root = Path(top.rstrip("\r\n"))
    entries = _run(git, root, "ls-files", "--stage", "-z")
    if entries is None:
        return "unreadable-index"
    inner = [e.split("\t", 1)[1] for e in entries.split("\0") if e.startswith("160000 ")]
    inner = [root / name for name in inner if (root / name / ".git").exists()]
    if len(inner) > MAX_SUBMODULES or (inner and _depth):
        return "many-submodules"
    for submodule in inner:
        if risk := repo_risk(submodule, subcommand, _depth + 1):
            return f"submodule:{risk}"
    return None
