#!/usr/bin/env python3
"""Inventory, plan, install, check and roll back local multi-harness setups.

Inventory and plan never change destinations. Plans and receipts contain private
machine paths and belong in ignored local state, not in the portable library.
No downloads, provider requests, Git configuration writes or permission changes.
"""
from __future__ import annotations

import argparse
import base64
import configparser
import contextlib
import copy
import difflib
import hashlib
import io
import json
import os
import posixpath
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import tomllib
import types
import uuid
from pathlib import Path
from urllib.parse import urlsplit

try:
    from scripts.sync_assistant_trees import plugin_name
except ImportError:  # Run as a script, so this folder is on the path instead.
    from sync_assistant_trees import plugin_name

ROOT = Path(__file__).resolve().parents[1]
SCHEMA_VERSION = 1
SKIP = {".git", "node_modules", ".venv", "venv", "__pycache__", "target", "dist",
        "build", ".cache", ".pytest_cache", ".ruff_cache", "graphify-out", "scratch",
        "raw-sessions", "sessions", "conversations", "history", "browser", "local",
        "site-packages", ".gradle", ".terraform", ".nuget", "obj"}
AGENT_DIRS = {".claude", ".cursor", ".codex", ".agents", ".agent", ".gemini",
              ".antigravity", ".windsurf", ".github", ".vscode"}
INSTRUCTIONS = {"agents.md", "agents.override.md", "claude.md", "claude.local.md",
                "gemini.md", ".cursorrules", ".windsurfrules", "copilot-instructions.md"}
CONFIG_NAMES = {".mcp.json", "mcp.json", "mcp_config.json", "mcp.json.example",
                "agent-policy.yaml", "agent-policy.yml", "hooks.json", "settings.json",
                "settings.local.json", "config.toml", "plugin.json", "marketplace.json"}
ASSET_EXTENSIONS = {".md", ".mdc", ".toml", ".json", ".yaml", ".yml", ".py", ".ps1", ".psm1", ".psd1", ".sh", ".cmd", ".bat", ".js", ".cjs", ".mjs", ".ts", ".tsx", ".sql", ".ini", ".conf", ".xml"}
GLOBAL_ROOTS = [".claude/skills", ".claude/agents", ".claude/commands", ".claude/rules",
                ".claude/hooks", ".claude/plugins", ".agents/skills", ".codex/skills",
                ".codex/agents", ".codex/rules", ".codex/hooks", ".codex/plugins/cache",
                ".cursor/skills", ".cursor/agents", ".cursor/commands", ".cursor/rules",
                ".cursor/hooks", ".cursor/plugins", ".gemini/skills", ".gemini/agents",
                ".gemini/commands", ".gemini/config/skills", ".gemini/config/agents",
                ".gemini/config/rules", ".gemini/config/plugins",
                ".gemini/antigravity/skills", ".gemini/antigravity/global_workflows",
                ".gemini/antigravity-cli/skills", ".gemini/antigravity-cli/agents"]
GLOBAL_CONFIGS = [".claude.json", ".claude/CLAUDE.md", ".claude/settings.json",
                  ".claude/plugins/installed_plugins.json", ".codex/AGENTS.md",
                  ".codex/config.toml", ".cursor/mcp.json", ".cursor/hooks.json",
                  ".cursor/cli-config.json", ".gemini/GEMINI.md", ".gemini/AGENTS.md",
                  ".gemini/settings.json", ".gemini/config/config.json",
                  ".gemini/config/mcp_config.json", ".gemini/config/hooks.json",
                  ".gemini/antigravity/mcp_config.json",
                  ".gemini/antigravity-cli/settings.json"]
PROJECT_SKILL_TREES = (".claude/skills", ".agents/skills", ".cursor/skills")
GLOBAL_SKILL_TREES = (".claude/skills", ".agents/skills", ".gemini/config/skills", ".gemini/antigravity-cli/skills")
# File names the installer may never touch, so a plan must not contain them.
PROTECTED_NAMES = {"settings.json", "settings.local.json", "cli-config.json", "config.json", "hooks.json"}
GENERATED_ALIASES = (("framework-", "Explicit framework workflow:"), ("project-rule-", "Explicit project rule:"),
                     ("project-", "Explicit project workflow:"))
# The lookbehind stops hyphenated words such as ask-before-... from matching sk-.
SECRET = re.compile(r"(?i)(?:(?<![a-z0-9_-])sk-[a-z0-9_-]{16,}|gh[pousr]_[a-z0-9_]{20,}|github_pat_[a-z0-9_]{20,}|Bearer\s+[^\s\"']+)")
CREDENTIAL_DATA = re.compile(r"(?i)(?:(?<![a-z0-9_-])sk-[a-z0-9_-]{20,}|gh[pousr]_[a-z0-9_]{20,}|github_pat_[a-z0-9_]{20,}|Bearer\s+(?!\$\{|<)[a-z0-9_.-]{24,})")


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def linked(path: Path) -> bool:
    if path.is_symlink():
        return True
    try:  # Path.is_junction needs Python 3.12; the reparse tag works from 3.8.
        return os.lstat(path).st_reparse_tag == stat.IO_REPARSE_TAG_MOUNT_POINT
    except (AttributeError, OSError):
        return False


def frontmatter(text: str) -> dict[str, str]:
    """Read only leading plain YAML fields; never evaluate YAML constructors."""
    match = re.match(r"\A\ufeff?---\s*\n(.*?)\n---(?:\s*\n|$)", text.replace("\r\n", "\n"), re.S)
    if not match:
        return {}
    result: dict[str, str] = {}
    lines = match.group(1).splitlines()
    for i, line in enumerate(lines):
        m = re.match(r"^([a-zA-Z][\w-]*):\s*(.*)$", line)
        if not m:
            continue
        key, value = m.groups()
        if value in {"|", "|-", ">", ">-"}:
            following = []
            for tail in lines[i + 1:]:
                if tail and not tail[0].isspace():
                    break
                following.append(tail.strip())
            value = " ".join(following).strip()
        elif not value:
            values = []
            for tail in lines[i + 1:]:
                # YAML allows the items at the key's own indentation.
                if tail and not tail[0].isspace() and not tail.startswith("- "):
                    break
                item = re.match(r"\s*-\s+(.+)", tail)
                if item:
                    values.append(item.group(1).strip().strip("\"'"))
            if values:
                value = json.dumps(values)
        value = value.strip()
        if value.startswith('"') and value.endswith('"'):
            try:
                value = json.loads(value)
            except ValueError:
                value = value[1:-1]
        elif value.startswith("'") and value.endswith("'"):
            value = value[1:-1]
        result[key] = value
    return result


def body(text: str) -> str:
    return re.sub(r"\A\ufeff?---\s*\n.*?\n---\s*\n?", "", text.replace("\r\n", "\n"), count=1, flags=re.S)


def safe_text(text: str) -> str:
    text = SECRET.sub("[redacted]", text)
    return re.sub(r"(?i)[A-Z]:[\\/](?:Users|Projects)[\\/][^\s\"`<>]+", "<local-path>", text)


def read_config(path: Path) -> dict:
    text = path.read_text(encoding="utf-8-sig")
    data = tomllib.loads(text) if path.suffix == ".toml" else json.loads(text)
    if not isinstance(data, dict):
        raise ValueError("configuration must be an object")
    return data


def config_summary(path: Path) -> dict:
    try:
        data = read_config(path)
    except (ValueError, OSError) as exc:
        return {"parse_error": type(exc).__name__}
    servers = data.get("mcpServers", data.get("mcp_servers", {}))
    plugins = data.get("enabledPlugins", data.get("plugins", {}))
    return {"keys": list(data), "servers": list(servers) if isinstance(servers, dict) else [],
            "hooks": list(data.get("hooks", {})),
            "plugins": [{"id": k, "enabled": v if isinstance(v, bool) else v.get("enabled") if isinstance(v, dict) else None}
                        for k, v in plugins.items()] if isinstance(plugins, dict) else []}


def project_info(path: Path, owner: str = "synthet") -> dict:
    git_dir = path / ".git"
    worktree = git_dir.is_file()
    config = git_dir / "config"
    if worktree:
        text = git_dir.read_text(encoding="utf-8", errors="replace")
        m = re.match(r"gitdir:\s*(.*)", text)
        if m:
            git_dir = (path / m.group(1).strip()).resolve()
            config = git_dir / "config"
            if not config.exists() and (git_dir / "commondir").exists():
                config = (git_dir / (git_dir / "commondir").read_text().strip()).resolve() / "config"
    remotes = []
    if config.exists():
        parser = configparser.RawConfigParser(strict=False)
        parser.read(config, encoding="utf-8")
        for section in parser.sections():
            if not section.startswith('remote "'):
                continue
            url = parser.get(section, "url", fallback="")
            if "://" in url:
                parsed = urlsplit(url)
                remote = (parsed.hostname or "") + parsed.path
            else:
                remote = re.sub(r"^[^@]+@", "", url).replace(":", "/", 1)
            remotes.append(remote)
    excluded = path.name.startswith(("_backup", ".")) or worktree or linked(path)
    own = any(f"github.com/{owner}/" in remote.lower() for remote in remotes)
    evidence = any((path / n).exists() for n in ["package.json", "pyproject.toml", "Cargo.toml",
                                                "requirements.txt", "AGENTS.md", "CLAUDE.md"])
    evidence |= any(path.glob("*.csproj")) or (path / "src").is_dir() or (path / "themes").is_dir()
    eligible = not excluded and (own or not remotes and evidence)
    reason = "maintained" if eligible else "alias/worktree/archive" if excluded else "upstream" if remotes else "assets/vendor/no-source"
    return {"name": path.name, "root": str(path.absolute()), "eligible": eligible,
            "reason": reason, "remotes": remotes, "worktree": worktree}


def _files(root: Path, errors: list, *, global_scan: bool = False):
    def onerror(exc):
        errors.append({"path": str(exc.filename), "error": type(exc).__name__})
    for directory, dirs, files in os.walk(root, followlinks=False, onerror=onerror):
        current = Path(directory)
        dirs[:] = sorted(d for d in dirs if d not in SKIP and not linked(current / d))
        directory_rel = current.relative_to(root)
        agent_directory = global_scan or bool(AGENT_DIRS.intersection(directory_rel.parts))
        for name in sorted(files):
            lower = name.lower()
            if lower.startswith((".env", "secrets", "credentials", "oauth", "auth.json")):
                continue
            if not (lower in INSTRUCTIONS or name == "SKILL.md" or lower in CONFIG_NAMES or agent_directory and Path(name).suffix in ASSET_EXTENSIONS):
                continue
            path = current / name
            if linked(path):
                continue
            rel = path.relative_to(root)
            if name.lower() in INSTRUCTIONS or name == "SKILL.md" or name.lower() in CONFIG_NAMES or (global_scan or AGENT_DIRS.intersection(rel.parts)) and path.suffix in ASSET_EXTENSIONS:
                # Debug/session/state material is not configuration source.
                if any(x in {"debug", "brain", "implicit", "knowledge", "file-history", "backups"} for x in rel.parts):
                    continue
                yield path


def inventory(projects_root: Path, user: Path, owner: str = "synthet") -> dict:
    assets, projects, errors, aliases = [], [], [], []
    visited: set[Path] = set()

    def collect(root: Path, label: str, scope: str, global_scan: bool = False):
        for path in _files(root, errors, global_scan=global_scan):
            resolved = path.resolve()
            if resolved in visited:
                continue
            visited.add(resolved)
            try:
                data = path.read_bytes()
                text = data.decode("utf-8", errors="replace")
            except OSError as exc:
                errors.append({"path": str(path), "error": type(exc).__name__})
                continue
            rel = path.relative_to(root).as_posix()
            metadata = frontmatter(text)
            kind = "skill" if path.name == "SKILL.md" else "instruction" if path.name.lower() in INSTRUCTIONS else "config" if path.name.lower() in CONFIG_NAMES else next((n[:-1] for n in ["commands", "agents", "rules", "hooks", "workflows"] if n in path.parts), "support")
            asset = {"path": str(path.absolute()), "relative": rel, "project": label, "scope": scope,
                     "kind": kind, "name": metadata.get("name", path.parent.name if kind == "skill" else path.stem),
                     "sha256": digest(data), "body_sha256": digest(body(text).encode()), "bytes": len(data),
                     "description": safe_text(metadata.get("description", "")),
                     "provider_managed": "/plugins/" in path.as_posix() or "/.system/" in path.as_posix() or "/synced/" in path.as_posix()}
            if kind == "config" and path.suffix in {".json", ".toml"}:
                asset["config"] = config_summary(path)
            assets.append(asset)

    if projects_root.exists():
        for path in sorted(projects_root.iterdir()):
            if not path.is_dir():
                continue
            if linked(path):
                aliases.append({"path": str(path), "target": str(path.resolve())})
                continue
            info = project_info(path, owner)
            projects.append(info)
            print("inventory: " + info["name"], file=sys.stderr, flush=True)
            collect(path, info["name"], "project")
    for rel in GLOBAL_ROOTS:
        root = user / rel
        if root.is_dir():
            collect(root, "user", "global", True)
    for rel in GLOBAL_CONFIGS:
        path = user / rel
        if path.is_file() and path.resolve() not in visited:
            # Reuse the same parser without recursively scanning the user profile.
            try:
                data = path.read_bytes()
            except OSError as exc:
                errors.append({"path": str(path), "error": type(exc).__name__})
                continue
            assets.append({"path": str(path.absolute()), "relative": rel, "project": "user", "scope": "global",
                           "kind": "instruction" if path.name.lower() in INSTRUCTIONS else "config", "name": path.name,
                           "sha256": digest(data), "bytes": len(data), "config": config_summary(path) if path.suffix in {".json", ".toml"} else {}})
    groups: dict[str, list[str]] = {}
    for asset in assets:
        groups.setdefault(asset["sha256"], []).append(asset["path"])
    return {"schema_version": SCHEMA_VERSION, "projects_root": str(projects_root.absolute()), "user_root": str(user.absolute()),
            "projects": projects, "assets": assets, "aliases": aliases, "errors": errors,
            "duplicate_groups": [v for v in groups.values() if len(v) > 1],
            "summary": {"projects": len(projects), "eligible": sum(p["eligible"] for p in projects), "assets": len(assets), "unique_contents": len(groups)}}


def merge_text(base: str, current: str, wanted: str) -> str | None:
    """Merge nonoverlapping line edits; ambiguous overlaps remain conflicts."""
    if current == base or current == wanted:
        return wanted
    if wanted == base:
        return current
    old = base.splitlines(keepends=True)
    def edits(text):
        new = text.splitlines(keepends=True)
        return [(i, j, new[a:b]) for op, i, j, a, b in difflib.SequenceMatcher(None, old, new).get_opcodes() if op != "equal"]
    ours, theirs = edits(current), edits(wanted)
    for i, j, a in ours:
        for x, y, b in theirs:
            if (i, j, a) == (x, y, b):
                continue
            if max(i, x) < min(j, y) or i == j == x == y or i == j and x <= i < y or x == y and i <= x < j:
                return None
    combined = ours + [e for e in theirs if e not in ours]
    for i, j, replacement in sorted(combined, key=lambda e: (e[0], e[1]), reverse=True):
        old[i:j] = replacement
    return "".join(old)


def merge_json(current: dict, additions: dict) -> dict:
    """Add missing entries, preserving every existing conflicting user setting."""
    result = copy.deepcopy(current)
    for key, value in additions.items():
        if key not in result:
            result[key] = copy.deepcopy(value)
        elif isinstance(result[key], dict) and isinstance(value, dict):
            result[key] = merge_json(result[key], value)
    return result


def plan_files(root: Path, desired: dict[str, bytes], owned: dict, adopt: set[str] | None = None) -> list[dict]:
    result = []
    for rel, wanted in sorted(desired.items()):
        path = root / rel
        _contain(path, [root])
        current = path.read_bytes() if path.exists() else None
        if current is not None and current != wanted:
            try:
                if current.decode().replace("\r\n", "\n") == wanted.decode().replace("\r\n", "\n"):
                    wanted = current
                elif path.suffix == ".toml" and "agents" in path.parts:
                    old_agent, new_agent = tomllib.loads(current.decode()), tomllib.loads(wanted.decode())
                    for agent in [old_agent, new_agent]:
                        if "developer_instructions" in agent:
                            agent["developer_instructions"] = agent["developer_instructions"].strip()
                    if old_agent == new_agent:
                        wanted = current
            except (UnicodeError, ValueError):
                pass
        library = None
        action = "create" if current is None else "unchanged" if current == wanted else "conflict"
        if action == "conflict" and rel in (adopt or set()):
            action = "update"
        elif action == "conflict" and rel in owned:
            base = base64.b64decode(owned[rel]["content"])
            try:
                merged = merge_text(base.decode(), current.decode(), wanted.decode())
            except UnicodeDecodeError:
                merged = None
            if merged is not None:
                if merged.replace("\r\n", "\n") != wanted.decode().replace("\r\n", "\n"):
                    library = base64.b64encode(wanted).decode()  # The file keeps a user's edit.
                wanted = merged.encode()
                action = "unchanged" if wanted == current else "update"
        result.append({"path": str(path.absolute()), "relative": rel, "action": action,
                       "before_sha256": digest(current) if current is not None else None,
                       "after_sha256": digest(wanted), "content": base64.b64encode(wanted).decode(),
                       "before_content": base64.b64encode(current).decode() if current is not None and (rel in {".claude.json", ".codex/config.toml", ".cursor/mcp.json", ".mcp.json", ".agents/mcp_config.json", ".gemini/config/mcp_config.json", ".gemini/antigravity/mcp_config.json"}) else None,
                       **({"library_content": library} if library else {})})
    return result


def _contain(path: Path, roots: list[Path]) -> None:
    resolved = path.resolve()
    # Resolve only lexical candidate roots. Resolving every one of forty
    # workstation roots for each of tens of thousands of files is quadratic
    # filesystem I/O. Both the selected root and destination are still freshly
    # resolved on every call; link checks below remain unchanged.
    absolute = path.absolute()
    allowed = [r.resolve() for r in roots if absolute.is_relative_to(r.absolute())]
    if not any(resolved != r and resolved.is_relative_to(r) for r in allowed):
        raise ValueError(f"destination outside allowed roots: {path}")
    if ".git" in path.parts or path.name in {"auth.json", ".credentials.json", "oauth_creds.json"}:
        raise ValueError(f"protected destination: {path}")
    # Do not write through junctions/symlinks, even when their target is inside.
    for candidate in (path, *path.parents):
        if candidate in allowed:
            break
        if linked(candidate):
            raise ValueError(f"linked destination: {path}")


def atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".agent-setup-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def write_json(path: Path, data: dict) -> None:
    atomic_write(path, (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode())


def remove_empty_skill_dirs(path: Path) -> None:
    """Remove directories a delete emptied, stopping at the skills root."""
    parent = path.parent
    while "skills" in parent.parts[:-1]:
        try:
            parent.rmdir()
        except OSError:
            return
        parent = parent.parent


def apply_operations(operations: list[dict], state: Path, allowed: list[Path]) -> Path:
    # Validate the entire destination set before the first write.
    for op in operations:
        _contain(Path(op["path"]), allowed)
        if op["action"] not in {"create", "update", "delete", "unchanged", "conflict"}:
            raise ValueError("unknown plan action")
        if op["action"] != "delete" and digest(base64.b64decode(op["content"])) != op["after_sha256"]:
            raise ValueError("plan content hash mismatch")
    run_dir = state / "runs" / (time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:8])
    receipt = run_dir / "receipt.json"
    data = {"schema_version": SCHEMA_VERSION, "allowed_roots": [str(p.absolute()) for p in allowed], "writes": [], "verified": [], "conflicts": [], "complete": False}
    write_json(receipt, data)
    journal = run_dir / "journal.jsonl"

    def record(entry):
        # Linear-size write-ahead journal; rewriting the whole receipt per file
        # makes a large workstation install quadratic in bytes and I/O.
        with journal.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(entry, ensure_ascii=False) + "\n")
            stream.flush()
            os.fsync(stream.fileno())

    for index, op in enumerate(operations):
        path = Path(op["path"])
        if op["action"] == "conflict":
            data["conflicts"].append({"path": str(path), "reason": "unmanaged or overlapping edit"})
            continue
        _contain(path, allowed)
        current = path.read_bytes() if path.exists() else None
        if (digest(current) if current is not None else None) != op["before_sha256"]:
            merged = concurrent_config_merge(op, current) if current is not None else None
            if merged is None:
                data["conflicts"].append({"path": str(path), "reason": "changed after planning"})
                continue
            op = {**op, "action": "update", "before_sha256": digest(current),
                  "after_sha256": digest(merged), "content": base64.b64encode(merged).decode()}
        if op["action"] == "unchanged":
            data["verified"].append({"path": str(path), "sha256": op["after_sha256"],
                                     "relative": op["relative"],
                                     "content": op["content"] if op.get("before_content") else None})
            continue
        backup = None
        if current is not None:
            backup = run_dir / "backups" / str(index)
            atomic_write(backup, current)
        entry = {k: op[k] for k in ["path", "relative", "before_sha256", "after_sha256", "content"]}
        if op.get("library_content"):
            entry["library_content"] = op["library_content"]
        entry["backup"] = str(backup) if backup else None
        entry["status"] = "pending"
        if (digest(path.read_bytes()) if path.exists() else None) != op["before_sha256"]:
            data["conflicts"].append({"path": str(path), "reason": "changed again before writing"})
            continue
        data["writes"].append(entry)
        record(entry)
        if op["action"] == "delete":
            path.unlink()
            remove_empty_skill_dirs(path)
        else:
            atomic_write(path, base64.b64decode(op["content"]))
        entry["status"] = "written"
        record({"path": str(path), "status": "written"})
    data["complete"] = True
    write_json(receipt, data)
    return receipt


def concurrent_config_merge(op: dict, current: bytes) -> bytes | None:
    """Replay only reviewed additive MCP/skill entries onto live harness state.

    Claude updates its state file during normal sessions. A whole-file retry
    must never restore stale caches, credentials, permission or model settings.
    """
    if not op.get("before_content"):
        return None
    base = base64.b64decode(op["before_content"])
    wanted = base64.b64decode(op["content"])
    try:
        if op["relative"] == ".codex/config.toml":
            old, new, live = (tomllib.loads(value.decode()) for value in [base, wanted, current])
            for key in old.keys() | new.keys():
                if key not in {"mcp_servers", "skills"} and old.get(key) != new.get(key):
                    return None
            additions = {name: value for name, value in new.get("mcp_servers", {}).items()
                         if name not in old.get("mcp_servers", {})}
            if any(new.get("mcp_servers", {}).get(k) != v for k, v in old.get("mcp_servers", {}).items()):
                return None
            text = add_toml_servers(current.decode(), additions)
            before = old.get("skills", {}).get("config", [])
            existing = {e.get("path") for e in live.get("skills", {}).get("config", [])}
            for entry in new.get("skills", {}).get("config", []):
                if entry not in before and entry.get("path") not in existing:
                    if set(entry) != {"path", "enabled"} or entry["enabled"] is not False:
                        return None
                    text += '\n[[skills.config]]\npath = ' + json.dumps(entry["path"]) + '\nenabled = false\n'
            return text.encode()
        if op["relative"] not in {".claude.json", ".cursor/mcp.json", ".mcp.json", ".agents/mcp_config.json", ".gemini/config/mcp_config.json", ".gemini/antigravity/mcp_config.json"}:
            return None
        old, new, live = (json.loads(value) for value in [base, wanted, current])
        if any(old.get(k) != new.get(k) for k in old.keys() | new.keys() if k != "mcpServers"):
            return None
        if any(new.get("mcpServers", {}).get(k) != v for k, v in old.get("mcpServers", {}).items()):
            return None
        additions = {name: value for name, value in new.get("mcpServers", {}).items()
                     if name not in old.get("mcpServers", {})}
        return _json_bytes(merge_json(live, {"mcpServers": additions}))
    except (ValueError, UnicodeError, TypeError):
        return None


def load_receipt(receipt: Path) -> dict:
    data = json.loads(receipt.read_text(encoding="utf-8"))
    if not data["complete"] and (receipt.parent / "journal.jsonl").exists():
        writes = {}
        for line in (receipt.parent / "journal.jsonl").read_text(encoding="utf-8").splitlines():
            try:
                entry = json.loads(line)
            except ValueError:
                break  # Incomplete last record after an interrupted append.
            if entry["status"] == "pending":
                writes[entry["path"]] = entry
            elif entry["path"] in writes:
                writes[entry["path"]]["status"] = "written"
        data["writes"] = list(writes.values())
    return data


def check_run(receipt: Path) -> dict:
    data = load_receipt(receipt)
    drift = []
    live_state_changes = []
    for entry in [*data["writes"], *data.get("verified", [])]:
        path = Path(entry["path"])
        expected = entry.get("after_sha256", entry.get("sha256"))
        if expected is None and not path.exists():
            continue
        if not path.is_file() or digest(path.read_bytes()) != expected:
            same_registration = False
            if path.is_file() and entry.get("content"):
                try:
                    installed = base64.b64decode(entry["content"]).decode("utf-8-sig")
                    if entry.get("relative") == ".codex/config.toml":
                        before, current = tomllib.loads(installed), read_config(path)
                        same_registration = all(current.get("mcp_servers", {}).get(k) == v for k, v in before.get("mcp_servers", {}).items()) and all(item in current.get("skills", {}).get("config", []) for item in before.get("skills", {}).get("config", []))
                    elif entry.get("relative") in {".claude.json", ".cursor/mcp.json", ".mcp.json", ".agents/mcp_config.json", ".gemini/config/mcp_config.json", ".gemini/antigravity/mcp_config.json"}:
                        before, current = json.loads(installed), read_config(path)
                        same_registration = all(current.get("mcpServers", {}).get(k) == v for k, v in before.get("mcpServers", {}).items())
                except (ValueError, OSError, UnicodeError):
                    pass
            (live_state_changes if same_registration else drift).append(str(path))
    return {"ok": not drift and not data["conflicts"] and data["complete"], "drift": drift, "live_state_changes": live_state_changes, "conflicts": data["conflicts"], "writes": len(data["writes"])}


def rollback(receipt: Path, allowed: list[Path]) -> dict:
    data = load_receipt(receipt)
    for entry in data["writes"]:
        _contain(Path(entry["path"]), allowed)
    conflicts, restored = [], []
    for entry in reversed(data["writes"]):
        path = Path(entry["path"])
        current = path.read_bytes() if path.is_file() else None
        actual = digest(current) if current is not None else None
        if actual == entry["before_sha256"]:
            continue  # Already rolled back, or a pending write never happened.
        if actual != entry["after_sha256"]:
            conflicts.append(str(path))
            continue
        if entry["backup"]:
            backup = Path(entry["backup"])
            if not backup.resolve().is_relative_to(receipt.parent.resolve()):
                raise ValueError("backup outside receipt directory")
            prior = backup.read_bytes()
            if digest(prior) != entry["before_sha256"]:
                raise ValueError("backup integrity mismatch")
            atomic_write(path, prior)
        else:
            path.unlink()
        restored.append(str(path))
    return {"ok": not conflicts, "restored": restored, "conflicts": conflicts}


def skill_bundle(framework: Path, name: str, source: Path | None = None) -> dict[str, bytes]:
    source = source or framework / ".claude/skills" / name
    files = {}
    for path in source.rglob("*"):
        if not path.is_file() or linked(path) or any(x in SKIP for x in path.relative_to(source).parts):
            continue
        if path.suffix in {".pyc", ".pyo"} or path.name.startswith(".env"):
            continue
        data = path.read_bytes()
        if path.suffix in {".md", ".py", ".json", ".yaml", ".yml", ".toml", ".ps1", ".js"}:
            if CREDENTIAL_DATA.search(data.decode("utf-8", errors="replace")):
                raise ValueError(f"credential pattern in skill resource: {name}/{path.name}")
        files[path.relative_to(source).as_posix()] = data
    if "SKILL.md" in files:
        text = files["SKILL.md"].decode("utf-8")
        meta = frontmatter(text)
        if meta.get("name") and meta["name"] != name:
            # Discovery names follow their installed directory. Retain the
            # complete project-specific workflow and its human-facing title.
            header, remainder = text.split("---", 2)[1:]
            header = re.sub(r"(?m)^name:\s*.*$", "name: " + name, header, count=1)
            files["SKILL.md"] = ("---" + header + "---" + remainder).encode()
    # Existing compiled skills import scripts.skill_harness using an ancestor
    # of their location. Ship their shared runtime, with a location-local root.
    for rel, data in list(files.items()):
        if rel.endswith(".py") and "_runtime" not in Path(rel).parts and b"from scripts.skill_harness" in data:
            text = data.decode()
            text = text.replace("_ROOT = Path(__file__).resolve().parents[4]", "_ROOT = Path(__file__).resolve().parent / '_runtime'")
            files[rel] = text.encode()
            local_runtime = source.parent.parent.parent / "scripts/skill_harness"
            runtime = local_runtime if local_runtime.is_dir() else framework / "scripts/skill_harness"
            for helper in runtime.glob("*.py"):
                files[f"{Path(rel).parent.as_posix()}/_runtime/scripts/skill_harness/{helper.name}"] = helper.read_bytes()
    if source.resolve() == (framework / ".claude/skills" / name).resolve():
        for rel, data in list(files.items()):
            if rel.endswith(".md"):
                text = data.decode("utf-8")
                text = text.replace("${PROJECT_NAME}", "the current project")
                # With its home prefix, or ~/scripts/ would be left, which doesn't exist.
                text = re.sub(rf"(?:~/)?\.claude/skills/{re.escape(name)}/scripts/", "scripts/", text)
                for placeholder, wording in {"${BUILD_CMD}": "<documented-build-command>", "${TEST_CMD}": "<documented-test-command>", "${LINT_CMD}": "<documented-lint-command>"}.items():
                    text = text.replace(placeholder, wording)
                if rel == "SKILL.md":
                    text += "\nResolve helper paths from this skill directory. Run project commands from the target workspace.\n"
                files[rel] = text.encode()
        if name in {"agent-memory", "eval"}:
            for helper in (framework / "scripts/agent-memory").glob("*.py"):
                text = helper.read_text(encoding="utf-8").replace("_ROOT = Path(__file__).resolve().parents[2]", "_ROOT = Path(__file__).resolve().parent.parent / '_runtime'")
                files[f"scripts/agent-memory/{helper.name}"] = text.encode()
            for helper in (framework / "scripts/agent_memory").glob("*.py"):
                files[f"scripts/_runtime/scripts/agent_memory/{helper.name}"] = helper.read_bytes()
        # Preserve Markdown references without depending on another checkout.
        for rel, data in list(files.items()):
            if not rel.endswith(".md"):
                continue
            text = data.decode("utf-8")
            for link in re.findall(r"\[[^\]]+\]\((\.\./[^)]+)\)", text):
                resource = (source / Path(rel).parent / link.split("#")[0]).resolve()
                if resource.is_relative_to((framework / ".claude/skills").resolve()):
                    # Sibling skills install side by side, so the link already
                    # works. Copying one would nest a duplicate SKILL.md here.
                    continue
                if resource.is_file() and resource.is_relative_to(framework.resolve()) and ".git" not in resource.parts:
                    target = "references/shared/" + resource.relative_to(framework.resolve()).as_posix()
                    files[target] = resource.read_bytes()
                    replacement = os.path.relpath(target, str(Path(rel).parent)).replace("\\", "/")
                    text = text.replace("](" + link + ")", "](" + replacement + ")")
            files[rel] = text.encode()
        drop_dead_links(files, framework / ".claude/skills")
    return files


def drop_dead_links(files: dict[str, bytes], skills_root: Path, siblings: frozenset[str] = frozenset()) -> None:
    """Keep only the label of links that resolve to nothing once installed."""
    def live(rel: str, target: str) -> bool:
        target = target.split("#")[0]
        if not target or re.match(r"[a-z][a-z0-9+.-]*:", target, re.I) or target.startswith(("/", "<", "$", "{")):
            return True
        path = posixpath.normpath(posixpath.join(posixpath.dirname(rel), target))
        if path.startswith("../"):
            return path[3:].split("/")[0] in siblings or (skills_root / path[3:]).exists()
        return path in files or any(name.startswith(path + "/") for name in files)

    for rel, data in list(files.items()):
        if rel.endswith(".md"):
            # Odd pieces are fenced code, where links are examples.
            pieces = re.split(r"(```.*?```)", data.decode("utf-8"), flags=re.S)
            pieces[::2] = [re.sub(r"(?<!!)\[([^\]]+)\]\(([^)\s]+)\)", lambda m: m.group(0) if live(rel, m.group(2)) else m.group(1), piece) for piece in pieces[::2]]
            files[rel] = "".join(pieces).encode()


def project_instructions(project: Path, info: dict, canonical: str = ".claude") -> dict[str, bytes]:
    start, end = "<!-- BEGIN FRAMEWORK SETUP -->", "<!-- END FRAMEWORK SETUP -->"
    contract = project / "AGENTS.md"
    text = contract.read_bytes().decode("utf-8") if contract.exists() else f"# {info['name']} — agent instructions\n"
    block = "\n".join([start, "", "## Shared agent setup", "", "Project-specific instructions in this file and nested instruction files govern this workspace.",
                       f"Project skills are authored in `{canonical}/skills/`; other harness trees are generated.",
                       "Run installed helpers relative to their skill directory; run project checks from this workspace.",
                       "Preserve user edits, credentials, model settings, permissions and unrelated configuration.", ""])
    commands = info.get("commands", {})
    block += "\n".join(f"- {label}: `{commands[key]}`" for key, label in [("BUILD_CMD", "Build"), ("TEST_CMD", "Test"), ("LINT_CMD", "Lint")] if key in commands)
    if block[-1] != "\n":
        block += "\n\n"
    block += "Shared skills are installed at user level. This repository's skill trees hold project-owned skills and opted-in stack packs only. Synchronize explicitly; startup hooks never install updates.\n" + end
    if start in text and end in text:
        text = re.sub(re.escape(start) + r".*?" + re.escape(end), lambda _: block, text, flags=re.S)
    else:
        text = text.rstrip() + "\n\n" + block + "\n"
    result = {"AGENTS.md": text.encode()}
    if not (project / "CLAUDE.md").exists():
        result["CLAUDE.md"] = b"@AGENTS.md\n"
    else:
        old = (project / "CLAUDE.md").read_bytes().decode("utf-8")
        if "@AGENTS.md" not in old:
            result["CLAUDE.md"] = (old.rstrip() + "\n\n@AGENTS.md\n").encode()
    # Antigravity reads AGENTS.md natively; the compatibility file adds no copy
    # of the instructions and does not depend on Claude's include semantics.
    if not (project / "GEMINI.md").exists():
        result["GEMINI.md"] = b"# Project guidance\n\nRead the project AGENTS.md and applicable nested instruction files before working.\n"
    return result


def rule_globs(meta: dict) -> list[str]:
    value = meta.get("globs", meta.get("paths", ""))
    if value.startswith("["):
        try:
            items = json.loads(value)
            if isinstance(items, list):
                return [str(item) for item in items]
        except ValueError:
            # Plain YAML inline arrays are common in native rule headers.
            return [item.strip().strip("\"'") for item in value[1:-1].split(",") if item.strip()]
    return [item.strip() for item in value.split(",") if item.strip()]


def antigravity_rule(text: str) -> str:
    meta = frontmatter(text)
    globs = rule_globs(meta)
    trigger = "always_on" if meta.get("alwaysApply", "").lower() == "true" else "glob" if globs else "model_decision" if meta.get("description") else "manual"
    fields = ["---", f"trigger: {trigger}", "description: " + json.dumps(meta.get("description", "Project guidance"))]
    if trigger == "glob":
        fields.append("globs: " + json.dumps(",".join(globs)))
    return "\n".join(fields) + "\n---\n\n" + body(text)


_CLAUDE_TO_AGY_TOOLS = {
    "read": "read_file",
    "glob": "read_file",
    "grep": "read_file",
    "edit": "edit_file",
    "write": "write_file",
    "bash": "run_command",
    "powershell": "run_command",
    "webfetch": "search_web",
    "websearch": "search_web",
}


_READ_ONLY_DENIED = {"run_command", "edit_file", "write_file"}


def _agent_tools(meta: dict[str, str]) -> list[str] | None:
    """Lower-case entries of an agent's ``tools:`` field, or None when it has no such field.

    A field that is empty or can't be read gives an empty list, which grants nothing.
    """
    if "tools" not in meta:
        return None
    return [t for t in (raw.strip(" []\"'").lower() for raw in meta["tools"].split(",")) if t]


def agent_denies_shell(meta: dict[str, str]) -> bool:
    """True for a ``read_only`` agent, or one whose ``tools:`` field names no shell tool."""
    if meta.get("side_effect_level") == "read_only":
        return True
    tools = _agent_tools(meta)
    return tools is not None and not any(t.split("(")[0] in {"bash", "powershell"} for t in tools)


def _antigravity_agent_policy(meta: dict[str, str]) -> tuple[list[str] | None, bool, str]:
    """Return (tools_allowlist_or_None, inherit_mcp, command_execution_policy).

    - Explicit ``tools:`` frontmatter maps strictly to canonical Antigravity tool names.
    - ``read_only`` agents never get shell, edit, write, or MCP tools, whatever ``tools:`` says.
    - ``external_export`` agents (MCP-backed external reviewers) omit the built-in ``tools``
      allowlist so both lazy (``call_mcp_tool``) and eager (``mcp_<server>_<tool>``) MCP tools
      remain callable, while keeping ``commandExecutionPolicy: off`` and ``inheritMcp: true``.
    - Write-capable agents receive file-edit and sandboxed shell tools.
    """
    raw_tools = _agent_tools(meta)
    side_effect = meta.get("side_effect_level", "")
    if raw_tools is not None:
        mapped: list[str] = []
        for token in raw_tools:
            agy_tool = _CLAUDE_TO_AGY_TOOLS.get(token)
            if side_effect == "read_only" and agy_tool in _READ_ONLY_DENIED:
                continue
            if agy_tool and agy_tool not in mapped:
                mapped.append(agy_tool)
        if "send_message" not in mapped:
            mapped.append("send_message")
        has_shell = "run_command" in mapped
        return mapped, False, ("sandbox" if has_shell else "off")
    if side_effect == "read_only":
        return ["read_file", "send_message"], False, "off"
    if side_effect == "external_export":
        return None, True, "off"
    if side_effect in {"local_write", "remote_write"}:
        return ["read_file", "edit_file", "write_file", "run_command", "send_message"], True, "sandbox"
    return ["read_file", "run_command", "send_message"], True, "sandbox"


def antigravity_agent(text: str, name: str = "reviewer") -> str:
    meta = frontmatter(text)
    model = meta.get("model", "inherit")
    if model not in {"inherit", "flash_lite", "flash", "pro"}:
        model = "inherit"
    tools, inherit_mcp, exec_policy = _antigravity_agent_policy(meta)
    fields = [
        "---",
        "name: " + json.dumps(meta.get("name", name)),
        "description: " + json.dumps(meta.get("description", "Review project changes")),
        "model: " + model,
        "mainAgent: false",
        "subagent: true",
    ]
    if tools is not None:
        fields.append("tools: [" + ", ".join(tools) + "]")
    fields.append("inheritMcp: " + ("true" if inherit_mcp else "false"))
    fields.append("commandExecutionPolicy: " + exec_policy)
    fields.extend(["---", ""])
    return "\n".join(fields) + body(text)


def codex_agent_limits(meta: dict[str, str]) -> str:
    """TOML that turns the shell off for an agent that must not have one.

    A Codex agent file can't set a sandbox or a tool list; it can only disable features.
    """
    return "\n[features]\nshell_tool = false\n" if agent_denies_shell(meta) else ""


def codex_agent(text: str, name: str) -> str:
    meta = frontmatter(text)
    return "\n".join(["name = " + json.dumps(name), "description = " + json.dumps(meta.get("description", name)),
                      "developer_instructions = " + json.dumps(body(text), ensure_ascii=False), ""]) + codex_agent_limits(meta)


def convert_server(source: dict, harness: str) -> tuple[dict, list[str]]:
    issues = []
    allowed = {"command", "args", "cwd", "env", "url", "serverUrl", "httpUrl", "headers", "env_vars", "type",
               "bearer_token_env_var", "startup_timeout_sec", "tool_timeout_sec", "enabled", "disabled",
               "timeoutSeconds", "enabledTools", "disabledTools", "tools"}
    out = {k: copy.deepcopy(v) for k, v in source.items() if k in allowed}
    if any(k in source for k in {"authProviderType", "oauth", "auth", "headersHelper", "envFile"}):
        issues.append("native authentication or envFile requires harness-specific registration")
    if source.get("disabled") is True or source.get("enabled") is False:
        issues.append("source disabled")
    env, inherited = {}, list(out.pop("env_vars", []))
    def env_ref(key):
        return "${" + ("env:" if harness == "cursor" else "") + key + "}"
    if harness != "codex":
        env.update({key: env_ref(key) for key in inherited})
    for key, value in out.pop("env", {}).items():
        reference = isinstance(value, str) and re.fullmatch(r"\$\{(?:env:)?([A-Z_][A-Z0-9_]*)\}", value)
        secret_key = re.search(r"(?i)key|token|password|secret|credential", key)
        if isinstance(value, str) and "://" in value:
            parsed_value = urlsplit(value)
            secret_key = secret_key or parsed_value.username or parsed_value.password or parsed_value.query
        if reference or secret_key:
            inherited.append(reference.group(1) if reference else key)
            if secret_key and not reference:
                issues.append(f"literal credential excluded; supply {key} through environment")
            if harness != "codex":
                env[key] = env_ref(reference.group(1) if reference else key)
        else:
            env[key] = value
    if env:
        out["env"] = env
    if harness == "codex" and inherited:
        out["env_vars"] = sorted(set(inherited))
    headers = out.get("headers", {})
    headers.update(copy.deepcopy(source.get("http_headers", {})))
    for key, variable in source.get("env_http_headers", {}).items():
        headers[key] = "${" + variable + "}"
    if harness != "codex" and out.get("bearer_token_env_var"):
        headers["Authorization"] = "Bearer " + env_ref(out.pop("bearer_token_env_var"))
    if headers:
        out["headers"] = headers
    for key, value in list(headers.items()):
        if re.search(r"(?i)authorization|key|token|secret", key):
            ref = re.search(r"\$\{(?:env:)?([A-Z_][A-Z0-9_]*)\}", str(value))
            if not ref:
                headers.pop(key)
                issues.append("literal authentication header excluded")
            elif harness == "codex":
                headers.pop(key)
                if key.lower() == "authorization":
                    out["bearer_token_env_var"] = ref.group(1)
                else:
                    out.setdefault("env_http_headers", {})[key] = ref.group(1)
            elif ref:
                headers[key] = re.sub(r"\$\{(?:env:)?[A-Z_][A-Z0-9_]*\}", lambda _: env_ref(ref.group(1)), str(value))
    if not headers:
        out.pop("headers", None)
    elif harness == "codex":
        out["http_headers"] = out.pop("headers")
    url = out.pop("url", None) or out.pop("serverUrl", None) or out.pop("httpUrl", None)
    if url:
        parsed = urlsplit(str(url))
        if parsed.username or parsed.password or parsed.query:
            issues.append("credential-bearing or query URL requires manual review")
        else:
            out["serverUrl" if harness == "antigravity" else "url"] = url
            if harness == "claude":
                out["type"] = source.get("type", "http")
            elif source.get("type") in {"sse", "ws", "websocket"}:
                issues.append("transport needs native compatibility review")
    if harness != "claude":
        out.pop("type", None)
    if harness == "cursor":
        out["type"] = "http" if url else "stdio"
    for field in ["command", "args", "cwd", "url", "serverUrl"]:
        if "${" in str(out.get(field, "")):
            issues.append("interpolated executable/path/URL needs native compatibility review")
    if harness != "antigravity":
        for agy_only in ("timeoutSeconds", "enabledTools", "disabledTools", "tools"):
            out.pop(agy_only, None)
    if harness == "codex":
        out.pop("disabled", None)
    else:
        out.pop("startup_timeout_sec", None)
        out.pop("tool_timeout_sec", None)
        out.pop("enabled", None)
        out.pop("disabled", None)
    return out, issues


def _toml_value(value) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, list):
        return "[" + ", ".join(_toml_value(v) for v in value) + "]"
    return json.dumps(str(value), ensure_ascii=False)


def add_toml_servers(existing: str, servers: dict) -> str:
    parsed = tomllib.loads(existing) if existing.strip() else {}
    text = existing.rstrip() + "\n"
    for name, entry in sorted(servers.items()):
        if name in parsed.get("mcp_servers", {}):
            continue
        key = "mcp_servers." + json.dumps(name)
        text += "\n[" + key + "]\n"
        for field, value in entry.items():
            if not isinstance(value, dict):
                text += field + " = " + _toml_value(value) + "\n"
        for field, mapping in entry.items():
            if isinstance(mapping, dict):
                text += "\n[" + key + "." + field + "]\n"
                text += "".join(json.dumps(k) + " = " + _toml_value(v) + "\n" for k, v in mapping.items())
    tomllib.loads(text)
    return text


def detect_project_commands(project: Path) -> dict:
    # Prefer recorded project contracts; do not execute inferred commands.
    try:
        from scripts.detect_commands import detect_commands
    except ImportError:
        sys.path.insert(0, str(ROOT))
        from scripts.detect_commands import detect_commands
    stack = "rust" if (project / "Cargo.toml").exists() else "node" if (project / "package.json").exists() else "python" if (project / "pyproject.toml").exists() or (project / "requirements.txt").exists() else "generic"
    try:
        return detect_commands(project, stack)
    except (OSError, ValueError):
        return {}


def report_markdown(report: dict) -> str:
    lines = ["# Agent setup inventory", "", "Machine-specific inventory; keep this report private and untracked.", "",
             "## Projects", "", "| Project | Update | Reason |", "|---|---|---|"]
    lines.extend(f"| {p['name']} | {'yes' if p['eligible'] else 'no'} | {p['reason']} |" for p in report["projects"])
    lines += ["", "## Skills", "", "| Scope | Project | Skill | Source |", "|---|---|---|---|"]
    lines.extend(f"| {a['scope']} | {a['project']} | {a['name']} | {a['relative']} |" for a in report["assets"] if a["kind"] == "skill")
    lines += ["", "## Summary", "", json.dumps(report["summary"], indent=2), "",
              f"Unreadable locations: {len(report['errors'])}. Duplicate groups: {len(report['duplicate_groups'])}.", ""]
    return "\n".join(lines)


def _json_bytes(value: dict) -> bytes:
    return (json.dumps(value, indent=2, ensure_ascii=False) + "\n").encode()


def project_command(framework: Path, name: str, source: Path, text: str) -> bool:
    """True when a repository's command differs from the shared library's."""
    if source.is_relative_to(framework):
        return False
    shared = framework / ".claude/commands" / (name + ".md")
    if not shared.is_file():
        return True
    expected = shared.read_bytes().decode("utf-8").replace("${PROJECT_NAME}", "the current project")
    return expected.replace("\r\n", "\n") != text.replace("\r\n", "\n")


def alias_links(text: str, aliases: dict[str, str]) -> str:
    """Rewrite a command's relative links for its new home in a skill folder."""
    def fix(match: re.Match) -> str:
        label, target, anchor = match.group(1), match.group(2), match.group(3) or ""
        sibling = re.fullmatch(r"\.\./skills/([^/]+)/SKILL\.md", target)
        name = sibling.group(1) if sibling else aliases.get(target.removesuffix(".md"))
        return f"[{label}](../{name}/SKILL.md{anchor})" if name else label
    return re.sub(r"(?<!!)\[([^\]]+)\]\((\.\./[^)#\s]+|[\w-]+\.md)(#[^)\s]*)?\)", fix, text)


def flat_bundle(framework: Path, name: str, source: Path, external: dict | None = None) -> dict[str, bytes]:
    """A skill's files under its flat name.

    An owning repo's plugin calls its skills next or /task:next. Harnesses that
    get flat copies know them as task-next, so names and sibling links follow.
    """
    files = skill_bundle(framework, name, source)
    if external is None:
        return files
    names = "|".join(re.escape(leaf) for leaf in sorted(external["names"], key=len, reverse=True))
    for rel, data in list(files.items()):
        if not rel.endswith(".md"):
            continue
        text = data.decode("utf-8")
        if external["plugin"]:
            text = re.sub(rf"(?<![\w:-]){re.escape(external['plugin'])}:({names})(?![\w-])", lambda m: external["names"][m.group(1)], text)

        def sibling(match: re.Match) -> str:
            ups, leaf = match.groups()
            if posixpath.normpath(posixpath.join(posixpath.dirname(rel), ups)) != "..":
                return match.group(0)  # Still inside this skill.
            return f"]({ups}{external['names'][leaf]}"
        text = re.sub(rf"\]\(((?:\.\./)+)({names})(?=/)", sibling, text)
        if rel == "SKILL.md":
            text += "\nResolve helper paths from this skill directory. Run project commands from the target workspace.\n"
        files[rel] = text.encode()
    drop_dead_links(files, framework / ".claude/skills", external["siblings"])
    return files


def native_assets(framework: Path, skill_sources: dict[str, Path], command_sources: dict[str, Path],
                  agent_sources: dict[str, Path], rule_sources: dict[str, Path], *, global_scope: bool = False,
                  antigravity_cli: bool = True, external: dict[str, dict] | None = None) -> dict[str, bytes]:
    result: dict[str, bytes] = {}
    skill_roots = [".claude/skills", ".agents/skills"]
    if global_scope:
        skill_roots += [".gemini/config/skills"]
        if antigravity_cli:
            skill_roots += [".gemini/antigravity-cli/skills"]
    # Cursor discovers .agents/skills and .claude/skills; avoid an additional
    # generated skill directory in deployment. The framework's legacy mirrors
    # are still generated by its source-of-truth synchronizer.
    for name, source in skill_sources.items():
        for rel, data in flat_bundle(framework, name, source, (external or {}).get(name)).items():
            for prefix in skill_roots:
                result[f"{prefix}/{name}/{rel}"] = data
    label = "framework" if global_scope else "project"
    aliases = {name: f"{label}-{name}" for name, source in command_sources.items()
               if global_scope or project_command(framework, name, source, source.read_bytes().decode("utf-8"))}
    for name, source in command_sources.items():
        text = source.read_bytes().decode("utf-8")
        if source.is_relative_to(framework):
            text = text.replace("${PROJECT_NAME}", "the current project")
        result[f".claude/commands/{name}.md"] = text.encode()
        result[f".cursor/commands/{name}.md"] = text.encode()
        # Explicit commands stay explicit across adapters. The namespace avoids
        # collisions with built-in commands such as /plan and /review. Shared
        # aliases live at user level; a repository aliases only its own commands.
        if global_scope or project_command(framework, name, source, text):
            alias = label + "-" + name
            generated = "---\nname: " + alias + "\ndescription: " + json.dumps(f"Explicit {label} workflow: " + name) + "\ndisable-model-invocation: true\n---\n\n" + alias_links(body(text), aliases)
            for prefix in skill_roots:
                result[f"{prefix}/{alias}/SKILL.md"] = generated.encode()
    for name, source in agent_sources.items():
        text = source.read_bytes().decode("utf-8")
        if source.is_relative_to(framework):
            text = text.replace("${PROJECT_NAME}", "the current project")
        result[f".claude/agents/{name}.md"] = text.encode()
        result[f".cursor/agents/{name}.md"] = text.encode()
        result[f".codex/agents/{name}.toml"] = codex_agent(text, name).encode()
        prefix = ".gemini/config/agents" if global_scope else ".agents/agents"
        result[f"{prefix}/{name}.md"] = antigravity_agent(text, name).encode()
        if global_scope and antigravity_cli:
            result[f".gemini/antigravity-cli/agents/{name}.md"] = antigravity_agent(text, name).encode()
    for name, source in rule_sources.items():
        text = source.read_bytes().decode("utf-8")
        meta = frontmatter(text)
        globs = rule_globs(meta)
        cursor_source = source.suffix == ".mdc" or ".cursor" in source.parts
        if cursor_source and meta.get("alwaysApply", "").lower() != "true" and not globs:
            # Claude has no model-decision rule trigger. Keep this guidance
            # explicitly invocable instead of accidentally making it always-on.
            alias = "project-rule-" + name
            result[f".claude/skills/{alias}/SKILL.md"] = ("---\nname: " + alias + "\ndescription: " + json.dumps("Explicit project rule: " + meta.get("description", name)) + "\ndisable-model-invocation: true\n---\n\n" + body(text)).encode()
        elif cursor_source:
            header = "---\npaths: " + json.dumps(globs) + "\n---\n\n" if globs else ""
            result[f".claude/rules/{name}.md"] = (header + body(text)).encode()
        else:
            result[f".claude/rules/{name}.md"] = text.encode()
        if cursor_source or "alwaysApply" in meta or "globs" in meta:
            result[f".cursor/rules/{name}.mdc"] = text.encode()
        else:
            header = "---\ndescription: " + json.dumps(meta.get("description", name)) + "\nalwaysApply: " + ("false" if globs else "true") + "\n"
            if globs:
                header += "globs: " + json.dumps(",".join(globs)) + "\n"
            result[f".cursor/rules/{name}.mdc"] = (header + "---\n\n" + body(text)).encode()
        prefix = ".gemini/config/rules" if global_scope else ".agents/rules"
        result[f"{prefix}/{name}.md"] = antigravity_rule(text).encode()
    if not global_scope:
        for directory in ["scripts/agent-memory", "scripts/agent_memory", "scripts/skill_harness", ".agent/workflows"]:
            for resource in (framework / directory).glob("*"):
                if resource.is_file() and resource.suffix in {".py", ".md"}:
                    result[f"{directory}/{resource.name}"] = resource.read_bytes()
        for resource in (framework / ".agent").glob("*.md"):
            if resource.name not in {"SKILL_INVENTORY.md", "SESSION_NOTES.md"}:
                result[f".agent/{resource.name}"] = resource.read_bytes()
        for name in ["schema.md", "CURSOR_USAGE.md"]:
            resource = framework / ".agent-memory" / name
            if resource.exists():
                result[f".agent-memory/{name}"] = resource.read_bytes()
    return result


def owned_files(state: Path, target: Path) -> dict:
    key = digest(str(target.resolve()).encode())[:20]
    manifest = state / "targets" / (key + ".json")
    if not manifest.exists():
        return {}
    data = json.loads(manifest.read_text(encoding="utf-8"))
    if Path(data["root"]).resolve() != target.resolve():
        raise ValueError("ownership manifest target mismatch")
    return data["files"]


def save_ownership(state: Path, receipt: Path, target: Path) -> None:
    owned = owned_files(state, target)
    run = load_receipt(receipt)
    key = digest(str(target.resolve()).encode())[:20]
    touched = [Path(entry["path"]).relative_to(target).as_posix() for entry in run["writes"] if Path(entry["path"]).is_relative_to(target)]
    # Rollback restores files; this lets it restore what the ledger said about them too.
    write_json(receipt.parent / f"ownership-{key}.json", {"root": str(target), "files": {rel: owned.get(rel) for rel in touched}})
    for entry in run["writes"]:
        path = Path(entry["path"])
        if path.is_relative_to(target) and entry["status"] == "written":
            rel = path.relative_to(target).as_posix()
            if entry["after_sha256"] is None:
                owned.pop(rel, None)
            else:
                # After a merge the library text stays the base. Recording the
                # merged text would make the user's edit look like ours.
                merged = entry.get("library_content")
                owned[rel] = {"content": merged or entry["content"], "sha256": entry["after_sha256"], **({"merged": True} if merged else {})}
    write_json(state / "targets" / (key + ".json"), {"root": str(target), "files": owned})


def restore_ownership(state: Path, receipt: Path, restored: list[str]) -> int:
    """Put ledger entries back for rolled-back files; returns how many changed.

    Receipts older than the snapshot have nothing to restore from, so their
    files stay unowned, which keeps them out of automatic pruning.
    """
    changed = 0
    for snapshot in receipt.parent.glob("ownership-*.json"):
        data = json.loads(snapshot.read_text(encoding="utf-8"))
        target = Path(data["root"])
        owned = owned_files(state, target)
        for value in restored:
            rel = Path(value).relative_to(target).as_posix() if Path(value).is_relative_to(target) else None
            if rel in data["files"]:
                prior = data["files"][rel]
                if prior is None:
                    owned.pop(rel, None)
                else:
                    owned[rel] = prior
                changed += 1
        write_json(state / "targets" / (digest(str(target.resolve()).encode())[:20] + ".json"), {"root": str(target), "files": owned})
    return changed


def library_sources(framework: Path, manifest: dict, project_name: str | None = None) -> tuple[dict, dict, dict, dict]:
    skills = {}
    for entry in manifest["skills"]:
        if entry["pack"] == "core" or project_name is None and entry.get("global", False) or project_name is not None and project_name in entry.get("projects", []):
            skills[entry["id"]] = framework / entry["source"]
    commands = {p.stem: p for p in (framework / ".claude/commands").glob("*.md")}
    agents = {p.stem: p for p in (framework / ".claude/agents").glob("*.md")}
    rules = {p.stem: p for p in (framework / ".claude/rules").glob("*.md")}
    return skills, commands, agents, rules


def shipping_plugin(entry: dict) -> str | None:
    """The Claude Code plugin that ships a library skill, if one does."""
    return None if entry.get("pack") == "retired" else entry.get("plugin") or entry.get("family")


def _marketplace(root: Path) -> str | None:
    """The marketplace name a repo declares, or None if it can't be read."""
    try:
        return json.loads((root / ".claude-plugin/marketplace.json").read_text(encoding="utf-8-sig")).get("name")
    except (OSError, ValueError, AttributeError):
        return None


def plugin_assets(framework: Path, projects_root: Path, manifest: dict) -> dict[str, dict[str, tuple[str, str]]]:
    """Map what Claude Code plugins ship to (plugin@marketplace, file in that plugin).

    Skills follow the library. Commands and agents follow the generated
    plugins/<family> trees, so one that no plugin carries keeps its flat copy.
    """
    def qualified(plugin: str, root: Path) -> str:
        market = _marketplace(root)
        return f"{plugin}@{market}" if market else plugin

    shipped: dict[str, dict[str, tuple[str, str]]] = {"skills": {}, "commands": {}, "agents": {}}
    for entry in manifest["skills"]:
        plugin = shipping_plugin(entry)
        if plugin:
            external = entry.get("external")
            owner = projects_root / external["repo"] if external else framework
            leaf = Path(external["source"]).name if external else plugin_name(plugin, entry["id"])
            shipped["skills"][entry["id"]] = (qualified(plugin, owner), f"skills/{leaf}/SKILL.md")
    for kind in ("commands", "agents"):
        for path in sorted((framework / "plugins").glob(f"*/{kind}/*.md")):
            shipped[kind][path.stem] = (qualified(path.parents[1].name, framework), f"{kind}/{path.name}")
    return shipped


def plugin_gaps(user: Path, required: set[tuple[str, str]]) -> dict[str, str]:
    """Why Claude Code can't get each required (plugin, file) now, by plugin."""
    def read(rel: str, key: str) -> dict:
        try:
            value = json.loads((user / rel).read_text(encoding="utf-8")).get(key)
        except (OSError, ValueError, AttributeError):
            return {}
        return value if isinstance(value, dict) else {}

    enabled = read(".claude/settings.json", "enabledPlugins")
    installed = read(".claude/plugins/installed_plugins.json", "plugins")
    needed: dict[str, set[str]] = {}
    for plugin, asset in required:
        needed.setdefault(plugin, set()).add(asset)
    gaps = {}
    for plugin, assets in sorted(needed.items()):
        records = installed.get(plugin)
        roots = [Path(item["installPath"]) for item in records if isinstance(item, dict) and item.get("scope") == "user"
                 and isinstance(item.get("installPath"), str)] if isinstance(records, list) else []
        if "@" not in plugin:
            gaps[plugin] = "its marketplace can't be read from the owning repository's checkout"
        elif not roots or enabled.get(plugin) is not True:
            gaps[plugin] = "not enabled at user level"
        else:
            absent = sorted(asset for asset in assets if not any((root / asset).is_file() for root in roots))
            if absent:
                gaps[plugin] = "the installed version lacks " + ", ".join(absent)
    return gaps


def external_sources(projects_root: Path, manifest: dict, skills: dict[str, Path]) -> tuple[dict[str, dict], list[dict]]:
    """Point skills another repo owns at that repo's checkout, updating skills in place.

    Returns how to flatten each one, and diagnostics naming the commit used.
    Without the checkout the library copy stands in. With neither, the skill has
    no files, so the plan leaves installed copies alone.
    """
    entries = [entry for entry in manifest["skills"] if entry.get("external") and entry["id"] in skills]
    siblings = frozenset(skills)
    flatten, diagnostics, repos = {}, [], {}
    for entry in entries:
        repo, relative = entry["external"]["repo"], entry["external"]["source"]
        root = projects_root / repo
        source = root / relative
        if repo in {"", ".", ".."} or Path(repo).name != repo or not source.resolve().is_relative_to(root.resolve()):
            raise ValueError(f"external source must stay inside its repo: {entry['id']}")
        if linked(root) or not (source / "SKILL.md").is_file():
            fallback = "using the library copy" if (skills[entry["id"]] / "SKILL.md").is_file() else "installed copies are kept as they are"
            diagnostics.append({"target": "global", "kind": "external-source", "skill": entry["id"], "reason": f"{repo}/{relative} not found; {fallback}"})
            continue
        skills[entry["id"]] = source
        flatten[entry["id"]] = {"plugin": entry.get("plugin"), "siblings": siblings,
                                "names": {Path(e["external"]["source"]).name: e["id"] for e in entries if e["external"]["repo"] == repo}}
        repos.setdefault(repo, []).append(relative)
    for repo, paths in sorted(repos.items()):
        def git(*args: str) -> str | None:
            result = subprocess.run(["git", "-C", str(projects_root / repo), *args], capture_output=True, encoding="utf-8", errors="replace")
            return result.stdout.strip() if result.returncode == 0 else None
        changes = git("status", "--porcelain", "--", *paths)
        state = "not a Git checkout" if changes is None else f"commit {git('rev-parse', '--short', '--verify', 'HEAD') or 'none'}" + (", with uncommitted changes" if changes else "")
        diagnostics.append({"target": "global", "kind": "external-source", "repo": repo, "reason": f"{len(paths)} skills from {state}"})
    return flatten, diagnostics


def _mcp_sources(root: Path, global_scope: bool) -> dict:
    paths = [".cursor/mcp.json", ".mcp.json", ".codex/config.toml"]
    if global_scope:
        paths = [".codex/config.toml", ".cursor/mcp.json", ".claude.json", ".gemini/config/mcp_config.json", ".gemini/antigravity/mcp_config.json"]
    servers = {}
    for rel in paths:
        path = root / rel
        if not path.exists():
            continue
        try:
            data = read_config(path)
        except (ValueError, OSError):
            continue
        for name, server in data.get("mcp_servers", data.get("mcpServers", {})).items():
            if isinstance(server, dict) and name not in servers:
                servers[name] = server
    if global_scope:
        # Project endpoints are never promoted just because they appear in a
        # user-level config. Keep existing registrations, but do not spread them.
        # The same goes for servers that only some projects need, such as github,
        # openaiDeveloperDocs and jev-engineering: they may have been taken out of a
        # global config on purpose.
        servers = {name: value for name, value in servers.items()
                   if any(x in name.lower() for x in ["llmwiki", "jev", "agent-mail", "context7", "fff", "graphify", "docker-mcp", "subagent-orchestrator"])
                   and not any(x in name.lower() for x in ["project-twelve", "unity", "is-be", "ingame", "jev-engineering"])}
    return servers


def dependency_issues(server: dict) -> list[str]:
    issues = []
    command = server.get("command")
    if command and not (Path(command).is_file() or shutil.which(command)):
        issues.append("executable unavailable")
    for arg in server.get("args", []):
        if not isinstance(arg, str):
            issues.append("argument is not a string")
        elif re.match(r"(?i)(--api[-_]key|--token|--password|--secret)(=|$)", arg):
            issues.append("credential CLI argument requires review")
        elif Path(arg).is_absolute() and not Path(arg).exists():
            issues.append("absolute argument path unavailable")
    return issues


def mcp_files(root: Path, *, global_scope: bool) -> tuple[dict[str, bytes], list[dict], set[str]]:
    sources = _mcp_sources(root, global_scope)
    files, diagnostics, adopt = {}, [], set()
    locations = {"claude": ".claude.json" if global_scope else ".mcp.json",
                 "cursor": ".cursor/mcp.json", "codex": ".codex/config.toml",
                 "antigravity": ".gemini/config/mcp_config.json" if global_scope else ".agents/mcp_config.json"}
    if global_scope and (root / ".gemini/antigravity/mcp_config.json").exists():
        locations["antigravity-legacy"] = ".gemini/antigravity/mcp_config.json"
    for harness, rel in locations.items():
        path = root / rel
        converted = {}
        for name, server in sources.items():
            if not global_scope:
                server = copy.deepcopy(server)
                for field in ["command", "cwd", "args"]:
                    values = server.get(field)
                    def resolve(value):
                        return value.replace("${workspaceFolder}", str(root.absolute())).replace("${/}", os.sep) if isinstance(value, str) else value
                    if isinstance(values, list):
                        server[field] = [resolve(value) for value in values]
                    elif values is not None:
                        server[field] = resolve(values)
            entry, issues = convert_server(server, harness.split("-")[0])
            issues += dependency_issues(entry)
            if issues:
                diagnostics.append({"harness": harness, "server": name, "status": "preserved_existing/not_added", "issues": issues})
                continue
            converted[name] = entry
        try:
            if harness == "codex":
                old = path.read_text(encoding="utf-8") if path.exists() else ""
                new = add_toml_servers(old, converted)
                files[rel] = new.encode()
            else:
                old = read_config(path) if path.exists() else {}
                new = merge_json(old, {"mcpServers": converted})
                files[rel] = path.read_bytes() if path.exists() and new == old else _json_bytes(new)
            adopt.add(rel)
        except (OSError, ValueError) as exc:
            diagnostics.append({"harness": harness, "status": "invalid existing config preserved", "issues": [type(exc).__name__]})
    return files, diagnostics, adopt


def _instructions_merge(path: Path, addition: str) -> bytes:
    old = path.read_bytes().decode("utf-8") if path.exists() else ""
    start, end = "<!-- BEGIN FRAMEWORK GLOBAL -->", "<!-- END FRAMEWORK GLOBAL -->"
    block = start + "\n" + addition.strip() + "\n" + end
    if start in old and end in old:
        old = re.sub(re.escape(start) + r".*?" + re.escape(end), lambda _: block, old, flags=re.S)
    else:
        old = old.rstrip() + "\n\n" + block + "\n"
    return old.encode()


def _project_sources(framework: Path, project: Path, manifest: dict, owned: dict | None = None):
    selected = list(library_sources(framework, manifest, project.name))
    # A plugin delivers these, so a project gets no new copy. Copies it already
    # has are neither refreshed nor mirrored; the repository drops them itself.
    for entry in manifest["skills"]:
        if shipping_plugin(entry):
            selected[0].pop(entry["id"], None)
    retired = {entry["id"] for entry in manifest["skills"]} - set(selected[0])
    # Existing project canonical assets carry real project contracts. Preserve
    # these and generate missing/native mirrors from them, rather than replacing
    # project-specific versions with a generic source.
    for index, kind in enumerate(["skills", "commands", "agents", "rules"]):
        canonical = manifest.get("project_sync_contracts", {}).get(project.name, {}).get("canonical", ".claude")
        prefixes = [".agent", ".agents", ".claude", ".cursor"] if canonical == ".cursor" else [".agent", ".agents", ".cursor", ".claude"]
        for prefix in prefixes:
            directory = project / prefix / kind
            if not directory.is_dir():
                continue
            if kind == "skills":
                for skill in directory.iterdir():
                    if skill.is_dir() and not linked(skill) and (skill / "SKILL.md").exists():
                        if generated_alias(skill) or skill.name in retired:
                            continue
                        if skill.name in selected[index] and (skill / "SKILL.md").relative_to(project).as_posix() in (owned or {}):
                            continue
                        selected[index][skill.name] = skill
            else:
                for asset in directory.glob("*"):
                    if asset.is_file() and asset.suffix in {".md", ".mdc"} and asset.stem.lower() not in {"readme", "index"}:
                        if asset.stem in selected[index] and asset.relative_to(project).as_posix() in (owned or {}):
                            continue
                        selected[index][asset.stem] = asset
    return selected


def generated_alias(skill: Path) -> bool:
    """True for a skill the installer generated from a command or rule."""
    if not (skill / "SKILL.md").is_file():
        return False
    description = frontmatter((skill / "SKILL.md").read_text(encoding="utf-8", errors="replace")).get("description", "")
    return any(skill.name.startswith(prefix) and description.startswith(marker) for prefix, marker in GENERATED_ALIASES)


def skill_references(project: Path) -> dict[str, set[str]] | None:
    """Map each skill name to repository files that reach into its directory.

    Returns None without Git, because then nothing proves a skill is unused.
    """
    result = subprocess.run(["git", "-c", "core.quotepath=off", "-C", str(project), "grep", "-I", "--untracked", "-o", "-E",
                             r"skills/[A-Za-z0-9_.-]+/"], capture_output=True, encoding="utf-8", errors="replace")
    if result.returncode not in {0, 1}:
        return None
    references: dict[str, set[str]] = {}
    for line in result.stdout.splitlines():
        rel, _, match = line.rpartition(":")
        references.setdefault(match.split("/")[1], set()).add(rel)
    return references


def _unmodified(path: Path, entry: dict) -> bool:
    """True when a file still matches its ownership ledger, ignoring line endings."""
    if not path.is_file() or entry.get("merged"):
        return False
    data = path.read_bytes()
    return digest(data) == entry.get("sha256") or data.replace(b"\r\n", b"\n") == base64.b64decode(entry.get("content") or "").replace(b"\r\n", b"\n")


def _prune_blocker(root: Path, skill: Path, owned: dict, references: dict[str, set[str]] | None, retiring: tuple[str, ...]) -> str | None:
    if not owned:
        return "no ownership ledger"
    if references is None:
        return "no Git history to check references"
    for path in sorted(skill.rglob("*")):
        rel = path.relative_to(root).as_posix()
        if path.name in PROTECTED_NAMES:
            return "protected file name: " + rel
        if linked(path):
            return "linked path: " + rel
        if not path.is_file() or "__pycache__" in path.parts or path.suffix in {".pyc", ".pyo"}:
            continue
        if rel not in owned:
            return "unowned file: " + rel
        if not _unmodified(path, owned[rel]):
            return "edited file: " + rel
    # Installer-written docs and bundled copies only describe skills, which stay
    # available by name at user level. A file the repository owns is a dependency.
    outside = sorted(rel for rel in references.get(skill.name, ()) if not rel.startswith(retiring)
                     and "/references/shared/" not in rel and not (rel in owned and _unmodified(root / rel, owned[rel])))
    return "referenced by " + outside[0] if outside else None


def prune_skills(root: Path, trees: tuple[str, ...], retired, owned: dict, references: dict[str, set[str]] | None) -> tuple[list[dict], dict[str, str]]:
    """Plan whole-bundle deletes for retired skills; report what must stay.

    A skill stays in every harness tree if any copy is blocked, so harnesses
    never disagree about which skills a repository has.
    """
    candidates = [skill for tree in trees if (root / tree).is_dir() for skill in sorted((root / tree).iterdir())
                  if skill.is_dir() and not linked(skill) and retired(skill)]
    retiring = tuple(skill.relative_to(root).as_posix() + "/" for skill in candidates)
    kept: dict[str, str] = {}
    for skill in candidates:
        blocker = _prune_blocker(root, skill, owned, references, retiring)
        if blocker:
            kept.setdefault(skill.name, blocker)
    return [{"path": str(path.absolute()), "relative": path.relative_to(root).as_posix(), "action": "delete",
             "before_sha256": digest(path.read_bytes()), "after_sha256": None, "content": "", "before_content": None}
            for skill in candidates if skill.name not in kept for path in sorted(skill.rglob("*")) if path.is_file()], kept


def prune_files(root: Path, relatives: list[str], owned: dict) -> tuple[list[dict], dict[str, str]]:
    """Plan deletes for single files the installer wrote; report the ones that must stay."""
    operations, kept = [], {}
    for rel in relatives:
        path = root / rel
        if not path.is_file():
            continue
        if linked(path):
            kept[path.stem] = "linked path: " + rel
        elif rel not in owned:
            kept[path.stem] = "unowned file: " + rel
        elif not _unmodified(path, owned[rel]):
            kept[path.stem] = "edited file: " + rel
        else:
            operations.append({"path": str(path.absolute()), "relative": rel, "action": "delete",
                               "before_sha256": digest(path.read_bytes()), "after_sha256": None, "content": "", "before_content": None})
    return operations, kept


def stale_files(root: Path, trees: tuple[str, ...], desired: dict[str, bytes], owned: dict) -> list[dict]:
    """Plan deletes for unedited files an installed skill no longer ships.

    Whole retired skills go through prune_skills. Anything the installer did not
    write, or that was edited since, stays. So does everything in a skill whose
    installed SKILL.md differs from the new one, because a held or conflicted
    copy can still link to these files. They go on a later plan, once it matches.
    """
    def current(skill_file: str) -> bool:
        path = root / skill_file
        return path.is_file() and path.read_bytes().replace(b"\r\n", b"\n") == desired[skill_file].replace(b"\r\n", b"\n")

    result = []
    for rel, record in sorted(owned.items()):
        tree = next((t for t in trees if rel.startswith(t + "/")), None)
        path = root / rel
        if not tree or rel in desired or not path.is_file() or linked(path) or path.name in PROTECTED_NAMES:
            continue
        skill_file = f"{tree}/{rel[len(tree) + 1:].split('/')[0]}/SKILL.md"
        if skill_file in desired and current(skill_file) and _unmodified(path, record):
            result.append({"path": str(path.absolute()), "relative": rel, "action": "delete",
                           "before_sha256": digest(path.read_bytes()), "after_sha256": None, "content": "", "before_content": None})
    return result


def comparable(data: bytes, project: str, *, command: bool = False) -> str:
    """Hash content without what the installer rewrites, so old copies still match."""
    text = data.decode("utf-8", errors="replace").replace("\r\n", "\n")
    if command:
        text = body(text)
    for word in ("${PROJECT_NAME}", "the current project", project):
        text = text.replace(word, "@")
    text = text.replace("Resolve helper paths from this skill directory. Run project commands from the target workspace.", "")
    text = re.sub(r"\.claude/skills/[a-z0-9-]+/scripts/", "scripts/", text)
    # Older installers left ~/scripts/ where the library says ~/.claude/skills/<name>/scripts/.
    text = text.replace("~/scripts/", "scripts/")
    text = re.sub(r"\[([^\]]*)\]\([^)\s]*\)", r"\1", text)
    text = re.sub(r"_ROOT = .*$", "_ROOT", text, flags=re.M)
    return digest(re.sub(r"[ \t]+$", "", text, flags=re.M).strip().encode())


def bundle_source(name: str, rel: str) -> str:
    """The library path a file in an installed skill bundle came from."""
    if "references/shared/" in rel:
        return rel.split("references/shared/", 1)[1]
    runtime = re.search(r"_runtime/(scripts/.+)$", rel)
    if runtime:
        return runtime.group(1)
    if name in {"agent-memory", "eval"} and rel.startswith("scripts/agent-memory/"):
        return rel
    return f".claude/skills/{name}/{rel}"


def _git(root: Path, *args: str) -> bytes:
    return subprocess.run(["git", "-c", "core.quotepath=off", "-C", str(root), *args], capture_output=True).stdout


def library_versions(framework: Path, path: str, project: str, cache: dict, command: bool = False) -> set[str]:
    """Comparable hashes of every committed version of a library file."""
    key = (path, command)
    if key not in cache:
        commits = _git(framework, "log", "--all", "--format=%H", "--", path).decode().split()
        cache[key] = {comparable(_git(framework, "show", f"{commit}:{path}"), project, command=command) for commit in commits}
    return cache[key]


def _tracked_blocker(framework: Path, project: Path, skill: Path, tracked: set[str], changed: set[str], cache: dict) -> str | None:
    alias = skill.name.startswith("framework-")
    for path in sorted(skill.rglob("*")):
        rel = path.relative_to(project).as_posix()
        if linked(path):
            return "linked path: " + rel
        if not path.is_file() or "__pycache__" in path.parts or path.suffix in {".pyc", ".pyo"}:
            continue
        if path.name in PROTECTED_NAMES:
            return "protected file name: " + rel
        if rel not in tracked:
            return "untracked file: " + rel
        data = path.read_bytes()
        if rel in changed and data.replace(b"\r\n", b"\n") != _git(project, "show", f"HEAD:{rel}").replace(b"\r\n", b"\n"):
            return "uncommitted edit: " + rel
        inner = path.relative_to(skill).as_posix()
        source = f".claude/commands/{skill.name.removeprefix('framework-')}.md" if alias and inner == "SKILL.md" else bundle_source(skill.name, inner)
        if comparable(data, project.name, command=alias) not in library_versions(framework, source, project.name, cache, alias):
            return "differs from every library version: " + rel
    return None


def tracked_retirement(framework: Path, project: Path, manifest: dict) -> dict:
    """List tracked copies of retired skills that are safe to remove. Changes nothing.

    plan needs an ownership ledger, which many repositories lack. Git proves the
    same things here: a file is committed, unedited, unreferenced, and equal to
    some past library version. Remove the result with git rm on a branch, so
    history is the rollback. A skill stays in every tree if any copy is blocked.
    """
    references = skill_references(project)
    if references is None:
        raise ValueError(f"no Git history to check references: {project.name}")
    library_ids = {entry["id"] for entry in manifest["skills"]}
    opted_in = set(library_sources(framework, manifest, project.name)[0])
    tracked = {name for name in _git(project, "ls-files", "-z").decode("utf-8", "replace").split("\0") if name}
    changed = {name for name in _git(project, "diff", "--name-only", "-z", "HEAD").decode("utf-8", "replace").split("\0") if name}

    def retired(skill: Path) -> bool:
        if skill.name in library_ids:
            return skill.name not in opted_in
        return skill.name.startswith("framework-") and generated_alias(skill)

    candidates = [skill for tree in (*PROJECT_SKILL_TREES, ".agent/skills") if (project / tree).is_dir() for skill in sorted((project / tree).iterdir())
                  if skill.is_dir() and not linked(skill) and retired(skill)
                  and any(name.startswith(skill.relative_to(project).as_posix() + "/") for name in tracked)]
    retiring = tuple(skill.relative_to(project).as_posix() + "/" for skill in candidates)
    kept: dict[str, str] = {}
    cache: dict = {}
    for skill in candidates:
        blocker = _tracked_blocker(framework, project, skill, tracked, changed, cache)
        outside = sorted(rel for rel in references.get(skill.name, ()) if not rel.startswith(retiring) and "/references/shared/" not in rel)
        blocker = blocker or ("referenced by " + outside[0] if outside else None)
        if blocker:
            kept.setdefault(skill.name, blocker)
    retire: dict[str, list[str]] = {}
    for skill in candidates:
        if skill.name not in kept:
            files = [path.relative_to(project).as_posix() for path in skill.rglob("*") if path.is_file() and "__pycache__" not in path.parts]
            retire.setdefault(skill.name, []).extend(sorted(files))
    return {"project": project.name, "retire": {name: sorted(files) for name, files in sorted(retire.items())}, "kept": dict(sorted(kept.items()))}


def tier_diagnostics(target: str, kept: dict[str, str], global_names: set[str]) -> list[dict]:
    return [{"target": target, "kind": "tier-collision" if skill in global_names else "tier-review", "skill": skill, "reason": reason}
            for skill, reason in sorted(kept.items())]


def drop_stale_skill_disables(text: str, projects_root: Path) -> str:
    """Drop disable entries for repository copies that no longer exist."""
    def replace(match: re.Match) -> str:
        path = Path(json.loads(match.group(1)))
        return "" if path.is_relative_to(projects_root) and not path.exists() else match.group(0)
    cleaned = re.sub(r'\r?\n\[\[skills\.config\]\]\r?\npath = ("(?:[^"\\]|\\.)*")\r?\nenabled = false(?=\r?\n)', replace, text)
    # Match add_toml_servers, or the next plan would rewrite the file for whitespace alone.
    return text if cleaned == text else cleaned.rstrip() + "\n"


def project_sync_contract(project: Path, files: dict, contract: dict, owned: dict, state: Path, prune: set[str] | frozenset[str] = frozenset(),
                          held: set[str] | frozenset[str] = frozenset(), kept: dict[str, str] | None = None):
    """Render a reviewed repo's own generator in an isolated temporary tree.

    Only hash-reviewed stdlib generators can run. No real destination is
    touched while planning, and MCP, permission, hook and Git files are absent.
    Native canonical direction and repository-specific rule conversions win.
    Held skills belong to a plugin now: the result neither mirrors nor deletes
    the repository's copies. A file the generator doesn't render is deleted only
    if the installer wrote it and nobody edited it; kept collects the others.
    """
    script_rel = "scripts/sync_assistant_trees.py"
    script = project / script_rel
    current = script.read_bytes()
    baseline = owned.get(script_rel)
    if digest(current) != contract["sha256"] and not (baseline and digest(current) == baseline["sha256"]):
        raise ValueError(f"unreviewed project synchronization script: {project.name}")
    source = current.decode("utf-8").replace("\r\n", "\n")
    source = source.replace("shutil.copytree(child, dst / child.name)", 'shutil.copytree(child, dst / child.name, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo"))')
    source = source.replace("shutil.copytree(child, CODEX_SKILLS / child.name)", 'shutil.copytree(child, CODEX_SKILLS / child.name, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo"))')
    if 'if "__pycache__" in path.parts or path.suffix in {".pyc", ".pyo"}:' not in source:
        source = source.replace('for path in root.rglob("*"):\n', 'for path in root.rglob("*"):\n        if "__pycache__" in path.parts or path.suffix in {".pyc", ".pyo"}:\n            continue\n')
    source = source.replace("if sub.is_file():", 'if sub.is_file() and "__pycache__" not in sub.parts and sub.suffix not in {".pyc", ".pyo"}:')
    prefixes = tuple(f"{h}/{k}/" for h in [".claude", ".cursor"] for k in ["skills", "commands", "agents", "rules"])
    prefixes += (".agents/skills/", ".codex/agents/")
    staging = state / "staging"
    staging.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=project.name + "-", dir=staging) as temporary:
        root = Path(temporary)
        existing = {}
        for prefix in prefixes:
            directory = project / prefix
            if not directory.is_dir():
                continue
            for path in directory.rglob("*"):
                if not path.is_file() or linked(path) or any(part in SKIP for part in path.relative_to(directory).parts) or path.name.startswith(".env"):
                    continue
                rel = path.relative_to(project).as_posix()
                existing[rel] = path.read_bytes()
                if rel in prune:
                    continue  # Absent from staging, so the generator cannot mirror it back.
                dest = root / rel
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(existing[rel])
        for rel, content in files.items():
            if rel.startswith(prefixes) or rel == "AGENTS.md":
                dest = root / rel
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(content)
        if contract["canonical"] == ".cursor":
            for rel, content in files.items():
                if rel.startswith(".claude/skills/"):
                    dest = root / rel.replace(".claude/skills/", ".cursor/skills/", 1)
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    dest.write_bytes(content)
        (root / "scripts").mkdir(exist_ok=True)
        (root / contract["canonical"] / "skills").mkdir(parents=True, exist_ok=True)
        module = types.ModuleType("reviewed_project_sync")
        module.__file__ = str(root / script_rel)
        with contextlib.redirect_stdout(io.StringIO()):
            exec(compile(source, module.__file__, "exec"), module.__dict__)
            function = module.sync_cursor_to_claude if contract["canonical"] == ".cursor" else module.sync
            if function(check=False) != 0:
                raise ValueError("project generator failed")
        rendered = {}
        for prefix in prefixes:
            for path in (root / prefix).rglob("*"):
                if path.is_file() and not any(part in SKIP for part in path.relative_to(root).parts):
                    rendered[path.relative_to(root).as_posix()] = path.read_bytes()
        if (root / ".agents/AGENTS.md").is_file():
            rendered[".agents/AGENTS.md"] = (root / ".agents/AGENTS.md").read_bytes()
        def is_held(rel: str) -> bool:
            parts = rel.split("/")
            return parts[1] == "skills" and parts[2] in held
        rendered = {rel: content for rel, content in rendered.items() if not is_held(rel)}
        existing = {rel: content for rel, content in existing.items() if not is_held(rel)}
        # Preserve the repo generator's Codex agent serialization exactly.
        # Plan comparison may otherwise retain a semantically equivalent TOML
        # spelling that an older strict byte comparison rejects.
        exact = {rel for rel in rendered if rel.startswith(".codex/agents/")}
        deletions = []
        for rel in sorted(set(existing) - set(rendered)):
            path = project / rel
            # prune_skills has already checked what it retires.
            if rel not in prune and (rel not in owned or not _unmodified(path, owned[rel])):
                if kept is not None:
                    kept[rel] = ("edited" if rel in owned else "unowned") + " file that the project's generator doesn't produce"
                continue
            deletions.append({"path": str(path.absolute()), "relative": rel, "action": "delete", "before_sha256": digest(existing[rel]), "after_sha256": None, "content": "", "before_content": None})
        for rel in list(files):
            if rel.startswith(prefixes):
                files.pop(rel)
        files.update(rendered)
        files[script_rel] = source.encode()
        return set(rendered) | {script_rel}, deletions, exact


def overlay_sources(path: Path, reserved: set[str]) -> dict[str, Path]:
    """Read a local manifest of extra user-level skills kept outside this library."""
    root = path.resolve().parent
    sources = {}
    for entry in json.loads(path.read_text(encoding="utf-8")).get("skills", []):
        name, source = entry["id"], (root / entry["source"]).resolve()
        if not source.is_relative_to(root) or not (source / "SKILL.md").is_file():
            raise ValueError(f"overlay source must be a skill beside its manifest: {name}")
        if name in reserved:
            raise ValueError(f"overlay skill collides with the library: {name}")
        sources[name] = source
    return sources


def build_plan(framework: Path, projects_root: Path, user: Path, state: Path,
               selected_projects: list[str] | None = None, scope: str = "all", overlay: Path | None = None) -> dict:
    manifest = json.loads((framework / ".agent/setup/library.json").read_text(encoding="utf-8"))
    operations, targets, coverage, diagnostics = [], [], [], []
    global_sources = library_sources(framework, manifest)
    external, external_diagnostics = external_sources(projects_root, manifest, global_sources[0])
    if scope != "projects":
        diagnostics += external_diagnostics
    if overlay:
        reserved = {entry["id"] for entry in manifest["skills"]} | {"framework-" + name for name in global_sources[1]}
        global_sources[0].update(overlay_sources(overlay, reserved))
    global_files = native_assets(framework, *global_sources, global_scope=True, external=external)
    library_ids = {entry["id"] for entry in manifest["skills"]}
    # Names resolved at user level. Claude prefers personal over project, so a
    # repository copy under one of these names would be ignored there.
    global_names = set(global_sources[0]) | {"framework-" + name for name in global_sources[1]}
    # Bring existing personal copies onto the same portable content without
    # creating more legacy discovery roots. Only reviewed hashes can be adopted.
    reviewed = manifest.get("reviewed_global_adoptions", [])
    global_owned = owned_files(state, user)
    global_reviewed_adopt = set()
    for entry in reviewed:
        rel = entry["relative"]
        path = user / rel
        if not path.is_file() or digest(path.read_bytes()) != entry["sha256"] and rel not in global_owned:
            continue
        skill_root = Path(rel).parent
        source = global_sources[0].get(entry["skill"])
        if source:
            for child, content in flat_bundle(framework, entry["skill"], source, external.get(entry["skill"])).items():
                target = (skill_root / child).as_posix()
                global_files[target] = content
                # Retain unknown changed helpers; SKILL.md is the reviewed file.
                if child == "SKILL.md" and digest(path.read_bytes()) == entry["sha256"]:
                    global_reviewed_adopt.add(target)
    for entry in manifest.get("reviewed_resource_adoptions", []):
        path = user / entry["relative"]
        if entry["relative"] in global_files and path.is_file() and digest(path.read_bytes()) == entry["sha256"]:
            global_reviewed_adopt.add(entry["relative"])
    # A Claude Code plugin ships these (/flow:<verb>, /sdlc:<command>). A flat copy in
    # ~/.claude would list each one twice there, so only other harnesses get it.
    shipped = plugin_assets(framework, projects_root, manifest)
    plugin_skills = {**shipped["skills"], **{"framework-" + name: plugin for name, plugin in shipped["commands"].items()}}
    plugin_files = {f".claude/{kind}/{name}.md": plugin for kind in ("commands", "agents") for name, plugin in shipped[kind].items()}
    for rel in list(global_files):
        if rel in plugin_files or rel.startswith(".claude/skills/") and rel.split("/")[2] in plugin_skills:
            del global_files[rel]
    # Global rules must not drag project scaffold assumptions, unresolved board
    # IDs or project-local links into every repository.
    for rel in list(global_files):
        if rel.startswith((".claude/rules/", ".cursor/rules/", ".gemini/config/rules/")):
            del global_files[rel]
    global_guidance = (framework / ".agent/setup/global-instructions.md").read_text(encoding="utf-8")
    for rel in [".claude/CLAUDE.md", ".codex/AGENTS.md", ".gemini/GEMINI.md"]:
        global_files[rel] = _instructions_merge(user / rel, global_guidance)
    global_files[".cursor/rules/framework-shared.mdc"] = ("---\ndescription: Shared coding workflow\nalwaysApply: true\n---\n\n" + global_guidance).encode()
    # Antigravity loads both ~/.gemini/GEMINI.md and ~/.gemini/config/rules/*.md and
    # deduplicates only by file path; keep ~/.gemini/GEMINI.md as the single global rule
    # and retire any ledger-owned duplicate .gemini/config/rules/framework-shared.md below.
    mcp, issues, global_adopt = mcp_files(user, global_scope=True)
    global_files.update(mcp)
    global_adopt |= global_reviewed_adopt
    global_adopt |= {".claude/CLAUDE.md", ".codex/AGENTS.md", ".gemini/GEMINI.md"}
    diagnostics.extend({"target": "global", **issue} for issue in issues)
    infos = [project_info(p) for p in sorted(projects_root.iterdir()) if p.is_dir() and not linked(p)]
    names = set(selected_projects or [])
    if names - {i["name"] for i in infos if i["eligible"]}:
        raise ValueError("selected project is absent or ineligible")
    local_equivalents = []
    global_bundles = {}
    for rel, content in global_files.items():
        if rel.startswith(".agents/skills/"):
            parts = Path(rel).parts
            global_bundles.setdefault(parts[2], {})["/".join(parts[3:])] = digest(content)
    if scope != "global":
        for info in infos:
            project = Path(info["root"])
            if not info["eligible"] or names and info["name"] not in names or project.resolve() == framework.resolve():
                continue
            owned = owned_files(state, project)
            print("plan: " + info["name"], file=sys.stderr, flush=True)
            sources = _project_sources(framework, project, manifest, owned)
            files = native_assets(framework, *sources)
            for rel in list(files):
                if (rel.startswith(".agent/") or rel.startswith(".agent-memory/")) and (project / rel).exists():
                    files[rel] = (project / rel).read_bytes()
                # Existing native variants and runtime implementations remain
                # authoritative. Skill-local runtime bundles make new library
                # helpers portable without replacing a project's shared code.
                if rel not in owned and rel.startswith((".cursor/commands/", ".cursor/agents/", ".cursor/rules/", "scripts/")) and (project / rel).is_file():
                    files[rel] = (project / rel).read_bytes()
            canonical = manifest.get("project_sync_contracts", {}).get(project.name, {}).get("canonical", ".claude")
            files.update(project_instructions(project, {**info, "commands": detect_project_commands(project)}, canonical))
            # Give Codex the always-on project rules through its native contract.
            always = [name for name, source in sources[3].items() if frontmatter(source.read_text(encoding="utf-8")).get("alwaysApply", "").lower() == "true"]
            if always:
                agents = files["AGENTS.md"].decode()
                marker = "<!-- FRAMEWORK RULE REFERENCES -->"
                section = marker + "\nRead the always-on project rules before working:\n" + "\n".join(f"- `.claude/rules/{name}.md`" for name in sorted(always)) + "\n<!-- END FRAMEWORK RULE REFERENCES -->"
                if marker in agents:
                    agents = re.sub(re.escape(marker) + r".*?<!-- END FRAMEWORK RULE REFERENCES -->", lambda _: section, agents, flags=re.S)
                else:
                    agents = agents.rstrip() + "\n\n" + section + "\n"
                files["AGENTS.md"] = agents.encode()
            ignore = (project / ".gitignore").read_bytes().decode("utf-8") if (project / ".gitignore").exists() else ""
            for pattern in ["/.agent/local/", "/.cursor/mcp.json", "/.claude/settings.local.json", "/.agents/mcp_config.json",
                            # Session exports and agent working files hold local paths and transcripts.
                            "/20??-??-??-*.txt", "/20??-??-??-*.md", "codex-session-*.md", "/logs/",
                            "/.agent/scratch/*", "/.agent/workspaces/", "/.agent-memory/raw-sessions/*",
                            "/.agent-memory/worklogs/", "/docs/_local/"]:
                if pattern not in ignore.splitlines():
                    ignore = ignore.rstrip() + "\n" + pattern + "\n"
            files[".gitignore"] = ignore.encode()
            mcp, issues, adopt = mcp_files(project, global_scope=False)
            files.update(mcp)
            adopt |= {"AGENTS.md", "CLAUDE.md", "GEMINI.md", ".gitignore"}
            for entry in manifest.get("reviewed_project_adoptions", []):
                path = project / entry["relative"]
                if entry["project"] == project.name and path.is_file() and digest(path.read_bytes()) == entry["sha256"]:
                    adopt.add(entry["relative"])
            # Packaging an existing skill's helper imports changes only how its
            # same code is located; preserve its actual workflow and resources.
            for rel in files:
                if rel.startswith(".claude/skills/"):
                    canonical = project / rel
                    if canonical.exists() and any(canonical.is_relative_to(src) for src in sources[0].values()):
                        original = canonical.read_bytes()
                        if b"from scripts.skill_harness" in original:
                            adopt.add(rel)
                if rel.startswith(".agents/skills/"):
                    parts = Path(rel).parts
                    source = sources[0].get(parts[2])
                    current = project / rel
                    origin = source.joinpath(*parts[3:]) if source else None
                    if current.is_file() and origin and origin.is_file():
                        if current.read_bytes().replace(b"\r\n", b"\n") == origin.read_bytes().replace(b"\r\n", b"\n"):
                            adopt.add(rel)
            deletions, exact = [], set()
            opted_in = set(library_sources(framework, manifest, project.name)[0])

            def retired(skill: Path) -> bool:
                if skill.name in library_ids:
                    return skill.name not in opted_in
                return generated_alias(skill) and f".claude/skills/{skill.name}/SKILL.md" not in files

            pruned, kept = prune_skills(project, PROJECT_SKILL_TREES, retired, owned, skill_references(project))
            for tree in PROJECT_SKILL_TREES:
                if (project / tree).is_dir():
                    for skill in (project / tree).iterdir():
                        if skill.is_dir() and skill.name in global_names and not retired(skill):
                            kept.setdefault(skill.name, "project skill shares a global name")
            unrendered: dict[str, str] = {}
            contract = manifest.get("project_sync_contracts", {}).get(project.name)
            if contract:
                generated_adopt, deletions, exact = project_sync_contract(project, files, contract, owned, state, {op["relative"] for op in pruned},
                                                                           {entry["id"] for entry in manifest["skills"] if entry["id"] in opted_in and shipping_plugin(entry)}, unrendered)
                adopt |= generated_adopt
            for rel, reason in unrendered.items():
                parts = rel.split("/")
                kept.setdefault(parts[2] if parts[1] == "skills" else rel, f"{reason}: {rel}")
            diagnostics.extend(tier_diagnostics(info["name"], kept, global_names))
            handled = {op["relative"] for op in deletions}
            deletions += [op for op in pruned if op["relative"] not in handled]
            target_ops = plan_files(project, files, owned, adopt)
            for op in target_ops:
                if op["relative"] in exact:
                    wanted = files[op["relative"]]
                    op.pop("library_content", None)
                    op["content"], op["after_sha256"] = base64.b64encode(wanted).decode(), digest(wanted)
                    op["action"] = "unchanged" if op["before_sha256"] == op["after_sha256"] else "update" if op["before_sha256"] else "create"
            target_ops += deletions
            operations += target_ops
            targets.append(str(project))
            conflicts = [op["relative"] for op in target_ops if op["action"] == "conflict"]
            coverage.append({"project": info["name"], "root": str(project), "skills": len(sources[0]),
                             "commands": len(sources[1]), "agents": len(sources[2]), "rules": len(sources[3]),
                             "conflicts": conflicts, "commands_detected": detect_project_commands(project)})
            diagnostics.extend({"target": info["name"], **issue} for issue in issues)
            bundles, conflicting = {}, set()
            for op in target_ops:
                if op["relative"].startswith(".agents/skills/"):
                    parts = Path(op["relative"]).parts
                    bundles.setdefault(parts[2], {})["/".join(parts[3:])] = op["after_sha256"]
                    if op["action"] == "conflict":
                        conflicting.add(parts[2])
            for name, bundle in bundles.items():
                if name not in conflicting and bundle == global_bundles.get(name):
                    local_equivalents.append(project / ".agents/skills" / name / "SKILL.md")
    # Codex explicitly exposes same-name copies. Disable only equivalent repo
    # copies in workstation state; repository files remain standalone elsewhere.
    codex_rel = ".codex/config.toml"
    codex_text = global_files.get(codex_rel, (user / codex_rel).read_bytes() if (user / codex_rel).exists() else b"").decode()
    codex_text = drop_stale_skill_disables(codex_text, projects_root)
    parsed = tomllib.loads(codex_text) if codex_text.strip() else {}
    configured = {entry.get("path") for entry in parsed.get("skills", {}).get("config", [])}
    for entry in reviewed:
        if entry["relative"].startswith(".codex/skills/"):
            local_equivalents.append(user / entry["relative"])
    for path in local_equivalents:
        absolute = str(path.absolute())
        if absolute not in configured:
            codex_text += '\n[[skills.config]]\npath = ' + json.dumps(absolute) + '\nenabled = false\n'
    global_files[codex_rel] = codex_text.encode()
    global_adopt.add(codex_rel)
    if scope != "projects":
        operations += plan_files(user, global_files, owned_files(state, user), global_adopt)
        claude_skills = user / ".claude/skills"

        def retired_globally(skill: Path) -> bool:
            if skill.name in library_ids - set(global_sources[0]):
                return True
            return skill.parent == claude_skills and skill.name in plugin_skills

        retired_global_files = (".gemini/config/rules/framework-shared.md",)
        pruned, kept = prune_skills(user, GLOBAL_SKILL_TREES, retired_globally, owned_files(state, user), {})
        pruned_files, kept_files = prune_files(user, sorted(set(plugin_files) | set(retired_global_files)), owned_files(state, user))
        for op in pruned + pruned_files:
            rel = op["relative"]
            replacement = plugin_files.get(rel) or (plugin_skills.get(rel.split("/")[2]) if rel.startswith(".claude/skills/") else None)
            if replacement:  # apply refuses the delete until Claude Code has it.
                op["requires_plugin"], op["requires_asset"] = replacement
        operations += pruned + pruned_files + stale_files(user, GLOBAL_SKILL_TREES, global_files, owned_files(state, user))
        diagnostics.extend(tier_diagnostics("global", kept, set()) + tier_diagnostics("global", kept_files, set()))
        wanted = {needed for name, needed in shipped["skills"].items() if name in global_sources[0]} | set(plugin_files.values())
        diagnostics.extend({"target": "global", "kind": "plugin-missing", "plugin": plugin,
                            "reason": reason} for plugin, reason in plugin_gaps(user, wanted).items())
        targets.append(str(user.absolute()))
    summary = {"targets": len(targets), "operations": len(operations),
               **{action: sum(op["action"] == action for op in operations) for action in ["create", "update", "delete", "unchanged", "conflict"]},
               "dependency_diagnostics": sum("kind" not in item for item in diagnostics),
               "tier_collisions": sum(item.get("kind") == "tier-collision" for item in diagnostics),
               "tier_reviews": sum(item.get("kind") == "tier-review" for item in diagnostics),
               "missing_plugins": sum(item.get("kind") == "plugin-missing" for item in diagnostics)}
    return {"schema_version": SCHEMA_VERSION, "allowed_roots": [str(p.resolve()) for p in [user, projects_root]],
            "targets": targets, "operations": operations, "coverage": coverage,
            "diagnostics": diagnostics, "summary": summary,
            "library_sha256": digest((framework / ".agent/setup/library.json").read_bytes()),
            "generator_sha256": digest(Path(__file__).read_bytes())}


class MissingPlugins(ValueError):
    """The plan deletes copies whose replacement plugin isn't available yet."""


def validate_plan(plan: dict, projects_root: Path, user: Path, framework: Path) -> list[Path]:
    if plan.get("schema_version") != SCHEMA_VERSION:
        raise ValueError("unsupported plan schema")
    if plan.get("library_sha256") != digest((framework / ".agent/setup/library.json").read_bytes()):
        raise ValueError("library changed after planning")
    if plan.get("generator_sha256") != digest(Path(__file__).read_bytes()):
        raise ValueError("installer changed after planning")
    targets = []
    for value in plan["targets"]:
        target = Path(value).resolve()
        if linked(Path(value)):
            raise ValueError("linked target")
        if target != user.resolve():
            if target.parent != projects_root.resolve() or not project_info(target)["eligible"]:
                raise ValueError("target no longer eligible")
        targets.append(target)
    for op in plan["operations"]:
        path = Path(op["path"])
        matches = [t for t in targets if path.is_relative_to(t)]
        if len(matches) != 1 or path.relative_to(matches[0]).as_posix() != op["relative"]:
            raise ValueError("operation differs from reviewed target")
        rel = Path(op["relative"])
        if rel.parts[0] not in {".claude", ".cursor", ".agents", ".codex", ".gemini", ".agent", ".agent-memory", "scripts", "AGENTS.md", "CLAUDE.md", "GEMINI.md", ".gitignore", ".mcp.json", ".claude.json"}:
            raise ValueError("not an agent setup destination")
        if rel.parts[0] == "scripts" and op["relative"] != "scripts/sync_assistant_trees.py" and (len(rel.parts) < 3 or rel.parts[1] not in {"agent-memory", "agent_memory", "skill_harness"}):
            raise ValueError("not a bundled runtime destination")
        if path.name in PROTECTED_NAMES:
            raise ValueError("installer may not replace permissions or hook settings")
        _contain(path, targets)
    gaps = plugin_gaps(user, {(op["requires_plugin"], op.get("requires_asset", "")) for op in plan["operations"] if op.get("requires_plugin")})
    if gaps:
        raise MissingPlugins("install, enable or update these Claude Code plugins first, or their skills disappear: "
                             + "; ".join(f"{plugin} ({reason})" for plugin, reason in gaps.items()))
    return targets


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["inventory", "plan", "apply", "check", "rollback", "tracked-retire"])
    parser.add_argument("--projects-root", type=Path, default=ROOT.parent)
    parser.add_argument("--user-root", type=Path, default=Path.home())
    parser.add_argument("--framework", type=Path, default=ROOT)
    parser.add_argument("--state", type=Path, default=ROOT / ".agent/local/setup")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--input", type=Path)
    parser.add_argument("--project", action="append", default=[])
    parser.add_argument("--scope", choices=["all", "global", "projects"], default="all")
    parser.add_argument("--overlay", type=Path, help="local JSON manifest of extra user-level skills kept outside the library")
    args = parser.parse_args(argv)
    if args.action in {"apply", "check", "rollback"}:
        if args.out:
            parser.error(f"--out is not used by {args.action}; apply writes its receipt under {args.state / 'runs'} and prints the path")
        if args.input and not args.input.is_file():
            parser.error(f"--input file not found: {args.input}")
    if args.action == "inventory":
        report = inventory(args.projects_root, args.user_root)
        output = args.out or args.state / "inventory.json"
        write_json(output, report)
        atomic_write(output.with_suffix(".md"), report_markdown(report).encode())
        print(json.dumps({"report": str(output), **report["summary"], "errors": len(report["errors"])}))
        return 0 if not report["errors"] else 1
    if args.action in {"check", "rollback"}:
        if not args.input:
            parser.error("--input receipt.json is required")
        result = check_run(args.input) if args.action == "check" else rollback(args.input, [args.user_root, args.projects_root])
        if args.action == "rollback":
            result["ledger_restored"] = restore_ownership(args.state, args.input, result["restored"])
        print(json.dumps(result, indent=2))
        return 0 if result["ok"] else 1
    if args.action == "plan":
        plan = build_plan(args.framework, args.projects_root, args.user_root, args.state, args.project, args.scope, args.overlay)
        output = args.out or args.state / "plan.json"
        write_json(output, plan)
        print(json.dumps({"plan": str(output), **plan["summary"]}))
        return 0
    if args.action == "tracked-retire":
        if len(args.project) != 1:
            parser.error("tracked-retire needs exactly one --project")
        manifest = json.loads((args.framework / ".agent/setup/library.json").read_text(encoding="utf-8"))
        report = tracked_retirement(args.framework, args.projects_root / args.project[0], manifest)
        output = args.out or args.state / f"tracked-retire-{args.project[0]}.json"
        write_json(output, report)
        print(json.dumps({"report": str(output), "retire": len(report["retire"]), "files": sum(map(len, report["retire"].values())), "kept": len(report["kept"])}))
        return 0
    if not args.input:
        parser.error("--input plan.json is required; apply never regenerates a plan")
    plan = json.loads(args.input.read_text(encoding="utf-8"))
    allowed = [args.user_root, args.projects_root]
    # Explicit CLI roots must match those reviewed in the plan.
    if {str(p.resolve()) for p in allowed} != set(plan["allowed_roots"]):
        parser.error("plan roots differ from the supplied target roots")
    try:
        targets = validate_plan(plan, args.projects_root, args.user_root, args.framework)
    except MissingPlugins as error:
        parser.error(str(error))
    receipt = apply_operations(plan["operations"], args.state, targets)
    for target in plan["targets"]:
        save_ownership(args.state, receipt, Path(target))
    print(json.dumps({"receipt": str(receipt), **check_run(receipt)}))
    return 0 if check_run(receipt)["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
