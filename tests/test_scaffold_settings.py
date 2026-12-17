"""The Claude Code settings every seeded project starts with."""

from __future__ import annotations

import json
from fnmatch import fnmatchcase
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]


def _rules(name: str, kind: str) -> list[str]:
    settings = json.loads((REPO_ROOT / ".claude" / name).read_text(encoding="utf-8"))
    return settings["permissions"].get(kind, [])


def _matches(rules: list[str], tool: str, command: str) -> bool:
    for rule in rules:
        if not rule.startswith(f"{tool}("):
            continue
        pattern = rule[len(tool) + 1 : -1]
        if pattern.endswith(":*"):
            prefix = pattern[:-2]
            if command == prefix or command.startswith(prefix + " "):
                return True
        elif fnmatchcase(command, pattern):
            return True
    return False


@pytest.mark.parametrize("tool", ["Read", "Edit"])
def test_seeded_settings_deny_secret_files_but_not_the_example(tool: str) -> None:
    deny = _rules("settings.json", "deny")
    for name in (".env", ".env.*", "secrets.json"):
        assert f"{tool}({name})" in deny
    # A "!" rule only reopens paths matched by the rules listed before it.
    assert deny.index(f"{tool}(!.env.example)") > deny.index(f"{tool}(.env.*)")


@pytest.mark.parametrize("tool", ["Bash", "PowerShell"])
@pytest.mark.parametrize(
    ("command", "denied"),
    [
        ("git push --force", True),
        ("git push --force-with-lease origin main", True),
        ("git push -f origin main", True),
        ("git push origin main --force", True),
        ("git push origin main -f", True),
        ("git -C ../repo push --force", True),
        ("git -C ../repo push -f origin main", True),
        ("git -C ../repo push origin main -f", True),
        ("git push origin main", False),
        ("git -C ../repo push origin main", False),
        ("git push -u origin fix/force-field", False),
    ],
)
def test_seeded_settings_deny_force_push_only(tool: str, command: str, denied: bool) -> None:
    assert _matches(_rules("settings.json", "deny"), tool, command) is denied


def test_write_example_does_not_approve_a_merge() -> None:
    allow = _rules("settings.write.example.json", "allow")
    assert _matches(allow, "Bash", "gh pr create --fill")
    for command in ("gh pr merge 1", "gh pr close 1"):
        assert not _matches(allow, "Bash", command)


def test_write_example_keeps_the_seeded_deny_rules() -> None:
    # People copy the example over settings.json, which must not drop the deny rules.
    assert _rules("settings.write.example.json", "deny") == _rules("settings.json", "deny")
