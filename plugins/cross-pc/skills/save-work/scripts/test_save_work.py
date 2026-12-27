"""Tests for save_work.py on throwaway repositories. Needs git; no network."""
from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_spec = importlib.util.spec_from_file_location("save_work", Path(__file__).with_name("save_work.py"))
assert _spec is not None and _spec.loader is not None
sw = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sw)


def run(cwd, *args, data=None):
    r = subprocess.run(["git", "-C", str(cwd), *args], input=data, capture_output=True, check=False)
    if r.returncode:
        raise AssertionError(f"git {args}: {r.stderr.decode()}")
    return r.stdout.decode()


class Repo(unittest.TestCase):
    """origin (bare) and a clone with an unpushed branch, a branch origin already has in other commits, uncommitted
    and untracked files (one secret-looking, one ignored), a stash with an untracked file, and changed tracker lines."""

    AUTOCRLF = "false"

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="save-work-test-"))
        cfg = self.tmp / "gitconfig"
        cfg.write_text("[user]\n\tname = Test\n\temail = test@example.invalid\n[core]\n"
                       f"\tautocrlf = {self.AUTOCRLF}\n"
                       "[init]\n\tdefaultBranch = main\n", encoding="utf-8")
        env = {"GIT_CONFIG_GLOBAL": str(cfg), "GIT_CONFIG_NOSYSTEM": "1"}
        self._env = mock.patch.dict(os.environ, env)
        self._env.start()
        self.origin = self.tmp / "origin.git"
        run(self.tmp, "init", "-q", "--bare", "-b", "main", str(self.origin))
        self.work = self.tmp / "work"
        run(self.tmp, "clone", "-q", str(self.origin), str(self.work))
        w = self.work
        (w / "a.txt").write_text("one\n", encoding="utf-8")
        (w / ".gitignore").write_text("*.log\n", encoding="utf-8")
        (w / ".agent-flow").mkdir()
        (w / ".agent-flow" / "tickets.jsonl").write_text('{"id":"t1","status":"ready"}\n', encoding="utf-8")
        run(w, "add", "-A")
        run(w, "commit", "-q", "-m", "base")
        run(w, "push", "-q", "origin", "main")
        run(w, "remote", "set-head", "origin", "-a")
        # dup: the same change origin got on main
        run(w, "switch", "-q", "-c", "dup")
        (w / "b.txt").write_text("b\n", encoding="utf-8")
        run(w, "add", "b.txt")
        run(w, "commit", "-q", "-m", "add b")
        run(w, "switch", "-q", "main")
        (w / "d.txt").write_text("d\n", encoding="utf-8")
        run(w, "add", "d.txt")
        run(w, "commit", "-q", "-m", "other work on main")
        run(w, "cherry-pick", "dup")
        run(w, "push", "-q", "origin", "main")
        # feature: one commit nowhere else
        run(w, "switch", "-q", "-c", "feature")
        (w / "c.txt").write_text("feature\n", encoding="utf-8")
        run(w, "add", "c.txt")
        run(w, "commit", "-q", "-m", "feature work")
        run(w, "switch", "-q", "main")
        # a stash with a tracked change and an untracked file
        (w / "a.txt").write_text("stashed\n", encoding="utf-8")
        (w / "s.txt").write_text("stashed new\n", encoding="utf-8")
        run(w, "stash", "push", "-q", "-u", "-m", "parked")
        # uncommitted work
        (w / "a.txt").write_text("one\ntwo\n", encoding="utf-8")
        (w / "new.txt").write_text("new\n", encoding="utf-8")
        (w / "img.bin").write_bytes(bytes(range(256)))
        (w / ".env").write_text("TOKEN=x\n", encoding="utf-8")
        (w / "debug.log").write_text("ignored\n", encoding="utf-8")
        (w / ".agent-flow" / "tickets.jsonl").write_text(
            '{"id":"t1","status":"ready"}\n{"id":"t2","status":"backlog"}\n', encoding="utf-8")
        self.out = self.tmp / "share" / "unfinished"

    def tearDown(self):
        self._env.stop()
        sw.rmtree(self.tmp)

    def items(self, result):
        return {i["id"]: i for i in result["items"]}


class PushCheckAndSnapshot(unittest.TestCase):
    """One small repository with an uncommitted change, a new file and a new secret-looking file."""

    TOKEN = "gh" + "p_" + "A1b2" * 9
    HEADER = "-----BEGIN " + "PRIVATE KEY-----"

    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="save-work-test-", ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.tmp = Path(folder.name)
        cfg = self.tmp / "gitconfig"
        cfg.write_text("[user]\n\tname = Test\n\temail = test@example.invalid\n[core]\n\tautocrlf = false\n", encoding="utf-8")
        env = mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": str(cfg), "GIT_CONFIG_NOSYSTEM": "1"})
        env.start()
        self.addCleanup(env.stop)
        self.work = self.tmp / "work"
        run(self.tmp, "init", "-q", "-b", "trunk", str(self.work))
        for name in ("a.txt", "d.txt"):
            (self.work / name).write_text("one\n", encoding="utf-8")
        run(self.work, "add", "-A")
        run(self.work, "commit", "-q", "-m", "base")
        (self.work / "a.txt").write_text("two\n", encoding="utf-8")
        (self.work / "new.txt").write_text("new\n", encoding="utf-8")
        (self.work / "deploy.pem").write_text("ordinary words\n", encoding="utf-8")

    def commit(self, name, text, message="more"):
        (self.work / name).write_text(text, encoding="utf-8")
        run(self.work, "add", "-f", name)
        run(self.work, "commit", "-q", "-m", message, "--", name)

    def hits(self):
        return {(h["where"], h["path"]): h for h in sw.push_check(self.work)["hits"]}

    def cli(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = sw.main([*args, "--repo", str(self.work)])
        return code, out.getvalue()

    def test_finds_what_was_deleted_again_and_never_prints_it(self):
        run(self.work, "switch", "-q", "-c", "feature")
        self.commit("k.txt", f"x\ntoken {self.TOKEN}\n")
        run(self.work, "rm", "-q", "k.txt")
        run(self.work, "commit", "-q", "-m", "gone", "--", "k.txt")
        self.commit("t.rs", f'"{self.HEADER}"\n')
        self.commit("real.txt", self.HEADER + "\n" + "QUJD" * 16 + "\n", f"note {self.TOKEN}")
        run(self.work, "switch", "-q", "trunk")
        code, out = self.cli("push-check")
        self.assertEqual(code, 1)
        self.assertNotIn(self.TOKEN, out)
        found = self.hits()
        self.assertEqual(found["history", "k.txt"]["lines"], [2])
        self.assertIn("no key text after it", found["history", "t.rs"]["what"])
        self.assertIn("key text follows", found["history", "real.txt"]["what"])
        self.assertIn(("history", "commit message"), found)

    def test_finds_names_in_history_and_in_new_folders(self):
        self.commit("server.key", "ordinary words\n")
        (self.work / "new").mkdir()
        (self.work / "new" / "id_rsa").write_text("ordinary words\n", encoding="utf-8")
        found = self.hits()
        self.assertIn(("history", "server.key"), found)
        self.assertIn(("files", "new/id_rsa"), found)

    def test_a_check_that_did_not_finish_is_never_clean(self):
        with mock.patch.object(sw, "git", side_effect=sw.GitError("argument list too long")):
            self.assertEqual(self.cli("push-check")[0], 2)
        self.commit("second.txt", "2\n")
        shallow = self.tmp / "shallow"
        run(self.tmp, "clone", "-q", "--depth", "1", self.work.as_uri(), str(shallow))
        with self.assertRaises(sw.GitError):
            sw.push_check(shallow)
        blob = run(self.work, "rev-parse", "HEAD:a.txt").strip()
        path = self.work / ".git" / "objects" / blob[:2] / blob[2:]
        path.chmod(0o600)
        path.unlink()
        self.assertEqual(self.cli("push-check")[0], 2)

    def test_a_repository_without_commits_is_an_error_for_both(self):
        empty = self.tmp / "empty"
        run(self.tmp, "init", "-q", str(empty))
        (empty / "x").write_text("x", encoding="utf-8")
        for command in ("push-check", "snapshot"):
            out = io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                self.assertEqual(sw.main([command, "--repo", str(empty)]), 2)


    def test_every_pattern_starts_with_something_the_quick_look_knows(self):
        samples = [self.HEADER, self.TOKEN, "gith" + "ub_pat_" + "a" * 45, "s" + "k-ant-" + "a" * 30, "AK" + "IA" + "A" * 16,
                   "xo" + "xb-" + "1" * 12, "AI" + "za" + "a" * 35, *("gh" + c + "_" + "a" * 36 for c in "ousr")]
        for sample in samples:
            self.assertEqual(len(list(sw.credentials(f"x {sample}\n".encode()))), 1, sample[:4])

    def test_holds_new_changed_and_deleted_files_and_leaves_the_checkout_alone(self):
        (self.work / "d.txt").unlink()
        (self.work / "staged.txt").write_text("s\n", encoding="utf-8")
        run(self.work, "add", "staged.txt")
        before = sw.state(self.work), (self.work / ".git" / "config").read_bytes()
        r = sw.snapshot(self.work, [], [], "wip: x")
        self.assertEqual(before, (sw.state(self.work), (self.work / ".git" / "config").read_bytes()))
        names = run(self.work, "diff", "--name-status", "HEAD", r["commit"])
        self.assertIn("D\td.txt", names)
        self.assertIn("A\tstaged.txt", names)
        self.assertEqual(run(self.work, "rev-parse", r["commit"] + "^"), run(self.work, "rev-parse", "HEAD"))
        self.assertFalse([n for n in r["files"] if sw.secret_name(n)])
        self.assertIn("secret-looking name", {s["reason"] for s in r["left_out"]})

    def test_credential_text_refuses_unless_the_file_was_reviewed(self):
        (self.work / "t.rs").write_text(f'"{self.HEADER}"\n', encoding="utf-8")
        code, out = self.cli("snapshot")
        self.assertEqual(code, 1)
        self.assertIn("t.rs:1: private key header, no key text after it", out)
        self.assertEqual(self.cli("snapshot", "--reviewed", "t.rs")[0], 0)

    def test_files_that_git_status_hides_stay_out_and_are_named(self):
        for flag, name in (("--skip-worktree", "server.key"), ("--assume-unchanged", "local.txt")):
            self.commit(name, "public\n")
            run(self.work, "update-index", flag, name)
            (self.work / name).write_text("only here\n", encoding="utf-8")
        r = sw.snapshot(self.work, [], [], "wip")
        self.assertEqual({"a.txt", "new.txt"}, set(r["files"]))
        self.assertLessEqual({"server.key", "local.txt"}, {s["path"] for s in r["left_out"]})
        self.assertEqual("public", run(self.work, "show", f"{r['commit']}:server.key").strip())

    def test_a_secret_name_that_slips_through_stops_the_copy(self):
        self.commit("server.key", "public\n")
        run(self.work, "update-index", "--skip-worktree", "server.key")
        (self.work / "server.key").write_text("only here\n", encoding="utf-8")
        with mock.patch.object(sw, "keep_hidden", return_value=[]):
            self.assertEqual(self.cli("snapshot")[0], 2)

    def test_replaced_and_grafted_history_is_still_checked(self):
        self.commit("k.txt", f"{self.TOKEN}\n")
        self.commit("k.txt", "clean\n")
        run(self.work, "replace", "--graft", "HEAD")
        self.assertIn(("history", "k.txt"), self.hits())
        info = self.work / ".git" / "info"
        info.mkdir(exist_ok=True)
        (info / "grafts").write_text(run(self.work, "rev-parse", "HEAD"), encoding="utf-8")
        self.assertEqual(self.cli("push-check")[0], 2)

    def test_finds_a_token_in_utf_16(self):
        for encoding in ("utf-16", "utf-16-be"):
            (self.work / "new.txt").write_bytes(f"x\r\n{self.TOKEN}\r\n".encode(encoding))
            self.assertEqual(self.hits()["files", "new.txt"]["lines"], [2])
            self.assertEqual(self.cli("snapshot")[0], 1)

    def test_a_shortened_object_is_not_a_read_one(self):
        sha = run(self.work, "rev-parse", "HEAD:a.txt").strip()
        real = subprocess.Popen
        cut = f"import sys; sys.stdout.write('{sha} blob 4\\none')"
        with mock.patch.object(sw.subprocess, "Popen", lambda args, **kw: real([sys.executable, "-c", cut], **kw)):
            with self.assertRaises(sw.GitError):
                list(sw.objects(self.work, [sha]))

    def test_every_line_of_every_version_is_named(self):
        self.commit("v.txt", f"{self.TOKEN}\n" * 7)
        self.commit("v.txt", f"{self.TOKEN[:-1]}X\n")
        out = self.cli("push-check")[1]
        self.assertIn("v.txt line 1, 2, 3, 4, 5, 6, 7 (object", out)
        self.assertEqual(len([line for line in out.splitlines() if "v.txt" in line]), 2)

    def test_a_file_that_cannot_be_found_is_an_error(self):
        real = sw.dirty_paths
        with mock.patch.object(sw, "dirty_paths", lambda wt: (real(wt)[0], [*real(wt)[1], "not-there.txt"], [])):
            self.assertEqual(self.cli("push-check")[0], 2)
        (self.work / "d.txt").unlink()
        self.assertEqual(self.cli("push-check")[0], 1)  # a deleted file is fine; deploy.pem is the finding

    def test_refuses_a_nested_repository(self):
        inner = self.work / "inner"
        run(self.tmp, "init", "-q", str(inner))
        (inner / "x").write_text("x", encoding="utf-8")
        run(inner, "add", "x")
        run(inner, "commit", "-q", "-m", "x")
        self.assertIn("inner", self.cli("snapshot")[1])
        self.assertTrue(sw.snapshot(self.work, ["inner"], [], "wip")["commit"])

    def test_without_an_identity_there_is_no_commit_id(self):
        env = {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "user.useConfigOnly", "GIT_CONFIG_VALUE_0": "true"}
        with mock.patch.dict(os.environ, env):
            code, out = self.cli("snapshot")
        self.assertEqual(code, 2)
        self.assertNotIn("in commit", out)


class RemoteKey(unittest.TestCase):
    def test_normalizes_and_drops_local_paths(self):
        for url in ("https://github.com/Owner/Repo.git", "git@github.com:owner/repo.git",
                    "ssh://git@github.com:22/owner/repo", "https://example:example-token@github.com/owner/repo/"):
            self.assertEqual(sw.remote_key(url), "github.com/owner/repo", url)
        for url in ("C:\\src\\origin.git", "C:/src/origin.git", "/srv/git/origin.git", "file:///srv/git/x.git",
                    "..\\origin.git"):
            self.assertEqual(sw.remote_key(url), "", url)


class Scan(Repo):
    def test_lists_only_what_exists_here(self):
        found = self.items(sw.scan(self.work))
        self.assertEqual(found["branch:feature"]["status"], "ok")
        self.assertEqual(found["branch:dup"]["status"], "equivalent-on-origin")
        self.assertNotIn("branch:main", found)
        self.assertEqual(found["uncommitted:."]["untracked"], 3)  # new.txt, img.bin, .env; debug.log is ignored
        self.assertEqual(found["uncommitted:."]["changed"], 1)  # a.txt; the tracker file is its own item
        self.assertEqual(found["stash:0"]["subject"], "On main: parked")
        self.assertEqual(found["tickets"]["lines"], 1)

    def test_detached_head_with_lost_commits_needs_a_human(self):
        run(self.work, "stash", "push", "-q", "-u", "-m", "park for the test")
        run(self.work, "switch", "-q", "--detach", "feature")
        (self.work / "e.txt").write_text("e\n", encoding="utf-8")
        run(self.work, "add", "e.txt")
        run(self.work, "commit", "-q", "-m", "on no branch")
        found = self.items(sw.scan(self.work))
        self.assertTrue(found["detached:."]["status"].startswith("needs-human"))
        m = sw.pack(self.work, self.out, ["detached:."], [], 25)
        self.assertEqual(m["items"], [])
        self.assertTrue(m["refused"][0]["reason"].startswith("needs-human"))

    def test_in_progress_operation_needs_a_human(self):
        git_dir = Path(run(self.work, "rev-parse", "--absolute-git-dir").strip())
        (git_dir / "MERGE_HEAD").write_text(run(self.work, "rev-parse", "feature"), encoding="utf-8")
        found = self.items(sw.scan(self.work))
        self.assertTrue(found["uncommitted:."]["status"].startswith("needs-human"))


class Pack(Repo):
    def test_packs_copies_and_leaves_the_checkout_alone(self):
        before = sw.state(self.work)
        m = sw.pack(self.work, self.out, [], [], 25)
        self.assertEqual(before, sw.state(self.work))
        self.assertTrue(m["source_unchanged"])
        packed = self.items(m)
        self.assertEqual(sorted(packed), ["branch:feature", "stash:0", "tickets", "uncommitted:."])
        self.assertEqual(m["refused"], [])
        self.assertEqual(m["repo"]["name"], "origin")  # named after the origin repository, not the folder
        dest = self.out / "origin"
        patch = (dest / packed["uncommitted:."]["file"]).read_bytes()
        self.assertIn(b"new.txt", patch)
        self.assertIn(b"GIT binary patch", patch)
        self.assertNotIn(b".env", patch)
        self.assertNotIn(b"debug.log", patch)
        self.assertNotIn(b"tickets.jsonl", patch)
        self.assertEqual(packed["uncommitted:."]["skipped"], [{"path": ".env", "reason": "secret-looking name"}])
        self.assertEqual((dest / "tickets.jsonl").read_text(encoding="utf-8").strip(), '{"id":"t2","status":"backlog"}')
        self.assertEqual(len(packed["branch:feature"]["prerequisites"]), 1)
        sums = (self.out / "SHA256SUMS").read_text(encoding="utf-8")
        self.assertIn("origin/manifest.json", sums)
        self.assertIn(packed["branch:feature"]["sha256"], sums)
        self.assertEqual(m["repo"]["origin"], "")  # a local-path remote is a machine path: never recorded
        self.assertNotIn(self.tmp.name, (dest / "manifest.json").read_text(encoding="utf-8"))
        for item_id, item in packed.items():  # the helper's own command, not git commands that could move a branch
            self.assertEqual(item["restore"], f'save_work.py restore <set> --repo <checkout> --item "{item_id}"')

    def test_exclude_and_item_selection(self):
        m = sw.pack(self.work, self.out, ["uncommitted:."], ["img.bin"], 25)
        self.assertEqual([i["id"] for i in m["items"]], ["uncommitted:."])
        reasons = {s["path"]: s["reason"] for s in m["items"][0]["skipped"]}
        self.assertEqual(reasons["img.bin"], "excluded")

    def test_size_limit(self):
        m = sw.pack(self.work, self.out, ["uncommitted:."], [], 0.0002)  # about 210 bytes
        self.assertEqual(m["items"], [])
        self.assertIn("size limit", m["refused"][0]["reason"])
        self.assertIn({"path": "img.bin", "reason": "over the size limit"}, m["refused"][0]["skipped"])

    def test_patch_on_a_local_only_base_needs_its_branch(self):
        run(self.work, "switch", "-q", "feature")  # carries the uncommitted work onto the unpushed branch
        m = sw.pack(self.work, self.out, ["uncommitted:."], [], 25)
        self.assertEqual(m["items"], [])
        self.assertIn("on no remote and in no bundle", m["refused"][0]["reason"])
        out2 = self.tmp / "share" / "second"
        m = sw.pack(self.work, out2, ["branch:feature", "uncommitted:."], [], 25)
        self.assertEqual(sorted(self.items(m)), ["branch:feature", "uncommitted:."])
        fresh = self.tmp / "fresh"
        run(self.tmp, "clone", "-q", str(self.origin), str(fresh))
        result = sw.verify(out2, fresh)
        self.assertTrue(result["ok"], result)

    def test_refused_bundle_does_not_carry_a_patch_base(self):
        run(self.work, "stash", "push", "-q", "-u", "-m", "park for the test")
        run(self.work, "switch", "-q", "-c", "big")
        (self.work / "big.bin").write_bytes(os.urandom(300_000))
        run(self.work, "add", "big.bin")
        run(self.work, "commit", "-q", "-m", "big file")
        (self.work / "a.txt").write_text("edited on big\n", encoding="utf-8")
        m = sw.pack(self.work, self.out, ["branch:big", "uncommitted:."], [], 0.1)
        self.assertEqual(m["items"], [])
        reasons = {r["id"]: r["reason"] for r in m["refused"]}
        self.assertIn("size limit", reasons["branch:big"])
        self.assertIn("on no remote and in no bundle", reasons["uncommitted:."])

    def test_linked_worktree(self):
        wt = self.tmp / "wt1"
        run(self.work, "worktree", "add", "-q", "-b", "wtb", str(wt), "main")
        (wt / "a.txt").write_text("changed in the worktree\n", encoding="utf-8")
        (wt / "z.txt").write_text("new in the worktree\n", encoding="utf-8")
        found = self.items(sw.scan(self.work))
        self.assertEqual((found["uncommitted:wt1"]["changed"], found["uncommitted:wt1"]["untracked"]), (1, 1))
        self.assertNotIn("branch:wtb", found)  # its commits are all on origin
        before = sw.state(self.work)
        m = sw.pack(self.work, self.out, ["uncommitted:wt1"], [], 25)
        self.assertEqual(before, sw.state(self.work))
        self.assertEqual(m["items"][0]["file"], "uncommitted-wt1.patch")
        self.assertEqual(sorted(m["items"][0]["files"]), ["a.txt", "z.txt"])
        fresh = self.tmp / "fresh-wt"
        run(self.tmp, "clone", "-q", str(self.origin), str(fresh))
        result = sw.verify(self.out, fresh)
        self.assertTrue(result["ok"], result)

    def test_branch_secrets_refuse_the_bundle(self):
        run(self.work, "stash", "push", "-q", "-u", "-m", "park for the test")
        run(self.work, "switch", "-q", "-c", "leaky")
        (self.work / "id_ed25519").write_text("not really a key\n", encoding="utf-8")
        run(self.work, "add", "id_ed25519")
        run(self.work, "commit", "-q", "-m", "oops")
        run(self.work, "switch", "-q", "-c", "token", "main")
        (self.work / "cfg.txt").write_text("key = ghp_" + "b" * 36 + "\n", encoding="utf-8")
        run(self.work, "add", "cfg.txt")
        run(self.work, "commit", "-q", "-m", "add token")
        (self.work / "cfg.txt").write_text("key = from env\n", encoding="utf-8")
        run(self.work, "commit", "-q", "-am", "remove token")  # still in the history the bundle carries
        m = sw.pack(self.work, self.out, ["branch:leaky", "branch:token"], [], 25)
        self.assertEqual(m["items"], [])
        reasons = {r["id"]: r["reason"] for r in m["refused"]}
        self.assertIn("id_ed25519", reasons["branch:leaky"])
        self.assertIn("possible credential", reasons["branch:token"])

    def test_refuses_credential_text(self):
        (self.work / "notes.md").write_text("token ghp_" + "a" * 36 + "\n", encoding="utf-8")
        m = sw.pack(self.work, self.out, ["uncommitted:."], [], 25)
        self.assertEqual(m["items"], [])
        self.assertIn("possible credential", m["refused"][0]["reason"])

    def test_refuses_a_token_after_an_escape_in_patches_and_bundles(self):
        run(self.work, "stash", "push", "-q", "-u", "-m", "park for the test")
        token = "ghp_" + "a" * 36
        for n, esc in enumerate((r"\n", r"\t", r"\r\n", r"\\n", r"\u000a", r"\x0a")):
            with self.subTest(esc):
                text = '{"note": "key:' + esc + token + '"}\n'
                run(self.work, "switch", "-q", "-c", f"esc{n}", "main")
                (self.work / "cfg.json").write_text(text, encoding="utf-8")
                run(self.work, "add", "cfg.json")
                run(self.work, "commit", "-q", "-m", "add cfg")
                run(self.work, "switch", "-q", "main")
                (self.work / "wip.json").write_text(text, encoding="utf-8")
                out = self.tmp / "share" / f"esc-{n}"
                with mock.patch("builtins.print"):
                    code = sw.main(["pack", "--repo", str(self.work), "--out", str(out),
                                    "--item", f"branch:esc{n}", "--item", "uncommitted:."])
                self.assertEqual(code, 1)
                m = json.loads((out / "origin" / "manifest.json").read_text(encoding="utf-8"))
                self.assertEqual(m["items"], [])
                reasons = {r["id"]: r["reason"] for r in m["refused"]}
                self.assertIn("possible credential", reasons[f"branch:esc{n}"])
                self.assertIn("possible credential", reasons["uncommitted:."])

    def test_backslash_paths_are_not_credentials(self):
        for path in (r"C:\temp\task-list-for-the-quarterly-review", r"D:\risk-assessment-for-the-quarterly-review",
                     r"C:\repo\ask-the-user-for-confirmation-first.md"):
            for text in (path, json.dumps(path)):
                self.assertEqual(sw.check_text(text.encode()), "", text)

    def test_refuses_credential_text_in_a_tracker_line(self):
        token = "ghp_" + "a" * 36
        cases = {"plain": {"body": f"token {token}"},
                 "after an escaped newline": {"body": f"token:\n{token}"},
                 "nested": {"comments": [{"text": f"see\t{token}"}]},
                 "in the id": {"id": token}}
        for n, (name, fields) in enumerate(cases.items()):
            with self.subTest(name):
                line = json.dumps({"id": "t3", **fields})
                (self.work / ".agent-flow" / "tickets.jsonl").write_text(
                    '{"id":"t1","status":"ready"}\n' + line + "\n", encoding="utf-8")
                out = self.tmp / "share" / f"tracker-{n}"
                with mock.patch("builtins.print") as printed:
                    code = sw.main(["pack", "--repo", str(self.work), "--out", str(out), "--item", "tickets"])
                self.assertEqual(code, 1)
                self.assertFalse((out / "origin" / "tickets.jsonl").exists())
                self.assertNotIn("tickets.jsonl", (out / "SHA256SUMS").read_text(encoding="utf-8"))
                text = (out / "origin" / "manifest.json").read_text(encoding="utf-8")
                self.assertNotIn(token, text + str(printed.mock_calls))
                manifest = json.loads(text)
                self.assertEqual(manifest["items"], [])
                self.assertEqual(manifest["refused"][0]["id"], "tickets")
                self.assertIn("possible credential in " + ("a ticket id" if "id" in fields else "ticket t3"),
                              manifest["refused"][0]["reason"])

    def test_refuses_output_inside_the_checkout_and_overwrites(self):
        with self.assertRaises(sw.GitError):
            sw.pack(self.work, self.work / "out", [], [], 25)
        sw.pack(self.work, self.out, ["tickets"], [], 25)
        with self.assertRaises(sw.GitError):
            sw.pack(self.work, self.out, ["tickets"], [], 25)


class Verify(Repo):
    def test_verifies_here_and_on_a_fresh_clone(self):
        sw.pack(self.work, self.out, [], [], 25)
        self.assertTrue(sw.verify(self.out, self.work)["ok"])
        other = self.tmp / "other"
        run(self.tmp, "clone", "-q", str(self.origin), str(other))
        result = sw.verify(self.out, other)
        self.assertTrue(result["ok"], result)

    def test_skips_another_repository(self):
        sw.pack(self.work, self.out, ["tickets"], [], 25)
        other = self.tmp / "solo"
        run(self.tmp, "init", "-q", str(other))
        (other / "x.txt").write_text("x\n", encoding="utf-8")
        run(other, "add", "x.txt")
        run(other, "commit", "-q", "-m", "solo")
        m = sw.pack(other, self.out, [], [], 25)
        self.assertEqual([i["id"] for i in m["items"]], ["branch:main"])
        self.assertEqual(m["items"][0]["prerequisites"], [])  # no remote: the bundle holds the whole history
        result = sw.verify(self.out, self.work)
        self.assertTrue(result["ok"], result)
        self.assertTrue(any(r.get("skipped") and r["id"] == "solo" for r in result["results"]))
        self.assertTrue(sw.verify(self.out, other)["ok"])

    def test_fails_when_no_manifest_matches(self):
        sw.pack(self.work, self.out, ["tickets"], [], 25)
        other = self.tmp / "solo2"
        run(self.tmp, "init", "-q", str(other))
        (other / "x.txt").write_text("x\n", encoding="utf-8")
        run(other, "add", "x.txt")
        run(other, "commit", "-q", "-m", "solo")
        result = sw.verify(self.out, other)
        self.assertFalse(result["ok"])
        self.assertIn("nothing was verified", result["results"][-1]["detail"])

    def test_fails_on_a_changed_file(self):
        m = sw.pack(self.work, self.out, [], [], 25)
        f = self.out / "origin" / self.items(m)["uncommitted:."]["file"]
        f.write_bytes(f.read_bytes().replace(b"two", b"TWO"))
        result = sw.verify(self.out, self.work)
        self.assertFalse(result["ok"])
        self.assertIn("hash differs", result["results"][0]["detail"])

    def test_fails_when_the_base_is_missing(self):
        m = sw.pack(self.work, self.out, ["uncommitted:."], [], 25)
        mf = self.out / "origin" / "manifest.json"
        data = json.loads(mf.read_text(encoding="utf-8"))
        data["items"][0]["base"] = "0" * 40
        mf.write_text(json.dumps(data), encoding="utf-8")
        result = sw.verify(self.out, self.work)
        self.assertFalse(result["ok"])
        self.assertTrue(any("is not in this repository" in r["detail"] for r in result["results"]))
        self.assertTrue(m["items"])


class RestoreBase(Repo):
    """A second clone of origin that has work of its own: staged, unstaged and untracked files and a stash."""

    def setUp(self):
        super().setUp()
        tickets = [{"id": "t1", "status": "ready"},
                   {"id": "t2", "status": "backlog", "title": "Second" + chr(27) + "[31m ticket"}]
        (self.work / ".agent-flow" / "tickets.jsonl").write_text(
            '{"id":"t1","status":"ready"}\n' + json.dumps(tickets[1]) + "\n", encoding="utf-8")
        self.fresh = self.tmp / "fresh"
        self.trees = self.tmp / "fresh.worktrees"

    def pack(self, *ids):
        m = sw.pack(self.work, self.out, list(ids), [], 25)
        self.assertEqual(m["refused"], [])
        return self.items(m)

    def clone(self):
        run(self.tmp, "clone", "-q", str(self.origin), str(self.fresh))
        f = self.fresh
        (f / "d.txt").write_text("parked here\n", encoding="utf-8")
        run(f, "stash", "push", "-q", "-m", "mine")
        (f / "b.txt").write_text("staged here\n", encoding="utf-8")
        run(f, "add", "b.txt")
        (f / "a.txt").write_text("edited here\n", encoding="utf-8")
        (f / "mine.txt").write_text("untracked here\n", encoding="utf-8")
        return f

    def cli(self, *args):
        with mock.patch("builtins.print") as printed:
            code = sw.main(["restore", str(self.out), "--repo", str(self.fresh), *args])
        return code, "\n".join(str(c.args[0]) for c in printed.call_args_list)

    def seen(self):
        """The receiving checkout as git and the disk show it, read without the helper's own functions."""
        f = self.fresh
        files = {p.relative_to(f).as_posix(): p.read_bytes() for p in sorted(f.rglob("*"))
                 if p.is_file() and ".git" not in p.relative_to(f).parts}
        return {"refs": run(f, "for-each-ref", "--format=%(refname) %(objectname)"), "head": run(f, "symbolic-ref", "HEAD"),
                "stash": run(f, "stash", "list", "--format=%H"), "staged": run(f, "diff", "--cached"),
                "status": run(f, "status", "--porcelain=v1", "--untracked-files=all"), "files": files,
                "config": (f / ".git" / "config").read_bytes(), "worktrees": run(f, "worktree", "list")}

    def assert_untouched(self, before):
        self.assertEqual(before, self.seen())
        self.assertFalse(self.trees.exists())

    def blobs(self, repo, *trees):
        """path -> blob over one or more trees."""
        out = {}
        for tree in trees:
            for line in run(repo, "ls-tree", "-r", tree).splitlines():
                meta, path = line.split("\t")
                out[path] = meta.split()[2]
        return out

    def tree(self, wt, *paths):
        """The tree of HEAD plus the given paths (every change when none is given), built in a separate index."""
        index = self.tmp / f"check-index-{wt.name}"
        with mock.patch.dict(os.environ, {"GIT_INDEX_FILE": str(index)}):
            run(wt, "read-tree", "HEAD")
            run(wt, "add", *(["--", *paths] if paths else ["-A"]))
            return run(wt, "write-tree").strip()

    def check_round_trip(self):
        work, fresh = self.work, self.fresh
        # the branch: the same commit, so the same diff
        tip = run(work, "rev-parse", "feature").strip()
        self.assertEqual(run(fresh, "rev-parse", "refs/heads/feature").strip(), tip)
        self.assertEqual(run(fresh, "diff", "origin/main", "feature"), run(work, "diff", "origin/main", "feature"))
        # uncommitted work: compared with the source checkout's own files
        wt = self.trees / "restore-uncommitted-main"
        theirs, ours = self.tree(work, "a.txt", "new.txt", "img.bin"), self.tree(wt)
        self.assertEqual(self.blobs(fresh, ours), self.blobs(work, theirs))
        self.assertEqual(run(fresh, "diff", "--binary", "origin/main", ours), run(work, "diff", "--binary", "main", theirs))
        self.assertEqual((wt / "img.bin").read_bytes(), bytes(range(256)))
        self.assertEqual(run(wt, "status", "--porcelain=v1").splitlines(), [" M a.txt", "?? img.bin", "?? new.txt"])
        self.assertEqual(run(wt, "branch", "--show-current").strip(), "restore/uncommitted-main")
        # the stash: its tracked tree plus its untracked commit
        st = self.trees / "restore-stash-0"
        self.assertEqual(self.blobs(fresh, self.tree(st)), self.blobs(work, "stash@{0}", "stash@{0}^3"))


class Restore(RestoreBase):
    def test_round_trip_on_a_fresh_clone(self):
        self.pack()
        self.clone()
        before = self.seen()
        code, text = self.cli("--apply")
        self.assertEqual(code, 0, text)
        self.assertIn("existing work unchanged: True", text)
        self.check_round_trip()
        after = self.seen()
        for key in ("head", "stash", "staged", "status", "files", "config"):
            self.assertEqual(before[key], after[key], key)
        new = sorted(set(after["refs"].splitlines()) - set(before["refs"].splitlines()))
        self.assertEqual([line.split()[0] for line in new],
                         ["refs/heads/feature", "refs/heads/restore/stash-0", "refs/heads/restore/uncommitted-main"])
        self.assertLessEqual(set(before["refs"].splitlines()), set(after["refs"].splitlines()))
        self.assertFalse((self.fresh / ".git" / "FETCH_HEAD").exists())

    def test_dry_run_prints_each_step_and_changes_nothing(self):
        self.pack()
        self.clone()
        before = self.seen()
        code, text = self.cli()
        self.assertEqual(code, 0, text)
        self.assert_untouched(before)
        tip = run(self.work, "rev-parse", "feature").strip()
        for part in ("ok       SHA256SUMS", "new branch feature at " + tip[:12], "refs/heads/feature " + tip + " " + "0" * 40,
                     "worktree add --quiet --no-track -b restore/uncommitted-main", "restore-stash-0", "apply --binary",
                     "left out when saved: .env (secret-looking name)", "dry run: nothing changed"):
            self.assertIn(part, text)

    def test_tracker_lines_are_printed_not_imported(self):
        self.pack("tickets")
        self.clone()
        before = self.seen()
        code, text = self.cli("--apply")
        self.assertEqual(code, 0, text)
        self.assert_untouched(before)
        self.assertIn("t2  backlog  Second", text)
        self.assertNotIn(chr(27), text)  # a title from another PC can't drive this terminal
        self.assertIn("agent-flow import " + (self.out / "origin" / "tickets.jsonl").resolve().as_posix(), text)

    def test_refuses_an_existing_branch_and_writes_nothing(self):
        self.pack()
        for name in ("feature", "Feature", "feature/x", "restore"):
            with self.subTest(name):
                self.clone()
                run(self.fresh, "branch", name, "origin/main")  # a fetch into it would be a fast-forward
                run(self.fresh, "pack-refs", "--all")  # packed: on Windows git would let Feature hide feature
                before = self.seen()
                code, text = self.cli("--apply")
                self.assertEqual(code, 1, text)
                self.assertIn("refused", text)
                self.assertIn(f"branch {name} ", text)
                self.assert_untouched(before)
                sw.rmtree(self.fresh)

    def test_prefix_restores_beside_existing_branches(self):
        self.pack()
        self.clone()
        run(self.fresh, "branch", "feature", "origin/main")
        code, text = self.cli("--apply", "--prefix", "peer/")
        self.assertEqual(code, 0, text)
        tip = run(self.work, "rev-parse", "feature").strip()
        self.assertEqual(run(self.fresh, "rev-parse", "peer/feature").strip(), tip)
        self.assertEqual(run(self.fresh, "rev-parse", "feature"), run(self.fresh, "rev-parse", "origin/main"))
        self.assertEqual(sorted(p.name for p in self.trees.iterdir()), ["peer-stash-0", "peer-uncommitted-main"])

    def test_refuses_a_prefix_git_would_reject(self):
        self.pack("branch:feature")
        self.clone()
        before = self.seen()
        for prefix in ("-x", "a..b/", "a b/"):
            code, text = self.cli("--apply", "--prefix=" + prefix)
            self.assertEqual(code, 1, text)
            self.assertIn("not a valid branch name", text)
        self.assert_untouched(before)

    def test_refuses_an_existing_path_and_writes_nothing(self):
        self.pack()
        self.clone()
        path = self.trees / "restore-stash-0"
        path.mkdir(parents=True)
        before = self.seen()
        code, text = self.cli("--apply")
        self.assertEqual(code, 1, text)
        self.assertIn("already exists", text)
        self.assertEqual(before, self.seen())
        self.assertEqual([p.name for p in self.trees.iterdir()], ["restore-stash-0"])
        self.assertEqual(list(path.iterdir()), [])

    def test_refuses_a_registered_path_whose_folder_is_gone(self):
        self.pack("stash:0")
        self.clone()
        path = self.trees / "restore-stash-0"
        run(self.fresh, "worktree", "add", "-q", "--detach", str(path), "origin/main")
        sw.rmtree(path)
        code, text = self.cli("--apply")
        self.assertEqual(code, 1, text)
        self.assertIn("registered", text)
        self.assertFalse(path.exists())

    def test_worktrees_folder_must_be_outside_every_checkout_and_the_set(self):
        self.pack("stash:0")
        self.clone()
        before = self.seen()
        for parent in (self.fresh, self.fresh / "sub", self.out):
            code, text = self.cli("--apply", "--worktrees", str(parent))
            self.assertEqual(code, 1, text)
            self.assertIn("inside", text)
        self.assert_untouched(before)
        elsewhere = self.tmp / "elsewhere"
        self.assertEqual(self.cli("--apply", "--worktrees", str(elsewhere))[0], 0)
        self.assertTrue((elsewhere / "restore-stash-0" / "s.txt").is_file())

    def test_stops_when_verify_fails(self):
        packed = self.pack()
        self.clone()
        before = self.seen()
        f = self.out / "origin" / packed["uncommitted:."]["file"]
        f.write_bytes(f.read_bytes().replace(b"two", b"TWO"))
        code, text = self.cli("--apply", "--item", "branch:feature")
        self.assertEqual(code, 1, text)
        self.assertIn("hash differs", text)
        self.assertNotIn("new branch", text)
        self.assert_untouched(before)

    def test_item_selection(self):
        self.pack()
        self.clone()
        before = self.seen()
        code, text = self.cli("--apply", "--item", "branch:feature", "--item", "stash:9")
        self.assertEqual(code, 1, text)
        self.assertIn("no such item", text)
        self.assert_untouched(before)
        self.assertEqual(self.cli("--apply", "--item", "branch:feature")[0], 0)
        self.assertFalse(self.trees.exists())

    def test_a_patch_needs_the_bundle_that_holds_its_base(self):
        run(self.work, "switch", "-q", "feature")
        self.pack("branch:feature", "uncommitted:.")
        self.clone()
        before = self.seen()
        code, text = self.cli("--apply", "--item", "uncommitted:.")
        self.assertEqual(code, 1, text)
        self.assertIn("add --item branch:feature", text)
        self.assert_untouched(before)
        code, text = self.cli("--apply")
        self.assertEqual(code, 0, text)
        wt = self.trees / "restore-uncommitted-main"
        self.assertEqual(run(wt, "rev-parse", "HEAD"), run(self.work, "rev-parse", "feature"))

    def test_names_are_checked_again_before_each_write(self):
        self.pack("branch:feature", "uncommitted:.", "stash:0")
        self.clone()
        plan = sw.restore_plan(self.out, self.fresh, [], "", None)
        self.assertTrue(plan["ok"], plan)
        run(self.fresh, "branch", "restore/uncommitted-main", "origin/main")  # another session was faster
        done = sw.restore_apply(plan)
        self.assertFalse(done["ok"])
        self.assertEqual({s["id"]: s["result"] for s in done["steps"]},
                         {"branch:feature": "done", "uncommitted:.": "FAILED", "stash:0": "not run"})
        self.assertFalse(self.trees.exists())

    def test_a_failed_step_keeps_and_reports_what_was_created(self):
        self.pack("uncommitted:.", "stash:0")
        self.clone()
        with mock.patch.object(sw, "worktree_problem", return_value="files differ"):
            code, text = self.cli("--apply")
        self.assertEqual(code, 1, text)
        wt = self.trees / "restore-uncommitted-main"
        self.assertTrue((wt / "new.txt").is_file())
        for part in ("FAILED", "files differ", "not run", "created and kept: branch restore/uncommitted-main", wt.name):
            self.assertIn(part, text)

    def test_notices_when_the_restored_files_differ(self):
        self.pack("uncommitted:.")
        self.clone()
        self.assertEqual(self.cli("--apply")[0], 0)
        wt = self.trees / "restore-uncommitted-main"
        patch = self.out / "origin" / "uncommitted-main.patch"
        base = run(wt, "rev-parse", "HEAD").strip()
        self.assertEqual(sw.worktree_problem(wt, base, patch, self.tmp / "i1"), "")
        (wt / "img.bin").write_bytes(b"other")
        (wt / "extra.txt").write_text("extra\n", encoding="utf-8")
        problem = sw.worktree_problem(wt, base, patch, self.tmp / "i2")
        self.assertIn("extra.txt", problem)
        self.assertIn("img.bin", problem)

    def test_still_reports_what_was_created_when_the_last_comparison_fails(self):
        self.pack("stash:0")
        self.clone()
        real, calls = sw.protected, []

        def once(top):
            calls.append(top)
            if len(calls) > 1:
                raise sw.GitError("git status: no answer")
            return real(top)

        with mock.patch.object(sw, "protected", once):
            code, text = self.cli("--apply")
        self.assertEqual(code, 1, text)
        self.assertIn("new branch restore/stash-0", text)
        self.assertIn("existing work unchanged: not checked (git status: no answer)", text)

    def test_refuses_a_patch_with_a_submodule_change(self):
        sub, moved = self.work / "sub", self.work / "moved"
        run(self.tmp, "init", "-q", str(sub))
        run(sub, "commit", "-q", "--allow-empty", "-m", "one")
        run(self.work, "add", "sub")
        run(self.work, "commit", "-q", "-m", "add sub")
        run(self.work, "push", "-q", "origin", "main")
        self.clone()
        before = self.seen()
        # a rename has no mode line in the patch
        for name, change in (("moved", lambda: sub.rename(moved)),
                             ("sub", lambda: (moved.rename(sub), run(sub, "commit", "-q", "--allow-empty", "-m", "two"))),
                             ("sub", lambda: sw.rmtree(sub))):
            change()
            self.out = self.out.with_name(self.out.name + "-")
            self.pack()
            code, text = self.cli("--apply")  # git apply would skip the submodule and still succeed
            self.assertEqual(code, 1, text)
            self.assertIn("refused  uncommitted:.  it changes a submodule", text)
            self.assertIn(name, text.split("it changes a submodule")[1].splitlines()[0])
            self.assertNotIn("refused  stash:0", text)
            self.assert_untouched(before)
        self.assertEqual(self.cli("--apply", "--item", "branch:feature", "--item", "stash:0")[0], 0)

    def test_refuses_a_name_held_by_a_dangling_symbolic_branch(self):
        self.pack("branch:feature")
        self.clone()
        run(self.fresh, "symbolic-ref", "refs/heads/feature", "refs/heads/nowhere")
        code, text = self.cli("--apply")
        self.assertEqual(code, 1, text)
        self.assertIn("branch feature already exists", text)
        self.assertNotIn("nowhere", run(self.fresh, "for-each-ref", "--format=%(refname)", "refs/heads"))

    def test_refuses_a_worktrees_folder_that_is_a_file(self):
        self.pack("stash:0")
        self.clone()
        before = self.seen()
        a_file = self.tmp / "a-file"
        a_file.write_text("x\n", encoding="utf-8")
        for parent in (a_file, a_file / "deeper"):
            code, text = self.cli("--apply", "--worktrees", str(parent))
            self.assertEqual(code, 1, text)
            self.assertIn("is not a folder", text)
        self.assert_untouched(before)

    def test_does_not_claim_what_another_session_created(self):
        self.pack("stash:0")
        self.clone()
        real = sw._run

        def raced(cwd, args, *rest, **kwargs):
            if list(args[:2]) == ["worktree", "add"]:  # another session gets there between the check and the write
                run(self.fresh, "branch", "restore/stash-0", "origin/main")
                (self.trees / "restore-stash-0").mkdir(parents=True)
            return real(cwd, args, *rest, **kwargs)

        with mock.patch.object(sw, "_run", raced):
            code, text = self.cli("--apply")
        self.assertEqual(code, 1, text)
        self.assertNotIn("created and kept", text)
        self.assertIn("exists now, from this run or another session: branch restore/stash-0", text)

    def test_output_has_no_control_characters_from_the_set(self):
        self.pack("branch:feature", "stash:0")
        self.clone()
        plan = sw.restore_plan(self.out, self.fresh, [], "", None)
        bad = chr(0x9B) + chr(0x202E) + chr(27)
        for step in plan["steps"]:
            step["branch"] += bad
            step["commands"][0]["args"].append(bad)
        text = sw.render_restore(plan)
        self.assertFalse(set(bad) & set(text), ascii(text))

    def test_notices_new_content_in_a_file_that_was_already_changed(self):
        self.pack("stash:0")
        self.clone()
        hook = self.fresh / ".git" / "hooks" / "post-checkout"
        hook.parent.mkdir(exist_ok=True)
        hook.write_bytes(f"#!/bin/sh\necho hook > '{self.fresh.as_posix()}/a.txt'\n".encode())
        hook.chmod(0o755)
        code, text = self.cli("--apply")  # git status says " M a.txt" before and after
        self.assertEqual(code, 1, text)
        self.assertIn("existing work unchanged: False", text)

    def test_reports_existing_work_that_changed(self):
        self.pack("stash:0")
        self.clone()
        hook = self.fresh / ".git" / "hooks" / "post-checkout"
        hook.parent.mkdir(exist_ok=True)
        hook.write_bytes(f"#!/bin/sh\necho hook > '{self.fresh.as_posix()}/by-hook.txt'\n".encode())
        hook.chmod(0o755)
        code, text = self.cli("--apply")
        self.assertEqual(code, 1, text)
        self.assertIn("existing work unchanged: False", text)


class RestoreWithWindowsLineEndings(RestoreBase):
    AUTOCRLF = "true"  # LF in the repository and the patches, CRLF in the worktree

    def test_round_trip(self):
        self.pack()
        self.assertNotIn(b"two\r\n", (self.out / "origin" / "uncommitted-main.patch").read_bytes())
        self.clone()
        code, text = self.cli("--apply")
        self.assertEqual(code, 0, text)
        self.assertEqual((self.trees / "restore-uncommitted-main" / "a.txt").read_bytes(), b"one\r\ntwo\r\n")
        self.check_round_trip()


class UntrustedManifest(Repo):
    """A set can come from another PC, so its values are checked before git sees them."""

    def tampered(self, item_id, **fields):
        mf = self.out / "origin" / "manifest.json"
        data = json.loads(mf.read_text(encoding="utf-8"))
        next(i for i in data["items"] if i["id"] == item_id).update(fields)
        mf.write_text(json.dumps(data), encoding="utf-8")
        sw.write_sums(self.out)  # the sums match: only the values are wrong
        rows = [r for r in sw.verify(self.out, self.work)["results"] if not r["ok"]]
        self.assertEqual(len(rows), 1, rows)
        return rows[0]["detail"]

    def test_bad_values_fail_verify(self):
        target = self.tmp / "written"
        cases = [("uncommitted:.", {"file": "../../gitconfig"}, "not a plain file name"),
                 ("uncommitted:.", {"file": "gone.patch"}, "missing"),
                 ("uncommitted:.", {"base": f"--index-output={target}"}, "not a commit id"),
                 ("uncommitted:.", {"sha256": "0" * 64}, "hash differs"),
                 ("uncommitted:.", {"kind": "other"}, "unknown kind"),
                 ("branch:feature", {"branch": "a:b"}, "not a valid branch name"),
                 ("branch:feature", {"branch": "other"}, "does not hold"),
                 ("branch:feature", {"tip": "1" * 40}, "does not hold")]
        for n, (item, fields, expected) in enumerate(cases):
            with self.subTest(fields):
                self.out = self.tmp / "share" / f"set-{n}"
                sw.pack(self.work, self.out, [], [], 25)
                self.assertIn(expected, self.tampered(item, **fields))
        self.assertFalse(target.exists())


class Cli(Repo):
    def test_exit_codes(self):
        with mock.patch("builtins.print"):
            self.assertEqual(sw.main(["scan", "--repo", str(self.work)]), 0)
            self.assertEqual(sw.main(["pack", "--repo", str(self.work), "--out", str(self.out)]), 0)
            self.assertEqual(sw.main(["verify", str(self.out), "--repo", str(self.work)]), 0)
            self.assertEqual(sw.main(["pack", "--repo", str(self.work), "--out", str(self.work / "x")]), 2)

    def git_calls(self, *argv):
        """The git commands one run of the helper starts, without git's own -C option."""
        real, calls = subprocess.run, []

        def record(cmd, *args, **kwargs):
            calls.append(list(cmd[3:] if cmd[1] == "-C" else cmd[1:]))
            return real(cmd, *args, **kwargs)

        with mock.patch.object(sw.subprocess, "run", record), mock.patch("builtins.print"):
            self.assertEqual(sw.main(list(argv)), 0, argv)
        return calls

    def test_never_runs_commands_that_change_a_checkout(self):
        src = Path(__file__).with_name("save_work.py").read_text(encoding="utf-8")
        for bad in ('"stash", "push"', '"reset"', '"checkout"', '"clean"', '"switch"', "--force"):
            self.assertNotIn(bad, src)
        # "restore" is also this helper's own command: named twice in its command line handling and nowhere else, and
        # the git commands it really runs are checked too.
        self.assertEqual(src.count('"restore"'), 2)
        self.assertIn('sub.add_parser("restore")', src)
        self.assertIn('if args.cmd == "restore":', src)
        fresh = self.tmp / "fresh"
        run(self.tmp, "clone", "-q", str(self.origin), str(fresh))
        out, repo = str(self.out), str(self.work)
        reading = [c for argv in (["scan", "--repo", repo], ["pack", "--repo", repo, "--out", out],
                                  ["verify", out, "--repo", repo], ["restore", out, "--repo", str(fresh)])
                   for c in self.git_calls(*argv)]
        writing = self.git_calls("restore", out, "--repo", str(fresh), "--apply")
        never = {"restore", "reset", "checkout", "switch", "clean", "push", "pull", "commit", "merge", "rebase", "rm", "mv",
                 "branch", "config", "gc", "prune"}
        for call in reading + writing:
            self.assertNotIn(call[0], never, call)
            self.assertFalse({"-f", "--force"} & set(call), call)
            if call[0] == "stash":
                self.assertEqual(call[1], "list", call)
        for call in reading:
            self.assertNotEqual(call[0], "update-ref", call)
            if call[0] == "worktree":
                self.assertEqual(call[1], "list", call)
        fetches = [c for c in writing if c[0] == "fetch" and "--no-write-fetch-head" in c]
        self.assertEqual(len(fetches), 1)
        self.assertIn("--no-recurse-submodules", fetches[0])  # a submodule's own remote is not this set's business
        created = [c for c in writing if c[0] == "update-ref"]
        self.assertEqual(len(created), 1)
        self.assertIn("--no-deref", created[0])
        self.assertEqual(created[0][-1], "0" * 40)  # create only: git refuses when the branch exists


if __name__ == "__main__":
    unittest.main()
