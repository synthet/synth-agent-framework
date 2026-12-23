"""session-names: only this PC's labels change, by id, with a way back, and nothing when a name moved since the plan."""
from __future__ import annotations

import importlib.util
import json
import subprocess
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
        self.reads, self.home, self.mod_opens, self.no_mod = 0, None, 0, False

    @staticmethod
    def tab(ident, name, terminal):
        return {"id": ident, "name": name, "terminals": [{"terminal": terminal, "app": "claude-code", "status": "idle"}]}

    def __call__(self, program, *args):
        if (program, args) == ("synth-mux", ("ls",)):
            self.reads += 1
            self.meanwhile(self.reads)
            return json.loads(json.dumps({"spaces": self.spaces}))
        if program == "hc":
            if args == ("ls", "--json"):
                return {"terminals": [{"address": a} for a in ("t1", "t2", "t3", "vps/t4")]}
            return {"cwd": "/start", "foreground": {"cwd": f"/src/{args[1]}"}, "title": f"title {args[1]}"}
        change = json.loads(args[2])
        if args[1] == "mod.open":  # what the mod does in the window
            self.mod_opens += 1
            if self.no_mod:
                raise names.HerdrError("no such mod")
            plan = json.loads((self.home / "mods" / change["name"] / "plan.json").read_text(encoding="utf-8"))
            shared = json.loads((self.home / "shared.json").read_text(encoding="utf-8"))
            shared["space.colors"].update({s["id"]: plan[s["id"]] for s in self.spaces if s["id"] in plan})
            (self.home / "shared.json").write_text(json.dumps(shared), encoding="utf-8")
            return {"ok": True}
        self.calls.append((args[1], change["id"], change["name"]))
        if not self.ignore:
            self.named(change["id"])["name"] = change["name"] or "1"
        return {"ok": True}

    def named(self, ident):
        return next(x for s in self.spaces for x in (s, *s["tabs"]) if x["id"] == ident)


@pytest.fixture
def herdr(monkeypatch, tmp_path):
    fake = FakeHerdr()
    fake.home = tmp_path / "herdr-home"  # never the real one
    fake.home.mkdir()
    (fake.home / "shared.json").write_text(json.dumps({"layout": "main", "space.colors": {"sp1": "ansi6", "gone": "ansi1"}}), encoding="utf-8")
    monkeypatch.setenv("SYNTH_MUX_HOME", str(fake.home))
    monkeypatch.setattr(names, "window", lambda: "synth-mux")
    monkeypatch.setattr(names, "COLOR_WAIT", 0.3)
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


def colors(herdr):
    return json.loads((herdr.home / "shared.json").read_text(encoding="utf-8"))["space.colors"]


def test_a_color_depends_on_the_name_alone():
    # Fixed values: another formula would give every space on every PC a new color.
    assert [names.color(n) for n in ("photo-gallery", "photo-lab", "agent-tools")] == ["#61aac1", "#c14d68", "#a656a9"]
    assert names.color("Photo-Gallery") == names.color("photo-gallery")
    assert names.color("Straße") != names.color("strasse")  # as in Synth Mux, which has the same formula in JavaScript
    many = [names.color(f"repository-{n}") for n in range(200)]
    assert all(len(c) == 7 and int(c[1:], 16) >= 0 for c in many) and len(set(many)) > 150


def test_colors_reach_every_space_also_on_other_pcs(herdr, capsys):
    herdr.named("vps/sp3")["name"] = "Photo"
    herdr.spaces.append({"id": "sp9", "name": "~", "machine": None, "tabs": []})
    assert names.main(["colors"]) == 0
    assert colors(herdr) == {"sp1": names.color("Photo"), "sp2": names.color("engine"), "vps/sp3": names.color("Photo"), "gone": "ansi1"}
    said = capsys.readouterr().out
    assert f"colored: Photo: ansi6 -> {names.color('Photo')}" in said and "colored: Photo (on vps): none -> " in said
    assert (herdr.home / "mods/space-colors/main.js").read_bytes() == (names.MOD / "main.js").read_bytes()
    assert names.main(["colors"]) == 0 and herdr.mod_opens == 1  # nothing left to do, so the window is left alone
    assert "all 3 spaces have the color of their name" in capsys.readouterr().out


def test_a_renamed_space_gets_its_new_color_and_a_renamed_tab_changes_none(tmp_path, herdr):
    assert run(tmp_path, {"tabs": GOOD["tabs"]}) == 0 and herdr.mod_opens == 0
    assert run(tmp_path, {"spaces": GOOD["spaces"]}, "undo2.json") == 0
    assert colors(herdr)["sp1"] == names.color("photo-gallery")
    assert names.main(["apply", str(tmp_path / "undo2.json"), "--backup", str(tmp_path / "b.json")]) == 0
    assert colors(herdr)["sp1"] == names.color("Photo")


def test_a_mod_that_does_not_run_is_a_failure_and_the_names_stay(tmp_path, herdr, capsys):
    herdr.no_mod = True
    assert run(tmp_path, GOOD) == 1
    said = capsys.readouterr().out
    assert "not colored: photo-gallery is ansi6" in said and "refused the mod: no such mod" in said and "undo with" in said
    assert herdr.named("sp1")["name"] == "photo-gallery" and colors(herdr)["sp1"] == "ansi6"


def test_a_closed_window_changes_nothing(herdr, monkeypatch, capsys):
    def closed(*args):
        raise names.HerdrError("no window")

    monkeypatch.setattr(names, "herdr", closed)
    assert names.main(["colors"]) == 1
    assert "no window" in capsys.readouterr().err
    assert not (herdr.home / "mods").exists() and colors(herdr) == {"sp1": "ansi6", "gone": "ansi1"}


@pytest.mark.parametrize("installed, open_now, expected", [
    ((), (), "herdr-app"),
    (("herdr-app", "synth-mux"), ("herdr-app", "synth-mux"), "synth-mux"),
    (("herdr-app", "synth-mux"), ("herdr-app",), "herdr-app"),  # as session-fanout, which opens the tabs there
    (("herdr-app", "synth-mux"), (), "synth-mux"),
])
def test_the_open_window_is_used_and_synth_mux_first(tmp_path, monkeypatch, installed, open_now, expected):
    def answer(program, *args):
        if program not in open_now:
            raise names.HerdrError("no window")
        return {"spaces": []}

    for variable in ("SYNTH_MUX_HOME", "HERDR_APP_HOME"):
        monkeypatch.delenv(variable, raising=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setattr(names, "find", lambda program: program if program in installed else None)
    monkeypatch.setattr(names, "herdr", answer)
    names.window.cache_clear()
    try:
        assert (names.window(), names.app_home()) == (expected, tmp_path / "config" / expected)
        monkeypatch.setenv("SYNTH_MUX_HOME" if expected == "synth-mux" else "HERDR_APP_HOME", str(tmp_path / "own"))
        assert names.app_home() == tmp_path / "own"
    finally:
        names.window.cache_clear()


def test_colors_can_be_limited_to_some_spaces(herdr, capsys):
    assert names.main(["colors", "sp2"]) == 0
    assert colors(herdr) == {"sp1": "ansi6", "sp2": names.color("engine"), "gone": "ansi1"}
    assert names.main(["colors", "sp2", "nope"]) == 1 and "nope" in capsys.readouterr().err


def test_a_mod_that_cannot_be_written_is_a_failure_not_wrong_usage(herdr, capsys):
    (herdr.home / "mods").write_text("a file where the folder should be", encoding="utf-8")
    assert names.main(["colors"]) == 1 and "can't write the mod" in capsys.readouterr().err


def test_a_mod_that_may_have_opened_is_not_opened_again(herdr, monkeypatch, capsys):
    def slow(program, *args):
        if args[0] == "do":
            herdr.mod_opens += 1
            raise names.HerdrError("no answer in time") from subprocess.TimeoutExpired("synth-mux", 30)
        return herdr(program, *args)

    monkeypatch.setattr(names, "herdr", slow)
    assert names.main(["colors"]) == 1 and herdr.mod_opens == 1  # mod.open closes a mod that is open
    assert "no answer in time" in capsys.readouterr().out


def test_only_listed_herdr_commands_can_run():
    for program, args in (("hc", ("send", "t1", "hi")), ("hc", ("keys", "t1", "enter")), ("herdr-app", ("do", "tab.close")), ("synth-mux", ("do", "tab.close"))):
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
