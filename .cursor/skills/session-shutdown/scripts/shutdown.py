#!/usr/bin/env python3
"""Wrap up each Claude Code session on this PC when it goes idle, and shut the PC down when all are wrapped up.

  arm DIR [--idle MIN] [--stale MIN] [--hours H] [--no-shutdown] [--ignore-terminal T ...] [--force-if-locked]
                      this session becomes the watcher; DIR is the folder in which session-wrapup began ("wrapup.py start DIR --idle")
  next [--timeout S]  block until something has to be done, then print it as a JSON list of events
  stand-in WHO        accept the log that the watcher wrote for a session that waits for the user
  status              what still holds the shutdown
  finish [--apply]    check everything again, wait until the user is away, count down, shut down
  cancel              disarm

Events of next: ask (send "message" to the session), question (it waits for the user: write its log for it), close (its log is
complete), no-log (it ended without one: write its log for it), stuck (asked three times, still no log), holds (nothing to do before the
timeout: this holds the shutdown), done (all wrapped up), over (expired, cancelled or used).

A program in a Herdr terminal holds the shutdown while it makes progress: new output, processor time, file traffic, or a process
that starts or ends. After --stale minutes without any of these it counts as stuck, and the shutdown ends it. Typed text, agents,
editors, clients of another system (WSL, SSH, Docker) and anything that can't be measured always hold.

One watcher per PC. An armed shutdown works once, only until its expiry, and only in the Claude Code process that armed it, so not
after a restart of the PC or of the watcher. finish refuses while
any session, agent or program still works, or while the unfinished work isn't saved ("wrapup.py saved"). Any key or mouse movement during
the countdown stops it. The script sends nothing, answers nothing and closes no session. Shutting down needs Windows.

Windows refuses a shutdown while the screen is locked, so finish stops before the countdown then and stays armed. With
--force-if-locked it goes on, and when Windows refuses for that reason, it forces the shutdown: programs close without asking, and
unsaved work in them is lost. No program is forced to close in any other case.
Exit 0: done. Exit 2: wrong usage, or not armed. Exit 3: timeout. Exit 4: something holds the shutdown. Exit 5: the user is back.
Exit 6: the screen is locked, and it is still armed.
Standard library only.
"""
from __future__ import annotations

import argparse
import ctypes
import datetime
import functools
import hashlib
import importlib.util
import json
import os
import re
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Optional, Sequence

WINDOWS = os.name == "nt"
ASKS = 3  # requests for a log before the session counts as stuck
AWAY = 600.0  # seconds without keyboard or mouse before the countdown starts
COUNTDOWN = 120.0
LOCKED = 1271  # ERROR_MACHINE_LOCKED: Windows refuses a shutdown without force, because the screen is locked
CPU_SHARE = 0.01  # of one core, and TRAFFIC in bytes per second: most idle servers stay below both
TRAFFIC = 1024.0
WRITTEN = 1024  # bytes written since the last progress: also a slow job that saves its results makes progress
GAP = 120.0  # seconds between two samples for which those limits grow
USUAL = 600.0  # seconds without progress after which a program's own idle use is known
SAMPLE = 20.0  # seconds between two samples while finish waits
HISTORY = 3000  # lines of a terminal to compare
SHELLS = {"pwsh", "powershell", "cmd", "bash", "sh", "dash", "zsh", "fish", "ksh", "nu"}
# Their work or its state can't be seen from here: clients of another system, agents, and editors with unsaved text.
CANT_TELL = {"wsl", "ssh", "plink", "mosh-client", "docker", "docker-compose", "docker-buildx", "podman", "nerdctl", "kubectl",
             "vagrant", "multipass", "adb", "tmux", "hc", "psql", "mysql", "sqlcmd", "aws", "az", "gcloud",
             "claude", "codex", "cursor-agent", "agy", "gemini", "grok", "opencode", "aider", "copilot",
             "vim", "nvim", "vi", "nano", "micro", "emacs", "hx", "edit"}
EMPTY_PROMPT = re.compile(r"(PS )?[A-Za-z]:[^<>|&]*>|[^\s$#%>]*([$#]|(?<!\d)%)|>>>")  # the whole line
# Agents that run as "node" or "bun", told by the path of their script.
AGENT = re.compile(r"[\\/](@google[\\/]gemini-cli|cursor-agent[\\/]versions|@openai[\\/]codex|@anthropic-ai[\\/]claude-code|@github[\\/]copilot"
                   r"|opencode-ai|@qwen-code[\\/]qwen-code)[\\/]", re.IGNORECASE)
FRESH = 12 * 3600.0  # seconds after which the wrap-up that came first is too old to arm with
QUIET = 120.0  # seconds in which nothing may have been written to the conversation of a finished session


def load(skill: str, script: str):
    """A script of a sibling skill, so that each fact is read in one place."""
    path = Path(__file__).resolve().parents[2] / skill / "scripts" / script
    if not path.is_file():
        sys.exit(f"{skill} must be installed next to session-shutdown (both ship in agent-ops)")
    spec = importlib.util.spec_from_file_location(f"{path.stem}_for_shutdown", path)
    module = importlib.util.module_from_spec(spec)  # type: ignore[arg-type]
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    return module


wrapup = load("session-wrapup", "wrapup.py")
spaces = load("session-wrapup", "spaces.py")
watch, fanout, save = wrapup.watch, wrapup.fanout, wrapup.save


class NotArmed(Exception):
    """There is no armed watch that this session may use."""


# --- The armed watch ------------------------------------------------------------------------------------------------


def state_file() -> Path:
    return fanout.record_file().with_name("shutdown.json")


def read_state() -> Optional[dict]:
    try:
        return json.loads(state_file().read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None


def take(arming: Optional[str] = None) -> Optional[dict]:
    """Remove the state file in one step, so that either a cancel or the shutdown gets it, never both.

    With an arming id, a different arming is left in place. None: there was nothing to take.
    """
    state = read_state()
    if state is None or (arming and state.get("id") != arming):
        return None
    taken = state_file().with_name(f"shutdown-taken-{uuid.uuid4().hex}.json")
    try:
        os.replace(state_file(), taken)
    except FileNotFoundError:
        return None
    state = json.loads(taken.read_text(encoding="utf-8"))
    if arming and state.get("id") != arming:  # armed again in between: put the new one back
        os.replace(taken, state_file())
        return None
    taken.unlink()
    return state


def over(state: dict) -> Optional[str]:
    """Why this watch can't be used any more. None: it is armed."""
    if not {"id", "pid", "started"} <= state.keys():
        return "another version of this script armed it"
    if not watch.alive(state["pid"], state["started"]):  # a restart of the PC ends the process, also with Fast Startup
        return "the watcher or the PC was restarted since it was armed"
    if time.time() >= state["expires"]:
        return "it has expired"
    return None


def armed() -> dict:
    state = read_state()
    if state is None:
        raise NotArmed("nothing is armed on this PC: cancelled, used, or never armed")
    if state["session"] != os.environ.get("CLAUDE_CODE_SESSION_ID"):
        raise NotArmed("another session is the watcher")
    return state


def read_plan(state: dict) -> dict:
    return json.loads(Path(state["dir"], "wrapup.json").read_text(encoding="utf-8"))


def save_plan(state: dict, plan: dict) -> None:
    save(Path(state["dir"], "wrapup.json"), plan)


def begun(folder: Path, own: str) -> dict:
    """The wrap-up that has to come first. Its sessions have been asked once, so they get their time before the next request."""
    try:
        plan = json.loads((folder / "wrapup.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise NotArmed(f"no wrap-up has begun in {folder}: run session-wrapup first (wrapup.py start)") from None
    if not any(item["own"] and item["session_id"] == own for item in plan["sessions"]):
        raise NotArmed("another session began that wrap-up: begin one here, in a new folder")
    if time.time() - plan["started"] > FRESH:
        raise NotArmed("that wrap-up is too old: begin a new one, in a new folder")
    for item in plan["sessions"]:
        if not item["own"]:  # armed again in the same folder: it gets its requests again, and is reported again
            item.update(asked=item.get("asked", plan["started"]), asks=1, late=wrapup.LATE_ALONE)
            item.pop("told", None)
    return plan


def arm(args: argparse.Namespace) -> dict:
    own, folder = os.environ.get("CLAUDE_CODE_SESSION_ID"), args.dir.absolute()
    rows = watch.rows()
    mine = [row for row in rows if row["session_id"] == own]
    process = next((item for item in watch.running() if item.get("sessionId") == own), {})
    if not own or len(mine) != 1:
        raise NotArmed("run this inside the Claude Code session that will be the watcher")
    old = read_state()
    if old and not over(old) and old["session"] != own and any(row["session_id"] == old["session"] for row in rows):
        raise NotArmed(f"session {old['session']} already watches this PC")
    if not wrapup.private(folder):
        raise NotArmed(f"git would pick up files in {folder}: use an ignored folder, or one outside the repository")
    plan = begun(folder, own)
    state = {"id": uuid.uuid4().hex, "dir": str(folder), "session": own, "pid": mine[0]["pid"], "started": process.get("procStart"),
             "expires": time.time() + args.hours * 3600, "idle": args.idle * 60, "stale": args.stale * 60,
             "shutdown": not args.no_shutdown, "ignore": args.ignore_terminal, "force_if_locked": args.force_if_locked}
    save_plan(state, plan)
    save(state_file(), state)
    return state


# --- What to do next ------------------------------------------------------------------------------------------------


def transcripts(session_id: str, projects: Optional[Path] = None) -> list:
    """The session's conversation and those of its subagents."""
    base = projects or Path.home() / ".claude" / "projects"
    return [*base.glob(f"*/{session_id}.jsonl"), *base.glob(f"*/{session_id}/**/*.jsonl")]


def quiet_since(session_id: str, projects: Optional[Path] = None) -> float:
    """When any of these was last written. 0 when there is none."""
    return max((path.stat().st_mtime for path in transcripts(session_id, projects)), default=0.0)


@functools.lru_cache(maxsize=256)
def last_answer(path: Path, changed: float) -> float:
    """When the agent last answered in this transcript. "changed" is the file's time: a new one is read again."""
    with path.open(encoding="utf-8", errors="replace") as handle:
        lines = [line for line in handle if '"assistant"' in line]
    for line in reversed(lines):
        try:
            entry = json.loads(line)
            if entry["type"] == "assistant" and entry["message"].get("model") != "<synthetic>":
                return datetime.datetime.fromisoformat(entry["timestamp"].replace("Z", "+00:00")).timestamp()
        except (ValueError, LookupError, TypeError, AttributeError):
            continue
    return 0.0


def worked_until(session_id: str, projects: Optional[Path] = None) -> float:
    """When the session or a subagent last answered. The file's own time won't do: closing a session writes to it too."""
    return max((last_answer(path, path.stat().st_mtime) for path in transcripts(session_id, projects)), default=0.0)


def ended_problem(item: dict, started: float) -> Optional[str]:
    """Why the log of a session that has ended doesn't count. None: it covers everything."""
    problem = wrapup.read_log(item, started)[1]
    if problem is None and worked_until(item["session_id"]) - Path(item["log"]).stat().st_mtime > item.get("late", QUIET):
        return "it did more after its log"
    return problem


def look(state: dict, plan: dict, rows: Sequence[dict]) -> list:
    """The events for the sessions as they are now. A request for a log is repeated after the idle time, the rest reported once."""
    events, items = [], {item["session_id"]: item for item in plan["sessions"]}
    live = {row["session_id"] for row in rows}
    for item in plan["sessions"]:
        problem = None if item["own"] or item["session_id"] in live else ended_problem(item, plan["started"])
        mark = ["no-log", worked_until(item["session_id"]) if problem else None]
        if problem and mark not in item.get("told", []):
            item.setdefault("told", []).append(mark)
            events.append({"event": "no-log", "name": item["name"], "session_id": item["session_id"], "cwd": item["cwd"],
                           "log": item["log"], "why": f"it has ended: {problem}"})
    for row in rows:
        age, status, item = row["age_seconds"], row["status"], items.get(row["session_id"])
        if row["session_id"] == state["session"] or age is None:
            continue
        judged = wrapup.judge(item, row, plan["started"]) if item else None
        kind = None
        if judged and judged["state"] == "can be closed":
            kind = "close"
        elif judged and judged["ready"]:
            continue
        elif status == "waiting" and age >= state["stale"]:
            kind = "question"
        elif (status == "idle" and age >= state["idle"]) or (status == "shell" and age >= state["stale"]):
            if item and time.time() - item["asked"] < state["idle"]:
                continue  # it had no time to react yet
            kind = "ask" if not item or item.get("asks", 0) < ASKS else "stuck"
        mark = [kind, None if kind == "stuck" else row["status_updated_at"]]
        if kind is None or (item and kind != "ask" and mark in item.get("told", [])):
            continue
        if kind in ("ask", "question"):
            item = wrapup.add(Path(state["dir"]), plan, row)
            item["asks"] = item.get("asks", 0) + (kind == "ask")
            item["by_watcher"] = kind == "question"
        if kind != "ask":
            item.setdefault("told", []).append(mark)  # type: ignore[union-attr]
        event = {"event": kind, "name": row["name"], "session_id": row["session_id"], "cwd": row["cwd"], "log": item["log"]}
        if kind == "ask":
            event["message"] = wrapup.message(item)
        elif kind != "close":
            event["why"] = judged["why"] if judged else f"it waits for the user ({row['waiting_for']})"
        events.append(event)
    return events


def next_events(state: dict, timeout: float, interval: float) -> list:
    deadline = time.monotonic() + timeout
    while True:
        now = read_state()
        if now is None or now.get("id") != state.get("id") or over(now):
            why = "it was cancelled or used" if now is None else over(now) if now.get("id") == state.get("id") else "it was armed again"
            return [{"event": "over", "why": why}]
        plan = read_plan(now)
        events = look(now, plan, watch.rows())
        if events:
            fanout.remember("wrapup", plan["sessions"])
            save_plan(now, plan)
            return events
        found = holds(now, plan)
        if not found:
            return [{"event": "done", "dir": now["dir"], "shutdown": now["shutdown"], "ends": stuck(now)}]
        if time.monotonic() >= deadline:
            return [{"event": "holds", "why": found}]
        time.sleep(interval)


def stand_in(state: dict, who: str) -> dict:
    """The watcher's log counts for a session that waits for the user, as long as nothing changes there."""
    plan, rows = read_plan(state), watch.rows()
    session_id = wrapup.pick(who, rows)
    row = next(row for row in rows if row["session_id"] == session_id)
    item = next((item for item in plan["sessions"] if item["session_id"] == session_id), None)
    if item is None or row["status"] != "waiting" or (row["age_seconds"] or 0) < state["stale"]:
        raise LookupError(f"{row['name']} hasn't waited for the user long enough: wait for its question event")
    problem = wrapup.read_log(item, plan["started"])[1]
    if problem:
        raise LookupError(f"{row['name']}: {problem}")
    if time.time() - quiet_since(session_id) < state["idle"]:
        raise LookupError(f"{row['name']}: something, such as a subagent, still works in it")
    item["stand_in"] = row["status_updated_at"]
    save_plan(state, plan)
    return item


# --- What holds the shutdown ----------------------------------------------------------------------------------------


def hidden_sessions(shown: set, folder: Optional[Path] = None) -> list:
    """Live sessions beside the ones shown: scripted and background ones, and any that couldn't be read before."""
    found = []
    for path in sorted((folder or watch.sessions_dir()).glob("*.json")):
        try:
            item = json.loads(path.read_text(encoding="utf-8"))
            if item["pid"] not in shown and watch.alive(int(item["pid"]), item.get("procStart")):
                found.append(f"another session runs: {item.get('name') or item.get('sessionId')} ({item.get('cwd')})")
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            found.append(f"a session file can't be read: {path.name}")
    return found


def usage(pid: int) -> Optional[tuple]:
    """(processor seconds, bytes read and written, bytes read, bytes written) of a process so far. None: that can't be told.

    Windows also counts other bytes. They are left out: checking the times of files adds to them, which reloaders do all the time.
    """
    if not WINDOWS:
        return None
    kernel = ctypes.WinDLL("kernel32")
    kernel.OpenProcess.restype = ctypes.c_void_p
    handle = ctypes.c_void_p(kernel.OpenProcess(0x1000, False, pid))  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return None
    times = [ctypes.c_ulonglong() for _ in range(4)]  # creation, exit, kernel, user
    traffic = (ctypes.c_ulonglong * 6)()  # three counts of operations, then the bytes read, written and other
    known = kernel.GetProcessTimes(handle, *map(ctypes.byref, times)) and kernel.GetProcessIoCounters(handle, ctypes.byref(traffic))
    kernel.CloseHandle(handle)
    return ((times[2].value + times[3].value) / 1e7, traffic[3] + traffic[4], traffic[3], traffic[4]) if known else None


command_line = watch.command_line  # how a process was started, or None when that can't be told


def hidden_agent(pid: int, name: str) -> bool:
    """Whether this is an agent behind the name of the program that runs its script, or that can't be told."""
    if name not in {"node", "bun"}:
        return False
    line = command_line(pid)
    return line is None or bool(AGENT.search(line))


# A process can use one console at a time, so this runs in a helper, as in spaces.attached.
COLUMN = """
import ctypes, sys
kernel = ctypes.WinDLL("kernel32")
kernel.CreateFileW.restype = ctypes.c_void_p
kernel.FreeConsole()
if not kernel.AttachConsole(ctypes.c_ulong(int(sys.argv[1]))):
    sys.exit(1)
screen = ctypes.c_void_p(kernel.CreateFileW("CONOUT$", 0xC0000000, 3, None, 3, 0, None))
info = (ctypes.c_short * 11)()  # CONSOLE_SCREEN_BUFFER_INFO: the size, then the cursor's column and row
if not kernel.GetConsoleScreenBufferInfo(screen, info):
    sys.exit(1)
print(info[2])
"""


def cursor_column(root: int) -> Optional[int]:
    """Where the cursor is: behind a typed draft, but at column 0 once Enter started the command. None: can't be told."""
    if not WINDOWS:
        return None
    try:
        done = subprocess.run([sys.executable, "-I", "-c", COLUMN, str(root)], capture_output=True, text=True, timeout=30,
                              creationflags=0x08000000)  # CREATE_NO_WINDOW
        return int(done.stdout) if done.returncode == 0 else None
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None


def unclear(root: int, names: set, lines: list) -> bool:
    """Whether nobody can tell from this PC if the terminal is needed: work elsewhere, typed text, or output that repeats."""
    if names & CANT_TELL or not lines:
        return True
    # Behind typed text the cursor isn't at the start of a line. A server started in the background can print its first line
    # behind the prompt, so the text may have none. An unanswered question looks the same.
    if not EMPTY_PROMPT.fullmatch(lines[-1]) and cursor_column(root) != 0:
        return True
    return len(lines) >= HISTORY // 2 and len(set(lines)) <= 10  # full of the same lines: new ones wouldn't show


def measure(address: str, table: dict) -> Optional[dict]:
    """What the programs in this terminal have done so far. None: it isn't a plain program, or it can't be measured."""
    item = spaces.hc("get", address)
    if item.get("status") or spaces.busy(item, table) is None:  # an agent, or a shell with text on its line
        return None
    root = item["pid"]
    users = spaces.attached(root)
    if users is None:
        return None
    programs = sorted(({root} | users | {pid for pid, _ in spaces.under(root, table)}) & set(table))
    names = {table[pid][1] for pid in programs} - spaces.CONSOLE
    if any(hidden_agent(pid, table[pid][1]) for pid in programs):
        return None
    text = str(spaces.hc("read", address, "--lines", str(HISTORY)).get("text") or "")
    if unclear(root, names, [line.rstrip() for line in text.splitlines() if line.strip()]):
        return None
    used = [usage(pid) for pid in programs]
    if not used or None in used:
        return None
    return {"names": sorted(names - SHELLS), "cwd": (item.get("foreground") or {}).get("cwd") or item.get("cwd"), "programs": programs,
            "cpu": sum(u[0] for u in used), "traffic": sum(u[1] for u in used),  # type: ignore[index]
            "io": {str(pid): u[2:] for pid, u in zip(programs, used)},  # type: ignore[index]
            "helpers": helpers(programs, table),
            "screen": hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()}


def helpers(programs: list, table: dict) -> dict:
    """The programs that each program started itself. Not those of a shell: they work side by side, and it can carry their results."""
    found: dict = {}
    for pid in programs:
        above = table[pid][0]
        if above in programs and table[above][1] not in SHELLS:
            found.setdefault(str(above), []).append(str(pid))
    return found


def alike(one: int, other: int) -> bool:
    return abs(one - other) <= 64 + max(one, other) // 50  # the counts of two programs are read a moment apart


def saved(first: dict, now: dict, started: dict) -> int:
    """Bytes written since then, without what a program and the helpers it started only sent each other.

    A dev server and its helpers can ping each other all night: it reads exactly what they write, and they read what it writes.
    What one side wrote and the other didn't read went elsewhere, such as to a file, so that counts. When a program reads as
    much as it writes, everything counts: it can also pass on a file that its helper saves.
    """
    moved = {pid: [new - old for old, new in zip(first[pid], now[pid])] for pid in now}
    total, matched = sum(wrote for _, wrote in moved.values()), set()
    for pid, below in started.items():
        (read, wrote), (read_below, wrote_below) = moved[pid], map(sum, zip(*(moved[helper] for helper in below)))
        if (read and wrote and alike(wrote, read_below) and alike(read, wrote_below) and not alike(read, wrote)
                and not matched & {pid, *below}):
            matched |= {pid, *below}
            total -= min(wrote, read_below) + min(wrote_below, read)
    return total


def progressed(before: dict, now: dict, seconds: float) -> bool:
    """Whether the programs did something since the last sample.

    Work in a long gap between samples must not be averaged away, so the limit stops growing after GAP. Only what the
    program always uses while it does nothing, measured since its last progress, is allowed for the whole gap.
    """
    if before["programs"] != now["programs"] or before["screen"] != now["screen"]:
        return True
    first = before["first"]
    if saved(first["io"], now["io"], now["helpers"]) > WRITTEN:
        return True
    known = before["time"] - first["time"]
    for key, rate in (("cpu", CPU_SHARE), ("traffic", TRAFFIC)):
        usual = (before[key] - first[key]) / known if known >= USUAL else 0.0
        if now[key] - before[key] > max(rate * min(seconds, GAP), 1.5 * usual * seconds):
            return True
    return False


def progress_file(state: dict) -> Path:
    return Path(state["dir"], "progress.json")


def read_progress(state: dict) -> dict:
    try:
        return json.loads(progress_file(state).read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return {}  # nothing measured yet: every program starts with the full time


def stuck(state: dict) -> list:
    """The programs that the shutdown will end, because they made no progress."""
    return [item["stuck"] for item in read_progress(state).values() if item.get("stuck")]


def terminals(state: dict) -> list:
    """What holds the shutdown in Herdr terminals: agents, typed text, and programs that make progress."""
    if watch.program_path("hc") is None:
        return []
    try:
        known = {row["terminal"] for row in watch.add_terminals(watch.rows())}
        table, found, before, after, now = spaces.processes(), [], read_progress(state), {}, time.time()
        for item in spaces.hc("ls")["terminals"]:
            address = item["address"]
            if "/" in address or address in state["ignore"] or address in known or item.get("state") == "finished":
                continue
            why = spaces.look(address, table)["why"]
            if not why:
                continue
            where = f"terminal {address} ({item.get('where') or item.get('cwd')})"
            sample, last = measure(address, table), before.get(address)
            if sample is None:
                found.append(f"{where}: {why}")
                continue
            moved = last is None or progressed(last, sample, max(now - last["time"], 1.0))
            since = now if moved else last["since"]
            first = {key: sample[key] for key in ("cpu", "traffic", "io")} | {"time": now} if moved else last["first"]
            after[address] = {**sample, "time": now, "since": since, "first": first, "stuck": None}
            minutes = (now - since) / 60
            if now - since < state["stale"]:
                found.append(f"{where}: {why}; last progress {minutes:.0f} min ago, it counts as stuck after {state['stale'] / 60:.0f}")
            else:
                after[address]["stuck"] = f"{where}: {', '.join(sample['names']) or 'a shell'} in {sample['cwd']}, no progress for {minutes:.0f} min"
        save(progress_file(state), after)
        return found
    except (watch.HerdrError, spaces.fanout.HerdrError, LookupError) as error:  # spaces.py has a fanout.py of its own
        return [f"the Herdr terminals can't be read: {error}"]


def holds(state: dict, plan: dict) -> list:
    """Everything that speaks against a shutdown now, read from the live PC and not from the plan alone."""
    rows, items, found = watch.rows(), {item["session_id"]: item for item in plan["sessions"]}, []
    for row in rows:
        item = items.get(row["session_id"])
        if row["session_id"] == state["session"]:
            continue
        if item is None:
            found.append(f"session {row['name']} isn't wrapped up ({row['status']})")
            continue
        judged = wrapup.judge(item, row, plan["started"])
        if not judged["ready"]:
            found.append(f"session {row['name']}: {judged['why']}")
        elif time.time() - quiet_since(row["session_id"]) < (state["idle"] if item.get("stand_in") else QUIET):
            found.append(f"session {row['name']}: something, such as a subagent, still writes in it")
    live = {row["session_id"] for row in rows}
    for item in plan["sessions"]:
        problem = None if item["own"] or item["session_id"] in live else ended_problem(item, plan["started"])
        if problem:
            found.append(f"session {item['name']} has ended, but {problem}")
    found += hidden_sessions({row["pid"] for row in rows})
    programs = terminals(state)  # also while something else holds, so that no work of a program goes unseen
    return found or programs


def unfinished(state: dict, plan: dict) -> list:
    """What the watcher itself still has to write."""
    folder = Path(state["dir"])
    own = next(item for item in plan["sessions"] if item["session_id"] == state["session"])
    problem = wrapup.read_log(own, plan["started"])[1]
    if problem:
        return [f"the watcher's own log: {problem}"]
    problem = wrapup.unsaved(plan)
    if problem:
        return [problem]
    newest = max([plan["saved"]["recorded"], *(Path(item["log"]).stat().st_mtime for item in plan["sessions"] if Path(item["log"]).is_file())])
    try:
        if (folder / "summary.md").stat().st_mtime < newest:
            return ["summary.md is older than a log or than the record of the saved work: write it again"]
    except FileNotFoundError:
        return ["summary.md isn't written yet"]
    return []


# --- The end --------------------------------------------------------------------------------------------------------


def power_off(force: bool = False) -> int:
    """A full shutdown. Without force no /f, and no /t above 0, which would imply it: a program with unsaved work can still object."""
    program = Path(os.environ["SystemRoot"], "System32", "shutdown.exe")
    return subprocess.run([str(program), "/s", *(["/f"] if force else []), "/t", "0"]).returncode


def screen_locked() -> Optional[bool]:
    """Whether the screen is locked. None where that can't be read. This never leads to force: only Windows' own refusal does."""
    if not WINDOWS:
        return None

    class Info(ctypes.Structure):  # the start of WTSINFOEXW; the part after the level is aligned to 8 bytes
        _fields_ = [("level", ctypes.c_uint32), ("unused", ctypes.c_uint32), ("session", ctypes.c_uint32), ("state", ctypes.c_int32),
                    ("flags", ctypes.c_int32)]

    api, buffer, size = ctypes.WinDLL("wtsapi32"), ctypes.c_void_p(), ctypes.c_uint32()
    api.WTSQuerySessionInformationW.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p),
                                                ctypes.POINTER(ctypes.c_uint32)]
    api.WTSFreeMemory.argtypes = [ctypes.c_void_p]
    if not api.WTSQuerySessionInformationW(None, 0xFFFFFFFF, 25, ctypes.byref(buffer), ctypes.byref(size)):  # this session, WTSSessionInfoEx
        return None
    try:
        if not buffer.value or size.value < ctypes.sizeof(Info):
            return None
        info = Info.from_address(buffer.value)
        return {0: True, 1: False}.get(info.flags) if info.level == 1 else None  # WTS_SESSIONSTATE_LOCK is 0
    finally:
        api.WTSFreeMemory(buffer)


def lock_note(state: dict) -> str:
    if state.get("force_if_locked"):
        return "if the screen is locked at the end, the shutdown is forced: programs close without asking, and unsaved work in them is lost"
    return "leave the screen unlocked: Windows refuses to shut down while it is locked"


def user_away(state: dict, seconds: float, timeout: float, interval: float = 5.0) -> bool:
    deadline, sampled = time.monotonic() + timeout, time.monotonic()
    while (watch.idle_seconds() or 0) < seconds:
        if time.monotonic() >= deadline:
            return False
        if time.monotonic() - sampled >= SAMPLE:
            terminals(state)  # keeps the progress of the programs up to date for the last check
            sampled = time.monotonic()
        time.sleep(interval)
    return True


def finish(state: dict, apply: bool, timeout: float) -> int:
    def problems() -> list:
        now = read_state()
        if now is None or now.get("id") != state["id"] or over(now):
            return ["this arming was cancelled, used or replaced, or its watcher was restarted"]
        plan = read_plan(now)
        return holds(now, plan) or unfinished(now, plan)

    def locked_out() -> bool:
        if state.get("force_if_locked") or not screen_locked():
            return False
        print("not shut down: the screen is locked, and Windows refuses a shutdown then. Still armed: run finish again when it is unlocked")
        return True

    found = problems()
    if found:
        print("\n".join(["not now:", *found]))
        return 4
    if stuck(state):
        print("\n".join(["a shutdown ends these programs, which make no progress:", *stuck(state)]))
    if not state["shutdown"]:
        print("everything is wrapped up. No shutdown was asked for.")
        if apply:
            take(state["id"])
        return 0
    if not WINDOWS or watch.idle_seconds() is None:
        print("not now: this script can't tell here whether the user is away, so it doesn't shut down")
        return 4
    if not apply:
        if locked_out():
            return 6
        print(f"dry run: nothing holds the shutdown. Add --apply to do it.\n{lock_note(state)}")
        return 0
    print(f"waiting until nobody has used the keyboard or mouse for {AWAY / 60:.0f} minutes", flush=True)
    if not user_away(state, AWAY, timeout):
        print("the user is active: not shut down")
        return 5
    if locked_out():
        return 6
    print(f"shutting down in {COUNTDOWN:.0f} seconds; any key or mouse movement stops it", flush=True)
    begin = time.monotonic()
    while (passed := time.monotonic() - begin) < COUNTDOWN:
        if (watch.idle_seconds() or 0) < passed:
            print("the user is back: not shut down")
            return 5
        time.sleep(0.5)
    found = problems()
    if found:
        print("\n".join(["not now:", *found]))
        return 4
    if (watch.idle_seconds() or 0) < COUNTDOWN:
        print("the user is back: not shut down")
        return 5
    if locked_out():  # it can lock itself during the countdown
        return 6
    if take(state["id"]) is None:  # the last step before the end: a cancel that came first wins, and it can't run twice
        print("not now: it was cancelled or armed again")
        return 4
    code = power_off()
    if code == LOCKED and state.get("force_if_locked"):
        if (watch.idle_seconds() or 0) < COUNTDOWN:
            print("the user is back: not shut down; arm it again to retry")
            return 5
        print("the screen is locked: forcing the shutdown, as chosen when it was armed", flush=True)
        code = power_off(force=True)
    print("shutting down" if code == 0 else f"Windows refused the shutdown (exit {code}); arm it again to retry")
    return 0 if code == 0 else 4


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    actions = parser.add_subparsers(dest="action", required=True)
    first = actions.add_parser("arm")
    first.add_argument("dir", type=Path)
    first.add_argument("--idle", type=float, default=20, help="minutes a session must be idle (default 20)")
    first.add_argument("--stale", type=float, default=45, help="minutes for a session with a background command or an open question, and for a program without progress (default 45)")
    first.add_argument("--hours", type=float, default=14, help="hours until it expires (default 14, at most 48)")
    first.add_argument("--no-shutdown", action="store_true", help="wrap up only, leave the PC on")
    first.add_argument("--ignore-terminal", action="append", default=[], metavar="T", help="a Herdr terminal whose program may be ended, such as t4")
    first.add_argument("--force-if-locked", action="store_true", help="when Windows refuses because the screen is locked, force the shutdown; unsaved work is lost")
    waiter = actions.add_parser("next")
    waiter.add_argument("--interval", type=float, default=20)
    actions.add_parser("stand-in").add_argument("who")
    actions.add_parser("status")
    actions.add_parser("cancel")
    last = actions.add_parser("finish")
    last.add_argument("--apply", action="store_true", help="shut down; without it only the checks run")
    for action in (waiter, last):
        action.add_argument("--timeout", type=float, default=3600, help="seconds (default 1 hour)")
    args = parser.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):  # a pipe on Windows can't print every name otherwise
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    try:
        if args.action == "arm":
            if not (args.idle >= 1 and args.stale >= args.idle and 0 < args.hours <= 48):
                parser.error("--idle must be at least 1, --stale at least --idle, and --hours between 0 and 48")
            state = arm(args)
            print(f"armed until {time.strftime('%Y-%m-%d %H:%M', time.localtime(state['expires']))}; logs in {state['dir']}")
            if state["shutdown"]:
                print(lock_note(state))
            return 0
        if args.action == "cancel":  # any session, and the user in a terminal, may stop it
            if take():
                print("cancelled")
                return 0
            print("nothing is armed. A shutdown that has begun can't be stopped here.")
            return 2
        if args.action == "status":
            state = read_state()
            why = over(state) if state else "nothing was armed"
            if state is None or why:
                print(f"not armed: {why}")
                return 2
            print("\n".join(holds(state, read_plan(state)) or ["every other session is wrapped up"]))
            return 0
        state = armed()
        if args.action == "next":
            events = next_events(state, args.timeout, args.interval)
            print(json.dumps(events, indent=2))
            return 3 if events[0]["event"] == "holds" else 0
        if over(state):
            raise NotArmed(str(over(state)))
        if args.action == "stand-in":
            print(f"{stand_in(state, args.who)['name']}: its log counts while it waits")
            return 0
        return finish(state, args.apply, args.timeout)
    except (NotArmed, LookupError, OSError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
