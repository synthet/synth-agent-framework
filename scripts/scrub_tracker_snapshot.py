#!/usr/bin/env python3
"""Keep private names out of a public agent-flow snapshot (stdlib only).

agent-flow can't edit notes, evidence, actor ids or branch names, so private names are removed from the
exported ``tickets.jsonl``, not from the tracker database.

The names stay outside the repository, in a JSON object that maps each name to neutral wording::

    {"my-laptop": "the main PC", "my-server": "peer A", "C:/work/": "<local>/"}

A slash in a name matches both path separators. Give a path a label too: agent-flow drops a ticket whose
``external_key`` equals another one's, so two keys must never become the same.

The list is read from ``--names``, else ``$TRACKER_PRIVATE_NAMES``, else ``~/.config/private-names.json``.

Exit codes: 0 clean or scrubbed, 1 ``--check`` found a name or a shared external_key, 2 the list or the snapshot can't be used.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections import Counter
from collections.abc import Iterator
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_NAMES = Path.home() / ".config" / "private-names.json"
FROZEN = ("id", "deps", "status", "version", "updated_at")
JOINERS = "-_/\\@"


class SnapshotError(ValueError):
    """The name list or the snapshot can't be used safely."""


def canonical(name: str) -> str:
    return re.sub(r"[\\/]+", "/", name.lower())


def load_names(path: Path) -> dict[str, str]:
    try:
        names = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise SnapshotError(f"can't read the private-name list {path}: {exc}") from exc
    if not isinstance(names, dict) or not names or not all(k and isinstance(v, str) for k, v in names.items()):
        raise SnapshotError(f"{path} must map each private name to its neutral wording")
    return {canonical(name): label for name, label in names.items()}


def name_pattern(names: dict[str, str]) -> re.Pattern[str]:
    parts = (re.escape(n).replace("/", r"[\\/]+") for n in sorted(names, key=len, reverse=True))
    return re.compile("|".join(parts), re.IGNORECASE)


def scrub_text(text: str, names: dict[str, str], pattern: re.Pattern[str]) -> str:
    """Replace each name; inside a path, id or slug use the hyphenated form ("the main PC" -> "main-pc")."""

    def neutral(match: re.Match[str]) -> str:
        label = names[canonical(match.group(0))]
        before, after = text[: match.start()][-1:], text[match.end() :][:1]
        if (before and before in JOINERS + ":") or (after and after in JOINERS):
            return label.removeprefix("the ").lower().replace(" ", "-")
        return label

    return pattern.sub(neutral, text)


def strings(value: Any, field: str = "") -> Iterator[tuple[str, str]]:
    if isinstance(value, dict):
        for key, item in value.items():
            yield field, key
            yield from strings(item, f"{field}.{key}" if field else key)
    elif isinstance(value, list):
        for item in value:
            yield from strings(item, field)
    elif isinstance(value, str):
        yield field, value


def scrub_value(value: Any, names: dict[str, str], pattern: re.Pattern[str]) -> Any:
    if isinstance(value, dict):
        return {key: scrub_value(item, names, pattern) for key, item in value.items()}
    if isinstance(value, list):
        return [scrub_value(item, names, pattern) for item in value]
    return scrub_text(value, names, pattern) if isinstance(value, str) else value


def dump(ticket: dict[str, Any]) -> str:
    return json.dumps(ticket, ensure_ascii=False, separators=(",", ":"))


def read_tickets(path: Path) -> list[dict[str, Any]]:
    try:
        lines = path.read_text(encoding="utf-8").split("\n")
        return [json.loads(line) for line in lines if line.strip()]
    except (OSError, ValueError) as exc:
        raise SnapshotError(f"can't read the snapshot {path}: {exc}") from exc


def find_names(tickets: list[dict[str, Any]], pattern: re.Pattern[str]) -> list[str]:
    return sorted({f"{t['id']} {field}" for t in tickets for field, text in strings(t) if pattern.search(text)})


def duplicate_keys(tickets: list[dict[str, Any]]) -> list[str]:
    """Tickets that share an external_key; an import keeps only one of them."""
    count = Counter(t.get("external_key") for t in tickets)
    return sorted(t["id"] for t in tickets if t.get("external_key") and count[t["external_key"]] > 1)


def scrub_tickets(
    tickets: list[dict[str, Any]], names: dict[str, str], pattern: re.Pattern[str]
) -> list[dict[str, Any]]:
    result = []
    for ticket in tickets:
        clean = scrub_value(ticket, names, pattern)
        changed = [key for key in FROZEN if clean.get(key) != ticket.get(key)]
        if changed:
            raise SnapshotError(f"{ticket['id']}: a private name is part of {', '.join(changed)}; nothing written")
        result.append(clean)
    if shared := duplicate_keys(result):
        raise SnapshotError(
            f"an import would drop tickets that share an external_key: {', '.join(shared)}; nothing written. "
            "Give each private path its own non-empty label."
        )
    if find_names(result, pattern):
        raise SnapshotError("the neutral wording itself contains a private name; nothing written")
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Replace or find private names in an agent-flow snapshot")
    parser.add_argument("snapshot", type=Path, nargs="?", default=REPO_ROOT / ".agent-flow" / "tickets.jsonl")
    parser.add_argument("--check", action="store_true", help="only report; exit 1 when a private name is found")
    parser.add_argument("--names", type=Path, help="private-name list (JSON object, kept outside the repository)")
    args = parser.parse_args(argv)
    try:
        names = load_names(args.names or Path(os.environ.get("TRACKER_PRIVATE_NAMES") or DEFAULT_NAMES))
        pattern = name_pattern(names)
        tickets = read_tickets(args.snapshot)
        found = find_names(tickets, pattern)
        if args.check:
            if shared := duplicate_keys(tickets):
                print(
                    f"An import would drop tickets that share an external_key: {', '.join(shared)}", file=sys.stderr
                )
                return 1
            if not found:
                print(f"No private names in {len(tickets)} ticket(s)")
                return 0
            print("\n".join(found))
            print(
                f"{len(found)} field(s) hold private names. Use neutral wording in tickets (such as 'peer A'), "
                "and run this script without --check on the copy you commit.",
                file=sys.stderr,
            )
            return 1
        text = "".join(dump(t) + "\n" for t in scrub_tickets(tickets, names, pattern))
        args.snapshot.write_text(text, encoding="utf-8", newline="\n")
        print(f"Scrubbed {len(found)} field(s) in {len(tickets)} ticket(s)")
        return 0
    except SnapshotError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
