"""flow-tracks collector: real git repositories in tmp_path; gh and agent-flow are always faked."""
from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

PATH = Path(__file__).resolve().parents[1] / ".claude/skills/flow-tracks/scripts/collect.py"
spec = importlib.util.spec_from_file_location("flow_tracks_collect", PATH)
collect = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = collect
spec.loader.exec_module(collect)

NOW = datetime.now(timezone.utc)
SINCE = NOW - timedelta(days=7)
RECENT = (NOW - timedelta(days=1)).isoformat()
OLD = (NOW - timedelta(days=40)).isoformat()


def git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


def make_repo(path: Path, remote: str | None = None) -> Path:
    path.mkdir(parents=True)
    git(path, "init", "-q", "-b", "main")
    git(path, "config", "user.email", "me@example.com")
    git(path, "config", "user.name", "Me")
    git(path, "config", "commit.gpgsign", "false")
    if remote:
        git(path, "remote", "add", "origin", remote)
    commit(path, "feat: mine")
    return path


def commit(path: Path, subject: str, email: str = "me@example.com") -> None:
    git(path, "commit", "-q", "--allow-empty", "-m", subject, f"--author=Someone <{email}>")


@pytest.fixture
def tools(monkeypatch):
    """Fake gh and agent-flow. Set replies by a substring of the command; anything else fails."""
    replies: dict[str, object] = {}
    calls: list[list[str]] = []
    real = collect.run

    def fake(args, cwd=None, timeout=60):
        if args[0] == "git":
            calls.append(args)
            return real(args, cwd, timeout)
        calls.append(args)
        for key, reply in replies.items():
            if key in " ".join(args):
                return json.dumps(reply), ""
        return None, f"{args[0]} not installed"

    monkeypatch.setattr(collect, "run", fake)
    return replies, calls


def report(capsys, *args: str) -> dict:
    assert collect.main([*args, "--json"]) == 0
    return json.loads(capsys.readouterr().out)


def ticket(id_: str, status: str, **extra) -> dict:
    return {"id": id_, "type": "feature", "title": f"Title {id_}", "status": status, "updated_at": RECENT,
            "created_at": OLD, "closed_at": RECENT if status == "done" else None, "labels": [], **extra}


@pytest.mark.parametrize("url", [
    "https://github.com/Acme/Widget.git", "git@github.com:acme/widget.git",
    "ssh://git@github.com/acme/widget", "https://user@github.com/acme/widget/",
])
def test_remote_forms_compare_equal(url):
    assert collect.normalize_remote(url) == "github.com/acme/widget"


def test_worktrees_clones_and_renamed_remotes_are_one_repository(tmp_path, tools, capsys):
    replies, _ = tools
    for name in ("old-name", "widget"):
        replies[f"repo view acme/{name}"] = {"nameWithOwner": "acme/widget"}
    main = make_repo(tmp_path / "src" / "widget", "https://github.com/acme/widget.git")
    git(main, "worktree", "add", "-q", "-b", "topic", str(tmp_path / "src" / "widget-topic"))
    make_repo(tmp_path / "src" / "clone", "git@github.com:acme/old-name.git")
    data = report(capsys, "--root", str(tmp_path / "src"), "--repo", str(main))
    assert [r["name"] for r in data["repositories"]] == ["widget"]
    assert data["repositories"][0]["checkouts"] == 2


def test_works_without_tracker_or_gh_and_says_what_it_could_not_read(tmp_path, tools, capsys):
    repo = make_repo(tmp_path / "plain", "https://github.com/acme/plain.git")
    data = report(capsys, "--all", "--repo", str(repo), "--repo", str(tmp_path / "missing-is-not-git"))
    entry = data["repositories"][0]
    assert entry["subjects"] == ["feat: mine"]
    assert "tracker" not in entry
    assert {"source": "pull requests", "reason": "gh not installed"} in entry["unread"]
    assert {u["source"] for u in data["unread"]} == {
        "agent-flow project registry", "GitHub login", str(tmp_path / "missing-is-not-git")}


def test_unreadable_tracker_is_reported_not_empty(tmp_path, tools, capsys):
    repo = make_repo(tmp_path / "tracked")
    (repo / ".agent-flow").mkdir()
    entry = report(capsys, "--repo", str(repo), "--no-prs")["repositories"][0]
    assert entry["unread"] == [{"source": "tracker", "reason": "agent-flow not installed"}]
    assert "tracker" not in entry


def test_only_the_users_commits_count_unless_everyone(tmp_path, tools, capsys):
    repo = make_repo(tmp_path / "fork")
    commit(repo, "upstream work", "stranger@example.com")
    args = ("--repo", str(repo), "--no-prs")
    assert report(capsys, *args)["repositories"][0]["commits"] == 1
    assert report(capsys, *args, "--everyone")["repositories"][0]["commits"] == 2


def test_quiet_repositories_are_named(tmp_path, tools, capsys):
    repo = tmp_path / "src" / "idle"
    repo.mkdir(parents=True)
    git(repo, "init", "-q")
    git(repo, "config", "user.email", "me@example.com")
    data = report(capsys, "--root", str(repo.parent), "--no-prs")
    assert data["repositories"] == []
    assert data["quiet"] == ["idle"]
    # A project the user is in or named is always reported, even when nothing happened there.
    assert [r["name"] for r in report(capsys, "--repo", str(repo), "--no-prs")["repositories"]] == ["idle"]


def test_default_is_the_current_project_only(tmp_path, tools, capsys, monkeypatch):
    replies, calls = tools
    here, other = make_repo(tmp_path / "here"), make_repo(tmp_path / "other")
    replies["workspaces list"] = {"workspaces": [{"root": str(other), "available": True}]}
    (here / "sub").mkdir()
    monkeypatch.chdir(here / "sub")
    assert [r["name"] for r in report(capsys, "--no-prs")["repositories"]] == ["here"]
    assert not any(c[0] == "agent-flow" for c in calls)
    assert {r["name"] for r in report(capsys, "--no-prs", "--all")["repositories"]} == {"here", "other"}


def test_a_workspace_folder_covers_the_repositories_in_it(tmp_path, tools, capsys, monkeypatch):
    for name in ("one", "two"):
        make_repo(tmp_path / "workspace" / name)
    monkeypatch.chdir(tmp_path / "workspace")
    assert {r["name"] for r in report(capsys, "--no-prs")["repositories"]} == {"one", "two"}
    (tmp_path / "empty").mkdir()
    monkeypatch.chdir(tmp_path / "empty")
    data = report(capsys, "--no-prs")
    assert data["repositories"] == []
    assert data["unread"] == [{"source": str(tmp_path / "empty"), "reason": "no git repository here or directly under it"}]


def test_current_checkout_is_described(tmp_path, tools, capsys, monkeypatch):
    main = make_repo(tmp_path / "widget")
    topic = tmp_path / "widget-topic"
    git(main, "worktree", "add", "-q", "-b", "topic", str(topic))
    (topic / "draft.txt").write_text("x", encoding="utf-8")
    monkeypatch.chdir(topic)
    entry = report(capsys, "--no-prs")["repositories"][0]
    assert Path(entry["path"]) == main
    assert Path(entry["checkout"].pop("path")) == topic
    assert entry["checkout"] == {"branch": "topic", "uncommitted": 1}
    git(topic, "checkout", "-q", "--detach")
    assert collect.main(["--no-prs"]) == 0
    assert "on detached HEAD, 1 uncommitted files" in capsys.readouterr().out


def test_epic_progress_ignores_cancelled_children_and_old_epics():
    epic = {"type": "epic"}
    result = collect.summarize_tickets([
        ticket("x-epic1", "in_progress", **epic), ticket("x-old01", "in_progress", **epic, updated_at=OLD),
        ticket("x-aaaaa", "done", parent="x-epic1"), ticket("x-bbbbb", "ready", parent="x-epic1"),
        ticket("x-ccccc", "cancelled", parent="x-epic1"),
    ], SINCE, NOW)
    assert [(e["id"], e["done"], e["total"]) for e in result["epics"]] == [("x-epic1", 1, 2)]
    assert result["done_count"] == 1
    assert result["in_flight"] == []


def test_stale_status_is_flagged():
    merged = [{"number": 7, "headRefName": "af/x-aaaaa-some-slug"}]
    result = collect.summarize_tickets([
        ticket("x-aaaaa", "review"), ticket("x-aaaa", "review"),
        ticket("x-bbbbb", "in_progress", lease_until=OLD), ticket("x-ccccc", "blocked", updated_at=OLD),
    ], SINCE, NOW, merged)
    rows = {r["id"]: r for r in result["in_flight"]}
    assert rows["x-aaaaa"]["merged_pr"] == 7
    assert "merged_pr" not in rows["x-aaaa"]
    assert rows["x-bbbbb"]["lease_expired"] is True
    assert result["stale_in_flight"] == ["x-ccccc (blocked)"]


def test_pull_requests_filter_by_author_and_period(tools):
    replies, _ = tools
    pr = {"number": 1, "title": "t", "url": "u", "author": {"login": "Me"}, "createdAt": RECENT, "headRefName": "b"}
    check = [{"conclusion": "FAILURE"}, {"conclusion": "SUCCESS"}]
    replies["--state open"] = [
        {**pr, "updatedAt": OLD, "baseRefName": "main", "statusCheckRollup": check},
        {**pr, "number": 2, "author": {"login": "other"}, "updatedAt": RECENT, "baseRefName": "main"}]
    replies["--state merged"] = [{**pr, "number": 3, "mergedAt": RECENT}, {**pr, "number": 4, "mergedAt": OLD}]
    result, err = collect.pull_requests({"key": "github.com/acme/widget"}, SINCE, "me")
    assert err == ""
    assert [(p["number"], p["checks"], p["stale"]) for p in result["open"]] == [(1, "failing", True)]
    assert [p["number"] for p in result["merged"]] == [3]
    assert result["partial"] is False


def test_collector_runs_only_reading_commands(tmp_path, tools, capsys):
    replies, calls = tools
    repo = make_repo(tmp_path / "tracked", "https://github.com/acme/tracked.git")
    (repo / ".agent-flow").mkdir()
    replies["agent-flow list"] = [ticket("x-aaaaa", "in_progress")]
    replies["workspaces list"] = {"workspaces": [{"root": str(repo), "available": True}]}
    replies["api user"] = {"login": "me"}
    replies["pr list"] = []
    assert collect.main(["--all", "--repo", str(repo)]) == 0
    assert "x-aaaaa in_progress" in capsys.readouterr().out
    seen = {tuple(c[:3]) if c[0] != "git" else tuple(c[:2]) for c in calls}
    assert seen <= {("git", "rev-parse"), ("git", "config"), ("git", "log"), ("git", "for-each-ref"),
                    ("git", "--no-optional-locks"),
                    ("agent-flow", "workspaces", "list"), ("agent-flow", "list", "--all"),
                    ("gh", "repo", "view"), ("gh", "api", "user"), ("gh", "pr", "list")}
    assert all("--get" in c for c in calls if c[:2] == ["git", "config"])
    assert all(c[2] == "status" for c in calls if c[1] == "--no-optional-locks")
