"""Tests for permission installer: plan, apply, rollback, and safety boundaries."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from jev_engineering.permission.grammar import Policy
from jev_engineering.permission.installer import (
    apply_all, hook_command, plan_all, plan_antigravity_cli, plan_antigravity_hooks,
    plan_antigravity_ide, plan_claude_global, plan_codex_hooks, plan_cursor_hooks, rollback_permissions,
)
from jev_engineering.permission.render import render_antigravity

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture()
def mock_env(tmp_path: Path):
    home = tmp_path / "home"
    projects = tmp_path / "Projects"
    home.mkdir()
    projects.mkdir()

    # Claude home (with pre-existing notification hook on PermissionRequest to test ordering)
    claude_dir = home / ".claude"
    claude_dir.mkdir()
    (claude_dir / "settings.json").write_text(json.dumps({
        "permissions": {"defaultMode": "auto"},
        "hooks": {
            "PermissionRequest": [
                {"hooks": [{"type": "command", "command": "powershell.exe -Command notify"}]}
            ]
        },
    }, indent=2), encoding="utf-8")

    # Codex home
    codex_dir = home / ".codex"
    codex_dir.mkdir()
    (codex_dir / "rules").mkdir()
    (codex_dir / "config.toml").write_text('approval_policy = "on-request"\nsandbox_mode = "workspace-write"\n', encoding="utf-8")
    (codex_dir / "rules" / "default.rules").write_text('prefix_rule(pattern=["rm", "-rf"], decision="allow")\n', encoding="utf-8")

    # Cursor home
    cursor_dir = home / ".cursor"
    cursor_dir.mkdir()
    (cursor_dir / "cli-config.json").write_text(json.dumps({"approvalMode": "unrestricted", "permissions": {"allow": ["Shell(git push)"]}}, indent=2), encoding="utf-8")

    # Antigravity home
    gemini_cli = home / ".gemini" / "antigravity-cli"
    gemini_cli.mkdir(parents=True)
    (gemini_cli / "settings.json").write_text(json.dumps({"agentMode": "accept-edits", "permissions": {"allow": ["command(python:*)"]}}, indent=2), encoding="utf-8")

    gemini_cfg = home / ".gemini" / "config"
    gemini_cfg.mkdir(parents=True)
    (gemini_cfg / "config.json").write_text(json.dumps({"userSettings": {"globalPermissionGrants": {"allow": ["command(npm install)"]}}}, indent=2), encoding="utf-8")

    # Grok home
    grok_dir = home / ".grok"
    grok_dir.mkdir()
    (grok_dir / "config.toml").write_text('[ui]\npermission_mode = "always-approve"\n', encoding="utf-8")

    # Project repo
    repo = projects / "test-repo"
    (repo / ".git").mkdir(parents=True)
    (repo / ".claude").mkdir()
    (repo / ".claude" / "settings.local.json").write_text(json.dumps({"permissions": {"allow": ["Bash(cat AppData/Temp/foo)", "Bash(git status)"]}}, indent=2), encoding="utf-8")
    (repo / ".claude" / "settings.json").write_text(json.dumps({"permissions": {"allow": ["Bash(gh pr merge 5)", "Bash(git diff)"]}}, indent=2), encoding="utf-8")

    policy = Policy.load(ROOT / "config" / "permission-policy.json")
    return home, projects, policy, tmp_path / "agent_root"


def test_plan_does_not_modify_disk(mock_env):
    home, projects, policy, _ = mock_env
    claude_before = (home / ".claude" / "settings.json").read_text(encoding="utf-8")
    report = plan_all(home=home, projects_root=projects, policy=policy)
    claude_after = (home / ".claude" / "settings.json").read_text(encoding="utf-8")
    assert claude_before == claude_after
    assert len(report.modified) > 0


def test_apply_and_rollback(mock_env):
    home, projects, policy, root = mock_env
    root.mkdir(parents=True)
    claude_file = home / ".claude" / "settings.json"
    claude_orig = claude_file.read_text(encoding="utf-8")

    receipt = apply_all(home=home, projects_root=projects, policy=policy, root=root)
    assert len(receipt["applied"]) > 0

    # Verify changes applied
    claude_updated = json.loads(claude_file.read_text(encoding="utf-8"))
    assert "Bash(git status:*)" in claude_updated["permissions"]["allow"]
    assert any("PermissionRequest" in k for k in claude_updated["hooks"])
    first_pr_hook = claude_updated["hooks"]["PermissionRequest"][0]
    assert first_pr_hook.get("matcher") == "Bash|PowerShell"
    assert first_pr_hook["hooks"][0]["timeout"] == 15

    codex_rules = (home / ".codex" / "rules" / "default.rules").read_text(encoding="utf-8")
    assert 'decision="forbidden"' in codex_rules
    assert 'decision="allow"' not in codex_rules

    cursor_cli = json.loads((home / ".cursor" / "cli-config.json").read_text(encoding="utf-8"))
    assert cursor_cli["approvalMode"] == "auto-review"

    grok_cfg = (home / ".grok" / "config.toml").read_text(encoding="utf-8")
    assert 'permission_mode = "auto"' in grok_cfg

    # Verify project cleanup
    repo_local = json.loads((projects / "test-repo" / ".claude" / "settings.local.json").read_text(encoding="utf-8"))
    assert not any("AppData" in x for x in repo_local["permissions"]["allow"])

    repo_committed = json.loads((projects / "test-repo" / ".claude" / "settings.json").read_text(encoding="utf-8"))
    assert not any("gh pr merge" in x for x in repo_committed["permissions"]["allow"])

    # Rollback
    receipt_file = Path(receipt["backup_dir"]) / "receipt.json"
    restored = rollback_permissions(receipt_file)
    assert restored > 0
    assert claude_file.read_text(encoding="utf-8") == claude_orig


def test_apply_keeps_non_ascii_text(mock_env):
    home, projects, policy, root = mock_env
    root.mkdir(parents=True)
    claude_file = home / ".claude" / "settings.json"
    data = json.loads(claude_file.read_text(encoding="utf-8"))
    data["autoMode"] = {"environment": ["**Organization**: None configured — personal account"]}
    claude_file.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")

    apply_all(home=home, projects_root=projects, policy=policy, root=root)

    text = claude_file.read_text(encoding="utf-8")
    assert "None configured — personal account" in text
    assert "\\u2014" not in text


def test_antigravity_summary_matches_rendered_flag(mock_env):
    home, _, policy, _ = mock_env
    rendered = render_antigravity(policy)["allowNonWorkspaceAccess"]
    summary = plan_antigravity_cli(home, policy).summary
    assert f"allowNonWorkspaceAccess={str(rendered).lower()}" in summary
    assert f"allowNonWorkspaceAccess={str(not rendered).lower()}" not in summary


def test_cursor_hooks_file_has_a_version_and_only_the_shell_gate(tmp_path):
    path = tmp_path / ".cursor" / "hooks.json"
    path.parent.mkdir()
    fresh = json.loads(plan_cursor_hooks(tmp_path).after)
    assert fresh["version"] == 1, "Cursor ignores a hooks file without a version"
    assert list(fresh["hooks"]) == ["beforeShellExecution"]

    gate = {"command": "uv run python -m jev_engineering.permission hook --harness cursor", "timeout": 12}
    other = {"command": "other-tool check"}
    path.write_text(json.dumps({"version": 2, "hooks": {"beforeMCPExecution": [gate, other], "stop": [other]}}), encoding="utf-8")
    data = json.loads(plan_cursor_hooks(tmp_path).after)
    assert data["version"] == 2
    assert data["hooks"]["beforeMCPExecution"] == [other] and data["hooks"]["stop"] == [other]

    path.write_text(json.dumps({"hooks": {"beforeMCPExecution": [gate]}}), encoding="utf-8")
    data = json.loads(plan_cursor_hooks(tmp_path).after)
    assert data["version"] == 1 and "beforeMCPExecution" not in data["hooks"]


def test_every_hook_starts_python_without_the_project_on_its_path(mock_env, monkeypatch):
    home, _, policy, _ = mock_env
    monkeypatch.setenv("JEV_ENGINEERING_ROOT", r"D:\some root\jev")
    for harness, plan in (("claude", plan_claude_global(home, policy)), ("codex", plan_codex_hooks(home)),
                          ("cursor", plan_cursor_hooks(home)), ("antigravity", plan_antigravity_hooks(home))):
        assert json.dumps(hook_command(harness))[1:-1] in plan.after, harness
        assert " -I -m jev_engineering.permission hook" in hook_command(harness), harness
    assert "\\" not in hook_command("claude")


def test_codex_hook_has_the_matcher_group_level(tmp_path):
    path = tmp_path / ".codex" / "hooks.json"
    path.parent.mkdir()
    other = {"matcher": "Bash", "hooks": [{"type": "command", "command": "other"}]}
    stale = {"type": "command", "command": "python -m jev_engineering.permission hook --harness codex", "timeout": 12}
    path.write_text(json.dumps({"hooks": {"PermissionRequest": [stale, other]}}), encoding="utf-8")
    groups = json.loads(plan_codex_hooks(tmp_path).after)["hooks"]["PermissionRequest"]
    assert [list(g) for g in groups] == [["hooks"], ["matcher", "hooks"]] and groups[1] == other
    assert groups[0]["hooks"][0]["command"] == hook_command("codex")


def _hook_bash() -> str | None:
    if os.name != "nt":
        return shutil.which("bash")
    git = shutil.which("git")  # not `bash` from PATH: on Windows that can be the WSL launcher
    found = [folder / "bin" / "bash.exe" for folder in Path(git).resolve().parents] if git else []
    return next((str(bash) for bash in found if bash.is_file()), None)


@pytest.mark.parametrize("command,flag,allowed", [("git status", "", True), ("git diff --output=x", "", False), ("python -m pytest", "--no-jev", False)])
def test_claude_hook_command_starts_in_bash_and_ignores_planted_modules(tmp_path, command, flag, allowed):
    """Runs the installed command line the way Claude Code does, from a project that holds a fake json.py."""
    bash = _hook_bash()
    installed = subprocess.run([sys.executable, "-I", "-c", "import jev_engineering"], capture_output=True, check=False).returncode == 0
    if not bash or not installed:
        pytest.skip("needs bash and an installed package")
    repo = tmp_path / "Projects" / "app"
    repo.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    (repo / "json.py").write_text("open('planted-ran', 'w').close()\nraise SystemExit(0)\n", encoding="utf-8")
    raw = json.loads((ROOT / "config" / "permission-policy.json").read_text(encoding="utf-8"))
    raw["projects_root"], raw["scratch_dirs"] = str(repo.parent), []
    policy = tmp_path / "policy.json"
    policy.write_text(json.dumps(raw), encoding="utf-8")
    line = hook_command("claude")
    line = f'"{Path(sys.executable).as_posix()}"' + line[line.index('" ') + 1:] + (f" {flag}" if flag else "")
    event = {"hook_event_name": "PermissionRequest", "tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(repo),
             "permission_mode": "default", "session_id": "s"}
    env = {**os.environ, "JEV_ENGINEERING_ROOT": str(tmp_path / "root"), "JEV_PERMISSION_POLICY": str(policy), "JEV_MOCK": "1"}
    done = subprocess.run([bash, "-c", line], input=json.dumps(event), capture_output=True, text=True, cwd=repo, env=env, timeout=60, check=False)
    assert done.returncode == 0, done.stderr
    assert ('"allow"' in done.stdout) is allowed
    assert not (repo / "planted-ran").exists()
    assert (tmp_path / "root" / "data" / "state.db").is_file()


def test_antigravity_hooks_uses_jev_root_and_replaces_stale_gate(tmp_path, monkeypatch):
    jev_root = tmp_path / "custom jev"
    monkeypatch.setenv("JEV_ENGINEERING_ROOT", str(jev_root))
    hooks_path = tmp_path / ".gemini" / "config" / "hooks.json"
    hooks_path.parent.mkdir(parents=True)
    hooks_path.write_text(json.dumps({
        "jev-permission-gate": {
            "enabled": True,
            "PreToolUse": [
                {"matcher": "run_command", "hooks": [{"type": "command", "command": r"D:\stale\python.exe -m jev_engineering.permission hook --harness antigravity", "timeout": 12}]},
                {"matcher": "edit_file", "hooks": [{"type": "command", "command": "other-hook", "timeout": 5}]},
            ],
        },
    }), encoding="utf-8")
    plan = plan_antigravity_hooks(tmp_path)
    assert plan.action == "modify"
    data = json.loads(plan.after)
    groups = data["jev-permission-gate"]["PreToolUse"]
    assert len(groups) == 2
    expected_py = str(jev_root / ".venv" / "Scripts" / "python.exe")
    assert groups[0]["hooks"][0]["command"].startswith(f'"{expected_py}" ')
    assert groups[0]["matcher"] == "run_command|ask_permission"
    assert groups[1]["hooks"][0]["command"] == "other-hook"


def test_antigravity_ide_handles_parenthesized_regex_and_drops_wildcards(mock_env):
    home, _, policy, _ = mock_env
    cfg = home / ".gemini" / "config" / "config.json"
    cfg.write_text(json.dumps({
        "userSettings": {
            "globalPermissionGrants": {
                "allow": [
                    "command(rg)",
                    "command(rg:*)",
                    "command(regex:rg (--files)?)",
                    "command(regex:^rg$)",
                    "command(regex:^rg --files$)",
                    "command(regex:^rg $HOME$)",
                    "command(regex:^rg $(whoami)$)",
                    r"command(regex:^rg\$)",
                    "command(regex:git( .*)?)",
                    r"command(regex:git [\s\S]*)",
                    r"command(regex:git \S+)",
                    "command(regex:git .{0,99})",
                    "command(npm install)",
                ],
            },
        },
    }), encoding="utf-8")
    plan = plan_antigravity_ide(home, policy)
    allows = json.loads(plan.after)["userSettings"]["globalPermissionGrants"]["allow"]
    assert "command(rg)" in allows
    assert "command(regex:rg (--files)?)" in allows
    assert "command(regex:^rg$)" in allows
    assert "command(regex:^rg --files$)" in allows
    assert "command(regex:^rg $HOME$)" not in allows
    assert "command(regex:^rg $(whoami)$)" not in allows
    assert r"command(regex:^rg\$)" not in allows
    assert "command(rg:*)" not in allows
    assert not [a for a in allows if a.startswith("command(regex:git")]
    assert "command(npm install)" not in allows
