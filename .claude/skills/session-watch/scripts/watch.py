#!/usr/bin/env python3
"""Watch the Claude Code sessions on this PC and say which one waits on a question.

  status [--json]   one row per live interactive session: name, state, what it waits for, age, folder
  wait [--timeout S] [--interval S]
                    block until a session newly starts waiting, then print its row as JSON
  wait --stopped [WHO ...] [--settle S]
                    block until a session that worked after the call has stopped (waiting, idle or gone) and
                    stayed so for S seconds (default 30), then print every such session as a JSON list
  status --herdr    the same rows with the Herdr terminal (t4) and tab each session runs in, when that is certain
  read WHO          the text on that session's Herdr screen as JSON, with the state it belongs to; changes nothing
  show WHO [--seconds N]
                    bring that session's tab forward in Synth Mux or Herdr, only when the user is idle, and confirm it
  user-idle [--seconds N]
                    exit 0 when nobody has used the keyboard or mouse for N seconds (default 10), else 5;
                    run it before any click so the orchestrator never takes the screen from the user

Run state and identity come from Claude Code's own session files (~/.claude/sessions/<pid>.json), never from
the screen. Only a "waiting" session is a candidate: a busy session whose output prints "1/2/3" or old "yes/no"
text is not a question. WHO is a session id, or a name that only one live session has. In Herdr, this script can list
and read terminals and focus one; it never sends input to any session.
Exit 0: done. Exit 1: Herdr failed, or the session's tab can't be told. Exit 2: wrong usage. Exit 3: wait timed out.
Exit 4: the session moved on during the read. Exit 5: the user is active, or that can't be told. Standard library only.
"""
from __future__ import annotations

import argparse
import ctypes
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Optional, Sequence

WAITING = "waiting"
WORKING = ("busy", "shell")  # "shell": a background command of the session still runs
# Everything this script may run in Herdr, with the folder each program is installed in on Windows. No entry types,
# answers, closes or starts anything.
WINDOW = (("status",), ("do", "agent.focus"))
HERDR = {
    "hc": ("herdr-core", (("ls",), ("get",), ("read",))),
    "synth-mux": ("synth-mux", WINDOW),  # a fork of the Herdr window, with the same commands
    "herdr-app": ("herdr-app", WINDOW),
}


class HerdrError(RuntimeError):
    """Herdr isn't there, refused the command, or can't say which terminal a session has."""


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
    tab = f" | {item['terminal']} {item['where'] or ''}".rstrip() if item.get("terminal") else ""
    return f"{mark}{item['name']} | {state}{age} | {item['cwd']}{tab}"


def program_path(name: str) -> Optional[str]:
    found = shutil.which(name)
    if not found and os.environ.get("LOCALAPPDATA"):  # the Windows installers don't add these to PATH
        path = Path(os.environ["LOCALAPPDATA"], "Programs", HERDR[name][0], name + ".exe")
        found = str(path) if path.is_file() else None
    return found


def herdr(program: str, *args: str) -> dict:
    """Run one of the HERDR commands and return its JSON answer."""
    if not any(args[: len(allowed)] == allowed for allowed in HERDR[program][1]):
        raise ValueError(f"not a command this script may run: {program} {' '.join(args)}")
    path = program_path(program)
    if path is None:
        raise HerdrError(f"{program} isn't installed, or isn't on PATH")
    try:
        done = subprocess.run([path, *args], capture_output=True, encoding="utf-8", errors="replace", timeout=30)
        answer = json.loads(done.stdout)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise HerdrError(f"{program} {args[0]}: {error}") from error
    except ValueError as error:
        raise HerdrError(f"{program} {args[0]}: no JSON answer (is Herdr open?)") from error
    if done.returncode or not isinstance(answer, dict) or "error" in answer:
        raise HerdrError(f"{program} {args[0]}: {answer}")
    return answer


def ps(*options: str, check: bool = True) -> str:
    """What ps prints, on macOS and Linux. It also fails when no process matches: check=False gives an empty text then."""
    return subprocess.run(["ps", *options], capture_output=True, text=True, check=check).stdout


def parents() -> dict:
    """The parent process id of every process on this PC."""
    if os.name != "nt":
        return {int(pid): int(parent) for pid, parent in (line.split() for line in ps("-Ao", "pid=,ppid=").splitlines())}

    class Entry(ctypes.Structure):  # PROCESSENTRY32W
        _fields_ = [("size", ctypes.c_ulong), ("usage", ctypes.c_ulong), ("pid", ctypes.c_ulong),
                    ("heap", ctypes.c_size_t), ("module", ctypes.c_ulong), ("threads", ctypes.c_ulong),
                    ("parent", ctypes.c_ulong), ("priority", ctypes.c_long), ("flags", ctypes.c_ulong),
                    ("exe", ctypes.c_wchar * 260)]

    kernel = ctypes.WinDLL("kernel32")
    kernel.CreateToolhelp32Snapshot.restype = ctypes.c_void_p
    snapshot = ctypes.c_void_p(kernel.CreateToolhelp32Snapshot(0x2, 0))  # TH32CS_SNAPPROCESS
    entry = Entry()
    entry.size = ctypes.sizeof(Entry)
    table = {}
    more = kernel.Process32FirstW(snapshot, ctypes.byref(entry))
    while more:
        table[entry.pid] = entry.parent
        more = kernel.Process32NextW(snapshot, ctypes.byref(entry))
    kernel.CloseHandle(snapshot)
    return table


def command_line(pid: int) -> Optional[str]:
    """How a process was started. None: that can't be told."""
    if os.name != "nt":
        return ps("-ww", "-o", "args=", "-p", str(pid), check=False).strip() or None
    kernel, system = ctypes.WinDLL("kernel32"), ctypes.WinDLL("ntdll")
    kernel.OpenProcess.restype = ctypes.c_void_p
    handle = ctypes.c_void_p(kernel.OpenProcess(0x1000, False, pid))  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return None
    answer = ctypes.create_string_buffer(70000)  # UNICODE_STRING: its length in bytes, then a pointer to the text behind it
    failed = system.NtQueryInformationProcess(handle, 60, answer, len(answer), None)  # ProcessCommandLineInformation
    kernel.CloseHandle(handle)
    if failed:
        return None
    text = ctypes.c_void_p.from_buffer(answer, ctypes.sizeof(ctypes.c_void_p)).value
    return ctypes.wstring_at(text, ctypes.c_ushort.from_buffer(answer).value // 2) if text else ""


def arguments(pid: int) -> Optional[list]:
    """The words of the command line that started a process. None: that can't be told."""
    if os.name != "nt":
        try:
            text = Path(f"/proc/{pid}/cmdline").read_text(encoding="utf-8", errors="replace").rstrip("\0")
            return text.split("\0") if text else None
        except OSError:  # macOS has no /proc, and ps doesn't show where a word with spaces ends
            line = command_line(pid)
            return line.split() if line else None
    line = command_line(pid)
    if not line:  # for an empty text Windows would answer with this program's own path
        return None
    shell, kernel, count = ctypes.WinDLL("shell32"), ctypes.WinDLL("kernel32"), ctypes.c_int()
    shell.CommandLineToArgvW.restype = ctypes.POINTER(ctypes.c_wchar_p)
    shell.CommandLineToArgvW.argtypes = [ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_int)]
    words = shell.CommandLineToArgvW(line, ctypes.byref(count))
    if not words:
        return None
    found = [words[i] for i in range(count.value)]
    kernel.LocalFree(ctypes.cast(words, ctypes.c_void_p))
    return found


def add_terminals(found: list) -> list:
    """Add each session's Herdr terminal: the one whose shell is a parent process of the session.

    Titles and folders can be shared or stale, so they don't count. None: not in Herdr, or not certain.
    """
    addresses = [t["address"] for t in herdr("hc", "ls", "--json")["terminals"]]
    terminals = [herdr("hc", "get", a, "--json") for a in addresses if "/" not in a]  # "vps/t4" is another machine's
    table = parents()
    for item in found:
        item["terminal"] = item["where"] = item["tab"] = item["asks"] = None
        chain, pid = set(), item["pid"]
        while pid and pid not in chain:
            chain.add(pid)
            pid = table.get(pid)
        mine = [t for t in terminals
                if t.get("pid") in chain and (t.get("status") or {}).get("app") == "claude-code"]
        if len(mine) == 1:
            labels, status = mine[0].get("labels") or {}, mine[0]["status"]
            item.update(terminal=mine[0]["address"], where=labels.get("where"), tab=labels.get("herdr.tab"))
            if status.get("state") == "blocked":
                item["asks"] = {k: status.get(k) for k in ("kind", "msg")}
    used = [item["terminal"] for item in found]
    for item in found:
        if used.count(item["terminal"]) > 1:  # two sessions in one terminal: its screen may be the other one's
            item["terminal"] = item["where"] = item["tab"] = item["asks"] = None
    return found


def find(who: str, folder: Optional[Path]) -> dict:
    """The one live session with this id or name, with its Herdr terminal."""
    everyone = rows(folder)
    found = [r for r in everyone if who in (r["session_id"], r["name"])]
    if len(found) != 1:
        raise LookupError(f"{len(found)} live sessions are called {who!r}; use a session_id from status --json")
    add_terminals(everyone)
    item = found[0]
    if item["terminal"] is None:
        raise HerdrError(f"{item['name']}: can't tell which Herdr terminal it runs in, or it isn't in Herdr")
    return item


def window() -> str:
    """The app whose window is open: Synth Mux, or Herdr when only that one is. Same rule as window() of session-names."""
    for program in ("synth-mux", "herdr-app"):
        try:
            herdr(program, "status")
            return program
        except HerdrError:
            continue
    return "synth-mux" if program_path("synth-mux") else "herdr-app"  # none is open: the next command says so


def focus(terminal: str, tab: Optional[str]) -> bool:
    """Show a terminal's tab. True when the window then says that this tab is in front."""
    app = window()
    herdr(app, "do", "agent.focus", json.dumps({"terminal": terminal}))
    return tab is not None and herdr(app, "status").get("tab") == tab  # its "agent" field can lag behind


def read(who: str, folder: Optional[Path]) -> Optional[dict]:
    """A session's screen with the state it belongs to. None: the session moved on while it was read."""
    item = find(who, folder)
    screen = herdr("hc", "read", item["terminal"], "--json")
    now = next((r for r in rows(folder) if r["session_id"] == item["session_id"]), None)
    if now is None or (now["status"], now["status_updated_at"]) != (item["status"], item["status_updated_at"]):
        return None
    return {**item, "text": screen.get("text"), "complete": screen.get("complete"), "why": screen.get("why")}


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


def wait_stopped(folder: Optional[Path], who: Sequence[str], timeout: float, interval: float, settle: float) -> list:
    """Sessions that worked after the call and have now been stopped for "settle" seconds. Empty: the timeout.

    A session already stopped at the start counts once it works again. A new status_updated_at shows that too, when
    the work was shorter than the interval. Without names, the caller's own session is left out. A stop seen before
    the timeout is waited out, because the next call would take it for an old one.
    """
    start = rows(folder)
    chosen = set()
    for name in who:
        found = [r["session_id"] for r in start if name in (r["session_id"], r["name"])]
        if len(found) != 1:
            raise LookupError(f"{len(found)} live sessions are called {name!r}; use a session_id from status --json")
        chosen.add(found[0])
    own = os.environ.get("CLAUDE_CODE_SESSION_ID")
    known, worked, since = {}, set(), {}
    deadline = time.monotonic() + timeout
    while True:
        now = time.monotonic()
        current = {r["session_id"]: r for r in rows(folder)
                   if (r["session_id"] in chosen if chosen else r["session_id"] != own)}
        for key in known.keys() - current.keys():
            current[key] = {**known[key], "status": "gone", "waiting_for": None, "age_seconds": None, "candidate": False}
        for key, item in current.items():
            if item["status"] in WORKING:
                worked.add(key)
                since.pop(key, None)
                continue
            if key in known and item["status_updated_at"] != known[key]["status_updated_at"]:
                worked.add(key)
            state = (item["status"], item["status_updated_at"])
            if key in worked and since.get(key, (None, 0))[0] != state:
                since[key] = (state, now)
        known = current
        stopped = [current[key] for key, (_, when) in since.items() if now - when >= settle]
        if stopped or (now >= deadline and not since):
            return stopped
        time.sleep(interval)


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--sessions-dir", help="Claude Code session files (default ~/.claude/sessions)")
    sub = parser.add_subparsers(dest="command", required=True)
    status = sub.add_parser("status", help="list live sessions")
    status.add_argument("--json", action="store_true")
    status.add_argument("--herdr", action="store_true", help="add the Herdr terminal and tab of each session")
    sub.add_parser("read", help="print a session's Herdr screen").add_argument("who")
    shower = sub.add_parser("show", help="bring a session's Herdr tab forward")
    shower.add_argument("who")
    shower.add_argument("--seconds", type=float, default=10.0)
    waiter = sub.add_parser("wait", help="wait until a session starts waiting")
    waiter.add_argument("--timeout", type=float, default=600.0)
    waiter.add_argument("--interval", type=float, default=5.0)
    waiter.add_argument("--stopped", action="store_true", help="return for any stop, also a session that finished")
    waiter.add_argument("--settle", type=float, default=30.0, help="with --stopped: seconds a stop must last")
    waiter.add_argument("who", nargs="*", help="with --stopped: only these sessions (names or ids)")
    idle = sub.add_parser("user-idle", help="exit 0 when the user hasn't touched keyboard or mouse for a while")
    idle.add_argument("--seconds", type=float, default=10.0)
    args = parser.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):  # a pipe on Windows can't print every session or tab name otherwise
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    try:
        return run(parser, args, sessions_dir(args.sessions_dir))
    except HerdrError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    except LookupError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2


def run(parser: argparse.ArgumentParser, args: argparse.Namespace, folder: Path) -> int:
    if args.command in ("user-idle", "show"):
        seconds = idle_seconds()
        if seconds is None:
            print("can't tell whether the user is active: treat as active")
            return 5
        print(f"last input {seconds:.0f} s ago")
        if seconds < args.seconds:
            return 5
        if args.command == "user-idle":
            return 0
        item = find(args.who, folder)
        if not focus(item["terminal"], item["tab"]):
            print(f"not confirmed: {item['terminal']} may not be in front", file=sys.stderr)
            return 1
        print(f"in front: {describe(item)}")
        return 0
    if args.command == "read":
        screen = read(args.who, folder)
        if screen is None:
            print("the session moved on while its screen was read; nothing to use", file=sys.stderr)
            return 4
        print(json.dumps(screen, indent=2))
        return 0
    if args.command == "status":
        found = add_terminals(rows(folder)) if args.herdr else rows(folder)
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
    if args.settle < 0:
        parser.error("--settle can't be negative")
    if args.who and not args.stopped:
        parser.error("session names need --stopped")
    if args.stopped:
        stopped = wait_stopped(folder, args.who, args.timeout, args.interval, args.settle)
        if not stopped:
            print("no session stopped before the timeout", file=sys.stderr)
            return 3
        print(json.dumps(stopped, indent=2))
        return 0
    item = wait(folder, args.timeout, args.interval)
    if item is None:
        print("no session started waiting before the timeout", file=sys.stderr)
        return 3
    print(json.dumps(item, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
