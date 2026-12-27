from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from scripts.ci.check_mcp_config import validate_config  # noqa: E402


def write_config(tmp_path: Path, servers: dict) -> Path:
    path = tmp_path / "mcp.json"
    path.write_text(json.dumps({"mcpServers": servers}, indent=2), encoding="utf-8")
    return path


def test_valid_local_config(tmp_path: Path) -> None:
    path = write_config(
        tmp_path,
        {
            "demo-ro-search": {
                "side_effects": "read-only",
                "command": "fff-mcp",
                "args": [],
                "env": {"WORKSPACE_ROOT": "${workspaceFolder}"},
            }
        },
    )

    assert validate_config(path) == []


def test_valid_remote_config_disabled_with_env_auth(tmp_path: Path) -> None:
    path = write_config(
        tmp_path,
        {
            "demo-rw-issues": {
                "side_effects": "write-capable",
                "approval_required": True,
                "approval_note": "Required before creating, updating, or deleting issues.",
                "enabled": False,
                "url": "https://mcp.example.com/issues",
                "headers": {"Authorization": "Bearer ${MCP_ISSUES_TOKEN}"},
            }
        },
    )

    assert validate_config(path) == []


def test_inline_secret_rejected(tmp_path: Path) -> None:
    path = write_config(
        tmp_path,
        {
            "demo-ro-docs": {
                "side_effects": "read-only",
                "enabled": False,
                "url": "https://mcp.example.com/docs",
                "headers": {"Authorization": "Bearer inline-token-value-1234567890"},
            }
        },
    )

    errors = validate_config(path)

    assert any("possible inline secret" in error for error in errors)


def test_missing_side_effect_classification_rejected(tmp_path: Path) -> None:
    path = write_config(
        tmp_path,
        {
            "demo-rw-issues": {
                "approval_required": True,
                "approval_note": "Required before creating, updating, or deleting issues.",
                "command": "issue-mcp",
            }
        },
    )

    errors = validate_config(path)

    assert any("missing side_effects classification" in error for error in errors)


def known_server(side_effects: str) -> dict:
    server = {"side_effects": side_effects, "command": "synth-mcp-gateway", "args": ["connect"]}
    if side_effects == "write-capable":
        server |= {"approval_required": True, "approval_note": "Paid calls to an outside service."}
    return server


@pytest.mark.parametrize(
    ("new", "older", "side_effects"),
    [
        ("synth-agent-wiki", "llmwiki-ro-core", "read-only"),
        ("jev-mcp", "jev-rw-systemone", "write-capable"),
        ("everypixel-mcp", "everypixel-rw-labs", "write-capable"),
    ],
)
def test_known_servers_pass_under_both_names(tmp_path: Path, new: str, older: str, side_effects: str) -> None:
    server = known_server(side_effects)
    assert validate_config(write_config(tmp_path, {new: server})) == []
    assert validate_config(write_config(tmp_path, {older: server})) == []

    other = known_server("read-only" if side_effects == "write-capable" else "write-capable")
    errors = validate_config(write_config(tmp_path, {new: other}))
    assert any(f"must be classified as {side_effects}" in error for error in errors)


@pytest.mark.parametrize("name", ["synth-agent-mail", "synth-agent-flow", "synth-agent-swarm"])
def test_the_synth_agent_servers_are_write_capable(tmp_path: Path, name: str) -> None:
    assert validate_config(write_config(tmp_path, {name: known_server("write-capable")})) == []
    errors = validate_config(write_config(tmp_path, {name: known_server("read-only")}))
    assert any("must be classified as write-capable" in error for error in errors)


@pytest.mark.parametrize(
    "name",
    ["other-mcp", "jev-engineering", "synth-agent-wiki-2", "agent-mail", "agent-flow", "synthet-agent-swarm"],
)
def test_other_names_still_have_to_follow_the_convention(tmp_path: Path, name: str) -> None:
    errors = validate_config(write_config(tmp_path, {name: known_server("read-only")}))
    assert any("server name must follow" in error for error in errors)
