#!/usr/bin/env python3
"""Generate Cursor and Codex assets from the canonical Claude tree.

Single source of truth: author rules, commands, skills, and agents under
``.claude/``, then run this script. Re-running is idempotent.

Cursor mirrors all Claude assets. Codex receives repository skills under
``.agents/skills`` and custom subagents under ``.codex/agents``. Hand-authored
files such as ``.cursor/mcp.example.json`` and ``.codex/config.toml`` remain
untouched.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CLAUDE = ROOT / ".claude"
CURSOR = ROOT / ".cursor"
CODEX_SKILLS = ROOT / ".agents" / "skills"
CODEX_AGENTS = ROOT / ".codex" / "agents"
ANTIGRAVITY_RULES = ROOT / ".agents" / "rules"
ANTIGRAVITY_AGENTS = ROOT / ".agents" / "agents"
# Framework skills also ship as Claude Code plugins, one per family in
# .agent/setup/library.json ("family"), under plugins/<family>. Inside a plugin a
# skill drops its family prefix (flow-next -> /flow:next); other harnesses keep the
# flat .claude/skills/<id> names. Family assignment does not activate anything:
# the installer still decides delivery (T-3).
PLUGINS = ROOT / "plugins"
LIBRARY = ROOT / ".agent" / "setup" / "library.json"
# Plugin names that are not the id minus its family prefix.
RENAMED = {"decide": "resolve"}
# Owned by synthet-agent-swarm (skill-plugins T-6): sdlc does not ship them.
EXTERNAL_COMMANDS = frozenset({"check-subagents", "run-codex-review", "run-gemini-review", "run-subagent-review"})
EXTERNAL_AGENT_PREFIX = "external-"
# Ids that are also a CLI or folder name; their text is never rewritten.
_NEVER_REWRITE = frozenset({"agent-flow"})
# Ids with these prefixes are distinctive enough to rewrite as bare words.
_BARE_PREFIXES = ("flow-", "task-", "decide-", "cross-pc-")

# (source subdir, destination subdir, mode)
SUBDIRS = [
    ("commands", "commands", "files"),
    ("skills", "skills", "tree"),
    ("agents", "agents", "files"),
    ("rules", "rules", "rules"),
]

_FRONTMATTER_RE = re.compile(r"\A---\s*\n(.*?)\n---\s*\n?(.*)\Z", re.DOTALL)
_KEY_RE = re.compile(r"^([A-Za-z][A-Za-z0-9_-]*):\s*(.*)$")


def _reset_dir(path: Path) -> None:
    root = ROOT.resolve()
    resolved = path.resolve()
    if resolved == root or root not in resolved.parents:
        raise ValueError(f"refusing to reset path outside the repository: {resolved}")
    if path.exists():
        shutil.rmtree(path)
    path.mkdir(parents=True, exist_ok=True)


def _normalise(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _write_generated(directory: Path, files: dict[str, str]) -> None:
    """Make DIRECTORY hold exactly FILES, rewriting only files whose text changed.

    A file whose content matches apart from line endings keeps its bytes, so a
    checkout with core.autocrlf=true doesn't show unchanged mirrors as modified.
    """
    if not directory.is_dir():
        _reset_dir(directory)
    for entry in directory.iterdir():
        if entry.name in files:
            continue
        if entry.is_dir():
            shutil.rmtree(entry)
        else:
            entry.unlink()
    for name, text in files.items():
        path = directory / name
        if path.is_file() and _normalise(path.read_text(encoding="utf-8")) == _normalise(text):
            continue
        path.write_text(text, encoding="utf-8", newline="\n")


def _write_tree(root: Path, files: dict[str, bytes]) -> None:
    """Make ROOT hold exactly FILES (relative POSIX paths), rewriting only changed files.

    A file whose bytes match apart from line endings is left alone, so a checkout
    with core.autocrlf=true doesn't show unchanged generated files as modified.
    """
    keep_dirs = {"/".join(name.split("/")[:i]) for name in files for i in range(1, name.count("/") + 1)}
    if root.is_dir():
        for path in sorted(root.rglob("*"), reverse=True):
            relative = path.relative_to(root).as_posix()
            if (relative in files and path.is_file()) or (relative in keep_dirs and path.is_dir()):
                continue
            if path.is_dir() and not path.is_symlink():
                shutil.rmtree(path)
            else:
                path.unlink()
    for name, data in files.items():
        target = root / name
        if target.is_file() and target.read_bytes().replace(b"\r\n", b"\n") == data.replace(b"\r\n", b"\n"):
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)


def _parse_agent(md: Path) -> tuple[str, str, str]:
    text = _normalise(md.read_text(encoding="utf-8"))
    match = _FRONTMATTER_RE.match(text)
    if not match:
        raise ValueError(f"{md}: missing or unterminated YAML frontmatter")
    metadata: dict[str, str] = {}
    for line in match.group(1).splitlines():
        key_match = _KEY_RE.match(line)
        if key_match:
            metadata[key_match.group(1)] = key_match.group(2).strip().strip("\"'")
    name = metadata.get("name", "")
    description = metadata.get("description", "")
    if not name or not description:
        raise ValueError(f"{md}: agent frontmatter requires name and description")
    if name != md.stem:
        raise ValueError(f"{md}: agent name {name!r} must match file stem {md.stem!r}")
    body = match.group(2).strip()
    if '"""' in body:
        raise ValueError(f'{md}: agent body cannot contain TOML delimiter """')
    return name, description, body


def _agent_setup():
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from scripts import agent_setup
    return agent_setup


def _render_codex_agent(md: Path) -> str:
    name, description, body = _parse_agent(md)
    setup = _agent_setup()
    limits = setup.codex_agent_limits(setup.frontmatter(md.read_text(encoding="utf-8")))
    return (
        f"name = {json.dumps(name, ensure_ascii=False)}\n"
        f"description = {json.dumps(description, ensure_ascii=False)}\n"
        'developer_instructions = """\n'
        f"{body}\n"
        '"""\n'
        f"{limits}"
    )


def _copy_cursor_target(src: Path, dst: Path, mode: str) -> None:
    _reset_dir(dst)
    if mode == "tree":
        for child in sorted(src.iterdir()):
            if child.is_dir():
                shutil.copytree(child, dst / child.name, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo"))
            else:
                shutil.copy2(child, dst / child.name)
    elif mode == "rules":
        for md in sorted(src.glob("*.md")):
            shutil.copyfile(md, dst / f"{md.stem}.mdc")
    else:
        for md in sorted(src.glob("*.md")):
            shutil.copy2(md, dst / md.name)


def _sync_codex() -> None:
    _reset_dir(CODEX_SKILLS)
    for child in sorted((CLAUDE / "skills").iterdir()):
        if child.is_dir():
            shutil.copytree(child, CODEX_SKILLS / child.name, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo"))
        else:
            shutil.copy2(child, CODEX_SKILLS / child.name)
    _write_generated(CODEX_AGENTS, {
        f"{md.stem}.toml": _render_codex_agent(md)
        for md in sorted((CLAUDE / "agents").glob("*.md"))
    })


def _library_skills() -> list[dict]:
    if not LIBRARY.is_file():
        return []
    return [s for s in json.loads(LIBRARY.read_text(encoding="utf-8"))["skills"] if s.get("pack") != "retired"]


def plugin_name(family: str, skill_id: str) -> str:
    """A skill's name inside its family plugin."""
    if skill_id in RENAMED:
        return RENAMED[skill_id]
    return skill_id[len(family) + 1:] if skill_id.startswith(family + "-") else skill_id


def families() -> dict[str, list[str]]:
    """Family -> skill ids, from the library."""
    out: dict[str, list[str]] = {}
    for skill in _library_skills():
        if skill.get("family"):
            out.setdefault(skill["family"], []).append(skill["id"])
    return {family: sorted(ids) for family, ids in sorted(out.items())}


def _sdlc_commands() -> list[Path]:
    return [md for md in sorted((CLAUDE / "commands").glob("*.md")) if md.stem not in EXTERNAL_COMMANDS]


# Agents that ship in another family's plugin, next to the skills that start them. The rest ship in sdlc.
AGENT_FAMILIES = {"session-option-reviewer": "agent-ops"}


def _sdlc_agents() -> list[Path]:
    return [md for md in sorted((CLAUDE / "agents").glob("*.md")) if not md.stem.startswith(EXTERNAL_AGENT_PREFIX)]


def _family_agents(family: str) -> list[Path]:
    return [md for md in _sdlc_agents() if AGENT_FAMILIES.get(md.stem, "sdlc") == family]


def reference_map() -> dict[str, str]:
    """Flat skill or command name -> its plugin form (family:name)."""
    refs: dict[str, str] = {}
    for skill in _library_skills():
        skill_id = skill["id"]
        if skill_id in _NEVER_REWRITE:
            continue
        if skill.get("family"):
            refs[skill_id] = f"{skill['family']}:{plugin_name(skill['family'], skill_id)}"
        elif skill.get("plugin") == "task":
            refs[skill_id] = f"task:{plugin_name('task', skill_id)}"
    for md in _sdlc_commands():
        refs.setdefault(md.stem, f"sdlc:{md.stem}")
    return refs


def _rewriter(refs: dict[str, str]):
    ids = sorted(refs, key=len, reverse=True)
    alternation = "|".join(re.escape(i) for i in ids)
    # A bare word is rewritten only when its prefix is its own plugin (task-env-package-tools stays).
    bare = "|".join(re.escape(i) for i in ids if i.startswith(_BARE_PREFIXES) and i.startswith(refs[i].split(":")[0] + "-"))
    # Not a command: a path (/plan/x) or a file name (<scratch>/plan.json).
    slash = re.compile(rf"(?<![\w./:-])/({alternation})(?![\w/-]|\.\w)")
    tick = re.compile(rf"`({'|'.join(re.escape(i) for i in ids if '-' in i)})`")
    bare_re = re.compile(rf"(?<![\w./:`-])({bare})(?![\w/:-])") if bare else None

    def rewrite(text: str, local: dict[str, str]) -> str:
        text = re.sub(r"(\.\./(?:skills/)?)([a-z0-9][a-z0-9-]*)/", lambda m: m.group(1) + local.get(m.group(2), m.group(2)) + "/", text)
        text = slash.sub(lambda m: "/" + refs[m.group(1)], text)
        text = tick.sub(lambda m: f"`{refs[m.group(1)]}`", text)
        if bare_re is not None:
            text = bare_re.sub(lambda m: refs[m.group(1)], text)
        return text

    return rewrite


def _plugin_file(path: Path, rewrite, local: dict[str, str], name: str | None = None) -> bytes:
    data = path.read_bytes()
    if path.suffix != ".md":
        return data
    text = _normalise(data.decode("utf-8"))
    if name is not None:
        text = re.sub(r"(?m)^name: .*$", f"name: {name}", text, count=1)
    return rewrite(text, local).encode("utf-8")


def plugins_expected() -> dict[str, dict[str, bytes]]:
    """plugins/<family> -> {relative path: bytes} for skills/, commands/ and agents/."""
    rewrite = _rewriter(reference_map())
    out: dict[str, dict[str, bytes]] = {}
    for family, ids in families().items():
        local = {skill_id: plugin_name(family, skill_id) for skill_id in ids}
        files: dict[str, bytes] = {}
        for skill_id in ids:
            skill = CLAUDE / "skills" / skill_id
            for path in sorted(skill.rglob("*")):
                relative = path.relative_to(skill)
                if not path.is_file() or "__pycache__" in relative.parts or path.suffix in {".pyc", ".pyo"}:
                    continue
                name = local[skill_id] if relative.as_posix() == "SKILL.md" else None
                files[f"skills/{local[skill_id]}/{relative.as_posix()}"] = _plugin_file(path, rewrite, local, name)
        if family == "sdlc":
            for md in _sdlc_commands():
                files[f"commands/{md.name}"] = _plugin_file(md, rewrite, local)
        for md in _family_agents(family):
            files[f"agents/{md.name}"] = _plugin_file(md, rewrite, local)
        out[family] = files
    return out


_GENERATED = ("skills", "commands", "agents")


def _ships_plugins() -> bool:
    """Only the framework ships plugins; seeded projects don't grow plugins/."""
    return (PLUGINS / "flow" / ".claude-plugin" / "plugin.json").is_file() and LIBRARY.is_file()


def _sync_plugins(check: bool = False) -> list[str]:
    expected = plugins_expected()
    changes: list[str] = []
    for family, files in expected.items():
        for sub in _GENERATED:
            want = {k[len(sub) + 1:]: v for k, v in files.items() if k.startswith(sub + "/")}
            root = PLUGINS / family / sub
            if not check:
                if want or root.exists():
                    _write_tree(root, want)
                    if not want:
                        shutil.rmtree(root)
                continue
            actual, _ = _tree_paths(root)
            label = f"plugins/{family}/{sub}"
            changes += [f"missing in {label}: {n}" for n in sorted(want.keys() - actual.keys())]
            changes += [f"stale in {label}: {n}" for n in sorted(actual.keys() - want.keys())]
            changes += [f"differs: {label}/{n}" for n in sorted(want.keys() & actual.keys())
                        if actual[n].read_bytes().replace(b"\r\n", b"\n") != want[n].replace(b"\r\n", b"\n")]
    for directory in sorted(p for p in PLUGINS.iterdir() if p.is_dir()) if PLUGINS.is_dir() else []:
        if directory.name not in expected:
            changes.append(f"stale plugin: plugins/{directory.name}")
            if not check:
                shutil.rmtree(directory)
    return changes if check else []


def _antigravity_expected(kind: str) -> dict[str, str]:
    setup = _agent_setup()
    render = setup.antigravity_rule if kind == "rules" else setup.antigravity_agent
    return {path.name: render(path.read_text(encoding="utf-8"))
            for path in sorted((CLAUDE / kind).glob("*.md"))}


def _sync_antigravity(check: bool = False) -> list[str]:
    changes = []
    for kind, directory in [("rules", ANTIGRAVITY_RULES), ("agents", ANTIGRAVITY_AGENTS)]:
        expected = _antigravity_expected(kind)
        if not check:
            _write_generated(directory, expected)
            continue
        actual = {p.name: p for p in directory.glob("*.md")}
        label = ".agents/" + kind
        changes.extend(f"missing in {label}: {n}" for n in sorted(expected.keys() - actual.keys()))
        changes.extend(f"stale in {label}: {n}" for n in sorted(actual.keys() - expected.keys()))
        changes.extend(f"differs: {label}/{n}" for n in sorted(expected.keys() & actual.keys())
                       if actual[n].read_text(encoding="utf-8") != expected[n])
    return changes


def sync(
    check: bool = False,
    claude_root: Path | None = None,
    cursor_root: Path | None = None,
) -> int:
    """Sync the default repo, or only Cursor paths when test roots are supplied."""
    claude_root = claude_root or CLAUDE
    cursor_root = cursor_root or CURSOR
    using_default_roots = claude_root == CLAUDE and cursor_root == CURSOR
    changes: list[str] = []
    for src_name, dst_name, mode in SUBDIRS:
        src = claude_root / src_name
        dst = cursor_root / dst_name
        if not src.is_dir():
            continue
        if check:
            changes.extend(_diff(src, dst, mode))
        else:
            _copy_cursor_target(src, dst, mode)
            print(f"synced {src_name} -> {dst.relative_to(ROOT).as_posix() if using_default_roots else dst}")

    if check:
        if using_default_roots:
            changes.extend(_diff_tree(CLAUDE / "skills", CODEX_SKILLS, ".agents/skills"))
            changes.extend(_diff_codex_agents())
            changes.extend(_sync_antigravity(check=True))
            if _ships_plugins():
                changes.extend(_sync_plugins(check=True))
        if changes:
            print("OUT OF SYNC:")
            for change in changes:
                print(f"  {change}")
            return 1
        print("in sync: .cursor, .agents/skills, .codex/agents, plugins/" if using_default_roots else "in sync")
        return 0

    if using_default_roots:
        _sync_codex()
        print("synced skills -> .agents/skills")
        print("synced agents -> .codex/agents")
        _sync_antigravity()
        print("synced rules and agents -> .agents/{rules,agents}")
        if _ships_plugins():
            _sync_plugins()
            print("synced family skills, sdlc commands and agents -> plugins/<family>")
    return 0


def _tree_paths(root: Path) -> tuple[dict[str, Path], set[str]]:
    if not root.is_dir():
        return {}, set()
    files: dict[str, Path] = {}
    dirs: set[str] = set()
    for path in root.rglob("*"):
        if "__pycache__" in path.relative_to(root).parts or path.suffix in {".pyc", ".pyo"}:
            continue
        relative = path.relative_to(root).as_posix()
        if path.is_file():
            files[relative] = path
        elif path.is_dir():
            dirs.add(relative)
    return files, dirs


def _compare_file_sets(
    src_files: dict[str, Path], dst_files: dict[str, Path], dst_label: str
) -> list[str]:
    out: list[str] = []
    src_names = set(src_files)
    dst_names = set(dst_files)
    for name in sorted(src_names - dst_names):
        out.append(f"missing in .cursor: {dst_label}/{name}")
    for name in sorted(dst_names - src_names):
        out.append(f"stale in .cursor: {dst_label}/{name}")
    for name in sorted(src_names & dst_names):
        if src_files[name].read_bytes() != dst_files[name].read_bytes():
            out.append(f"differs: {dst_label}/{name}")
    return out


def _compare_dir_sets(src_dirs: set[str], dst_dirs: set[str], dst_label: str) -> list[str]:
    out: list[str] = []
    for name in sorted(src_dirs - dst_dirs):
        out.append(f"missing in .cursor: {dst_label}/{name}/")
    for name in sorted(dst_dirs - src_dirs):
        out.append(f"stale in .cursor: {dst_label}/{name}/")
    return out


def _diff(src: Path, dst: Path, mode: str) -> list[str]:
    if mode == "tree":
        src_files, src_dirs = _tree_paths(src)
        dst_files, dst_dirs = _tree_paths(dst)
        return [
            *_compare_dir_sets(src_dirs, dst_dirs, dst.name),
            *_compare_file_sets(src_files, dst_files, dst.name),
        ]
    src_files = {
        (f"{path.stem}.mdc" if mode == "rules" else path.name): path
        for path in sorted(src.glob("*.md"))
    }
    dst_files = (
        {path.relative_to(dst).as_posix(): path for path in sorted(dst.rglob("*")) if path.is_file()}
        if dst.is_dir()
        else {}
    )
    return _compare_file_sets(src_files, dst_files, dst.name)


def _diff_tree(src: Path, dst: Path, label: str | None = None) -> list[str]:
    """Compatibility wrapper for recursive tree checks used by local tests."""
    display = label or dst.as_posix()
    src_files, src_dirs = _tree_paths(src)
    dst_files, dst_dirs = _tree_paths(dst)
    out: list[str] = []
    for name in sorted(src_dirs - dst_dirs):
        out.append(f"missing in {display}: {name}/")
    for name in sorted(dst_dirs - src_dirs):
        out.append(f"stale in {display}: {name}/")
    for name in sorted(src_files.keys() - dst_files.keys()):
        out.append(f"missing in {display}: {name}")
    for name in sorted(dst_files.keys() - src_files.keys()):
        out.append(f"stale in {display}: {name}")
    for name in sorted(src_files.keys() & dst_files.keys()):
        if src_files[name].read_bytes() != dst_files[name].read_bytes():
            out.append(f"differs: {display}/{name}")
    return out


def _diff_codex_agents() -> list[str]:
    expected = {
        f"{md.stem}.toml": _render_codex_agent(md)
        for md in (CLAUDE / "agents").glob("*.md")
    }
    actual = (
        {path.name: path for path in CODEX_AGENTS.glob("*.toml")}
        if CODEX_AGENTS.is_dir()
        else {}
    )
    out: list[str] = []
    for name in sorted(expected.keys() - actual.keys()):
        out.append(f"missing in .codex/agents: {name}")
    for name in sorted(actual.keys() - expected.keys()):
        out.append(f"stale in .codex/agents: {name}")
    for name in sorted(expected.keys() & actual.keys()):
        if _normalise(actual[name].read_text(encoding="utf-8")) != expected[name]:
            out.append(f"differs: .codex/agents/{name}")
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description="Sync Cursor and Codex assets from .claude/")
    parser.add_argument("--check", action="store_true", help="Report drift without writing")
    args = parser.parse_args()
    return sync(check=args.check)


if __name__ == "__main__":
    raise SystemExit(main())
