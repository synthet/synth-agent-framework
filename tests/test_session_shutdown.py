"""session-shutdown: an event per idle session, every hold is honoured, and an armed shutdown works once. Never powers off."""
from __future__ import annotations

import importlib.util
import json
import os
import subprocess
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
        self.locked, self.answers, self.forced = False, [], []  # what Windows answers to each attempt (then 0), and which were forced
        self.watcher_runs, self.quiet, self.worked, self.dir = True, 0.0, 0.0, Path()


@pytest.fixture
def pc(tmp_path, monkeypatch):
    fake = Pc()

    def power_off(force=False):
        fake.forced.append(force)
        code = fake.answers.pop(0) if fake.answers else 0
        fake.off += code == 0
        return code

    monkeypatch.setenv("SESSION_ORCHESTRATOR_DIR", str(tmp_path / "record"))
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", OWN)
    monkeypatch.setattr(down.watch, "rows", lambda *a: [row(OWN, "watcher", "busy", 0), *fake.rows])
    monkeypatch.setattr(down.watch, "idle_seconds", lambda: fake.away)
    monkeypatch.setattr(down, "hidden_sessions", lambda *a: fake.hidden)
    monkeypatch.setattr(down, "terminals", lambda state: [t for t in fake.terminals if t not in state["ignore"]])
    monkeypatch.setattr(down, "power_off", power_off)
    monkeypatch.setattr(down, "screen_locked", lambda: fake.locked)
    monkeypatch.setattr(down, "quiet_since", lambda *a: fake.quiet)
    monkeypatch.setattr(down, "worked_until", lambda *a: fake.worked)
    monkeypatch.setattr(down.watch, "running", lambda *a: [{"sessionId": OWN, "pid": 1, "procStart": "77"}])
    monkeypatch.setattr(down.watch, "alive", lambda pid, started=None: fake.watcher_runs and (pid, started) == (1, "77"))
    monkeypatch.setattr(down, "COUNTDOWN", 0.05)
    monkeypatch.setattr(down.wrapup, "private", lambda folder: True)
    monkeypatch.setattr(down, "WINDOWS", True)
    fake.dir = tmp_path / "logs"
    return fake


@pytest.fixture(autouse=True)
def never_really(monkeypatch):
    monkeypatch.setattr(down.subprocess, "run", lambda *a, **k: pytest.fail(f"a test ran {a}"))


def run(*args, capsys=None):
    code = down.main(list(args))
    return (code, capsys.readouterr().out) if capsys else code


def arm(pc, *options):
    """Begin a wrap-up in a new folder, as the skill says, and arm with it."""
    if not (pc.dir / "wrapup.json").exists():
        down.wrapup.start(pc.dir, [], [], down.watch.rows(), OWN)
    return run("arm", str(pc.dir), *options)


def save_work(pc, later=3.0, **copy):
    plan = json.loads((pc.dir / "wrapup.json").read_text(encoding="utf-8"))
    plan["saved"] = {"at": time.time() + later, "recorded": time.time(), "where": None, "why": "nothing unfinished", **copy}
    (pc.dir / "wrapup.json").write_text(json.dumps(plan), encoding="utf-8")


def events(capsys, timeout="0"):
    capsys.readouterr()
    code = down.main(["next", "--timeout", timeout, "--interval", "0.01"])
    return code, json.loads(capsys.readouterr().out)


def nothing(capsys):
    """Whether next had nothing to report but what holds the shutdown."""
    code, found = events(capsys)
    return code == 3 and [e["event"] for e in found] == ["holds"] and bool(found[0]["why"])


def pass_time(minutes, session_id=OTHER):
    """Pretend that the last request to this session is older."""
    state = down.read_state()
    plan = down.read_plan(state)
    next(i for i in plan["sessions"] if i["session_id"] == session_id)["asked"] -= minutes * 60
    down.save_plan(state, plan)


def log(path, text="x"):
    Path(path).write_text("\n".join(f"## {h}\n{text}" for h in down.wrapup.HEADINGS), encoding="utf-8")
    later = time.time() + 1
    os.utime(path, (later, later))


def summary(pc):
    log(next(pc.dir.glob("watcher-*.md"), pc.dir / f"watcher-{OWN[:8]}.md"))
    path = pc.dir / "summary.md"
    path.write_text("all done", encoding="utf-8")
    os.utime(path, (time.time() + 5, time.time() + 5))
    save_work(pc)


def test_an_idle_session_is_asked_closed_and_then_all_is_done(pc, capsys):
    assert arm(pc) == 0
    pc.rows = [row(minutes=5)]
    assert nothing(capsys)  # not idle long enough, and it holds the shutdown
    pc.rows = [row(minutes=25)]
    code, (event,) = events(capsys)
    assert code == 0 and event["event"] == "ask" and event["log"] in event["message"] and event["session_id"] == OTHER
    assert nothing(capsys)  # it gets time to react
    log(event["log"])
    pc.rows = [row(minutes=0)]
    assert [e["event"] for e in events(capsys)[1]] == ["close"]
    pc.rows = []
    assert [e["event"] for e in events(capsys)[1]] == ["done"]


def test_background_work_gets_the_longer_time_and_work_is_never_interrupted(pc, capsys):
    arm(pc)
    pc.rows = [row(status="shell", minutes=30), row("b" * 36, "engine", "busy", 500), row("c" * 36, "odd", "unknown", 500)]
    assert nothing(capsys)
    pc.rows[0] = row(status="shell", minutes=50)
    assert [e["name"] for e in events(capsys)[1]] == ["gallery"]


def test_a_session_without_a_log_is_asked_three_times_then_stuck_once(pc, capsys):
    arm(pc)
    kinds, pc.rows = [], [row(minutes=30)]  # its state never changes: the message didn't reach it
    for _ in range(5):
        kinds += [e["event"] for e in events(capsys)[1]]
        pass_time(21)
    assert kinds == ["ask", "ask", "ask", "stuck", "holds"]
    assert "gallery" in run("status", capsys=capsys)[1]


def test_a_question_is_never_answered_and_its_log_counts_only_while_nothing_changes(pc, capsys):
    arm(pc)
    pc.rows = [row(status="waiting", minutes=30, waiting_for="input needed")]
    assert nothing(capsys)
    pc.rows = [row(status="waiting", minutes=50, waiting_for="input needed")]
    (event,) = events(capsys)[1]
    assert event["event"] == "question" and "message" not in event
    assert run("stand-in", OTHER) == 2  # no log yet
    log(event["log"])
    pc.quiet = time.time()
    assert run("stand-in", OTHER) == 2  # a subagent still writes
    pc.quiet = 0.0
    assert run("stand-in", OTHER) == 0
    assert [e["event"] for e in events(capsys)[1]] == ["done"]
    pc.quiet = time.time()
    assert nothing(capsys)  # a subagent writes again
    pc.quiet = 0.0
    pc.rows = [row(status="waiting", minutes=1, waiting_for="permission prompt")]
    assert nothing(capsys) and run("stand-in", OTHER) == 2
    pc.rows = [row(minutes=0)]  # the user answered, it worked a little and is idle
    assert nothing(capsys)
    pc.rows = [row(minutes=25)]
    pass_time(30)
    assert [e["event"] for e in events(capsys)[1]] == ["ask"]


def test_a_session_that_ended_without_a_log_is_reported_and_holds(pc, capsys):
    arm(pc)
    pc.rows = [row(minutes=25)]
    (asked,) = events(capsys)[1]
    pc.rows = []
    (event,) = events(capsys)[1]
    assert event["event"] == "no-log" and event["log"] == asked["log"] and nothing(capsys)
    summary(pc)
    assert run("finish", "--apply") == 4 and pc.off == 0
    log(event["log"])
    assert [e["event"] for e in events(capsys)[1]] == ["done"]


@pytest.mark.parametrize("by_watcher", [True, False])
def test_an_ended_session_that_worked_on_after_its_log_holds(pc, capsys, by_watcher):
    arm(pc)
    pc.rows = [row(status="waiting", minutes=50, waiting_for="input needed") if by_watcher else row(minutes=25)]
    (event,) = events(capsys)[1]
    log(event["log"])
    if by_watcher:
        assert run("stand-in", OTHER) == 0
    summary(pc)
    pc.rows = []  # closed, with nothing done since
    pc.worked = time.time() - 30
    assert run("finish") == 0
    pc.worked = time.time() + 480  # it answered again before it ended
    assert run("finish", "--apply") == 4 and pc.off == 0
    assert [e["event"] for e in events(capsys)[1]] == ["no-log"] and nothing(capsys)
    pc.worked += 600  # resumed, worked and ended once more
    assert [e["event"] for e in events(capsys)[1]] == ["no-log"]


def test_the_last_answer_counts_and_not_what_closing_writes(tmp_path):
    def line(kind, stamp, model="claude"):
        return json.dumps({"type": kind, "timestamp": stamp, "message": {"model": model}})

    path = tmp_path / "-src" / f"{OTHER}.jsonl"
    path.parent.mkdir()
    path.write_text("\n".join([line("assistant", "2026-12-23T04:39:00.000Z"), line("user", "2026-12-23T04:50:00.000Z"),
                               line("assistant", "2026-12-23T04:51:00.000Z", "<synthetic>"), '{"type": "assistant"', "{}"]), encoding="utf-8")
    first = down.worked_until(OTHER, tmp_path)
    assert time.strftime("%H:%M", time.gmtime(first)) == "04:39"
    helper = tmp_path / "-src" / OTHER / "subagents" / "a.jsonl"
    helper.parent.mkdir(parents=True)
    helper.write_text(line("assistant", "2026-12-23T04:59:00.000Z"), encoding="utf-8")
    assert down.worked_until(OTHER, tmp_path) == first + 1200 and down.worked_until(OWN, tmp_path) == 0


def test_a_wrapped_session_that_works_again_holds(pc, capsys):
    arm(pc)
    pc.rows = [row(minutes=25)]
    log(events(capsys)[1][0]["log"])
    summary(pc)
    pc.rows = [row(minutes=0)]
    assert run("finish") == 0
    pc.quiet = time.time()
    assert run("finish") == 4
    pc.quiet, pc.rows = 0.0, [row(status="busy", minutes=0)]
    assert run("finish") == 4
    pc.rows = [{**row(minutes=0), "status_updated_at": int((time.time() + 300) * 1000)}]  # idle again, but minutes after its log
    assert run("finish") == 4


def ready(pc, *options):
    assert arm(pc, *options) == 0
    summary(pc)


def test_arming_needs_a_wrap_up_that_this_session_began(pc, capsys):
    assert run("arm", str(pc.dir)) == 2 and "run session-wrapup first" in capsys.readouterr().err
    for change in ({"started": time.time() - 13 * 3600}, {"sessions": []}):
        down.wrapup.start(pc.dir, [], [], down.watch.rows(), OWN)
        plan = json.loads((pc.dir / "wrapup.json").read_text(encoding="utf-8"))
        (pc.dir / "wrapup.json").write_text(json.dumps({**plan, **change}), encoding="utf-8")
        assert run("arm", str(pc.dir)) == 2 and down.read_state() is None
        (pc.dir / "wrapup.json").unlink()


def test_a_session_asked_by_the_wrap_up_gets_its_time_and_then_two_more_requests(pc, capsys):
    pc.rows = [row(minutes=25)]
    assert arm(pc) == 0
    assert nothing(capsys)  # the wrap-up asked it a moment ago
    for _ in range(2):
        pass_time(25)
        assert [e["event"] for e in events(capsys)[1]] == ["ask"]
    pass_time(25)
    assert [e["event"] for e in events(capsys)[1]] == ["stuck"]


def test_no_shutdown_before_the_unfinished_work_is_saved(pc, capsys):
    pc.rows = [row(minutes=25)]
    ready(pc)
    plan = json.loads((pc.dir / "wrapup.json").read_text(encoding="utf-8"))
    log(next(item["log"] for item in plan["sessions"] if not item["own"]))
    pc.rows = []
    assert run("finish") == 0
    save_work(pc, later=-60)  # before that session's log
    assert run("finish", "--apply") == 4 and "save it again" in capsys.readouterr().out
    save_work(pc, where=str(pc.dir / "gone"))
    assert run("finish", "--apply") == 4 and "is gone" in capsys.readouterr().out
    del plan["sessions"][1:]
    (pc.dir / "wrapup.json").write_text(json.dumps(plan | {"saved": None}), encoding="utf-8")
    assert run("finish", "--apply") == 4 and "isn't saved yet" in capsys.readouterr().out and pc.off == 0


def test_a_set_that_is_older_than_a_log_does_not_count_however_late_it_is_recorded(pc, tmp_path):
    pc.rows = [row(minutes=25)]
    ready(pc)
    pc.rows = []
    log(next(i["log"] for i in down.read_plan(down.read_state())["sessions"] if not i["own"]))
    made = tmp_path / "set" / "gallery"
    made.mkdir(parents=True)
    (made.parent / "SHA256SUMS").write_text("", encoding="utf-8")
    for minutes, code in ((-5, 4), (5, 0)):
        stamp = down.datetime.datetime.fromtimestamp(time.time() + minutes * 60, down.datetime.timezone.utc).isoformat(timespec="seconds")
        (made / "manifest.json").write_text(json.dumps({"created_utc": stamp}), encoding="utf-8")
        assert down.wrapup.main(["saved", str(pc.dir), str(made.parent)]) == 0
        assert run("finish") == code


def test_the_summary_must_be_newer_than_the_record_of_the_saved_work(pc, capsys):
    ready(pc)
    save_work(pc, recorded=time.time() + 60)
    assert run("finish", "--apply") == 4 and "write it again" in capsys.readouterr().out and pc.off == 0


def test_arming_again_asks_a_stuck_session_again(pc, capsys):
    pc.rows = [row(minutes=25)]
    arm(pc)
    for _ in range(3):
        pass_time(25)
        events(capsys)
    assert run("cancel") == 0 and arm(pc) == 0
    assert [e["event"] for e in events(capsys)[1]] == ["ask"]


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


def test_no_shutdown_where_the_users_input_cannot_be_read(pc):
    ready(pc)
    pc.away = None
    assert run("finish", "--apply") == 4 and pc.off == 0


@pytest.mark.parametrize("change", ["cancel", "restart", "expired"])
def test_a_cancelled_old_or_expired_arming_does_nothing(pc, capsys, change):
    ready(pc)
    if change == "cancel":
        assert run("cancel") == 0
    elif change == "restart":
        pc.watcher_runs = False
    else:
        down.save(down.state_file(), {**down.read_state(), "expires": time.time() - 1})
    assert run("finish", "--apply") == 2 and pc.off == 0
    if change == "cancel":
        assert run("next") == 2 and run("cancel") == 2
    else:
        assert [e["event"] for e in events(capsys)[1]] == ["over"]


def test_a_cancel_while_next_waits_ends_it(pc, monkeypatch, capsys):
    arm(pc)
    pc.rows = [row(status="busy", minutes=0)]
    monkeypatch.setattr(down.time, "sleep", lambda s: down.take())
    assert [e["event"] for e in events(capsys, "60")[1]] == ["over"]


def test_a_cancel_in_the_last_check_wins(pc, monkeypatch):
    ready(pc)
    calls, real = [], down.unfinished

    def last_check(*args):
        calls.append(1)
        if len(calls) == 2:
            assert run("cancel") == 0
        return real(*args)

    monkeypatch.setattr(down, "unfinished", last_check)
    assert run("finish", "--apply") == 4 and len(calls) == 2 and pc.off == 0


def test_an_older_finish_does_not_use_a_new_arming(pc, monkeypatch, tmp_path):
    ready(pc)
    state = down.read_state()
    pc.dir = tmp_path / "again"
    ready(pc)  # the new arming could shut down at once
    assert down.finish(state, True, 0) == 4 and pc.off == 0
    assert down.take(state["id"]) is None and down.read_state()["id"] != state["id"]
    assert run("finish") == 0


def test_an_arming_that_expires_while_finish_waits(pc, monkeypatch):
    ready(pc)
    monkeypatch.setattr(down.time, "sleep", lambda s: down.save(down.state_file(), {**down.read_state(), "expires": time.time() - 1}))
    assert run("finish", "--apply") == 4 and pc.off == 0


def test_logs_that_git_would_pick_up_are_refused(pc, monkeypatch):
    monkeypatch.setattr(down.wrapup, "private", lambda folder: False)
    assert arm(pc) == 2 and down.read_state() is None


@pytest.mark.parametrize("part", ["ls", "get", "sessions"])
def test_a_herdr_error_holds(monkeypatch, tmp_path, part):
    def herdr(program, install, command, *args):
        if command == part:
            raise down.spaces.fanout.HerdrError("it closed")
        return {"terminals": [{"address": "t3"}]}

    def add_terminals(rows):
        if part == "sessions":
            raise down.watch.HerdrError("it closed")
        return rows

    monkeypatch.setattr(down.watch, "program_path", lambda name: "hc")
    monkeypatch.setattr(down.watch, "rows", lambda *a: [])
    monkeypatch.setattr(down.watch, "add_terminals", add_terminals)
    monkeypatch.setattr(down.spaces, "processes", dict)
    monkeypatch.setattr(down.spaces.fanout, "herdr_json", herdr)
    (hold,) = down.terminals({"dir": str(tmp_path), "ignore": [], "stale": 2700})
    assert "can't be read" in hold


def test_other_programs_in_terminals_hold(monkeypatch, tmp_path):
    state = {"dir": str(tmp_path), "ignore": ["t6"], "stale": 2700}
    monkeypatch.setattr(down, "measure", lambda address, table: None)
    listed = [{"address": "t1", "where": "a / claude"}, {"address": "t2"}, {"address": "t3", "cwd": "/src"}, {"address": "pc2/t4"},
              {"address": "t5", "state": "finished"}, {"address": "t6"}]
    monkeypatch.setattr(down.watch, "program_path", lambda name: "hc")
    monkeypatch.setattr(down.watch, "rows", lambda *a: [])
    monkeypatch.setattr(down.watch, "add_terminals", lambda rows: [{"terminal": "t1"}])
    monkeypatch.setattr(down.spaces, "processes", dict)
    monkeypatch.setattr(down.spaces, "hc", lambda *a: {"terminals": listed})
    monkeypatch.setattr(down.spaces, "look", lambda address, table: {"why": None if address == "t2" else "cargo runs in it"})
    assert down.terminals(state) == ["terminal t3 (/src): cargo runs in it"]


def test_when_a_conversation_or_its_subagent_was_last_written(tmp_path):
    assert down.quiet_since(OTHER, tmp_path) == 0
    helper = tmp_path / "-src" / OTHER / "subagents" / "agent-1.jsonl"
    helper.parent.mkdir(parents=True)
    helper.write_text("{}", encoding="utf-8")
    os.utime(helper, (5000, 5000))
    assert down.quiet_since(OTHER, tmp_path) == 5000


def test_cancel_during_the_countdown(pc, monkeypatch):
    ready(pc)
    monkeypatch.setattr(down.time, "sleep", lambda s: down.main(["cancel"]))
    assert run("finish", "--apply") == 4 and pc.off == 0


def test_a_state_file_of_another_version_is_replaced(pc, capsys):
    down.save(down.state_file(), {"dir": str(pc.dir), "session": OWN, "boot": 1.0, "expires": time.time() + 999})
    assert run("status") == 2 and run("finish", "--apply") == 2 and pc.off == 0
    assert [e["event"] for e in events(capsys)[1]] == ["over"]
    assert arm(pc) == 0


def test_no_shutdown_leaves_the_pc_on(pc):
    assert arm(pc, "--no-shutdown") == 0
    summary(pc)
    assert run("finish", "--apply") == 0 and pc.off == 0


def test_only_one_watcher(pc, monkeypatch, tmp_path):
    arm(pc)
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", OTHER)
    pc.rows = [row()]
    assert run("arm", str(tmp_path / "second")) == 2 and run("finish", "--apply") == 2 and pc.off == 0
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "")
    assert run("arm", str(tmp_path / "third")) == 2


@pytest.mark.parametrize("bad", [["--idle", "0"], ["--stale", "5"], ["--hours", "100"]])
def test_bad_times(pc, bad):
    with pytest.raises(SystemExit):
        arm(pc, *bad)


def test_windows_is_asked_to_force_only_on_request(monkeypatch):
    seen = []
    monkeypatch.setenv("SystemRoot", "C:/Windows")
    monkeypatch.setattr(down.subprocess, "run", lambda argv: seen.append(argv) or type("Done", (), {"returncode": 0}))
    assert down.power_off() == 0 and seen[0][1:] == ["/s", "/t", "0"]
    assert down.power_off(force=True) == 0 and seen[1][1:] == ["/s", "/f", "/t", "0"]


def test_a_locked_screen_stops_it_before_the_countdown_and_it_stays_armed(pc, capsys):
    ready(pc)
    pc.locked = True
    assert run("finish") == 6
    capsys.readouterr()
    assert run("finish", "--apply") == 6 and pc.forced == []
    out = capsys.readouterr().out
    assert "the screen is locked" in out and "Still armed" in out and "shutting down in" not in out
    pc.locked = False
    assert run("finish", "--apply") == 0 and pc.forced == [False]


def test_a_screen_that_locks_during_the_countdown_keeps_the_arming(pc, monkeypatch):
    ready(pc)
    monkeypatch.setattr(down.time, "sleep", lambda s: setattr(pc, "locked", True))
    assert run("finish", "--apply") == 6 and pc.forced == []
    pc.locked = False
    monkeypatch.setattr(down.time, "sleep", lambda s: None)
    assert run("finish", "--apply") == 0 and pc.forced == [False]


@pytest.mark.parametrize("locked", [True, False, None])  # Windows' answer decides, not what the script reads itself
def test_with_the_option_only_the_refusal_for_a_locked_screen_is_answered_with_force(pc, locked):
    ready(pc, "--force-if-locked")
    pc.locked, pc.answers = locked, [down.LOCKED]
    assert run("finish", "--apply") == 0 and pc.forced == [False, True] and pc.off == 1


@pytest.mark.parametrize("options, answers, forced", [
    ([], [1271], [False]),  # the lock can't be read, and Windows refuses: no force without the option
    (["--force-if-locked"], [5], [False]),  # access denied
    (["--force-if-locked"], [1191], [False]),  # other users are signed in
    (["--force-if-locked"], [1271, 5], [False, True]),  # forced once, not again
])
def test_no_force_without_the_option_or_after_another_refusal(pc, capsys, options, answers, forced):
    ready(pc, *options)
    pc.locked, pc.answers = None, answers
    assert run("finish", "--apply") == 4 and pc.forced == forced and pc.off == 0
    assert "Windows refused" in capsys.readouterr().out
    assert run("finish", "--apply") == 2 and pc.forced == forced  # the arming is used


def test_a_user_who_comes_back_at_the_refusal_is_not_shut_down(pc, monkeypatch):
    ready(pc, "--force-if-locked")

    def refused(force=False):
        pc.forced.append(force)
        pc.away = 0.0
        return down.LOCKED

    monkeypatch.setattr(down, "power_off", refused)
    assert run("finish", "--apply") == 5 and pc.forced == [False]


def test_a_locked_screen_does_not_hide_what_holds_the_shutdown(pc):
    ready(pc, "--force-if-locked")
    pc.locked, pc.answers = True, [down.LOCKED]
    pc.rows.append(row(status="busy", minutes=0))
    assert run("finish", "--apply") == 4 and pc.forced == []


def test_an_arming_of_an_older_version_never_forces(pc):
    ready(pc, "--force-if-locked")
    state = down.read_state()
    del state["force_if_locked"]
    down.save(down.state_file(), state)
    pc.locked = True
    assert run("finish", "--apply") == 6 and pc.forced == []


def test_the_user_is_told_about_the_lock_when_arming_and_in_the_dry_run(pc, capsys):
    ready(pc)
    assert "leave the screen unlocked" in capsys.readouterr().out
    assert run("finish") == 0 and "leave the screen unlocked" in capsys.readouterr().out
    assert run("cancel") == 0 and arm(pc, "--force-if-locked") == 0
    assert "unsaved work in them is lost" in capsys.readouterr().out
    assert run("finish") == 0 and "unsaved work in them is lost" in capsys.readouterr().out
    assert run("cancel") == 0 and arm(pc, "--no-shutdown") == 0
    assert "screen" not in capsys.readouterr().out


@pytest.mark.skipif(os.name != "nt", reason="reads the state of a Windows session")
def test_the_lock_of_a_real_session_is_read():
    assert down.screen_locked() in (True, False, None)


def test_scripted_sessions_and_unreadable_files_are_seen(tmp_path):
    (tmp_path / "1.json").write_text(json.dumps({"pid": os.getpid(), "cwd": "/src", "name": "job", "entrypoint": "sdk-py"}), encoding="utf-8")
    (tmp_path / "2.json").write_text("{", encoding="utf-8")
    found = down.hidden_sessions(set(), tmp_path)
    assert len(found) == 2 and "job" in found[0]
    assert len(down.hidden_sessions({os.getpid()}, tmp_path)) == 1


@pytest.fixture
def program(tmp_path, monkeypatch):
    """One Herdr terminal with a program in it, and a clock that the test moves. "busy" of session-wrapup is the real one."""
    now = {"time": 1_000_000.0, "text": "listening", "cpu": 5.0, "bytes": 1000, "written": 0, "io": None, "names": {10: "pwsh", 11: "node"}, "agent": None,
           "attached": True, "column": 0, "parents": {}, "command": "node server.js"}
    monkeypatch.setattr(down.time, "time", lambda: now["time"])
    monkeypatch.setattr(down.watch, "program_path", lambda name: "hc")
    monkeypatch.setattr(down.watch, "rows", lambda *a: [])
    monkeypatch.setattr(down.watch, "add_terminals", lambda rows: rows)
    monkeypatch.setattr(down.spaces, "processes", lambda: {pid: (now["parents"].get(pid, 10 if pid > 10 else 1), name) for pid, name in now["names"].items()})
    monkeypatch.setattr(down.spaces, "attached", lambda shell: set(now["names"]) if now["attached"] else None)
    monkeypatch.setattr(down, "cursor_column", lambda root: now["column"])
    monkeypatch.setattr(down, "command_line", lambda pid: now["command"], raising=False)
    monkeypatch.setattr(down, "usage", lambda pid: now["cpu"] and (now["cpu"] / len(now["names"]), now["bytes"] / len(now["names"]),
                                                                *(now["io"][pid] if now["io"] else (0, now["written"] / len(now["names"])))))

    def hc(action, *args):
        if action == "ls":
            return {"terminals": [{"address": "t4", "where": "gallery / server"}, {"address": "pc2/t1"}]}
        return {"text": now["text"]} if action == "read" else {"pid": 10, "status": now["agent"], "cwd": "D:/gallery"}

    monkeypatch.setattr(down.spaces, "hc", hc)
    now["state"] = {"dir": str(tmp_path), "ignore": [], "stale": 2700}
    return now


def after(program, minutes, **change):
    program.update(change, time=program["time"] + minutes * 60)
    return down.terminals(program["state"])


def test_a_program_without_progress_stops_holding_after_the_stale_time(program):
    assert "node runs in it" in after(program, 0)[0]
    assert after(program, 30) and not down.stuck(program["state"])
    assert after(program, 20, cpu=5.5) == []  # 0.5 s of processor time in 20 minutes is an idle server
    (line,) = down.stuck(program["state"])
    assert "gallery / server" in line and "node in D:/gallery" in line and "50 min" in line


@pytest.mark.parametrize("change", [{"text": "epoch 2"}, {"cpu": 60.0}, {"bytes": 10**8}, {"names": {10: "pwsh", 12: "python"}}])
def test_progress_starts_the_time_again(program, change):
    after(program, 0)
    assert after(program, 40, **change)
    assert after(program, 40) and not down.stuck(program["state"])
    assert after(program, 10) == []
    assert after(program, 1, text="it works again")  # also when it was stuck before
    assert not down.stuck(program["state"])


def test_work_in_a_long_gap_between_samples_counts(program):
    after(program, 0)
    assert after(program, 180, cpu=105.0) and after(program, 180, bytes=10_001_000)
    assert after(program, 46) == []
    assert after(program, 15, cpu=113.0)  # it was stuck, and worked for 8 seconds before the last check


def test_a_server_with_a_steady_idle_use_stays_stuck_over_a_gap(program):
    after(program, 0)
    for _ in range(138):  # 0.8% of a core, in samples of 20 seconds
        held = after(program, 1 / 3, cpu=program["cpu"] + 0.16)
    assert held == []
    assert after(program, 15, cpu=program["cpu"] + 7.2) == []
    assert after(program, 15, cpu=program["cpu"] + 20)


def test_a_slow_job_that_saves_its_results_holds(program):
    after(program, 0)
    for _ in range(300):  # a line of 60 bytes every 20 seconds, for 100 minutes
        assert after(program, 1 / 3, written=program["written"] + 60, bytes=program["bytes"] + 60)
    for _ in range(140):
        held = after(program, 1 / 3)
    assert held == []


def exchange(program, parents, moved, names=None):
    """What holds after 46 minutes in which each program reads and writes "moved" bytes per sample of 20 seconds."""
    names = {10: "pwsh"} | (names or {pid: "node" if pid == 11 else "esbuild" for pid in moved if pid != 10})
    after(program, 0, names=names, parents=parents, io={pid: (0, 0) for pid in names})
    for n in range(1, 140):
        held = after(program, 1 / 3, io={pid: tuple(n * size for size in moved.get(pid, (0, 0))) for pid in names})
    return held


@pytest.mark.parametrize("parents, moved", [
    ({12: 11}, {11: (660, 260), 12: (260, 660)}),  # as measured on an idle Vite 7 server
    ({12: 11, 13: 11}, {11: (1320, 520), 12: (260, 660), 13: (260, 660)}),  # tsx with Vite 7: two helpers of one program
    ({11: 14, 12: 11, 13: 11}, {14: (0, 0), 11: (1320, 520), 12: (260, 660), 13: (260, 660)}),  # started by "tsx watch"
])
def test_a_server_that_only_exchanges_messages_with_its_helpers_is_stuck(program, parents, moved):
    assert exchange(program, parents, moved) == []


@pytest.mark.parametrize("parents, moved", [
    ({12: 11}, {11: (660, 260), 12: (260, 720)}),  # the helper also saves something
    ({12: 11}, {11: (660, 260), 12: (9000, 660)}),  # it also reads files
    ({12: 11}, {11: (660, 260), 12: (260, 60)}),  # the program reads more than its helper sends
    ({12: 11}, {11: (6000, 2020), 12: (2000, 6000)}),  # 20 bytes a sample go to a file, beside many messages
    ({12: 11, 13: 11}, {11: (1320, 540), 12: (260, 660), 13: (260, 660)}),
    ({12: 11}, {11: (1200, 1200), 12: (1200, 1200)}),  # reads a file, and its helper writes as much to another one
    ({}, {11: (660, 260), 12: (260, 660)}),  # two programs that the shell started, as in a pipeline
    ({}, {11: (1200, 1200), 12: (1200, 1200)}),
    ({}, {10: (660, 260), 11: (260, 660)}),  # PowerShell itself carries what a program writes into a file or pipeline
])
def test_messages_hide_no_work(program, parents, moved):
    assert exchange(program, parents, moved)


def test_a_file_that_another_program_holds_for_a_moment_is_still_replaced(tmp_path, monkeypatch):
    real, tries = down.os.replace, []

    def replace(source, target):
        tries.append(source)
        if len(tries) < 3:
            raise PermissionError(5, "Access is denied")
        real(source, target)
    monkeypatch.setattr(down.os, "replace", replace)
    down.save(tmp_path / "progress.json", {"t1": 1})
    assert json.loads((tmp_path / "progress.json").read_text(encoding="utf-8")) == {"t1": 1} and len(tries) == 3


@pytest.mark.parametrize("change", [
    {"agent": {"app": "codex", "state": "idle"}}, {"cpu": None}, {"attached": False}, {"text": ""},
    *({"names": {10: "pwsh", 11: name}} for name in ("wsl", "ssh", "docker", "codex", "copilot", "vim")),
    {"command": None},
    {"command": r'"C:\node\node.exe"  "C:\node\node_modules\@google\gemini-cli\bundle\gemini.js"'},
    {"command": r'"C:\x\cursor-agent\versions\2026.12.01-abc\node.exe" "C:\x\cursor-agent\versions\2026.12.01-abc\index.js"'},
    {"text": "ok\n" * 3000}, {"text": "wait\nok\n" * 1500}])
def test_what_cannot_be_measured_always_holds(program, change):
    after(program, 0, **change)
    assert after(program, 500) and after(program, 500) and not down.stuck(program["state"])


@pytest.mark.parametrize("names, prompt, draft", [
    ({10: "pwsh"}, None, "PS D:\\gallery> git comm"),
    ({10: "bash"}, "me@pc MINGW64 /d/gallery (main)\n$", "me@pc MINGW64 /d/gallery (main)\n$ git commit -m 'half"),
    ({10: "pwsh", 11: "cmd"}, "D:\\gallery>", "D:\\gallery>del half"),
    ({10: "cmd", 11: "pwsh"}, "PS D:\\gallery>", "PS D:\\gallery> echo a >"),
    ({10: "pwsh", 11: "python"}, ">>>", ">>> half = "),
])
def test_typed_text_always_holds_and_an_empty_prompt_does_not(program, names, prompt, draft):
    after(program, 0, names=names, text=draft, column=30)
    assert after(program, 500) and not down.stuck(program["state"])
    if prompt:
        assert after(program, 0, text=prompt) and after(program, 46) == []


@pytest.mark.parametrize("line, column, holds", [
    ("$ git commit -m 'half", 21, True), ("~/x main \u276f git comm", 19, True), ("PS D:\\gallery> git comm", 23, True),
    ("git comm", 8, True),  # the server printed its first line behind the prompt, so the draft stands alone
    ("Title of the pull request: half", 31, True), ("Title of the pull request:", 27, True), ("In [3]: half", 12, True),
    ("$", 2, False), ("PS D:\\gallery>", 15, False), ("me@pc:~/x$", 11, False),
    ("$ Serving HTTP on 127.0.0.1 port 8000", 0, False), ("[12:01] GET /a 200", 0, False), ("50% done", 0, False),
])
def test_typed_text_beside_a_background_program_holds(program, line, column, holds):
    names = {10: "pwsh" if line.startswith("PS") else "bash", 11: "node"}
    after(program, 0, names=names, text="server started\n" + line, column=column)
    assert bool(after(program, 500)) is holds


@pytest.mark.parametrize("column, holds", [(0, False), (30, True), (None, True)])
@pytest.mark.parametrize("names", [{10: "pwsh", 11: "python"}, {10: "cmd", 11: "bash"}])
def test_a_silent_program_is_told_from_a_draft_by_the_cursor(program, names, column, holds):
    after(program, 0, names=names, text="PS D:\\gallery> python train.py", column=column)
    assert bool(after(program, 46)) is holds


def test_a_script_that_stopped_at_100_percent_is_not_at_a_prompt(program):
    after(program, 0, names={10: "bash"}, text="100%", column=4)
    assert after(program, 500)


def test_programs_are_sampled_while_a_session_holds_and_while_finish_waits(pc, monkeypatch):
    ready(pc)
    seen = []
    monkeypatch.setattr(down, "terminals", lambda state: seen.append(1) or [])
    monkeypatch.setattr(down, "SAMPLE", 0.0)
    monkeypatch.setattr(down.time, "sleep", lambda s: setattr(pc, "away", 9999.0))
    pc.away = 0.0
    assert down.user_away({}, 600, 10) and len(seen) == 1
    pc.rows.append(row(status="busy", minutes=0))
    state = down.armed()
    assert down.holds(state, down.read_plan(state)) and len(seen) == 2


def test_a_terminal_that_the_user_gave_up_does_not_hold(program):
    program["state"]["ignore"] = ["t4"]
    assert after(program, 0) == []


@pytest.mark.skipif(os.name != "nt", reason="reads Windows process counters")
def test_usage_of_a_real_process_grows():
    before = down.usage(os.getpid())
    end = time.process_time() + 0.2
    while time.process_time() < end:
        pass
    now = down.usage(os.getpid())
    assert now[0] - before[0] > 0.1 and now[1] >= before[1] > 0


@pytest.mark.skipif(os.name != "nt", reason="asks Windows")
def test_the_command_line_of_a_real_process_is_read():
    child = subprocess.Popen([sys.executable, "-c", "input()", "@google/gemini-cli/"], stdin=subprocess.PIPE)
    try:
        assert down.command_line(child.pid).endswith("@google/gemini-cli/")
    finally:
        child.communicate(b"\n")
    assert down.command_line(0) is None


@pytest.mark.skipif(os.name != "nt", reason="reads Windows process counters")
def test_usage_does_not_count_checks_of_file_times():
    """A reloader such as that of "uvicorn --reload" looks at its files all the time, also when nobody uses the server."""
    before = down.usage(os.getpid())
    for _ in range(2000):
        os.stat(__file__)
    assert down.usage(os.getpid())[1] - before[1] < 2000


@pytest.mark.skipif(os.name != "nt", reason="reads Windows process counters")
def test_usage_counts_what_a_process_writes_to_a_file(tmp_path):
    before = down.usage(os.getpid())
    (tmp_path / "result.txt").write_bytes(b"x" * 5000)
    assert down.usage(os.getpid())[3] - before[3] >= 5000
