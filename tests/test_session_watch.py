"""session-watch: run state and identity come from Claude Code's session files; only waiting sessions are candidates."""
from __future__ import annotations

import importlib.util
import inspect
import json
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def load(name, relative):
    spec = importlib.util.spec_from_file_location(name, ROOT / relative)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


watch = load("session_watch", ".claude/skills/session-watch/scripts/watch.py")
fanout = load("session_fanout_for_watch", ".claude/skills/session-fanout/scripts/fanout.py")


def session(folder, pid, name, status, waiting=None, updated=1_000_000, **extra):
    item = {"pid": pid, "sessionId": f"s-{pid}", "cwd": str(folder), "name": name, "status": status,
            "statusUpdatedAt": updated, "kind": "interactive", "entrypoint": "cli", **extra}
    if waiting:
        item["waitingFor"] = waiting
    (folder / f"{pid}.json").write_text(json.dumps(item), encoding="utf-8")


@pytest.fixture
def live(monkeypatch):
    dead = set()
    monkeypatch.setattr(watch, "alive", lambda pid, started=None: pid not in dead)
    return dead


def test_only_waiting_sessions_are_candidates(tmp_path, live):
    session(tmp_path, 1, "busy one", "busy")
    session(tmp_path, 2, "asks", "waiting", "input needed", updated=1_000_000)
    session(tmp_path, 3, "done", "idle")
    rows = watch.rows(tmp_path, now_ms=1_120_000)
    assert [r["name"] for r in rows if r["candidate"]] == ["asks"]
    assert rows[0]["name"] == "asks" and rows[0]["age_seconds"] == 120
    assert rows[0]["waiting_for"] == "input needed"


def test_dead_scripted_and_background_sessions_are_dropped(tmp_path, live):
    session(tmp_path, 1, "gone", "waiting", "input needed")
    session(tmp_path, 2, "sdk", "waiting", "input needed", entrypoint="sdk-py")
    session(tmp_path, 3, "bg", "waiting", "input needed", kind="background")
    (tmp_path / "4.json").write_text("{not json", encoding="utf-8")
    live.add(1)
    assert watch.rows(tmp_path) == []


def test_alive_matches_session_fanout():
    """The copy must keep fanout.py's reused-pid rule."""
    assert inspect.getsource(watch.alive).split('"""')[2] == inspect.getsource(fanout.alive).split('"""')[2]


def test_alive_rejects_a_reused_pid():
    if os.name != "nt":
        pytest.skip("creation time is checked on Windows only")
    assert watch.alive(os.getpid(), started="1") is False
    assert watch.alive(os.getpid()) is True


def test_wait_ignores_a_question_already_open_and_reports_a_new_one(tmp_path, live, monkeypatch):
    session(tmp_path, 1, "old question", "waiting", "input needed", updated=5)
    session(tmp_path, 2, "worker", "busy")
    calls = []

    def later(_seconds):
        calls.append(1)
        session(tmp_path, 2, "worker", "waiting", "permission prompt", updated=9)

    monkeypatch.setattr(watch.time, "sleep", later)
    item = watch.wait(tmp_path, timeout=30, interval=1)
    assert item["name"] == "worker" and item["waiting_for"] == "permission prompt" and calls


def test_wait_times_out(tmp_path, live):
    session(tmp_path, 1, "old question", "waiting", "input needed")
    assert watch.wait(tmp_path, timeout=0.05, interval=0.01) is None
    assert watch.main(["--sessions-dir", str(tmp_path), "wait", "--timeout", "0.05", "--interval", "0.01"]) == 3


def test_status_text_marks_waiting_sessions(tmp_path, live, capsys):
    session(tmp_path, 1, "asks", "waiting", "input needed")
    session(tmp_path, 2, "works", "busy")
    assert watch.main(["--sessions-dir", str(tmp_path), "status"]) == 0
    out = capsys.readouterr().out
    assert "* asks | waiting (input needed)" in out and "  works | busy" in out and "1 waiting" in out
    assert "s-1" not in out  # ids stay in --json


def test_status_json(tmp_path, live, capsys):
    session(tmp_path, 1, "asks", "waiting", "input needed", updated=42)
    assert watch.main(["--sessions-dir", str(tmp_path), "status", "--json"]) == 0
    (row,) = json.loads(capsys.readouterr().out)
    assert row["session_id"] == "s-1" and row["status_updated_at"] == 42 and row["candidate"] is True


def test_user_idle(monkeypatch, capsys):
    monkeypatch.setattr(watch, "idle_seconds", lambda: 3.0)
    assert watch.main(["user-idle", "--seconds", "10"]) == 5
    monkeypatch.setattr(watch, "idle_seconds", lambda: 30.0)
    assert watch.main(["user-idle", "--seconds", "10"]) == 0
    monkeypatch.setattr(watch, "idle_seconds", lambda: None)
    assert watch.main(["user-idle"]) == 5 and "treat as active" in capsys.readouterr().out


def test_idle_seconds_reads_this_desktop():
    seconds = watch.idle_seconds()
    assert seconds is None if os.name != "nt" else seconds >= 0


def test_script_never_sends_input():
    text = (ROOT / ".claude/skills/session-watch/scripts/watch.py").read_text(encoding="utf-8")
    for word in ("SendInput", "keybd_event", "WriteConsoleInput", "type_text", "press_key", "subprocess"):
        assert word not in text
