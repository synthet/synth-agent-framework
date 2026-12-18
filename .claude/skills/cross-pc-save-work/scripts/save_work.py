#!/usr/bin/env python3
"""Save unfinished git work as verified bundles and patches. Never changes the source checkout.

    python save_work.py scan   --repo <checkout> [--fetch] [--json]
    python save_work.py pack   --repo <checkout> --out <dir> [--item ID]... [--exclude PATH]... [--max-mb 25] [--json]
    python save_work.py verify <dir> --repo <checkout> [--json]

scan   lists what exists only in this checkout: local branches with commits on no remote, uncommitted changes
       (tracked and untracked, ignored files left out) in the main checkout and each linked worktree, stashes,
       and tracker lines in .agent-flow/tickets.jsonl that differ from origin. --fetch runs git fetch first.
pack   copies the chosen items into <dir>/<repo folder>/: one git bundle per branch (prerequisites recorded),
       one binary patch per worktree and per stash, changed tracker lines, manifest.json, and <dir>/SHA256SUMS.
       Secret-looking and oversized files are left out and listed. The checkout's status, index, refs and
       stash list are compared before and after; git only adds loose objects while building a patch.
verify checks SHA256SUMS, then applies every item in a temporary mirror clone of --repo: bundles with
       git bundle verify and a fetch, patches with git apply --check on their base commit.

Exit codes: 0 ok, 1 something to report (scan found nothing, pack skipped or refused an item, verify failed),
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


class GitError(RuntimeError):
    pass


def _run(cwd, args, env=None, data=None, timeout=TIMEOUT) -> subprocess.CompletedProcess:
    base = dict(os.environ, GIT_OPTIONAL_LOCKS="0", GIT_TERMINAL_PROMPT="0", LC_ALL="C")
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
    specs = ["."] + [f":(exclude,literal){p}" for p in keep_out]
    git(wt, "add", "-A", "--", *specs, env=env)
    names = [n for n in git(wt, "diff", "--cached", "--name-only", "-z", "HEAD", env=env).split("\0") if n]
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


def restore_hint(item: dict, file: str) -> str:
    if item["kind"] == "branch":
        b = item["branch"]
        return f"git fetch {file} refs/heads/{b}:refs/heads/{b}"
    if item["kind"] == "tickets":
        return f"agent-flow import {file}"
    return f"git switch -c restore/{slug(item['id'].replace(':', '-'))} {item['base']} && git apply --3way --binary {file}"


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
            rec.update(file=f.name, bytes=f.stat().st_size, sha256=sha256(f), restore=restore_hint(item, f.name))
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


def verify(out: Path, repo: Path) -> dict:
    out = out.resolve()
    results = [{"id": "SHA256SUMS", "ok": not (e := check_sums(out)), "detail": "; ".join(e)}]
    manifests = sorted(out.glob("*/manifest.json")) or sorted(out.glob("manifest.json"))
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
            theirs = m.get("repo", {})
            if (theirs.get("origin") or theirs.get("name")) != (info["origin"] or info["name"]):
                skipped += 1
                results.append({"id": mf.parent.name, "ok": True, "skipped": True,
                                 "detail": "another repository; verify it with its own --repo"})
                continue
            items = sorted(m.get("items", []), key=lambda i: i["kind"] != "branch")
            for item in items:
                f = mf.parent / item["file"]
                res = {"id": f"{mf.parent.name}/{item['id']}", "ok": True, "detail": ""}
                if item["kind"] == "branch":
                    code, msg = git_rc(mirror, "bundle", "verify", str(f))
                    if code == 0:
                        code, msg = git_rc(mirror, "fetch", "--quiet", str(f),
                                           f"refs/heads/{item['branch']}:refs/saved/{slug(item['branch'])}")
                    res.update(ok=code == 0, detail="" if code == 0 else msg.strip()[-300:])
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
                results.append(res)
    finally:
        rmtree(tmp)
    if len(manifests) == skipped:
        results.append({"id": info["name"], "ok": False,
                        "detail": "no manifest here belongs to this repository, so nothing was verified"})
    return {"schema": SCHEMA, "dir": str(out), "ok": all(r["ok"] for r in results), "results": results}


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


def main(argv=None) -> int:
    for s in (sys.stdout, sys.stderr):
        reconfigure = getattr(s, "reconfigure", None)
        if reconfigure:
            reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="Save unfinished git work as verified bundles and patches.")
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
    args = ap.parse_args(argv)
    try:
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
