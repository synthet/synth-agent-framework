#!/usr/bin/env python3
"""Restart or close Claude Code sessions in Herdr, each one after its turn has ended.

  restart.py [--restart WHO ...] [--close WHO ...]            dry run: what would happen to each session, no key pressed
  restart.py ... --apply [--timeout S] [--settle S]           wait for each session to finish, then do it, one at a time
  --stop-task WHO=TEXT      this session may be stopped while a background command runs whose line contains TEXT;
                            repeat it for more commands. Without it a session with background work isn't finished.

WHO is a session id, or a name that only one live session has.
A session is finished when Claude Code's own session file says "idle" (or "shell" with --stop-task), unchanged for
--settle seconds (default 30). The script then types /exit, waits for the process to end, types the resume command
that Claude printed into the same terminal, and checks that the same conversation runs there with a new process.

It types only with "hc keys". Right before every Enter it checks that the line holds exactly its own text and that nobody
has used the keyboard or mouse for a few seconds. It never kills a process. The only dialog it confirms is Claude's list
of background work on exit, and only when every line matches a --stop-task text. A record with each resume command is
saved before the first key (--record-dir). To restart the session you run in, start this script in a Herdr terminal of
its own (see SKILL.md).

Exit 0: all done. Exit 1: stopped halfway: read what it says about that session. Exit 2: wrong usage. Exit 3: timeout,
some never finished. Exit 4: some were left as they were. Standard library only.
"""
from __future__ import annotations

import argparse
import datetime
import importlib.util
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Callable, Iterator, Optional, Sequence

SHELLS = ("pwsh", "powershell", "bash", "zsh", "sh", "fish")
INTERACTIVE = ("-nologo", "-noprofile", "-interactive", "-login", "--login", "-l", "-i", "-li", "-il")
RESUME = re.compile(r"^claude(?: \S+)* --resume (\S+)$")
# Launch options the script may type again. Any other option goes back to the user, who can type the line.
OPTIONS = {"--model", "--effort", "--permission-mode", "--agent", "--resume"}
VALUE = re.compile(r"[A-Za-z0-9][A-Za-z0-9.-]*")  # "hc keys" can't press "_", ":" or "#"
SKIPS_PERMISSIONS = "bypassPermissions"
HARMLESS = {"-n", "--name", "-c", "--continue", "-r", "--resume"}  # Claude's own resume command carries these, whatever the value
WORDS = re.compile(r"(?:'[^']*'|\"[^\"]*\"|[^\s'\"();|&{}])+|[();|&{}]")  # of a shell command: quoted text belongs to its word
PROMPT = re.compile(r"[^>$%#❯]*[>$%#❯]")  # one prompt sign, at the end: text after a prompt never matches
MODE = re.compile(r"^\s*[⏵⏸]+\s*(.+?) on\b")
DIALOG = "Background work is running"
DIALOG_LIST = "The following will stop when you exit:"
DIALOG_CONFIRM = "❯ 1. Exit and stop tasks"
USER_IDLE = 10.0  # seconds without keyboard or mouse input before the first key
QUIET = 4.0  # the same right before each Enter. Herdr holds a key until a person has paused for 3 seconds
PATIENCE = 900.0  # how long a session that has ended may wait for the user to pause


class Left(Exception):
    """The session was not touched, or is back as it was. Others can go on."""


class Busy(Exception):
    """The session started to work again before Enter. The typed text is gone, so wait for it once more."""


class Broken(Exception):
    """The session has ended without coming back, or its screen is in an unknown state. The whole run stops."""


def load_watch():
    """session-watch's watch.py from the sibling skill folder: session states, terminals and process checks."""
    path = Path(__file__).resolve().parents[2] / "session-watch" / "scripts" / "watch.py"
    if not path.is_file():
        sys.exit("session-watch must be installed next to session-restart (both ship in agent-ops)")
    spec = importlib.util.spec_from_file_location("session_watch_for_restart", path)
    module = importlib.util.module_from_spec(spec)  # type: ignore[arg-type]
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    return module


watch = load_watch()


# --- Herdr ---------------------------------------------------------------------------------------------------------


def press(terminal: str, *keys: str) -> None:
    """Press keys in one terminal. The only Herdr command here that changes anything."""
    path = watch.program_path("hc")
    if path is None:
        raise watch.HerdrError("hc isn't installed, or isn't on PATH")
    try:
        done = subprocess.run([path, "keys", terminal, *keys, "--json"],
                              capture_output=True, encoding="utf-8", errors="replace", timeout=30)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise watch.HerdrError(f"hc keys: {error}") from error
    if done.returncode or '"error"' in done.stdout:
        raise watch.HerdrError(f"hc keys: {done.stdout.strip() or done.returncode}")


def type_text(terminal: str, text: str) -> None:
    press(terminal, *("space" if char == " " else f"shift+{char.lower()}" if char.isupper() else char for char in text))


def screen(terminal: str) -> list:
    """The lines on the terminal's screen, without trailing spaces."""
    return [line.rstrip() for line in (watch.herdr("hc", "read", terminal, "--json").get("text") or "").split("\n")]


def until(check: Callable, seconds: float, interval: float = 0.5):
    """The first true answer of check(), or None after the time."""
    deadline = time.monotonic() + seconds
    while True:
        answer = check()
        if answer or time.monotonic() >= deadline:
            return answer or None
        time.sleep(interval)


def enter(terminal: str, holds: Callable, patience: float) -> bool:
    """Press Enter only while the screen holds what the script expects and nobody types. False: not pressed.

    It waits that long for the user to pause, but only 5 seconds for the screen: after that the user has changed it.
    """
    start = seen = time.monotonic()
    while True:
        now = time.monotonic()
        if holds(screen(terminal)):
            seen = now
            if (watch.idle_seconds() or 0) >= QUIET:
                press(terminal, "enter")
                return True
        if now - seen >= 5 or now - start >= patience:
            return False
        time.sleep(0.5)


# --- What the screen says ------------------------------------------------------------------------------------------


def input_line(lines: Sequence[str]) -> Optional[str]:
    """The text in Claude's input box: between the last two ruled lines. None when no input box is on the screen."""
    rules = [i for i, line in enumerate(lines) if line.startswith("──")]
    for top, bottom in reversed(list(zip(rules, rules[1:]))):
        box = lines[top + 1:bottom]
        if box and box[0].startswith("❯"):
            return "\n".join([box[0][1:].strip(), *(line.strip() for line in box[1:])]).strip()
    return None


def mode(lines: Sequence[str]) -> Optional[str]:
    """The permission mode in Claude's footer, such as "auto mode"."""
    return next((found.group(1) for line in reversed(lines) if (found := MODE.match(line))), None)


def tasks_in_dialog(lines: Sequence[str]) -> Optional[list]:
    """The background work that Claude lists before it exits, or None when that dialog isn't open."""
    text = [line.strip() for line in lines if line.strip()]
    if DIALOG not in text or DIALOG_LIST not in text or DIALOG_CONFIRM not in text:
        return None
    first, last = text.index(DIALOG_LIST) + 1, text.index(DIALOG_CONFIRM)
    return text[first:last] if text.index(DIALOG) < first <= last else None


def commands(task: str, records: dict) -> list:
    """What a line of that dialog can stand for. Claude shortens a long command there; Herdr's records hold more of it."""
    text = task.split(" · ", 1)[-1]
    if not text.endswith("…"):
        return [text]
    titles = [str(record.get("title") or "") for record in records.values()]
    return [title for title in titles if title.startswith(text[:-1])]


def named(tasks: Sequence[str], records: dict, patterns: Sequence[str]) -> bool:
    """Whether every command that these lines can stand for holds one of the --stop-task texts."""
    if any(task.endswith("…") for task in tasks) and len(records) != len(tasks):
        return False  # a shortened line could be a command that Herdr doesn't know
    found = [commands(task, records) for task in tasks]
    return all(found) and all(any(text in command for text in patterns) for some in found for command in some)


def resume_command(lines: Sequence[str], session_id: str) -> Optional[str]:
    """The last resume command for this session that Claude printed when it ended, also when it wraps once."""
    for i in reversed(range(len(lines))):
        for text in (lines[i], *(lines[i] + gap + line for line in lines[i + 1:i + 2] for gap in ("", " "))):
            hit = RESUME.match(text.strip())
            if hit and hit.group(1) == session_id:
                return text.strip()
    return None


def repeatable(name: str, value: str) -> bool:
    """One rule for the start command, before any key, and for the resume command, after the session has ended."""
    return name in OPTIONS and VALUE.fullmatch(value) is not None and value != SKIPS_PERMISSIONS


def safe_to_type(command: str) -> bool:
    """Only known options with plain values: nothing a shell would read as more than words."""
    words = command.split(" ")[1:]
    return len(words) % 2 == 0 and all(repeatable(*pair) for pair in zip(words[::2], words[1::2]))


def prompt_line(lines: Sequence[str]) -> Optional[str]:
    """The empty shell prompt at the end of the screen. None when text follows it, or it isn't recognised."""
    last = next((line for line in reversed(lines) if line.strip()), "")
    return last if PROMPT.fullmatch(last) else None


def typed(lines: Sequence[str], prompt: str, command: str) -> bool:
    """Whether the end of the screen is this prompt and exactly this command, also when the line wraps."""
    return re.sub(r"\s", "", "".join(lines)).endswith(re.sub(r"\s", "", prompt + command))


# --- Sessions ------------------------------------------------------------------------------------------------------


def raw(session_id: str, folder: Optional[Path]) -> Optional[dict]:
    return next((s for s in watch.running(folder) if s.get("sessionId") == session_id), None)


def pick(who: str, folder: Optional[Path]) -> str:
    found = [r["session_id"] for r in watch.rows(folder) if who in (r["session_id"], r["name"])]
    if len(found) != 1:
        raise LookupError(f"{len(found)} live sessions are called {who!r}; use a session_id from watch.py status --json")
    return found[0]


def finished(row: dict, settle: float, patterns: Sequence[str]) -> bool:
    states = ("idle", "shell") if patterns else ("idle",)
    return row["status"] in states and row["age_seconds"] is not None and row["age_seconds"] >= settle


def transcript(session_id: str, cwd: str, projects: Optional[Path] = None) -> Path:
    """Where Claude Code keeps this conversation when it is resumed from cwd."""
    slug = re.sub(r"[^A-Za-z0-9]", "-", cwd.rstrip("/\\"))
    return (projects or Path.home() / ".claude" / "projects") / slug / f"{session_id}.jsonl"


def claude_commands(text: str) -> Iterator[list[str]]:
    """The words after each "claude" in a shell command, up to the end of that command. Text in brackets is one word."""
    words = WORDS.findall(text)
    for i, first in enumerate(words):
        if re.split(r"[/\\]", first.strip("'\""))[-1].lower() not in ("claude", "claude.exe", "claude.cmd", "claude.ps1"):
            continue
        found, depth = [], 0
        for word in words[i + 1:]:
            if depth == 0 and word in (")", ";", "|", "&", "{", "}"):
                break
            if depth == 0:
                found.append(re.sub(r"['\"]", "", word))
            depth += {"(": 1, ")": -1}.get(word, 0)
        yield found


def refused_option(words: Sequence[str]) -> Optional[str]:
    """The first of these launch options which this script won't type again."""
    for word, following in zip(words, [*words[1:], ""]):
        name, equals, value = word.partition("=")
        if not re.match(r"--?[A-Za-z]", name) or name in HARMLESS:
            continue
        if not repeatable(name, value if equals else following):
            return name if equals or name not in OPTIONS else f"{name} {following}".strip()
    return None


def not_repeatable(argv: Sequence[object]) -> Optional[str]:
    """An option in the shell command that started Claude which this script won't type again."""
    found = (refused_option(words) for words in claude_commands(" ".join(str(word) for word in argv)))
    return next((option for option in found if option), None)


def shell_of(item: dict, terminal: dict) -> dict:
    """The shell that started Claude: its parent process, which watch.find has traced to this terminal.

    Herdr's "foreground" is that shell only in some tabs. It is Claude itself when the user typed "claude" at the prompt, and
    the first shell of the tab when the start command runs through several.
    """
    front, parent = terminal.get("foreground") or {}, watch.parents().get(item["pid"])
    if terminal.get("pid") == item["pid"]:
        raise Left("the terminal ends with Claude, so nothing could be typed there afterwards")
    if parent is not None and front.get("pid") == parent:
        return front
    argv = watch.arguments(parent) if parent else None
    if not argv:
        raise Left("can't tell how it was started: the command line of its shell can't be read")
    return {"pid": parent, "argv": argv, "cwd": item["cwd"]}  # Claude starts in the folder of its shell


def shell_stays(process: dict) -> bool:
    """Whether the shell that started Claude still takes commands after Claude has ended."""
    argv = process.get("argv") or []
    name = Path(str(process.get("name") or (argv[0] if argv else "")).replace("\\", "/")).stem.lower()
    words = [str(word).lower() for word in argv[1:]]
    if name in ("pwsh", "powershell") and "-noexit" in words:
        return True
    return name in SHELLS and all(word in INTERACTIVE for word in words)  # a script or command would end the shell


def inspect(session_id: str, action: str, folder: Optional[Path]) -> dict:
    """Where the session runs and whether it can be restarted there. Reads only."""
    item = watch.find(session_id, folder)
    terminal = watch.herdr("hc", "get", item["terminal"], "--json")
    shell = shell_of(item, terminal)
    if not shell_stays(shell):
        raise Left("the terminal ends with Claude, so nothing could be typed there afterwards")
    own = watch.arguments(item["pid"]) if action == "restart" else []
    if own is None:
        raise Left("can't tell how it was started: its command line can't be read")
    option = (not_repeatable(shell.get("argv") or []) or refused_option(own[1:])) if action == "restart" else None
    if option:
        raise Left(f"it was started with {option}, which only the user may repeat, so the user has to restart it")
    if action == "restart" and not PROMPT.fullmatch(f"{shell.get('cwd')}>"):
        raise Left(f"its folder has a prompt sign in the name ({shell.get('cwd')}), so an empty prompt can't be told")
    if action == "restart" and not transcript(session_id, str(shell.get("cwd") or "")).is_file():
        raise Left(f"the conversation doesn't belong to the shell's folder ({shell.get('cwd')}), so resuming there would fail")
    return {**item, "shell_cwd": shell.get("cwd"), "version": (raw(session_id, folder) or {}).get("version")}


def own_session(item: dict) -> bool:
    """Whether this script runs inside the session: it would end with it."""
    if os.environ.get("HC_TERMINAL_ID") == item["terminal"]:  # also when a process between the two has ended
        return True
    table, pid, seen = watch.parents(), os.getpid(), set()
    while pid and pid not in seen:
        if pid == item["pid"]:
            return True
        seen.add(pid)
        pid = table.get(pid)
    return False


# --- The work ------------------------------------------------------------------------------------------------------


def clear(terminal: str) -> str:
    """Take back the /exit that the script typed. Returns what the user has to know about the input line, if anything."""
    if input_line(screen(terminal)) != "/exit":  # someone added text: deleting now could delete theirs
        return f"; its input line holds {input_line(screen(terminal))!r}, with the script's /exit in it: check it"
    press(terminal, *["backspace"] * 5)
    if until(lambda: input_line(screen(terminal)) != "/exit", 3) is None:
        return "; /exit is still in its input line: delete it"
    return ""


def leave(item: dict, started: Optional[object], patterns: Sequence[str]) -> None:
    """Type /exit and wait until the process has ended."""
    terminal = item["terminal"]
    before = input_line(screen(terminal))
    if before is None:
        raise Left("no input line on the screen")
    # Claude shows a suggestion in an empty input line, and as text it looks like a draft. A key replaces a suggestion.
    item["touched"] = item["exit_typed"] = True
    press(terminal, "/")
    if not until(lambda: input_line(screen(terminal)) == "/", 3):
        press(terminal, "backspace")
        back = until(lambda: input_line(screen(terminal)) in (before, ""), 3)
        state = "it is as it was" if back else f"it now holds {input_line(screen(terminal))!r}: check it"
        raise Left(f"there is a draft in the input line; {state}")
    type_text(terminal, "exit")

    def ready(lines):
        row = next((r for r in watch.rows(item["folder"]) if r["session_id"] == item["session_id"]), None)
        same = row is not None and all(row[key] == item[key] for key in ("pid", "status", "status_updated_at"))
        return same and input_line(lines) == "/exit"

    if not enter(terminal, ready, 5):
        if not watch.alive(item["pid"], started):
            raise Broken("it ended before the script pressed Enter")
        trace = clear(terminal)
        if trace:
            raise Left(f"it was used or began to work again{trace}")
        raise Busy

    item["exit_typed"] = False

    def ended():
        return not watch.alive(item["pid"], started)

    until(lambda: ended() or tasks_in_dialog(screen(terminal)) is not None, 20)
    limit, cancelled = time.monotonic() + PATIENCE, False
    while not ended() and (tasks := tasks_in_dialog(screen(terminal))) is not None:
        records = watch.herdr("hc", "get", terminal, "--json").get("records") or {}
        if not tasks or not named(tasks, records, patterns):
            press(terminal, "esc")
            if until(lambda: input_line(screen(terminal)) is not None, 5) is None:
                raise Broken("background work runs, and the exit dialog didn't close with Esc")
            raise Left("background work that no --stop-task names: " + "; ".join(tasks or ["(empty list)"]))
        if enter(terminal, lambda lines: tasks_in_dialog(lines) == tasks, limit - time.monotonic()):
            item["stopped_tasks"], cancelled = tasks, False
            until(ended, 30)
            break
        cancelled = True  # by the user, unless the session ends in a moment or the dialog is still there
        if tasks_in_dialog(screen(terminal)) == tasks or time.monotonic() >= limit:
            raise Broken("its exit dialog is open, and the keyboard was in use: answer it in the tab")
    if not until(ended, 30):  # a busy PC can end it late, so only a dialog that was seen and closed is a cancelled exit
        if cancelled and input_line(screen(terminal)) not in (None, "/exit"):
            raise Left("its exit dialog was closed in the tab")
        raise Broken("it didn't end after /exit: look at its tab")


def reopen(item: dict, back: Callable) -> None:
    """Type the resume command that Claude printed into the shell where the session ran."""
    terminal = item["terminal"]

    def settled():  # Claude's last lines can still be drawn, and a shell then shows typed text in the wrong place
        if back():
            raise Broken("it was reopened in the tab")
        first = screen(terminal)
        time.sleep(2)
        quiet = (watch.idle_seconds() or 0) >= QUIET
        return prompt_line(first) if quiet and first == screen(terminal) else None

    if until(lambda: prompt_line(screen(terminal)), 15) is None:
        raise Broken("its terminal shows no empty shell prompt that the script knows")
    prompt = until(settled, 8)
    if prompt is None:
        print(f"{item['name']} | has ended; waiting for a pause at the keyboard to reopen it", flush=True)
        prompt = until(settled, PATIENCE)
    if prompt is None:
        raise Broken("its terminal didn't settle at an empty shell prompt, or was in use")
    command = resume_command(screen(terminal), item["session_id"])
    if command is None:
        raise Broken("Claude printed no resume command for it; it may have moved to the background (claude agents)")
    item["resume"] = command
    if not safe_to_type(command):
        raise Broken("it was started with options that only the user may repeat")
    type_text(terminal, command)
    if not until(lambda: typed(screen(terminal), prompt, command), 5):
        raise Broken("the command line doesn't hold exactly the resume command: clear that line first")
    if not enter(terminal, lambda lines: typed(lines, prompt, command), PATIENCE):
        raise Broken("the resume command is typed but not entered, because the line changed or the keyboard was in use")


def come_back(item: dict) -> dict:
    """Reopen the session and wait for the same conversation in a new process, also when the user was faster."""
    def back():
        row = next((r for r in watch.rows(item["folder"]) if r["session_id"] == item["session_id"]), None)
        return row if row and row["pid"] != item["pid"] and row["status"] != "unknown" else None

    try:
        reopen(item, back)
    except Broken:
        if until(back, 5) is None:
            raise
    if until(back, 90, 1.0) is None:
        raise Broken("the resume command was entered, but the session isn't running")
    time.sleep(5)  # a question at the start opens a moment after the process
    now = watch.add_terminals(watch.rows(item["folder"]))
    row = next((r for r in now if r["session_id"] == item["session_id"]), None)
    if row is None:
        raise Broken("it came back, but ended again")
    if row["terminal"] != item["terminal"]:
        item["terminal"] = row["terminal"]
        raise Broken("it came back, but not in the same terminal")
    return row


def process(item: dict, action: str, patterns: Sequence[str], folder: Optional[Path]) -> str:
    """Close or restart one finished session. Returns what happened, for the report."""
    before = mode(screen(item["terminal"]))
    session = raw(item["session_id"], folder) or {}
    leave(item, session.get("procStart"), patterns)
    stopped = f"; stopped: {'; '.join(item['stopped_tasks'])}" if item.get("stopped_tasks") else ""
    if action == "close":
        printed = until(lambda: resume_command(screen(item["terminal"]), item["session_id"]), 5)
        item["resume"] = printed or item["resume"]
        return f"closed{stopped}; reopen with: {item['resume']}"
    row = come_back(item)
    lines = screen(item["terminal"])
    notes = [f"pid {item['pid']} -> {row['pid']}"]
    version = (raw(item["session_id"], folder) or {}).get("version")
    if version != item["version"]:
        notes.append(f"Claude Code {item['version']} -> {version}")
    if row["name"] != item["name"]:
        notes.append(f"its name is now {row['name']!r}")
    if mode(lines) != before:
        notes.append(f"permission mode was {before}, now {mode(lines)}: check it")
    if row["status"] == "waiting":
        notes.append(f"it asks something ({row['waiting_for']}): answer it in its tab")
    return f"restarted: {', '.join(notes)}{stopped}"


def save(path: Path, items: Sequence[dict]) -> None:
    keys = ("name", "session_id", "action", "terminal", "where", "shell_cwd", "pid", "resume", "outcome")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps([{key: item.get(key) for key in keys} for item in items], indent=2), encoding="utf-8")


def advice(job: dict, folder: Optional[Path]) -> str:
    """What the user has to do about a session at which the run stopped."""
    if raw(job["session_id"], folder):  # reopening a session that runs would open the conversation twice
        text = "; /exit may be in its input line: delete it" if job.get("exit_typed") else ""
        return f"{job['name']} still runs: look at its tab, {job.get('terminal') or 'which is not in Herdr'}{text}"
    return f"{job['name']} is closed. To reopen it, in {job.get('shell_cwd') or job['cwd']}: {job['resume']}"


def run(jobs: Sequence[dict], folder: Optional[Path], record: Path, timeout: float, interval: float,
        settle: float) -> int:
    """Handle each session once it has finished, in the order in which they finish."""
    deadline = time.monotonic() + timeout
    pending, told = [job for job in jobs if not job.get("left")], {}
    save(record, jobs)  # an error here stops the run before any key
    print(f"record: {record}", flush=True)

    def report(job: dict, outcome: str) -> None:
        job["outcome"] = outcome
        print(f"{job['name']} | {outcome}", flush=True)
        try:
            save(record, jobs)
        except OSError as error:
            print(f"the record wasn't updated: {error}", file=sys.stderr)

    while pending:
        rows = {r["session_id"]: r for r in watch.rows(folder)}
        for job in list(pending):
            row = rows.get(job["session_id"])
            if row is None:
                report(job, f"it had already ended; reopen with: {job['resume']}")
                job["left"] = job["action"] == "restart"
                pending.remove(job)
                continue
            if row["status"] == "waiting" and told.get(job["session_id"]) != row["status_updated_at"]:
                told[job["session_id"]] = row["status_updated_at"]
                print(f"{job['name']} | waits for the user ({row['waiting_for']})", flush=True)
            if not finished(row, settle, job["patterns"]) or (watch.idle_seconds() or 0) < USER_IDLE:
                continue
            pending.remove(job)
            try:
                job.update(inspect(job["session_id"], job["action"], folder), folder=folder)
                if not finished(job, settle, job["patterns"]):
                    pending.append(job)  # it started to work again while it was looked up
                    continue
                report(job, process(job, job["action"], job["patterns"], folder))
            except Busy:
                job["touched"] = False
                pending.append(job)
                print(f"{job['name']} | in use again, waiting", flush=True)
            except Left as reason:
                job["left"] = True
                report(job, f"left open: {reason}")
            except BaseException as reason:
                if isinstance(reason, (watch.HerdrError, LookupError)) and not job.get("touched"):
                    if raw(job["session_id"], folder) is None:
                        pending.append(job)  # it ended while it was looked up: the next round reports that
                        continue
                    job["left"] = True
                    report(job, f"left open: {reason}")
                    continue
                report(job, f"STOPPED: {reason or type(reason).__name__}")
                print(advice(job, folder), file=sys.stderr)
                if not isinstance(reason, (Broken, watch.HerdrError)):
                    raise
                for other in pending:
                    print(f"{other['name']} | not reached", file=sys.stderr)
                return 1
        if pending:
            if time.monotonic() >= deadline:
                for job in pending:
                    state = (rows.get(job["session_id"]) or {}).get("status", "ended")
                    report(job, f"not finished before the timeout ({state})")
                return 3
            time.sleep(interval)
    for job in jobs:
        if job.get("left") and job.get("touched") and raw(job["session_id"], folder) is None:
            report(job, f"has ended after all; reopen with: {job['resume']}")
    return 4 if any(job.get("left") for job in jobs) else 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--restart", action="append", default=[], metavar="WHO")
    parser.add_argument("--close", action="append", default=[], metavar="WHO")
    parser.add_argument("--stop-task", action="append", default=[], metavar="WHO=TEXT")
    parser.add_argument("--apply", action="store_true", help="do it; without this nothing is typed")
    parser.add_argument("--timeout", type=float, default=3600.0)
    parser.add_argument("--interval", type=float, default=5.0)
    parser.add_argument("--settle", type=float, default=30.0, help="seconds a session must have been finished")
    parser.add_argument("--sessions-dir", help="Claude Code session files (default ~/.claude/sessions)")
    parser.add_argument("--record-dir", help="where the record goes (default ~/.claude/session-orchestrator)")
    args = parser.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):  # a pipe on Windows can't print every session name otherwise
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    if not args.restart and not args.close:
        parser.error("name at least one session with --restart or --close")
    if args.timeout <= 0 or args.interval <= 0 or args.settle < 0:
        parser.error("--timeout and --interval must be positive, and --settle can't be negative")
    folder = watch.sessions_dir(args.sessions_dir)
    try:
        jobs = [{"action": action, "session_id": pick(who, folder), "patterns": []}
                for action, names in (("restart", args.restart), ("close", args.close)) for who in names]
        by_id = {job["session_id"]: job for job in jobs}
        if len(by_id) != len(jobs):
            parser.error("a session is named twice")
        for entry in args.stop_task:
            who, _, text = entry.partition("=")
            if len(text.strip()) < 4:
                parser.error("--stop-task needs WHO=TEXT, with at least 4 characters of the command")
            job = by_id.get(pick(who, folder))
            if job is None:
                parser.error(f"--stop-task names {who!r}, which is not in --restart or --close")
            job["patterns"].append(text.strip())
        rows = {r["session_id"]: r for r in watch.rows(folder)}
        for job in jobs:
            row = rows[job["session_id"]]
            job.update(name=row["name"], cwd=row["cwd"], pid=row["pid"], resume=f"claude --resume {job['session_id']}")
            try:
                job.update(inspect(job["session_id"], job["action"], folder))
                if own_session(job):
                    raise Left("this script runs inside it; start the script in a Herdr terminal of its own")
                state = "finished" if finished(row, args.settle, job["patterns"]) else f"not finished ({row['status']})"
                print(f"{job['action']} {row['name']} | {job['terminal']} {job['where'] or ''} | {state}")
            except (Left, watch.HerdrError) as reason:
                job.update(left=True, outcome=f"left open: {reason}")
                print(f"refused: {row['name']}: {reason}", file=sys.stderr)
    except LookupError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    refused = [job for job in jobs if job.get("left")]
    if not args.apply:
        print("dry run: nothing was typed. Add --apply to do it.")
    if not args.apply or len(refused) == len(jobs):
        return 4 if refused else 0
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    record_dir = args.record_dir or os.environ.get("SESSION_ORCHESTRATOR_DIR")
    record = Path(record_dir or Path.home() / ".claude" / "session-orchestrator") / f"restart-{stamp}-{os.getpid()}.json"
    return run(jobs, folder, record, args.timeout, args.interval, args.settle)


if __name__ == "__main__":
    sys.exit(main())
