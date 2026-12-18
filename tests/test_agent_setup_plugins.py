"""Skills, commands and agents a Claude Code plugin ships get no second copy in ~/.claude."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import agent_setup as setup

FLAT = (".agents/skills", ".gemini/config/skills", ".gemini/antigravity-cli/skills")


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")
    return path


def skill_text(name: str, body: str = "Body.") -> str:
    return f"---\nname: {name}\ndescription: Demo\n---\n\n{body}\n"


def entry(name: str, **extra) -> dict:
    return {"id": name, "source": f".claude/skills/{name}", "pack": "global", "global": True, "projects": [], **extra}


class Workspace:
    """A framework whose sdlc plugin ships one command and one agent, with a second of each unshipped."""

    def __init__(self, tmp_path: Path):
        self.framework, self.projects, self.user, self.state = (tmp_path / n for n in ("framework", "projects", "user", "state"))
        self.projects.mkdir()
        self.user.mkdir()
        write(self.framework / ".agent/setup/global-instructions.md", "Use project instructions.\n")
        for name in ("demo", "loose"):
            write(self.framework / f".claude/skills/{name}/SKILL.md", skill_text(name))
        for name in ("spec", "swarm"):
            write(self.framework / f".claude/commands/{name}.md", f"---\ndescription: {name}\n---\n\nRun {name}.\n")
        for name in ("auditor", "external-x"):
            write(self.framework / f".claude/agents/{name}.md", f"---\nname: {name}\ndescription: {name}\n---\n\nReview.\n")
        self.catalog(entry("demo"), entry("loose"))

    def catalog(self, *entries: dict) -> None:
        write(self.framework / ".agent/setup/library.json", json.dumps({"skills": list(entries)}))

    def package(self) -> None:
        """Move demo, spec and auditor into plugins, as the generator does."""
        self.catalog(entry("demo", family="git"), entry("loose"))
        write(self.framework / ".claude-plugin/marketplace.json", json.dumps({"name": "market", "plugins": [{"name": "git"}, {"name": "sdlc"}]}))
        write(self.framework / "plugins/sdlc/commands/spec.md", "Run spec.\n")
        write(self.framework / "plugins/sdlc/agents/auditor.md", "Review.\n")

    def plan(self, scope: str = "global", **options) -> dict:
        return setup.build_plan(self.framework, self.projects, self.user, self.state, scope=scope, **options)

    def apply(self, plan: dict) -> Path:
        run = setup.apply_operations(plan["operations"], self.state, [self.projects, self.user])
        for target in plan["targets"]:
            setup.save_ownership(self.state, run, Path(target))
        return run

    def enable(self, *plugins: str, enabled: bool = True, assets: tuple[str, ...] = ("skills/demo/SKILL.md", "commands/spec.md", "agents/auditor.md")) -> None:
        cache = self.user / ".claude/plugins/cache"
        for plugin in plugins:
            (cache / plugin).mkdir(parents=True, exist_ok=True)
            for asset in assets:
                write(cache / plugin / asset, "Shipped.\n")
        write(self.user / ".claude/plugins/installed_plugins.json",
              json.dumps({"version": 2, "plugins": {p: [{"scope": "user", "version": "1.0.0", "installPath": str(cache / p)}] for p in plugins}}))
        write(self.user / ".claude/settings.json", json.dumps({"enabledPlugins": {p: enabled for p in plugins}}))


@pytest.fixture
def space(tmp_path):
    return Workspace(tmp_path)


def relatives(plan: dict, *actions: str) -> set[str]:
    return {op["relative"] for op in plan["operations"] if not actions or op["action"] in actions}


def reports(plan: dict, kind: str) -> dict[str, str]:
    return {d.get("skill") or d.get("plugin") or d.get("repo"): d["reason"] for d in plan["diagnostics"] if d.get("kind") == kind}


def content(plan: dict, relative: str) -> str:
    import base64
    return base64.b64decode(next(op["content"] for op in plan["operations"] if op["relative"] == relative)).decode()


def test_plugin_shipped_assets_get_no_claude_copy_but_other_harnesses_do(space):
    space.package()
    planned = relatives(space.plan())
    assert not planned & {".claude/skills/demo/SKILL.md", ".claude/skills/framework-spec/SKILL.md",
                          ".claude/commands/spec.md", ".claude/agents/auditor.md"}
    for tree in FLAT:
        assert {f"{tree}/demo/SKILL.md", f"{tree}/framework-spec/SKILL.md"} <= planned
    assert {".cursor/commands/spec.md", ".cursor/agents/auditor.md", ".codex/agents/auditor.toml"} <= planned
    assert not any(rel.startswith(".cursor/skills/") for rel in planned)


def test_assets_no_plugin_ships_keep_their_claude_copy(space):
    space.package()
    assert {".claude/skills/loose/SKILL.md", ".claude/skills/framework-swarm/SKILL.md",
            ".claude/commands/swarm.md", ".claude/agents/external-x.md"} <= relatives(space.plan(), "create")


def test_owned_claude_copies_are_planned_as_deletes_and_converge(space):
    space.apply(space.plan())
    space.package()
    plan = space.plan()
    gone = {".claude/skills/demo/SKILL.md", ".claude/skills/framework-spec/SKILL.md", ".claude/commands/spec.md", ".claude/agents/auditor.md"}
    assert relatives(plan, "delete") == gone
    run = space.apply(plan)
    assert not any((space.user / rel).exists() for rel in gone)
    assert (space.user / ".agents/skills/demo/SKILL.md").is_file()
    assert not relatives(space.plan(), "create", "update", "delete", "conflict")
    assert setup.rollback(run, [space.projects, space.user])["ok"]
    assert all((space.user / rel).is_file() for rel in gone)


def test_edited_and_unowned_claude_copies_stay_and_are_reported(space):
    space.apply(space.plan())
    write(space.user / ".claude/commands/spec.md", "My own spec.\n")
    space.package()
    write(space.framework / "plugins/sdlc/agents/mine.md", "Review.\n")
    write(space.framework / ".claude/agents/mine.md", "---\nname: mine\ndescription: Mine\n---\n\nReview.\n")
    write(space.user / ".claude/agents/mine.md", "Hand written.\n")
    plan = space.plan()
    assert not relatives(plan) & {".claude/commands/spec.md", ".claude/agents/mine.md"}
    kept = reports(plan, "tier-review")
    assert "edited" in kept["spec"] and "unowned" in kept["mine"]


def external(space: Workspace) -> Path:
    owner = space.projects / "flow-repo"
    write(owner / ".claude-plugin/marketplace.json", json.dumps({"name": "flow-market", "plugins": [{"name": "task"}]}))
    write(owner / "plugin/skills/next/SKILL.md",
          skill_text("next", "Then /task:work, or `task:work`. Ask task:reviewer. See [work](../work/SKILL.md)."))
    write(owner / "plugin/skills/work/SKILL.md", skill_text("work", "From the owner."))
    space.catalog(*(entry(f"task-{n}", plugin="task", external={"repo": "flow-repo", "source": f"plugin/skills/{n}"}) for n in ("next", "work")))
    return owner


def test_external_skills_come_from_the_owning_repo_under_their_flat_names(space):
    external(space)
    plan = space.plan()
    for tree in FLAT:
        text = content(plan, f"{tree}/task-next/SKILL.md")
        assert "name: task-next" in text
        assert "/task-work, or `task-work`" in text and "](../task-work/SKILL.md)" in text
        assert "task:reviewer" in text  # An agent, not a skill with a flat copy.
        assert "From the owner." in content(plan, f"{tree}/task-work/SKILL.md")
    assert not any(rel.startswith(".claude/skills/task-") for rel in relatives(plan))


def test_external_source_wins_over_a_framework_copy(space):
    external(space)
    write(space.framework / ".claude/skills/task-work/SKILL.md", skill_text("task-work", "Stale copy."))
    assert "From the owner." in content(space.plan(), ".agents/skills/task-work/SKILL.md")


def test_missing_owning_repo_falls_back_to_the_framework_copy_and_says_so(space):
    space.catalog(entry("demo", external={"repo": "absent", "source": "plugin/skills/demo"}))
    plan = space.plan()
    assert "Body." in content(plan, ".agents/skills/demo/SKILL.md")
    assert ".claude/skills/demo/SKILL.md" in relatives(plan, "create")  # No plugin ships it yet.
    assert "library copy" in reports(plan, "external-source")["demo"]


def test_missing_owning_repo_and_library_copy_keeps_what_is_installed(space):
    owner = external(space)
    space.apply(space.plan())
    owner.rename(space.projects.parent / "moved")
    plan = space.plan()
    assert not any("task-next" in rel for rel in relatives(plan))
    assert "kept" in reports(plan, "external-source")["task-next"]


def test_external_source_cannot_leave_its_repo(space):
    external(space)
    space.catalog(entry("task-next", plugin="task", external={"repo": "flow-repo", "source": "../../private"}))
    with pytest.raises(ValueError, match="external source"):
        space.plan()


def test_uncommitted_owning_repo_is_reported(space):
    owner = external(space)
    subprocess.run(["git", "init", "-q", str(owner)], check=True)
    assert "uncommitted" in reports(space.plan(), "external-source")["flow-repo"]


def test_missing_plugins_are_reported_and_block_the_apply(space):
    space.apply(space.plan())
    space.package()
    plan = space.plan()
    assert set(reports(plan, "plugin-missing")) == {"git@market", "sdlc@market"}
    check = lambda: setup.validate_plan(plan, space.projects, space.user, space.framework)
    with pytest.raises(ValueError, match="git@market.*sdlc@market"):
        check()
    space.enable("git@market", "sdlc@market", enabled=False)
    with pytest.raises(ValueError, match="git@market"):
        check()
    space.enable("git@market", "sdlc@other")
    with pytest.raises(ValueError, match="sdlc@market"):
        check()
    space.enable("git@market", "sdlc@market")
    check()
    assert not reports(space.plan(), "plugin-missing")


def test_apply_command_refuses_before_writing(space, capsys):
    space.apply(space.plan())
    space.package()
    path = space.state / "plan.json"
    setup.write_json(path, space.plan())
    with pytest.raises(SystemExit):
        setup.main(["apply", "--input", str(path), "--projects-root", str(space.projects), "--user-root", str(space.user),
                    "--framework", str(space.framework), "--state", str(space.state)])
    assert "git@market" in capsys.readouterr().err
    assert (space.user / ".claude/skills/demo/SKILL.md").is_file()


def test_a_plan_without_plugin_deletes_applies_without_the_plugins(space):
    space.package()
    plan = space.plan()
    assert reports(plan, "plugin-missing") and not relatives(plan, "delete")
    setup.validate_plan(plan, space.projects, space.user, space.framework)


def project(space: Workspace, name: str = "app") -> Path:
    root = space.projects / name
    write(root / "pyproject.toml", f'[project]\nname="{name}"\n')
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    return root


def test_project_gets_no_plugin_shipped_skill(space):
    root = project(space)
    space.catalog(entry("demo", family="rust", **{"global": False, "projects": ["app"]}),
                  entry("loose", **{"global": False, "projects": ["app"]}))
    planned = {op["relative"] for op in space.plan("projects")["operations"] if Path(op["path"]).is_relative_to(root)}
    assert not any("/demo/" in rel for rel in planned)
    assert ".claude/skills/loose/SKILL.md" in planned


def test_existing_project_copy_of_a_plugin_shipped_skill_is_left_alone(space):
    root = project(space)
    opted = {"global": False, "projects": ["app"]}
    space.catalog(entry("demo", **opted))
    space.apply(space.plan("projects"))
    (root / ".agents/skills/demo/SKILL.md").unlink()
    space.catalog(entry("demo", family="rust", **opted))
    assert not any("/demo/" in op["relative"] for op in space.plan("projects")["operations"])
    assert (root / ".claude/skills/demo/SKILL.md").is_file()


GENERATOR = """import shutil
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
def sync(check=False):
    source = ROOT / '.claude/skills'
    list(source.iterdir())
    for tree in ('.agents/skills', '.cursor/skills'):
        shutil.rmtree(ROOT / tree, ignore_errors=True)
        shutil.copytree(source, ROOT / tree)
    return 0
def sync_cursor_to_claude(check=False):
    source = ROOT / '.cursor/skills'
    list(source.iterdir())
    for tree in ('.agents/skills', '.claude/skills'):
        shutil.rmtree(ROOT / tree, ignore_errors=True)
        shutil.copytree(source, ROOT / tree)
    return 0
"""


@pytest.mark.parametrize("canonical", [".claude", ".cursor"])
@pytest.mark.parametrize("tree", [".claude", ".agents", ".cursor"])
@pytest.mark.parametrize("other_skill", [True, False])
def test_a_repo_generator_neither_deletes_nor_mirrors_a_plugin_shipped_skill(space, canonical, tree, other_skill):
    root = project(space)
    script = write(root / "scripts/sync_assistant_trees.py", GENERATOR)
    if other_skill:
        write(root / canonical / "skills/own/SKILL.md", skill_text("own"))
    mine = write(root / tree / "skills/demo/SKILL.md", skill_text("demo", "Hand written."))
    write(space.framework / ".agent/setup/library.json", json.dumps({
        "skills": [entry("demo", family="rust", **{"global": False, "projects": ["app"]})],
        "project_sync_contracts": {"app": {"sha256": setup.digest(script.read_bytes()), "canonical": canonical}}}))
    plan = space.plan("projects")
    assert not [op for op in plan["operations"] if "/demo/" in op["relative"]]
    space.apply(plan)
    assert "Hand written." in mine.read_text(encoding="utf-8")


@pytest.mark.parametrize("canonical", [".claude", ".cursor"])
@pytest.mark.parametrize("folder_exists", [True, False])
def test_a_repo_generator_deletes_only_unedited_files_the_installer_wrote(space, canonical, folder_exists):
    root = project(space)
    script = write(root / "scripts/sync_assistant_trees.py", GENERATOR)
    if folder_exists:
        write(root / canonical / "skills/own/SKILL.md", skill_text("own"))
    tree = ".agents/skills"
    # The project opts in to none of the library names. The library doesn't know "mine".
    paths = {name: write(root / tree / name / "SKILL.md", skill_text(name, "Hand written.")) for name in ("demo", "mine", "edited", "stale")}
    ledger = {f"{tree}/{name}/SKILL.md": {"sha256": setup.digest(paths["stale"].read_bytes().replace(b"stale", name.encode())), "content": ""}
              for name in ("edited", "stale")}
    write(paths["edited"], skill_text("edited", "Changed by hand."))
    setup.write_json(space.state / "targets" / (setup.digest(str(root.resolve()).encode())[:20] + ".json"), {"root": str(root), "files": ledger})
    write(space.framework / ".agent/setup/library.json", json.dumps({
        "skills": [entry("demo"), entry("edited"), entry("stale")],
        "project_sync_contracts": {"app": {"sha256": setup.digest(script.read_bytes()), "canonical": canonical}}}))
    plan = space.plan("projects")
    assert relatives(plan, "delete") == {f"{tree}/stale/SKILL.md"}
    reported = " ".join(d["skill"] + " " + d["reason"] for d in plan["diagnostics"] if d.get("kind", "").startswith("tier-"))
    assert "demo unowned" in reported and "edited edited" in reported
    space.apply(plan)
    assert [name for name, path in paths.items() if path.is_file()] == ["demo", "mine", "edited"]


def test_an_edit_merged_with_a_library_update_still_counts_as_an_edit(space):
    source = {".claude/commands/spec.md": space.framework / ".claude/commands/spec.md",
              ".claude/skills/demo/SKILL.md": space.framework / ".claude/skills/demo/SKILL.md"}
    for path in source.values():
        write(path, path.read_text(encoding="utf-8") + "\nOne.\n\nTwo.\n\nThree.\n")
    space.apply(space.plan())
    for rel in source:
        write(space.user / rel, (space.user / rel).read_text(encoding="utf-8").replace("One.", "My one."))
    for version in ("Third.", "Newest."):
        for path in source.values():
            write(path, path.read_text(encoding="utf-8").replace("Three.", version).replace("Third.", version))
        plan = space.plan()
        assert set(source) <= relatives(plan, "update")
        space.apply(plan)
        for rel in source:
            text = (space.user / rel).read_text(encoding="utf-8")
            assert "My one." in text and version in text
    space.package()
    plan = space.plan()
    assert not set(source) & relatives(plan)
    assert "edited" in reports(plan, "tier-review")["spec"] and "edited" in reports(plan, "tier-review")["demo"]


def test_an_outdated_plugin_does_not_unlock_the_delete(space):
    space.apply(space.plan())
    space.package()
    space.enable("git@market", "sdlc@market", assets=("commands/spec.md",))
    plan = space.plan()
    missing = reports(plan, "plugin-missing")
    assert "skills/demo/SKILL.md" in missing["git@market"] and "agents/auditor.md" in missing["sdlc@market"]
    with pytest.raises(ValueError, match="skills/demo/SKILL.md"):
        setup.validate_plan(plan, space.projects, space.user, space.framework)


def test_a_plugin_of_the_same_name_from_another_marketplace_is_not_enough(space):
    owner = external(space)
    write(space.framework / ".claude/skills/task-work/SKILL.md", skill_text("task-work"))
    space.catalog(entry("task-work"))
    space.apply(space.plan())
    external(space)
    (owner / ".claude-plugin/marketplace.json").unlink()
    space.enable("task@unrelated", assets=("skills/work/SKILL.md",))
    plan = space.plan()
    assert ".claude/skills/task-work/SKILL.md" in relatives(plan, "delete")
    with pytest.raises(ValueError, match="marketplace"):
        setup.validate_plan(plan, space.projects, space.user, space.framework)


@pytest.mark.parametrize("data", [b"{broken", b"[]", b'\xef\xbb\xbf{"name": "flow-market"}'])
@pytest.mark.parametrize("scope", ["global", "projects"])
def test_an_unreadable_marketplace_does_not_stop_the_plan(space, data, scope):
    owner = external(space)
    (owner / ".claude-plugin/marketplace.json").write_bytes(data)
    plan = space.plan(scope)
    if scope == "global":
        assert set(reports(plan, "plugin-missing")) == {"task@flow-market" if b"flow-market" in data else "task"}


def test_links_in_nested_files_of_an_external_skill_follow_the_flat_names(space):
    owner = external(space)
    write(owner / "plugin/skills/next/references/guide.md", "[sibling](../../work/SKILL.md) [own](../work/notes.md)\n")
    write(owner / "plugin/skills/next/work/notes.md", "Own notes.\n")
    text = content(space.plan(), ".agents/skills/task-next/references/guide.md")
    assert "[sibling](../../task-work/SKILL.md)" in text and "[own](../work/notes.md)" in text


@pytest.mark.parametrize("repo", ["..", ".", "a/b"])
def test_external_repo_must_be_a_folder_name(space, repo):
    write(space.projects.parent / "plugin/skills/next/SKILL.md", skill_text("next"))
    space.catalog(entry("task-next", plugin="task", external={"repo": repo, "source": "plugin/skills/next"}))
    with pytest.raises(ValueError, match="external source"):
        space.plan()


def test_library_plugins_exist_in_a_marketplace():
    framework = Path(__file__).resolve().parents[1]
    library = json.loads((framework / ".agent/setup/library.json").read_text(encoding="utf-8"))
    market = {p["name"] for p in json.loads((framework / ".claude-plugin/marketplace.json").read_text(encoding="utf-8"))["plugins"]}
    shipped = setup.plugin_assets(framework, framework.parent, library)
    names = {plugin.partition("@")[0] for kind in shipped.values() for plugin, _ in kind.values()}
    for kind in shipped.values():
        for plugin, asset in kind.values():
            if plugin.endswith("@synthet-code-framework"):
                assert (framework / "plugins" / plugin.partition("@")[0] / asset).is_file(), asset
    assert names - {"task"} <= market and {"flow", "sdlc", "git"} <= names
    assert shipped["commands"]["spec"][0].startswith("sdlc@") and "run-subagent-review" not in shipped["commands"]
