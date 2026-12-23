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
tracks, shared_logs = collect.tracks, collect.shared_logs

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
    (tmp_path / "share" / "private" / "session-logs").mkdir(parents=True)
    monkeypatch.setenv("CROSS_PC_SHARE", str(tmp_path / "share"))
    monkeypatch.setenv("CROSS_PC_HOST", "desk")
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
    assert collect.main(["--repo", str(repo), "--repos"]) == 0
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
    assert collect.main(["--repo", str(repo), "--no-prs", "--repos"]) == 0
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


def test_ready_tickets_with_a_merged_pr_are_not_ready():
    merged = [{"number": 7, "headRefName": "af/x-aaaaa-some-slug"}]
    result = collect.summarize_tickets([ticket("x-aaaaa", "ready"), ticket("x-bbbbb", "ready")], SINCE, NOW, merged)
    assert result["ready_count"] == 1
    assert result["ready_but_merged"] == ["x-aaaaa (PR #7 merged): Title x-aaaaa"]


def publish(repo: Path, *tickets: dict) -> None:
    """The tracker file on the remote's default branch, without a remote to fetch from."""
    (repo / ".agent-flow").mkdir(exist_ok=True)
    (repo / ".agent-flow" / "tickets.jsonl").write_text(
        "".join(json.dumps(t) + "\n" for t in tickets) + "not json\n", encoding="utf-8")
    git(repo, "add", ".agent-flow/tickets.jsonl")
    commit(repo, "chore(tracker): publish")
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")


def test_a_newer_published_status_wins_and_both_are_shown(tmp_path, tools, capsys):
    replies, calls = tools
    repo = make_repo(tmp_path / "tracked")
    before = (NOW - timedelta(days=2)).isoformat()
    child = {"deps": [{"id": "x-other", "kind": "blocks"}, {"id": "x-epic1", "kind": "parent"}],
             "acceptance": [{"verdict": "Verified"}, {"verdict": "Unknown"}]}
    publish(repo, ticket("x-aaaaa", "done"), ticket("x-bbbbb", "ready", updated_at=before),
            ticket("x-ccccc", "review", **child))
    replies["agent-flow list"] = [ticket("x-aaaaa", "review", updated_at=before), ticket("x-bbbbb", "in_progress")]
    calls.clear()
    entry = report(capsys, "--no-prs", "--repo", str(repo))["repositories"][0]["tracker"]
    assert [t["id"] for t in entry["done"]] == ["x-aaaaa"]
    rows = {t["id"]: t for t in entry["in_flight"]}
    assert set(rows) == {"x-bbbbb", "x-ccccc"}  # the local copy of x-bbbbb is newer and stays
    assert (rows["x-ccccc"]["parent"], rows["x-ccccc"]["criteria"]) == ("x-epic1", "1/2")
    assert set(entry["differs"]) == {"x-aaaaa: done on the remote, review here",
                                     "x-ccccc: review on the remote, not in the tracker here"}
    assert not any(c[1] == "fetch" for c in calls if c[0] == "git")


def test_a_repository_without_a_published_tracker(tmp_path, tools, capsys):
    replies, _ = tools
    repo = make_repo(tmp_path / "tracked")
    (repo / ".agent-flow").mkdir()
    replies["agent-flow list"] = [ticket("x-aaaaa", "review")]
    data = report(capsys, "--no-prs", "--repo", str(repo))
    assert data["repositories"][0]["tracker"]["differs"] == []
    assert data["repositories"][0]["unread"] == []


def test_collector_runs_only_reading_commands(tmp_path, tools, capsys):
    replies, calls = tools
    repo = make_repo(tmp_path / "tracked", "https://github.com/acme/tracked.git")
    (repo / ".agent-flow").mkdir()
    replies["agent-flow list"] = [ticket("x-aaaaa", "in_progress")]
    replies["workspaces list"] = {"workspaces": [{"root": str(repo), "available": True}]}
    replies["api user"] = {"login": "me"}
    replies["pr list"] = []
    assert collect.main(["--all", "--repo", str(repo), "--repos"]) == 0
    assert "x-aaaaa in_progress" in capsys.readouterr().out
    seen = {tuple(c[:3]) if c[0] != "git" else tuple(c[:2]) for c in calls}
    assert seen <= {("git", "rev-parse"), ("git", "config"), ("git", "log"), ("git", "for-each-ref"), ("git", "worktree"),
                    ("git", "--no-optional-locks"), ("git", "show"), ("git", "rev-parse"),
                    ("agent-flow", "workspaces", "list"), ("agent-flow", "list", "--all"),
                    ("gh", "repo", "view"), ("gh", "api", "user"), ("gh", "pr", "list")}
    assert all("--get" in c for c in calls if c[:2] == ["git", "config"])
    assert all(c[2] == "list" for c in calls if c[:2] == ["git", "worktree"])
    assert all(c[2] == "status" for c in calls if c[1] == "--no-optional-locks")


# ------------------------------------------------------------------ more sources

def test_a_name_the_user_gave_wins_over_a_generated_title(tmp_path, tools, capsys):
    repo = make_repo(tmp_path / "widget")
    session(tmp_path, "named-only", repo, None)
    append(tmp_path, "named-only", '{"type":"custom-title","customTitle":"widget-crop"}', '{"type":"agent-name","agentName":"other"}')
    session(tmp_path, "both", repo, "Generated")
    append(tmp_path, "both", '{"type":"custom-title","customTitle":"First"}', '{"type":"custom-title","customTitle":"widget-export"}',
           '{"type":"ai-title","aiTitle":"Generated later"}')
    entry = report(capsys, "--repo", str(repo), "--no-prs")["repositories"][0]
    assert {s["title"] for s in entry["sessions"]} == {"widget-crop", "widget-export"}
    assert entry["sessions_left_out"] == {"scripted": 0, "untitled": 0}


def test_a_session_counts_where_it_edited_files(tmp_path, tools, capsys):
    repo, away = make_repo(tmp_path / "widget"), tmp_path / "away"
    away.mkdir()
    for name, file in (("edits", "../widget/src/a.py"), ("elsewhere", "notes.md")):
        session(tmp_path, name, away, name)
        append(tmp_path, name, json.dumps({"type": "file-history-delta", "trackingPath": file}, separators=(",", ":")))
    entry = report(capsys, "--repo", str(repo), "--no-prs")["repositories"][0]
    assert [(s["title"], s["edits"]) for s in entry["sessions"]] == [("edits", 1)]


def test_more_pull_requests_are_asked_for_while_the_period_reaches_further(tools):
    replies, calls = tools
    pr = {"title": "t", "url": "u", "author": {"login": "me"}, "createdAt": RECENT, "headRefName": "b", "mergedAt": RECENT,
          "body": "Long text\n\nRefs x-aaaaa"}
    replies["--state open"] = []
    replies["--limit 100 --state merged"] = [{**pr, "number": n} for n in range(100)]
    replies["--limit 400 --state merged"] = [{**pr, "number": n} for n in range(150)]
    result, _ = collect.pull_requests({"key": "github.com/acme/widget"}, SINCE, "me")
    assert (result["merged_count"], result["partial"]) == (150, False)
    assert (result["merged"][0]["refs"], "body" in result["merged"][0]) == ("Refs x-aaaaa", False)
    del replies["--limit 400 --state merged"]  # the longer list fails: keep the shorter one and say so
    result, _ = collect.pull_requests({"key": "github.com/acme/widget"}, SINCE, "me")
    assert (result["merged_count"], result["partial"]) == (100, True)
    calls.clear()  # a fork whose upstream is busy: no page is the user's
    result, _ = collect.pull_requests({"key": "github.com/acme/widget"}, SINCE, "someone")
    assert (result["merged_count"], result["partial"]) == (0, True)
    assert not any("400" in c for c in calls)


LOG = """# Work log

## Goal

Make the crop
tool faster.

## Done

- x-aaaaa: merged.

## Open

1. Measure again
   on a large file.
2. Update the docs.

## Waiting on the user

- None.

## Files and branches

- not an open point
"""


def store(tmp_path: Path) -> Path:
    return tmp_path / "share" / "private" / "session-logs"


def share_session(tmp_path: Path, id_: str, name: str, cwd: str, host: str = "laptop", at: str = RECENT, log: str = "") -> None:
    ids = store(tmp_path) / "session-ids" / f"{host}.jsonl"
    ids.parent.mkdir(exist_ok=True)
    with ids.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps({"at": at, "agent": "claude", "name": name, "session_id": id_, "cwd": cwd}) + "\n")
    if log:
        folder = store(tmp_path) / "wrapups" / f"2026-01-02-0304-{host}"
        folder.mkdir(parents=True)
        (folder / f"{name}.md").write_text(log, encoding="utf-8")
        (folder / "wrapup.json").write_text(json.dumps({
            "started": datetime.fromisoformat(at).timestamp(),
            "sessions": [{"session_id": id_, "name": name, "cwd": cwd, "log": f"C:\\old\\{name}.md"}]}), encoding="utf-8")


def test_sessions_and_work_logs_of_other_pcs(tmp_path, tools, capsys):
    repo = make_repo(tmp_path / "widget")
    session(tmp_path, "local-one", repo, "Local")
    share_session(tmp_path, "local-one", "Local", str(repo), host="desk")
    share_session(tmp_path, "far-one", "widget-crop", "E:\\src\\widget.worktrees\\topic", log=LOG)
    share_session(tmp_path, "far-old", "Long ago", "E:\\src\\widget", at=OLD)
    share_session(tmp_path, "far-other", "Other", "E:\\src\\widget-two")
    with (store(tmp_path) / "session-ids" / "laptop.jsonl").open("a", encoding="utf-8") as handle:
        handle.write('{"at": 5}\nnot json\n')
    data = report(capsys, "--root", str(tmp_path), "--no-prs")
    rows = {s["title"]: s for s in data["repositories"][0]["sessions"]}
    assert set(rows) == {"Local", "widget-crop"}
    assert rows["widget-crop"]["host"] == "laptop" and "host" not in rows["Local"]
    log = next(s["log"] for s in data["loose_sessions"] if s["title"] == "widget-crop")
    assert log["goal"] == "Make the crop tool faster."
    assert (log["open"], log["waiting"]) == (["Measure again on a large file.", "Update the docs."], [])
    assert list(data["other_hosts"]) == ["laptop"]
    reasons = {u["source"]: u["reason"] for u in data["unread"]}
    assert reasons["session logs of all PCs"] == "2 records could not be read"
    assert "Other in E:\\src\\widget-two" in reasons["sessions of other PCs"]


def test_exported_chats_of_all_pcs_are_listed_by_name(tmp_path, tools, capsys):
    make_repo(tmp_path / "src" / "widget")
    day = (NOW - timedelta(days=1)).strftime("%Y-%m-%d")
    for project, name in (("widget", f"{day}-101010-fix-the-crop.txt"), ("widget", f"{day}-111111-fix-the-crop.txt"),
                          ("widget", "2020-01-01-101010-old.txt"), ("gadget", f"{day}-101010-not-in-scope.md")):
        (store(tmp_path) / project).mkdir(exist_ok=True)
        (store(tmp_path) / project / name).write_text("private words", encoding="utf-8")
    receipts = store(tmp_path) / "project-session-archives-2026-01-01" / "_receipts"
    receipts.mkdir(parents=True)
    (receipts / "batch.json").write_text(json.dumps({"host": "Laptop", "files": [
        {"disposition": "copied", "new": f"C:/share/widget/{day}-111111-fix-the-crop.txt"}]}), encoding="utf-8")
    data = report(capsys, "--root", str(tmp_path / "src"), "--no-prs")
    assert [(e["project"], e["name"], e["files"], e["host"]) for e in data["exports"]] == [("widget", "fix-the-crop", 2, "laptop")]
    assert "private words" not in json.dumps(data)


def test_a_missing_shared_folder_is_reported(tmp_path, tools, capsys, monkeypatch):
    make_repo(tmp_path / "widget")
    monkeypatch.setenv("CROSS_PC_SHARE", str(tmp_path / "nowhere"))
    assert "other PCs can be missing" in report(capsys, "--repo", str(tmp_path / "widget"), "--no-prs")["unread"][0]["reason"]
    monkeypatch.delenv("CROSS_PC_SHARE")
    monkeypatch.setattr(shared_logs, "CONFIG", tmp_path / "no-config.json")
    assert "no shared folder is set" in report(capsys, "--repo", str(tmp_path / "widget"), "--no-prs")["unread"][0]["reason"]


# ------------------------------------------------------------------ tracks

def pull(number: int, title: str, branch: str = "topic", **extra) -> dict:
    return {"number": number, "title": title, "headRefName": branch, "refs": "", "mergedAt": RECENT, **extra}


def work(name: str, tickets=(), merged=(), open_=(), sessions=(), commits=(), branches=()) -> dict:
    return {"name": name, "_work": {
        "key": f"github.com/acme/{name}", "tickets": {t["id"]: t for t in tickets}, "sessions": list(sessions), "all_merged": list(merged),
        "merged": list(merged), "open": list(open_), "branches": list(branches), "uncommitted": [], "commits": list(commits)}}


def worked(id_: str, title: str, prs=(), **extra) -> dict:
    return {"id": id_, "title": title, "last_active": RECENT, "prs": list(prs), "harness": "claude-code", "branch": "", **extra}


def build(*repos: dict, logs: dict | None = None) -> dict:
    return tracks.build(repos, {"sessions": [], "logs": logs or {}, "exports": [], "host": "desk"}, SINCE, NOW)


def by_title(data: dict) -> dict[str, dict]:
    return {t["title"]: t for t in data["tracks"]}


def test_an_epic_collects_work_from_other_repositories():
    epic = ticket("x-epic1", "in_progress", type="epic", title="Faster crops")
    data = build(
        work("widget", [epic, ticket("x-aaaaa", "done", parent="x-epic1"), ticket("x-bbbbb", "ready", parent="x-epic1"),
                        ticket("x-ccccc", "review", parent="x-epic1")], [pull(1, "feat(crop): faster", "af/x-aaaaa-faster")]),
        work("gadget", merged=[pull(7, "feat: use the faster crop", refs="Refs x-ccccc")]))
    track = by_title(data)["Faster crops"]
    assert track["repos"] == ["widget", "gadget"]
    assert track["epic"] == {"done": 1, "total": 3, "not_started": 1}
    assert [r["id"] for r in track["to_close"]] == ["x-ccccc"]
    assert track["state"] == "landed so far, 1 tickets not started"


def test_equal_titles_in_three_repositories_are_one_track():
    data = build(*(work(name, merged=[pull(3, "chore(icons): new icons")]) for name in ("a", "b", "c")),
                 work("d", merged=[pull(3, "chore(icons): another change")]))
    assert by_title(data)["chore(icons): new icons"]["merged_prs"] == 3
    assert by_title(data)["d: other work"]["merged_prs"] == 1


def test_loose_work_is_grouped_by_the_area_its_titles_name():
    data = build(work("widget", [ticket("x-aaaaa", "done", title="Slow start")], [
        pull(1, "fix(export): keep the date", "af/x-aaaaa-slow"), pull(2, "feat(export): add a format"),
        pull(3, "docs(skills): export notes"), pull(4, "fix: a typo")]))
    found = by_title(data)
    assert {t: len(v["units"]) for t, v in found.items()} == {"widget: export": 2, "widget: other work": 2}
    assert data["tracks"][-1]["kind"] == "repo"  # leftovers come last


def test_one_session_never_joins_two_tracks():
    prs = [pull(1, "fix(export): a"), pull(2, "fix(export): b"), pull(3, "fix(crop): a"), pull(4, "fix(crop): b")]
    data = build(work("widget", merged=prs, sessions=[worked("s1", "widget-all", [1, 3]), worked("s2", "Only looked")]))
    found = by_title(data)
    assert set(found) == {"widget: export", "widget: crop"}
    assert all([s["title"] for s in t["sessions"]] == ["widget-all"] for t in found.values())
    assert [s["title"] for s in data["loose_sessions"]] == ["Only looked"]


def test_sessions_are_matched_by_ticket_owner_and_by_their_work_log():
    done = ticket("x-aaaaa", "done", owner="claude:1a2b3c4d", title="export: a")
    log = {"at": RECENT, "goal": "", "open": ["Measure it"], "waiting": ["Which format?"], "refs": "x-bbbbb is merged"}
    data = build(work("widget", [done, ticket("x-bbbbb", "done", title="export: b")],
                      sessions=[worked("1a2b3c4d-9999", "widget-export"), worked("far", "widget-far", host="laptop")]), logs={"far": log})
    track = by_title(data)["widget: export"]
    assert {s["title"] for s in track["sessions"]} == {"widget-export", "widget-far"}
    text = "\n".join(tracks.digest(data, "export"))
    assert "waits for the user: Which format?" in text and "(laptop, " in text


def test_editing_the_backlog_makes_no_track():
    data = build(work("widget", [ticket("x-epic1", "in_progress", type="epic"), ticket("x-aaaaa", "ready", parent="x-epic1"),
                                 ticket("x-bbbbb", "backlog", parent="x-epic1")]))
    assert data["tracks"] == []


@pytest.mark.parametrize("status, extra, state", [
    ("claimed", {"lease_until": (NOW + timedelta(hours=1)).isoformat()}, "in progress"), ("claimed", {"lease_until": OLD}, "stalled"),
    ("review", {}, "in review"), ("blocked", {}, "blocked"), ("blocked", {"labels": ["needs-human"]}, "waiting on you"),
    ("done", {}, "only tickets closed"),
])
def test_the_state_of_a_track(status, extra, state):
    assert build(work("widget", [ticket("x-aaaaa", status, **extra)]))["tracks"][0]["state"] == state


def test_words_that_look_like_a_ticket_are_not_one():
    known = ticket("session-a1b2c", "done")
    data = build(work("widget", [known], [pull(1, "feat: add session-store", refs="Refs session-a1b2c"),
                                          pull(2, "feat: add session-store again", "session-store"),
                                          pull(3, "feat: third", "af/session-qwert-new")]))
    assert {r["id"] for t in data["tracks"] for r in t["units"]} == {"session-a1b2c", None, "session-qwert"}
    assert "its ticket is not in a tracker here" in str(data["tracks"])


def test_the_totals_add_up_and_open_work_is_never_cut():
    many = [pull(n, f"fix(area{n // 2}): change {n}") for n in range(1000)]
    late = pull(900, "feat: the last open one", checks="failing", updatedAt=RECENT)
    data = build(work("widget", merged=[*many, pull(901, "chore(tracker): publish")], open_=[late]))
    found = data["found"]
    assert found["merged_prs"] + found["open_prs"] == found["prs_in_tracks"] + found["prs_tracker_upkeep"] == 1002
    text = "\n".join(tracks.digest(data))
    assert "PR #900 open, checks failing" in text
    assert len(text) < 30_000 and "more; --track" in text


def test_unfinished_branches_direct_commits_and_changed_files(tmp_path, tools, capsys):
    replies, _ = tools
    repo = make_repo(tmp_path / "widget", "https://github.com/acme/widget.git")
    commit(repo, "fix: squashed (#5)")
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    for branch in ("started", "merged-one", "theirs"):
        git(repo, "switch", "-q", "-c", branch, "main")
        commit(repo, f"feat: {branch}", "other@example.com" if branch == "theirs" else "me@example.com")
        if branch == "theirs":
            git(repo, "commit", "-q", "--amend", "--allow-empty", "--no-edit", "--author=O <other@example.com>")
    git(repo, "switch", "-q", "main")
    (repo / "new.txt").write_text("x", encoding="utf-8")
    replies["--state open"] = []
    replies["--state merged"] = [{**pull(5, "fix: squashed"), "headRefName": "merged-one", "author": {"login": "me"}, "createdAt": RECENT,
                                  "mergedAt": (NOW + timedelta(minutes=5)).isoformat()}]
    data = report(capsys, "--repo", str(repo))
    facts = [f for t in data["tracks"] for r in t["units"] for f in r["facts"]]
    assert facts == ["branch started without a pull request, only on this PC"]
    assert [r["title"] for t in data["tracks"] for r in t["units"] if r["commits"]] == ["feat: mine"]  # not the squashed one
    assert [(u["branch"], u["files"]) for u in data["uncommitted"]] == [("main", 1)]