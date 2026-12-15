#!/usr/bin/env python3
"""Find a live Claude Code session on a paired Windows PC. Read-only.

    python find_peer_session.py --peer <ssh-alias> [--peer <alias> ...] [--match <id|prefix|name|project>] [--json]

Claude Code keeps one record per running session in ~/.claude/sessions/<pid>.json (sessionId, cwd, status, name,
kind, version). This script reads those records on each peer over SSH, keeps the ones whose process is still
running, and prints the ones that match. It writes nothing on either PC. Windows peers with Windows PowerShell only.

The remote script travels base64-encoded on stdin behind a fixed -EncodedCommand bootstrap, as in cross-pc-ssh, so
no quoting or command-line limit applies. Stdlib only; no network access except the ssh client.
"""
from __future__ import annotations

import argparse
import base64
import json
import re
import subprocess
import sys
from datetime import UTC, datetime

SSH_OPTS = ["-o", "BatchMode=yes", "-o", "ConnectTimeout=10"]
BOOT = ("$s=[Console]::In.ReadToEnd();"
        "& ([scriptblock]::Create([Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($s.Trim()))))")
# Reads each session record and adds whether its process still runs. Prints one JSON array, nothing else.
REMOTE = r"""
$ErrorActionPreference = 'SilentlyContinue'
$out = @()
foreach ($f in Get-ChildItem (Join-Path $env:USERPROFILE '.claude\sessions') -Filter '*.json') {
  try { $r = Get-Content $f.FullName -Raw | ConvertFrom-Json } catch { continue }
  $p = Get-Process -Id $r.pid
  $out += [ordered]@{ host = $env:COMPUTERNAME; pid = $r.pid; sessionId = $r.sessionId; cwd = $r.cwd;
    status = $r.status; name = $r.name; kind = $r.kind; entrypoint = $r.entrypoint; version = $r.version;
    startedAt = $r.startedAt; alive = [bool]$p }
}
ConvertTo-Json -InputObject @($out) -Depth 3 -Compress
"""


def parse_records(text: str) -> list[dict]:
    """The remote JSON array; tolerates a BOM, noise lines before it and a single object instead of an array."""
    text = text.lstrip("﻿")
    start = min((i for i in (text.find("["), text.find("{")) if i >= 0), default=-1)
    if start < 0:
        return []
    data = json.loads(text[start:])
    return [data] if isinstance(data, dict) else list(data)


def matches(record: dict, query: str | None) -> bool:
    """Match on a session id or id prefix (6+ characters), the session name, or the project folder name."""
    if not query:
        return True
    q = query.strip().lower()
    sid = str(record.get("sessionId") or "").lower()
    name = str(record.get("name") or "").lower()
    project = re.split(r"[\\/]", str(record.get("cwd") or "").rstrip("\\/"))[-1].lower()
    if re.fullmatch(r"[0-9a-f-]{6,}", q) and sid.startswith(q):
        return True
    return q in (name, project) or (len(q) >= 3 and q in name)


def started(record: dict) -> str:
    ms = record.get("startedAt")
    if not isinstance(ms, (int, float)):
        return "?"
    return datetime.fromtimestamp(ms / 1000, UTC).strftime("%Y-%m-%d %H:%M UTC")


def render(records: list[dict]) -> str:
    if not records:
        return "no matching live session"
    lines = []
    for r in records:
        lines.append(f"{r.get('host')}  {r.get('sessionId')}  {r.get('status')}  {r.get('kind')}  "
                     f"name={r.get('name')}  cwd={r.get('cwd')}  pid={r.get('pid')}  started={started(r)}")
    return "\n".join(lines)


def query_peer(peer: str, timeout: int = 60) -> tuple[list[dict], str | None]:
    if not re.fullmatch(r"[A-Za-z0-9][\w.@-]*", peer):
        return [], f"{peer}: not an ssh alias"
    boot = base64.b64encode(BOOT.encode("utf-16-le")).decode("ascii")
    argv = ["ssh", *SSH_OPTS, peer, "powershell -NoProfile -NonInteractive -EncodedCommand " + boot]
    try:
        r = subprocess.run(argv, input=base64.b64encode(REMOTE.encode("utf-8")), capture_output=True, timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return [], f"{peer}: {exc}"
    if r.returncode != 0:
        err = r.stderr.decode("utf-8", "replace").strip().splitlines()
        return [], f"{peer}: ssh exited {r.returncode}: {err[-1] if err else ''}"
    try:
        return parse_records(r.stdout.decode("utf-8", "replace")), None
    except ValueError as exc:
        return [], f"{peer}: unreadable session list ({exc})"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Find a live Claude Code session on a paired PC (read-only).")
    ap.add_argument("--peer", action="append", required=True, help="ssh alias; repeat for several peers")
    ap.add_argument("--match", help="session id or prefix (6+ chars), session name, or project folder name")
    ap.add_argument("--all", action="store_true", help="include records whose process is no longer running")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    found, errors = [], []
    for peer in args.peer:
        records, err = query_peer(peer)
        if err:
            errors.append(err)
        found += [r for r in records if (args.all or r.get("alive")) and matches(r, args.match)]
    print(json.dumps(found, indent=1) if args.json else render(found))
    for err in errors:
        print(err, file=sys.stderr)
    return 0 if found else (2 if errors else 1)


if __name__ == "__main__":
    raise SystemExit(main())
