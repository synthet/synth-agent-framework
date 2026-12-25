#!/usr/bin/env python3
"""Wrap up the Claude Code sessions on this PC: one work log per session, then one summary document.

  start DIR [--idle] [--only WHO ...] [--skip WHO ...]
                                                save the list of sessions with their ids, and print the message for each one
  use-log DIR WHO FILE                          the session could write its log only in FILE: read it there
  check DIR [--json]                            which logs are complete, and which sessions can be closed now
  saved DIR (SET | --none WHY) [--left-out WHAT ...]
                                                record where cross-pc-save-work put the unfinished work, or why there is no
                                                copy, and each item that it refused
  summary DIR [--headline TEXT]                 write DIR/summary.md from the logs, the live state and git

DIR is a new folder outside every repository, or one that git ignores: the logs are private. WHO is a session id, or a
name that only one live session has. The own session (CLAUDE_CODE_SESSION_ID) gets a log path but no message, and is never closable.

A session can be closed when its log is complete and newer than the request, and Claude Code says it is idle. This script
sends nothing, presses no key and ends no process: messages go through SendMessage, closing through session-restart, and the
empty spaces that are left through spaces.py. "start" also adds the ids to session-fanout's record ("fanout.py saved").
Exit 0: done, and for check: every other session is closed or can be closed. Exit 2: wrong usage. Exit 3: check found a
session that isn't ready. Standard library only.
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
from typing import Optional, Sequence

HEADINGS = ("Goal", "Done", "Open", "Waiting on the user", "Files and branches", "How to continue")
LATE = 600  # seconds: a session that was active this long after its log may have done more work since
LATE_ALONE = 120  # the same when nobody is there to notice it, as in session-shutdown

MESSAGE = """The user is wrapping up all sessions on this PC and asks each one to pause and leave a work log.

1. Stop at the next safe point. Finish or undo a half-done step, and start nothing new. Don't commit, push, merge,
   delete or publish anything just for this. If a check needs only a few more minutes, let it finish.
2. Stop the background commands and subagents that you started, and name them in the log.
3. Write your work log to this file:
   {log}
   Use exactly these headings, each with at least one line ("None." is fine):
{headings}
   Done: only what you verified, with commit, PR or ticket numbers. Open: next steps in order, and what is unverified.
   Waiting on the user: each question or approval in full. Files and branches: each checkout or worktree you used, with
   its branch, uncommitted files, unpushed commits, and claimed tickets. How to continue: the first thing to do.
   Write no passwords, tokens or keys.
4. End your turn with one line that says the log is written, and ask nothing. The session is closed after that; its
   conversation stays saved and can be resumed. If you may not write to that file, write the log where you may, and
   reply to me with its full path."""


def load(skill: str, script: str):
    """A script of a sibling skill: session states and the record of session ids are each handled in one place."""
    path = Path(__file__).resolve().parents[2] / skill / "scripts" / script
    if not path.is_file():
        sys.exit(f"{skill} must be installed next to session-wrapup (both ship in agent-ops)")
    spec = importlib.util.spec_from_file_location(f"{skill.replace('-', '_')}_for_wrapup", path)
    module = importlib.util.module_from_spec(spec)  # type: ignore[arg-type]
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    return module


watch = load("session-watch", "watch.py")
fanout = load("session-fanout", "fanout.py")


def git(folder: str, *args: str) -> Optional[str]:
    """Output of a read-only git command, or None when it fails."""
    try:
        done = subprocess.run(["git", "--no-optional-locks", "-C", folder, *args],
                              capture_output=True, encoding="utf-8", errors="replace", timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout if done.returncode == 0 else None


def private(folder: Path) -> bool:
    """Whether files here can't be committed by accident: no repository around it, or git ignores it."""
    base = folder
    while not base.exists():
        base = base.parent
    if git(str(base), "rev-parse", "--is-inside-work-tree") is None:
        return True
    return git(str(base), "check-ignore", "-q", str(folder / "log.md")) is not None


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:40] or "session"


def pick(who: str, rows: Sequence[dict]) -> str:
    found = [row["session_id"] for row in rows if who in (row["session_id"], row["name"])]
    if len(found) != 1:
        raise LookupError(f"{len(found)} live sessions are called {who!r}; use a session id")
    return found[0]


def save(path: Path, data: dict) -> None:
    """Replace the file in one step, so that a reader never sees half of it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    draft = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    draft.write_text(json.dumps(data, indent=2), encoding="utf-8")
    for wait in (0.05, 0.1, 0.2, 0.4, 0.8):  # on Windows, a virus scanner or indexer can hold the old file for a moment
        try:
            return os.replace(draft, path)
        except PermissionError:
            time.sleep(wait)
    os.replace(draft, path)


def start(folder: Path, only: Sequence[str], skip: Sequence[str], rows: Sequence[dict], own: Optional[str],
          idle: bool = False) -> dict:
    """The list that check and summary work from. Written once, before any message goes out. idle: only sessions that are idle now."""
    wanted = {pick(who, rows) for who in only} or {row["session_id"] for row in rows}
    wanted = (wanted | {own}) - {pick(who, rows) for who in skip}
    items = []
    for row in rows:
        if row["session_id"] in wanted and (not idle or row["status"] == "idle" or row["session_id"] == own):
            log = folder / f"{slug(row['name'])}-{str(row['session_id'])[:8]}.md"
            items.append({"name": row["name"], "session_id": row["session_id"], "cwd": row["cwd"],
                          "log": str(log), "own": row["session_id"] == own})
    plan = {"started": time.time(), "sessions": items}
    folder.mkdir(parents=True, exist_ok=True)
    with open(folder / "wrapup.json", "x", encoding="utf-8") as handle:
        json.dump(plan, handle, indent=2)
    return plan


def add(folder: Path, plan: dict, row: dict) -> dict:
    """Put one more session on the list, or ask again. Its log must be newer than this request."""
    item = next((item for item in plan["sessions"] if item["session_id"] == row["session_id"]), None)
    if item is None:
        log = folder / f"{slug(row['name'])}-{str(row['session_id'])[:8]}.md"
        item = {"name": row["name"], "session_id": row["session_id"], "cwd": row["cwd"], "log": str(log), "own": False}
        plan["sessions"].append(item)
    item["asked"] = time.time()
    item["late"] = LATE_ALONE
    for key in ("stand_in", "by_watcher"):
        item.pop(key, None)
    return item


def use_log(folder: Path, plan: dict, who: str, log: Path) -> dict:
    """Read a session's log where that session was allowed to write it. The file itself stays there, unchanged."""
    found = [item for item in plan["sessions"] if who in (item["session_id"], item["name"])]
    if len(found) != 1:
        raise LookupError(f"{len(found)} sessions in this wrap-up are called {who!r}; use a session id")
    if not log.is_file():
        raise LookupError(f"no such file: {log}")
    found[0]["log"] = str(log)
    save(folder / "wrapup.json", plan)
    return found[0]


def made(where: Path) -> float:
    """When the set was packed: the oldest manifest in it. The files' own times change when the set is copied."""
    manifests = [*where.glob("*/manifest.json"), *where.glob("manifest.json")]
    if not manifests or not (where / "SHA256SUMS").is_file():
        raise LookupError(f"{where} is no saved set: cross-pc-save-work writes SHA256SUMS and manifest.json files into it")
    try:
        return min(datetime.datetime.fromisoformat(json.loads(path.read_text(encoding="utf-8"))["created_utc"]).timestamp()
                   for path in manifests)
    except (LookupError, TypeError, ValueError):
        raise LookupError(f"a manifest.json in {where} doesn't say when it was made") from None


def saved(folder: Path, plan: dict, where: Optional[Path], why: Optional[str], left_out: Sequence[str] = ()) -> dict:
    """Record the copy of the unfinished work, or why there is none. It counts until a session writes a newer log."""
    if where is None and not (why or "").strip():
        raise ValueError("say why nothing was saved")
    now = time.time()
    plan["saved"] = {"at": made(where) if where else now, "recorded": now, "where": str(where) if where else None, "why": why,
                     "left_out": list(left_out)}
    save(folder / "wrapup.json", plan)
    return plan["saved"]


def unsaved(plan: dict) -> Optional[str]:
    """Why the unfinished work of the sessions doesn't count as saved. None: it does."""
    copy = plan.get("saved")
    if copy is None:
        return "the unfinished work isn't saved yet"
    if copy["where"] and not Path(copy["where"], "SHA256SUMS").is_file():
        return f"the saved set is gone: {copy['where']}"
    late = [item["name"] for item in plan["sessions"]
            if not item["own"] and Path(item["log"]).is_file() and Path(item["log"]).stat().st_mtime > copy["at"]]
    return f"the unfinished work was saved before the log of {', '.join(late)}: save it again" if late else None


def message(item: dict) -> str:
    return MESSAGE.format(log=item["log"], headings="\n".join(f"   ## {heading}" for heading in HEADINGS))


def sections(text: str) -> dict:
    """The text under each expected heading. A heading inside a code block isn't one."""
    found, current, fenced = {}, None, False
    for line in text.splitlines():
        if line.lstrip().startswith("```"):
            fenced = not fenced
        title = line[3:].strip() if line.startswith("## ") and not fenced else None
        if title is not None:
            current = title if title in HEADINGS else None
            if current:
                found.setdefault(current, [])
        elif current:
            found[current].append(line)
    return {title: "\n".join(lines).strip() for title, lines in found.items()}


def read_log(item: dict, started: float) -> tuple:
    """(sections, None) for a complete log, else ({...}, why it isn't)."""
    path = Path(item["log"])
    try:
        text, written = path.read_text(encoding="utf-8-sig"), path.stat().st_mtime
    except FileNotFoundError:
        return {}, "no log yet"
    except (OSError, UnicodeDecodeError) as error:
        return {}, f"the log can't be read: {type(error).__name__}"
    found = sections(text)
    missing = [heading for heading in HEADINGS if not found.get(heading)]
    if missing:
        return found, f"the log has nothing under: {', '.join(missing)}"
    if written < item.get("asked", started):
        return found, "the log is older than the request"
    return found, None


def judge(item: dict, row: Optional[dict], started: float) -> dict:
    """State of one session: closed, own, can be closed, or not ready with the reason."""
    _, problem = read_log(item, started)
    state = {"name": item["name"], "session_id": item["session_id"], "log": "complete" if problem is None else problem}
    if row is None:
        return {**state, "state": "closed", "ready": True, "why": None}
    why = problem
    if row["status"] == "waiting" and problem is None and item.get("stand_in") and item["stand_in"] == row["status_updated_at"]:
        return {**state, "state": "log written for it", "ready": True,
                "why": f"it waits for the user ({row['waiting_for']}); its log was written for it"}
    if row["status"] == "waiting":
        why = f"it waits for the user ({row['waiting_for']}): only they answer that"
    elif row["status"] == "shell":
        why = "a background command still runs in it"
    elif row["status"] != "idle":
        why = f"it still works ({row['status']})" + (f"; {problem}" if problem else "")
    elif problem is None:
        since = row["status_updated_at"]
        if str(since).isdigit() and int(str(since)) / 1000 - Path(item["log"]).stat().st_mtime > item.get("late", LATE):
            why = "it did more after its log: ask it to update the log"
    if why is None and item.get("by_watcher"):
        why = "its log was written for it while it waited, and it went on since: ask it for a log"
    if item["own"]:
        return {**state, "state": "own session", "ready": True, "why": "closes last, by the user or from a terminal of its own"}
    return {**state, "state": "not ready" if why else "can be closed", "ready": why is None, "why": why}


def place(path: str) -> str:
    return os.path.normcase(os.path.realpath(path))


def toplevel(folder: str) -> str:
    return (git(folder, "rev-parse", "--show-toplevel") or "").strip()


def checkouts(sessions: Sequence[dict]) -> list:
    """The checkout of every session, also a clean one, and each other checkout there with uncommitted or unpushed work."""
    seen, found, used, paths = set(), [], {}, []
    for item in sessions:
        top = toplevel(item["cwd"])
        if top:
            used.setdefault(place(top), []).append(item["name"])
            paths.append(top)
        else:
            found.append({"path": item["cwd"], "sessions": [item["name"]], "branch": "no git checkout, or git can't read it",
                          "changed": None, "unpushed": None})
    for item in sessions:
        listing = git(item["cwd"], "worktree", "list", "--porcelain") or ""
        for path in (line[9:] for line in listing.splitlines() if line.startswith("worktree ")):
            paths.append(toplevel(path) or path)  # for a submodule, git lists its folder under .git/modules
    for path in paths:
        key = place(path)
        if key in seen:
            continue
        seen.add(key)
        changed = git(path, "status", "--porcelain")
        unpushed = git(path, "log", "--format=%h", "HEAD", "--not", "--remotes")
        branch = (git(path, "branch", "--show-current") or "").strip() or "no branch"
        if key in used or changed is None or unpushed is None or changed.strip() or unpushed.strip():
            found.append({"path": path, "sessions": used.get(key, []), "branch": branch,
                          "changed": None if changed is None else len(changed.splitlines()),
                          "unpushed": None if unpushed is None else len(unpushed.splitlines())})
    return sorted(found, key=lambda work: not work["sessions"])


def cell(value: object) -> str:
    return "can't tell" if value is None else str(value).replace("|", "\\|").replace("\n", " ")


def summary(plan: dict, rows: Sequence[dict], headline: Optional[str], now: datetime.datetime) -> str:
    live = {row["session_id"]: row for row in rows}
    logs = {item["session_id"]: read_log(item, plan["started"]) for item in plan["sessions"]}
    out = [f"# Session wrap-up, {now:%Y-%m-%d %H:%M}", ""]
    if headline:
        out += [f"**In short:** {headline}", ""]
    out += ["## Sessions", "", "| Session | State | Log | Folder | Reopen |", "|---|---|---|---|---|"]
    for item in plan["sessions"]:
        state = judge(item, live.get(item["session_id"]), plan["started"])
        shown = {"closed": "closed", "own session": "open (wrote this summary)"}.get(
            state["state"], f"open: {state['why'] or 'finished, can be closed'}")
        out.append(f"| {cell(item['name'])} | {cell(shown)} | {cell(state['log'])} | `{cell(item['cwd'])}` | "
                   f"`claude --resume {item['session_id']}` |")
    known = {item["session_id"] for item in plan["sessions"]}
    others = [row for row in rows if row["session_id"] not in known]
    if others:
        out += ["", "Not part of this wrap-up: " + ", ".join(f"{row['name']} ({row['status']})" for row in others) + "."]
    for heading, title in (("Waiting on the user", "Waiting on you"), ("Open", "Open work"), ("Done", "Done"),
                           ("How to continue", "How to continue"), ("Files and branches", "Files and branches")):
        out += ["", f"## {title}"]
        for item in plan["sessions"]:
            text = logs[item["session_id"]][0].get(heading)
            if text and text.rstrip(".").lower() not in ("none", "nothing"):
                out += ["", f"### {item['name']}", "", text]
    out += ["", "## Unsaved work, read from git", "",
            "| Checkout | Session started here | Branch | Uncommitted files | Unpushed commits |", "|---|---|---|---|---|"]
    out += [f"| `{cell(work['path'])}` | {cell(', '.join(work['sessions']) or '-')} | {cell(work['branch'])} | "
            f"{cell(work['changed'])} | {cell(work['unpushed'])} |" for work in checkouts(plan["sessions"])]
    out += ["", "The checkout of every session is listed, also a clean one. Other checkouts of the same repositories are listed only with",
            "unsaved work, which can be someone else's.", ""]
    copy, problem = plan.get("saved"), unsaved(plan)
    out.append(f"Not backed up: {problem}." if problem else
               f"Copy of the unfinished work: `{copy['where']}`" if copy["where"] else f"No copy was made: {copy['why']}")
    if copy and copy.get("left_out"):
        out += ["", "**Not in the copy, only on this PC:**", "", *(f"- {what}" for what in copy["left_out"])]
    return "\n".join(out) + "\n"


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--sessions-dir", help="Claude Code session files (default ~/.claude/sessions)")
    actions = parser.add_subparsers(dest="action", required=True)
    first = actions.add_parser("start", help="save the list and print the messages")
    first.add_argument("--only", action="append", default=[], metavar="WHO")
    first.add_argument("--skip", action="append", default=[], metavar="WHO")
    first.add_argument("--idle", action="store_true", help="leave out sessions that still work or wait for the user")
    second = actions.add_parser("check", help="which sessions are ready")
    second.add_argument("--json", action="store_true")
    other = actions.add_parser("use-log", help="read one session's log from another file")
    copy = actions.add_parser("saved", help="record the copy of the unfinished work")
    third = actions.add_parser("summary", help="write summary.md")
    third.add_argument("--headline")
    for action in (first, second, other, copy, third):
        action.add_argument("dir", type=Path)
    other.add_argument("who")
    other.add_argument("file", type=Path)
    choice = copy.add_mutually_exclusive_group(required=True)
    choice.add_argument("set", nargs="?", type=Path, help="the verified folder that cross-pc-save-work wrote")
    choice.add_argument("--none", metavar="WHY", help="no copy was made, and why")
    copy.add_argument("--left-out", action="append", default=[], metavar="WHAT", help="work that isn't in the copy, and why")
    args = parser.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):  # a pipe on Windows can't print every session name otherwise
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    folder = args.dir.absolute()
    rows = watch.rows(watch.sessions_dir(args.sessions_dir))
    try:
        if args.action == "start":
            if not private(folder):
                raise LookupError(f"git would pick up files in {folder}: use an ignored folder, or one outside the repository")
            own = os.environ.get("CLAUDE_CODE_SESSION_ID")
            plan = start(folder, args.only, args.skip, rows, own, args.idle)
            fanout.remember("wrapup", plan["sessions"])
            for item in plan["sessions"]:
                print(f"=== {item['name']} | {item['session_id']} | " + ("own session: write this log yourself, last" if item["own"] else "send this"))
                print(item["log"] if item["own"] else message(item), end="\n\n")
            return 0
        plan = json.loads((folder / "wrapup.json").read_text(encoding="utf-8"))
        if args.action == "use-log":
            item = use_log(folder, plan, args.who, args.file.absolute())
            print(f"{item['name']}: {read_log(item, plan['started'])[1] or 'complete'}")
            return 0
        if args.action == "saved":
            copy = saved(folder, plan, args.set.absolute() if args.set else None, args.none, args.left_out)
            print(copy["where"] or f"no copy: {copy['why']}")
            return 0
    except FileExistsError:
        print(f"error: {folder} already holds a wrap-up; use a new folder", file=sys.stderr)
        return 2
    except (LookupError, OSError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    if args.action == "check":
        live = {row["session_id"]: row for row in rows}
        states = [judge(item, live.get(item["session_id"]), plan["started"]) for item in plan["sessions"]]
        if args.json:
            print(json.dumps(states, indent=2))
        else:
            for state in states:
                print(" | ".join(filter(None, (state["name"], state["state"], state["why"], f"log: {state['log']}"))))
        return 0 if all(state["ready"] for state in states) else 3
    target = folder / "summary.md"
    target.write_text(summary(plan, rows, args.headline, datetime.datetime.now()), encoding="utf-8")
    print(target)
    return 0


if __name__ == "__main__":
    sys.exit(main())
