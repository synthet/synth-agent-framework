"""judge-panel harness: optional spec hooks (WORKDIR, batches) and the cursor-agent lookup."""
from __future__ import annotations

import importlib.util
import json
import sys
import types
from argparse import Namespace
from pathlib import Path

import pytest

PANEL = Path(__file__).resolve().parents[1] / ".claude" / "skills" / "judge-panel" / "scripts" / "panel.py"


@pytest.fixture
def panel():
    spec = importlib.util.spec_from_file_location("judge_panel_under_test", PANEL)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["judge_panel_under_test"] = mod
    spec.loader.exec_module(mod)
    return mod


def _spec(**extra):
    mod = types.SimpleNamespace(NAME="t", PROMPT="{items}", parse=lambda text: {}, **extra)
    return mod


def _record(panel, monkeypatch):
    calls = []
    monkeypatch.setattr(panel, "run_cmd", lambda cmd, prompt=None, timeout=1800, cwd=None: calls.append(cwd) or "")
    return calls


BATCH = [{"key": "a", "files": ["/imgs/x/a.jpg"], "text": ""}]


@pytest.mark.parametrize("agent", ["claude", "codex", "agy"])
def test_workdir_is_used_for_the_cli_judges(panel, monkeypatch, agent):
    calls = _record(panel, monkeypatch)
    panel.call(_spec(WORKDIR="/blind/judge-input"), agent, BATCH)
    assert calls == ["/blind/judge-input"]


def test_without_workdir_the_cwd_is_inherited(panel, monkeypatch):
    calls = _record(panel, monkeypatch)
    panel.call(_spec(), "claude", BATCH)
    assert calls == [None]


def test_a_spec_can_group_the_batches(panel, monkeypatch, tmp_path):
    items = [{"key": k, "files": [], "text": pose} for k, pose in [("a", "left"), ("b", "right"), ("c", "left")]]

    def by_pose(items, n):
        groups = {}
        for it in items:
            groups.setdefault(it["text"], []).append(it)
        return [groups[k] for k in sorted(groups)]

    seen = {}
    monkeypatch.setattr(panel, "worker", lambda spec, pdir, ag, bs, keep: seen.setdefault(ag, bs) and (ag, len(bs)))
    spec = _spec(items=lambda manifest: items, batches=by_pose)
    manifest = tmp_path / "manifest.json"
    manifest.write_text("{}", encoding="utf-8")
    panel.cmd_run(spec, {}, Namespace(manifest=manifest, agents="claude", test=False, batch=8, keep=0.8))
    assert [[i["key"] for i in b] for b in seen["claude"]] == [["a", "c"], ["b"]]


def test_cursor_picks_the_newest_runnable_version_numerically(panel, monkeypatch, tmp_path):
    vers = tmp_path / "cursor-agent" / "versions"
    for name, runnable in [("2025.9.10-abc", True), ("2025.10.2-def", True), ("2025.11.1-broken", False)]:
        d = vers / name
        d.mkdir(parents=True)
        if runnable:
            (d / "node.exe").write_text("")
            (d / "index.js").write_text("")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    assert panel._cursor_cmd()[0].endswith(str(Path("2025.10.2-def") / "node.exe"))


def test_cursor_without_an_install_explains_itself(panel, monkeypatch):
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    with pytest.raises(SystemExit, match="cursor-agent install"):
        panel._cursor_cmd()


def _agy(panel, monkeypatch, spec, out="", os_name="nt"):
    seen = {}
    monkeypatch.setattr(panel, "os", types.SimpleNamespace(name=os_name))
    monkeypatch.setattr(panel, "run_cmd", lambda cmd, prompt=None, timeout=1800, cwd=None: seen.update(cmd=cmd, stdin=prompt) or out)
    seen["reply"] = panel.call(spec, "agy", BATCH)
    return seen


def test_agy_never_expands_slash_commands_and_takes_a_model(panel, monkeypatch):
    seen = _agy(panel, monkeypatch, _spec(AGENT_MODEL={"agy": "gemini-4-neon-high"}), out="a: ok")
    assert "--disable-slash-commands" in seen["cmd"]
    assert seen["cmd"][seen["cmd"].index("--model") + 1] == "gemini-4-neon-high"
    assert seen["cmd"][-2] == "-p" and seen["stdin"] is None and seen["reply"] == "a: ok"
    assert "--model" not in _agy(panel, monkeypatch, _spec())["cmd"]


def test_agy_sends_a_large_windows_prompt_through_stdin(panel, monkeypatch):
    spec = _spec()
    spec.PROMPT = "x" * 9000 + "{items}"
    out = "\n".join(json.dumps(e) for e in [
        {"event": "init", "init": {}},
        {"event": "step_update", "step_update": {"text_delta": "a: draft"}},
        {"event": "result", "result": {"status": "SUCCESS", "response": "a: final"}}])
    seen = _agy(panel, monkeypatch, spec, out)
    assert "-p" not in seen["cmd"] and max(map(len, seen["cmd"])) < 100
    assert seen["cmd"][-4:] == ["--input-format", "stream-json", "--output-format", "stream-json"]
    sent = json.loads(seen["stdin"])
    assert sent["event"] == "user" and sent["message"]["content"].startswith("x" * 9000)
    assert seen["reply"] == "a: final"
    posix = _agy(panel, monkeypatch, spec, "a: ok", os_name="posix")
    assert posix["cmd"][-2] == "-p" and posix["stdin"] is None


def test_agy_reply_does_not_return_partial_text(panel):
    delta = json.dumps({"event": "step_update", "step_update": {"text_delta": "a: draft"}})
    failed = json.dumps({"event": "result", "result": {"status": "ERROR", "response": "a: draft", "error": "quota"}})
    assert panel.agy_reply(delta + "\n[stderr]\nboom") == "[agy: no result event]\nboom"
    assert panel.agy_reply(delta + "\n" + failed) == "[agy: ERROR] quota"


def test_model_flag_needs_the_agy_judge(panel, monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["panel.py", "run", "--spec", "s", "--manifest", "m", "--authorized-export", "--model", "x"])
    with pytest.raises(SystemExit):
        panel.main()
    assert "add agy to --agents" in capsys.readouterr().err
