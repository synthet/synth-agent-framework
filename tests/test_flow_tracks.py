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
    monkeypatch.delenv("CROSS_PC_SHARE", raising=False)
    monkeypatch.setattr(collect, "SHARE_CONFIG", tmp_path / "no-share.json")  # never the real share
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
    assert "x-aaaaa: Title x-aaaaa [in_progress" in capsys.readouterr().out
    seen = {tuple(c[:3]) if c[0] != "git" else tuple(c[:2]) for c in calls}
    assert not any(c[:2] == ["gh", "api"] and {"-X", "--method", "-f", "-F", "--field", "--raw-field", "--input"} & set(c) for c in calls)
    assert seen <= {("gh", "api", "repos/acme/tracked"), ("git", "rev-parse"), ("git", "config"), ("git", "log"), ("git", "for-each-ref"), ("git", "worktree"),
                    ("git", "--no-optional-locks"), ("git", "show"),
                    ("agent-flow", "workspaces", "list"), ("agent-flow", "list", "--all"),
                    ("gh", "repo", "view"), ("gh", "api", "user"), ("gh", "pr", "list"), ("gh", "search", "prs")}
    assert all("--get" in c for c in calls if c[:2] == ["git", "config"])
    assert all(c[2] == "list" for c in calls if c[:2] == ["git", "worktree"])
    assert all(c[2] == "status" for c in calls if c[1] == "--no-optional-locks")


# ------------------------------------------------------------------ tracks

build = collect.build_tracks.build


def tracked(name: str, tickets: list[dict] = (), prs: list[dict] = (), branches: list[dict] = (), commits: list[dict] = ()) -> dict:
    """One repository in the form build_tracks takes. Tickets count as worked on unless they wait."""
    rows = {t["id"]: {"recent": True, "touched": t["status"] in ("done", *collect.IN_FLIGHT), **t} for t in tickets}
    return {"name": name, "tickets": rows, "prs": list(prs), "branches": list(branches), "commits": list(commits), "base": "main"}


def pr(number: int, head: str, title: str = "", state: str = "merged", **extra) -> dict:
    return {"number": number, "headRefName": head, "title": title or f"Change {number}", "state": state, "createdAt": RECENT,
            **({"mergedAt": RECENT} if state == "merged" else {"updatedAt": RECENT, "checks": "passing"}), **extra}


def worked(id_: str, **extra) -> dict:
    return {"id": id_, "title": id_, "harness": "claude-code", "at": RECENT, "host": None, "prs": set(), "branches": set(),
            "repositories": [], "folder": "", "log": None, **extra}


def shapes(result: dict) -> set[tuple]:
    return {(t["kind"], frozenset(s["key"][1:] for s in t["steps"])) for t in result["tracks"]}


def test_an_epic_is_one_track_with_landed_current_and_next_steps():
    gaps = []
    result = build([tracked("app", [
        ticket("x-epic1", "in_progress", type="epic", title="Crop tool"),
        ticket("x-aaaaa", "done", parent="x-epic1"), ticket("x-bbbbb", "in_progress", parent="x-epic1"),
        ticket("x-ccccc", "ready", parent="x-epic1", priority="p1"),
        ticket("x-ddddd", "backlog", parent="x-epic1", blocked_by=["x-ccccc"]),
        ticket("x-eeeee", "cancelled", parent="x-epic1"),
    ], [pr(4, "af/x-aaaaa-first")])], [], gaps.append)
    [track] = result["tracks"]
    assert (track["kind"], track["title"], track["ref"], track["stage"]) == ("epic", "Crop tool", "x-epic1", "building")
    assert track["counts"] == {"planned": 1, "ready": 1, "building": 1, "landed": 1}
    assert [(s["ticket"]["id"], s["state"], [p["number"] for p in s["prs"]]) for s in sorted(track["steps"], key=lambda s: s["key"])] == [
        ("x-aaaaa", "landed", [4]), ("x-bbbbb", "building", [])]
    assert [(n["id"], n["waits_for"]) for n in track["next"]] == [("x-ccccc", []), ("x-ddddd", ["x-ccccc"])]
    assert gaps == []


def test_tickets_join_by_spec_and_links_but_not_by_a_shared_word():
    result = build([tracked("app", [
        ticket("x-spec1", "done", spec_ref="docs/crop.md#t-1"), ticket("x-spec2", "done", spec_ref="docs/crop.md#t-2"),
        ticket("x-link1", "done"), ticket("x-link2", "done", deps=[{"id": "x-link1", "kind": "discovered-from"}]),
        ticket("x-link3", "done", deps=[{"id": "x-link2", "kind": "blocks"}]),
        ticket("x-lone1", "done", title="Export the crop"), ticket("x-lone2", "done", title="Rename the crop"),
        ticket("x-same1", "done", title="viewer: zoom"), ticket("x-same2", "done", title="viewer: pan"),
    ])], [])
    assert shapes(result) == {
        ("spec", frozenset({("app", "x-spec1"), ("app", "x-spec2")})),
        ("linked", frozenset({("app", "x-link1"), ("app", "x-link2"), ("app", "x-link3")})),
        ("topic", frozenset({("app", "x-same1"), ("app", "x-same2")})),
        ("single", frozenset({("app", "x-lone1")})), ("single", frozenset({("app", "x-lone2")}))}


def test_work_found_during_an_epic_follows_it_without_counting_as_its_ticket():
    result = build([tracked("app", [
        ticket("x-epic1", "in_progress", type="epic"), ticket("x-aaaaa", "done", parent="x-epic1"),
        ticket("x-bbbbb", "done", deps=[{"id": "x-aaaaa", "kind": "discovered-from"}]),
        ticket("x-ccccc", "done", deps=[{"id": "x-bbbbb", "kind": "discovered-from"}]),
    ])], [])
    [track] = result["tracks"]
    assert (track["kind"], len(track["steps"]), track["total"]) == ("epic", 3, 1)


def test_a_session_or_a_text_that_names_several_tracks_never_merges_them():
    prs = [pr(n, f"af/x-aaaa{n}-work", body=f"Refs x-aaaa{n}\nRefs x-aaaa1, x-aaaa2") for n in range(1, 8)]
    repo = tracked("app", [ticket(f"x-aaaa{n}", "done") for n in range(1, 8)], prs)
    few = worked("few", prs={("app", 1), ("app", 2)})
    result = build([repo], [few, worked("many", prs={("app", n) for n in range(1, 8)}), worked("none")])
    assert len(result["tracks"]) == 7
    assert sum(few in t["sessions"] for t in result["tracks"]) == 2
    assert [s["id"] for s in result["coordinators"]] == ["many"]
    assert [s["id"] for s in result["unplaced_sessions"]] == ["none"]
    assert result["account"]["sessions"] == {"collected": 3, "in_tracks": 2, "unplaced": 1}


def test_a_pull_request_belongs_to_the_ticket_of_its_branch_then_title_then_refs():
    repo = tracked("app", [ticket(f"x-aaaa{n}", "done") for n in range(1, 5)], [
        pr(1, "af/x-aaaa1-slug", "Finish x-aaaa2", body="Refs x-aaaa3"), pr(2, "topic", "Finish x-aaaa2", body="Refs x-aaaa3"),
        pr(3, "topic-3", body="See x-aaaa4.\n\nRefs x-aaaa3"), pr(4, "topic-4", body="Follow-up ticket x-aaaa4")])
    owners = {p["number"]: s["key"] for t in build([repo], [])["tracks"] for s in t["steps"] for p in s["prs"]}
    assert owners == {1: ("ticket", "app", "x-aaaa1"), 2: ("ticket", "app", "x-aaaa2"), 3: ("ticket", "app", "x-aaaa3"),
                      4: ("pr", "app", 4)}


def test_sessions_attach_by_ticket_owner_branch_and_work_log():
    repo = tracked("app", [ticket("x-owned", "done", owner="claude:12345678"), ticket("x-other", "done")],
                   [], [{"name": "feat/zoom", "at": RECENT, "ahead": 2, "pushed": True}])
    log = {"goal": "Finish x-other", "files": "", "open": [], "waiting": []}
    result = build([repo], [worked("12345678-aaaa", host="peer"), worked("b", branches={("app", "feat/zoom")}), worked("c", log=log)])
    where = {s["id"]: t["steps"][0]["key"][2] for t in result["tracks"] for s in t["sessions"]}
    assert where == {"12345678-aaaa": "x-owned", "b": "feat/zoom", "c": "x-other"}


def test_the_same_change_in_several_repositories_is_one_track():
    result = build([tracked("one", prs=[pr(1, "icons", "Redraw the icons")]), tracked("two", prs=[pr(9, "icons-2", "Redraw the icons")]),
                    tracked("three", prs=[pr(2, "other", "Something else")])], [])
    assert {(t["kind"], tuple(sorted(t["repositories"]))) for t in result["tracks"]} == {("sweep", ("one", "two")), ("single", ("three",))}


def test_a_ticket_id_used_in_two_trackers_stays_two_tickets():
    result = build([tracked("one", [ticket("x-aaaaa", "done")]), tracked("two", [ticket("x-aaaaa", "done")]),
                    tracked("three", prs=[pr(5, "af/x-aaaaa-slug")])], [])
    assert shapes(result) == {("single", frozenset({(r, "x-aaaaa")})) for r in ("one", "two")} | {("single", frozenset({("three", 5)}))}


@pytest.mark.parametrize("status, prs, branch, landed, expected", [
    ("ready", [pr(1, "b")], None, 1, "landed"), ("ready", [], {"name": "b"}, None, "building"), ("backlog", [], None, None, "planned"),
    ("in_progress", [pr(1, "b", state="open")], None, None, "review"), ("in_progress", [pr(1, "b", state="open", isDraft=True)], None, None, "building"),
    ("blocked", [pr(1, "b", state="open", isDraft=True)], None, None, "blocked"), ("done", [], None, None, "landed"),
    (None, [], {"name": "b"}, None, "building"), (None, [pr(1, "b")], None, None, "landed"),
    # Open work is never reported as landed because something else of it was merged.
    ("blocked", [pr(1, "b")], None, 1, "blocked"), ("in_progress", [pr(1, "b")], {"name": "b"}, 1, "building"),
    ("in_progress", [pr(1, "b")], None, 1, "landed"), ("review", [pr(1, "b")], None, 1, "landed"), ("review", [], {"name": "b"}, None, "review"),
    (None, [pr(1, "b")], {"name": "b"}, None, "building"), ("done", [pr(1, "b")], {"name": "b"}, 1, "building"),
])
def test_the_state_of_a_step(status, prs, branch, landed, expected):
    row = {**ticket("x-aaaaa", status), "recent": True} if status else None
    assert collect.build_tracks.step_state(row, prs, branch, landed) == expected


def test_everything_collected_is_accounted_for():
    gaps = []
    repo = tracked("app", [ticket("x-epic1", "blocked", type="epic"), ticket("x-aaaaa", "done", parent="x-epic1"), ticket("x-bbbbb", "review")], [
        pr(1, "af/x-aaaaa-one"), pr(2, "af/x-epic1-spec"), pr(3, "loose"), pr(4, "chore/tracker", "chore(tracker): publish"),
        pr(5, "af/x-bbbbb-two", state="open")],
        [{"name": "af/x-bbbbb-two", "at": RECENT, "ahead": 1}, {"name": "spike", "at": RECENT, "ahead": 1}],
        [{"sha": "1", "at": RECENT, "subject": "fix: typo"}])
    account = build([repo], [], gaps.append)["account"]
    assert gaps == []
    assert account["merged PRs"] == {"collected": 4, "in_tracks": 2, "single": 1, "bookkeeping": 1}
    for name in ("open PRs", "tickets", "branches", "direct commits"):
        assert account[name]["collected"] == account[name]["in_tracks"] + account[name]["single"] + account[name]["bookkeeping"], name
    assert [account[n]["collected"] for n in ("open PRs", "tickets", "branches", "direct commits")] == [1, 2, 2, 1]


def test_a_ready_ticket_with_a_merged_pull_request_is_landed_not_ready():
    merged = [{"number": 7, "headRefName": "af/x-aaaaa-some-slug", "mergedAt": RECENT}]
    result = collect.summarize_tickets([ticket("x-aaaaa", "ready"), ticket("x-bbbbb", "ready"), ticket("x-ccccc", "ready")], SINCE, NOW, merged)
    assert result["ready_count"] == 2
    assert [(t["id"], t["status"], t["pr"]) for t in result["merged_not_closed"]] == [("x-aaaaa", "ready", 7)]


def test_editing_a_waiting_ticket_does_not_make_its_epic_active():
    epic = {"type": "epic"}
    rows = [ticket("x-epic1", "ready", **epic), ticket("x-aaaaa", "ready", parent="x-epic1"), ticket("x-bbbbb", "backlog", parent="x-epic1"),
            ticket("x-epic2", "in_progress", **epic, updated_at=OLD), ticket("x-ccccc", "claimed", parent="x-epic2")]
    assert [e["id"] for e in collect.summarize_tickets(rows, SINCE, NOW)["epics"]] == ["x-epic2"]


def test_the_newer_published_ticket_counts_and_both_statuses_show(tmp_path, tools, capsys):
    replies, _ = tools
    repo = make_repo(tmp_path / "tracked")
    (repo / ".agent-flow").mkdir()

    def row(id_: str, status: str, version: int, **extra) -> str:
        return json.dumps({**ticket(id_, status, version=version), "acceptance": [{"verdict": "Verified"}], **extra})

    (repo / ".agent-flow" / "tickets.jsonl").write_text("\n".join([
        row("x-aaaaa", "done", 5), row("x-bbbbb", "ready", 1), row("x-ccccc", "ready", 9), "not json",
        row("x-ddddd", "review", 1, deps=[{"id": "x-aaaaa", "kind": "parent"}])]), encoding="utf-8")
    git(repo, "add", ".")
    commit(repo, "chore(tracker): publish")
    replies["agent-flow list"] = [ticket("x-aaaaa", "ready", version=2), ticket("x-bbbbb", "in_progress", version=3),
                                  ticket("x-ccccc", "done", version=4)]
    entry = report(capsys, "--repo", str(repo), "--no-prs")["repositories"][0]
    assert entry["published_differs"] == [{"id": "x-aaaaa", "here": "ready", "published": "done"},
                                          {"id": "x-ddddd", "here": "missing", "published": "review"}]
    assert {t["id"] for t in entry["tracker"]["done"]} == {"x-aaaaa", "x-ccccc"}  # a closed ticket is never reopened
    assert collect.main(["--repo", str(repo), "--no-prs"]) == 0
    assert "x-aaaaa: ready here, done published" in capsys.readouterr().out


def test_unmerged_branches_and_unsaved_files_are_open_work(tmp_path, tools, capsys):
    replies, _ = tools
    repo = make_repo(tmp_path / "tracked")
    (repo / ".agent-flow").mkdir()
    replies["agent-flow list"] = [ticket("x-aaaaa", "ready"), ticket("x-bbbbb", "ready")]
    tree = tmp_path / "tracked.worktrees" / "x-aaaaa"
    git(repo, "worktree", "add", "-q", "-b", "af/x-aaaaa-crop", str(tree))
    git(repo, "branch", "merged-long-ago")
    commit(tree, "feat: crop")
    (tree / "draft.txt").write_text("x", encoding="utf-8")
    git(repo, "worktree", "add", "-q", "-b", "idea", str(tmp_path / "idea"))
    (tmp_path / "idea" / "note.txt").write_text("x", encoding="utf-8")
    data = report(capsys, "--repo", str(repo), "--no-prs")
    found = {b["name"]: (s["state"], b["ahead"], b.get("uncommitted"), b["pushed"], (s["ticket"] or {}).get("id"))
             for t in data["tracks"] for s in t["steps"] for b in s["branches"]}
    assert found == {"af/x-aaaaa-crop": ("building", 1, 1, False, "x-aaaaa"), "idea": ("building", 0, 1, True, None)}
    assert data["gaps"] == []
    assert collect.main(["--repo", str(repo), "--no-prs"]) == 0
    assert "branch af/x-aaaaa-crop: 1 commits not on the default branch, never pushed, 1 uncommitted files" in capsys.readouterr().out


def test_a_squash_merged_branch_is_not_open_work():
    branch = {"name": "topic", "at": OLD, "ahead": 2}
    later = {"name": "again", "at": RECENT, "ahead": 1}
    merged = [{"number": 1, "headRefName": name, "mergedAt": (NOW - timedelta(days=3)).isoformat()} for name in ("topic", "again")]
    work = collect.for_tracks({"name": "app"}, {}, {}, merged, [branch, later], [], "main", SINCE, NOW)
    assert [b["name"] for b in work["branches"]] == ["again"]


def test_no_list_is_cut_and_pull_requests_are_read_past_the_first_page(monkeypatch):
    rows = [{**pr(n, f"topic-{n}"), "author": {"login": "me"}} for n in range(150)]
    asked = []

    def fake(args, cwd=None):
        if "open" in args:
            return [], ""
        limit = int(args[args.index("--limit") + 1])
        asked.append(limit)
        return json.loads(json.dumps(rows[:limit])), ""

    monkeypatch.setattr(collect, "run_json", fake)
    result, err = collect.pull_requests({"key": "github.com/acme/widget"}, SINCE, "me")
    assert (err, asked, result["merged_count"], len(result["merged"]), result["partial"]) == ("", [100, 400], 150, 150, False)
    done = [ticket(f"x-aa{n:03}", "done") for n in range(40)]
    assert len(collect.summarize_tickets(done, SINCE, NOW)["done"]) == 40
    assert len(build([tracked("app", done)], [])["tracks"]) == 40


def test_the_name_the_user_gave_a_session_wins(tmp_path, tools, capsys):
    repo = make_repo(tmp_path / "widget")
    session(tmp_path, "s1", repo, "Generated title")
    append(tmp_path, "s1", '{"type":"custom-title","customTitle":"crop-fix"}', '{"type":"ai-title","aiTitle":"Later"}')
    assert [s["title"] for s in report(capsys, "--repo", str(repo), "--no-prs")["repositories"][0]["sessions"]] == ["crop-fix"]


LOG = """# Work log
## Goal
Finish the crop tool
## Done
- secret detail
## Open
1. Test the crop
   on a wide photo
2. Write the notes
## Waiting on the user
None.
## Files and branches
- feat/crop
"""


def make_share(tmp_path: Path, folder: str, age: timedelta = timedelta(days=1)) -> Path:
    at = datetime.now().astimezone() - age
    store = tmp_path / "share" / "private" / "session-logs"
    wrapup = store / "wrapups" / f"{at:%Y-%m-%d-%H%M}-peer"
    wrapup.mkdir(parents=True)
    (wrapup / "crop-12345678.md").write_text(LOG, encoding="utf-8")
    (wrapup / "wrapup.json").write_text(json.dumps({"sessions": [
        {"name": "crop", "session_id": "12345678-aaaa", "cwd": folder}]}), encoding="utf-8")
    (store / "session-ids").mkdir()
    (store / "session-ids" / "peer.jsonl").write_text("\n".join([
        json.dumps({"at": f"{at:%Y-%m-%dT%H:%M:%S%z}", "name": "crop", "session_id": "12345678-aaaa", "cwd": folder}),
        json.dumps({"at": f"{at:%Y-%m-%dT%H:%M:%S%z}", "name": "export", "session_id": "87654321-bbbb", "cwd": folder}), "{broken"]), encoding="utf-8")
    return tmp_path / "share"


def test_work_logs_of_other_pcs_are_matched_by_folder_name(tmp_path, tools, capsys, monkeypatch):
    repo = make_repo(tmp_path / "widget")
    git(repo, "checkout", "-q", "-b", "feat/crop")
    commit(repo, "feat: crop")
    share = make_share(tmp_path, "Q:\\Code\\Widget.worktrees\\topic\\src")
    data = report(capsys, "--repo", str(repo), "--no-prs", "--share", str(share))
    assert data["other_pcs"] == "saved sessions read from the share: peer 2"
    assert {"source": "sessions of other PCs", "reason": "1 entries could not be read"} in data["unread"]
    [track] = [t for t in data["tracks"] if t["steps"][0]["branches"]]
    [found] = track["sessions"]
    assert (found["title"], found["host"], found["repositories"]) == ("crop", "peer", ["widget"])
    assert found["log"]["open"] == ["Test the crop on a wide photo", "Write the notes"]
    assert found["log"]["waiting"] == []
    assert [s["title"] for s in data["unplaced_sessions"]] == ["export"]
    monkeypatch.setenv("CROSS_PC_SHARE", str(share))
    assert collect.main(["--repo", str(repo), "--no-prs"]) == 0
    out = capsys.readouterr().out
    assert "on peer, open: Test the crop on a wide photo | Write the notes" in out
    assert "secret detail" not in out


def test_sessions_elsewhere_show_only_in_a_wide_recap(tmp_path, tools, capsys):
    make_repo(tmp_path / "src" / "widget")
    share = make_share(tmp_path, "Q:\\Code\\gateway")
    narrow = report(capsys, "--repo", str(tmp_path / "src" / "widget"), "--no-prs", "--share", str(share))
    assert narrow["unplaced_sessions"] == []
    wide = report(capsys, "--root", str(tmp_path / "src"), "--no-prs", "--share", str(share))
    assert {(s["title"], s["folder"]) for s in wide["unplaced_sessions"]} == {("crop", "Q:\\Code\\gateway"), ("export", "Q:\\Code\\gateway")}


def test_without_a_share_the_recap_works_and_says_so(tmp_path, tools, capsys):
    repo = make_repo(tmp_path / "widget")
    data = report(capsys, "--repo", str(repo), "--no-prs")
    assert "no synced share is set up" in data["other_pcs"]
    assert data["unread"] == []
    gone = report(capsys, "--repo", str(repo), "--no-prs", "--share", str(tmp_path / "nowhere"))
    assert [u["source"] for u in gone["unread"]] == ["sessions of other PCs"]


def test_the_digest_is_shortened_to_fit_and_a_track_prints_in_full(tmp_path, tools, capsys, monkeypatch):
    replies, _ = tools
    repo = make_repo(tmp_path / "tracked")
    (repo / ".agent-flow").mkdir()
    replies["agent-flow list"] = [ticket("x-epic1", "in_progress", type="epic", title="Crop tool")] + [
        ticket(f"x-aa{n:03}", "done", parent="x-epic1", title=f"Step {n} " + "word " * 25) for n in range(300)] + [
        ticket("x-zzzzz", "in_progress", parent="x-epic1", lease_until=(NOW + timedelta(hours=1)).isoformat())]
    assert collect.main(["--repo", str(repo), "--no-prs"]) == 0
    out = capsys.readouterr().out
    assert len(out) < collect.FITS + 1000
    assert "building 1 > landed 300" in out and "of 300 shown" in out and "Shortened to fit" in out
    assert collect.main(["--repo", str(repo), "--no-prs", "--track", "CROP"]) == 0
    assert "Step 250" in capsys.readouterr().out
    assert collect.main(["--repo", str(repo), "--no-prs", "--track", "nothing like it"]) == 0
    assert "no track or session matches" in capsys.readouterr().out


def test_all_also_finds_pull_requests_in_repositories_without_a_checkout(tmp_path, tools, capsys):
    replies, calls = tools
    repo = make_repo(tmp_path / "widget", "https://github.com/me/widget.git")

    def found(slug: str, number: int, title: str, **extra) -> dict:
        return {"number": number, "title": title, "body": "", "createdAt": RECENT, "updatedAt": RECENT, "closedAt": None,
                "isDraft": False, "repository": {"nameWithOwner": slug}, **extra}

    replies["api user"] = {"login": "me"}
    replies["workspaces list"] = {"workspaces": []}
    replies["pr list"] = []
    replies["search prs --author me --state open"] = [found("me/brand", 2, "feat: more marks"), found("me/widget", 9, "has a checkout")]
    replies["search prs --author me --merged"] = [
        found("me/brand", 1, "feat(icons): first marks", body="Refs x-aaaa1", closedAt=RECENT),
        found("me/brand", 3, "fix: before the period", closedAt=OLD), found("other/widget", 4, "fix: upstream", closedAt=RECENT)]
    replies["repos/me/brand/contents"] = ticket("x-aaaa1", "in_progress")  # one line of the published snapshot
    data = report(capsys, "--all", "--repo", str(repo))
    assert data["without_checkout"] == [{"name": "brand", "merged": 1, "open": 1}, {"name": "other/widget", "merged": 1, "open": 0}]
    steps = {(s["repo"], s["title"]): s for t in data["tracks"] for s in t["steps"]}
    assert steps["brand", "Title x-aaaa1"]["state"] == "landed"
    assert steps["brand", "feat: more marks"]["state"] == "review"
    assert ("other/widget", "fix: upstream") in steps and not any(repo == "widget" and "checkout" in title for repo, title in steps)
    assert data["account"]["merged PRs"]["collected"] == data["account"]["open PRs"]["collected"] + 1 == 2 and data["gaps"] == []
    assert not any("repos/other/" in " ".join(c) for c in calls)
    assert collect.main(["--all", "--repo", str(repo)]) == 0
    assert "no checkout here, only pull requests and published tickets read: brand (1 merged, 1 open)" in capsys.readouterr().out
    calls.clear()
    assert report(capsys, "--repo", str(repo))["without_checkout"] == []
    assert not any(c[:2] == ["gh", "search"] for c in calls)


def test_one_cause_that_hits_many_repositories_is_said_once(tmp_path, tools, capsys):
    replies, _ = tools
    for name in ("a", "b", "c"):
        make_repo(tmp_path / "src" / name, f"https://github.com/me/{name}.git")
    replies["api repos/me/a "] = {"nameWithOwner": "me/renamed"}  # "gh repo view" fails, and the other quota still answers
    assert collect.main(["--root", str(tmp_path / "src")]) == 0
    out = capsys.readouterr().out
    assert out.count("gh not installed") == 2  # the login, and the pull requests of all three
    assert "INCOMPLETE: 2 sources could not be read" in out and "pull requests in 3 repositories (" in out
    assert "renamed (" in out


def test_local_sessions_outside_every_repository_show_in_a_wide_recap(tmp_path, tools, capsys):
    make_repo(tmp_path / "src" / "widget")
    (tmp_path / "notes").mkdir()
    session(tmp_path, "12345678-aaaa", tmp_path / "notes", "Plan the gateway")
    session(tmp_path, "headless", tmp_path / "notes", "Scripted", entrypoint="sdk-cli")
    share = make_share(tmp_path, str(tmp_path / "notes"))  # this PC's own session, wrapped up
    wide = ("--root", str(tmp_path / "src"), "--no-prs", "--share", str(share))
    data = report(capsys, *wide)
    found = {s["title"]: s for s in data["unplaced_sessions"]}
    assert set(found) == {"Plan the gateway", "export"}
    assert found["Plan the gateway"]["log"]["open"][1] == "Write the notes"
    assert data["sessions_left_out"]["scripted or untitled outside these repositories"] == 1
    assert collect.main([*wide, "--track", "gateway"]) == 0
    out = capsys.readouterr().out
    assert "Test the crop on a wide photo | Write the notes" in out and "full log:" in out
    assert report(capsys, "--repo", str(tmp_path / "src" / "widget"), "--no-prs", "--share", str(share))["unplaced_sessions"] == []
