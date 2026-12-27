"""Tests for update_checkouts.py: temporary git repositories and fake peers. No network, no ssh, no real sessions."""
from __future__ import annotations

import base64
import contextlib
import hashlib
import importlib.util
import io
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
_spec = importlib.util.spec_from_file_location("update_checkouts", Path(__file__).with_name("update_checkouts.py"))
assert _spec is not None and _spec.loader is not None
uc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(uc)
CODE = uc.sources()
ri, ff = uc.load("repo_inventory", CODE["repo_inventory"]), uc.load("fast_forward", CODE["fast_forward"])
OPTIONS = {"depth": 2, "timeout": 60, "gh": False}
PID = 4242
REAL_LAUNCH = uc.launch


# import keeps the higher version of each ticket; export writes them all. Tickets live in the tracker's own folder.
FAKE_AGENT_FLOW = '''
import json, os, sys
from pathlib import Path
store = Path(os.environ["AGENT_FLOW_HOME"], ".agent-flow", "fake.json")
tickets = json.loads(store.read_text()) if store.exists() else {}
if sys.argv[1] == "import":
    for line in Path(sys.argv[2]).read_text().splitlines():
        t = json.loads(line)
        if t["version"] > tickets.get(t["id"], {"version": 0})["version"]:
            tickets[t["id"]] = t
    store.write_text(json.dumps(tickets))
else:
    target = sys.argv[3] if "--out" in sys.argv else Path(os.environ["AGENT_FLOW_HOME"], ".agent-flow", "tickets.jsonl")
    Path(target).write_text("".join(json.dumps(t) + "\\n" for t in tickets.values()))
'''


def g(cwd, *args) -> str:
    r = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, check=False)
    if r.returncode != 0:
        raise AssertionError(f"git {' '.join(args)} failed in {cwd}: {r.stderr}")
    return r.stdout.strip()


def commit(repo: Path, name: str, text: str) -> str:
    (repo / name).write_text(text, encoding="utf-8")
    g(repo, "add", name)
    g(repo, "commit", "-q", "-m", f"change {name}")
    return g(repo, "rev-parse", "HEAD")


def fingerprint(repo: Path) -> dict:
    """Everything the check must leave alone: HEAD, local branches, index, configuration and files."""
    files = {p.relative_to(repo).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
             for p in repo.rglob("*") if p.is_file() and ".git" not in p.relative_to(repo).parts}
    return {"head": (repo / ".git" / "HEAD").read_text(), "refs": g(repo, "for-each-ref", "refs/heads", "refs/stash"),
            "index": hashlib.sha256((repo / ".git" / "index").read_bytes()).hexdigest(),
            "config": (repo / ".git" / "config").read_bytes(), "files": files}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="update-checkouts-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        (self.tmp / "gitconfig").write_text(
            "[user]\n\tname = Test\n\temail = test@example.invalid\n[init]\n\tdefaultBranch = main\n"
            "[core]\n\tautocrlf = false\n[commit]\n\tgpgsign = false\n", encoding="utf-8")
        self.claude, self.codex, self.root = self.tmp / "claude", self.tmp / "codex", self.tmp / "src"
        (self.claude / "sessions").mkdir(parents=True)
        self.root.mkdir()
        env = {"GIT_CONFIG_GLOBAL": str(self.tmp / "gitconfig"), "GIT_CONFIG_NOSYSTEM": "1",
               "CLAUDE_CONFIG_DIR": str(self.claude), "CODEX_HOME": str(self.codex),
               "REPO_INVENTORY_CONFIG": str(self.tmp / "inventory.json")}
        for patch in (mock.patch.dict(os.environ, env), mock.patch.object(uc, "SSH_CONFIG", self.tmp / "ssh.json")):
            patch.start()
            self.addCleanup(patch.stop)
        os.environ.pop("REPO_INVENTORY_ROOT", None)

    def repo(self, name: str, behind: int = 0) -> Path:
        """A checkout of its own bare origin, that many commits behind it (not fetched yet)."""
        origin, seed, work = (self.tmp / "origins" / f"{name}.git"), self.tmp / "seeds" / name, self.root / name
        origin.parent.mkdir(exist_ok=True)
        seed.parent.mkdir(exist_ok=True)
        subprocess.run(["git", "init", "-q", "--bare", str(origin)], check=True)
        subprocess.run(["git", "init", "-q", str(seed)], check=True)
        commit(seed, "a.txt", "one\n")
        g(seed, "remote", "add", "origin", str(origin))
        g(seed, "push", "-q", "origin", "main")
        subprocess.run(["git", "clone", "-q", str(origin), str(work)], check=True)
        for i in range(behind):
            commit(seed, "b.txt", f"{i}\n")
        g(seed, "push", "-q", "origin", "main")
        return work

    def tracked(self) -> Path:
        """A checkout that is behind and whose only change is a newer ticket, with a fake agent-flow."""
        work, seed, snapshot = self.repo("tracked"), self.tmp / "seeds" / "tracked", ".agent-flow/tickets.jsonl"
        (seed / ".agent-flow").mkdir()
        commit(seed, ".agent-flow/config.json", "{}")
        commit(seed, snapshot, '{"id": "t-a", "version": 1}\n')
        g(seed, "push", "-q", "origin", "main")
        g(work, "pull", "-q", "--ff-only")
        (work / snapshot).write_text('{"id": "t-a", "version": 2}\n', encoding="utf-8")
        commit(seed, snapshot, '{"id": "t-a", "version": 1}\n{"id": "t-b", "version": 1}\n')
        g(seed, "push", "-q", "origin", "main")
        fake = self.tmp / "agent_flow.py"
        fake.write_text(FAKE_AGENT_FLOW, encoding="utf-8")
        patch = mock.patch.dict(os.environ, {"FAST_FORWARD_AGENT_FLOW": json.dumps([sys.executable, str(fake)])})
        patch.start()
        self.addCleanup(patch.stop)
        return work

    def session(self, cwd, pid: int = PID, **more) -> None:
        record = {"pid": pid, "sessionId": "0a1b2c3d-1111", "cwd": str(cwd), "name": "widget-81", **more}
        (self.claude / "sessions" / f"{pid}.json").write_text(json.dumps(record), encoding="utf-8")

    def scan(self, running=None, roots=None) -> dict:
        with mock.patch.object(uc, "processes", return_value=running or {PID: "claude"}):
            return uc.scan(ri, ff, {**OPTIONS, "roots": roots or [str(self.root)]})

    def one(self, name: str, **kw) -> dict:
        rows = [r for r in self.scan(**kw)["rows"] if r["folder"] == name]
        self.assertEqual(len(rows), 1, rows)
        return rows[0]


class States(Base):  # AC-6
    def test_level_is_current_and_behind_is_safe(self):
        self.repo("level")
        self.repo("late", behind=2)
        rows = {r["folder"]: r for r in self.scan()["rows"]}
        self.assertEqual(rows["level"]["state"], uc.CURRENT)
        self.assertEqual((rows["late"]["state"], rows["late"]["actions"]), (uc.SAFE, ["ff"]))
        self.assertIn("2", rows["late"]["reason"])

    def test_ahead_diverged_and_overlap_need_a_person(self):
        commit(self.repo("ahead"), "c.txt", "local\n")
        commit(self.repo("diverged", behind=1), "c.txt", "local\n")
        overlap = self.repo("overlap", behind=1)
        (overlap / "b.txt").write_text("mine\n", encoding="utf-8")
        for r in self.scan()["rows"]:
            self.assertEqual(r["state"], uc.PERSON, r)
            self.assertTrue(r["reason"])

    def test_detached_head_is_never_current_or_safe(self):
        for name, behind in (("level", 0), ("late", 1)):
            g(self.repo(name, behind), "checkout", "-q", "--detach")
            r = self.one(name)
            self.assertEqual(r["state"], uc.PERSON)
            self.assertIn("detached HEAD", r["reason"])

    def test_unmerged_branch_is_never_current_or_safe(self):
        for name, behind in (("level", 0), ("late", 1)):
            work = self.repo(name, behind)
            g(work, "switch", "-q", "-c", "topic")
            commit(work, "t.txt", "topic\n")
            r = self.one(name)
            self.assertEqual(r["state"], uc.PERSON)
            self.assertIn("on topic", r["reason"])

    def test_merged_clean_branch_is_safe(self):
        g(self.repo("merged", behind=1), "switch", "-q", "-c", "topic")
        r = self.one("merged")
        self.assertEqual((r["state"], r["actions"]), (uc.SAFE, ["ff-ref", "switch"]))

    def test_merged_branch_says_when_the_default_is_checked_out_elsewhere(self):
        work = self.repo("held")
        g(work, "switch", "-q", "-c", "topic")
        g(work, "worktree", "add", "-q", str(self.tmp / "elsewhere"), "main")
        r = self.one("held")
        self.assertEqual(r["state"], uc.PERSON)
        self.assertIn("main is checked out in another worktree", r["reason"])
        self.assertNotIn("merged", r["reason"])

    def test_merged_branch_says_when_there_is_no_local_default_branch(self):
        work = self.repo("lone")
        g(work, "switch", "-q", "-c", "topic")
        g(work, "branch", "-q", "-D", "main")
        r = self.one("lone")
        self.assertEqual(r["state"], uc.PERSON)
        self.assertIn("on topic: no local main branch", r["reason"])

    def test_tags_that_exist_only_here_survive_the_fetch(self):
        for name, key, value in (("global-like", "fetch.pruneTags", "true"), ("remote", "remote.origin.pruneTags", "true"),
                                 ("refspec", "remote.origin.fetch", "+refs/tags/*:refs/tags/*")):
            work = self.repo(name, behind=1)
            g(work, "tag", "local-only")
            g(work, "config", "--add", key, value)
            state = self.one(name)["state"]
            self.assertEqual(g(work, "tag"), "local-only", name)
            self.assertEqual(state, uc.PERSON if name == "refspec" else uc.SAFE)

    def test_only_the_ticket_snapshot_changed_is_safe(self):
        work = self.tracked()
        before = fingerprint(work)
        r = self.one("tracked")
        self.assertEqual((r["state"], r["actions"]), (uc.SAFE, ["tracker-ff"]), r["reason"])
        self.assertEqual(fingerprint(work), before)

    def test_local_edits_are_mentioned_on_a_current_checkout(self):
        (self.repo("edited") / "a.txt").write_text("mine\n", encoding="utf-8")
        r = self.one("edited")
        self.assertEqual(r["state"], uc.CURRENT)
        self.assertIn("1 uncommitted change", r["reason"])

    def test_no_remote_or_another_remote_name(self):
        subprocess.run(["git", "init", "-q", str(self.root / "alone")], check=True)
        g(self.repo("renamed"), "remote", "rename", "origin", "upstream")
        self.assertEqual(self.one("alone")["state"], uc.PERSON)
        self.assertIn("upstream", self.one("renamed")["reason"])

    def test_a_fetch_that_would_write_local_branches_is_not_run(self):
        work = self.repo("mirror", behind=1)
        g(work, "switch", "-q", "-c", "topic")
        g(work, "config", "remote.origin.fetch", "+refs/heads/*:refs/heads/*")
        before = fingerprint(work)
        self.assertEqual(self.one("mirror")["state"], uc.PERSON)
        self.assertEqual(fingerprint(work), before)

    def test_unknown_action_needs_a_person(self):
        rec = {"fetch": {"ok": True}, "default": "main", "head_branch": "main"}
        self.assertEqual(uc.judge(rec, [{"action": "new-thing", "reason": "x"}])[0], uc.PERSON)

    def test_nothing_local_changes(self):
        repos = [self.repo("level"), self.repo("late", 1), self.repo("dirty", 1), self.repo("branch", 1)]
        (repos[2] / "a.txt").write_text("mine\n", encoding="utf-8")
        (repos[2] / "new.txt").write_text("untracked\n", encoding="utf-8")
        g(repos[3], "switch", "-q", "-c", "topic")
        before = [fingerprint(r) for r in repos]
        tracking = g(repos[1], "rev-parse", "origin/main")
        self.scan()
        self.assertEqual([fingerprint(r) for r in repos], before)
        self.assertNotEqual(g(repos[1], "rev-parse", "origin/main"), tracking)  # the fetch did run


class NotChecked(Base):  # AC-7
    def test_failed_fetch_is_not_checked(self):
        self.repo("fine")
        shutil.rmtree(self.tmp / "origins" / "fine.git", onerror=lambda f, p, e: (os.chmod(p, 0o700), f(p)))
        r = self.one("fine")
        self.assertEqual(r["state"], uc.NOT_CHECKED)
        self.assertIn("fetch failed", r["reason"])

    def test_login_failure_and_timeout_are_not_checked_even_when_level(self):
        level = {"default": "main", "head_branch": "main", "origin_sha": "a", "local_default_sha": "a"}
        for error in ("fatal: could not read Username", "git fetch timed out after 60s"):
            state, reason = uc.judge({**level, "fetch": {"ok": False, "error": error}},
                                     [{"action": "noop", "reason": "level"}])
            self.assertEqual(state, uc.NOT_CHECKED)
            self.assertIn(error, reason)
        self.assertEqual(uc.judge(level, [{"action": "noop", "reason": "level"}])[0], uc.NOT_CHECKED)

    def test_skipped_folder_keeps_the_peers_own_words(self):
        self.repo("fine")
        reason = "Отказано в доступе"
        real = ri.snapshot
        with mock.patch.object(ri, "snapshot", lambda *a, **k: {**real(*a, **k),
                                                                "skipped": [{"folder": "link", "reason": reason}]}):
            r = self.one("link")
        self.assertEqual((r["state"], r["reason"]), (uc.NOT_CHECKED, reason))

    def test_missing_or_empty_projects_folder(self):
        rows = self.scan(roots=[str(self.root), str(self.tmp / "nowhere")])["rows"]
        self.assertEqual([r["state"] for r in rows], [uc.NOT_CHECKED] * 2)


class Sessions(Base):  # AC-8
    def test_session_in_the_checkout_or_a_subfolder(self):
        work = self.repo("busy", behind=1)
        (work / "sub").mkdir()
        before = g(work, "rev-parse", "origin/main")
        for cwd in (work, work / "sub", str(work).replace("\\", "/")):
            self.session(cwd)
            r = self.one("busy")
            self.assertEqual(r["state"], uc.SKIPPED)
            self.assertIn("widget-81", r["reason"])
        self.assertEqual(g(work, "rev-parse", "origin/main"), before)  # not even fetched

    @unittest.skipUnless(os.name == "nt", "Windows paths ignore case")
    def test_path_case_does_not_matter(self):
        self.session(str(self.repo("busy")).upper())
        self.assertEqual(self.one("busy")["state"], uc.SKIPPED)

    def test_session_in_a_linked_worktree(self):
        work = self.repo("busy", behind=1)
        g(work, "worktree", "add", "-q", "-b", "topic", str(self.tmp / "elsewhere"))
        self.session(self.tmp / "elsewhere")
        self.assertEqual(self.one("busy")["state"], uc.SKIPPED)

    def test_ended_session_and_similar_folder_name_do_not_count(self):
        self.session(self.repo("busy"), pid=99)
        self.session(self.repo("busy-2"))
        self.assertEqual(self.one("busy")["state"], uc.CURRENT)

    def test_session_that_starts_during_the_check(self):
        work = self.repo("busy", behind=1)
        live = [([], []), ([{"agent": "Claude Code", "cwd": str(work), "name": "late"}], [])]
        with mock.patch.object(uc, "live_sessions", side_effect=live):
            rows = uc.scan(ri, ff, {**OPTIONS, "roots": [str(self.root)]})["rows"]
        self.assertEqual([r["state"] for r in rows], [uc.SKIPPED])

    def test_unreadable_record_or_process_list_means_not_checked(self):
        self.repo("fine")
        (self.claude / "sessions" / f"{PID}.json").write_text("{", encoding="utf-8")
        rows = self.scan()["rows"]
        self.assertEqual([(r["folder"], r["state"]) for r in rows], [(uc.WHOLE_PC, uc.NOT_CHECKED)])
        with mock.patch.object(uc.subprocess, "run", side_effect=OSError("no")), self.assertRaises(uc.SessionsUnknown):
            uc.processes()

    def test_recent_codex_log_counts_and_an_old_one_does_not(self):
        day = self.codex / "sessions" / "2026" / "01" / "02"
        day.mkdir(parents=True)
        for name in ("new", "old"):
            log = day / f"rollout-{name}.jsonl"
            head = {"type": "session_meta", "payload": {"id": name, "cwd": str(self.repo(name))}}
            log.write_text(json.dumps(head) + "\n", encoding="utf-8")
        past = time.time() - (uc.CODEX_MINUTES + 5) * 60
        os.utime(day / "rollout-old.jsonl", (past, past))
        rows = {r["folder"]: r["state"] for r in self.scan()["rows"]}
        self.assertEqual(rows, {"new": uc.SKIPPED, "old": uc.CURRENT})

    def test_other_agents_and_a_session_above_give_a_warning(self):
        self.repo("fine")
        self.session(self.root)
        report = self.scan(running={PID: "claude", 7: "grok"})
        self.assertEqual([r["state"] for r in report["rows"]], [uc.CURRENT])
        self.assertTrue(any("grok" in w for w in report["warnings"]))
        self.assertTrue(any("above several checkouts" in w for w in report["warnings"]))

    def test_the_real_process_list_has_this_process(self):
        self.assertIn(os.getpid(), uc.processes())


def claim(work: Path, ticket: str = "t-9", minutes: float | None = 30, where: str = "db", owner: str = "agent:x") -> None:
    """Write a claim that runs out in that many minutes, as agent-flow does. None: a ticket without a claim."""
    folder, end = work / ".agent-flow", None if minutes is None else time.time() + minutes * 60
    folder.mkdir(exist_ok=True)
    if where == "db":
        with contextlib.closing(sqlite3.connect(folder / "flow.db")) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS tickets (id TEXT PRIMARY KEY, owner TEXT, lease_until INTEGER)")
            db.execute("INSERT OR REPLACE INTO tickets VALUES (?, ?, ?)", (ticket, owner, end and int(end * 1000)))
    else:
        text = end and time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(end))
        with open(folder / "tickets.jsonl", "a", encoding="utf-8") as out:
            out.write(json.dumps({"id": ticket, "version": 1, "owner": owner, "lease_until": text}) + "\n")


class Claims(Base):
    """A session can hold a ticket of one checkout while it runs in another folder."""

    def test_a_live_claim_is_skipped_and_not_fetched(self):
        for where in ("db", "snapshot"):
            with self.subTest(where):
                work = self.repo(where, behind=1)
                before = g(work, "rev-parse", "origin/main")
                claim(work, where=where)
                r = self.one(where)
                self.assertEqual(r["state"], uc.SKIPPED)
                self.assertIn("t-9 by agent:x", r["reason"])
                self.assertEqual(g(work, "rev-parse", "origin/main"), before)

    def test_an_expired_claim_and_a_free_ticket_do_not_count(self):
        for name, minutes in (("expired", -1), ("free", None)):
            for where in ("db", "snapshot"):
                with self.subTest((name, where)):
                    work = self.repo(f"{name}-{where}", behind=1)
                    claim(work, minutes=minutes, where=where)
                    self.assertEqual(self.one(work.name)["state"], uc.SAFE)

    def test_the_database_is_newer_than_the_snapshot(self):
        released, taken = self.repo("released", behind=1), self.repo("taken", behind=1)
        claim(released, where="snapshot")
        claim(released, minutes=None)
        claim(taken, minutes=None, where="snapshot")
        claim(taken)
        self.assertEqual(self.one("released")["state"], uc.SAFE)
        self.assertEqual(self.one("taken")["state"], uc.SKIPPED)

    def test_a_claim_that_starts_during_the_check(self):
        work, real = self.repo("late", behind=1), ff.fetch_all

        def fetch_all(*args):
            claim(work)
            return real(*args)
        with mock.patch.object(ff, "fetch_all", fetch_all):
            self.assertEqual(self.one("late")["state"], uc.SKIPPED)

    def test_a_claim_that_runs_out_during_the_check_still_has_a_row(self):
        self.repo("late", behind=1)
        with mock.patch.object(uc, "claimed", side_effect=["a ticket is claimed here: t-9 by agent:x", None]):
            self.assertEqual(self.one("late")["state"], uc.SKIPPED)

    def test_an_unreadable_tracker_is_never_safe(self):
        for name, behind, state in (("late", 1, uc.PERSON), ("level", 0, uc.CURRENT)):
            folder = self.repo(name, behind) / ".agent-flow"
            folder.mkdir()
            (folder / "flow.db").write_text("not a database, but long enough to be read as one", encoding="utf-8")
            r = self.one(name)
            self.assertEqual(r["state"], state, r)
            self.assertEqual("tracker can't be read" in r["reason"], state == uc.PERSON)


def local_python(shell=None):
    """A launch() that plays the peer: it runs the ssh command line on this PC instead."""
    real = uc.launch

    def run(argv, stdin, timeout, kill):
        if argv[0] != "ssh":
            return real(argv, stdin, timeout, kill)
        if shell:
            return real([*shell, argv[-1]], stdin, timeout, kill)
        return real([sys.executable, "-I", "-B", "-"], stdin, timeout, kill)
    return run


class Peers(Base):
    def config(self, hosts=("peer",), **inventory) -> None:
        roots = [str(self.root)]
        data = {"self": "me", "local_roots": roots,
                "hosts": {"me": {"ssh": "me", "roots": roots}, **{h: {"ssh": h, "roots": roots} for h in hosts}}}
        (self.tmp / "ssh.json").write_text(json.dumps(data), encoding="utf-8")
        (self.tmp / "inventory.json").write_text(json.dumps(inventory), encoding="utf-8")

    def main(self, *args, launch) -> tuple[int, str]:
        out = io.StringIO()
        with mock.patch.object(uc, "launch", launch), contextlib.redirect_stdout(out):
            code = uc.main(["check", *args])
        return code, out.getvalue()

    def test_failing_peers_are_named_and_the_others_still_shown(self):
        answers = {"down": (255, b"", b"ssh: connect to host down port 22: Connection timed out\r\n"),
                   "nopython": (9009, b"", b"'python' is not recognized\r\nas a command"),
                   "cut": (0, uc.BEGIN.encode() + b'{"schema": "upda', b""),
                   "noise": (0, b"Welcome", b""),
                   "forged": (0, (uc.BEGIN + json.dumps({"schema": uc.SCHEMA, "host": "x", "warnings": [], "rows": [
                       {"folder": "a", "state": "fine", "reason": "", "notes": [], "actions": []}]}) + uc.END).encode(), b"")}
        self.config([*answers, "slow"])
        self.repo("level")

        local = uc.launch

        def launch(argv, stdin, timeout, kill):
            if argv[0] != "ssh":
                return local(argv, stdin, timeout, kill)
            if argv[-2] == "slow":
                raise subprocess.TimeoutExpired("ssh", timeout)
            return answers[argv[-2]]
        code, text = self.main("--json", launch=launch)
        self.assertEqual(code, 1)
        pcs = {p["pc"]: p["rows"] for p in json.loads(text)["pcs"]}
        self.assertEqual([(r["folder"], r["state"]) for r in pcs["me"]], [("level", uc.CURRENT)])
        for name in (*answers, "slow"):
            self.assertEqual([(r["folder"], r["state"]) for r in pcs[name]], [(uc.WHOLE_PC, uc.NOT_CHECKED)], name)
        self.assertIn("unreachable", pcs["down"][0]["reason"])
        self.assertIn("timed out", pcs["down"][0]["reason"])
        self.assertIn("exit 9009", pcs["nopython"][0]["reason"])

    def test_the_peers_error_shows_behind_the_ssh_warning(self):
        warning = (b"** WARNING: connection is not using a post-quantum key exchange algorithm.\r\n"
                   b'** This session may be vulnerable to "store now, decrypt later" attacks.\r\n'
                   b"** The server may need to be upgraded. See https://openssh.com/pq.html\r\n")
        answers = {"denied": (1, b"", warning + b"Access is denied.\r\n"),
                   "silent": (1, b"", warning),
                   "other": (1, b"", b"** disk is full\r\n" + warning + b"post-quantum test failed\r\n"),
                   "noise": (0, b"Welcome", warning + b"python: broken\r\n")}
        self.config([*answers])
        self.repo("level")
        local = uc.launch

        def launch(argv, stdin, timeout, kill):
            return answers[argv[-2]] if argv[0] == "ssh" else local(argv, stdin, timeout, kill)
        reasons = {p["pc"]: p["rows"][0]["reason"] for p in json.loads(self.main("--json", launch=launch)[1])["pcs"]}
        self.assertTrue(reasons["denied"].endswith("(exit 1): Access is denied."), reasons["denied"])
        self.assertTrue(reasons["silent"].endswith("(exit 1): no message"), reasons["silent"])
        self.assertTrue(reasons["other"].endswith("(exit 1): ** disk is full post-quantum test failed"), reasons["other"])
        self.assertTrue(reasons["noise"].endswith(": python: broken"), reasons["noise"])

    def test_the_program_runs_from_stdin_and_one_pc_is_shown_once(self):
        self.config()
        # The fake peer answers with this PC's host name. It gets its own folder: two fetches in one checkout collide.
        path = self.tmp / "ssh.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["hosts"]["peer"]["roots"] = [str(self.tmp / "peer-src")]
        path.write_text(json.dumps(data), encoding="utf-8")
        self.repo("late", behind=1)
        code, text = self.main(launch=local_python())
        self.assertEqual(code, 1)
        self.assertEqual(text.count("| late |"), 1)
        self.assertNotIn("peer-src", text)
        self.assertIn("also configured as peer", text)
        self.assertIn("| safe to update |", text)
        self.assertIn("Nothing was updated.", text)

    def test_all_current_exits_zero(self):
        self.config(hosts=())
        self.repo("level")
        self.assertEqual(self.main(launch=uc.launch)[0], 0)

    @unittest.skipUnless(os.name == "nt", "cmd.exe and Windows PowerShell")
    def test_quoted_python_path_in_both_windows_shells(self):
        python = self.tmp / "My Python's" / "py.cmd"
        python.parent.mkdir()
        python.write_text(f'@"{sys.executable}" %*\n', encoding="utf-8")
        command = uc.remote_command(f'"{python}"')
        stdin = b"import sys\nprint('ran', sys.flags.isolated)\n"
        for shell in (["cmd.exe", "/c"], ["powershell", "-NoProfile", "-Command"]):
            status, out, err = uc.launch([*shell, command], stdin, 60, ff._kill_tree)
            self.assertEqual((status, out.split()), (0, [b"ran", b"1"]), (shell[0], err))

    def test_plain_interpreters_are_left_as_they_are(self):
        for python in ("python", "py -3", "python3", '"/opt/my python/bin/python3"'):
            self.assertEqual(uc.remote_command(python), f"{python} -I -B -")


class Applying(Base):
    """check --plan-out, then apply. Every PC runs in this process, with its own host name and a fixed process list."""

    def setUp(self):
        super().setUp()
        home, self.where, self.answers, self.running = self.tmp / "home", threading.local(), {}, {PID: "claude"}
        self.one_at_a_time = threading.Lock()  # here all PCs share one copy of fast_forward.py
        home.mkdir()
        self.plan = self.tmp / "plan.json"
        self.pcs(me=self.root)
        for patch in (mock.patch.dict(os.environ, {"HOME": str(home), "USERPROFILE": str(home)}),
                      mock.patch.object(uc, "launch", self.launch),
                      mock.patch.object(uc, "sources", lambda: CODE),
                      mock.patch.object(uc, "processes", lambda: self.running),
                      mock.patch.object(uc, "this_host", lambda: self.where.name)):
            patch.start()
            self.addCleanup(patch.stop)

    def pcs(self, **roots) -> None:
        hosts = {name: {"ssh": name, "roots": [str(root)]} for name, root in roots.items()}
        (self.tmp / "ssh.json").write_text(json.dumps({"self": "me", "hosts": hosts}), encoding="utf-8")

    def launch(self, argv, stdin, timeout, kill):
        self.where.name = argv[-2] if argv[0] == "ssh" else "me"
        options = json.loads(base64.b64decode(stdin.split(b"'")[1]))["options"]
        kind = "apply" if "apply" in options else "again" if "only" in options else "check"
        if (self.where.name, kind) in self.answers:
            answer = self.answers[self.where.name, kind](options)
            if isinstance(answer, tuple):
                return answer
        else:
            with self.one_at_a_time:
                answer = uc.work(ri, ff, options)
        return 0, (uc.BEGIN + json.dumps(answer) + uc.END).encode(), b""

    def main(self, *args) -> tuple[int, dict]:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = uc.main([*args, "--json"])
        return code, {"error": out.getvalue()} if code == 2 else json.loads(out.getvalue())

    def check(self, *args) -> str:
        return self.main("check", "--plan-out", str(self.plan), *args)[1]["approval_code"]

    def apply(self, code: str, *args) -> tuple[int, dict]:
        """(exit code, {"pc:folder": (result, reason)})"""
        status, data = self.main("apply", "--plan", str(self.plan), "--approve", code, *args)
        self.assertNotEqual(status, 2, data)
        return status, {f"{pc['pc']}:{r['folder']}": (r["result"], r["reason"]) for pc in data["pcs"] for r in pc["rows"]}

    def level(self, work: Path) -> bool:
        return g(work, "rev-parse", "main") == g(self.tmp / "origins" / f"{work.name}.git", "rev-parse", "main")

    def assert_left(self, code: str, work: Path, why: str) -> None:
        before = fingerprint(work)
        status, rows = self.apply(code)
        result, reason = rows[f"me:{work.name}"]
        self.assertEqual((status, result), (1, uc.LEFT), reason)
        self.assertIn(why, reason)
        self.assertEqual(fingerprint(work), before)

    def after_first_update(self, then):
        """Run then() once, right after the first checkout was updated."""
        real, calls = ff.apply_plan, []

        def run(plan, backup):
            receipt = real(plan, backup)
            calls.append(1)
            if len(calls) == 1:
                then()
            return receipt
        return mock.patch.object(ff, "apply_plan", run)


class ApplyPlan(Applying):  # AC-9
    def test_the_approved_rows_are_updated(self):
        late, merged, level = self.repo("late", behind=2), self.repo("merged", behind=1), self.repo("level")
        g(merged, "switch", "-q", "-c", "topic")
        status, rows = self.apply(self.check())
        self.assertEqual((status, {k: v[0] for k, v in rows.items()}),
                         (0, {"me:late": uc.UPDATED, "me:merged": uc.UPDATED}), rows)
        for work in (late, merged, level):
            self.assertEqual(g(work, "branch", "--show-current"), "main")
            self.assertTrue(self.level(work))
        self.assertEqual(g(merged, "rev-parse", "topic"), g(merged, "rev-parse", "main~1"))  # the branch is kept

    def test_the_program_applies_from_stdin(self):
        work = self.repo("late", behind=1)
        fixed = CODE["update_checkouts"].replace('if __name__ == "__main__":',
                                                 f'def processes():\n    return {{{PID}: "claude"}}\n\n\nif __name__ == "":')
        self.assertNotEqual(fixed, CODE["update_checkouts"])
        with mock.patch.object(uc, "launch", REAL_LAUNCH), \
                mock.patch.object(uc, "sources", lambda: {**CODE, "update_checkouts": fixed}):
            status, rows = self.apply(self.check())
        self.assertEqual((status, rows["me:late"][0]), (0, uc.UPDATED), rows)
        self.assertTrue(self.level(work))

    def test_the_plan_table_names_commits_backup_and_code(self):
        work = self.repo("late", behind=1)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            uc.main(["check", "--plan-out", str(self.plan)])
        text = out.getvalue()
        code = uc.approval_code(json.loads(self.plan.read_text(encoding="utf-8")))
        for part in (g(work, "rev-parse", "main")[:7] + " -> " + g(work, "rev-parse", "origin/main")[:7],
                     uc.BACKUPS, f"Approval code: {code}", "| ff |", "Nothing was updated."):
            self.assertIn(part, text)

    def test_no_plan_an_edited_plan_or_another_code_runs_nothing(self):
        work = self.repo("late", behind=1)
        code = self.check()
        before = fingerprint(work)
        original = self.plan.read_text(encoding="utf-8")
        edited = json.loads(original)
        edited["pcs"][0]["rows"][0]["backup"] = str(self.tmp)
        for text, given in ((original, "0" * 12), (json.dumps(edited), code), ("{", code), ("[]", code),
                            (json.dumps({"schema": "fast-forward-plan"}), code)):
            self.plan.write_text(text, encoding="utf-8")
            status, data = self.main("apply", "--plan", str(self.plan), "--approve", given)
            self.assertEqual(status, 2, data)
        self.plan.unlink()
        self.assertEqual(self.main("apply", "--plan", str(self.plan), "--approve", code)[0], 2)
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            uc.main(["apply", "--plan", str(self.plan)])
        self.assertEqual(fingerprint(work), before)

    def test_only_selected_rows_run(self):
        one, two = self.repo("one", behind=1), self.repo("two", behind=1)
        code, before = self.check(), fingerprint(two)
        status, rows = self.apply(code, "--only", "me:one")
        self.assertEqual((status, rows["me:one"][0], rows["me:two"]), (0, uc.UPDATED, (uc.LEFT, "not selected")))
        self.assertTrue(self.level(one))
        self.assertEqual(fingerprint(two), before)
        self.assertEqual(self.main("apply", "--plan", str(self.plan), "--approve", code, "--only", "me:three")[0], 2)

    def test_two_checkouts_with_one_name_need_the_path(self):
        first = self.repo("widget", behind=1)
        self.root = self.tmp / "other"
        self.root.mkdir()
        shutil.copytree(first, self.root / "widget")
        second, roots = self.root / "widget", [str(self.tmp / "src"), str(self.root)]
        (self.tmp / "ssh.json").write_text(json.dumps({"self": "me", "local_roots": roots}), encoding="utf-8")
        code, before = self.check(), [fingerprint(first), fingerprint(second)]
        status, data = self.main("apply", "--plan", str(self.plan), "--approve", code, "--only", "me:widget")
        self.assertEqual(status, 2)
        self.assertIn("fits several rows", data["error"])
        self.assertEqual([fingerprint(first), fingerprint(second)], before)
        path = next(r["path"] for r in json.loads(self.plan.read_text(encoding="utf-8"))["pcs"][0]["rows"]
                    if uc.place(r["path"]) == uc.place(second))
        self.main("apply", "--plan", str(self.plan), "--approve", code, "--only", f"me:{path}")
        self.assertEqual((self.level(first), self.level(second)), (False, True))

    def test_names_that_differ_only_in_case_are_two_rows(self):
        plan = {"pcs": [{"pc": "me", "rows": [{"folder": n, "path": f"/src/{n}"} for n in ("App", "app")]}]}
        self.assertEqual(uc.choose(plan, []), {"me": {"/src/App", "/src/app"}})
        self.assertEqual(uc.choose(plan, ["me:app"]), {"me": {"/src/app"}})
        with self.assertRaises(uc.UsageError):
            uc.choose(plan, ["me:APP"])

    def test_the_last_evidence_read_uses_the_limit_of_the_check(self):
        self.repo("late", behind=1)
        code, given, real = self.check("--timeout", "240"), [], ff.inventory_repo

        def inventory(path, timeout=60, *rest):
            given.append(timeout)
            return real(path, timeout, *rest)
        with mock.patch.object(ff, "inventory_repo", inventory):
            self.assertEqual(self.apply(code)[1]["me:late"][0], uc.UPDATED)
        self.assertEqual(set(given), {240})

    def test_a_plan_never_rests_on_a_pull_request_lookup(self):
        self.repo("late", behind=1)
        self.assertEqual(self.main("check", "--plan-out", str(self.plan), "--gh")[0], 2)
        self.assertFalse(self.plan.exists())

    def test_another_pc_behind_the_same_name_is_refused(self):
        work = self.repo("late", behind=1)
        code = self.check()
        with mock.patch.object(uc, "this_host", lambda: "someone-else"):
            self.assert_left(code, work, "not the PC")

    def test_a_row_that_changed_is_left_alone(self):
        def new_commit(work):
            commit(work, "c.txt", "local\n")

        def new_branch(work):
            g(work, "switch", "-q", "-c", "topic")

        def origin_moved(work):
            seed = self.tmp / "seeds" / work.name
            commit(seed, "d.txt", "later\n")
            g(seed, "push", "-q", "origin", "main")
            g(work, "fetch", "-q", "origin")

        def edited_file(work):
            (work / "a.txt").write_text("mine\n", encoding="utf-8")

        def configured(work):
            g(work, "config", "alias.x", "status")
        for change, key in ((new_commit, "head_sha"), (new_branch, "head_branch"), (origin_moved, "origin_sha"),
                            (edited_file, "tracked"), (configured, "config_digest")):
            with self.subTest(change.__name__):
                work = self.repo(change.__name__, behind=1)
                code = self.check()
                change(work)
                self.assert_left(code, work, key)

    def test_a_colliding_file_that_changed_is_left_alone(self):
        work = self.repo("collide", behind=1)
        (work / "b.txt").write_text("0\n", encoding="utf-8")
        code = self.check()
        (work / "b.txt").write_text("mine\n", encoding="utf-8")
        self.assert_left(code, work, "collisions")


class ApplySessions(Applying):  # AC-8
    def test_a_session_that_started_after_the_plan(self):
        for name in ("checkout", "subfolder", "worktree", "parent"):
            with self.subTest(name):
                work = self.repo(name, behind=1)
                code = self.check()
                cwd = {"checkout": work, "subfolder": work / "sub", "parent": self.root,
                       "worktree": self.tmp / f"{name}-linked"}[name]
                if name == "worktree":
                    g(work, "worktree", "add", "-q", "-b", "topic", str(cwd))
                self.session(cwd)
                self.assert_left(code, work, "sessions in its parent folders" if name == "parent" else "widget-81")
                (self.claude / "sessions" / f"{PID}.json").unlink()

    def test_a_session_that_starts_during_the_last_evidence_read(self):
        work = self.repo("late", behind=1)
        code, real, reads = self.check(), ff.inventory_repo, []

        def inventory(*args):
            reads.append(1)
            if len(reads) == 2:  # the first read belongs to this script, the second to apply_plan
                self.session(work)
            return real(*args)
        with mock.patch.object(ff, "inventory_repo", inventory):
            self.assert_left(code, work, "widget-81")

    def test_a_session_that_starts_during_a_ticket_import(self):
        work = self.tracked()
        code, real, head = self.check(), ff.flow, g(work, "rev-parse", "HEAD")

        def flow(home, cwd, *args, **kw):
            real(home, cwd, *args, **kw)
            if args[:2] == ("import", "origin.jsonl") and home == work:
                self.session(work)
        with mock.patch.object(ff, "flow", flow):
            result, reason = self.apply(code)[1]["me:tracked"]
        self.assertEqual((result, g(work, "rev-parse", "HEAD")), (uc.FAILED, head), reason)
        self.assertIn("stopped before the merge", reason)
        tickets = [json.loads(x) for x in (work / ".agent-flow/tickets.jsonl").read_text().splitlines()]
        self.assertIn(("t-a", 2), {(x["id"], x["version"]) for x in tickets})

    def test_a_ticket_that_was_claimed_after_the_plan(self):
        work = self.repo("late", behind=1)
        (work / ".git/info/exclude").write_text(".agent-flow/\n", encoding="utf-8")
        code = self.check()
        claim(work)
        with mock.patch.object(ff, "fetch_all", side_effect=AssertionError("fetched")):
            self.assert_left(code, work, "t-9 by agent:x")

    def test_a_ticket_that_is_claimed_during_the_last_evidence_read(self):
        work = self.repo("late", behind=1)
        (work / ".git/info/exclude").write_text(".agent-flow/\n", encoding="utf-8")
        code, real, reads = self.check(), ff.inventory_repo, []

        def inventory(*args):
            reads.append(1)
            if len(reads) == 2:
                claim(work)
            return real(*args)
        with mock.patch.object(ff, "inventory_repo", inventory):
            result, reason = self.apply(code)[1]["me:late"]
        self.assertEqual(result, uc.LEFT, reason)
        self.assertIn("t-9 by agent:x", reason)
        self.assertFalse(self.level(work))

    def test_a_claim_from_another_pc_does_not_stop_a_ticket_import(self):
        self.tracked()
        seed, self.where.name = self.tmp / "seeds" / "tracked", "me"
        claim(seed, "t-far", where="snapshot")
        g(seed, "commit", "-qam", "claim on another PC")
        g(seed, "push", "-q", "origin", "main")
        self.assertEqual(self.apply(self.check())[1]["me:tracked"][0], uc.UPDATED)
        self.assertEqual(self.one("tracked")["state"], uc.SKIPPED)  # from now on it counts here too

    def test_a_second_session_in_the_same_parent_folder(self):
        work = self.repo("late", behind=1)
        self.session(self.root)
        code = self.check()
        self.running = {PID: "claude", PID + 1: "claude"}
        self.session(self.root, pid=PID + 1, sessionId="another")
        self.assert_left(code, work, "sessions in its parent folders")

    def test_an_agent_without_a_folder_that_started_after_the_plan(self):
        work = self.repo("late", behind=1)
        code = self.check()
        self.running = {PID: "claude", 7: "grok"}
        self.assert_left(code, work, "without a record of their folder")

    def test_warnings_that_the_owner_saw_do_not_block(self):
        self.repo("late", behind=1)
        self.running = {PID: "claude", 7: "grok"}
        self.session(self.root)
        self.assertEqual(self.apply(self.check())[1]["me:late"][0], uc.UPDATED)

    def test_unknown_sessions_block(self):
        work = self.repo("late", behind=1)
        code = self.check()
        (self.claude / "sessions" / f"{PID}.json").write_text("{", encoding="utf-8")
        self.assert_left(code, work, "can't be read")

    def test_a_session_that_starts_between_two_checkouts(self):
        self.repo("a-first", behind=1)
        second = self.repo("b-second", behind=1)
        code, before = self.check(), fingerprint(second)
        with self.after_first_update(lambda: self.session(second)):
            rows = self.apply(code)[1]
        self.assertEqual((rows["me:a-first"][0], rows["me:b-second"][0]), (uc.UPDATED, uc.LEFT), rows)
        self.assertEqual(fingerprint(second), before)


class ApplyReport(Applying):  # AC-10
    def test_every_pc_is_reported(self):
        self.root = self.tmp / "peer"
        self.root.mkdir()
        far = self.repo("far", behind=1)
        self.root = self.tmp / "src"
        near = self.repo("near", behind=1)
        self.repo("busy", behind=1)
        self.session(self.root / "busy")
        self.pcs(me=self.root, peer=self.tmp / "peer", down=self.tmp)
        self.answers["down", "check"] = lambda _: (255, b"", b"connect: timed out")
        status, rows = self.apply(self.check())
        self.assertEqual({k: v[0] for k, v in rows.items()}, {
            "me:near": uc.UPDATED, "me:busy": uc.LEFT, "peer:far": uc.UPDATED, f"down:{uc.WHOLE_PC}": uc.UNCHECKED}, rows)
        self.assertIn("timed out", rows[f"down:{uc.WHOLE_PC}"][1])
        self.assertTrue(self.level(far) and self.level(near))

    def test_origin_that_moves_on_is_still_an_update_and_says_so(self):
        work, seed = self.repo("late", behind=1), self.tmp / "seeds" / "late"
        code, approved = self.check(), g(work, "rev-parse", "origin/main")

        def push():
            commit(seed, "d.txt", "later\n")
            g(seed, "push", "-q", "origin", "main")
        with self.after_first_update(push):
            result, reason = self.apply(code)[1]["me:late"]
        self.assertEqual((result, g(work, "rev-parse", "main")), (uc.UPDATED, approved))
        self.assertIn("origin has moved 1 commit", reason)

    def test_origin_that_was_rewritten_is_not_an_update(self):
        self.repo("late", behind=1)
        code, seed = self.check(), self.tmp / "seeds" / "late"

        def rewrite():
            g(seed, "reset", "-q", "--hard", "HEAD~1")
            commit(seed, "d.txt", "other\n")
            g(seed, "push", "-q", "--force", "origin", "main")
        with self.after_first_update(rewrite):
            result, reason = self.apply(code)[1]["me:late"]
        self.assertEqual(result, uc.FAILED)
        self.assertIn("needs a person now: main diverged", reason)

    def test_a_failure_after_files_were_moved_says_so(self):
        (self.repo("collide", behind=1) / "b.txt").write_text("0\n", encoding="utf-8")
        code = self.check()
        with mock.patch.object(ff, "merge_ff", side_effect=ff.GitError("no merge today")):
            result, reason = self.apply(code)[1]["me:collide"]
        self.assertEqual(result, uc.FAILED)
        self.assertIn("1 untracked file(s) were moved to the backup folder", reason)

    def test_nothing_starts_after_the_time_for_a_pc(self):
        work = self.repo("late", behind=1)
        code, before = self.check(), fingerprint(work)
        self.assertIn("not started", self.apply(code, "--pc-timeout", "0")[1]["me:late"][1])
        self.assertEqual(fingerprint(work), before)

    def test_a_malformed_answer_costs_only_that_pc(self):
        near = self.repo("near", behind=1)
        self.pcs(me=self.root, peer=self.tmp)
        good = {"folder": "x", "path": "/x", "state": uc.SAFE, "reason": "r", "notes": [], "actions": ["ff"]}
        for bad in (good, {**good, "approve": {"entry": {}}}, {**good, "state": uc.CURRENT, "facts": {"local_default_sha": 5}}):
            self.answers["peer", "check"] = lambda _, bad=bad: {"schema": uc.SCHEMA, "host": "peer", "warnings": [],
                                                                "rows": [bad]}
            code = self.check()
            pcs = {p["pc"]: p for p in json.loads(self.plan.read_text(encoding="utf-8"))["pcs"]}
            self.assertEqual((pcs["peer"]["rows"], pcs["peer"]["others"][0]["state"]), ([], uc.NOT_CHECKED))
        self.assertEqual(self.apply(code)[1]["me:near"][0], uc.UPDATED)
        self.assertTrue(self.level(near))

    def test_a_peer_cannot_rename_its_row_in_the_plan(self):
        r = {**uc.row("x", "/x", uc.SAFE, "r"), "approve": {"entry": {}, "backup": "b", "above": [], "folder": "y\n| z |"}}
        plan = uc.make_plan([{"pc": "peer", "host": "peer", "rows": [r]}], OPTIONS)
        self.assertEqual(plan["pcs"][0]["rows"][0]["folder"], "x")

    def test_a_pc_that_stops_answering_may_have_changed(self):
        def lost(_):
            raise subprocess.TimeoutExpired("ssh", 1)
        self.repo("late", behind=1)
        code = self.check()
        for answer in (lost, lambda _: (255, b"", b"closed"), lambda _: (0, uc.BEGIN.encode() + b"{", b""),
                       lambda _: {"schema": uc.APPLY_SCHEMA, "host": "me", "results": []}):
            self.answers["me", "apply"] = answer
            status, rows = self.apply(code)
            self.assertEqual((status, rows["me:late"][0]), (1, uc.UNCHECKED))
            self.assertIn("may have changed", rows["me:late"][1])

    def test_a_result_that_cannot_be_compared_is_unchecked(self):
        work = self.repo("late", behind=1)
        code = self.check()
        with self.after_first_update(lambda: self.session(work)):
            result, reason = self.apply(code)[1]["me:late"]
        self.assertEqual(result, uc.UNCHECKED)
        self.assertIn("not compared again", reason)

    def test_success_that_the_fresh_check_contradicts_is_a_failure(self):
        self.repo("late", behind=1)
        code = self.check()
        self.answers["me", "apply"] = lambda o: {"schema": uc.APPLY_SCHEMA, "host": "me", "results": [
            {"path": o["apply"][0]["path"], "result": "ok", "reason": "ff"}]}
        self.assertEqual(self.apply(code)[1]["me:late"][0], uc.FAILED)

    def test_a_switch_that_fails_halfway_says_what_moved(self):
        g(self.repo("merged", behind=1), "switch", "-q", "-c", "topic")
        code, real = self.check(), ff.git

        def git(repo, *args, **kw):
            if args[0] == "switch":
                raise ff.GitError("no switch today")
            return real(repo, *args, **kw)
        with mock.patch.object(ff, "git", git):
            status, rows = self.apply(code)
        self.assertEqual((status, rows["me:merged"][0]), (1, uc.FAILED), rows)
        self.assertIn("no switch today; main moved from", rows["me:merged"][1])

    def test_a_changed_git_configuration_stops_the_rest_of_that_pc(self):
        self.repo("a-first", behind=1)
        second, real = self.repo("b-second", behind=1), ff.execute
        code, before = self.check(), fingerprint(second)

        def execute(row, now, top, *rest):
            result = real(row, now, top, *rest)
            g(top, "config", "alias.x", "status")
            return result
        with mock.patch.object(ff, "execute", execute):
            rows = self.apply(code)[1]
        self.assertEqual((rows["me:a-first"][0], rows["me:b-second"][0]), (uc.FAILED, uc.LEFT), rows)
        self.assertIn("rest of this PC was stopped", rows["me:b-second"][1])
        self.assertEqual(fingerprint(second), before)

    def test_backups_and_receipts(self):
        tracked, collide = self.tracked(), self.repo("collide", behind=1)
        (collide / "b.txt").write_text("0\n", encoding="utf-8")
        code = self.check()
        backups = {r["folder"]: Path(r["backup"])
                   for r in json.loads(self.plan.read_text(encoding="utf-8"))["pcs"][0]["rows"]}
        self.assertFalse(any(b.exists() for b in backups.values()))
        status, rows = self.apply(code)
        self.assertEqual((status, {v[0] for v in rows.values()}), (0, {uc.UPDATED}), rows)
        self.assertEqual([p.read_text() for p in backups["collide"].rglob("b.txt")], ["0\n"])
        self.assertEqual([p.read_text() for p in backups["tracked"].rglob("tickets.jsonl")],
                         ['{"id": "t-a", "version": 2}\n'])
        tickets = [json.loads(x) for x in (tracked / ".agent-flow/tickets.jsonl").read_text().splitlines()]
        self.assertEqual({(x["id"], x["version"]) for x in tickets}, {("t-a", 2), ("t-b", 1)})
        for folder in backups.values():
            receipt = json.loads(next(folder.glob("receipt-*.json")).read_text(encoding="utf-8"))
            self.assertTrue(receipt["undo"])


class NeverChanged(Applying):  # AC-11
    def unsafe(self) -> list[Path]:
        works = {n: self.repo(n, behind) for n, behind in (("ahead", 0), ("diverged", 1), ("overlap", 1), ("detached", 1),
                                                           ("unmerged", 0), ("unmerged-late", 1))}
        for name in ("ahead", "diverged"):
            commit(works[name], "c.txt", "local\n")
        (works["overlap"] / "b.txt").write_text("mine\n", encoding="utf-8")
        g(works["detached"], "checkout", "-q", "--detach")
        for name in ("unmerged", "unmerged-late"):
            g(works[name], "switch", "-q", "-c", "topic")
            commit(works[name], "t.txt", "topic\n")
        return list(works.values())

    def test_they_are_not_in_the_plan_and_stay_as_they_are(self):
        works = self.unsafe()
        safe = self.repo("safe", behind=1)
        before = [fingerprint(w) for w in works]
        rows = self.apply(self.check())[1]
        self.assertEqual({k: v[0] for k, v in rows.items()}, {"me:safe": uc.UPDATED})
        self.assertTrue(self.level(safe))
        self.assertEqual([fingerprint(w) for w in works], before)

    def test_a_plan_that_names_them_anyway_is_refused(self):
        works = self.unsafe()
        self.where.name = "me"
        self.scan()  # fetches
        before = [fingerprint(w) for w in works]
        for work in works:
            entry = json.loads(json.dumps(ff.build_plan([ff.inventory_repo(work)])["repos"][0]))
            for actions in (entry["rows"], [{"action": "ff", "reason": "x"}],
                            [{"action": "ff-ref", "reason": "x"}, {"action": "switch", "reason": "x"}]):
                item = {"path": str(work), "backup": str(self.tmp / "b"), "above": [], "entry": {**entry, "rows": actions}}
                out = uc.apply_rows(ff, {**OPTIONS, "apply": [item], "host": "me", "session_warnings": [],
                                         "budget": 60})
                self.assertEqual(out["results"][0]["result"], "refused", (work.name, actions))
                self.assertIn("not safe to update", out["results"][0]["reason"])
        self.assertEqual([fingerprint(w) for w in works], before)


class Helper(unittest.TestCase):
    """The fast_forward.py that was found can be older than this script."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.old = CODE["fast_forward"].replace("WRITE_TIMEOUT", "OLD_TIMEOUT")
        self.assertNotEqual(self.old, CODE["fast_forward"])

    def put(self, folder: Path, name: str, text: str) -> Path:
        (folder / "scripts").mkdir(parents=True)
        (folder / "scripts" / name).write_text(text, encoding="utf-8")
        return folder / "scripts" / name

    def run_installed(self, *args, pcs=({"pc": "peer", "ssh": "peer", "roots": ["src"], "python": None},)):
        """Run a copy of this skill that is installed as a plugin, with a home folder of its own. Contacting a PC fails."""
        script = self.market / "cross-pc/0.9.4/skills/update-checkouts/scripts/update_checkouts.py"
        spec = importlib.util.spec_from_file_location("installed", script)
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        err, launched = io.StringIO(), mock.Mock(side_effect=AssertionError("a PC was contacted"))
        with mock.patch.object(Path, "home", lambda: self.tmp / "home"), \
                mock.patch.object(module, "launch", launched), \
                mock.patch.object(module, "targets", return_value=list(pcs)), \
                contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
            status = module.main(list(args))
        launched.assert_not_called()
        return status, err.getvalue()

    def install(self) -> Path:
        self.market = self.tmp / "market"
        skills = self.market / "cross-pc/0.9.4/skills"
        self.put(skills / "update-checkouts", "update_checkouts.py", CODE["update_checkouts"])
        self.put(skills / "repo-inventory", "repo_inventory.py", CODE["repo_inventory"])
        return self.put(self.tmp / "home/.claude/skills/fast-forward", "fast_forward.py", self.old)

    def test_an_old_user_copy_is_refused_before_any_pc_is_contacted(self):
        used = self.install()
        for args in (("check",), ("apply", "--plan", str(self.tmp / "none.json"), "--approve", "x")):
            status, said = self.run_installed(*args)
            self.assertEqual(status, 2, said)
            self.assertIn(f"{used} is too old", said)
            self.assertIn("lacks WRITE_TIMEOUT", said)
            self.assertIn("git plugin", said)
            self.assertNotIn("Other copies", said)

    def test_the_message_says_which_of_several_copies_was_used(self):
        user = self.install()
        plugin = self.put(self.market / "git/0.5.9/skills/fast-forward", "fast_forward.py", self.old)
        status, said = self.run_installed("check")
        self.assertEqual(status, 2)
        self.assertIn(f"{plugin} is too old", said)
        self.assertIn(f"Other copies, not used: {user}.", said)

    def test_a_current_plugin_wins_over_an_old_user_copy(self):
        self.install()
        self.put(self.market / "git/0.5.9/skills/fast-forward", "fast_forward.py", self.old)
        self.put(self.market / "git/0.5.11/skills/fast-forward", "fast_forward.py", CODE["fast_forward"])
        self.assertEqual(self.run_installed("check", pcs=()), (0, ""))

    def test_the_list_of_needs_is_complete(self):
        used = set(re.findall(r"\bff\.([A-Za-z_]\w*)", CODE["update_checkouts"]))
        self.assertEqual(sorted(used), sorted(uc.FF_NEEDS))
        uc.require_current(ff)


class Targets(unittest.TestCase):
    def setUp(self):
        patch = mock.patch.dict(os.environ)
        patch.start()
        self.addCleanup(patch.stop)
        os.environ.pop("REPO_INVENTORY_ROOT", None)

    def test_each_pc_once_and_never_this_one_over_ssh(self):
        ssh = {"self": "me", "local_roots": ["x"], "hosts": {"me": {"ssh": "me"}, "lap": {"ssh": "u@Lap", "roots": ["r"]}},
               "peers": {"u@lap": {"roots": ["r"]}, "me": {}, "nas": {"roots": ["n"]}}}
        found = uc.targets(ssh, {"ssh_commands": {"lap": "x"}})
        self.assertEqual([(t["pc"], t["ssh"], t["roots"]) for t in found],
                         [("me", None, ["x"]), ("lap", "u@Lap", ["r"]), ("nas", "nas", ["n"])])

    def test_ssh_python_overrides_and_adds(self):
        found = uc.targets({"self": "me", "peers": {"lap": {"roots": ["r"]}}},
                           {"root": "here", "ssh_python": {"lap": "py -3", "nas": {"python": "python3", "root": "/src"}}})
        self.assertEqual([(t["pc"], t["roots"], t["python"]) for t in found],
                         [("me", ["here"], None), ("lap", ["r"], "py -3"), ("nas", ["/src"], "python3")])

    def test_a_pc_without_a_folder_is_not_checked(self):
        report = uc.check_pc(uc.targets({"peers": {"lap": {}}}, {})[1], CODE, OPTIONS, 1, None)
        self.assertEqual(report["rows"][0]["state"], uc.NOT_CHECKED)

    def test_bad_configuration_is_refused(self):
        for ssh, inv in (({"hosts": []}, {}), ({"peers": {"-oProxyCommand=x": {}}}, {}),
                         ({"peers": {"lap": {"roots": "r"}}}, {}), ({}, {"ssh_python": {"lap": ""}})):
            with self.assertRaises(uc.UsageError):
                uc.targets(ssh, inv)

    def test_text_from_a_peer_stays_in_its_cell(self):
        self.assertEqual(uc.clean("a\n| forged | row\x1b[0m"), "a / forged / row [0m")


if __name__ == "__main__":
    unittest.main()
