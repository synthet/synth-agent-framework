import hashlib
import json
from pathlib import Path

from jev_engineering.hook import prompt_decision
from jev_engineering.install_config import apply, rollback
from jev_engineering.mcp_server import create_server
from jev_engineering.service import Engineering
from jev_engineering.state_store import StateStore

TOOLS = {"jev_decide", "jev_route_task", "jev_select_context", "jev_assess_risk"}


def _home(tmp_path: Path) -> Path:
    home = tmp_path / "home"
    (home / ".cursor").mkdir(parents=True)
    (home / ".claude").mkdir()
    (home / ".codex").mkdir()
    (home / ".gemini" / "antigravity").mkdir(parents=True)
    (home / ".gemini" / "config").mkdir()
    secret = "github_pat_testvalue_do_not_copy"
    cursor = {
        "mcpServers": {
            "llmwiki-ro-core": {"command": "llmwiki", "args": ["mcp"]},
            "github": {"type": "http", "headers": {"Authorization": f"Bearer {secret}"}},
        }
    }
    (home / ".cursor" / "mcp.json").write_text(json.dumps(cursor, indent=2), encoding="utf-8")
    (home / ".claude.json").write_text(
        json.dumps({"permissions": {"defaultMode": "auto"}, "mcpServers": {"llmwiki-ro-core": {"command": "llmwiki"}}}),
        encoding="utf-8",
    )
    (home / ".gemini" / "settings.json").write_text(
        json.dumps({"mcpServers": {"llmwiki-ro-core": {"command": "llmwiki"}}, "security": {"auth": {"selectedType": "gemini-api-key"}}}),
        encoding="utf-8",
    )
    (home / ".gemini" / "antigravity" / "mcp_config.json").write_text(
        json.dumps({"mcpServers": {"llmwiki-ro-core": {"command": "llmwiki"}}}),
        encoding="utf-8",
    )
    (home / ".gemini" / "config" / "mcp_config.json").write_text(
        json.dumps({"mcpServers": {"jev-rw-systemone": {"command": "uv"}}}),
        encoding="utf-8",
    )
    (home / ".codex" / "config.toml").write_text(
        'approval_policy = "on-request"\nsandbox_mode = "workspace-write"\nmodel = "gpt-6.1-sol"\n\n'
        '[mcp_servers.llmwiki-ro-core]\ncommand = "llmwiki"\n',
        encoding="utf-8",
    )
    (home / ".claude" / "settings.json").write_text(
        json.dumps(
            {
                "permissions": {"defaultMode": "auto"},
                "model": "opus",
                "hooks": {"UserPromptSubmit": [{"hooks": [{"type": "command", "command": "warp"}]}]},
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    (home / ".claude" / "CLAUDE.md").write_text("keep me\n", encoding="utf-8")
    (home / ".codex" / "AGENTS.md").write_text("keep me\n", encoding="utf-8")
    (home / ".gemini" / "GEMINI.md").write_text("keep me\n", encoding="utf-8")
    return home


def _contents(home: Path) -> dict[str, bytes]:
    return {path.relative_to(home).as_posix(): path.read_bytes() for path in sorted(home.rglob("*")) if path.is_file()}


def test_apply_only_adds_the_hooks_and_rolls_back(tmp_path):
    root = tmp_path / "proj"
    home = _home(tmp_path)
    before = _contents(home)
    receipt = apply(home=home, root=root)
    after = _contents(home)
    assert {name for name in {*before, *after} if before.get(name) != after.get(name)} == {".claude/settings.json"}
    assert [Path(item["path"]).name for item in receipt["files"]] == ["settings.json"]

    settings, expected = json.loads(after[".claude/settings.json"]), json.loads(before[".claude/settings.json"])
    scripts = (root / "scripts").as_posix()
    hook = {"type": "command", "timeout": 15}
    expected["hooks"]["PreToolUse"] = [{"hooks": [{**hook, "command": f'pwsh -NoProfile -File "{scripts}/hook-pre-tool.ps1"'}]}]
    expected["hooks"]["UserPromptSubmit"].append({"hooks": [{**hook, "command": f'pwsh -NoProfile -File "{scripts}/hook-prompt.ps1"'}]})
    assert settings == expected

    assert apply(home=home, root=root)["files"] == []
    rollback(root / "backups" / receipt["stamp"] / "receipt.json")
    assert _contents(home) == before


def test_rollback_still_takes_an_older_installation_back(tmp_path):
    """Before 2026-12-25 apply also registered the MCP server and wrote a rule file."""
    config, backup, rule = tmp_path / "mcp.json", tmp_path / "mcp.json.bak", tmp_path / "jev-engineering.mdc"
    backup.write_text("{}", encoding="utf-8")
    config.write_text('{"mcpServers": {"jev-engineering": {}}}', encoding="utf-8")
    rule.write_text("rule", encoding="utf-8")
    sha = {path: hashlib.sha256(path.read_bytes()).hexdigest() for path in (config, backup, rule)}
    receipt = tmp_path / "receipt.json"
    receipt.write_text(json.dumps({"files": [
        {"path": str(config), "backup": str(backup), "before_sha": sha[backup], "after_sha": sha[config]},
        {"path": str(rule), "backup": "", "before_sha": "", "after_sha": sha[rule], "created": "true"},
    ]}), encoding="utf-8")
    assert rollback(receipt) == 0
    assert config.read_text(encoding="utf-8") == "{}"
    assert not rule.exists()


def test_prompt_hook_names_no_tool_of_the_mcp_server():
    text = prompt_decision({"prompt": "add a docstring"})["hookSpecificOutput"]["additionalContext"]
    assert text and not [tool for tool in TOOLS if tool in text]


def test_mcp_tools_are_registered(tmp_path):
    engineering = Engineering(
        backend=FailingBackend(),
        store=StateStore(tmp_path / "state.db"),
        metrics_path=tmp_path / "metrics.jsonl",
        root=tmp_path,
    )
    server = create_server(engineering)
    names = _tool_names(server)
    assert names == TOOLS


class FailingBackend:
    def system_one(self, **kwargs):
        raise RuntimeError("offline")


def _tool_names(server) -> set[str]:
    for attr in ("_tools", "tools", "_tool_manager"):
        value = getattr(server, attr, None)
        if isinstance(value, dict):
            return set(value)
        tools = getattr(value, "tools", None)
        if isinstance(tools, dict):
            return set(tools)
        listed = getattr(value, "_tools", None)
        if isinstance(listed, dict):
            return set(listed)
    request = getattr(server, "list_tools", None)
    if request is not None:
        import asyncio

        result = asyncio.run(request())
        return {tool.name for tool in result}
    raise AssertionError(f"cannot see tools on {type(server)}")
