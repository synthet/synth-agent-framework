#!/usr/bin/env python3
"""Start several Claude Code sessions in Synth Term (the Warp fork), one tab each, from a plan file.

  check PLAN   validate the plan and show free memory; writes nothing
  write PLAN   validate, then write the layout file and print its link
  open NAME    open a layout this script wrote: this STARTS the sessions
  clean NAME   remove a layout this script wrote
  status       running Claude Code sessions on this PC: name, state, what it waits for, folder
  list         layouts this script wrote that are still there

Plan (JSON, paths absolute, "group" optional):
  {"name": "monday", "sessions": [
    {"name": "gallery", "group": "Photo", "cwd": "/src/gallery", "prompt_file": "/src/notes/.local/gallery.md"}]}

Each tab runs "claude -n <name> <prompt>" in its folder. Sessions with the same group share one named, coloured tab
group. The prompt is read from the file when the tab opens, so keep the file until the session has started.
Exit 1: the plan was refused. Exit 2: wrong usage or a missing layout. Standard library only.
Set SYNTH_TERM_DATA_DIR or --data-dir when the app keeps its data somewhere else.
"""
from __future__ import annotations

import argparse
import ctypes
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Sequence

MARK = "# written by session-fanout; safe to delete"
SCHEME = "warposs"
COLORS = ("blue", "green", "magenta", "yellow", "cyan", "red")
MAX_SESSIONS = 6
MAX_PROMPT = 20_000  # Windows refuses a command line over 32,767 characters
NAME = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
SECRET = re.compile(
    r"gh[pousr]_[A-Za-z0-9]{20,}|github_pat_\w{20,}|\bsk-[\w-]{20,}|\bapikey_\w{16,}|\bAKIA[0-9A-Z]{16}\b"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY"
)


def layout_dir(data_dir: str | None) -> Path:
    base = data_dir or os.environ.get("SYNTH_TERM_DATA_DIR")
    if not base:
        if os.name != "nt" or not os.environ.get("APPDATA"):
            raise SystemExit("error: pass --data-dir, the Synth Term data folder")
        base = os.path.join(os.environ["APPDATA"], "github", "synthet.Warp", "data")
    if not Path(base).is_dir():
        raise SystemExit(f"error: no Synth Term data folder at {base}")
    return Path(base) / "launch_configurations"


def layout_path(folder: Path, name: str) -> Path:
    if not NAME.fullmatch(name):
        raise SystemExit("error: a layout name uses lowercase letters, digits and single hyphens")
    return folder / f"fanout-{name}.yaml"


def ours(path: Path) -> bool:
    try:
        with path.open(encoding="utf-8") as handle:
            return handle.readline().strip() == MARK
    except (OSError, UnicodeDecodeError):
        return False


def committable(path: Path) -> bool:
    """True when the file sits in a git checkout that does not ignore it."""
    try:
        inside = subprocess.run(["git", "rev-parse", "--is-inside-work-tree"], cwd=path.parent, capture_output=True)
        if inside.returncode:
            return False
        return subprocess.run(["git", "check-ignore", "-q", str(path)], cwd=path.parent).returncode != 0
    except OSError:
        return False


def trusted(cwd: Path, state: Path | None = None) -> bool | None:
    """Whether Claude Code already trusts the folder or a parent. None: can't tell.

    One folder can be listed under several spellings. If they disagree, it counts as not trusted.
    """
    try:
        data = json.loads((state or Path.home() / ".claude.json").read_text(encoding="utf-8"))
        known: dict[str, bool] = {}
        for folder, value in data["projects"].items():
            key = os.path.normcase(os.path.normpath(folder))
            known[key] = known.get(key, True) and value.get("hasTrustDialogAccepted") is True
        return any(known.get(os.path.normcase(os.path.normpath(p))) for p in (cwd, *cwd.parents))
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def alive(pid: int) -> bool:
    if os.name != "nt":
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            return True
        return True
    kernel = ctypes.windll.kernel32  # os.kill(pid, 0) isn't a harmless probe on Windows
    kernel.OpenProcess.restype = ctypes.c_void_p
    handle = kernel.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return False
    code = ctypes.c_ulong()
    kernel.GetExitCodeProcess(ctypes.c_void_p(handle), ctypes.byref(code))
    kernel.CloseHandle(ctypes.c_void_p(handle))
    return code.value == 259  # STILL_ACTIVE


def running(folder: Path | None = None) -> list[dict]:
    """Interactive Claude Code sessions whose process still runs, from Claude Code's own session files."""
    found = []
    for path in sorted((folder or Path.home() / ".claude" / "sessions").glob("*.json")):
        try:
            item = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(item.get("cwd"), str) and item.get("kind", "interactive") == "interactive" and alive(int(item["pid"])):
                found.append(item)
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            continue
    return found


def free_memory() -> str | None:
    """Free RAM and commit on Windows. Running out of commit ends the terminal and every session in it."""
    if os.name != "nt":
        return None

    class Status(ctypes.Structure):
        _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong)] + [
            (field, ctypes.c_ulonglong)
            for field in ("ram", "ram_free", "commit", "commit_free", "virtual", "virtual_free", "extended")
        ]

    status = Status()
    status.length = ctypes.sizeof(Status)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
        return None
    return f"free memory: {status.ram_free / 2**30:.0f} GB RAM, {status.commit_free / 2**30:.0f} GB commit"


def check_prompt(path: Path) -> list[str]:
    if not path.is_absolute() or not path.is_file():
        return [f"prompt file must be an existing absolute path: {path}"]
    try:
        text = path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError:
        return ["prompt file is not UTF-8"]
    found = []
    if not text.strip():
        found.append("prompt is empty")
    if text.lstrip().startswith("-"):
        found.append("prompt starts with '-', so claude would read it as an option")
    if len(text) > MAX_PROMPT:
        found.append(f"prompt is over {MAX_PROMPT} characters; point to a file instead")
    if SECRET.search(text):
        found.append("prompt looks like it contains a secret")
    if committable(path):
        found.append("prompt file is in a git checkout that does not ignore it")
    return found


def check(
    plan: object, limit: int = MAX_SESSIONS, state: Path | None = None, live: Sequence[dict] = ()
) -> tuple[list[str], list[str]]:
    """Return (errors, warnings). `live` is the list from running()."""
    if not isinstance(plan, dict) or not isinstance(plan.get("sessions"), list) or not plan["sessions"]:
        return ['the plan needs "name" and a non-empty "sessions" list'], []
    errors, warnings = [], []
    if not NAME.fullmatch(str(plan.get("name", ""))):
        errors.append("plan name: use lowercase letters, digits and single hyphens")
    if len(plan["sessions"]) > limit:
        errors.append(f"{len(plan['sessions'])} sessions, over the limit of {limit} (--max raises it)")
    names, folders = set(), set()
    busy = {os.path.normcase(os.path.normpath(item["cwd"])): item.get("name") or "unnamed" for item in live}
    for number, item in enumerate(plan["sessions"], 1):
        if not isinstance(item, dict) or not all(isinstance(item.get(k), str) for k in ("name", "cwd", "prompt_file")):
            errors.append(f'session {number}: needs text values for "name", "cwd" and "prompt_file"')
            continue
        label = item["name"]
        if not NAME.fullmatch(label):
            errors.append(f"session {number}: name must use lowercase letters, digits and single hyphens")
        if label in names:
            errors.append(f"{label}: the name is used twice")
        names.add(label)
        group = item.get("group")
        if group is not None and not (isinstance(group, str) and group.strip() and group.isprintable()):
            errors.append(f"{label}: group must be a short text")
        cwd = Path(item["cwd"])
        if not cwd.is_absolute() or not cwd.is_dir():
            errors.append(f"{label}: cwd must be an existing absolute folder: {cwd}")
        else:
            key = os.path.normcase(str(cwd.resolve()))
            if key in folders:
                errors.append(f"{label}: another session already uses {cwd}")
            folders.add(key)
            other = busy.get(os.path.normcase(os.path.normpath(cwd)))
            if other:
                warnings.append(f"{label}: the session '{other}' already runs in {cwd}")
            known = trusted(cwd, state)
            if known is not True:
                why = "is not trusted yet" if known is False else "may not be trusted"
                warnings.append(f"{label}: the folder {why}; the tab will wait for the user's answer")
        errors += [f"{label}: {problem}" for problem in check_prompt(Path(item["prompt_file"]))]
    return errors, warnings


def command(name: str, prompt_file: str, shell: str) -> str:
    if shell == "pwsh":
        quoted = prompt_file.replace("'", "''")
        return f"claude -n {name} (Get-Content -Raw -Encoding utf8 -LiteralPath '{quoted}')"
    quoted = prompt_file.replace("'", "'\\''")
    return f"claude -n {name} \"$(cat '{quoted}')\""


def render(plan: dict, shell: str) -> str:
    def text(value: str) -> str:
        return json.dumps(value, ensure_ascii=False)  # a JSON string is a valid double-quoted YAML scalar

    groups = list(dict.fromkeys(item["group"] for item in plan["sessions"] if item.get("group")))
    # A group's tabs must sit side by side; ungrouped tabs come last.
    sessions = sorted(plan["sessions"], key=lambda i: groups.index(i["group"]) if i.get("group") else len(groups))
    lines = [MARK, f"name: {text('fanout-' + plan['name'])}", "windows:", "  - active_tab_index: 0", "    tabs:"]
    for item in sessions:
        lines += [
            f"      - title: {text(item['name'])}",
            *([f"        group: {groups.index(item['group'])}"] if item.get("group") else []),
            "        layout:",
            f"          cwd: {text(item['cwd'])}",
            "          commands:",
            f"            - exec: {text(command(item['name'], item['prompt_file'], shell))}",
        ]
    if groups:
        lines.append("    tab_groups:")
        for number, group in enumerate(groups):
            lines += [f"      - name: {text(group)}", f"        color: {COLORS[number % len(COLORS)]}"]
    return "\n".join(lines) + "\n"


def open_link(link: str) -> None:
    if os.name == "nt":
        os.startfile(link)  # type: ignore[attr-defined]
    else:
        subprocess.run(["open" if sys.platform == "darwin" else "xdg-open", link], check=True)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--data-dir", help="Synth Term data folder")
    sub = parser.add_subparsers(dest="action", required=True)
    for action in ("check", "write"):
        cmd = sub.add_parser(action)
        cmd.add_argument("plan", type=Path)
        cmd.add_argument("--max", type=int, default=MAX_SESSIONS, help=f"session limit (default {MAX_SESSIONS})")
        cmd.add_argument("--shell", choices=("pwsh", "posix"), default="pwsh" if os.name == "nt" else "posix")
    for action in ("open", "clean"):
        sub.add_parser(action).add_argument("name")
    sub.add_parser("list")
    sub.add_parser("status")
    args = parser.parse_args(argv)

    if args.action == "status":
        for item in running():
            waits = f" ({item['waitingFor']})" if item.get("waitingFor") else ""
            print(f"{item.get('name') or 'unnamed'} | {item.get('status') or 'unknown'}{waits} | {item['cwd']}")
        return 0
    if args.action in ("check", "write"):
        try:
            plan = json.loads(args.plan.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError) as exc:
            print(f"error: can't read the plan: {exc}", file=sys.stderr)
            return 2
        errors, warnings = check(plan, args.max, live=running())
        for line in warnings:
            print(f"warning: {line}")
        for line in errors:
            print(f"refused: {line}")
        if errors:
            return 1
        if args.action == "check":
            print(f"ok: {len(plan['sessions'])} sessions")
            print(free_memory() or "free memory: unknown")
            return 0
        path = layout_path(layout_dir(args.data_dir), plan["name"])
        if path.exists():
            print(f"error: {path} exists; run clean {plan['name']} first", file=sys.stderr)
            return 2
        path.parent.mkdir(exist_ok=True)
        path.write_text(render(plan, args.shell), encoding="utf-8", newline="\n")
        print(f"wrote: {path}\nlink: {SCHEME}://launch/fanout-{plan['name']}")
        return 0

    folder = layout_dir(args.data_dir)
    if args.action == "list":
        for path in sorted(folder.glob("fanout-*.yaml")):
            if ours(path):
                print(path.stem.removeprefix("fanout-"))
        return 0
    path = layout_path(folder, args.name)
    if not ours(path):
        print(f"error: no layout of mine at {path}", file=sys.stderr)
        return 2
    if args.action == "open":
        open_link(f"{SCHEME}://launch/{path.stem}")
        print(f"opened: {path.stem}. Check each session, then run clean {args.name}")
    else:
        path.unlink()
        print(f"removed: {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
