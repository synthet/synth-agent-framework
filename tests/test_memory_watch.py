"""memory-watch: free only when every value is read and enough, and has stayed so; a missing value is never free."""
from __future__ import annotations

import importlib.util
import json
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("memory_watch", ROOT / ".claude/skills/memory-watch/scripts/memory_watch.py")
mw = importlib.util.module_from_spec(SPEC)
sys.modules["memory_watch"] = mw
SPEC.loader.exec_module(mw)

PLENTY = {"ram_total": 64.0, "ram_free": 30.0, "commit_free": 40.0}
SHORT = {**PLENTY, "ram_free": 2.0}


@pytest.fixture
def clock(monkeypatch):
    """Time that moves only when the script sleeps."""
    now = [0.0]
    monkeypatch.setattr(mw.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(mw.time, "sleep", lambda seconds: now.__setitem__(0, now[0] + seconds))
    return now


def readings(monkeypatch, *values):
    """main() reads once for the RAM total, then once per check. The last value repeats."""
    left = list(values)
    monkeypatch.setattr(mw, "read", lambda cpu=False: left.pop(0) if len(left) > 1 else left[0])


@pytest.mark.parametrize("found, commit, cpu, state", [
    (PLENTY, None, None, mw.FREE),
    (SHORT, None, None, mw.NOT_FREE),
    ({**PLENTY, "commit_free": 3.0}, None, None, mw.NOT_FREE),  # RAM alone isn't enough on Windows
    ({**PLENTY, "commit_free": 3.0}, 2.0, None, mw.FREE),
    ({"ram_total": 64.0, "ram_free": 30.0}, None, None, mw.FREE),  # Linux has no commit value
    ({"ram_total": 64.0, "ram_free": 30.0}, 8.0, None, mw.UNKNOWN),  # but asking for it can't be answered
    ({**PLENTY, "cpu": 90.0}, None, 50.0, mw.NOT_FREE),
    ({**PLENTY, "cpu": 20.0}, None, 50.0, mw.FREE),
    (PLENTY, None, 50.0, mw.UNKNOWN),
    ({}, None, None, mw.UNKNOWN),
    (SHORT, None, 50.0, mw.NOT_FREE),
])
def test_judge(found, commit, cpu, state):
    assert mw.judge(found, 8.0, commit, cpu)["state"] == state


@pytest.mark.parametrize("found, code", [(PLENTY, 0), (SHORT, 3), ({}, 5)])
def test_status_exit_code_and_json(monkeypatch, capsys, found, code):
    readings(monkeypatch, found)
    assert mw.main(["status", "--json"]) == code
    result = json.loads(capsys.readouterr().out)
    assert mw.EXIT[result["state"]] == code and result["checks"][0]["limit"] == 8.0 and result["read_at"]


def test_status_shows_values_beside_the_needs(monkeypatch, capsys):
    readings(monkeypatch, SHORT)
    mw.main(["status", "--ram-gb", "12"])
    assert "not free | RAM 2 GB free (need 12) | commit 40 GB free (need 12)" in capsys.readouterr().out


def test_wait_needs_readings_in_a_row(monkeypatch, clock, capsys):
    readings(monkeypatch, PLENTY, PLENTY, PLENTY, SHORT, PLENTY, PLENTY, PLENTY)
    assert mw.main(["wait", "--interval", "10", "--timeout", "600", "--json"]) == 0
    assert clock[0] == 50  # two free, one short, then three free
    assert json.loads(capsys.readouterr().out)["readings_in_a_row"] == 3


def test_an_unreadable_value_breaks_the_row(monkeypatch, clock):
    readings(monkeypatch, PLENTY, PLENTY, PLENTY, {}, PLENTY, PLENTY, PLENTY)
    assert mw.main(["wait", "--interval", "10", "--timeout", "600"]) == 0
    assert clock[0] == 50


def test_wait_times_out_with_the_last_reading(monkeypatch, clock, capsys):
    readings(monkeypatch, SHORT)
    assert mw.main(["wait", "--interval", "10", "--timeout", "60"]) == 3
    assert clock[0] <= 60
    assert "RAM 2 GB free (need 8)" in capsys.readouterr().out


def test_a_deadline_inside_the_row_is_not_free(monkeypatch, clock, capsys):
    readings(monkeypatch, PLENTY)
    assert mw.main(["wait", "--samples", "5", "--interval", "10", "--timeout", "25", "--json"]) == 3
    result = json.loads(capsys.readouterr().out)
    assert result["state"] == mw.NOT_FREE and result["timed_out"] and result["readings_in_a_row"] == 3


def test_a_reading_that_ends_after_the_deadline_does_not_count(clock):
    def slow():
        clock[0] += 5
        return {"state": mw.FREE, "checks": []}

    assert mw.wait(slow, samples=1, interval=1, timeout=3)["state"] == mw.NOT_FREE


def test_wait_ends_at_once_when_nothing_can_be_read(monkeypatch, clock):
    readings(monkeypatch, {})
    assert mw.main(["wait", "--timeout", "600"]) == 5
    assert clock[0] == 0


def test_more_ram_than_the_pc_has_is_refused(monkeypatch, capsys):
    readings(monkeypatch, PLENTY)
    assert mw.main(["wait", "--ram-gb", "100"]) == 2
    assert "64.0 GB RAM" in capsys.readouterr().err


@pytest.mark.parametrize("bad", [["--ram-gb", "0"], ["--ram-gb", "nan"], ["--ram-gb", "inf"], ["--max-cpu", "120"]])
def test_bad_numbers_are_refused(bad):
    with pytest.raises(SystemExit) as stop:
        mw.main(["status", *bad])
    assert stop.value.code == 2


def test_linux_memory():
    text = "MemTotal:       16777216 kB\nMemFree:  1048576 kB\nMemAvailable:    8388608 kB\nCommitLimit: 1 kB\n"
    assert mw.linux_memory(text) == {"ram_total": 16.0, "ram_free": 8.0}
    assert mw.linux_memory("MemTotal: 16777216 kB\nMemFree: 1048576 kB\n") == {}


def test_cpu_load():
    before = mw.linux_cpu("cpu  100 0 100 800 0 0 0 0 50 0\ncpu0 1 1\n")
    after = mw.linux_cpu("cpu  150 0 150 850 50 0 0 0 70 0\n")
    assert before == (800, 1000) and mw.load(before, after) == 50.0
    assert mw.load(before, before) is None and mw.load(None, after) is None
    assert mw.linux_cpu("intr 1") is None


def test_a_failed_read_is_empty(monkeypatch):
    def broken(*_):
        raise OSError("no /proc")

    monkeypatch.setattr(mw, "windows_memory", broken)
    monkeypatch.setattr(mw, "slurp", broken)
    assert mw.read() == {}


@pytest.mark.skipif(os.name != "nt", reason="Windows only")
def test_a_refused_windows_call_is_not_free(monkeypatch):
    class Refuses:
        def GlobalMemoryStatusEx(self, _):
            return 0

    monkeypatch.setattr(mw.ctypes, "WinDLL", lambda _: Refuses())
    assert mw.read() == {} and mw.main(["status"]) == 5


@pytest.mark.skipif(os.name != "nt" and not Path("/proc/meminfo").exists(), reason="Windows and Linux only")
def test_this_pc_can_be_read(monkeypatch):
    monkeypatch.setattr(mw.time, "sleep", lambda _: None)
    found = mw.read()
    assert 0 < found["ram_free"] <= found["ram_total"]
    assert ("commit_free" in found) == (os.name == "nt")
