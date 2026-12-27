"""session-watch: run state and identity come from Claude Code's session files; only waiting sessions are candidates."""
from __future__ import annotations

import importlib.util
import inspect
import json
import os
import subprocess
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


@pytest.fixture
def clock(monkeypatch):
    """Each sleep moves the time on and runs the next step of the story."""
    class Clock:
        now, steps = 0.0, []

        def sleep(self, seconds):
            self.now += seconds
            if self.steps:
                self.steps.pop(0)()

    fake = Clock()
    fake.steps = []
    monkeypatch.setattr(watch.time, "sleep", fake.sleep)
    monkeypatch.setattr(watch.time, "monotonic", lambda: fake.now)
    monkeypatch.delenv("CLAUDE_CODE_SESSION_ID", raising=False)
    return fake


def stopped(folder, *who, timeout=100, settle=20):
    found = watch.wait_stopped(folder, who, timeout=timeout, interval=10, settle=settle)
    return [(r["name"], r["status"]) for r in found]


@pytest.mark.parametrize("working", ["busy", "shell"])
@pytest.mark.parametrize("state", ["idle", "waiting"])
def test_wait_stopped_returns_a_session_that_stays_stopped(tmp_path, live, clock, working, state):
    session(tmp_path, 1, "worker", working, updated=1)
    clock.steps = [lambda: session(tmp_path, 1, "worker", state, updated=2)]
    assert stopped(tmp_path) == [("worker", state)]
    assert clock.now == 30  # seen at 10, settled for 20


def test_wait_stopped_ignores_a_short_pause(tmp_path, live, clock):
    session(tmp_path, 1, "worker", "busy", updated=1)
    clock.steps = [lambda: session(tmp_path, 1, "worker", "idle", updated=2),
                   lambda: session(tmp_path, 1, "worker", "busy", updated=3)]
    assert stopped(tmp_path) == []


def test_wait_stopped_restarts_the_settle_time_when_the_state_changes(tmp_path, live, clock):
    session(tmp_path, 1, "worker", "busy", updated=1)
    clock.steps = [lambda: session(tmp_path, 1, "worker", "idle", updated=2),
                   lambda: session(tmp_path, 1, "worker", "waiting", "input needed", updated=3)]
    assert stopped(tmp_path) == [("worker", "waiting")] and clock.now == 40


def test_wait_stopped_counts_an_old_stop_only_after_new_work(tmp_path, live, clock):
    session(tmp_path, 1, "old", "waiting", "input needed", updated=1)
    session(tmp_path, 2, "done", "idle", updated=1)
    assert stopped(tmp_path) == []
    clock.steps = [lambda: session(tmp_path, 1, "old", "idle", updated=2)]  # answered and done between two looks
    assert stopped(tmp_path) == [("old", "idle")]


def test_wait_stopped_reports_a_session_that_closed(tmp_path, live, clock):
    session(tmp_path, 1, "worker", "busy", updated=1)
    session(tmp_path, 2, "finished earlier", "idle", updated=1)
    clock.steps = [lambda: live.update({1, 2})]
    assert stopped(tmp_path) == [("worker", "gone")]


def test_wait_stopped_returns_every_session_that_settled(tmp_path, live, clock):
    for pid in (1, 2):
        session(tmp_path, pid, f"w{pid}", "busy", updated=1)
    clock.steps = [lambda: [session(tmp_path, pid, f"w{pid}", "idle", updated=2) for pid in (1, 2)]]
    assert stopped(tmp_path) == [("w1", "idle"), ("w2", "idle")]


def test_wait_stopped_watches_only_the_named_sessions(tmp_path, live, clock):
    for pid in (1, 2):
        session(tmp_path, pid, f"w{pid}", "busy", updated=1)
    clock.steps = [lambda: session(tmp_path, 1, "w1", "idle", updated=2)]
    assert stopped(tmp_path, "w2") == []
    session(tmp_path, 1, "w1", "busy", updated=3)
    clock.steps = [lambda: session(tmp_path, 1, "w1", "idle", updated=4)]
    assert stopped(tmp_path, "s-1", "w2") == [("w1", "idle")]


def test_wait_stopped_leaves_out_the_caller(tmp_path, live, clock, monkeypatch):
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "s-1")
    session(tmp_path, 1, "me", "busy", updated=1)
    clock.steps = [lambda: session(tmp_path, 1, "me", "idle", updated=2)]
    assert stopped(tmp_path) == []


def test_wait_stopped_does_not_report_a_running_background_command(tmp_path, live, clock):
    session(tmp_path, 1, "worker", "busy", updated=1)
    clock.steps = [lambda: session(tmp_path, 1, "worker", "shell", updated=2)]
    assert stopped(tmp_path) == []


def test_wait_stopped_follows_a_session_that_starts_during_the_wait(tmp_path, live, clock):
    session(tmp_path, 2, "old", "idle", updated=1)
    clock.steps = [lambda: session(tmp_path, 1, "new", "idle", updated=1),
                   lambda: session(tmp_path, 1, "new", "idle", updated=2)]
    assert stopped(tmp_path) == [("new", "idle")]


def test_wait_stopped_waits_out_a_stop_seen_before_the_timeout(tmp_path, live, clock):
    session(tmp_path, 1, "worker", "busy", updated=1)
    clock.steps = [lambda: session(tmp_path, 1, "worker", "idle", updated=2)]
    assert stopped(tmp_path, timeout=10) == [("worker", "idle")] and clock.now == 30
    session(tmp_path, 1, "worker", "busy", updated=3)
    clock.steps = [lambda: session(tmp_path, 1, "worker", "idle", updated=4),
                   lambda: session(tmp_path, 1, "worker", "busy", updated=5)]
    assert stopped(tmp_path, timeout=10) == []  # it carried on, so the timeout holds


def test_wait_stopped_on_the_command_line(tmp_path, live, clock, capsys):
    session(tmp_path, 1, "worker", "busy", updated=1)
    clock.steps = [lambda: session(tmp_path, 1, "worker", "idle", updated=2)]
    base = ["--sessions-dir", str(tmp_path), "wait"]
    assert watch.main([*base, "--stopped", "worker"]) == 0
    assert [r["session_id"] for r in json.loads(capsys.readouterr().out)] == ["s-1"]
    assert watch.main([*base, "--stopped", "worker", "--timeout", "10"]) == 3
    assert watch.main([*base, "--stopped", "nobody"]) == 2
    session(tmp_path, 2, "worker", "busy")
    assert watch.main([*base, "--stopped", "worker"]) == 2
    for wrong in (["worker"], ["--stopped", "--settle", "-1"]):
        with pytest.raises(SystemExit):
            watch.main([*base, *wrong])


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
    for word in ("SendInput", "keybd_event", "WriteConsoleInput", "type_text", "press_key", "Popen", "os.system"):
        assert word not in text
    # It may start two things: ps, and Herdr's read and focus commands. Anything else needs a decision by the owner.
    assert text.count("subprocess.") == text.count("subprocess.run(") + 1 == 3  # the extra one is TimeoutExpired
    assert watch.HERDR == {
        "hc": ("herdr-core", (("ls",), ("get",), ("read",))),
        "synth-mux": ("synth-mux", (("status",), ("do", "agent.focus"))),
        "herdr-app": ("herdr-app", (("status",), ("do", "agent.focus"))),
    }


class FakeHerdr:
    """Herdr's two programs. Session s-2 (pid 2) runs in t4: its parent 20 has the terminal's shell 30 as parent."""

    def __init__(self, app="claude-code", pid=30):
        self.calls, self.focused, self.on_read = [], "t1", lambda: None
        self.closed = ()
        self.terminal = {"address": "t4", "pid": pid, "labels": {"where": "Tools / asks", "herdr.tab": "tab-t4"},
                         "status": {"app": app, "state": "done"} if app else None}

    def __call__(self, program, *args):
        if program in self.closed:
            raise watch.HerdrError("no window")
        self.calls.append((program, *args))
        if args[0] == "ls":
            return {"terminals": [{"address": "t4"}, {"address": "vps/t4"}]}
        if args[0] == "get":
            assert args[1] == "t4"  # another machine's process ids mean nothing here
            return self.terminal
        if args[0] == "read":
            self.on_read()
            return {"text": "Which report?\n1. Short", "complete": False, "why": "blocked", "how": "screen"}
        if args[0] == "do":
            self.focused = json.loads(args[2])["terminal"]
            return {"ok": True}
        return {"agent": "t1", "tab": f"tab-{self.focused}"}  # "agent" lags in the real one too


@pytest.fixture
def herdr(tmp_path, live, monkeypatch):
    session(tmp_path, 1, "elsewhere", "busy")
    session(tmp_path, 2, "asks", "waiting", "input needed", updated=7)
    fake = FakeHerdr()
    monkeypatch.setattr(watch, "herdr", fake)
    monkeypatch.setattr(watch, "parents", lambda: {1: 10, 10: 0, 2: 20, 20: 30, 30: 40, 40: 30})
    monkeypatch.setattr(watch, "idle_seconds", lambda: 60.0)
    return fake


def call(tmp_path, *args):
    return watch.main(["--sessions-dir", str(tmp_path), *args])


def test_a_session_is_matched_to_its_herdr_terminal_by_process(tmp_path, herdr, capsys):
    assert call(tmp_path, "status", "--herdr", "--json") == 0
    rows = {r["name"]: r for r in json.loads(capsys.readouterr().out)}
    assert rows["asks"]["terminal"] == "t4" and rows["asks"]["where"] == "Tools / asks"
    assert rows["elsewhere"]["terminal"] is None and rows["asks"]["asks"] is None
    herdr.terminal["status"].update(state="blocked", kind="permission", msg="approve Bash: ls")
    assert call(tmp_path, "status", "--herdr", "--json") == 0
    asks = {r["name"]: r["asks"] for r in json.loads(capsys.readouterr().out)}
    assert asks == {"asks": {"kind": "permission", "msg": "approve Bash: ls"}, "elsewhere": None}
    assert call(tmp_path, "status", "--herdr") == 0
    assert "| t4 Tools / asks" in capsys.readouterr().out


@pytest.mark.parametrize("change", [{"pid": 99}, {"status": None}, {"status": {"app": "codex", "state": "idle"}}])
def test_a_terminal_that_is_not_surely_the_sessions_is_not_used(tmp_path, herdr, capsys, change):
    herdr.terminal.update(change)
    assert call(tmp_path, "read", "asks") == 1
    assert "can't tell" in capsys.readouterr().err
    assert not [c for c in herdr.calls if "read" in c]


def test_two_sessions_in_one_terminal_are_not_told_apart(tmp_path, herdr, monkeypatch, capsys):
    monkeypatch.setattr(watch, "parents", lambda: {1: 30, 2: 20, 20: 30})
    assert call(tmp_path, "status", "--herdr", "--json") == 0
    assert [r["terminal"] for r in json.loads(capsys.readouterr().out)] == [None, None]
    assert call(tmp_path, "read", "asks") == 1 and "can't tell" in capsys.readouterr().err


def test_show_needs_the_tab_id_to_confirm(tmp_path, herdr, capsys):
    del herdr.terminal["labels"]["herdr.tab"]
    assert call(tmp_path, "show", "asks") == 1 and "not confirmed" in capsys.readouterr().err


def test_read_returns_the_screen_with_the_state_it_belongs_to(tmp_path, herdr, capsys):
    assert call(tmp_path, "read", "s-2") == 0
    out = json.loads(capsys.readouterr().out)
    assert out["text"].startswith("Which report?") and out["why"] == "blocked" and out["complete"] is False
    assert out["session_id"] == "s-2" and out["status_updated_at"] == 7 and out["waiting_for"] == "input needed"
    assert not [c for c in herdr.calls if c[0] != "hc"]  # reading never moves the user's view


def test_read_refuses_a_screen_when_the_session_moved_on(tmp_path, herdr, capsys):
    herdr.on_read = lambda: session(tmp_path, 2, "asks", "busy", updated=8)
    assert call(tmp_path, "read", "asks") == 4
    captured = capsys.readouterr()
    assert "Which report?" not in captured.out and "moved on" in captured.err


def test_show_needs_an_idle_user_and_confirms_the_tab(tmp_path, herdr, monkeypatch, capsys):
    assert call(tmp_path, "show", "asks") == 0 and herdr.focused == "t4"
    herdr.focused = "t1"
    for seconds in (3.0, None):
        monkeypatch.setattr(watch, "idle_seconds", lambda seconds=seconds: seconds)
        assert call(tmp_path, "show", "asks") == 5 and herdr.focused == "t1"


@pytest.mark.parametrize("closed, used", [((), "synth-mux"), (("synth-mux",), "herdr-app")])
def test_show_uses_the_open_window_and_synth_mux_first(tmp_path, herdr, closed, used):
    herdr.closed = closed
    assert call(tmp_path, "show", "asks") == 0
    assert {c[0] for c in herdr.calls if c[0] != "hc"} == {used}  # the other window doesn't move


def test_show_reports_a_tab_that_did_not_come_forward(tmp_path, herdr, monkeypatch, capsys):
    real = herdr.__call__
    monkeypatch.setattr(watch, "herdr", lambda *a: {"ok": True} if a[1] == "do" else real(*a))
    assert call(tmp_path, "show", "asks") == 1 and "not confirmed" in capsys.readouterr().err


def test_a_shared_or_unknown_name_is_refused(tmp_path, herdr, capsys):
    session(tmp_path, 3, "asks", "busy")
    assert call(tmp_path, "read", "asks") == 2 and "2 live sessions" in capsys.readouterr().err
    assert call(tmp_path, "read", "nobody") == 2
    assert call(tmp_path, "read", "s-2") == 0


@pytest.mark.parametrize("args", [
    ("hc", "send", "t4", "yes"), ("hc", "keys", "t4", "enter"), ("hc", "kill", "t4"), ("hc", "interrupt", "t4"),
    ("herdr-app", "ls"), ("herdr-app", "do", "terminal.send_key", "{}"), ("herdr-app", "do", "tab.close", "{}"),
    ("synth-mux", "ls"), ("synth-mux", "do", "terminal.send_key", "{}"), ("synth-mux", "do", "tab.close", "{}"), ("hc",), ("hc", "run", "x"),
])
def test_only_read_and_focus_commands_can_run(monkeypatch, args):
    monkeypatch.setattr(watch.subprocess, "run", lambda *a, **k: pytest.fail("it ran"))
    with pytest.raises(ValueError):
        watch.herdr(*args)


def test_herdr_errors_are_reported(tmp_path, live, monkeypatch, capsys):
    monkeypatch.setattr(watch, "program_path", lambda name: None)
    assert call(tmp_path, "status", "--herdr") == 1 and "isn't installed" in capsys.readouterr().err
    monkeypatch.setattr(watch, "program_path", lambda name: name)
    for text, expected in (('{"error": {"kind": "x", "message": "no terminal"}}', "no terminal"), ("oops", "no JSON")):
        done = watch.subprocess.CompletedProcess([], 1, text, "")
        monkeypatch.setattr(watch.subprocess, "run", lambda *a, done=done, **k: done)
        assert call(tmp_path, "status", "--herdr") == 1 and expected in capsys.readouterr().err


def test_arguments_reads_the_words_of_a_real_process():
    script = "import sys; print(flush=True); sys.stdin.read()"
    child = subprocess.Popen([sys.executable, "-c", script, "two words", "--x=1"], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    try:
        child.stdout.readline()  # it runs now: right after the start, Linux can show an empty command line
        words = watch.arguments(child.pid)
        if sys.platform == "darwin":  # ps doesn't show where a word with spaces ends
            assert words[-3:] == ["two", "words", "--x=1"]
        else:
            assert words[-4:] == ["-c", script, "two words", "--x=1"]
    finally:
        child.communicate()
    assert watch.arguments(0) is None or os.name != "nt"


def test_parents_reads_this_process():
    assert watch.parents()[os.getpid()] == os.getppid()
