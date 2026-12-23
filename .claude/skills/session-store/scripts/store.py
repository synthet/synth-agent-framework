#!/usr/bin/env python3
"""Keep session exports, wrap-ups and session ids of every PC in the private part of a synced share.

  where                          the store and this PC's host id
  exports [--since DAY]          copy exported chats from the project folders to <project>/
  wrapup DIR                     copy a session-wrapup folder (summary, work logs) to wrapups/<date-time>-<host>/
  ids                            add this PC's recorded session ids to session-ids/<host>.jsonl
  find TEXT [--in-exports]       sessions, wrap-ups and exports of every PC that match; prints names, not contents

exports, wrapup and ids are a dry run until --apply. They copy: originals stay, and nothing in the store is overwritten,
except that a PC extends its own id file. Each copy is checked by SHA-256. A file in which a known key format is found is
held back, and so is one that can't be read as text (--allow FILE after the user has looked at it).

The store is <share>/private/session-logs. The share is --root, CROSS_PC_SHARE, or "root" in ~/.config/cross-pc-mail.json, the
same setting cross-pc-sync uses. The script never creates the store. Everything copied reaches every PC in the share.
Exit 0: done. Exit 1: something was held back or failed. Exit 2: wrong usage, or no store. Standard library only.
"""
from __future__ import annotations

import argparse
import base64
import datetime as dt
import glob
import hashlib
import json
import os
import re
import shutil
import socket
import string
import sys
from pathlib import Path
from typing import Iterator, Optional, Sequence

CONFIG = Path("~/.config/cross-pc-mail.json")
STORE = Path("private") / "session-logs"
WRAPUPS, IDS, ARCHIVES = "wrapups", "session-ids", "project-session-archives-"  # no project may use these
HOST = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
EXPORT = re.compile(
    r"^(?:(\d{4}-\d\d-\d\d)-\d{6}-.+\.(?:txt|md)|codex-session-.+\.md|pi-session-(\d{4}-\d\d-\d\d)T.+\.html)$", re.I)
SKIP = {"node_modules", ".git", ".venv", "venv", "target", "dist", "build", "site-packages", "__pycache__"}
SECRETS = {
    "github": r"gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{40,}",
    "sk-key": r"\bsk-[A-Za-z0-9_-]{24,}",
    "aws": r"\bAKIA[0-9A-Z]{16}\b",
    "google": r"\bAIza[0-9A-Za-z_-]{35}",
    "huggingface": r"\bhf_[A-Za-z0-9]{30,}",
    "slack": r"\bxox[abprs]-[0-9A-Za-z-]{20,}",
    "tailscale": r"\btskey-[A-Za-z0-9-]{16,}",
    "jwt": r"\beyJ[A-Za-z0-9_-]{15,}\.[A-Za-z0-9_-]{15,}\.",
    "private-key": r"-----BEGIN [A-Z ]*PRIVATE KEY-----",
    "named-value": r"(?i)(?:api[_-]?key|token|secret|password)[\"']?\s*[:=]\s*[\"']?(?=[\w/+-]*\d)(?=[\w/+-]*[A-Za-z])[\w/+-]{24,}",
}


class NoStore(Exception):
    """There is no private store to write to."""


def find_store(root: Optional[str]) -> Path:
    sources = [root, os.environ.get("CROSS_PC_SHARE")]
    try:
        sources.append(json.loads(CONFIG.expanduser().read_text(encoding="utf-8-sig")).get("root"))
    except (OSError, ValueError, AttributeError):
        pass
    share = next((Path(source).expanduser() for source in sources if source), None)
    if share is None:
        raise NoStore("no share is set: pass --root, or set CROSS_PC_SHARE")
    if not (share / STORE).is_dir():
        raise NoStore(f"{share / STORE} doesn't exist. Ask the user before you create it: it reaches every PC in the share")
    return share.resolve() / STORE


def find_host(name: Optional[str]) -> str:
    host = (name or os.environ.get("CROSS_PC_HOST") or os.environ.get("COMPUTERNAME") or socket.gethostname()).strip().lower()
    if not HOST.fullmatch(host):
        raise NoStore(f"{host!r} can't be a host id: pass --host")
    return host


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def scan(path: Path) -> tuple:
    """(text, findings). A file that isn't plain text counts as a finding: no rule can match in it."""
    data = path.read_bytes()
    encoding = "utf-16" if data[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig"
    try:
        text = data.decode(encoding)
        odd = "\0" in text
    except UnicodeDecodeError:
        text, odd = data.decode(encoding, "replace"), True
    if path.suffix.lower() == ".html":
        for blob in re.findall(r"[A-Za-z0-9+/]{2000,}={0,2}", text):
            try:
                blob = blob.rstrip("=")
                text += "\n" + base64.b64decode(blob + "=" * (-len(blob) % 4)).decode("utf-8", "replace")
            except ValueError:
                pass
    return text, {**findings(text), **({"unreadable-text": 1} if odd else {})}


def read_text(path: Path) -> str:
    return scan(path)[0]


def allowed_files(names: Sequence[str]) -> set:
    """The files the user has looked at. A path, because several files can share a name."""
    paths = {Path(name).resolve() for name in names}
    missing = [str(path) for path in paths if not path.is_file()]
    if missing:
        raise ValueError(f"--allow needs the path of a file: {', '.join(missing)}")
    return paths


def findings(text: str) -> dict:
    """Kinds of keys in a text, with how many of each. Never the keys."""
    return {kind: len(set(re.findall(rule, text))) for kind, rule in SECRETS.items() if re.search(rule, text)}


def copy(source: Path, target: Path) -> bool:
    """Copy into a new file and compare. An existing target is an error, never overwritten."""
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        with source.open("rb") as old, target.open("xb") as new:
            shutil.copyfileobj(old, new)
        shutil.copystat(source, target)
        return sha(target) == sha(source)
    except OSError as error:
        print(f"error: {error}", file=sys.stderr)
        return False


def free_name(target: Path, taken: Sequence[Path] = ()) -> Path:
    number, path = 1, target
    while path.exists() or path in taken:
        number += 1
        path = target.with_name(f"{target.stem}-{number}{target.suffix}")
    return path


# exports

def is_export(path: Path, text: str) -> bool:
    head = text[:3000]
    return bool("Claude Code v" in head or re.search(r"^# .*(?:chat|session|conversation)", head, re.I | re.M)
                or path.name.lower().startswith(("codex-session-", "pi-session-")))


def workspace(text: str) -> Optional[str]:
    """The folder the session ran in, from the export's own header."""
    head = text[:3000]
    found = re.search(r"^- Workspace: `([^`]+)`", head, re.M)
    if not found and "Claude Code v" in head:
        found = re.search(r"^[^\w\n]*?((?:[A-Za-z]:[\\/]|~[\\/]|/).*?)\s*$", head, re.M)
    if not found:
        found = re.search(r'"cwd":"((?:[^"\\]|\\.)+)"', text)
    return found.group(1).replace("\\\\", "\\").replace("\\", "/") if found else None


def project_of(folder: str, roots: Sequence[str], share: str) -> Optional[str]:
    """The project folder's name. A subfolder, or <repo>.worktrees/<x>, counts as the repository."""
    path = folder.replace("\\", "/").rstrip("/")
    if path.lower() == share.lower() or path.lower().startswith(share.lower() + "/"):
        return "synth-sync-share"
    for root in roots:
        if path.lower().startswith(root.lower() + "/"):
            name = re.sub(r"\.worktrees$", "", path[len(root) + 1:].split("/")[0])
            usable = name.strip(". ") and ":" not in name and not name.lower().startswith((WRAPUPS, IDS, ARCHIVES))
            return name if usable else None
    return None


def search(roots: Sequence[str], since: str, depth: int) -> Iterator[Path]:
    for root in roots:
        for folder, dirs, files in os.walk(root):
            level = len(Path(folder).relative_to(root).parts)
            dirs[:] = [name for name in dirs if name not in SKIP and level < depth]
            for name in files:
                found = EXPORT.match(name)
                if found:
                    path = Path(folder, name)
                    day = found.group(1) or found.group(2) or dt.date.fromtimestamp(path.stat().st_mtime).isoformat()
                    if day >= since:
                        yield path


def not_exported(since: str, texts: Sequence[str]) -> Iterator[tuple]:
    """Antigravity and Pi sessions whose id appears in no export. Claude Code exports carry no id."""
    start = dt.datetime.fromisoformat(since).timestamp()
    stores = (("antigravity", Path.home() / ".gemini", "antigravity*/brain/*/.system_generated/logs/transcript.jsonl", 2),
              ("pi", Path.home() / ".pi/agent/sessions", "*/*.jsonl", None))
    for tool, base, pattern, up in stores:
        for path in map(Path, sorted(glob.glob(str(base / pattern)))):
            if path.stat().st_mtime >= start:
                session = path.parents[up].name if up is not None else path.stem.split("_")[-1]
                if not any(session in text for text in texts):
                    yield tool, session


def exports(store: Path, host: str, roots: Sequence[str], since: str, depth: int, allow: set, apply: bool) -> int:
    share = store.parents[1].as_posix()
    known: dict = {}
    for path in store.rglob("*"):
        if path.is_file():
            known.setdefault(path.stat().st_size, []).append(path)
    start = dt.datetime.fromisoformat(since).timestamp()
    texts = [read_text(p) for same in known.values() for p in same if EXPORT.match(p.name) and p.stat().st_mtime >= start]
    rows, bad, planned = [], 0, {}  # planned: hash -> its new file in the store
    for path in sorted(set(search(roots, since, depth))):
        if store in path.resolve().parents:
            continue
        text, hits = scan(path)
        if not is_export(path, text):
            print(f"skipped (not an export)  {path.as_posix()}")
            continue
        texts.append(text)
        folder = workspace(text)
        project = project_of(folder, roots, share) if folder else None
        from_header = project is not None
        project = project or project_of(path.parent.as_posix(), roots, share)
        row = {"original": path.as_posix(), "sha256": sha(path), "size": path.stat().st_size, "project": project,
               "header_cwd": from_header, "new": None}
        same = [other for other in known.get(row["size"], []) if sha(other) == row["sha256"]]
        if row["sha256"] in planned:
            row.update(new=planned[row["sha256"]].as_posix(), disposition="same as another one")
        elif same:
            row.update(new=same[0].as_posix(), disposition="already in the store")
        elif hits and path.resolve() not in allow:
            row.update(disposition="held back: possible keys", findings=hits)
        elif not project:
            row.update(disposition="held back: project unknown")
        else:
            target = free_name(store / project / path.name, list(planned.values()))
            if store not in target.resolve().parents:
                raise ValueError(f"{target} would lie outside the store")
            good = not apply or copy(path, target)
            row.update(new=target.as_posix(), disposition="FAILED: check this copy" if not good else "copied" if apply else "to copy")
            if good:
                planned[row["sha256"]] = target
        bad += row["disposition"].startswith(("held", "FAILED"))
        rows.append(row)
        note = "" if from_header else "  (project from the folder, not the header)"
        print(f"{row['disposition']:<24} {str(project):<24} {path.name}{note}" + (f"  {hits}" if hits else ""))
    print(f"\n{len(rows)} exports since {since} under {', '.join(roots)}; {bad} need attention")
    for tool, session in not_exported(since, texts):
        print(f"no export found: {tool} session {session}")
    if apply and any(row["disposition"] in ("copied", "FAILED: check this copy") for row in rows):
        today = dt.date.today().isoformat()
        receipt = free_name(store / f"{ARCHIVES}{today}" / "_receipts" / f"batch-{today}-{host}.json")
        receipt.parent.mkdir(parents=True, exist_ok=True)
        with receipt.open("x", encoding="utf-8") as handle:
            json.dump({"host": host, "created": dt.datetime.now().isoformat(timespec="seconds"),
                       "mode": "copy; originals kept", "files": rows}, handle, indent=2, ensure_ascii=False)
        print(f"receipt: {receipt.as_posix()}")
    return 1 if bad else 0


# wrap-ups

def wrapup(store: Path, host: str, folder: Path, allow: set, apply: bool) -> int:
    """Copy the summary, the list of sessions and every work log, also a log that lies in another folder."""
    plan = json.loads((folder / "wrapup.json").read_text(encoding="utf-8"))
    started = dt.datetime.fromtimestamp(plan["started"])
    home = store / WRAPUPS / f"{started:%Y-%m-%d-%H%M}-{host}"
    sources = [folder / "summary.md", folder / "wrapup.json"] + [Path(item["log"]) for item in plan["sessions"]]
    bad, planned = 0, []
    for source in dict.fromkeys(sources):
        target = home / source.name
        hits = scan(source)[1] if source.is_file() else {}
        if not source.is_file():
            state = "missing"
        elif any(sha(old) == sha(source) for old in home.glob(f"{glob.escape(target.stem)}*{target.suffix}")):
            state = "already in the store"
        elif hits and source.resolve() not in allow:
            state = f"held back: possible keys {hits}"
        else:
            target = free_name(target, planned)
            planned.append(target)
            state = "to copy" if not apply else "copied" if copy(source, target) else "FAILED: check this copy"
        bad += state.startswith(("missing", "held", "FAILED"))
        print(f"{state:<24} {source.name}" + (f" -> {target.name}" if target.name != source.name else ""))
    print(f"store: {home.as_posix()}")
    return 1 if bad else 0


# session ids

def read_ids(path: Path) -> dict:
    """Session id -> its newest entry."""
    found: dict = {}
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return found
    for line in lines:
        try:
            entry = json.loads(line)
            found.pop(entry["session_id"], None)
            found[entry["session_id"]] = entry
        except (ValueError, LookupError, TypeError):
            continue
    return found


def ids(store: Path, host: str, apply: bool) -> int:
    base = os.environ.get("SESSION_ORCHESTRATOR_DIR")
    local = read_ids(Path(base or Path.home() / ".claude" / "session-orchestrator") / "sessions.jsonl")
    target = store / IDS / f"{host}.jsonl"
    shared = read_ids(target)
    fresh = [entry for key, entry in local.items() if shared.get(key) != entry]
    lines = "".join(json.dumps(entry) + "\n" for entry in fresh)
    if findings(lines):
        print("held back: a session name or folder looks like a key")
        return 1
    if apply and fresh:
        target.parent.mkdir(parents=True, exist_ok=True)
        torn = target.is_file() and target.read_bytes()[-1:] not in (b"", b"\n")
        with target.open("a", encoding="utf-8", newline="\n") as handle:
            handle.write("\n" * torn + lines)
    print(f"{len(fresh)} {'added' if apply else 'to add'}, {len(local) - len(fresh)} already there: {target.as_posix()}")
    return 0


def find(store: Path, text: str, in_exports: bool) -> int:
    """Names and places only: the contents are private, so the reader opens a file on purpose."""
    want = text.lower()
    for path in sorted((store / IDS).glob("*.jsonl")):
        for entry in read_ids(path).values():
            if any(want in str(entry.get(key, "")).lower() for key in ("name", "session_id", "cwd")):
                command = "codex resume" if entry.get("agent") == "codex" else "claude --resume"
                print(f"session | {path.stem} | {entry.get('name')} | {entry.get('cwd')} | on {path.stem}: {command} {entry['session_id']}")
    for path in sorted(store.rglob("*")):
        if not path.is_file() or path.parent.name in (IDS, "_receipts"):
            continue
        place = path.relative_to(store)
        read = place.parts[0] == WRAPUPS or (in_exports and EXPORT.match(path.name))
        if want in place.as_posix().lower() or (read and want in read_text(path).lower()):
            print(f"{'wrap-up' if place.parts[0] == WRAPUPS else 'export'} | {place.as_posix()}")
    return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--root", help="the share")
    parser.add_argument("--host", help="this PC's host id (default: CROSS_PC_HOST, then the computer name)")
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("where")
    chats, logs, record = (actions.add_parser(name) for name in ("exports", "wrapup", "ids"))
    for action in (chats, logs, record):
        action.add_argument("--apply", action="store_true", help="copy; without it nothing is written")
    for action in (chats, logs):
        action.add_argument("--allow", action="append", default=[], metavar="FILE", help="path of a file to copy although a key format was found, or it isn't plain text")
    chats.add_argument("--since", default=dt.date.today().isoformat(), help="first day, YYYY-MM-DD (default: today)")
    chats.add_argument("--projects-root", action="append", help="folder that holds the projects (default: every <drive>:/Projects)")
    chats.add_argument("--depth", type=int, default=4, help="folder levels searched below it (default 4)")
    logs.add_argument("dir", type=Path)
    finder = actions.add_parser("find")
    finder.add_argument("text")
    finder.add_argument("--in-exports", action="store_true", help="also search the text of the exported chats (slow)")
    args = parser.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):  # a pipe on Windows can't print every name otherwise
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    try:
        store, host = find_store(args.root), find_host(args.host)
        if args.action == "where":
            print(f"{store.as_posix()} | {host}")
            return 0
        if args.action == "find":
            return find(store, args.text, args.in_exports)
        if args.action == "ids":
            code = ids(store, host, args.apply)
        elif args.action == "wrapup":
            code = wrapup(store, host, args.dir, allowed_files(args.allow), args.apply)
        else:
            since = dt.date.fromisoformat(args.since).isoformat()
            roots = [Path(root).as_posix().rstrip("/") for root in args.projects_root or
                     [f"{drive}:/Projects" for drive in string.ascii_uppercase if os.path.isdir(f"{drive}:/Projects")]]
            if not roots or not all(map(os.path.isdir, roots)):
                raise NoStore("no such projects folder: pass --projects-root")
            code = exports(store, host, roots, since, args.depth, allowed_files(args.allow), args.apply)
    except (NoStore, OSError, ValueError, LookupError, TypeError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    if not args.apply:
        print("dry run: nothing written. Add --apply to copy.")
    return code


if __name__ == "__main__":
    sys.exit(main())
