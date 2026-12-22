#!/usr/bin/env python3
"""Show which git checkouts on every configured PC are safe to update. Applies nothing.

    python -I update_checkouts.py check [--json] [--gh] [--timeout 60] [--pc-timeout 900]

For this PC and each configured peer it finds the checkouts, leaves out those where an agent session is working,
runs "git fetch --prune --no-prune-tags origin" in the rest and asks fast_forward.py for a plan. It prints one table.
States:

    current           on the default branch and level with origin after a fetch that worked
    safe to update    fast_forward.py has an action that loses nothing and ends on the default branch
    needs a person    anything else, with the reason
    skipped           a live agent session works in it or in one of its linked worktrees; it isn't fetched either
    not checked       the PC, the folder or the fetch failed, so nothing is known about it

Writes: a fetch updates remote-tracking refs and can add tags; it deletes no tag. fast_forward.py rehearses a ticket
import in a temporary folder, and reading an agent-flow database can leave SQLite's flow.db-wal and flow.db-shm beside
it. No tracked file, index or local branch changes, on any PC.

Peers get this script, repo_inventory.py and fast_forward.py over ssh stdin, so nothing is installed there. This PC
runs the same program in a child process. Peers and projects folders come from ~/.config/cross-pc-ssh.json (hosts,
peers, self, local_roots) and ~/.config/repo-inventory.json (root, depth, ssh_python, ssh_commands). A peer without
an ssh_python entry uses "python".

Exit codes: 0 every checkout is current, 1 something else is in the table, 2 usage or configuration error.
Python 3.9+, stdlib only; no network access except git and the ssh client.
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import re
import socket
import subprocess
import sys
import time
import types
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

SCHEMA = "update-checkouts-check"
CURRENT, SAFE, PERSON, SKIPPED, NOT_CHECKED = STATES = (
    "current", "safe to update", "needs a person", "skipped", "not checked")
SSH_CONFIG = Path("~/.config/cross-pc-ssh.json")
SSH_OPTS = ["-o", "BatchMode=yes", "-o", "ConnectTimeout=10"]
BEGIN, END = "<<<update-checkouts", "update-checkouts>>>"
WHOLE_PC = "(whole PC)"
CODEX_MINUTES = 30
# Agents that keep no record of a running session's folder. Only a warning is possible.
UNPLACED_AGENTS = {"codex", "agy", "antigravity", "cursor", "cursor-agent", "gemini", "grok"}


class UsageError(Exception):
    pass


class SessionsUnknown(Exception):
    """The live sessions can't be listed, so no checkout on this PC may be called safe or current."""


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
        out.append({"agent": "Claude Code", "cwd": record["cwd"], "name": str(name)})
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


# ---------------------------------------------------------------- one PC (runs on each PC)

def row(folder: str, path: str | None, state: str, reason: str, actions=(), notes=()) -> dict:
    return {"folder": folder, "path": path, "state": state, "reason": reason, "actions": list(actions),
            "notes": list(notes)}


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
    """The report for the PC this runs on."""
    host = os.environ.get("COMPUTERNAME") or socket.gethostname()
    report = {"schema": SCHEMA, "host": host, "rows": [], "warnings": []}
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
                e["places"] = [place(e["path"])] + [place(w["path"]) for w in e["worktrees"] if w.get("path")]
                entries.setdefault(e["places"][0], e)

        def occupant(entry: dict) -> dict | None:
            return next((s for s in sessions if any(contains(p, place(s["cwd"])) for p in entry["places"])), None)

        todo = []
        for e in entries.values():
            if occupant(e):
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
                return row(e["folder"], e["path"], state, ri.scrub(reason), [s["action"] for s in planned["rows"]],
                           planned["notes"])
            except Exception as exc:  # one odd checkout must not hide the others
                return row(e["folder"], e["path"], NOT_CHECKED, f"the check failed: {type(exc).__name__}: {exc}")
        with ThreadPoolExecutor(4) as pool:
            planned = list(pool.map(plan, todo))

        later, more = live_sessions()  # fetching takes a while: a session may have started meanwhile
        sessions += later
        for e in entries.values():
            who = occupant(e)
            if who:
                rows = [r for r in rows if r["path"] != e["path"]]
                rows.append(row(e["folder"], e["path"], SKIPPED,
                                f"a {who['agent']} session works here: {who['name'] or 'unnamed'}"))
        taken = {r["path"] for r in rows if r["path"]}
        rows += [r for r in planned if r["path"] not in taken]
        for cwd in sorted({s["cwd"] for s in sessions}):
            here = place(cwd)
            if any(p != here and contains(here, p) for p in entries):
                warnings.append(f"a session runs in {cwd}, above several checkouts; it may be working in any of them")
        report["rows"] = sorted(rows, key=lambda r: r["folder"].lower())
        report["warnings"] = list(dict.fromkeys(warnings + more))
    except SessionsUnknown as exc:
        report["rows"] = [row(WHOLE_PC, None, NOT_CHECKED, str(exc))]
    return report


# ---------------------------------------------------------------- the program sent to a PC

def sibling(name: str, script: str, plugin: str) -> Path:
    """A helper from another skill: next to this one, in the plugin that ships it, or installed for the user."""
    skills = Path(__file__).resolve().parents[2]
    places = [skills / name, skills.parent.parent / plugin / "skills" / name]  # a repository's plugins/<plugin>/
    # An installed plugin: <marketplace>/<plugin>/<version>/skills. The newest version wins.
    versions = [p for p in (skills.parents[2] / plugin).glob("*/skills") if p.is_dir()]
    places += [p / name for p in sorted(versions, reverse=True, key=lambda p: [
        int(x) if x.isdigit() else -1 for x in p.parent.name.split(".")])]
    places += [Path.home() / base / "skills" / name for base in (".claude", ".agents")]
    for folder in places:
        if (folder / "scripts" / script).is_file():
            return folder / "scripts" / script
    raise UsageError(f"{script} not found: this skill needs the {name} skill ({plugin} plugin) on this PC")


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
    """ASCII Python source for "python -": the three modules as base64, then one call to scan()."""
    packed = base64.b64encode(json.dumps({"code": code, "options": options}).encode("utf-8")).decode("ascii")
    return (f"import base64, json, types\nD = json.loads(base64.b64decode('{packed}'))\nM = {{}}\n"
            "for n, s in D['code'].items():\n"
            "    M[n] = types.ModuleType(n)\n"
            "    M[n].__file__ = n + '.py'\n"
            "    exec(compile(s, n + '.py', 'exec'), M[n].__dict__)\n"
            "\n"
            "R = M['update_checkouts'].scan(M['repo_inventory'], M['fast_forward'], D['options'])\n"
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


def parse_report(out: bytes) -> dict:
    """The report between the markers. Anything else raises ValueError: a half-read PC is not a checked PC."""
    text = out.decode("utf-8", "replace")
    start, end = text.find(BEGIN), text.rfind(END)
    if start < 0 or end < start:
        raise ValueError("its answer is missing or cut off")
    data = json.loads(text[start + len(BEGIN):end])
    if not isinstance(data, dict) or data.get("schema") != SCHEMA or not isinstance(data.get("host"), str) \
            or not isinstance(data.get("rows"), list) or not isinstance(data.get("warnings"), list) or not data["rows"]:
        raise ValueError("its answer is not a report")
    for r in data["rows"]:
        if not isinstance(r, dict) or r.get("state") not in STATES or not isinstance(r.get("folder"), str) \
                or not isinstance(r.get("reason"), str) or not isinstance(r.get("notes"), list) \
                or not isinstance(r.get("actions"), list):
            raise ValueError("its answer has a malformed row")
        r.update(folder=clean(r["folder"]), reason=clean(r["reason"]), notes=[clean(n, 2000) for n in r["notes"]])
    data["warnings"] = [clean(w) for w in data["warnings"]]
    return data


def check_pc(target: dict, code: dict[str, str], options: dict, pc_timeout: float, kill) -> dict:
    def failed(reason: str) -> dict:
        return {"pc": target["pc"], "host": None, "warnings": [],
                "rows": [row(WHOLE_PC, None, NOT_CHECKED, clean(reason))]}
    if not target["roots"]:
        return failed("no projects folder is configured for it")
    stdin = program(code, {**options, "roots": target["roots"]})
    argv = [sys.executable, "-I", "-B", "-"] if target["ssh"] is None \
        else ["ssh", *SSH_OPTS, target["ssh"], remote_command(target["python"])]
    try:
        status, out, err = launch(argv, stdin, pc_timeout, kill)
    except subprocess.TimeoutExpired:
        return failed(f"no answer within {pc_timeout:.0f} s")
    except OSError as exc:
        return failed(f"can't start {argv[0]}: {exc.strerror or exc}")
    said = clean(err.decode("utf-8", "replace"), 200)
    if status != 0:
        what = "unreachable" if target["ssh"] and status == 255 else f"the check didn't run there (exit {status})"
        return failed(f"{what}: {said or 'no message'}")
    try:
        data = parse_report(out)
    except ValueError as exc:
        return failed(f"{exc}" + (f": {said}" if said else ""))
    return {"pc": target["pc"], "host": data["host"], "rows": data["rows"], "warnings": data["warnings"]}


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


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="update_checkouts.py", description=(__doc__ or "").splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("check", help="fetch, plan and print one table; updates nothing")
    p.add_argument("--json", action="store_true")
    p.add_argument("--gh", action="store_true", help="ask gh whether an unmerged-looking branch was squash-merged")
    p.add_argument("--timeout", type=float, default=60, help="seconds per fetch (default 60)")
    p.add_argument("--pc-timeout", type=float, default=900, help="seconds per PC (default 900)")
    args = ap.parse_args(argv)
    try:
        code = sources()
        ri, ff = load("repo_inventory", code["repo_inventory"]), load("fast_forward", code["fast_forward"])
        try:
            inv_cfg = ri.load_config()
            depth = int(inv_cfg.get("depth", 2))
        except (ri.UsageError, TypeError, ValueError) as exc:
            raise UsageError(str(exc))
        options = {"depth": depth, "timeout": args.timeout, "gh": args.gh}
        reports = check_all(targets(read_config(SSH_CONFIG), inv_cfg), code, options, args.pc_timeout, ff._kill_tree)
    except UsageError as exc:
        print(f"update_checkouts: {exc}", file=sys.stderr)
        return 2
    print(json.dumps({"schema": SCHEMA, "pcs": reports}, indent=1) if args.json else render(reports))
    return 0 if all(r["state"] == CURRENT for report in reports for r in report["rows"]) else 1


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
