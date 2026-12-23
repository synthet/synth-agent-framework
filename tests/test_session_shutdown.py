"""session-shutdown: an event per idle session, every hold is honoured, and an armed shutdown works once. Never powers off."""
from __future__ import annotations

import importlib.util
import json
import os
import sys
import time
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / ".claude/skills/session-shutdown/scripts/shutdown.py"
SPEC = importlib.util.spec_from_file_location("session_shutdown", SCRIPT)
down = importlib.util.module_from_spec(SPEC)
sys.modules["session_shutdown"] = down
SPEC.loader.exec_module(down)

OWN = "c08b6caf-9c47-4d1b-95e3-5da1692afea4"
OTHER = "339c11f0-2ac6-4593-9a52-56262ee1eb87"


def row(session_id=OTHER, name="gallery", status="idle", minutes=20.0, waiting_for=None):
    since = int((time.time() - minutes * 60) * 1000)
    return {"name": name, "status": status, "waiting_for": waiting_for, "age_seconds": int(minutes * 60), "cwd": "/src/" + name,
            "session_id": session_id, "pid": 1, "status_updated_at": since, "candidate": status == "waiting"}


class Pc:
    """A pretend PC: tests change what runs on it, and how long the user has been away."""
    def __init__(self):
        self.rows, self.away, self.off, self.hidden, self.terminals = [], 9999.0, 0, [], []


@pytest.fixture
def pc(tmp_path, monkeypatch):
    fake = Pc()

    def power_off():
        fake.off += 1
        return 0

    monkeypatch.setenv("SESSION_ORCHESTRATOR_DIR", str(tmp_path / "record"))
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", OWN)
    monkeypatch.setattr(down.watch, "rows", lambda *a: [row(OWN, "watcher", "busy", 0), *fake.rows])
    monkeypatch.setattr(down.watch, "idle_seconds", lambda: fake.away)
    monkeypatch.setattr(down, "hidden_sessions", lambda *a: fake.hidden)
    monkeypatch.setattr(down, "terminals", lambda ignore: [t for t in fake.terminals if t not in ignore])
    monkeypatch.setattr(down, "quiet_since", lambda *a: 0.0)
    monkeypatch.setattr(down, "power_off", power_off)
    monkeypatch.setattr(down, "COUNTDOWN", 0.05)
    monkeypatch.setattr(down.wrapup, "private", lambda folder: True)
    monkeypatch.setattr(down.os, "name", "nt")
    monkeypatch.setattr(down, "boot_time", lambda: 1000.0)
    fake.dir = tmp_path / "logs"
    return fake


@pytest.fixture(autouse=True)
def never_really(monkeypatch):
    monkeypatch.setattr(down.subprocess, "run", lambda *a, **k: pytest.fail(f"a test ran {a}"))


def run(*args, capsys=None):
    code = down.main(list(args))
    return (code, capsys.readouterr().out) if capsys else code


def events(capsys, timeout="0"):
    capsys.readouterr()
    code = down.main(["next", "--timeout", timeout, "--interval", "0.01"])
    return code, json.loads(capsys.readouterr().out)


def log(path, text="x"):
    Path(path).write_text("\n".join(f"## {h}\n{text}" for h in down.wrapup.HEADINGS), encoding="utf-8")
    later = time.time() + 1
    os.utime(path, (later, later))


def summary(pc):
    log(next(pc.dir.glob("watcher-*.md"), pc.dir / f"watcher-{OWN[:8]}.md"))
    path = pc.dir / "summary.md"
    path.write_text("all done", encoding="utf-8")
    os.utime(path, (time.time() + 5, time.time() + 5))


def test_an_idle_session_is_asked_closed_and_then_all_is_done(pc, capsys):
    assert run("arm", str(pc.dir)) == 0
    pc.rows = [row(minutes=5)]
    assert events(capsys) == (3, [])  # not idle long enough, and it holds the shutdown
    pc.rows = [row()]
    code, (event,) = events(capsys)
    assert code == 0 and event["event"] == "ask" and event["log"] in event["message"] and event["session_id"] == OTHER
    assert events(capsys) == (3, [])  # the same state isn't reported twice
    log(event["log"])
    pc.rows = [row(minutes=0)]
    assert [e["event"] for e in events(capsys)[1]] == ["close"]
    pc.rows = []
    assert [e["event"] for e in events(capsys)[1]] == ["done"]


def test_background_work_gets_the_longer_time_and_work_is_never_interrupted(pc, capsys):
    run("arm", str(pc.dir))
    pc.rows = [row(status="shell", minutes=30), row("b" * 36, "engine", "busy", 500), row("c" * 36, "odd", "unknown", 500)]
    assert events(capsys) == (3, [])
    pc.rows[0] = row(status="shell", minutes=50)
    assert [e["name"] for e in events(capsys)[1]] == ["gallery"]


def test_a_session_without_a_log_is_asked_three_times_then_stuck_once(pc, capsys):
    run("arm", str(pc.dir))
    kinds = []
    for minutes in (20, 21, 22, 23, 24):
        pc.rows = [row(minutes=minutes)]
        kinds += [e["event"] for e in events(capsys)[1]]
    assert kinds == ["ask", "ask", "ask", "stuck"]
    assert "gallery" in run("status", capsys=capsys)[1]


def test_a_question_is_never_answered_and_its_log_counts_only_while_nothing_changes(pc, capsys, monkeypatch):
    run("arm", str(pc.dir))
    pc.rows = [row(status="waiting", minutes=30, waiting_for="input needed")]
    assert events(capsys) == (3, [])
    pc.rows = [row(status="waiting", minutes=50, waiting_for="input needed")]
    (event,) = events(capsys)[1]
    assert event["event"] == "question" and "message" not in event
    assert run("stand-in", OTHER) == 2  # no log yet
    log(event["log"])
    monkeypatch.setattr(down, "quiet_since", lambda *a: time.time())
    assert run("stand-in", OTHER) == 2  # a subagent still writes
    monkeypatch.setattr(down, "quiet_since", lambda *a: 0.0)
    assert run("stand-in", OTHER) == 0
    assert [e["event"] for e in events(capsys)[1]] == ["done"]
    pc.rows = [row(status="waiting", minutes=1, waiting_for="permission prompt")]
    assert events(capsys) == (3, []) and run("stand-in", OTHER) == 2


def ready(pc):
    assert run("arm", str(pc.dir)) == 0
    summary(pc)


def test_finish_shuts_down_once(pc):
    ready(pc)
    assert run("finish") == 0 and pc.off == 0  # dry run
    assert run("finish", "--apply") == 0 and pc.off == 1
    assert run("finish", "--apply") == 2 and pc.off == 1


@pytest.mark.parametrize("change", [
    lambda pc: pc.rows.append(row(minutes=500)),  # started, or left out of the plan
    lambda pc: pc.rows.append(row(status="busy", minutes=0)),
    lambda pc: pc.hidden.append("a session without a tab runs"),
    lambda pc: pc.terminals.append("t4"),
    lambda pc: (pc.dir / "summary.md").unlink(),
    lambda pc: next(pc.dir.glob("watcher-*.md")).unlink(),
    lambda pc: os.utime(pc.dir / "summary.md", (1, 1)),
])
def test_everything_that_holds_the_shutdown(pc, change):
    ready(pc)
    change(pc)
    assert run("finish", "--apply") == 4 and pc.off == 0


def test_work_that_starts_during_the_countdown_holds_it(pc, monkeypatch):
    ready(pc)
    monkeypatch.setattr(down.time, "sleep", lambda s: pc.rows.append(row(status="busy", minutes=0)))
    assert run("finish", "--apply") == 4 and pc.off == 0


def test_the_user_stops_it(pc, monkeypatch, capsys):
    ready(pc)
    pc.away = 1.0
    assert run("finish", "--apply", "--timeout", "0") == 5 and pc.off == 0
    pc.away = 9999.0
    monkeypatch.setattr(down, "COUNTDOWN", 5.0)
    monkeypatch.setattr(down.time, "sleep", lambda s: setattr(pc, "away", 0.0))
    assert run("finish", "--apply") == 5 and pc.off == 0
    assert "the user is back" in capsys.readouterr().out


@pytest.mark.parametrize("change", ["cancel", "boot", "expired"])
def test_a_cancelled_old_or_expired_arming_does_nothing(pc, monkeypatch, capsys, change):
    ready(pc)
    if change == "cancel":
        assert run("cancel") == 0
    elif change == "boot":
        monkeypatch.setattr(down, "boot_time", lambda: 90000.0)
    else:
        down.save(down.state_file(), {**down.read_state(), "expires": time.time() - 1})
    assert run("finish", "--apply") == 2 and pc.off == 0
    assert [e["event"] for e in events(capsys)[1]] == ["over"]


def test_cancel_during_the_countdown(pc, monkeypatch):
    ready(pc)
    monkeypatch.setattr(down.time, "sleep", lambda s: down.main(["cancel"]))
    assert run("finish", "--apply") == 4 and pc.off == 0


def test_no_shutdown_leaves_the_pc_on(pc):
    assert run("arm", str(pc.dir), "--no-shutdown") == 0
    summary(pc)
    assert run("finish", "--apply") == 0 and pc.off == 0


def test_only_one_watcher(pc, monkeypatch, tmp_path):
    run("arm", str(pc.dir))
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", OTHER)
    pc.rows = [row()]
    assert run("arm", str(tmp_path / "second")) == 2 and run("finish", "--apply") == 2 and pc.off == 0
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "")
    assert run("arm", str(tmp_path / "third")) == 2


@pytest.mark.parametrize("bad", [["--idle", "0"], ["--stale", "5"], ["--hours", "100"]])
def test_bad_times(pc, bad):
    with pytest.raises(SystemExit):
        run("arm", str(pc.dir), *bad)


def test_windows_is_never_asked_to_force(monkeypatch):
    seen = []
    monkeypatch.setenv("SystemRoot", "C:/Windows")
    monkeypatch.setattr(down.subprocess, "run", lambda argv: seen.append(argv) or type("Done", (), {"returncode": 0}))
    assert down.power_off() == 0 and seen[0][1:] == ["/s", "/t", "0"]


def test_scripted_sessions_and_unreadable_files_are_seen(tmp_path):
    (tmp_path / "1.json").write_text(json.dumps({"pid": os.getpid(), "cwd": "/src", "name": "job", "entrypoint": "sdk-py"}), encoding="utf-8")
    (tmp_path / "2.json").write_text("{", encoding="utf-8")
    found = down.hidden_sessions(tmp_path)
    assert len(found) == 2 and "job" in found[0]
