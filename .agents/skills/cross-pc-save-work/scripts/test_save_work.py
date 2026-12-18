"""Tests for save_work.py on throwaway repositories. Needs git; no network."""
from __future__ import annotations

import importlib.util
import json
import os
import subprocess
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

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="save-work-test-"))
        cfg = self.tmp / "gitconfig"
        cfg.write_text("[user]\n\tname = Test\n\temail = test@example.invalid\n[core]\n\tautocrlf = false\n"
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


class Cli(Repo):
    def test_exit_codes(self):
        with mock.patch("builtins.print"):
            self.assertEqual(sw.main(["scan", "--repo", str(self.work)]), 0)
            self.assertEqual(sw.main(["pack", "--repo", str(self.work), "--out", str(self.out)]), 0)
            self.assertEqual(sw.main(["verify", str(self.out), "--repo", str(self.work)]), 0)
            self.assertEqual(sw.main(["pack", "--repo", str(self.work), "--out", str(self.work / "x")]), 2)

    def test_never_runs_commands_that_change_a_checkout(self):
        src = Path(__file__).with_name("save_work.py").read_text(encoding="utf-8")
        for bad in ('"stash", "push"', '"reset"', '"checkout"', '"clean"', '"restore"', '"switch"', "--force"):
            self.assertNotIn(bad, src)


if __name__ == "__main__":
    unittest.main()
