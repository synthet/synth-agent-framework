#!/usr/bin/env python3
"""Collect recent work in a project (for /flow-tracks) and print it as development tracks.

By default it covers the repository you are in, from any subfolder or worktree. In a folder that isn't a
repository it covers the repositories directly under it. `--all`, `--root` and `--repo` choose others.

Read-only. It runs `git` queries, `gh` reads and `agent-flow list`, and prints a digest (or `--json`) to
stdout. tracks.py groups epics, tickets, PRs, commits and branches into tracks; --repos adds each
repository's own lists. It never fetches, and it uses no `agent-flow` command that changes a tracker (`ready` expires
leases, so it isn't used). Worktrees, clones and renamed remotes of one repository are reported once.
Sessions come from Claude Code and Codex: only names, dates, branches, folders, edited file paths and linked PRs are
read, never the conversation. Scripted and untitled sessions are only counted. Exported chats are listed by file name.
shared_logs.py adds the sessions of the user's other PCs from the private folder of the synced share, with the goal and the
open points of their work logs.
Commits and PRs count only when they are the user's own, so a fork doesn't report its upstream's work;
`--everyone` lifts that. A source that can't be read is listed under "unread", so a gap is never mistaken
for "nothing happened".

Standard library only.

Examples
  python3 collect.py                          # the current project or workspace folder
  python3 collect.py --all                    # plus every registered agent-flow project
  python3 collect.py --root ~/src --days 14   # every repository directly under ~/src
  python3 collect.py --all --track export      # only the tracks that match, in full
  python3 collect.py --everyone               # teammates' commits and PRs too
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
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterator, Sequence

sys.path.insert(0, str(Path(__file__).resolve().parent))  # also when another program loads this file
import shared_logs  # noqa: E402
import tracks  # noqa: E402

UTC = timezone.utc
IN_FLIGHT = ("claimed", "in_progress", "review", "blocked")
MAX_ROWS = 15
PR_LIMITS = (100, 400, 1000)  # ask for more only while the oldest one is still inside the period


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
    data, _ = run_json(["gh", "repo", "view", key.removeprefix("github.com/"), "--json", "nameWithOwner"])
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
        # A name the user gave wins over a generated one. Named sessions often have no generated title at all.
        title = next((name for kind, field in (("custom-title", "customTitle"), ("ai-title", "aiTitle"), ("agent-name", "agentName"))
                      for r in records(data, f'"type":"{kind}"'.encode(), last=True)
                      if r.get("type") == kind and (name := text(r.get(field)))), "")
        # Edited files are recorded relative to the folder the session started in.
        start = next((r["cwd"] for r in records(data, b'"cwd":"') if isinstance(r.get("cwd"), str)), "")
        edits: dict[str, int] = {}
        for r in records(data, b'"type":"file-history-delta"'):
            if r.get("type") == "file-history-delta" and isinstance(r.get("trackingPath"), str):
                file = os.path.normpath(os.path.join(start, r["trackingPath"]))
                edits[file] = edits.get(file, 0) + 1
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
    return {"id": path.stem, "title": title, "scripted": folders[0]["scripted"], "folders": folders, "prs": prs,
            "edits": edits}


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


def named_like(path: str, names: set[str]) -> bool:
    """Whether a folder of another PC belongs to a repository with one of these names. It can't be opened here."""
    return any(part.lower() in names for part in re.split(r"[\\/]", without_worktree(path)))


def repo_names(repo: dict) -> set[str]:
    return {key.rsplit("/", 1)[-1].lower() for key in repo["keys"] if repo["has_remote"]} | {c.name.lower() for c in repo["clones"]}


def repo_sessions(repo: dict, folders: list[Path], sessions: list[dict], shared: Sequence[dict] = ()) -> tuple[list[dict], dict]:
    """Sessions that worked in one of the repository's folders, or that linked one of its PRs or edited its files from
    elsewhere, also on other PCs, and how many were left out because they were scripted or have no title."""
    rows, left_out = [], {"scripted": 0, "untitled": 0}
    names = repo_names(repo)
    rows += [{"id": s["id"], "title": s["title"], "last_active": s["at"], "prs": [], "harness": s["harness"], "branch": "",
              **({"host": s["host"]} if s.get("host") else {})} for s in shared if named_like(s["cwd"], names)]
    for s in sessions:
        prs = sorted(number for name, number in s["prs"] if f"github.com/{name}" in repo["keys"])
        here = next((f for f in s["folders"] if any(
            inside(p, folder) for folder in folders for p in (f["path"], without_worktree(f["path"])))), None)
        edited = 0 if here or s["scripted"] else sum(
            n for file, n in s.get("edits", {}).items() if any(inside(file, folder) for folder in folders))
        if not here and not prs and not edited:
            continue
        if s["scripted"] or not s["title"]:
            left_out["scripted" if s["scripted"] else "untitled"] += 1
            continue
        latest = here or s["folders"][0]
        row = {"id": s["id"], "title": s["title"], "last_active": latest["at"], "prs": prs,
               "harness": s.get("harness", "claude-code"), **({"edits": edited} if edited else {})}
        rows.append({**row, "branch": here["branch"]} if here else {**row, "from": text(latest["path"], 300)})
    return sorted(rows, key=lambda r: r["last_active"], reverse=True), left_out


def lost_folders(sessions: list[dict]) -> list[dict]:
    """Sessions whose folder is gone and no longer tells which repository it was."""
    lost: dict[str, set[str]] = {}
    for s in (s for s in sessions if s["title"] and not s["scripted"]):
        # A session that moved here from another PC still names its old folder beside the one it uses now.
        still = {os.path.basename(f["path"]) for f in s["folders"] if os.path.isdir(f["path"])}
        for path in (f["path"] for f in s["folders"] if not os.path.isdir(f["path"]) and re.split(r"[\\/]", f["path"])[-1] not in still):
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


def published_tickets(clone: Path) -> dict[str, dict]:
    """The tracker file on the remote's default branch, as of the last fetch: what other PCs and people closed."""
    out = None
    for ref in ("origin/HEAD", "origin/main", "origin/master"):
        out, _ = run(["git", "show", f"{ref}:.agent-flow/tickets.jsonl"], clone)
        if out is not None:
            break
    found = {}
    for line in (out or "").splitlines():
        try:
            t = json.loads(line)
        except ValueError:
            continue
        if isinstance(t, dict) and isinstance(t.get("id"), str) and isinstance(t.get("status"), str):
            t["parent"] = next((d.get("id") for d in t.get("deps") or []
                                if isinstance(d, dict) and d.get("kind") == "parent"), None)
            criteria = [a for a in t.get("acceptance") or [] if isinstance(a, dict)]
            t["ac_total"], t["ac_verified"] = len(criteria), sum(a.get("verdict") == "Verified" for a in criteria)
            found[t["id"]] = t
    return found


def with_published(tickets: dict[str, dict], published: dict[str, dict]) -> dict[str, dict]:
    """Where the published copy is newer and says something else, use it and keep the local status beside it."""
    merged = dict(tickets)
    for id_, there in published.items():
        here = tickets.get(id_)
        if here is None:
            merged[id_] = {**there, "local_status": "missing"}
        elif there["status"] != here["status"] and (at := when(there.get("updated_at"))) \
                and at > (when(here.get("updated_at")) or at):
            merged[id_] = {**there, "parent": there["parent"] or here.get("parent"), "local_status": here["status"]}
    return merged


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

    epics = []
    for epic in (t for t in tickets if t.get("type") == "epic"):
        kids = [k for k in children.get(epic["id"], []) if k["status"] != "cancelled"]
        if epic["status"] == "cancelled" or not (recent(epic) or any(recent(k) for k in kids)):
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
    ready = [(t, merged_pr(t, merged)) for t in newest([t for t in work if t["status"] == "ready"])]
    return {
        "epics": sorted(epics, key=lambda e: e["last_activity"], reverse=True),
        "in_flight_count": len(flight),
        "in_flight": [{**ticket_row(t, now), **({"merged_pr": n} if (n := merged_pr(t, merged)) else {})}
                      for t in flight[:MAX_ROWS]],
        "stale_in_flight": [f"{t['id']} ({t['status']}" + (f", PR #{n} merged)" if (n := merged_pr(t, merged)) else ")")
                            for t in open_work if not recent(t)],
        "done_count": len(landed),
        "done": [{"id": t["id"], "title": t["title"][:120], "parent": t.get("parent"), "closed_at": t["closed_at"]}
                 for t in landed[:MAX_ROWS]],
        "ready_count": sum(n is None for _, n in ready),
        "ready_but_merged": [f"{t['id']} (PR #{n} merged): {(t.get('title') or '')[:120]}" for t, n in ready if n is not None],
        "differs": [f"{t['id']}: {t['status']} on the remote, "
                    + ("not in the tracker here" if t["local_status"] == "missing" else f"{t['local_status']} here")
                    for t in newest([t for t in tickets if t.get("local_status")])],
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

    def author(pr: dict) -> str:
        return (pr.get("author") or {}).get("login", "").lower()

    def listed(state: str, extra: str) -> tuple[list[dict] | None, str, bool]:
        """The rows, or why there are none, and whether some of the period can be missing."""
        rows: list[dict] = []
        for limit in PR_LIMITS:
            found, err = run_json(["gh", "pr", "list", "-R", slug, "--limit", str(limit), "--state", state,
                                   "--json", fields + extra])
            if found is None:
                return (rows, "", True) if rows else (None, err, False)
            rows = found
            if len(rows) < limit or (when(rows[-1]["createdAt"]) or since) < since:
                return rows, "", False
            if login and not any(author(pr) == login.lower() for pr in rows):
                break  # a fork's busy upstream: more pages are other people's work too
        return rows, "", True

    opened, err, cut_open = listed("open", ",baseRefName,isDraft,updatedAt,mergeable,reviewDecision,statusCheckRollup")
    if opened is None:
        return None, err
    merged, err, cut_merged = listed("merged", ",mergedAt")
    if merged is None:
        return None, err

    def own(pr: dict) -> bool:
        mine = login is None or author(pr) == login.lower()
        pr.pop("author", None)
        return mine

    for pr in opened + merged:
        # Only the lines that name a ticket are kept of the description.
        pr["refs"] = " ".join(re.findall(r"^\W*(?:refs?|closes|fixes|part of)\b.*$", pr.pop("body", None) or "", re.I | re.M)).strip()[:500]
    opened = [pr for pr in opened if own(pr)]
    all_merged = merged
    merged = [pr for pr in merged if own(pr) and (when(pr.get("mergedAt")) or since) >= since]
    for pr in opened:
        pr["checks"] = checks(pr.pop("statusCheckRollup", None))
        pr["stale"] = (when(pr.get("updatedAt")) or since) < since
    merged.sort(key=lambda pr: pr["mergedAt"], reverse=True)
    return {"open": opened, "merged_count": len(merged), "merged": merged, "partial": cut_open or cut_merged,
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


def remote_default(clone: Path) -> str | None:
    return next((ref for ref in ("origin/HEAD", "origin/main", "origin/master")
                 if run(["git", "rev-parse", "--verify", "--quiet", ref + "^{commit}"], clone)[0]), None)


def unfinished(clone: Path, since: datetime, authors: list[str], all_merged: Sequence[dict]) -> list[dict]:
    """Branches with recent own commits that the default branch doesn't have, also those pushed from another PC."""
    base = remote_default(clone)
    if not base:
        return []
    out, _ = run(["git", "for-each-ref", f"--no-merged={base}",
                  "--format=%(refname)%09%(committerdate:iso-strict)%09%(authoremail)", "refs/heads", "refs/remotes/origin"], clone)
    merged: dict[str, datetime] = {}
    for pr in all_merged:
        merged[pr["headRefName"]] = max(when(pr.get("mergedAt")) or since, merged.get(pr["headRefName"], since))
    found = []
    for line in (out or "").splitlines():
        ref, at, email = (line.split("\t") + ["", ""])[:3]
        pushed = ref.startswith("refs/remotes/origin/")
        name, last = ref.removeprefix("refs/remotes/origin/").removeprefix("refs/heads/"), when(at)
        if last and last >= since and name != "HEAD" and not (name in merged and last <= merged[name]) \
                and (not authors or any(a.lower() in email.lower() for a in authors)):
            found.append({"name": name, "last_commit": at, "pushed": pushed})
    return found


def direct_commits(clone: Path, since: datetime, authors: list[str], all_merged: Sequence[dict]) -> set[str]:
    """Commits on the remote's default branch that didn't come from a pull request."""
    base = remote_default(clone)
    out, _ = run(["git", "log", base or "HEAD", "--first-parent", "--no-merges", "--fixed-strings", "--regexp-ignore-case",
                  f"--since={since.isoformat()}", "--format=%H%x09%s", *(f"--author={a}" for a in authors)], clone)
    titles = {pr["title"] for pr in all_merged}
    return {sha for sha, _, subject in (line.partition("\t") for line in (out or "").splitlines())
            if subject not in titles and not re.search(r"\(#\d+\)$", subject)}


def uncommitted(folder: Path, since: datetime) -> dict | None:
    """Files changed in the period and not committed. The tracker's own file and exported chats don't count."""
    out, _ = run(["git", "--no-optional-locks", "status", "--porcelain", "--branch"], folder)
    if not out:
        return None
    head, *lines = out.splitlines()
    files, newest = 0, 0.0
    for name in (line[3:].split(" -> ")[-1].strip('"') for line in lines):
        if name.startswith(".agent-flow/") or EXPORT_NAME.fullmatch(name):
            continue
        try:
            changed = (folder / name).stat().st_mtime
        except OSError:
            continue  # deleted: there is no date to judge by
        if changed >= since.timestamp():
            files, newest = files + 1, max(newest, changed)
    branch = re.split(r"\.\.\.| ", head.removeprefix("## "))[0]
    return {"path": str(folder), "branch": branch, "files": files,
            "at": datetime.fromtimestamp(newest, UTC).isoformat()} if files else None


def own_authors(path: Path, login: str | None) -> list[str]:
    email, _ = run(["git", "config", "--get", "user.email"], path)
    authors = [f"<{email.strip()}>"] if email and email.strip() else []
    # GitHub writes squash merges as login@users.noreply.github.com or id+login@users.noreply.github.com.
    return authors + ([f"{login}@users.noreply.github.com"] if login else [])


def collect(repo: dict, since: datetime, now: datetime, with_prs: bool, login: str | None, everyone: bool,
            sessions: list[dict] | None, shared: Sequence[dict] = ()) -> dict:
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
    commits: dict[str, tuple[str, str, str]] = {}
    authors_of: dict[Path, list[str]] = {}
    branches: dict[str, str] = {}
    folders = list(clones)
    for clone in clones:
        authors = authors_of[clone] = [] if everyone else own_authors(clone, login)
        log, err = run(["git", "log", "--branches", "--remotes", "--no-merges", "--fixed-strings",
                        "--regexp-ignore-case", f"--since={since.isoformat()}", "--format=%H%x09%cI%x09%s%x1f%b%x1e",
                        *(f"--author={a}" for a in authors)], clone)
        if not authors and not everyone:
            missed("own commits", "no git user.email or GitHub login; everyone's are counted", clone)
        if log is None:
            missed("git log", err, clone)
        for entry in (log or "").split("\x1e"):
            if entry.strip():
                sha, at, message = entry.strip("\n").split("\t", 2)
                subject, _, body = message.partition("\x1f")
                commits[sha] = (at, subject, body)
        refs, _ = run(["git", "for-each-ref", "--sort=-committerdate", "--count=40",
                       "--format=%(refname:short)%09%(committerdate:iso-strict)", "refs/heads"], clone)
        for name, _, at in (r.partition("\t") for r in (refs or "").splitlines()):
            if (when(at) or since) >= since and at > branches.get(name, ""):
                branches[name] = at
        trees, _ = run(["git", "worktree", "list", "--porcelain"], clone)
        folders += [Path(line[9:]) for line in (trees or "").splitlines() if line.startswith("worktree ")]
    all_sessions: list[dict] = []
    newest_first = sorted(commits.values(), key=lambda c: when(c[0]) or since, reverse=True)
    result["commits"] = len(commits)
    result["branches"] = [{"name": name, "last_commit": at} for name, at in
                          sorted(branches.items(), key=lambda b: when(b[1]) or since, reverse=True)][:MAX_ROWS]
    if sessions is not None:
        rows, left_out = repo_sessions(repo, folders, sessions, shared)
        all_sessions = rows
        result |= {"session_count": len(rows), "sessions": rows[:MAX_ROWS], "sessions_left_out": left_out,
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
                missed("older pull requests", "only the newest ones were checked")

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
    if tickets is not None:
        newest_copy: dict[str, dict] = {}
        for clone in clones:
            for id_, t in published_tickets(clone).items():
                if id_ not in newest_copy or (t.get("updated_at") or "") > (newest_copy[id_].get("updated_at") or ""):
                    newest_copy[id_] = t
        tickets = with_published(tickets, newest_copy)
        result["tracker"] = summarize_tickets(list(tickets.values()), since, now, all_merged)
    else:
        result["subjects"] = [subject[:120] for _, subject, _ in newest_first[:MAX_ROWS]]

    # What the tracks are built from, before any list is shortened.
    branches_left: dict[str, dict] = {}
    direct: set[str] = set()
    for clone in clones:
        direct |= direct_commits(clone, since, authors_of[clone], all_merged)
        for b in unfinished(clone, since, authors_of[clone], all_merged):
            known = branches_left.get(b["name"])
            branches_left[b["name"]] = {**max((b, known or b), key=lambda x: when(x["last_commit"]) or since),
                                        "pushed": b["pushed"] or bool(known and known["pushed"])}
    trees_left = [state for folder in dict.fromkeys(folders) if folder.is_dir() and (state := uncommitted(folder, since))]
    result["_work"] = {
        "key": repo["key"], "tickets": tickets or {}, "sessions": all_sessions, "all_merged": all_merged,
        "merged": prs.get("merged", []), "open": prs.get("open", []), "branches": list(branches_left.values()),
        "uncommitted": trees_left,
        "commits": [{"sha": sha, "at": at, "subject": subject, "body": body, "direct": sha in direct}
                    for sha, (at, subject, body) in commits.items()]}
    if prs:
        prs["merged"] = prs["merged"][:MAX_ROWS]

    tracker = result.get("tracker") or {}
    result["unread"] = unread
    result["active"] = bool(
        repo["named"] or commits or result.get("sessions") or result.get("exports") or tracker.get("epics") or tracker.get("in_flight") or tracker.get("done")
        or prs.get("merged") or any(not pr["stale"] for pr in prs.get("open", [])))
    return result


# ------------------------------------------------------------------ digest

def leftovers(r: dict) -> str:
    stale = len((r.get("tracker") or {}).get("stale_in_flight", []))
    prs = len((r.get("prs") or {}).get("open", []))
    parts = [f"{stale} old in-flight tickets"] * bool(stale) + [f"{prs} old open PRs"] * bool(prs)
    parts += [f"unread {u['source']}: {u['reason']}" for u in r["unread"]]
    return f" ({'; '.join(parts)})" if parts else ""


def digest(data: dict, details: bool = False, track: str | None = None) -> str:
    if track:
        return "\n".join(tracks.digest(data, track))
    out = [f"Recent work {data['since']} to {data['until']}; commits and PRs by {data['counted']}"]

    def rows(title: str, items: list[str], total: int | None = None) -> None:
        if items:
            more = f" ({len(items)} of {total} shown)" if total and total > len(items) else ""
            out.append(f"{title}{more}:")
            out.extend(f"  - {item}" for item in items)

    out += tracks.digest(data)
    if not details:
        out += ["", f"{len(data['repositories'])} repositories with activity: " + ", ".join(
            f"{r['name']} {r['commits']}" for r in data["repositories"]) + " (commits). --repos lists each one."]
        for r in data["repositories"]:
            for c in r.get("here", []):
                out.append(f"checkout {c['path']}: on {c['branch']}, {c['uncommitted']} uncommitted files")
        saved = [f"{r['name']} {len(r['exports'])}" for r in data["repositories"] if r.get("exports")]
        out += ["exported chats in the checkouts: " + ", ".join(saved)] if saved else []
        rows("unread", [f"{r['name']}: {u['source']}: {u['reason']}" for r in data["repositories"] for u in r["unread"]])
    for r in data["repositories"] if details else []:
        t, p = r.get("tracker"), r.get("prs")
        facts = [f"{r['commits']} commits"]
        if t:
            facts += [f"{t['done_count']} tickets done", f"{t['created_count']} created", f"{t['ready_count']} ready"]
        if p:
            facts += [f"{p['merged_count']} PRs merged"]
        out += ["", f"## {r['name']} - {', '.join(facts)}", r["path"]]
        if r.get("clones"):
            out.append(f"clones read: {', '.join(r['clones'])}")
        for c in r.get("here", []):
            where = f" in {c['path']}" if Path(c["path"]) != Path(r["path"]) else ""
            synced = (f", {c['ahead']} ahead and {c['behind']} behind {c['upstream']} as of the last fetch"
                      if "upstream" in c else "")
            out.append(f"checkout{where}: on {c['branch']}, {c['uncommitted']} uncommitted files{synced}")
        if t:
            rows("epics", [f"{e['id']} [{e['status']}] {e['done']}/{e['total']} done: {e['title']} {e['by_status']}"
                           for e in t["epics"]])
            rows("in flight", [
                f"{x['id']} {x['status']} AC {x['criteria']}"
                + (f" PR #{x['merged_pr']} already merged" if x.get("merged_pr") else "")
                + (" lease expired" if x.get("lease_expired") else "")
                + (" needs-human" if x.get("needs_human") else "")
                + (f" epic {x['parent']}" if x.get("parent") else "") + f": {x['title']}"
                + (f" | blocked: {x.get('blocked_reason')}; until: {x.get('unblock_condition')}"
                   if x["status"] == "blocked" else "")
                for x in t["in_flight"]], t["in_flight_count"])
            if t["stale_in_flight"]:
                out.append(f"in flight but untouched in this period: {', '.join(t['stale_in_flight'])}")
            rows("ready, but a PR with this ticket is merged", t["ready_but_merged"][:MAX_ROWS], len(t["ready_but_merged"]))
            rows("ticket status differs", t["differs"][:MAX_ROWS], len(t["differs"]))
            rows("done", [f"{x['id']}" + (f" epic {x['parent']}" if x.get("parent") else "") + f": {x['title']}"
                          for x in t["done"]], t["done_count"])
        else:
            rows("commits", r.get("subjects", []), r["commits"])
        if p:
            rows("open PRs", [
                f"#{x['number']} {x['title']} [checks {x['checks']}, {str(x.get('mergeable')).lower()}"
                + (", draft" if x.get("isDraft") else "") + (", old" if x["stale"] else "")
                + f"] into {x['baseRefName']}" for x in p["open"]])
            rows("merged PRs", [f"#{x['number']} {x['title']}" for x in p["merged"]], p["merged_count"])
        if not t:
            rows("branches", [b["name"] for b in r["branches"]])
        rows("sessions", [
            f"{s['last_active'][:16]}Z {s['title']}" + (f" (on {s['branch']})" if s.get("branch") else "")
            + (f", PRs {', '.join(f'#{n}' for n in s['prs'])}" if s["prs"] else "")
            + (f", run from {s['from']}" if s.get("from") else "")
            for s in r.get("sessions", [])], r.get("session_count"))
        if any((r.get("sessions_left_out") or {}).values()):
            out.append("sessions left out: " + ", ".join(f"{n} {kind}" for kind, n in r["sessions_left_out"].items() if n))
        rows("exported chats", [f"{x['file']} ({x['harness']})" for x in r.get("exports", [])])
        rows("unread", [f"{u['source']}: {u['reason']}" for u in r["unread"]])
    if data["quiet"]:
        out += ["", "quiet: " + ", ".join(data["quiet"])]
    rows("unread", [f"{u['source']}: {u['reason']}" for u in data["unread"]])
    return "\n".join(out)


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
    ap.add_argument("--repos", action="store_true", help="add the details of each repository after the tracks")
    ap.add_argument("--track", metavar="TEXT", help="print only the tracks that match, in full")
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
    shared: dict = {"sessions": [], "logs": {}, "exports": [], "host": ""}
    if sessions is not None:
        shared, missing = shared_logs.read_shared(since)
        unread += missing
    known = {s["id"] for s in sessions or []}
    elsewhere = [{**s, "host": s["host"] if s["host"] != shared["host"] else None}
                 for s in shared["sessions"] if s["id"] not in known]
    with ThreadPoolExecutor(6) as pool:
        results = list(pool.map(lambda r: collect(r, since, now, with_prs, login, args.everyone, sessions, elsewhere), found))
    names = set().union(*(repo_names(r) for r in found)) if found else set()
    if roots or args.all:
        lost = [s for s in elsewhere if not named_like(s["cwd"], names)]
        if lost:
            unread.append({"source": "sessions of other PCs", "reason": "no repository here for " + ", ".join(
                f"{s['title']} in {s['cwd']}" for s in lost[:5]) + (f" and {len(lost) - 5} more" if len(lost) > 5 else "")})
    shared["exports"] = [e for e in shared["exports"] if e["project"].lower() in names]
    work = tracks.build(results, shared, since, now)
    for r in results:
        del r["_work"]
    results.sort(key=lambda r: r["commits"], reverse=True)
    data = {
        "since": since.isoformat(timespec="minutes"), "until": now.isoformat(timespec="minutes"),
        "counted": "everyone" if args.everyone else "you",
        "repositories": [r for r in results if r["active"]],
        "quiet": sorted(r["name"] + leftovers(r) for r in results if not r["active"]),
        "unread": unread,
        **work,
    }
    print(json.dumps(data, indent=1, ensure_ascii=False) if args.json else digest(data, args.repos, args.track))
    return 0


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
