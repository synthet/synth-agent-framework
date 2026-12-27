#!/usr/bin/env python3
"""Write the family-plugin manifests and marketplaces for Claude, Codex, and Cursor.

``.claude/`` remains the source of truth for skills, commands, agents, and rules.
``sync_assistant_trees.py`` generates each family plugin's files under
``plugins/<family>`` from the families in ``.agent/setup/library.json``; this script
writes their ``plugin.json`` and one marketplace entry each. A plugin keeps the version
in its existing ``plugin.json`` (bump it there when its files change); a new plugin
starts at ``VERSION``. Cursor still loads ``.cursor`` as one plugin and sets
``mcpServers`` so a local ``.cursor/mcp.json`` is not packaged with it.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NAME = "agent-workflow"
MARKETPLACE = "synthet-code-framework"
DESCRIPTION = (
    "Agent skills, commands and review agents from the synthet code framework, "
    "one plugin per family."
)
# Cursor still installs the whole .cursor tree as one plugin.
CURSOR_DESCRIPTION = (
    "SDLC commands, review agents, and reusable agent skills "
    "from the synthet code framework."
)
FAMILY_KEYWORDS = {"flow": ["workflow", "status", "plan", "retro"]}
# These families' local-session workflows are supported on Codex.
CODEX_FAMILIES = {"flow": "Flow", "agent-ops": "Agent Ops", "cross-pc": "Cross-PC"}
REPOSITORY = "https://github.com/synthet/synthet-code-framework"
LIBRARY = Path(".agent/setup/library.json")
FAMILY_DESCRIPTIONS = {
    "flow": "Stateless conversation loop: status, recap, plan, explain, next, until, loop, go, check, fix, "
    "retro and resume, from the conversation alone; plus tracks, a recap of the project's recent work, "
    "and review-sessions, which finds unfinished work in old sessions.",
    "sdlc": "Framework commands, review agents, and process skills: specification, "
    "implementation, architecture, testing, security and verification.",
    "git": "Commits, branches, pull requests, merges and releases.",
    "dev-tools": "Build, deployment, search, toolchains, MCP development and repo checks.",
    "agent-ops": "Agent setup, memory, permissions, housekeeping, free-memory watch, session messages, names, fan-out, reconcile, restart, wrap-up, shutdown and shared storage, session watch and recommend, and runtime handoff.",
    "decide": "Settle open decisions with deterministic checks, sub-agent investigation and Jev: "
    "resolve, classify, investigate, review.",
    "cross-pc": "Coordinate, sync and inspect work across paired PCs, and keep their shared folder in order.",
    "knowledge": "Archive session transcripts and consume sources into notes.",
}
PACK_DESCRIPTION = "Opt-in {family} specialist skills from the synthet code framework."


def version(root: Path) -> str:
    return (root / "VERSION").read_text(encoding="utf-8").strip()


def families(root: Path) -> list[str]:
    library = json.loads((root / LIBRARY).read_text(encoding="utf-8"))
    return sorted({s["family"] for s in library["skills"] if s.get("family") and s.get("pack") != "retired"})


def plugin_version(root: Path, family: str) -> str:
    """The version in the plugin's existing manifest, else VERSION for a new plugin."""
    path = root / "plugins" / family / ".claude-plugin" / "plugin.json"
    if path.is_file():
        return json.loads(path.read_text(encoding="utf-8"))["version"]
    return version(root)


def family_description(family: str) -> str:
    return FAMILY_DESCRIPTIONS.get(family, PACK_DESCRIPTION.format(family=family))


def documents(root: Path) -> dict[str, dict]:
    base = {
        "author": {"name": "synthet"},
        "homepage": REPOSITORY,
        "repository": REPOSITORY,
    }
    cursor_plugin = {
        "name": NAME,
        "version": version(root),
        "description": CURSOR_DESCRIPTION,
        **base,
        "keywords": ["sdlc", "skills", "agents"],
        "mcpServers": {},
    }
    docs: dict[str, dict] = {".cursor/.cursor-plugin/plugin.json": cursor_plugin}
    entries = []
    codex_entries = []
    for family in families(root):
        description = family_description(family)
        docs[f"plugins/{family}/.claude-plugin/plugin.json"] = {
            "name": family,
            "version": plugin_version(root, family),
            "description": description,
            **base,
            "keywords": FAMILY_KEYWORDS.get(family, [family, "skills"]),
        }
        entries.append({"name": family, "source": f"./plugins/{family}", "description": description})
        if family in CODEX_FAMILIES:
            docs[f"plugins/{family}/.codex-plugin/plugin.json"] = {
                "name": family,
                "version": plugin_version(root, family),
                "description": description,
                "author": base["author"],
                "homepage": base["homepage"],
                "repository": base["repository"],
                "skills": "./skills/",
                "interface": {"displayName": CODEX_FAMILIES[family], "category": "Developer Tools"},
            }
            codex_entries.append({
                "name": family,
                "source": {"source": "local", "path": f"./plugins/{family}"},
                "policy": {"installation": "AVAILABLE", "authentication": "ON_INSTALL"},
                "category": "Developer Tools",
            })
    docs[".claude-plugin/marketplace.json"] = {
        "name": MARKETPLACE,
        "description": DESCRIPTION,
        "owner": {"name": "synthet"},
        "plugins": entries,
    }
    docs[".agents/plugins/marketplace.json"] = {
        "name": MARKETPLACE,
        "interface": {"displayName": "Synthet Code Framework"},
        "plugins": codex_entries,
    }
    docs[".cursor-plugin/marketplace.json"] = {
        "name": MARKETPLACE,
        "owner": {"name": "synthet"},
        "metadata": {"description": CURSOR_DESCRIPTION},
        "plugins": [
            {
                "name": NAME,
                "source": ".cursor",
                "description": CURSOR_DESCRIPTION,
            }
        ],
    }
    return docs


def write(root: Path) -> None:
    for relative, document in documents(root).items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(document, indent=2) + "\n",
            encoding="utf-8",
            newline="\n",
        )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Fail if manifests differ")
    args = parser.parse_args()
    expected = documents(ROOT)
    drift = False
    for relative, document in expected.items():
        path = ROOT / relative
        rendered = json.dumps(document, indent=2) + "\n"
        if args.check:
            actual = path.read_text(encoding="utf-8") if path.is_file() else ""
            if actual != rendered:
                print(f"differs: {relative}")
                drift = True
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(rendered, encoding="utf-8", newline="\n")
    return 1 if drift else 0


if __name__ == "__main__":
    raise SystemExit(main())
