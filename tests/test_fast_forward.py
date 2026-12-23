"""Tests for the fast-forward skill's harness (inventory, plan, apply) against temp repos with a local origin."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / ".claude" / "skills" / "fast-forward" / "scripts" / "fast_forward.py"


@pytest.fixture()
def env(tmp_path, monkeypatch):
    """Isolated git config: no system or user settings leak in (autocrlf, autoSetupMerge, credential helpers)."""
    cfg = tmp_path / "gitconfig"
    cfg.write_text("[user]\n\tname = Test\n\temail = test@example.invalid\n[init]\n\tdefaultBranch = main\n"
                   "[core]\n\tautocrlf = false\n", encoding="utf-8")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(cfg))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    return cfg


def g(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def ff(*args: str, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, str(SCRIPT), *args], cwd=cwd or ROOT, capture_output=True, text=True,
                          check=False)


def commit(repo: Path, rel: str, text: str, msg: str | None = None) -> str:
    p = repo / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(text.encode())
    g(repo, "add", rel)
    g(repo, "commit", "-q", "-m", msg or f"edit {rel}")
    return g(repo, "rev-parse", "HEAD")


def setup(tmp_path: Path, branch: str = "main") -> tuple[Path, Path]:
    """origin.git, a clone 'work' and a clone 'other' that pushes new commits."""
    seed = tmp_path / "seed"
    seed.mkdir()
    g(seed, "init", "-q", "-b", branch)
    commit(seed, "a.txt", "one\n")
    g(tmp_path, "clone", "-q", "--bare", str(seed), "origin.git")
    g(tmp_path, "clone", "-q", "origin.git", "work")
    g(tmp_path, "clone", "-q", "origin.git", "other")
    return tmp_path / "work", tmp_path / "other"


def push_new(other: Path, rel: str = "b.txt", text: str = "two\n", branch: str = "main") -> str:
    sha = commit(other, rel, text)
    g(other, "push", "-q", "origin", branch)
    return sha


def plan(work: Path, tmp_path: Path, *extra: str) -> dict:
    out = tmp_path / "plan.json"
    cp = ff("plan", "--repo", str(work), "--fetch", "--out", str(out), *extra)
    assert cp.returncode in (0, 1), cp.stderr
    return json.loads(out.read_text(encoding="utf-8"))


def actions(p: dict) -> list[str]:
    return [r["action"] for e in p["repos"] for r in e["rows"]]


def apply(tmp_path: Path, *extra: str) -> tuple[int, dict]:
    cp = ff("apply", "--plan", str(tmp_path / "plan.json"), *extra)
    return cp.returncode, json.loads(cp.stdout) if cp.stdout.strip() else {}


def digest(work: Path) -> str:
    return hashlib.sha256((work / ".git" / "config").read_bytes()).hexdigest()


def test_behind_and_clean_fast_forwards_then_second_run_is_noop(env, tmp_path):
    work, other = setup(tmp_path)
    new = push_new(other)
    before = digest(work)
    p = plan(work, tmp_path)
    assert actions(p) == ["ff"]
    code, receipt = apply(tmp_path)
    assert code == 0, receipt
    assert g(work, "rev-parse", "HEAD") == new
    assert digest(work) == before
    assert actions(plan(work, tmp_path)) == ["noop"]


def test_master_default_without_upstream(env, tmp_path):
    work, other = setup(tmp_path, branch="master")
    g(work, "branch", "--unset-upstream")
    new = push_new(other, branch="master")
    p = plan(work, tmp_path)
    assert p["repos"][0]["default"] == "master"
    assert actions(p) == ["ff"]
    assert apply(tmp_path)[0] == 0
    assert g(work, "rev-parse", "HEAD") == new


def test_identical_untracked_copy_is_archived_then_fast_forwarded(env, tmp_path):
    work, other = setup(tmp_path)
    new = push_new(other, "docs/plan.md", "same\n")
    (work / "docs").mkdir()
    (work / "docs" / "plan.md").write_bytes(b"same\n")
    p = plan(work, tmp_path)
    assert actions(p) == ["archive-ff"]
    code, _ = apply(tmp_path)
    assert code == 2  # archive rows need --backup-dir; nothing ran
    assert (work / "docs" / "plan.md").exists() and g(work, "rev-parse", "HEAD") != new
    backup = tmp_path / "backup"
    code, receipt = apply(tmp_path, "--backup-dir", str(backup))
    assert code == 0, receipt
    assert g(work, "rev-parse", "HEAD") == new
    archived = Path(receipt["repos"][0]["archived"][0]["backup"])
    assert archived.read_bytes() == b"same\n"


def test_backup_dir_inside_repo_is_refused(env, tmp_path):
    work, other = setup(tmp_path)
    push_new(other, "n.txt", "x\n")
    (work / "n.txt").write_bytes(b"x\n")
    plan(work, tmp_path)
    code, receipt = apply(tmp_path, "--backup-dir", str(work / "bk"))
    assert code == 1
    assert receipt["repos"][0]["outcomes"][0]["result"] == "failed"
    assert (work / "n.txt").exists()


def test_different_untracked_copy_needs_human(env, tmp_path):
    work, other = setup(tmp_path)
    push_new(other, "n.txt", "incoming\n")
    (work / "n.txt").write_bytes(b"mine\n")
    assert actions(plan(work, tmp_path)) == ["needs-human"]
    code, _ = apply(tmp_path)
    assert code == 1
    assert (work / "n.txt").read_bytes() == b"mine\n"


@pytest.mark.parametrize("content, expected", [(b"mine\n", "needs-human"), (b"same\n", "archive-ff")])
def test_ignored_file_counts_as_collision(env, tmp_path, content, expected):
    work, other = setup(tmp_path)
    push_new(other, "local.cfg", "same\n")
    (work / ".git" / "info" / "exclude").write_text("local.cfg\n", encoding="utf-8")
    (work / "local.cfg").write_bytes(content)
    assert actions(plan(work, tmp_path)) == [expected]
    apply(tmp_path, "--backup-dir", str(tmp_path / "bk"))
    if expected == "needs-human":
        assert (work / "local.cfg").read_bytes() == content


def test_git_timeout_raises_instead_of_waiting(tmp_path):
    import importlib.util
    import time

    spec = importlib.util.spec_from_file_location("fast_forward", SCRIPT)
    assert spec and spec.loader
    fast_forward = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fast_forward)
    start = time.monotonic()
    with pytest.raises(TimeoutError):
        fast_forward.run([sys.executable, "-c", "import time; time.sleep(30)"], tmp_path, timeout=1)
    assert time.monotonic() - start < 15


def test_dirty_non_overlapping_edit_is_kept(env, tmp_path):
    work, other = setup(tmp_path)
    new = push_new(other, "b.txt")
    (work / "a.txt").write_bytes(b"local edit\n")
    assert actions(plan(work, tmp_path)) == ["ff"]
    assert apply(tmp_path)[0] == 0
    assert g(work, "rev-parse", "HEAD") == new
    assert (work / "a.txt").read_bytes() == b"local edit\n"


def test_dirty_overlapping_edit_needs_human(env, tmp_path):
    work, other = setup(tmp_path)
    push_new(other, "a.txt", "theirs\n")
    (work / "a.txt").write_bytes(b"mine\n")
    p = plan(work, tmp_path)
    assert actions(p) == ["needs-human"]
    assert "overlap" in p["repos"][0]["rows"][0]["reason"]


def test_line_ending_only_change_is_noted_not_blocking(env, tmp_path):
    work, other = setup(tmp_path)
    push_new(other, "b.txt")
    (work / "a.txt").write_bytes(b"one\r\n")
    p = plan(work, tmp_path)
    assert actions(p) == ["ff"]
    assert any("line-ending-only" in n for n in p["repos"][0]["notes"])


def test_local_commits_and_divergence_need_human(env, tmp_path):
    work, other = setup(tmp_path)
    commit(work, "c.txt", "local\n")
    reason = plan(work, tmp_path)["repos"][0]["rows"][0]["reason"]
    assert "local commit" in reason
    assert "/ship-pr" in reason and "land mode" not in reason
    push_new(other)
    assert "diverged" in plan(work, tmp_path)["repos"][0]["rows"][0]["reason"]


def test_default_checked_out_in_another_worktree_needs_human(env, tmp_path):
    work, other = setup(tmp_path)
    g(work, "worktree", "add", "-q", "--no-track", "-b", "feature", str(tmp_path / "wt"))
    push_new(other)
    p = plan(tmp_path / "wt", tmp_path)
    assert actions(p) == ["needs-human"]
    assert "another worktree" in p["repos"][0]["rows"][0]["reason"]


def test_merged_branch_says_when_the_default_is_checked_out_elsewhere(env, tmp_path):
    work, _ = setup(tmp_path)
    g(work, "switch", "-q", "-c", "topic")
    g(work, "worktree", "add", "-q", str(tmp_path / "wt"), "main")
    row = plan(work, tmp_path)["repos"][0]["rows"][0]
    assert row["action"] == "noop"
    assert "main is checked out in another worktree" in row["reason"]
    assert "not merged" not in row["reason"] and "uncommitted" not in row["reason"]


@pytest.mark.parametrize("setting", ["fetch.pruneTags", "remote.origin.pruneTags"])
def test_fetch_keeps_a_tag_that_exists_only_here(env, tmp_path, setting):
    work, other = setup(tmp_path)
    push_new(other)
    g(work, "tag", "local-only")
    g(work, "config", setting, "true")
    assert actions(plan(work, tmp_path)) == ["ff"]
    assert g(work, "tag") == "local-only"


@pytest.mark.parametrize("target", ["refs/tags/*", "refs/heads/*", "refs/*"])
def test_a_fetch_setting_that_writes_to_local_refs_is_not_used(env, tmp_path, target):
    work, other = setup(tmp_path)
    push_new(other)
    g(work, "tag", "local-only")
    g(work, "switch", "-q", "--no-track", "-c", "topic")
    g(work, "config", "--add", "remote.origin.fetch", f"+{target}:{target}")
    before = g(work, "for-each-ref")
    row = plan(work, tmp_path)["repos"][0]["rows"][0]
    assert row["action"] == "needs-human"
    assert f"remote.origin.fetch writes to {target}" in row["reason"]
    assert g(work, "for-each-ref") == before


def test_fetch_settings_that_write_only_remote_tracking_refs_are_used(env, tmp_path):
    work, other = setup(tmp_path)
    push_new(other)
    g(work, "config", "--add", "remote.origin.fetch", "^refs/heads/private")
    g(work, "config", "--add", "remote.origin.fetch", "refs/heads/main")
    assert actions(plan(work, tmp_path)) == ["ff"]


def test_merged_branch_switches_to_advanced_default(env, tmp_path):
    work, other = setup(tmp_path)
    g(work, "switch", "-q", "--no-track", "-c", "topic")
    commit(work, "t.txt", "topic\n")
    g(work, "push", "-q", "origin", "topic")
    g(other, "fetch", "-q", "origin")
    g(other, "merge", "-q", "--no-ff", "-m", "merge topic", "origin/topic")
    g(other, "push", "-q", "origin", "main")
    tip = g(other, "rev-parse", "HEAD")
    # main is not checked out anywhere now: its ref moves, then the checkout switches to it
    p = plan(work, tmp_path)
    assert actions(p) == ["ff-ref", "switch"]
    code, receipt = apply(tmp_path)
    assert code == 0, receipt
    assert g(work, "branch", "--show-current") == "main"
    assert g(work, "rev-parse", "HEAD") == tip


def test_large_updates_are_not_stopped_after_a_minute(env, tmp_path, ffmod, monkeypatch):
    work, other = setup(tmp_path)
    (tmp_path / "merged").mkdir()
    branch, branch_other = setup(tmp_path / "merged")
    g(branch, "switch", "-q", "--no-track", "-c", "topic")
    push_new(other)
    push_new(branch_other)
    given, real = {}, ffmod.run_raw

    def run_raw(cmd, cwd, timeout=60, env=None):
        given.update({word: timeout for word in ("merge", "switch") if word in cmd})
        return real(cmd, cwd, timeout, env)
    monkeypatch.setattr(ffmod, "run_raw", run_raw)
    fetched = ffmod.fetch_all([str(work), str(branch)], 60)
    recs = [ffmod.inventory_repo(p, 60, False, fetched[p]) for p in fetched]
    receipt = ffmod.apply_plan(ffmod.build_plan(recs), None)
    assert [o["result"] for r in receipt["repos"] for o in r["outcomes"]] == ["ok", "ok", "ok"], receipt
    assert given == {"merge": ffmod.WRITE_TIMEOUT, "switch": ffmod.WRITE_TIMEOUT}
    assert ffmod.WRITE_TIMEOUT >= 1800


def test_merged_branch_with_local_edit_does_not_switch(env, tmp_path):
    work, other = setup(tmp_path)
    g(work, "switch", "-q", "--no-track", "-c", "topic")
    commit(work, "t.txt", "topic\n")
    g(work, "push", "-q", "origin", "topic")
    g(other, "fetch", "-q", "origin")
    g(other, "merge", "-q", "--no-ff", "-m", "merge topic", "origin/topic")
    g(other, "push", "-q", "origin", "main")
    (work / "a.txt").write_bytes(b"work in progress\n")
    assert actions(plan(work, tmp_path)) == ["ff-ref"]
    assert g(work, "branch", "--show-current") == "topic"


def test_squash_merged_branch_needs_exact_head_pr(env, tmp_path, monkeypatch):
    work, other = setup(tmp_path)
    g(work, "switch", "-q", "--no-track", "-c", "topic")
    head = commit(work, "t.txt", "topic\n")
    commit(other, "t.txt", "topic\n", "squash of topic")
    g(other, "push", "-q", "origin", "main")
    assert actions(plan(work, tmp_path)) == ["ff-ref"]  # the squash merge is invisible to the graph: no switch
    stub = tmp_path / "gh_stub.py"

    def merged(sha: str, base: str) -> None:
        pr = {"number": 7, "headRefOid": sha, "baseRefName": base, "url": "u"}
        # Like gh: only the fields that were asked for.
        stub.write_text(f"import json, sys\nfields = sys.argv[sys.argv.index('--json') + 1].split(',')\n"
                        f"print(json.dumps([{{k: v for k, v in {pr!r}.items() if k in fields}}]))\n", encoding="utf-8")
    monkeypatch.setenv("FAST_FORWARD_GH", json.dumps([sys.executable, str(stub)]))
    merged(head, "main")
    assert actions(plan(work, tmp_path, "--gh")) == ["ff-ref", "switch"]
    merged("0" * 40, "main")
    assert actions(plan(work, tmp_path, "--gh")) == ["ff-ref"]  # merged at an older head: later commits not covered
    merged(head, "other-topic")
    assert actions(plan(work, tmp_path, "--gh")) == ["ff-ref"]  # merged into a feature branch: not in main


def test_apply_reads_the_evidence_with_the_limit_of_the_plan(env, tmp_path, ffmod, monkeypatch):
    work, other = setup(tmp_path)
    push_new(other)
    given, real = [], ffmod.inventory_repo

    def inventory(path, timeout=60, *rest):
        given.append(timeout)
        return real(path, timeout, *rest)
    monkeypatch.setattr(ffmod, "inventory_repo", inventory)
    slow = plan(work, tmp_path, "--timeout", "300")
    assert slow["timeout"] == 300
    old = {k: v for k, v in slow.items() if k != "timeout"}
    for p in (old, {**old, "timeout": "x"}, {**old, "timeout": 0}, slow):
        g(work, "reset", "-q", "--hard", slow["repos"][0]["evidence"]["head_sha"])
        assert [o["result"] for o in ffmod.apply_plan(p, None)["repos"][0]["outcomes"]] == ["ok"]
    assert given == [60, 60, 60, 300]


def test_stale_plan_is_refused(env, tmp_path):
    work, other = setup(tmp_path)
    push_new(other)
    plan(work, tmp_path)
    (work / "a.txt").write_bytes(b"edited after planning\n")
    code, receipt = apply(tmp_path)
    assert code == 1
    assert receipt["repos"][0]["outcomes"][0]["result"] == "refused"
    assert "tracked" in receipt["repos"][0]["outcomes"][0]["reason"]


def test_config_unchanged_with_auto_tracking_settings(env, tmp_path):
    env.write_text(env.read_text(encoding="utf-8") + "[branch]\n\tautoSetupMerge = always\n"
                   "[push]\n\tautoSetupRemote = true\n", encoding="utf-8")
    work, other = setup(tmp_path)
    g(work, "switch", "-q", "--no-track", "-c", "topic")
    g(other, "push", "-q", "origin", "HEAD:refs/heads/topic")
    push_new(other)
    before = digest(work)
    plan(work, tmp_path)
    code, receipt = apply(tmp_path)
    assert code == 0, receipt
    assert digest(work) == before
    assert receipt["repos"][0]["config_digest"] == plan(work, tmp_path)["repos"][0]["evidence"]["config_digest"]


def test_fetch_failure_is_reported_not_waited_on(env, tmp_path):
    work, _ = setup(tmp_path)
    g(work, "remote", "set-url", "origin", str(tmp_path / "missing.git"))
    p = plan(work, tmp_path)
    assert actions(p) == ["needs-human"]
    assert "fetch failed" in p["repos"][0]["rows"][0]["reason"]


# ---------------------------------------------------------------- tracker-ff

SNAP = ".agent-flow/tickets.jsonl"

# A small agent-flow: the same store location, import rule and automatic export as the real one. FAKE_FAIL and
# FAKE_DROP act only on the checkout named by FAKE_REAL, so the preview (which works on a copy) still passes.
FAKE_FLOW = """
import json, os, pathlib, sqlite3, sys
root = pathlib.Path(os.environ["AGENT_FLOW_HOME"])
home = root / ".agent-flow"
assert "AGENT_FLOW_DB" not in os.environ
if not (home / "config.json").exists():
    sys.exit("no .agent-flow/ here")
cmd, rest = sys.argv[1], sys.argv[2:]
real = os.path.normcase(str(root)) == os.path.normcase(os.environ.get("FAKE_REAL", ""))
if real and os.environ.get("FAKE_FAIL") in (cmd, f"{cmd}:{rest[0] if rest else ''}"):
    sys.exit("fake failure")
fresh = not (home / "flow.db").exists()
db = sqlite3.connect(home / "flow.db")
db.execute("PRAGMA journal_mode = WAL")
db.execute("CREATE TABLE IF NOT EXISTS t (id TEXT PRIMARY KEY, body TEXT)")

def load(path):
    for line in pathlib.Path(path).read_text(encoding="utf-8").splitlines():
        r = json.loads(line)
        row = db.execute("SELECT body FROM t WHERE id = ?", (r["id"],)).fetchone()
        cur = json.loads(row[0]) if row else None
        if cur is None or (r["version"], r["updated_at"]) > (cur["version"], cur["updated_at"]):
            if r.get("external_key"):
                for i, b in db.execute("SELECT id, body FROM t").fetchall():
                    if i != r["id"] and json.loads(b).get("external_key") == r["external_key"]:
                        db.execute("DELETE FROM t WHERE id = ?", (i,))
            db.execute("INSERT OR REPLACE INTO t VALUES (?, ?)", (r["id"], json.dumps(r, sort_keys=True)))
    if real and os.environ.get("FAKE_DROP"):
        db.execute("DELETE FROM t WHERE id = ?", (os.environ["FAKE_DROP"],))
    db.commit()

def export(path):
    rows = [b for (b,) in db.execute("SELECT body FROM t ORDER BY id")]
    pathlib.Path(path).write_bytes("".join(b + "\\n" for b in rows).encode())

if fresh and (home / "tickets.jsonl").exists():
    load(home / "tickets.jsonl")
if cmd == "import":
    load(rest[0])
    export(home / "tickets.jsonl")
elif cmd == "export":
    export(rest[rest.index("--out") + 1] if "--out" in rest else home / "tickets.jsonl")
else:
    sys.exit("unknown command")
db.close()
"""


def ticket(tid: str, version: int = 1, **kw) -> dict:
    stamp = f"2026-01-01T00:00:{version:02d}.000Z"
    return {"id": tid, "title": f"Title {tid}", "body": "", "status": "ready", "version": version, "type": "feature",
            "priority": "p2", "lane": "feature", "labels": [], "deps": [], "acceptance": [], "comments": [],
            "owner": None, "external_key": None, "created_by": "agent:test", "created_at": "2026-01-01T00:00:00.000Z",
            "updated_at": stamp, **kw}


def note(body: str, second: int = 1, actor: str = "agent:a") -> dict:
    return {"kind": "note", "actor": actor, "body": body, "created_at": f"2026-01-02T00:00:{second:02d}.000Z"}


def criterion(verdict: str = "Unknown", evidence: str | None = None, text: str = "WHEN x THEN y") -> dict:
    return {"ac_id": "AC-1", "text": text, "verdict": verdict, "evidence": evidence}


def jsonl(*tickets: dict) -> str:
    return "".join(json.dumps(t, sort_keys=True) + "\n" for t in tickets)


def board(work: Path) -> dict[str, dict]:
    return {t["id"]: t for t in map(json.loads, (work / SNAP).read_text(encoding="utf-8").splitlines())}


class Tracker:
    """A behind checkout with an agent-flow store, a local snapshot and a newer snapshot on origin."""

    def __init__(self, tmp_path: Path, monkeypatch, command: list[str]):
        self.tmp, self.command = tmp_path, command
        self.work, self.other = setup(tmp_path)
        monkeypatch.setenv("FAST_FORWARD_AGENT_FLOW", json.dumps(command))
        monkeypatch.setenv("FAKE_REAL", str(self.work.resolve()))
        # Settings of the calling session must not redirect the harness to another tracker.
        monkeypatch.setenv("AGENT_FLOW_HOME", str(tmp_path / "elsewhere"))
        monkeypatch.setenv("AGENT_FLOW_DB", str(tmp_path / "elsewhere.db"))

    def flow(self, *args: str) -> None:
        env = {k: v for k, v in os.environ.items() if k != "AGENT_FLOW_DB" and not k.startswith("FAKE_")}
        subprocess.run([*self.command, *args], cwd=self.work, check=True, capture_output=True,
                       env={**env, "AGENT_FLOW_HOME": str(self.work)})

    def start(self, base: list[dict], local: list[dict], origin: list[dict], extra: dict | None = None) -> str:
        """base is committed, local is in the store and the changed snapshot, origin is what the remote has now."""
        commit(self.other, ".agent-flow/.gitignore", "flow.db\nflow.db-*\n")
        commit(self.other, ".agent-flow/config.json", CONFIG)
        push_new(self.other, SNAP, jsonl(*base))
        g(self.work, "pull", "-q", "--ff-only")
        (self.work / SNAP).write_bytes(jsonl(*local).encode())
        self.flow("export")  # creates the store from the snapshot
        for rel, text in (extra or {}).items():
            commit(self.other, rel, text)
        return push_new(self.other, SNAP, jsonl(*origin))

    def plan(self) -> dict:
        return plan(self.work, self.tmp)["repos"][0]

    def apply(self) -> tuple[int, dict, dict]:
        code, receipt = apply(self.tmp, "--backup-dir", str(self.tmp / "backup"))
        return code, receipt["repos"][0], receipt["repos"][0]["outcomes"][0]


CONFIG = json.dumps({"version": 1, "prefix": "t"}) + "\n"


@pytest.fixture()
def tracker(env, tmp_path, monkeypatch):
    fake = tmp_path / "fake_flow.py"
    fake.write_text(FAKE_FLOW, encoding="utf-8")
    return Tracker(tmp_path, monkeypatch, [sys.executable, str(fake)])


def files(root: Path) -> dict[str, bytes]:
    """Every file outside .git, except SQLite's own shared-memory and log files."""
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*")
            if p.is_file() and ".git" not in p.relative_to(root).parts and not p.name.startswith("flow.db-")}


def test_tracker_ff_keeps_local_and_origin_tickets(tracker):
    base = [ticket("t-a"), ticket("t-b")]
    local = [ticket("t-a", 2, comments=[note("mine")]), ticket("t-b"), ticket("t-local")]
    new = tracker.start(base, local, [ticket("t-a"), ticket("t-b", 3, title="Renamed"), ticket("t-origin")],
                        {"code.txt": "new\n"})
    before, cfg = files(tracker.work), digest(tracker.work)
    entry = tracker.plan()
    assert [r["action"] for r in entry["rows"]] == ["tracker-ff"], entry
    assert files(tracker.work) == before  # planning changes nothing
    code, repo, outcome = tracker.apply()
    assert code == 0, repo
    assert g(tracker.work, "rev-parse", "HEAD") == new
    assert digest(tracker.work) == cfg
    after = board(tracker.work)
    assert sorted(after) == ["t-a", "t-b", "t-local", "t-origin"]
    assert (after["t-a"]["version"], after["t-b"]["version"]) == (2, 3)
    assert after["t-a"]["comments"] == [note("mine")] and after["t-b"]["title"] == "Renamed"
    saved = Path(repo["tracker_backup"])
    assert tracker.work.resolve() not in saved.resolve().parents
    assert (saved / "tickets.jsonl").read_bytes() == before[SNAP]
    db = sqlite3.connect(saved / "flow.db")
    assert {i for (i,) in db.execute("SELECT id FROM t")} == {"t-a", "t-b", "t-local"}
    db.close()


def test_tracker_row_needs_a_backup_folder_outside_the_repository(tracker):
    tracker.start([ticket("t-a")], [ticket("t-a", 2)], [ticket("t-a"), ticket("t-o")])
    tracker.plan()
    before = files(tracker.work)
    assert apply(tracker.tmp)[0] == 2
    code, receipt = apply(tracker.tmp, "--backup-dir", str(tracker.work / "bk"))
    assert code == 1 and receipt["repos"][0]["outcomes"][0]["result"] != "ok"
    assert files(tracker.work) == before


def test_snapshot_ticket_unknown_to_the_store_is_kept(tracker):
    tracker.start([ticket("t-a")], [ticket("t-a", 2)], [ticket("t-a"), ticket("t-o")])
    (tracker.work / SNAP).write_bytes(jsonl(ticket("t-a", 2), ticket("t-file-only")).encode())
    assert tracker.plan()["rows"][0]["action"] == "tracker-ff"
    assert tracker.apply()[0] == 0
    assert sorted(board(tracker.work)) == ["t-a", "t-file-only", "t-o"]


def test_checkout_without_a_store_still_keeps_every_ticket(tracker):
    tracker.start([ticket("t-a")], [ticket("t-a", 2)], [ticket("t-a"), ticket("t-o")])
    for f in (tracker.work / ".agent-flow").glob("flow.db*"):
        f.unlink()
    assert tracker.plan()["rows"][0]["action"] == "tracker-ff"
    assert not (tracker.work / ".agent-flow" / "flow.db").exists()
    assert tracker.apply()[0] == 0
    assert sorted(board(tracker.work)) == ["t-a", "t-o"]


@pytest.mark.parametrize("mine, theirs, word", [
    ({"comments": [note("mine")]}, {}, "note"),
    ({"acceptance": [criterion()]}, {}, "AC-1"),
    ({"acceptance": [criterion("Verified", "12 tests pass")]}, {"acceptance": [criterion()]}, "evidence"),
    ({"acceptance": [criterion("Failed")]}, {"acceptance": [criterion()]}, "verdict"),
    ({"title": "My better title"}, {}, "title"),
    ({"labels": ["urgent"]}, {}, "labels"),
])
def test_import_that_would_drop_local_work_needs_human(tracker, mine, theirs, word):
    """Origin's version is higher, so versions alone look fine."""
    tracker.start([ticket("t-a")], [ticket("t-a", 2, **mine)], [ticket("t-a", 5, **theirs)])
    before = files(tracker.work)
    row = tracker.plan()["rows"][0]
    assert row["action"] == "needs-human"
    assert "t-a" in row["reason"] and word in row["reason"]
    assert files(tracker.work) == before


def test_ticket_removed_by_an_external_key_takeover_needs_human(tracker):
    tracker.start([ticket("t-a")], [ticket("t-a"), ticket("t-mine", external_key="spec#1")],
                  [ticket("t-a"), ticket("t-theirs", external_key="spec#1")])
    row = tracker.plan()["rows"][0]
    assert row["action"] == "needs-human" and "t-mine" in row["reason"]


def test_origin_comment_that_the_local_copy_would_hide_needs_human(tracker):
    tracker.start([ticket("t-a")], [ticket("t-a", 5)], [ticket("t-a", 2, comments=[note("theirs")])])
    row = tracker.plan()["rows"][0]
    assert row["action"] == "needs-human" and "t-a" in row["reason"] and "origin" in row["reason"]


def test_note_with_a_masked_author_is_the_same_note(tracker):
    mine, masked = note("same text", actor="agent:host1"), note("same text", actor="agent:peer-a")
    tracker.start([ticket("t-a", comments=[masked])], [ticket("t-a", comments=[mine]), ticket("t-b")],
                  [ticket("t-a", comments=[masked]), ticket("t-o")])
    assert tracker.plan()["rows"][0]["action"] == "tracker-ff"


def test_two_different_notes_at_the_same_moment_need_human(tracker):
    tracker.start([ticket("t-a")], [ticket("t-a", 2, comments=[note("mine", actor="agent:a")])],
                  [ticket("t-a", 5, comments=[note("theirs", actor="agent:b")])])
    assert tracker.plan()["rows"][0]["action"] == "needs-human"


@pytest.mark.parametrize("base, mine, theirs, word", [
    ({"acceptance": [criterion()]}, {"acceptance": [criterion()]},
     {"acceptance": [criterion("Verified", "origin proof")]}, "evidence"),
    ({"acceptance": [criterion("Verified", "old")]}, {"acceptance": [criterion("Verified", "mine")]},
     {"acceptance": [criterion("Verified", "origin proof")]}, "evidence"),
    ({"acceptance": [criterion()]}, {"acceptance": [criterion()]}, {"acceptance": [criterion("Failed")]}, "verdict"),
    ({"acceptance": [criterion()]}, {"acceptance": [criterion()]},
     {"acceptance": [criterion(text="origin text")]}, "text of AC-1"),
    ({}, {}, {"title": "Origin's title"}, "title"),
])
def test_origin_work_that_a_newer_local_copy_would_hide_needs_human(tracker, base, mine, theirs, word):
    tracker.start([ticket("t-a", **base)], [ticket("t-a", 5, **mine)], [ticket("t-a", 2, **theirs)])
    row = tracker.plan()["rows"][0]
    assert row["action"] == "needs-human", row
    assert "t-a" in row["reason"] and "origin" in row["reason"] and word in row["reason"]


@pytest.mark.parametrize("mine, theirs", [
    ((5, {"title": "L"}), (2, {"title": "O"})),
    ((5, {"acceptance": [criterion("Verified", "mine")]}), (2, {"acceptance": [criterion("Failed", "theirs")]})),
    ((5, {"acceptance": [criterion(text="L")]}), (2, {"acceptance": [criterion(text="O")]})),
    ((2, {"labels": ["l"]}), (2, {"labels": ["o"]})),
    ((2, {"priority": "p1"}), (2, {"priority": "p0"})),
    ((5, {"status": "blocked", "blocked_reason": "L"}), (2, {"status": "blocked", "blocked_reason": "O"})),
])
@pytest.mark.parametrize("committed", [True, False])
def test_origin_edit_is_never_dropped_in_silence(tracker, mine, theirs, committed):
    """Whatever origin holds that the result lacks either blocks the row or is named in the plan."""
    base = [ticket("t-a"), *([ticket("t-b", acceptance=[criterion()])] if committed else [])]
    sides = [ticket("t-b", v, **{"acceptance": [criterion()], **kw}) for v, kw in (mine, theirs)]
    tracker.start(base, [ticket("t-a"), sides[0]], [ticket("t-a"), sides[1]])
    entry = tracker.plan()
    if entry["rows"][0]["action"] == "tracker-ff":
        assert any("origin's differs" in n and "t-b" in n for n in entry["notes"]), entry
    else:
        assert entry["rows"][0]["action"] == "needs-human" and "t-b" in entry["rows"][0]["reason"], entry


@pytest.fixture(scope="module")
def ffmod():
    spec = importlib.util.spec_from_file_location("fast_forward", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


FIELD_VALUES = {"title": ("L", "O"), "body": ("L", "O"), "type": ("bug", "docs"), "priority": ("p1", "p0"),
                "lane": ("bug", "docs"), "labels": (["l"], ["o"]), "scope_paths": (["l/"], ["o/"]),
                "deps": ([{"id": "t-l", "kind": "blocks"}], [{"id": "t-o", "kind": "blocks"}]),
                "spec_ref": ("l.md", "o.md"), "external_key": ("l", "o"), "github_issue": (1, 2), "pr_url": ("l", "o"),
                "branch": ("af/l", "af/o"), "status": ("blocked", "review"), "owner": ("agent:l", "agent:o"),
                "blocked_reason": ("L", "O"), "unblock_condition": ("L", "O"), "a_future_field": ("L", "O"),
                "acceptance": ([criterion("Verified", "L")], [criterion("Failed", "O")])}


@pytest.mark.parametrize("field", FIELD_VALUES)
@pytest.mark.parametrize("winner", ["local", "origin", "same version"])
@pytest.mark.parametrize("committed", [True, False])
def test_every_replaced_value_blocks_or_is_named(ffmod, field, winner, committed):
    """Both sides changed the same field; whichever copy the import keeps, the other value must show up."""
    start = {"acceptance": [criterion()]}
    versions = {"local": (5, 2), "origin": (2, 5), "same version": (2, 2)}[winner]
    mine, theirs = (ticket("t-x", v, **{**start, field: value}) for v, value in zip(versions, FIELD_VALUES[field]))
    base = {"t-x": ticket("t-x", **start)} if committed else {}
    after = {"t-x": theirs if winner == "origin" else mine}
    found = ffmod.ticket_losses([mine], after, base) + ffmod.ticket_losses([theirs], after, base, local=False) \
        + ffmod.ticket_notes([mine], [theirs], after, base)
    assert any("t-x" in x for x in found)


def test_withdrawn_verification_that_comes_back_is_named(tracker):
    old = {"acceptance": [criterion("Verified", "old")]}
    tracker.start([ticket("t-a", **old)], [ticket("t-a", 2, acceptance=[criterion()])],
                  [ticket("t-a", 5, title="New", **old)])
    entry = tracker.plan()
    assert entry["rows"][0]["action"] == "tracker-ff", entry
    assert any("local content" in n and "t-a" in n for n in entry["notes"]), entry["notes"]


def test_notes_name_every_ticket(ffmod):
    ids = [f"t-{i:04d}" for i in range(400)]
    mine = [ticket(i, 2, title="L", blocked_reason="L") for i in ids]
    for version in (2, 5):
        theirs = [ticket(i, version, title="O", blocked_reason="O") for i in ids]
        after = {t["id"]: t for t in (theirs if version == 5 else mine)}
        text = " ".join(ffmod.ticket_notes(mine, theirs, after, {}))
        assert [i for i in ids if i not in text] == []


def test_empty_and_missing_values_are_the_same(ffmod):
    full, bare = ticket("t-a", 2, scope_paths=[]), ticket("t-a", 2)
    bare.pop("labels")
    assert ffmod.ticket_notes([full], [bare], {"t-a": full}, {}) == []


def test_local_progress_on_what_origin_still_has_is_not_a_loss(tracker):
    """Origin holds the committed state, so newer local evidence and titles replace nothing."""
    old = {"acceptance": [criterion("Verified", "old")]}
    tracker.start([ticket("t-a", **old)],
                  [ticket("t-a", 5, title="Better", acceptance=[criterion("Verified", "new")])],
                  [ticket("t-a", **old), ticket("t-o")])
    entry = tracker.plan()
    assert entry["rows"][0]["action"] == "tracker-ff"
    assert not any("origin's differs" in n for n in entry["notes"]), entry["notes"]


def test_hidden_close_and_replaced_block_reason_are_named(tracker):
    base = [ticket("t-a"), ticket("t-b")]
    tracker.start(base, [ticket("t-a", 5, status="in_progress"), ticket("t-b", 2, status="blocked", blocked_reason="x")],
                  [ticket("t-a", 3, status="done"), ticket("t-b", 4, status="blocked", blocked_reason="y")])
    entry = tracker.plan()
    assert entry["rows"][0]["action"] == "tracker-ff", entry
    assert any("closed on origin" in n and "t-a" in n for n in entry["notes"]), entry["notes"]
    assert any("block reason" in n and "t-b" in n for n in entry["notes"]), entry["notes"]


def test_normal_differences_are_named_not_blocking(tracker):
    base = [ticket("t-a", comments=[note("seen on host1")]), ticket("t-b", owner="agent:a")]
    local = [*base, ticket("t-c")]
    tracker.start(base, local, [ticket("t-a", comments=[note("seen on <host>")]),
                                ticket("t-b", 4, owner="agent:b", status="in_progress")])
    entry = tracker.plan()
    assert entry["rows"][0]["action"] == "tracker-ff", entry
    notes = " ".join(entry["notes"])
    assert "t-a" in notes and "t-b" in notes


def test_missing_agent_flow_needs_human(tracker, monkeypatch):
    tracker.start([ticket("t-a")], [ticket("t-a", 2)], [ticket("t-a"), ticket("t-o")])
    before = files(tracker.work)
    monkeypatch.setenv("FAST_FORWARD_AGENT_FLOW", json.dumps([str(tracker.tmp / "no-such-program")]))
    row = tracker.plan()["rows"][0]
    assert row["action"] == "needs-human" and "agent-flow" in row["reason"]
    assert files(tracker.work) == before


def test_agent_flow_that_disappears_after_planning_is_refused(tracker, monkeypatch):
    tracker.start([ticket("t-a")], [ticket("t-a", 2)], [ticket("t-a"), ticket("t-o")])
    tracker.plan()
    before = files(tracker.work)
    monkeypatch.setenv("FAST_FORWARD_AGENT_FLOW", json.dumps([str(tracker.tmp / "no-such-program")]))
    code, _, outcome = tracker.apply()
    assert code == 1 and outcome["result"] == "refused"
    assert files(tracker.work) == before


@pytest.mark.parametrize("failure", ["import:tickets.jsonl", "import:origin.jsonl", "export", "export:--actor"])
def test_agent_flow_failure_keeps_the_local_tickets(tracker, monkeypatch, failure):
    local = [ticket("t-a", 2, comments=[note("mine")]), ticket("t-local")]
    tracker.start([ticket("t-a")], local, [ticket("t-a"), ticket("t-o")])
    assert tracker.plan()["rows"][0]["action"] == "tracker-ff"
    monkeypatch.setenv("FAKE_FAIL", failure)
    code, repo, outcome = tracker.apply()
    assert code == 1 and outcome["result"] == "failed"
    assert repo["tracker_backup"] in outcome["reason"]
    after = board(tracker.work)
    assert "t-local" in after and after["t-a"]["comments"] == [note("mine")]


def test_failed_merge_keeps_the_local_tickets(tracker):
    old_local = [ticket("t-a", 2), ticket("t-local")]
    tracker.start([ticket("t-a")], old_local, [ticket("t-a"), ticket("t-o")], {"code.txt": "new\n"})
    old = g(tracker.work, "rev-parse", "HEAD")
    tracker.plan()
    hook = tracker.work / ".git" / "refs" / "heads" / "main.lock"  # git can't move the branch while this exists
    hook.write_bytes(b"")
    code, repo, outcome = tracker.apply()
    hook.unlink()
    assert code == 1 and outcome["result"] == "failed" and repo["tracker_backup"] in outcome["reason"]
    assert g(tracker.work, "rev-parse", "HEAD") == old
    assert {"t-a", "t-local"} <= set(board(tracker.work))


def test_ticket_lost_during_the_run_is_reported_as_failed(tracker, monkeypatch):
    tracker.start([ticket("t-a")], [ticket("t-a", 2), ticket("t-local")], [ticket("t-a"), ticket("t-o")])
    tracker.plan()
    monkeypatch.setenv("FAKE_DROP", "t-local")
    code, repo, outcome = tracker.apply()
    assert code == 1 and outcome["result"] == "failed"
    assert "t-local" in outcome["reason"] and repo["tracker_backup"] in outcome["reason"]
    assert "t-local" in board(tracker.work)  # put back from the backup


@pytest.mark.parametrize("where", ["store", "snapshot"])
def test_ticket_change_after_planning_is_refused(tracker, where):
    tracker.start([ticket("t-a")], [ticket("t-a", 2)], [ticket("t-a"), ticket("t-o")])
    tracker.plan()
    if where == "store":
        extra = tracker.tmp / "extra.jsonl"
        extra.write_bytes(jsonl(ticket("t-a", 3)).encode())
        kept = (tracker.work / SNAP).read_bytes()
        tracker.flow("import", str(extra))
        (tracker.work / SNAP).write_bytes(kept)
    else:
        (tracker.work / SNAP).write_bytes(jsonl(ticket("t-a", 3)).encode())
    before = files(tracker.work)
    code, _, outcome = tracker.apply()
    assert code == 1 and outcome["result"] == "refused" and "tracker" in outcome["reason"]
    assert files(tracker.work) == before


@pytest.mark.parametrize("incoming", [True, False])
def test_second_changed_file_needs_human(tracker, incoming):
    tracker.start([ticket("t-a")], [ticket("t-a", 2)], [ticket("t-a"), ticket("t-o")],
                  {"a.txt": "theirs\n"} if incoming else None)
    (tracker.work / "a.txt").write_bytes(b"mine\n")
    before = files(tracker.work)
    assert [r["action"] for r in tracker.plan()["rows"]] == ["needs-human"]
    assert files(tracker.work) == before


def test_staged_and_changed_again_needs_human(tracker):
    tracker.start([ticket("t-a")], [ticket("t-a", 2)], [ticket("t-a"), ticket("t-o")])
    g(tracker.work, "add", SNAP)
    assert tracker.plan()["rows"][0]["action"] == "tracker-ff"
    (tracker.work / SNAP).write_bytes(jsonl(ticket("t-a", 3)).encode())
    assert tracker.plan()["rows"][0]["action"] == "needs-human"


def test_unreadable_snapshot_needs_human(tracker):
    tracker.start([ticket("t-a")], [ticket("t-a", 2)], [ticket("t-a"), ticket("t-o")])
    (tracker.work / SNAP).write_bytes(b"<<<<<<< not json\n")
    assert tracker.plan()["rows"][0]["action"] == "needs-human"


@pytest.mark.skipif(not shutil.which("agent-flow"), reason="agent-flow is not installed")
def test_tracker_ff_with_the_real_agent_flow(env, tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_FLOW_REGISTRY", str(tmp_path / "registry.json"))
    real = Tracker(tmp_path, monkeypatch, [shutil.which("agent-flow")])
    base = [ticket("t-aaaaa"), ticket("t-bbbbb")]
    local = [ticket("t-aaaaa", 2, comments=[note("mine")], acceptance=[criterion("Verified", "ran it")]),
             ticket("t-bbbbb"), ticket("t-ccccc")]
    new = real.start(base, local, [ticket("t-aaaaa"), ticket("t-bbbbb", 3, title="Renamed"), ticket("t-ddddd")])
    entry = real.plan()
    assert entry["rows"][0]["action"] == "tracker-ff", entry
    code, repo, _ = real.apply()
    assert code == 0, repo
    assert g(real.work, "rev-parse", "HEAD") == new
    after = board(real.work)
    assert {k: v["version"] for k, v in after.items()} == {"t-aaaaa": 2, "t-bbbbb": 3, "t-ccccc": 1, "t-ddddd": 1}
    assert after["t-aaaaa"]["comments"][0]["body"] == "mine"
    assert after["t-aaaaa"]["acceptance"][0]["evidence"] == "ran it"
    assert not (tmp_path / "elsewhere").exists() and not (tmp_path / "elsewhere.db").exists()


@pytest.mark.skipif(not shutil.which("agent-flow"), reason="agent-flow is not installed")
def test_real_agent_flow_import_that_would_drop_a_comment_needs_human(env, tmp_path, monkeypatch):
    real = Tracker(tmp_path, monkeypatch, [shutil.which("agent-flow")])
    real.start([ticket("t-aaaaa")], [ticket("t-aaaaa", 2, comments=[note("mine")])], [ticket("t-aaaaa", 5)])
    row = real.plan()["rows"][0]
    assert row["action"] == "needs-human" and "t-aaaaa" in row["reason"]
