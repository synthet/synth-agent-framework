"""session-fanout layout script: plans are checked, only its own layout files are written and removed."""
from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

PATH = Path(__file__).resolve().parents[1] / ".claude/skills/session-fanout/scripts/fanout.py"
spec = importlib.util.spec_from_file_location("session_fanout", PATH)
fanout = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = fanout
spec.loader.exec_module(fanout)


REAL_RUNNING = fanout.running
ID = "339c11f0-2ac6-4593-9a52-56262ee1eb87"


@pytest.fixture(autouse=True)
def no_real_sessions(monkeypatch):
    """The sessions open on this PC must not change a result."""
    monkeypatch.setattr(fanout, "running", lambda: [])


@pytest.fixture(autouse=True)
def no_real_record(monkeypatch, tmp_path):
    monkeypatch.setenv("SESSION_ORCHESTRATOR_DIR", str(tmp_path / "record"))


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
    assert "uses the same checkout" in errors(plan)


@pytest.mark.skipif(os.name != "nt", reason="extended paths exist only on Windows")
def test_an_extended_path_is_the_same_folder(plan):
    plan["sessions"][1]["cwd"] = "\\\\?\\" + plan["sessions"][0]["cwd"]
    assert "uses the same checkout" in errors(plan)


def test_two_folders_of_one_checkout_are_refused_but_a_worktree_is_allowed(plan, tmp_path):
    repo = tmp_path / "gallery"
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    (repo / "sub").mkdir()
    plan["sessions"][1]["cwd"] = str(repo / "sub")
    assert "uses the same checkout" in errors(plan)
    who = ["-c", "user.name=t", "-c", "user.email=t@example.com"]
    subprocess.run(["git", *who, "commit", "-q", "--allow-empty", "-m", "x"], cwd=repo, check=True)
    subprocess.run(["git", "worktree", "add", "-q", str(tmp_path / "tree")], cwd=repo, check=True)
    plan["sessions"][1]["cwd"] = str(tmp_path / "tree")
    assert errors(plan) == ""


@pytest.mark.parametrize("field", ["cwd", "prompt_file"])
@pytest.mark.parametrize("code", [0x85, 0x9B, 0xD800])
def test_an_unprintable_character_in_a_path_is_refused(plan, field, code):
    plan["sessions"][0][field] += chr(code)
    assert "unprintable" in errors(plan)


def test_a_plan_name_must_be_text(plan):
    plan["name"] = 123
    assert "plan name" in errors(plan)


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
        ("use xox" + "b-" + "1" * 12, "secret"),
        ("use AI" + "za" + "a" * 35, "secret"),
        ("use AS" + "IA" + "A" * 16, "secret"),
        ("use h" + "f_" + "a" * 30, "secret"),
        ("Authorization: Bear" + "er " + "a" * 30, "secret"),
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


def test_a_prompt_is_refused_when_git_cannot_answer(plan, monkeypatch):
    answer = subprocess.CompletedProcess([], 128, "", "fatal: detected dubious ownership")
    monkeypatch.setattr(fanout, "git", lambda *args: answer)
    assert "can't tell whether git ignores" in errors(plan)


def test_the_session_limit_can_be_raised(plan):
    assert "over the limit" in errors(plan, limit=1)
    assert errors(plan, limit=2) == ""


@pytest.mark.parametrize(
    ("answers", "expected"), [([True], None), ([False], "is not trusted yet"), ([True, False], "may ask for trust")]
)
def test_an_untrusted_folder_is_a_warning_not_an_error(plan, tmp_path, answers, expected):
    state = tmp_path / "claude.json"
    first, other = (item["cwd"].replace("\\", "/") for item in plan["sessions"])
    projects = {first: {"hasTrustDialogAccepted": True}}
    for spelling, answer in zip((other, other + "/"), answers):
        projects[spelling] = {"hasTrustDialogAccepted": answer}
    state.write_text(json.dumps({"projects": projects}), encoding="utf-8")
    found, warnings = fanout.check(plan, state=state)
    assert found == []
    assert [expected in w and w.startswith("engine") for w in warnings] == ([True] if expected else [])


def test_unreadable_trust_state_is_reported_as_unknown(tmp_path):
    assert fanout.trusted(tmp_path, tmp_path / "missing.json") is None


def test_only_interactive_running_sessions_are_listed(tmp_path):
    gone = subprocess.Popen([sys.executable, "-c", ""])
    gone.wait()
    entries = [
        {"pid": os.getpid(), "name": "old gallery", "cwd": "x", "status": "waiting", "waitingFor": "a question"},
        {"pid": os.getpid(), "name": "printed", "cwd": "x", "kind": "print"},
        {"pid": os.getpid(), "name": "scripted", "cwd": "x", "kind": "interactive", "entrypoint": "sdk-cli"},
        {"pid": gone.pid, "name": "ended", "cwd": "x"},
    ]
    if os.name == "nt":
        entries.append({"pid": os.getpid(), "name": "reused id", "cwd": "x", "procStart": "1"})
    for number, entry in enumerate(entries):
        (tmp_path / f"{number}.json").write_text(json.dumps(entry), encoding="utf-8")
    (tmp_path / "broken.json").write_text("{", encoding="utf-8")
    assert [item["name"] for item in REAL_RUNNING(tmp_path)] == ["old gallery"]


def test_a_checkout_with_a_live_session_is_refused_unless_the_plan_allows_it(plan, tmp_path):
    repo = tmp_path / "gallery"
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    (repo / "sub").mkdir()
    live = [{"name": "old gallery", "cwd": str(repo / "sub")}]
    assert "the session 'old gallery' already runs" in errors(plan, live=live)
    plan["sessions"][0]["allow_live"] = True
    found, warnings = fanout.check(plan, live=live)
    assert found == []
    assert any("already runs" in w for w in warnings)


def test_a_running_session_with_the_planned_name_is_refused(plan, tmp_path):
    plan["sessions"][0]["allow_live"] = True
    assert "a session with this name already runs" in errors(plan, live=[{"name": "gallery", "cwd": str(tmp_path)}])


def test_status_prints_any_name_into_a_pipe(tmp_path):
    folder = tmp_path / ".claude" / "sessions"
    folder.mkdir(parents=True)
    name = "".join(map(chr, (0x41F, 0x440, 0x438)))
    (folder / "1.json").write_text(json.dumps({"pid": os.getpid(), "name": name, "cwd": "x"}), encoding="utf-8")
    env = {**os.environ, "HOME": str(tmp_path), "USERPROFILE": str(tmp_path), "PYTHONIOENCODING": "cp1252"}
    env.pop("PYTHONUTF8", None)
    done = subprocess.run([sys.executable, str(PATH), "status"], env=env, capture_output=True)
    assert done.returncode == 0, done.stderr
    assert name in done.stdout.decode("utf-8")


def test_the_layout_has_one_named_tab_per_session(plan):
    yaml = pytest.importorskip("yaml")
    plan["sessions"][0]["prompt_file"] = r"C:\it's here\näme.md"
    layout = yaml.safe_load(fanout.render(plan, "pwsh"))
    assert layout["name"] == "fanout-monday"
    tabs = layout["windows"][0]["tabs"]
    assert [tab["title"] for tab in tabs] == ["gallery", "engine"]
    assert tabs[0]["layout"]["cwd"] == plan["sessions"][0]["cwd"]
    assert tabs[0]["layout"]["shell"] == "pwsh"
    assert "shell" not in yaml.safe_load(fanout.render(plan, "posix"))["windows"][0]["tabs"][0]["layout"]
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
    tabs = [(tab["title"], tab.get("group")) for tab in window["tabs"]]
    assert tabs == [("a", 0), ("c", 0), ("b", 1), ("loose", None)]
    assert window["tab_groups"] == [{"name": "Photo", "color": "green"}, {"name": "Agent tools", "color": "cyan"}]
    plan["sessions"].reverse()  # a group's color comes from its name, not from its place
    again = yaml.safe_load(fanout.render(plan, "pwsh"))["windows"][0]["tab_groups"]
    assert sorted(g["color"] for g in again) == sorted(g["color"] for g in window["tab_groups"])
    assert {g["name"]: g["color"] for g in again}["Photo"] == "green"


@pytest.mark.parametrize("code", [0x27, 0x2018, 0x2019, 0x201A, 0x201B])
def test_every_quote_powershell_knows_is_doubled(code):
    quote = chr(code)
    assert fanout.command("a", f"x{quote}+(calc)+{quote}", "pwsh").endswith(f"'x{quote * 2}+(calc)+{quote * 2}')")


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


@pytest.fixture
def written(plan, data, tmp_path, monkeypatch):
    """A written layout, the links that were opened, and the list of running sessions to change."""
    links, live = [], []
    monkeypatch.setattr(fanout, "open_link", links.append)
    monkeypatch.setattr(fanout, "running", lambda: live)
    assert fanout.main(["--data-dir", str(data), "write", save(tmp_path, plan)]) == 0
    return links, live


def test_open_uses_the_layout_link(written, data):
    assert fanout.main(["--data-dir", str(data), "open", "monday"]) == 0
    assert written[0] == ["warposs://launch/fanout-monday"]


def test_open_refuses_when_a_planned_session_already_runs(written, data, tmp_path):
    links, live = written
    live.append({"name": "engine", "cwd": str(tmp_path / "engine")})
    assert fanout.main(["--data-dir", str(data), "open", "monday"]) == 1
    assert links == []


def test_open_refuses_when_a_prompt_file_is_gone(written, data, tmp_path):
    (tmp_path / "engine.md").unlink()
    assert fanout.main(["--data-dir", str(data), "open", "monday"]) == 1
    assert written[0] == []


def test_open_refuses_when_another_layout_has_the_same_name(written, data):
    (data / "launch_configurations" / "mine.yaml").write_text("name: Fanout-Monday\nwindows: []\n", encoding="utf-8")
    assert fanout.main(["--data-dir", str(data), "open", "monday"]) == 1
    assert written[0] == []


def test_a_layout_changed_since_it_was_written_is_left_alone(written, data):
    path = data / "launch_configurations" / "fanout-monday.yaml"
    path.write_bytes(path.read_bytes().replace(b"claude -n", b"claude --continue -n", 1))
    assert fanout.main(["--data-dir", str(data), "open", "monday"]) == 2
    assert fanout.main(["--data-dir", str(data), "clean", "monday"]) == 2
    assert path.exists() and written[0] == []


def test_verify_compares_the_first_message_with_the_prompt(plan, tmp_path, capsys):
    folder = tmp_path / "projects" / "x"
    folder.mkdir(parents=True)
    live = []
    for number, item in enumerate(plan["sessions"]):
        prompt = Path(item["prompt_file"]).read_text(encoding="utf-8")
        entries = [{"type": "summary"}, {"type": "user", "message": {"content": [{"type": "text", "text": prompt}]}}]
        (folder / f"s{number}.jsonl").write_text("\n".join(map(json.dumps, entries)), encoding="utf-8")
        live.append({"name": item["name"], "sessionId": f"s{number}", "status": "idle"})
    assert fanout.verify(plan, live, tmp_path / "projects")
    Path(plan["sessions"][1]["prompt_file"]).write_text("Something else.", encoding="utf-8")
    assert not fanout.verify(plan, live, tmp_path / "projects")
    assert "engine | idle | PROMPT DIFFERS" in capsys.readouterr().out
    assert not fanout.verify(plan, live[:1], tmp_path / "projects")
    assert "engine | not running" in capsys.readouterr().out


def test_verify_reads_a_plan_file_without_synth_term(plan, tmp_path, monkeypatch, capsys):
    live = [{"name": item["name"], "sessionId": "x", "status": "idle"} for item in plan["sessions"]]
    monkeypatch.setattr(fanout, "running", lambda: live)
    monkeypatch.setattr(fanout, "first_message", lambda *args: "Finish the work.")
    for item in plan["sessions"]:
        Path(item["prompt_file"]).write_text("Finish the work.", encoding="utf-8")
    args = ["--data-dir", str(tmp_path / "no Synth Term here"), "verify"]
    assert fanout.main([*args, save(tmp_path, plan)]) == 0
    assert "engine | idle | prompt arrived whole" in capsys.readouterr().out
    live.pop()
    assert fanout.main([*args, save(tmp_path, plan)]) == 1
    assert fanout.main([*args, str(tmp_path / "missing.json")]) == 2


@pytest.mark.parametrize("text", ["{}", "[]", "nope", '{"sessions": []}', '{"sessions": [{}]}'])
def test_verify_refuses_a_file_that_is_not_a_plan(tmp_path, monkeypatch, capsys, text):
    monkeypatch.setattr(fanout, "running", lambda: [])
    (tmp_path / "plan.json").write_text(text, encoding="utf-8")
    assert fanout.main(["verify", str(tmp_path / "plan.json")]) == 2
    assert "can't read the plan" in capsys.readouterr().err


def test_a_layout_name_cannot_leave_the_folder(data):
    with pytest.raises(SystemExit):
        fanout.main(["--data-dir", str(data), "clean", "../x"])


class FakeHerdr:
    def __init__(self, *spaces):
        self.spaces, self.made, self.fail_at = list(spaces), [], None

    def __call__(self, *args):
        if args == ("ls",):
            return {"spaces": self.spaces}
        assert args[0] == "do"
        if len(self.made) == self.fail_at:
            raise fanout.HerdrError("no room")
        self.made.append((args[1], json.loads(args[2])))
        number = len(self.made)
        return {"space": f"sp{number}", "tab": f"tb{number}", "terminal": f"t{number}"}


def space(name, *tabs, machine=None):
    return {"id": f"id-{name}", "name": name, "machine": machine, "tabs": [{"name": tab} for tab in tabs]}


@pytest.fixture
def herdr(monkeypatch):
    def install(*spaces):
        fake = FakeHerdr(*spaces)
        fake.colored = []
        monkeypatch.setattr(fanout, "herdr_app", fake)
        monkeypatch.setattr(fanout, "color_spaces", fake.colored.extend)
        return fake

    return install


def test_new_spaces_get_the_color_of_their_name(plan, tmp_path, herdr):
    fake = herdr()
    assert fanout.main(["herdr", save(tmp_path, plan)]) == 0 and fake.colored == ["sp1", "sp2"]
    fake = herdr(space("Photo"))
    for item in plan["sessions"]:
        item["group"] = "Photo"
    assert fanout.main(["herdr", save(tmp_path, plan)]) == 0 and fake.colored == []  # only new tabs


def test_a_color_problem_is_only_reported(monkeypatch, capsys):
    ran = []

    def run(command, **_):
        ran.append(command)
        return SimpleNamespace(returncode=1, stdout="", stderr="error: no window\n")

    monkeypatch.setattr(fanout.subprocess, "run", run)
    fanout.color_spaces(["sp1", "sp2"])
    assert Path(ran[0][1]).is_file() and ran[0][2:] == ["colors", "sp1", "sp2"]  # the script of session-names that ships beside this skill
    assert "the sessions run" in (said := capsys.readouterr().out) and "no window" in said
    done = SimpleNamespace(returncode=0, stdout="colored: photo-lab: ansi6 -> #c14d68\ncolors: done\n", stderr="")
    monkeypatch.setattr(fanout.subprocess, "run", lambda *a, **k: done)
    fanout.color_spaces(["sp1"])
    assert capsys.readouterr().out == "colored: photo-lab: ansi6 -> #c14d68\n"  # the color it replaced


def test_herdr_opens_one_space_per_group_without_taking_focus(plan, tmp_path, herdr, capsys):
    fake = herdr()
    for item in plan["sessions"]:
        item["group"] = "Photo"
    assert fanout.main(["herdr", save(tmp_path, plan), "--shell", "pwsh"]) == 0
    (first, one), (second, two) = fake.made
    assert (first, one["name"], one["tab"]) == ("space.new", "Photo", "gallery")
    assert (second, two["space"], two["name"]) == ("tab.new", "sp1", "engine")
    assert one["focus"] is False and two["focus"] is False
    assert one["folder"] == plan["sessions"][0]["cwd"]
    assert one["argv"][:3] == ["pwsh", "-NoExit", "-Command"] and one["argv"][3].startswith("claude -n gallery (Get-Content")
    assert "engine | t2 | Photo" in capsys.readouterr().out


def test_codex_plan_starts_native_cli_in_herdr_and_keeps_claude_default(plan, tmp_path, herdr, monkeypatch):
    fake = herdr()
    plan["sessions"][0]["agent"] = "codex"
    monkeypatch.setattr(fanout, "herdr_sessions", lambda: [])
    path = save(tmp_path, plan)
    assert fanout.main(["write", path, "--shell", "pwsh"]) == 1
    assert fanout.main(["herdr", path, "--shell", "pwsh"]) == 0
    assert fake.made[0][1]["argv"][3].startswith("codex -- (Get-Content")
    assert fake.made[1][1]["argv"][3].startswith("claude -n engine (Get-Content")
    assert fanout.command("gallery", "/it's/a.md", "posix", "codex") == (
        "codex -- \"$(cat '/it'\\''s/a.md')\""
    )


def test_codex_herdr_refuses_live_checkout_overlap(plan, tmp_path, herdr, monkeypatch):
    fake = herdr()
    item = plan["sessions"][0]
    item["agent"] = "codex"
    monkeypatch.setattr(fanout, "herdr_sessions", lambda: [{"name": "old-tab", "cwd": item["cwd"]}])
    assert fanout.main(["herdr", save(tmp_path, plan)]) == 1
    assert not fake.made


def test_codex_verify_matches_herdr_checkout_and_foreground_prompt(plan, tmp_path, monkeypatch, capsys):
    item = plan["sessions"][0]
    item["agent"] = "codex"
    plan["sessions"] = [item]
    monkeypatch.setattr(fanout, "herdr_sessions", lambda: [{
        "name": item["name"], "cwd": item["cwd"], "agent": "codex", "terminal": "t9", "status": "working",
    }])
    argv = ["codex", "--", Path(item["prompt_file"]).read_text(encoding="utf-8")]
    monkeypatch.setattr(fanout, "herdr_json", lambda *args: {"foreground": {"argv": argv}})
    monkeypatch.setattr(fanout, "codex_id", lambda *args: ID)
    path = save(tmp_path, plan)
    assert fanout.main(["verify", path]) == 0
    assert "received the whole prompt" in capsys.readouterr().out
    argv[-1] = "Other prompt"
    assert fanout.main(["verify", path]) == 1


def test_herdr_reuses_a_space_and_gives_an_ungrouped_session_its_own(plan, tmp_path, herdr):
    fake = herdr(space("Photo", "old"), space("engine", machine="vps"))
    plan["sessions"][0]["group"] = "Photo"
    assert fanout.main(["herdr", save(tmp_path, plan), "--shell", "posix"]) == 0
    assert [(c, a.get("space"), a["name"]) for c, a in fake.made] == [
        ("tab.new", "id-Photo", "gallery"), ("space.new", None, "engine")]
    assert fake.made[0][1]["argv"][:2] == ["sh", "-lc"]


def test_herdr_refuses_a_tab_that_is_already_there_and_an_unclear_space(plan, tmp_path, herdr, capsys):
    fake = herdr(space("Tools", "engine"))
    assert fanout.main(["herdr", save(tmp_path, plan)]) == 1 and not fake.made
    assert "engine" in capsys.readouterr().out
    plan["sessions"][0]["group"] = "Photo"
    fake = herdr(space("Photo"), space("Photo"))
    assert fanout.main(["herdr", save(tmp_path, plan)]) == 1 and not fake.made
    assert "two spaces" in capsys.readouterr().out


def test_herdr_checks_the_plan_first_and_stops_at_the_first_error(plan, tmp_path, herdr, capsys):
    fake = herdr()
    fake.fail_at = 1
    assert fanout.main(["herdr", save(tmp_path, plan)]) == 1 and len(fake.made) == 1
    assert fake.colored == ["sp1"]  # the space that was made before the error
    captured = capsys.readouterr()
    assert "gallery | t1" in captured.out and "engine" in captured.err and "synth-mux ls" in captured.err
    Path(plan["sessions"][0]["prompt_file"]).unlink()
    fake = herdr()
    assert fanout.main(["herdr", save(tmp_path, plan)]) == 1 and not fake.made


def test_herdr_app_errors_are_raised(monkeypatch):
    monkeypatch.setattr(fanout.shutil, "which", lambda name: "herdr-app")
    for text, expected in (('{"error": "no space"}', "no space"), ("", "no JSON")):
        done = subprocess.CompletedProcess([], 1, text, "")
        monkeypatch.setattr(fanout.subprocess, "run", lambda *a, done=done, **k: done)
        with pytest.raises(fanout.HerdrError, match=expected):
            fanout.herdr_app("ls")


def test_verify_saves_the_ids_and_saved_prints_how_to_reopen(plan, tmp_path, monkeypatch, capsys):
    live = [{"name": "gallery", "sessionId": ID, "status": "idle"}]
    monkeypatch.setattr(fanout, "running", lambda: live)
    monkeypatch.setattr(fanout, "first_message", lambda *args: "Finish gallery. Start read-only.")
    path = save(tmp_path, plan)
    assert fanout.main(["verify", path]) == 1  # engine has no id yet
    assert "engine | no session id yet" in capsys.readouterr().out
    fanout.main(["verify", path])  # the same again adds nothing
    assert len(fanout.record_file().read_text(encoding="utf-8").splitlines()) == 1
    capsys.readouterr()
    assert fanout.main(["saved"]) == 0
    assert "runs now" in capsys.readouterr().out
    live.clear()
    fanout.main(["saved"])
    line = capsys.readouterr().out
    assert f"gallery | {ID} | {plan['sessions'][0]['cwd']} | claude --resume {ID}" in line


def test_saved_keeps_the_newest_entry_and_skips_a_broken_line():
    fanout.remember("fanout", [{"name": "old", "session_id": ID, "cwd": "/a"}])
    with fanout.record_file().open("a", encoding="utf-8") as record:
        record.write("half a li\n")
    fanout.remember("wrapup", [{"name": "new", "session_id": ID, "cwd": "/a", "log": "/private.md"}])
    (entry,) = fanout.saved()
    assert (entry["name"], entry["source"], entry["agent"]) == ("new", "wrapup", "claude") and "log" not in entry


def test_a_saved_conversation_can_be_reopened(plan, tmp_path, herdr, monkeypatch):
    fake = herdr()
    monkeypatch.setattr(fanout, "conversation", lambda *args: True)
    for item, agent in zip(plan["sessions"], ("claude", "codex")):
        del item["prompt_file"]
        item.update(resume=ID if agent == "claude" else ID.replace("339c", "44ad"), agent=agent)
    monkeypatch.setattr(fanout, "herdr_sessions", lambda: [])
    one, two = (item["resume"] for item in plan["sessions"])
    assert fanout.main(["herdr", save(tmp_path, plan), "--shell", "pwsh"]) == 0
    assert [made["argv"][3] for _, made in fake.made] == [f"claude --resume {one}", f"codex resume {two}"]


def test_a_conversation_that_runs_is_never_opened_twice(plan, tmp_path, herdr, monkeypatch, capsys):
    fake = herdr()
    monkeypatch.setattr(fanout, "conversation", lambda *args: True)
    item = {"name": "gallery", "cwd": plan["sessions"][0]["cwd"], "resume": ID}
    live = [{"name": "x", "sessionId": ID, "cwd": item["cwd"], "status": "idle"}]
    assert "already runs" in errors({"name": "back", "sessions": [item]}, live=live)
    assert "in the plan twice" in errors({"name": "back", "sessions": [item, {**item, "name": "again"}]})
    monkeypatch.setattr(fanout, "running", lambda: live)
    assert fanout.main(["herdr", save(tmp_path, {"name": "back", "sessions": [item]})]) == 0
    assert not fake.made and "skipped: gallery" in capsys.readouterr().out


@pytest.mark.parametrize("change, words", [
    ({"resume": "latest; rm x"}, "full session id"), ({"resume": ID, "prompt_file": "/a.md"}, "without a"),
    ({"resume": ID}, "no saved conversation"),
])
def test_a_bad_resume_entry_is_refused(plan, monkeypatch, change, words):
    monkeypatch.setattr(fanout, "conversation", lambda *args: False)
    item = {"name": "gallery", "cwd": plan["sessions"][0]["cwd"], **change}
    assert words in errors({"name": "back", "sessions": [item]})


def test_codex_id_needs_the_same_folder_and_prompt(tmp_path):
    day = tmp_path / "2026" / "12" / "22"
    day.mkdir(parents=True)
    lines = [{"payload": {"id": ID, "cwd": str(tmp_path)}}, {"payload": {"role": "developer", "content": [{"text": "Do it"}]}},
             {"payload": {"role": "user", "content": [{"text": "Do  it\n"}]}}]
    (day / f"rollout-2026-12-22T10-00-00-{ID}.jsonl").write_text("\n".join(map(json.dumps, lines)), encoding="utf-8")
    assert fanout.codex_id(str(tmp_path), "Do it", tmp_path) == ID
    assert fanout.codex_id(str(tmp_path), "Other", tmp_path) is None
    assert fanout.codex_id(str(day), "Do it", tmp_path) is None


def test_the_window_can_be_synth_mux(monkeypatch):
    closed = set()

    def answer(program, install, *args):
        if program in closed:
            raise fanout.HerdrError("no window")
        return {"by": program, "args": args}

    monkeypatch.setattr(fanout, "herdr_json", answer)
    assert fanout.herdr_app("do", "x") == {"by": "synth-mux", "args": ("do", "x")}  # also when both are open
    closed.add("synth-mux")
    assert fanout.herdr_app("do", "x")["by"] == "herdr-app"


def test_a_known_id_without_a_folder_changes_nothing():
    fanout.remember("fanout", [{"name": "old", "session_id": ID, "cwd": "/a"}])
    fanout.remember("wrapup", [{"session_id": ID}])
    assert [entry["cwd"] for entry in fanout.saved()] == ["/a"]
