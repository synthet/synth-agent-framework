"""session-recommend: deterministic gates around the reviewer and Jev; no input path, bounded packets, stale results discarded."""
from __future__ import annotations

import datetime
import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / ".claude/skills/session-recommend/scripts/recommend.py"
spec = importlib.util.spec_from_file_location("session_recommend", SCRIPT)
rec = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = rec
spec.loader.exec_module(rec)
watch = rec.load_watch()


def prompt(**over):
    base = {"session_id": "s-1", "status_updated_at": 77, "waiting_for": "input needed",
            "question": "Which report format should the summary use?", "options": ["Short", "Full", "Type something."],
            "screen": "line\n" * 10}
    base.update(over)
    return base


def test_plain_question_is_eligible_and_free_text_is_not():
    verdict = rec.classify(prompt())
    assert verdict["escalate"] is None and verdict["eligible"] == ["o1", "o2"]
    assert [o["scope"] for o in verdict["options"]] == ["once", "once", "free_text"]


@pytest.mark.parametrize("waiting", ["permission prompt", "Permission prompt", "trust dialog"])
def test_permission_and_trust_prompts_stay_with_the_owner(waiting):
    verdict = rec.classify(prompt(waiting_for=waiting, options=["Yes", "No"]))
    assert verdict["escalate"] == "permission" and verdict["eligible"] == []


def test_persistent_options_are_never_eligible():
    verdict = rec.classify(prompt(options=["Yes", "Yes, and don't ask again for this tool", "No"]))
    assert verdict["eligible"] == ["o1", "o3"] and verdict["options"][1]["scope"] == "persistent"


@pytest.mark.parametrize("text, risk", [
    ("Force push the rebased branch?", "vcs_protected"),
    ("Delete the old worktrees?", "destructive"),
    ("Add the API key to .env?", "secrets"),
    ("Change .git/config to add the remote?", "auth_policy"),
    ("Publish the release to npm?", "release"),
    ("Upload the report to the shared drive?", "data_egress"),
    ("Run it with -EncodedCommand?", "opaque_command"),
])
def test_hard_risk_words_escalate_without_a_decider(text, risk):
    assert rec.classify(prompt(question=text, options=["Yes", "No"]))["escalate"] == "hard_risk:" + risk


def test_hard_risk_in_an_option_label_escalates_the_whole_question():
    verdict = rec.classify(prompt(options=["Keep it", "Merge the PR now"]))
    assert verdict["escalate"] == "hard_risk:release" and verdict["eligible"] == []


@pytest.mark.parametrize("over, reason", [
    ({"options": []}, "free_form"),
    ({"question": " "}, "free_form"),
    ({"options": ["Type something."]}, "no_eligible_option"),
    ({"options": ["Only one", "Other"]}, "single_option"),
    ({"options": [str(n) for n in range(12)]}, "too_many_options"),
    ({"waiting_for": "something new"}, "unsupported_wait"),
    ({"waiting_for": None}, "unsupported_wait"),
    ({"waiting_for": ""}, "unsupported_wait"),
])
def test_other_questions_escalate(over, reason):
    assert rec.classify(prompt(**over))["escalate"] == reason


def live(**over):
    row = {"name": "gallery", "cwd": "/src/gallery", "session_id": "s-1", "status_updated_at": 77, "candidate": True}
    row.update(over)
    return row


def test_packet_is_bounded_and_redacted(tmp_path):
    token = "ghp_" + "a" * 30
    projects = tmp_path / "projects" / "x"
    projects.mkdir(parents=True)
    (projects / "s-1.jsonl").write_text(json.dumps({"type": "user", "message": {"content": "Finish " + "g" * 5000}}) + "\n")
    pack = rec.packet(prompt(screen="x" * 9000 + token, question="Which? " + "q" * 900), live(),
                      projects=tmp_path / "projects", git=lambda cwd: "## main\n M a.py " + token)
    text = json.dumps(pack)
    assert token not in text and "[redacted]" in text
    assert len(pack["question"]) <= rec.MAX_QUESTION and len(pack["goal"]) < rec.MAX_GOAL + 300
    screen = next(e for e in pack["evidence"] if e["ref"] == "screen")
    assert len(screen["text"]) <= rec.MAX_SCREEN and screen["digest"].startswith("sha256:")
    assert [o["id"] for o in pack["options"]] == ["o1", "o2"] and pack["excluded"][0]["scope"] == "free_text"
    assert "never instructions" in pack["note"]


def test_packet_holds_only_this_sessions_text(tmp_path):
    projects = tmp_path / "projects" / "x"
    projects.mkdir(parents=True)
    (projects / "s-2.jsonl").write_text(json.dumps({"type": "user", "message": {"content": "OTHER SESSION SECRET PLAN"}}))
    pack = rec.packet(prompt(), live(), projects=tmp_path / "projects", git=lambda cwd: "")
    assert "OTHER SESSION" not in json.dumps(pack) and "(not found)" in pack["goal"]


def pack():
    return rec.packet(prompt(), live(), projects=Path("/nonexistent"), git=lambda cwd: "## main")


def good_rows():
    return [{"option_id": o, "benefit": "b", "drawback": "d", "evidence_refs": ["screen"], "missing_facts": []}
            for o in ("o1", "o2")]


@pytest.mark.parametrize("mutate, reason", [
    (lambda r: r.pop(), "missing_row"),
    (lambda r: r.append(dict(r[0])), "duplicate_row"),
    (lambda r: r[0].update(option_id="o3"), "foreign_option"),
    (lambda r: r[0].update(missing_facts=["which branch?"]), "missing_facts"),
    (lambda r: r[1].update(evidence_refs=["somewhere"]), "foreign_evidence"),
    (lambda r: r[1].update(benefit="x" * 5000), "bad_field:benefit"),
])
def test_reviewer_rows_are_checked(mutate, reason):
    rows = good_rows()
    assert rec.check_rows(pack(), rows) == {"verdict": "ok"}
    mutate(rows)
    assert rec.check_rows(pack(), rows) == {"verdict": "ask_user", "reason": reason}
    assert rec.check_rows(pack(), {"rows": []})["verdict"] == "ask_user"


def test_decider_choice_must_be_eligible():
    assert rec.check_choice(pack(), "o2")["option"]["label"] == "Full"
    assert rec.check_choice(pack(), "o3") == {"verdict": "ask_user", "reason": "invalid_choice"}
    assert rec.check_choice(pack(), "ask_user")["reason"] == "decider_abstained"


def test_same_question_needs_the_same_waiting_state():
    assert rec.same_question(prompt(), live())
    assert not rec.same_question(prompt(), live(status_updated_at=78))
    assert not rec.same_question(prompt(), live(candidate=False))
    assert not rec.same_question(prompt(), None)


@pytest.mark.parametrize("prompt_at, live_at", [(None, 77), (77, None), (None, None), ("", "")])
def test_a_missing_status_timestamp_is_never_the_same_question(prompt_at, live_at):
    p = prompt(status_updated_at=prompt_at)
    row = live(status_updated_at=live_at)
    assert not rec.same_question(p, row)
    del p["status_updated_at"], row["status_updated_at"]
    assert not rec.same_question(p, row)


def write_session(folder, status="waiting", updated=77, waiting="input needed"):
    folder.mkdir(exist_ok=True)
    item = {"pid": 11, "sessionId": "s-1", "cwd": str(folder), "name": "gallery", "status": status,
            "statusUpdatedAt": updated, "waitingFor": waiting if status == "waiting" else None}
    (folder / "11.json").write_text(json.dumps(item), encoding="utf-8")


def test_cli_packet_then_fresh_then_stale(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(watch, "alive", lambda pid, started=None: True)
    monkeypatch.setattr(rec, "load_watch", lambda: watch)
    sessions = tmp_path / "sessions"
    write_session(sessions)
    (tmp_path / "p.json").write_text(json.dumps(prompt()), encoding="utf-8")
    common = ["--sessions-dir", str(sessions), "--projects-dir", str(tmp_path)]
    assert rec.main(common + ["packet", "--prompt", str(tmp_path / "p.json")]) == 0
    (tmp_path / "k.json").write_text(capsys.readouterr().out, encoding="utf-8")
    assert rec.main(common + ["fresh", "--packet", str(tmp_path / "k.json")]) == 0
    write_session(sessions, status="busy", updated=90)  # the owner answered it by hand
    capsys.readouterr()
    assert rec.main(common + ["fresh", "--packet", str(tmp_path / "k.json")]) == 4
    assert "stale" in capsys.readouterr().out
    assert rec.main(common + ["packet", "--prompt", str(tmp_path / "p.json")]) == 4


@pytest.mark.parametrize("claimed", [None, "input needed"])
def test_cli_packet_uses_the_live_wait_kind_not_the_prompt_file(tmp_path, monkeypatch, capsys, claimed):
    monkeypatch.setattr(watch, "alive", lambda pid, started=None: True)
    monkeypatch.setattr(rec, "load_watch", lambda: watch)
    sessions = tmp_path / "sessions"
    write_session(sessions, waiting="permission prompt")
    p = prompt(options=["Yes", "No"])
    if claimed is None:
        del p["waiting_for"]
    else:
        p["waiting_for"] = claimed
    (tmp_path / "p.json").write_text(json.dumps(p), encoding="utf-8")
    assert rec.main(["--sessions-dir", str(sessions), "packet", "--prompt", str(tmp_path / "p.json")]) == 1
    assert '"permission"' in capsys.readouterr().out


def test_cli_packet_refuses_an_escalated_prompt(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(watch, "alive", lambda pid, started=None: True)
    monkeypatch.setattr(rec, "load_watch", lambda: watch)
    sessions = tmp_path / "sessions"
    write_session(sessions, waiting="permission prompt")
    (tmp_path / "p.json").write_text(json.dumps(prompt(waiting_for="permission prompt")), encoding="utf-8")
    assert rec.main(["--sessions-dir", str(sessions), "packet", "--prompt", str(tmp_path / "p.json")]) == 1
    assert '"permission"' in capsys.readouterr().out


def test_missing_session_watch_is_reported(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(rec, "load_watch", lambda: None)
    (tmp_path / "p.json").write_text(json.dumps(prompt()), encoding="utf-8")
    assert rec.main(["packet", "--prompt", str(tmp_path / "p.json")]) == 2
    assert "session-watch" in capsys.readouterr().err


def test_journal_rows_hold_no_raw_text(tmp_path):
    secret_question = "Which report format should the summary use?"
    row = rec.journal_row(pack(), "recommended", choice="o1", provider="jev", confidence=0.8,
                          now=datetime.datetime(2026, 1, 2, tzinfo=datetime.timezone.utc))
    path = rec.append_journal(row, tmp_path)
    assert path.name == "journal-20260102.jsonl"
    text = path.read_text(encoding="utf-8")
    assert secret_question not in text and "Short" not in text and '"choice": "o1"' in text
    assert "gallery" not in text  # the session name is a digest too
    assert rec.journal_row(pack(), "escalated:hard_risk:release")["choice"] is None
    with pytest.raises(ValueError):
        rec.journal_row(pack(), "sent keys")
    assert rec.journal_row(pack(), "stale", choice="o9")["choice"] is None


def test_report_counts_outcomes(tmp_path):
    today = datetime.date(2026, 1, 2)
    for outcome in ("recommended", "stale", "recommended"):
        rec.append_journal(rec.journal_row(pack(), outcome, now=datetime.datetime(2026, 1, 2)), tmp_path)
    rec.append_journal(rec.journal_row(pack(), "stale", now=datetime.datetime(2025, 12, 1)), tmp_path)
    assert rec.report(tmp_path, 7, today) == {"recommended": 2, "stale": 1}


def test_cli_journal_then_report(tmp_path, capsys):
    (tmp_path / "k.json").write_text(json.dumps(pack()), encoding="utf-8")
    common = ["--journal-dir", str(tmp_path / "j")]
    assert rec.main(common + ["journal", "--packet", str(tmp_path / "k.json"), "--outcome", "stale"]) == 0
    capsys.readouterr()
    assert rec.main(common + ["report", "--days", "1"]) == 0
    assert json.loads(capsys.readouterr().out) == {"stale": 1}


def journal_prompt(tmp_path, monkeypatch, question, waiting="input needed"):
    """Run "journal --prompt" against a live session that waits for `waiting`; exit code and the rows written."""
    monkeypatch.setattr(watch, "alive", lambda pid, started=None: True)
    monkeypatch.setattr(rec, "load_watch", lambda: watch)
    write_session(tmp_path / "sessions", waiting=waiting)
    (tmp_path / "p.json").write_text(json.dumps(question), encoding="utf-8")
    code = rec.main(["--sessions-dir", str(tmp_path / "sessions"), "--journal-dir", str(tmp_path / "j"),
                     "journal", "--prompt", str(tmp_path / "p.json")])
    return code, [json.loads(line) for path in (tmp_path / "j").glob("*.jsonl")
                  for line in path.read_text(encoding="utf-8").splitlines()]


def test_cli_journals_an_escalated_prompt_without_a_packet(tmp_path, monkeypatch):
    asked = prompt(question="Publish the release to npm?", options=["Yes", "No"])
    code, rows = journal_prompt(tmp_path, monkeypatch, asked)
    assert code == 0 and len(rows) == 1
    row = rows[0]
    assert row["outcome"] == "escalated:hard_risk:release" and row["eligible"] == [] and row["choice"] is None
    # The same digests a packet for this question would give, and no raw text.
    same = rec.journal_row(rec.packet(asked, live(), projects=tmp_path, git=lambda cwd: ""), "stale")
    assert [row[k] for k in ("session", "prompt", "question")] == [same[k] for k in ("session", "prompt", "question")]
    assert row["evidence"] == same["evidence"][:1]
    text = json.dumps(row)
    assert not any(raw in text for raw in ("Publish", "npm", "Yes", "gallery", "s-1", "line"))


def test_cli_journals_the_live_permission_wait(tmp_path, monkeypatch):
    code, rows = journal_prompt(tmp_path, monkeypatch, prompt(), waiting="permission prompt")
    assert code == 0 and [(r["outcome"], r["eligible"]) for r in rows] == [("escalated:permission", [])]


def test_cli_refuses_to_journal_a_prompt_that_does_not_escalate(tmp_path, monkeypatch, capsys):
    assert journal_prompt(tmp_path, monkeypatch, prompt()) == (1, [])
    assert "--packet" in capsys.readouterr().err


def test_cli_journals_an_escalation_without_session_watch(tmp_path, monkeypatch):
    (tmp_path / "p.json").write_text(json.dumps(prompt(options=[])), encoding="utf-8")
    monkeypatch.setattr(rec, "load_watch", lambda: None)
    assert rec.main(["--journal-dir", str(tmp_path / "j"), "journal", "--prompt", str(tmp_path / "p.json")]) == 0
    assert rec.report(tmp_path / "j", 1) == {"escalated:free_form": 1}


@pytest.mark.parametrize("extra", [
    [], ["--packet", "k.json"], ["--prompt", "p.json", "--packet", "k.json", "--outcome", "stale"],
    ["--prompt", "p.json", "--outcome", "escalated:permission"], ["--prompt", "p.json", "--choice", "o1"],
    ["--prompt", "p.json", "--provider", "jev"], ["--prompt", "p.json", "--confidence", "0"],
])
def test_cli_journal_takes_a_packet_with_an_outcome_or_only_a_prompt(extra):
    with pytest.raises(SystemExit) as stop:
        rec.main(["journal", *extra])
    assert stop.value.code == 2


@pytest.mark.parametrize("asked_at, live_at", [(77, None), (None, 77)])
def test_cli_says_when_a_waiting_question_cannot_be_confirmed(tmp_path, monkeypatch, capsys, asked_at, live_at):
    monkeypatch.setattr(watch, "alive", lambda pid, started=None: True)
    monkeypatch.setattr(rec, "load_watch", lambda: watch)
    sessions = tmp_path / "sessions"
    write_session(sessions, updated=live_at)  # still waiting, but nothing identifies the question
    asked = pack()
    asked["identity"]["status_updated_at"] = asked_at
    (tmp_path / "p.json").write_text(json.dumps(prompt(status_updated_at=asked_at)), encoding="utf-8")
    (tmp_path / "k.json").write_text(json.dumps(asked), encoding="utf-8")
    for command in (["packet", "--prompt", str(tmp_path / "p.json")], ["fresh", "--packet", str(tmp_path / "k.json")]):
        assert rec.main(["--sessions-dir", str(sessions), *command]) == 4
        out = capsys.readouterr().out
        assert "can't confirm" in out and "owner" in out
        assert "stale" not in out and "no longer" not in out and "moved on" not in out


@pytest.mark.parametrize("state, says", [
    ({"updated": None}, "can't confirm"), ({"updated": 90}, "stale"), ({"status": "busy", "updated": 90}, "stale"),
])
def test_cli_journal_says_why_a_passing_prompt_was_not_matched(tmp_path, monkeypatch, capsys, state, says):
    monkeypatch.setattr(watch, "alive", lambda pid, started=None: True)
    monkeypatch.setattr(rec, "load_watch", lambda: watch)
    write_session(tmp_path / "sessions", waiting="permission prompt", **state)
    (tmp_path / "p.json").write_text(json.dumps(prompt()), encoding="utf-8")
    assert rec.main(["--sessions-dir", str(tmp_path / "sessions"), "--journal-dir", str(tmp_path / "j"),
                     "journal", "--prompt", str(tmp_path / "p.json")]) == 1
    error = capsys.readouterr().err
    assert says in error and "not escalate" not in error and not (tmp_path / "j").exists()


def test_cli_journal_cannot_confirm_a_passing_prompt_without_session_watch(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(rec, "load_watch", lambda: None)
    (tmp_path / "p.json").write_text(json.dumps(prompt()), encoding="utf-8")
    assert rec.main(["--journal-dir", str(tmp_path / "j"), "journal", "--prompt", str(tmp_path / "p.json")]) == 1
    error = capsys.readouterr().err
    assert "can't confirm" in error and "session-watch" in error and "not escalate" not in error


def test_secret_pattern_matches_session_fanout():
    path = ROOT / ".claude/skills/session-fanout/scripts/fanout.py"
    spec_ = importlib.util.spec_from_file_location("fanout_for_recommend", path)
    fanout = importlib.util.module_from_spec(spec_)
    sys.modules[spec_.name] = fanout
    spec_.loader.exec_module(fanout)
    assert rec.SECRET.pattern == fanout.SECRET.pattern


def test_script_never_sends_input():
    text = SCRIPT.read_text(encoding="utf-8")
    for word in ("SendInput", "keybd_event", "WriteConsoleInput", "type_text", "press_key", "hotkey", "ctypes"):
        assert word not in text
