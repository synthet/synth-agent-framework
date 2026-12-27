#!/usr/bin/env python3
"""List the agent sessions of this PC and every PC that Herdr has connected, and where their work overlaps. Read-only.

  scan [--json] [--screens]    sessions with repository, branch and tickets; overlaps with their evidence; claims
  check [--ticket ID] [--branch NAME] [--repo DIR] [--json]
                               whether a ticket, a branch or a checkout is free before new work starts

An overlap is evidence, not a verdict: "STRONG" means the same folder, branch or ticket, "weak" the same repository, title or
a mention on a screen. Whether two sessions do the same work is for the reader to judge.

Each PC is read by the same code: this script sends itself and session-watch's watch.py to "python -" there (hc exec) and
installs nothing. It lists and reads terminals, asks git, and reads .agent-flow/tickets.jsonl of the repositories beside
the sessions' checkouts. It never types into, closes or starts a session. A PC that can't be read is reported as not read.

Exit 0: done, or free. Exit 1: failed. Exit 2: wrong usage. Exit 3: taken. Exit 4: unknown, because something wasn't read.
Python 3.9+, standard library only.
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
from concurrent.futures import ThreadPoolExecutor
from itertools import combinations
from pathlib import Path
from typing import Optional, Sequence

HERE = "this PC"
WATCH = "session_watch_for_reconcile"
ACTIVE = ("claimed", "in_progress", "review")
WORKING = ("claimed", "in_progress")
CLOSED = ("done", "cancelled")
DEFAULT_BRANCHES = ("", "main", "master")
MACHINE = re.compile(r"[A-Za-z0-9][\w.-]*\Z")
SPINNER = re.compile(r"^[\u2800-\u28ff\s]+")  # a working Codex turns one in its title
# Runs on the other PC. The two sources arrive on stdin behind it, so nothing is written there.
REMOTE = """import json, sys, types
for name, text in {sources}:
    module = sys.modules[name] = types.ModuleType(name)
    module.__file__ = name
    exec(compile(text, name, "exec"), module.__dict__)
print(json.dumps(module.part({screens})))
"""


def load_watch():
    """session-watch's watch.py from the sibling skill folder: session states, terminals and the Herdr commands it may run."""
    path = Path(__file__).resolve().parents[2] / "session-watch" / "scripts" / "watch.py"
    if not path.is_file():
        sys.exit("session-watch must be installed next to session-reconcile (both ship in agent-ops)")
    spec = importlib.util.spec_from_file_location(WATCH, path)
    module = importlib.util.module_from_spec(spec)  # type: ignore[arg-type]
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    return module


watch = sys.modules.get(WATCH) or load_watch()


# ---- one PC -------------------------------------------------------------------------------------------------------

def git(folder: str, *args: str) -> Optional[str]:
    """What a git query prints. None: it failed. No optional locks, so a session's own git command is never disturbed."""
    try:
        done = subprocess.run(["git", "-C", folder, *args], capture_output=True, encoding="utf-8", errors="replace", timeout=20,
                              env={**os.environ, "GIT_OPTIONAL_LOCKS": "0"})
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout.strip() if done.returncode == 0 else None


def address(url: Optional[str]) -> Optional[str]:
    """host/owner/name of a remote, whatever its form, without a user name or token in it."""
    found = re.match(r"(?:[a-z+]+://)?(?:[^@/]*@)?([\w-]+(?:\.[\w-]+)+)(?::\d+)?[:/]+(.+?)(?:\.git)?/*\Z", url or "", re.I)
    return f"{found[1]}/{found[2]}".lower() if found else None


def repository(folder: str) -> Optional[dict]:
    """What identifies a checkout. Folder and space names differ between PCs, so they don't count."""
    top = git(folder, "rev-parse", "--show-toplevel")
    if not top:
        return None
    common = git(folder, "rev-parse", "--path-format=absolute", "--git-common-dir") or top + "/.git"
    dirty, ahead = git(top, "status", "--porcelain"), git(top, "rev-list", "--count", "HEAD", "--not", "--remotes")
    main = str(Path(common).parent) if Path(common).name == ".git" else top
    return {"top": top, "main": main, "remote": address(git(top, "remote", "get-url", "origin")),
            "root": (git(top, "rev-list", "--max-parents=0", "HEAD") or "").split("\n")[-1] or None,
            "branch": git(top, "branch", "--show-current") or "",
            "uncommitted": None if dirty is None else len(dirty.splitlines()), "unpushed": int(ahead) if ahead else None}


def trackers(mains: Sequence[str]) -> dict:
    """The tickets of the agent-flow repositories among these checkouts and directly beside them: {id: ticket}."""
    home, folders = Path.home().resolve(), {}
    for main in mains:
        path = Path(main).resolve()
        folders[path] = None
        if path.parent != home and path.parent not in home.parents:  # never list a user's own folder
            try:
                folders.update((child, None) for child in sorted(path.parent.iterdir()))
            except OSError:
                pass
    found: dict = {}
    for folder in folders:
        try:
            lines = (folder / ".agent-flow" / "tickets.jsonl").read_text(encoding="utf-8").splitlines()
        except (OSError, ValueError):
            continue
        for line in lines:
            try:
                item = json.loads(line)
                ticket = {k: item.get(k) for k in ("status", "version", "updated_at", "owner", "lease_until", "branch")}
                if ticket["status"] in ACTIVE:
                    ticket["title"] = str(item.get("title"))[:120]
                ticket["folder"] = str(folder)
                if item["id"] not in found or newer(ticket, found[item["id"]]):
                    found[item["id"]] = ticket
            except (ValueError, KeyError, TypeError, AttributeError):
                continue
    return found


def newer(one: dict, other: dict) -> bool:
    """agent-flow's own rule: the higher version, then the later change."""
    return (one.get("version") or 0, one.get("updated_at") or "") > (other.get("version") or 0, other.get("updated_at") or "")


def screen_tail(terminal: str, lines: int = 40) -> Optional[str]:
    try:
        text = watch.herdr("hc", "read", terminal, "--json").get("text") or ""
    except watch.HerdrError:
        return None
    return "\n".join([line.rstrip()[:300] for line in text.splitlines() if re.search(r"\w", line)][-lines:])


def part(screens: bool = False) -> dict:
    """The live sessions of the PC this runs on, their repositories and its tickets."""
    notes: list = []
    sessions = [{"agent": "claude-code", **row} for row in watch.rows()]
    try:
        watch.add_terminals(sessions)
        listed = [t["address"] for t in watch.herdr("hc", "ls", "--json")["terminals"] if "/" not in t["address"]]
        terminals = [watch.herdr("hc", "get", name, "--json") for name in listed]
    except watch.HerdrError as error:
        notes.append(f"Herdr can't be read, so only Claude Code sessions are listed: {error}")
        terminals = []
    known = {item.get("terminal") for item in sessions}
    for item in terminals:
        status, front = item.get("status") or {}, item.get("foreground") or {}
        if item.get("state") != "live" or not status.get("app") or item["address"] in known:
            continue
        if status["app"] == "claude-code":
            notes.append(f"{item['address']} shows Claude Code, but which session it is can't be told")
            continue
        sessions.append({"agent": status["app"], "name": SPINNER.sub("", item.get("title") or "") or "(unnamed)", "status": status.get("state"),
                         "waiting_for": status.get("msg") if status.get("state") == "blocked" else None, "session_id": None,
                         "age_seconds": None, "status_updated_at": item.get("status_ms"), "terminal": item["address"],
                         "where": (item.get("labels") or {}).get("where"), "cwd": front.get("cwd") or item.get("cwd")})
    folders = sorted({item["cwd"] for item in sessions if item.get("cwd")})
    with ThreadPoolExecutor(4) as pool:
        repositories = dict(zip(folders, pool.map(repository, folders)))
    tickets = trackers(sorted({r["main"] for r in repositories.values() if r}))
    remotes = {folder: address(git(folder, "remote", "get-url", "origin"))
               for folder in {t["folder"] for t in tickets.values() if t["status"] in ACTIVE}}
    for ticket in tickets.values():
        ticket["remote"] = remotes.get(ticket["folder"])
    for item in sessions:
        item["repo"] = repositories.get(item.get("cwd"))
        item["screen"] = screen_tail(item["terminal"]) if screens and item.get("terminal") else None
    return {"sessions": sessions, "tickets": tickets, "notes": notes}


# ---- all PCs ------------------------------------------------------------------------------------------------------

def hc(*args: str, stdin: Optional[str] = None, timeout: float = 30) -> subprocess.CompletedProcess:
    path = watch.program_path("hc")
    if path is None:
        raise watch.HerdrError("hc isn't installed, or isn't on PATH")
    try:
        return subprocess.run([path, *args], input=stdin, capture_output=True, encoding="utf-8", errors="replace", timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise watch.HerdrError(f"hc {args[0]}: {error}") from error


def machines() -> dict:
    """The PCs that were added to Herdr here, with their state."""
    done = hc("machine", "ls", "--json")
    try:
        answer = json.loads(done.stdout)
        return {m["name"]: m.get("state") for m in (answer["machines"] if isinstance(answer, dict) else answer)}
    except (ValueError, KeyError, TypeError) as error:
        raise watch.HerdrError(f"hc machine ls: no usable answer: {(done.stderr or done.stdout).strip()[:200]}") from error


def there(machine: str, screens: bool) -> dict:
    """part() of another PC. The only thing this script runs there is itself."""
    if not MACHINE.match(machine):
        raise watch.HerdrError(f"{machine!r} is not a machine name")
    sources = [(WATCH, Path(watch.__file__).read_text(encoding="utf-8")),
               ("session_reconcile_part", Path(__file__).read_text(encoding="utf-8"))]
    program = REMOTE.format(sources=ascii(sources), screens=bool(screens))
    error = ""
    for python in ("python", "python3"):
        done = hc("exec", "--on", machine, "--timeout", "60", "-i", "--", python, "-X", "utf8", "-", stdin=program, timeout=75)
        try:
            answer = json.loads(done.stdout)
            if done.returncode == 0 and "sessions" in answer:
                return answer
        except (ValueError, TypeError):
            pass
        error = error or (done.stderr or done.stdout).strip()[-300:]
    raise watch.HerdrError(f"no answer from its session list: {error or 'empty'}")


def scan(screens: bool = False) -> dict:
    """Every PC's part, the PCs that weren't read with the reason, and the sessions with a PC-wide address."""
    parts, unread = {}, {}
    try:
        others = machines()
    except watch.HerdrError as error:
        others, unread = {}, {"other PCs": str(error)}
    with ThreadPoolExecutor(max(4, len(others) + 1)) as pool:
        jobs = {HERE: pool.submit(part, screens)}
        for name, state in others.items():
            if state == "connected":
                jobs[name] = pool.submit(there, name, screens)
            else:
                unread[name] = f"Herdr says {state or 'nothing about its state'}"
        for name, job in jobs.items():
            try:
                parts[name] = job.result()
            except watch.HerdrError as error:
                unread[name] = str(error)
    tickets = merge_tickets(parts)
    own, sessions = os.environ.get("CLAUDE_CODE_SESSION_ID"), []
    for name, piece in parts.items():
        for item in piece["sessions"]:
            label = item.get("terminal") or str(item.get("session_id") or item.get("name"))[:8]
            sessions.append({**item, "pc": name, "ref": label if name == HERE else f"{name}/{label}",
                             "own": bool(own) and item.get("session_id") == own,
                             "tickets": tickets_of(item, tickets)})
    return {"read": {name: len(piece["sessions"]) for name, piece in parts.items()}, "unread": unread,
            "notes": [f"{name}: {note}" for name, piece in parts.items() for note in piece["notes"]],
            "sessions": sessions, "tickets": tickets}


def merge_tickets(parts: dict) -> dict:
    """The newest copy of each ticket, and every other claim on it: a claim travels only when its tracker is published."""
    merged: dict = {}
    for name, piece in parts.items():
        for key, ticket in piece["tickets"].items():
            seen = merged.setdefault(key, {**ticket, "claims": {}})
            if newer(ticket, seen):
                merged[key] = {**ticket, "claims": seen["claims"]}
            if ticket["status"] in ACTIVE and ticket.get("owner"):
                merged[key]["claims"].setdefault(ticket["owner"], []).append(name)
    return merged


def holds(session: dict, owner: Optional[str]) -> bool:
    """agent-flow names a Claude Code session "claude:" and the start of its id."""
    kind, _, start = (owner or "").partition(":")
    return kind == "claude" and len(start) >= 6 and str(session.get("session_id") or "").startswith(start)


def ids_in(text: Optional[str], tickets: dict) -> set:
    """Known ticket ids in a text, also inside a branch name such as af/scf-0abcd-title."""
    words = re.findall(r"[a-z0-9]+(?:-[a-z0-9]+)*", (text or "").lower())
    pairs = {"-".join(parts[i:i + n]) for parts in (w.split("-") for w in words) for n in (2, 3) for i in range(len(parts) - n + 1)}
    return pairs & tickets.keys()


def tickets_of(session: dict, tickets: dict) -> dict:
    """The tickets a session works on, with how that is known."""
    found = {key: "in its name" for key in ids_in(session.get("name"), tickets)}
    found.update((key, "its branch") for key in ids_in((session.get("repo") or {}).get("branch"), tickets))
    found.update((key, "claimed") for key, t in tickets.items()
                 if t["status"] in ACTIVE and any(holds(session, owner) for owner in t["claims"]))
    return found


def repo_name(remote: Optional[str]) -> str:
    return (remote or "").rsplit("/", 1)[-1]


def overlaps(result: dict) -> list:
    """Pairs of sessions that may touch the same work, strong ones first, each with its reasons."""
    found, tickets = [], result["tickets"]
    for one, two in combinations(result["sessions"], 2):
        strong, weak = [], []
        a, b = one.get("repo") or {}, two.get("repo") or {}
        if a and b and one["pc"] == two["pc"] and a["top"] == b["top"]:
            strong.append(f"same folder {a['top']} ({a['uncommitted']} uncommitted)")
        elif a and b and a["remote"] and a["remote"] == b["remote"]:
            if a["branch"] == b["branch"] and a["branch"] not in DEFAULT_BRANCHES:
                strong.append(f"same branch {a['branch']} of {a['remote']}")
            else:
                weak.append(f"same repository {a['remote']}, other checkout")
        elif a and b and a["root"] and a["root"] == b["root"]:
            weak.append(f"same first commit, so perhaps one repository under two names: {a['remote']}, {b['remote']}")
        shared = one["tickets"].keys() & two["tickets"].keys()
        strong += [f"same ticket {key}: {one['tickets'][key]} / {two['tickets'][key]}" for key in sorted(shared)]
        for x, y in ((one, two), (two, one)):
            claimed = {tickets[key].get("remote") for key, how in x["tickets"].items() if how == "claimed"} - {None}
            if y.get("repo") and y["repo"]["remote"] in claimed and (x.get("repo") or {}).get("remote") != y["repo"]["remote"]:
                weak.append(f"{x['ref']} holds a ticket of {y['repo']['remote']}, where {y['ref']} works")
            if x["own"]:
                continue  # the reader's own screen names everything it has just looked at
            said = ids_in(x.get("screen"), tickets) & {k for k, how in y["tickets"].items() if how == "claimed"} - shared
            weak += [f"{x['ref']}'s screen names {key}, which {y['ref']} holds" for key in sorted(said)]
            name = repo_name((y.get("repo") or {}).get("remote"))
            if x.get("screen") and len(name) > 5 and name != repo_name((x.get("repo") or {}).get("remote")):
                if re.search(rf"(?<![\w-]){re.escape(name)}(?![\w-])", x["screen"], re.I):
                    weak.append(f"{x['ref']}'s screen names {name}, where {y['ref']} works")
        if one["name"].strip().lower() == two["name"].strip().lower() != "(unnamed)":
            weak.append("same title")
        if strong or weak:
            found.append({"strength": "STRONG" if strong else "weak", "sessions": [one["ref"], two["ref"]], "reasons": strong + weak})
    return sorted(found, key=lambda o: o["strength"] != "STRONG")


def expired(ticket: dict) -> bool:
    try:
        until = datetime.datetime.fromisoformat(ticket["lease_until"].replace("Z", "+00:00"))
    except (KeyError, ValueError, AttributeError):
        return True  # no lease: nobody has to renew it, so it says nothing about a running session
    return until < datetime.datetime.now(datetime.timezone.utc)


def holder(ticket: dict, result: dict) -> str:
    """Who has a ticket now, as far as that can be told."""
    names = [s["ref"] for s in result["sessions"] if holds(s, ticket.get("owner"))]
    if names:
        return f"held by {names[0]}"
    lease = "lease expired" if expired(ticket) else f"lease until {ticket['lease_until']}"
    if not str(ticket.get("owner")).startswith("claude:"):
        return f"owner {ticket.get('owner')} is no Claude Code session id, so whether it still works can't be told; {lease}"
    seen = "its session may run on a PC that wasn't read" if result["unread"] else "no running session on the PCs that were read has this id"
    return f"owner {ticket['owner']}: {seen}; {lease}"


def claims(result: dict) -> list:
    """Claims that need a look: two owners, or work under way whose owner isn't running. A ticket that waits for its review
    needs no running session, so it counts only with two owners."""
    found, away = [], {}
    for key, ticket in sorted(result["tickets"].items()):
        if ticket["status"] not in ACTIVE:
            continue
        if len(ticket["claims"]) > 1:
            who = "; ".join(f"{owner} on {', '.join(pcs)}" for owner, pcs in ticket["claims"].items())
            found.append({"strength": "STRONG", "tickets": [key], "why": f"more than one owner: {who}. The newest copy names {ticket['owner']}"})
        elif ticket["status"] in WORKING and ticket.get("owner") and not any(holds(s, ticket["owner"]) for s in result["sessions"]):
            away.setdefault(holder(ticket, result), []).append(key)
    return found + [{"strength": "weak", "tickets": keys, "why": why} for why, keys in away.items()]


def check(result: dict, ticket: Optional[str], branch: Optional[str], repo: Optional[dict]) -> tuple:
    """("free", "taken" or "unknown", the reasons, and what else is worth knowing). The caller's own session doesn't count."""
    taken, unsure, also = [], [f"{name} wasn't read: {why}" for name, why in result["unread"].items()], []
    wanted = ({ticket.lower()} if ticket else set()) | ids_in(branch, result["tickets"])
    others = [s for s in result["sessions"] if not s["own"]]
    own = next((s for s in result["sessions"] if s["own"]), {})
    for key in sorted(wanted):
        item = result["tickets"].get(key)
        if item is None:
            unsure.append(f"{key} is in no tracker that was read")
        elif item["status"] in CLOSED:
            taken.append(f"{key} is already {item['status']}")
        elif item["status"] in ACTIVE and item.get("owner") and not holds(own, item["owner"]):
            taken.append(f"{key} is {item['status']}, {holder(item, result)}")
        elif item["status"] == "blocked":
            taken.append(f"{key} is blocked")
        taken += [f"{s['ref']} works on {key} ({s['tickets'][key]})" for s in others if s["tickets"].get(key) not in (None, "claimed")]
    for s in others:
        theirs = s.get("repo")
        if not theirs:
            continue
        same = bool(repo) and (theirs["remote"] == repo["remote"] if repo["remote"] else theirs["top"] == repo["top"])
        if branch and theirs["branch"] == branch and (same or not repo):
            taken.append(f"{s['ref']} is on branch {branch} of {theirs['remote'] or theirs['top']}")
        if repo and s["pc"] == HERE and theirs["top"] == repo["top"]:
            taken.append(f"{s['ref']} works in {repo['top']}")
        elif same:
            also.append(f"{s['ref']} works in another checkout of this repository, on {theirs['branch'] or 'no branch'}: {s['name']}")
    return ("taken" if taken else "unknown" if unsure else "free"), taken + unsure, also + result["notes"]


# ---- output -------------------------------------------------------------------------------------------------------

def clean(text: object) -> str:
    """One line without control characters: names and titles are written by other programs."""
    return re.sub(r"[\x00-\x1f\x7f-\x9f]+", " ", str(text)).strip()


def pcs_read(result: dict) -> list:
    return ["Read: " + ", ".join(f"{name} ({count})" for name, count in result["read"].items())] + [
        f"NOT READ: {name}: {why}" for name, why in result["unread"].items()]


def report(result: dict) -> list:
    lines = [*pcs_read(result), *(f"note: {note}" for note in result["notes"]), "", "Sessions"]
    for s in result["sessions"]:
        repo = s.get("repo")
        state = s["status"] + (f" ({s['waiting_for']})" if s.get("waiting_for") else "")
        age = "" if s.get("age_seconds") is None else f" {s['age_seconds'] // 60} min"
        work = f"{repo['remote'] or repo['top']} @ {repo['branch'] or 'no branch'}" if repo else f"no repository: {s.get('cwd')}"
        if repo:
            work += f", {repo['uncommitted']} uncommitted, {repo['unpushed']} unpushed"
        held = "".join(f" | {key} {how}" for key, how in s["tickets"].items())
        lines.append(f"  {s['ref']}{' (this session)' if s['own'] else ''} | {s['agent']} | {state}{age} | {s['name']} | {work}{held}")
    pairs, owed = overlaps(result), claims(result)
    lines += ["", "Overlaps (evidence, not a verdict)", *(f"  {o['strength']} {' + '.join(o['sessions'])}: {'; '.join(o['reasons'])}" for o in pairs)]
    lines += ["" if pairs else "  none", "Claims to look at", *(f"  {c['strength']} {', '.join(c['tickets'])}: {c['why']}" for c in owed)]
    return lines + ([] if owed else ["  none"])


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    scanner = sub.add_parser("scan", help="list all sessions and where they overlap")
    scanner.add_argument("--screens", action="store_true", help="also read the end of each session's screen, and look for mentions")
    checker = sub.add_parser("check", help="is a ticket, branch or checkout free?")
    checker.add_argument("--ticket")
    checker.add_argument("--branch")
    checker.add_argument("--repo", help="a checkout on this PC")
    for command in (scanner, checker):
        command.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    repo = None
    if args.command == "check":
        if not (args.ticket or args.branch or args.repo):
            parser.error("check needs --ticket, --branch or --repo")
        repo = repository(args.repo) if args.repo else None
        if args.repo and repo is None:
            parser.error(f"{args.repo} is no git checkout")
    result = scan(getattr(args, "screens", False))
    if args.command == "check":
        verdict, reasons, also = check(result, args.ticket, args.branch, repo)
        if args.json:
            print(json.dumps({"verdict": verdict, "reasons": reasons, "also": also, "read": result["read"]}, indent=2))
        else:
            print("\n".join(clean(line) for line in [verdict.upper(), *reasons, *(f"also: {a}" for a in also), *pcs_read(result)[:1]]))
        return {"free": 0, "taken": 3, "unknown": 4}[verdict]
    if args.json:
        active = {key: ticket for key, ticket in result["tickets"].items() if ticket["status"] in ACTIVE}
        print(json.dumps({**result, "tickets": active, "overlaps": overlaps(result), "claims": claims(result)}, indent=2))
    else:
        print("\n".join(clean(line) if line.strip() == line else "  " + clean(line) for line in report(result)))
    return 0 if HERE in result["read"] else 1


if __name__ == "__main__":
    sys.exit(main())
