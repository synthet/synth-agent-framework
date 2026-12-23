#!/usr/bin/env python3
"""List, rename and color the spaces and tabs in Synth Mux or Herdr. It changes labels and colors only; no program is touched.

  list                       JSON: every space and tab here, with folder, repository, state and what breaks the naming rules
  apply PLAN --backup FILE   rename by id, one at a time, then read everything back; sets the colors when a space was renamed
  colors [ID ...]            give every space in the window, also those of connected PCs, the color that belongs to its name;
                             with ids, only those spaces

PLAN is JSON: {"spaces": [{"id": "...", "old": "...", "new": "..."}], "tabs": [the same]}. "old" is the name you saw:
when it is different now, nothing is renamed. FILE must not exist yet. It becomes a plan that undoes the change, so
"apply FILE --backup OTHER" puts the old names back. An undo leaves out, and prints, what someone else renamed or closed.

The repository name comes from GitHub (gh), because a git remote keeps the old name after a rename. Without an answer
the name is taken from the remote, and "checked" is false. A repository without a remote has its folder's name.
A color is computed from the space's name alone, so every PC gets the same one. It replaces a color picked by hand; the
output shows the old one. The app keeps colors in shared.json and only the app may write that file, so a small mod of this
skill (assets/space-colors, copied to the app's mods folder) sets them.
Exit 0: done. Exit 1: refused, stopped, or not confirmed. Exit 2: wrong usage. Standard library only.
"""
from __future__ import annotations

import argparse
import functools
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Optional, Sequence

WINDOW = (("ls",), ("do", "space.rename"), ("do", "tab.rename"), ("do", "mod.open"))
# Everything this script may run, with the folder each program is installed in on Windows. Synth Mux is a fork of the Herdr window.
HERDR = {
    "hc": ("herdr-core", (("ls", "--json"), ("get",))),
    "synth-mux": ("synth-mux", WINDOW),
    "herdr-app": ("herdr-app", WINDOW),
}
REMOTE = re.compile(r"github\.com[:/]([\w.-]+/[\w.-]+?)(?:\.git)?/?$")
SPACE = re.compile(r"[A-Za-z0-9._-]{1,100}")  # what GitHub allows in a repository name
TAB = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+){1,3}")
TAB_LENGTH = 40
SEED = 173  # any number works; with this one, a trial list of 26 repository names got clearly different colors
MOD = Path(__file__).resolve().parents[1] / "assets" / "space-colors"
COLOR_WAIT = 10.0  # seconds for the window to load the mod and save


class HerdrError(RuntimeError):
    """Herdr isn't there, or refused the command."""


def find(program: str) -> Optional[str]:
    path = shutil.which(program)
    if not path and os.environ.get("LOCALAPPDATA"):  # the Windows installers don't add these to PATH
        installed = Path(os.environ["LOCALAPPDATA"], "Programs", HERDR[program][0], program + ".exe")
        path = str(installed) if installed.is_file() else None
    return path


@functools.lru_cache(maxsize=None)
def window() -> str:
    """The app whose window is open: Synth Mux, or Herdr when only that one is. Same rule as herdr_app() of session-fanout."""
    for program in filter(find, ("synth-mux", "herdr-app")):
        try:
            herdr(program, "ls")
            return program
        except HerdrError:
            continue
    return "synth-mux" if find("synth-mux") else "herdr-app"  # none is open: the next command says so


def herdr(program: str, *args: str) -> dict:
    """Run one of the HERDR commands and return its JSON answer."""
    allowed = HERDR[program][1]
    if not any(args[: len(start)] == start for start in allowed):
        raise ValueError(f"not a command this script may run: {program} {' '.join(args)}")
    path = find(program)
    try:
        done = subprocess.run([path or program, *args], capture_output=True, encoding="utf-8", errors="replace", timeout=30)
        answer = json.loads(done.stdout)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise HerdrError(f"{program} {args[0]}: {error}") from error
    except ValueError as error:
        raise HerdrError(f"{program} {args[0]}: no JSON answer (is its window open?)") from error
    if done.returncode or not isinstance(answer, dict) or "error" in answer:
        raise HerdrError(f"{program} {args[0]}: {answer}")
    return answer


def output(*command: str) -> Optional[str]:
    """What a command printed, or None when it failed or isn't installed."""
    try:
        done = subprocess.run(command, capture_output=True, encoding="utf-8", errors="replace", timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout.strip() or None if done.returncode == 0 else None


def repository(folder: str) -> tuple[Optional[str], bool]:
    """The repository name of a folder, and False when it may be out of date. (None, False): not a git checkout."""
    common = output("git", "-C", folder, "rev-parse", "--path-format=absolute", "--git-common-dir")
    if common is None:
        return None, False
    remote = output("git", "-C", folder, "remote", "get-url", "origin")
    found = REMOTE.search(remote or "")
    if found:
        name = output("gh", "api", f"repos/{found[1]}", "--jq", ".name")
        return (name, True) if name else (found[1].split("/")[1], False)
    if remote:
        return re.split(r"[\\/:]", remote.rstrip("\\/"))[-1].removesuffix(".git"), False
    return Path(common).parent.name, True  # no remote to ask; the main checkout's folder, also for a worktree


def here() -> list[dict]:
    """This PC's spaces. Herdr also lists those of every connected PC."""
    return [space for space in herdr(window(), "ls")["spaces"] if not space.get("machine")]


def tab_problem(name: str) -> Optional[str]:
    if not TAB.fullmatch(name) or len(name) > TAB_LENGTH or not re.search("[a-z]", name):
        return f"use two to four lowercase words joined by hyphens, at most {TAB_LENGTH} characters"
    return None


def project_problem(name: str, repositories: set) -> Optional[str]:
    """Whether the first word can stand for the repository: a word of its name, or a longer or shorter form of one."""
    first = name.split("-")[0]
    parts = [re.sub(r"([a-z0-9])([A-Z])", r"\1-\2", item).lower() for item in repositories]  # PhotoGallery is two words
    words = [word for part in parts for word in re.split(r"[^a-z0-9]+", part) if word]
    if not words or first in words:
        return None
    if any(min(len(word), len(first)) > 2 and (word.startswith(first) or first.startswith(word)) for word in words):
        return None
    return f"start with a word for the project ({', '.join(sorted(repositories))}), unless this is its usual short name"


def listing() -> dict:
    folders = {}
    for item in herdr("hc", "ls", "--json")["terminals"]:
        if "/" not in item["address"]:  # "vps/t4" is another PC's
            got = herdr("hc", "get", item["address"], "--json")
            folders[item["address"]] = ((got.get("foreground") or {}).get("cwd") or got.get("cwd"), got.get("title"))
    known: dict = {}
    spaces = []
    for space in here():
        tabs, names = [], set()
        for tab in space["tabs"]:
            terminals = []
            for pane in tab.get("terminals", []):
                folder, title = folders.get(pane["terminal"], (None, None))
                if folder and folder not in known:
                    known[folder] = repository(folder)
                name, checked = known.get(folder, (None, False))
                names.add(name)
                terminals.append({"terminal": pane["terminal"], "app": pane.get("app"), "status": pane.get("status"),
                                  "title": title, "folder": folder, "repository": name, "checked": checked})
            own = {item["repository"] for item in terminals if item["repository"]}
            wrong = tab_problem(tab["name"]) or project_problem(tab["name"], own)
            tabs.append({"id": tab["id"], "old": tab["name"], "problem": wrong, "terminals": terminals})
        names.discard(None)
        problem = None
        if len(names) > 1:
            problem = "holds several repositories: " + ", ".join(sorted(names))
        elif names and space["name"] not in names:
            problem = "not the repository name: " + min(names)
        spaces.append({"id": space["id"], "old": space["name"], "problem": problem, "tabs": tabs})
    return {"spaces": spaces}


def color(name: str) -> str:
    """The color of a space, from its name alone. Changing this changes the color of every space on every PC."""
    digest = hashlib.sha256(f"{SEED} {name.lower()}".encode("utf-8")).digest()
    hue = math.radians(int.from_bytes(digest[:4], "big") % 360)
    light = (0.58, 0.70)[digest[4] % 2]  # both can be told from a white and from a dark background
    chroma = (0.08, 0.15)[digest[5] % 2]
    a, b = chroma * math.cos(hue), chroma * math.sin(hue)  # Oklab, where equal steps look equally large
    l, m, s = ((light + p * a + q * b) ** 3 for p, q in (
        (0.3963377774, 0.2158037573), (-0.1055613458, -0.0638541728), (-0.0894841775, -1.2914855480)))
    linear = (4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s,
              -1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s,
              -0.0041960863 * l - 0.7034186147 * m + 1.7076147010 * s)
    parts = (12.92 * c if c <= 0.0031308 else 1.055 * c ** (1 / 2.4) - 0.055 for c in (min(1.0, max(0.0, x)) for x in linear))
    return "#" + "".join(f"{round(255 * c):02x}" for c in parts)


def app_home() -> Path:
    app = window()
    own = os.environ.get("SYNTH_MUX_HOME" if app == "synth-mux" else "HERDR_APP_HOME")
    return Path(own) if own else Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / app


def colors_now() -> dict:
    """The colors by space id, as the app saved them last."""
    try:
        found = json.loads((app_home() / "shared.json").read_text(encoding="utf-8")).get("space.colors")
    except (OSError, ValueError, AttributeError):
        return {}
    return found if isinstance(found, dict) else {}


def set_colors(only: Optional[Sequence[str]] = None) -> int:
    """Color the spaces in the window by their name. Connected PCs' spaces too: each PC keeps its own list of colors."""
    spaces = [s for s in herdr(window(), "ls")["spaces"] if s["name"] not in ("", "~")]  # the app gives "~" no color
    if only is not None:
        unknown = set(only) - {s["id"] for s in spaces}
        if unknown:
            raise HerdrError(f"no space with a name has the id {', '.join(sorted(unknown))}")
        spaces = [s for s in spaces if s["id"] in only]
    wanted = {s["id"]: color(s["name"]) for s in spaces}
    before = colors_now()
    if all(before.get(ident) == value for ident, value in wanted.items()):
        print(f"colors: all {len(wanted)} spaces have the color of their name")
        return 0
    target = app_home() / "mods" / MOD.name
    try:
        target.mkdir(parents=True, exist_ok=True)
        for source in (MOD / "mod.json", MOD / "main.js"):
            if not (target / source.name).is_file() or (target / source.name).read_bytes() != source.read_bytes():
                (target / source.name).write_bytes(source.read_bytes())
        (target / "plan.json").write_text(json.dumps(wanted, indent=1), encoding="utf-8")
    except OSError as error:
        raise HerdrError(f"can't write the mod that sets the colors: {error}") from error
    end, opened, refused = time.monotonic() + COLOR_WAIT, False, ""
    while time.monotonic() < end:
        if not opened:  # a mod that was just copied can take a moment to be known
            try:
                herdr(window(), "do", "mod.open", json.dumps({"name": MOD.name}))
                opened = True
            except HerdrError as error:
                refused = str(error)
                opened = isinstance(error.__cause__, subprocess.TimeoutExpired)  # it may be open, and a second call would close it
        now = colors_now()
        if all(now.get(ident) == value for ident, value in wanted.items()):
            break
        time.sleep(0.25)
    now, failed = colors_now(), 0
    for space in spaces:
        ident, old = space["id"], before.get(space["id"])
        if now.get(ident) != wanted[ident]:
            failed += 1
            print(f"not colored: {space['name']} is {now.get(ident)}, not {wanted[ident]}")
        elif old != wanted[ident]:
            where = f" (on {space['machine']})" if space.get("machine") else ""
            print(f"colored: {space['name']}{where}: {old or 'none'} -> {wanted[ident]}")
    if failed and refused:
        print(f"the window refused the mod: {refused}")
    return 1 if failed else 0


def read_plan(path: Path) -> dict:
    plan = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(plan, dict) or not (plan.get("spaces") or plan.get("tabs")):
        raise ValueError("the plan needs a list of spaces or tabs")
    for kind in ("spaces", "tabs"):
        entries = plan.setdefault(kind, [])
        if not isinstance(entries, list) or not all(
            isinstance(e, dict) and all(isinstance(e.get(k), str) for k in ("id", "old", "new")) for e in entries
        ):
            raise ValueError(f"every entry of {kind} needs the texts id, old and new")
    return plan


def names_now(spaces: list[dict]) -> dict:
    return {"spaces": {s["id"]: s["name"] for s in spaces}, "tabs": {t["id"]: t["name"] for s in spaces for t in s["tabs"]}}


def same(kind: str, name: Optional[str], planned: str) -> bool:
    """Whether the label is the one in the plan. Herdr shows a tab without a name ("") by its number."""
    return name == planned or (kind == "tabs" and planned == "" and (name or "").isdigit())


def refusals(plan: dict, now: dict) -> list[str]:
    found = []
    for kind in ("spaces", "tabs"):
        entries, names = plan[kind], now[kind]
        ids = [e["id"] for e in entries]
        after = {**names, **{e["id"]: e["new"] for e in entries if e["id"] in names}}
        for entry in entries:
            label = f"{entry['old']!r} -> {entry['new']!r}"
            current = names.get(entry["id"])
            if ids.count(entry["id"]) > 1:
                found.append(f"{label}: the id is in the plan twice")
            if plan.get("undo") is True:
                continue
            if current is None:
                found.append(f"{label}: no such id among this PC's {kind}")
                continue
            if not same(kind, current, entry["old"]) and not same(kind, current, entry["new"]):
                found.append(f"{label}: it is called {current!r} now")
            if kind == "tabs" and tab_problem(entry["new"]):
                found.append(f"{label}: {tab_problem(entry['new'])}")
            if kind == "spaces" and not SPACE.fullmatch(entry["new"]):
                found.append(f"{label}: a space takes the repository's name")
            if list(after.values()).count(entry["new"]) > 1:
                found.append(f"{label}: another of this PC's {kind} has that name")
    return found


def undo_plan(plan: dict) -> dict:
    """The plan that puts the old names back. A numbered tab had no name, so it gets none."""
    back: dict = {"undo": True}
    for kind in ("spaces", "tabs"):
        back[kind] = [{"id": e["id"], "old": e["new"], "new": "" if kind == "tabs" and e["old"].isdigit() else e["old"]}
                      for e in plan[kind]]
    return back


def terminals_of(spaces: list[dict]) -> set:
    return {(t["id"], p["terminal"]) for s in spaces for t in s["tabs"] for p in t.get("terminals", [])}


def apply(plan: dict, backup: Path) -> int:
    before = here()
    refused = refusals(plan, names_now(before))
    for line in refused:
        print(f"refused: {line}")
    if refused:
        print("nothing was renamed")
        return 1
    with backup.open("x", encoding="utf-8") as file:  # never overwrite an earlier way back
        json.dump(undo_plan(plan), file, ensure_ascii=False, indent=1)
    skipped = set()
    try:
        for kind, command in (("spaces", "space.rename"), ("tabs", "tab.rename")):
            for entry in plan[kind]:
                current = names_now(here())[kind].get(entry["id"])  # someone may rename or close it meanwhile
                if same(kind, current, entry["new"]):
                    print(f"already: {entry['new'] or '(no name)'}")
                    continue
                if not same(kind, current, entry["old"]):
                    state = "gone" if current is None else f"called {current!r} now"
                    if plan.get("undo") is True:
                        print(f"skipped: {entry['old']!r} is {state}")
                        skipped.add(entry["id"])
                        continue
                    print(f"stopped: {entry['old']!r} is {state}. Undo the renames above with: apply {backup}")
                    return 1
                herdr(window(), "do", command, json.dumps({"id": entry["id"], "name": entry["new"]}))
                print(f"renamed: {entry['old'] or '(no name)'} -> {entry['new'] or '(no name)'}")
        after = here()
    except HerdrError as error:
        print(f"stopped: {error}")
        print(f"the last rename may have happened; check with: list. Undo with: apply {backup}")
        return 1
    now = names_now(after)
    wrong = [f"{e['old']!r} is {now[kind].get(e['id'])!r}, not {e['new']!r}" for kind in ("spaces", "tabs")
             for e in plan[kind] if e["id"] not in skipped and not same(kind, now[kind].get(e["id"]), e["new"])]
    wrong += [f"terminal {terminal} left its tab" for _, terminal in sorted(terminals_of(before) - terminals_of(after))]
    for line in wrong:
        print(f"not confirmed: {line}")
    print(f"undo with: apply {backup}")
    uncolored = 0
    renamed = [e["id"] for e in plan["spaces"] if now["spaces"].get(e["id"]) not in (None, "", "~")]
    if renamed:
        try:
            uncolored = set_colors(renamed)
        except (HerdrError, OSError) as error:
            print(f"the names are done, the colors are not: {error}. Try again with: colors")
            uncolored = 1
    return 1 if wrong or skipped or uncolored else 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("list")
    sub.add_parser("colors").add_argument("spaces", nargs="*", metavar="ID")
    change = sub.add_parser("apply")
    change.add_argument("plan", type=Path)
    change.add_argument("--backup", type=Path, required=True)
    args = parser.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure:
            reconfigure(encoding="utf-8", errors="replace")
    try:
        if args.action == "list":
            print(json.dumps(listing(), ensure_ascii=False, indent=1))
            return 0
        if args.action == "colors":
            return set_colors(args.spaces or None)
        return apply(read_plan(args.plan), args.backup)
    except HerdrError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    except FileExistsError:
        print(f"error: {args.backup} exists; give a new backup file. Nothing was renamed", file=sys.stderr)
        return 2
    except (OSError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
