#!/usr/bin/env python3
"""List the agent sessions of this PC and every PC that Herdr has connected, and where their work overlaps. Read-only.

  scan [--json] [--screens]    sessions with repository, branch and tickets; overlaps with their evidence; claims
  check [--ticket ID] [--branch NAME] [--repo DIR] [--json]
                               whether a ticket, a branch or a checkout is free before new work starts

An overlap is evidence, not a verdict: "STRONG" means the same folder, branch or ticket, "weak" the same repository, title or
a mention on a screen. Whether two sessions do the same work is for the reader to judge.

Each PC is read by the same code: this script sends itself and session-watch's watch.py to "python -" there (hc exec) and
installs nothing. It lists and reads terminals, asks git, and reads .agent-flow/tickets.jsonl of the repositories beside
the sessions' checkouts. It never types into, closes or starts a session. What can't be read is reported, for a whole PC or a
part of it, and "check" never says free then.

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
import time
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

class GitError(RuntimeError):
    """Git didn't answer, so nothing is known. Not the same as "no repository" or "no branch"."""


def git(folder: str, *args: str, none: tuple = ()) -> Optional[str]:
    """What a git query prints. None: it ended with one of the codes in "none", which mean "there is none". No optional locks, so
    a session's own git command is never disturbed."""
    try:
        done = subprocess.run(["git", "-C", folder, *args], capture_output=True, encoding="utf-8", errors="replace", timeout=20,
                              env={**os.environ, "GIT_OPTIONAL_LOCKS": "0", "LC_ALL": "C"})
    except (OSError, subprocess.TimeoutExpired) as error:
        raise GitError(f"git {args[0]}: {type(error).__name__}") from error
    if done.returncode and done.returncode not in none:
        raise GitError(f"git {args[0]}: {done.stderr.strip()[:200] or done.returncode}")
    return None if done.returncode else done.stdout.strip()


def maybe(folder: str, *args: str) -> Optional[str]:
    """A git query whose answer is only shown, or that fails in a repository without commits."""
    try:
        return git(folder, *args)
    except GitError:
        return None


def address(url: Optional[str]) -> Optional[str]:
    """host/owner/name of a remote, whatever its form. Everything up to the last "@" and after "?" or "#" can hold a password."""
    rest = re.split(r"[?#]", re.sub(r"^[a-z+]+://", "", url or "", flags=re.I))[0].rsplit("@", 1)[-1]
    found = re.match(r"([\w-]+(?:\.[\w-]+)+)(?::\d+)?[:/]+(.+?)(?:\.git)?/*\Z", rest)
    return f"{found[1]}/{found[2]}".lower() if found else None


def origin(folder: str) -> Optional[str]:
    return address(git(folder, "config", "--get", "remote.origin.url", none=(1,)))


def branch_of(top: str) -> str:
    """The branch of a checkout, also in the middle of a rebase. Empty: none is checked out."""
    name = git(top, "branch", "--show-current")
    for state in () if name else ("rebase-merge", "rebase-apply"):
        try:
            name = name or Path(git(top, "rev-parse", "--path-format=absolute", "--git-path", f"{state}/head-name") or "").read_text(encoding="utf-8")
        except OSError:
            continue
    return re.sub(r"^refs/heads/", "", (name or "").strip())


def repository(folder: str) -> Optional[dict]:
    """What identifies a checkout. Folder and space names differ between PCs, so they don't count. None: no repository."""
    try:
        top = git(folder, "rev-parse", "--show-toplevel")
    except GitError as error:
        if "not a git repository" in str(error):
            return None
        raise
    common = git(folder, "rev-parse", "--path-format=absolute", "--git-common-dir")
    dirty, ahead = maybe(top, "status", "--porcelain"), maybe(top, "rev-list", "--count", "HEAD", "--not", "--remotes")
    main = str(Path(common).parent) if Path(common).name == ".git" else top
    return {"top": top, "main": main, "remote": origin(top), "branch": branch_of(top),
            "root": (maybe(top, "rev-list", "--max-parents=0", "HEAD") or "").split("\n")[-1] or None,
            "uncommitted": None if dirty is None else len(dirty.splitlines()), "unpushed": int(ahead) if ahead else None}


def same_repository(one: dict, two: dict) -> bool:
    """The same remote, or the same first commit: a remote can be missing, renamed, or written with an SSH alias."""
    return bool(one["remote"] and one["remote"] == two["remote"]) or bool(one["root"] and one["root"] == two["root"])


def read_tracker(path: Path) -> tuple:
    """The tickets in one tracker file, and how many of its rows can't be used."""
    rows, bad = [], 0
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            item = json.loads(line)
            rows.append({"id": item["id"].lower(), "status": item["status"].lower(), "version": int(item.get("version") or 0),
                         "updated_at": str(item.get("updated_at") or ""), "title": str(item.get("title"))[:120],
                         **{k: item.get(k) for k in ("owner", "lease_until")}})
        except (ValueError, KeyError, TypeError, AttributeError):
            bad += 1
    return rows, bad


def trackers(mains: Sequence[str]) -> tuple:
    """The tickets of the agent-flow repositories among these checkouts and directly beside them, {id: newest copy with every claim},
    and what couldn't be read."""
    home, folders, gaps = Path.home().resolve(), {}, []
    for main in mains:
        path = Path(main).resolve()
        folders[path] = None
        if path.parent != home and path.parent not in home.parents:  # never list a user's own folder
            try:
                folders.update((child, None) for child in sorted(path.parent.iterdir()))
            except OSError as error:
                gaps.append(f"the folders beside {path} can't be listed: {error}")
    found: dict = {}
    for folder in folders:
        path = folder / ".agent-flow" / "tickets.jsonl"
        try:
            if not path.exists() and not (path.parent / "flow.db").exists():  # a database without the file is a gap, not an empty tracker
                continue
            rows, bad = read_tracker(path)
            if bad:  # agent-flow may be writing the file at this moment
                time.sleep(0.3)
                rows, bad = read_tracker(path)
        except (OSError, ValueError) as error:
            gaps.append(f"the tracker in {folder} can't be read: {type(error).__name__}")
            continue
        if bad:
            gaps.append(f"the tracker in {folder} has {bad} damaged rows")
        remote = None
        if any(row["status"] in ACTIVE for row in rows):
            try:
                remote = origin(str(folder))
            except GitError:
                pass
        for row in rows:
            key = row.pop("id")
            claim = {row["owner"]: row["lease_until"]} if row["status"] in ACTIVE and row["owner"] else {}
            copy = {**row, "remote": remote, "claims": claim, "closed": row["status"] in CLOSED}
            found[key] = join(found[key], copy) if key in found else copy
    return found, gaps


def join(one: dict, other: dict) -> dict:
    """The newer of two copies, with the claims of both: a claim travels only when its tracker is published."""
    first, second = (one, other) if newer(one, other) else (other, one)
    return {**first, "claims": {**second["claims"], **first["claims"]}, "closed": one["closed"] or other["closed"]}


def newer(one: dict, other: dict) -> bool:
    """The higher version, then the later change. agent-flow also never reopens a closed ticket this way: see "closed" in check()."""
    return (one["version"], one["updated_at"]) > (other["version"], other["updated_at"])


def screen_tail(terminal: str, lines: int = 40) -> Optional[str]:
    try:
        text = watch.herdr("hc", "read", terminal, "--json").get("text") or ""
    except watch.HerdrError:
        return None
    return "\n".join([line.rstrip()[:300] for line in text.splitlines() if re.search(r"\w", line)][-lines:])


def terminals() -> list:
    """Every terminal of this PC. One that closed since it was listed is left out; any other failure counts."""
    found = []
    for item in watch.herdr("hc", "ls", "--json")["terminals"]:
        if "/" not in item["address"]:  # "laptop/t4" is another PC's
            try:
                found.append(watch.herdr("hc", "get", item["address"], "--json"))
            except watch.HerdrError as error:
                if "not_found" not in str(error):
                    raise
    return found


def match_terminals(sessions: list) -> None:
    """Add the terminals to the Claude Code sessions. It fails when a terminal closes meanwhile, so it gets three tries."""
    for attempt in range(3):
        try:
            watch.add_terminals(sessions)
            return
        except watch.HerdrError:
            if attempt == 2:
                raise


def part(screens: bool = False, mains: Sequence[str] = ()) -> dict:
    """The live sessions of the PC this runs on, their repositories and its tickets. "gaps" says what couldn't be read."""
    gaps: list = []
    sessions = [{"agent": "claude-code", **row} for row in watch.rows()]
    shown: list = []
    try:
        match_terminals(sessions)
        shown = terminals()
    except watch.HerdrError as error:
        gaps.append(f"Herdr can't be read, so only Claude Code sessions are listed: {error}")
    known = {item.get("terminal") for item in sessions}
    for item in shown:
        status, front = item.get("status") or {}, item.get("foreground") or {}
        if item.get("state") != "live" or not status.get("app") or item["address"] in known:
            continue
        if status["app"] == "claude-code":
            gaps.append(f"{item['address']} shows Claude Code, but which session it is can't be told")
            continue
        sessions.append({"agent": status["app"], "name": SPINNER.sub("", item.get("title") or "") or "(unnamed)", "status": status.get("state"),
                         "waiting_for": status.get("msg") if status.get("state") == "blocked" else None, "session_id": None,
                         "age_seconds": None, "status_updated_at": item.get("status_ms"), "terminal": item["address"],
                         "where": (item.get("labels") or {}).get("where"), "cwd": front.get("cwd") or item.get("cwd")})

    def look(folder: str) -> object:
        try:
            return repository(folder)
        except GitError as error:
            return error

    folders = sorted({item["cwd"] for item in sessions if item.get("cwd")})
    with ThreadPoolExecutor(4) as pool:
        repositories = dict(zip(folders, pool.map(look, folders)))
    for item in sessions:
        item["repo"] = repositories.get(item.get("cwd"))
        if isinstance(item["repo"], GitError) or not item.get("cwd"):
            gaps.append(f"the repository of {item.get('terminal') or item['name']} can't be told: {item['repo'] or 'no folder'}")
            item["repo"] = None
        item["screen"] = screen_tail(item["terminal"]) if screens and item.get("terminal") else None
    tickets, missing = trackers(sorted({item["repo"]["main"] for item in sessions if item["repo"]} | set(mains)))
    return {"sessions": sessions, "tickets": tickets, "gaps": gaps + missing}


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


def scan(screens: bool = False, mains: Sequence[str] = ()) -> dict:
    """Every PC's part, the PCs that weren't read with the reason, and the sessions with a PC-wide address."""
    parts, unread = {}, {}
    try:
        others = machines()
    except watch.HerdrError as error:
        others, unread = {}, {"other PCs": str(error)}
    with ThreadPoolExecutor(max(4, len(others) + 1)) as pool:
        jobs = {HERE: pool.submit(part, screens, mains)}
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
            "gaps": {name: piece["gaps"] for name, piece in parts.items() if piece["gaps"]},
            "sessions": sessions, "tickets": tickets}


def merge_tickets(parts: dict) -> dict:
    """The newest copy of each ticket over all PCs, with every claim and the PCs that know it."""
    merged: dict = {}
    for name, piece in parts.items():
        for key, ticket in piece["tickets"].items():
            copy = {**ticket, "claims": {owner: {"lease_until": lease, "pcs": [name]} for owner, lease in ticket["claims"].items()}}
            if key in merged:
                old = merged[key]["claims"]
                pcs = {owner: old.get(owner, {"pcs": []})["pcs"] + copy["claims"].get(owner, {"pcs": []})["pcs"] for owner in {**old, **copy["claims"]}}
                copy = join(merged[key], copy)
                copy["claims"] = {owner: {**claim, "pcs": pcs[owner]} for owner, claim in copy["claims"].items()}
            merged[key] = copy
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
                 if t["status"] not in CLOSED and any(holds(session, owner) for owner in t["claims"]))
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
        elif a and b and same_repository(a, b):
            if a["branch"] == b["branch"] and a["branch"] not in DEFAULT_BRANCHES:
                strong.append(f"same branch {a['branch']} of {a['remote'] or b['remote'] or a['top']}")
            elif a["remote"] == b["remote"] and a["remote"]:
                weak.append(f"same repository {a['remote']}, other checkout")
            else:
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


def expired(lease: Optional[str]) -> bool:
    """Whether a lease has run out. No lease counts as run out: it says nothing about a running session."""
    try:
        return datetime.datetime.fromisoformat(lease.replace("Z", "+00:00")) < datetime.datetime.now(datetime.timezone.utc)
    except (ValueError, AttributeError, TypeError):
        return True


def owners(ticket: dict, result: dict) -> list:
    """Whose claims still count: the newest copy's owner, and in older copies an owner that runs or whose lease does."""
    if ticket["status"] in CLOSED:
        return []
    return [owner for owner, claim in ticket["claims"].items()
            if (ticket["status"] in ACTIVE and owner == ticket["owner"]) or not expired(claim["lease_until"])
            or any(holds(s, owner) for s in result["sessions"])]


def holder(owner: str, ticket: dict, result: dict) -> str:
    """Whether the owner of a claim still works, as far as that can be told."""
    names = [s["ref"] for s in result["sessions"] if holds(s, owner)]
    if names:
        return f"held by {names[0]}"
    until = ticket["claims"][owner]["lease_until"]
    lease = "lease expired" if expired(until) else f"lease until {until}"
    if not owner.startswith("claude:"):
        return f"owner {owner} is no Claude Code session id, so whether it still works can't be told; {lease}"
    seen = "its session may run on a PC that wasn't read" if result["unread"] else "no running session on the PCs that were read has this id"
    return f"owner {owner}: {seen}; {lease}"


def claims(result: dict) -> list:
    """Claims that need a look: two owners, or work under way whose owner isn't running. A ticket that waits for its review
    needs no running session, so it counts only with two owners."""
    found, away = [], {}
    for key, ticket in sorted(result["tickets"].items()):
        held = owners(ticket, result)
        if len(held) > 1:
            who = "; ".join(f"{owner} on {', '.join(ticket['claims'][owner]['pcs'])}" for owner in held)
            found.append({"strength": "STRONG", "tickets": [key], "why": f"more than one owner: {who}. The newest copy is {ticket['status']}, owner {ticket['owner']}"})
        elif held and ticket["status"] in WORKING and not any(holds(s, held[0]) for s in result["sessions"]):
            away.setdefault(holder(held[0], ticket, result), []).append(key)
    return found + [{"strength": "weak", "tickets": keys, "why": why} for why, keys in away.items()]


def check(result: dict, ticket: Optional[str], branch: Optional[str], repo: Optional[dict]) -> tuple:
    """("free", "taken" or "unknown", the reasons, and what else is worth knowing). The caller's own session doesn't count.
    Free needs everything to be read: a session or claim that couldn't be seen may be the one in the way."""
    taken, also = [], []
    unsure = [f"{name} wasn't read: {why}" for name, why in result["unread"].items()]
    unsure += [f"{name} was read only in part: {gap}" for name, found in result["gaps"].items() for gap in found]
    named = ids_in(branch, result["tickets"])
    if branch and branch.lower().startswith("af/") and not named:  # agent-flow's own pattern: af/<ticket>-<title>
        unsure.append(f"{branch} looks like the branch of a ticket that is in no tracker that was read")
    others = [s for s in result["sessions"] if not s["own"]]
    own = next((s for s in result["sessions"] if s["own"]), {})
    for key in sorted(({ticket.lower()} if ticket else set()) | named):
        item = result["tickets"].get(key)
        if item is None:
            unsure.append(f"{key} is in no tracker that was read")
            continue
        rivals = [owner for owner in owners(item, result) if not holds(own, owner)]
        if item["status"] in CLOSED:
            taken.append(f"{key} is already {item['status']}")
        elif item["status"] == "blocked":
            taken.append(f"{key} is blocked")
        elif item["status"] in ACTIVE and not item["owner"]:
            taken.append(f"{key} is {item['status']}, without an owner")
        elif item["closed"]:
            unsure.append(f"{key} is closed in one tracker and {item['status']} in another: settle that first")
        taken += [f"{key} is claimed, {holder(owner, item, result)}" for owner in rivals]
        taken += [f"{s['ref']} works on {key} ({s['tickets'][key]})" for s in others if s["tickets"].get(key) not in (None, "claimed")]
    for s in others:
        theirs = s.get("repo")
        if not theirs:
            continue
        same = bool(repo) and same_repository(theirs, repo)
        if branch and theirs["branch"] == branch and (same or not repo):
            taken.append(f"{s['ref']} is on branch {branch} of {theirs['remote'] or theirs['top']}")
        elif branch and repo and theirs["branch"] == branch and not (theirs["root"] and repo["root"]):
            unsure.append(f"{s['ref']} is on a branch {branch} too, and whether that is the same repository can't be told")
        if repo and s["pc"] == HERE and theirs["top"] == repo["top"]:
            taken.append(f"{s['ref']} works in {repo['top']}")
        elif same:
            also.append(f"{s['ref']} works in another checkout of this repository, on {theirs['branch'] or 'no branch'}: {s['name']}")
    return ("taken" if taken else "unknown" if unsure else "free"), taken + unsure, also


# ---- output -------------------------------------------------------------------------------------------------------

def clean(text: object) -> str:
    """One line without control characters: names and titles are written by other programs."""
    return re.sub(r"[\x00-\x1f\x7f-\x9f]+", " ", str(text)).strip()


def pcs_read(result: dict) -> list:
    return ["Read: " + ", ".join(f"{name} ({count})" for name, count in result["read"].items())] + [
        f"NOT READ: {name}: {why}" for name, why in result["unread"].items()] + [
        f"READ ONLY IN PART: {name}: {gap}" for name, found in result["gaps"].items() for gap in found]


def report(result: dict) -> list:
    lines = [*pcs_read(result), "", "Sessions"]
    for s in result["sessions"]:
        repo = s.get("repo")
        state = (s["status"] or "state unknown") + (f" ({s['waiting_for']})" if s.get("waiting_for") else "")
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
    repo, folder = None, getattr(args, "repo", None)
    if args.command == "check":
        if not (args.ticket or args.branch or args.repo):
            parser.error("check needs --ticket, --branch or --repo")
        try:
            repo = repository(folder) if folder else None
        except GitError as error:
            print(f"UNKNOWN\n{clean(folder)}: {clean(error)}")
            return 4
        if folder and repo is None:
            parser.error(f"{folder} is no git checkout")
    result = scan(getattr(args, "screens", False), [repo["main"]] if repo else [])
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
