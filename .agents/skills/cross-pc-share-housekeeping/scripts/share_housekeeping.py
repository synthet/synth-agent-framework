#!/usr/bin/env python3
"""Keep a synced share in order: check it, move files safely, archive old messages, report once a week.

  check                         what breaks the share's own rules; changes nothing
  tidy PLAN [--out DIR]         move the files of a reviewed list, inside the share or out of it to DIR
  undo LIST                     put back what a tidy run moved
  weekly                        check, archive this PC's own threads if the settings allow it, write one report per PC
  snapshot [--file FILE]        a list of all files with size and SHA-256
  compare FILE FILE...          do these snapshots hold the same files?
  schedule show|install|remove  the weekly task of this PC (Windows)

tidy, undo, weekly and schedule are a dry run until --apply. Nothing here deletes a file: a move to another drive removes
the original only after the copy has the same SHA-256.
PLAN is JSON: [["old path", "new path"], ["old path", null], ...]. Paths are relative to the share. null moves the
file or folder to DIR, a folder outside the share, under the same path.

The rules come from the share itself: private/docs/share-layout.json (--settings). See references/settings.md.
The share and this PC's host id are found the way cross-pc-sync finds them; its script is needed beside this one, in the
sync skill, or as --sync-script. Exit 0: fine. Exit 1: findings, or something was refused. Exit 2: wrong usage or settings.
Standard library only.
"""
from __future__ import annotations

import argparse
import datetime as dt
import fnmatch
import hashlib
import importlib.util
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import time
from pathlib import Path, PurePosixPath
from typing import Iterator, Optional, Sequence

VERSION = "1"
HERE = Path(__file__).resolve().parent
SETTINGS = "private/docs/share-layout.json"
LISTS = "private/archive/manifests"
FILES = ("any", "dated", "none", "listed")  # what may lie directly in a folder of the map
INTERNAL = {".synth", ".sync", ".stfolder", ".stversions"}  # the sync program's own folders
LOCAL_ONLY = {"desktop.ini", "Thumbs.db", ".DS_Store"}  # not synced, so never compared
DATED = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*-\d{4}-\d\d-\d\d(?:-\d+)?(?:\.[a-z0-9]+)?")
CONFLICT = re.compile(r"\.sync-conflict-\d{8}-\d{6}|\(conflicted copy|_conflict-\d", re.I)
SETTLE = 600  # a file changed in the last 10 minutes may still be in use
MAX_FILES = 500  # per tidy run: a sync program can hold a mass deletion back
TASK = "share-housekeeping"


class Stop(Exception):
    """Wrong usage or settings."""


# the share, this PC, the settings

def load_sync(path: Optional[str]):
    places = [Path(path)] if path else [HERE / "cross_pc_sync.py"] + [
        HERE.parents[1] / name / "scripts" / "cross_pc_sync.py" for name in ("sync", "cross-pc-sync")]
    script = next((place for place in places if place.is_file()), None)
    if script is None:
        raise Stop("cross_pc_sync.py not found: install the sync skill, or pass --sync-script")
    spec = importlib.util.spec_from_file_location("cross_pc_sync_for_housekeeping", script)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module, script


def load_settings(root: Path, name: str, hosts: Sequence[str]) -> dict:
    """The settings, checked in full, so that a wrong value stops a run before it moves anything."""
    path = inside(root, name)
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        raise Stop(f"{name} is not in the share. Ask the user before you add it: it reaches every PC") from None
    except (OSError, ValueError) as error:
        raise Stop(f"{name} can't be read: {error}") from None
    if not isinstance(data, dict) or data.get("version") != 1:
        raise Stop(f"{name} needs \"version\": 1")

    def need(ok: bool, key: str, what: str) -> None:
        if not ok:
            raise Stop(f"{name}: {key} must be {what}")

    text = lambda value: isinstance(value, str) and bool(value.strip())  # noqa: E731
    plain = lambda value: text(value) and "\\" not in value and str(PurePosixPath(value)) == value and value != "." \
        and not value.startswith("/") and ".." not in value.split("/")  # noqa: E731
    number = lambda value: isinstance(value, (int, float)) and not isinstance(value, bool)  # noqa: E731
    for key in ("root", "hidden", "fixed"):
        value = data.setdefault(key, [])
        need(isinstance(value, list) and all(map(plain, value)), key, "a list of paths in the share, with / and no / at the end")
    value = data.setdefault("large_ok", [])
    need(isinstance(value, list) and all(map(text, value)), "large_ok", "a list of patterns")
    folders = data.setdefault("folders", {})
    need(isinstance(folders, dict) and all(map(plain, folders)), "folders", "a table of paths in the share")
    for folder, rule in folders.items():
        need(isinstance(rule, dict) and rule.get("files", "any") in FILES and isinstance(rule.get("allow", []), list)
             and all(map(text, rule.get("allow", []))), f"folders, {folder}", f"a table with files ({', '.join(FILES)}) and allow (a list)")
    days = data.setdefault("review_after_days", {})
    need(isinstance(days, dict) and all(number(n) and n >= 1 for n in days.values()), "review_after_days", "a table of days, 1 or more")
    archiving = data.setdefault("archive", {})
    need(isinstance(archiving, dict) and isinstance(archiving.get("auto", False), bool)
         and number(archiving.get("older_than_days", 14)) and archiving.get("older_than_days", 14) >= 1,
         "archive", "a table with auto (true or false) and older_than_days (1 or more)")
    size = data.setdefault("max_file_mb", 25)
    need(number(size) and size > 0, "max_file_mb", "a number above 0")
    keeper = data.setdefault("keeper", None)
    need(keeper is None or (isinstance(keeper, str) and keeper in hosts), "keeper", f"one of {', '.join(sorted(hosts))}")
    need(plain(data.setdefault("report_dir", "private/reports/share-housekeeping")), "report_dir", "a path in the share")
    inside(root, data["report_dir"])
    return data


def is_link(path: Path) -> bool:
    """A symlink or a Windows junction. Path.is_symlink doesn't see a junction."""
    try:
        info = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISLNK(info.st_mode) or getattr(info, "st_reparse_tag", 0) == getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", -1)


def inside(root: Path, name: str) -> Path:
    """The one real spelling of a path in the share, so that every rule is checked against the path that is used.

    Refused: absolute paths, .., the sync program's folders, names that Windows reads as another name, and links."""
    pure = PurePosixPath(name.replace("\\", "/"))
    if not pure.parts or pure.is_absolute() or ":" in name or ".." in pure.parts or pure.parts[0].lower() in INTERNAL \
            or any(part != part.rstrip(". ") for part in pure.parts):
        raise Stop(f"not a path inside the share: {name!r}")
    base = root.resolve()
    real = base.joinpath(*pure.parts).resolve()
    if base not in real.parents or real.relative_to(base).as_posix().lower() != pure.as_posix().lower():
        raise Stop(f"goes through a link, or isn't the full name: {name!r}")
    return root / real.relative_to(base)


def under(name: str, folders: Sequence[str]) -> bool:
    return any(name.lower() == f.lower() or name.lower().startswith(f.lower().rstrip("/") + "/") for f in folders)


def tree(top: Path) -> Iterator[tuple]:
    """os.walk that never enters a link. (os.walk itself enters junctions before Python 3.12.)"""
    for folder, dirs, files in os.walk(top):
        dirs[:] = sorted(d for d in dirs if not is_link(Path(folder, d)))
        yield Path(folder), dirs, sorted(files)


def walk(root: Path) -> Iterator[tuple]:
    """(relative path, stat) of every file that syncs. Links are left out."""
    for folder, dirs, files in tree(root):
        if folder == root:
            dirs[:] = [d for d in dirs if d.lower() not in INTERNAL]
        for name in files:
            path = folder / name
            if name not in LOCAL_ONLY and not is_link(path):
                try:
                    yield path.relative_to(root).as_posix(), path.lstat()
                except OSError:
                    continue  # gone since the listing


def sha(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


# check

def check(ctx: dict, settings: dict, now: Optional[float] = None) -> tuple:
    """(findings, totals). A finding is {"kind", "path", "note"}. The keeper PC checks the shared part, each PC its own lanes."""
    root, me, now = ctx["root"], ctx["host"], now or time.time()
    keeper = settings["keeper"] in (None, me)
    hidden, found = settings["hidden"], []
    add = lambda kind, path, note="": found.append({"kind": kind, "path": path, "note": note})  # noqa: E731
    lanes = {folder.name for folder in ctx["outgoing"].values()}
    mine = lambda name: name.split("/")[0] in lanes or (keeper and not ctx["pair"].match(name.split("/")[0]))  # noqa: E731
    totals = {"files": 0, "bytes": 0, "lanes": {}}
    newest: dict = {}
    for name, info in walk(root):
        totals["files"] += 1
        totals["bytes"] += info.st_size
        if not mine(name) or under(name, hidden):
            continue
        for pattern, days in settings["review_after_days"].items():
            depth = pattern.count("/") + 1
            head = "/".join(name.split("/")[:depth])
            if fnmatch.fnmatchcase(head, pattern):
                newest[head] = (max(info.st_mtime, newest.get(head, (0, 0))[0]), days)
        if info.st_size > settings["max_file_mb"] * 1e6 and not any(fnmatch.fnmatchcase(name, p) for p in settings["large_ok"]):
            add("large", name, f"{info.st_size / 1e6:.0f} MB")
        if CONFLICT.search(name.rsplit("/", 1)[-1]):
            add("conflict", name, "two PCs changed this file: compare both, keep one")
    for head, (when, days) in sorted(newest.items()):
        age = (now - when) / 86400
        if age > days:
            add("review", head, f"unchanged for {age:.0f} days (limit {days:g}): still needed?")
    for folder in ctx["outgoing"].values():
        entries = [p for p in folder.iterdir() if p.name not in LOCAL_ONLY]
        totals["lanes"][folder.name] = len(entries)
        for entry in sorted(entries):
            if entry.name.endswith(".md") if entry.is_file() else (entry / "README.md").is_file():
                continue
            add("stray", f"{folder.name}/{entry.name}", "not a note, and not a folder with a README.md: archive skips it")
    if keeper:
        check_layout(root, settings, ctx["pair"], add)
    return sorted(found, key=lambda f: (f["kind"], f["path"])), totals


def check_layout(root: Path, settings: dict, pair: re.Pattern, add) -> None:
    folders, hidden = settings["folders"], settings["hidden"]
    for entry in sorted(root.iterdir()):
        if entry.name not in INTERNAL | LOCAL_ONLY and not pair.match(entry.name) and entry.name not in settings["root"]:
            add("misplaced", entry.name, "not allowed at the top of the share")
    for name in settings["fixed"]:
        if not (root / name).exists():
            add("missing", name, "a skill or program expects this path")
    for parent in sorted({f.rsplit("/", 1)[0] for f in folders if "/" in f} - set(folders)):
        for entry in sorted((root / parent).iterdir()) if (root / parent).is_dir() else []:
            name = f"{parent}/{entry.name}"
            if entry.name not in LOCAL_ONLY and name not in folders and not under(name, hidden):
                add("misplaced", name, "not in the folder map")
    for name, rule in sorted(folders.items()):
        if under(name, hidden) or not (root / name).is_dir():
            continue  # a folder in the map may be missing: it can be created later
        for entry in sorted((root / name).iterdir()):
            path = f"{name}/{entry.name}"
            if entry.name in LOCAL_ONLY or path in folders or any(fnmatch.fnmatchcase(entry.name, p) for p in rule.get("allow", [])):
                continue
            if entry.is_file() and rule.get("files") == "none":
                add("misplaced", path, "loose file: this folder holds only folders")
            elif entry.is_file() and rule.get("files") == "dated" and not DATED.fullmatch(entry.name):
                add("name", path, "should be <topic>-YYYY-MM-DD.<type>, lowercase with hyphens")
            elif rule.get("files") == "listed":
                add("misplaced", path, "not on this folder's list")
    for folder, dirs, files in tree(root):
        if folder == root:
            dirs[:] = [d for d in dirs if d.lower() not in INTERNAL and not pair.match(d)]
        name = folder.relative_to(root).as_posix()
        if under(name, hidden):
            dirs[:] = []
        elif not dirs and not files and not any(folder.iterdir()):
            add("empty", name)


# tidy and undo

def expand(ctx: dict, settings: dict, plan: list, out: Optional[Path]) -> tuple:
    """(rows, refused, folders). A folder in the plan stands for all files in it."""
    root, rows, refused, folders, targets, now = ctx["root"], [], [], [], set(), time.time()
    lanes = {folder.name.lower() for folder in ctx["outgoing"].values()}
    hidden, fixed = settings["hidden"], settings["fixed"]
    for item in plan:
        if not (isinstance(item, list) and len(item) == 2 and isinstance(item[0], str) and isinstance(item[1], (str, type(None)))):
            raise Stop(f"a plan entry must be [\"old path\", \"new path\" or null]: {item!r}")
        source = inside(root, item[0])
        target = inside(root, item[1]) if item[1] is not None else None
        # Every rule below sees these names, never the text of the plan.
        old, new = source.relative_to(root).as_posix(), target.relative_to(root).as_posix() if target else None
        if target is None and out is None:
            raise Stop(f"{old} goes out of the share: pass --out DIR")
        reason = None
        for name in filter(None, (old, new)):
            top = name.split("/")[0].lower()
            if ctx["pair"].match(top) and top not in lanes:
                reason = f"{top} belongs to another PC: only its sender moves things there"
        if any(under(name, [old]) for name in fixed + hidden):
            reason = "it is, or holds, a fixed or hidden folder"
        if under(old, hidden) or (new and under(new, hidden)):
            reason = "inside a hidden folder: move it by hand"
        if new and under(new, [old]):
            reason = "the new place is the same, or inside it"
        if not source.exists():
            reason = "not there"
        if reason:
            refused.append((old, reason))
            continue
        if source.is_dir():
            folders.append(source)
            found = []
            for folder, _, files in tree(source):
                refused += [(p.relative_to(root).as_posix(), "a link") for p in sorted(folder.iterdir()) if is_link(p)]
                found += [folder / name for name in files if not is_link(folder / name)]
        else:
            found = [source]
        for path in found:
            name = path.relative_to(root).as_posix()
            goal = (target / path.relative_to(source) if source.is_dir() else target) if target else Path(str(out), name)
            if name.endswith(".!sync"):
                refused.append((name, "a download that isn't finished"))
            elif now - path.stat().st_mtime < SETTLE:
                refused.append((name, "changed in the last 10 minutes"))
            elif os.path.lexists(goal) or str(goal).lower() in targets:
                same = goal.is_file() and sha(goal) == sha(path)
                refused.append((name, f"{'the same file is' if same else 'another file is'} already at the new place"))
            elif next((p for p in goal.parents if p.exists()), root).is_file():
                refused.append((name, "a file is where the new folder should be"))
            else:
                targets.add(str(goal).lower())
                rows.append({"old": name, "new": goal.relative_to(root).as_posix() if target else str(goal),
                             "size": path.stat().st_size, "outside": target is None, "moved": False})
    return rows, refused, folders


def mark(path: Path) -> tuple:
    info = path.stat()
    return info.st_size, info.st_mtime_ns, info.st_ino


def same_drive(source: Path, folder: Path) -> bool:
    return os.stat(source).st_dev == os.stat(folder).st_dev


def move(source: Path, target: Path, digest: str) -> bool:
    """Move into a new place, never over a file, and only the content that has this hash.

    Across drives: copy, compare the copy, and remove the original only if it is still the file that was copied."""
    part, copying = target.with_name(target.name + ".part"), False
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        before = mark(source)
        if os.path.lexists(target) or os.path.lexists(part) or sha(source) != digest:
            raise OSError(f"{source} changed, or something is at the new place now")
        if same_drive(source, target.parent):
            if mark(source) != before:
                raise OSError(f"{source} changed during the move")
            os.rename(source, target)
        else:
            copying = True
            shutil.copy2(source, part)
            if sha(part) != digest or mark(source) != before or os.path.lexists(target):
                raise OSError(f"{source} changed during the copy")
            os.rename(part, target)
            copying = False
            if mark(source) != before:
                raise OSError(f"{source} changed after the copy: both files stay")
            source.unlink()
    except OSError as error:
        print(f"error: {error}", file=sys.stderr)
        if copying:  # only this run's own copy goes; the original stays
            try:
                part.unlink(missing_ok=True)
            except OSError:
                print(f"error: remove {part} before the next try", file=sys.stderr)
        return False
    return target.is_file() and not source.exists()


def save(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")


def free(path: Path) -> Path:
    number, result = 1, path
    while result.exists():
        number += 1
        result = path.with_name(f"{path.stem}-{number}{path.suffix}")
    return result


def drop_empty(folders: Sequence[Path], stop: Path) -> None:
    """Remove folders that a move emptied, from the inside out. A folder that holds anything, or a link, stays."""
    for top in folders:
        inner = [folder for folder, _, _ in tree(top)] if top.is_dir() and not is_link(top) else []
        for folder in sorted(inner, key=lambda p: -len(p.parts)):
            try:
                if folder != stop and stop in folder.parents:
                    folder.rmdir()
            except OSError:
                pass


def tidy(ctx: dict, settings: dict, plan: list, out: Optional[Path], limit: int, apply: bool) -> int:
    root = ctx["root"]
    if out is not None:
        out = out.expanduser().resolve()
        if out == root.resolve() or root.resolve() in out.parents or out in root.resolve().parents:
            raise Stop("--out must be a folder outside the share, not one that holds it")
    rows, refused, folders = expand(ctx, settings, plan, out)
    for row in rows:
        print(f"{'move' if apply else 'would move'}  {row['old']} -> {row['new']}")
    for name, why in refused:
        print(f"refused  {name}: {why}")
    total = sum(row["size"] for row in rows)
    print(f"{len(rows)} files, {total / 1e6:.1f} MB; {len(refused)} refused")
    if len(rows) > limit:
        raise Stop(f"more than {limit} files: split the plan and wait for the other PCs in between (--max-files)")
    if not apply or not rows:
        print("" if apply else "Dry run: nothing moved. Add --apply to move the files.")
        return 1 if refused else 0
    leaving = sum(row["size"] for row in rows if row["outside"])
    if leaving and out is not None:
        place = next(p for p in (out, *out.parents) if p.exists())
        if shutil.disk_usage(place).free < leaving * 1.1:
            raise Stop(f"not enough free space for {leaving / 1e6:.0f} MB in {out}")
    for row in rows:
        row["sha256"] = sha(root / row["old"])
    stamp = dt.datetime.now()
    record = free(root / LISTS / f"tidy-{stamp:%Y-%m-%d-%H%M}-{ctx['host']}.json")
    data = {"tool": f"share_housekeeping {VERSION}", "host": ctx["host"], "created": stamp.isoformat(timespec="seconds"), "files": rows}
    save(record, data)  # written before the first move, so a stopped run can be undone
    try:
        for row in rows:
            row["moved"] = move(root / row["old"], Path(row["new"]) if row["outside"] else root / row["new"], row["sha256"])
            if not row["moved"]:
                print(f"FAILED  {row['old']}")
        drop_empty(folders, root)
    finally:
        save(record, data)
    if leaving and out is not None:
        save(free(out / f"tidy-{stamp:%Y-%m-%d-%H%M}-{ctx['host']}.json"), data)
    failed = sum(not row["moved"] for row in rows)
    print(f"moved {len(rows) - failed}, failed {failed}. List for undo: {record.relative_to(root).as_posix()}")
    return 1 if failed or refused else 0


def undo(ctx: dict, record: Path, apply: bool) -> int:
    """Goes by what is on the disk and its hash, not by the list's "moved", which a stopped run may not have written."""
    root = ctx["root"]
    data = json.loads(record.read_text(encoding="utf-8"))
    if data.get("host") != ctx["host"]:
        raise Stop(f"this list is from {data.get('host')}: undo it there")
    bad = done = 0
    for row in data["files"]:
        old, new = inside(root, row["old"]), Path(row["new"]) if row["outside"] else inside(root, row["new"])
        if not new.is_file():
            state = None if old.is_file() else "is in neither place"
        elif old.exists():
            state = "the old place is taken"
        elif sha(new) != row["sha256"]:
            state = "changed since the move"
        else:
            state = "back" if not apply or move(new, old, row["sha256"]) else "FAILED"
        if state is None:
            continue
        bad += state != "back"
        done += state == "back"
        print(f"{'would put back' if state == 'back' and not apply else state}  {row['old']}  (from {new})")
    print(f"{done} files {'put back' if apply else 'can be put back'}, {bad} not")
    return 1 if bad else 0


# weekly

def archive(ctx: dict, settings: dict, apply: bool) -> str:
    """Let the sync skill move this PC's own old threads. Its rules decide what is finished."""
    days = settings["archive"].get("older_than_days", 14)
    command = [sys.executable, str(ctx["script"]), "--root", str(ctx["root"]), "--host", ctx["host"], "archive",
               "--older-than", f"{days:g}"] + (["--apply"] if apply else [])
    result = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace",
                            env={**os.environ, "PYTHONUTF8": "1"})
    lines = result.stdout.splitlines()
    planned = any(line.startswith("archive ") for line in lines)
    moved = sum(line.startswith("archive " if apply else "would archive ") for line in lines)
    refused = [line for line in lines if line.startswith("refused ")]
    unfinished = apply and planned and not any(line.startswith("manifest: ") for line in lines)  # printed after the last move
    if unfinished or result.returncode not in (0, 1) or (result.returncode and not refused):
        why = next((line for line in lines if line.startswith("stopped at ")), (result.stderr or result.stdout).strip()[-300:])
        return f"archiving failed: {why}"
    return f"{moved} threads {'archived' if apply else 'would be archived'}, {len(refused)} refused"


KINDS = {"missing": "Paths that a skill expects are missing", "conflict": "Two versions of one file", "large": "Files over the size limit",
         "review": "Old enough to look at", "misplaced": "In the wrong place", "name": "Names that break the rules",
         "stray": "Loose items in this PC's message folders", "empty": "Empty folders"}


def report(ctx: dict, settings: dict, found: list, totals: dict, archived: str) -> str:
    out = [f"# Share housekeeping: {ctx['host']}", "",
           f"- **Checked:** {dt.datetime.now():%Y-%m-%d %H:%M} (local time), tool version {VERSION}",
           f"- **Share:** {totals['files']} files, {totals['bytes'] / 1e6:.0f} MB",
           f"- **Own message folders:** {', '.join(f'{k} {v}' for k, v in sorted(totals['lanes'].items())) or 'none'}",
           f"- **Archive:** {archived}", f"- **Findings:** {len(found)}", "",
           "This file is replaced on every run. Nothing was deleted. To act on a finding, use the share-housekeeping skill.", ""]
    for kind, title in KINDS.items():
        rows = [f for f in found if f["kind"] == kind]
        if rows:
            out += [f"## {title} ({len(rows)})", ""] + [f"- {f['path']}" + (f": {f['note']}" if f["note"] else "") for f in rows[:40]]
            out += [f"- and {len(rows) - 40} more"] * (len(rows) > 40) + [""]
    return "\n".join(out)


def weekly(ctx: dict, settings: dict, apply: bool) -> int:
    check(ctx, settings)  # an error here stops the run before anything moves
    if settings["archive"].get("auto") is True:
        archived = archive(ctx, settings, apply)
    else:
        archived = "off in the settings"
    found, totals = check(ctx, settings)
    text = report(ctx, settings, found, totals, archived)
    if not apply:
        print(text + "\nDry run: nothing written or moved. Add --apply.")
    else:
        path = inside(ctx["root"], f"{settings['report_dir']}/{ctx['host']}.md")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        print(f"{path}: {len(found)} findings; {archived}")
    return 1 if archived.startswith("archiving failed") else 0


# snapshot and compare

def snapshot(ctx: dict, settings: dict) -> dict:
    """Paths of hidden folders are stored as hashes, so a snapshot shows no names of keys or accounts."""
    files = {}
    for name, stat in walk(ctx["root"]):
        shown = f"(hidden) {hashlib.sha256(name.encode()).hexdigest()[:16]}" if under(name, settings["hidden"]) else name
        files[shown] = [stat.st_size, sha(ctx["root"] / name)]
    return {"host": ctx["host"], "created": dt.datetime.now().isoformat(timespec="seconds"), "files": files}


def compare(paths: Sequence[str]) -> int:
    shots = [json.loads(Path(p).read_text(encoding="utf-8-sig")) for p in paths]
    first, bad = shots[0], 0
    for other in shots[1:]:
        a, b = first["files"], other["files"]
        rows = [(n, f"only on {first['host']}") for n in a.keys() - b.keys()] + [(n, f"only on {other['host']}") for n in b.keys() - a.keys()]
        rows += [(n, "different") for n in a.keys() & b.keys() if a[n] != b[n]]
        bad += len(rows)
        print(f"{first['host']} {len(a)} files, {other['host']} {len(b)} files: {len(rows) or 'no'} differences")
        for name, why in sorted(rows)[:40]:
            print(f"  {why}: {name}")
    return 1 if bad else 0


# the weekly task

def python_path() -> str:
    """A Store Python runs from a versioned folder that a task may not start; its alias stays the same."""
    if "windowsapps" in sys.executable.lower():
        return str(Path(os.environ["LOCALAPPDATA"], "Microsoft", "WindowsApps", "python.exe"))
    return sys.executable


def schedule(ctx: dict, action: str, day: str, at: str, settings: str, apply: bool) -> int:
    if os.name != "nt":
        raise Stop("schedule sets up a Windows task. Elsewhere, run weekly --apply from cron or a timer")
    home = Path(os.environ["LOCALAPPDATA"], TASK)
    copies = {home / "share_housekeeping.py": Path(__file__).resolve(), home / "cross_pc_sync.py": ctx["script"]}
    quote = lambda text: "'" + str(text).replace("'", "''") + "'"  # noqa: E731
    shell = ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command"]
    if action == "show":
        for target, source in copies.items():
            state = "missing" if not target.is_file() else "current" if sha(target) == sha(source) else "differs from the skill: install again"
            print(f"{target}: {state}")
        return subprocess.run(shell + [f"Get-ScheduledTask -TaskName {quote(TASK)} -ErrorAction SilentlyContinue | ForEach-Object {{ "
                                       "$i = $_ | Get-ScheduledTaskInfo; \"task: $($_.State), last run $($i.LastRunTime), result "
                                       "$($i.LastTaskResult), next run $($i.NextRunTime)\" }"]).returncode
    if action == "remove":
        print(f"{'removing' if apply else 'would remove'} the task {TASK}; {home} stays")
        script = f"Unregister-ScheduledTask -TaskName {quote(TASK)} -Confirm:$false -ErrorAction Stop"
    else:
        extra = "" if settings == SETTINGS else f' --settings "{inside(ctx["root"], settings).relative_to(ctx["root"]).as_posix()}"'
        argument = f'--headless "{python_path()}" -X utf8 "{home / "share_housekeeping.py"}" --root "{ctx["root"]}" --host {ctx["host"]}{extra} weekly --apply'
        print(f"{'installing' if apply else 'would install'} the task {TASK}: every {day} at {at}, or later when the PC is on and you are signed in")
        print(f"  conhost.exe {argument}")
        for target, source in copies.items():
            print(f"  copy {source} -> {target}")
        script = ("$ErrorActionPreference = 'Stop'; $me = [Security.Principal.WindowsIdentity]::GetCurrent().Name; "
                  f"$a = New-ScheduledTaskAction -Execute \"$env:SystemRoot\\System32\\conhost.exe\" -Argument {quote(argument)}; "
                  f"$t = New-ScheduledTaskTrigger -Weekly -DaysOfWeek {day} -At {quote(at)}; "
                  "$p = New-ScheduledTaskPrincipal -UserId $me -LogonType Interactive -RunLevel Limited; "
                  "$s = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries "
                  "-MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 30); "
                  f"Register-ScheduledTask -TaskName {quote(TASK)} -Action $a -Trigger $t -Principal $p -Settings $s -Force | Out-Null")
    if not apply:
        print("Dry run: nothing changed. Add --apply.")
        return 0
    if action == "install":
        home.mkdir(parents=True, exist_ok=True)
        for target, source in copies.items():
            if source != target:
                shutil.copyfile(source, target)
    return subprocess.run(shell + [script]).returncode


def main(argv: Optional[Sequence[str]] = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--root"), parser.add_argument("--host"), parser.add_argument("--sync-script")
    parser.add_argument("--settings", default=SETTINGS, help="path of the settings file in the share")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("check").add_argument("--json", action="store_true")
    part = sub.add_parser("tidy")
    part.add_argument("plan"), part.add_argument("--out", type=Path), part.add_argument("--max-files", type=int, default=MAX_FILES)
    part.add_argument("--apply", action="store_true")
    part = sub.add_parser("undo")
    part.add_argument("list", type=Path), part.add_argument("--apply", action="store_true")
    sub.add_parser("weekly").add_argument("--apply", action="store_true")
    sub.add_parser("snapshot").add_argument("--file", type=Path)
    sub.add_parser("compare").add_argument("files", nargs="+")
    part = sub.add_parser("schedule")
    part.add_argument("action", choices=("show", "install", "remove")), part.add_argument("--apply", action="store_true")
    part.add_argument("--day", default="Sunday", choices="Monday Tuesday Wednesday Thursday Friday Saturday Sunday".split())
    part.add_argument("--at", default="11:00")
    args = parser.parse_args(argv)
    try:
        if args.command == "compare":
            return compare(args.files)
        sync, script = load_sync(args.sync_script)
        ctx = {**sync.context(args), "pair": sync.PAIR, "script": script}
        if args.command == "schedule":
            if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", args.at):
                raise Stop("--at needs a time such as 11:00")
            return schedule(ctx, args.action, args.day, args.at, args.settings, args.apply)
        if args.command == "undo":
            return undo(ctx, args.list, args.apply)
        settings = load_settings(ctx["root"], args.settings, ctx["hosts"])
        if args.command == "tidy":
            plan = json.loads(Path(args.plan).read_text(encoding="utf-8-sig"))
            if not isinstance(plan, list):
                raise Stop("the plan must be a JSON list")
            return tidy(ctx, settings, plan, args.out, args.max_files, args.apply)
        if args.command == "weekly":
            return weekly(ctx, settings, args.apply)
        if args.command == "snapshot":
            text = json.dumps(snapshot(ctx, settings), ensure_ascii=False)
            if args.file:
                args.file.write_text(text, encoding="utf-8")
            else:
                print(text)
            return 0
        found, totals = check(ctx, settings)
        if args.json:
            print(json.dumps({"findings": found, **totals}, ensure_ascii=False, indent=1))
        else:
            for f in found:
                print(f"{f['kind']:<10} {f['path']}" + (f": {f['note']}" if f["note"] else ""))
            print(f"{totals['files']} files, {totals['bytes'] / 1e6:.0f} MB; {len(found)} findings")
        return 1 if found else 0
    except (Stop, ValueError, OSError, KeyError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
