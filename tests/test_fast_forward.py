"""Tests for the fast-forward skill's harness (inventory, plan, apply) against temp repos with a local origin."""

from __future__ import annotations

import hashlib
import json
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
    stub.write_text(f"import json\nprint(json.dumps([{{'number': 7, 'headRefOid': '{head}', 'url': 'u'}}]))\n",
                    encoding="utf-8")
    monkeypatch.setenv("FAST_FORWARD_GH", json.dumps([sys.executable, str(stub)]))
    assert actions(plan(work, tmp_path, "--gh")) == ["ff-ref", "switch"]
    stub.write_text("import json\nprint(json.dumps([{'number': 7, 'headRefOid': '0' * 40, 'url': 'u'}]))\n",
                    encoding="utf-8")
    assert actions(plan(work, tmp_path, "--gh")) == ["ff-ref"]  # merged at an older head: later commits not covered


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
