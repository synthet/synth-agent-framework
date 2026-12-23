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
def tools(monkeypatch, tmp_path):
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
    (tmp_path / "claude" / "projects").mkdir(parents=True)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))  # never the real sessions
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex"))
    (tmp_path / "share").mkdir()
    monkeypatch.setenv("CROSS_PC_SHARE", str(tmp_path / "share"))  # never the real share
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


def test_work_in_a_second_clone_is_counted_once(tmp_path, tools, capsys, monkeypatch):
    replies, _ = tools
    seed = make_repo(tmp_path / "seed")
    for name in ("a", "b"):
        git(tmp_path, "clone", "-q", str(seed), str(tmp_path / "src" / name))
        git(tmp_path / "src" / name, "config", "user.email", "me@example.com")
        git(tmp_path / "src" / name, "config", "user.name", "Me")
        (tmp_path / "src" / name / ".agent-flow").mkdir()
    git(tmp_path / "src" / "b", "switch", "-q", "-c", "only-b")
    commit(tmp_path / "src" / "b", "feat: only in b")
    old, new = ticket("x-aaaaa", "in_progress", version=1), ticket("x-aaaaa", "done", version=2)
    replies[f"-C {tmp_path / 'src' / 'a'}"] = [old]
    replies[f"-C {tmp_path / 'src' / 'b'}"] = [new, ticket("x-bbbbb", "review")]
    entry = report(capsys, "--no-prs", "--root", str(tmp_path / "src"))["repositories"][0]
    assert entry["commits"] == 2
    assert "only-b" in [b["name"] for b in entry["branches"]]
    assert entry["clones"] == [str(tmp_path / "src" / "a"), str(tmp_path / "src" / "b")]
    assert (entry["tracker"]["done_count"], entry["tracker"]["in_flight_count"]) == (1, 1)


def session(tmp_path: Path, name: str, cwd: Path, title: str | None, at: str = RECENT, entrypoint: str = "cli",
            pr: tuple[str, int] | None = None) -> None:
    turn = {"type": "user", "cwd": str(cwd), "gitBranch": "topic", "entrypoint": entrypoint, "timestamp": at,
            "message": {"content": 'private words, and a quoted "type":"ai-title" line'}}
    lines: list[dict] = [{"type": "mode"}, turn]
    if title:
        lines += [{"type": "ai-title", "aiTitle": "First guess"}, {"type": "ai-title", "aiTitle": title}]
    if pr:
        lines.append({"type": "pr-link", "prRepository": pr[0], "prNumber": pr[1], "timestamp": at})
    folder = tmp_path / "claude" / "projects" / "any-folder"
    folder.mkdir(exist_ok=True)
    (folder / f"{name}.jsonl").write_text(
        "".join(json.dumps(line, separators=(",", ":")) + "\n" for line in lines) + '{"type":"cut off', encoding="utf-8")


def test_sessions_are_listed_by_title_without_their_words(tmp_path, tools, capsys):
    repo = make_repo(tmp_path / "widget", "https://github.com/acme/widget.git")
    tree = tmp_path / "elsewhere" / "topic"
    git(repo, "worktree", "add", "-q", "-b", "topic", str(tree))
    away = tmp_path / "away"
    session(tmp_path, "in-subfolder", repo / "src", "Fix the widget")
    session(tmp_path, "in-worktree", tree, "Topic work")
    session(tmp_path, "by-pr", away, "Release train", pr=("Acme/Widget", 7))
    session(tmp_path, "unrelated", away, "Something else", pr=("acme/other", 8))
    session(tmp_path, "lookalike", tmp_path / "widget-two", "Other widget")
    session(tmp_path, "old", repo, "Long ago", at=OLD)
    session(tmp_path, "headless", repo, "Scripted", entrypoint="sdk-cli")
    session(tmp_path, "untitled", repo, None)
    entry = report(capsys, "--repo", str(repo))["repositories"][0]
    rows = {s["title"]: s for s in entry["sessions"]}
    assert set(rows) == {"Fix the widget", "Topic work", "Release train"}
    assert entry["session_count"] == 3
    assert entry["sessions_left_out"] == {"scripted": 1, "untitled": 1}
    assert rows["Release train"]["prs"] == [7]
    assert rows["Release train"]["from"] == str(away)
    assert "from" not in rows["Topic work"]
    assert collect.main(["--repo", str(repo)]) == 0
    out = capsys.readouterr().out
    assert "Release train" in out and "#7" in out
    assert "private words" not in out
    assert "sessions left out: 1 scripted, 1 untitled" in out
    assert "sessions" not in report(capsys, "--repo", str(repo), "--no-sessions")["repositories"][0]


def append(tmp_path: Path, name: str, *lines: str) -> None:
    path = tmp_path / "claude" / "projects" / "any-folder" / f"{name}.jsonl"
    with path.open("a", encoding="utf-8") as handle:
        handle.write("".join("\n" + line for line in lines))


def turn_in(cwd: Path, at: str = RECENT, branch: str = "other") -> str:
    return json.dumps({"type": "user", "cwd": str(cwd), "gitBranch": branch, "entrypoint": "cli", "timestamp": at},
                      separators=(",", ":"))


def test_a_session_counts_for_every_folder_it_worked_in(tmp_path, tools, capsys):
    repo, away = make_repo(tmp_path / "widget"), tmp_path / "away"
    away.mkdir()
    session(tmp_path, "moved-on", repo, "Started here")
    append(tmp_path, "moved-on", *[turn_in(repo, branch="topic")] * 50, turn_in(away))
    session(tmp_path, "long-gone", repo, "Here only long ago", at=OLD)
    append(tmp_path, "long-gone", turn_in(away))
    quoted = {"type": "user", "cwd": str(away), "timestamp": RECENT, "entrypoint": "cli", "input": {"cwd": str(repo)}}
    session(tmp_path, "mentions", away, "Only names the folder")
    append(tmp_path, "mentions", json.dumps(quoted, separators=(",", ":")))
    data = report(capsys, "--repo", str(repo), "--no-prs")
    rows = data["repositories"][0]["sessions"]
    assert [(s["title"], s["branch"]) for s in rows] == [("Started here", "topic")]
    assert data["unread"] == []


def test_sessions_from_removed_worktrees(tmp_path, tools, capsys):
    repo = make_repo(tmp_path / "widget")
    session(tmp_path, "usual-layout", tmp_path / "widget.worktrees" / "gone" / "src", "Merged and cleaned up")
    session(tmp_path, "anywhere", tmp_path / "scratch" / "gone", "Cannot be placed")
    data = report(capsys, "--repo", str(repo), "--no-prs")
    assert [s["title"] for s in data["repositories"][0]["sessions"]] == ["Merged and cleaned up"]
    assert [u["source"] for u in data["unread"]] == ["session folders"]
    assert data["unread"][0]["reason"].endswith(f"unknown: {tmp_path / 'scratch'}")


ODD_LINES = [
    '["type":"pr-link"]', '[{"type":"pr-link"}]', '"\\"type\\":\\"pr-link\\""',
    '{"type":"pr-link","prRepository":7,"prNumber":1}', '{"type":"pr-link","prRepository":"acme/widget","prNumber":null}',
    '{"cwd":null,"timestamp":null}', '{"cwd":"x","timestamp":null}', '{"cwd":"x","timestamp":5}',
    '{"cwd":"x","timestamp":"yesterday"}', '{"type":"ai-title","aiTitle":null}', '{"type":"ai-title","aiTitle":["x"]}',
    '{"type":"ai-title","x":' + "[" * 100_000 + "]" * 100_000 + "}",
    '{"x":[' + ",".join(['{"type":"pr-link"}'] * 20_000) + "]}",
]


def test_odd_records_do_not_stop_the_recap(tmp_path, tools, capsys, monkeypatch):
    repo = make_repo(tmp_path / "widget", "https://github.com/acme/widget.git")
    session(tmp_path, "odd", repo, f"Still {chr(0xD800)} listed", pr=("acme/widget", 7))
    append(tmp_path, "odd", *ODD_LINES)
    entry = report(capsys, "--repo", str(repo))["repositories"][0]
    assert [(s["title"], s["prs"]) for s in entry["sessions"]] == [("Still ? listed", [7])]
    assert collect.main(["--repo", str(repo)]) == 0
    capsys.readouterr().out.encode("utf-8")

    def broken(path: Path) -> None:
        raise TypeError("a shape nobody expected")

    monkeypatch.setattr(collect, "read_session", broken)
    data = report(capsys, "--repo", str(repo), "--no-prs")
    assert data["repositories"][0]["commits"] == 1
    assert data["unread"] == [{"source": "Claude Code sessions", "reason": "1 files could not be read"}]


def test_missing_session_folder_is_reported(tmp_path, tools, capsys, monkeypatch):
    repo = make_repo(tmp_path / "widget")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "nowhere"))
    data = report(capsys, "--repo", str(repo), "--no-prs")
    assert data["unread"] == [{"source": "Claude Code sessions", "reason": f"no folder {tmp_path / 'nowhere' / 'projects'}"}]


def test_codex_sessions_use_only_index_and_rollout_metadata(tmp_path, tools, capsys):
    repo = make_repo(tmp_path / "widget")
    codex = tmp_path / "codex"
    rollouts = codex / "sessions" / "2026" / "12" / "20"
    rollouts.mkdir(parents=True)
    index = [{"id": "interactive", "thread_name": "Fix the widget"}, {"id": "worker", "thread_name": "Review"}]
    (codex / "session_index.jsonl").write_text("\n".join(map(json.dumps, index)), encoding="utf-8")
    for entry, source in zip(index, ("cli", {"subagent": "review"})):
        meta = {"type": "session_meta", "payload": {
            "id": entry["id"], "cwd": str(repo), "source": source, "git": {"branch": "topic"},
        }}
        (rollouts / f"rollout-{entry['id']}.jsonl").write_text(
            json.dumps(meta) + '\n{"type":"event_msg","payload":{"message":"private words"}}\n', encoding="utf-8"
        )
    entry = report(capsys, "--repo", str(repo), "--no-prs")["repositories"][0]
    assert [(s["title"], s["branch"], s["harness"]) for s in entry["sessions"]] == [
        ("Fix the widget", "topic", "codex"),
    ]
    assert entry["sessions_left_out"]["scripted"] == 1
    assert "private words" not in json.dumps(entry)


def test_exported_chats_in_the_checkout_root_are_listed(tmp_path, tools, capsys):
    repo = make_repo(tmp_path / "widget")
    day = (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d")
    (repo / f"{day}-101500-fix-the-widget.txt").write_text(" Claude Code v2.1.0\n\n> private words\n", encoding="utf-8")
    (repo / f"{day}-111500-plan.md").write_text("# Chat export\n\n- Harness: Codex\n", encoding="utf-8")
    (repo / f"{day}-121500-meeting-notes.md").write_text("# Notes\n", encoding="utf-8")
    (repo / f"{day}-131500-antigravity-session.md").write_text(
        "# Antigravity conversation\n\n- **Conversation ID:** `c1`\n", encoding="utf-8")
    (repo / f"{day}-141500-review.md").write_text("# Codex conversation\n\n## User\n\nreview it\n", encoding="utf-8")
    (repo / f"{day}-091500-old-cursor.md").write_text("# Chat export\n\n- Transcript: `t1`\n\n## User\n\nhi\n", encoding="utf-8")
    (repo / f"{day}-081500-old-antigravity.md").write_text(
        "# Chat export\n\n## User\n\nhi\n\n## Assistant\n\n**Tool Call: `read_file`**\n", encoding="utf-8")
    (repo / "2020-01-01-101500-old.txt").write_text("Claude Code v1", encoding="utf-8")
    (repo / "requirements.txt").write_text("Claude Code v1", encoding="utf-8")
    entry = report(capsys, "--repo", str(repo), "--no-prs")["repositories"][0]
    assert [(Path(x["file"]).name, x["harness"]) for x in entry["exports"]] == [
        (f"{day}-141500-review.md", "codex"), (f"{day}-131500-antigravity-session.md", "antigravity"),
        (f"{day}-111500-plan.md", "codex"), (f"{day}-101500-fix-the-widget.txt", "claude"),
        (f"{day}-091500-old-cursor.md", "cursor"), (f"{day}-081500-old-antigravity.md", "antigravity")]
    assert collect.main(["--repo", str(repo), "--no-prs"]) == 0
    out = capsys.readouterr().out
    assert "fix-the-widget.txt (claude)" in out and "antigravity-session.md (antigravity)" in out
    assert "private words" not in out and "review it" not in out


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
    assert Path(entry["here"][0].pop("path")) == topic
    assert entry["here"] == [{"branch": "topic", "uncommitted": 1}]
    both = report(capsys, "--no-prs", "--repo", str(main), "--repo", str(topic))["repositories"][0]
    assert [c["branch"] for c in both["here"]] == ["main", "topic"]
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
    assert seen <= {("git", "rev-parse"), ("git", "config"), ("git", "log"), ("git", "for-each-ref"), ("git", "worktree"),
                    ("git", "--no-optional-locks"), ("git", "symbolic-ref"), ("git", "rev-list"), ("git", "show"),
                    ("agent-flow", "workspaces", "list"), ("agent-flow", "list", "--all"),
                    ("gh", "repo", "view"), ("gh", "api", "user"), ("gh", "pr", "list"), ("gh", "search", "prs")}
    assert all("--get" in c for c in calls if c[:2] == ["git", "config"])
    assert all(c[2] == "--short" and len(c) == 4 for c in calls if c[:2] == ["git", "symbolic-ref"])
    assert all(c[2] == "list" for c in calls if c[:2] == ["git", "worktree"])
    assert all(c[2] == "status" for c in calls if c[1] == "--no-optional-locks")


# ------------------------------------------------------------------ development tracks

def pull(number: int, title: str, branch: str, **extra) -> dict:
    return {"number": number, "title": title, "url": "u", "author": {"login": "me"}, "createdAt": RECENT, "body": "",
            "headRefName": branch, "mergedAt": RECENT, **extra}


def raw(name: str, tickets: list[dict] = (), prs: list[dict] = (), branches: list[dict] = (), direct: list[str] = ()) -> dict:
    return {"name": name, "keys": {f"github.com/acme/{name}"}, "folders": [name], "tickets": {t["id"]: t for t in tickets},
            "prs": list(prs), "branches": list(branches), "direct": list(direct)}


def worked(id_: str, title: str, **extra) -> dict:
    return {"id": id_, "title": title, "at": RECENT, "repo": "app", **extra}


def branch(name: str, **extra) -> dict:
    return {"name": name, "last": RECENT, "ahead": 1, "unpushed": 0, "uncommitted": 0, "remote": False, **extra}


def grouped(repos: list[dict], sessions: list[dict] = ()) -> dict:
    data = collect.tracks.Builder(repos, list(sessions), SINCE, NOW).build()
    for kind, c in data["coverage"].items():
        assert c["total"] == c["in_tracks"] + c["smaller_work"] + c["unplaced"], kind
    return data


def test_an_epic_collects_work_from_every_repository():
    epic = ticket("x-epic1", "in_progress", type="epic", title="One login")
    plan = [epic, ticket("x-aaaaa", "done", parent="x-epic1"), ticket("x-bbbbb", "ready", parent="x-epic1", priority="p1"),
            ticket("x-ccccc", "backlog", parent="x-epic1"), ticket("x-loose", "done")]
    data = grouped([
        raw("plan", plan),
        raw("app", prs=[pull(1, "feat: form", "af/x-aaaaa-form"), pull(2, "feat: more", "topic", body="Refs x-aaaaa"),
                        pull(3, "feat: sso (x-aaaaa)", "sso"), pull(4, "af-tools: about x-aaaaaa", "af/x-aaaaaa-other")])])
    track = next(t for t in data["tracks"] if t["key"] == "x-epic1")
    assert (track["title"], track["stage"], track["repositories"]) == ("One login", "landed, more to do", ["plan", "app"])
    assert [pr["number"] for pr in track["landed_prs"]] == [1, 2, 3]
    assert track["tickets_by_stage"] == {"planned": 2, "done": 1}
    assert track["next"] == ["start x-bbbbb (p1): Title x-bbbbb"]
    assert data["coverage"]["pull requests"] == {"total": 4, "in_tracks": 3, "smaller_work": 1, "unplaced": 0}


def test_a_session_joins_no_tracks():
    plan = [ticket("x-epic1", "in_progress", type="epic", title="First"), ticket("x-epic2", "in_progress", type="epic", title="Second"),
            ticket("x-aaaaa", "done", parent="x-epic1", owner="claude:12345678"),
            ticket("x-bbbbb", "done", parent="x-epic2", owner="claude:12345678")]
    data = grouped([raw("app", plan)], [worked("12345678-aaaa", "Both"), worked("99999999-aaaa", "Only talk")])
    assert {t["title"]: [s["title"] for s in t["sessions"]] for t in data["tracks"]} == {"First": ["Both"], "Second": ["Both"]}
    assert [s["title"] for s in data["unplaced"]["sessions"]] == ["Only talk"]
    assert data["coverage"]["sessions"] == {"total": 2, "in_tracks": 1, "smaller_work": 0, "unplaced": 1}


def test_loose_work_is_grouped_by_subject_then_by_session():
    data = grouped([raw("app", [
        ticket("x-aaaaa", "done", title="importer: read zip files"), ticket("x-bbbbb", "done", title="importer: skip links"),
        ticket("x-ccccc", "done", title="Clean one thing", owner="claude:12345678"),
        ticket("x-ddddd", "done", title="Clean another", owner="claude:12345678"),
        ticket("x-eeeee", "done", title="Something else")],
        [pull(5, "chore(tracker): publish x-aaaaa", "tracker")])], [worked("12345678-aaaa", "spring-cleaning")])
    assert {t["title"]: len(t["landed_tickets"]) for t in data["tracks"]} == {"importer": 2, "spring-cleaning": 2}
    assert {t["title"] for t in data["smaller_work"]} == {"smaller work", "ticket file upkeep"}


def test_stages_and_next_steps():
    later = (NOW + timedelta(hours=1)).isoformat()

    def one(*tickets: dict, **parts) -> dict:
        epic = ticket("x-epic1", "in_progress", type="epic")
        return grouped([raw("app", [epic, *({**t, "parent": "x-epic1"} for t in tickets)], **parts)])["tracks"][0]

    ready_pr = {**pull(7, "feat: x-aaaaa", "b", checks="passing", mergeable="MERGEABLE", stale=False)}
    del ready_pr["mergedAt"]
    assert one(ticket("x-aaaaa", "in_progress", lease_until=later, owner="codex:1"))["stage"] == "building"
    assert one(ticket("x-aaaaa", "in_progress", lease_until=OLD))["stage"] == "stalled"
    waiting = one(ticket("x-aaaaa", "blocked", unblock_condition="the owner decides"))
    assert (waiting["stage"], waiting["now"]) == ("blocked", ["x-aaaaa: blocked until the owner decides"])
    review = one(ticket("x-aaaaa", "in_progress", lease_until=OLD), prs=[ready_pr])
    assert review["stage"] == "in review"
    assert review["now"][0] == "app#7 (x-aaaaa): its ticket is in progress (checks pass, no conflicts)"
    assert one(ticket("x-aaaaa", "done"), prs=[ready_pr])["now"] == ["app#7 (x-aaaaa): ready to merge (checks pass, no conflicts)"]
    asked = one(ticket("x-aaaaa", "done"), prs=[{**ready_pr, "reviewDecision": "CHANGES_REQUESTED"}])
    assert asked["now"] == ["app#7 (x-aaaaa): make the changes its reviewer asked for"]
    merged = one(ticket("x-aaaaa", "review"), prs=[pull(8, "feat: x", "af/x-aaaaa-x")])
    assert merged["stage"] == "landed, more to do"
    assert merged["next"] == ["close if complete, its PR is merged: x-aaaaa (#8)"]
    # A ticket waits for its reviewer, however long ago it was submitted.
    assert one(ticket("x-aaaaa", "review", updated_at=OLD))["stage"] == "in review"
    # An old draft or an expired claim doesn't make a track that landed work this week stand still.
    draft = {**ready_pr, "isDraft": True, "stale": True, "updatedAt": OLD}
    alone = one(ticket("x-aaaaa", "backlog"), prs=[draft])
    assert (alone["stage"], alone["now"]) == ("stalled", [f"app#7 (x-aaaaa): finish the draft (no change since {OLD[:10]})"])
    assert one(ticket("x-aaaaa", "backlog"), ticket("x-bbbbb", "done"), prs=[draft])["stage"] == "landed, more to do"
    expired = one(ticket("x-aaaaa", "in_progress", lease_until=OLD, owner="codex:1"), ticket("x-bbbbb", "done"))
    assert (expired["stage"], expired["now"]) == (
        "landed, more to do", ["x-aaaaa: claimed by codex:1, lease expired: Title x-aaaaa"])
    # Blocked means that nothing can be started.
    held = ticket("x-aaaaa", "blocked", unblock_condition="the owner decides")
    assert one(held, ticket("x-bbbbb", "backlog"))["stage"] == "blocked"
    assert one(held, ticket("x-bbbbb", "ready", blocked_by=["x-aaaaa"]))["stage"] == "blocked"
    assert one(held, ticket("x-bbbbb", "ready"))["stage"] == "planned"
    done = one(ticket("x-aaaaa", "done"), branches=[branch("af/x-aaaaa-x", last=OLD)])
    assert (done["stage"], done["branches"][0]["note"]) == ("finished", "leftover, its ticket is done")
    assert done["next"] == ["close the epic x-epic1: every ticket is done"]


def test_a_name_the_user_gave_wins_over_the_generated_title(tmp_path, tools, capsys):
    repo = make_repo(tmp_path / "widget")
    session(tmp_path, "named", repo, "Generated")
    append(tmp_path, "named", '{"type":"agent-name","agentName":"by-agent"}', '{"type":"custom-title","customTitle":"by-user"}')
    append(tmp_path, "named", '{"type":"ai-title","aiTitle":"Generated again"}')
    assert [s["title"] for s in report(capsys, "--repo", str(repo), "--no-prs")["repositories"][0]["sessions"]] == ["by-user"]


def test_unfinished_code_is_found_in_branches_and_worktrees(tmp_path, tools, capsys):
    replies, _ = tools
    seed = make_repo(tmp_path / "seed")
    repo = tmp_path / "widget"
    git(tmp_path, "clone", "-q", str(seed), str(repo))
    git(repo, "config", "user.email", "me@example.com")
    git(repo, "config", "user.name", "Me")
    (repo / ".agent-flow").mkdir()
    replies["agent-flow list"] = [ticket("x-aaaaa", "ready", type="feature")]
    for name in ("pushed", "squashed", "local"):
        git(repo, "switch", "-q", "-c", name, "main")
        commit(repo, f"feat: {name}")
        if name != "local":
            git(repo, "push", "-q", "-u", "origin", name)
    git(repo, "switch", "-q", "main")
    git(repo, "branch", "-D", "pushed")
    tree = tmp_path / "tree"
    git(repo, "worktree", "add", "-q", "-b", "draft", str(tree))
    (tree / "new.py").write_text("x", encoding="utf-8")
    (repo / ".agent-flow" / "tickets.jsonl").write_text("{}", encoding="utf-8")
    base = collect.default_ref(repo)
    assert base == "origin/main"
    after = (NOW + timedelta(hours=1)).isoformat()
    merged = [{"number": 3, "headRefName": "squashed", "mergedAt": after}]
    problems: list = []
    rows = {b["name"]: b for b in collect.unfinished(repo, base, SINCE, ["<me@example.com>"], merged, lambda *a: problems.append(a))}
    assert problems == []
    assert {n: (b["ahead"], b["unpushed"], b["uncommitted"], b["remote"]) for n, b in rows.items() if n != "main"} == {
        "local": (1, 1, 0, False), "pushed": (1, 0, 0, True), "draft": (0, 0, 1, False)}
    late = [{"number": 3, "headRefName": "squashed", "mergedAt": OLD}]
    again = {b["name"]: b for b in collect.unfinished(repo, base, SINCE, [], late, lambda *a: None)}
    assert again["squashed"]["note"] == "committed after PR #3 was merged"
    # Also in a repository with a tracker.
    data = report(capsys, "--repo", str(repo), "--no-prs")
    assert {"local", "draft"} <= {b["name"] for b in data["unplaced"]["branches"]}
    assert collect.main(["--repo", str(repo), "--no-prs"]) == 0
    assert "widget local (1 commits not merged, 1 not pushed" in capsys.readouterr().out.replace("seed local", "widget local")


def test_an_unreadable_worktree_is_reported(tmp_path, tools, monkeypatch):
    repo = make_repo(tmp_path / "widget")
    fake = collect.run
    monkeypatch.setattr(collect, "run", lambda a, cwd=None, timeout=60: (
        (None, "git timed out") if "status" in a else fake(a, cwd, timeout)))
    problems: list = []
    collect.unfinished(repo, "main", SINCE, [], [], lambda *a: problems.append(a))
    assert [(source.startswith("uncommitted files of"), reason) for source, reason, _ in problems] == [(True, "git timed out")]


LOG = """# Work log

## Goal

Private goal

## Done

- Built the parser

## Open

1. Finish x-aaaaa,
   then test it
   - a detail
2. Write the docs

## Waiting on the user

- {question}
"""


def share(tmp_path: Path) -> Path:
    """Two wrap-ups of one session on another PC, one recorded id, and private files that must never be read."""
    store = tmp_path / "share" / "private" / "session-logs"
    (store / "session-ids").mkdir(parents=True)
    for days, question in ((2, "Old question?"), (1, "Which color?")):
        folder = store / "wrapups" / f"{(datetime.now() - timedelta(days=days)):%Y-%m-%d-%H%M}-otherpc"
        folder.mkdir(parents=True)
        rows = [{"name": "parser-work", "session_id": "abcdef12-1", "cwd": "E:\\code\\widget.worktrees\\p",
                 "log": "E:\\code\\widget\\logs\\parser.md"},
                {"name": "far-away", "session_id": "abcdef12-2", "cwd": "/home/me/elsewhere", "log": "../../outside.md"}]
        (folder / "wrapup.json").write_text(json.dumps({"sessions": rows}), encoding="utf-8")
        (folder / "parser.md").write_text(LOG.format(question=question), encoding="utf-8")
    ids = [{"at": f"{datetime.now():%Y-%m-%dT%H:%M:%S}+0000", "agent": "codex", "name": "id-only", "session_id": "abcdef12-3",
            "cwd": "E:\\code\\widget"}, {"session_id": 5}, ["odd"]]
    (store / "session-ids" / "otherpc.jsonl").write_text("\n".join(map(json.dumps, ids)) + "\n{cut", encoding="utf-8")
    (store / "outside.md").write_text(LOG.format(question="SECRET"), encoding="utf-8")
    (tmp_path / "share" / "private" / "keys.txt").write_text("SECRET", encoding="utf-8")
    (store / "gadget").mkdir()
    (store / "gadget" / f"{datetime.now():%Y-%m-%d}-101500-try-the-gadget.txt").write_text("SECRET", encoding="utf-8")
    return store


def test_sessions_of_other_pcs_come_from_the_share(tmp_path, tools, capsys):
    share(tmp_path)
    repo = make_repo(tmp_path / "src" / "widget")
    data = report(capsys, "--repo", str(repo), "--no-prs")
    track = next(t for t in data["tracks"] if t["title"] == "parser-work")
    assert (track["stage"], track["repositories"]) == ("open in a session", ["widget"])
    log = track["sessions"][0]["log"]
    assert track["sessions"][0]["host"] == "otherpc"
    assert log["open"] == ["Finish x-aaaaa, then test it - a detail", "Write the docs"]
    assert log["waiting"] == ["Which color?"]
    assert [s["title"] for s in data["unplaced"]["sessions"]] == ["id-only"]
    assert data["elsewhere"] == [] and data["unread"] == []
    wide = report(capsys, "--root", str(tmp_path / "src"), "--no-prs")
    assert {(s["title"], s["repo"]) for s in wide["unplaced"]["sessions"]} == {("id-only", "widget"), ("far-away", "elsewhere")}
    assert [e["project"] for e in wide["elsewhere"]] == ["gadget"]
    assert "SECRET" not in json.dumps(wide)
    assert not report(capsys, "--repo", str(repo), "--no-prs", "--no-sessions")["tracks"]


def test_open_items_say_what_the_tracker_says_now(tmp_path):
    session_ = worked("abcdef12-1", "parser-work", log={"at": RECENT, "goal": [], "done": [], "waiting": [], "open": ["Finish x-aaaaa"]})
    data = grouped([raw("app", [ticket("x-aaaaa", "done")])], [session_])
    logs = [s["log"]["open"] for t in data["tracks"] + data["smaller_work"] for s in t["sessions"]]
    assert logs == [["Finish x-aaaaa [now x-aaaaa done]"]]


def test_a_branch_belongs_to_the_session_whose_log_names_its_ticket():
    log = {"at": RECENT, "goal": ["Test it on main"], "done": [], "waiting": [], "open": ["Score y-ab1cd"]}
    repos = [raw("app", branches=[branch("af/y-ab1cd-test"), branch("main"), branch("af/y-zz9zz-other")])]
    data = grouped(repos, [worked("abcdef12-1", "scoring", log=log)])
    assert [b["name"] for b in data["tracks"][0]["branches"]] == ["af/y-ab1cd-test"]
    assert [b["name"] for b in data["unplaced"]["branches"]] == ["main", "af/y-zz9zz-other"]


def test_no_share_is_no_gap_but_an_unreachable_one_is(tmp_path, tools, monkeypatch):
    assert collect.shared.read(SINCE) == ([], {}, [])
    monkeypatch.setenv("CROSS_PC_SHARE", str(tmp_path / "unplugged"))
    assert collect.shared.read(SINCE)[2] == [
        {"source": "session records of other PCs", "reason": "the synced share is not reachable"}]


def test_merged_tickets_are_not_ready_and_idle_epics_not_active():
    merged = [{"number": 7, "headRefName": "af/x-aaaaa-some-slug"}]
    epic = {"type": "epic", "updated_at": RECENT}
    result = collect.summarize_tickets([
        ticket("x-aaaaa", "ready"), ticket("x-bbbbb", "ready", parent="x-idle1"), ticket("x-idle1", "in_progress", **epic),
        ticket("x-busy1", "in_progress", **epic), ticket("x-ccccc", "in_progress", parent="x-busy1")], SINCE, NOW, merged)
    assert (result["ready_count"], result["ready_but_merged"]) == (1, ["x-aaaaa (PR #7)"])
    assert [e["id"] for e in result["epics"]] == ["x-busy1"]


def test_a_newer_published_ticket_wins(tmp_path, tools, capsys):
    replies, _ = tools
    seed = make_repo(tmp_path / "seed")
    (seed / ".agent-flow").mkdir()
    rows = [{"id": "x-aaaaa", "status": "done", "title": "T", "type": "bug", "updated_at": RECENT, "closed_at": RECENT,
             "acceptance": [{"verdict": "Verified"}], "deps": [{"id": "x-epic1", "kind": "parent"}]},
            {"id": "x-bbbbb", "status": "ready", "title": "T", "type": "bug", "updated_at": OLD},
            {"id": "x-ccccc", "status": "review", "title": "T", "type": "bug", "updated_at": RECENT}]
    (seed / ".agent-flow" / "tickets.jsonl").write_text("\n".join(map(json.dumps, rows)) + "\n[1]\n{cut", encoding="utf-8")
    git(seed, "add", "-A")
    commit(seed, "chore: tickets")
    git(tmp_path, "clone", "-q", str(seed), str(tmp_path / "widget"))
    replies["agent-flow list"] = [ticket("x-aaaaa", "review", updated_at=OLD), ticket("x-bbbbb", "in_progress")]
    tracker = report(capsys, "--repo", str(tmp_path / "widget"), "--no-prs")["repositories"][0]["tracker"]
    assert tracker["done_count"] == 1
    assert [t["id"] for t in tracker["in_flight"]] == ["x-bbbbb", "x-ccccc"]
    assert sorted(tracker["newer_elsewhere"]) == [
        "x-aaaaa review here, done on the remote", "x-ccccc missing here, review on the remote"]
    assert collect.published(json.dumps(rows[0]))["x-aaaaa"] | {} == {
        **{k: v for k, v in rows[0].items() if k != "acceptance"}, "parent": "x-epic1", "ac_total": 1, "ac_verified": 1}


def test_more_pull_requests_are_read_when_the_first_page_is_full(tools, monkeypatch):
    replies, calls = tools
    monkeypatch.setattr(collect, "PR_LIMIT", 2)
    replies["--limit 2 --state merged"] = [pull(n, "t", "b") for n in (1, 2)]
    replies["--limit 600 --state merged"] = [pull(n, "t", "b") for n in range(1, 6)]
    replies["--state open"] = []
    result, _ = collect.pull_requests({"key": "github.com/acme/widget"}, SINCE, "me")
    assert (result["merged_count"], result["partial"]) == (5, False)


def test_repositories_without_a_checkout_count_in_a_wide_recap(tmp_path, tools, capsys):
    replies, calls = tools
    repo = make_repo(tmp_path / "src" / "widget", "https://github.com/acme/widget.git")
    replies |= {"api user": {"login": "me"}, "repo view": {"nameWithOwner": "acme/widget"}, "pr list": []}

    def found(name: str, number: int, state: str, closed: str) -> dict:
        return {"number": number, "title": f"feat(sync): part {number}", "body": "", "url": "u", "state": state, "isDraft": False,
                "closedAt": closed, "updatedAt": RECENT, "repository": {"nameWithOwner": f"acme/{name}"}}

    replies["search prs"] = [found("widget", 1, "merged", RECENT), found("gadget", 2, "merged", RECENT),
                             found("gadget", 3, "open", "0001-01-01T00:00:00Z"), found("gadget", 4, "closed", RECENT),
                             found("gadget", 5, "merged", OLD)]
    data = report(capsys, "--root", str(repo.parent))
    assert data["not_cloned"] == [{"name": "gadget", "repository": "acme/gadget", "merged": 1, "open": 1}]
    track = next(t for t in data["tracks"] if t["title"] == "sync")
    assert (track["repositories"], track["stage"]) == (["gadget"], "in review")
    calls.clear()
    assert report(capsys, "--repo", str(repo))["not_cloned"] == []
    assert not any("search" in c for c in calls)


def test_the_digest_leaves_no_track_out(tmp_path, tools, capsys):
    tickets = [ticket(f"x-{a}{n}aaa", "done", title=f"part-{a}: step {n}") for a in "bcdefghijklmnopqrstu" for n in (1, 2)]
    data = grouped([raw("app", tickets)])
    text = "\n".join(collect.tracks.render(data, []))
    assert len(data["tracks"]) == 20
    assert all(t["title"] in text for t in data["tracks"])
    assert "40 tickets: 40 in tracks, 0 smaller work, 0 unplaced" in text


def test_one_track_can_be_printed_in_full(tmp_path, tools, capsys):
    replies, _ = tools
    repo = make_repo(tmp_path / "widget")
    (repo / ".agent-flow").mkdir()
    replies["agent-flow list"] = [ticket(f"x-{n}aaaa", "done", title=f"importer: step {n}") for n in range(8)]
    assert collect.main(["--repo", str(repo), "--no-prs", "--track", "importer"]) == 0
    out = capsys.readouterr().out
    assert all(f"step {n}" in out for n in range(8)) and "more" not in out
    assert collect.main(["--repo", str(repo), "--no-prs", "--track", "nothing-like-it"]) == 1


def test_a_branch_cut_from_a_leftover_one_is_no_unfinished_code():
    epic = ticket("x-epic1", "in_progress", type="epic")
    tickets = [epic, ticket("x-aaaaa", "done", parent="x-epic1"), ticket("x-bbbbb", "ready", parent="x-epic1")]
    leftover, twin = branch("af/x-aaaaa-x", last=OLD, tip="abc"), branch("af/x-bbbbb-y", last=OLD, tip="abc")
    track = grouped([raw("app", tickets, branches=[leftover, twin])])["tracks"][0]
    assert track["stage"] == "landed, more to do"
    assert [b["note"] for b in track["branches"]] == ["leftover, its ticket is done", "leftover, same commits as af/x-aaaaa-x"]
    track = grouped([raw("app", tickets, branches=[leftover, {**twin, "tip": "def"}])])["tracks"][0]
    assert track["stage"] == "building"


def test_work_on_a_blocked_or_closed_ticket_does_not_move_a_track():
    epic = ticket("x-epic1", "in_progress", type="epic")

    def one(*tickets: dict, **parts) -> dict:
        return grouped([raw("app", [epic, *({**t, "parent": "x-epic1"} for t in tickets)], **parts)])["tracks"][0]

    held = ticket("x-aaaaa", "blocked", blocked_reason="a decision")
    fresh = {**pull(7, "feat: x-aaaaa", "af/x-aaaaa-x", checks="passing", mergeable="MERGEABLE", stale=False)}
    del fresh["mergedAt"]
    for parts in ({"branches": [branch("af/x-aaaaa-x")]}, {"prs": [fresh]}, {"prs": [{**fresh, "isDraft": True}]}):
        assert one(held, **parts)["stage"] == "blocked", parts
    assert one(held, prs=[fresh])["now"][0] == "app#7 (x-aaaaa): its ticket is blocked (checks pass, no conflicts)"
    waiting = one(ticket("x-aaaaa", "review"), prs=[fresh])
    assert waiting["now"][0] == "app#7 (x-aaaaa): its ticket is waiting for its review (checks pass, no conflicts)"
    # Every ticket is done, and files in the worktree changed later: finished, but the files are still listed.
    later = one(ticket("x-aaaaa", "done", closed_at=OLD), ticket("x-bbbbb", "done"),
                branches=[branch("af/x-aaaaa-x", uncommitted=2)])
    assert (later["stage"], later["branches"][0]["note"]) == ("finished", "leftover, but changed after its ticket was closed")


def test_only_chores_are_ticket_file_upkeep():
    data = grouped([raw("app", prs=[
        pull(1, "fix(agent-flow): keep links", "a"), pull(2, "feat(agent-flow): show links", "b"),
        pull(3, "chore(tracker): publish", "c"), pull(4, "chore(agent-flow): close two tickets", "d")])])
    assert [(t["title"], len(t["landed_prs"])) for t in data["tracks"]] == [("agent-flow", 2)]
    assert [(t["title"], len(t["landed_prs"])) for t in data["smaller_work"]] == [("ticket file upkeep", 2)]


def test_one_change_in_several_repositories_is_one_track():
    data = grouped([raw("app", prs=[pull(1, "docs: add a license (#1)", "a")]), raw("lib", prs=[pull(5, "docs: Add a license", "b")]),
                    raw("web", prs=[pull(6, "docs: something else", "c")])])
    assert [(t["title"], t["repositories"]) for t in data["tracks"]] == [("docs: add a license (#1)", ["app", "lib"])]


def test_every_unfinished_track_has_a_step():
    epic = ticket("x-epic1", "in_progress", type="epic")
    data = grouped([raw("app", [epic, ticket("x-aaaaa", "done", parent="x-epic1"), ticket("x-bbbbb", "backlog", parent="x-epic1"),
                                ticket("x-ccccc", "backlog", parent="x-epic1")])])
    assert data["tracks"][0]["next"] == ["2 planned, none ready to start: x-bbbbb Title x-bbbbb; +1 more"]


def test_tickets_for_the_user_and_other_pcs_are_listed():
    tickets = [ticket("x-aaaaa", "backlog", labels=["needs-human"]), ticket("x-bbbbb", "done", labels=["needs-human"]),
               ticket("x-ccccc", "ready", labels=["bug"])]
    data = grouped([raw("app", tickets)], [worked("abcdef12-1", "far", host="otherpc"), worked("abcdef12-2", "near")])
    assert [t["id"] for t in data["for_user"]] == ["x-aaaaa"]
    text = "\n".join(collect.tracks.render(data, []))
    assert "- x-aaaaa [backlog, needs-human] Title x-aaaaa" in text
    assert f"last session record of other PCs: otherpc {RECENT[:10]}" in text


def test_a_failed_read_is_named_first_and_with_one_track(tmp_path, tools, capsys):
    replies, _ = tools
    repo = make_repo(tmp_path / "widget", "https://github.com/acme/widget.git")
    (repo / ".agent-flow").mkdir()
    replies["agent-flow list"] = [ticket(f"x-{n}aaaa", "done", title=f"importer: step {n}") for n in range(2)]
    replies |= {"api user": {"login": "me"}, "repo view": {"nameWithOwner": "acme/widget"}}
    replies["pr list"] = None
    fake = collect.run
    collect.run = lambda a, cwd=None, timeout=60: (
        (None, "API rate limit already exceeded") if a[:3] == ["gh", "pr", "list"] else fake(a, cwd, timeout))
    try:
        assert collect.main(["--repo", str(repo), "--track", "importer"]) == 0
        assert "API rate limit already exceeded" in capsys.readouterr().out
        collect.main(["--repo", str(repo)])
        assert "API rate limit already exceeded" in capsys.readouterr().out.split("# Tracks")[0]
    finally:
        collect.run = fake


def test_a_track_is_found_by_ticket_and_repository(tmp_path):
    data = grouped([raw("app", [ticket(f"x-{n}aaaa", "done", title=f"importer: step {n}") for n in range(2)]),
                    raw("lib", [ticket(f"y-{n}aaaa", "done", title=f"exporter: step {n}") for n in range(2)])])
    assert [t["title"] for t in collect.tracks.matching(data, "Y-1AAAA")] == ["exporter"]
    assert [t["title"] for t in collect.tracks.matching(data, "app")] == ["importer"]
    assert collect.tracks.matching(data, "none") == []


def test_an_untracked_tracker_folder_is_no_work(tmp_path):
    repo = make_repo(tmp_path / "widget")
    (repo / ".agent-flow").mkdir()
    (repo / ".agent-flow" / "config.json").write_text("{}", encoding="utf-8")
    assert collect.uncommitted(repo, SINCE) == (0, "", "")


def test_a_long_digest_is_shortened_but_names_every_track(tmp_path, tools, capsys):
    replies, _ = tools
    repo = make_repo(tmp_path / "widget")
    (repo / ".agent-flow").mkdir()
    epics = [ticket(f"x-ep{n:03}", "in_progress", type="epic", title=f"Goal number {n} " + "with a long explanation " * 6) for n in range(110)]
    work = [ticket(f"x-t{n:03}{k}", status, parent=f"x-ep{n:03}", title=f"Step {k} " + "that needs many words " * 8)
            for n in range(110) for k, status in enumerate(("review", "blocked", "ready", "done"))]
    replies["agent-flow list"] = epics + work
    other = make_repo(tmp_path / "other")
    assert collect.main(["--repo", str(repo), "--repo", str(other), "--no-prs"]) == 0
    out = capsys.readouterr().out
    assert len(out) <= 30_000
    assert all(f"Goal number {n} " in out for n in range(110))
    # The largest unfinished tracks keep their blocks, and nothing that is open gets lost.
    blocks = [b.split("\n\n")[0] for b in out.split("\n### ")[1:]]
    assert len(blocks) == 8
    assert all(f"\n{part}" in b for b in blocks for part in ("landed (", "now: ", "next: "))
    assert [t["id"] for t in work if t["status"] in ("review", "blocked", "ready") and t["id"] not in out] == []


def test_a_ticket_with_two_published_rows_keeps_the_newest():
    done = {"id": "x-aaaaa", "status": "done", "version": 15, "updated_at": OLD}
    review = {"id": "x-aaaaa", "status": "review", "version": 11, "updated_at": RECENT}
    for rows in ([done, review], [review, done]):  # git merges the tracker file by keeping the lines of both sides
        assert collect.published("\n".join(map(json.dumps, rows)))["x-aaaaa"]["status"] == "done"
    same = [{**done, "version": None, "status": "review"}, {**done, "version": None, "updated_at": RECENT}]
    assert collect.published("\n".join(map(json.dumps, same)))["x-aaaaa"]["status"] == "done"


def test_odd_published_rows_lose_no_ticket_and_break_nothing():
    odd = "one\u2028two\u2029three\u0085four"
    rows = [json.dumps({"id": "x-aaaaa", "status": "ready", "title": odd}, ensure_ascii=False),
            '{"id": "x-bbbbb", "status": "ready"}', '{"id": "x-ccccc", "status": "ready", "updated_at": 5, "version": "a", "deps": 7}',
            "[1]", "{cut", '{"id": 5}']
    found = collect.published("\r\n".join(rows))
    assert found["x-aaaaa"]["title"] == odd
    assert "x-bbbbb" in found
    collect.newer_of({"x-ccccc": ticket("x-ccccc", "review")}, found)
    grouped([raw("app", [])])


def test_a_partial_clone_is_reported_and_downloads_nothing(tmp_path, tools, capsys):
    replies, _ = tools
    seed = make_repo(tmp_path / "seed")
    git(seed, "config", "uploadpack.allowFilter", "true")
    (seed / ".agent-flow").mkdir()
    (seed / ".agent-flow" / "tickets.jsonl").write_text(json.dumps({"id": "x-aaaaa", "status": "done"}), encoding="utf-8")
    git(seed, "add", "-A")
    commit(seed, "chore: tickets")
    repo = tmp_path / "widget"
    git(tmp_path, "clone", "-q", "--filter=blob:none", "--no-checkout", seed.as_uri(), str(repo))
    replies["agent-flow list"] = [ticket("x-aaaaa", "review")]
    (repo / ".agent-flow").mkdir()
    packs = sorted((repo / ".git" / "objects").rglob("*"))
    data = report(capsys, "--repo", str(repo), "--no-prs")
    assert sorted((repo / ".git" / "objects").rglob("*")) == packs
    assert [u["source"] for u in data["repositories"][0]["unread"] if "tracker" in u["source"]] == ["published tracker"]


def test_a_repository_without_a_published_tracker_is_no_gap(tmp_path, tools, capsys):
    replies, _ = tools
    seed = make_repo(tmp_path / "seed")
    git(tmp_path, "clone", "-q", str(seed), str(tmp_path / "widget"))
    git(tmp_path / "widget", "config", "user.email", "me@example.com")
    (tmp_path / "widget" / ".agent-flow").mkdir()
    replies["agent-flow list"] = [ticket("x-aaaaa", "review")]
    assert report(capsys, "--repo", str(tmp_path / "widget"), "--no-prs")["repositories"][0]["unread"] == []


def test_a_ticket_with_more_open_work_is_not_ready_to_close():
    epic = ticket("x-epic1", "in_progress", type="epic")
    merged = pull(7, "feat: first part", "af/x-aaaaa-one")
    second = {**pull(8, "feat: second part (x-aaaaa)", "af/x-aaaaa-two", checks="pending", mergeable="MERGEABLE", stale=False)}
    del second["mergedAt"]
    for status in ("in_progress", "ready"):
        mine = [epic, ticket("x-aaaaa", status, parent="x-epic1", lease_until=OLD, owner="codex:1")]
        for more in ({"prs": [merged], "branches": [branch("af/x-aaaaa-two")]}, {"prs": [merged, second]}):
            track = grouped([raw("app", mine, **more)])["tracks"][0]
            assert not any("close" in step for step in track["next"]), (status, more)
            assert track["stage"] in ("building", "in review")
        assert "close if complete, its PR is merged: x-aaaaa (#7)" in grouped([raw("app", mine, prs=[merged])])["tracks"][0]["next"]


def test_a_follow_up_ticket_is_not_the_ticket_of_a_pull_request():
    ids = collect.tracks.Ids({"x-aaaaa": {}, "x-bbbbb": {}})
    assert ids.of_pr({"title": "feat: a", "body": "Follow-up ticket x-bbbbb.\n\nRefs x-aaaaa"}) == "x-aaaaa"
    assert ids.of_pr({"title": "feat: a", "body": "Follow-up ticket: x-bbbbb"}) is None


def test_local_sessions_outside_every_repository_count_in_a_wide_recap(tmp_path, tools, capsys):
    repo = make_repo(tmp_path / "src" / "widget")
    (tmp_path / "notes").mkdir()
    session(tmp_path, "12345678-aaaa", tmp_path / "notes", "Plan the gateway")
    wide = report(capsys, "--root", str(tmp_path / "src"), "--no-prs")
    assert [(s["title"], s["repo"]) for s in wide["unplaced"]["sessions"]] == [("Plan the gateway", "notes")]
    assert wide["coverage"]["sessions"]["total"] == 1
    assert report(capsys, "--repo", str(repo), "--no-prs")["coverage"]["sessions"]["total"] == 0


def test_every_open_item_survives_the_shortest_digest():
    epic = ticket("x-epic1", "in_progress", type="epic", title="Many steps " + "and words " * 20)
    open_ = [ticket(f"x-{status[:2]}{n}aa", status, parent="x-epic1", title="A step " + "with words " * 20)
             for status in ("review", "blocked", "in_progress") for n in range(4)]
    shipped = [ticket(f"x-dn{n}aa", "done", parent="x-epic1") for n in range(9)]
    merged = [ticket(f"x-cl{n}aa", "ready", parent="x-epic1") for n in range(9)]
    data = grouped([raw("app", [epic, *open_, *shipped, *merged], prs=[pull(n, "feat: x", f"af/x-cl{n}aa-x") for n in range(9)])])
    for blocks in (0, 8):  # as one line and as a block
        text = "\n".join(collect.tracks.render(data, [], (blocks, 1, 25)))
        assert [t["id"] for t in (*open_, *merged) if t["id"] not in text] == []


def test_a_pull_request_of_an_unknown_ticket_is_not_ready_to_merge():
    def step(branch_name: str, body: str = "", tickets: list[dict] = ()) -> str:
        green = {**pull(7, "feat: a", branch_name, body=body, checks="passing", mergeable="MERGEABLE", stale=False)}
        del green["mergedAt"]
        data = grouped([raw("app", list(tickets), prs=[green])])
        return next(s for t in data["tracks"] + data["smaller_work"] for s in t["now"] if s.startswith("app#7"))
    unknown = "app#7 (q-w1rty): review unknown, its ticket isn't in a tracker here (checks pass, no conflicts)"
    done = [ticket("x-aaaaa", "done")]
    assert step("af/q-w1rty-topic") == unknown
    assert step("topic", "Refs q-w1rty") == unknown
    assert step("af/q-w1rty-topic", "Refs x-aaaaa", done) == unknown
    for plain in (step("topic"), step("fix/some-thing", "Fixes a well-known problem"), step("af/x-aaaaa-topic", "", done)):
        assert plain.endswith(": ready to merge (checks pass, no conflicts)")


def test_an_open_pull_request_names_its_ticket_in_a_shortened_line():
    fresh = [{k: v for k, v in pull(n, "feat: a", f"af/x-aaaa{n}-a", isDraft=True, stale=False).items() if k != "mergedAt"} for n in range(5)]
    data = grouped([raw("app", [ticket("x-epic1", "in_progress", type="epic"),
                                *(ticket(f"x-aaaa{n}", "backlog", parent="x-epic1") for n in range(5))], prs=fresh)])
    for blocks in (0, 8):
        text = "\n".join(collect.tracks.render(data, [], (blocks, 1, 25)))
        assert all(f"app#{n} (x-aaaa{n})" in text for n in range(5))


def test_the_digest_names_the_unfinished_code_of_every_track():
    dirty = {"unpushed": 3, "uncommitted": 2}
    closed = (NOW - timedelta(days=2)).isoformat()
    repos = [raw("app", [
        ticket("x-epic1", "in_progress", type="epic"), ticket("x-aaaaa", "ready", parent="x-epic1"),
        ticket("x-epic2", "done", type="epic"), ticket("x-bbbbb", "done", parent="x-epic2", closed_at=closed),
        ticket("x-ccccc", "blocked", unblock_condition="a decision")],
        branches=[*(branch(f"af/x-aaaaa-{n}", **dirty) for n in range(5)), branch("af/x-bbbbb-old", **dirty), branch("af/x-ccccc-c", **dirty)])]
    data = grouped(repos)
    assert {t["key"]: t["stage"] for t in data["tracks"]} == {"x-epic1": "building", "x-epic2": "finished"}
    for level in ((0, 1, 25), (8, 1, 25), collect.tracks.LEVELS[0]):
        text = "\n".join(collect.tracks.render(data, [], level))
        assert [b["name"] for b in repos[0]["branches"] if b["name"] not in text] == []
        assert "af/x-bbbbb-old (1 commits not merged, 3 not pushed, 2 uncommitted files, leftover, but changed after" in text


def cloned(tmp_path: Path, *names: str) -> list[Path]:
    seed = make_repo(tmp_path / "seed")
    for name in names:
        git(tmp_path, "clone", "-q", str(seed), str(tmp_path / "src" / name))
        git(tmp_path / "src" / name, "config", "user.email", "me@example.com")
        git(tmp_path / "src" / name, "config", "user.name", "Me")
    return [tmp_path / "src" / name for name in names]


def test_clones_do_not_hide_each_others_unfinished_code(tmp_path, tools, capsys):
    one, two = cloned(tmp_path, "one", "two")
    commit(one, "feat: a")
    commit(one, "feat: b")
    (two / "new.py").write_text("x", encoding="utf-8")
    rows = report(capsys, "--root", str(tmp_path / "src"), "--no-prs")["unplaced"]["branches"]
    assert sorted((b["name"], b["unpushed"], b["uncommitted"], Path(b["clone"]).name) for b in rows) == [
        ("main", 0, 1, "two"), ("main", 2, 0, "one")]
    assert collect.main(["--root", str(tmp_path / "src"), "--no-prs"]) == 0
    assert "main in one (2 commits not merged, 2 not pushed" in (out := capsys.readouterr().out) and "main in two (1 uncommitted" in out


def test_every_detached_worktree_is_reported(tmp_path, tools):
    repo, = cloned(tmp_path, "widget")
    for name in ("one", "two", "three", "clean"):
        git(repo, "worktree", "add", "-q", "--detach", str(tmp_path / name))
    for name in ("one", "two"):
        (tmp_path / name / "new.py").write_text("x", encoding="utf-8")
    commit(tmp_path / "three", "feat: on no branch")
    rows = collect.unfinished(repo, "origin/main", SINCE, [], [], lambda *a: None)
    assert sorted((b["name"], b["ahead"], b["unpushed"], b["uncommitted"]) for b in rows) == [
        ("detached HEAD in one", 0, 0, 1), ("detached HEAD in three", 1, 1, 0), ("detached HEAD in two", 0, 0, 1)]


def test_a_worktree_with_only_deleted_files_is_reported(tmp_path, tools):
    repo = make_repo(tmp_path / "widget")
    (repo / "old.py").write_text("x", encoding="utf-8")
    git(repo, "add", "old.py")
    commit(repo, "feat: file")
    (repo / "old.py").unlink()
    assert [(b["name"], b["uncommitted"]) for b in collect.unfinished(repo, "main", SINCE, [], [], lambda *a: None)] == [("main", 1)]


def test_a_local_branch_that_is_behind_its_remote_keeps_its_own_commits(tmp_path, tools):
    one, two = cloned(tmp_path, "one", "two")
    git(one, "switch", "-q", "-c", "topic")
    commit(one, "feat: only here")
    git(two, "switch", "-q", "-c", "topic")
    late = {**__import__("os").environ, "GIT_COMMITTER_DATE": (NOW + timedelta(minutes=5)).isoformat()}
    subprocess.run(["git", "commit", "-q", "--allow-empty", "-m", "feat: newer"], cwd=two, check=True, env=late)
    git(two, "push", "-q", "origin", "topic")
    git(one, "fetch", "-q")
    rows = {b["name"]: b for b in collect.unfinished(one, "origin/main", SINCE, [], [], lambda *a: None)}
    assert (rows["topic"]["unpushed"], rows["topic"]["remote"]) == (1, False)


def test_a_repository_whose_default_branch_is_unknown_is_reported(tmp_path, tools, capsys):
    repo = make_repo(tmp_path / "widget")
    git(repo, "branch", "-m", "main", "trunk")
    unread = report(capsys, "--repo", str(repo), "--no-prs")["repositories"][0]["unread"]
    assert [u["source"] for u in unread] == ["unfinished branches"]


def test_an_epic_with_open_work_is_not_finished():
    def epic(*more: dict, branches: list[dict] = ()) -> dict:
        kids = [ticket("x-epic1", "in_progress", type="epic"), ticket("x-aaaaa", "done", parent="x-epic1"), *more]
        return next(t for t in grouped([raw("app", kids, branches=branches)])["tracks"] if t["key"] == "x-epic1")
    finished = epic()
    assert (finished["stage"], finished["next"]) == ("finished", ["close the epic x-epic1: every ticket is done"])
    cases = [epic(branches=[branch("af/x-epic1-x", unpushed=1)]),
             epic(ticket("x-bbbbb", "in_progress", parent="x-aaaaa", owner="codex:1", lease_until=OLD)),
             epic(ticket("x-bbbbb", "ready", parent="x-aaaaa")),
             epic(ticket("x-epic2", "ready", parent="x-epic1", type="epic"))]
    for track in cases:
        assert track["stage"] != "finished" and not any("close the epic" in s for s in track["next"]), track["stage"]
        assert track["now"] or track["next"] or track["branches"]
    assert "x-bbbbb" in cases[2]["next"][0] and "x-epic2" in cases[3]["next"][0]
    # A leftover branch or a cancelled ticket doesn't keep an epic open.
    old = branch("af/x-aaaaa-x", last=OLD)
    assert epic(ticket("x-ccccc", "cancelled", parent="x-epic1"), branches=[old])["stage"] == "finished"


def test_the_newest_session_record_wins_whatever_its_file(tmp_path):
    ids = tmp_path / "session-ids"
    ids.mkdir()
    for name, days in (("alpha", 1), ("beta", 5)):
        at = (NOW - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
        (ids / f"{name}.jsonl").write_text(json.dumps({"session_id": "s-1", "name": name, "at": at}) + "\n", encoding="utf-8")
    assert collect.shared.read_ids(tmp_path, SINCE)["s-1"]["host"] == "alpha"


def test_every_ticket_a_merged_pull_request_names_counts_as_merged(tmp_path, tools, capsys):
    replies, _ = tools
    kids = [ticket("x-epic1", "in_progress", type="epic"),
            *(ticket(f"x-{c * 5}", "ready", parent="x-epic1") for c in "abcde")]
    replies["agent-flow list"] = kids
    replies["repo view"] = {"nameWithOwner": "acme/widget"}
    replies["--state open"] = []
    replies["--state merged"] = [
        pull(7, "feat: a", "topic", body="Refs x-aaaaa, `x-bbbbb` and x-ccccc. Follow-up: x-eeeee"), pull(8, "feat: d (x-ddddd)", "other"),
        pull(9, "chore(tracker): publish", "tracker", body="Refs x-eeeee")]
    repo = make_repo(tmp_path / "widget", "https://github.com/acme/widget.git")
    (repo / ".agent-flow").mkdir()
    data = report(capsys, "--repo", str(repo), "--everyone")
    tracker = data["repositories"][0]["tracker"]
    assert (tracker["ready_count"], len(tracker["ready_but_merged"])) == (1, 4)
    assert data["tracks"][0]["next"] == [
        "close if complete, its PR is merged: x-aaaaa (#7), x-bbbbb (#7), x-ccccc (#7), x-ddddd (#8)", "start x-eeeee (None): Title x-eeeee"]


def test_a_ready_ticket_merged_from_another_repository_is_not_ready(tmp_path, tools, capsys):
    replies, _ = tools
    replies["agent-flow list"] = [ticket("x-aaaaa", "ready"), ticket("x-bbbbb", "ready")]
    for name in ("plan", "app"):
        replies[f"repo view acme/{name}"] = {"nameWithOwner": f"acme/{name}"}
        make_repo(tmp_path / "src" / name, f"https://github.com/acme/{name}.git")
    (tmp_path / "src" / "plan" / ".agent-flow").mkdir()
    replies["-R acme/plan"] = replies["--state open"] = []
    replies["-R acme/app --limit 100 --state merged"] = [pull(7, "feat: a", "af/x-aaaaa-a")]
    data = report(capsys, "--root", str(tmp_path / "src"), "--everyone")
    plan = next(r for r in data["repositories"] if r["name"] == "plan")["tracker"]
    assert (plan["ready_count"], plan["ready_but_merged"]) == (1, ["x-aaaaa (PR app#7)"])


def test_a_ready_ticket_with_merged_and_open_work_is_continued_not_started():
    mine = [ticket("x-epic1", "in_progress", type="epic"), ticket("x-aaaaa", "ready", parent="x-epic1")]
    track = grouped([raw("app", mine, prs=[pull(7, "feat: a", "af/x-aaaaa-a")], branches=[branch("af/x-aaaaa-b")])])["tracks"][0]
    assert track["next"] == ["finish what is left of x-aaaaa: its PR #7 is merged, but there is more unfinished work"]


def push_commits(repo: Path, name: str, *subjects: str) -> None:
    git(repo, "switch", "-q", "-c", name)
    for subject in subjects:
        (repo / subject).write_text(subject, encoding="utf-8")
        git(repo, "add", subject)
        commit(repo, f"feat: {subject}")
    git(repo, "push", "-q", "-u", "origin", name)


def test_a_pushed_branch_is_not_hidden_by_files_in_another_clone(tmp_path, tools, capsys):
    one, two, three = cloned(tmp_path, "one", "two", "three")
    push_commits(one, "topic", "a", "b")
    git(two, "switch", "-q", "-c", "topic")
    (two / "new.py").write_text("x", encoding="utf-8")
    def rows() -> list[tuple]:
        found = report(capsys, "--root", str(tmp_path / "src"), "--no-prs")["unplaced"]["branches"]
        return sorted((b["ahead"], b["uncommitted"], b["remote"], Path(b.get("clone", "")).name) for b in found if b["name"] == "topic")
    assert rows() == [(0, 1, False, "two"), (2, 0, False, "one")]
    # A clone that only knows the pushed branch adds nothing, and one row that holds all the work is enough.
    git(three, "fetch", "-q")
    assert rows() == [(0, 1, False, "two"), (2, 0, False, "one")]
    git(two, "fetch", "-q")
    git(two, "reset", "-q", "--hard", "origin/topic")
    assert rows() == [(2, 1, False, "")]


def test_a_commit_the_merged_pull_request_does_not_have_is_unfinished(tmp_path, tools):
    repo, = cloned(tmp_path, "widget")
    push_commits(repo, "topic", "a", "b")
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, check=True, capture_output=True, text=True).stdout.strip()
    merged = [{"number": 3, "headRefName": "topic", "mergedAt": (NOW + timedelta(hours=1)).isoformat(), "headRefOid": head}]
    def rows(prs: list[dict]) -> list[tuple]:
        found = collect.unfinished(repo, "origin/main", SINCE, [], prs, lambda *a: None)
        return [(b["name"], b["ahead"], b["unpushed"], b.get("note")) for b in found]
    assert rows(merged) == []
    commit(repo, "feat: never pushed")
    assert rows(merged) == [("topic", 1, 1, "not in PR #3, which is merged")]
    # Without the pull request's last commit here, only the dates can tell.
    assert rows([{**merged[0], "headRefOid": "0" * 40}]) == []
    # The same change on another base is the same change.
    git(repo, "reset", "-q", "--hard", head)
    git(repo, "commit", "-q", "--amend", "-m", "feat: other words")
    assert rows(merged) == []


def test_a_leftover_branch_says_that_its_commits_never_landed():
    track = grouped([raw("app", [ticket("x-epic1", "in_progress", type="epic"), ticket("x-aaaaa", "done", parent="x-epic1")],
                         branches=[branch("af/x-aaaaa-a", note="not in PR #3, which is merged", last=OLD)])])["tracks"][0]
    assert track["branches"][0]["note"] == "leftover, its ticket is done; not in PR #3, which is merged"


@pytest.mark.parametrize("body, expected", [
    ("Refs x-aaaaa. Closes x-bbbbb", "ab"), ("Refs:\n\n- x-aaaaa: one\n- x-bbbbb: two\n\n- x-ccccc", "ab"),
    ("Refs x-aaaaa (the form), x-bbbbb", "ab"), ("Closes [x-aaaaa](https://e.com/x-ccccc), [x-bbbbb](https://e.com/b)", "ab"),
    ("Refs x-aaaaa / x-bbbbb", "ab"), ("Refs x-aaaaa, q-zz9zz, x-bbbbb", "ab"), ("Refs agent-flow ticket `x-aaaaa` and x-bbbbb.", "ab"),
    ("Refs x-aaaaa,\nx-bbbbb", "ab"), ("Refs x-aaaaa\nx-bbbbb comes later", "a"), ("Refs x-aaaaa. Follow-up: x-bbbbb", "a"),
    ("This fixes a regression found while testing x-bbbbb", ""), ("Refs #12, x-aaaaa", "a"), ("Refs x-aaaaa (not x-bbbbb)", "a"),
])
def test_the_tickets_a_refs_line_lists(body, expected):
    ids = collect.tracks.Ids({f"x-{c * 5}": {} for c in "abc"})
    assert ids.all_of({"title": "feat: a", "headRefName": "topic", "body": body}) == [f"x-{c * 5}" for c in expected]


def test_only_a_ticket_id_makes_a_review_unknown():
    unknown = collect.tracks.Ids({"x-ab1cd": {}}).unknown
    assert unknown({"title": "chore(tracker): publish", "headRefName": "tracker", "body": "Refs x-ab1cd"}) is None
    assert unknown({"title": "feat: a", "headRefName": "topic", "body": "Refs #12\n\nSee also q-w1rty"}) is None
    assert unknown({"title": "feat: a", "headRefName": "af/fix-login-page", "body": ""}) is None
    assert unknown({"title": "feat: a", "headRefName": "af/q-login-page", "body": ""}) == "q-login"


def test_open_work_below_a_closed_epic_keeps_the_outer_epic_open():
    for status, stage in (("ready", "landed, more to do"), ("done", "finished")):
        mine = [ticket("x-epic1", "in_progress", type="epic"), ticket("x-aaaaa", "done", parent="x-epic1"),
                ticket("x-epic2", "done", type="epic", parent="x-epic1"), ticket("x-bbbbb", status, parent="x-epic2")]
        track = next(t for t in grouped([raw("app", mine)])["tracks"] if t["key"] == "x-epic1")
        assert (track["stage"], any("close the epic" in s for s in track["next"])) == (stage, stage == "finished")
