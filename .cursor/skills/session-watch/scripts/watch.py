#!/usr/bin/env python3
"""Watch the Claude Code sessions on this PC and say which one waits on a question.

  status [--json]   one row per live interactive session: name, state, what it waits for, age, folder
  wait [--timeout S] [--interval S]
                    block until a session newly starts waiting, then print its row as JSON
  user-idle [--seconds N]
                    exit 0 when nobody has used the keyboard or mouse for N seconds (default 10), else 5;
                    run it before any click so the orchestrator never takes the screen from the user

Run state and identity come from Claude Code's own session files (~/.claude/sessions/<pid>.json), never from
the screen. Only a "waiting" session is a candidate: a busy session whose output prints "1/2/3" or old "yes/no"
text is not a question. This script reads files and never sends input to any session.
Exit 0: done. Exit 2: wrong usage. Exit 3: wait timed out. Exit 5: the user is active, or that can't be told. Standard library only.
"""
from __future__ import annotations

import argparse
import ctypes
import json
import os
import sys
import time
from pathlib import Path
from typing import Optional, Sequence

WAITING = "waiting"


def alive(pid: int, started: object = None) -> bool:
    """Whether the process runs. On Windows, "started" (its creation time) catches a reused process id.

    Same rule as session-fanout's fanout.py alive(); tests/test_session_watch.py keeps the two in step.
    """
    if os.name != "nt":
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            return True
        return True
    kernel = ctypes.WinDLL("kernel32")  # os.kill(pid, 0) isn't a harmless probe on Windows
    kernel.OpenProcess.restype = ctypes.c_void_p
    handle = ctypes.c_void_p(kernel.OpenProcess(0x1000, False, pid))  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return False
    code = ctypes.c_ulong()
    times = [ctypes.c_ulonglong() for _ in range(4)]  # creation, exit, kernel, user
    kernel.GetExitCodeProcess(handle, ctypes.byref(code))
    timed = kernel.GetProcessTimes(handle, *map(ctypes.byref, times))
    kernel.CloseHandle(handle)
    if timed and str(started).isdigit() and abs(times[0].value - int(str(started))) > 10_000_000:  # one second
        return False
    return code.value == 259  # STILL_ACTIVE


def idle_seconds() -> Optional[float]:
    """Seconds since the last keyboard or mouse input on this desktop. None where that can't be read."""
    if os.name != "nt":
        return None

    class LastInput(ctypes.Structure):
        _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]

    info = LastInput()
    info.cbSize = ctypes.sizeof(LastInput)
    if not ctypes.WinDLL("user32").GetLastInputInfo(ctypes.byref(info)):
        return None
    now = ctypes.WinDLL("kernel32").GetTickCount() & 0xFFFFFFFF
    return ((now - info.dwTime) & 0xFFFFFFFF) / 1000.0


def sessions_dir(folder: Optional[str] = None) -> Path:
    return Path(folder) if folder else Path.home() / ".claude" / "sessions"


def running(folder: Optional[Path] = None) -> list:
    """Interactive Claude Code sessions whose process still runs."""
    found = []
    for path in sorted((folder or sessions_dir()).glob("*.json")):
        try:
            item = json.loads(path.read_text(encoding="utf-8"))
            interactive = item.get("kind", "interactive") == "interactive"
            scripted = str(item.get("entrypoint", "")).startswith("sdk-")
            if isinstance(item.get("cwd"), str) and interactive and not scripted:
                if alive(int(item["pid"]), item.get("procStart")):
                    found.append(item)
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            continue
    return found


def row(session: dict, now_ms: Optional[int] = None) -> dict:
    """The fields an orchestrator may use. statusUpdatedAt is the prompt identity: it changes when the state does."""
    now_ms = int(time.time() * 1000) if now_ms is None else now_ms
    since = session.get("statusUpdatedAt") or session.get("updatedAt")
    age = max(0, (now_ms - int(str(since))) // 1000) if str(since).isdigit() else None
    return {
        "name": session.get("name") or "(unnamed)",
        "status": session.get("status") or "unknown",
        "waiting_for": session.get("waitingFor"),
        "age_seconds": age,
        "cwd": session.get("cwd"),
        "session_id": session.get("sessionId"),
        "pid": session.get("pid"),
        "status_updated_at": since,
        "candidate": session.get("status") == WAITING,
    }


def rows(folder: Optional[Path] = None, now_ms: Optional[int] = None) -> list:
    return sorted((row(s, now_ms) for s in running(folder)), key=lambda r: (not r["candidate"], r["name"]))


def describe(item: dict) -> str:
    state = item["status"] + (f" ({item['waiting_for']})" if item["waiting_for"] else "")
    age = "" if item["age_seconds"] is None else f" | {item['age_seconds'] // 60} min"
    mark = "* " if item["candidate"] else "  "
    return f"{mark}{item['name']} | {state}{age} | {item['cwd']}"


def wait(folder: Optional[Path], timeout: float, interval: float) -> Optional[dict]:
    """The first session that starts waiting after the call. A question already open at the start doesn't count."""
    seen = {(r["session_id"], r["status_updated_at"]) for r in rows(folder) if r["candidate"]}
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        for item in rows(folder):
            if item["candidate"] and (item["session_id"], item["status_updated_at"]) not in seen:
                return item
        time.sleep(interval)
    return None


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--sessions-dir", help="Claude Code session files (default ~/.claude/sessions)")
    sub = parser.add_subparsers(dest="command", required=True)
    status = sub.add_parser("status", help="list live sessions")
    status.add_argument("--json", action="store_true")
    waiter = sub.add_parser("wait", help="wait until a session starts waiting")
    waiter.add_argument("--timeout", type=float, default=600.0)
    waiter.add_argument("--interval", type=float, default=5.0)
    idle = sub.add_parser("user-idle", help="exit 0 when the user hasn't touched keyboard or mouse for a while")
    idle.add_argument("--seconds", type=float, default=10.0)
    args = parser.parse_args(argv)
    folder = sessions_dir(args.sessions_dir)
    if args.command == "user-idle":
        seconds = idle_seconds()
        if seconds is None:
            print("can't tell whether the user is active: treat as active")
            return 5
        print(f"last input {seconds:.0f} s ago")
        return 0 if seconds >= args.seconds else 5
    if args.command == "status":
        found = rows(folder)
        if args.json:
            print(json.dumps(found, indent=2))
        elif not found:
            print("no live Claude Code sessions")
        else:
            print("\n".join(describe(item) for item in found))
            waiting = sum(item["candidate"] for item in found)
            print(f"{len(found)} sessions, {waiting} waiting (marked *)")
        return 0
    if args.timeout <= 0 or args.interval <= 0:
        parser.error("--timeout and --interval must be positive")
    item = wait(folder, args.timeout, args.interval)
    if item is None:
        print("no session started waiting before the timeout", file=sys.stderr)
        return 3
    print(json.dumps(item, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
