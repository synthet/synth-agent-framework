#!/usr/bin/env python3
"""Close the Herdr spaces that hold nothing but idle shell prompts, for example after a wrap-up.

  list                  every space on this PC: empty, or what still runs in it, and the session ids on its screens
  close WHO ... | --all close these empty spaces (id, or a name that only one space has), or all empty ones

A space is empty when every tab in it is a terminal without an agent, without any process under its shell, and with an empty
PowerShell or cmd prompt that names the shell's folder. No other process may use its console either: that shows a program that
outlived the command that started it. This check needs Windows; elsewhere every space stays open. Any other prompt stays open, because it can't be told from program
output. A job inside the PowerShell process itself (Start-ThreadJob) can't be seen. Each space is checked again right before it is closed. Closing ends its shells, and the text on
their screens is gone, so the layout and the session ids found there are saved first: the ids in
~/.claude/session-orchestrator/sessions.jsonl (see "fanout.py saved"), the layout beside it.
Spaces of other machines are never listed or closed. The script types nothing.
Exit 0: done. Exit 1: Herdr failed. Exit 2: wrong usage. Exit 4: some of the chosen spaces were left open. Standard library only.
"""
from __future__ import annotations

import argparse
import ctypes
import importlib.util
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Optional, Sequence

POWERSHELL = {"pwsh", "powershell"}
CONSOLE = {"conhost", "openconsole"}  # Windows starts these beside a shell
UUID = r"([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})"
# Only the agents' own closing lines count: a screen can show other ids too.
ENDED = {
    "claude": re.compile(rf"Resume this session with:\s*\n\s*claude\b[^\n]*? --resume {UUID}\s*$", re.MULTILINE),
    "codex": re.compile(rf"^\s*To continue this session, run:?\s+codex resume {UUID}\s*$", re.MULTILINE),
}
HISTORY = "3000"  # lines of history to search for those
USER_IDLE = 10.0  # the space in front is closed only when nobody has used the keyboard or mouse for this long


def load(skill: str, script: str):
    """A script of a sibling skill, so that each fact is read in one place."""
    path = Path(__file__).resolve().parents[2] / skill / "scripts" / script
    if not path.is_file():
        sys.exit(f"{skill} must be installed next to session-wrapup (both ship in agent-ops)")
    name = f"{skill.replace('-', '_')}_for_spaces"
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)  # type: ignore[arg-type]
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    return module


fanout = load("session-fanout", "fanout.py")
watch = load("session-watch", "watch.py")


def processes() -> dict:
    """Every process on this PC: id -> (parent id, program name without .exe)."""
    if os.name != "nt":
        out = subprocess.run(["ps", "-Ao", "pid=,ppid=,comm="], capture_output=True, text=True, check=True).stdout
        parts = (line.split(None, 2) for line in out.splitlines())
        return {int(pid): (int(parent), os.path.basename(name).lstrip("-")) for pid, parent, name in parts}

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
        table[entry.pid] = (entry.parent, re.sub(r"\.exe$", "", entry.exe.lower()))
        more = kernel.Process32NextW(snapshot, ctypes.byref(entry))
    kernel.CloseHandle(snapshot)
    return table


# A process can use one console at a time, so this runs in a helper. Its own id is printed first.
ATTACHED = """
import ctypes, os, sys
kernel = ctypes.WinDLL("kernel32")
kernel.FreeConsole()
if not kernel.AttachConsole(ctypes.c_ulong(int(sys.argv[1]))):
    sys.exit(1)
ids = (ctypes.c_ulong * 4096)()
count = kernel.GetConsoleProcessList(ids, len(ids))
if not 0 < count <= len(ids):
    sys.exit(1)
print(os.getpid(), *ids[:count])
"""


def attached(shell: int) -> Optional[set]:
    """Every process that uses this shell's console. None: that can't be told, so treat the terminal as in use."""
    if os.name != "nt":
        return None
    try:
        done = subprocess.run([sys.executable, "-I", "-c", ATTACHED, str(shell)], capture_output=True, text=True, timeout=30,
                              creationflags=0x08000000)  # CREATE_NO_WINDOW
        helper, *ids = map(int, done.stdout.split())
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None
    return set(ids) - {helper} if done.returncode == 0 and shell in ids else None


def under(root: int, table: dict) -> list:
    """(id, name) of every process below this one, without Windows' console helpers."""
    found, todo, seen = [], [root], {root}
    while todo:
        parent = todo.pop()
        for pid, (above, name) in table.items():
            if above == parent and pid not in seen:
                seen.add(pid)
                todo.append(pid)
                if name not in CONSOLE:
                    found.append((pid, name))
    return found


def busy(item: dict, table: dict) -> Optional[str]:
    """What runs in this terminal beside its idle shell. A shell below the shell counts too: it can be a job.

    One exception: Herdr's launcher starts "pwsh -NoExit -Command ..." inside the first shell. That one shell is the
    terminal's own shell when it is the only process there, in front, and was started to stay open.
    """
    root = item.get("pid")
    if table.get(root, (0, ""))[1] not in POWERSHELL | {"cmd"}:
        return "its first process isn't a shell this script knows"
    found, front = under(root, table), item.get("foreground") or {}
    own = {root}
    if len(found) == 1 and found[0][0] == front.get("pid") and found[0][1] in POWERSHELL:
        if "-noexit" in [str(part).lower() for part in front.get("argv") or []]:
            own.add(found.pop()[0])
    if found:
        return f"{', '.join(sorted({name for _, name in found}))} runs in it"
    users = attached(root)
    if users is None:
        return "can't tell which programs use its console"
    others = {table.get(pid, (0, "a new process"))[1] for pid in users - own} - CONSOLE
    return f"{', '.join(sorted(others))} still uses its console" if others else None


def at_prompt(line: str, folder: object) -> bool:
    """Whether the line is an empty PowerShell or cmd prompt for this folder, and nothing else."""
    prompt = str(folder).replace("/", "\\").lower()
    return bool(folder) and line.strip().replace("/", "\\").lower() in (f"ps {prompt}>", f"{prompt}>")


def hc(*args: str) -> dict:
    return fanout.herdr_json("hc", "herdr-core", *args, "--json")


def look(address: str, table: dict) -> dict:
    """One terminal: why it isn't empty (None when it is), its folder, and the sessions that ended in it."""
    item = hc("get", address)
    folder = (item.get("foreground") or {}).get("cwd") or item.get("cwd")
    text = str(hc("read", address, "--lines", HISTORY).get("text") or "")
    ids = [{"agent": agent, "session_id": session_id} for agent, ended in ENDED.items()
           for session_id in dict.fromkeys(ended.findall(text))]
    lines = [line.rstrip() for line in text.splitlines() if line.strip()]
    why = None
    if item.get("status"):
        why = f"an agent runs in it ({item['status'].get('app')}, {item['status'].get('state')})"
    elif item.get("state") != "finished":
        why = busy(item, table)
        if why is None and not (lines and at_prompt(lines[-1], folder)):
            why = "no empty prompt that names its folder: something may run or be typed there"
    return {"terminal": address, "why": why, "cwd": folder, "ids": ids}


def spaces() -> list:
    return [space for space in fanout.herdr_app("ls")["spaces"] if not space.get("machine")]


def judge(space: dict, table: dict) -> dict:
    """The space with its tabs, and every reason why it isn't empty."""
    tabs, reasons = [], []
    for tab in space["tabs"]:
        found = [look(pane["terminal"], table) for pane in tab.get("terminals", [])]
        reasons += [f"{tab['name']}: {item['why']}" for item in found if item["why"]]
        if not found:
            reasons.append(f"{tab['name']}: it isn't a terminal")
        if any(pane.get("sub_agents") for pane in tab.get("terminals", [])):
            reasons.append(f"{tab['name']}: it has sub-agents")
        tabs.append({"name": tab["name"], "terminals": found})
    return {"id": space["id"], "name": space["name"], "active": bool(space.get("active")), "tabs": tabs, "reasons": reasons}


def sessions(space: dict) -> list:
    return [{"name": tab["name"], "cwd": item["cwd"], **found}
            for tab in space["tabs"] for item in tab["terminals"] for found in item["ids"]]


def describe(space: dict) -> str:
    lines = [f"{space['name']} | {space['id']} | {len(space['tabs'])} tabs | {'; '.join(space['reasons']) or 'empty'}"]
    lines += [f"    {s['name']} | {s['session_id']} | {fanout.resume_command(s['session_id'], s['agent'])}" for s in sessions(space)]
    return "\n".join(lines + [f"    {name} | no session id on its screen" for name in unnamed(space)])


def unnamed(space: dict) -> list:
    """Idle tabs whose screen shows no ended session: nothing is saved for these."""
    return [tab["name"] for tab in space["tabs"]
            if tab["terminals"] and not any(item["ids"] or item["why"] for item in tab["terminals"])]


def choose(who: Sequence[str], found: Sequence[dict]) -> list:
    chosen = []
    for name in who:
        match = [space for space in found if name in (space["id"], space["name"])]
        if len(match) != 1:
            raise LookupError(f"{len(match)} spaces on this PC are called {name!r}; use an id from list")
        chosen += [space for space in match if space not in chosen]
    return chosen


def gone(space: dict) -> Optional[str]:
    """None once the space and its shells are gone, else what is left after 10 seconds."""
    mine = {item["terminal"] for tab in space["tabs"] for item in tab["terminals"]}
    left: Optional[str] = None
    for _ in range(20):
        live = {t["address"] for t in hc("ls", "--all")["terminals"] if t.get("state") != "finished"}
        if any(other["id"] == space["id"] for other in spaces()):
            left = "it is still there"
        elif mine & live:
            left = f"its tabs are gone, but these terminals still run: {', '.join(sorted(mine & live))}"
        else:
            return None
        time.sleep(0.5)
    return left


def close(chosen: Sequence[dict], record: Path) -> int:
    """Close each space that is still empty. Nothing is closed before the layout and the ids are saved."""
    record.parent.mkdir(parents=True, exist_ok=True)
    record.write_text(json.dumps(list(chosen), indent=2), encoding="utf-8")
    print(f"record: {record}")
    left = 0
    for before in chosen:
        now = next((space for space in spaces() if space["id"] == before["id"]), None)
        if now is None:
            print(f"{before['name']} | already gone")
            continue
        space = judge(now, processes())
        reasons = list(space["reasons"])
        if space["active"] and (watch.idle_seconds() or 0) < USER_IDLE:
            reasons.append("it is in front and the user is active")
        if not reasons:
            fanout.remember("wrapup", sessions(space))
            fanout.herdr_app("do", "space.close", json.dumps({"id": space["id"], "confirmed": True}))
            rest = gone(space)
            reasons = [rest] if rest else []
        left += bool(reasons)
        print(f"{space['name']} | " + (f"LEFT: {'; '.join(reasons)}" if reasons else "closed"), flush=True)
        if not reasons and unnamed(space):
            print(f"    no session id was on the screen of: {', '.join(unnamed(space))}")
    return 4 if left else 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("list", help="show the spaces; changes nothing")
    closer = actions.add_parser("close", help="close empty spaces")
    closer.add_argument("who", nargs="*")
    closer.add_argument("--all", action="store_true", help="every empty space")
    args = parser.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):  # a pipe on Windows can't print every name otherwise
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    if args.action == "close" and bool(args.who) == args.all:
        parser.error("name the spaces to close, or use --all")
    try:
        table = processes()
        found = [judge(space, table) for space in spaces()]
        if args.action == "list":
            print("\n".join(map(describe, found)))
            return 0
        chosen = [space for space in found if not space["reasons"]] if args.all else choose(args.who, found)
        if not chosen:
            print("no empty space")
            return 0
        stamp = time.strftime("%Y%m%d-%H%M%S")
        return close(chosen, fanout.record_file().with_name(f"spaces-{stamp}-{os.getpid()}.json"))
    except fanout.HerdrError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    except LookupError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
