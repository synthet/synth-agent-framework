"""Tests for assistant tree synchronization and Codex agent rendering."""

from __future__ import annotations

import importlib.util
import re
import tomllib
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SYNC_PATH = REPO_ROOT / "scripts" / "sync_assistant_trees.py"
spec = importlib.util.spec_from_file_location("sync_assistant_trees", SYNC_PATH)
assert spec is not None and spec.loader is not None
sync_assistant_trees = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sync_assistant_trees)


def test_antigravity_native_rules_and_agents_have_valid_adapters():
    rules = sync_assistant_trees._antigravity_expected("rules")
    agents = sync_assistant_trees._antigravity_expected("agents")
    assert "trigger: always_on" in rules["safety-and-secrets.md"]
    assert "alwaysApply:" not in rules["safety-and-secrets.md"].split("---")[1]
    for name, text in agents.items():
        assert "model: inherit" in text
        for legacy in ("view_file", "grep_search", "replace_file_content"):
            assert legacy not in text, f"{name} still contains legacy tool {legacy}"
    ro = agents["session-option-reviewer.md"]
    assert "tools: [read_file, send_message]" in ro
    assert "inheritMcp: false" in ro
    assert "commandExecutionPolicy: off" in ro
    ext = agents["external-gemini-review.md"]
    assert "tools:" not in ext.split("---")[1]
    assert "inheritMcp: true" in ext
    assert "commandExecutionPolicy: off" in ext
    audit = agents["critical-commit-audit.md"]
    assert "tools: [read_file, edit_file, write_file, run_command, send_message]" in audit
    assert "commandExecutionPolicy: sandbox" in audit


def test_tree_diff_detects_nested_file_content_drift(tmp_path: Path) -> None:
    src = tmp_path / ".claude" / "skills"
    dst = tmp_path / ".cursor" / "skills"
    (src / "demo" / "references").mkdir(parents=True)
    (dst / "demo" / "references").mkdir(parents=True)
    (src / "demo" / "SKILL.md").write_text("canonical\n", encoding="utf-8")
    (dst / "demo" / "SKILL.md").write_text("stale\n", encoding="utf-8")
    (src / "demo" / "references" / "guide.md").write_text("same\n", encoding="utf-8")
    (dst / "demo" / "references" / "guide.md").write_text("same\n", encoding="utf-8")

    assert sync_assistant_trees._diff(src, dst, "tree") == ["differs: skills/demo/SKILL.md"]


def test_sync_ignores_interpreter_caches(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(sync_assistant_trees, 'ROOT', tmp_path)
    src, dst = tmp_path / 'src', tmp_path / 'dst'
    (src / 'demo/__pycache__').mkdir(parents=True)
    (src / 'demo/SKILL.md').write_text('same')
    (src / 'demo/__pycache__/generated.pyc').write_bytes(b'cache')
    sync_assistant_trees._copy_cursor_target(src, dst, 'tree')
    assert not (dst / 'demo/__pycache__').exists()
    assert sync_assistant_trees._diff(src, dst, 'tree') == []


def test_tree_diff_detects_nested_missing_and_stale_files(tmp_path: Path) -> None:
    src = tmp_path / ".claude" / "skills"
    dst = tmp_path / ".cursor" / "skills"
    (src / "demo" / "references").mkdir(parents=True)
    (dst / "demo" / "references").mkdir(parents=True)
    (src / "demo" / "references" / "expected.md").write_text("expected\n", encoding="utf-8")
    (dst / "demo" / "references" / "stale.md").write_text("stale\n", encoding="utf-8")

    assert sync_assistant_trees._diff(src, dst, "tree") == [
        "missing in .cursor: skills/demo/references/expected.md",
        "stale in .cursor: skills/demo/references/stale.md",
    ]


def test_tree_diff_detects_missing_empty_directory(tmp_path: Path) -> None:
    src = tmp_path / ".claude" / "skills"
    dst = tmp_path / ".cursor" / "skills"
    (src / "demo" / "empty").mkdir(parents=True)
    (dst / "demo").mkdir(parents=True)

    assert sync_assistant_trees._diff(src, dst, "tree") == [
        "missing in .cursor: skills/demo/empty/"
    ]


def test_tree_diff_detects_stale_empty_directory(tmp_path: Path) -> None:
    src = tmp_path / ".claude" / "skills"
    dst = tmp_path / ".cursor" / "skills"
    (src / "demo").mkdir(parents=True)
    (dst / "demo" / "empty").mkdir(parents=True)

    assert sync_assistant_trees._diff(src, dst, "tree") == [
        "stale in .cursor: skills/demo/empty/"
    ]


def test_file_diff_detects_stale_generated_files(tmp_path: Path) -> None:
    src = tmp_path / ".claude" / "commands"
    dst = tmp_path / ".cursor" / "commands"
    src.mkdir(parents=True)
    dst.mkdir(parents=True)
    (src / "spec.md").write_text("canonical\n", encoding="utf-8")
    (dst / "spec.md").write_text("canonical\n", encoding="utf-8")
    (dst / "old.md").write_text("stale\n", encoding="utf-8")

    assert sync_assistant_trees._diff(src, dst, "files") == [
        "stale in .cursor: commands/old.md"
    ]


def test_rules_diff_detects_stale_md_file(tmp_path: Path) -> None:
    src = tmp_path / ".claude" / "rules"
    dst = tmp_path / ".cursor" / "rules"
    src.mkdir(parents=True)
    dst.mkdir(parents=True)
    (src / "style.md").write_text("canonical\n", encoding="utf-8")
    (dst / "style.mdc").write_text("canonical\n", encoding="utf-8")
    (dst / "old.md").write_text("stale\n", encoding="utf-8")

    assert sync_assistant_trees._diff(src, dst, "rules") == [
        "stale in .cursor: rules/old.md"
    ]


def test_file_diff_detects_stale_unexpected_extension(tmp_path: Path) -> None:
    src = tmp_path / ".claude" / "commands"
    dst = tmp_path / ".cursor" / "commands"
    src.mkdir(parents=True)
    dst.mkdir(parents=True)
    (src / "spec.md").write_text("canonical\n", encoding="utf-8")
    (dst / "spec.md").write_text("canonical\n", encoding="utf-8")
    (dst / "unexpected.txt").write_text("stale\n", encoding="utf-8")

    assert sync_assistant_trees._diff(src, dst, "files") == [
        "stale in .cursor: commands/unexpected.txt"
    ]


def test_diff_tree_detects_nested_content_drift(tmp_path: Path) -> None:
    source = tmp_path / "source"
    mirror = tmp_path / "mirror"
    (source / "skill" / "references").mkdir(parents=True)
    (mirror / "skill" / "references").mkdir(parents=True)
    (source / "skill" / "references" / "guide.md").write_text("canonical", encoding="utf-8")
    (mirror / "skill" / "references" / "guide.md").write_text("stale", encoding="utf-8")

    assert sync_assistant_trees._diff_tree(source, mirror, "mirror") == [
        "differs: mirror/skill/references/guide.md"
    ]


def test_codex_agent_renderer_produces_valid_toml(tmp_path: Path) -> None:
    source = tmp_path / "reviewer.md"
    source.write_text(
        "---\nname: reviewer\ndescription: Review carefully.\n---\n\n"
        "Check correctness and cite evidence.\n",
        encoding="utf-8",
    )

    rendered = sync_assistant_trees._render_codex_agent(source)
    parsed = tomllib.loads(rendered)
    assert parsed == {
        "name": "reviewer",
        "description": "Review carefully.",
        "developer_instructions": "Check correctness and cite evidence.\n",
    }


def test_an_agent_without_a_shell_tool_gets_none_in_any_tree() -> None:
    """Cursor has no per-agent tool list; readonly is the strictest limit it offers."""
    root = sync_assistant_trees.ROOT
    canonical = root / ".claude" / "agents" / "session-option-reviewer.md"
    assert "\ntools: Read, Grep, Glob\n" in canonical.read_text(encoding="utf-8")
    codex = tomllib.loads(sync_assistant_trees._render_codex_agent(canonical))
    assert codex["features"] == {"shell_tool": False}
    antigravity = sync_assistant_trees._antigravity_expected("agents")["session-option-reviewer.md"]
    assert "run_command" not in antigravity and "commandExecutionPolicy: off" in antigravity
    cursor = (root / ".cursor" / "agents" / "session-option-reviewer.md").read_text(encoding="utf-8")
    assert "\nreadonly: true\n" in cursor
    writer = tomllib.loads(sync_assistant_trees._render_codex_agent(root / ".claude" / "agents" / "critical-commit-audit.md"))
    assert "features" not in writer


def test_a_file_name_is_not_rewritten_into_a_command_name() -> None:
    rewrite = sync_assistant_trees._rewriter({"plan": "sdlc:plan"})
    for text in ("<scratch>/plan.json", "{out}/plan.md", "/plan/items"):
        assert rewrite(text, {}) == text
    assert rewrite("Run /plan. Then `/plan`, (/plan) or /plan", {}) == \
        "Run /sdlc:plan. Then `/sdlc:plan`, (/sdlc:plan) or /sdlc:plan"


def test_no_plugin_text_names_a_file_with_a_colon() -> None:
    """On Windows, sdlc:plan.json is a hidden stream of an empty file named sdlc."""
    names = "|".join(re.escape(name) for name in set(sync_assistant_trees.reference_map().values()))
    broken = re.compile(rf"/(?:{names})\.\w")
    found = [f"{family}/{path}: {m.group(0)}" for family, files in sync_assistant_trees.plugins_expected().items()
             for path, data in files.items() if path.endswith(".md") for m in broken.finditer(data.decode("utf-8"))]
    assert found == []


def test_generated_files_keep_their_bytes_when_only_line_endings_differ(tmp_path: Path) -> None:
    directory = tmp_path / "agents"
    directory.mkdir()
    (directory / "same.md").write_bytes(b"line one\r\nline two\r\n")
    (directory / "changed.md").write_bytes(b"old\r\n")
    (directory / "stale.md").write_bytes(b"gone\n")
    (directory / "stale-dir").mkdir()

    sync_assistant_trees._write_generated(directory, {
        "same.md": "line one\nline two\n",
        "changed.md": "new\n",
        "added.md": "added\n",
    })

    assert (directory / "same.md").read_bytes() == b"line one\r\nline two\r\n"
    assert (directory / "changed.md").read_bytes() == b"new\n"
    assert (directory / "added.md").read_bytes() == b"added\n"
    assert not (directory / "stale.md").exists()
    assert not (directory / "stale-dir").exists()

def test_tree_writer_keeps_bytes_when_only_line_endings_differ(tmp_path: Path) -> None:
    root = tmp_path / "skills"
    (root / "go").mkdir(parents=True)
    (root / "go" / "SKILL.md").write_bytes(b"same\r\ntext\r\n")
    (root / "go" / "old.md").write_bytes(b"gone\n")
    (root / "gone" / "__pycache__").mkdir(parents=True)
    (root / "gone" / "SKILL.md").write_bytes(b"stale\n")
    (root / "fix").mkdir()
    (root / "fix" / "SKILL.md").write_bytes(b"old\r\n")

    sync_assistant_trees._write_tree(root, {
        "go/SKILL.md": b"same\ntext\n",
        "fix/SKILL.md": b"new\n",
        "resume/scripts/harvest.py": b"print()\n",
    })

    assert (root / "go" / "SKILL.md").read_bytes() == b"same\r\ntext\r\n"
    assert (root / "fix" / "SKILL.md").read_bytes() == b"new\n"
    assert (root / "resume" / "scripts" / "harvest.py").read_bytes() == b"print()\n"
    assert not (root / "go" / "old.md").exists()
    assert not (root / "gone").exists()
