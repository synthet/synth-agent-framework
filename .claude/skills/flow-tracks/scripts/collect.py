#!/usr/bin/env python3
"""Collect recent work in a project (for /flow-tracks) and print it as tracks of implementation.

By default it covers the repository you are in, from any subfolder or worktree. In a folder that isn't a
repository it covers the repositories directly under it. `--all`, `--root` and `--repo` choose others.

Read-only. It runs `git` queries, `gh` reads and `agent-flow list`, and prints a digest (or `--json`) to
stdout. It never fetches, and it uses no `agent-flow` command that changes a tracker (`ready` expires
leases, so it isn't used). Worktrees, clones and renamed remotes of one repository are reported once.
Sessions come from Claude Code and Codex: only titles, dates, branches, folders and linked PRs are
read, never the conversation. Scripted sessions are only counted. Chats exported to the checkout's root folder are listed by file name.
Sessions of the user's other PCs come from the synced share that session-store fills (private/session-logs): their ids, and
the work logs they wrote at a wrap-up. The share is --share, CROSS_PC_SHARE, or "root" in ~/.config/cross-pc-mail.json.
build_tracks.py joins all of it. No list is cut before that; the digest shortens what it prints and says so.
Commits and PRs count only when they are the user's own, so a fork doesn't report its upstream's work;
`--everyone` lifts that. A source that can't be read is listed under "unread", so a gap is never mistaken
for "nothing happened".

Standard library only.

Examples
  python3 collect.py                          # the current project or workspace folder
  python3 collect.py --all                    # plus every registered agent-flow project
  python3 collect.py --root ~/src --days 14   # every repository directly under ~/src
  python3 collect.py --everyone               # teammates' commits and PRs too
  python3 collect.py --all --track crop       # everything about the tracks that match "crop"
"""
from __future__ import annotations

import argparse
import json
import mmap
import os
import re
import shutil
import subprocess
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterator, Sequence

sys.dont_write_bytecode = True  # don't leave caches in an installed plugin
sys.path.insert(0, str(Path(__file__).resolve().parent))
import build_tracks  # noqa: E402

UTC = timezone.utc
IN_FLIGHT = build_tracks.IN_FLIGHT
MAX_ROWS = 15
PR_LIMIT = 100
MOST_PRS = 1600
SEARCH_LIMIT = 1000  # the most that GitHub's search returns
SHARE_CONFIG = Path("~/.config/cross-pc-mail.json")
SESSION_LOGS = Path("private") / "session-logs"
SNAPSHOT = ".agent-flow/tickets.jsonl"


def run(args: list[str], cwd: Path | None = None, timeout: int = 60) -> tuple[str | None, str]:
    """Return (stdout, "") on success, or (None, reason)."""
    exe = shutil.which(args[0])
    if not exe:
        return None, f"{args[0]} not installed"
    try:
        done = subprocess.run(
            [exe, *args[1:]], cwd=cwd, capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=timeout, stdin=subprocess.DEVNULL,
        )
    except subprocess.TimeoutExpired:
        return None, f"{args[0]} timed out after {timeout}s"
    except OSError as exc:
        return None, f"{args[0]}: {exc}"
    if done.returncode:
        lines = (done.stderr or done.stdout or "").strip().splitlines()
        return None, (lines[-1] if lines else f"{args[0]} exit {done.returncode}")[:200]
    return done.stdout, ""


def run_json(args: list[str], cwd: Path | None = None):
    out, err = run(args, cwd)
    if out is None:
        return None, err
    try:
        return json.loads(out), ""
    except ValueError:
        return None, f"{args[0]} did not return JSON"


def when(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def normalize_remote(url: str) -> str:
    """host/owner/name in lower case, without scheme, user or .git, so clones compare equal."""
    url = re.sub(r"^[a-z+]+://", "", url.strip(), flags=re.I)
    url = re.sub(r"^[^@/]+@", "", url)
    url = re.sub(r"^([^/:]+):(?!\d+/)", r"\1/", url)
    return re.sub(r"(\.git)?/*$", "", url).lower()


# ------------------------------------------------------------------ which repositories

def registry() -> tuple[list[Path], str]:
    data, err = run_json(["agent-flow", "workspaces", "list", "--json"])
    if data is None:
        return [], err
    return [Path(w["root"]) for w in data.get("workspaces", []) if w.get("available")], ""


def identify(path: Path) -> dict | None:
    """Resolve a path to its main checkout and the key its worktrees and clones share."""
    out, _ = run(["git", "rev-parse", "--path-format=absolute", "--show-toplevel", "--git-common-dir"], path)
    if not out or len(out.splitlines()) < 2:
        return None
    top, common = (Path(line) for line in out.splitlines()[:2])
    main = common.parent if common.name == ".git" else top
    remote, _ = run(["git", "config", "--get", "remote.origin.url"], main)
    key = normalize_remote(remote) if remote and remote.strip() else str(common).lower()
    return {"key": key, "path": main, "top": top, "has_remote": bool(remote and remote.strip())}


def canonical(key: str) -> str:
    """Follow a GitHub rename: an old remote URL still works for git, but names a different key."""
    if not key.startswith("github.com/"):
        return key
    slug = key.removeprefix("github.com/")
    data, _ = run_json(["gh", "repo", "view", slug, "--json", "nameWithOwner"])
    if data is None:  # another quota than the one above, and it follows renames too
        data, _ = run_json(["gh", "api", f"repos/{slug}", "--jq", "{nameWithOwner: .full_name}"])
    return f"github.com/{data['nameWithOwner']}".lower() if data else key


def discover(repos: list[Path], roots: list[Path], use_registry: bool, follow_renames: bool) -> tuple[list[dict], list[dict]]:
    unread: list[dict] = []
    paths = list(repos)
    if use_registry:
        found, err = registry()
        paths += found
        if err:
            unread.append({"source": "agent-flow project registry", "reason": err})
    for root in roots:
        if root.is_dir():
            paths += sorted(p for p in root.iterdir() if (p / ".git").exists())
        else:
            unread.append({"source": str(root), "reason": "no such folder"})
    with ThreadPoolExecutor(8) as pool:
        found_repos = list(pool.map(identify, paths))
        keys = sorted({r["key"] for r in found_repos if r})
        renamed = dict(zip(keys, pool.map(canonical, keys))) if follow_renames else {}
    merged: dict[str, dict] = {}
    for path, repo in zip(paths, found_repos):
        if repo is None:
            if path in repos:
                unread.append({"source": str(path), "reason": "not a git repository"})
            continue
        old_key = repo["key"]
        repo["key"] = renamed.get(old_key, old_key)
        kept = merged.setdefault(repo["key"], {**repo, "keys": set(), "clones": [], "named": []})
        kept["keys"] |= {old_key, repo["key"]}
        if repo["path"] not in kept["clones"]:
            kept["clones"].append(repo["path"])
        if path in repos and repo["top"] not in kept["named"]:
            kept["named"].append(repo["top"])
    return list(merged.values()), unread


# ------------------------------------------------------------------ Claude Code sessions and exported chats

def records(data: mmap.mmap, pattern: bytes, last: bool = False) -> Iterator[dict]:
    """Each JSON line that contains the pattern, once, from the start or from the end. Cut-off lines are skipped."""
    pos = len(data) if last else 0
    while True:
        pos = data.rfind(pattern, 0, pos) if last else data.find(pattern, pos)
        if pos < 0:
            return
        start, end = data.rfind(b"\n", 0, pos) + 1, data.find(b"\n", pos)
        end = len(data) if end < 0 else end
        try:
            record = json.loads(data[start:end])
        except (ValueError, RecursionError):
            record = None
        if isinstance(record, dict):
            yield record
        pos = start if last else end


def text(value: object, limit: int = 120) -> str:
    """One printable line, or "" when the value isn't text."""
    return " ".join(value.split())[:limit].encode("utf-8", "replace").decode() if isinstance(value, str) else ""


def read_session(path: Path) -> dict | None:
    """Title, linked PRs, and for each folder the session worked in, its last date and branch there."""
    with path.open("rb") as handle, mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ) as data:
        # The name the user gave with /rename says more than the generated one, which can date from the first prompt.
        title = next((name for kind, field in (("custom-title", "customTitle"), ("ai-title", "aiTitle"))
                      for r in records(data, f'"type":"{kind}"'.encode(), last=True)
                      if r.get("type") == kind and (name := text(r.get(field)))), "")
        folders = []
        for raw in {m[0] for m in re.finditer(rb'"cwd":"(?:[^"\\\n]|\\.)*"', data)}:
            for r in records(data, raw, last=True):
                at = r.get("timestamp")
                # The same key can sit deeper in a record, as a command's argument; only the record's own counts.
                if isinstance(at, str) and when(at) and r.get("cwd") == json.loads(b"{" + raw + b"}")["cwd"]:
                    folders.append({"path": r["cwd"], "branch": text(r.get("gitBranch")), "at": at,
                                    "scripted": str(r.get("entrypoint", "")).startswith("sdk")})
                    break
        prs = {(r["prRepository"].lower(), r["prNumber"]) for r in records(data, b'"type":"pr-link"')
               if r.get("type") == "pr-link" and isinstance(r.get("prRepository"), str)
               and isinstance(r.get("prNumber"), int)}
    if not folders:
        return None
    folders.sort(key=lambda f: when(f["at"]) or datetime.min.replace(tzinfo=UTC), reverse=True)
    return {"id": path.stem, "title": title, "scripted": folders[0]["scripted"], "folders": folders, "prs": prs}


def read_claude_sessions(since: datetime) -> tuple[list[dict], list[dict]]:
    """Sessions active in the period, newest first, each with only the folders it worked in during the period."""
    root = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude") / "projects"
    if not root.is_dir():
        return [], [{"source": "Claude Code sessions", "reason": f"no folder {root}"}]

    def load(path: Path) -> dict | None | Exception:
        try:
            stat = path.stat()
            return read_session(path) if stat.st_size and stat.st_mtime >= since.timestamp() else None
        except Exception as exc:  # the format is Claude Code's own and can change; one odd file must not stop the recap
            return exc

    with ThreadPoolExecutor(8) as pool:
        loaded = list(pool.map(load, root.glob("*/*.jsonl")))
    failed = sum(isinstance(x, Exception) for x in loaded)
    found = []
    for s in (x for x in loaded if isinstance(x, dict)):
        s["folders"] = [f for f in s["folders"] if (when(f["at"]) or since) >= since]
        if s["folders"]:
            found.append(s)
    unread = [{"source": "Claude Code sessions", "reason": f"{failed} files could not be read"}] if failed else []
    return sorted(found, key=lambda s: s["folders"][0]["at"], reverse=True), unread


def read_codex_sessions(since: datetime) -> tuple[list[dict], list[dict]]:
    """Read Codex's title index and rollout metadata. Never read conversation turns."""
    root = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    index = root / "session_index.jsonl"
    if not root.is_dir():
        return [], []
    if not index.is_file():
        return [], [{"source": "Codex sessions", "reason": "no local session title index"}]
    try:
        titles = {}
        with index.open(encoding="utf-8-sig", errors="replace") as handle:
            for line in handle:
                try:
                    entry = json.loads(line)
                    if isinstance(entry, dict) and isinstance(entry.get("id"), str):
                        titles[entry["id"]] = text(entry.get("thread_name"))
                except (ValueError, RecursionError):
                    continue
    except OSError as exc:
        return [], [{"source": "Codex sessions", "reason": str(exc)}]

    found, unread = [], 0
    for path in (root / "sessions").glob("*/*/*/rollout-*.jsonl"):
        try:
            modified = datetime.fromtimestamp(path.stat().st_mtime, UTC)
            if modified < since:
                continue
            with path.open(encoding="utf-8-sig", errors="replace") as handle:
                line = handle.readline()
            if not line:
                continue  # a new rollout can still be empty
            head = json.loads(line)
            if not isinstance(head, dict) or head.get("type") != "session_meta":
                continue
            meta = head.get("payload")
            if not isinstance(meta, dict):
                continue
            session_id, cwd = meta.get("id"), meta.get("cwd")
            if not isinstance(session_id, str) or not isinstance(cwd, str) or not Path(cwd).is_absolute():
                continue
            git = meta.get("git")
            branch = text(git.get("branch")) if isinstance(git, dict) else ""
            source = meta.get("source")
            scripted = source == "exec" or (isinstance(source, dict) and "subagent" in source)
            found.append({
                "id": session_id, "title": titles.get(session_id, ""), "scripted": scripted,
                "folders": [{"path": cwd, "branch": branch, "at": modified.isoformat()}],
                "prs": set(), "harness": "codex",
            })
        except (OSError, ValueError, RecursionError):
            unread += 1
    errors = [{"source": "Codex sessions", "reason": f"{unread} metadata files could not be read"}] if unread else []
    return found, errors


def read_sessions(since: datetime) -> tuple[list[dict], list[dict]]:
    claude, claude_errors = read_claude_sessions(since)
    codex, codex_errors = read_codex_sessions(since)
    return claude + codex, claude_errors + codex_errors


def inside(path: str, folder: Path) -> bool:
    child, parent = os.path.normcase(os.path.normpath(path)), os.path.normcase(os.path.normpath(folder))
    return child == parent or child.startswith(parent.rstrip(os.sep) + os.sep)


def without_worktree(path: str) -> str:
    """The checkout a <repository>.worktrees/<name> folder belongs to, which still tells once the worktree is gone."""
    return re.sub(r"\.worktrees[\\/].*", "", path, flags=re.S)


def repo_sessions(repo: dict, folders: list[Path], sessions: list[dict]) -> tuple[list[dict], dict]:
    """Sessions that worked in one of the repository's folders, or that linked one of its PRs from elsewhere,
    and how many were left out because they were scripted or have no title."""
    rows, left_out = [], {"scripted": 0, "untitled": 0}
    for s in sessions:
        prs = sorted(number for name, number in s["prs"] if f"github.com/{name}" in repo["keys"])
        here = next((f for f in s["folders"] if any(
            inside(p, folder) for folder in folders for p in (f["path"], without_worktree(f["path"])))), None)
        if not here and not prs:
            continue
        if s["scripted"] or not s["title"]:
            left_out["scripted" if s["scripted"] else "untitled"] += 1
            continue
        latest = here or s["folders"][0]
        row = {"id": s["id"], "title": s["title"], "last_active": latest["at"], "prs": prs,
               "harness": s.get("harness", "claude-code")}
        rows.append({**row, "branch": here["branch"]} if here else {**row, "from": text(latest["path"], 300)})
    return sorted(rows, key=lambda r: r["last_active"], reverse=True), left_out


def lost_folders(sessions: list[dict]) -> list[dict]:
    """Sessions whose folder is gone and no longer tells which repository it was."""
    lost: dict[str, set[str]] = {}
    for s in (s for s in sessions if s["title"] and not s["scripted"]):
        for path in (f["path"] for f in s["folders"] if not os.path.isdir(f["path"])):
            home = Path(without_worktree(path))
            if not any((p / ".git").exists() for p in (home, *home.parents)):
                gone = next((p for p in (home, *home.parents) if p.parent.is_dir()), home)
                lost.setdefault(text(str(gone), 300), set()).add(s["id"])
    if not lost:
        return []
    names = sorted(lost)
    more = f" and {len(names) - 3} more" if len(names) > 3 else ""
    return [{"source": "session folders", "reason": f"{len(set().union(*lost.values()))} sessions worked in folders "
             f"that no longer exist, so their repository is unknown: {', '.join(names[:3])}{more}"}]


EXPORT_NAME = re.compile(r"(\d{4}-\d\d-\d\d-\d{6})-.+\.(txt|md)")


NATIVE_EXPORT = re.compile(r"# (Antigravity|Codex) conversation\s*\n")
EXPORT_HARNESS = re.compile(r"^- Harness:\s*`?([\w-]+)", re.M)


def export_harness(head: str, suffix: str) -> str | None:
    """Which tool wrote an exported chat, from its first lines; None when it isn't one."""
    if suffix == "txt":
        return "claude" if "Claude Code v" in head else None
    head = head.lstrip()
    if head.startswith("# Chat export"):
        found = EXPORT_HARNESS.search(head)
        if found:
            return found[1].lower()
        return "antigravity" if "**Tool Call: `" in head else "cursor"  # older exports had no Harness line
    native = NATIVE_EXPORT.match(head)
    return native[1].lower() if native else None


def exported_chats(folders: list[Path], since: datetime) -> list[dict]:
    """Chats saved by /export (.txt), the export-chat skill or Antigravity (.md) in a checkout's root folder."""
    rows = []
    for path in (p for folder in folders if folder.is_dir() for p in folder.iterdir()):
        name = EXPORT_NAME.fullmatch(path.name)
        if not name or not path.is_file():
            continue
        try:
            at = datetime.strptime(name[1], "%Y-%m-%d-%H%M%S").astimezone()
            with path.open(encoding="utf-8-sig", errors="replace") as handle:
                head = handle.read(4000)
        except (ValueError, OSError):
            continue
        harness = export_harness(head, name[2])
        if at >= since and harness:
            rows.append({"file": str(path), "exported": at.isoformat(timespec="minutes"), "harness": harness})
    return sorted(rows, key=lambda r: r["exported"], reverse=True)


# ------------------------------------------------------------------ the user's other PCs

LOG_FOLDER = re.compile(r"(\d{4}-\d\d-\d\d-\d{4})-(.+)")


def find_share(given: Path | None) -> Path | None:
    """The synced share, set the way session-store and cross-pc-sync set it. None when there is none."""
    if given or os.environ.get("CROSS_PC_SHARE"):
        return Path(given or os.environ["CROSS_PC_SHARE"]).expanduser()
    try:
        root = json.loads(SHARE_CONFIG.expanduser().read_text(encoding="utf-8-sig")).get("root")
    except (OSError, ValueError, AttributeError):
        return None
    return Path(root).expanduser() if isinstance(root, str) and root else None


def read_log(path: Path) -> dict:
    """The sections of one work log: goal and files as text, open work and questions as lists."""
    sections: dict[str, list[str]] = {}
    current: list[str] = []
    for line in path.read_text(encoding="utf-8-sig", errors="replace").splitlines():
        if line.startswith("## "):
            current = sections.setdefault(line[3:].strip().lower(), [])
        else:
            current.append(line)

    def items(name: str) -> list[str]:
        """List entries with their continuation lines; plain paragraphs when there is no list."""
        rows: list[str] = []
        for line in sections.get(name, []):
            if re.match(r"(?:[-*]|\d+[.)])\s+", line) or (line.strip() and (not rows or rows[-1] == "")):
                rows.append(re.sub(r"^(?:[-*]|\d+[.)])\s+", "", line))
            elif line.strip() and not re.match(r"\s+[-*]\s", line):
                rows[-1] += " " + line
            elif not line.strip() and rows and rows[-1]:
                rows.append("")
        rows = [text(r, 400) for r in rows if r.strip()]
        return [r for r in rows if not re.match(r"(?:none|nothing)\b[^,;:]{0,40}$", r, re.I)]

    return {"goal": text(" ".join(sections.get("goal", [])), 1000), "files": text(" ".join(sections.get("files and branches", [])), 4000),
            "open": items("open"), "waiting": items("waiting on the user"), "file": str(path)}


def read_share(share: Path, since: datetime) -> tuple[list[dict], list[dict]]:
    """Sessions of every PC that were saved to the share in the period, with the newest work log of each."""
    store = share / SESSION_LOGS
    if not store.is_dir():
        return [], [{"source": "sessions of other PCs", "reason": f"no folder {store}"}]
    found: dict[str, dict] = {}
    failed = 0

    def add(id_: object, name: object, folder: object, host: str, at: datetime) -> dict | None:
        if not isinstance(id_, str) or at < since:
            return None
        row = found.setdefault(id_, {"id": id_, "title": "", "folder": "", "host": host, "at": "", "log": None})
        row |= {"title": text(name) or row["title"], "folder": folder if isinstance(folder, str) else row["folder"]}
        row["at"] = max(row["at"], at.isoformat(), key=lambda a: when(a) or since)
        return row

    for path in sorted((store / "session-ids").glob("*.jsonl")):
        try:
            lines = path.read_text(encoding="utf-8-sig", errors="replace").splitlines()
        except OSError:
            failed += 1
            continue
        for line in lines:
            try:
                r = json.loads(line)
                at = re.sub(r"([+-]\d\d)(\d\d)$", r"\1:\2", r["at"])
                add(r.get("session_id"), r.get("name"), r.get("cwd"), path.stem, when(at) or since)
            except (ValueError, KeyError, TypeError, AttributeError):
                failed += 1
    for folder in sorted((store / "wrapups").glob("*/")):
        named = LOG_FOLDER.fullmatch(folder.name)
        if not named:
            continue
        try:
            at = datetime.strptime(named[1], "%Y-%m-%d-%H%M").astimezone()
            listed = {s["session_id"]: s for s in json.loads((folder / "wrapup.json").read_text(encoding="utf-8-sig"))["sessions"]}
        except (OSError, ValueError, KeyError, TypeError):
            failed += 1
            continue
        for id_, s in listed.items():
            row = add(id_, s.get("name"), s.get("cwd"), named[2], at)
            log = next(iter(folder.glob(f"*-{glob_safe(id_[:8])}.md")), None)
            if row and log:
                try:
                    row["log"] = {**read_log(log), "written": at.isoformat(), "host": named[2]}
                except OSError:
                    failed += 1
    unread = [{"source": "sessions of other PCs", "reason": f"{failed} entries could not be read"}] if failed else []
    return list(found.values()), unread


def glob_safe(value: str) -> str:
    return re.sub(r"[^\w-]", "?", value)


def track_sessions(results: list[dict], keys: dict[str, set[str]], sessions: list[dict], shared: list[dict],
                   everywhere: bool) -> tuple[list[dict], Counter]:
    """Sessions of this PC and of the others in the form build_tracks takes, limited to the repositories read."""
    left_out: Counter = Counter()
    by_key = {key: r["name"] for r in results for key in keys[r["path"]]}
    trunks = {(r["name"], r["work"]["base"]) for r in results}
    owned = {(t.get("owner") or "").lower() for r in results for t in r["work"]["tickets"].values() if t.get("touched")}
    names: dict[str, str] = {}
    for r in results:
        for folder in (r["name"], *(Path(c).name for c in r.get("clones", [r["path"]]))):
            names[folder.lower()] = r["name"]

    def repo_here(folder: str) -> str | None:
        return next((r["name"] for r in results if any(
            inside(p, Path(f)) for f in r["folders"] for p in (folder, without_worktree(folder)))), None)

    def repo_elsewhere(folder: str) -> str | None:
        """Another PC keeps its checkouts under another root, so only the folder names can match."""
        parts = re.split(r"[\\/]", without_worktree(folder).lower())
        return next((names[p] for p in reversed(parts) if p in names), None)

    rows = []
    saved = {s["id"]: s for s in shared}
    for s in sessions:
        where = {(name, f["branch"]) for f in s["folders"] if (name := repo_here(f["path"]))}
        prs = {(by_key[key], number) for slug, number in s["prs"] if (key := f"github.com/{slug}") in by_key}
        harness = s.get("harness", "claude-code")
        owner = f"{harness.split('-')[0]}:{s['id'][:8]}".lower() in owned
        log = (saved.pop(s["id"], None) or {}).get("log")
        if not (where or prs or owner):
            if not everywhere:
                continue  # another project's session; the recap is about this one
            if s["scripted"] or not s["title"]:
                left_out["scripted or untitled outside these repositories"] += 1
                continue
        elif s["scripted"]:
            left_out["scripted"] += 1
            continue
        rows.append({"id": s["id"], "title": s["title"] or "untitled session", "untitled": not s["title"], "harness": harness, "at": s["folders"][0]["at"],
                     "host": None, "prs": prs, "branches": where - trunks, "repositories": sorted({n for n, _ in where}),
                     "folder": text(s["folders"][0]["path"], 300), "log": log})
    for s in saved.values():
        repo = repo_elsewhere(s["folder"])
        owner = f"claude:{s['id'][:8]}".lower() in owned
        if repo or owner or everywhere:
            rows.append({**s, "title": s["title"] or "untitled session", "harness": "claude-code", "prs": set(), "branches": set(),
                         "repositories": [repo] if repo else [], "folder": text(s["folder"], 300)})
    return rows, left_out


# ------------------------------------------------------------------ one repository

def ticket_row(t: dict, now: datetime) -> dict:
    row = {k: t.get(k) for k in ("id", "title", "status", "priority", "owner", "parent", "updated_at", "pr_url")}
    row["title"] = (row["title"] or "")[:160]
    row["criteria"] = f"{t.get('ac_verified') or 0}/{t.get('ac_total') or 0}"
    lease = when(t.get("lease_until"))
    if t.get("status") in ("claimed", "in_progress"):
        row["lease_expired"] = lease is None or lease < now
    if t.get("status") == "blocked":
        for field in ("blocked_reason", "unblock_condition"):
            text = " ".join((t.get(field) or "not given").split())
            row[field] = text if len(text) <= 240 else text[:240] + "..."
    if "needs-human" in (t.get("labels") or []):
        row["needs_human"] = True
    return {k: v for k, v in row.items() if v is not None}


def ticket_age(t: dict) -> tuple[int, str]:
    return t.get("version") or 0, t.get("updated_at") or ""


def merged_pr(ticket: dict, merged: Sequence[dict]) -> int | None:
    """The merged PR whose branch names this ticket; its tracker status is then out of date."""
    found = re.compile(rf"(?<![a-z0-9]){re.escape(ticket['id'])}(?![a-z0-9])", re.I)
    return next((pr["number"] for pr in merged if found.search(pr["headRefName"])), None)


def summarize_tickets(tickets: list[dict], since: datetime, now: datetime, merged: Sequence[dict] = ()) -> dict:
    def recent(t: dict, field: str = "updated_at") -> bool:
        at = when(t.get(field))
        return at is not None and at >= since

    def newest(rows: list[dict], field: str = "updated_at") -> list[dict]:
        return sorted(rows, key=lambda t: t.get(field) or "", reverse=True)

    children: dict[str, list[dict]] = {}
    for t in tickets:
        if t.get("parent"):
            children.setdefault(t["parent"], []).append(t)

    def worked_on(t: dict) -> bool:
        """Claimed, reviewed, blocked or finished in the period. Editing a waiting ticket isn't work on it."""
        return recent(t, "closed_at") if t["status"] == "done" else t["status"] in IN_FLIGHT and recent(t)

    epics = []
    for epic in (t for t in tickets if t.get("type") == "epic"):
        kids = [k for k in children.get(epic["id"], []) if k["status"] != "cancelled"]
        if epic["status"] == "cancelled" or not (any(map(worked_on, kids)) or epic["status"] == "done" and worked_on(epic)):
            continue
        counts: dict[str, int] = {}
        for k in kids:
            counts[k["status"]] = counts.get(k["status"], 0) + 1
        epics.append({
            "id": epic["id"], "title": epic["title"][:160], "status": epic["status"],
            "done": counts.get("done", 0), "total": len(kids), "by_status": counts,
            "last_activity": max([epic.get("updated_at") or ""] + [k.get("updated_at") or "" for k in kids]),
        })

    work = [t for t in tickets if t.get("type") != "epic"]
    open_work = newest([t for t in work if t["status"] in IN_FLIGHT])
    flight = [t for t in open_work if recent(t)]
    landed = newest([t for t in work if t["status"] == "done" and recent(t, "closed_at")], "closed_at")
    unclosed = [(t, n) for t in newest(work) if t["status"] not in build_tracks.CLOSED and (n := merged_pr(t, merged))]
    return {
        "epics": sorted(epics, key=lambda e: e["last_activity"], reverse=True),
        "in_flight_count": len(flight),
        "in_flight": [{**ticket_row(t, now), **({"merged_pr": n} if (n := merged_pr(t, merged)) else {})}
                      for t in flight],
        "stale_in_flight": [f"{t['id']} ({t['status']}" + (f", PR #{n} merged)" if (n := merged_pr(t, merged)) else ")")
                            for t in open_work if not recent(t)],
        "done_count": len(landed),
        "done": [{"id": t["id"], "title": t["title"][:120], "parent": t.get("parent"), "closed_at": t["closed_at"]}
                 for t in landed],
        "merged_not_closed": [{"id": t["id"], "status": t["status"], "pr": n, "title": t["title"][:120]} for t, n in unclosed],
        "ready_count": sum(t["status"] == "ready" for t in work) - sum(t["status"] == "ready" for t, _ in unclosed),
        "needs_user": [{"id": t["id"], "status": t["status"], "title": t["title"][:120], "updated_at": t.get("updated_at")}
                       for t in newest(work) if t["status"] not in build_tracks.CLOSED and build_tracks.needs_user(t)],
        "planned_epics": [{"id": e["id"], "title": e["title"][:120], "tickets": len(children.get(e["id"], []))}
                          for e in tickets if e.get("type") == "epic" and e["status"] not in build_tracks.CLOSED
                          and recent(e, "created_at") and e["id"] not in {x["id"] for x in epics}],
        "created_count": sum(recent(t, "created_at") for t in work),
    }


def checks(rollup: list[dict] | None) -> str:
    states = {(c.get("conclusion") or c.get("state") or c.get("status") or "").upper() for c in rollup or []}
    if not states:
        return "none"
    if states & {"FAILURE", "ERROR", "TIMED_OUT", "CANCELLED", "ACTION_REQUIRED", "STARTUP_FAILURE"}:
        return "failing"
    return "passing" if states <= {"SUCCESS", "NEUTRAL", "SKIPPED"} else "pending"


def pull_requests(repo: dict, since: datetime, login: str | None) -> tuple[dict | None, str]:
    """Open and recently merged PRs. Filtered here, because gh's search doesn't follow a renamed repository."""
    slug = repo["key"].removeprefix("github.com/")
    fields = "number,title,url,author,createdAt,headRefName,body"

    def read(state: str, more: str) -> tuple[list[dict] | None, str, bool]:
        """Newest first, in larger bites until one reaches back past the start of the period."""
        limit = PR_LIMIT
        while True:
            rows, err = run_json(["gh", "pr", "list", "-R", slug, "--limit", str(limit), "--state", state, "--json", fields + more])
            if rows is None:
                return None, err, False
            cut = len(rows) >= limit and (when(rows[-1]["createdAt"]) or since) >= since
            if not cut or limit >= MOST_PRS:
                return rows, "", cut
            limit *= 4

    opened, err, partial = read("open", ",baseRefName,isDraft,updatedAt,mergeable,reviewDecision,statusCheckRollup")
    if opened is None:
        return None, err
    merged, err, cut = read("merged", ",mergedAt")
    if merged is None:
        return None, err
    partial = partial or cut

    def own(pr: dict) -> bool:
        author = (pr.pop("author", None) or {}).get("login", "")
        return login is None or author.lower() == login.lower()

    opened = [pr for pr in opened if own(pr)]
    all_merged = merged
    merged = [pr for pr in merged if own(pr) and (when(pr.get("mergedAt")) or since) >= since]
    for pr in opened:
        pr["checks"] = checks(pr.pop("statusCheckRollup", None))
        pr["stale"] = (when(pr.get("updatedAt")) or since) < since
    merged.sort(key=lambda pr: pr["mergedAt"], reverse=True)
    return {"open": opened, "merged_count": len(merged), "merged": merged, "partial": partial,
            "all_merged": all_merged}, ""


def checkout(top: Path) -> tuple[dict | None, str]:
    """The branch and uncommitted files of the checkout the user is in or named."""
    out, err = run(["git", "--no-optional-locks", "status", "--porcelain=v2", "--branch"], top)
    if out is None:
        return None, err
    lines = out.splitlines()
    head = {k: v for k, _, v in (line[2:].partition(" ") for line in lines if line.startswith("# "))}
    branch = head.get("branch.head", "")
    state = {"path": str(top), "branch": "detached HEAD" if branch == "(detached)" else branch,
             "uncommitted": sum(not line.startswith("# ") for line in lines)}
    if "branch.ab" in head:
        ahead, behind = head["branch.ab"].split()
        state |= {"upstream": head["branch.upstream"], "ahead": int(ahead), "behind": -int(behind)}
    return state, ""


def unsaved(top: Path) -> dict:
    """Uncommitted files of a checkout without the tracker's own export, and when the newest of them was edited."""
    out, _ = run(["git", "--no-optional-locks", "status", "--porcelain=v2"], top)
    names = []
    for line in (out or "").splitlines():
        fields = {"1": 8, "2": 9, "u": 10, "?": 1}.get(line[:1])
        if fields and not (name := line.split(" ", fields)[-1].split("\t")[0].strip('"')).startswith(".agent-flow/"):
            names.append(name)
    edited = []
    for name in names:
        try:
            edited.append((top / name).stat().st_mtime)
        except (OSError, ValueError):
            continue  # deleted, or a name git printed in its quoted form
    return {"uncommitted": len(names), "edited": datetime.fromtimestamp(max(edited), UTC).isoformat() if edited else ""}


def default_branch(clone: Path) -> str | None:
    """The ref finished work ends up on: origin's default branch as of the last fetch, or the local one without a remote."""
    out, _ = run(["git", "for-each-ref", "--format=%(refname)%09%(symref)", "refs/remotes/origin/HEAD", "refs/remotes/origin/main",
                  "refs/remotes/origin/master", "refs/heads/main", "refs/heads/master"], clone)
    refs = dict(line.partition("\t")[::2] for line in (out or "").splitlines())
    names = [refs.get("refs/remotes/origin/HEAD"), "refs/remotes/origin/main", "refs/remotes/origin/master",
             "refs/heads/main", "refs/heads/master"]
    return next((n for n in names if n and (n in refs or n == names[0])), None)


def branch_work(clone: Path, base: str, since: datetime, authors: list[str]) -> list[dict]:
    """Branches of the period with commits the default branch lacks, and work that exists only in a folder of this PC."""
    trunk = base.rsplit("/", 1)[-1] if base.startswith("refs/heads/") else base.removeprefix("refs/remotes/origin/")
    form = "%(refname)%09%(committerdate:iso-strict)%09%(authoremail)%09%(upstream:track)%09%(contents:subject)"
    found: dict[str, dict] = {}

    def commits(span: str) -> int:
        out, _ = run(["git", "log", "--no-merges", "--format=%h", span], clone)
        return len((out or "").splitlines())

    def add(line: str) -> None:
        ref, at, author, track, subject = (line.split("\t", 4) + [""] * 5)[:5]
        local = ref.startswith("refs/heads/")
        name = ref.removeprefix("refs/heads/").removeprefix("refs/remotes/origin/")
        if name == "HEAD" or (when(at) or since) < since or (
                authors and not any(a.strip("<>").lower() in author.lower() for a in authors)):
            return
        if name == trunk and not local:
            return
        row = found.setdefault(name, {"name": name, "at": at, "subject": text(subject), "ref": ref, "pushed": False})
        if (when(at) or since) > (when(row["at"]) or since):
            row |= {"at": at, "subject": text(subject), "ref": ref}
        ahead = re.search(r"ahead (\d+)", track)
        row["unpushed"] = int(ahead[1]) if ahead else row.get("unpushed", 0)
        row["pushed"] = row["pushed"] or not local

    out, _ = run(["git", "for-each-ref", f"--no-merged={base}", f"--format={form}", "refs/heads", "refs/remotes/origin"], clone)
    for line in (out or "").splitlines():
        add(line)
    for row in found.values():
        row["ahead"] = commits(f"{base}..{row.pop('ref')}")

    trees, _ = run(["git", "worktree", "list", "--porcelain"], clone)
    for block in (trees or "").split("\n\n"):
        fields = dict(line.partition(" ")[::2] for line in block.splitlines())
        folder = Path(fields.get("worktree", ""))
        if not fields.get("worktree") or "bare" in fields or not folder.is_dir():
            continue
        state = unsaved(folder)
        name = fields.get("branch", "").removeprefix("refs/heads/") or f"detached HEAD in {folder.name}"
        fresh = state["uncommitted"] and (when(state["edited"]) or since) >= since and state["edited"]
        if name in found or fresh:
            row = found.setdefault(name, {"name": name, "at": state["edited"], "subject": f"uncommitted work in {folder.name}",
                                          "ahead": 0, "unpushed": 0, "pushed": True})
            row["folder"] = str(folder)
            if fresh:
                row |= {"uncommitted": state["uncommitted"], "at": max(row["at"], state["edited"], key=lambda a: when(a) or since)}
    return list(found.values())


def direct_commits(clone: Path, base: str, since: datetime, authors: list[str], merged: Sequence[dict]) -> list[dict]:
    """Own commits on the default branch that no pull request brought in."""
    out, _ = run(["git", "log", base, "--first-parent", "--no-merges", "--fixed-strings", "--regexp-ignore-case",
                  f"--since={since.isoformat()}", "--format=%H%x09%cI%x09%s", *(f"--author={a}" for a in authors)], clone)
    titles = {pr["title"].strip().lower() for pr in merged}
    rows = [dict(zip(("sha", "at", "subject"), line.split("\t", 2))) for line in (out or "").splitlines()]
    return [r for r in rows if not re.search(r"\(#\d+\)$", r["subject"]) and r["subject"].strip().lower() not in titles]


def published_tickets(clone: Path, base: str) -> dict[str, dict]:
    """Tickets in the snapshot on the default branch as of the last fetch."""
    return snapshot_rows(run(["git", "show", f"{base}:{SNAPSHOT}"], clone)[0])


def snapshot_rows(lines: str | None) -> dict[str, dict]:
    """The tickets of a snapshot file, in the shape of "agent-flow list"."""
    rows = {}
    for line in (lines or "").splitlines():
        try:
            t = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if not (isinstance(t, dict) and isinstance(t.get("id"), str) and isinstance(t.get("status"), str)):
            continue
        criteria = t.pop("acceptance", None) or []
        t.pop("comments", None)
        t["parent"] = next((d["id"] for d in t.get("deps") or [] if d.get("kind") == "parent"), None)
        t["title"] = t.get("title") or ""
        t["ac_total"] = len(criteria)
        t["ac_verified"] = sum(str(c.get("verdict")).lower() == "verified" for c in criteria)
        rows[t["id"]] = t
    return rows


def with_published(local: dict[str, dict], published: dict[str, dict]) -> dict[str, dict]:
    """The newer copy of each ticket. As in an import, a published copy never reopens a ticket that is closed here."""
    result = {}
    for id_ in {**published, **local}:
        mine, theirs = local.get(id_), published.get(id_)
        if not mine or not theirs:
            result[id_] = {**(mine or theirs), **({} if mine else {"status_here": "missing"})}
        elif ticket_age(theirs) > ticket_age(mine) and mine["status"] not in build_tracks.CLOSED:
            result[id_] = {**mine, **theirs, **({"status_here": mine["status"]} if mine["status"] != theirs["status"] else {})}
        else:
            result[id_] = {**mine, "deps": mine.get("deps") or theirs.get("deps")}
    return result


def for_tracks(repo: dict, tickets: dict[str, dict], prs: dict, all_merged: Sequence[dict], branches: list[dict],
               commits: list[dict], base: str, since: datetime, now: datetime) -> dict:
    """What build_tracks needs to know about one repository."""
    merged_heads = {pr["headRefName"]: pr["mergedAt"] for pr in all_merged}
    kept = []
    for b in branches:
        merged_at = when(merged_heads.get(b["name"]))
        # A squash merge leaves the branch "unmerged". Only later commits, or files nobody committed, are open work.
        if merged_at and not b.get("uncommitted") and (when(b["at"]) or since) <= merged_at + timedelta(minutes=10):
            continue
        kept.append(b)
    named = {id_ for b in kept for id_ in build_tracks.ids_in(b["name"])}
    rows = {}
    for id_, t in tickets.items():
        at = when(t.get("closed_at") if t["status"] == "done" else t.get("updated_at"))
        recent = at is not None and at >= since
        lease = when(t.get("lease_until"))
        rows[id_] = {**t, "recent": recent, "touched": recent and t["status"] in ("done", *IN_FLIGHT)}
        if t["status"] in ("claimed", "in_progress"):
            rows[id_]["lease_expired"] = (lease is None or lease < now) and id_ not in named
        if n := merged_pr(t, all_merged):
            rows[id_]["merged_pr"] = n
    return {"name": repo["name"], "tickets": rows, "branches": kept, "commits": commits, "base": base,
            "prs": [{**pr, "state": state} for state in ("open", "merged") for pr in prs.get(state, [])]}


def without_checkout(known: set[str], names: set[str], login: str, since: datetime, now: datetime) -> tuple[list[dict], list[dict]]:
    """The user's pull requests in repositories that have no checkout here, with the tickets the user's own ones publish."""
    found: dict[str, dict[str, list[dict]]] = {}
    unread = []
    for state, wanted in (("open", ["--state", "open"]), ("merged", ["--merged", "--merged-at", f">={since.date().isoformat()}"])):
        rows, err = run_json(["gh", "search", "prs", "--author", login, *wanted, "--limit", str(SEARCH_LIMIT), "--json",
                              "number,title,body,url,createdAt,updatedAt,closedAt,isDraft,repository"])
        if rows is None or len(rows) >= SEARCH_LIMIT:
            unread.append({"source": f"{state} pull requests in repositories without a checkout",
                           "reason": err if rows is None else f"only the first {SEARCH_LIMIT} were read"})
        for pr in rows or []:
            slug = pr.pop("repository")["nameWithOwner"]
            closed, pr["headRefName"] = pr.pop("closedAt", None), ""  # the search doesn't tell the branch
            if f"github.com/{slug}".lower() in known or (state == "merged" and (when(closed) or since) < since):
                continue
            pr |= {"mergedAt": closed} if state == "merged" else {
                "checks": "not read", "mergeable": "unknown", "stale": (when(pr.get("updatedAt")) or since) < since}
            found.setdefault(slug, {"open": [], "merged": []})[state].append(pr)

    def tickets(slug: str) -> dict[str, dict]:
        if slug.partition("/")[0].lower() != login.lower():
            return {}  # someone else's repository: only the user's pull requests matter
        return snapshot_rows(run(["gh", "api", f"repos/{slug}/contents/{SNAPSHOT}", "-H", "Accept: application/vnd.github.raw"])[0])

    with ThreadPoolExecutor(6) as pool:
        published = dict(zip(found, pool.map(tickets, found)))
    short = Counter(slug.rpartition("/")[2] for slug in found)
    repos = []
    for slug, prs in found.items():
        name = slug.rpartition("/")[2]
        name = slug if name in names or short[name] > 1 else name
        # Without the branch, the ticket a pull request is for stands in its title or comes first in its "Refs" line.
        named = [{**pr, "headRefName": next(iter(build_tracks.ids_in(pr["title"]) or build_tracks.ids_in(" ".join(
            build_tracks.REFS.findall(pr.get("body") or "")))), "")} for pr in prs["merged"] if not build_tracks.BOOKKEEPING.match(pr["title"])]
        repos.append({"name": name, "path": f"github.com/{slug}".lower(), "folders": [], "prs": prs,
                      "work": for_tracks({"name": name}, published[slug], prs, named, [], [], "main", since, now)})
    return repos, unread


def own_authors(path: Path, login: str | None) -> list[str]:
    email, _ = run(["git", "config", "--get", "user.email"], path)
    authors = [f"<{email.strip()}>"] if email and email.strip() else []
    # GitHub writes squash merges as login@users.noreply.github.com or id+login@users.noreply.github.com.
    return authors + ([f"{login}@users.noreply.github.com"] if login else [])


def collect(repo: dict, since: datetime, now: datetime, with_prs: bool, login: str | None, everyone: bool,
            sessions: list[dict] | None) -> dict:
    path, clones, unread = repo["path"], repo["clones"], []
    result: dict = {"name": repo["key"].rsplit("/", 1)[-1] if repo["has_remote"] else path.name,
                    "path": str(path), "checkouts": len(clones)}

    def missed(source: str, reason: str, clone: Path = path) -> None:
        unread.append({"source": source + (f" in {clone}" if len(clones) > 1 else ""), "reason": reason})

    if len(clones) > 1:
        result["clones"] = [str(c) for c in clones]
    for top in repo["named"]:
        state, err = checkout(top)
        if state is None:
            missed("git status", err, top)
        else:
            result.setdefault("here", []).append(state)

    # Local branches and the remote branches as of the last fetch; this never fetches. Clones share no refs,
    # so each one is read, and a commit or ticket found in several counts once.
    commits: dict[str, tuple[str, str]] = {}
    branches: dict[str, str] = {}
    folders = list(clones)
    work: dict[str, dict] = {}
    bases: dict[Path, str] = {}
    for clone in clones:
        authors = [] if everyone else own_authors(clone, login)
        if base := default_branch(clone):
            bases[clone] = base
            for row in branch_work(clone, base, since, authors):
                known = work.get(row["name"])
                if not known or (when(row["at"]) or since) > (when(known["at"]) or since):
                    work[row["name"]] = {**(known or {}), **row}
        log, err = run(["git", "log", "--branches", "--remotes", "--no-merges", "--fixed-strings",
                        "--regexp-ignore-case", f"--since={since.isoformat()}", "--format=%H%x09%cI%x09%s",
                        *(f"--author={a}" for a in authors)], clone)
        if not authors and not everyone:
            missed("own commits", "no git user.email or GitHub login; everyone's are counted", clone)
        if log is None:
            missed("git log", err, clone)
        for line in (log or "").splitlines():
            sha, at, subject = line.split("\t", 2)
            commits[sha] = (at, subject)
        refs, _ = run(["git", "for-each-ref", "--sort=-committerdate", "--count=40",
                       "--format=%(refname:short)%09%(committerdate:iso-strict)", "refs/heads"], clone)
        for name, _, at in (r.partition("\t") for r in (refs or "").splitlines()):
            if (when(at) or since) >= since and at > branches.get(name, ""):
                branches[name] = at
        trees, _ = run(["git", "worktree", "list", "--porcelain"], clone)
        folders += [Path(line[9:]) for line in (trees or "").splitlines() if line.startswith("worktree ")]
    newest_first = sorted(commits.values(), key=lambda c: when(c[0]) or since, reverse=True)
    result["commits"] = len(commits)
    result["branches"] = [{"name": name, "last_commit": at} for name, at in
                          sorted(branches.items(), key=lambda b: when(b[1]) or since, reverse=True)][:MAX_ROWS]
    if sessions is not None:
        rows, left_out = repo_sessions(repo, folders, sessions)
        result |= {"session_count": len(rows), "sessions": rows, "sessions_left_out": left_out,
                   "exports": exported_chats(list(dict.fromkeys(clones + repo["named"])), since)}

    prs: dict = {}
    all_merged: list[dict] = []
    if with_prs and repo["key"].startswith("github.com/"):
        found, err = pull_requests(repo, since, login)
        if found is None:
            missed("pull requests", err)
        else:
            prs = result["prs"] = found
            all_merged = prs.pop("all_merged")
            if prs.pop("partial"):
                missed("older pull requests", f"only the newest {MOST_PRS} were checked")

    tickets: dict[str, dict] | None = None
    for clone in (c for c in clones if (c / ".agent-flow").is_dir()):
        listed, err = run_json(["agent-flow", "list", "--all", "--limit", "100000", "--json", "-C", str(clone)], clone)
        if listed is None:
            missed("tracker", err, clone)
            continue
        tickets = tickets or {}
        for t in listed:
            known = tickets.get(t["id"])
            if not known or ticket_age(t) > ticket_age(known):
                tickets[t["id"]] = t
    published: dict[str, dict] = {}
    for clone, base in bases.items():
        for id_, ticket in published_tickets(clone, base).items():
            if id_ not in published or ticket_age(ticket) > ticket_age(published[id_]):
                published[id_] = ticket
    if tickets is not None or published:
        tickets = with_published(tickets or {}, published)
        result["published_differs"] = [{"id": t["id"], "here": t["status_here"], "published": t["status"]}
                                       for t in tickets.values() if t.get("status_here")]
    direct: dict[str, dict] = {}
    for clone, base in bases.items():
        for c in direct_commits(clone, base, since, [] if everyone else own_authors(clone, login), all_merged):
            direct[c["sha"]] = c
    branch = next(iter(bases.values()), "").rsplit("/", 1)[-1]
    result["work"] = for_tracks(result, tickets or {}, prs, all_merged, list(work.values()), list(direct.values()), branch, since, now)
    result["folders"] = [str(f) for f in folders]
    if tickets is not None:
        result["tracker"] = summarize_tickets(list(tickets.values()), since, now, all_merged)
    else:
        result["subjects"] = [subject[:120] for _, subject in newest_first[:MAX_ROWS]]

    tracker = result.get("tracker") or {}
    result["unread"] = unread
    result["active"] = bool(
        repo["named"] or commits or result.get("sessions") or result.get("exports") or tracker.get("epics")
        or result["work"]["branches"] or tracker.get("in_flight") or tracker.get("done")
        or prs.get("merged") or any(not pr["stale"] for pr in prs.get("open", [])))
    return result


# ------------------------------------------------------------------ digest

def gather_unread(results: list[dict], unread: list[dict]) -> None:
    """One cause can keep a source unread in many repositories, such as a spent quota. Say it once, with their names."""
    causes: dict[tuple, list[dict]] = {}
    for r in results:
        for u in r["unread"]:
            causes.setdefault((u["source"], u["reason"]), []).append(r)
    for (source, reason), found in causes.items():
        if len(found) > 2:
            unread.append({"source": f"{source} in {len(found)} repositories ({', '.join(r['name'] for r in found)})", "reason": reason})
            for r in found:
                r["unread"] = [u for u in r["unread"] if (u["source"], u["reason"]) != (source, reason)]


def leftovers(r: dict) -> str:
    stale = len((r.get("tracker") or {}).get("stale_in_flight", []))
    prs = len((r.get("prs") or {}).get("open", []))
    parts = [f"{stale} old in-flight tickets"] * bool(stale) + [f"{prs} old open PRs"] * bool(prs)
    parts += [f"unread {u['source']}: {u['reason']}" for u in r["unread"]]
    return f" ({'; '.join(parts)})" if parts else ""


# How much of a track is printed: landed steps, steps under way, next tickets, sessions, entries of a work log, single
# pieces per repository, length of a line. The first level that fits is used.
LEVELS = ((9999, 9999, 99, 99, 99, 9999, 300), (6, 12, 3, 4, 3, 30, 170), (4, 8, 3, 3, 2, 15, 140), (3, 6, 2, 2, 2, 8, 120),
          (3, 5, 2, 1, 1, 4, 110), (2, 4, 2, 1, 1, 2, 100), (2, 3, 1, 1, 1, 1, 90), (1, 3, 1, 1, 1, 0, 70))
FITS = 28_000
KINDS = {"epic": "epic {}", "spec": "spec {}", "linked": "linked tickets, from {}", "topic": "same subject",
         "sweep": "same change in several repositories", "single": "single piece"}


def day(value: str) -> str:
    at = when(value)
    return at.astimezone().strftime("%m-%d") if at else "?"


def cut(value: str, limit: int) -> str:
    value = " ".join(value.split())
    return value if len(value) <= limit else value[:limit - 3].rstrip() + "..."


def step_line(s: dict, width: int, many: bool) -> str:
    """One piece of work: when, where, which ticket and pull request, and what contradicts its state."""
    t, notes = s["ticket"], []
    if t and t.get("type") != "epic" and (s["state"] != "landed" or t["status"] not in build_tracks.CLOSED):
        notes.append(f"{t['status']} AC {t.get('ac_verified') or 0}/{t.get('ac_total') or 0}")
        if s["state"] == "landed":
            notes[-1] = f"ticket still {t['status']}" + (f", PR #{t['merged_pr']} already merged" if t.get("merged_pr") else "")
        if t.get("lease_expired"):
            notes.append("lease expired")
        if build_tracks.needs_user(t):
            notes.append("needs-human")
        if t["status"] == "blocked":
            notes.append(f"blocked: {cut(t.get('blocked_reason') or 'no reason given', width)}; "
                         f"until: {cut(t.get('unblock_condition') or 'not given', width)}")
    if t and t.get("status_here", "missing") != "missing":
        notes.append(f"{t['status_here']} in this PC's tracker, {t['status']} in the published copy")
    for p in s["prs"]:
        if p["state"] == "open":
            notes.append(f"PR #{p['number']} open: checks {p['checks']}, {str(p.get('mergeable')).lower()}"
                         + (", draft" if p.get("isDraft") else "") + (f", {p['reviewDecision'].lower()}" if p.get("reviewDecision") else ""))
    merged = [f"#{p['number']}" for p in s["prs"] if p["state"] == "merged"]
    if merged:
        notes.append(f"merged {', '.join(merged)}")
    for b in s["branches"]:
        facts = [f"{b['ahead']} commits not on the default branch"] if b.get("ahead") else []
        facts += [f"{b['unpushed']} not pushed"] if b.get("unpushed") else [] if b.get("pushed") else ["never pushed"]
        facts += [f"{b['uncommitted']} uncommitted files"] if b.get("uncommitted") else []
        notes.append(f"branch {b['name']}: {', '.join(facts) or 'no own commits'}")
    if s.get("found_during"):
        notes.append(f"found during {s['found_during']}")
    if s["commits"]:
        notes.append(cut("; ".join(c["subject"] for c in s["commits"]), 2 * width))
    where = f"{s['repo']} " if many else ""
    name = f"{t['id']}: " if t else ""
    return f"{day(s['at'])} {where}{name}{cut(s['title'], width)}" + (f" [{'; '.join(notes)}]" if notes else "")


def track_lines(track: dict, level: tuple) -> list[str]:
    landed, current, after, sessions, logged, _, width = level
    label = KINDS[track["kind"]].format(track["ref"])
    counts = " > ".join(f"{state} {n}" for state, n in track["counts"].items())
    out = [f"### {cut(track['title'], 160)} [{label}] - {track['stage'].upper()}",
           f"{', '.join(track['repositories'])}; last activity {day(track['last_activity'])}; {counts}; {track['total']} in all"]
    many = len(track["repositories"]) > 1

    def rows(title: str, items: list, keep: int, newest: bool = False) -> None:
        if items:
            shown = items[-keep:] if newest else items[:keep]
            out.append(f"{title}{f' ({len(shown)} of {len(items)} shown)' if len(shown) < len(items) else ''}:")
            out.extend(f"  - {item}" for item in shown)

    done = [s for s in track["steps"] if s["state"] == "landed"]
    rows("landed, oldest first", [step_line(s, width, many) for s in done], landed, newest=True)
    order = {state: n for n, state in enumerate(("building", "review", "blocked", "stalled", "ready", "planned"))}
    now = sorted((s for s in track["steps"] if s["state"] != "landed"), key=lambda s: order[s["state"]])
    rows("now", [f"{s['state']} {step_line(s, width, many)}" for s in now], current)
    active = {s["ticket"]["id"] for s in track["steps"] if s["ticket"]}
    rows("next", [f"{n['id']} {n['status']} {n['priority'] or ''}: {cut(n['title'], width)}"
                  + (f" [waits for {', '.join(n['waits_for'][:4])}]" if n["waits_for"] else "")
                  + (" [needs-human]" if n["needs_user"] else "") for n in track["next"] if n["id"] not in active], after)
    seen = [f"{day(s['at'])} {cut(s['title'], 70)}" + (f" on {s['host']}" if s["host"] else "") for s in track["sessions"]]
    if seen:
        out.append(f"sessions: {'; '.join(seen[:sessions])}" + (f"; and {len(seen) - sessions} more" if len(seen) > sessions else ""))
    for s in track["sessions"]:
        if s["log_on"] == track["number"]:  # one log can be about several tracks; it is printed once
            out += log_lines(s, logged, width)
    return out


def finished_line(track: dict, width: int, brief: bool) -> str:
    last = track["steps"][-1]
    start = f"- {cut(track['title'], width)} [{track['ref'] or KINDS[track['kind']]}] {', '.join(track['repositories'])}: {track['counts'].get('landed', 0)} landed"
    if brief:
        return f"{start}, last {day(last['at'])}"
    return (start
            + (f"; last {step_line(last, width, False)}" if last["title"] != track["title"] else f", last {day(last['at'])}"))


def log_lines(s: dict, keep: int, width: int) -> list[str]:
    """What a session wrote at its wrap-up. It is that session's claim, as old as its date."""
    log, out = s.get("log"), []
    for field, title in (("open", "open"), ("waiting", "waiting on the user")):
        items = log[field] if log else []
        if items:
            more = f" (and {len(items) - keep} more)" if len(items) > keep else ""
            out.append(f"  work log of {cut(s['title'], 50)}, {day(log['written'])} on {log['host']}, {title}: "
                       + " | ".join(cut(i, 3 * width if title != "open" else width) for i in items[:keep]) + more)
    if out and width == LEVELS[0][6]:
        out.append(f"  full log: {log['file']}")
    return out


def repository_line(r: dict) -> list[str]:
    t, p = r.get("tracker"), r.get("prs")
    facts = [f"{r['commits']} commits"]
    if t:
        facts += [f"{t['done_count']} tickets done", f"{t['created_count']} created", f"{t['ready_count']} ready"]
    if p:
        facts += [f"{p['merged_count']} PRs merged"]
    out = [f"{r['name']} ({r['path']}): {', '.join(facts)}"]
    if r.get("clones"):
        out.append(f"  clones read: {', '.join(r['clones'])}")
    for c in r.get("here", []):
        where = f" in {c['path']}" if Path(c["path"]) != Path(r["path"]) else ""
        synced = (f", {c['ahead']} ahead and {c['behind']} behind {c['upstream']} as of the last fetch"
                  if "upstream" in c else "")
        out.append(f"  checkout{where}: on {c['branch']}, {c['uncommitted']} uncommitted files{synced}")
    return out + [f"  unread {u['source']}: {u['reason']}" for u in r["unread"]]


def render(data: dict, level: tuple, only: str | None) -> str:
    width = level[6]
    out = [f"Recent work {data['since']} to {data['until']}; commits and PRs by {data['counted']}"]

    def rows(title: str, items: list[str], keep: int = 9999) -> None:
        if items:
            out.extend(["", f"{title}{f' ({keep} of {len(items)} shown)' if len(items) > keep else ''}:"])
            out.extend(f"- {item}" for item in items[:keep])

    def session(s: dict) -> str:
        where = ", ".join(s["repositories"]) or f"{s['folder']}, not a repository read here"
        linked = f"; linked {', '.join(f'{name} #{n}' for name, n in sorted(s['prs'])[:5])}" if s["prs"] and not s["tracks"] else ""
        return f"{day(s['at'])} {cut(s['title'], 90)} ({s['host'] or 'this PC'}; {where}{linked})"

    tracks = [t for t in data["tracks"] if t["kind"] != "single"]
    singles = [t for t in data["tracks"] if t["kind"] == "single"]
    if only:
        words = only.lower()
        hits = [t for t in data["tracks"] if words in " ".join(
            [t["title"], t["ref"] or "", *t["repositories"], *(s["title"] for s in t["steps"]),
             *(s["ticket"]["id"] for s in t["steps"] if s["ticket"])]).lower()]
        for t in hits:
            out += ["", *track_lines(t, level)]
        others = [s for s in (*data["coordinators"], *data["unplaced_sessions"])
                  if words in " ".join([s["title"], s["folder"], *s["repositories"], s["id"]]).lower()]
        if others:
            out += ["", "## Sessions not on one of these tracks"]
        for s in others:
            out += [f"- {session(s)}", *log_lines(s, level[4], width)]
        return "\n".join(out + ([] if hits or others else ["", f"no track or session matches {only!r}"]))

    out += ["", "## Where everything went"]
    for name, a in data["account"].items():
        parts = [f"{a[k]} {label}" for k, label in (("in_tracks", "in tracks"), ("single", "single pieces"),
                                                    ("bookkeeping", "tracker bookkeeping"), ("unplaced", "with no track")) if a.get(k)]
        if a["collected"]:
            out.append(f"{name}: {a['collected']} = {' + '.join(parts)}")
    if any(data["sessions_left_out"].values()):
        out.append("sessions left out: " + ", ".join(f"{n} {kind}" for kind, n in data["sessions_left_out"].items() if n))
    out.append(f"other PCs: {data['other_pcs']}")
    out += [f"NOT ACCOUNTED FOR: {gap}" for gap in data["gaps"]]
    missing = [u["source"] for r in data["repositories"] for u in r["unread"]] + [u["source"] for u in data["unread"]]
    if missing:
        out.append(f"INCOMPLETE: {len(missing)} sources could not be read, see \"Unread\" or the repository's line: "
                   + cut("; ".join(missing), 2 * width))

    going = [t for t in tracks if t["stage"] != "finished" or level == LEVELS[0]]
    finished = [t for t in tracks if t not in going]
    out += ["", f"## Tracks{' with work left' if finished else ''} ({len(going)}, newest activity first)"]
    for t in going:
        out += ["", *track_lines(t, level)]
    if finished:
        logs = [s for t in finished for s in t["sessions"] if s["log_on"] == t["number"] and s.get("log")]
        keep = 30 if level == LEVELS[-1] else len(finished)
        out += ["", f"## Finished tracks ({f'{keep} of ' if keep < len(finished) else ''}{len(finished)}{' shown' if keep < len(finished) else ''})",
                *(finished_line(t, 80, level[5] < 15) for t in finished[:keep]),
                *(line for s in logs for line in log_lines(s, level[4], width))]
    if singles:
        out += ["", f"## Single pieces ({len(singles)})"]
        by_repo: dict[str, list[dict]] = {}
        for t in singles:
            by_repo.setdefault(t["repositories"][0], []).append(t)
        rank = {"landed": 1}
        landed_only = {name: len(found) for name, found in by_repo.items()
                       if not level[5] and all(t["steps"][0]["state"] == "landed" for t in found)}
        if landed_only:
            out.append("landed, not listed: " + ", ".join(f"{name} {n}" for name, n in landed_only.items()))
        for name, found in ((name, found) for name, found in by_repo.items() if name not in landed_only):
            found.sort(key=lambda t: rank.get(t["steps"][0]["state"], 0))
            under_way = sum(t["steps"][0]["state"] != "landed" for t in found)
            keep = max(level[5], under_way)
            out.append(f"{name}{f' ({keep} of {len(found)} shown, the others landed)' if len(found) > keep else ''}:")
            for t in found[:keep]:
                out.append(f"  - {t['steps'][0]['state']} {step_line(t['steps'][0], width, False)}")
                for s in t["sessions"]:
                    out += ["  " + line for line in log_lines(s, level[4], width)]

    for title, found, keep in (("Sessions that worked on many tracks", data["coordinators"], 99),
                               ("Sessions with no track", data["unplaced_sessions"], max(10, level[5] * 3))):
        found = sorted(found, key=lambda s: (not s.get("log"), -(when(s["at"]) or datetime.now(UTC)).timestamp()))
        if found:
            out += ["", f"## {title}{f' ({keep} of {len(found)} shown)' if len(found) > keep else ''}"]
        for s in found[:keep]:
            out += [f"- {session(s)}" + (f", {s['tracks']} tracks" if s["tracks"] else ""), *log_lines(s, level[4], width)]

    repos = data["repositories"]
    trackers = [(r["name"], r.get("tracker") or {}) for r in repos]
    rows("Merged, but the ticket is still open", [
        f"{x['id']} {x['status']}, PR #{x['pr']}: {cut(x['title'], width)}" for _, t in trackers for x in t.get("merged_not_closed", [])],
        max(8, level[5] * 4))
    differs = [x for r in repos for x in r.get("published_differs", [])]
    rows("Newer in the published tracker than on this PC", [
        f"{x['id']}: {x['here']} here, {x['published']} published" for x in differs if x["here"] != "missing"], max(8, level[5] * 3))
    if unknown := sum(x["here"] == "missing" for x in differs):
        out.append(f"{unknown} published tickets are not in this PC's trackers yet; they are counted here all the same")
    rows("Labelled for the user", [f"{x['id']} {x['status']}, updated {day(x['updated_at'])}: {cut(x['title'], width)}"
                                   for _, t in trackers for x in t.get("needs_user", [])], max(10, level[5] * 4))
    rows("In flight but untouched in this period", [
        f"{name}: {', '.join(t['stale_in_flight'])}" for name, t in trackers if t.get("stale_in_flight")])
    rows("Planned in this period, not started", [
        f"{name} {e['id']}: {cut(e['title'], width)}, {e['tickets']} tickets" for name, t in trackers for e in t.get("planned_epics", [])])
    exports = [(r["name"], r["exports"]) for r in repos if r.get("exports")]
    if len(repos) == 1:
        rows("Exported chats", [f"{x['file']} ({x['harness']})" for _, found in exports for x in found])
    else:
        rows("Exported chats in checkout folders", [f"{name}: {len(found)}" for name, found in exports])
    out += ["", "## Repositories"]
    for r in repos:
        out += repository_line(r)
    if data["without_checkout"]:
        out.append("no checkout here, only pull requests and published tickets read: " + ", ".join(
            f"{r['name']} ({r['merged']} merged, {r['open']} open)" for r in data["without_checkout"]))
    if data["quiet"]:
        out.append("quiet: " + ", ".join(data["quiet"]))
    rows("Unread", [f"{u['source']}: {u['reason']}" for u in data["unread"]])
    return "\n".join(out)


def digest(data: dict, only: str | None = None, full: bool = False) -> str:
    """The most detailed form that fits in one tool result; everything with --full or --track."""
    if full or only:
        return render(data, LEVELS[0], only)
    printed = ""
    for level in LEVELS:
        printed = render(data, level, None)
        if len(printed) <= FITS:
            break
    if level != LEVELS[0]:
        printed += "\n\nShortened to fit. --track <id or words> prints one track in full, --full prints everything."
    return printed


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--repo", action="append", type=Path, default=[], help="repository to include (repeatable)")
    ap.add_argument("--root", action="append", type=Path, default=[],
                    help="folder whose direct subfolders are repositories (repeatable)")
    ap.add_argument("--days", type=float, default=7, help="how far back to look (default 7)")
    ap.add_argument("--all", action="store_true", help="also every registered agent-flow project")
    ap.add_argument("--no-prs", action="store_true", help="skip GitHub pull requests")
    ap.add_argument("--no-sessions", action="store_true", help="skip agent sessions and exported chats")
    ap.add_argument("--everyone", action="store_true", help="count everyone's commits and PRs, not only the user's")
    ap.add_argument("--share", type=Path, help="synced share with private/session-logs (default: the one session-store uses)")
    ap.add_argument("--track", metavar="TEXT", help="print only the tracks that match an id, a title or a repository, in full")
    ap.add_argument("--full", action="store_true", help="print every step, however long the digest gets")
    ap.add_argument("--json", action="store_true", help="print the full data instead of the digest")
    args = ap.parse_args(argv)

    now = datetime.now(UTC)
    since = now - timedelta(days=args.days)
    repos = [p.expanduser().resolve() for p in args.repo]
    roots = [p.expanduser().resolve() for p in args.root]
    here = None
    if not repos and not roots:
        here = Path.cwd()
        if identify(here):
            repos = [here]
        else:
            roots = [here]  # a workspace folder that holds repositories
    with_prs = not args.no_prs
    found, unread = discover(repos, roots, args.all, with_prs)
    if here and not found:
        unread.append({"source": str(here), "reason": "no git repository here or directly under it"})
    login = None
    if with_prs and not args.everyone:
        user, err = run_json(["gh", "api", "user"])
        login = (user or {}).get("login")
        if not login:
            unread.append({"source": "GitHub login", "reason": f"{err}; PRs are not filtered by author"})
    sessions = None
    if not args.no_sessions:
        sessions, missing = read_sessions(since)
        unread += missing + lost_folders(sessions)
    with ThreadPoolExecutor(6) as pool:
        results = list(pool.map(lambda r: collect(r, since, now, with_prs, login, args.everyone, sessions), found))
    results.sort(key=lambda r: r["commits"], reverse=True)
    keys = {str(r["path"]): r["keys"] for r in found}
    twice = {name for name, n in Counter(r["name"] for r in results).items() if n > 1}
    for r in results:
        if r["name"] in twice:  # two owners' repositories, or two folders, with one name
            r["name"] = r["work"]["name"] = min(keys[r["path"]]).removeprefix("github.com/")

    others: list[dict] = []
    if args.all and login:  # a folder or a repository named by the user is all they asked for
        others, missing = without_checkout({k for ks in keys.values() for k in ks}, {r["name"] for r in results}, login, since, now)
        unread += missing
        keys |= {r["path"]: {r["path"]} for r in others}

    gather_unread(results, unread)

    share, shared, other_pcs = None if args.no_sessions else find_share(args.share), [], "not read (--no-sessions)"
    if share:
        shared, missing = read_share(share, since)
        unread += missing
        hosts = Counter(s["host"] for s in shared)
        other_pcs = ("nothing saved in the share for this period" if not shared else
                     "saved sessions read from the share: " + ", ".join(f"{host} {n}" for host, n in sorted(hosts.items())))
    elif not args.no_sessions:
        other_pcs = "no synced share is set up, so only this PC's sessions are known"
    rows, left_out = track_sessions(results + others, keys, sessions or [], shared, bool(args.all or roots))
    gaps: list[str] = []
    built = build_tracks.build([r["work"] for r in results + others], rows, gaps.append)
    left_out["untitled"] = built.pop("untitled_sessions")
    for r in results:
        for row in (*r["work"]["tickets"].values(), *(r.get("prs") or {}).get("open", []), *(r.get("prs") or {}).get("merged", [])):
            row.pop("body", None)  # it was only read for "Refs"
        del r["work"], r["folders"]
    for row in (pr for t in built["tracks"] for s in t["steps"] for pr in s["prs"]):
        row.pop("body", None)
    data = {
        "since": since.isoformat(timespec="minutes"), "until": now.isoformat(timespec="minutes"),
        "counted": "everyone" if args.everyone else "you",
        "repositories": [r for r in results if r["active"]],
        "quiet": sorted(r["name"] + leftovers(r) for r in results if not r["active"]),
        "without_checkout": [{"name": r["name"], "merged": len(r["prs"]["merged"]), "open": len(r["prs"]["open"])} for r in others],
        "unread": unread, "other_pcs": other_pcs, "sessions_left_out": dict(left_out), "gaps": gaps, **built,
    }
    print(json.dumps(data, indent=1, ensure_ascii=False, default=sorted) if args.json else digest(data, args.track, args.full))
    return 0


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
