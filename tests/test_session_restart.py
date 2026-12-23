"""session-restart: a session is touched only when finished, and every key is preceded by a check of the screen."""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("session_restart", ROOT / ".claude/skills/session-restart/scripts/restart.py")
restart = importlib.util.module_from_spec(spec)
sys.modules["session_restart"] = restart
spec.loader.exec_module(restart)
watch = restart.watch

ID = "11111111-2222-3333-4444-555555555555"
RULE = "─" * 80
SHELL = {"argv": ["pwsh.exe", "-NoExit", "-Command", "claude"], "name": "pwsh.exe", "pid": 50, "cwd": "C:\\src\\app"}


class Fake:
    """One Herdr terminal with a shell and Claude in it, driven by the keys the script presses."""

    def __init__(self, folder: Path) -> None:
        self.folder, self.now, self.pid, self.running = folder, 1000.0, 100, True
        self.state, self.changed, self.draft, self.suggestion = "idle", 900, "", ""
        self.tasks, self.records, self.dialog = [], {}, False
        self.command = f"claude --resume {ID}"  # what Claude prints when it ends
        self.line, self.output, self.keys, self.resumes = "", [], [], True
        self.on_key, self.shell, self.after_resume = None, dict(SHELL), "idle"
        self.write()

    def write(self) -> None:
        for path in self.folder.glob("*.json"):
            path.write_text("{}", encoding="utf-8")
        if self.running:
            item = {"pid": self.pid, "sessionId": ID, "cwd": "C:\\src\\app", "name": "worker", "status": self.state,
                    "statusUpdatedAt": int(self.changed * 1000), "kind": "interactive", "entrypoint": "cli",
                    "version": "2.0" if self.pid > 100 else "1.0"}
            (self.folder / f"{self.pid}.json").write_text(json.dumps(item), encoding="utf-8")

    def set_state(self, state: str) -> None:
        self.state, self.changed = state, self.now
        self.write()

    def text(self) -> str:
        if not self.running:
            return "\n".join([*self.output, f"PS C:\\src\\app> {self.line}".rstrip()])
        if self.dialog:
            return "\n".join(["● done", "▔" * 80, "  Background work is running", "",
                              "  The following will stop when you exit:", *(f"  {t}" for t in self.tasks), "",
                              "  ❯ 1. Exit and stop tasks", "    2. Move to background and exit", "    3. Stay"])
        return "\n".join(["❯ earlier prompt", "● done", RULE, f"❯ {self.draft or self.suggestion}", RULE,
                          "  Opus · app", "  ⏵⏵ auto mode on (shift+tab to cycle)"])

    def end(self) -> None:
        self.running, self.dialog, self.draft = False, False, ""
        self.output += ["Resume this session with:", self.command]

    def press(self, _terminal: str, *keys: str) -> None:
        for key in keys:
            self.keys.append(key)
            char = " " if key == "space" else key
            if self.dialog:
                self.dialog = False
                if key == "enter":
                    self.end()
            elif key == "enter" and self.running and self.draft == "/exit":
                self.draft = ""
                if self.tasks:
                    self.dialog = True
                else:
                    self.end()
            elif key == "enter" and not self.running:
                resumed, self.line = self.line.startswith("claude ") and self.resumes, ""
                if resumed:
                    self.output = []
                    self.running, self.pid = True, self.pid + 1
                    self.state, self.changed = self.after_resume, self.now
            elif self.running:
                self.draft = self.draft[:-1] if key == "backspace" else self.draft + char
            else:
                self.line = self.line[:-1] if key == "backspace" else self.line + char
            self.write()
            if self.on_key:
                self.on_key(key)

    def herdr(self, program: str, *args: str) -> dict:
        assert program == "hc"
        if args[0] == "read":
            return {"text": self.text()}
        if args[0] == "ls":
            return {"terminals": [{"address": "t1"}]}
        return {"address": "t1", "pid": 50, "foreground": self.shell, "records": self.records, "labels": {"where": "app / worker"},
                "status": {"app": "claude-code", "state": "idle"} if self.running else None}


@pytest.fixture
def fake(tmp_path, monkeypatch):
    sessions, projects = tmp_path / "sessions", tmp_path / "projects"
    sessions.mkdir()
    projects.mkdir()
    fake = Fake(sessions)
    fake.projects, fake.tmp = projects, tmp_path
    transcript = restart.transcript(ID, "C:\\src\\app", projects)
    transcript.parent.mkdir()
    transcript.write_text("{}", encoding="utf-8")
    original = restart.transcript
    monkeypatch.setattr(restart, "transcript", lambda who, cwd: original(who, cwd, projects))
    monkeypatch.setattr(restart, "press", fake.press)
    monkeypatch.setattr(watch, "herdr", fake.herdr)
    monkeypatch.setattr(watch, "alive", lambda pid, started=None: fake.running and pid == fake.pid)
    monkeypatch.setattr(watch, "parents", lambda: {fake.pid: 50, 50: 1})
    monkeypatch.setattr(watch, "idle_seconds", lambda: 60.0)
    monkeypatch.setattr(watch.time, "time", lambda: fake.now)
    monkeypatch.setattr(restart.time, "monotonic", lambda: fake.now)

    def sleep(seconds):
        fake.now += seconds
    monkeypatch.setattr(restart.time, "sleep", sleep)
    return fake


def go(fake, *args):
    return restart.main(["--sessions-dir", str(fake.folder), "--record-dir", str(fake.tmp / "rec"), "--timeout", "300",
                         *(args or ("--restart", "worker")), "--apply"])


def record(fake):
    return json.loads(next((fake.tmp / "rec").glob("restart-*.json")).read_text(encoding="utf-8"))[0]


def typed(fake):
    return "".join(" " if k == "space" else k if len(k) == 1 else f"<{k}>" for k in fake.keys)


def test_restart_brings_the_same_session_back_in_a_new_process(fake, capsys):
    assert go(fake) == 0
    assert typed(fake) == f"/exit<enter><enter>claude --resume {ID}<enter>"
    out = capsys.readouterr().out
    assert "restarted: pid 100 -> 101, Claude Code 1.0 -> 2.0" in out and "permission mode" not in out
    assert record(fake)["outcome"].startswith("restarted") and record(fake)["resume"] == f"claude --resume {ID}"


def test_close_types_nothing_after_the_session_ended(fake, capsys):
    assert go(fake, "--close", "worker") == 0
    assert typed(fake) == "/exit<enter>" and not fake.running
    assert f"reopen with: claude --resume {ID}" in capsys.readouterr().out


def test_dry_run_is_the_default_and_presses_nothing(fake, capsys):
    assert restart.main(["--sessions-dir", str(fake.folder), "--restart", "worker"]) == 0
    assert fake.keys == [] and "nothing was typed" in capsys.readouterr().out
    assert not (fake.tmp / "rec").exists()


@pytest.mark.parametrize("state", ["busy", "shell", "waiting"])
def test_an_unfinished_session_is_never_touched(fake, state):
    fake.set_state(state)
    assert go(fake) == 3
    assert fake.keys == [] and fake.running


def test_it_waits_until_the_turn_ended_and_stayed_ended(fake, monkeypatch):
    fake.set_state("busy")
    seen = []

    def sleep(seconds):
        fake.now += seconds
        if fake.state == "busy" and fake.now > 1050:
            fake.set_state("idle")
            seen.append(fake.now)
    monkeypatch.setattr(restart.time, "sleep", sleep)
    fake.on_key = lambda key: seen.append(fake.now)
    assert go(fake) == 0
    assert seen[1] - seen[0] >= 30


def test_no_key_while_the_user_is_active(fake, monkeypatch):
    monkeypatch.setattr(watch, "idle_seconds", lambda: 2.0)
    assert go(fake) == 3 and fake.keys == []
    monkeypatch.setattr(watch, "idle_seconds", lambda: None)
    assert go(fake) == 3 and fake.keys == []


def test_a_draft_is_put_back_and_the_session_stays_open(fake, capsys):
    fake.draft = "do not lose this"
    assert go(fake) == 4
    assert fake.draft == "do not lose this" and fake.running and typed(fake) == "/<backspace>"
    assert "it is as it was" in capsys.readouterr().out


def test_a_suggestion_is_not_a_draft(fake):
    fake.suggestion = "run the tests"
    original = fake.press

    def press(terminal, *keys):
        fake.suggestion = ""
        original(terminal, *keys)
    restart.press = press  # the fixture's monkeypatch restores it
    assert go(fake) == 0


def test_a_session_that_starts_to_work_before_enter_is_waited_for_again(fake, capsys):
    def on_key(key):
        if key == "t" and typed(fake) == "/exit":
            fake.set_state("busy")
        if typed(fake) == "/exit" + "<backspace>" * 5:
            fake.set_state("idle")
    fake.on_key = on_key
    assert go(fake) == 0
    assert typed(fake).startswith("/exit" + "<backspace>" * 5 + "/exit<enter><enter>claude")
    assert "works again, waiting" in capsys.readouterr().out


def test_background_work_needs_a_named_task(fake, capsys):
    fake.tasks = ["shell · npm run dev", "shell · python watch_next.py"]
    fake.set_state("shell")
    fake.now += 60
    assert go(fake, "--restart", "worker", "--stop-task", "worker=watch_next.py") == 4
    assert fake.running and typed(fake) == "/exit<enter><esc>" and not fake.dialog
    assert "npm run dev" in capsys.readouterr().out


def test_named_background_work_is_stopped(fake, capsys):
    fake.tasks = ["shell · python watch_next.py"]
    fake.set_state("shell")
    fake.now += 60
    assert go(fake, "--restart", "worker", "--stop-task", "worker=watch_next.py") == 0
    assert typed(fake).startswith("/exit<enter><enter><enter>claude")
    assert "stopped: shell · python watch_next.py" in capsys.readouterr().out


@pytest.mark.parametrize("titles, code", [
    (["python -I 'C:/long/folder/watch_next.py' 7000"], 0),
    (["python -I 'C:/long/folder/deploy.py'"], 4),
    (["python -I 'C:/long/folder/watch_next.py'", "python -I 'C:/long/folder/deploy.py'"], 4),  # either could be meant
    ([], 4),
])
def test_a_shortened_task_is_matched_by_its_full_command(fake, titles, code):
    fake.tasks = ["shell · python -I 'C:/long/fold…"]
    fake.records = {str(i): {"title": title} for i, title in enumerate(titles)}
    fake.set_state("shell")
    fake.now += 60
    assert go(fake, "--restart", "worker", "--stop-task", "worker=watch_next.py") == code


@pytest.mark.parametrize("command", [
    f"claude --dangerously-skip-permissions --resume {ID}",
    f"claude --permission-mode bypassPermissions --resume {ID}",
    f"claude --mcp-config x.json --resume {ID}",
    f"claude --model a;b --resume {ID}",
    "claude --resume 99999999-0000-0000-0000-000000000000",
])
def test_an_unexpected_resume_command_is_not_typed(fake, capsys, command):
    fake.command = command
    assert go(fake) == 1
    assert typed(fake) == "/exit<enter><enter>" and not fake.running
    captured = capsys.readouterr()
    assert "STOPPED" in captured.out and "To reopen it, in C:\\src\\app: claude " in captured.err


def test_known_options_are_repeated(fake):
    fake.command = f"claude --model opus --permission-mode plan --resume {ID}"
    assert go(fake) == 0
    assert typed(fake).endswith(f"{fake.command}<enter>")


def test_a_session_that_does_not_come_back_stops_the_run(fake, capsys):
    fake.resumes = False
    assert go(fake) == 1
    assert "isn't running" in capsys.readouterr().out and record(fake)["resume"] == f"claude --resume {ID}"


def test_nothing_is_typed_while_the_last_lines_are_still_drawn(fake, monkeypatch):
    drawing = iter(range(6))
    original = fake.herdr

    def herdr(program, *args):
        answer = original(program, *args)
        if args[0] == "read" and not fake.running and not fake.line:
            left = next(drawing, None)
            if left is not None:
                answer["text"] = f"still drawing {left}\n" + answer["text"]
        return answer
    monkeypatch.setattr(watch, "herdr", herdr)
    fake.on_key = lambda key: key != "c" or fake.running or drawn.append(next(drawing, None))
    drawn = []
    assert go(fake) == 0
    assert drawn[0] is None  # every changing screen had been read before the first letter


def test_a_question_after_the_restart_is_reported(fake, capsys):
    fake.after_resume = "waiting"
    assert go(fake) == 0
    assert "it asks something" in capsys.readouterr().out


@pytest.mark.parametrize("change, reason", [
    (lambda f: f.shell.update(argv=["pwsh", "-Command", "claude"]), "terminal ends with Claude"),
    (lambda f: f.shell.update(pid=51), "not started by the shell"),
    (lambda f: f.shell.update(cwd="C:\\src\\other"), "resuming there would fail"),
])
def test_a_terminal_that_cannot_take_the_command_is_refused_before_any_key(fake, capsys, change, reason):
    change(fake)
    assert go(fake) == 4
    assert fake.keys == [] and reason in capsys.readouterr().err


def test_the_session_the_script_runs_in_is_refused(fake, monkeypatch, capsys):
    monkeypatch.setattr(restart.os, "getpid", lambda: 200)
    monkeypatch.setattr(watch, "parents", lambda: {200: 100, 100: 50, 50: 1})
    assert go(fake) == 4 and fake.keys == []
    assert "runs inside it" in capsys.readouterr().err


@pytest.mark.parametrize("args", [
    [], ["--restart", "nobody"], ["--restart", "worker", "--close", "worker"], ["--restart", "worker", "--stop-task", "worker=x"],
])
def test_wrong_usage(fake, args):
    try:
        code = restart.main(["--sessions-dir", str(fake.folder), *args])
    except SystemExit as stop:
        code = stop.code
    assert code == 2 and fake.keys == []


def test_wrapped_lines_are_read():
    lines = ["Resume this session with:", "claude --model opus --resume", ID, "PS C:\\src> claude --model opus --resume", ID]
    command = f"claude --model opus --resume {ID}"
    assert restart.resume_command(lines[:4], ID) == command
    assert restart.typed(lines, "PS C:\\src>", command)
    assert not restart.typed([*lines, "x"], "PS C:\\src>", command)


@pytest.mark.parametrize("argv, stays", [
    (["pwsh", "-NoExit", "-Command", "claude"], True), (["pwsh"], True), (["bash", "-l"], True),
    (["sh", "-lc", "claude"], False), (["pwsh", "-Command", "claude"], False), (["claude.exe"], False),
])
def test_shell_stays(argv, stays):
    assert restart.shell_stays({"argv": argv, "name": argv[0]}) is stays


def test_the_script_can_only_press_keys():
    source = (ROOT / ".claude/skills/session-restart/scripts/restart.py").read_text(encoding="utf-8")
    assert source.count("subprocess.run(") == 1 and '[path, "keys", terminal' in source
    assert '"kill"' not in source and '"send"' not in source
