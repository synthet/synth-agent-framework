"""skill_inventory reports where each skill loads from, who owns it, and duplicates, without writing."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / "scripts" / "skill_inventory.py"
spec = importlib.util.spec_from_file_location("skill_inventory", SCRIPT)
assert spec is not None and spec.loader is not None
skill_inventory = importlib.util.module_from_spec(spec)
sys.modules["skill_inventory"] = skill_inventory
spec.loader.exec_module(skill_inventory)

FOOTER = "\nResolve helper paths from this skill directory. Run project commands from the target workspace.\n"


def skill(root: Path, name: str, body: str = "Body.\n", footer: str = "", crlf: bool = False) -> Path:
    text = f"---\nname: {name}\ndescription: test\n---\n\n{body}{footer}"
    if crlf:
        text = text.replace("\n", "\r\n")
    path = root / name / "SKILL.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode())
    return path


@pytest.fixture()
def world(tmp_path: Path) -> dict[str, Path]:
    user, projects = tmp_path / "home", tmp_path / "projects"
    framework = projects / "framework"
    (framework / ".agent/setup").mkdir(parents=True)
    (framework / ".claude/commands").mkdir(parents=True)
    (framework / ".claude/commands/spec.md").write_text("# spec\n", encoding="utf-8")
    skill(framework / ".claude/skills", "decide", "Decide body.\n")
    library = {"skills": [{"id": "decide", "source": ".claude/skills/decide", "pack": "global", "global": True, "projects": []},
                          {"id": "go", "source": ".claude/skills/go", "pack": "retired", "global": False, "projects": []}]}
    (framework / ".agent/setup/library.json").write_text(json.dumps(library), encoding="utf-8")
    # A repo that ships its own plugin, and a repo with a project-only skill plus a seeded copy.
    skill(projects / "mailbox/plugin/skills", "agent-mail", "Mail body.\n")
    skill(projects / "app/.claude/skills", "app-only", "App body.\n")
    skill(projects / "app/.claude/skills", "decide", "Decide body.\n")
    # User level: a library skill installed with footer and CRLF, an orphan, a retired leftover.
    skill(user / ".claude/skills", "decide", "Decide body.\n", footer=FOOTER, crlf=True)
    skill(user / ".claude/skills", "go", "Go body.\n")
    skill(user / ".agents/skills", "mystery", "Who owns me.\n")
    skill(user / ".agents/skills", "agent-mail", "Mail body.\n", footer=FOOTER)
    # An enabled plugin whose skill `go` duplicates the flat ~/.claude/skills/go, and a disabled one.
    cache = user / ".claude/plugins/cache/fw-market/flow/0.5.0"
    skill(cache / "skills", "go", "Go body.\n")
    skill(user / ".claude/plugins/cache/fw-market/off/1.0.0/skills", "hidden", "Hidden.\n")
    installed = {"version": 2, "plugins": {
        "flow@fw-market": [{"scope": "user", "installPath": str(cache), "version": "0.5.0"}],
        "off@fw-market": [{"scope": "user", "installPath": str(user / ".claude/plugins/cache/fw-market/off/1.0.0"), "version": "1.0.0"}]}}
    (user / ".claude/plugins/installed_plugins.json").write_text(json.dumps(installed), encoding="utf-8")
    (user / ".claude/settings.json").write_text(json.dumps({"enabledPlugins": {"flow@fw-market": True, "off@fw-market": False}}), encoding="utf-8")
    return {"user": user, "projects": projects, "framework": framework, "state": tmp_path / "state"}


def build(world: dict[str, Path]) -> dict:
    return skill_inventory.build(world["user"], world["projects"], world["framework"], world["state"])


def by(report: dict, surface: str, name: str) -> dict:
    return next(e for e in report["skills"] if e["surface"] == surface and e["name"] == name)


def test_attributes_sources_and_ignores_footer_and_crlf(world: dict[str, Path]) -> None:
    report = build(world)
    decide = by(report, "claude", "decide")
    assert (decide["source_kind"], decide["source"], decide["content"]) == ("library", "framework:global", "same")
    mail = by(report, "codex", "agent-mail")
    assert (mail["source_kind"], mail["source"], mail["content"]) == ("repo-plugin", "mailbox", "same")
    assert by(report, "claude", "flow:go")["source_kind"] == "plugin"
    assert by(report, "claude", "go")["source"] == "framework:retired"


def test_orphans_and_disabled_plugins(world: dict[str, Path]) -> None:
    report = build(world)
    assert [(o["surface"], o["name"]) for o in report["orphans"]] == [("codex", "mystery")]
    assert not any(e["name"].endswith("hidden") for e in report["skills"])


def test_duplicates_within_a_surface(world: dict[str, Path]) -> None:
    report = build(world)
    groups = [sorted(d["names"]) for d in report["duplicates"] if d["surface"] == "claude"]
    assert ["flow:go", "go"] in groups


def test_project_copies_split_into_own_and_seeded(world: dict[str, Path]) -> None:
    app = next(p for p in build(world)["projects"] if p["project"] == "app")
    assert app["own"] == ["app-only"]
    assert app["seeded"] == ["decide"]


def test_ledger_ownership(world: dict[str, Path]) -> None:
    key = hashlib.sha256(str(world["user"].resolve()).encode()).hexdigest()[:20]
    targets = world["state"] / "targets"
    targets.mkdir(parents=True)
    ledger = {"root": str(world["user"]), "files": {".claude/skills/decide/SKILL.md": {"sha256": "x"}}}
    (targets / f"{key}.json").write_text(json.dumps(ledger), encoding="utf-8")
    report = build(world)
    assert by(report, "claude", "decide")["ledger"] is True
    assert by(report, "claude", "go")["ledger"] is False


def test_links_are_reported(world: dict[str, Path]) -> None:
    target = world["projects"] / "app/.claude/skills/app-only"
    link = world["user"] / ".claude/skills/linked-skill"
    try:
        os.symlink(target, link, target_is_directory=True)
    except OSError:
        if os.name != "nt":
            pytest.skip("symlinks need privileges on this machine")
        # A junction needs no privilege on Windows.
        subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], check=True, capture_output=True)
    entry = by(build(world), "claude", "linked-skill")
    assert Path(entry["link"]).resolve() == target.resolve()


def test_writes_nothing(world: dict[str, Path], tmp_path: Path) -> None:
    before = sorted((p.as_posix(), p.stat().st_mtime_ns) for p in tmp_path.rglob("*"))
    build(world)
    assert sorted((p.as_posix(), p.stat().st_mtime_ns) for p in tmp_path.rglob("*")) == before


def make_link(link: Path, target: Path) -> None:
    link.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.symlink(target, link, target_is_directory=True)
    except OSError:
        if os.name != "nt":
            pytest.skip("symlinks need privileges on this machine")
        subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], check=True, capture_output=True)


def ledger_for(state: Path, target: Path, files: list[str]) -> None:
    key = hashlib.sha256(str(target.resolve()).encode()).hexdigest()[:20]
    (state / "targets").mkdir(parents=True, exist_ok=True)
    ledger = {"root": str(target), "files": {f: {"sha256": "x"} for f in files}}
    (state / "targets" / f"{key}.json").write_text(json.dumps(ledger), encoding="utf-8")


def test_project_skills_listed_one_by_one(world: dict[str, Path]) -> None:
    app = world["projects"] / "app"
    skill(app / ".agents/skills", "decide", "Changed body.\n")
    make_link(app / ".cursor/skills/agent-mail", world["projects"] / "mailbox/plugin/skills/agent-mail")
    ledger_for(world["state"], app, [".claude/skills/decide/SKILL.md"])
    rows = {(e["root"], e["name"]): e for e in next(p for p in build(world)["projects"] if p["project"] == "app")["skills"]}
    own = rows[(".claude/skills", "app-only")]
    assert (own["level"], own["source_kind"], own["link"], own["ledger"]) == ("project", "repo-skill", None, False)
    seeded = rows[(".claude/skills", "decide")]
    assert (seeded["source_kind"], seeded["content"], seeded["ledger"]) == ("library", "same", True)
    assert rows[(".agents/skills", "decide")]["content"] == "differs"
    linked = rows[(".cursor/skills", "agent-mail")]
    assert Path(linked["link"]).resolve() == (world["projects"] / "mailbox/plugin/skills/agent-mail").resolve()
    assert linked["source_kind"] == "repo-plugin"
    text = skill_inventory.render(build(world))
    assert "app/.agents/skills/decide" in text and "differs" in text


def test_same_name_in_two_roots_is_a_duplicate_whatever_the_body(world: dict[str, Path]) -> None:
    skill(world["user"] / ".codex/skills", "mystery", "A different body.\n")
    dups = [d for d in build(world)["duplicates"] if d["surface"] == "codex"]
    assert [(d["names"], d["reason"]) for d in dups] == [(["mystery"], "same name")]
    assert len(dups[0]["paths"]) == 2


def test_writes_nothing_with_a_ledger(world: dict[str, Path], tmp_path: Path) -> None:
    ledger_for(world["state"], world["user"], [".claude/skills/decide/SKILL.md"])
    before = sorted((p.as_posix(), p.stat().st_mtime_ns) for p in tmp_path.rglob("*"))
    build(world)
    assert sorted((p.as_posix(), p.stat().st_mtime_ns) for p in tmp_path.rglob("*")) == before


def test_antigravity_combines_global_roots_and_detects_cross_root_duplicates(world: dict[str, Path]) -> None:
    skill(world["user"] / ".gemini/config/skills", "decide", "Decide body.\n")
    skill(world["user"] / ".gemini/antigravity-cli/skills", "decide", "Decide body.\n")
    skill(world["user"] / ".gemini/skills", "everypixel-only", "Only in gemini skills.\n")
    report = build(world)
    surfaces = {e["surface"] for e in report["skills"]}
    assert "gemini-config" not in surfaces
    assert "antigravity" in surfaces
    assert any(e["surface"] == "antigravity" and e["name"] == "everypixel-only" for e in report["skills"])
    dups = [d for d in report["duplicates"] if d["surface"] == "antigravity" and d["names"] == ["decide"]]
    assert len(dups) == 1
    assert dups[0]["reason"] == "same name"
    assert len(dups[0]["paths"]) == 2


def test_antigravity_plugins_and_plugins_json_respect_enablement(world: dict[str, Path]) -> None:
    user = world["user"]
    # Direct plugin in ~/.gemini/config/plugins: enabled by default.
    enabled_dir = user / ".gemini/config/plugins/flow-dir"
    (enabled_dir / "plugin.json").parent.mkdir(parents=True, exist_ok=True)
    (enabled_dir / "plugin.json").write_text(json.dumps({"name": "flow"}), encoding="utf-8")
    skill(enabled_dir / "skills", "status", "Flow status.\n")
    # Plugin shipped disabled in plugin.json, not overridden -> excluded.
    shipped_off = user / ".gemini/config/plugins/off-by-default"
    (shipped_off / ".antigravity-plugin").mkdir(parents=True, exist_ok=True)
    (shipped_off / ".antigravity-plugin/plugin.json").write_text(
        json.dumps({"name": "off-pack", "disabled": True}), encoding="utf-8"
    )
    skill(shipped_off / "skills", "hidden-off", "Hidden.\n")
    # Plugin disabled via config.json override -> excluded even though plugin.json has no disabled flag.
    config_off = user / ".gemini/config/plugins/disabled-in-config"
    (config_off / ".gemini-plugin").mkdir(parents=True, exist_ok=True)
    (config_off / ".gemini-plugin/plugin.json").write_text(json.dumps({"name": "muted"}), encoding="utf-8")
    skill(config_off / "skills", "hidden-muted", "Muted.\n")
    # Plugin declared via plugins.json with include_only and exclude.
    ext_root = world["projects"] / "framework/plugins"
    (ext_root / "decide/.antigravity-plugin").mkdir(parents=True, exist_ok=True)
    (ext_root / "decide/.antigravity-plugin/plugin.json").write_text(json.dumps({"name": "decide"}), encoding="utf-8")
    skill(ext_root / "decide/skills", "resolve", "Resolve body.\n")
    (ext_root / "rust/.antigravity-plugin").mkdir(parents=True, exist_ok=True)
    (ext_root / "rust/.antigravity-plugin/plugin.json").write_text(json.dumps({"name": "rust"}), encoding="utf-8")
    skill(ext_root / "rust/skills", "testing", "Rust testing.\n")
    (user / ".gemini/config/config.json").write_text(
        json.dumps({"plugins": {"disabled-in-config": {"enabled": False}}}), encoding="utf-8"
    )
    (user / ".gemini/config/plugins.json").write_text(
        json.dumps({"entries": [{"path": str(ext_root), "include_only": ["decide"]}]}), encoding="utf-8"
    )
    # Flat copy colliding with plugin skill flow:status.
    skill(user / ".gemini/config/skills", "flow-status", "Flat status.\n")

    report = build(world)
    agy_names = {e["name"] for e in report["skills"] if e["surface"] == "antigravity"}
    assert "flow:status" in agy_names
    assert "decide:resolve" in agy_names
    assert not any("hidden-off" in n or "hidden-muted" in n or "rust:" in n for n in agy_names)
    dups = [sorted(d["names"]) for d in report["duplicates"] if d["surface"] == "antigravity"]
    assert ["flow-status", "flow:status"] in dups


def test_gemini_cli_extensions_and_flat_duplicate(world: dict[str, Path]) -> None:
    user = world["user"]
    ext = user / ".gemini/extensions/agent-mail"
    ext.mkdir(parents=True, exist_ok=True)
    (ext / "gemini-extension.json").write_text(json.dumps({"name": "agent-mail", "version": "0.1.0"}), encoding="utf-8")
    skill(ext / "skills", "dispatch", "Mail dispatch.\n")
    disabled_ext = user / ".gemini/extensions/muted-ext"
    disabled_ext.mkdir(parents=True, exist_ok=True)
    (disabled_ext / "gemini-extension.json").write_text(json.dumps({"name": "muted-ext"}), encoding="utf-8")
    skill(disabled_ext / "skills", "muted-skill", "Muted.\n")
    (user / ".gemini/extensions/extension-enablement.json").write_text(
        json.dumps({"muted-ext": {"overrides": ["!*"]}}), encoding="utf-8"
    )
    skill(user / ".gemini/skills", "agent-mail-dispatch", "Flat dispatch.\n")

    report = build(world)
    gemini_names = {e["name"] for e in report["skills"] if e["surface"] == "gemini"}
    assert "agent-mail:dispatch" in gemini_names
    assert not any("muted-skill" in n for n in gemini_names)
    dups = [sorted(d["names"]) for d in report["duplicates"] if d["surface"] == "gemini"]
    assert ["agent-mail-dispatch", "agent-mail:dispatch"] in dups
