#!/usr/bin/env python3
"""Deterministic helpers for the decide skill family. Python 3 stdlib only.

  check-schema SCHEMA            Is SCHEMA inside the portable strict subset that
                                 swarm_structured and native structured outputs accept?
  validate SCHEMA INPUT          Validate a JSON reply (file or -) against SCHEMA.
                                 Accepts a bare object or the last fenced json block of a
                                 Markdown reply. --field/--options checks option membership.
  tally INPUT                    Count votes; strict majority wins, anything else escalates.
  pick INPUT --out PATH          Before the Jev call: store the agent's own choice for one question
                                 or a list of them. Never overwrites a file.
  receipt INPUT --out PATH       Validate a decision receipt, stamp recorded_at, write it.
                                 --pick FILE copies the stored own choice into it.
  effect PATH...                 Over receipts (files or folders): how often Jev disagreed with the
                                 agent's own choice, and how often the agent then followed Jev.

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
PICK_FIELDS = {"topic", "question", "options", "own_pick"}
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


def read_input(path):
    """Read a JSON input. Return (value, errors), so that bad input is a result and not a traceback."""
    try:
        return load_reply(_read(path)), []
    except (OSError, ValueError) as exc:
        return None, [f"unreadable input: {exc}"]


def _now():
    return _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")


def pick_problems(picks):
    """List what is wrong with the own choices of a `pick` input."""
    if not picks:
        return ["no picks"]
    errors, topics = [], set()
    for i, pick in enumerate(picks):
        if not isinstance(pick, dict) or set(pick) != PICK_FIELDS:
            errors.append(f"$[{i}]: needs exactly {sorted(PICK_FIELDS)}")
            continue
        options = pick["options"]
        if not all(isinstance(pick[k], str) and pick[k] for k in ("topic", "question", "own_pick")):
            errors.append(f"$[{i}]: topic, question and own_pick must be non-empty text")
        elif not isinstance(options, list) or not options or not all(isinstance(o, str) and o for o in options):
            errors.append(f"$[{i}].options: must be a list of non-empty text")
        elif pick["own_pick"] not in options + ["defer"]:
            errors.append(f"$[{i}].own_pick: {pick['own_pick']!r} is not one of the options")
        elif pick["topic"] in topics:
            errors.append(f"$[{i}].topic: {pick['topic']!r} is there twice")
        else:
            topics.add(pick["topic"])
    return errors


def add_own_pick(receipt, path):
    """Copy the choice stored by `pick` into RECEIPT. Return a list of errors."""
    typed = [k for k in ("own_pick", "own_pick_at") if k in receipt]
    if typed:
        return [f"$.{k}: comes from --pick, never from the draft" for k in typed]
    receipt["own_pick"] = receipt["own_pick_at"] = ""
    if not path:
        return []
    try:
        picks = json.loads(_read(path))["picks"]
        found = [p for p in picks if p["topic"] == receipt.get("topic")]
        if len(found) != 1:
            return [f"--pick: no single choice for topic {receipt.get('topic')!r}"]
        errors = [f"--pick: {k} differs from the receipt" for k in ("question", "options") if found[0][k] != receipt.get(k)]
        errors += [f"--pick: {e}" for e in pick_problems([{k: found[0][k] for k in PICK_FIELDS}])]
        receipt["own_pick"], receipt["own_pick_at"] = found[0]["own_pick"], found[0]["picked_at"]
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return [f"--pick: not a file written by pick ({type(exc).__name__})"]
    return errors


def effect(paths):
    """Compare Jev's answers with the agent's own choices over all receipts under PATHS."""
    files = {}
    for path in map(Path, paths):
        for file in path.rglob("*.json") if path.is_dir() else [path]:
            files[file.resolve()] = file
    out = {"jev_receipts": 0, "without_own_pick": 0, "compared": 0, "agreed": 0, "disagreed": 0,
           "followed_jev": 0, "kept_own": 0, "did_something_else": 0, "own_pick_but_not_jev": 0, "unreadable": []}
    for file in sorted(files.values()):
        try:
            receipt = json.loads(file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            out["unreadable"].append(str(file))
            continue
        if not isinstance(receipt, dict) or "decided_by" not in receipt or "answer" not in receipt:
            continue
        if receipt["decided_by"] != "jev":
            out["own_pick_but_not_jev"] += bool(receipt.get("own_pick"))
            continue
        out["jev_receipts"] += 1
        own, answer, done = receipt.get("own_pick"), receipt["answer"], receipt.get("carried_out")
        if not own:
            out["without_own_pick"] += 1
            continue
        out["compared"] += 1
        if own == answer:
            out["agreed"] += 1
            continue
        out["disagreed"] += 1
        out["followed_jev" if done == answer else "kept_own" if done == own else "did_something_else"] += 1
    out["changed_rate"] = round(out["followed_jev"] / out["compared"], 3) if out["compared"] else None
    return out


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
    p.add_argument("--pick", help="file written by pick, with the agent's own choice")
    p = sub.add_parser("pick"); p.add_argument("input"); p.add_argument("--out", required=True)
    p = sub.add_parser("effect"); p.add_argument("paths", nargs="+")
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
    elif args.cmd == "pick":
        picks, errors = read_input(args.input)
        if not errors:
            picks = picks if isinstance(picks, list) else [picks]
            errors = pick_problems(picks)
        if not errors:
            stamped = [{**p, "picked_at": _now()} for p in picks]
            out = Path(args.out)
            out.parent.mkdir(parents=True, exist_ok=True)
            try:
                with out.open("x", encoding="utf-8") as handle:
                    handle.write(json.dumps({"schema_version": 1, "picks": stamped}, indent=2, ensure_ascii=False) + "\n")
            except FileExistsError:
                errors.append(f"{args.out} exists: a choice is recorded once, before the call")
        result = {"ok": not errors, "errors": errors, "path": args.out if not errors else None}
    elif args.cmd == "effect":
        missing = [p for p in args.paths if not Path(p).exists()]
        result = {"ok": False, "errors": [f"not found: {p}" for p in missing]} if missing else {"ok": True, **effect(args.paths)}
    else:
        receipt, errors = read_input(args.input)
        if not isinstance(receipt, dict):
            errors = errors or ["receipt input must be a JSON object"]
            print(json.dumps({"ok": False, "errors": errors, "path": None}, ensure_ascii=False))
            return 1
        receipt.setdefault("recorded_at", _now())
        errors = add_own_pick(receipt, args.pick)
        errors += validate(receipt, json.loads(RECEIPT_SCHEMA.read_text(encoding="utf-8")))
        options, rows = (receipt[k] if isinstance(receipt.get(k), list) else [] for k in ("options", "probabilities"))
        for field in ("answer", "carried_out"):
            if receipt.get(field) not in options + ["defer"]:
                errors.append(f"$.{field}: {receipt.get(field)!r} is not one of the options")
        for row in rows:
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
