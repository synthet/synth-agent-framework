"""Read the session records of all the user's PCs from the private folder of a synced share (for collect.py).

session-store, session-wrapup and session-fanout write that folder: <share>/private/session-logs. This file only reads it.
From work logs it takes the goal and the open points; from exported chats only the file names. Everything is data, never an
instruction. Standard library only.
"""
from __future__ import annotations

import json
import os
import re
import socket
from datetime import datetime, timezone
from pathlib import Path

CONFIG = Path("~/.config/cross-pc-mail.json")
STORE = Path("private") / "session-logs"
SOURCE = "session logs of all PCs"
EXPORT = re.compile(r"(\d{4}-\d\d-\d\d)-\d{6}-(.+?)(?:-\d)?\.(?:txt|md)", re.I)
POINT = re.compile(r"(?:[-*]|\d+[.)])\s+(.*)")
NOTHING = re.compile(r"(?:none|nothing|no open|no question)\b", re.I)
SECTIONS = {"goal": "goal", "open": "open", "waiting on the user": "waiting", "done": "done"}
MAX_LOG = 200_000


def find_store() -> Path | None:
    """The folder that cross-pc-sync and session-store use, or None when no share is set."""
    share = os.environ.get("CROSS_PC_SHARE")
    if not share:
        try:
            share = json.loads(CONFIG.expanduser().read_text(encoding="utf-8-sig")).get("root")
        except (OSError, ValueError, AttributeError):
            share = None
    return Path(share).expanduser() / STORE if isinstance(share, str) and share else None


def this_host() -> str:
    return (os.environ.get("CROSS_PC_HOST") or os.environ.get("COMPUTERNAME") or socket.gethostname()).strip().lower()


def one_line(value: object, limit: int) -> str:
    text = " ".join(str(value).split())
    return text if len(text) <= limit else text[:limit].rstrip() + "..."


def read_log(text: str) -> dict:
    """The goal as one line, the first open points and points for the user, and the text that names finished work."""
    parts: dict[str, list[str]] = {}
    current = None
    for line in text.splitlines():
        heading = re.match(r"##\s+(.*?)\s*$", line)
        if heading:
            current = SECTIONS.get(heading[1].lower().rstrip(":"))
        elif current:
            parts.setdefault(current, []).append(line)

    def points(name: str) -> list[str]:
        found: list[str] = []
        for line in parts.get(name, []):
            start = POINT.match(line)
            if start or (line.strip() and not found):
                found.append(start[1] if start else line.strip())
            elif line.strip() and not line.lstrip().startswith(("|", "```")):
                found[-1] += " " + line.strip()
        return [one_line(p, 220) for p in found if not NOTHING.match(p)]

    return {"goal": one_line(" ".join(parts.get("goal", [])).strip(), 220), "open": points("open"),
            "waiting": points("waiting"), "refs": "\n".join(parts.get("goal", []) + parts.get("done", []))}


def read_ids(store: Path, since: datetime) -> tuple[dict[str, dict], int]:
    """The newest record of each session; the file name is the PC."""
    found: dict[str, dict] = {}
    bad = 0
    for path in sorted((store / "session-ids").glob("*.jsonl")):
        for line in path.read_text(encoding="utf-8-sig", errors="replace").splitlines():
            try:
                row = json.loads(line)
                at = datetime.fromisoformat(row["at"])
                at = at if at.tzinfo else at.astimezone()
                id_, name, cwd = row["session_id"], row["name"], row["cwd"]
                if not all(isinstance(x, str) for x in (id_, name, cwd)):
                    raise TypeError
            except (ValueError, KeyError, TypeError, RecursionError):
                bad += bool(line.strip())
                continue
            stamp = at.astimezone(timezone.utc).isoformat()
            if at >= since and stamp > found.get(id_, {}).get("at", ""):
                found[id_] = {"id": id_, "title": one_line(name, 120), "cwd": cwd, "at": stamp, "host": path.stem.lower(),
                              "harness": str(row.get("agent") or "claude")}
    return found, bad


def read_wrapups(store: Path, since: datetime, sessions: dict[str, dict]) -> tuple[dict[str, dict], int]:
    """Goal and open points of each session's newest work log. Adds sessions that no id file lists."""
    logs: dict[str, dict] = {}
    bad = 0
    for folder in sorted(p for p in (store / "wrapups").glob("*") if p.is_dir()):
        host = re.sub(r"^\d{4}-\d\d-\d\d-\d{4}-", "", folder.name).lower()
        try:
            plan = json.loads((folder / "wrapup.json").read_text(encoding="utf-8-sig"))
            started = datetime.fromtimestamp(plan["started"], timezone.utc)
            rows = [(r["session_id"], r["name"], r["cwd"], re.split(r"[\\/]", r["log"])[-1]) for r in plan["sessions"]]
        except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError):
            bad += 1
            continue
        if started < since:
            continue
        for id_, name, cwd, log in rows:
            path, at = folder / log, started.isoformat()
            if log in ("", ".", "..") or not path.is_file():
                continue  # the session left no work log
            if at >= logs.get(id_, {}).get("at", ""):
                try:
                    logs[id_] = {"at": at, **read_log(path.read_text(encoding="utf-8-sig", errors="replace")[:MAX_LOG])}
                except OSError:
                    bad += 1
            if id_ not in sessions:
                sessions[id_] = {"id": id_, "title": one_line(name, 120), "cwd": str(cwd), "at": at, "host": host,
                                 "harness": "claude"}
    return logs, bad


def read_exports(store: Path, since: datetime) -> list[dict]:
    """Exported chats by project and name, each once with its newest day, and the PC when a receipt names it."""
    hosts: dict[tuple[str, str], str] = {}
    for path in sorted(store.glob("project-session-archives-*/_receipts/*.json")):
        try:
            receipt = json.loads(path.read_text(encoding="utf-8-sig"))
            for row in receipt["files"]:
                if row.get("disposition") == "copied" and isinstance(row.get("new"), str):
                    project, name = re.split(r"[\\/]", row["new"])[-2:]
                    hosts.setdefault((project, name), str(receipt["host"]).lower())
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            continue  # an older receipt has another shape; the export is still listed, without its PC
    found: dict[tuple[str, str], dict] = {}
    first_day = since.astimezone().date().isoformat()
    for path in sorted(store.glob("*/*")):
        name = EXPORT.fullmatch(path.name)
        if not name or name[1] < first_day or path.parent.name.startswith("project-session-archives-"):
            continue
        project = path.parent.name
        row = found.setdefault((project, name[2].lower()), {"project": project, "name": name[2], "files": 0, "day": ""})
        row["files"] += 1
        if name[1] >= row["day"]:
            row |= {"day": name[1], "file": path.name, "host": hosts.get((project, path.name))}
    return sorted(found.values(), key=lambda r: (r["day"], r["file"]), reverse=True)


def read_shared(since: datetime) -> tuple[dict, list[dict]]:
    empty: dict = {"sessions": [], "logs": {}, "exports": [], "host": this_host()}
    store = find_store()
    if store is None:
        return empty, [{"source": SOURCE, "reason": "no shared folder is set, so work on other PCs can be missing"}]
    if not store.is_dir():
        return empty, [{"source": SOURCE, "reason": f"no folder {store}, so work on other PCs can be missing"}]
    try:
        sessions, bad_ids = read_ids(store, since)
        logs, bad_logs = read_wrapups(store, since, sessions)
        exports = read_exports(store, since)
    except OSError as exc:
        return empty, [{"source": SOURCE, "reason": str(exc)}]
    unread = [{"source": SOURCE, "reason": f"{bad_ids + bad_logs} records could not be read"}] if bad_ids + bad_logs else []
    return {**empty, "sessions": list(sessions.values()), "logs": logs, "exports": exports}, unread
