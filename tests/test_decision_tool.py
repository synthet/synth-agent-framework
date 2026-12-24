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
    base = {"schema_version": 2, "topic": "t", "question": "q?", "options": ["merge", "hold"], "decided_by": "jev",
            "model": "jev-1.13.0", "answer": "hold", "probabilities": [{"option": "hold", "p": 0.8}],
            "evidence": ["PR #1"], "research": [], "action": "left", "carried_out": "defer",
            "approved_by": "owner, delegated to Jev"}
    return base | over


def test_receipt_writes_and_stamps(tmp_path: Path) -> None:
    out_path = tmp_path / "r" / "jev-decision-t.json"
    code, out = run("receipt", "-", "--out", str(out_path), stdin=json.dumps(receipt()))
    assert code == 0, out
    assert json.loads(out_path.read_text())["recorded_at"]


@pytest.mark.parametrize("over", [{"answer": "delete"}, {"probabilities": [{"option": "hold", "p": 1.5}]}, {"decided_by": "swarm"},
                                  {"carried_out": "delete"}, {"schema_version": 1}])
def test_receipt_rejects_bad_answer_probability_or_source(tmp_path: Path, over: dict) -> None:
    out_path = tmp_path / "r.json"
    code, _ = run("receipt", "-", "--out", str(out_path), stdin=json.dumps(receipt(**over)))
    assert code == 1
    assert not out_path.exists()


def own(**over) -> dict:
    return {"topic": "t", "question": "q?", "options": ["merge", "hold"], "own_pick": "merge"} | over


def test_a_stored_choice_gets_into_the_receipt(tmp_path: Path) -> None:
    pick, out_path = tmp_path / "p" / "pick.json", tmp_path / "r.json"
    code, out = run("pick", "-", "--out", str(pick), stdin=json.dumps([own(topic="other"), own()]))
    assert code == 0, out
    code, out = run("receipt", "-", "--pick", str(pick), "--out", str(out_path), stdin=json.dumps(receipt()))
    assert code == 0, out
    written = json.loads(out_path.read_text())
    assert (written["own_pick"], written["answer"]) == ("merge", "hold")
    assert written["own_pick_at"] == json.loads(pick.read_text())["picks"][1]["picked_at"] != ""


def test_a_choice_is_stored_once(tmp_path: Path) -> None:
    pick = tmp_path / "pick.json"
    assert run("pick", "-", "--out", str(pick), stdin=json.dumps(own()))[0] == 0
    before = pick.read_bytes()
    code, out = run("pick", "-", "--out", str(pick), stdin=json.dumps(own(own_pick="hold")))
    assert code == 1
    assert "exists" in out["errors"][0]
    assert pick.read_bytes() == before


@pytest.mark.parametrize("bad", [own(own_pick="delete"), own(own_pick=""), own(options="merge"), own(extra=1), [], "x",
                                 [own(), own()], own(topic=["t"])])
def test_pick_refuses_a_bad_choice(tmp_path: Path, bad: object) -> None:
    code, out = run("pick", "-", "--out", str(tmp_path / "pick.json"), stdin=json.dumps(bad))
    assert code == 1
    assert out["errors"]
    assert not (tmp_path / "pick.json").exists()


@pytest.mark.parametrize("over", [{"topic": "u"}, {"question": "other?"}, {"options": ["merge", "hold", "close"]}])
def test_receipt_refuses_a_choice_for_another_question(tmp_path: Path, over: dict) -> None:
    pick, out_path = tmp_path / "pick.json", tmp_path / "r.json"
    run("pick", "-", "--out", str(pick), stdin=json.dumps(own()))
    code, out = run("receipt", "-", "--pick", str(pick), "--out", str(out_path), stdin=json.dumps(receipt(**over)))
    assert code == 1
    assert out["errors"][0].startswith("--pick:")
    assert not out_path.exists()


def test_receipt_refuses_a_typed_choice_and_a_foreign_pick_file(tmp_path: Path) -> None:
    out_path, foreign = tmp_path / "r.json", tmp_path / "foreign.json"
    code, out = run("receipt", "-", "--out", str(out_path), stdin=json.dumps(receipt(own_pick="merge")))
    assert code == 1
    assert "never from the draft" in out["errors"][0]
    foreign.write_text("[1]")
    code, out = run("receipt", "-", "--pick", str(foreign), "--out", str(out_path), stdin=json.dumps(receipt()))
    assert code == 1
    assert not out_path.exists()


def test_receipt_refuses_an_edited_pick_file(tmp_path: Path) -> None:
    pick, out_path = tmp_path / "pick.json", tmp_path / "r.json"
    run("pick", "-", "--out", str(pick), stdin=json.dumps(own()))
    pick.write_text(pick.read_text().replace('"own_pick": "merge"', '"own_pick": "delete"'))
    code, out = run("receipt", "-", "--pick", str(pick), "--out", str(out_path), stdin=json.dumps(receipt()))
    assert code == 1
    assert "'delete' is not one of the options" in out["errors"][0]
    assert not out_path.exists()


@pytest.mark.parametrize("cmd", ["pick", "receipt"])
def test_unreadable_input_is_a_result_not_a_traceback(tmp_path: Path, cmd: str) -> None:
    out_path = tmp_path / "out.json"
    for source, text in (("-", "merge, I think"), (str(tmp_path / "nowhere.json"), None)):
        code, out = run(cmd, source, "--out", str(out_path), stdin=text)
        assert code == 1
        assert out["errors"][0].startswith("unreadable input")
        assert not out_path.exists()


@pytest.mark.parametrize("over", [{"options": 5}, {"options": None}, {"probabilities": 5}])
def test_receipt_with_a_wrong_field_type_is_a_result_not_a_traceback(tmp_path: Path, over: dict) -> None:
    code, out = run("receipt", "-", "--out", str(tmp_path / "r.json"), stdin=json.dumps(receipt(**over)))
    assert code == 1
    assert out["ok"] is False


def test_effect_counts_followed_kept_and_missing_choices(tmp_path: Path) -> None:
    def save(name: str, own_pick: str | None, answer: str, done: str, by: str = "jev") -> None:
        data = {"decided_by": by, "answer": answer, "carried_out": done}
        (tmp_path / f"{name}.json").write_text(json.dumps(data if own_pick is None else data | {"own_pick": own_pick}))

    save("agreed", "hold", "hold", "hold")
    save("followed", "merge", "hold", "hold")
    save("kept", "merge", "hold", "merge")
    save("else", "merge", "hold", "defer")
    save("empty", "", "hold", "hold")
    save("version1", None, "hold", "hold")
    save("by-owner", "merge", "hold", "hold", by="owner")
    save("by-check", None, "hold", "hold", by="check")
    (tmp_path / "broken.json").write_text("{")
    run("pick", "-", "--out", str(tmp_path / "pick.json"), stdin=json.dumps(own()))
    code, out = run("effect", str(tmp_path), str(tmp_path / "agreed.json"))
    assert code == 0, out
    assert [Path(p).name for p in out.pop("unreadable")] == ["broken.json"]
    assert out == {"ok": True, "jev_receipts": 6, "without_own_pick": 2, "compared": 4, "agreed": 1, "disagreed": 3,
                   "followed_jev": 1, "kept_own": 1, "did_something_else": 1, "own_pick_but_not_jev": 1, "changed_rate": 0.25}


def test_effect_without_data_has_no_rate_and_a_missing_path_is_an_error(tmp_path: Path) -> None:
    assert run("effect", str(tmp_path))[1]["changed_rate"] is None
    code, out = run("effect", str(tmp_path / "nowhere"))
    assert code == 1
    assert "not found" in out["errors"][0]
