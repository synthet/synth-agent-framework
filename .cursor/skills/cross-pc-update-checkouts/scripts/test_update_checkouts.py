"""Tests for update_checkouts.py: temporary git repositories and fake peers. No network, no ssh, no real sessions."""
from __future__ import annotations

import contextlib
import hashlib
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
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
    Path(sys.argv[3]).write_text("".join(json.dumps(t) + "\\n" for t in tickets.values()))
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
        work, seed = self.repo("tracked"), self.tmp / "seeds" / "tracked"
        snapshot, mine = ".agent-flow/tickets.jsonl", '{"id": "t-a", "version": 2}\n'
        (seed / ".agent-flow").mkdir()
        commit(seed, ".agent-flow/config.json", "{}")
        commit(seed, snapshot, '{"id": "t-a", "version": 1}\n')
        g(seed, "push", "-q", "origin", "main")
        g(work, "pull", "-q", "--ff-only")
        (work / snapshot).write_text(mine, encoding="utf-8")
        commit(seed, snapshot, '{"id": "t-a", "version": 1}\n{"id": "t-b", "version": 1}\n')
        g(seed, "push", "-q", "origin", "main")
        fake = self.tmp / "agent_flow.py"
        fake.write_text(FAKE_AGENT_FLOW, encoding="utf-8")
        before = fingerprint(work)
        with mock.patch.dict(os.environ, {"FAST_FORWARD_AGENT_FLOW": json.dumps([sys.executable, str(fake)])}):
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
