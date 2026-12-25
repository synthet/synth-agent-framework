"""share-housekeeping: reports against the share's own settings, moves with an undo list, and never deletes."""
from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / ".claude/skills/cross-pc-share-housekeeping/scripts/share_housekeeping.py"
SPEC = importlib.util.spec_from_file_location("share_housekeeping", SCRIPT)
tool = importlib.util.module_from_spec(SPEC)
sys.modules["share_housekeeping"] = tool
SPEC.loader.exec_module(tool)

DAY = 86400
SETTINGS = {
    "version": 1, "keeper": "alpha", "root": ["AGENTS.md", "private"],
    "folders": {"private/docs": {"files": "any"}, "private/research": {"files": "dated", "allow": ["README.md"]},
                "private/logs": {"files": "none"}, "private/auth": {}, "private/scans": {}, "private/reports": {}, "private/archive": {}},
    "hidden": ["private/auth"], "fixed": ["private/logs"], "max_file_mb": 0.001, "large_ok": ["private/docs/*"],
    "review_after_days": {"private/scans/*": 60}, "archive": {"auto": True, "older_than_days": 14},
}


@pytest.fixture
def share(tmp_path, monkeypatch):
    root = tmp_path / "share"
    for name in ("alpha-to-beta", "beta-to-alpha", "private/logs/a", ".synth"):
        (root / name).mkdir(parents=True)
    monkeypatch.setenv("CROSS_PC_HOST", "alpha")
    monkeypatch.setenv("CROSS_PC_SHARE", str(root))
    put(root, "AGENTS.md", "| Host id | Machine | Path |\n|---|---|---|\n| `alpha` | ALPHA | x |\n| `beta` | BETA | y |\n")
    put(root, "private/logs/a/log.md")
    settings(root)
    return root


def put(root, name, text="text\n", days=30):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    when = time.time() - days * DAY
    os.utime(path, (when, when))
    return path


def settings(root, **change):
    put(root, tool.SETTINGS, json.dumps({**SETTINGS, **change}))


def run(*args, root=None):
    return tool.main([*(["--root", str(root)] if root else []), *map(str, args)])


def files(root):
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()}


def plan(tmp_path, *rows):
    path = tmp_path / "plan.json"
    path.write_text(json.dumps(rows), encoding="utf-8")
    return path


def found(root, capsys):
    capsys.readouterr()
    run("check", "--json", root=root)
    return {(f["kind"], f["path"]) for f in json.loads(capsys.readouterr().out)["findings"]}


def test_a_clean_share_has_no_findings(share, capsys):
    before = files(share)
    assert run("check", root=share) == 0, capsys.readouterr().out
    assert files(share) == before


def test_check_reports_each_kind_and_changes_nothing(share, capsys):
    put(share, "loose.txt")
    put(share, "private/new-folder/a.md")
    put(share, "private/research/My Notes.md")
    put(share, "private/research/a-topic-2026-12-01.md")
    put(share, "private/logs/loose.md")
    put(share, "private/scans/old/a.md", days=90)
    put(share, "private/scans/new/a.md", days=10)
    put(share, "private/scans/new/фото.bin", "x" * 5000)
    put(share, "private/docs/big.bin", "x" * 5000)
    put(share, "private/docs/a.sync-conflict-20261201-101010-ABC.md")
    put(share, "private/auth/My Key.sync-conflict-20261201-101010-ABC.txt", "x" * 5000)
    put(share, "alpha-to-beta/run.ps1")
    put(share, "beta-to-alpha/run.ps1")
    (share / "private/docs/hollow").mkdir()
    before = files(share)
    assert found(share, capsys) == {
        ("misplaced", "loose.txt"), ("misplaced", "private/new-folder"), ("name", "private/research/My Notes.md"),
        ("misplaced", "private/logs/loose.md"), ("review", "private/scans/old"), ("large", "private/scans/new/фото.bin"),
        ("conflict", "private/docs/a.sync-conflict-20261201-101010-ABC.md"), ("stray", "alpha-to-beta/run.ps1"),
        ("empty", "private/docs/hollow")}
    assert files(share) == before


def test_a_missing_fixed_path_is_reported(share, capsys):
    settings(share, fixed=["private/logs", "private/gone"])
    assert ("missing", "private/gone") in found(share, capsys)


def test_only_the_keeper_reports_on_the_shared_part(share, capsys, monkeypatch):
    put(share, "loose.txt")
    put(share, "beta-to-alpha/run.ps1")
    monkeypatch.setenv("CROSS_PC_HOST", "beta")
    assert found(share, capsys) == {("stray", "beta-to-alpha/run.ps1")}


@pytest.mark.parametrize("text", [None, "{", "[]", '{"version": 2}', '{"version": 1, "folders": []}',
                                  '{"version": 1, "archive": {"older_than_days": 0}}', '{"version": 1, "report_dir": "../x"}',
                                  '{"version": 1, "fixed": [1]}', '{"version": 1, "hidden": [null]}', '{"version": 1, "large_ok": [2]}',
                                  '{"version": 1, "hidden": ["private/auth/"]}', '{"version": 1, "archive": {"auto": "yes"}}',
                                  '{"version": 1, "folders": {"private/docs": {"files": "date"}}}', '{"version": 1, "keeper": "alhpa"}',
                                  '{"version": 1, "folders": {"private/docs": null}}', '{"version": 1, "review_after_days": {"a": "9"}}'])
def test_missing_or_broken_settings_stop_the_run(share, capsys, text):
    put(share, "alpha-to-beta/old-2026-01-01.md")
    path = share / tool.SETTINGS
    path.unlink() if text is None else path.write_text(text, encoding="utf-8")
    before = files(share)
    assert run("weekly", "--apply", root=share) == 2
    assert "error:" in capsys.readouterr().err and files(share) == before


def test_tidy_is_a_dry_run_then_moves_and_undo_restores(share, tmp_path):
    put(share, "private/Заметки.md", "привет")
    put(share, "private/docs/set/one.md")
    put(share, "private/docs/set/deep/two.md")
    rows = plan(tmp_path, ["private/Заметки.md", "private/research/notes-2026-12-01.md"], ["private/docs/set", None])
    before, out = files(share), tmp_path / "out"
    assert run("tidy", rows, "--out", out, root=share) == 0
    assert files(share) == before and not out.exists()
    assert run("tidy", rows, "--out", out, "--apply", root=share) == 0
    assert (share / "private/research/notes-2026-12-01.md").read_text(encoding="utf-8") == "привет"
    assert (out / "private/docs/set/deep/two.md").is_file() and not (share / "private/docs/set").exists()
    record = next((share / tool.LISTS).glob("tidy-*-alpha.json"))
    data = json.loads(record.read_text(encoding="utf-8"))
    assert len(data["files"]) == 3 and all(r["moved"] and len(r["sha256"]) == 64 for r in data["files"])
    assert list(out.glob("tidy-*.json"))
    assert run("undo", record, root=share) == 0 and not (share / "private/docs/set").exists()
    assert run("undo", record, "--apply", root=share) == 0
    assert {k: v for k, v in files(share).items() if not k.startswith(tool.LISTS)} == before


def test_tidy_refuses_what_it_must_not_touch(share, tmp_path, capsys):
    put(share, "private/docs/a.md", "a")
    put(share, "private/docs/taken.md", "other")
    put(share, "private/docs/same.md", "a")
    put(share, "private/docs/fresh.md", days=0)
    put(share, "private/auth/key.txt")
    put(share, "beta-to-alpha/note-2026-01-01.md")
    before = files(share)
    rows = plan(tmp_path, ["private/docs/a.md", "private/docs/taken.md"], ["private/docs/a.md", "private/docs/same.md"],
                ["private/docs/fresh.md", "private/docs/b.md"], ["private/auth/key.txt", "private/docs/key.txt"],
                ["private/docs/a.md", "private/auth/a.md"], ["private/logs", "private/docs/logs"], ["private", "private2"],
                ["beta-to-alpha/note-2026-01-01.md", "private/docs/n.md"], ["private/docs/none.md", "private/docs/n.md"])
    assert run("tidy", rows, "--apply", root=share) == 1
    out = capsys.readouterr().out
    assert "0 files" in out and "9 refused" in out and "another file is already" in out and "the same file is already" in out
    assert files(share) == before


@pytest.mark.parametrize("row", [["../a", "private/a"], ["private/docs", "C:/x"], ["AGENTS.md", "/x"], [".synth/a", "private/a"], ["AGENTS.md"]])
def test_tidy_stops_at_paths_outside_the_share(share, tmp_path, row):
    assert run("tidy", plan(tmp_path, row), "--apply", root=share) == 2


@pytest.mark.parametrize("old", ["private//auth/key.txt", "private/./auth/key.txt", "Private/AUTH/key.txt", "private//logs", "./private/logs",
                                 "./beta-to-alpha/x.md", "Beta-To-Alpha/x.md", ".Synth/state.db", "private/auth./key.txt", "private/auth /key.txt"])
def test_other_spellings_of_a_path_meet_the_same_rules(share, tmp_path, old):
    for name in ("private/auth/key.txt", "beta-to-alpha/x.md", ".synth/state.db"):
        put(share, name)
    before = files(share)
    assert run("tidy", plan(tmp_path, [old, "private/docs/new"]), "--apply", root=share) in (1, 2)
    put(share, "private/docs/a.md")
    assert run("tidy", plan(tmp_path, ["private/docs/a.md", old + "2"]), "--apply", root=share) in (1, 2) or "logs" in old
    (share / "private/docs/a.md").unlink(missing_ok=True)
    assert {k: v for k, v in files(share).items() if k in before} == before


def link(where, to):
    if os.name == "nt":
        subprocess.run(["cmd", "/c", "mklink", "/J", str(where), str(to)], check=True, capture_output=True)
    else:
        where.symlink_to(to, target_is_directory=True)


def test_nothing_behind_a_link_is_read_or_moved(share, tmp_path, capsys):
    outside = put(tmp_path, "elsewhere/mine.txt").parent
    put(share, "private/docs/set/one.md")
    link(share / "private/docs/set/linked", outside)
    assert run("tidy", plan(tmp_path, ["private/docs/set", None]), "--out", tmp_path / "out", "--apply", root=share) == 1
    assert (tmp_path / "out/private/docs/set/one.md").is_file() and (outside / "mine.txt").is_file()
    assert (share / "private/docs/set/linked/mine.txt").is_file()  # the link itself stays too
    assert run("tidy", plan(tmp_path, ["private/docs/set/linked/mine.txt", "private/docs/m.txt"]), "--apply", root=share) == 2
    assert run("tidy", plan(tmp_path, ["AGENTS.md", "private/docs/set/linked/a.md"]), "--apply", root=share) == 2
    assert run("snapshot", "--file", tmp_path / "s.json", root=share) == 0
    assert "mine.txt" not in (tmp_path / "s.json").read_text(encoding="utf-8")


@pytest.fixture
def other_drive(monkeypatch):
    monkeypatch.setattr(tool, "same_drive", lambda *args: False)


def test_a_move_to_another_drive_removes_the_original_after_the_check(share, tmp_path, other_drive):
    put(share, "private/docs/a.md", "a")
    assert run("tidy", plan(tmp_path, ["private/docs/a.md", None]), "--out", tmp_path / "out", "--apply", root=share) == 0
    assert (tmp_path / "out/private/docs/a.md").read_text(encoding="utf-8") == "a" and not (share / "private/docs/a.md").exists()
    assert not list((tmp_path / "out").rglob("*.part"))


@pytest.mark.parametrize("when", ["copy", "rename"])
def test_an_original_that_changes_during_the_move_stays(share, tmp_path, other_drive, monkeypatch, when):
    source = put(share, "private/docs/a.md", "a")
    copy, rename = tool.shutil.copy2, tool.os.rename

    def changed(real):
        def step(*args):
            real(*args)
            source.write_text("newer", encoding="utf-8")
        return step

    monkeypatch.setattr(tool.shutil if when == "copy" else tool.os, "copy2" if when == "copy" else "rename", changed(copy if when == "copy" else rename))
    assert run("tidy", plan(tmp_path, ["private/docs/a.md", None]), "--out", tmp_path / "out", "--apply", root=share) == 1
    assert source.read_text(encoding="utf-8") == "newer"


def test_a_failed_copy_can_be_tried_again(share, tmp_path, other_drive, monkeypatch):
    source, rows, out = put(share, "private/docs/a.md", "a"), plan(tmp_path, ["private/docs/a.md", None]), tmp_path / "out"

    def full(_, target):
        target.write_text("half", encoding="utf-8")
        raise OSError("disk full")

    with monkeypatch.context() as patch:
        patch.setattr(tool.shutil, "copy2", full)
        assert run("tidy", rows, "--out", out, "--apply", root=share) == 1
    assert source.read_text(encoding="utf-8") == "a" and not list(out.rglob("*.part"))
    foreign = put(out, "private/docs/a.md.part", "not ours")
    assert run("tidy", rows, "--out", out, "--apply", root=share) == 1 and foreign.read_text(encoding="utf-8") == "not ours"
    foreign.unlink()
    assert run("tidy", rows, "--out", out, "--apply", root=share) == 0 and not source.exists()


def test_a_changed_original_is_not_renamed(share, tmp_path, monkeypatch):
    source, real = put(share, "private/docs/a.md", "a"), tool.save
    monkeypatch.setattr(tool, "save", lambda *args: (real(*args), source.write_text("newer", encoding="utf-8")) if source.exists() else real(*args))
    assert run("tidy", plan(tmp_path, ["private/docs/a.md", "private/docs/b.md"]), "--apply", root=share) == 1
    assert source.read_text(encoding="utf-8") == "newer" and not (share / "private/docs/b.md").exists()


def test_tidy_refuses_partial_downloads_and_a_file_in_the_way(share, tmp_path):
    put(share, "private/docs/a.bin.!sync")
    put(share, "private/docs/a.md")
    rows = plan(tmp_path, ["private/docs/a.bin.!sync", "private/docs/b.bin"], ["private/docs/a.md", "AGENTS.md/a.md"])
    before = files(share)
    assert run("tidy", rows, "--apply", root=share) == 1 and files(share) == before


def test_tidy_limits_the_batch_and_the_outside_folder(share, tmp_path):
    put(share, "private/docs/set/one.md")
    put(share, "private/docs/set/two.md")
    rows = plan(tmp_path, ["private/docs/set", None])
    assert run("tidy", rows, "--apply", root=share) == 2  # no --out
    assert run("tidy", rows, "--out", share / "private/x", "--apply", root=share) == 2
    assert run("tidy", rows, "--out", tmp_path, "--apply", root=share) == 2  # holds the share
    assert run("tidy", rows, "--out", tmp_path / "out", "--max-files", "1", "--apply", root=share) == 2
    assert (share / "private/docs/set/one.md").is_file()


def test_undo_keeps_a_file_that_changed_since(share, tmp_path):
    put(share, "private/docs/a.md", "a")
    assert run("tidy", plan(tmp_path, ["private/docs/a.md", "private/docs/b.md"]), "--apply", root=share) == 0
    record = next((share / tool.LISTS).glob("tidy-*.json"))
    put(share, "private/docs/b.md", "new text")
    assert run("undo", record, "--apply", root=share) == 1
    assert (share / "private/docs/b.md").read_text(encoding="utf-8") == "new text" and not (share / "private/docs/a.md").exists()


def test_weekly_archives_own_old_threads_and_replaces_its_report(share, capsys):
    put(share, "alpha-to-beta/old-2026-01-01.md", "# x\n- **Reply needed:** no\n")
    put(share, "alpha-to-beta/open-2026-01-01.md", "# x\n")
    put(share, "alpha-to-beta/new-2026-01-01.md", "# x\n- **Reply needed:** no\n", days=2)
    put(share, "beta-to-alpha/theirs-2026-01-01.md", "# x\n- **Reply needed:** no\n")
    before = files(share)
    assert run("weekly", root=share) == 0 and files(share) == before
    assert "1 threads would be archived" in capsys.readouterr().out
    assert run("weekly", "--apply", root=share) == 0
    report = share / "private/reports/share-housekeeping/alpha.md"
    assert "1 threads archived" in report.read_text(encoding="utf-8")
    assert (share / "private/archive/cross-pc/alpha-to-beta/old/old-2026-01-01.md").is_file()
    assert {p.name for p in (share / "alpha-to-beta").iterdir()} == {"open-2026-01-01.md", "new-2026-01-01.md"}
    assert (share / "beta-to-alpha/theirs-2026-01-01.md").is_file()
    assert run("weekly", "--apply", root=share) == 0
    assert "0 threads archived" in report.read_text(encoding="utf-8") and len(list(report.parent.iterdir())) == 1
    assert sorted(before.values()) == sorted(v for k, v in files(share).items() if "manifests" not in k and "share-housekeeping" not in k)


def test_weekly_archives_nothing_without_permission(share):
    settings(share, archive={"older_than_days": 14})
    put(share, "alpha-to-beta/old-2026-01-01.md", "# x\n- **Reply needed:** no\n")
    assert run("weekly", "--apply", root=share) == 0
    assert (share / "alpha-to-beta/old-2026-01-01.md").is_file()
    assert "off in the settings" in (share / "private/reports/share-housekeeping/alpha.md").read_text(encoding="utf-8")


def test_weekly_reports_an_archive_run_that_stopped(share, monkeypatch, capsys):
    text = "archive beta a-2026-01-01 (done): 1 entries -> x/\nrefused b-2026-01-01: destination exists\nstopped at a: no access\n"
    monkeypatch.setattr(tool.subprocess, "run", lambda *a, **k: type("R", (), {"returncode": 1, "stdout": text, "stderr": ""})())
    assert run("weekly", "--apply", root=share) == 1
    assert "archiving failed: stopped at a" in (share / "private/reports/share-housekeeping/alpha.md").read_text(encoding="utf-8")


def test_compare_finds_differences_and_hides_names(share, tmp_path, capsys):
    put(share, "private/auth/my-bank.txt", "a")
    put(share, "private/docs/a.md", "a")
    put(share, ".synth/state.db", "local")
    one, two = tmp_path / "one.json", tmp_path / "two.json"
    assert run("snapshot", "--file", one, root=share) == 0
    assert "my-bank" not in one.read_text(encoding="utf-8") and "state.db" not in one.read_text(encoding="utf-8")
    assert run("snapshot", "--file", two, root=share) == 0 and run("compare", one, two) == 0
    put(share, "private/docs/a.md", "b")
    put(share, "private/docs/new.md")
    run("snapshot", "--file", two, root=share)
    capsys.readouterr()
    assert run("compare", one, two) == 1
    assert "2 differences" in capsys.readouterr().out


@pytest.mark.skipif(os.name != "nt", reason="Windows task")
def test_schedule_installs_a_stable_copy(share, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    calls = []
    monkeypatch.setattr(tool.subprocess, "run", lambda command, **kw: calls.append(command) or type("R", (), {"returncode": 0})())
    assert run("schedule", "install", root=share) == 0 and calls == [] and not (tmp_path / "local").exists()
    assert run("schedule", "install", "--day", "Monday", "--at", "09:30", "--apply", root=share) == 0
    home = tmp_path / "local" / tool.TASK
    assert (home / "share_housekeeping.py").read_bytes() == SCRIPT.read_bytes() and (home / "cross_pc_sync.py").is_file()
    script = calls[0][-1]
    assert str(home) in script and "weekly --apply" in script and "-DaysOfWeek Monday" in script and "-StartWhenAvailable" in script
    assert "ExecutionPolicy" not in script
    assert run("schedule", "install", "--at", "9;x", root=share) == 2
    put(share, "private/docs/other.json", json.dumps(SETTINGS))
    assert run("--settings", "private/docs/other.json", "schedule", "install", "--apply", root=share) == 0
    assert '--settings "private/docs/other.json" weekly --apply' in calls[-1][-1]


@pytest.mark.skipif(os.name != "nt", reason="Windows task")
def test_schedule_show_and_remove(share, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    calls = []
    monkeypatch.setattr(tool.subprocess, "run", lambda command, **kw: calls.append(command) or type("R", (), {"returncode": 0})())
    assert run("schedule", "show", root=share) == 0 and "missing" in capsys.readouterr().out
    run("schedule", "install", "--apply", root=share)
    capsys.readouterr()
    assert run("schedule", "show", root=share) == 0 and capsys.readouterr().out.count(": current") == 2
    copy = tmp_path / "local" / tool.TASK / "share_housekeeping.py"
    copy.write_text("old", encoding="utf-8")
    assert run("schedule", "show", root=share) == 0 and "install again" in capsys.readouterr().out
    assert "Get-ScheduledTask" in calls[-1][-1]
    count = len(calls)
    assert run("schedule", "remove", root=share) == 0 and len(calls) == count
    assert run("schedule", "remove", "--apply", root=share) == 0
    assert "Unregister-ScheduledTask" in calls[-1][-1] and copy.is_file()
