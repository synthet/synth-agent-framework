"""session-wrapup: a session is closable only with a complete, fresh log and an idle state; the script never types or kills."""
from __future__ import annotations

import datetime
import importlib.util
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / ".claude/skills/session-wrapup/scripts/wrapup.py"
SPEC = importlib.util.spec_from_file_location("session_wrapup", SCRIPT)
wrapup = importlib.util.module_from_spec(SPEC)
sys.modules["session_wrapup"] = wrapup
SPEC.loader.exec_module(wrapup)

LOG = "\n".join(f"## {heading}\n\n{heading} text\n" for heading in wrapup.HEADINGS)


def row(name="gallery", status="idle", updated=None, **extra):
    return {"name": name, "session_id": f"id-{name}", "cwd": "/src", "status": status, "waiting_for": None,
            "status_updated_at": updated, **extra}


@pytest.fixture(autouse=True)
def no_real_record(monkeypatch, tmp_path_factory):
    monkeypatch.setenv("SESSION_ORCHESTRATOR_DIR", str(tmp_path_factory.mktemp("record")))


@pytest.fixture
def item(tmp_path):
    path = tmp_path / "gallery.md"
    path.write_text(LOG, encoding="utf-8")
    return {"name": "gallery", "session_id": "id-gallery", "cwd": str(tmp_path), "log": str(path), "own": False}


def started(item, offset=-60):
    return Path(item["log"]).stat().st_mtime + offset


def test_complete_log_and_idle_can_be_closed(item):
    state = wrapup.judge(item, row(), started(item))
    assert state["state"] == "can be closed" and state["ready"]


@pytest.mark.parametrize("status, words", [("busy", "still works"), ("shell", "background command"), ("unknown", "still works")])
def test_a_working_session_is_not_ready(item, status, words):
    state = wrapup.judge(item, row(status=status), started(item))
    assert not state["ready"] and words in state["why"]


def test_a_waiting_session_is_the_users(item):
    state = wrapup.judge(item, row(status="waiting", waiting_for="permission prompt"), started(item))
    assert not state["ready"] and "only they answer that" in state["why"]


def test_an_old_log_does_not_count(item):
    state = wrapup.judge(item, row(), started(item, offset=60))
    assert not state["ready"] and "older than the request" in state["why"]


def test_work_long_after_the_log_does_not_count(item):
    later = int((Path(item["log"]).stat().st_mtime + wrapup.LATE + 5) * 1000)
    assert "more after its log" in wrapup.judge(item, row(updated=later), started(item))["why"]
    assert wrapup.judge(item, row(updated=later - 10_000), started(item))["ready"]


def test_a_log_needs_text_under_every_heading(item):
    path = Path(item["log"])
    path.write_text(LOG.replace("Open text", ""), encoding="utf-8")
    assert "nothing under: Open" in wrapup.judge(item, row(), started(item))["why"]
    path.write_text("```\n" + LOG + "```\n", encoding="utf-8")  # headings in a code block are an example
    assert not wrapup.judge(item, row(), started(item))["ready"]
    path.unlink()
    assert wrapup.judge(item, row(), 0)["why"] == "no log yet"


def test_a_gone_session_is_closed_and_its_missing_log_shows(item):
    Path(item["log"]).unlink()
    state = wrapup.judge(item, None, 0)
    assert state["state"] == "closed" and state["ready"] and state["log"] == "no log yet"


def test_the_own_session_is_never_closable(item):
    assert wrapup.judge({**item, "own": True}, row(status="busy"), started(item))["state"] == "own session"


def test_start_marks_the_own_session_and_narrows(tmp_path):
    rows = [row("gallery"), row("engine"), row("mine")]
    plan = wrapup.start(tmp_path / "a", [], ["engine"], rows, "id-mine")
    assert [(i["name"], i["own"]) for i in plan["sessions"]] == [("gallery", False), ("mine", True)]
    plan = wrapup.start(tmp_path / "b", ["engine"], [], rows, "id-mine")
    assert [i["name"] for i in plan["sessions"]] == ["engine", "mine"]
    with pytest.raises(FileExistsError):
        wrapup.start(tmp_path / "a", [], [], rows, None)
    with pytest.raises(LookupError):
        wrapup.start(tmp_path / "c", ["twin"], [], [row("twin"), row("twin")], None)


def test_a_log_in_another_place_is_read_there(tmp_path, item):
    plan = {"started": started(item), "sessions": [{**item, "log": str(tmp_path / "never-written.md")}]}
    assert not wrapup.judge(plan["sessions"][0], row(), plan["started"])["ready"]
    wrapup.use_log(tmp_path, plan, "gallery", Path(item["log"]))
    saved = json.loads((tmp_path / "wrapup.json").read_text(encoding="utf-8"))
    assert wrapup.judge(saved["sessions"][0], row(), saved["started"])["ready"]
    with pytest.raises(LookupError):
        wrapup.use_log(tmp_path, plan, "gallery", tmp_path / "gone.md")
    with pytest.raises(LookupError):
        wrapup.use_log(tmp_path, plan, "engine", Path(item["log"]))


def test_the_message_names_the_log_and_every_heading(item):
    text = wrapup.message(item)
    assert item["log"] in text and all(f"## {heading}" in text for heading in wrapup.HEADINGS)
    assert "Don't commit, push, merge" in text and "no passwords" in text


@pytest.fixture
def repo(tmp_path):
    folder = tmp_path / "repo"
    folder.mkdir()
    run = lambda *args: subprocess.run(["git", "-C", str(folder), *args], check=True, capture_output=True)
    run("init", "-q", "-b", "main")
    (folder / ".gitignore").write_text("private/\n", encoding="utf-8")
    run("add", ".")
    run("-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", "first")
    return folder


def test_logs_go_only_where_git_does_not_see_them(repo, tmp_path):
    assert wrapup.private(repo / "private" / "today")
    assert not wrapup.private(repo / "docs" / "today")
    assert wrapup.private(tmp_path / "elsewhere")


def test_unsaved_work_comes_from_git(repo):
    (repo / "new.txt").write_text("x", encoding="utf-8")
    found = wrapup.checkouts([{"name": "a", "cwd": str(repo)}, {"name": "b", "cwd": str(repo)}])
    assert [(w["sessions"], w["branch"], w["changed"], w["unpushed"]) for w in found] == [(["a", "b"], "main", 1, 1)]


def test_a_session_in_a_submodule_is_listed(repo, tmp_path_factory):
    outer = tmp_path_factory.mktemp("outer")
    subprocess.run(["git", "init", "-q", str(outer)], check=True)
    subprocess.run(["git", "-C", str(outer), "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(repo), "inner"],
                   check=True, capture_output=True)
    (outer / "inner" / "new.txt").write_text("x", encoding="utf-8")
    (work,) = wrapup.checkouts([{"name": "a", "cwd": str(outer / "inner")}])
    assert (Path(work["path"]).name, work["sessions"], work["changed"], work["unpushed"]) == ("inner", ["a"], 1, 0)


def test_a_clean_checkout_and_an_unreadable_folder_are_listed_too(repo, item):
    git = ["git", "-C", str(repo)]
    subprocess.run([*git, "update-ref", "refs/remotes/origin/main", "HEAD"], check=True)
    subprocess.run([*git, "worktree", "add", "-q", "-b", "clean-side", str(repo.parent / "side")], check=True)
    lost = {**item, "name": "lost", "session_id": "id-lost", "cwd": str(repo / "gone")}
    text = wrapup.summary({"started": 0, "sessions": [{**item, "cwd": str(repo)}, lost]}, [], None, datetime.datetime(2026, 1, 2))
    assert "| gallery | main | 0 | 0 |" in text
    assert "| lost | no git checkout, or git can't read it | can't tell | can't tell |" in text
    assert "clean-side" not in text  # clean, and no session started there


def test_summary_has_state_open_work_and_resume_command(item):
    other = row("late", status="busy")
    text = wrapup.summary({"started": started(item), "sessions": [item]}, [other], "All paused.", datetime.datetime(2026, 1, 2, 3, 4))
    assert "**In short:** All paused." in text and "| gallery | closed | complete |" in text
    assert "claude --resume id-gallery" in text and "Open text" in text and "late (busy)" in text


def test_nothing_waiting_is_left_out_of_the_summary(item):
    Path(item["log"]).write_text(LOG.replace("Waiting on the user text", "None."), encoding="utf-8")
    text = wrapup.summary({"started": 0, "sessions": [item]}, [], None, datetime.datetime(2026, 1, 2))
    assert "None.\n\n## Open work" not in text and "## Waiting on you\n\n## Open work" in text


def test_command_line_from_start_to_summary(tmp_path, monkeypatch, capsys):
    live = [row("gallery"), row("mine", status="busy")]
    monkeypatch.setattr(wrapup.watch, "rows", lambda folder=None: live)
    monkeypatch.setattr(wrapup, "private", lambda folder: True)
    monkeypatch.setattr(wrapup, "checkouts", lambda folders: [])
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "id-mine")
    folder = tmp_path / "wrap"
    assert wrapup.main(["start", str(folder)]) == 0
    assert capsys.readouterr().out.count("The user is wrapping up") == 1
    assert [entry["source"] for entry in wrapup.fanout.saved()] == ["wrapup"] * len(wrapup.fanout.saved()) != []
    assert wrapup.main(["start", str(folder)]) == 2
    assert wrapup.main(["check", str(folder)]) == 3
    log = next(i["log"] for i in json.loads((folder / "wrapup.json").read_text())["sessions"] if not i["own"])
    Path(log).write_text(LOG, encoding="utf-8")
    os.utime(log, (time.time() + 1, time.time() + 1))
    assert wrapup.main(["check", str(folder)]) == 0
    assert wrapup.main(["summary", str(folder)]) == 0 and (folder / "summary.md").is_file()


def test_start_can_leave_working_and_waiting_sessions_alone(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(wrapup.watch, "rows", lambda folder=None: [row("gallery"), row("busy", "busy"), row("asks", "waiting"), row("mine", "busy")])
    monkeypatch.setattr(wrapup, "private", lambda folder: True)
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "id-mine")
    assert wrapup.main(["start", str(tmp_path / "wrap"), "--idle"]) == 0
    assert {i["name"] for i in json.loads((tmp_path / "wrap/wrapup.json").read_text())["sessions"]} == {"gallery", "mine"}
    assert wrapup.main(["start", str(tmp_path / "next"), "--idle", "--skip", "busy"]) == 0  # a name that --idle leaves out anyway


def test_the_copy_of_unfinished_work_is_recorded_and_gets_outdated(tmp_path, item, monkeypatch):
    monkeypatch.setattr(wrapup.watch, "rows", lambda folder=None: [])
    folder, plan, day = tmp_path / "wrap", {"started": started(item), "sessions": [item]}, datetime.datetime(2026, 1, 2)
    folder.mkdir()
    (folder / "wrapup.json").write_text(json.dumps(plan), encoding="utf-8")

    def now():
        return json.loads((folder / "wrapup.json").read_text(encoding="utf-8"))

    assert "Not backed up: the unfinished work isn't saved yet." in wrapup.summary(now(), [], None, day)
    copy = tmp_path / "set"
    copy.mkdir()
    assert wrapup.main(["saved", str(folder), str(copy)]) == 2  # not a set that save-work wrote
    assert wrapup.main(["saved", str(folder), "--none", " "]) == 2 and "saved" not in now()
    (copy / "SHA256SUMS").write_text("", encoding="utf-8")
    (copy / "manifest.json").write_text("{}", encoding="utf-8")
    assert wrapup.main(["saved", str(folder), str(copy)]) == 2  # it doesn't say when it was made
    stamp = datetime.datetime.now(datetime.timezone.utc).isoformat()
    (copy / "manifest.json").write_text(json.dumps({"created_utc": stamp}), encoding="utf-8")
    assert wrapup.main(["saved", str(folder), str(copy)]) == 0 and wrapup.unsaved(now()) is None
    assert f"Copy of the unfinished work: `{copy}`" in wrapup.summary(now(), [], None, day)
    os.utime(item["log"], (time.time() + 60, time.time() + 60))
    assert "before the log of gallery" in wrapup.unsaved(now())
    os.utime(item["log"], (time.time() - 1, time.time() - 1))
    assert wrapup.main(["saved", str(folder), "--none", "nothing unfinished", "--left-out", "gallery, stash 0: a key in it"]) == 0
    assert "- gallery, stash 0: a key in it" in wrapup.summary(now(), [], None, day)
    assert "No copy was made: nothing unfinished" in wrapup.summary(now(), [], None, day)


def test_the_script_has_no_way_to_type_or_kill():
    source = SCRIPT.read_text(encoding="utf-8")
    assert not any(word in source for word in ("os.kill", "taskkill", "TerminateProcess", '"keys"', "hc send"))
