"""Tests for the decide family's deterministic helper (decision_tool.py)."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / ".claude" / "skills" / "decide" / "scripts" / "decision_tool.py"
SCHEMAS = [
    ROOT / ".claude/skills/decide/assets/receipt.schema.json",
    ROOT / ".claude/skills/decide-review/assets/verdict.schema.json",
    ROOT / ".claude/skills/decide-investigate/assets/recommendation.schema.json",
]
VERDICT = SCHEMAS[1]


def run(*args: str, stdin: str | None = None) -> tuple[int, dict]:
    proc = subprocess.run([sys.executable, str(TOOL), *args], input=stdin, capture_output=True, text=True, check=False)
    return proc.returncode, json.loads(proc.stdout)


@pytest.mark.parametrize("schema", SCHEMAS, ids=lambda p: p.name)
def test_bundled_schemas_are_portable_strict(schema: Path) -> None:
    code, out = run("check-schema", str(schema))
    assert code == 0, out


def test_check_schema_flags_optional_property_and_open_object(tmp_path: Path) -> None:
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"type": "object", "properties": {"a": {"type": "string"}}, "required": []}))
    code, out = run("check-schema", str(bad))
    assert code == 1
    assert any("additionalProperties" in p for p in out["problems"])
    assert any("required" in p for p in out["problems"])


def verdict(decision: str = "approve") -> dict:
    return {"decision": decision, "criteria": [{"id": "AC-1", "verdict": "met", "evidence": "a.py:3"}],
            "risks": [], "owner_only": [], "reason": "ok"}


def test_validate_accepts_fenced_block_in_markdown_reply() -> None:
    reply = "Findings first.\n\n" + "```json\n" + json.dumps(verdict()) + "\n```\n"
    code, out = run("validate", str(VERDICT), "-", stdin=reply)
    assert code == 0, out
    assert out["value"]["decision"] == "approve"


def test_validate_rejects_out_of_enum_and_extra_field() -> None:
    bad = verdict("merge") | {"extra": 1}
    code, out = run("validate", str(VERDICT), "-", stdin=json.dumps(bad))
    assert code == 1
    assert any("not in" in e for e in out["errors"])
    assert any("unexpected 'extra'" in e for e in out["errors"])


def test_validate_reports_missing_reply_as_failure() -> None:
    code, out = run("validate", str(VERDICT), "-", stdin="I could not decide.")
    assert code == 1
    assert out["errors"][0].startswith("unparseable reply")


def test_validate_checks_option_membership(tmp_path: Path) -> None:
    schema = tmp_path / "s.json"
    schema.write_text(json.dumps({"type": "object", "properties": {"choice": {"type": "string"}},
                                  "required": ["choice"], "additionalProperties": False}))
    code, out = run("validate", str(schema), "-", "--field", "choice", "--options", "A,B,defer", stdin='{"choice": "C"}')
    assert code == 1
    assert "not one of the offered options" in out["errors"][0]


@pytest.mark.parametrize(("votes", "outcome"), [
    ([{"voter": "a", "decision": "approve"}, {"voter": "b", "decision": "approve"}, {"voter": "c", "decision": "reject"}], "approve"),
    ([{"voter": "a", "decision": "approve"}, {"voter": "b", "decision": "reject"}], "escalate"),
    ([{"voter": "a", "decision": "approve"}, {"voter": "b"}], "approve"),
    ([{"voter": "a"}], "escalate"),
])
def test_tally_needs_strict_majority_of_valid_votes(votes: list, outcome: str) -> None:
    code, out = run("tally", "-", stdin=json.dumps(votes))
    assert code == 0
    assert out["outcome"] == outcome


@pytest.mark.parametrize(("cmd", "payload"), [("tally", '{"a": 1}'), ("receipt", "[1, 2]")])
def test_wrong_top_level_shape_is_an_error_not_a_traceback(tmp_path: Path, cmd: str, payload: str) -> None:
    extra = ["--out", str(tmp_path / "r.json")] if cmd == "receipt" else []
    code, out = run(cmd, "-", *extra, stdin=payload)
    assert code == 1
    assert out["ok"] is False


def receipt(**over) -> dict:
    base = {"schema_version": 1, "topic": "t", "question": "q?", "options": ["merge", "hold"], "decided_by": "jev",
            "model": "jev-1.13.0", "answer": "hold", "probabilities": [{"option": "hold", "p": 0.8}],
            "evidence": ["PR #1"], "research": [], "action": "left", "approved_by": "owner, delegated to Jev"}
    return base | over


def test_receipt_writes_and_stamps(tmp_path: Path) -> None:
    out_path = tmp_path / "r" / "jev-decision-t.json"
    code, out = run("receipt", "-", "--out", str(out_path), stdin=json.dumps(receipt()))
    assert code == 0, out
    assert json.loads(out_path.read_text())["recorded_at"]


@pytest.mark.parametrize("over", [{"answer": "delete"}, {"probabilities": [{"option": "hold", "p": 1.5}]}, {"decided_by": "swarm"}])
def test_receipt_rejects_bad_answer_probability_or_source(tmp_path: Path, over: dict) -> None:
    out_path = tmp_path / "r.json"
    code, _ = run("receipt", "-", "--out", str(out_path), stdin=json.dumps(receipt(**over)))
    assert code == 1
    assert not out_path.exists()
