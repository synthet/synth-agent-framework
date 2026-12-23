#!/usr/bin/env python3
"""Start Claude Code sessions in Synth Term or Herdr, and Codex sessions in Herdr, from a plan file.

  check PLAN   validate the plan and show free memory; writes nothing
  write PLAN   validate, then write the layout file and print its link
  open NAME    check the plan again, then open its layout: this STARTS the sessions
  herdr PLAN   check the plan, then open its sessions in the running Herdr window: this STARTS them
  verify NAME  compare the running sessions and their first message with the plan; also takes the plan file
  clean NAME   remove a layout this script wrote, unless it was changed since
  status       running Claude Code sessions on this PC: name, state, what it waits for, folder
  list         layouts this script wrote that are still there
  saved        the sessions that fan-out and wrap-up recorded: id, name, folder and the command that reopens each one

Plan (JSON, paths absolute; "agent" is "claude" by default or "codex" for Herdr):
  {"name": "monday", "sessions": [
    {"name": "gallery-crop-fix", "group": "gallery", "cwd": "/src/gallery", "prompt_file": "/src/notes/.local/gallery.md"}]}
An entry with "resume": "<session id>" instead of "prompt_file" reopens that conversation. One that still runs is skipped.

Each tab runs its chosen agent in its folder. Sessions with the same group share one named, coloured tab
group, or one Herdr space. The prompt is read from the file when the tab opens, so keep the file until the session has started.
Exit 1: the plan was refused. Exit 2: wrong usage or a missing layout. Standard library only.
Set SYNTH_TERM_DATA_DIR or --data-dir when the app keeps its data somewhere else. "verify" records the session ids in
~/.claude/session-orchestrator/sessions.jsonl (SESSION_ORCHESTRATOR_DIR changes the folder).
"""
from __future__ import annotations

import argparse
import ctypes
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Sequence

MARK = "# written by session-fanout; safe to delete"
PLAN = "# plan: "  # the second line holds the plan, so open and clean can check the file
SCHEME = "warposs"
COLORS = ("blue", "green", "magenta", "yellow", "cyan", "red")
MAX_SESSIONS = 6
MAX_PROMPT = 20_000  # Windows refuses a command line over 32,767 characters
SESSION_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
NAME = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
SECRET = re.compile(
    r"\bgh[pousr]_[A-Za-z0-9]{20,}|\bgithub_pat_\w{20,}|\bsk-[\w-]{20,}|\bapikey_\w{16,}|\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"
    r"|\bxox[abprs]-[\w-]{10,}|\bAIza[\w-]{35}|\bhf_[A-Za-z0-9]{20,}|\beyJ[\w-]{10,}\.eyJ[\w-]{10,}\.[\w-]{10,}"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY|(?i:\bbearer\s+[\w.~+/-]{20,})|\b[a-z][a-z0-9+.-]*://[^\s:/@]+:[^\s:/@]+@"
    r"|(?i:\b(?:api[_-]?key|(?:auth|access)[_-]?token|client[_-]?secret|passw(?:or)?d)\b\s*[:=]\s*[\"'][\w+/=-]{16,})"
)
# PowerShell accepts these four curly quotes wherever it accepts a straight single quote.
PWSH_QUOTE = re.compile("(['" + "".join(map(chr, (0x2018, 0x2019, 0x201A, 0x201B))) + "])")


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


def read_layout(path: Path) -> dict | None:
    """The plan in a layout this script wrote. None: not ours, or changed since."""
    try:
        text = path.read_bytes().decode("utf-8")
        mark, plan_line, _ = text.split("\n", 2)
        if mark != MARK or not plan_line.startswith(PLAN):
            return None
        plan = json.loads(plan_line[len(PLAN) :])
        return plan if render(plan, plan["shell"]) == text else None
    except (OSError, ValueError, LookupError, TypeError, AttributeError):
        return None


def same_name(path: Path) -> Path | None:
    """Another layout file with the same layout name. The app could open that one instead."""
    name = re.compile(rf"^\W*name\W+{re.escape(path.stem)}\W*$", re.IGNORECASE | re.MULTILINE)
    for other in path.parent.iterdir():
        if other != path and other.is_file() and name.search(other.read_text(encoding="utf-8", errors="replace")):
            return other
    return None


def git(folder: str | Path, *args: str) -> subprocess.CompletedProcess:
    env = {**os.environ, "LC_ALL": "C"}  # commit_risk reads git's message
    return subprocess.run(["git", *args], cwd=folder, capture_output=True, encoding="utf-8", errors="replace", env=env)


def checkout(folder: str) -> str:
    """A key for the git checkout the folder is in, or for the folder itself outside git."""
    plain = os.path.realpath(re.sub(r"^\\\\\?\\(?!UNC\\)", "", folder))
    try:
        found = git(plain, "rev-parse", "--show-toplevel")
        if found.returncode == 0:
            plain = os.path.realpath(found.stdout.strip())
    except OSError:
        pass
    return os.path.normcase(plain)


def commit_risk(path: Path) -> str | None:
    """Why git could commit the prompt file, or None when it can't."""
    try:
        inside = git(path.parent, "rev-parse", "--is-inside-work-tree")
        if inside.returncode:
            if "not a git repository" in inside.stderr:
                return None
            return "can't tell whether git ignores the prompt file"
        if git(path.parent, "check-ignore", "-q", str(path)).returncode:
            return "prompt file is in a git checkout that does not ignore it"
        return None
    except OSError:
        return "can't tell whether git ignores the prompt file"


def trusted(cwd: Path, state: Path | None = None) -> bool | None:
    """Whether Claude Code already trusts the folder or a parent. None: can't tell.

    One folder can be listed under several spellings, and they can disagree.
    """
    try:
        data = json.loads((state or Path.home() / ".claude.json").read_text(encoding="utf-8"))
        known: dict[str, set[bool]] = {}
        for folder, value in data["projects"].items():
            key = os.path.normcase(os.path.normpath(folder))
            known.setdefault(key, set()).add(value.get("hasTrustDialogAccepted") is True)
        found = [known.get(os.path.normcase(os.path.normpath(p)), {False}) for p in (cwd, *cwd.parents)]
        return True if {True} in found else None if {True, False} in found else False
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def alive(pid: int, started: object = None) -> bool:
    """Whether the process runs. On Windows, "started" (its creation time) catches a reused process id."""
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


def running(folder: Path | None = None) -> list[dict]:
    """Interactive Claude Code sessions whose process still runs, from Claude Code's own session files."""
    found = []
    for path in sorted((folder or Path.home() / ".claude" / "sessions").glob("*.json")):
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


def state_of(session: dict) -> str:
    waits = f" ({session['waitingFor']})" if session.get("waitingFor") else ""
    return f"{session.get('status') or 'unknown'}{waits}"


def first_message(session_id: str, projects: Path | None = None) -> str | None:
    """The first user message in a session's transcript."""
    for path in (projects or Path.home() / ".claude" / "projects").glob(f"*/{session_id}.jsonl"):
        with path.open(encoding="utf-8") as lines:
            for line in lines:
                try:
                    entry = json.loads(line)
                    if entry.get("type") == "user" and not entry.get("isMeta"):
                        text = entry["message"]["content"]
                        return text if isinstance(text, str) else "".join(part.get("text", "") for part in text)
                except (ValueError, KeyError, TypeError, AttributeError):
                    continue
    return None


def record_file() -> Path:
    folder = os.environ.get("SESSION_ORCHESTRATOR_DIR")
    return Path(folder or Path.home() / ".claude" / "session-orchestrator") / "sessions.jsonl"


def saved() -> list[dict]:
    """The recorded sessions, each one once with its newest entry, oldest first."""
    latest: dict[str, dict] = {}
    try:
        lines = record_file().read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return []
    for line in lines:
        try:
            entry = json.loads(line)
            latest.pop(entry["session_id"], None)
            latest[entry["session_id"]] = entry
        except (ValueError, LookupError, TypeError):
            continue
    return list(latest.values())


def remember(source: str, sessions: Sequence[dict]) -> None:
    """Add sessions to the record, so that they can be reopened after their tabs, or this PC, were closed."""
    keys = ("agent", "name", "session_id", "cwd")
    known = {entry["session_id"]: entry for entry in saved()}
    fresh = [{"agent": "claude", **{key: item[key] for key in keys if item.get(key)}} for item in sessions]
    fresh = [item for item in fresh if any(known.get(item["session_id"], {}).get(key) != value for key, value in item.items())]
    if fresh:
        record_file().parent.mkdir(parents=True, exist_ok=True)
        with record_file().open("a", encoding="utf-8") as record:
            for item in fresh:
                record.write(json.dumps({"at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "source": source, **item}) + "\n")


def resume_command(session_id: str, agent: str = "claude") -> str:
    return f"codex resume {session_id}" if agent == "codex" else f"claude --resume {session_id}"


def codex_id(cwd: str, prompt: str, root: Path | None = None) -> str | None:
    """The id of the newest Codex conversation in this folder that started with this prompt."""
    files = (root or Path.home() / ".codex" / "sessions").glob("*/*/*/rollout-*.jsonl")
    for path in sorted(files, key=lambda p: p.name[:27], reverse=True)[:50]:
        try:
            with path.open(encoding="utf-8") as lines:
                meta = json.loads(next(lines))["payload"]
                if checkout(meta["cwd"]) != checkout(cwd):
                    continue
                for _, line in zip(range(60), lines):
                    entry = json.loads(line).get("payload") or {}
                    if entry.get("role") == "user" and any(
                        part.get("text", "").split() == prompt.split() for part in entry.get("content") or []
                    ):
                        return meta["id"]
        except (OSError, ValueError, LookupError, TypeError, AttributeError, StopIteration):
            continue
    return None


def record_ids(plan: dict, live: Sequence[dict]) -> bool:
    """Save the id of every session in the plan. Say which one has none yet."""
    found, complete = [], True
    for item in plan["sessions"]:
        agent = item.get("agent", "claude")
        if item.get("resume"):
            session_id = item["resume"]
        elif agent == "codex":
            session_id = codex_id(item["cwd"], Path(item["prompt_file"]).read_text(encoding="utf-8-sig"))
        else:
            session_id = next((s.get("sessionId") for s in live if s.get("name") == item["name"]), None)
        if session_id:
            found.append({"agent": agent, "name": item["name"], "session_id": session_id, "cwd": item["cwd"]})
            print(f"{item['name']} | id {session_id} | reopen with: {resume_command(session_id, agent)}")
        else:
            complete = False
            print(f"{item['name']} | no session id yet: run verify again once it has started")
    remember("fanout", found)
    return complete


def verify(plan: dict, live: Sequence[dict], projects: Path | None = None) -> bool:
    """Verify Claude's first message and identify live Codex sessions through Herdr."""
    good = True
    terminals = herdr_sessions() if any(item.get("agent") == "codex" for item in plan["sessions"]) else []
    for item in plan["sessions"]:
        if item.get("resume") and item.get("agent") != "codex":
            session = next((s for s in live if s.get("sessionId") == item["resume"]), None)
            good = good and session is not None
            print(f"{item['name']} | " + (f"{state_of(session)} | same conversation" if session else "not running: look at its tab"))
            continue
        if item.get("agent") == "codex":
            session = next((s for s in terminals if s["agent"] == "codex" and s["name"] == item["name"]
                            and checkout(s["cwd"]) == checkout(item["cwd"])), None)
            if session is None:
                print(f"{item['name']} | Codex not verified: inspect its Herdr tab for a prompt or launch error")
                good = False
            else:
                terminal = herdr_json("hc", "herdr-core", "get", session["terminal"], "--json")
                foreground = terminal.get("foreground") or {}
                argv = foreground.get("argv") or []
                expected = item.get("resume") or Path(item["prompt_file"]).read_text(encoding="utf-8-sig")
                same = bool(argv and isinstance(argv[-1], str) and argv[-1].split() == expected.split())
                good = good and same
                result = ("launch received the whole prompt" if not item.get("resume") else "same conversation") if same else "prompt unverified; inspect the Herdr tab"
                print(f"{item['name']} | {state_of(session)} | {result}")
            continue
        session = next((s for s in live if s.get("name") == item["name"]), None)
        if session is None:
            print(f"{item['name']} | not running: its tab may wait for folder trust, or it failed")
            good = False
            continue
        got = first_message(str(session.get("sessionId")), projects)
        try:
            same = got is not None and got.split() == Path(item["prompt_file"]).read_text(encoding="utf-8-sig").split()
        except OSError:
            same = False
        good = good and same
        result = "prompt arrived whole" if same else "PROMPT DIFFERS OR IS MISSING"
        print(f"{item['name']} | {state_of(session)} | {result}")
    return good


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
        found.append("prompt starts with '-', so the agent could read it as an option")
    if len(text) > MAX_PROMPT:
        found.append(f"prompt is over {MAX_PROMPT} characters; point to a file instead")
    if SECRET.search(text):
        found.append("prompt looks like it contains a secret")
    risk = commit_risk(path)
    if risk:
        found.append(risk)
    return found


def check(
    plan: object, limit: int = MAX_SESSIONS, state: Path | None = None, live: Sequence[dict] = ()
) -> tuple[list[str], list[str]]:
    """Return (errors, warnings). `live` is the list from running()."""
    if not isinstance(plan, dict) or not isinstance(plan.get("sessions"), list) or not plan["sessions"]:
        return ['the plan needs "name" and a non-empty "sessions" list'], []
    errors, warnings = [], []
    if not isinstance(plan.get("name"), str) or not NAME.fullmatch(plan["name"]):
        errors.append("plan name: use lowercase letters, digits and single hyphens")
    if len(plan["sessions"]) > limit:
        errors.append(f"{len(plan['sessions'])} sessions, over the limit of {limit} (--max raises it)")
    names, folders, reopened = set(), set(), set()
    live_ids = {item.get("sessionId") for item in live}
    live_names = {item.get("name") for item in live}
    busy = {checkout(item["cwd"]): item.get("name") or "unnamed" for item in live}
    for number, item in enumerate(plan["sessions"], 1):
        source = "resume" if isinstance(item, dict) and "resume" in item else "prompt_file"
        if not isinstance(item, dict) or not all(isinstance(item.get(k), str) for k in ("name", "cwd", source)):
            errors.append(f'session {number}: needs text values for "name", "cwd" and "prompt_file" (or "resume")')
            continue
        if source == "resume" and ("prompt_file" in item or not SESSION_ID.fullmatch(item["resume"])):
            errors.append(f'session {number}: "resume" must be a full session id, without a "prompt_file"')
            continue
        label = item["name"]
        agent = item.get("agent", "claude")
        if source == "resume":  # a second copy of a conversation would go on separately
            if item["resume"] in live_ids | reopened:
                errors.append(f"{label}: this conversation already runs, or is in the plan twice")
            reopened.add(item["resume"])
        if agent not in ("claude", "codex"):
            errors.append(f"{label}: agent must be claude or codex")
        if not NAME.fullmatch(label):
            errors.append(f"session {number}: name must use lowercase letters, digits and single hyphens")
        if label in names:
            errors.append(f"{label}: the name is used twice")
        names.add(label)
        if label in live_names:
            errors.append(f"{label}: a session with this name already runs")
        if not (item["cwd"] + item[source]).isprintable():
            errors.append(f"session {number}: cwd or prompt_file has an unprintable character")
            continue
        group = item.get("group")
        if group is not None and not (isinstance(group, str) and group.strip() and group.isprintable()):
            errors.append(f"{label}: group must be a short text")
        cwd = Path(item["cwd"])
        if not cwd.is_absolute() or not cwd.is_dir():
            errors.append(f"{label}: cwd must be an existing absolute folder: {cwd}")
        else:
            key = checkout(item["cwd"])
            if key in folders:  # reopened sessions shared it before
                (warnings if source == "resume" else errors).append(
                    f"{label}: another session in this plan uses the same checkout: {cwd}")
            folders.add(key)
            if key in busy:
                text = f"{label}: the session '{busy[key]}' already runs in the checkout of {cwd}"
                if item.get("allow_live") is True or source == "resume":
                    warnings.append(text)
                else:
                    errors.append(f'{text}; if the user wants both, set "allow_live": true')
            known = trusted(cwd, state) if agent == "claude" else None
            if known is not True:
                why = "is not trusted yet" if known is False else "may ask for trust"
                warnings.append(f"{label}: the folder {why}; the tab then waits for the user's answer")
        if source == "prompt_file":
            errors += [f"{label}: {problem}" for problem in check_prompt(Path(item["prompt_file"]))]
        elif not conversation(item["resume"], agent):
            errors.append(f"{label}: this PC has no saved conversation {item['resume']}")
    return errors, warnings


def conversation(session_id: str, agent: str = "claude") -> bool:
    """Whether the agent can still find this conversation on this PC."""
    if agent == "codex":
        return any((Path.home() / ".codex" / "sessions").glob(f"*/*/*/rollout-*{session_id}.jsonl"))
    return any((Path.home() / ".claude" / "projects").glob(f"*/{session_id}.jsonl"))


def command(name: str, prompt_file: str, shell: str, agent: str = "claude") -> str:
    launch = "codex --" if agent == "codex" else f"claude -n {name}"
    if shell == "pwsh":
        quoted = PWSH_QUOTE.sub(r"\1\1", prompt_file)
        return f"{launch} (Get-Content -Raw -Encoding utf8 -LiteralPath '{quoted}')"
    quoted = prompt_file.replace("'", "'\\''")
    return f"{launch} \"$(cat '{quoted}')\""


def launch(item: dict, shell: str) -> str:
    agent = item.get("agent", "claude")
    if item.get("resume"):
        return resume_command(item["resume"], agent)
    return command(item["name"], item["prompt_file"], shell, agent)


def render(plan: dict, shell: str) -> str:
    def text(value: str) -> str:
        return json.dumps(value, ensure_ascii=False)  # a JSON string is a valid double-quoted YAML scalar

    groups = list(dict.fromkeys(item["group"] for item in plan["sessions"] if item.get("group")))
    # A group's tabs must sit side by side; ungrouped tabs come last.
    sessions = sorted(plan["sessions"], key=lambda i: groups.index(i["group"]) if i.get("group") else len(groups))
    lines = [MARK, PLAN + json.dumps({**plan, "shell": shell}), f"name: {text('fanout-' + plan['name'])}"]
    lines += ["windows:", "  - active_tab_index: 0", "    tabs:"]
    for item in sessions:
        lines += [
            f"      - title: {text(item['name'])}",
            *([f"        group: {groups.index(item['group'])}"] if item.get("group") else []),
            "        layout:",
            f"          cwd: {text(item['cwd'])}",
            *(['          shell: "pwsh"'] if shell == "pwsh" else []),
            "          commands:",
            f"            - exec: {text(launch(item, shell))}",
        ]
    if groups:
        lines.append("    tab_groups:")
        for group in groups:
            # From the name, as session-names does for Herdr spaces: a group keeps its color in every window and on every PC.
            number = hashlib.sha256(group.casefold().encode("utf-8")).digest()[0]
            lines += [f"      - name: {text(group)}", f"        color: {COLORS[number % len(COLORS)]}"]
    return "\n".join(lines) + "\n"


class HerdrError(RuntimeError):
    """Herdr isn't there, or refused a command."""


def herdr_json(program: str, install: str, *args: str) -> dict:
    """Read the structured reply from the Herdr window or core."""
    path = shutil.which(program)
    if not path and os.environ.get("LOCALAPPDATA"):
        path = str(Path(os.environ["LOCALAPPDATA"], "Programs", install, f"{program}.exe"))
    try:
        done = subprocess.run(
            [path or program, *args], capture_output=True, encoding="utf-8", errors="replace", timeout=60
        )
        answer = json.loads(done.stdout)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise HerdrError(f"{program} {args[0]}: {exc}") from exc
    except ValueError as exc:
        raise HerdrError(f"{program} {args[0]}: no JSON answer (is Herdr running?)") from exc
    if not isinstance(answer, dict) or done.returncode or "error" in answer:
        error = answer.get("error", answer) if isinstance(answer, dict) else answer
        raise HerdrError(f"{program} {args[0]}: {error}")
    return answer


def herdr_app(*args: str) -> dict:
    """One command to the window that is open: Synth Mux, or Herdr, from which it was forked and which has the same commands."""
    try:
        herdr_json("synth-mux", "synth-mux", "ls")
        program = "synth-mux"
    except HerdrError as problem:
        try:
            herdr_json("herdr-app", "herdr-app", "ls")
        except HerdrError:
            raise problem from None
        program = "herdr-app"
    return herdr_json(program, program, *args)


def herdr_sessions() -> list[dict]:
    spaces = herdr_app("ls")["spaces"]
    tabs = {pane["terminal"]: (tab["name"], pane.get("app"), pane.get("status"))
            for space in spaces if not space.get("machine")
            for tab in space["tabs"] for pane in tab.get("terminals", [])}
    found = []
    for item in herdr_json("hc", "herdr-core", "ls", "--all", "--json")["terminals"]:
        address = item["address"]
        if "/" in address or not item.get("cwd") or item.get("state") == "finished":
            continue
        name, app, status = tabs.get(address, (address, None, None))
        agent = item.get("agent")
        if isinstance(agent, dict):
            agent = agent.get("app")
        agent = app or agent
        if agent:
            found.append({"name": name, "cwd": item["cwd"], "agent": agent, "terminal": address,
                          "status": status or item.get("state") or "unknown"})
    return found


def color_spaces(ids: Sequence[str]) -> None:
    """Give the new spaces the color of their name. The sessions already run, so a problem here is only reported."""
    script = Path(__file__).resolve().parents[2] / "session-names" / "scripts" / "names.py"
    try:
        done = subprocess.run([sys.executable, str(script), "colors", *ids], capture_output=True, encoding="utf-8",
                              errors="replace", timeout=90)
        for line in done.stdout.splitlines():
            if line.startswith("colored:"):  # with the color it replaced
                print(line)
        problem = "" if done.returncode == 0 else (done.stderr or done.stdout).strip()
    except (OSError, subprocess.TimeoutExpired) as exc:
        problem = str(exc)
    if problem:
        print(f"note: the sessions run, but their spaces have no color of their own yet: {problem}")


def open_in_herdr(plan: dict, shell: str) -> int:
    """One space per group, one tab per session, behind the user's current tab. An ungrouped session gets its own space."""
    spaces = [s for s in herdr_app("ls")["spaces"] if not s.get("machine")]
    refused, homes = [], {}
    for item in plan["sessions"]:
        refused += [
            f"{item['name']}: the space '{s['name']}' already has a tab with this name; its session may wait for trust"
            for s in spaces if any(tab["name"] == item["name"] for tab in s["tabs"])
        ]
        group = item.get("group") or item["name"]
        ids = [s["id"] for s in spaces if s["name"] == group]
        if len(ids) > 1:
            refused.append(f"{item['name']}: two spaces are called '{group}'")
        homes[group] = ids[0] if ids else None
    for line in refused:
        print(f"refused: {line}")
    if refused:
        return 1
    new_spaces, stopped = [], 0
    for item in plan["sessions"]:
        name, group = item["name"], item.get("group") or item["name"]
        start = launch(item, shell)
        tab = {
            "folder": item["cwd"],
            "focus": False,  # the user may be typing in the tab that is in front
            "argv": ["pwsh", "-NoExit", "-Command", start] if shell == "pwsh" else ["sh", "-lc", start],
        }
        try:
            if homes[group]:
                made = herdr_app("do", "tab.new", json.dumps({"space": homes[group], "name": name, **tab}))
            else:
                made = herdr_app("do", "space.new", json.dumps({"name": group, "tab": name, **tab}))
                homes[group] = made["space"]
                new_spaces.append(made["space"])
        except (HerdrError, LookupError) as exc:
            print(f"error: {name}: {exc}; stopped. Run synth-mux ls (or herdr-app ls) before you try again", file=sys.stderr)
            stopped = 1
            break
        print(f"{name} | {made.get('terminal')} | {group}")
    if new_spaces:
        color_spaces(new_spaces)
    return stopped


def open_link(link: str) -> None:
    if os.name == "nt":
        os.startfile(link)  # type: ignore[attr-defined]
    else:
        subprocess.run(["open" if sys.platform == "darwin" else "xdg-open", link], check=True)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--data-dir", help="Synth Term data folder")
    sub = parser.add_subparsers(dest="action", required=True)
    for action in ("check", "write", "herdr"):
        cmd = sub.add_parser(action)
        cmd.add_argument("plan", type=Path)
        cmd.add_argument("--max", type=int, default=MAX_SESSIONS, help=f"session limit (default {MAX_SESSIONS})")
        cmd.add_argument("--shell", choices=("pwsh", "posix"), default="pwsh" if os.name == "nt" else "posix")
    for action in ("open", "verify", "clean"):
        sub.add_parser(action).add_argument("name")
    sub.add_parser("list")
    sub.add_parser("status")
    sub.add_parser("saved")
    args = parser.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):  # a pipe on Windows can't print every session name otherwise
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")

    if args.action == "status":
        for item in running():
            print(f"{item.get('name') or 'unnamed'} | {state_of(item)} | {item['cwd']}")
        return 0
    if args.action == "saved":
        live_ids = {item.get("sessionId") for item in running()}
        for entry in saved():
            state = "runs now" if entry["session_id"] in live_ids else resume_command(entry["session_id"], entry.get("agent", "claude"))
            print(f"{entry.get('at')} | {entry.get('name')} | {entry['session_id']} | {entry.get('cwd')} | {state}")
        return 0
    if args.action in ("check", "write", "herdr"):
        try:
            plan = json.loads(args.plan.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError) as exc:
            print(f"error: can't read the plan: {exc}", file=sys.stderr)
            return 2
        live = running()
        if isinstance(plan, dict) and isinstance(plan.get("sessions"), list):
            here = {item.get("sessionId") for item in live}
            runs = [item for item in plan["sessions"] if isinstance(item, dict) and item.get("resume") in here - {None}]
            for item in runs:  # a second copy of a conversation would go on separately
                print(f"skipped: {item.get('name')}: this conversation already runs")
            plan["sessions"] = [item for item in plan["sessions"] if item not in runs]
            if runs and not plan["sessions"]:
                return 0
            wants_codex = any(isinstance(item, dict) and item.get("agent") == "codex" for item in plan["sessions"])
            if wants_codex:
                if args.action == "write":
                    print("refused: Codex fan-out uses Herdr; run the herdr command instead", file=sys.stderr)
                    return 1
                try:
                    live += herdr_sessions()
                except (HerdrError, KeyError, TypeError) as exc:
                    print(f"refused: cannot check running Herdr sessions: {exc}", file=sys.stderr)
                    return 1
        errors, warnings = check(plan, args.max, live=live)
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
        if args.action == "herdr":
            try:
                result = open_in_herdr(plan, args.shell)
            except HerdrError as exc:
                print(f"error: {exc}", file=sys.stderr)
                return 1
            if result == 0:
                print(f"opened. In about 15 seconds run verify {args.plan}")
            return result
        path = layout_path(layout_dir(args.data_dir), plan["name"])
        if path.exists():
            print(f"error: {path} exists; run clean {plan['name']} first", file=sys.stderr)
            return 2
        layout = render(plan, args.shell).encode("utf-8")
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(layout)
        print(f"wrote: {path}\nlink: {SCHEME}://launch/fanout-{plan['name']}")
        return 0

    if args.action == "verify" and args.name.endswith(".json"):  # tabs opened without a layout, as in Herdr
        try:
            plan = json.loads(Path(args.name).read_text(encoding="utf-8-sig"))
            if not [(item["name"], item["cwd"], item.get("resume") or item["prompt_file"]) for item in plan["sessions"]]:
                raise ValueError("it lists no sessions")
        except (OSError, ValueError, LookupError, TypeError) as exc:
            print(f"error: can't read the plan: {exc!r}", file=sys.stderr)
            return 2
        try:
            good = verify(plan, running())
            return 0 if record_ids(plan, running()) and good else 1
        except (HerdrError, KeyError, TypeError, OSError, ValueError) as exc:
            print(f"error: cannot verify Herdr sessions: {exc}", file=sys.stderr)
            return 1
    folder = layout_dir(args.data_dir)
    if args.action == "list":
        for path in sorted(folder.glob("fanout-*.yaml")):
            if read_layout(path):
                print(path.stem[len("fanout-") :])
        return 0
    path = layout_path(folder, args.name)
    plan = read_layout(path)
    if plan is None:
        print(f"error: {path} is missing, isn't mine, or was changed since I wrote it", file=sys.stderr)
        return 2
    if args.action == "verify":
        good = verify(plan, running())
        return 0 if record_ids(plan, running()) and good else 1
    if args.action == "clean":
        path.unlink()
        print(f"removed: {path}")
        return 0
    errors, warnings = check(plan, len(plan["sessions"]), live=running())
    other = same_name(path)
    if other:
        errors.append(f"{other.name} has the same layout name, so the app could open that one")
    for line in warnings:
        print(f"warning: {line}")
    for line in errors:
        print(f"refused: {line}")
    if errors:
        return 1
    open_link(f"{SCHEME}://launch/{path.stem}")
    print(f"opened: {path.stem}. In about 15 seconds run verify {args.name}, then clean {args.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
