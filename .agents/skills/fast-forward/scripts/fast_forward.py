#!/usr/bin/env python3
"""Fast-forward local default branches to origin, deterministically and without editing .git/config.

Commands:
  inventory [--repo DIR]... [--fetch] [--gh] [--timeout 60] [--json]
      Read-only facts per repository: the default branch (origin/HEAD, else main, else master) and its origin
      SHA, the local default branch and where it is checked out, HEAD, ahead/behind, upstream, an operation in
      progress, tracked changes split into real and line-ending-only edits, untracked or ignored files the incoming
      commits would overwrite (each compared with the incoming blob, path-aware), a stale-build hint and a
      digest of the git configuration files. --fetch runs "git fetch --prune origin" first (in parallel,
      no prompts, per-repo timeout); that is the only write. --gh asks gh whether the current branch's
      exact head was merged as a PR (squash merges).
  plan [--repo DIR]... [--fetch] [--gh] [--out FILE] [--json]
      Rule-based actions per repository, each with its reason:
        noop        level with origin already
        ff          git merge --ff-only <origin sha> in the checkout that holds the default branch
        ff-ref      git update-ref on the default branch when no worktree holds it (expected old SHA)
        archive-ff  untracked files identical to the incoming ones: back them up, verify, remove, then ff
        switch      the current branch is merged and the tree is clean: switch to the (advanced) default
        needs-human anything else (diverged, local commits, overlap, different untracked file, occupied
                    default branch, operation in progress, fetch timeout or auth), never executed
  apply --plan FILE [--backup-dir DIR] [--receipt FILE]
      Runs only ff, ff-ref, archive-ff and switch rows. Before each repository it re-reads the evidence
      (HEAD, default and origin SHAs, holder, tracked changes, collision hashes) and refuses a stale row.
      It checks the config digest after every action and stops all further writes when it drifts. Prints a
      receipt (old and new SHAs, archived files, undo commands). Never fetches, stashes, resets, rebases,
      force-pushes, deletes branches or runs "git config".

Exit codes: 0 nothing left for a human, 1 a needs-human, refused or failed row, 2 usage error.
Stdlib only; git is always called with an argument list, never through a shell.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

SCHEMA = "fast-forward-plan"
SCHEMA_VERSION = 1
EXECUTABLE = ("ff", "ff-ref", "archive-ff", "switch")
GIT_CFG = ["-c", "core.quotepath=off", "-c", "color.ui=never", "-c", "core.fsmonitor=false"]
OPERATIONS = (("MERGE_HEAD", "merge"), ("rebase-merge", "rebase"), ("rebase-apply", "rebase"),
              ("CHERRY_PICK_HEAD", "cherry-pick"), ("REVERT_HEAD", "revert"), ("BISECT_LOG", "bisect"))
# Names a broken shell redirect tends to leave behind ("2>&1", "-o", "nul", "=1.2"): reported, never removed.
JUNK = re.compile(r"(^-|^=|^(nul|con|prn|aux)(\..*)?$|&1$|^\d$)", re.IGNORECASE)


class UsageError(Exception):
    pass


class GitError(Exception):
    pass


def git_env(read_only: bool = True) -> dict:
    env = dict(os.environ)
    env.update({"GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never", "GIT_ASKPASS": "",
                "SSH_ASKPASS": "", "LC_ALL": "C"})
    env.setdefault("GIT_SSH_COMMAND", "ssh -o BatchMode=yes")
    if read_only:
        env["GIT_OPTIONAL_LOCKS"] = "0"
    return env


def _kill_tree(proc: subprocess.Popen) -> None:
    """Stop git and the helpers it started (credential managers, ssh), not only the direct child."""
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True, check=False)
        else:
            os.killpg(proc.pid, signal.SIGKILL)
    except OSError:
        pass
    try:
        proc.kill()
    except OSError:
        pass


def run(cmd: list[str], cwd: str | Path, timeout: float = 60, read_only: bool = True) -> subprocess.CompletedProcess:
    proc = subprocess.Popen(cmd, cwd=str(cwd), env=git_env(read_only), stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
                            start_new_session=os.name != "nt")
    try:
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        _kill_tree(proc)
        proc.communicate()
        raise TimeoutError(f"{' '.join(cmd[:3])} timed out after {timeout:.0f}s")
    return subprocess.CompletedProcess(cmd, proc.returncode, out.decode("utf-8", "replace"),
                                       err.decode("utf-8", "replace"))


def git(repo: str | Path, *args: str, timeout: float = 60, check: bool = True, read_only: bool = True) -> str:
    cp = run(["git", *GIT_CFG, *args], repo, timeout, read_only)
    if check and cp.returncode != 0:
        raise GitError(f"git {' '.join(args[:3])}: {cp.stderr.strip()[:300]}")
    return cp.stdout


def git_ok(repo, *args, timeout: float = 60) -> bool:
    return run(["git", *GIT_CFG, *args], repo, timeout).returncode == 0


def rev(repo, ref: str) -> str | None:
    cp = run(["git", *GIT_CFG, "rev-parse", "--verify", "--quiet", ref + "^{commit}"], repo)
    return cp.stdout.strip() or None if cp.returncode == 0 else None


def norm(path: str | Path) -> str:
    return os.path.normcase(os.path.normpath(str(Path(path).resolve())))


# ---------------------------------------------------------------- configuration digest

def config_files(repo: str | Path) -> list[Path]:
    common = Path(repo, git(repo, "rev-parse", "--git-common-dir").strip()).resolve()
    files = [common / "config"]
    files += sorted((common / "worktrees").glob("*/config.worktree"))
    if (common / "config.worktree").exists():
        files.append(common / "config.worktree")
    return files


def config_digest(repo: str | Path) -> str:
    h = hashlib.sha256()
    for f in config_files(repo):
        h.update(f.name.encode() + b"\0" + str(f.parent.name).encode() + b"\0")
        h.update(f.read_bytes() if f.exists() else b"<missing>")
        h.update(b"\0")
    return h.hexdigest()


# ---------------------------------------------------------------- inventory

def parse_status(raw: str) -> tuple[list[dict], list[str]]:
    """git status --porcelain=v1 -z --untracked-files=all -> (tracked changes, untracked paths)."""
    tracked, untracked = [], []
    parts = raw.split("\0")
    i = 0
    while i < len(parts):
        entry = parts[i]
        i += 1
        if len(entry) < 4:
            continue
        xy, path = entry[:2], entry[3:]
        if xy == "??":
            untracked.append(path)
            continue
        if xy == "!!":
            continue
        item = {"path": path, "xy": xy, "staged": xy[0] not in " ?", "unmerged": "U" in xy or xy in ("AA", "DD")}
        if xy[0] in "RC":
            item["from"] = parts[i] if i < len(parts) else ""
            i += 1
        tracked.append(item)
    return tracked, untracked


def real_edits(repo) -> set[str]:
    """Paths whose diff against HEAD is more than line endings (--name-only ignores --ignore-cr-at-eol)."""
    out = set()
    for line in git(repo, "diff", "--ignore-cr-at-eol", "--numstat", "--no-renames", "HEAD").splitlines():
        added, deleted, path = line.split("\t", 2)
        if (added, deleted) != ("0", "0"):
            out.add(path)
    return out


def worktrees(repo) -> list[dict]:
    out, cur = [], {}
    for line in git(repo, "worktree", "list", "--porcelain").splitlines() + [""]:
        if not line:
            if cur:
                out.append(cur)
            cur = {}
        elif line.startswith("worktree "):
            cur["path"] = line[9:]
        elif line.startswith("HEAD "):
            cur["head"] = line[5:]
        elif line.startswith("branch "):
            cur["branch"] = line[7:]
        elif line in ("bare", "detached", "locked", "prunable") or line.startswith(("locked ", "prunable ")):
            cur[line.split(" ")[0]] = True
    return out


def default_branch(repo) -> str | None:
    cp = run(["git", *GIT_CFG, "symbolic-ref", "--quiet", "refs/remotes/origin/HEAD"], repo)
    if cp.returncode == 0 and cp.stdout.strip().startswith("refs/remotes/origin/"):
        return cp.stdout.strip()[len("refs/remotes/origin/"):]
    for name in ("main", "master"):
        if rev(repo, f"refs/remotes/origin/{name}"):
            return name
    return None


def origin_slug(repo) -> str | None:
    cp = run(["git", *GIT_CFG, "remote", "get-url", "origin"], repo)
    m = re.search(r"[/:]([^/:]+)/([^/]+?)(\.git)?/?$", cp.stdout.strip()) if cp.returncode == 0 else None
    return f"{m.group(1)}/{m.group(2)}" if m else None


def gh_command() -> list[str]:
    raw = os.environ.get("FAST_FORWARD_GH", "gh")
    return json.loads(raw) if raw.startswith("[") else [raw]


def merged_pr_at_head(repo, branch: str, head_sha: str, timeout: float) -> dict | None:
    slug = origin_slug(repo)
    if not slug:
        return None
    try:
        cp = run([*gh_command(), "pr", "list", "--repo", slug, "--state", "merged", "--head", branch,
                  "--json", "number,headRefOid,url"], repo, timeout)
    except (OSError, TimeoutError):
        return None
    if cp.returncode != 0:
        return None
    for pr in json.loads(cp.stdout or "[]"):
        if pr.get("headRefOid") == head_sha:  # a PR merged earlier does not cover later commits
            return {"number": pr.get("number"), "url": pr.get("url")}
    return None


def build_hint(top: Path, origin_time: int | None) -> str | None:
    pkg = top / "package.json"
    dist = top / "dist"
    try:
        scripts = json.loads(pkg.read_text(encoding="utf-8")).get("scripts", {}) if pkg.exists() else {}
    except (ValueError, OSError):
        return None
    if "build" in scripts and dist.is_dir() and origin_time and dist.stat().st_mtime < origin_time:
        return "dist/ is older than the default branch tip: run the project's build before calling it deployed"
    return None


def inventory_repo(path: str | Path, timeout: float = 60, use_gh: bool = False,
                   fetched: dict | None = None) -> dict:
    rec: dict = {"input": str(path)}
    try:
        top = Path(git(path, "rev-parse", "--show-toplevel", timeout=timeout).strip()).resolve()
        rec["path"] = str(top)
        rec["git_dir"] = str(Path(top, git(top, "rev-parse", "--git-dir").strip()).resolve())
        rec["config_digest"] = config_digest(top)
        if fetched:
            rec["fetch"] = fetched
        d = default_branch(top)
        rec["default"] = d
        sym = run(["git", *GIT_CFG, "symbolic-ref", "--quiet", "HEAD"], top)
        rec["head_branch"] = sym.stdout.strip()[len("refs/heads/"):] if sym.returncode == 0 else None
        rec["head_sha"] = rev(top, "HEAD")
        up = run(["git", *GIT_CFG, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}"], top)
        rec["upstream"] = up.stdout.strip() if up.returncode == 0 else None
        rec["operation"] = next((name for marker, name in OPERATIONS if Path(rec["git_dir"], marker).exists()), None)
        tracked, untracked = parse_status(git(top, "status", "--porcelain=v1", "-z", "--untracked-files=all"))
        real = real_edits(top) if rec["head_sha"] else set()
        for item in tracked:
            item["eol_only"] = (not item["staged"] and not item["unmerged"] and item["xy"] == " M"
                                and item["path"] not in real)
        rec["tracked"] = tracked
        rec["untracked"] = untracked
        rec["junk_suspects"] = [u for u in untracked if JUNK.search(Path(u).name)]
        rec["worktrees"] = worktrees(top)
        if not d:
            return rec
        rec["origin_sha"] = rev(top, f"refs/remotes/origin/{d}")
        rec["local_default_sha"] = rev(top, f"refs/heads/{d}")
        rec["holder"] = next((w["path"] for w in rec["worktrees"] if w.get("branch") == f"refs/heads/{d}"), None)
        if rec["origin_sha"] and rec["local_default_sha"]:
            a, b = git(top, "rev-list", "--left-right", "--count",
                       f"{rec['local_default_sha']}...{rec['origin_sha']}").split()
            rec["ahead"], rec["behind"] = int(a), int(b)
        if rec["origin_sha"] and rec["head_sha"]:
            incoming = set(filter(None, git(top, "diff", "--name-only", "-z", "--no-renames",
                                            rec["head_sha"], rec["origin_sha"]).split("\0")))
            rec["incoming_paths"] = len(incoming)
            rec["overlap"] = sorted(t["path"] for t in tracked if t["path"] in incoming or t.get("from") in incoming)
            # Untracked and ignored files alike: a fast-forward overwrites ignored files without asking.
            indexed = set(filter(None, git(top, "ls-files", "-z").split("\0")))
            rec["collisions"] = [collision(top, p, rec["origin_sha"]) for p in sorted(incoming)
                                 if p not in indexed and (top / p).is_file()]
            rec["head_merged"] = bool(rec["head_branch"] and rec["head_branch"] != d
                                      and git_ok(top, "merge-base", "--is-ancestor", rec["head_sha"], rec["origin_sha"]))
            if use_gh and rec["head_branch"] and rec["head_branch"] != d and not rec["head_merged"]:
                rec["merged_pr"] = merged_pr_at_head(top, rec["head_branch"], rec["head_sha"], timeout)
            t = git(top, "log", "-1", "--format=%ct", rec["origin_sha"]).strip()
            rec["build_hint"] = build_hint(top, int(t) if t.isdigit() else None)
    except (GitError, TimeoutError, OSError) as exc:
        rec["error"] = str(exc)
    return rec


def collision(top: Path, rel: str, origin_sha: str) -> dict:
    local = git(top, "hash-object", f"--path={rel}", "--", str(top / rel)).strip()
    blob = run(["git", *GIT_CFG, "rev-parse", "--verify", "--quiet", f"{origin_sha}:{rel}"], top).stdout.strip()
    raw = hashlib.sha256((top / rel).read_bytes()).hexdigest()
    return {"path": rel, "local_blob": local, "incoming_blob": blob or None, "sha256": raw, "same": bool(blob) and local == blob}


def fetch_all(paths: list[str], timeout: float) -> dict[str, dict]:
    def one(p: str) -> tuple[str, dict]:
        try:
            before = rev(p, "refs/remotes/origin/HEAD")
            cp = run(["git", *GIT_CFG, "fetch", "--prune", "origin"], p, timeout, read_only=False)
            if cp.returncode != 0:
                return p, {"ok": False, "error": cp.stderr.strip()[:300] or "fetch failed"}
            return p, {"ok": True, "origin_head_before": before}
        except (TimeoutError, OSError) as exc:
            return p, {"ok": False, "error": f"{exc} (auth prompt or network; check credentials by hand)"}
    with ThreadPoolExecutor(max_workers=min(8, max(1, len(paths)))) as pool:
        return dict(pool.map(one, paths))


# ---------------------------------------------------------------- plan (pure)

def plan_repo(rec: dict) -> list[dict]:
    def human(reason: str) -> list[dict]:
        return [{"action": "needs-human", "reason": reason}]
    if rec.get("error"):
        return human(f"inventory failed: {rec['error']}")
    if rec.get("fetch") and not rec["fetch"].get("ok"):
        return human(f"fetch failed: {rec['fetch'].get('error')}")
    d = rec.get("default")
    if not d or not rec.get("origin_sha"):
        return human("no origin default branch found (origin/HEAD, main or master)")
    if rec.get("operation"):
        return human(f"a {rec['operation']} is in progress here")
    if any(t["unmerged"] for t in rec["tracked"]):
        return human("unmerged paths")
    rows: list[dict] = []
    if not rec.get("local_default_sha"):
        rows.append({"action": "noop", "reason": f"no local {d} branch; creating one is not this skill's job"})
        return rows
    ahead, behind = rec.get("ahead", 0), rec.get("behind", 0)
    if ahead and behind:
        return human(f"{d} diverged from origin ({ahead} ahead, {behind} behind): needs a reviewed preservation plan")
    if ahead:
        return human(f"{d} has {ahead} local commit(s) not on origin: land them through a PR (land mode), don't push")
    here = rec.get("holder") and norm(rec["holder"]) == norm(rec["path"])
    real = [t["path"] for t in rec["tracked"] if not t["eol_only"]]
    differ = [c["path"] for c in rec.get("collisions", []) if not c["same"]]
    same = [c["path"] for c in rec.get("collisions", []) if c["same"]]
    on_branch = rec.get("head_branch") and rec["head_branch"] != d
    switchable = on_branch and not rec.get("holder") and (rec.get("head_merged") or rec.get("merged_pr")) \
        and not rec["tracked"]
    if behind:
        if rec.get("holder") and not here:
            return human(f"{d} is checked out in another worktree ({rec['holder']}): fast-forward it there, "
                         "after its owner says it is safe")
        if here:
            if rec["overlap"]:
                return human("local changes overlap incoming commits: " + ", ".join(rec["overlap"][:10]))
            if differ:
                return human("untracked files differ from incoming ones: " + ", ".join(differ[:10]))
            if same:
                rows.append({"action": "archive-ff", "reason": f"fast-forward {behind}; {len(same)} untracked "
                             "file(s) are byte-identical (git-normalized) to incoming ones", "paths": same})
            else:
                rows.append({"action": "ff", "reason": f"fast-forward {behind} commit(s)"
                             + (f"; {len(real)} unrelated local edit(s) stay" if real else "")})
        else:
            rows.append({"action": "ff-ref", "reason": f"{d} is not checked out anywhere: move it {behind} commit(s)"})
    if switchable:
        if differ:
            rows.append({"action": "needs-human", "reason": "untracked files differ from incoming ones: "
                         + ", ".join(differ[:10])})
        else:
            how = "its head is in origin" if rec.get("head_merged") else f"PR #{rec['merged_pr']['number']} merged at this head"
            rows.append({"action": "switch", "reason": f"{rec['head_branch']} is merged ({how}) and clean",
                         "paths": same})
    elif on_branch and not rows:
        rows.append({"action": "noop", "reason": f"on {rec['head_branch']} (not merged or not clean); "
                     f"{d} is level with origin"})
    if not rows:
        rows.append({"action": "noop", "reason": f"{d} is level with origin"})
    return rows


EVIDENCE = ("path", "head_branch", "head_sha", "local_default_sha", "origin_sha", "holder", "config_digest")


def evidence(rec: dict) -> dict:
    ev = {k: rec.get(k) for k in EVIDENCE}
    ev["tracked"] = sorted(f"{t['xy']} {t['path']}" for t in rec.get("tracked", []))
    ev["collisions"] = sorted(f"{c['path']} {c['sha256']}" for c in rec.get("collisions", []))
    return ev


def build_plan(recs: list[dict]) -> dict:
    repos = []
    for rec in recs:
        rows = plan_repo(rec)
        repos.append({"repo": rec.get("path") or rec["input"], "default": rec.get("default"), "rows": rows,
                      "evidence": evidence(rec), "notes": [n for n in (rec.get("build_hint"),) if n]
                      + ([f"junk-looking untracked names (left alone): {', '.join(rec['junk_suspects'][:5])}"]
                         if rec.get("junk_suspects") else [])
                      + ([f"{sum(t['eol_only'] for t in rec['tracked'])} line-ending-only change(s)"]
                         if any(t.get("eol_only") for t in rec.get("tracked", [])) else [])})
    return {"schema": SCHEMA, "schema_version": SCHEMA_VERSION, "created": int(time.time()), "repos": repos}


# ---------------------------------------------------------------- apply

def inside(child: Path, parent: Path) -> bool:
    try:
        child.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def apply_plan(plan: dict, backup_dir: str | None) -> dict:
    if plan.get("schema") != SCHEMA or plan.get("schema_version") != SCHEMA_VERSION:
        raise UsageError("not a fast-forward plan (schema mismatch)")
    if not backup_dir and any(r["action"] in ("archive-ff", "switch") and r.get("paths")
                              for e in plan["repos"] for r in e["rows"]):
        raise UsageError("archive rows need --backup-dir (a folder outside the repository); nothing ran")
    receipt = {"schema": "fast-forward-receipt", "plan_created": plan.get("created"), "repos": []}
    halted: str | None = None
    for entry in plan["repos"]:
        out = {"repo": entry["repo"], "outcomes": [], "archived": [], "undo": []}
        receipt["repos"].append(out)
        todo = [r for r in entry["rows"] if r["action"] in EXECUTABLE]
        if not todo:
            out["outcomes"] = [{"action": r["action"], "result": "skipped", "reason": r["reason"]} for r in entry["rows"]]
            continue
        if halted:
            out["outcomes"].append({"result": "refused", "reason": halted})
            continue
        now = inventory_repo(entry["repo"])
        if evidence(now) != entry["evidence"]:
            changed = [k for k in entry["evidence"] if evidence(now).get(k) != entry["evidence"][k]]
            out["outcomes"].append({"result": "refused", "reason": "state changed since planning: " + ", ".join(changed)})
            continue
        top, d, origin = Path(now["path"]), now["default"], now["origin_sha"]
        out["before"] = {"head": now["head_sha"], d: now["local_default_sha"], "origin": origin}
        digest = now["config_digest"]
        for row in todo:
            try:
                result = execute(row, now, top, d, origin, backup_dir, out)
            except (GitError, TimeoutError, OSError, UsageError) as exc:
                result = {"result": "failed", "reason": str(exc)}
            result["action"] = row["action"]
            out["outcomes"].append(result)
            after = config_digest(top)
            if after != digest:
                halted = f"git configuration changed during {row['action']} in {top}; all further writes stopped"
                out["outcomes"].append({"result": "config-drift", "reason": halted, "before": digest, "after": after})
                break
            if result["result"] != "ok":
                break
        out["after"] = {"head": rev(top, "HEAD"), d: rev(top, f"refs/heads/{d}")}
        out["config_digest"] = config_digest(top)
    return receipt


def execute(row: dict, now: dict, top: Path, d: str, origin: str, backup_dir: str | None, out: dict) -> dict:
    old = now["local_default_sha"]
    if row["action"] in ("ff", "archive-ff", "ff-ref") and not git_ok(top, "merge-base", "--is-ancestor", old, origin):
        return {"result": "refused", "reason": f"{d} is not an ancestor of origin/{d}"}
    if row["action"] in ("archive-ff", "switch") and row.get("paths"):
        archive(top, row["paths"], backup_dir, out)
    if row["action"] in ("ff", "archive-ff"):
        git(top, "merge", "--ff-only", "--no-stat", "--no-overwrite-ignore", origin, read_only=False)
        if rev(top, "HEAD") != origin:
            return {"result": "failed", "reason": "HEAD is not at the origin SHA after the merge"}
        out["undo"].append(f"git -C \"{top}\" merge --ff-only is undone with: git -C \"{top}\" reset --keep {old}")
    elif row["action"] == "ff-ref":
        git(top, "update-ref", "-m", "fast-forward: ff-ref", f"refs/heads/{d}", origin, old, read_only=False)
        out["undo"].append(f"git -C \"{top}\" update-ref refs/heads/{d} {old} {origin}")
    elif row["action"] == "switch":
        cur = rev(top, f"refs/heads/{d}")
        if cur and cur != origin and git_ok(top, "merge-base", "--is-ancestor", cur, origin):
            git(top, "update-ref", "-m", "fast-forward: switch", f"refs/heads/{d}", origin, cur, read_only=False)
            out["undo"].append(f"git -C \"{top}\" update-ref refs/heads/{d} {cur} {origin}")
        git(top, "switch", "--no-guess", "--no-overwrite-ignore", d, read_only=False)
        out["undo"].append(f"git -C \"{top}\" switch {now['head_branch']}")
    return {"result": "ok", "head": rev(top, "HEAD")}


def archive(top: Path, paths: list[str], backup_dir: str | None, out: dict) -> None:
    if not backup_dir:
        raise UsageError("archive rows need --backup-dir (a folder outside the repository)")
    root = Path(backup_dir)
    if inside(root, top):
        raise UsageError("--backup-dir must be outside the repository")
    dest_root = root / f"{top.name}-{time.strftime('%Y%m%d-%H%M%S')}"
    for rel in paths:
        src, dst = top / rel, dest_root / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        if hashlib.sha256(src.read_bytes()).digest() != hashlib.sha256(dst.read_bytes()).digest():
            raise OSError(f"backup copy of {rel} does not match; nothing removed")
    for rel in paths:
        (top / rel).unlink()
        out["archived"].append({"path": rel, "backup": str(dest_root / rel)})
    out["undo"].append(f"restore archived copies from {dest_root}")


# ---------------------------------------------------------------- CLI

def collect(args) -> list[dict]:
    paths = args.repo or ["."]
    fetched = fetch_all(paths, args.timeout) if args.fetch else {}
    return [inventory_repo(p, args.timeout, args.gh, fetched.get(p)) for p in paths]


def render(plan: dict) -> str:
    lines = ["| Repo | Action | Why |", "|---|---|---|"]
    for e in plan["repos"]:
        for r in e["rows"]:
            lines.append(f"| {Path(e['repo']).name} | {r['action']} | {r['reason']} |")
        for n in e["notes"]:
            lines.append(f"| {Path(e['repo']).name} | note | {n} |")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="fast_forward.py", description=(__doc__ or "").splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("inventory", "plan"):
        p = sub.add_parser(name)
        p.add_argument("--repo", action="append")
        p.add_argument("--fetch", action="store_true")
        p.add_argument("--gh", action="store_true")
        p.add_argument("--timeout", type=float, default=60)
        p.add_argument("--json", action="store_true")
        if name == "plan":
            p.add_argument("--out")
    p = sub.add_parser("apply")
    p.add_argument("--plan", required=True)
    p.add_argument("--backup-dir")
    p.add_argument("--receipt")
    try:
        args = ap.parse_args(argv)
    except SystemExit as exc:
        return 2 if exc.code else 0
    try:
        if args.cmd == "inventory":
            print(json.dumps(collect(args), indent=2))
            return 0
        if args.cmd == "plan":
            plan = build_plan(collect(args))
            text = json.dumps(plan, indent=2)
            if args.out:
                Path(args.out).write_text(text, encoding="utf-8")
            print(text if args.json else render(plan))
            return 1 if any(r["action"] == "needs-human" for e in plan["repos"] for r in e["rows"]) else 0
        plan = json.loads(Path(args.plan).read_text(encoding="utf-8"))
        receipt = apply_plan(plan, args.backup_dir)
        text = json.dumps(receipt, indent=2)
        if args.receipt:
            Path(args.receipt).write_text(text, encoding="utf-8")
        print(text)
        bad = [o for r in receipt["repos"] for o in r["outcomes"] if o["result"] not in ("ok", "skipped")]
        human = [r for e in plan["repos"] for r in e["rows"] if r["action"] == "needs-human"]
        return 1 if bad or human else 0
    except UsageError as exc:
        print(f"usage: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
