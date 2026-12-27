#!/usr/bin/env python3
"""Show which git checkouts on every configured PC are safe to update, and update the approved ones.

    python -I update_checkouts.py check [--plan-out FILE | --gh] [--json] [--timeout 60] [--pc-timeout 900]
    python -I update_checkouts.py apply --plan FILE --approve CODE [--only PC:CHECKOUT]... [--json] [--pc-timeout 3600]

check: for this PC and each configured peer it finds the checkouts, leaves out those where an agent session is working,
runs "git fetch --prune --no-prune-tags origin" in the rest and asks fast_forward.py for a plan. It prints one table.
States:

    current           on the default branch and level with origin after a fetch that worked
    safe to update    fast_forward.py has an action that loses nothing and ends on the default branch
    needs a person    anything else, with the reason
    skipped           a live agent session works in it or in one of its linked worktrees, or a ticket in its agent-flow
                      tracker has a claim that hasn't run out; it isn't fetched either
    not checked       the PC, the folder or the fetch failed, so nothing is known about it

--plan-out also saves the "safe to update" rows with their evidence, and prints the approval code of exactly that file.

apply: runs the rows of that file through fast_forward.py's own apply, one checkout at a time on each PC. It needs the
code, so an edited or another plan is refused. Just before each checkout it reads the evidence and the live sessions
again, and the sessions once more just before it writes: a row whose commits, branch, changed files or sessions differ
is left alone. A change to the git configuration stops the rest of that PC. Then a fresh check compares each updated
checkout with origin. Results: updated, skipped, failed, or unchecked (no result came back, so the checkout may have
changed).

Writes of check: a fetch updates remote-tracking refs and can add tags; it deletes no tag. fast_forward.py rehearses a
ticket import in a temporary folder, and reading an agent-flow database can leave SQLite's flow.db-wal and flow.db-shm
beside it. No tracked file, index or local branch changes, on any PC. apply changes the approved checkouts, and writes
backups and a receipt with the undo commands to ~/.update-checkouts-backups on the PC that holds the checkout.

Peers get this script, repo_inventory.py and fast_forward.py over ssh stdin, so nothing is installed there. This PC
runs the same program in a child process. Peers and projects folders come from ~/.config/cross-pc-ssh.json (hosts,
peers, self, local_roots) and ~/.config/repo-inventory.json (root, depth, ssh_python, ssh_commands). A peer without
an ssh_python entry uses "python".

Exit codes: check: 0 every checkout is current, 1 something else is in the table. apply: 0 every selected row was
updated and compared with origin, 1 anything else. Both: 2 usage or configuration error.
Python 3.9+, stdlib only; no network access except git and the ssh client.
"""
from __future__ import annotations

import argparse
import base64
import contextlib
import datetime
import hashlib
import json
import os
import re
import socket
import sqlite3
import subprocess
import sys
import time
import types
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

SCHEMA, PLAN_SCHEMA, APPLY_SCHEMA = "update-checkouts-check", "update-checkouts-plan", "update-checkouts-apply"
CURRENT, SAFE, PERSON, SKIPPED, NOT_CHECKED = STATES = (
    "current", "safe to update", "needs a person", "skipped", "not checked")
RESULTS = UPDATED, LEFT, FAILED, UNCHECKED = "updated", "skipped", "failed", "unchecked"
BACKUPS = ".update-checkouts-backups"  # in the home folder of the PC that holds the checkout
SSH_CONFIG = Path("~/.config/cross-pc-ssh.json")
SSH_OPTS = ["-o", "BatchMode=yes", "-o", "ConnectTimeout=10"]
BEGIN, END = "<<<update-checkouts", "update-checkouts>>>"
WHOLE_PC = "(whole PC)"
CODEX_MINUTES = 30
# Agents that keep no record of a running session's folder. Only a warning is possible.
UNPLACED_AGENTS = {"codex", "agy", "antigravity", "cursor", "cursor-agent", "gemini", "grok"}
# What this script uses from fast_forward.py. WRITE_TIMEOUT is the newest: a copy that has it also has the tracker-ff row
# and the fetch that keeps local-only tags.
FF_NEEDS = ("GitError", "SCHEMA", "SCHEMA_VERSION", "WRITE_TIMEOUT", "_kill_tree", "apply_plan", "build_plan", "execute",
            "fetch_all", "inventory_repo", "merge_ff", "worktrees")
FF_PLUGIN = "0.5.11"  # the first version of the git plugin with all of them


class UsageError(Exception):
    pass


class SessionsUnknown(Exception):
    """The live sessions can't be listed, so no checkout on this PC may be called safe or current."""


class NoAnswer(Exception):
    """A PC gave no usable answer."""


# ---------------------------------------------------------------- live sessions (runs on each PC)

def processes() -> dict[int, str]:
    """{pid: lowercase name without .exe}. Get-Process, because tasklist is refused in some ssh logons."""
    cmd = ["powershell", "-NoProfile", "-NonInteractive", "-Command",
           "Get-Process | ForEach-Object { '{0} {1}' -f $_.Id, $_.ProcessName }"] if os.name == "nt" \
        else ["ps", "-axo", "pid=,comm="]
    try:
        r = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, timeout=60, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise SessionsUnknown(f"the running processes can't be listed: {exc}")
    found = {}
    for line in r.stdout.decode("utf-8", "replace").splitlines():
        pid, _, name = line.strip().partition(" ")
        if pid.isdigit():
            found[int(pid)] = re.sub(r"\.exe$", "", os.path.basename(name.strip()).lower())
    if not found:
        raise SessionsUnknown(f"the running processes can't be listed (exit {r.returncode})")
    return found


def claude_sessions(home: Path, running: dict[int, str]) -> list[dict]:
    """Live Claude Code sessions: ~/.claude/sessions/<pid>.json whose process still runs."""
    folder = home / "sessions"
    if not folder.is_dir():
        return []
    try:
        names = sorted(os.listdir(folder))
    except OSError as exc:
        raise SessionsUnknown(f"the Claude Code session list can't be read: {exc.strerror or exc}")
    out = []
    for path in (folder / n for n in names if n.endswith(".json")):
        if not path.stem.isdigit() or int(path.stem) not in running:
            continue
        record = {}
        for _ in range(3):  # the owner may be rewriting it
            try:
                record = json.loads(path.read_text(encoding="utf-8"))
                break
            except FileNotFoundError:
                record = None
                break
            except (OSError, ValueError):
                time.sleep(0.2)
        if record is None:  # the session has just ended
            continue
        if not isinstance(record, dict) or not isinstance(record.get("cwd"), str) or not record["cwd"]:
            raise SessionsUnknown(f"the record of the running Claude Code session {path.stem} can't be read")
        name = record.get("name") or str(record.get("sessionId") or "")[:8]
        out.append({"agent": "Claude Code", "cwd": record["cwd"], "name": str(name),
                    "id": str(record.get("sessionId") or path.stem)})
    return out


def codex_sessions(home: Path, now: float) -> tuple[list[dict], list[str]]:
    """Codex sessions whose log changed lately. Codex records no process, so an idle one isn't seen."""
    out, unread = [], 0
    for path in (home / "sessions").glob("*/*/*/rollout-*.jsonl"):
        try:
            if now - path.stat().st_mtime > CODEX_MINUTES * 60:
                continue
            with path.open(encoding="utf-8-sig", errors="replace") as handle:
                payload = json.loads(handle.readline())["payload"]
            out.append({"agent": "Codex", "cwd": str(payload["cwd"]), "name": str(payload.get("id") or "")[:8]})
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            unread += 1
    return out, [f"{unread} recent Codex session log(s) can't be read, so their folders are unknown"] if unread else []


def live_sessions() -> tuple[list[dict], list[str]]:
    running = processes()
    home = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    codex, warnings = codex_sessions(Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex"), time.time())
    names = set(running.values())
    others = sorted(UNPLACED_AGENTS & names)
    if "claude" in names and not (home / "sessions").is_dir():
        others.append("claude (no session list)")
    if others:
        warnings.append(f"running here without a record of the folder they work in: {', '.join(others)}. "
                        "Check them by hand before updating anything")
    return claude_sessions(home, running) + codex, warnings


def place(path: str | Path) -> str:
    return os.path.normcase(os.path.realpath(os.path.expanduser(str(path))))


def contains(folder: str, child: str) -> bool:
    return child == folder or child.startswith(folder.rstrip(os.sep) + os.sep)


def places(path: str, worktrees: list[dict]) -> list[str]:
    """The checkout first, then every worktree that shares its repository."""
    return list(dict.fromkeys([place(path)] + [place(w["path"]) for w in worktrees if w.get("path")]))


def occupant(where: list[str], sessions: list[dict]) -> dict | None:
    return next((s for s in sessions if any(contains(p, place(s["cwd"])) for p in where)), None)


def above(where: list[str], sessions: list[dict]) -> list[str]:
    """The sessions that run in a parent folder, by folder and id: they may be working in this checkout."""
    found = {(place(s["cwd"]), s["agent"], str(s.get("id") or s["name"])) for s in sessions}
    return sorted(" ".join(f) for f in found if any(p != f[0] and contains(f[0], p) for p in where))


class TrackerUnknown(Exception):
    pass


def lease_end(value) -> float:
    """When a claim runs out, in seconds since 1970. The database has milliseconds, the snapshot a UTC time."""
    if not value:
        return 0
    if isinstance(value, (int, float)):
        return value / 1000
    end = datetime.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    return (end if end.tzinfo else end.replace(tzinfo=datetime.timezone.utc)).timestamp()


def claimed(checkout: str | Path) -> str | None:
    """The live ticket claims in this checkout's agent-flow tracker, as a reason, or None. A session can hold one while
    it runs in another folder. Where the database and the snapshot differ, the database is newer."""
    folder, found = Path(checkout, ".agent-flow"), {}
    try:
        if (folder / "tickets.jsonl").is_file():
            for line in (folder / "tickets.jsonl").read_text(encoding="utf-8").split("\n"):
                if line.strip():
                    ticket = json.loads(line)
                    found[ticket["id"]] = (ticket.get("owner"), lease_end(ticket.get("lease_until")))
        if (folder / "flow.db").is_file():
            with contextlib.closing(sqlite3.connect(f"{(folder / 'flow.db').resolve().as_uri()}?mode=ro", uri=True,
                                                    timeout=10)) as db:
                for ticket, owner, lease in db.execute("SELECT id, owner, lease_until FROM tickets"):
                    found[ticket] = (owner, lease_end(lease))
    except (OSError, ValueError, KeyError, TypeError, AttributeError, sqlite3.Error) as exc:
        raise TrackerUnknown(f"its ticket tracker can't be read, so a claim could be missed: {type(exc).__name__}: {exc}")
    live = sorted(f"{ticket} by {owner or 'unknown'}" for ticket, (owner, end) in found.items() if end > time.time())
    return f"a ticket is claimed here: {', '.join(live)}" if live else None


# ---------------------------------------------------------------- one PC (runs on each PC)

def row(folder: str, path: str | None, state: str, reason: str, actions=(), notes=()) -> dict:
    return {"folder": folder, "path": path, "state": state, "reason": reason, "actions": list(actions),
            "notes": list(notes)}


def facts(rec: dict) -> dict:
    return {k: rec.get(k) for k in ("default", "head_branch", "local_default_sha", "origin_sha", "ahead", "behind")}


def backup_folder(path: str, stamp: str) -> str:
    """One folder per checkout, so two checkouts with the same name can't share a backup."""
    name = re.sub(r"[^\w.-]", "_", Path(path).name)
    return str(Path.home() / BACKUPS / f"{stamp}-{name}-{hashlib.sha256(place(path).encode('utf-8')).hexdigest()[:8]}")


def judge(rec: dict, steps: list[dict]) -> tuple[str, str]:
    """(state, reason) from fast_forward.py's evidence. Its "noop" also covers a detached HEAD and an unmerged
    branch, and its "ff-ref" moves the default branch while the checkout stays elsewhere, so neither is taken as is."""
    fetch = rec.get("fetch") or {}
    if not fetch.get("ok"):
        return NOT_CHECKED, f"fetch failed: {fetch.get('error') or 'no result'}"
    if rec.get("error"):
        return NOT_CHECKED, f"can't be read: {rec['error']}"
    actions = [s["action"] for s in steps]
    reason = "; ".join(s["reason"] for s in steps)
    if any(a not in ("noop", "ff", "ff-ref", "archive-ff", "tracker-ff", "switch") for a in actions):
        return PERSON, reason
    default, branch = rec.get("default"), rec.get("head_branch")
    if branch != default and "switch" not in actions:
        why = [text for test, text in ((not (rec.get("head_merged") or rec.get("merged_pr")), "not merged"),
                                       (rec.get("tracked"), "uncommitted changes"),
                                       (rec.get("holder"), f"{default} is checked out in another worktree")) if test]
        if branch and not why:  # the plan knows another cause, such as a missing local default branch
            return PERSON, f"on {branch}: {reason}"
        where = f"on {branch} ({', '.join(why)})" if branch else f"detached HEAD at {(rec.get('head_sha') or '?')[:7]}"
        behind = f"; {default} is {rec['behind']} behind origin" if rec.get("behind") else ""
        return PERSON, where + behind
    if any(a != "noop" for a in actions):
        return SAFE, reason
    if rec.get("origin_sha") and rec.get("local_default_sha") == rec["origin_sha"]:
        edits = len(rec.get("tracked") or [])
        return CURRENT, f"level with origin/{default}" + (f"; {edits} uncommitted change(s)" if edits else "")
    return PERSON, reason


def before_fetch(ri, entry: dict) -> tuple[str, str] | None:
    """A state for a checkout that must not or can't be fetched."""
    if entry.get("error"):
        return NOT_CHECKED, f"can't be read: {entry['error']}"
    remote = (entry.get("remote") or {}).get("name")
    if remote != "origin":
        return PERSON, f"its remote is {remote}, not origin" if remote else "no remote to compare with"
    specs = (ri.git_try(entry["path"], ["config", "--get-all", "remote.origin.fetch"]) or "").split("\n")
    for spec in specs:
        target = spec.partition(":")[2].strip()
        if target and not target.startswith("refs/remotes/"):  # with --prune, a tag target deletes local tags
            return PERSON, f"not fetched: its fetch setting writes to {target}, not only to remote-tracking refs"
    return None


def scan(ri, ff, options: dict) -> dict:
    """The report for the PC this runs on. options["only"] limits it to those checkouts."""
    host, stamp = this_host(), time.strftime("%Y%m%d-%H%M%S")
    only = {place(p): p for p in options.get("only") or []}
    report = {"schema": SCHEMA, "host": host, "rows": [], "warnings": [], "session_warnings": []}
    try:
        sessions, warnings = live_sessions()
        entries, rows = {}, []
        for root in options["roots"]:
            try:
                snap = ri.snapshot(root, host.lower(), depth=options["depth"])
            except (ri.UsageError, OSError) as exc:
                rows.append(row(str(root), str(root), NOT_CHECKED, str(exc)))
                continue
            # The system's own words, in the PC's language: shown, never interpreted.
            rows += [row(s["folder"], None, NOT_CHECKED, s["reason"]) for s in snap["skipped"]]
            if not snap["repos"] and not snap["skipped"]:
                rows.append(row(str(root), str(root), NOT_CHECKED, "no checkouts found here"))
            for e in snap["repos"]:
                e["places"] = places(e["path"], e["worktrees"])
                entries.setdefault(e["places"][0], e)
        if only:
            entries = {k: e for k, e in entries.items() if k in only}
            rows = [row(p, p, NOT_CHECKED, "not found any more") for k, p in only.items() if k not in entries]

        # After an update a claim is no reason to skip: the update can have brought one from another PC.
        claims = (lambda path: None) if options.get("updated") else claimed
        todo = []
        for e in entries.values():
            with contextlib.suppress(TrackerUnknown):  # only a row that would be safe needs an answer: see below
                e["claim"] = claims(e["path"])
            if occupant(e["places"], sessions) or e.get("claim"):
                continue
            early = before_fetch(ri, e)
            if early:
                rows.append(row(e["folder"], e["path"], *early))
            else:
                todo.append(e)
        fetched = ff.fetch_all([e["path"] for e in todo], options["timeout"]) if todo else {}

        def plan(e: dict) -> dict:
            try:
                rec = ff.inventory_repo(e["path"], options["timeout"], options["gh"], fetched.get(e["path"]))
                planned = ff.build_plan([rec])["repos"][0]
                state, reason = judge(rec, planned["rows"])
                e["places"] = places(e["path"], rec.get("worktrees") or e["worktrees"])
                r = row(e["folder"], e["path"], state, ri.scrub(reason), [s["action"] for s in planned["rows"]],
                        planned["notes"])
                r["facts"] = facts(rec)
                if state == SAFE:
                    r["approve"] = {"entry": planned, "backup": backup_folder(e["path"], stamp)}
                return r
            except Exception as exc:  # one odd checkout must not hide the others
                return row(e["folder"], e["path"], NOT_CHECKED, f"the check failed: {type(exc).__name__}: {exc}")
        with ThreadPoolExecutor(4) as pool:
            planned = list(pool.map(plan, todo))

        later, more = live_sessions()  # fetching takes a while: a session may have started meanwhile
        sessions += later
        for e in entries.values():
            who = occupant(e["places"], sessions)
            state = SKIPPED
            why = f"a {who['agent']} session works here: {who['name'] or 'unnamed'}" if who else e.get("claim")
            try:
                why = why or claims(e["path"])
            except TrackerUnknown as exc:
                if any(r["path"] == e["path"] and r["state"] == SAFE for r in planned):
                    state, why = PERSON, str(exc)
            if why:
                rows = [r for r in rows if r["path"] != e["path"]]
                rows.append(row(e["folder"], e["path"], state, why))
        taken = {r["path"] for r in rows if r["path"]}
        rows += [r for r in planned if r["path"] not in taken]
        by_path = {e["path"]: e for e in entries.values()}
        for r in rows:
            if "approve" in r:
                r["approve"]["above"] = above(by_path[r["path"]]["places"], later)
        report["session_warnings"] = sorted(set(more))
        for cwd in sorted({s["cwd"] for s in sessions}):
            here = place(cwd)
            if any(p != here and contains(here, p) for p in entries):
                warnings.append(f"a session runs in {cwd}, above several checkouts; it may be working in any of them")
        report["rows"] = sorted(rows, key=lambda r: r["folder"].lower())
        report["warnings"] = list(dict.fromkeys(warnings + more))
    except SessionsUnknown as exc:
        report["rows"] = [row(WHOLE_PC, None, NOT_CHECKED, str(exc))]
    return report


def this_host() -> str:
    return os.environ.get("COMPUTERNAME") or socket.gethostname()


def refusal(ff, item: dict, options: dict) -> str | None:
    """Why this approved row must not run now, or None. The plan is not trusted: the row is judged again."""
    entry = item["entry"]
    rec = ff.inventory_repo(entry["repo"], options["timeout"], options["gh"], {"ok": True})
    if rec.get("error"):
        return f"can't be read: {rec['error']}"
    now = json.loads(json.dumps(ff.build_plan([rec])["repos"][0]))
    old, new = entry["evidence"], now["evidence"]
    changed = sorted(k for k in {*old, *new} if old.get(k) != new.get(k))
    if changed:
        return "changed since the plan: " + ", ".join(changed)
    state, reason = judge(rec, now["rows"])
    if state != SAFE:
        return f"not safe to update: {reason}"
    if [(r["action"], r.get("paths")) for r in now["rows"]] != [(r["action"], r.get("paths")) for r in entry["rows"]]:
        return "the plan for it is a different one now"
    return session_change(places(entry["repo"], rec["worktrees"]), item, options) or claim_change(item)


def claim_change(item: dict) -> str | None:
    """Why the ticket claims forbid touching this checkout, or None. The approved plan had no live claim."""
    try:
        return claimed(item["entry"]["repo"])
    except TrackerUnknown as exc:
        return str(exc)


def session_change(where: list[str], item: dict, options: dict) -> str | None:
    """Why the live sessions forbid touching this checkout, or None."""
    try:
        sessions, warnings = live_sessions()
    except SessionsUnknown as exc:
        return str(exc)
    who = occupant(where, sessions)
    if who:
        return f"a {who['agent']} session works here: {who['name'] or 'unnamed'}"
    if above(where, sessions) != item["above"]:
        return "the sessions in its parent folders differ from the plan"
    if sorted(set(warnings)) != options["session_warnings"]:
        return "the agents that run without a record of their folder differ from the plan"
    return None


@contextlib.contextmanager
def watched(ff, item: dict, options: dict):
    """Look at the sessions again at the last moment: fast_forward.py reads all evidence once more before it writes, and
    a ticket import takes a while before its merge. ff is this process's own copy, so the change ends with it."""
    execute, merge_ff = ff.execute, ff.merge_ff
    tracker = any(r["action"] == "tracker-ff" for r in item["entry"]["rows"])

    def checked_execute(row, now, top, *rest):
        why = session_change(places(top, now["worktrees"]), item, options) or claim_change(item)
        return {"result": "refused", "reason": why} if why else execute(row, now, top, *rest)

    def checked_merge(top, origin):  # claims don't count here: the import can just have brought one from another PC
        why = session_change(places(top, ff.worktrees(top)), item, options) if tracker else None
        if why:
            raise ff.GitError(f"stopped before the merge: {why}")
        merge_ff(top, origin)
    ff.execute, ff.merge_ff = checked_execute, checked_merge
    try:
        yield
    finally:
        ff.execute, ff.merge_ff = execute, merge_ff


def summary(receipt: dict) -> tuple[str, str]:
    """(result, reason) for one checkout from fast_forward.py's receipt."""
    outcomes = receipt["outcomes"]
    results = [o["result"] for o in outcomes]
    if results and all(r == "ok" for r in results):
        return "ok", ", ".join(o["action"] for o in outcomes)
    bad = next((o for o in reversed(outcomes) if o["result"] != "ok"), {"reason": "no outcome"})
    before, after = receipt.get("before") or {}, receipt.get("after") or {}
    moved = [f"{k} moved from {(before.get(k) or '?')[:7]} to {(v or '?')[:7]}" for k, v in after.items()
             if before.get(k) != v]
    if receipt.get("archived"):
        moved.append(f"{len(receipt['archived'])} untracked file(s) were moved to the backup folder")
    if results == ["refused"] and not moved:
        return "refused", str(bad.get("reason"))
    return "failed", "; ".join([str(bad.get("reason"))] + moved)


def apply_rows(ff, options: dict) -> dict:
    """Update the approved checkouts of the PC this runs on, one at a time. None is started after the time budget:
    the caller stops this program some time later, and that must not cut a merge off halfway."""
    started = time.monotonic()
    report = {"schema": APPLY_SCHEMA, "host": this_host(), "results": []}
    halted = None if report["host"].lower() == options["host"].lower() else "this is not the PC that the plan names"
    for item in options["apply"]:
        out = {"path": item["path"], "result": "refused", "reason": halted, "receipt": None}
        report["results"].append(out)
        if halted:
            continue
        if time.monotonic() - started >= options["budget"]:
            out["reason"] = "not started: the time for this PC was used up"
            continue
        try:
            why = refusal(ff, item, options)
        except Exception as exc:  # nothing was written yet
            why = f"the check failed: {type(exc).__name__}: {exc}"
        if why:
            out["reason"] = why
            continue
        plan = {"schema": ff.SCHEMA, "schema_version": ff.SCHEMA_VERSION, "repos": [item["entry"]],
                "timeout": options["timeout"]}
        try:
            with watched(ff, item, options):
                receipt = ff.apply_plan(plan, item["backup"])["repos"][0]
        except Exception as exc:
            out.update(result="unknown", reason=f"it stopped halfway: {type(exc).__name__}: {exc}")
            halted = "an earlier checkout on this PC stopped halfway"
            continue
        out["result"], out["reason"] = summary(receipt)
        if any(o["result"] == "config-drift" for o in receipt["outcomes"]):
            halted = "the git configuration of an earlier checkout changed, so the rest of this PC was stopped"
        if out["result"] == "refused":
            continue
        try:
            folder = Path(item["backup"])
            folder.mkdir(parents=True, exist_ok=True)
            target = folder / f"receipt-{time.time_ns()}.json"
            target.write_text(json.dumps(receipt, indent=2), encoding="utf-8")
            out["receipt"] = str(target)
        except OSError as exc:
            out["reason"] += f"; its receipt could not be saved ({exc}). Undo: {'; '.join(receipt['undo'])}"
    return report


def work(ri, ff, options: dict) -> dict:
    return apply_rows(ff, options) if "apply" in options else scan(ri, ff, options)


# ---------------------------------------------------------------- the program sent to a PC

def copies(name: str, script: str, plugin: str) -> list[Path]:
    """Every copy of a helper from another skill, best first: next to this one, in the plugin that ships it, or
    installed for the user."""
    skills = Path(__file__).resolve().parents[2]
    places = [skills / name, skills.parent.parent / plugin / "skills" / name]  # a repository's plugins/<plugin>/
    # An installed plugin: <marketplace>/<plugin>/<version>/skills. The newest version wins.
    versions = [p for p in (skills.parents[2] / plugin).glob("*/skills") if p.is_dir()]
    places += [p / name for p in sorted(versions, reverse=True, key=lambda p: [
        int(x) if x.isdigit() else -1 for x in p.parent.name.split(".")])]
    places += [Path.home() / base / "skills" / name for base in (".claude", ".agents")]
    return [folder / "scripts" / script for folder in places if (folder / "scripts" / script).is_file()]


def sibling(name: str, script: str, plugin: str) -> Path:
    found = copies(name, script, plugin)
    if not found:
        raise UsageError(f"{script} not found: this skill needs the {name} skill ({plugin} plugin) on this PC")
    return found[0]


def require_current(ff) -> None:
    """Refuse a fast_forward.py that is older than this script. It would also be sent to every peer."""
    missing = [name for name in FF_NEEDS if not hasattr(ff, name)]
    if not missing:
        return
    found = [str(p) for p in copies("fast-forward", "fast_forward.py", "git")] or ["fast_forward.py"]
    others = f" Other copies, not used: {', '.join(found[1:])}." if found[1:] else ""
    raise UsageError(f"{found[0]} is too old for this skill (it lacks {', '.join(missing)}); nothing ran.{others} "
                     f"Install or update the git plugin on this PC: it needs version {FF_PLUGIN} or later")


def load(name: str, source: str) -> types.ModuleType:
    module = types.ModuleType(name)
    module.__file__ = name + ".py"
    exec(compile(source, name + ".py", "exec"), module.__dict__)
    return module


def sources() -> dict[str, str]:
    paths = {"update_checkouts": Path(__file__),
             "repo_inventory": sibling("repo-inventory", "repo_inventory.py", "cross-pc"),
             "fast_forward": sibling("fast-forward", "fast_forward.py", "git")}
    return {name: path.read_text(encoding="utf-8") for name, path in paths.items()}


def program(code: dict[str, str], options: dict) -> bytes:
    """ASCII Python source for "python -": the three modules as base64, then one call to work()."""
    packed = base64.b64encode(json.dumps({"code": code, "options": options}).encode("utf-8")).decode("ascii")
    return (f"import base64, json, types\nD = json.loads(base64.b64decode('{packed}'))\nM = {{}}\n"
            "for n, s in D['code'].items():\n"
            "    M[n] = types.ModuleType(n)\n"
            "    M[n].__file__ = n + '.py'\n"
            "    exec(compile(s, n + '.py', 'exec'), M[n].__dict__)\n"
            "\n"
            "R = M['update_checkouts'].work(M['repo_inventory'], M['fast_forward'], D['options'])\n"
            f"print('{BEGIN}' + json.dumps(R) + '{END}')\n").encode("ascii")


# ---------------------------------------------------------------- which PCs

def read_config(path: Path) -> dict:
    path = path.expanduser()
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        raise UsageError(f"config {path.name}: {exc}")
    return _object(data, path.name)


def _object(value, what: str) -> dict:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise UsageError(f"config: {what} must be an object")
    return value


def targets(ssh_cfg: dict, inv_cfg: dict) -> list[dict]:
    """This PC first, then every peer named in either config, each ssh alias once."""
    hosts, me = _object(ssh_cfg.get("hosts"), "hosts"), str(ssh_cfg.get("self") or "").lower()
    hosts = {k: _object(v, f"hosts.{k}") for k, v in hosts.items()}
    own = next((v for k, v in hosts.items() if k.lower() == me), {})
    roots = ssh_cfg.get("local_roots") or own.get("roots") or []
    extra = os.environ.get("REPO_INVENTORY_ROOT") or inv_cfg.get("root")
    out = [{"pc": me or socket.gethostname().lower(), "ssh": None, "roots": roots or ([extra] if extra else []),
            "python": None}]
    pythons = _object(inv_cfg.get("ssh_python"), "ssh_python")
    listed = [(k, v.get("ssh") or k, v.get("roots")) for k, v in hosts.items() if k.lower() != me]
    listed += [(k, k, _object(v, f"peers.{k}").get("roots")) for k, v in _object(ssh_cfg.get("peers"), "peers").items()]
    listed += [(k, k, None) for k in [*pythons, *_object(inv_cfg.get("ssh_commands"), "ssh_commands")]]
    own_aliases = {me, str(own.get("ssh") or "").lower()} - {""}
    seen: dict[str, dict] = {}
    for name, alias, where in listed:
        if not isinstance(alias, str) or not re.fullmatch(r"[A-Za-z0-9][\w.@-]*", alias):
            raise UsageError(f"config: {alias!r} is not an ssh alias")
        if alias.lower() in own_aliases:
            continue
        # The same PC can be listed by name in one section and by ssh alias in another.
        known = next((k for k, v in seen.items() if name.lower() == v["pc"].lower()), alias.lower())
        entry = seen.setdefault(known, {"pc": name, "ssh": alias, "roots": [], "python": "python"})
        entry["roots"] = entry["roots"] or where or []
        override = pythons.get(alias, pythons.get(name))
        if override is not None:
            override = {"python": override} if isinstance(override, str) else _object(override, f"ssh_python.{alias}")
            entry["python"] = override.get("python")
            entry["roots"] = [override["root"]] if override.get("root") else entry["roots"]
        python = entry["python"]
        if not isinstance(python, str) or not python.strip() or re.search(r"[\x00-\x1f]", python):
            raise UsageError(f"config: ssh_python for {alias} needs an interpreter command")
    out += seen.values()
    for t in out:
        if not isinstance(t["roots"], list) or not all(isinstance(r, str) and r for r in t["roots"]):
            raise UsageError(f"config: roots for {t['pc']} must be a list of folders")
    return out


def remote_command(python: str) -> str:
    """The command line for the peer's default shell, which can be cmd.exe, PowerShell or a POSIX shell. PowerShell
    reads a leading quoted path as text, so a quoted Windows path is started by an encoded PowerShell command."""
    quoted = re.fullmatch(r'"([A-Za-z]:[^"]+)"\s*([^"]*)', python.strip())
    if not quoted:
        return f"{python.strip()} -I -B -"
    # PowerShell also closes a single-quoted string at the curly quotes 0x2018 to 0x201b.
    path = "".join(c * 2 if c == "'" or 0x2018 <= ord(c) <= 0x201b else c for c in quoted.group(1))
    script = f"& '{path}' {quoted.group(2)} -I -B -; exit $LASTEXITCODE"
    return "powershell -NoProfile -NonInteractive -EncodedCommand " + \
        base64.b64encode(script.encode("utf-16-le")).decode("ascii")


# ---------------------------------------------------------------- run and collect

def launch(argv: list[str], stdin: bytes, timeout: float, kill) -> tuple[int, bytes, bytes]:
    proc = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
                            start_new_session=os.name != "nt")
    try:
        out, err = proc.communicate(stdin, timeout=timeout)
    except subprocess.TimeoutExpired:
        kill(proc)
        proc.communicate()
        raise
    return proc.returncode, out, err


def clean(value, limit: int = 400) -> str:
    """One line that can't break the table or forge another row."""
    text = re.sub(r"\s+", " ", re.sub(r"[\x00-\x1f\x7f]", " ", str(value))).strip().replace("|", "/")
    return text if len(text) <= limit else text[:limit - 3] + "..."


def unpack(out: bytes, schema: str) -> dict:
    """The report between the markers. Anything else raises ValueError: a half-read PC is not a checked PC."""
    text = out.decode("utf-8", "replace")
    start, end = text.find(BEGIN), text.rfind(END)
    if start < 0 or end < start:
        raise ValueError("its answer is missing or cut off")
    data = json.loads(text[start + len(BEGIN):end])
    if not isinstance(data, dict) or data.get("schema") != schema or not isinstance(data.get("host"), str):
        raise ValueError("its answer is not a report")
    return data


def approvable(r: dict) -> bool:
    """Whether a "safe to update" row carries everything that a plan needs. Other rows need nothing."""
    if r["state"] != SAFE:
        return True
    a = r["approve"] if isinstance(r.get("approve"), dict) else {}
    entry = a["entry"] if isinstance(a.get("entry"), dict) else {}
    evidence = entry["evidence"] if isinstance(entry.get("evidence"), dict) else {}
    return isinstance(r.get("path"), str) and isinstance(a.get("backup"), str) and isinstance(a.get("above"), list) \
        and isinstance(entry.get("repo"), str) and isinstance(entry.get("default"), str) \
        and all(isinstance(evidence.get(k), str) for k in ("origin_sha", "local_default_sha", "head_branch")) \
        and isinstance(entry.get("rows"), list) and bool(entry["rows"]) \
        and all(isinstance(x, dict) and isinstance(x.get("action"), str) for x in entry["rows"])


def parse_report(out: bytes) -> dict:
    data = unpack(out, SCHEMA)
    if not isinstance(data.get("rows"), list) or not isinstance(data.get("warnings"), list) or not data["rows"]:
        raise ValueError("its answer is not a report")
    for r in data["rows"]:
        if not isinstance(r, dict) or r.get("state") not in STATES or not isinstance(r.get("folder"), str) \
                or not isinstance(r.get("reason"), str) or not isinstance(r.get("notes"), list) \
                or not isinstance(r.get("actions"), list):
            raise ValueError("its answer has a malformed row")
        known = r.get("facts") or {}
        if not isinstance(known, dict) or not all(v is None or isinstance(v, (str, int)) for v in known.values()) \
                or not isinstance(known.get("local_default_sha") or "", str) or not approvable(r):
            raise ValueError("its answer has a row with malformed evidence")
        r.update(folder=clean(r["folder"]), reason=clean(r["reason"]), notes=[clean(n, 2000) for n in r["notes"]])
    data["warnings"] = [clean(w) for w in data["warnings"]]
    return data


def without_ssh_warning(err: str) -> str:
    """The peer's own words. ssh prints its post-quantum warning first, and it alone is longer than a reason may be."""
    known = ("post-quantum key exchange", "store now, decrypt later", "openssh.com/pq")
    return "\n".join(line for line in err.splitlines() if not (line.startswith("** ") and any(k in line for k in known)))


def ask(target: dict, code: dict[str, str], options: dict, pc_timeout: float, kill, schema: str) -> dict:
    """Run the program on one PC and return its report, or raise NoAnswer with the reason."""
    stdin = program(code, options)
    argv = [sys.executable, "-I", "-B", "-"] if target["ssh"] is None \
        else ["ssh", *SSH_OPTS, target["ssh"], remote_command(target["python"])]
    try:
        status, out, err = launch(argv, stdin, pc_timeout, kill)
    except subprocess.TimeoutExpired:
        raise NoAnswer(f"no answer within {pc_timeout:.0f} s")
    except OSError as exc:
        raise NoAnswer(f"can't start {argv[0]}: {exc.strerror or exc}")
    said = clean(without_ssh_warning(err.decode("utf-8", "replace")), 200)
    if status != 0:
        what = "unreachable" if target["ssh"] and status == 255 else f"the program didn't run there (exit {status})"
        raise NoAnswer(f"{what}: {said or 'no message'}")
    try:
        return parse_report(out) if schema == SCHEMA else unpack(out, schema)
    except ValueError as exc:
        raise NoAnswer(f"{exc}" + (f": {said}" if said else ""))


def check_pc(target: dict, code: dict[str, str], options: dict, pc_timeout: float, kill) -> dict:
    try:
        if not target["roots"]:
            raise NoAnswer("no projects folder is configured for it")
        data = ask(target, code, {**options, "roots": target["roots"]}, pc_timeout, kill, SCHEMA)
    except NoAnswer as exc:
        return {"pc": target["pc"], "host": None, "warnings": [],
                "rows": [row(WHOLE_PC, None, NOT_CHECKED, clean(exc))]}
    return {"pc": target["pc"], "host": data["host"], "rows": data["rows"], "warnings": data["warnings"],
            "session_warnings": data.get("session_warnings") or []}


def check_all(found: list[dict], code: dict[str, str], options: dict, pc_timeout: float, kill) -> list[dict]:
    with ThreadPoolExecutor(max(1, len(found))) as pool:
        reports = list(pool.map(lambda t: check_pc(t, code, options, pc_timeout, kill), found))
    kept, names = [], {}
    for report in reports:
        host = (report["host"] or "").lower()
        if host and host in names:  # two ssh aliases for one PC
            names[host]["warnings"].append(f"also configured as {report['pc']}; shown once")
            continue
        if host:
            names[host] = report
        kept.append(report)
    return kept


def render(reports: list[dict]) -> str:
    lines = ["| PC | Checkout | State | Reason |", "|---|---|---|---|"]
    for report in reports:
        lines += [f"| {report['pc']} | {r['folder']} | {r['state']} | {r['reason']} |" for r in report["rows"]]
    lines.append("")
    for report in reports:
        counts = [(s, sum(r["state"] == s for r in report["rows"])) for s in STATES]
        lines.append(f"{report['pc']}: " + ("NOT CHECKED" if report["rows"][0]["folder"] == WHOLE_PC
                                            else ", ".join(f"{n} {s}" for s, n in counts if n)))
        lines += [f"  warning: {w}" for w in report["warnings"]]
        lines += [f"  note on {r['folder']}: {n}" for r in report["rows"] if r["state"] == SAFE for n in r["notes"]]
    lines.append("Nothing was updated.")
    return "\n".join(lines)


# ---------------------------------------------------------------- the approved plan

def make_plan(reports: list[dict], options: dict) -> dict:
    """What apply may do, and what the check left out and why. It holds private paths: keep it out of repositories."""
    pcs = []
    for report in reports:
        safe = [{"folder": r["folder"], "path": r["path"], **{k: r["approve"][k] for k in ("entry", "backup", "above")}}
                for r in report["rows"] if r["state"] == SAFE]
        pcs.append({"pc": report["pc"], "host": report["host"], "session_warnings": report.get("session_warnings", []),
                    "rows": safe, "others": [{k: r[k] for k in ("folder", "state", "reason")} for r in report["rows"]
                                             if r["state"] not in (SAFE, CURRENT)]})
    return {"schema": PLAN_SCHEMA, "schema_version": 1, "created": int(time.time()), "timeout": options["timeout"],
            "pcs": pcs}


def approval_code(plan: dict) -> str:
    text = json.dumps(plan, sort_keys=True, ensure_ascii=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("ascii")).hexdigest()[:12]


def moves(entry: dict) -> str:
    """The exact commits: "main 1a2b3c4 -> 5d6e7f8", with the branch it leaves when it switches."""
    ev = entry["evidence"]
    text = f"{entry['default']} {(ev['local_default_sha'] or '?')[:7]} -> {(ev['origin_sha'] or '?')[:7]}"
    return text if ev["head_branch"] == entry["default"] else f"{text}, leaving {ev['head_branch']}"


def render_plan(plan: dict, code: str) -> str:
    rows = [(pc, r) for pc in plan["pcs"] for r in pc["rows"]]
    if not rows:
        return "The plan has no rows: nothing can be applied."
    lines = ["| PC | Checkout | Action | Commits | Backup and receipt folder on that PC |", "|---|---|---|---|---|"]
    lines += ["| " + " | ".join(clean(c) for c in (
        pc["pc"], r["path"], ", ".join(a["action"] for a in r["entry"]["rows"]), moves(r["entry"]), r["backup"])) + " |"
        for pc, r in rows]
    return "\n".join([*lines, "", f"Approval code: {code}"])


def read_plan(path: str, code: str) -> dict:
    try:
        plan = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise UsageError(f"the plan can't be read: {exc}")
    if not isinstance(plan, dict) or plan.get("schema") != PLAN_SCHEMA or plan.get("schema_version") != 1:
        raise UsageError("this is not a plan from check --plan-out")
    if approval_code(plan) != code.strip().lower():
        raise UsageError("the approval code doesn't belong to this plan; nothing ran")
    return plan


def choose(plan: dict, only: list[str]) -> dict[str, set[str]]:
    """{pc: checkout paths to update}. Every --only must name exactly one row of the plan."""
    rows = [(pc["pc"], r["folder"], r["path"]) for pc in plan["pcs"] for r in pc["rows"]]
    if not rows:
        raise UsageError("the plan has no rows to apply")
    chosen: dict[str, set[str]] = {}
    for wanted in only:
        exact = [r for r in rows if wanted in (f"{r[0]}:{r[1]}", f"{r[0]}:{r[2]}")]
        found = exact or [r for r in rows if wanted.lower() in (f"{r[0]}:{r[1]}".lower(), f"{r[0]}:{r[2]}".lower())]
        if not found:
            raise UsageError(f"--only {wanted}: the plan has no such row; nothing ran")
        if len(found) > 1:
            raise UsageError(f"--only {wanted} fits several rows; nothing ran. Use the path: "
                             + ", ".join(f"{pc}:{path}" for pc, _, path in found))
        chosen.setdefault(found[0][0], set()).add(found[0][2])
    if not only:
        for pc, _, path in rows:
            chosen.setdefault(pc, set()).add(path)
    return chosen


def apply_pc(target: dict | None, pc: dict, items: list[dict], code: dict[str, str], plan: dict, budget: float,
             grace: float, kill) -> dict[str, dict]:
    """{path: what that PC reported}. A checkout without a report may have changed."""
    if target is None:
        return {r["path"]: {"result": "unknown", "reason": "this PC is no longer configured; it was not contacted"}
                for r in items}
    options = {"apply": items, "host": pc["host"], "session_warnings": pc["session_warnings"], "gh": False,
               "timeout": plan["timeout"], "budget": budget}
    said = "it sent no result"
    found: dict[str, dict] = {}
    try:
        results = ask(target, code, options, budget + grace, kill, APPLY_SCHEMA).get("results")
        for r in results if isinstance(results, list) else []:
            if isinstance(r, dict) and r.get("result") in ("ok", "refused", "failed", "unknown"):
                found[str(r.get("path"))] = r
    except NoAnswer as exc:
        said = str(exc)
    return {r["path"]: found.get(r["path"]) or {"result": "unknown", "reason": f"{said}; it may have changed"}
            for r in items}


def verdict(item: dict, got: dict, fresh: dict | None) -> tuple[str, str]:
    """(result, reason) for one selected row, from what its PC reported and from the fresh check."""
    reason = str(got.get("reason") or "")
    if got["result"] == "refused":
        return LEFT, f"left alone: {reason}"
    default, wanted = item["entry"]["default"], item["entry"]["evidence"]["origin_sha"]
    now = fresh.get("facts") or {} if fresh and fresh["state"] not in (SKIPPED, NOT_CHECKED) else {}
    sha, state = now.get("local_default_sha"), fresh["state"] if fresh else NOT_CHECKED
    why = fresh["reason"] if fresh else "the fresh check has no row for it"
    at = f"{default} is at {sha[:7]} now" if sha else f"not compared again: {why}"
    if got["result"] == "failed":
        return FAILED, f"{reason}; {at}"
    if got["result"] == "unknown":
        return UNCHECKED, f"{reason}; {at}" + (f" ({why})" if sha else "")
    if not sha:
        return UNCHECKED, f"its PC reported success ({reason}), but it was {at}"
    if state == CURRENT:
        return UPDATED, f"{reason}: level with origin/{default} at {sha[:7]}"
    if sha == wanted and now.get("head_branch") == default and not now.get("ahead") and now.get("behind"):
        return UPDATED, f"{reason}: at the approved {wanted[:7]}; origin has moved {now['behind']} commit(s) since"
    if sha == wanted:
        return FAILED, f"{reason}: at the approved {wanted[:7]}, but it needs a person now: {why}"
    return FAILED, f"its PC reported success, but {at} and the approved commit is {wanted[:7]}: {why}"


def run_apply(plan: dict, chosen: dict[str, set[str]], found: list[dict], code: dict[str, str], depth: int,
              budget: float, grace: float, check_timeout: float, kill) -> list[dict]:
    """Apply on every PC, check the same checkouts again, and return one report per PC."""
    by_name = {t["pc"].lower(): t for t in found}

    def one(pc: dict) -> dict:
        items = [r for r in pc["rows"] if r["path"] in chosen.get(pc["pc"], ())]
        target = by_name.get(pc["pc"].lower())
        got = apply_pc(target, pc, items, code, plan, budget, grace, kill) if items else {}
        fresh = {"rows": []}
        touched = [path for path, r in got.items() if r["result"] != "refused"]
        if target and touched:  # an empty "only" would mean every checkout
            options = {"depth": depth, "timeout": plan["timeout"], "gh": False, "only": touched, "updated": True}
            fresh = check_pc(target, code, options, check_timeout, kill)
        whole = next((r for r in fresh["rows"] if r["folder"] == WHOLE_PC), None)
        by_path = {r["path"]: r for r in fresh["rows"]}
        rows = []
        for r in pc["rows"]:
            result, reason = verdict(r, got[r["path"]], by_path.get(r["path"]) or whole) if r["path"] in got \
                else (LEFT, "not selected")
            rows.append({"folder": r["folder"], "path": r["path"], "result": result, "reason": clean(reason, 600),
                         "receipt": clean(got.get(r["path"], {}).get("receipt") or "")})
        for r in pc["others"]:
            if r["state"] != PERSON:
                rows.append({"folder": r["folder"], "path": None, "receipt": "",
                             "result": UNCHECKED if r["state"] == NOT_CHECKED else LEFT,
                             "reason": clean(f"at the check: {r['reason']}")})
        return {"pc": pc["pc"], "rows": rows, "needs_a_person": sum(r["state"] == PERSON for r in pc["others"])}
    with ThreadPoolExecutor(max(1, len(plan["pcs"]))) as pool:
        return list(pool.map(one, plan["pcs"]))


def render_results(reports: list[dict]) -> str:
    lines = ["| PC | Checkout | Result | Reason |", "|---|---|---|---|"]
    for report in reports:
        lines += [f"| {report['pc']} | {clean(r['path'] or r['folder'])} | {r['result']} | {r['reason']} |"
                  for r in report["rows"]]
    lines.append("")
    for report in reports:
        counts = [(s, sum(r["result"] == s for r in report["rows"])) for s in RESULTS]
        person = report["needs_a_person"]
        lines.append(f"{report['pc']}: " + (", ".join(f"{n} {s}" for s, n in counts if n) or "nothing to do")
                     + (f"; {person} more need a person, see the check" if person else ""))
        lines += [f"  undo commands for {r['folder']}: {r['receipt']}" for r in report["rows"] if r["receipt"]]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="update_checkouts.py", description=(__doc__ or "").splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("check", help="fetch, plan and print one table; updates nothing")
    p.add_argument("--plan-out", metavar="FILE", help="save the safe rows and print the approval code of this file")
    p.add_argument("--json", action="store_true")
    p.add_argument("--gh", action="store_true", help="ask gh whether an unmerged-looking branch was squash-merged")
    p.add_argument("--timeout", type=float, default=60, help="seconds per fetch (default 60)")
    p.add_argument("--pc-timeout", type=float, default=900, help="seconds per PC (default 900)")
    p = sub.add_parser("apply", help="update the rows of an approved plan, then check them again")
    p.add_argument("--plan", required=True, metavar="FILE", help="the file from check --plan-out")
    p.add_argument("--approve", required=True, metavar="CODE", help="the code that was printed with the plan")
    p.add_argument("--only", action="append", default=[], metavar="PC:CHECKOUT",
                   help="update only this row of the plan (repeatable)")
    p.add_argument("--json", action="store_true")
    p.add_argument("--pc-timeout", type=float, default=3600,
                   help="no checkout is started on a PC after this many seconds (default 3600)")
    args = ap.parse_args(argv)
    try:
        code = sources()
        ri, ff = load("repo_inventory", code["repo_inventory"]), load("fast_forward", code["fast_forward"])
        require_current(ff)
        try:
            inv_cfg = ri.load_config()
            depth = int(inv_cfg.get("depth", 2))
        except (ri.UsageError, TypeError, ValueError) as exc:
            raise UsageError(str(exc))
        found = targets(read_config(SSH_CONFIG), inv_cfg)
        if args.cmd == "apply":
            plan = read_plan(args.plan, args.approve)
            grace = ff.WRITE_TIMEOUT + 900  # for the checkout that was started last
            results = run_apply(plan, choose(plan, args.only), found, code, depth, args.pc_timeout, grace, 900,
                                ff._kill_tree)
            print(json.dumps({"schema": APPLY_SCHEMA, "pcs": results}, indent=1) if args.json
                  else render_results(results))
            return 0 if all(r["result"] == UPDATED or r["reason"] == "not selected"
                            for report in results for r in report["rows"] if r["path"]) else 1
        if args.plan_out and args.gh:
            raise UsageError("--plan-out can't be used with --gh: a plan never rests on a pull request lookup")
        options = {"depth": depth, "timeout": args.timeout, "gh": args.gh}
        reports = check_all(found, code, options, args.pc_timeout, ff._kill_tree)
        plan = make_plan(reports, options)
        if args.plan_out:
            try:
                Path(args.plan_out).write_text(json.dumps(plan, indent=1), encoding="utf-8")
            except OSError as exc:
                raise UsageError(f"the plan can't be saved: {exc}")
    except UsageError as exc:
        print(f"update_checkouts: {exc}", file=sys.stderr)
        return 2
    for report in reports:
        report.pop("session_warnings", None)
        for r in report["rows"]:
            r.pop("approve", None)
    if args.json:
        extra = {"approval_code": approval_code(plan)} if args.plan_out else {}
        print(json.dumps({"schema": SCHEMA, "pcs": reports, **extra}, indent=1))
    else:
        print(render(reports) + ("\n\n" + render_plan(plan, approval_code(plan)) if args.plan_out else ""))
    return 0 if all(r["state"] == CURRENT for report in reports for r in report["rows"]) else 1


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
