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
