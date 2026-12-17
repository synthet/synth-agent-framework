"""Private names are replaced in a snapshot copy, and --check finds any that are left."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts.scrub_tracker_snapshot import dump, main

NAMES = {"Laptopia": "the main PC", "Servo": "peer A", "Q:/work/": ""}


def ticket(**fields) -> dict:
    base = {"acceptance": [], "body": "", "branch": None, "comments": [], "deps": [{"id": "x-2", "kind": "blocks"}],
            "id": "x-1", "status": "ready", "title": "t", "updated_at": "2026-01-01", "version": 3}
    return base | fields


@pytest.fixture
def run(tmp_path: Path):
    names, snapshot = tmp_path / "names.json", tmp_path / "tickets.jsonl"
    names.write_text(json.dumps(NAMES), encoding="utf-8")

    def _run(tickets: list[dict], *flags: str) -> tuple[int, list[dict]]:
        snapshot.write_text("".join(dump(t) + "\n" for t in tickets), encoding="utf-8", newline="\n")
        code = main([str(snapshot), "--names", str(names), *flags])
        return code, [json.loads(line) for line in snapshot.read_text(encoding="utf-8").splitlines()]

    return _run


def test_every_field_is_scrubbed_and_the_rest_is_untouched(run) -> None:
    raw = ticket(
        title="Set up LAPTOPIA",
        branch="af/x-1-setup-on-servo-now",
        comments=[{"actor": "agent:servo-skills", "body": "servo-to-laptopia/note.md — sent to Servo."}],
        acceptance=[{"evidence": "Q:/work/repo/file.py:3", "text": "ok"}],
    )
    code, [clean] = run([raw])
    assert code == 0
    assert clean["title"] == "Set up the main PC"
    assert clean["branch"] == "af/x-1-setup-on-peer-a-now"
    assert clean["comments"] == [{"actor": "agent:peer-a-skills", "body": "peer-a-to-main-pc/note.md — sent to peer A."}]
    assert clean["acceptance"][0]["evidence"] == "repo/file.py:3"
    assert {k: clean[k] for k in ("id", "deps", "status", "version", "updated_at")} == {
        k: raw[k] for k in ("id", "deps", "status", "version", "updated_at")
    }


def test_a_colon_after_a_name_keeps_the_prose_form(run) -> None:
    _, [clean] = run([ticket(body="Servo: done")])
    assert clean["body"] == "peer A: done"


def test_check_reports_the_field_without_the_name_and_writes_nothing(run, capsys) -> None:
    raw = ticket(comments=[{"actor": "a", "body": "ran on Servo"}])
    code, after = run([raw], "--check")
    out = capsys.readouterr()
    assert code == 1 and after == [raw]
    assert "x-1 comments.body" in out.out and "neutral wording" in out.err
    assert "servo" not in (out.out + out.err).lower()


def test_check_passes_after_a_scrub(run) -> None:
    _, clean = run([ticket(body="Servo and laptopia")])
    assert run(clean, "--check")[0] == 0


def test_a_name_inside_an_id_is_refused(run) -> None:
    raw = ticket(id="servo-1")
    assert run([raw]) == (2, [raw])


@pytest.mark.parametrize("content", [None, "{}", "[]", "not json"])
def test_an_unusable_name_list_never_passes(tmp_path: Path, content: str | None) -> None:
    names, snapshot = tmp_path / "names.json", tmp_path / "tickets.jsonl"
    snapshot.write_text(dump(ticket()) + "\n", encoding="utf-8")
    if content is not None:
        names.write_text(content, encoding="utf-8")
    assert main([str(snapshot), "--check", "--names", str(names)]) == 2
