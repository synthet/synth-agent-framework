"""Session records that every paired PC keeps in the synced share (agent-ops:session-store writes them).

Read-only. Under <share>/private it reads session-logs only, and there only the recorded session ids, the work logs of
session wrap-ups, and the names of exported chats. An export's text is never opened.
"""
from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path

STORE = Path("private") / "session-logs"
WRAPUP = re.compile(r"(\d{4}-\d\d-\d\d-\d{4})-(.+)")
EXPORT = re.compile(r"(\d{4}-\d\d-\d\d)-\d{6}-(.+)\.(?:txt|md)")
NOT_PROJECTS = ("wrapups", "session-ids", "project-session-archives-")
WAITING = re.compile(r"waiting (?:on|for) (?:the )?(?:user|you|owner)", re.I)
NOTHING = re.compile(r"(?:nothing|none|no one|n/a)\b", re.I)
ITEM = re.compile(r"(?:[-*]|\d+[.)])\s+(.*)")
MAX_LOG = 200_000


def find_store() -> tuple[Path | None, list[dict]]:
    """The store in the share that cross-pc:sync uses. Most setups have none, and that is not a gap."""
    share = os.environ.get("CROSS_PC_SHARE")
    if not share:
        try:
            config = json.loads((Path.home() / ".config" / "cross-pc-mail.json").read_text(encoding="utf-8-sig"))
            share = config.get("root") if isinstance(config, dict) else None
        except (OSError, ValueError):
            share = None
    if not isinstance(share, str) or not share:
        return None, []
    root = Path(share).expanduser()
    if not root.is_dir():
        return None, [{"source": "session records of other PCs", "reason": "the synced share is not reachable"}]
    return (root / STORE if (root / STORE).is_dir() else None), []


def project(folder: str) -> str:
    """The checkout's folder name for a path of any PC. <repository>.worktrees/<name> counts as the repository."""
    parts = [p for p in re.split(r"[\\/]+", folder) if p]
    for part in parts:
        if part.lower().endswith(".worktrees"):
            return part[: -len(".worktrees")].lower()
    return parts[-1].lower() if parts else ""


def sections(log: str) -> dict[str, list[str]]:
    """The goal, the open items and what waits on the user, as the log's own headings divide them."""
    found: dict[str, list[str]] = {"goal": [], "done": [], "open": [], "waiting": []}
    into = None
    for raw in log.splitlines():
        line = raw.strip()
        if line.startswith("#"):
            name = line.lstrip("# ").lower()
            into = ("waiting" if WAITING.match(name) else
                    next((key for key in ("goal", "done", "open") if re.match(rf"{key}\b", name)), None))
        elif into and line:
            item = ITEM.match(line)
            # Only a list's top level starts an item; what is indented under it belongs to it.
            if item and not raw[:1].isspace():
                found[into].append(item[1])
            elif found[into]:
                found[into][-1] += " " + line
            else:
                found[into].append(line)
    found["waiting"] = [x for x in found["waiting"] if not NOTHING.match(x)]
    found["open"] = [x for x in found["open"] if not NOTHING.match(x)]
    return found


def stamp(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    for shape in ("%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%d-%H%M"):
        try:
            return datetime.strptime(value, shape).astimezone(timezone.utc)
        except ValueError:
            continue
    return None


def read_ids(store: Path, since: datetime) -> dict[str, dict]:
    found: dict[str, dict] = {}
    for path in sorted((store / "session-ids").glob("*.jsonl")):
        for line in path.read_text(encoding="utf-8-sig", errors="replace").split("\n"):
            try:
                row = json.loads(line)
            except (ValueError, RecursionError):
                continue
            if not isinstance(row, dict) or not isinstance(row.get("session_id"), str):
                continue
            at = stamp(row.get("at"))
            known = found.get(row["session_id"])
            if at and at >= since and not (known and known["at"] > at.isoformat()):  # the newest record, whatever its file
                found[row["session_id"]] = {
                    "id": row["session_id"], "title": str(row.get("name") or "")[:120], "host": path.stem.lower(),
                    "harness": str(row.get("agent") or "claude"), "cwd": str(row.get("cwd") or ""), "at": at.isoformat()}
    return found


def read_wrapups(store: Path, since: datetime, found: dict[str, dict]) -> int:
    """Add the newest work log of each session. Returns how many could not be read."""
    unread = 0
    folders = [(m, p) for p in (store / "wrapups").glob("*") if (m := WRAPUP.fullmatch(p.name)) and p.is_dir()]
    for match, folder in sorted(folders, key=lambda pair: pair[1].name):  # the newest comes last and wins
        at = stamp(match[1])
        if at is None or at < since:
            continue
        try:
            listed = json.loads((folder / "wrapup.json").read_text(encoding="utf-8-sig"))["sessions"]
        except (OSError, ValueError, KeyError, TypeError):
            unread += 1
            continue
        for row in listed if isinstance(listed, list) else []:
            if not isinstance(row, dict) or not isinstance(row.get("session_id"), str):
                continue
            entry = found.setdefault(row["session_id"], {
                "id": row["session_id"], "title": "", "host": match[2].lower(), "harness": "claude", "cwd": "", "at": ""})
            entry["at"] = max(entry["at"], at.isoformat())
            entry["title"] = entry["title"] or str(row.get("name") or "")[:120]
            entry["cwd"] = entry["cwd"] or str(row.get("cwd") or "")
            name = re.split(r"[\\/]", str(row.get("log") or ""))[-1]
            log = folder / name
            if not name.endswith(".md") or not log.is_file():
                continue
            try:
                with log.open(encoding="utf-8-sig", errors="replace") as handle:
                    entry["log"] = {"at": at.isoformat(), **sections(handle.read(MAX_LOG))}
            except OSError:
                unread += 1
    return unread


def read_exports(store: Path, since: datetime) -> dict[str, list[str]]:
    """The names of the chats exported in the period, by project folder."""
    found: dict[str, list[str]] = {}
    for folder in sorted(p for p in store.iterdir() if p.is_dir() and not p.name.startswith(NOT_PROJECTS)):
        names = [m for p in folder.iterdir() if (m := EXPORT.fullmatch(p.name))]
        recent = sorted({f"{m[1]} {m[2]}" for m in names if m[1] >= since.date().isoformat()}, reverse=True)
        if recent:
            found[folder.name.lower()] = recent
    return found


def read(since: datetime) -> tuple[list[dict], dict[str, list[str]], list[dict]]:
    """(sessions recorded in the period, exported chats by project, what could not be read)"""
    store, unread = find_store()
    if store is None:
        return [], {}, unread
    try:
        found = read_ids(store, since)
        failed = read_wrapups(store, since, found)
        exports = read_exports(store, since)
    except OSError as exc:
        return [], {}, [{"source": "session records of other PCs", "reason": str(exc)[:200]}]
    if failed:
        unread.append({"source": "session records of other PCs", "reason": f"{failed} wrap-up files could not be read"})
    return list(found.values()), exports, unread
