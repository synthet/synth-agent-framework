"""session-names: only this PC's labels change, by id, with a way back, and nothing when a name moved since the plan."""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("session_names", ROOT / ".claude/skills/session-names/scripts/names.py")
assert SPEC and SPEC.loader
names = importlib.util.module_from_spec(SPEC)
sys.modules["session_names"] = names
SPEC.loader.exec_module(names)


class FakeHerdr:
    """Two spaces here and one on another PC. "meanwhile" runs before every ls and can play the user."""

    def __init__(self):
        self.spaces = [
            {"id": "sp1", "name": "Photo", "machine": None, "tabs": [self.tab("tb1", "1", "t1"), self.tab("tb2", "crop-fix", "t2")]},
            {"id": "sp2", "name": "engine", "machine": None, "tabs": [self.tab("tb3", "import-memory-test", "t3")]},
            {"id": "vps/sp3", "name": "Theme", "machine": "vps", "tabs": [self.tab("vps/tb4", "1", "vps/t4")]},
        ]
        self.calls, self.meanwhile, self.ignore = [], lambda reads: None, False
        self.reads = 0

    @staticmethod
    def tab(ident, name, terminal):
        return {"id": ident, "name": name, "terminals": [{"terminal": terminal, "app": "claude-code", "status": "idle"}]}

    def __call__(self, program, *args):
        if (program, args) == ("herdr-app", ("ls",)):
            self.reads += 1
            self.meanwhile(self.reads)
            return json.loads(json.dumps({"spaces": self.spaces}))
        if program == "hc":
            if args == ("ls", "--json"):
                return {"terminals": [{"address": a} for a in ("t1", "t2", "t3", "vps/t4")]}
            return {"cwd": "/start", "foreground": {"cwd": f"/src/{args[1]}"}, "title": f"title {args[1]}"}
        change = json.loads(args[2])
        self.calls.append((args[1], change["id"], change["name"]))
        if not self.ignore:
            self.named(change["id"])["name"] = change["name"] or "1"
        return {"ok": True}

    def named(self, ident):
        return next(x for s in self.spaces for x in (s, *s["tabs"]) if x["id"] == ident)


@pytest.fixture
def herdr(monkeypatch):
    fake = FakeHerdr()
    monkeypatch.setattr(names, "herdr", fake)
    return fake


def run(tmp_path, plan, backup="undo.json"):
    path = tmp_path / "plan.json"
    path.write_text(json.dumps(plan), encoding="utf-8")
    return names.main(["apply", str(path), "--backup", str(tmp_path / backup)])


def entry(ident, old, new):
    return {"id": ident, "old": old, "new": new}


GOOD = {"spaces": [entry("sp1", "Photo", "photo-gallery")], "tabs": [entry("tb1", "1", "export-crop-fix")]}


def test_apply_renames_by_id_and_the_backup_undoes_it(tmp_path, herdr, capsys):
    assert run(tmp_path, GOOD) == 0
    assert herdr.calls == [("space.rename", "sp1", "photo-gallery"), ("tab.rename", "tb1", "export-crop-fix")]
    assert herdr.named("vps/sp3")["name"] == "Theme"
    assert "undo with" in capsys.readouterr().out
    assert names.main(["apply", str(tmp_path / "undo.json"), "--backup", str(tmp_path / "again.json")]) == 0
    assert (herdr.named("sp1")["name"], herdr.named("tb1")["name"]) == ("Photo", "1")
    assert herdr.calls[-1] == ("tab.rename", "tb1", "")  # a numbered tab had no name of its own
    assert names.main(["apply", str(tmp_path / "again.json"), "--backup", str(tmp_path / "third.json")]) == 0
    assert herdr.named("tb1")["name"] == "export-crop-fix"  # an undo can be undone, also for a numbered tab


@pytest.mark.parametrize("kind, bad, reason", [
    ("spaces", entry("sp1", "Tools", "photo-gallery"), "it is called 'Photo' now"),
    ("spaces", entry("vps/sp3", "Theme", "other-repo"), "no such id"),
    ("spaces", entry("gone", "x", "other-repo"), "no such id"),
    ("spaces", entry("sp1", "Photo", "photo tools"), "repository's name"),
    ("spaces", entry("sp1", "Photo", "engine"), "has that name"),
    ("tabs", entry("tb1", "1", "import-memory-test"), "has that name"),
    ("tabs", entry("tb1", "1", "2"), "two to four"),
    ("tabs", entry("tb1", "1", "2026-12-22"), "two to four"),
    ("tabs", entry("tb1", "1", "fix"), "two to four"),
    ("tabs", entry("tb1", "1", "Export Crop"), "two to four"),
    ("tabs", entry("tb1", "1", "a-b-c-d-e"), "two to four"),
    ("tabs", entry("tb1", "1", "x" * 30 + "-" + "y" * 30), "two to four"),
])
def test_one_bad_entry_refuses_the_whole_plan(tmp_path, herdr, capsys, kind, bad, reason):
    plan = {"spaces": [], "tabs": [entry("tb2", "crop-fix", "crop-render-fix")]}
    plan[kind] = [*plan[kind], bad]
    assert run(tmp_path, plan) == 1
    assert reason in capsys.readouterr().out
    assert herdr.calls == [] and not (tmp_path / "undo.json").exists()


def test_two_entries_may_not_take_one_name_or_one_id(tmp_path, herdr):
    assert run(tmp_path, {"tabs": [entry("tb1", "1", "same-name"), entry("tb2", "crop-fix", "same-name")]}) == 1
    assert run(tmp_path, {"tabs": [entry("tb1", "1", "one-name"), entry("tb1", "1", "other-name")]}) == 1
    assert herdr.calls == []


def test_two_tabs_can_swap_names(tmp_path, herdr):
    herdr.named("tb1")["name"] = "first-work"
    assert run(tmp_path, {"tabs": [entry("tb1", "first-work", "crop-fix"), entry("tb2", "crop-fix", "first-work")]}) == 0


def test_a_name_that_changes_during_the_run_stops_it(tmp_path, herdr, capsys):
    herdr.meanwhile = lambda reads: herdr.named("tb1").update(name="mine now") if reads == 3 else None
    assert run(tmp_path, GOOD) == 1
    assert herdr.calls == [("space.rename", "sp1", "photo-gallery")]
    assert "stopped" in capsys.readouterr().out
    assert names.main(["apply", str(tmp_path / "undo.json"), "--backup", str(tmp_path / "b.json")]) == 1
    assert (herdr.named("sp1")["name"], herdr.named("tb1")["name"]) == ("Photo", "mine now")  # ours undone, theirs kept
    assert "skipped: 'export-crop-fix' is called 'mine now' now" in capsys.readouterr().out


def test_an_undo_skips_a_closed_tab(tmp_path, herdr, capsys):
    assert run(tmp_path, GOOD) == 0
    herdr.spaces[0]["tabs"].pop(0)
    assert names.main(["apply", str(tmp_path / "undo.json"), "--backup", str(tmp_path / "b.json")]) == 1
    assert herdr.named("sp1")["name"] == "Photo"
    assert "skipped: 'export-crop-fix' is gone" in capsys.readouterr().out


@pytest.mark.parametrize("happened", [True, False])
def test_an_error_during_the_run_names_the_way_back(tmp_path, herdr, monkeypatch, capsys, happened):
    def failing(program, *args):
        if args[:2] == ("do", "tab.rename"):
            if happened:
                herdr(program, *args)
            raise names.HerdrError("no answer")
        return herdr(program, *args)

    monkeypatch.setattr(names, "herdr", failing)
    assert run(tmp_path, GOOD) == 1
    said = capsys.readouterr().out
    assert "stopped: no answer" in said and "undo.json" in said
    monkeypatch.setattr(names, "herdr", herdr)
    assert names.main(["apply", str(tmp_path / "undo.json"), "--backup", str(tmp_path / "b.json")]) == 0
    assert (herdr.named("sp1")["name"], herdr.named("tb1")["name"]) == ("Photo", "1")


def test_a_rename_that_did_not_happen_is_reported(tmp_path, herdr, capsys):
    herdr.ignore = True
    assert run(tmp_path, GOOD) == 1
    assert "not confirmed: 'Photo' is 'Photo'" in capsys.readouterr().out


def test_a_lost_terminal_is_reported(tmp_path, herdr, capsys):
    herdr.meanwhile = lambda reads: herdr.named("tb3").update(terminals=[]) if reads == 4 else None
    assert run(tmp_path, GOOD) == 1
    assert "terminal t3 left its tab" in capsys.readouterr().out


def test_an_existing_backup_is_never_overwritten(tmp_path, herdr):
    (tmp_path / "undo.json").write_text("earlier", encoding="utf-8")
    assert run(tmp_path, GOOD) == 2
    assert herdr.calls == [] and (tmp_path / "undo.json").read_text(encoding="utf-8") == "earlier"


@pytest.mark.parametrize("plan", [[], {}, {"tabs": "tb1"}, {"tabs": [{"id": "tb1", "new": "a-b"}]}, {"spaces": [{"id": 1, "old": "a", "new": "b"}]}])
def test_a_file_that_is_not_a_plan_is_refused(tmp_path, herdr, plan):
    assert run(tmp_path, plan) == 2
    assert herdr.calls == []


def test_list_leaves_out_other_pcs_and_names_the_problems(herdr, monkeypatch, capsys):
    where = {"/src/t1": ("photo-gallery", True), "/src/t2": ("photo-lab", True), "/src/t3": ("photo-engine", False)}
    monkeypatch.setattr(names, "repository", where.__getitem__)
    herdr.named("tb2")["name"] = "lab-crop-fix"
    assert names.main(["list"]) == 0
    photo, engine = json.loads(capsys.readouterr().out)["spaces"]
    assert photo["problem"] == "holds several repositories: photo-gallery, photo-lab"
    assert engine["problem"] == "not the repository name: photo-engine"
    assert [t["problem"] is None for t in photo["tabs"]] == [False, True]
    assert engine["tabs"][0]["problem"].startswith("start with a word for the project (photo-engine)")
    assert engine["tabs"][0]["terminals"][0]["checked"] is False


@pytest.mark.parametrize("remote, gh, expected", [
    ("git@github.com:me/old-name.git", "new-name", ("new-name", True)),
    ("https://github.com/me/old-name", None, ("old-name", False)),
    ("ssh://git@example.org/team/tool.git", "unused", ("tool", False)),
    (None, "unused", ("checkout", True)),
])
def test_the_repository_name_comes_from_github_when_it_answers(monkeypatch, remote, gh, expected):
    def output(*command):
        if command[0] == "gh":
            assert command[2] == "repos/me/old-name"
            return gh
        return "/src/checkout/.git" if "rev-parse" in command else remote

    monkeypatch.setattr(names, "output", output)
    assert names.repository("/src/checkout") == expected


def test_a_folder_outside_git_has_no_repository(monkeypatch):
    monkeypatch.setattr(names, "output", lambda *command: None)
    assert names.repository("/tmp") == (None, False)


def test_only_listed_herdr_commands_can_run():
    for program, args in (("hc", ("send", "t1", "hi")), ("hc", ("keys", "t1", "enter")), ("herdr-app", ("do", "tab.close"))):
        with pytest.raises(ValueError):
            names.herdr(program, *args)


@pytest.mark.parametrize("name, fits", [
    ("gallery-crop-fix", True), ("photo-crop-fix", True), ("mail-peers-tab", True), ("crop-fix", False), ("g-crop-fix", False),
])
def test_a_tab_starts_with_a_word_for_its_project(name, fits):
    assert (names.project_problem(name, {"photo-gallery", "agent-mailbox"}) is None) == fits


@pytest.mark.parametrize("name, repository, fits", [
    ("gallery-fix", "PhotoGallery", True), ("viewer-fix", "3d-viewer", True), ("crop-fix", "c-cleanup", False), ("c-crop-fix", "c-cleanup", True),
])
def test_capitals_and_short_words_in_a_repository_name(name, repository, fits):
    assert (names.project_problem(name, {repository}) is None) == fits


def test_apply_accepts_a_usual_short_name(tmp_path, herdr, monkeypatch):
    monkeypatch.setattr(names, "repository", lambda folder: pytest.fail("apply looked up a repository"))
    assert names.project_problem("pg-crop-fix", {"photo-gallery"})
    assert run(tmp_path, {"tabs": [entry("tb1", "1", "pg-crop-fix")]}) == 0


def test_a_tab_outside_a_repository_needs_no_project_word():
    assert names.project_problem("notes-cleanup", set()) is None
