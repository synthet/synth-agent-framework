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
OTHER = "99999999-2222-3333-4444-555555555555"
KEYS = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789/-.[] "  # capitals are pressed as small letters
RULE = "─" * 80
SHELL = {"argv": ["pwsh.exe", "-NoExit", "-Command", "claude"], "name": "pwsh.exe", "pid": 50, "cwd": "C:\\src\\app"}


class Fake:
    """One Herdr terminal with a shell and Claude in it, driven by the keys the script presses."""

    def __init__(self, folder: Path, address: str = "t1", name: str = "worker", who: str = ID, pid: int = 100) -> None:
        self.address, self.name, self.id, self.first = address, name, who, pid
        self.folder, self.now, self.pid, self.running = folder, 1000.0, pid, True
        self.state, self.changed, self.draft, self.suggestion = "idle", 900, "", ""
        self.tasks, self.records, self.dialog = [], {}, False
        self.command = f"claude --resume {who}"  # what Claude prints when it ends
        self.line, self.output, self.keys, self.resumes = "", [], [], True
        self.on_key, self.shell, self.after_resume = None, {**SHELL, "pid": pid // 2}, "idle"
        self.front = self.root = self.above = None  # what Herdr reports, when that isn't the shell that started Claude
        self.claude = ["claude.exe", "-n", name]
        self.projects = self.tmp = folder
        self.write()

    def write(self) -> None:
        for pid in range(self.first, self.pid + 1):
            (self.folder / f"{pid}.json").write_text("{}", encoding="utf-8")
        if self.running:
            item = {"pid": self.pid, "sessionId": self.id, "cwd": "C:\\src\\app", "name": self.name, "status": self.state,
                    "statusUpdatedAt": int(self.changed * 1000), "kind": "interactive", "entrypoint": "cli",
                    "version": "2.0" if self.pid > self.first else "1.0"}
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
            if len(key) == 1 and key not in KEYS:  # what "hc keys" answers
                raise watch.HerdrError(f"unknown key {key!r}")
            char = " " if key == "space" else key[-1].upper() if key.startswith("shift+") else key.lower()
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
        return {"address": self.address, "pid": self.root or self.first // 2, "foreground": self.front or self.shell,
                "records": self.records, "labels": {"where": "app / worker"},
                "status": {"app": "claude-code", "state": "idle"} if self.running else None}


@pytest.fixture
def fake(tmp_path, monkeypatch):
    sessions, projects = tmp_path / "sessions", tmp_path / "projects"
    sessions.mkdir()
    projects.mkdir()
    fake = Fake(sessions)
    fake.projects, fake.tmp, fake.all = projects, tmp_path, [fake]
    for who in (ID, OTHER):
        transcript = restart.transcript(who, "C:\\src\\app", projects)
        transcript.parent.mkdir(exist_ok=True)
        transcript.write_text("{}", encoding="utf-8")

    def at(address):
        return next(one for one in fake.all if one.address == address)

    def herdr(program, *args):
        if args[0] == "ls":
            return {"terminals": [{"address": one.address} for one in fake.all]}
        return at(args[1]).herdr(program, *args)
    monkeypatch.delenv("HC_TERMINAL_ID", raising=False)
    original = restart.transcript
    monkeypatch.setattr(restart, "transcript", lambda who, cwd: original(who, cwd, projects))
    monkeypatch.setattr(restart, "press", lambda terminal, *keys: at(terminal).press(terminal, *keys))
    monkeypatch.setattr(watch, "herdr", herdr)
    monkeypatch.setattr(watch, "alive", lambda pid, started=None: any(o.running and pid == o.pid for o in fake.all))
    monkeypatch.setattr(watch, "parents", lambda: {child: parent for one in fake.all for child, parent in (
        (one.pid, one.first // 2), *((one.above or {}).items()))})
    monkeypatch.setattr(watch, "arguments", lambda pid: next(
        (argv for one in fake.all for own, argv in ((one.pid, one.claude), (one.first // 2, one.shell["argv"])) if own == pid), None))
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


def second(fake, **changes):
    other = Fake(fake.folder, "t2", "helper", OTHER, 300)
    for key, value in changes.items():
        setattr(other, key, value)
    other.write()
    fake.all.append(other)
    return other


def record(fake):
    return json.loads(next((fake.tmp / "rec").glob("restart-*.json")).read_text(encoding="utf-8"))[0]


def typed(fake):
    return "".join(" " if k == "space" else k if len(k) == 1 else f"<{k}>" for k in fake.keys)


def test_restart_brings_the_same_session_back_in_a_new_process(fake, capsys):
    assert go(fake) == 0
    assert typed(fake) == f"/exit<enter>claude --resume {ID}<enter>"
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
    assert typed(fake).startswith("/exit" + "<backspace>" * 5 + "/exit<enter>claude")
    assert "in use again, waiting" in capsys.readouterr().out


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
    assert typed(fake).startswith("/exit<enter><enter>claude")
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
    f"claude --agent my_agent --resume {ID}",
    f"claude --agent pack:reviewer --resume {ID}",
    "claude --resume 99999999-0000-0000-0000-000000000000",
])
def test_an_unexpected_resume_command_is_not_typed(fake, capsys, command):
    fake.command = command
    assert go(fake) == 1
    assert typed(fake) == "/exit<enter>" and not fake.running
    captured = capsys.readouterr()
    assert "STOPPED" in captured.out and "worker is closed. To reopen it, in C:\\src\\app: claude " in captured.err


def test_known_options_are_repeated(fake):
    fake.command = f"claude --model opus --permission-mode acceptEdits --resume {ID}"
    assert go(fake) == 0
    assert "accept<shift+e>dits" in typed(fake)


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
    monkeypatch.setattr(fake, "herdr", herdr)
    fake.on_key = lambda key: key != "c" or fake.running or drawn.append(next(drawing, None))
    drawn = []
    assert go(fake) == 0
    assert drawn[0] is None  # every changing screen had been read before the first letter


def test_a_question_after_the_restart_is_reported(fake, capsys):
    fake.after_resume = "waiting"
    assert go(fake) == 0
    assert "it asks something" in capsys.readouterr().out


def typed_at_the_prompt(fake):
    """Claude was typed in an open shell: Herdr reports Claude itself as the program in front."""
    fake.shell["argv"] = ["pwsh.exe", "-NoExit", "-Command", "function prompt {'> '}"]
    fake.front = {"argv": fake.claude, "name": "claude.exe", "pid": fake.pid, "cwd": "C:\\src\\app"}


def behind_more_shells(fake):
    """The tab's start command runs through sh and bash: Herdr reports the first shell, and the last one started Claude."""
    fake.root, fake.above = 40, {fake.pid // 2: 45, 45: 40}
    fake.front = {"argv": ["sh", "-c", "bash -lic pwsh"], "name": "sh.exe", "pid": 40, "cwd": "C:\\src"}


@pytest.mark.parametrize("arrange", [typed_at_the_prompt, behind_more_shells])
@pytest.mark.parametrize("action, code", [("--restart", 101), ("--close", 100)])
def test_the_shell_is_the_one_that_started_claude_whatever_herdr_reports(fake, capsys, arrange, action, code):
    arrange(fake)
    assert go(fake, action, "worker") == 0
    assert fake.pid == code and fake.running is (action == "--restart")
    assert "refused" not in capsys.readouterr().err


@pytest.mark.parametrize("change, reason", [
    (lambda f: f.shell.update(argv=["pwsh", "-Command", "claude"]), "terminal ends with Claude"),
    (lambda f: f.claude.extend(["--mcp-config", "x.json"]), "started with --mcp-config"),
    (lambda f: f.claude.append("--dangerously-skip-permissions"), "only the user"),
    (lambda f: setattr(f, "claude", None), "how it was started"),
    (lambda f: (typed_at_the_prompt(f), f.shell.update(argv=None)), "how it was started"),
    (lambda f: (typed_at_the_prompt(f), f.shell.update(argv=["bash", "start.sh"])), "terminal ends with Claude"),
    (lambda f: (behind_more_shells(f), f.shell.update(argv=["bash", "-lic", "claude"])), "terminal ends with Claude"),
    (lambda f: setattr(f, "root", f.pid), "terminal ends with Claude"),
    (lambda f: f.shell.update(cwd="C:\\src\\other"), "resuming there would fail"),
    (lambda f: f.shell.update(cwd="C:\\src\\c#"), "prompt sign"),
    (lambda f: f.shell.update(argv=["pwsh", "-NoExit", "-Command", "claude --dangerously-skip-permissions"]), "only the user"),
    (lambda f: f.shell.update(argv=["pwsh", "-NoExit", "-Command", "claude --model opus[1m]"]), "only the user"),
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
    (["bash", "start.sh"], False), (["pwsh", "start.ps1"], False), (["bash", "-lic", "claude"], False),
    (["pwsh", "-comm", "claude"], False), (["pwsh", "-NoProfile", "-NoLogo"], True),
    (["sh", "-lc", "claude"], False), (["pwsh", "-Command", "claude"], False), (["claude.exe"], False),
])
def test_shell_stays(argv, stays):
    assert restart.shell_stays({"argv": argv, "name": argv[0]}) is stays


def test_the_script_can_only_press_keys():
    source = (ROOT / ".claude/skills/session-restart/scripts/restart.py").read_text(encoding="utf-8")
    assert source.count("subprocess.run(") == 1 and '[path, "keys", terminal' in source
    assert '"kill"' not in source and '"send"' not in source


# --- Nothing is entered that the script did not check just before ----------------------------------------------------


def user_types(fake, monkeypatch, when, text):
    """At a moment the script can't see coming, the user types into this terminal and stops a little later."""
    idle = {"since": 0.0}
    monkeypatch.setattr(watch, "idle_seconds", lambda: fake.now - idle["since"])

    def on_key(_key):
        if idle["since"] == 0.0 and when(fake):
            idle["since"] = fake.now
            if fake.running:
                fake.draft += text
            else:
                fake.line += text
    fake.on_key = on_key


def test_text_added_to_exit_is_never_entered(fake, monkeypatch, capsys):
    user_types(fake, monkeypatch, lambda f: f.draft == "/exit", " wait, first fix the")
    assert go(fake) == 4
    assert fake.running and fake.draft == "/exit wait, first fix the" and "enter" not in fake.keys
    assert "check it" in capsys.readouterr().out


@pytest.mark.parametrize("when", [lambda f: f.draft == "/exit", lambda f: f.line == f"claude --resume {ID}"])
def test_enter_waits_until_nobody_types(fake, monkeypatch, when):
    used, entered = [], []
    monkeypatch.setattr(watch, "idle_seconds", lambda: fake.now - (used[0] if used else 0.0))

    def on_key(key):
        if key == "enter":
            entered.append(fake.now)
        elif not used and when(fake):
            used.append(fake.now)  # a key somewhere on this PC, not in this terminal
    fake.on_key = on_key
    assert go(fake) == 0
    assert next(at for at in entered if at >= used[0]) - used[0] >= restart.QUIET


def test_a_command_the_user_typed_in_the_shell_is_never_entered(fake, monkeypatch, capsys):
    user_types(fake, monkeypatch, lambda f: not f.running, "Remove-Item C:/src/app/out -Recurse")
    assert go(fake) == 1
    assert typed(fake) == "/exit<enter>" and fake.line == "Remove-Item C:/src/app/out -Recurse"
    assert "worker is closed. To reopen it" in capsys.readouterr().err


def test_text_added_to_the_resume_command_is_never_entered(fake, monkeypatch):
    user_types(fake, monkeypatch, lambda f: f.line == f"claude --resume {ID}", " --fork-session")
    assert go(fake) == 1
    assert fake.keys.count("enter") == 1 and not fake.running


@pytest.mark.parametrize("line, prompt", [
    ("PS C:\\src>", True), ("user@host:~/src$", True), ("❯", True), ("PS C:\\src> del a.txt #", False),
    ("PS C:\\src> echo >", False), ("Resume this session with:", False), ("", False),
])
def test_only_an_empty_prompt_counts(line, prompt):
    assert (restart.prompt_line(["output", line, ""]) is not None) is prompt or not line


# --- Reports and several sessions --------------------------------------------------------------------------------------


def test_a_session_that_still_runs_is_never_called_closed(fake, monkeypatch, capsys):
    monkeypatch.setattr(fake, "end", lambda: monkeypatch.setattr(fake, "text", lambda: "  A dialog\n  ❯ 1. Yes"))
    assert go(fake) == 1
    captured = capsys.readouterr()
    assert "worker still runs: look at its tab, t1" in captured.err and "reopen" not in captured.err


def test_the_others_go_on_after_a_refusal_and_a_draft(fake, capsys):
    other = second(fake, draft="mine")
    assert go(fake, "--restart", "helper", "--restart", "worker") == 4
    assert other.draft == "mine" and other.running and fake.pid == 101
    other.shell["argv"] = ["pwsh", "-Command", "claude"]
    other.keys.clear()
    fake.now += 60
    assert go(fake, "--restart", "helper", "--restart", "worker") == 4
    assert other.keys == [] and fake.pid == 102


def test_a_herdr_error_before_the_first_key_leaves_only_that_session(fake, monkeypatch, capsys):
    other, calls, original = second(fake), [], restart.inspect

    def inspect(who, action, folder):
        calls.append(who)
        if who == OTHER and calls.count(OTHER) == 2:  # the first look is the one before the run
            raise watch.HerdrError("hc ls: no answer")
        return original(who, action, folder)
    monkeypatch.setattr(restart, "inspect", inspect)
    assert go(fake, "--restart", "helper", "--restart", "worker") == 4
    assert fake.pid == 101 and other.keys == [] and other.running
    captured = capsys.readouterr()
    assert "helper | left open: hc ls: no answer" in captured.out and "reopen" not in captured.err


def test_a_session_the_user_closed_meanwhile_is_reported(fake, capsys):
    other = second(fake, state="busy")
    fake.on_key = lambda key: other.running and (other.end(), other.write())
    assert go(fake, "--close", "worker", "--close", "helper") == 0
    assert f"helper | it had already ended; reopen with: claude --resume {OTHER}" in capsys.readouterr().out


def test_a_shortened_task_that_herdr_does_not_know_is_not_stopped():
    records = {"a": {"title": "python -I long/watch_next.py"}}
    tasks = ["shell · python -I long…", "shell · python -I long…"]
    assert restart.named(tasks[:1], records, ["watch_next.py"])
    assert not restart.named(tasks, records, ["watch_next.py"])


def test_a_record_that_cannot_be_updated_does_not_hide_the_result(fake, monkeypatch, capsys):
    original, saved = restart.save, []

    def save(path, items):
        if saved:
            raise PermissionError("locked")
        saved.append(original(path, items) or True)
    monkeypatch.setattr(restart, "save", save)
    assert go(fake, "--close", "worker") == 0
    captured = capsys.readouterr()
    assert "reopen with" in captured.out and "wasn't updated" in captured.err


def test_the_own_terminal_is_refused_without_a_parent_chain(fake, monkeypatch, capsys):
    monkeypatch.setenv("HC_TERMINAL_ID", "t1")
    assert go(fake) == 4 and fake.keys == []
    assert "runs inside it" in capsys.readouterr().err


# --- The user acts in the tab while the script waits ------------------------------------------------------------------


def busy_keyboard(fake, monkeypatch, when, act):
    """From one moment on the keyboard is in use, and the user does something in the tab; the pause comes much later."""
    since = []
    monkeypatch.setattr(watch, "idle_seconds", lambda: 60.0 if not since or fake.now > since[0] + 600 else 0.0)

    def sleep(seconds):
        fake.now += seconds
        if not since and when(fake):
            since.append(fake.now)
            act(fake)
            fake.write()
    monkeypatch.setattr(restart.time, "sleep", sleep)
    return since


def user_reopens(fake):
    fake.output, fake.line, fake.running, fake.pid = [], "", True, fake.pid + 1
    fake.state, fake.changed = "idle", fake.now


@pytest.mark.parametrize("when", [lambda f: not f.running, lambda f: f.line == f"claude --resume {ID}"])
def test_a_session_the_user_reopened_counts_and_the_run_goes_on(fake, monkeypatch, capsys, when):
    since = busy_keyboard(fake, monkeypatch, when, user_reopens)
    monkeypatch.setattr(fake, "press", (lambda original: lambda t, *k: original(t, *k) or restart.time.sleep(0))(fake.press))
    assert go(fake) == 0
    assert fake.now - since[0] < 60 and fake.keys.count("enter") == 1
    assert "restarted: pid 100 -> 101" in capsys.readouterr().out


def user_exits(fake):
    fake.end()


def user_stays(fake):
    fake.dialog = False


def one_task_ends(fake):
    fake.tasks = fake.tasks[:1]


@pytest.mark.parametrize("act, code, text", [
    (user_exits, 0, "closed"), (user_stays, 4, "its exit dialog was closed in the tab"), (one_task_ends, 0, "closed"),
])
def test_the_user_answers_the_exit_dialog(fake, monkeypatch, capsys, act, code, text):
    fake.tasks = ["shell · python watch_next.py", "shell · python watch_next.py --again"]
    fake.set_state("shell")
    fake.now += 60
    looks = iter(range(3))  # the script has seen the dialog before the user answers it
    since = busy_keyboard(fake, monkeypatch, lambda f: f.dialog and next(looks, None) is None, act)
    monkeypatch.setattr(watch, "idle_seconds", lambda: 60.0 if since and fake.now > since[0] + 600 else 0.0 if fake.dialog else 60.0)
    monkeypatch.setattr(fake, "press", (lambda original: lambda t, *k: original(t, *k) or restart.time.sleep(0))(fake.press))
    assert go(fake, "--close", "worker", "--stop-task", "worker=watch_next.py") == code
    assert text in capsys.readouterr().out
    assert fake.now - since[0] < (700 if act is one_task_ends else 60)


@pytest.mark.parametrize("command, option", [
    ("claude --mcp-config x.json", "--mcp-config"), ("claude --add-dir ../lib", "--add-dir"),
    ("claude --agent my_agent", "--agent my_agent"), ("& 'claude' '--mcp-config' 'x.json'", "--mcp-config"),
    ("& 'claude' --add-dir=../lib", "--add-dir"), ("claude -n w 'do it' --mcp-config x.json", "--mcp-config"),
    ("claude -n w (Get-Content -Raw x.md) --add-dir ../lib", "--add-dir"), ("C:\\bin\\claude.exe --ide", "--ide"), ("claude -n worker --model opus 'read --help'", None),
    ("claude -n worker (Get-Content -Raw -LiteralPath 'C:/x.md')", None), ("& 'claude'", None),
])
def test_start_options_that_cannot_be_repeated(command, option):
    assert restart.not_repeatable(["pwsh", "-NoExit", "-Command", command]) == option


@pytest.mark.parametrize("command, option", [
    ("claude --model claude-opus-4-5@20251101", "--model claude-opus-4-5@20251101"),
    ("claude --model vendor/some-model", "--model vendor/some-model"),
    ("claude --model='opus[1m]'", "--model"),
    ("claude --permission-mode bypassPermissions", "--permission-mode bypassPermissions"),
    ("cd C:/x;claude --mcp-config x.json", "--mcp-config"),
    ("if(1){claude --mcp-config x.json}", "--mcp-config"),
    ("(claude --mcp-config x.json)", "--mcp-config"),
    ("cd C:/src/claude; claude --mcp-config x.json", "--mcp-config"),
    ("& 'C:/npm/claude.cmd' --mcp-config x.json", "--mcp-config"),
    ("& 'C:/my tools/claude.ps1' --mcp-config x.json", "--mcp-config"),
])
def test_a_session_that_could_not_be_reopened_gets_no_key_and_the_next_is_restarted(fake, capsys, command, option):
    fake.shell["argv"] = ["pwsh", "-NoExit", "-Command", command]
    other = second(fake)
    assert go(fake, "--restart", "worker", "--restart", "helper") == 4
    assert fake.keys == [] and fake.running and other.pid == 301
    assert f"started with {option}, which only the user may repeat" in capsys.readouterr().err


@pytest.mark.parametrize("command", [
    "claude -n w (Get-Content (Join-Path a b) -Raw)", "claude --resume 'my long name' --model opus", "claude; ls --all",
    "claude --model=claude-opus-5-6 --permission-mode acceptEdits", "claude --continue | Tee-Object -FilePath x",
])
def test_start_commands_that_can_be_repeated(command):
    assert restart.not_repeatable(["pwsh", "-NoExit", "-Command", command]) is None


def test_a_session_that_comes_back_in_another_terminal_stops_the_run(fake, monkeypatch, capsys):
    second(fake)
    monkeypatch.setattr(watch, "parents", lambda: {100: 50, 101: 150})
    assert go(fake) == 1
    captured = capsys.readouterr()
    assert "not in the same terminal" in captured.out and "worker still runs: look at its tab, t2" in captured.err


def test_a_herdr_error_after_exit_was_typed_says_so(fake, monkeypatch, capsys):
    original = fake.herdr

    def herdr(program, *args):
        if args[0] == "read" and fake.draft == "/exit":
            raise watch.HerdrError("hc read: timed out")
        return original(program, *args)
    monkeypatch.setattr(fake, "herdr", herdr)
    assert go(fake) == 1
    assert "/exit may be in its input line" in capsys.readouterr().err


def test_enter_gives_up_soon_when_the_user_changed_the_screen(fake, monkeypatch):
    monkeypatch.setattr(watch, "idle_seconds", lambda: 0.0)
    fake.now, start = 5000.0, 5000.0
    assert restart.enter("t1", lambda lines: fake.now < start + 100, restart.PATIENCE) is False
    assert 100 <= fake.now - start <= 110 and fake.keys == []


def test_waiting_for_a_pause_ends_when_the_session_is_back(fake, monkeypatch):
    fake.end()
    monkeypatch.setattr(watch, "idle_seconds", lambda: 0.0)
    start = fake.now
    with pytest.raises(restart.Broken, match="reopened in the tab"):
        restart.reopen({"terminal": "t1", "session_id": ID, "name": "worker"}, lambda: fake.now > start + 60)
    assert fake.now - start < 70 and fake.keys == []


@pytest.mark.parametrize("delay, code", [(25, 0), (45, 0), (70, 1)])
def test_a_slow_exit_is_never_called_left_open(fake, monkeypatch, capsys, delay, code):
    ends, original = [], fake.end
    monkeypatch.setattr(fake, "end", lambda: ends.append(fake.now + delay))

    def sleep(seconds):
        fake.now += seconds
        if ends and fake.now >= ends[0]:
            ends.clear()
            original()
            fake.write()
    monkeypatch.setattr(restart.time, "sleep", sleep)
    assert go(fake) == code
    captured = capsys.readouterr()
    assert "left open" not in captured.out
    assert ("restarted" in captured.out) if code == 0 else ("still runs: look at its tab" in captured.err)


def test_a_session_that_ends_after_it_was_left_open_is_reported(fake, capsys):
    other = second(fake, draft="mine")

    def on_key(_key):
        if fake.running and other.running:
            other.end()
            other.write()
    fake.on_key = on_key
    assert go(fake, "--restart", "helper", "--restart", "worker") == 4
    assert f"helper | has ended after all; reopen with: claude --resume {OTHER}" in capsys.readouterr().out


def test_a_dialog_that_keeps_changing_does_not_hold_the_run(fake, monkeypatch):
    fake.tasks = ["shell · watch_next.py 0"]
    fake.set_state("shell")
    fake.now += 60
    start = fake.now
    monkeypatch.setattr(watch, "idle_seconds", lambda: 0.0 if fake.dialog else 60.0)

    def sleep(seconds):
        fake.now += seconds
        fake.tasks = [f"shell · watch_next.py {int(fake.now)}"]
    monkeypatch.setattr(restart.time, "sleep", sleep)
    assert go(fake, "--close", "worker", "--stop-task", "worker=watch_next.py") == 1
    assert fake.now - start < restart.PATIENCE + 120
