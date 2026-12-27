#!/usr/bin/env python3
"""Save unfinished git work as verified bundles and patches, and restore it beside existing work.

    python save_work.py scan   --repo <checkout> [--fetch] [--json]
    python save_work.py pack   --repo <checkout> --out <dir> [--item ID]... [--exclude PATH]... [--max-mb 25] [--json]
    python save_work.py verify <dir> --repo <checkout> [--json]
    python save_work.py restore <dir> --repo <checkout> [--item ID]... [--prefix TEXT] [--worktrees DIR] [--apply] [--json]
    python save_work.py push-check --repo <checkout> [--json]
    python save_work.py snapshot   --repo <worktree> [--exclude PATH]... [--reviewed PATH]... [--message TEXT] [--json]

scan   lists what exists only in this checkout: local branches with commits on no remote, uncommitted changes
       (tracked and untracked, ignored files left out) in the main checkout and each linked worktree, stashes,
       and tracker lines in .agent-flow/tickets.jsonl that differ from origin. --fetch runs git fetch first.
pack   copies the chosen items into <dir>/<repo folder>/: one git bundle per branch (prerequisites recorded),
       one binary patch per worktree and per stash, changed tracker lines, manifest.json, and <dir>/SHA256SUMS.
       Secret-looking and oversized files are left out and listed. The checkout's status, index, refs and
       stash list are compared before and after; git only adds loose objects while building a patch.
verify checks SHA256SUMS, then applies every item in a temporary mirror clone of --repo: bundles with
       git bundle verify and a fetch, patches with git apply --check on their base commit. The manifest's file
       names, branch names, commit ids and hashes are checked before git uses them.
restore runs the same checks as verify, then prints the git commands for each item; --apply runs them. A bundle
       becomes a new branch under its saved name, a patch a new worktree on a new restore/<item> branch in
       <main checkout>.worktrees (--worktrees picks another folder). --prefix TEXT goes before every new branch
       name in place of restore/. One existing name or path refuses the whole restore before anything is written.
       A patch that changes a submodule is refused, because git apply skips that part in a worktree. Existing branches,
       tags, stashes, changed and untracked files, the index and the git config are compared before and after; ignored
       files are not. Tracker lines are listed with the import command, never imported. A failed step stops the run
       and deletes nothing.
push-check looks for secret-looking file names and credential text in every commit of every branch and tag, and in the
       changed and untracked files of each worktree. It never prints a found value. Exit 0 means that everything was
       read and nothing found; 2 means that the check isn't complete. It reads ordinary files only, not stashes.
snapshot copies one worktree's uncommitted and untracked files into a commit on top of HEAD, without a branch, and
       prints its id. It never pushes. Secret-looking names are left out; credential text refuses the snapshot unless
       --reviewed names the file.

Exit codes: 0 ok, 1 something to report (scan found nothing, pack or restore refused an item, verify or a step failed, push-check
found something, snapshot was refused or had nothing to copy),
2 usage or git errors. Stdlib only; python 3.9+ and git 2.32+.
"""
from __future__ import annotations

import argparse
import fnmatch
import hashlib
import json
import os
import re
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

SCHEMA = "cross-pc-save-work"
TRACKER = ".agent-flow/tickets.jsonl"
TIMEOUT = 120
# Without replace refs, git shows the history that a push or a bundle really carries.
GIT_ENV = {"GIT_OPTIONAL_LOCKS": "0", "GIT_TERMINAL_PROMPT": "0", "GIT_NO_REPLACE_OBJECTS": "1", "LC_ALL": "C"}
# File names that usually hold credentials or machine-local state. Matched on the last path segment, case-insensitive.
SECRET_NAMES = [
    ".env", ".env.*", "*.pem", "*.key", "*.p12", "*.pfx", "*.jks", "*.keystore", "*.kdbx", "*.ppk",
    "id_rsa", "id_dsa", "id_ecdsa", "id_ed25519", "secrets.*", "secret.*", "credentials", "credentials.*",
    "*.credentials.json", "client_secret*.json", "settings.local.json", ".netrc", ".npmrc", ".pypirc",
    ".git-credentials", "auth.json", "oauth_creds.json", "known_hosts", "mcp.json",
]
SECRET_ALLOW = [".env.example", ".env.sample", ".env.template"]
# Content that looks like a credential. A hit refuses the item.
# A token starts at a word boundary or right after an escape (\n, \t, \x0a and the like) in JSON or source text, whose
# last character is a word character and hides the boundary. Only JSON's letter escapes count: with \a, a path part
# such as \ask-the-user would look like a token.
TOKEN_START = r"(?:\b|(?<=\\[bfnrt])|(?<=\\u[0-9A-Fa-f]{4})|(?<=\\x[0-9A-Fa-f]{2}))"
SECRET_TEXT = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----|" + TOKEN_START +
    r"(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{40,}|sk-(?:ant-)?[A-Za-z0-9_-]{20,}|AKIA[0-9A-Z]{16}\b|"
    r"xox[abprs]-[A-Za-z0-9-]{10,}|AIza[0-9A-Za-z_-]{35}\b)"
)

# Every match of SECRET_TEXT contains one of these. Looking for them first makes a long history about ten times faster.
SECRET_STARTS = (b"-----BEGIN ", b"ghp_", b"gho_", b"ghu_", b"ghs_", b"ghr_", b"github_pat_", b"sk-", b"AKIA", b"xox", b"AIza")


class GitError(RuntimeError):
    pass


def _run(cwd, args, env=None, data=None, timeout=TIMEOUT) -> subprocess.CompletedProcess:
    base = dict(os.environ, **GIT_ENV)
    base.update(env or {})
    return subprocess.run(["git", "-C", str(cwd), *args], input=data, capture_output=True, env=base,
                          timeout=timeout, check=False)


def git_bytes(cwd, *args, env=None, data=None) -> bytes:
    r = _run(cwd, args, env, data)
    if r.returncode != 0:
        raise GitError(f"git {' '.join(args[:3])}: {r.stderr.decode('utf-8', 'replace').strip()}")
    return r.stdout


def git(cwd, *args, env=None, data=None) -> str:
    return git_bytes(cwd, *args, env=env, data=data).decode("utf-8", "replace")


def git_rc(cwd, *args, env=None) -> tuple[int, str]:
    r = _run(cwd, args, env)
    return r.returncode, (r.stdout + r.stderr).decode("utf-8", "replace")


def slug(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "-", s).strip("-.") or "x"


def remote_key(url: str) -> str:
    """host/owner/repo, lowercased, without credentials or .git; "" for a local path or file:// remote, which
    names a folder on this machine and must not travel."""
    u = url.strip().split("?", 1)[0].rstrip("/")
    m = re.match(r"^[a-z][a-z0-9+.-]*://(?:[^/@]+@)?([^/:]+)(?::\d+)?/(.+)$", u, re.I)
    if not m:
        m = re.match(r"^(?:[^/@:]+@)?([^/:\\]{2,}):(?!\\)(.+)$", u)  # scp-like git@host:owner/repo
    if not m or u.lower().startswith("file:"):
        return ""
    path = re.sub(r"\.git$", "", m.group(2).strip("/"))
    return f"{m.group(1)}/{path}".lower()


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def secret_name(path: str) -> bool:
    name = PurePosixPath(path).name.lower()
    if name in SECRET_ALLOW:
        return False
    return any(fnmatch.fnmatchcase(name, pat) for pat in SECRET_NAMES)


def excluded(path: str, globs: list[str]) -> bool:
    return any(fnmatch.fnmatchcase(path, g) or path == g or path.startswith(g.rstrip("/") + "/") for g in globs)


# ---- read the repository ---------------------------------------------------------------------------------------

def repo_info(repo: Path) -> dict:
    top = Path(git(repo, "rev-parse", "--show-toplevel").strip())
    remotes = git(top, "remote").split()
    origin, local_name = "", ""
    if remotes:
        name = "origin" if "origin" in remotes else remotes[0]
        url = git(top, "remote", "get-url", name).strip()
        origin = remote_key(url)
        local_name = re.sub(r"\.git$", "", re.split(r"[/\\:]", url.rstrip("/\\"))[-1])
    default = ""
    code, out = git_rc(top, "symbolic-ref", "-q", "--short", "refs/remotes/origin/HEAD")
    if code == 0 and out.strip():
        default = out.strip()
    else:
        for cand in ("origin/main", "origin/master"):
            if git_rc(top, "rev-parse", "-q", "--verify", cand + "^{commit}")[0] == 0:
                default = cand
                break
    default_sha = git(top, "rev-parse", default + "^{commit}").strip() if default else ""
    code, head = git_rc(top, "symbolic-ref", "-q", "--short", "HEAD")
    main_tree = Path(git(top, "rev-parse", "--path-format=absolute", "--git-common-dir").strip()).parent
    name = origin.rsplit("/", 1)[-1] if origin else (local_name or main_tree.name)
    return {"top": top, "name": slug(name), "folder": top.name, "origin": origin, "has_remote": bool(remotes), "default": default,
            "default_sha": default_sha, "head_branch": head.strip() if code == 0 else "",
            "head_sha": git(top, "rev-parse", "HEAD").strip()}


def worktrees(top: Path) -> list[dict]:
    out, cur = [], {}
    for line in git(top, "worktree", "list", "--porcelain").splitlines() + [""]:
        if not line:
            if cur.get("path"):
                out.append(cur)
            cur = {}
        elif line.startswith("worktree "):
            cur["path"] = Path(line[9:])
        elif line.startswith("HEAD "):
            cur["head"] = line[5:]
        elif line.startswith("branch "):
            cur["branch"] = line[7:].removeprefix("refs/heads/")
        elif line in ("bare", "prunable") or line.startswith("prunable "):
            cur["skip"] = True
    for i, w in enumerate(out):
        w["main"] = i == 0
    return [w for w in out if not w.get("skip") and w.get("head")]


def in_progress(wt: Path) -> str:
    for name, label in (("MERGE_HEAD", "merge"), ("rebase-merge", "rebase"), ("rebase-apply", "rebase or am"),
                        ("CHERRY_PICK_HEAD", "cherry-pick"), ("REVERT_HEAD", "revert"), ("BISECT_LOG", "bisect")):
        p = Path(git(wt, "rev-parse", "--git-path", name).strip())
        if not p.is_absolute():
            p = wt / p
        if p.exists():
            return label
    return ""


def dirty_paths(wt: Path) -> tuple[list[str], list[str], list[str]]:
    """Changed tracked paths, untracked non-ignored paths, and unmerged paths."""
    changed, unmerged = [], []
    raw = git(wt, "status", "--porcelain=v1", "-z", "--untracked-files=no", "--no-renames")
    for entry in raw.split("\0"):
        if len(entry) > 3:
            xy, path = entry[:2], entry[3:]
            (unmerged if "U" in xy or xy in ("AA", "DD") else changed).append(path)
    untracked = [p for p in git(wt, "ls-files", "-z", "--others", "--exclude-standard").split("\0") if p]
    return changed, untracked, unmerged


def tracker_changes(top: Path, info: dict) -> list[str]:
    """Lines of the working tickets.jsonl that are new or differ from the same ticket in origin's snapshot."""
    path = top / TRACKER
    if not path.is_file():
        return []
    ref = info["default"] or "HEAD"
    code, theirs = git_rc(top, "show", f"{ref}:{TRACKER}")
    known = {}
    for line in (theirs.splitlines() if code == 0 else []):
        try:
            known[json.loads(line)["id"]] = json.loads(line)
        except (ValueError, KeyError, TypeError):
            continue
    out = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if isinstance(rec, dict) and rec.get("id") and known.get(rec["id"]) != rec:
            out.append(line)
    return out


def scan(repo: Path, fetch: bool = False) -> dict:
    info = repo_info(repo)
    top = info["top"]
    if fetch and info["has_remote"]:
        subprocess.run(["git", "-C", str(top), "fetch", "--prune", "--quiet"], capture_output=True, timeout=600,
                       check=False, env=dict(os.environ, GIT_TERMINAL_PROMPT="0"))
        info = repo_info(repo)
    items, notes = [], []
    for line in git(top, "for-each-ref", "--format=%(refname:short)%00%(objectname)", "refs/heads").splitlines():
        name, sha = line.split("\0")
        args = ["rev-list", "--count", sha] + (["--not", "--remotes"] if info["has_remote"] else [])
        count = int(git(top, *args).strip())
        if not count:
            continue
        item = {"id": f"branch:{name}", "kind": "branch", "branch": name, "tip": sha, "commits": count,
                "status": "ok"}
        if info["default"]:
            cherry = [l for l in git(top, "cherry", info["default"], sha).splitlines() if l.strip()]
            if cherry and all(l.startswith("-") for l in cherry):
                item["status"] = "equivalent-on-origin"
            item["base"] = git_rc(top, "merge-base", info["default"], sha)[1].strip()
        items.append(item)
    for w in worktrees(top):
        wt = w["path"]
        label = "." if w["main"] else wt.name
        if not w.get("branch"):
            lost = int(git(top, "rev-list", "--count", w["head"], "--not", "--branches", "--remotes").strip())
            if lost:
                items.append({"id": f"detached:{label}", "kind": "detached", "worktree": label, "tip": w["head"],
                              "commits": lost, "status": "needs-human: detached HEAD with commits on no branch; "
                              "the user creates a branch, then run scan again"})
        op = in_progress(wt)
        changed, untracked, unmerged = dirty_paths(wt)
        changed = [p for p in changed if p != TRACKER]
        if not (changed or untracked or unmerged or op):
            continue
        item = {"id": f"uncommitted:{label}", "kind": "uncommitted", "worktree": label, "branch": w.get("branch", ""),
                "base": w["head"], "changed": len(changed), "untracked": len(untracked), "status": "ok"}
        if unmerged or op:
            item["status"] = "needs-human: " + (f"{op} in progress" if op else f"{len(unmerged)} unmerged paths")
        items.append(item)
    stash = git(top, "stash", "list", "--format=%gd%x09%H%x09%P%x09%gs").splitlines()
    for line in stash:
        ref, sha, parents, subject = (line.split("\t") + ["", "", "", ""])[:4]
        n = re.sub(r"\D", "", ref)
        items.append({"id": f"stash:{n}", "kind": "stash", "ref": ref, "tip": sha, "base": parents.split()[0],
                      "untracked_commit": parents.split()[2] if len(parents.split()) > 2 else "",
                      "subject": subject, "status": "ok"})
    lines = tracker_changes(top, info)
    if lines:
        items.append({"id": "tickets", "kind": "tickets", "lines": len(lines), "status": "ok"})
    if not info["has_remote"]:
        notes.append("no remote: every branch counts as unpushed, and its bundle holds the full history")
    public = {k: v for k, v in info.items() if k != "top"}
    return {"schema": SCHEMA, "repo": public, "items": items, "notes": notes}


# ---- pack --------------------------------------------------------------------------------------------------------

def state(top: Path) -> dict:
    """What pack must leave unchanged."""
    index = Path(git(top, "rev-parse", "--git-path", "index").strip())
    index = index if index.is_absolute() else top / index
    trees = {}
    for w in worktrees(top):
        trees[str(w["path"])] = git(w["path"], "status", "--porcelain=v1", "-z", "--untracked-files=all")
    return {"refs": git(top, "for-each-ref", "--format=%(refname) %(objectname)"),
            "stash": git(top, "stash", "list", "--format=%H"), "trees": trees,
            "index": sha256(index) if index.is_file() else ""}


def bundle_header(path: Path) -> tuple[list[str], list[str]]:
    prereq, heads = [], []
    with open(path, "rb") as f:
        f.readline()
        for raw in iter(f.readline, b""):
            line = raw.decode("utf-8", "replace").rstrip("\n")
            if not line:
                break
            if line.startswith("-"):
                prereq.append(line[1:].split(" ", 1)[0])
            elif not line.startswith("@"):
                heads.append(line)
    return prereq, heads


def check_text(data: bytes) -> str:
    m = SECRET_TEXT.search(data.decode("utf-8", "replace"))
    if not m:
        return ""
    line = data[: m.start()].count(b"\n") + 1
    return f"possible credential on patch line {line}"


def texts(value):
    """Every string in a decoded JSON value, keys included."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for k, v in value.items():
            yield k
            yield from texts(v)
    elif isinstance(value, list):
        for v in value:
            yield from texts(v)


def tracker_problem(lines: list[str]) -> str:
    """Credential text in a tracker line, raw or decoded: in raw JSON an escape such as \\n hides a token's start."""
    for line in lines:
        rec = json.loads(line)
        if any(check_text(s.encode("utf-8", "replace")) for s in (line, *texts(rec))):
            reason = f"possible credential in ticket {rec['id']}"
            return "possible credential in a ticket id" if check_text(reason.encode("utf-8", "replace")) else reason
    return ""


def local_only(top: Path, base: str, packed_tips: list[str], has_remote: bool) -> bool:
    """True when base is on no remote and in no bundle of this run, so a fresh clone could not apply the patch."""
    args = ["rev-list", "-1", base, "--not", *packed_tips] + (["--remotes"] if has_remote else [])
    return bool(git(top, *args).strip())


def branch_problem(top: Path, tip: str, has_remote: bool, globs: list[str]) -> str:
    """Secret-looking or excluded names and credential text in any commit the bundle would carry."""
    span = [tip, "--not", "--remotes"] if has_remote else [tip]
    names = sorted({n for n in git(top, "log", "--format=", "--name-only", *span).splitlines() if n.strip()})
    bad = [n for n in names if secret_name(n) or excluded(n, globs)]
    if bad:
        return "commits touch secret-looking or excluded files: " + ", ".join(bad[:5])
    hit = check_text(git_bytes(top, "log", "-p", "--binary", "--format=", *span))
    return hit.replace("patch line", "line of the branch's diffs") if hit else ""


def keep_hidden(wt: Path, env: dict) -> list[dict]:
    """Carry skip-worktree and assume-unchanged over to the temporary index: git status hides local changes in such files, so
    they must not slip into a copy. Returns the ones that do have local changes."""
    flags = [(e[0], e[2:]) for e in git(wt, "ls-files", "-v", "-z").split("\0") if e]
    known = set(git(wt, "ls-files", "-z", env=env).split("\0"))
    hidden = {"--skip-worktree": [p for f, p in flags if f in "Ss" and p in known],
              "--assume-unchanged": [p for f, p in flags if f.islower() and p in known]}
    for option, paths in hidden.items():
        if paths:
            git(wt, "update-index", "-z", option, "--stdin", env=env, data="".join(f"{p}\0" for p in paths).encode())
    here = sorted({p for paths in hidden.values() for p in paths if (wt / p).is_file()})
    if not here:
        return []
    stored = {}
    for entry in git(wt, "ls-files", "-s", "-z", env=env).split("\0"):
        meta, _, path = entry.partition("\t")
        stored[path] = meta.split()[1] if meta else ""
    now = git(wt, "hash-object", "--stdin-paths", data="".join(f"{p}\n" for p in here).encode()).split()
    return [{"path": p, "reason": "local changes that git status hides"} for p, sha in zip(here, now) if stored.get(p) != sha]


def worktree_patch(wt: Path, globs: list[str], max_bytes: int, tmp: Path) -> tuple[bytes, list[str], list[dict]]:
    changed, untracked, _ = dirty_paths(wt)
    skipped = []
    keep_out = [TRACKER]
    for p in sorted(set(changed + untracked)):
        reason = ""
        if p == TRACKER:
            continue
        if excluded(p, globs):
            reason = "excluded"
        elif secret_name(p):
            reason = "secret-looking name"
        elif p in untracked and (wt / p).is_file() and (wt / p).stat().st_size > max_bytes:
            reason = "over the size limit"
        if reason:
            skipped.append({"path": p, "reason": reason})
            keep_out.append(p)
    index = tmp / f"index-{slug(wt.name)}"
    env = {"GIT_INDEX_FILE": str(index)}
    git(wt, "read-tree", "HEAD", env=env)
    skipped += keep_hidden(wt, env)
    specs = ["."] + [f":(exclude,literal){p}" for p in keep_out]
    git(wt, "add", "-A", "--", *specs, env=env)
    names = [n for n in git(wt, "diff", "--cached", "--name-only", "-z", "HEAD", env=env).split("\0") if n]
    wrong = [n for n in names if secret_name(n) or excluded(n, globs)]
    if wrong:  # git took a file that its status doesn't show
        raise GitError("these files should have stayed out: " + ", ".join(wrong[:5]))
    patch = git_bytes(wt, "diff", "--cached", "--binary", "--full-index", "HEAD", env=env)
    return patch, names, skipped


def stash_patch(top: Path, item: dict) -> tuple[bytes, list[str]]:
    patch = git_bytes(top, "diff", "--binary", "--full-index", item["base"], item["tip"])
    names = [n for n in git(top, "diff", "--name-only", "-z", item["base"], item["tip"]).split("\0") if n]
    if item.get("untracked_commit"):
        empty = git(top, "hash-object", "-t", "tree", "--stdin", data=b"").strip()
        patch += git_bytes(top, "diff", "--binary", "--full-index", empty, item["untracked_commit"])
        names += [n for n in git(top, "diff", "--name-only", "-z", empty, item["untracked_commit"]).split("\0") if n]
    return patch, names


def write_sums(out: Path) -> None:
    lines = []
    for p in sorted(out.rglob("*")):
        if p.is_file() and p.name != "SHA256SUMS":
            lines.append(f"{sha256(p)}  {p.relative_to(out).as_posix()}")
    (out / "SHA256SUMS").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")


def restore_hint(item: dict) -> str:
    return f'save_work.py restore <set> --repo <checkout> --item "{item["id"]}"'


def pack(repo: Path, out: Path, wanted: list[str], globs: list[str], max_mb: float) -> dict:
    found = scan(repo)
    info = repo_info(repo)
    top = info["top"]
    out = out.resolve()
    if out == top or top in out.parents:
        raise GitError(f"--out must be outside the checkout ({top})")
    dest = out / info["name"]
    if dest.exists():
        raise GitError(f"{dest} already exists; pick a new --out or remove it yourself")
    max_bytes = int(max_mb * 1024 * 1024)
    chosen = [i for i in found["items"] if (i["id"] in wanted if wanted else i["status"] == "ok")]
    missing = sorted(set(wanted) - {i["id"] for i in found["items"]})
    before = state(top)
    packed: list[dict] = []
    packed_tips: list[str] = []
    refused: list[dict] = [{"id": m, "reason": "no such item"} for m in missing]
    dest.mkdir(parents=True)
    with tempfile.TemporaryDirectory(prefix="save-work-") as t:
        tmp = Path(t)
        for item in chosen:
            if item["status"].startswith("needs-human"):
                refused.append({"id": item["id"], "reason": item["status"]})
                continue
            rec = {k: v for k, v in item.items() if k not in ("status",)}
            if item["kind"] == "branch":
                problem = branch_problem(top, item["tip"], info["has_remote"], globs)
                if problem:
                    refused.append({"id": item["id"], "reason": problem})
                    continue
                f = dest / f"branch-{slug(item['branch'])}.bundle"
                args = ["bundle", "create", str(f), f"refs/heads/{item['branch']}"]
                if info["has_remote"]:
                    args += ["--not", "--remotes"]
                git(top, *args)
                rec["prerequisites"], _ = bundle_header(f)
            elif item["kind"] == "tickets":
                lines = tracker_changes(top, info)
                problem = tracker_problem(lines)
                if problem:
                    refused.append({"id": item["id"], "reason": problem})
                    continue
                f = dest / "tickets.jsonl"
                f.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
            else:
                if local_only(top, item["base"], packed_tips, info["has_remote"]):
                    refused.append({"id": item["id"], "reason": f"base {item['base'][:12]} is on no remote and in no "
                                    "bundle of this save; add the branch that holds it"})
                    continue
                if item["kind"] == "uncommitted":
                    wt = next(w["path"] for w in worktrees(top)
                              if ("." if w["main"] else w["path"].name) == item["worktree"])
                    data, names, skipped = worktree_patch(wt, globs, max_bytes, tmp)
                    f = dest / f"uncommitted-{slug(item['worktree'] if item['worktree'] != '.' else 'main')}.patch"
                else:
                    data, names = stash_patch(top, item)
                    skipped = []
                    bad = [n for n in names if secret_name(n) or excluded(n, globs)]
                    if bad:
                        refused.append({"id": item["id"], "reason": "holds secret-looking or excluded files: "
                                        + ", ".join(bad[:5])})
                        continue
                    f = dest / f"stash-{item['id'].split(':')[1]}.patch"
                problem = check_text(data) or ("" if len(data) <= max_bytes else "patch over the size limit")
                if not data.strip():
                    problem = problem or "nothing left to save after exclusions"
                if problem:
                    refused.append({"id": item["id"], "reason": problem})
                    rec_skipped = skipped
                    if rec_skipped:
                        refused[-1]["skipped"] = rec_skipped
                    continue
                f.write_bytes(data)
                rec["files"], rec["skipped"] = names, skipped
            if f.stat().st_size > max_bytes:
                f.unlink()
                refused.append({"id": item["id"], "reason": "file over the size limit"})
                continue
            rec.update(file=f.name, bytes=f.stat().st_size, sha256=sha256(f), restore=restore_hint(item))
            packed.append(rec)
            if item["kind"] == "branch":  # only a bundle that was kept can carry a later patch's base
                packed_tips.append(item["tip"])
    after = state(top)
    changed = [k for k in before if before[k] != after[k]]
    repo_pub = {k: v for k, v in info.items() if k != "top"}
    manifest = {"schema": SCHEMA, "schema_version": 1, "created_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "host": socket.gethostname(), "repo": repo_pub, "items": packed, "refused": refused,
                "source_unchanged": not changed}
    (dest / "manifest.json").write_text(json.dumps(manifest, indent=1) + "\n", encoding="utf-8", newline="\n")
    write_sums(out)
    if changed:
        raise GitError(f"the checkout changed while packing ({', '.join(changed)}); stop and check it")
    return manifest


# ---- push-check and snapshot --------------------------------------------------------------------------------------

def objects(top: Path, shas: list[str]):
    """(id, type, content) of each object, one at a time, so a long history doesn't fill the memory."""
    with tempfile.TemporaryFile() as ids:
        ids.write("".join(f"{sha}\n" for sha in shas).encode())
        ids.seek(0)
        env = dict(os.environ, **GIT_ENV)
        with subprocess.Popen(["git", "-C", str(top), "cat-file", "--batch", "--buffer"], stdin=ids,
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env) as proc:
            for sha in shas:
                head = proc.stdout.readline().decode("ascii", "replace").split()
                if len(head) != 3 or head[0] != sha:
                    proc.kill()
                    raise GitError(f"object {sha[:12]} can't be read, so the check isn't complete")
                data = proc.stdout.read(int(head[2]))
                if len(data) != int(head[2]) or proc.stdout.read(1) != b"\n":
                    proc.kill()
                    raise GitError(f"object {sha[:12]} is damaged, so the check isn't complete")
                yield sha, head[1], data
            if proc.stdout.read(1) or proc.wait():
                raise GitError("git cat-file failed, so the check isn't complete")


def credentials(data: bytes) -> list[tuple[int, str]]:
    """(line, what) for each credential-like text. The value itself is never part of the answer. Text with zero bytes, such as
    UTF-16 from Windows PowerShell, is searched without them as well."""
    found = list(_credentials(data))
    if b"\0" in data:
        found += [hit for hit in _credentials(data.replace(b"\0", b"")) if hit not in found]
    return found


def _credentials(data: bytes):
    if not any(start in data for start in SECRET_STARTS):
        return
    text = data.decode("utf-8", "replace")
    for m in SECRET_TEXT.finditer(text):
        if m[0].startswith("-----"):
            follows = re.search(r"[A-Za-z0-9+/=]{40,}", text[m.end(): m.end() + 600])
            what = "private key header, " + ("key text follows" if follows else "no key text after it")
        else:
            start = re.match(r"gh[pousr]_|github_pat_|sk-(?:ant-)?|AKIA|xox[abprs]-|AIza", m[0])
            what = f"token {start[0]}..., {len(m[0])} characters"
        yield text.count("\n", 0, m.start()) + 1, what


def push_check(repo: Path) -> dict:
    top = Path(git(repo, "rev-parse", "--show-toplevel").strip())
    if git(top, "rev-parse", "--is-shallow-repository").strip() == "true":
        raise GitError("this is a shallow clone, so its history can't be checked")
    grafts = Path(git(top, "rev-parse", "--path-format=absolute", "--git-path", "info/grafts").strip())
    if grafts.exists():
        raise GitError("info/grafts changes what git shows of the history, so it can't be checked")
    trees = worktrees(top)
    heads = sorted({w["head"] for w in trees if w["head"].strip("0")})
    if not heads:
        raise GitError("no commit yet, so there is nothing to push")
    refs = ["--branches", "--tags", *heads]
    found: dict = {}

    def add(where: str, path: str, what: str, line: int = 0, sha: str = "") -> None:
        hit = found.setdefault((where, path, what, sha), {"where": where, "path": path, "what": what, "lines": [], "object": sha})
        if line and line not in hit["lines"]:
            hit["lines"].append(line)

    names = {n.strip("\n") for n in git(top, "log", "-z", "-m", "--format=", "--name-only", *refs).split("\0")}
    for name in sorted(n for n in names if n and secret_name(n)):
        add("history", name, "secret-looking name")
    paths = {}
    for line in git(top, "rev-list", "--objects", *refs).splitlines():
        sha, _, path = line.partition(" ")
        paths[sha] = path
    kinds = [line.split() for line in git(top, "cat-file", "--batch-check", data="".join(f"{s}\n" for s in paths).encode()).splitlines()]
    if any(len(k) != 3 for k in kinds):
        raise GitError("some objects are missing here, so the check isn't complete")
    wanted = [k[0] for k in kinds if k[1] != "tree"]
    for sha, kind, data in objects(top, wanted):
        if data.startswith(b"version https://git-lfs"):
            add("history", paths[sha], "Git LFS pointer: the file behind it isn't checked", 0, sha[:12])
        for line, what in credentials(data):
            add("history", paths[sha] or f"{kind} message", what, line, sha[:12])
    files = 0
    for w in trees:
        label = "files" if w["main"] else f"files of {w['path'].name}"
        changed, untracked, unmerged = dirty_paths(w["path"])
        gone = set(git(w["path"], "diff", "--name-only", "--diff-filter=D", "-z", "HEAD").split("\0"))
        gone.update(git(w["path"], "ls-files", "--deleted", "-z").split("\0"))
        for path in sorted({*changed, *untracked, *unmerged}):
            full = w["path"] / path
            if secret_name(path):
                add(label, path, "secret-looking name")
            if full.is_symlink():
                data = os.readlink(full).encode("utf-8", "replace")
            elif full.is_dir():
                add(label, path, "a repository inside this one: its content doesn't travel")
                continue
            elif full.is_file():
                data = full.read_bytes()
            elif path in gone:
                continue
            else:
                raise GitError(f"{label}: {plain(path)} can't be read, so the check isn't complete")
            files += 1
            for line, what in credentials(data):
                add(label, path, what, line)
    return {"repo": top.name, "objects": len(wanted), "files": files, "hits": list(found.values())}


def snapshot(repo: Path, globs: list[str], reviewed: list[str], message: str) -> dict:
    wt = Path(git(repo, "rev-parse", "--show-toplevel").strip())
    head = git(wt, "rev-parse", "--verify", "HEAD^{commit}").strip()
    result = {"commit": "", "base": head, "files": [], "left_out": [], "refused": []}
    changed, untracked, unmerged = dirty_paths(wt)
    op = in_progress(wt)
    if op or unmerged:
        result["refused"].append(f"{op or 'merge'} in progress: finish it first")
        return result
    before = state(wt)
    with tempfile.TemporaryDirectory(prefix="save-work-") as tmp:
        _, names, result["left_out"] = worktree_patch(wt, globs, sys.maxsize, Path(tmp))
        if TRACKER in changed + untracked:
            result["left_out"].append({"path": TRACKER, "reason": "tracker lines: publish them the project's own way"})
        result["left_out"] += [{"path": p, "reason": "changes inside a submodule"} for p in changed
                               if p not in names and (wt / p).is_dir()]
        if not names:
            return result
        env = {"GIT_INDEX_FILE": str(Path(tmp) / f"index-{slug(wt.name)}")}
        tree = git(wt, "write-tree", env=env).strip()
        entries = {}
        for entry in git(wt, "ls-tree", "-r", "-z", tree).split("\0"):
            meta, _, path = entry.partition("\t")
            if path in names:
                entries[path] = meta.split()
        for path in names:
            if path in entries and entries[path][1] == "commit":
                result["refused"].append(f"{path}: a repository inside this one, its content doesn't travel (--exclude it)")
        blobs = {}
        for path, meta in entries.items():
            if meta[1] == "blob" and path not in reviewed:
                blobs.setdefault(meta[2], []).append(path)
        for sha, _, data in objects(wt, list(blobs)):
            for line, what in credentials(data):
                result["refused"].extend(f"{path}:{line}: {what}" for path in blobs[sha])
        if not result["refused"]:
            commit = git(wt, "commit-tree", tree, "-p", head, data=message.encode()).strip()
            if not re.fullmatch(r"[0-9a-f]{40,64}", commit):
                raise GitError("git gave no commit id")
            if state(wt) != before:
                raise GitError("the checkout changed meanwhile: run it again")
            result.update(commit=commit, files=names)
    return result


# ---- verify ------------------------------------------------------------------------------------------------------

def _rm(func, path, *_):
    os.chmod(path, stat.S_IWRITE)
    func(path)


def rmtree(path: Path) -> None:
    """Delete a temporary folder this script created; git marks pack files read-only on Windows."""
    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=_rm)
    else:
        shutil.rmtree(path, onerror=_rm)


def check_sums(out: Path) -> list[str]:
    sums = out / "SHA256SUMS"
    if not sums.is_file():
        return ["SHA256SUMS missing"]
    errors = []
    for line in sums.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        digest, rel = line.split("  ", 1)
        p = out / rel
        if not p.is_file():
            errors.append(f"{rel}: missing (still syncing?)")
        elif sha256(p) != digest:
            errors.append(f"{rel}: hash differs")
    return errors


def manifest_files(out: Path) -> list[Path]:
    return sorted(out.glob("*/manifest.json")) or sorted(out.glob("manifest.json"))


def same_repo(manifest: dict, info: dict) -> bool:
    theirs = manifest.get("repo", {})
    return (theirs.get("origin") or theirs.get("name")) == (info["origin"] or info["name"])


def item_problem(item: dict, folder: Path) -> str:
    """Why a manifest row can't be used. The set may come from another PC, so its values are checked before git sees them."""
    kind, name = item.get("kind"), str(item.get("file"))
    if kind not in ("branch", "uncommitted", "stash", "tickets"):
        return "unknown kind of item"
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", name):
        return "its file is not a plain file name"
    f = folder / name
    if f.is_symlink() or not f.is_file():
        return f"{name} is missing from the set"
    if sha256(f) != item.get("sha256"):
        return f"{name}: hash differs from the manifest"
    if kind == "tickets":
        return ""
    commit = str(item.get("tip" if kind == "branch" else "base"))
    if not re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", commit):
        return f"its {'tip' if kind == 'branch' else 'base'} is not a commit id"
    if kind == "branch":
        ref = f"refs/heads/{item.get('branch')}"
        if git_rc(folder, "check-ref-format", ref)[0] != 0:
            return "its branch is not a valid branch name"
        if f"{commit} {ref}" not in bundle_header(f)[1]:
            return f"{name} does not hold {ref} at {commit[:12]}"
    return ""


def submodule_changes(repo: Path, base: str, env: dict) -> list[str]:
    """Submodule paths that differ between base and the index in env. Patch text can't tell: a rename has no mode line."""
    raw = git(repo, "diff-index", "--cached", "--raw", "--no-renames", "--ignore-submodules=none", "-z", base, env=env)
    parts = raw.split("\0")
    return [path for meta, path in zip(parts[::2], parts[1::2]) if "160000" in meta[1:].split()[:2]]


def verify(out: Path, repo: Path) -> dict:
    out = out.resolve()
    results = [{"id": "SHA256SUMS", "ok": not (e := check_sums(out)), "detail": "; ".join(e)}]
    manifests = manifest_files(out)
    info = repo_info(repo)
    top = info["top"]
    skipped = 0
    tmp = Path(tempfile.mkdtemp(prefix="save-work-verify-"))
    try:
        mirror = tmp / "mirror.git"
        subprocess.run(["git", "clone", "--quiet", "--mirror", "--no-hardlinks", str(top), str(mirror)],
                       capture_output=True, timeout=600, check=True)
        for mf in manifests:
            m = json.loads(mf.read_text(encoding="utf-8"))
            if not same_repo(m, info):
                skipped += 1
                results.append({"id": mf.parent.name, "ok": True, "skipped": True,
                                 "detail": "another repository; verify it with its own --repo"})
                continue
            rows = m.get("items", [])
            if m.get("schema") != SCHEMA or m.get("schema_version") != 1 or not all(
                    isinstance(i, dict) and isinstance(i.get("id"), str) for i in rows):
                results.append({"id": mf.parent.name, "ok": False, "detail": "not a manifest this version can read"})
                continue
            fetched: dict[str, str] = {}  # branch item -> its ref in the mirror
            for item in sorted(rows, key=lambda i: i.get("kind") != "branch"):
                res = {"id": f"{mf.parent.name}/{item['id']}", "item": item["id"], "ok": True, "detail": ""}
                results.append(res)
                problem = item_problem(item, mf.parent)
                if problem:
                    res.update(ok=False, detail=problem)
                    continue
                f = mf.parent / item["file"]
                if item["kind"] == "branch":
                    code, msg = git_rc(mirror, "bundle", "verify", str(f))
                    if code == 0:
                        code, msg = git_rc(mirror, "fetch", "--quiet", str(f),
                                           f"refs/heads/{item['branch']}:refs/saved/{slug(item['branch'])}")
                    res.update(ok=code == 0, detail="" if code == 0 else msg.strip()[-300:])
                    if code == 0:
                        fetched[item["id"]] = f"refs/saved/{slug(item['branch'])}"
                elif item["kind"] == "tickets":
                    try:
                        for line in f.read_text(encoding="utf-8").splitlines():
                            if line.strip():
                                json.loads(line)
                    except ValueError as exc:
                        res.update(ok=False, detail=f"not JSON lines: {exc}")
                else:
                    env = {"GIT_INDEX_FILE": str(tmp / f"index-{slug(res['id'])}")}
                    code, msg = git_rc(mirror, "read-tree", item["base"], env=env)
                    if code != 0:
                        res.update(ok=False, detail=f"base {item['base'][:12]} is not in this repository")
                    else:
                        code, msg = git_rc(mirror, "apply", "--cached", "--check", "--binary", str(f), env=env)
                        res.update(ok=code == 0, detail="" if code == 0 else msg.strip()[-300:])
                        if code == 0:
                            git(mirror, "apply", "--cached", "--binary", "--whitespace=nowarn", str(f), env=env)
                            res["submodules"] = submodule_changes(mirror, item["base"], env)
                        if git_rc(top, "cat-file", "-e", item["base"] + "^{commit}")[0] != 0:
                            res["needs"] = [i for i, ref in fetched.items()  # bundles that bring the missing base
                                            if git_rc(mirror, "merge-base", "--is-ancestor", item["base"], ref)[0] == 0]
    finally:
        rmtree(tmp)
    if len(manifests) == skipped:
        results.append({"id": info["name"], "ok": False,
                        "detail": "no manifest here belongs to this repository, so nothing was verified"})
    return {"schema": SCHEMA, "dir": str(out), "ok": all(r["ok"] for r in results), "results": results}


# ---- restore -----------------------------------------------------------------------------------------------------

def plain(value) -> str:
    """Text from a set, safe to print: control characters could drive the terminal."""
    return "".join(c if c.isprintable() else "?" for c in str(value))


def branch_clash(top: Path, name: str, planned: list[str] | None = None) -> str:
    """Why a branch can't be created under this name. Names that differ only in case clash too: on Windows and macOS
    git can create one over the other once refs are packed."""
    if name.startswith("-") or git_rc(top, "check-ref-format", f"refs/heads/{name}")[0] != 0:
        return f"{name} is not a valid branch name"
    taken = git(top, "for-each-ref", "--format=%(refname:lstrip=2)", "refs/heads").splitlines() + (planned or [])
    taken += [w["branch"] for w in worktrees(top) if w.get("branch")]  # also a branch with no commit yet
    if git_rc(top, "symbolic-ref", "-q", f"refs/heads/{name}")[0] == 0:  # for-each-ref leaves out a dangling one
        taken.append(name)
    low = name.casefold()
    for other in taken:
        t = other.casefold()
        if t == low:
            return f"branch {other} already exists; --prefix restores beside it"
        if t.startswith(low + "/") or low.startswith(t + "/"):
            return f"branch {other} leaves no room for {name}; --prefix restores beside it"
    return ""


def path_clash(top: Path, path: Path, out: Path, planned: list[str] | None = None) -> str:
    """Why a worktree can't be added at this path."""
    def norm(p) -> str:
        return os.path.normcase(str(Path(p).resolve()))
    if os.path.lexists(path) or norm(path) in [norm(p) for p in planned or []]:
        return f"{path.as_posix()} already exists; pick another --worktrees folder or --prefix"
    known = [line[9:] for line in git(top, "worktree", "list", "--porcelain").splitlines() if line.startswith("worktree ")]
    if norm(path) in [norm(k) for k in known]:
        return f"{path.as_posix()} is still registered as a worktree; pick another --worktrees folder or --prefix"
    nearest = next((p for p in path.parents if os.path.lexists(p)), None)
    if nearest and not nearest.is_dir():
        return f"{nearest.as_posix()} is not a folder; pick another --worktrees folder"
    above = [norm(p) for p in path.parents]
    for root in (*known, out):
        if norm(root) in above:
            return f"{path.as_posix()} is inside {Path(root).as_posix()}; pick a --worktrees folder outside it"
    return ""


def stamps(wt: Path) -> str:
    """Type, size and time of every changed or untracked file: git status alone can't show that one changed again."""
    out = []
    for name in sorted(set(sum(dirty_paths(wt), []))):
        try:
            s = os.lstat(wt / name)
            out.append(f"{name} {s.st_mode} {s.st_size} {s.st_mtime_ns}")
        except OSError:
            out.append(f"{name} gone")
    return "\n".join(out)


def protected(top: Path) -> dict[str, str]:
    """What restore must leave as it was, one entry per thing so that a change can be named. Ignored files are not here."""
    now = state(top)
    config = Path(git(top, "rev-parse", "--path-format=absolute", "--git-common-dir").strip()) / "config"
    out = {"the stash list": now["stash"], "the index": now["index"], "the git config": sha256(config)}
    out.update({f"files in {path}": status + stamps(Path(path)) for path, status in now["trees"].items()})
    out.update({f"HEAD of {w['path']}": f"{w.get('branch', '')} {w['head']}" for w in worktrees(top)})
    names = git(top, "for-each-ref", "--format=%(refname)", "refs/heads", "refs/tags").splitlines()
    # Resolved one by one: for-each-ref can list a packed ref that a ref differing only in case now hides.
    shas = git(top, "cat-file", "--batch-check=%(objectname)", data="\n".join([*names, ""]).encode()).splitlines()
    out.update(zip(names, shas))
    return out


def restore_plan(out: Path, repo: Path, wanted: list[str], prefix: str, parent: Path | None) -> dict:
    """Checks the set, then every name and path, and lists the git commands restore_apply runs. Writes nothing."""
    checked = verify(out, repo)
    info = repo_info(repo)
    top, out = info["top"], Path(checked["dir"])
    plan = {"schema": SCHEMA, "set": out.as_posix(), "repo": top.as_posix(), "applied": False, "ok": checked["ok"],
            "verify": checked["results"], "steps": [], "refused": []}
    if not checked["ok"]:
        return plan
    found = [(mf.parent, m.get("items", [])) for mf in manifest_files(out)
             if same_repo(m := json.loads(mf.read_text(encoding="utf-8")), info)]
    folder, rows = found[0]
    ids = [i["id"] for i in rows]
    if len(found) > 1 or len(set(ids)) < len(ids):
        raise GitError("this set holds an item of this repository twice, so it can't be restored as one")
    chosen = [i["id"] for i in rows if not wanted or i["id"] in wanted]
    needs = {r["item"]: r["needs"] for r in checked["results"] if "needs" in r}
    modules = {r["item"]: r["submodules"] for r in checked["results"] if r.get("submodules")}
    plan["refused"] = [{"id": w, "reason": f"no such item in this set; it holds {', '.join(ids)}"}
                       for w in sorted(set(wanted) - set(ids))]
    main_tree = next((w["path"] for w in worktrees(top) if w["main"]), top)
    parent = (parent or main_tree.parent / f"{main_tree.name}.worktrees").resolve()
    names: list[str] = []
    paths: list[str] = []
    order = {"branch": 0, "tickets": 2}  # branches first: a patch's base can be in a bundle
    for item in sorted((i for i in rows if i["id"] in chosen), key=lambda i: order.get(i["kind"], 1)):
        f = folder / item["file"]
        step = {"id": item["id"], "kind": item["kind"], "file": f.as_posix(), "sha256": item["sha256"], "commands": []}
        if item["kind"] == "tickets":
            recs = [json.loads(line) for line in f.read_text(encoding="utf-8").splitlines() if line.strip()]
            step["tickets"] = [{k: plain(r.get(k, "")) for k in ("id", "status", "title")} for r in recs
                               if isinstance(r, dict)]
            plan["steps"].append(step)
            continue
        if item["kind"] == "branch":
            step.update(branch=prefix + item["branch"], commit=item["tip"])
            problem = branch_clash(top, step["branch"], names)
            # Fetched without a destination, then created: "fetch src:dst" would fast-forward an existing branch.
            step["commands"] = [
                {"cwd": top.as_posix(), "args": ["fetch", "--quiet", "--no-tags", "--no-recurse-submodules",
                                                 "--no-write-fetch-head", "--no-auto-maintenance", f.as_posix(), f"refs/heads/{item['branch']}"]},
                {"cwd": top.as_posix(), "args": ["update-ref", "--no-deref", "-m", "save-work: restored",
                                                 f"refs/heads/{step['branch']}", item["tip"], "0" * len(item["tip"])]}]
        else:
            name = (prefix or "restore/") + f.name.removesuffix(".patch")
            path = parent / slug(name)
            step.update(branch=name, commit=item["base"], path=path.as_posix(),
                        left_out=[f"{plain(s.get('path'))} ({plain(s.get('reason'))})" for s in item.get("skipped") or []])
            problem = branch_clash(top, name, names) or path_clash(top, path, out, paths)
            if item["id"] in needs and not set(needs[item["id"]]) & set(chosen):
                problem = f"its base {item['base'][:12]} is not in this checkout" + (
                    f"; add --item {needs[item['id']][0]}" if needs[item["id"]] else "")
            if item["id"] in modules:
                problem = (f"it changes a submodule ({', '.join(modules[item['id']])}), which git apply skips in a worktree; "
                           f"restore the others with --item, and this one by hand from {f.name} with git apply --index")
            paths.append(step["path"])
            step["commands"] = [
                {"cwd": top.as_posix(), "args": ["worktree", "add", "--quiet", "--no-track", "-b", name, step["path"],
                                                 item["base"]]},
                {"cwd": step["path"], "args": ["apply", "--binary", "--whitespace=nowarn", f.as_posix()]}]
        names.append(step["branch"])
        if problem:
            plan["refused"].append({"id": item["id"], "reason": problem})
        else:
            plan["steps"].append(step)
    plan["ok"] = not plan["refused"]
    return plan


def worktree_problem(wt: Path, base: str, patch: Path, index: Path) -> str:
    """Compares a restored worktree with base plus patch, built in a temporary index."""
    env = {"GIT_INDEX_FILE": str(index)}
    git(wt, "read-tree", base, env=env)
    git(wt, "apply", "--cached", "--binary", "--whitespace=nowarn", str(patch), env=env)
    git_rc(wt, "update-index", "-q", "--refresh", env=env)
    differ = git(wt, "diff-files", "--name-only", "-z", env=env) + git(wt, "ls-files", "-z", "--others",
                                                                       "--exclude-standard", env=env)
    names = sorted({n for n in differ.split("\0") if n})
    return "the restored files differ from the saved ones: " + ", ".join(names[:10]) if names else ""


def restore_apply(plan: dict) -> dict:
    """Runs a clean plan. Stops at the first failed step and deletes nothing."""
    top, out = Path(plan["repo"]), Path(plan["set"])
    before = protected(top)
    failed = False
    with tempfile.TemporaryDirectory(prefix="save-work-") as t:
        for n, step in enumerate(s for s in plan["steps"] if s["commands"]):
            if failed:
                step["result"] = "not run"
                continue
            ran = 0
            started = False
            try:
                # Again, right before the write: another session or the folder sync may have been faster.
                problem = branch_clash(top, step["branch"]) or (
                    path_clash(top, Path(step["path"]), out) if "path" in step else "") or (
                    "" if sha256(Path(step["file"])) == step["sha256"] else "the saved file changed after it was checked")
                started = not problem
                for c in step["commands"] if started else []:
                    r = _run(c["cwd"], c["args"], timeout=600)
                    if r.returncode != 0:
                        raise GitError(f"git {c['args'][0]}: {r.stderr.decode('utf-8', 'replace').strip()}")
                    ran += 1
                if started and "path" in step:
                    problem = worktree_problem(Path(step["path"]), step["commit"], Path(step["file"]), Path(t) / f"index-{n}")
                elif started and git(top, "rev-parse", f"refs/heads/{step['branch']}").strip() != step["commit"]:
                    problem = "the new branch is not at the saved commit"
            except (GitError, subprocess.SubprocessError, OSError) as exc:
                problem = str(exc)
            failed = bool(problem)
            step.update(result="FAILED" if failed else "done", detail=problem, created=[], unsure=[])
            if failed and started and "path" in step:
                # Only a "worktree add" that succeeded proves both are ours; a failed one can still leave its branch.
                there = step["created"] if ran else step["unsure"]
                if git_rc(top, "rev-parse", "-q", "--verify", f"refs/heads/{step['branch']}")[0] == 0:
                    there.append(f"branch {step['branch']}")
                if os.path.lexists(step["path"]):
                    there.append(f"worktree {step['path']}" if ran else f"path {step['path']}")
            elif ran == len(step["commands"]):
                step["created"] = [f"branch {step['branch']}"] + ([f"worktree {step['path']}"] if "path" in step else [])
    plan.update(applied=True, changed=[], not_compared="")
    try:
        after = protected(top)
        plan["changed"] = [k for k in before if after.get(k) != before[k]]
    except (GitError, subprocess.SubprocessError, OSError) as exc:  # the report of what was created still has to print
        plan["not_compared"] = str(exc)
    plan["ok"] = not (failed or plan["changed"] or plan["not_compared"])
    return plan


# ---- CLI ---------------------------------------------------------------------------------------------------------

def render_scan(r: dict) -> str:
    repo = r["repo"]
    lines = [f"{repo['name']}  origin={repo['origin'] or 'none'}  default={repo['default'] or 'none'}  "
             f"HEAD={repo['head_branch'] or 'detached'} {repo['head_sha'][:12]}"]
    for i in r["items"]:
        extra = {"branch": lambda: f"{i['commits']} commits, tip {i['tip'][:12]}",
                 "uncommitted": lambda: f"{i['changed']} changed, {i['untracked']} untracked, base {i['base'][:12]}",
                 "stash": lambda: f"{i['subject']}, base {i['base'][:12]}",
                 "tickets": lambda: f"{i['lines']} tracker lines differ from origin",
                 "detached": lambda: f"{i['commits']} commits, tip {i['tip'][:12]}"}[i["kind"]]()
        lines.append(f"  {i['id']:<40} {i['status']:<22} {extra}")
    if not r["items"]:
        lines.append("  nothing unfinished")
    lines += [f"  note: {n}" for n in r["notes"]]
    return "\n".join(lines)


def render_restore(r: dict) -> str:
    def shown(c: dict) -> str:
        return "git " + " ".join(f'"{a}"' if re.search(r"\s", a) else a for a in ["-C", c["cwd"], *c["args"]])
    lines = [f"restore  {Path(r['set']).name} -> {r['repo']}"]
    for x in r["verify"]:
        word = "skip" if x.get("skipped") else "ok" if x["ok"] else "FAIL"
        lines.append(f"{word:<8} {plain(x['id'])}  {plain(x['detail'])}".rstrip())
    for s in r["steps"]:
        if s["kind"] == "tickets":
            lines.append(f"{plain(s['id']):<16} tracker lines, not imported: {len(s['tickets'])}")
            lines += [f"    {t['id']}  {t['status']}  {t['title']}".rstrip() for t in s["tickets"]]
            lines.append("    agent-flow import " + (f'"{s["file"]}"' if re.search(r"\s", s["file"]) else s["file"]))
            continue
        what = f"new worktree {s['path']} on new branch {s['branch']}, base" if "path" in s else f"new branch {s['branch']} at"
        lines.append(f"{plain(s['id']):<16} {what} {s['commit'][:12]}")
        lines += [f"    {shown(c)}" for c in s["commands"]]
        lines += [f"    left out when saved: {x}" for x in s.get("left_out", [])]
        if "result" in s:
            lines.append(f"    {s['result']}  {plain(s.get('detail', ''))}".rstrip())
        if s.get("result") == "FAILED" and s["created"]:
            lines.append(f"    created and kept: {', '.join(s['created'])}")
        if s.get("unsure"):
            lines.append(f"    exists now, from this run or another session: {', '.join(s['unsure'])}; check before removing")
    lines += [f"refused  {plain(x['id'])}  {plain(x['reason'])}" for x in r["refused"]]
    if r["applied"] and r["not_compared"]:
        lines.append(f"existing work unchanged: not checked ({r['not_compared']})")
    elif r["applied"]:
        lines.append(f"existing work unchanged: {not r['changed']}" + (
            f" (changed here or by another session: {', '.join(r['changed'])})" if r["changed"] else ""))
    elif r["ok"]:
        lines.append("dry run: nothing changed. Add --apply to run these steps.")
    else:
        lines.append("nothing changed: " + ("fix the refused items first" if r["refused"] else "the set did not pass verify"))
    return "\n".join(plain(line) for line in lines)


def main(argv=None) -> int:
    for s in (sys.stdout, sys.stderr):
        reconfigure = getattr(s, "reconfigure", None)
        if reconfigure:
            reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="Save unfinished git work as verified bundles and patches, and restore it.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("scan")
    a.add_argument("--repo", default=".")
    a.add_argument("--fetch", action="store_true")
    a.add_argument("--json", action="store_true")
    b = sub.add_parser("pack")
    b.add_argument("--repo", default=".")
    b.add_argument("--out", required=True)
    b.add_argument("--item", action="append", default=[])
    b.add_argument("--exclude", action="append", default=[])
    b.add_argument("--max-mb", type=float, default=25)
    b.add_argument("--json", action="store_true")
    c = sub.add_parser("verify")
    c.add_argument("dir")
    c.add_argument("--repo", default=".")
    c.add_argument("--json", action="store_true")
    d = sub.add_parser("restore")
    d.add_argument("dir")
    d.add_argument("--repo", default=".")
    d.add_argument("--item", action="append", default=[])
    d.add_argument("--prefix", default="")
    d.add_argument("--worktrees")
    d.add_argument("--apply", action="store_true")
    d.add_argument("--json", action="store_true")
    e = sub.add_parser("push-check")
    e.add_argument("--repo", default=".")
    e.add_argument("--json", action="store_true")
    g = sub.add_parser("snapshot")
    g.add_argument("--repo", default=".")
    g.add_argument("--exclude", action="append", default=[])
    g.add_argument("--reviewed", action="append", default=[])
    g.add_argument("--message", default="wip: uncommitted work")
    g.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    try:
        if args.cmd == "push-check":
            r = push_check(Path(args.repo))
            if args.json:
                print(json.dumps(r, indent=1))
            else:
                for h in r["hits"]:
                    lines = f" line {', '.join(map(str, h['lines']))}" if h["lines"] else ""
                    which = f" (object {h['object']})" if h["object"] else ""
                    print(f"{h['where']}: {plain(h['path'])}{lines}{which}: {h['what']}")
                print(f"checked {r['objects']} objects of the history and {r['files']} open files: {len(r['hits'])} to look at")
            return 1 if r["hits"] else 0
        if args.cmd == "snapshot":
            r = snapshot(Path(args.repo), args.exclude, args.reviewed, args.message)
            if args.json:
                print(json.dumps(r, indent=1))
            else:
                for s in r["left_out"]:
                    print(f"left out {plain(s['path'])}: {s['reason']}")
                for s in r["refused"]:
                    print(f"refused  {plain(s)}")
                for s in r["files"]:
                    print(f"copied   {plain(s)}")
                print(f"{len(r['files'])} files in commit {r['commit']}" if r["commit"] else "no snapshot was made")
            return 0 if r["commit"] else 1
        if args.cmd == "scan":
            r = scan(Path(args.repo), args.fetch)
            print(json.dumps(r, indent=1) if args.json else render_scan(r))
            return 0 if r["items"] else 1
        if args.cmd == "pack":
            m = pack(Path(args.repo), Path(args.out), args.item, args.exclude, args.max_mb)
            if args.json:
                print(json.dumps(m, indent=1))
            else:
                for i in m["items"]:
                    print(f"packed   {i['id']:<40} {i['file']}  {i['bytes']} bytes")
                    for s in i.get("skipped", []):
                        print(f"  left out {s['path']}: {s['reason']}")
                for i in m["refused"]:
                    print(f"refused  {i['id']:<40} {i['reason']}")
                print(f"source unchanged: {m['source_unchanged']}")
            return 0 if m["items"] and not m["refused"] else 1
        if args.cmd == "restore":
            r = restore_plan(Path(args.dir), Path(args.repo), args.item, args.prefix,
                             Path(args.worktrees) if args.worktrees else None)
            if args.apply and r["ok"]:
                r = restore_apply(r)
            print(json.dumps(r, indent=1) if args.json else render_restore(r))
            return 0 if r["ok"] else 1
        r = verify(Path(args.dir), Path(args.repo))
        if args.json:
            print(json.dumps(r, indent=1))
        else:
            for x in r["results"]:
                print(f"{'skip' if x.get('skipped') else 'ok  ' if x['ok'] else 'FAIL'}  {x['id']}  {x['detail']}")
        return 0 if r["ok"] else 1
    except (GitError, subprocess.SubprocessError, OSError) as exc:
        print(f"save_work: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
