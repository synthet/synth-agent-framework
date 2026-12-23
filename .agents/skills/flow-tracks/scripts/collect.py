#!/usr/bin/env python3
"""Collect recent work in a project (for /flow-tracks) and group it into development tracks.

By default it covers the repository you are in, from any subfolder or worktree. In a folder that isn't a
repository it covers the repositories directly under it. `--all`, `--root` and `--repo` choose others.

tracks.py builds the tracks from epics, tickets, pull requests, unfinished branches and sessions; shared.py adds the
sessions other paired PCs recorded in the synced share. With one repository the digest also lists what it holds;
`--details` does that for several, and `--track <key>` prints one track in full.

Read-only. It runs `git` queries, `gh` reads and `agent-flow list`, and prints a digest (or `--json`) to
stdout. It never fetches, and it uses no `agent-flow` command that changes a tracker (`ready` expires
leases, so it isn't used). Worktrees, clones and renamed remotes of one repository are reported once.
Sessions come from Claude Code and Codex: only titles, dates, branches, folders and linked PRs are
read, never the conversation. Scripted and untitled sessions are only counted. Chats exported to the checkout's root folder are listed by file name.
Commits and PRs count only when they are the user's own, so a fork doesn't report its upstream's work;
`--everyone` lifts that. A source that can't be read is listed under "unread", so a gap is never mistaken
for "nothing happened".

Standard library only.

Examples
  python3 collect.py                          # the current project or workspace folder
  python3 collect.py --all                    # plus every registered agent-flow project
  python3 collect.py --root ~/src --days 14   # every repository directly under ~/src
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
from typing import Callable, Iterator, Sequence

sys.path.insert(0, str(Path(__file__).resolve().parent))  # the two modules beside this file
import shared  # noqa: E402
import tracks  # noqa: E402

UTC = timezone.utc
IN_FLIGHT = ("claimed", "in_progress", "review", "blocked")
MAX_ROWS = 15
PR_LIMIT = 100
PR_LIMIT_MAX = 600
STATUS_TIMEOUT = 40
# In a partial clone git downloads a missing file by itself. Older versions only know the second setting.
OFFLINE = {"GIT_NO_LAZY_FETCH": "1", "GIT_ALLOW_PROTOCOL": "none", "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C"}
DIGEST_SIZE = 28_500  # characters; an agent sees about 30,000 of one result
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
            env={**os.environ, **OFFLINE} if args[0] == "git" else None,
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
        # The name the user gave wins over the agent's name, and both over the generated title.
        title = next((name for kind, field in (("custom-title", "customTitle"), ("agent-name", "agentName"), ("ai-title", "aiTitle"))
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


def row_age(t: dict) -> tuple[int, str]:
    version, at = t.get("version"), t.get("updated_at")
    return version if isinstance(version, int) else 0, at if isinstance(at, str) else ""


def published(lines: str | None) -> dict[str, dict]:
    """The tickets in a tracker file, in the shape `agent-flow list` gives them."""
    found: dict[str, dict] = {}
    for line in (lines or "").split("\n"):  # splitlines() would also cut inside a title that holds U+2028
        try:
            t = json.loads(line)
            if t["id"] in found and row_age(t) < row_age(found[t["id"]]):
                continue  # git merges this file by keeping the lines of both sides, so a ticket can have two
            criteria = t.get("acceptance") or []
            found[t["id"]] = {
                **{k: v for k, v in t.items() if k not in ("acceptance", "comments", "body")},
                "parent": next((d["id"] for d in t.get("deps") or [] if d.get("kind") == "parent"), None),
                "ac_total": len(criteria), "ac_verified": sum(c.get("verdict") == "Verified" for c in criteria)}
        except (ValueError, KeyError, TypeError, AttributeError):
            continue
    return found


def newer_of(local: dict[str, dict], remote: dict[str, dict]) -> dict[str, dict]:
    """The local tickets, each replaced by its published copy when that one was updated later (on another PC, usually)."""
    merged = dict(local)
    for id_, t in remote.items():
        mine = local.get(id_)
        if mine is None:
            merged[id_] = {**t, "local_status": "missing"}
        elif (when(t.get("updated_at")) or datetime.min.replace(tzinfo=UTC)) > (
                when(mine.get("updated_at")) or datetime.min.replace(tzinfo=UTC)):
            merged[id_] = {**mine, **t, **({"local_status": mine["status"]} if mine["status"] != t.get("status") else {})}
    return merged


def summarize_tickets(tickets: list[dict], since: datetime, now: datetime, merged: Sequence[dict] = ()) -> dict:
    def recent(t: dict, field: str = "updated_at") -> bool:
        at = when(t.get(field))
        return at is not None and at >= since

    def newest(rows: list[dict], field: str = "updated_at") -> list[dict]:
        return sorted(rows, key=lambda t: t.get(field) or "", reverse=True)

    landed_in = tracks.Ids({t["id"].lower(): t for t in tickets}).merged(list(merged))

    def merged_pr(t: dict) -> int | None:
        return landed_in.get(t["id"].lower())

    children: dict[str, list[dict]] = {}
    for t in tickets:
        if t.get("parent"):
            children.setdefault(t["parent"], []).append(t)

    epics = []
    for epic in (t for t in tickets if t.get("type") == "epic"):
        kids = [k for k in children.get(epic["id"], []) if k["status"] != "cancelled"]
        # Editing or importing backlog tickets doesn't make an idle epic active; work on a ticket does.
        if epic["status"] == "cancelled" or not (recent(epic, "created_at") or any(
                recent(k) for k in kids if k["status"] in (*IN_FLIGHT, "done"))):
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
    ready = [t for t in work if t["status"] == "ready"]
    ready_merged = {t["id"]: n for t in ready if (n := merged_pr(t))}
    return {
        "epics": sorted(epics, key=lambda e: e["last_activity"], reverse=True),
        "in_flight_count": len(flight),
        "in_flight": [{**ticket_row(t, now), **({"merged_pr": n} if (n := merged_pr(t)) else {})}
                      for t in flight[:MAX_ROWS]],
        "stale_in_flight": [f"{t['id']} ({t['status']}" + (f", PR #{n} merged)" if (n := merged_pr(t)) else ")")
                            for t in open_work if not recent(t)],
        "done_count": len(landed),
        "done": [{"id": t["id"], "title": t["title"][:120], "parent": t.get("parent"), "closed_at": t["closed_at"]}
                 for t in landed[:MAX_ROWS]],
        "ready_count": len(ready) - len(ready_merged),
        "_ready": {t["id"].lower(): t["id"] for t in ready if t["id"] not in ready_merged},
        "ready_but_merged": [f"{id_} (PR #{n})" for id_, n in ready_merged.items()],
        "newer_elsewhere": [f"{t['id']} {t['local_status']} here, {t['status']} on the remote" for t in newest(tickets)
                            if t.get("local_status") and (t["local_status"] != "missing" or recent(t))],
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
    asked = (("open", fields + ",baseRefName,isDraft,updatedAt,mergeable,reviewDecision,statusCheckRollup"),
             ("merged", fields + ",mergedAt,headRefOid"))
    partial = False

    def listed(state: str, wanted: str) -> tuple[list[dict] | None, str]:
        nonlocal partial
        for limit in (PR_LIMIT, PR_LIMIT_MAX):
            rows, err = run_json(["gh", "pr", "list", "-R", slug, "--limit", str(limit), "--state", state, "--json", wanted])
            if rows is None:
                return None, err
            if len(rows) < limit or (when(rows[-1]["createdAt"]) or since) < since:
                return rows, ""
        partial = True
        return rows, ""

    opened, err = listed(*asked[0])
    if opened is None:
        return None, err
    merged, err = listed(*asked[1])
    if merged is None:
        return None, err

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


def not_cloned(known: set[str], since: datetime) -> tuple[list[dict], list[dict]]:
    """The user's pull requests in repositories without a checkout here, with the tickets those repositories publish."""
    fields = "number,title,body,url,state,isDraft,closedAt,updatedAt,repository"
    rows, err = run_json(["gh", "search", "prs", "--author", "@me", "--updated", f">={since.date().isoformat()}",
                          "--limit", "1000", "--json", fields])
    if rows is None:
        return [], [{"source": "pull requests in repositories without a checkout", "reason": err}]
    found: dict[str, dict] = {}
    for pr in rows:
        slug = pr["repository"]["nameWithOwner"]
        state, closed = pr["state"].lower(), when(pr.get("closedAt"))
        if f"github.com/{slug}".lower() in known or not (state == "open" or (state == "merged" and closed and closed >= since)):
            continue
        name = slug.rpartition("/")[2]
        repo = found.setdefault(slug, {"name": name, "slug": slug, "keys": {f"github.com/{slug}".lower()},
                                       "folders": [name.lower()], "tickets": {}, "prs": [], "branches": [], "direct": []})
        repo["prs"].append({k: pr.get(k) for k in ("number", "title", "body", "url", "isDraft", "updatedAt")}
                           | ({"mergedAt": pr["closedAt"]} if state == "merged" else {"checks": "unknown", "stale": False}))
    with ThreadPoolExecutor(8) as pool:
        files = pool.map(lambda slug: run(["gh", "api", f"repos/{slug}/contents/{SNAPSHOT}",
                                           "-H", "Accept: application/vnd.github.raw"])[0], found)
        for repo, lines in zip(found.values(), files):
            repo["tickets"] = published(lines)
    return list(found.values()), []


def default_ref(clone: Path) -> str:
    """The branch that finished work ends up on, as this clone last saw it; "" in a repository without one."""
    head, _ = run(["git", "symbolic-ref", "--short", "refs/remotes/origin/HEAD"], clone)
    refs, _ = run(["git", "for-each-ref", "--format=%(refname:short)", "refs/heads", "refs/remotes/origin"], clone)
    known = set((refs or "").split())
    return next((r for r in ((head or "").strip(), "origin/main", "origin/master", "main", "master") if r in known), "")


def uncommitted(tree: Path, since: datetime) -> tuple[int, str, str]:
    """How many files of a working tree have uncommitted changes, when the newest one changed ("" if not in the period),
    and why it couldn't be read. The tracker file and exported chats aren't development work."""
    # In an old worktree git compares every file again, which can take many seconds.
    out, err = run(["git", "--no-optional-locks", "status", "--porcelain=v1", "-z"], tree, STATUS_TIMEOUT)
    if out is None:
        return 0, "", err
    entries, names = iter(out.split("\0")), []
    for entry in entries:
        if len(entry) > 3:
            names.append(entry[3:])
            if entry[0] in "RC":
                next(entries, None)  # the old name of a renamed file
    names = [n for n in names if n not in (SNAPSHOT, ".agent-flow/") and not EXPORT_NAME.fullmatch(n) and not n.endswith(".stackdump")]
    newest = 0.0
    for name in names[:300]:
        try:
            newest = max(newest, (tree / name).stat().st_mtime)
        except OSError:  # deleted: its folder says when
            folder = next((p for p in (tree / name).parents if p.is_dir()), tree)
            newest = max(newest, folder.stat().st_mtime)
    return len(names), datetime.fromtimestamp(newest, UTC).isoformat() if newest >= since.timestamp() else "", ""


def unfinished(clone: Path, base: str, since: datetime, authors: list[str], merged: Sequence[dict],
               missed: Callable[[str, str, Path], None]) -> list[dict]:
    """Branches with commits that aren't on the default branch, and working trees with uncommitted changes. A branch
    whose pull request was merged is finished, also after a squash, unless it got commits later."""
    merged_at = {pr["headRefName"]: (pr["number"], when(pr.get("mergedAt")), pr.get("headRefOid")) for pr in reversed(merged)}
    rows: dict[str, dict] = {}
    refs, _ = run(["git", "for-each-ref", f"--no-merged={base}", "--sort=-committerdate",
                   "--format=%(refname)%09%(committerdate:iso-strict)%09%(authoremail)%09%(objectname)", "refs/heads", "refs/remotes/origin"],
                  clone) if base else ("", "")
    if not base and run(["git", "for-each-ref", "--count=1", "refs/heads"], clone)[0]:
        missed("unfinished branches", "no origin/HEAD, main or master to compare them with", clone)
    for ref, at, email, tip in (line.split("\t") for line in (refs or "").splitlines()):
        remote = ref.startswith("refs/remotes/origin/")
        name = ref.removeprefix("refs/remotes/origin/" if remote else "refs/heads/")
        moment = when(at)
        if name == "HEAD" or not moment or moment < since or (remote and name in rows):
            continue
        if remote and authors and not any(a.strip("<>").lower() in email.lower() for a in authors):
            continue
        number, closed, head = merged_at.get(name, (None, None, None))
        more = beyond(clone, ref, base, head) if closed else None
        if closed and (moment <= closed if more is None else not more):
            continue
        ahead, _ = run(["git", "rev-list", "--count", f"{base}..{ref}"], clone)
        pushed, _ = run(["git", "rev-list", "--count", ref, "--not", "--remotes"], clone)
        if name in rows and not int(pushed or 0):
            continue  # the remote branch is newer and holds all of the local one
        rows[name] = {"name": name, "last": moment.astimezone(UTC).isoformat(), "ahead": more or int(ahead or 0),
                      "unpushed": 0 if remote else int(pushed or 0), "uncommitted": 0, "remote": remote, "tip": tip}
        if closed:
            rows[name]["note"] = f"committed after PR #{number} was merged" if moment > closed else f"not in PR #{number}, which is merged"
    trees, _ = run(["git", "worktree", "list", "--porcelain"], clone)
    listed = [dict(line.partition(" ")[::2] for line in block.splitlines()) for block in (trees or "").split("\n\n")]
    listed = [facts for facts in listed if "worktree" in facts and Path(facts["worktree"]).is_dir()]
    with ThreadPoolExecutor(4) as pool:
        states = list(pool.map(lambda facts: uncommitted(Path(facts["worktree"]), since), listed))
    for facts, (count, at, err) in zip(listed, states):
        if err:
            missed(f"uncommitted files of {facts['worktree']}", err, clone)
        name = facts.get("branch", "").removeprefix("refs/heads/")
        if not name and "HEAD" in facts:
            # No branch holds the commits made here, so each such worktree is a row of its own.
            name = f"detached HEAD in {Path(facts['worktree']).name}"
            name += f" ({facts['worktree']})" if name in rows else ""
            if row := detached(clone, base, facts["HEAD"], since, merged):
                rows[name] = {"name": name, **row}
        if at:
            row = rows.setdefault(name, {"name": name, "last": at, "ahead": 0, "unpushed": 0, "tip": facts.get("HEAD", "")})
            row |= {"uncommitted": count, "folder": facts["worktree"], "last": max(row["last"], at), "remote": False}
    return list(rows.values())


def detached(clone: Path, base: str, tip: str, since: datetime, merged: Sequence[dict]) -> dict | None:
    """The commits only a detached worktree holds. None when a branch, the remote or a merged pull request has them."""
    own, _ = run(["git", "rev-list", "--count", tip, "--not", "--branches", "--remotes", "--tags"], clone)
    at, _ = run(["git", "log", "-1", "--format=%cI", tip], clone)
    moment = when((at or "").strip())
    if not int(own or 0) or not moment or moment < since or any(pr.get("headRefOid") == tip for pr in merged):
        return None
    ahead, _ = run(["git", "rev-list", "--count", tip, *(["--not", base] if base else [])], clone)
    return {"last": moment.astimezone(UTC).isoformat(), "ahead": int(ahead or 0), "unpushed": int(own), "uncommitted": 0,
            "remote": False, "tip": tip}


def across_clones(found: list[dict]) -> list[dict]:
    """The rows of several clones, where a branch can have the same name but other work. A row is left out only when
    another one of that name holds all its commits and it has no uncommitted files."""
    def holds(row: dict, other: dict) -> bool:
        return row["tip"] == other["tip"] or run(
            ["git", "merge-base", "--is-ancestor", other["tip"], row["tip"]], Path(row["clone"]))[0] is not None

    rows: list[dict] = []
    for name in dict.fromkeys(b["name"] for b in found):
        keep = sorted((b for b in found if b["name"] == name), key=lambda b: (bool(b["uncommitted"]), not b["remote"], b["last"]))
        for b in list(keep):  # the least telling one first
            if not b["uncommitted"] and any(holds(o, b) for o in keep if o is not b):
                keep.remove(b)
        rows += keep if len(keep) > 1 else [{k: v for k, v in b.items() if k != "clone"} for b in keep]
    return rows


def beyond(clone: Path, ref: str, base: str, head: str) -> int | None:
    """How many commits of a branch a merged pull request did not have, by its last commit. None when that isn't here."""
    if not head or run(["git", "cat-file", "-e", head + "^{commit}"], clone)[0] is None:
        return None
    # A rebased commit is the same change. Comparing changes needs file contents, which a partial clone may lack.
    for same in (["--cherry-pick"], []):
        count, _ = run(["git", "rev-list", "--count", *same, "--right-only", f"{head}...{ref}", f"^{base}"], clone)
        if count is not None:
            return int(count)
    return None


def direct_commits(clone: Path, base: str, since: datetime, authors: list[str], merged: Sequence[dict]) -> dict[str, str]:
    """Commits made on the default branch itself: neither merged nor squashed from a pull request."""
    if not base:
        return {}
    log, _ = run(["git", "log", base, "--first-parent", "--no-merges", "--fixed-strings", "--regexp-ignore-case",
                  f"--since={since.isoformat()}", "--format=%H%x09%s", *(f"--author={a}" for a in authors)], clone)
    titles = {pr["title"] for pr in merged}
    rows = (line.split("\t", 1) for line in (log or "").splitlines())
    return {sha: subject for sha, subject in rows if not re.search(r"\(#\d+\)", subject) and subject not in titles}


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
    for clone in clones:
        authors = [] if everyone else own_authors(clone, login)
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
        result["_sessions"] = {r["id"] for r in rows} | {
            s["id"] for s in sessions if not s["scripted"] and any(
                inside(p, folder) for f in s["folders"] for folder in folders for p in (f["path"], without_worktree(f["path"])))}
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
                missed("older pull requests", f"only the newest {PR_LIMIT_MAX} were checked")

    tickets: dict[str, dict] | None = None
    for clone in (c for c in clones if (c / ".agent-flow").is_dir()):
        listed, err = run_json(["agent-flow", "list", "--all", "--limit", "100000", "--json", "-C", str(clone)], clone)
        if listed is None:
            missed("tracker", err, clone)
            continue
        tickets = tickets or {}
        for t in listed:
            known = tickets.get(t["id"])
            if not known or row_age(t) > row_age(known):
                tickets[t["id"]] = t
    unmerged: list[dict] = []
    direct: dict[str, str] = {}
    for clone in clones:
        base = default_ref(clone)
        authors = [] if everyone else own_authors(clone, login)
        unmerged += [{**row, "clone": str(clone)} for row in unfinished(clone, base, since, authors, all_merged, missed)]
        direct |= direct_commits(clone, base, since, authors, all_merged)
        if tickets is not None and base.startswith("origin/"):
            lines, err = run(["git", "show", f"{base}:{SNAPSHOT}"], clone)
            if lines is None and "does not exist in" not in err and "exists on disk, but not in" not in err:
                missed("published tracker", err, clone)
            tickets = newer_of(tickets, published(lines))
    result["unfinished"] = sorted(across_clones(unmerged), key=lambda b: b["last"], reverse=True)
    landed_in = tracks.Ids({i.lower(): t for i, t in (tickets or {}).items()}).merged(all_merged)
    numbered = {i: n for i, t in (tickets or {}).items() if t["status"] in (*IN_FLIGHT, "ready") and (n := landed_in.get(i.lower()))}
    result["_raw"] = {
        "name": result["name"], "keys": repo["keys"], "folders": [c.name.lower() for c in clones],
        "tickets": {i: {**t, **({"merged_pr": numbered[i]} if i in numbered else {})} for i, t in (tickets or {}).items()},
        "prs": [dict(pr) for pr in prs.get("open", []) + prs.get("merged", [])], "branches": result["unfinished"],
        "direct": list(direct.values()),
    }
    for pr in prs.get("open", []) + prs.get("merged", []):
        pr.pop("body", None)
    if prs:
        prs["merged"] = prs["merged"][:MAX_ROWS]

    if tickets is not None:
        result["tracker"] = summarize_tickets(list(tickets.values()), since, now, all_merged)
    else:
        result["subjects"] = [subject[:120] for _, subject in newest_first[:MAX_ROWS]]

    tracker = result.get("tracker") or {}
    result["unread"] = unread
    result["active"] = bool(
        repo["named"] or commits or result.get("sessions") or result.get("exports") or tracker.get("epics") or tracker.get("in_flight") or tracker.get("done")
        or prs.get("merged") or result["unfinished"] or any(not pr["stale"] for pr in prs.get("open", [])))
    return result


# ------------------------------------------------------------------ digest

def leftovers(r: dict) -> str:
    stale = len((r.get("tracker") or {}).get("stale_in_flight", []))
    prs = len((r.get("prs") or {}).get("open", []))
    parts = [f"{stale} old in-flight tickets"] * bool(stale) + [f"{prs} old open PRs"] * bool(prs)
    parts += [f"unread {u['source']}: {u['reason']}" for u in r["unread"]]
    return f" ({'; '.join(parts)})" if parts else ""


def unread_lines(data: dict) -> list[str]:
    same: dict[tuple, list[str]] = {}  # one cause, such as GitHub's hourly limit, often hits many repositories
    for r in data["repositories"]:
        for u in r["unread"]:
            same.setdefault((u["source"], u["reason"]), []).append(r["name"])
    found = [f"{', '.join(names)}: {source}: {reason}" for (source, reason), names in same.items()]
    found += [f"{u['source']}: {u['reason']}" for u in data["unread"]]
    return ["unread, so what it holds is missing here:", *(f"  - {line}" for line in found)] if found else []


def digest(data: dict, details: bool) -> str:
    """The most detailed digest that still fits one tool result. Tracks are shortened, never left out."""
    for level in tracks.LEVELS:
        text = written(data, details, level)
        if len(text) <= DIGEST_SIZE:
            break
    return text


def written(data: dict, details: bool, level: tuple[int, int, int]) -> str:
    out = [f"Recent work {data['since']} to {data['until']}; commits and PRs by {data['counted']}", *unread_lines(data)]
    out += tracks.render(data, data["elsewhere"], level)
    out += ["", "# Repositories" + ("" if details else " (--details lists what each one holds)")]

    def rows(title: str, items: list[str], total: int | None = None) -> None:
        if items:
            more = f" ({len(items)} of {total} shown)" if total and total > len(items) else ""
            out.append(f"{title}{more}:")
            out.extend(f"  - {item}" for item in items)

    short: list[str] = []
    notes: list[str] = []
    newer: list[str] = []
    for r in data["repositories"]:
        t, p = r.get("tracker"), r.get("prs")
        facts = [f"{r['commits']} commits"]
        if t:
            facts += [f"{t['done_count']} tickets done", f"{t['created_count']} created", f"{t['ready_count']} ready"]
        if p:
            facts += [f"{p['merged_count']} PRs merged"]
        if not details:
            folder = f" in {r['path']}" if Path(r["path"]).name.lower() != r["name"].lower() else ""
            short.append(f"{r['name']}{folder} {r['commits']} commits" + (f", {t['ready_count']} ready" if t and t["ready_count"] else ""))
            if t and t["ready_but_merged"]:
                notes.append(f"- {r['name']}, ready but already merged: {', '.join(t['ready_but_merged'])}")
            if t and t["newer_elsewhere"]:
                newer.append(f"{r['name']} {len(t['newer_elsewhere'])}")
            continue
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
            rows("ready but already merged", t["ready_but_merged"])
            rows("newer in the published tracker", t["newer_elsewhere"][:MAX_ROWS], len(t["newer_elsewhere"]))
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
    out += ["; ".join(short)] * bool(short) + notes
    if newer:
        out.append("tickets newer in the published tracker than here: " + ", ".join(newer))
    if data["not_cloned"]:
        out.append("no checkout here: " + ", ".join(
            f"{r['name']} {r['merged']} PRs merged" + (f", {r['open']} open" if r["open"] else "") for r in data["not_cloned"]))
    if data["quiet"]:
        out += ["", "quiet: " + ", ".join(data["quiet"])]
    return "\n".join(out)


def all_sessions(local: list[dict], recorded: list[dict], results: list[dict], raw: list[dict], wide: bool) -> list[dict]:
    """This PC's sessions and the ones recorded in the share, once each, with the repository they belong to."""
    home = {id_: r["name"] for r in reversed(results) for id_ in r.pop("_sessions", ())}
    by_folder = {name: r["name"] for r in reversed(raw) for name in (r["name"].lower(), *r["folders"])}
    found = {}
    for s in (s for s in local if not s["scripted"]):
        found[s["id"]] = {"id": s["id"], "title": s["title"], "at": s["folders"][0]["at"], "prs": sorted(s["prs"]),
                          "branches": [f["branch"] for f in s["folders"] if f["branch"]], "repo": home.get(s["id"]),
                          "outside": shared.project(s["folders"][0]["path"]) if wide and s["title"] else None}
    for s in recorded:
        if mine := found.get(s["id"]):
            found[s["id"]] = {**mine, "title": mine["title"] or s["title"], **({"log": s["log"]} if "log" in s else {})}
        else:
            folder = shared.project(s["cwd"])
            found[s["id"]] = {**s, "repo": by_folder.get(folder), "outside": folder if wide else None}
    return list(found.values())


def merged_elsewhere(results: list[dict], raw: list[dict]) -> None:
    """A ticket can be done in a pull request of another repository than its tracker's: then it isn't ready either."""
    trackers = [r["tracker"] for r in results if r.get("tracker")]
    ids = tracks.Ids({i: {} for t in trackers for i in t["_ready"]})
    landed = [(r["name"], ids.merged([pr for pr in r["prs"] if pr.get("mergedAt")])) for r in raw]
    for t in trackers:
        for low, id_ in t.pop("_ready").items():
            if where := next((f"{name}#{found[low]}" for name, found in landed if low in found), None):
                t["ready_count"] -= 1
                t["ready_but_merged"].append(f"{id_} (PR {where})")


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
    ap.add_argument("--details", action="store_true", help="also list what each repository holds (the default for one)")
    ap.add_argument("--track", action="append", default=[], metavar="TEXT",
                    help="print a track in full: its key, a ticket id, a repository or words from its title (repeatable)")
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
    recorded, chats, missing = shared.read(since) if not args.no_sessions else ([], {}, [])
    unread += missing
    raw = [r.pop("_raw") for r in results]
    wide = bool(args.all or roots)  # one project's recap says nothing about the others
    others, missing = not_cloned({k for r in raw for k in r["keys"]}, since) if wide and login else ([], [])
    unread += missing
    merged_elsewhere(results, raw + others)
    grouped = tracks.Builder(raw + others, all_sessions(sessions or [], recorded, results, raw + others, wide), since, now).build()
    folders = {name for r in raw + others for name in (*r["folders"], r["name"].lower())}
    data = {
        "since": since.isoformat(timespec="minutes"), "until": now.isoformat(timespec="minutes"),
        "counted": "everyone" if args.everyone else "you",
        "repositories": [r for r in results if r["active"]],
        "quiet": sorted(r["name"] + leftovers(r) for r in results if not r["active"]),
        "not_cloned": [{"name": r["name"], "repository": r["slug"], "merged": sum(bool(pr.get("mergedAt")) for pr in r["prs"]),
                        "open": sum(not pr.get("mergedAt") for pr in r["prs"])} for r in others],
        "unread": unread, **grouped,
        "elsewhere": [{"project": name, "chats": names} for name, names in chats.items() if wide and name not in folders],
    }
    if args.track:
        found = {t["key"]: t for text in args.track for t in tracks.matching(data, text)}
        missing = [text for text in args.track if not tracks.matching(data, text)]
        if args.json:
            print(json.dumps(list(found.values()), indent=1, ensure_ascii=False))
        else:
            blocks = ["\n".join(tracks.track_lines(t, full=True)) for t in found.values()]
            blocks += [f"no track matches {text!r}" for text in missing] + ["\n".join(unread_lines(data))]
            print("\n\n".join(filter(None, blocks)))
        return 1 if missing else 0
    print(json.dumps(data, indent=1, ensure_ascii=False) if args.json else
          digest(data, args.details or len(data["repositories"]) == 1))
    return 0


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
