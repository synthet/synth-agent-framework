"""Family plugins, their manifests and the marketplace match the library."""

from __future__ import annotations

import importlib.util
import json
import re
import subprocess
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / "scripts" / "build_plugin_manifests.py"
spec = importlib.util.spec_from_file_location("build_plugin_manifests", SCRIPT)
assert spec is not None and spec.loader is not None
build_plugin_manifests = importlib.util.module_from_spec(spec)
spec.loader.exec_module(build_plugin_manifests)
SYNC = REPO_ROOT / "scripts" / "sync_assistant_trees.py"
sync_spec = importlib.util.spec_from_file_location("sync_assistant_trees_for_plugins", SYNC)
assert sync_spec is not None and sync_spec.loader is not None
sync_assistant_trees = importlib.util.module_from_spec(sync_spec)
sync_spec.loader.exec_module(sync_assistant_trees)
LIBRARY = json.loads((REPO_ROOT / ".agent" / "setup" / "library.json").read_text(encoding="utf-8"))
PLUGINS = REPO_ROOT / "plugins"


def test_manifests_match_the_generator_and_existing_trees() -> None:
    expected = build_plugin_manifests.documents(REPO_ROOT)
    for relative, document in expected.items():
        path = REPO_ROOT / relative
        assert json.loads(path.read_text(encoding="utf-8")) == document

    claude_root = REPO_ROOT / ".claude"
    cursor_root = REPO_ROOT / ".cursor"
    assert not (claude_root / ".mcp.json").exists()
    assert (claude_root / "skills").is_dir()
    assert (claude_root / "commands").is_dir()
    assert list((claude_root / "agents").glob("*.md"))
    assert (cursor_root / "skills").is_dir()
    assert (cursor_root / "rules").is_dir()
    assert (cursor_root / "commands").is_dir()
    assert list((cursor_root / "agents").glob("*.md"))
    assert expected[".cursor/.cursor-plugin/plugin.json"]["mcpServers"] == {}
    assert (REPO_ROOT / ".claude-plugin" / "marketplace.json").is_file()
    assert not (claude_root / ".claude-plugin").exists()
    assert (cursor_root / ".cursor-plugin" / "plugin.json").is_file()


def test_flow_plugin_ships_the_flow_skills_under_bare_names() -> None:
    expected = build_plugin_manifests.documents(REPO_ROOT)
    plugin = expected["plugins/flow/.claude-plugin/plugin.json"]
    assert plugin["name"] == "flow"
    market = expected[".claude-plugin/marketplace.json"]
    assert {"name": "flow", "source": "./plugins/flow", "description": plugin["description"]} in market["plugins"]
    sources = sorted(p.name[len("flow-"):] for p in (REPO_ROOT / ".claude" / "skills").glob("flow-*"))
    shipped = sorted(p.name for p in (REPO_ROOT / "plugins" / "flow" / "skills").iterdir())
    assert shipped == sources
    for verb in shipped:
        text = (REPO_ROOT / "plugins" / "flow" / "skills" / verb / "SKILL.md").read_text(encoding="utf-8")
        assert f"\nname: {verb}\n" in text
        assert "/flow-" not in text


def test_codex_marketplace_ships_session_workflows_with_helpers() -> None:
    docs = build_plugin_manifests.documents(REPO_ROOT)
    market = docs[".agents/plugins/marketplace.json"]
    required = {
        "flow": {"tracks": "scripts/collect.py", "review-sessions": "scripts/review.py",
                 "resume": "scripts/harvest.py"},
        "agent-ops": {"session-fanout": "scripts/fanout.py"},
        "cross-pc": {"move-sessions": None, "save-work": "scripts/save_work.py"},
    }
    assert {entry["name"] for entry in market["plugins"]} == set(required)
    for entry in market["plugins"]:
        name = entry["name"]
        assert entry["source"] == {"source": "local", "path": f"./plugins/{name}"}
        manifest = docs[f"plugins/{name}/.codex-plugin/plugin.json"]
        assert manifest["name"] == name
        assert manifest["version"] == docs[f"plugins/{name}/.claude-plugin/plugin.json"]["version"]
        for skill, helper in required[name].items():
            folder = PLUGINS / name / manifest["skills"] / skill
            assert (folder / "SKILL.md").is_file()
            if helper:
                assert (folder / helper).is_file()


@pytest.mark.parametrize(
    "skill", sorted((REPO_ROOT / ".claude" / "skills").glob("*/SKILL.md"))
    + sorted(PLUGINS.glob("*/skills/*/SKILL.md")),
    ids=lambda skill: skill.relative_to(REPO_ROOT).as_posix(),
)
def test_skill_frontmatter_is_portable_yaml(skill: Path) -> None:
    lines = skill.read_text(encoding="utf-8-sig").splitlines()
    assert lines[0] == "---", skill
    meta = yaml.safe_load("\n".join(lines[1:lines.index("---", 1)]))
    assert isinstance(meta, dict), skill
    assert meta["name"] == skill.parent.name
    assert isinstance(meta["description"], str) and meta["description"].strip()


def _live_skills() -> list[dict]:
    return [s for s in LIBRARY["skills"] if s.get("pack") != "retired"]


def test_every_live_skill_has_one_family_or_an_external_owner() -> None:
    for skill in _live_skills():
        owners = [key for key in ("family", "external") if skill.get(key)]
        assert len(owners) == 1, f"{skill['id']}: needs exactly one of family/external, has {owners}"
        if skill.get("external"):
            assert set(skill["external"]) == {"repo", "source"}, skill["id"]


def test_marketplace_lists_each_family_once_and_no_aggregate_plugin() -> None:
    market = json.loads((REPO_ROOT / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8"))
    names = [entry["name"] for entry in market["plugins"]]
    families = sorted({s["family"] for s in _live_skills() if s.get("family")})
    assert names == families
    assert "agent-workflow" not in names
    for entry in market["plugins"]:
        assert entry["source"] == f"./plugins/{entry['name']}"
    assert sorted(p.name for p in PLUGINS.iterdir() if p.is_dir()) == families


def test_family_names_are_unique_after_the_prefix_is_stripped() -> None:
    for family, ids in sync_assistant_trees.families().items():
        names = [sync_assistant_trees.plugin_name(family, skill_id) for skill_id in ids]
        assert len(names) == len(set(names)), family
        shipped = sorted(p.name for p in (PLUGINS / family / "skills").iterdir())
        assert shipped == sorted(names)
    assert sync_assistant_trees.plugin_name("decide", "decide") == "resolve"
    assert sync_assistant_trees.plugin_name("dev-tools", "task-env-package-tools") == "task-env-package-tools"


def test_sdlc_ships_the_framework_commands_and_review_agents_but_not_swarm_ones() -> None:
    commands = {p.stem for p in (REPO_ROOT / ".claude" / "commands").glob("*.md")}
    agents = {p.stem for p in (REPO_ROOT / ".claude" / "agents").glob("*.md")}
    shipped_commands = {p.stem for p in (PLUGINS / "sdlc" / "commands").glob("*.md")}
    shipped_agents = {p.stem for p in (PLUGINS / "sdlc" / "agents").glob("*.md")}
    assert shipped_commands == commands - sync_assistant_trees.EXTERNAL_COMMANDS
    moved = set(sync_assistant_trees.AGENT_FAMILIES)
    assert shipped_agents == {a for a in agents if not a.startswith("external-")} - moved
    assert {"critical-commit-audit", "pr-ready-hygiene"} <= shipped_agents


def test_an_agent_ships_with_the_family_that_uses_it() -> None:
    for agent, family in sync_assistant_trees.AGENT_FAMILIES.items():
        assert (REPO_ROOT / ".claude" / "agents" / f"{agent}.md").is_file()
        assert (PLUGINS / family / "agents" / f"{agent}.md").is_file()
        assert not (PLUGINS / "sdlc" / "agents" / f"{agent}.md").exists()


def test_plugin_references_resolve() -> None:
    task = {s["external"]["source"].rsplit("/", 1)[1] for s in _live_skills()
            if s.get("external", {}).get("repo") == "synthet-agent-flow"} | {"planner", "reviewer"}
    plugins = sorted({p.name for p in PLUGINS.iterdir() if p.is_dir()} | {"task"}, key=len, reverse=True)
    token = re.compile(r"(?<![\w./-])/?(" + "|".join(map(re.escape, plugins)) + r"):([a-z0-9][a-z0-9-]*)")
    external = {s["id"] for s in _live_skills() if s.get("external")}
    ids = {s["id"] for s in LIBRARY["skills"]}
    broken = []
    for path in PLUGINS.rglob("*.md"):
        text = path.read_text(encoding="utf-8")
        for match in token.finditer(text):
            plugin, name = match.groups()
            base = PLUGINS / plugin
            found = name in task if plugin == "task" else (
                (base / "skills" / name).is_dir() or (base / "commands" / f"{name}.md").is_file()
                or (base / "agents" / f"{name}.md").is_file())
            if not found:
                broken.append(f"{path.relative_to(PLUGINS).as_posix()}: {match.group(0)}")
        for link in re.findall(r"\]\((\.\./(?:skills/)?([a-z0-9][a-z0-9-]*)/[^)#\s]*)", text):
            target, skill_id = link
            if skill_id in ids and skill_id not in external and not (path.parent / target).resolve().exists():
                broken.append(f"{path.relative_to(PLUGINS).as_posix()}: {target}")
    assert broken == []


def _git(*args: str) -> str | None:
    result = subprocess.run(["git", *args], cwd=REPO_ROOT, capture_output=True, text=True)
    return result.stdout if result.returncode == 0 else None


def test_changed_plugins_bump_their_version() -> None:
    base = _git("merge-base", "HEAD", "origin/main")
    if base is None:
        pytest.skip("origin/main is not available (CI fetches it with fetch-depth: 0)")
    base = base.strip()
    changed = (_git("diff", "--name-only", base, "--", "plugins") or "").split()
    changed += (_git("ls-files", "--others", "--exclude-standard", "--", "plugins") or "").split()
    stale = []
    for family in sorted({path.split("/")[1] for path in changed if path.count("/") >= 2}):
        manifest = f"plugins/{family}/.claude-plugin/plugin.json"
        before = _git("show", f"{base}:{manifest}")
        if before is None or not (REPO_ROOT / manifest).is_file():
            continue
        now = json.loads((REPO_ROOT / manifest).read_text(encoding="utf-8"))["version"]
        if json.loads(before)["version"] == now:
            stale.append(f"{family} {now}")
    assert stale == [], f"plugins changed without a version bump: {stale}"
