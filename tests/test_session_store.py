"""session-store: copies into an existing private store only, never overwrites, and holds back files with possible keys."""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / ".claude/skills/session-store/scripts/store.py"
SPEC = importlib.util.spec_from_file_location("session_store", SCRIPT)
store = importlib.util.module_from_spec(SPEC)
sys.modules["session_store"] = store
SPEC.loader.exec_module(store)

ID = "339c11f0-2ac6-4593-9a52-56262ee1eb87"
NAME = "2026-12-22-101500-fix-the-crop.md"
KEY = "ghp" + "_" + "a1B2" * 9


@pytest.fixture
def share(tmp_path, monkeypatch):
    root = tmp_path / "share"
    (root / store.STORE).mkdir(parents=True)
    monkeypatch.setattr(store, "CONFIG", tmp_path / "no-config.json")
    monkeypatch.setattr(store, "not_exported", lambda *args: [])
    monkeypatch.setenv("CROSS_PC_SHARE", str(root))
    monkeypatch.setenv("CROSS_PC_HOST", "Desk")
    monkeypatch.setenv("SESSION_ORCHESTRATOR_DIR", str(tmp_path / "record"))
    return root


@pytest.fixture
def projects(tmp_path):
    root = tmp_path / "Projects"
    (root / "gallery").mkdir(parents=True)
    (root / "vault").mkdir()
    return root


def chat(folder: Path, workspace: Path, name=NAME, text="hello"):
    path = folder / name
    path.write_text(f"# Chat export\n\n- Workspace: `{workspace}`\n\n## User\n\n{text}\n", encoding="utf-8")
    return path


def files(share):
    return sorted(p.relative_to(share / store.STORE).as_posix() for p in (share / store.STORE).rglob("*") if p.is_file())


def collect(projects, *more):
    return store.main(["exports", "--since", "2026-12-20", "--projects-root", str(projects), *more])


def test_exports_go_to_the_project_they_ran_in(share, projects, capsys):
    source = chat(projects / "vault", projects / "gallery" / "src")
    assert collect(projects) == 0 and files(share) == []  # dry run
    assert "dry run" in capsys.readouterr().out
    assert collect(projects, "--apply") == 0
    copied, receipt = files(share)
    assert copied == f"gallery/{NAME}" and receipt.endswith("-desk.json") and source.is_file()
    assert collect(projects, "--apply") == 0 and len(files(share)) == 2
    assert "already in the store" in capsys.readouterr().out


def test_a_different_export_with_the_same_name_gets_a_number(share, projects):
    chat(projects / "gallery", projects / "gallery")
    chat(projects / "vault", projects / "gallery", text="other")
    assert collect(projects, "--apply") == 0
    assert files(share)[:2] == [f"gallery/{NAME[:-3]}-2.md", f"gallery/{NAME}"]


def test_a_possible_key_is_held_back_and_not_printed(share, projects, capsys):
    chat(projects / "gallery", projects / "gallery", text=f"use {KEY}")
    assert collect(projects, "--apply") == 1 and files(share) == []
    out = capsys.readouterr().out
    assert "github" in out and KEY not in out
    assert collect(projects, "--apply", "--allow", str(projects / "gallery" / NAME)) == 0 and files(share)[0] == f"gallery/{NAME}"


def test_a_worktree_counts_as_its_repository_and_a_plain_note_is_no_export(share, projects):
    chat(projects / "vault", projects / "gallery.worktrees" / "fix")
    (projects / "vault" / "2026-12-22-101500-shopping.md").write_text("milk", encoding="utf-8")
    assert collect(projects, "--apply") == 0
    assert [name for name in files(share) if "_receipts" not in name] == [f"gallery/{NAME}"]


def test_allow_releases_one_file_and_not_its_namesake(share, projects):
    looked_at = chat(projects / "gallery", projects / "gallery", text=f"use {KEY}")
    chat(projects / "vault", projects / "vault", text=f"also {KEY}")
    assert collect(projects, "--apply", "--allow", str(looked_at)) == 1
    assert [name for name in files(share) if "_receipts" not in name] == [f"gallery/{NAME}"]
    assert collect(projects, "--allow", NAME) == 2  # a bare name isn't a file here


def test_a_failed_copy_is_not_called_stored(share, projects, monkeypatch, capsys):
    chat(projects / "gallery", projects / "gallery")
    chat(projects / "vault", projects / "gallery")
    monkeypatch.setattr(store, "copy", lambda *args: False)
    assert collect(projects, "--apply") == 1
    out = capsys.readouterr().out
    assert out.count("FAILED") == 2 and "already in the store" not in out


def test_the_receipt_names_the_stored_file_for_a_duplicate(share, projects):
    chat(projects / "gallery", projects / "gallery")
    chat(projects / "vault", projects / "gallery")
    assert collect(projects, "--apply") == 0
    (receipt,) = (share / store.STORE).glob("*/_receipts/*.json")
    assert {row["new"] for row in json.loads(receipt.read_text())["files"]} == {(share / store.STORE / "gallery" / NAME).resolve().as_posix()}


@pytest.mark.parametrize("name", ["D:", "C:", "..", "wrapups", "Session-IDs", "project-session-archives-2026-12-22"])
def test_a_folder_name_that_would_leave_or_mix_the_store_is_no_project(name):
    assert store.project_of(f"/src/{name}/x", ["/src"], "/share") is None


@pytest.fixture
def wrap(tmp_path):
    folder = tmp_path / "wrap"
    folder.mkdir()
    away = tmp_path / "elsewhere" / "engine.md"
    away.parent.mkdir()
    away.write_text("log of engine", encoding="utf-8")
    (folder / "gallery.md").write_text("log of gallery", encoding="utf-8")
    (folder / "summary.md").write_text("all paused", encoding="utf-8")
    logs = [folder / "gallery.md", away]
    (folder / "wrapup.json").write_text(json.dumps({"started": 1798000000, "sessions": [{"log": str(p)} for p in logs]}), encoding="utf-8")
    return folder


def test_a_wrapup_is_copied_with_logs_from_other_folders(share, wrap):
    assert store.main(["wrapup", str(wrap)]) == 0 and files(share) == []
    assert store.main(["wrapup", str(wrap), "--apply"]) == 0
    (home,) = (share / store.STORE / "wrapups").iterdir()
    assert home.name.endswith("-desk") and sorted(p.name for p in home.iterdir()) == ["engine.md", "gallery.md", "summary.md", "wrapup.json"]
    (wrap / "summary.md").write_text("all closed", encoding="utf-8")
    assert store.main(["wrapup", str(wrap), "--apply"]) == 0
    assert (home / "summary.md").read_text() == "all paused" and (home / "summary-2.md").read_text() == "all closed"
    assert store.main(["wrapup", str(wrap), "--apply"]) == 0 and not (home / "summary-3.md").exists()


def test_a_missing_or_unsafe_log_is_reported(share, wrap, capsys):
    (wrap / "gallery.md").unlink()
    (wrap / "summary.md").write_text(KEY, encoding="utf-8")
    assert store.main(["wrapup", str(wrap), "--apply"]) == 1
    out = capsys.readouterr().out
    assert "missing" in out and "held back" in out and KEY not in out
    assert not any("summary" in name for name in files(share))


@pytest.mark.parametrize("data, kind", [((f"token {KEY}").encode("utf-16"), "github"), (b"caf\xe9 au lait", "unreadable-text"),
                                        ((f"token {KEY}").encode("utf-16-le"), "unreadable-text")])
def test_a_log_in_another_encoding_is_not_copied_unchecked(share, wrap, capsys, data, kind):
    (wrap / "gallery.md").write_bytes(data)
    assert store.main(["wrapup", str(wrap), "--apply"]) == 1
    out = capsys.readouterr().out
    assert kind in out and KEY not in out and not any("gallery.md" in name for name in files(share))


def test_ids_survive_a_file_without_a_last_newline(share, tmp_path):
    mine = share / store.STORE / "session-ids" / "desk.jsonl"
    mine.parent.mkdir()
    mine.write_text(json.dumps({"session_id": ID, "name": "crop", "cwd": "/src"}), encoding="utf-8")
    record(tmp_path, {"session_id": "a", "name": "one", "cwd": "/a"})
    assert store.main(["ids", "--apply"]) == 0 and set(store.read_ids(mine)) == {ID, "a"}


def record(tmp_path, *entries):
    path = tmp_path / "record" / "sessions.jsonl"
    path.parent.mkdir(exist_ok=True)
    path.write_text("".join(json.dumps(e) + "\n" for e in entries), encoding="utf-8")


def test_ids_grow_and_never_touch_another_pc(share, tmp_path, capsys):
    other = share / store.STORE / "session-ids" / "laptop.jsonl"
    other.parent.mkdir()
    other.write_text(json.dumps({"session_id": ID, "name": "crop", "cwd": "/src", "agent": "codex"}) + "\n", encoding="utf-8")
    before = other.read_bytes()
    record(tmp_path, {"session_id": "a", "name": "one", "cwd": "/a"}, {"session_id": "b", "name": "two", "cwd": "/b"})
    assert store.main(["ids"]) == 0 and len(files(share)) == 1
    assert store.main(["ids", "--apply"]) == 0
    record(tmp_path, {"session_id": "b", "name": "renamed", "cwd": "/b"})  # the local record was lost and started again
    assert store.main(["ids", "--apply"]) == 0 and store.main(["ids", "--apply"]) == 0
    mine = store.read_ids(other.with_name("desk.jsonl"))
    assert {key: entry["name"] for key, entry in mine.items()} == {"a": "one", "b": "renamed"}
    assert len(other.with_name("desk.jsonl").read_text().splitlines()) == 3 and other.read_bytes() == before
    capsys.readouterr()
    assert store.main(["find", "CROP"]) == 0
    assert f"on laptop: codex resume {ID}" in capsys.readouterr().out


def test_find_names_files_without_their_contents(share, wrap, projects, capsys):
    chat(projects / "gallery", projects / "gallery", text="a private sentence")
    collect(projects, "--apply")
    store.main(["wrapup", str(wrap), "--apply"])
    capsys.readouterr()
    store.main(["find", "log of engine"])
    assert capsys.readouterr().out.startswith("wrap-up | wrapups/")
    store.main(["find", "private sentence"])
    assert capsys.readouterr().out == ""
    store.main(["find", "private sentence", "--in-exports"])
    assert capsys.readouterr().out == f"export | gallery/{NAME}\n"


def test_no_store_stops_and_creates_nothing(share, tmp_path, monkeypatch, capsys):
    empty = tmp_path / "empty"
    empty.mkdir()
    assert store.main(["--root", str(empty), "ids", "--apply"]) == 2
    assert not list(empty.iterdir()) and "Ask the user" in capsys.readouterr().err
    monkeypatch.delenv("CROSS_PC_SHARE")
    assert store.main(["where"]) == 2


@pytest.mark.parametrize("bad", [["--host", "../x", "where"], ["exports", "--since", "soon"], ["wrapup", "nowhere"]])
def test_bad_input_is_refused(share, bad):
    assert store.main(bad) == 2 and files(share) == []
