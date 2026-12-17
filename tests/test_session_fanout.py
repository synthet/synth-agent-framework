"""session-fanout layout script: plans are checked, only its own layout files are written and removed."""
from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

PATH = Path(__file__).resolve().parents[1] / ".claude/skills/session-fanout/scripts/fanout.py"
spec = importlib.util.spec_from_file_location("session_fanout", PATH)
fanout = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = fanout
spec.loader.exec_module(fanout)


@pytest.fixture
def plan(tmp_path):
    sessions = []
    for name in ("gallery", "engine"):
        (tmp_path / name).mkdir()
        prompt = tmp_path / f"{name}.md"
        prompt.write_text(f"Finish {name}.\n\nStart read-only.\n", encoding="utf-8")
        sessions.append({"name": name, "cwd": str(tmp_path / name), "prompt_file": str(prompt)})
    return {"name": "monday", "sessions": sessions}


@pytest.fixture
def data(tmp_path):
    folder = tmp_path / "data"
    folder.mkdir()
    return folder


def errors(plan, **kwargs):
    return " | ".join(fanout.check(plan, **kwargs)[0])


def save(tmp_path, plan):
    path = tmp_path / "plan.json"
    path.write_text(json.dumps(plan), encoding="utf-8")
    return str(path)


def test_a_good_plan_passes(plan):
    assert errors(plan) == ""


@pytest.mark.parametrize("bad", [[], {}, {"name": "x", "sessions": []}, {"name": "x", "sessions": "no"}])
def test_a_plan_without_sessions_is_refused(bad):
    assert "sessions" in errors(bad)


def test_a_missing_folder_and_a_relative_folder_are_refused(plan):
    plan["sessions"][0]["cwd"] += "-gone"
    plan["sessions"][1]["cwd"] = "engine"
    assert errors(plan).count("cwd must be an existing absolute folder") == 2


def test_the_same_name_or_folder_twice_is_refused(plan):
    plan["sessions"][1].update(name="gallery", cwd=plan["sessions"][0]["cwd"])
    assert "used twice" in errors(plan)
    assert "another session already uses" in errors(plan)


@pytest.mark.parametrize("name", ["Two Words", "a;b", "", "-x", "a--b", "a\n"])
def test_a_name_that_could_change_the_command_is_refused(plan, name):
    plan["sessions"][0]["name"] = name
    assert "name must use" in errors(plan)


@pytest.mark.parametrize("group", ["", "  ", "a\nb", 3])
def test_a_bad_group_is_refused(plan, group):
    plan["sessions"][0]["group"] = group
    assert "group must be" in errors(plan)


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        ("  \n", "empty"),
        ("--resume", "option"),
        ("x" * (fanout.MAX_PROMPT + 1), "over"),
        ("use gh" + "p_" + "a" * 36, "secret"),
    ],
)
def test_a_bad_prompt_is_refused(plan, text, reason):
    Path(plan["sessions"][0]["prompt_file"]).write_text(text, encoding="utf-8")
    assert reason in errors(plan)


def test_a_prompt_that_git_would_commit_is_refused_until_it_is_ignored(plan, tmp_path):
    repo = tmp_path / "gallery"
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    prompt = repo / "prompt.md"
    prompt.write_text("Finish it.", encoding="utf-8")
    plan["sessions"][0]["prompt_file"] = str(prompt)
    assert "does not ignore it" in errors(plan)
    (repo / ".gitignore").write_text("prompt.md\n", encoding="utf-8")
    assert errors(plan) == ""


def test_the_session_limit_can_be_raised(plan):
    assert "over the limit" in errors(plan, limit=1)
    assert errors(plan, limit=2) == ""


def test_an_untrusted_folder_is_a_warning_not_an_error(plan, tmp_path):
    state = tmp_path / "claude.json"
    trusted, other = (item["cwd"].replace("\\", "/") for item in plan["sessions"])
    # The second folder is listed under two spellings that disagree.
    projects = {
        trusted: {"hasTrustDialogAccepted": True},
        other: {"hasTrustDialogAccepted": True},
        other + "/": {"hasTrustDialogAccepted": False},
    }
    state.write_text(json.dumps({"projects": projects}), encoding="utf-8")
    found, warnings = fanout.check(plan, state=state)
    assert found == []
    assert len(warnings) == 1 and warnings[0].startswith("engine: the folder is not trusted yet")


def test_unreadable_trust_state_is_reported_as_unknown(tmp_path):
    assert fanout.trusted(tmp_path, tmp_path / "missing.json") is None


def test_running_sessions_are_read_and_warned_about(plan, tmp_path):
    folder = tmp_path / "sessions"
    folder.mkdir()
    cwd = plan["sessions"][0]["cwd"]
    gone = subprocess.Popen([sys.executable, "-c", ""])
    gone.wait()
    for number, entry in enumerate(
        [
            {"pid": os.getpid(), "name": "old gallery", "cwd": cwd, "status": "waiting", "waitingFor": "a question"},
            {"pid": os.getpid(), "name": "scripted", "cwd": cwd, "kind": "print"},
            {"pid": gone.pid, "name": "ended", "cwd": plan["sessions"][1]["cwd"]},
        ]
    ):
        (folder / f"{number}.json").write_text(json.dumps(entry), encoding="utf-8")
    (folder / "broken.json").write_text("{", encoding="utf-8")
    live = fanout.running(folder)
    assert [item["name"] for item in live] == ["old gallery"]
    found, warnings = fanout.check(plan, live=live)
    assert found == []
    assert [w for w in warnings if "already runs" in w] == [f"gallery: the session 'old gallery' already runs in {cwd}"]


def test_the_layout_has_one_named_tab_per_session(plan):
    yaml = pytest.importorskip("yaml")
    plan["sessions"][0]["prompt_file"] = r"C:\it's here\näme.md"
    layout = yaml.safe_load(fanout.render(plan, "pwsh"))
    assert layout["name"] == "fanout-monday"
    tabs = layout["windows"][0]["tabs"]
    assert [tab["title"] for tab in tabs] == ["gallery", "engine"]
    assert tabs[0]["layout"]["cwd"] == plan["sessions"][0]["cwd"]
    assert tabs[0]["layout"]["commands"] == [
        {"exec": r"claude -n gallery (Get-Content -Raw -Encoding utf8 -LiteralPath 'C:\it''s here\näme.md')"}
    ]
    assert "tab_groups" not in layout["windows"][0]


def test_tabs_of_one_group_sit_together_and_ungrouped_tabs_come_last(plan):
    yaml = pytest.importorskip("yaml")
    first, second = plan["sessions"]
    plan["sessions"] = [
        {**first, "name": "loose"},
        {**first, "name": "a", "group": "Photo"},
        {**second, "name": "b", "group": "Agent tools"},
        {**second, "name": "c", "group": "Photo"},
    ]
    window = yaml.safe_load(fanout.render(plan, "pwsh"))["windows"][0]
    assert [(tab["title"], tab.get("group")) for tab in window["tabs"]] == [("a", 0), ("c", 0), ("b", 1), ("loose", None)]
    assert window["tab_groups"] == [{"name": "Photo", "color": "blue"}, {"name": "Agent tools", "color": "green"}]


def test_posix_command_quotes_the_path():
    assert fanout.command("a", "/it's/a.md", "posix") == "claude -n a \"$(cat '/it'\\''s/a.md')\""


def test_write_list_clean(plan, data, tmp_path, capsys):
    args = ["--data-dir", str(data)]
    path = data / "launch_configurations" / "fanout-monday.yaml"
    assert fanout.main([*args, "write", save(tmp_path, plan)]) == 0
    assert "link: warposs://launch/fanout-monday" in capsys.readouterr().out
    assert path.is_file()
    assert fanout.main([*args, "write", save(tmp_path, plan)]) == 2  # never overwrites
    capsys.readouterr()
    fanout.main([*args, "list"])
    assert capsys.readouterr().out.split() == ["monday"]
    assert fanout.main([*args, "clean", "monday"]) == 0
    assert not path.exists()


def test_a_refused_plan_writes_nothing(plan, data, tmp_path):
    plan["sessions"][0]["cwd"] = "nowhere"
    assert fanout.main(["--data-dir", str(data), "write", save(tmp_path, plan)]) == 1
    assert list(data.iterdir()) == []


def test_a_layout_the_user_made_is_never_opened_or_removed(data, monkeypatch):
    folder = data / "launch_configurations"
    folder.mkdir()
    theirs = folder / "fanout-mine.yaml"
    theirs.write_text("name: mine\n", encoding="utf-8")
    monkeypatch.setattr(fanout, "open_link", lambda link: pytest.fail("opened"))
    assert fanout.main(["--data-dir", str(data), "clean", "mine"]) == 2
    assert fanout.main(["--data-dir", str(data), "open", "mine"]) == 2
    assert theirs.exists()


def test_open_uses_the_layout_link(plan, data, tmp_path, monkeypatch):
    links = []
    monkeypatch.setattr(fanout, "open_link", links.append)
    fanout.main(["--data-dir", str(data), "write", save(tmp_path, plan)])
    assert fanout.main(["--data-dir", str(data), "open", "monday"]) == 0
    assert links == ["warposs://launch/fanout-monday"]


def test_a_layout_name_cannot_leave_the_folder(data):
    with pytest.raises(SystemExit):
        fanout.main(["--data-dir", str(data), "clean", "../x"])
