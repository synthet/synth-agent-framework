"""Add the hooks to Claude Code's settings, or manage the permission gate. Never prints file bodies or credentials."""

from __future__ import annotations

import hashlib
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(os.environ.get("JEV_ENGINEERING_ROOT", r"D:\Projects\_agent-infra\jev"))
HOOK_PRE = "hook-pre-tool.ps1"
HOOK_PROMPT = "hook-prompt.ps1"


def apply(home: Path | None = None, root: Path = ROOT) -> dict[str, Any]:
    """Add the prompt and pre-tool hooks. It registers no MCP server and writes no instructions."""
    home = home or Path.home()
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    backup_dir = root / "backups" / stamp
    backup_dir.mkdir(parents=True, exist_ok=True)
    files = [_merge_claude_hooks(home / ".claude" / "settings.json", root, backup_dir)]

    receipt = {
        "stamp": stamp,
        "backup_dir": str(backup_dir),
        "files": [item for item in files if item["status"] == "written"],
        "unchanged": [item["path"] for item in files if item["status"] != "written"],
    }
    receipt_path = backup_dir / "receipt.json"
    receipt_path.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    latest = root / "backups" / "latest.json"
    latest.write_text(json.dumps({"receipt": str(receipt_path)}, indent=2) + "\n", encoding="utf-8")
    print(f"OK receipt {receipt_path}")
    for item in files:
        print(f"{item['status'].upper()} {item['path']}")
    return receipt


def rollback(receipt_path: Path) -> int:
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    restored = 0
    for item in receipt["files"]:
        path = Path(item["path"])
        if not path.exists():
            print(f"SKIP missing {path}")
            continue
        if _sha(path) != item["after_sha"]:
            print(f"SKIP changed since install {path}")
            continue
        if item.get("created") == "true":  # only in receipts from before 2026-12-25
            path.unlink()
            restored += 1
            print(f"REMOVED {path}")
            continue
        backup = Path(item["backup"])
        if _sha(backup) != item["before_sha"]:
            print(f"SKIP backup mismatch {backup}")
            continue
        path.write_bytes(backup.read_bytes())
        restored += 1
        print(f"RESTORED {path}")
    print(f"OK restored {restored}")
    return 0


def _top_level_key(text: str, key: str) -> int:
    needle = f'"{key}"'
    depth = 0
    in_str = False
    esc = False
    i = 0
    while i < len(text):
        ch = text[i]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            i += 1
            continue
        if ch == '"':
            if depth == 1 and text.startswith(needle, i):
                return i
            in_str = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
        i += 1
    raise ValueError(f"top-level {key} not found")


def _matching_brace(text: str, open_index: int) -> int:
    depth = 0
    in_str = False
    esc = False
    for i in range(open_index, len(text)):
        ch = text[i]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return i
    raise ValueError("unbalanced json")


def _merge_claude_hooks(path: Path, root: Path, backup_dir: Path) -> dict[str, str]:
    if not path.exists():
        print(f"SKIP missing {path}", file=sys.stderr)
        return {"status": "missing", "path": str(path)}
    raw = path.read_bytes()
    original_text = raw.decode("utf-8-sig")
    original_data = json.loads(original_text)
    if not isinstance(original_data.get("hooks"), dict):
        print(f"SKIP no hooks object {path}", file=sys.stderr)
        return {"status": "skipped", "path": str(path)}
    pre = f'pwsh -NoProfile -File "{(root / "scripts" / HOOK_PRE).as_posix()}"'
    prompt = f'pwsh -NoProfile -File "{(root / "scripts" / HOOK_PROMPT).as_posix()}"'
    updated = original_text
    changed = False
    if not _hook_marker(original_data, "PreToolUse", HOOK_PRE):
        updated = _insert_hooks_property(updated, "PreToolUse", pre, timeout=15)
        changed = True
    if not _hook_marker(original_data, "UserPromptSubmit", HOOK_PROMPT):
        updated = _append_hook_group(updated, "UserPromptSubmit", prompt, timeout=15)
        changed = True
    if not changed:
        return {"status": "unchanged", "path": str(path)}
    parsed = json.loads(updated)
    if (parsed.get("permissions") or {}).get("defaultMode") != (
        original_data.get("permissions") or {}
    ).get("defaultMode"):
        raise SystemExit("Refusing Claude settings edit: defaultMode changed")
    if parsed.get("model") != original_data.get("model"):
        raise SystemExit("Refusing Claude settings edit: model changed")
    for key, value in original_data.items():
        if key != "hooks" and parsed.get(key) != value:
            raise SystemExit(f"Refusing Claude settings edit: {key} changed")
    return _commit(path, raw, updated.encode("utf-8"), backup_dir)


def _hook_marker(data: dict[str, Any], event: str, marker: str) -> bool:
    for group in (data.get("hooks") or {}).get(event) or []:
        for hook in group.get("hooks") or []:
            if marker in str(hook.get("command")):
                return True
    return False


def _insert_hooks_property(text: str, event: str, command: str, *, timeout: int) -> str:
    key_at = _top_level_key(text, "hooks")
    brace = text.find("{", key_at)
    end = _matching_brace(text, brace)
    group = json.dumps({"hooks": [{"type": "command", "command": command, "timeout": timeout}]})
    insertion = f'\n    "{event}": [{group}]'
    return text[:end] + "," + insertion + text[end:]


def _append_hook_group(text: str, event: str, command: str, *, timeout: int) -> str:
    hooks_at = _top_level_key(text, "hooks")
    hooks_end = _matching_brace(text, text.find("{", hooks_at))
    region = text[hooks_at:hooks_end]
    relative = region.find(f'"{event}"')
    if relative < 0:
        return _insert_hooks_property(text, event, command, timeout=timeout)
    bracket = text.find("[", hooks_at + relative)
    end = _matching_bracket(text, bracket)
    group = json.dumps(
        {"hooks": [{"type": "command", "command": command, "timeout": timeout}]}
    )
    return text[:end] + ", " + group + text[end:]


def _matching_bracket(text: str, open_index: int) -> int:
    depth_brace = 0
    depth_bracket = 0
    in_str = False
    esc = False
    for i in range(open_index, len(text)):
        ch = text[i]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            depth_brace += 1
        elif ch == "}":
            depth_brace -= 1
        elif ch == "[":
            depth_bracket += 1
        elif ch == "]":
            depth_bracket -= 1
            if depth_bracket == 0 and depth_brace == 0:
                return i
    raise ValueError("unbalanced json array")


def _commit(path: Path, before: bytes, after: bytes, backup_dir: Path) -> dict[str, str]:
    backup = backup_dir / (path.name + ".bak")
    # Disambiguate identical filenames from different directories.
    if backup.exists():
        backup = backup_dir / f"{path.parent.name}-{path.name}.bak"
    backup.write_bytes(before)
    path.write_bytes(after)
    return {
        "status": "written",
        "path": str(path),
        "backup": str(backup),
        "before_sha": hashlib.sha256(before).hexdigest(),
        "after_sha": hashlib.sha256(after).hexdigest(),
    }


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    args = list(sys.argv[1:] if argv is None else argv)
    command = args[0] if args else "apply"
    if command == "permissions":
        subcmd = args[1] if len(args) > 1 else "plan"
        from .permission.installer import apply_all, plan_all, rollback_permissions
        if subcmd == "plan":
            print(plan_all().summary())
            return 0
        if subcmd == "apply":
            receipt = apply_all()
            print(f"OK receipt {receipt['backup_dir']}/receipt.json")
            return 0
        if subcmd == "rollback":
            receipt_path = Path(args[2]) if len(args) > 2 else json.loads(
                (ROOT / "backups" / "latest_permissions.json").read_text(encoding="utf-8")
            )["receipt"]
            restored = rollback_permissions(Path(receipt_path))
            print(f"OK restored {restored}")
            return 0
        print("usage: python -m jev_engineering.install_config permissions plan|apply|rollback [receipt]", file=sys.stderr)
        return 2
    if command == "apply":
        apply()
        return 0
    if command == "rollback":
        receipt = Path(args[1]) if len(args) > 1 else json.loads(
            (ROOT / "backups" / "latest.json").read_text(encoding="utf-8")
        )["receipt"]
        return rollback(Path(receipt))
    print("usage: python -m jev_engineering.install_config apply|rollback|permissions [receipt]", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
