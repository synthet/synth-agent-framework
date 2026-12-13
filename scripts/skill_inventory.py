#!/usr/bin/env python3
"""Report where each installed skill loads from, who owns it, and what is duplicated. Read-only.

Surfaces group skill roots the way a harness loads them: Claude Code reads ~/.claude/skills, enabled plugins
and claude.ai-synced skills; Codex reads ~/.agents/skills and ~/.codex/skills; each Gemini root and Cursor
stand alone. Each skill is attributed to the framework library, a framework command alias, a repo's plugin,
a repo's own project skill, a plugin or a synced provider - or reported as an orphan. Project repos are split
into their own skills and copies seeded from the framework library.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("agent_setup", ROOT / "scripts" / "agent_setup.py")
assert _spec is not None and _spec.loader is not None
agent_setup = importlib.util.module_from_spec(_spec)
sys.modules.setdefault("agent_setup", agent_setup)
_spec.loader.exec_module(agent_setup)

FLAT_SURFACES = {
    "claude": [".claude/skills"],
    "codex": [".agents/skills", ".codex/skills"],
    "gemini-config": [".gemini/config/skills"],
    "antigravity": [".gemini/antigravity-cli/skills"],
    "gemini": [".gemini/skills"],
    "cursor": [".cursor/skills"],
}
PROJECT_ROOTS = [".claude/skills", ".agents/skills", ".cursor/skills"]
FOOTER = "Resolve helper paths from this skill directory. Run project commands from the target workspace."
_NAME_LINE = re.compile(r"^name:.*\n", re.MULTILINE)


def body_hash(path: Path) -> str | None:
    """Hash a SKILL.md ignoring line endings, the installer footer and the name line (renames keep the body)."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n")
    except OSError:
        return None
    text = _NAME_LINE.sub("", text.replace(FOOTER, ""), count=1)
    return hashlib.sha256(text.strip().encode()).hexdigest()


def _link_target(path: Path) -> str | None:
    if not agent_setup.linked(path):
        return None
    target = os.readlink(path)
    return target.removeprefix("\\\\?\\")  # junctions report \\?\C:\...


def _skill_dirs(root: Path):
    if not root.is_dir():
        return
    for child in sorted(root.iterdir(), key=lambda p: p.name):
        if not child.name.startswith(".") and (child / "SKILL.md").is_file():
            yield child


def _repos(projects_root: Path, framework: Path):
    if not projects_root.is_dir():
        return
    for repo in sorted(projects_root.iterdir(), key=lambda p: p.name):
        if repo.is_dir() and not repo.name.startswith((".", "_")) and not repo.name.endswith(".worktrees") \
                and repo.resolve() != framework.resolve():
            yield repo


def _sources(projects_root: Path, framework: Path) -> dict:
    library = json.loads((framework / ".agent/setup/library.json").read_text(encoding="utf-8"))
    lib = {e["id"]: (e["pack"], framework / e["source"] / "SKILL.md") for e in library["skills"]}
    commands = {"framework-" + p.stem for p in (framework / ".claude/commands").glob("*.md")}
    repo_plugin: dict[str, list] = {}
    repo_own: dict[str, list] = {}
    for repo in _repos(projects_root, framework):
        for skills in [repo / "plugin/skills", *sorted(repo.glob("plugins/*/skills"))]:
            for d in _skill_dirs(skills):
                repo_plugin.setdefault(d.name, []).append((repo.name, d / "SKILL.md"))
        for d in _skill_dirs(repo / ".claude/skills"):
            if d.name not in lib and d.name not in commands:
                repo_own.setdefault(d.name, []).append((repo.name, d / "SKILL.md"))
    return {"library": lib, "commands": commands, "repo_plugin": repo_plugin, "repo_own": repo_own}


def _enabled_plugin_dirs(user: Path) -> list[tuple[str, Path]]:
    def load(path: Path) -> dict:
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
    enabled = {k for k, on in load(user / ".claude/settings.json").get("enabledPlugins", {}).items() if on}
    installs = load(user / ".claude/plugins/installed_plugins.json").get("plugins", {})
    out = []
    for key in sorted(enabled):
        for install in installs.get(key, []):
            path = Path(install.get("installPath", ""))
            if path.is_dir():
                out.append((key, path))
    return out


def _attribute(entry: dict, sources: dict) -> None:
    name, path = entry["name"], Path(entry["path"])
    lib = sources["library"]

    def compare(source: Path) -> str:
        theirs = body_hash(source)
        return "missing" if theirs is None else "same" if theirs == body_hash(path) else "differs"

    if name in lib:
        pack, source = lib[name]
        entry.update(source_kind="library", source=f"framework:{pack}", content=compare(source))
    elif name in sources["commands"]:
        entry.update(source_kind="library-command", source="framework:command", content="n/a")
    elif name in sources["repo_plugin"]:
        repo, source = sources["repo_plugin"][name][0]
        entry.update(source_kind="repo-plugin", source=repo, content=compare(source))
    elif name in sources["repo_own"]:
        found = sources["repo_own"][name]
        entry.update(source_kind="repo-skill", source=",".join(r for r, _ in found), content=compare(found[0][1]))
    else:
        entry.update(source_kind="orphan", source=None, content="n/a")


def build(user: Path, projects_root: Path, framework: Path, state: Path) -> dict:
    sources = _sources(projects_root, framework)
    try:
        owned = agent_setup.owned_files(state, user) if state.is_dir() else {}
    except (OSError, ValueError):
        owned = {}
    skills: list[dict] = []
    for surface, roots in FLAT_SURFACES.items():
        for rel_root in roots:
            root = user / rel_root
            for d in _skill_dirs(root):
                entry = {"surface": surface, "level": "user", "name": d.name, "path": str(d / "SKILL.md"),
                         "link": _link_target(d),
                         "ledger": f"{rel_root}/{d.name}/SKILL.md" in owned}
                _attribute(entry, sources)
                skills.append(entry)
            if surface == "claude" and (root / "synced").is_dir():
                for bucket in sorted((root / "synced").iterdir()):
                    for d in _skill_dirs(bucket):
                        skills.append({"surface": "claude", "level": "user", "name": f"anthropic-skills:{d.name}",
                                       "path": str(d / "SKILL.md"), "link": None, "ledger": False,
                                       "source_kind": "synced", "source": "claude.ai", "content": "n/a"})
    for key, install in _enabled_plugin_dirs(user):
        plugin = key.split("@")[0]
        for d in _skill_dirs(install / "skills"):
            skills.append({"surface": "claude", "level": "plugin", "name": f"{plugin}:{d.name}",
                           "path": str(d / "SKILL.md"), "link": None, "ledger": False,
                           "source_kind": "plugin", "source": key, "content": "n/a"})
    synced_plugins = user / ".claude/plugins/synced"
    if synced_plugins.is_dir():
        for skills_dir in sorted(synced_plugins.glob("*/*/skills")):
            for d in _skill_dirs(skills_dir):
                skills.append({"surface": "claude", "level": "plugin", "name": f"{skills_dir.parent.name}:{d.name}",
                               "path": str(d / "SKILL.md"), "link": None, "ledger": False,
                               "source_kind": "synced", "source": "claude.ai", "content": "n/a"})

    duplicates, seen = [], set()
    for surface in sorted({e["surface"] for e in skills}):
        group = [e for e in skills if e["surface"] == surface]
        by_hash: dict[str, list[str]] = {}
        by_name: dict[str, list[str]] = {}
        for e in group:
            by_name.setdefault(e["name"], []).append(e["path"])
            h = body_hash(Path(e["path"]))
            if h:
                by_hash.setdefault(h, []).append(e["name"])
        for name, paths in sorted(by_name.items()):
            if len(paths) > 1:  # one name in two roots of a surface, whatever the bodies
                duplicates.append({"surface": surface, "names": [name], "reason": "same name", "paths": paths})
        pairs = [(names, "same body") for names in by_hash.values() if len(set(names)) > 1]
        flat = {e["name"] for e in group if ":" not in e["name"]}
        for e in group:
            if ":" in e["name"]:
                plugin, short = e["name"].rsplit(":", 1)
                for alias in (short, f"{plugin}-{short}"):
                    if alias in flat:
                        pairs.append(([e["name"], alias], "plugin and flat copy"))
        for names, reason in pairs:
            key = (surface, frozenset(names))
            if key not in seen:
                seen.add(key)
                duplicates.append({"surface": surface, "names": sorted(set(names)), "reason": reason})

    lib_names = set(sources["library"]) | sources["commands"]
    projects = []
    for repo in _repos(projects_root, framework):
        try:
            repo_owned = agent_setup.owned_files(state, repo) if state.is_dir() else {}
        except (OSError, ValueError):
            repo_owned = {}
        rows = []
        for rel in PROJECT_ROOTS:
            for d in _skill_dirs(repo / rel):
                entry = {"surface": "project", "level": "project", "project": repo.name, "root": rel,
                         "name": d.name, "path": str(d / "SKILL.md"), "link": _link_target(d),
                         "ledger": f"{rel}/{d.name}/SKILL.md" in repo_owned}
                _attribute(entry, sources)
                rows.append(entry)
        names = {e["name"] for e in rows}
        if names:
            projects.append({"project": repo.name, "own": sorted(names - lib_names), "seeded": sorted(names & lib_names),
                             "skills": rows})

    return {"skills": skills, "orphans": [e for e in skills if e["source_kind"] == "orphan"],
            "duplicates": duplicates, "links": [e for e in skills if e["link"]], "projects": projects}


def render(report: dict) -> str:
    lines = ["Surfaces:"]
    for surface in sorted({e["surface"] for e in report["skills"]}):
        group = [e for e in report["skills"] if e["surface"] == surface]
        kinds: dict[str, int] = {}
        for e in group:
            kinds[e["source_kind"]] = kinds.get(e["source_kind"], 0) + 1
        lines.append(f"  {surface}: {len(group)} skills ({', '.join(f'{k} {v}' for k, v in sorted(kinds.items()))})")
    lines.append(f"Orphans ({len(report['orphans'])}):")
    lines += [f"  {e['surface']}: {e['name']}" for e in report["orphans"]]
    lines.append(f"Duplicates ({len(report['duplicates'])}):")
    lines += [f"  {d['surface']}: {', '.join(d.get('paths') or d['names'])} ({d['reason']})" for d in report["duplicates"]]
    lines.append(f"Links ({len(report['links'])}):")
    lines += [f"  {e['surface']}: {e['name']} -> {e['link']}" for e in report["links"]]
    lines.append("Projects (own / seeded copies):")
    for p in report["projects"]:
        lines.append(f"  {p['project']}: {len(p['own'])} / {len(p['seeded'])}")
        for e in p["skills"]:
            link = f" -> {e['link']}" if e["link"] else ""
            ledger = " ledger" if e["ledger"] else ""
            lines.append(f"    {p['project']}/{e['root']}/{e['name']}: {e['source_kind']} {e['source'] or '-'}"
                         f" content={e['content']}{link}{ledger}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Report where each installed skill loads from (read-only).")
    parser.add_argument("--user", type=Path, default=Path.home())
    parser.add_argument("--projects-root", type=Path, default=ROOT.parent)
    parser.add_argument("--framework", type=Path, default=ROOT)
    parser.add_argument("--state", type=Path, default=ROOT / ".agent/local/setup")
    parser.add_argument("--json", action="store_true", help="print the full report as JSON")
    args = parser.parse_args(argv)
    report = build(args.user, args.projects_root, args.framework, args.state)
    print(json.dumps(report, indent=1) if args.json else render(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
