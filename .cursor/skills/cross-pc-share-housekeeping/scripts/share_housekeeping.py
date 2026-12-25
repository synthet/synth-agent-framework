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
import subprocess
import sys
import time
from pathlib import Path, PurePosixPath
from typing import Iterator, Optional, Sequence

VERSION = "1"
HERE = Path(__file__).resolve().parent
SETTINGS = "private/docs/share-layout.json"
LISTS = "private/archive/manifests"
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


def load_settings(root: Path, name: str) -> dict:
    path = root / name
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        raise Stop(f"{name} is not in the share. Ask the user before you add it: it reaches every PC") from None
    except (OSError, ValueError) as error:
        raise Stop(f"{name} can't be read: {error}") from None
    if not isinstance(data, dict) or data.get("version") != 1:
        raise Stop(f"{name} needs \"version\": 1")
    shapes = {"root": list, "folders": dict, "hidden": list, "fixed": list, "large_ok": list, "review_after_days": dict,
              "archive": dict}
    for key, shape in shapes.items():
        if not isinstance(data.setdefault(key, shape()), shape):
            raise Stop(f"{name}: {key} must be a {'list' if shape is list else 'table'}")
    for key, default, shape in (("max_file_mb", 25, (int, float)), ("report_dir", "private/reports/share-housekeeping", str),
                                ("keeper", None, (str, type(None)))):
        if not isinstance(data.setdefault(key, default), shape) or isinstance(data[key], bool):
            raise Stop(f"{name}: {key} has the wrong type")
    numbers = list(data["review_after_days"].values()) + [data["archive"].get("older_than_days", 14)]
    if not all(isinstance(n, (int, float)) and not isinstance(n, bool) and n >= 1 for n in numbers):
        raise Stop(f"{name}: days must be numbers of 1 or more")
    inside(root, data["report_dir"])
    return data


def inside(root: Path, name: str) -> Path:
    """A path in the share. Absolute paths, .. and links that lead out are refused."""
    pure = PurePosixPath(name.replace("\\", "/"))
    if not name.strip() or pure.is_absolute() or ":" in name or ".." in pure.parts or pure.parts[0] in INTERNAL:
        raise Stop(f"not a path inside the share: {name!r}")
    path = root.joinpath(*pure.parts)
    if root.resolve() not in path.resolve().parents:
        raise Stop(f"leads out of the share: {name!r}")
    return path


def under(name: str, folders: Sequence[str]) -> bool:
    return any(name.lower() == f.lower() or name.lower().startswith(f.lower().rstrip("/") + "/") for f in folders)


def walk(root: Path) -> Iterator[tuple]:
    """(relative path, stat) of every file that syncs. Links aren't followed."""
    for folder, dirs, files in os.walk(root):
        if Path(folder) == root:
            dirs[:] = [d for d in dirs if d not in INTERNAL]
        dirs.sort()
        for name in sorted(files):
            if name not in LOCAL_ONLY:
                path = Path(folder, name)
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
    for name, stat in walk(root):
        totals["files"] += 1
        totals["bytes"] += stat.st_size
        if not mine(name) or under(name, hidden):
            continue
        for pattern, days in settings["review_after_days"].items():
            depth = pattern.count("/") + 1
            head = "/".join(name.split("/")[:depth])
            if fnmatch.fnmatchcase(head, pattern):
                newest[head] = (max(stat.st_mtime, newest.get(head, (0, 0))[0]), days)
        if stat.st_size > settings["max_file_mb"] * 1e6 and not any(fnmatch.fnmatchcase(name, p) for p in settings["large_ok"]):
            add("large", name, f"{stat.st_size / 1e6:.0f} MB")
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
        rule = rule if isinstance(rule, dict) else {}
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
    for folder, dirs, files in os.walk(root):
        if Path(folder) == root:
            dirs[:] = [d for d in dirs if d not in INTERNAL and not pair.match(d)]
        name = Path(folder).relative_to(root).as_posix()
        if under(name, hidden):
            dirs[:] = []
        elif not dirs and not files:
            add("empty", name)


# tidy and undo

def expand(ctx: dict, settings: dict, plan: list, out: Optional[Path]) -> tuple:
    """(rows, refused, folders). A folder in the plan stands for all files in it."""
    root, rows, refused, folders, targets, now = ctx["root"], [], [], [], set(), time.time()
    lanes = {folder.name for folder in ctx["outgoing"].values()}
    for item in plan:
        if not (isinstance(item, list) and len(item) == 2 and isinstance(item[0], str) and isinstance(item[1], (str, type(None)))):
            raise Stop(f"a plan entry must be [\"old path\", \"new path\" or null]: {item!r}")
        old, new = item[0].replace("\\", "/").rstrip("/"), item[1] and item[1].replace("\\", "/").rstrip("/")
        source = inside(root, old)
        target = inside(root, new) if new else None
        if target is None and out is None:
            raise Stop(f"{old} goes out of the share: pass --out DIR")
        reason = None
        for name in filter(None, (old, new)):
            top = name.split("/")[0]
            if ctx["pair"].match(top) and top not in lanes:
                reason = f"{top} belongs to another PC: only its sender moves things there"
        if any(under(name, [old]) for name in settings["fixed"] + settings["hidden"]):
            reason = "it is, or holds, a fixed or hidden folder"
        if under(old, settings["hidden"]) or (new and under(new, settings["hidden"])):
            reason = "inside a hidden folder: move it by hand"
        if new and under(new, [old]):
            reason = "the new place is the same, or inside it"
        if source.is_symlink() or not source.exists():
            reason = "a link" if source.is_symlink() else "not there"
        if reason:
            refused.append((old, reason))
            continue
        if source.is_dir():
            folders.append(source)
        for path in sorted(p for p in source.rglob("*") if p.is_file()) if source.is_dir() else [source]:
            tail = path.relative_to(source) if source.is_dir() else None
            name = path.relative_to(root).as_posix()
            goal = (target / tail if tail else target) if target else out / name
            if path.is_symlink():
                refused.append((name, "a link"))
            elif now - path.stat().st_mtime < SETTLE:
                refused.append((name, "changed in the last 10 minutes"))
            elif goal.exists() or str(goal).lower() in targets:
                same = goal.is_file() and sha(goal) == sha(path)
                refused.append((name, f"{'the same file is' if same else 'another file is'} already at the new place"))
            else:
                targets.add(str(goal).lower())
                rows.append({"old": name, "new": goal.relative_to(root).as_posix() if target else str(goal),
                             "size": path.stat().st_size, "outside": target is None, "moved": False})
    return rows, refused, folders


def move(source: Path, target: Path, digest: str) -> bool:
    """Move into a new place, never over a file. Across drives: copy, compare, then remove the original."""
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        return False
    try:
        if os.stat(source).st_dev == os.stat(target.parent).st_dev:
            os.rename(source, target)
        else:
            shutil.copy2(source, target)
            if sha(target) != digest:
                return False
            source.unlink()
    except OSError as error:
        print(f"error: {error}", file=sys.stderr)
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
    """Remove folders that a move emptied, from the inside out. A folder that holds anything stays."""
    for top in folders:
        inner = sorted((p for p in top.rglob("*") if p.is_dir()), key=lambda p: -len(p.parts)) if top.is_dir() else []
        for folder in [*inner, top]:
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
    if leaving:
        place = next(p for p in (out, *out.parents) if p.exists())
        if shutil.disk_usage(place).free < leaving * 1.1:
            raise Stop(f"not enough free space for {leaving / 1e6:.0f} MB in {out}")
    for row in rows:
        row["sha256"] = sha(root / row["old"])
    stamp = dt.datetime.now()
    record = free(root / LISTS / f"tidy-{stamp:%Y-%m-%d-%H%M}-{ctx['host']}.json")
    data = {"tool": f"share_housekeeping {VERSION}", "host": ctx["host"], "created": stamp.isoformat(timespec="seconds"), "files": rows}
    save(record, data)  # written before the first move, so a stopped run can be undone
    for row in rows:
        row["moved"] = move(root / row["old"], Path(row["new"]) if row["outside"] else root / row["new"], row["sha256"])
        if not row["moved"]:
            print(f"FAILED  {row['old']}")
    drop_empty(folders, root)
    save(record, data)
    if leaving:
        save(free(out / f"tidy-{stamp:%Y-%m-%d-%H%M}-{ctx['host']}.json"), data)
    failed = sum(not row["moved"] for row in rows)
    print(f"moved {len(rows) - failed}, failed {failed}. List for undo: {record.relative_to(root).as_posix()}")
    return 1 if failed or refused else 0


def undo(ctx: dict, record: Path, apply: bool) -> int:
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
        print(f"{'would put back' if state == 'back' and not apply else state}  {row['old']}")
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
    moved = sum(line.startswith("archive " if apply else "would archive ") for line in lines)
    refused = [line for line in lines if line.startswith("refused ")]
    if result.returncode not in (0, 1) or (result.returncode and not refused):
        return f"archiving failed: {(result.stderr or result.stdout).strip()[-300:]}"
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


def schedule(ctx: dict, action: str, day: str, at: str, apply: bool) -> int:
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
        argument = f'--headless "{python_path()}" -X utf8 "{home / "share_housekeeping.py"}" --root "{ctx["root"]}" --host {ctx["host"]} weekly --apply'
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
            return schedule(ctx, args.action, args.day, args.at, args.apply)
        if args.command == "undo":
            return undo(ctx, args.list, args.apply)
        settings = load_settings(ctx["root"], args.settings)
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
