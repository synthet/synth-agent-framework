"""The skills know the shared MCP servers under both names and send no agent to a dropped one."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

SKILLS = Path(__file__).resolve().parents[1] / ".claude" / "skills"
TEXTS = {
    p.relative_to(SKILLS).as_posix(): p.read_text(encoding="utf-8")
    for p in sorted(SKILLS.rglob("*"))
    if p.suffix in {".md", ".json"}
}
DROPPED_TOOLS = re.compile(r"jev_assess_risk|jev_decide|jev_route_task|jev_select_context")


@pytest.mark.parametrize(("older", "new"), [("llmwiki-ro-core", "synth-agent-wiki"), ("jev-rw-systemone", "jev-mcp")])
def test_the_older_server_name_never_stands_without_the_new_one(older: str, new: str) -> None:
    # Per line, because "jev-mcp" is also the name of a skill and stands elsewhere in the same files.
    lines = [(name, line) for name, text in TEXTS.items() for line in text.splitlines() if older in line]
    assert lines
    assert [(name, line) for name, line in lines if new not in line] == []


def test_no_skill_uses_the_dropped_server() -> None:
    assert [name for name, text in TEXTS.items() if DROPPED_TOOLS.search(text)] == []
    # The permission gate is separate code that still puts this name in front of its messages.
    lines = [line for text in TEXTS.values() for line in text.splitlines() if "jev-engineering" in line]
    assert [line for line in lines if "messages start with `jev-engineering:`" not in line] == []
