#!/usr/bin/env python3
"""Deterministic helpers for the decide skill family. Python 3 stdlib only.

  check-schema SCHEMA            Is SCHEMA inside the portable strict subset that
                                 swarm_structured and native structured outputs accept?
  validate SCHEMA INPUT          Validate a JSON reply (file or -) against SCHEMA.
                                 Accepts a bare object or the last fenced json block of a
                                 Markdown reply. --field/--options checks option membership.
  tally INPUT                    Count votes; strict majority wins, anything else escalates.
  receipt INPUT --out PATH       Validate a decision receipt, stamp recorded_at, write it.

Every command prints one JSON object and exits 0 when ok, 1 when not, 2 on bad usage.
"""

from __future__ import annotations

import argparse
import datetime as _dt
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
RECEIPT_SCHEMA = HERE.parent / "assets" / "receipt.schema.json"
TYPES = {"object", "array", "string", "number", "integer", "boolean", "null"}
KEYWORDS = {"type", "properties", "required", "additionalProperties", "items", "enum", "const",
            "minimum", "maximum", "minItems", "maxItems", "minLength", "maxLength"}
FENCE = re.compile(r"```(?:json)?\s*\n(.*?)\n```", re.S)


def strict_problems(schema, path="$"):
    """List reasons SCHEMA is outside the portable strict subset."""
    out = []
    if not isinstance(schema, dict):
        return [f"{path}: schema node must be an object"]
    for key in schema:
        if key not in KEYWORDS:
            out.append(f"{path}: keyword {key!r} is not in the portable subset")
    kind = schema.get("type")
    if kind not in TYPES:
        out.append(f"{path}: needs exactly one type (got {kind!r})")
    if kind == "object":
        props = schema.get("properties", {})
        if schema.get("additionalProperties") is not False:
            out.append(f"{path}: additionalProperties must be false")
        if sorted(schema.get("required", [])) != sorted(props):
            out.append(f"{path}: every property must be required")
        for name, sub in props.items():
            out += strict_problems(sub, f"{path}.{name}")
    if kind == "array":
        if "items" not in schema:
            out.append(f"{path}: array needs items")
        else:
            out += strict_problems(schema["items"], f"{path}[]")
    return out


def _type_ok(value, kind):
    if kind == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if kind == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    return isinstance(value, {"object": dict, "array": list, "string": str, "boolean": bool, "null": type(None)}[kind])


def validate(value, schema, path="$"):
    """Return a list of errors for VALUE against a portable-subset SCHEMA."""
    errors = []
    kind = schema.get("type")
    if kind and not _type_ok(value, kind):
        return [f"{path}: expected {kind}, got {type(value).__name__}"]
    if "enum" in schema and value not in schema["enum"]:
        errors.append(f"{path}: {value!r} not in {schema['enum']}")
    if "const" in schema and value != schema["const"]:
        errors.append(f"{path}: expected {schema['const']!r}")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if "minimum" in schema and value < schema["minimum"]:
            errors.append(f"{path}: below minimum {schema['minimum']}")
        if "maximum" in schema and value > schema["maximum"]:
            errors.append(f"{path}: above maximum {schema['maximum']}")
    if isinstance(value, str):
        if len(value) < schema.get("minLength", 0):
            errors.append(f"{path}: shorter than {schema['minLength']}")
        if "maxLength" in schema and len(value) > schema["maxLength"]:
            errors.append(f"{path}: longer than {schema['maxLength']}")
    if isinstance(value, dict):
        props = schema.get("properties", {})
        for name in schema.get("required", []):
            if name not in value:
                errors.append(f"{path}: missing {name!r}")
        for name, sub in value.items():
            if name in props:
                errors += validate(sub, props[name], f"{path}.{name}")
            elif schema.get("additionalProperties") is False:
                errors.append(f"{path}: unexpected {name!r}")
    if isinstance(value, list):
        if len(value) < schema.get("minItems", 0):
            errors.append(f"{path}: fewer than {schema['minItems']} items")
        if "maxItems" in schema and len(value) > schema["maxItems"]:
            errors.append(f"{path}: more than {schema['maxItems']} items")
        if "items" in schema:
            for i, item in enumerate(value):
                errors += validate(item, schema["items"], f"{path}[{i}]")
    return errors


def load_reply(text):
    """Parse a bare JSON reply, or the last fenced json block of a Markdown reply."""
    text = text.strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        blocks = FENCE.findall(text)
        if not blocks:
            raise ValueError("no JSON object and no fenced json block in the reply")
        return json.loads(blocks[-1])


def tally(votes):
    """Strict majority of valid votes wins; a tie, a split or no valid vote escalates."""
    counts, failed = {}, []
    for vote in votes:
        choice = vote.get("decision") if isinstance(vote, dict) else None
        if not isinstance(choice, str) or not choice:
            failed.append(vote.get("voter", "?") if isinstance(vote, dict) else "?")
            continue
        counts[choice] = counts.get(choice, 0) + 1
    valid = sum(counts.values())
    top = max(counts.items(), key=lambda kv: kv[1]) if counts else (None, 0)
    majority = top[0] if valid and top[1] * 2 > valid else None
    return {"counts": counts, "valid": valid, "failed": failed, "majority": majority,
            "unanimous": len(counts) == 1 and not failed, "outcome": majority or "escalate"}


def _read(path):
    return sys.stdin.read() if path == "-" else Path(path).read_text(encoding="utf-8")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("check-schema"); p.add_argument("schema")
    p = sub.add_parser("validate"); p.add_argument("schema"); p.add_argument("input")
    p.add_argument("--field", help="dotted field whose value must be one of --options")
    p.add_argument("--options", help="comma-separated allowed values for --field")
    p = sub.add_parser("tally"); p.add_argument("input")
    p = sub.add_parser("receipt"); p.add_argument("input"); p.add_argument("--out", required=True)
    args = parser.parse_args(argv)

    if args.cmd == "check-schema":
        problems = strict_problems(json.loads(_read(args.schema)))
        result = {"ok": not problems, "problems": problems}
    elif args.cmd == "validate":
        schema = json.loads(_read(args.schema))
        try:
            value = load_reply(_read(args.input))
        except (ValueError, json.JSONDecodeError) as exc:
            result = {"ok": False, "errors": [f"unparseable reply: {exc}"]}
        else:
            errors = validate(value, schema)
            if args.field and args.options is not None:
                node = value
                for part in args.field.split("."):
                    node = node.get(part) if isinstance(node, dict) else None
                allowed = [o.strip() for o in args.options.split(",") if o.strip()]
                if node not in allowed:
                    errors.append(f"$.{args.field}: {node!r} is not one of the offered options {allowed}")
            result = {"ok": not errors, "errors": errors, "value": value if not errors else None}
    elif args.cmd == "tally":
        votes = load_reply(_read(args.input))
        if not isinstance(votes, list):
            result = {"ok": False, "errors": ["tally input must be a JSON array of votes"]}
        else:
            result = {"ok": True, **tally(votes)}
    else:
        receipt = load_reply(_read(args.input))
        if not isinstance(receipt, dict):
            print(json.dumps({"ok": False, "errors": ["receipt input must be a JSON object"], "path": None}))
            return 1
        receipt.setdefault("recorded_at", _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds"))
        errors = validate(receipt, json.loads(RECEIPT_SCHEMA.read_text(encoding="utf-8")))
        options = receipt.get("options", [])
        if receipt.get("answer") not in options + ["defer"]:
            errors.append(f"$.answer: {receipt.get('answer')!r} is not one of the options")
        for row in receipt.get("probabilities", []):
            if isinstance(row, dict) and row.get("option") not in options + ["defer"]:
                errors.append(f"$.probabilities: unknown option {row.get('option')!r}")
        if not errors:
            out = Path(args.out)
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(json.dumps(receipt, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        result = {"ok": not errors, "errors": errors, "path": args.out if not errors else None}
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
