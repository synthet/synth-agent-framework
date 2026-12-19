#!/usr/bin/env python3
"""Review each old agent session once and remember its open items (for /flow-review-sessions).

  review.py pending --out <scratch>/run        digests of sessions nobody reviewed yet
  review.py record results.json --run <dir>    store the reviewers' verdicts
  review.py open                               unfinished sessions and open items from the index
  review.py mark <item> done|dismissed|filed   what happened to an item (filed needs --ref)

A session is known by a hash of its conversation, so a new title, a new file time or a trailing /exit doesn't bring it
back, and a new message does. Transcripts are only read. Standard library only.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sqlite3
import sys
from collections import defaultdict
from contextlib import closing
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

# The reader ships in the same plugin: flow-resume here, resume inside the plugin.
SIBLINGS = [Path(__file__).resolve().parents[2] / name / "scripts" for name in ("flow-resume", "resume")]
sys.dont_write_bytecode = True  # don't leave caches in an installed plugin
sys.path[:0] = [str(folder) for folder in SIBLINGS if (folder / "harvest.py").is_file()][:1]
try:
    import harvest
except ImportError:
    sys.exit("review.py needs harvest.py from the flow-resume skill next to this one")

harvest.KEEP_COMMAND_ARGS = True  # "/go fix the footer" is a request, not just "/go"
HASH_FORMAT = "1"  # raise it when fingerprint() changes; every session is then reviewed once more
SOURCES = "claude,codex,cursor,cursor-transcripts,cursor-agent,antigravity,grok"
VERDICTS = ("completed", "unfinished", "superseded", "abandoned", "unclear")
STATUSES = ("open", "done", "dismissed", "filed")
# What a harness writes into the user's turns: background-task notices, output of "!" commands, hook text.
EVENT = re.compile(r"<(task-notification|bash-stdout|bash-stderr|hook_prompt|codex_internal_context)\b[^>]*>.*?</\1>", re.S)
# Commands the harness answers itself. An unknown one only costs a second review. The second group takes arguments.
COMMAND = re.compile(
    r"/(?:(?:agents|bashes|clear|context|copy|cost|doctor|exit|help|hooks|ide|keybindings|login|logout|memory|mobile|quit|"
    r"reload-plugins|reload-skills|rewind|settings|skills|stats|status|statusline|tasks|terminal-setup|upgrade|usage|vim)[ \t]*"
    r"|(?:add-dir|color|compact|config|effort|export|fast|mcp|model|output-style|permissions|plugin|remote-control|rename|"
    r"resume|sandbox|theme)(?:[ \t][^\n]*)?)(?:\n|$)")
SCHEMA = """
create table if not exists sessions (
    tool text not null, id text not null, hash text not null, project text, title text, path text, resume text,
    started text, updated text, verdict text not null, reason text not null, evidence text not null,
    reviewed text not null, primary key (tool, id));
create index if not exists sessions_hash on sessions (hash);
create table if not exists items (
    item integer primary key autoincrement, tool text not null, id text not null, text text not null,
    raised_by text not null, evidence text not null, status text not null default 'open', ref text,
    changed text not null, foreign key (tool, id) references sessions (tool, id));
"""


OLDEST = datetime.min.replace(tzinfo=timezone.utc)


class Refused(ValueError):
    """Input that must not reach the index."""


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def default_index() -> Path:
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local")
    else:
        base = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state")
    return base / "synthet-agent" / "session-review" / "index.sqlite"


def connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=30, isolation_level=None)  # transactions are explicit
    db.row_factory = sqlite3.Row
    db.executescript(SCHEMA)
    return db


def spoken(s: harvest.Session) -> harvest.Session:
    """The session without harness events and harness commands, which look like user turns in a transcript."""
    turns = []
    for t in s.turns:
        if t.role == "user":
            text = EVENT.sub("", t.text).strip()
            text = COMMAND.sub("", text, count=1).strip() if COMMAND.match(text) else text
            if not text:
                continue
            t = replace(t, text=text)
        turns.append(t)
    return replace(s, turns=turns)


def joined(s: harvest.Session, other: harvest.Session) -> harvest.Session:
    """One session from two of its files: turns of the older file, then those only the newer one has."""
    old, new = sorted((s, other), key=lambda x: x.updated or OLDEST)
    seen = {(t.role, t.text, t.ts) for t in old.turns}
    turns = old.turns + [t for t in new.turns if (t.role, t.text, t.ts) not in seen]
    if all(t.ts for t in turns):
        turns.sort(key=lambda t: t.ts)
    return replace(new, turns=turns, todos=new.todos or old.todos, plan_docs=new.plan_docs or old.plan_docs,
                   files=list(dict.fromkeys(old.files + new.files)), scripted=old.scripted and new.scripted,
                   started=min(filter(None, (old.started, new.started)), default=None))


def redacted(s: harvest.Session) -> harvest.Session:
    """Secrets go before any text is cut or reshaped, because a changed token is no longer recognised."""
    clean = harvest.redact
    return replace(s, title=clean(s.title or ""), turns=[replace(t, text=clean(t.text)) for t in s.turns],
                   todos=[(clean(text), status) for text, status in s.todos],
                   plan_docs=[(name, clean(text)) for name, text in s.plan_docs])


def fingerprint(s: harvest.Session) -> str:
    """Hash of what was said and planned. Title, path and times can change without any new work."""
    turns = [[t.role, t.text] for t in s.turns]
    content = [HASH_FORMAT, s.tool, turns, [list(t) for t in s.todos], [list(d) for d in s.plan_docs], s.interrupted]
    return hashlib.sha256(json.dumps(content, ensure_ascii=False).encode("utf-8", "surrogatepass")).hexdigest()


def sealed(sessions: list[harvest.Session], since: datetime, sources: set[str]) -> list[dict]:
    """Conversations that exist on disk but that the reader can't open. Their project is usually unknown."""
    known = {s.sid for s in sessions if s.turns}
    found = []
    for home in harvest.homes():
        stores = [("antigravity", p, p.stem) for p in home.glob(".gemini/antigravity*/conversations/*") if p.suffix in (".pb", ".db")]
        stores += [("cursor-agent", p, p.parent.name) for p in home.glob(".cursor/chats/*/*/store.db")]
        found += [{"tool": tool, "id": sid} for tool, path, sid in stores if tool in sources and sid not in known and harvest.mtime(path) >= since]
    listed = {row["id"] for row in found}
    return found + [{"tool": s.tool, "id": s.sid} for s in sessions if not s.turns and s.sid not in listed]


def digest(s: harvest.Session, code: str, later: list[harvest.Session], earlier: list[sqlite3.Row]) -> dict:
    s = redacted(s)
    record = harvest.session_record(s, harvest.extract(s), 8)
    for key in ("last_user", "last_assistant_tail"):  # requests and ending hold both in full
        del record[key]
    if s.turns[-1].role == "assistant":  # the ending has it in full
        record["recent_turns"].pop()
    requests, said = [], ""
    for t in s.turns:
        if t.role == "assistant":
            said = t.text
        else:  # "go" or "A" means nothing without what the agent said before it
            requests.append({"ts": t.ts.isoformat() if t.ts else None, "after": harvest.tail(said, 250),
                             "text": harvest.one_line(t.text, 400)})
    shown = requests if len(requests) <= 40 else requests[:10] + requests[-30:]
    record |= {
        "hash": code,
        "requests": shown,
        "requests_left_out": len(requests) - len(shown),
        "ending": harvest.tail(next((t.text for t in reversed(s.turns) if t.role == "assistant"), ""), 4000),
        "later_sessions": [{"id": x.sid, "tool": x.tool, "title": x.title, "updated": str(x.updated)} for x in later[:8]],
        "earlier_items": [{"id": r["item"], "text": r["text"], "status": r["status"], "ref": r["ref"]} for r in earlier],
    }
    return record


def pending(args: argparse.Namespace, db: sqlite3.Connection) -> dict:
    out = args.out.expanduser().resolve()
    if any(out == d.resolve() or out.is_relative_to(d.resolve()) for d in harvest.protected_dirs()):
        raise Refused("--out must be outside the agents' own folders")
    if out.exists() and any(out.iterdir()):
        raise Refused(f"--out must be a new or empty folder: {out}")
    current = datetime.now(timezone.utc)
    since = current - timedelta(days=args.days)
    sources = {x.strip() for x in args.sources.split(",")}
    if unknown := sources - set(SOURCES.split(",")):
        raise Refused(f"unknown source {', '.join(sorted(unknown))}; known: {SOURCES}")
    sessions, counts, errors = harvest.load_sessions(since, sources)
    unreadable = sealed(sessions, since, sources)
    sessions = [s for s in sessions if harvest.under(s.project, args.project)]
    skipped = {"reviewed": 0, "copies": 0, "active": 0, "scripted": 0, "empty": 0, "unreadable": len(unreadable), "over_limit": 0}

    # One session can be stored in several files.
    best: dict[tuple[str, str], harvest.Session] = {}
    for s in (spoken(x) for x in sessions if x.turns):
        key = (s.tool, s.sid)
        best[key] = joined(best[key], s) if key in best else s
    ordered = sorted(best.values(), key=lambda s: s.updated or OLDEST)

    stored = db.execute("select tool, id, hash, project from sessions").fetchall()
    known = {(r["tool"], r["id"]): r["hash"] for r in stored}
    owner = {(r["hash"], r["project"]): r["id"] for r in stored}  # the same words in another project are other work
    chosen, copies = [], []
    for s in ordered:
        code = fingerprint(s)
        same = (code, harvest.redact(s.project) if s.project else None)
        if s.scripted:
            skipped["scripted"] += 1
        elif not s.turns:
            skipped["empty"] += 1  # only commands or harness events
        elif known.get((s.tool, s.sid)) == code:
            skipped["reviewed"] += 1
        elif same in owner:
            skipped["copies"] += 1
            copies.append({"tool": s.tool, "id": s.sid, "same_as": owner[same]})
        elif s.updated and s.updated > current - timedelta(hours=args.idle_hours):
            skipped["active"] += 1
        elif len(chosen) >= args.limit:
            skipped["over_limit"] += 1
        else:
            owner[same] = s.sid
            chosen.append((s, code))

    chosen.sort(key=lambda pair: harvest.project_key(pair[0].project))  # a reviewer sees one project's sessions together
    out.mkdir(parents=True, exist_ok=True)
    batches, manifest = [], []
    for start in range(0, len(chosen), args.batch):
        rows, git = [], {}
        for s, code in chosen[start:start + args.batch]:
            later = [x for x in ordered if s.project and x.project == s.project and (x.updated or OLDEST) > (s.updated or OLDEST)]
            earlier = db.execute("select * from items where tool = ? and id = ? order by item", (s.tool, s.sid)).fetchall()
            row = digest(s, code, later, earlier)
            row["project"] = s.project
            rows.append(row)
            manifest.append({key: row[key] for key in ("tool", "id", "hash", "project", "title", "path", "started", "updated")}
                            | {"resume": row["resume_cmd"], "replaces": known.get((s.tool, s.sid))})
            if s.project and s.project not in git:
                git[s.project] = harvest.git_context(s.project, since)
        path = out / f"batch-{start // args.batch + 1:02d}.json"
        write(path, {"git": git, "sessions": rows})
        batches.append(str(path))
    write(out / "run.json", {"sessions": manifest})
    return {"pending": len(chosen), "batches": batches, "run": str(out), "skipped": skipped, "copies": copies,
            "unreadable": unreadable, "read": counts, "errors": errors}


def write(path: Path, value: dict) -> None:
    path.write_text(json.dumps(harvest.redact_report(value), indent=1, ensure_ascii=False, default=str),
                    encoding="utf-8", errors="replace")


def load(path: Path) -> list[dict]:
    try:
        rows = json.loads(path.read_text(encoding="utf-8-sig"))["sessions"]
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise Refused(f"{path}: expected a JSON object with a 'sessions' list ({type(exc).__name__})") from None
    if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
        raise Refused(f"{path}: 'sessions' must be a list of objects")
    return rows


def filled(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def check(row: dict, run: dict[tuple, dict], before: dict[int, str]) -> None:
    """Refuse a verdict that doesn't hold together. BEFORE maps the session's earlier item ids to their status."""
    name = f"session {row.get('id')}"
    known = run.get((str(row.get("tool")), str(row.get("id"))))
    if known is None:
        raise Refused(f"{name}: not in this run")
    if row.get("hash") != known["hash"]:
        raise Refused(f"{name}: the hash differs from the digest")
    if row.get("verdict") not in VERDICTS:
        raise Refused(f"{name}: verdict must be one of {', '.join(VERDICTS)}")
    if not filled(row.get("reason")):
        raise Refused(f"{name}: a reason is required")
    evidence, items, earlier = row.get("evidence", []), row.get("items", []), row.get("earlier", [])
    if not isinstance(evidence, list) or not all(filled(e) for e in evidence):
        raise Refused(f"{name}: evidence must be a list of texts")
    if not evidence and row["verdict"] != "unclear":
        raise Refused(f"{name}: {row['verdict']} needs evidence")
    if not isinstance(items, list) or not all(
            isinstance(i, dict) and filled(i.get("text")) and filled(i.get("evidence")) and i.get("by") in ("user", "agent")
            for i in items):
        raise Refused(f"{name}: items need text, evidence, and by = user or agent")
    if not isinstance(earlier, list) or not all(
            isinstance(e, dict) and type(e.get("id")) is int and before.get(e["id"]) == "open"
            and e.get("status") in ("open", "done", "dismissed") and (e["status"] == "open" or filled(e.get("evidence")))
            for e in earlier):
        raise Refused(f"{name}: earlier must name this session's open items, with a status, and evidence when closed")
    answered = [e["id"] for e in earlier]
    if sorted(answered) != sorted(i for i, status in before.items() if status == "open"):
        raise Refused(f"{name}: every earlier open item needs one answer")
    left = bool(items) or any(e["status"] == "open" for e in earlier)
    if row["verdict"] in ("unfinished", "unclear") and not left:
        raise Refused(f"{name}: {row['verdict']} needs an open item")  # without one it could never be closed
    if left and row["verdict"] not in ("unfinished", "unclear"):
        raise Refused(f"{name}: a session with open items is unfinished or unclear, not {row['verdict']}")


def record(args: argparse.Namespace, db: sqlite3.Connection) -> dict:
    run = {(r["tool"], r["id"]): r for r in load(args.run / "run.json")}
    rows = harvest.redact_report(load(args.results))
    keys = [(str(r.get("tool")), str(r.get("id"))) for r in rows]
    if len(set(keys)) != len(keys):
        raise Refused("a session is listed twice")
    stored = already = 0
    db.execute("begin immediate")  # the checks and the writes see the same index
    try:
        for row, key in zip(rows, keys):
            old = db.execute("select hash from sessions where tool = ? and id = ?", key).fetchone()
            if old and old["hash"] == row.get("hash"):
                already += 1  # another run was faster; keep what the user decided since
                continue
            before = {r["item"]: r["status"] for r in db.execute("select item, status from items where tool = ? and id = ?", key)}
            check(row, run, before)
            known = run[key]
            if (old["hash"] if old else None) != known["replaces"]:
                raise Refused(f"session {key[1]}: reviewed since this run; take it out and run pending again")
            db.execute(
                "insert into sessions values (?,?,?,?,?,?,?,?,?,?,?,?,?) on conflict (tool, id) do update set "
                + ", ".join(f"{c} = excluded.{c}" for c in ("hash", "project", "title", "path", "resume", "started", "updated",
                                                            "verdict", "reason", "evidence", "reviewed")),
                (*key, known["hash"], known["project"], known["title"], known["path"], known["resume"], known["started"],
                 known["updated"], row["verdict"], row["reason"], json.dumps(row.get("evidence", []), ensure_ascii=False), now()))
            for e in row.get("earlier", []):
                if e["status"] != "open":
                    db.execute("update items set status = ?, ref = ?, changed = ? where item = ?",
                               (e["status"], e["evidence"], now(), e["id"]))
            db.executemany("insert into items (tool, id, text, raised_by, evidence, changed) values (?,?,?,?,?,?)",
                           [(*key, i["text"], i["by"], i["evidence"], now()) for i in row.get("items", [])])
            stored += 1
        db.execute("commit")
    except BaseException:
        db.execute("rollback")
        raise
    return {"recorded": stored, "already_recorded": already,
            "not_answered": [k[1] for k in run if k not in set(keys)]}


def listing(db: sqlite3.Connection) -> dict:
    """Sessions with an open item. A transcript that is gone has no resume command."""
    items = defaultdict(list)
    for r in db.execute("select * from items where status = 'open' order by item"):
        items[r["tool"], r["id"]].append({"id": r["item"], "text": r["text"], "by": r["raised_by"], "evidence": r["evidence"]})
    sessions = []
    for r in db.execute("select * from sessions order by project, updated"):
        mine = items.get((r["tool"], r["id"]), [])
        if mine:
            there = os.path.exists(r["path"].split("#", 1)[0])
            sessions.append({key: r[key] for key in ("tool", "id", "project", "title", "updated", "verdict", "reason", "reviewed")}
                            | {"resume": r["resume"] if there else None, "items": mine})
    counts = {r[0]: r[1] for r in db.execute("select verdict, count(*) from sessions group by verdict")}
    return {"reviewed": counts, "sessions": sessions}


def mark(args: argparse.Namespace, db: sqlite3.Connection) -> dict:
    if args.status == "filed" and not filled(args.ref):
        raise Refused("filed needs --ref with the ticket or issue")
    ref = harvest.redact(args.ref) if args.ref else None
    if not db.execute("update items set status = ?, ref = ?, changed = ? where item = ?",
                      (args.status, ref, now(), args.item)).rowcount:
        raise Refused(f"no item {args.item}")
    return {"item": args.item, "status": args.status, "ref": ref}


def positive(value: str) -> int:
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("must be 1 or more")
    return number


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--index", type=Path, default=default_index(), help="index file (default: this user's local state folder)")
    sub = ap.add_subparsers(dest="command", required=True)
    p = sub.add_parser("pending", help="write digests of the sessions nobody reviewed yet")
    p.add_argument("--out", type=Path, required=True, help="new or empty scratch folder for the digests")
    p.add_argument("--days", type=float, default=30, help="look-back window (default 30)")
    p.add_argument("--project", action="append", default=[], help="only sessions in or under this folder (repeatable)")
    p.add_argument("--sources", default=SOURCES, help="comma list of agents to read")
    p.add_argument("--idle-hours", type=float, default=24, help="leave out sessions changed within this time (default 24)")
    p.add_argument("--limit", type=positive, default=20, help="sessions per run, oldest first (default 20)")
    p.add_argument("--batch", type=positive, default=5, help="sessions per digest file (default 5)")
    p = sub.add_parser("record", help="store the reviewers' verdicts; one bad row refuses the whole file")
    p.add_argument("results", type=Path)
    p.add_argument("--run", type=Path, required=True, help="the --out folder of the pending run")
    p = sub.add_parser("open", help="list unfinished sessions and open items")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("mark", help="say what happened to an item")
    p.add_argument("item", type=int)
    p.add_argument("status", choices=STATUSES)
    p.add_argument("--ref", help="ticket, issue, commit or pull request")
    args = ap.parse_args()
    try:
        with closing(connect(args.index.expanduser())) as db:
            if args.command == "open":
                result = listing(db)
                if not args.json:
                    print("Reviewed: " + (", ".join(f"{n} {v}" for v, n in result["reviewed"].items()) or "nothing yet"))
                    for s in result["sessions"]:
                        print(f"\n[{s['tool']}] {s['title']} ({s['project']}, {str(s['updated'])[:10]}): {s['verdict']}\n  {s['reason']}")
                        for i in s["items"]:
                            print(f"  #{i['id']} {i['text']} ({i['by']}; {i['evidence']})")
                        print("  resume: " + (s["resume"] or "not possible, the transcript is gone"))
                    return 0
            else:
                result = {"pending": pending, "record": record, "mark": mark}[args.command](args, db)
    except (Refused, OSError, OverflowError, UnicodeError, sqlite3.Error) as exc:
        print(f"review.py: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, indent=1, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
