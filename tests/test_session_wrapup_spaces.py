"""session-wrapup spaces.py: only spaces with nothing but idle shells are closed, after their session ids are saved."""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / ".claude/skills/session-wrapup/scripts/spaces.py"
SPEC = importlib.util.spec_from_file_location("session_wrapup_spaces", SCRIPT)
spaces = importlib.util.module_from_spec(SPEC)
sys.modules["session_wrapup_spaces"] = spaces
SPEC.loader.exec_module(spaces)

ID = "339c11f0-2ac6-4593-9a52-56262ee1eb87"
ENDED = f"Resume this session with:\nclaude --model opus --resume {ID}\nPS C:\\src> "


class Herdr:
    """A window with one space per terminal, and the processes under each shell."""

    def __init__(self):
        self.window, self.terminals, self.table, self.calls, self.stuck = [], {}, {}, [], False

    def add(self, name, text=ENDED, status=None, children=(), front=None, shell="pwsh", **space):
        number = len(self.terminals) + 1
        address, pid = f"t{number}", number * 100
        self.table[pid] = (1, shell)
        self.table.update({pid + n: (pid + n - 1, child) for n, child in enumerate(children, 1)})
        self.terminals[address] = {"pid": pid, "state": "live", "status": status, "cwd": "C:/src", "text": text,
                                   "foreground": {"pid": pid, "cwd": "C:\\src", "argv": ["pwsh.exe"], **(front or {})}}
        self.window.append({"id": f"sp{number}", "name": name, "machine": None, "active": False,
                            "tabs": [{"name": f"{name}-tab", "terminals": [{"terminal": address, "sub_agents": []}]}], **space})

    def app(self, *args):
        self.calls.append(args)
        if args[0] == "do":
            wanted = json.loads(args[2])
            assert args[1] == "space.close" and wanted["confirmed"] is True
            closed = next(space for space in self.window if space["id"] == wanted["id"])
            self.window.remove(closed)
            if not self.stuck:
                del self.terminals[closed["tabs"][0]["terminals"][0]["terminal"]]
        return {"spaces": list(self.window)}

    def core(self, program, install, *args):
        assert program == "hc" and args[0] in ("ls", "get", "read")
        if args[0] == "ls":
            return {"terminals": [{"address": key, "state": item["state"]} for key, item in self.terminals.items()]}
        return self.terminals[args[1]]

    def closed(self):
        return [json.loads(call[2])["id"] for call in self.calls if call[0] == "do"]


@pytest.fixture
def herdr(monkeypatch, tmp_path):
    fake = Herdr()
    monkeypatch.setenv("SESSION_ORCHESTRATOR_DIR", str(tmp_path))
    monkeypatch.setattr(spaces.fanout, "herdr_app", fake.app)
    monkeypatch.setattr(spaces.fanout, "herdr_json", fake.core)
    monkeypatch.setattr(spaces, "processes", lambda: fake.table)
    monkeypatch.setattr(spaces, "attached", lambda shell: {pid for pid in fake.table if shell <= pid < shell + 100})
    monkeypatch.setattr(spaces.watch, "idle_seconds", lambda: 0.0)
    monkeypatch.setattr(spaces.time, "sleep", lambda seconds: None)
    return fake


def test_list_changes_nothing_and_shows_the_ids(herdr, tmp_path, capsys):
    herdr.add("gallery")
    assert spaces.main(["list"]) == 0
    out = capsys.readouterr().out
    assert "gallery | sp1 | 1 tabs | empty" in out and f"claude --resume {ID}" in out
    assert not herdr.closed() and not list(tmp_path.iterdir())


@pytest.mark.parametrize("extra, words", [
    ({"status": {"app": "claude-code", "state": "idle"}}, "an agent runs"),
    ({"children": ["node"]}, "node runs in it"),
    ({"children": ["pwsh", "cargo"]}, "cargo, pwsh runs in it"),
    ({"text": "PS C:\\src> git push"}, "no empty prompt"),
    ({"text": ""}, "no empty prompt"),
    ({"text": "Copied 40%"}, "no empty prompt"),
    ({"text": "PS C:\\src> @'\n>> "}, "no empty prompt"),
    ({"text": "> "}, "no empty prompt"),
    ({"text": "New name>", "shell": "cmd"}, "no empty prompt"),
    ({"text": "PS C:\\other> "}, "no empty prompt"),
    ({"text": "user@pc src $ ", "shell": "bash"}, "isn't a shell this script knows"),
    ({"children": ["pwsh"]}, "pwsh runs in it"),  # Start-Job: a shell below the shell, which stays in front
    ({"children": ["pwsh"], "front": {"pid": 101, "argv": ["pwsh", "-s", "-NoLogo", "-NoProfile"]}}, "pwsh runs in it"),
    ({"children": ["pwsh", "pwsh"], "front": {"pid": 101, "argv": ["pwsh", "-NoExit"]}}, "pwsh runs in it"),
])
def test_a_space_in_use_stays(herdr, capsys, extra, words):
    herdr.add("gallery", **extra)
    assert spaces.main(["close", "gallery"]) == 4
    assert words in capsys.readouterr().out and not herdr.closed()


def test_the_shell_that_herdrs_launcher_nests_is_the_tabs_own_shell(herdr):
    herdr.add("gallery", children=["pwsh", "conhost"], front={"pid": 101, "argv": ["pwsh.exe", "-NoExit", "-Command", "claude"]})
    herdr.add("engine", text="C:\\src>", shell="cmd")
    assert spaces.main(["close", "--all"]) == 0 and herdr.closed() == ["sp1", "sp2"]


def test_a_program_that_outlived_its_launcher_keeps_the_space_open(herdr, monkeypatch, capsys):
    herdr.add("gallery")
    herdr.table[7] = (99999, "ping")  # its parent has ended, so only the console shows it
    monkeypatch.setattr(spaces, "attached", lambda shell: {shell, 7, 8})
    assert spaces.main(["close", "gallery"]) == 4 and not herdr.closed()
    assert "a new process, ping still uses its console" in capsys.readouterr().out


def test_an_unreadable_console_keeps_the_space_open(herdr, monkeypatch, capsys):
    herdr.add("gallery")
    monkeypatch.setattr(spaces, "attached", lambda shell: None)
    assert spaces.main(["close", "--all"]) == 0 and not herdr.closed()
    assert spaces.main(["close", "gallery"]) == 4 and "can't tell" in capsys.readouterr().out


@pytest.mark.skipif(sys.platform != "win32", reason="consoles are a Windows matter")
def test_the_real_console_shows_an_orphan_and_a_missing_one_is_unknown():
    import subprocess
    import time
    code = "import subprocess, sys, time; subprocess.run('cmd /c start /b ping -n 30 127.0.0.1', stdout=subprocess.DEVNULL); print('up', flush=True); time.sleep(30)"
    shell = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True, creationflags=0x08000000)
    assert shell.stdout.readline().strip() == "up"
    time.sleep(0.5)
    names = {spaces.processes().get(pid, (0, ""))[1]: pid for pid in spaces.attached(shell.pid) or ()}
    try:
        assert "ping" in names
    finally:
        subprocess.run(["taskkill", "/f", "/pid", str(names.get("ping", 0))], capture_output=True)
        shell.kill()
        shell.wait()
    assert spaces.attached(shell.pid) is None


def test_a_tab_without_an_id_is_named(herdr, capsys):
    herdr.add("gallery", text="PS C:\\src> ")
    spaces.main(["list"])
    assert "gallery-tab | no session id on its screen" in capsys.readouterr().out
    assert spaces.main(["close", "gallery"]) == 0
    assert "no session id was on the screen of: gallery-tab" in capsys.readouterr().out


def test_all_closes_only_the_empty_ones_and_saves_the_ids_first(herdr, tmp_path):
    herdr.add("gallery")
    herdr.add("engine", status={"app": "claude-code", "state": "working"})
    herdr.add("elsewhere", machine="zephyr")
    app, seen = spaces.fanout.herdr_app, []
    spaces.fanout.herdr_app = lambda *args: (args[0] == "do" and seen.append(spaces.fanout.saved()), app(*args))[1]
    try:
        assert spaces.main(["close", "--all"]) == 0
    finally:
        spaces.fanout.herdr_app = app
    assert herdr.closed() == ["sp1"]
    assert [(entry["session_id"], entry["name"], entry["cwd"]) for entry in seen[0]] == [(ID, "gallery-tab", "C:\\src")]
    assert len(list(tmp_path.glob("spaces-*.json"))) == 1


def test_an_id_elsewhere_on_the_screen_does_not_count(herdr):
    herdr.add("gallery", text=f"see claude --resume {ID}\nPS C:\\src> ")
    assert spaces.judge(herdr.window[0], herdr.table)["tabs"][0]["terminals"][0]["ids"] == []


def test_a_codex_id_is_found(herdr):
    herdr.add("gallery", text=f"To continue this session, run codex resume {ID}\nPS C:\\src> ")
    assert spaces.sessions(spaces.judge(herdr.window[0], herdr.table))[0]["agent"] == "codex"


def test_the_space_in_front_waits_for_the_user(herdr, monkeypatch, capsys):
    herdr.add("gallery", active=True)
    assert spaces.main(["close", "gallery"]) == 4 and not herdr.closed()
    assert "in front" in capsys.readouterr().out
    monkeypatch.setattr(spaces.watch, "idle_seconds", lambda: 60.0)
    assert spaces.main(["close", "gallery"]) == 0


def test_a_space_that_came_back_to_life_is_left(herdr, monkeypatch, capsys):
    herdr.add("gallery")
    tables = iter([herdr.table, {**herdr.table, 999: (100, "claude")}])
    monkeypatch.setattr(spaces, "processes", lambda: next(tables))
    assert spaces.main(["close", "gallery"]) == 4 and not herdr.closed()
    assert "claude runs in it" in capsys.readouterr().out


def test_a_shell_that_survives_is_reported(herdr, capsys):
    herdr.add("gallery")
    herdr.stuck = True
    assert spaces.main(["close", "gallery"]) == 4
    assert "still run: t1" in capsys.readouterr().out


def test_a_shared_name_another_machine_and_no_choice_are_refused(herdr):
    herdr.add("gallery")
    herdr.add("gallery")
    herdr.add("engine", machine="zephyr")
    assert spaces.main(["close", "gallery"]) == 2 and spaces.main(["close", "engine"]) == 2
    with pytest.raises(SystemExit):
        spaces.main(["close"])
    assert not herdr.closed()


def test_the_real_process_table_has_this_process():
    import os
    assert os.getpid() in spaces.processes()
