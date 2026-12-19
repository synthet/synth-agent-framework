"""flow-review-sessions: made-up agent sessions in tmp_path; the real profile is never read."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SKILLS = ROOT / ".claude/skills"
SCRIPT = SKILLS / "flow-review-sessions/scripts/review.py"
TOKEN = "ghp_" + "A1b2C3d4" * 5
DAY = 86400


class Desk:
    """One fake user profile, its sessions and its index."""

    def __init__(self, tmp: Path, script: Path = SCRIPT):
        self.tmp, self.script, self.home = tmp, script, tmp / "home"
        self.index, self.out = tmp / "state/index.sqlite", tmp / "run"
        self.home.mkdir(exist_ok=True)

    def claude(self, sid: str, *turns: tuple[str, str], days: float = 3, **extra) -> Path:
        path = self.home / ".claude/projects/app" / f"{sid}.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - days * DAY))
        path.write_text("".join(json.dumps({
            "type": role, "sessionId": sid, "cwd": str(self.tmp / "app"), "timestamp": stamp,
            "message": {"role": role, "content": text}, **extra}) + "\n" for role, text in turns), encoding="utf-8")
        self.age(path, days)
        return path

    @staticmethod
    def age(path: Path, days: float) -> None:
        when = time.time() - days * DAY
        os.utime(path, (when, when))

    def run(self, *args: object, ok: bool = True) -> subprocess.CompletedProcess:
        env = {k: v for k, v in os.environ.items() if k not in ("CLAUDE_CONFIG_DIR", "CODEX_HOME", "GROK_HOME")}
        env |= {"HOME": str(self.home), "USERPROFILE": str(self.home), "APPDATA": str(self.home / "AppData/Roaming"),
                "LOCALAPPDATA": str(self.home / "AppData/Local")}
        done = subprocess.run([sys.executable, str(self.script), "--index", str(self.index), *map(str, args)],
                              capture_output=True, text=True, encoding="utf-8", env=env)
        assert (done.returncode == 0) is ok, done.stdout + done.stderr
        return done

    def pending(self, *args: object) -> dict:
        shutil.rmtree(self.out, ignore_errors=True)
        return json.loads(self.run("pending", "--out", self.out, *args).stdout)

    def digests(self) -> list[dict]:
        return [s for path in sorted(self.out.glob("batch-*.json"))
                for s in json.loads(path.read_text(encoding="utf-8"))["sessions"]]

    def record(self, *rows: dict, ok: bool = True) -> subprocess.CompletedProcess:
        path = self.tmp / "results.json"
        path.write_text(json.dumps({"sessions": list(rows)}), encoding="utf-8")
        return self.run("record", path, "--run", self.out, ok=ok)

    def open(self) -> dict:
        return json.loads(self.run("open", "--json").stdout)


@pytest.fixture
def desk(tmp_path):
    return Desk(tmp_path)


ASK, DONE = ("user", "Please add the export button."), ("assistant", "Added it. The tests are still to write.")


def verdict(digest: dict, verdict: str = "completed", **extra) -> dict:
    return {"tool": digest["tool"], "id": digest["id"], "hash": digest["hash"], "verdict": verdict,
            "reason": "checked", "evidence": ["commit abc1234"], **extra}


def unfinished(digest: dict, *texts: str, **extra) -> dict:
    return verdict(digest, "unfinished", items=[{"text": t, "by": "agent", "evidence": "last message"} for t in texts], **extra)


def test_a_reviewed_session_is_not_reviewed_again(desk):
    path = desk.claude("one", ASK, DONE)
    assert desk.pending()["pending"] == 1
    desk.record(verdict(desk.digests()[0]))
    again = desk.pending()
    assert (again["pending"], again["skipped"]["reviewed"]) == (0, 1)
    assert desk.digests() == []
    # Reopening adds a title, harness commands and a new file time, but no conversation.
    with path.open("a", encoding="utf-8") as handle:
        for row in ({"type": "custom-title", "customTitle": "New name"},
                    {"type": "user", "sessionId": "one", "message": {"content": "<command-name>/exit</command-name>"}}):
            handle.write(json.dumps(row) + "\n")
    desk.age(path, 2)
    assert desk.pending()["pending"] == 0


def test_a_changed_session_comes_back_with_its_earlier_items(desk):
    desk.claude("one", ASK, DONE)
    desk.pending()
    desk.record(unfinished(desk.digests()[0], "Write the tests", "Update the docs"))
    tests, docs = desk.open()["sessions"][0]["items"]
    desk.run("mark", docs["id"], "filed", "--ref", "app-1")
    desk.claude("one", ASK, DONE, ("user", "Now the tests."), ("assistant", "Tests written."))
    assert desk.pending()["pending"] == 1
    digest = desk.digests()[0]
    assert {(i["text"], i["status"]) for i in digest["earlier_items"]} == {("Write the tests", "open"), ("Update the docs", "filed")}
    assert "every earlier open item" in desk.record(verdict(digest), ok=False).stderr
    desk.record(verdict(digest, earlier=[{"id": tests["id"], "status": "done", "evidence": "commit def5678"}]))
    assert desk.open()["sessions"] == []
    with sqlite3.connect(desk.index) as db:
        assert dict(db.execute("select text, status from items")) == {"Write the tests": "done", "Update the docs": "filed"}
    db.close()


def test_sessions_that_should_not_be_reviewed_are_counted(desk):
    first = desk.claude("one", ASK, DONE, days=5)
    desk.claude("copy", ASK, DONE)
    desk.claude("live", ("user", "Still working"), ("assistant", "Yes"), days=0.1)
    desk.claude("script", ("user", "Run by a script"), ("assistant", "ok"), entrypoint="sdk-cli")
    desk.claude("script2", ("user", NOTICE), entrypoint="sdk-cli")
    desk.claude("closed", ("user", "/exit"))
    desk.claude("old", ("user", "Long ago"), ("assistant", "ok"), days=60)
    sealed = desk.home / ".gemini/antigravity/conversations/sealed.pb"
    sealed.parent.mkdir(parents=True)
    sealed.write_bytes(b"\x00secret")
    before = hashlib.sha256(first.read_bytes()).hexdigest()
    report = desk.pending()
    assert report["pending"] == 1
    assert [d["id"] for d in desk.digests()] == ["one"]
    assert report["skipped"] == {"reviewed": 0, "copies": 1, "active": 1, "scripted": 2, "empty": 1, "unreadable": 1, "over_limit": 0}
    assert report["copies"] == [{"tool": "claude-code", "id": "copy", "same_as": "one"}]
    assert [u["id"] for u in report["unreadable"]] == ["sealed"]
    desk.record(verdict(desk.digests()[0]))
    after = desk.pending()
    assert after["pending"] == 0 and after["skipped"]["copies"] == 1
    assert hashlib.sha256(first.read_bytes()).hexdigest() == before


def test_oldest_sessions_come_first_and_the_rest_are_counted(desk):
    for number in range(7):
        desk.claude(f"s{number}", ("user", f"Task {number}"), ("assistant", "ok"), days=20 - number)
    report = desk.pending("--limit", 6, "--batch", 4)
    assert (report["pending"], report["skipped"]["over_limit"]) == (6, 1)
    assert {d["id"] for d in desk.digests()} == {f"s{n}" for n in range(6)}
    assert len(report["batches"]) == 2


@pytest.mark.parametrize("change, message", [
    ({"id": "other"}, "not in this run"),
    ({"hash": "0" * 64}, "hash"),
    ({"verdict": "finished"}, "verdict"),
    ({"verdict": "unfinished"}, "open item"),
    ({"evidence": []}, "evidence"),
    ({"reason": " "}, "reason"),
    ({"items": [{"text": "Left over", "by": "agent", "evidence": "x"}]}, "unfinished"),
    ({"items": "none"}, "items"),
    ({"earlier": [{"id": 99, "status": "done", "evidence": "x"}]}, "earlier"),
])
def test_a_bad_result_stores_nothing(desk, change, message):
    desk.claude("good", ASK, DONE, days=5)
    desk.claude("bad", ("user", "Another task"), DONE)
    desk.pending()
    good, bad = sorted(desk.digests(), key=lambda d: d["id"], reverse=True)
    failed = desk.record(verdict(good), {**verdict(bad), **change}, ok=False)
    assert message in failed.stderr and "Traceback" not in failed.stderr
    assert desk.pending()["pending"] == 2


def test_a_session_listed_twice_is_refused(desk):
    desk.claude("one", ASK, DONE)
    desk.pending()
    row = verdict(desk.digests()[0])
    assert "twice" in desk.record(row, row, ok=False).stderr


def test_an_unclear_session_says_what_to_check_until_that_is_settled(desk):
    desk.claude("one", ASK, DONE)
    desk.pending()
    digest = desk.digests()[0]
    assert "open item" in desk.record(verdict(digest, "unclear", evidence=[]), ok=False).stderr
    desk.record(verdict(digest, "unclear", evidence=[], items=[{"text": "Check the button", "by": "agent", "evidence": "no access"}]))
    session = desk.open()["sessions"][0]
    assert session["verdict"] == "unclear"
    desk.run("mark", session["items"][0]["id"], "done")
    assert desk.open()["sessions"] == []


def test_two_runs_at_once_lose_nothing(desk):
    for number in range(8):
        desk.claude(f"s{number}", ("user", f"Task {number}"), ("assistant", "ok"))
    desk.pending()
    files = []
    for digest in desk.digests():
        files.append(desk.tmp / f"{digest['id']}.json")
        files[-1].write_text(json.dumps({"sessions": [unfinished(digest, f"Finish {digest['id']}")]}), encoding="utf-8")
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(lambda f: desk.run("record", f, "--run", desk.out), files))
    assert len(desk.open()["sessions"]) == 8
    # Recording the same result again keeps what the user decided since.
    item = desk.open()["sessions"][0]
    desk.run("mark", item["items"][0]["id"], "dismissed")
    assert json.loads(desk.run("record", desk.tmp / f"{item['id']}.json", "--run", desk.out).stdout)["already_recorded"] == 1
    assert len(desk.open()["sessions"]) == 7


def test_known_secrets_reach_neither_digest_nor_index(desk):
    desk.claude("one", ("user", f"Use {TOKEN} to push"), ("assistant", f"Pushed with {TOKEN}"))
    desk.pending()
    digest = desk.digests()[0]
    desk.record(unfinished(digest, f"Rotate {TOKEN}"))
    written = [p for folder in (desk.out, desk.index.parent) for p in folder.rglob("*") if p.is_file()]
    assert written and all(TOKEN.encode() not in p.read_bytes() for p in written)
    assert "[REDACTED]" in json.dumps(digest)


@pytest.mark.parametrize("token", [TOKEN, "github_pat_" + "A1b2C3d4_" * 4])
def test_secrets_are_gone_before_any_text_is_reshaped(desk, token):
    todo = {"type": "assistant", "sessionId": "one", "message": {"role": "assistant", "content": [
        {"type": "tool_use", "id": "t", "name": "TodoWrite", "input": {"todos": [{"content": f"Use {token}", "status": "pending"}]}}]}}
    path = desk.claude("one", ("user", f"Later rotate {token} everywhere"),
                       ("assistant", f"You will need to set {token} first.\n\n## Next steps\n- Store `{token}` safely"),
                       ("user", f"Is {token} still valid?"))
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(todo) + "\n")
    desk.age(path, 3)
    desk.pending()
    body = token.split("_")[-2] if token.endswith("_") else token.split("_")[-1]
    for file in desk.out.iterdir():
        assert body[:12] not in file.read_text(encoding="utf-8").replace("_", "")


def test_the_digest_shows_every_request_and_the_whole_ending(desk):
    ending = "Result. " + "detail " * 200 + "Next: deploy it."
    desk.claude("one", ASK, ("assistant", "ok"), ("user", "Also fix the footer."), *[("assistant", "working")] * 12, ("assistant", ending))
    desk.pending()
    digest = desk.digests()[0]
    assert [r["text"] for r in digest["requests"]] == ["Please add the export button.", "Also fix the footer."]
    assert digest["ending"].endswith("Next: deploy it.") and digest["ending"].startswith("Result.")


NOTICE = "<task-notification>\n<task-id>b1</task-id>\n<status>completed</status>\n</task-notification>"


def test_harness_events_are_not_requests(desk):
    path = desk.claude("one", ASK, ("assistant", "Started the build."), ("user", NOTICE), ("user", "/reload-skills"),
                       ("user", f"{NOTICE}\nShip it."), DONE, ("user", NOTICE))
    desk.pending()
    digest = desk.digests()[0]
    assert [(r["after"], r["text"]) for r in digest["requests"]] == [
        ("", "Please add the export button."), ("Started the build.", "Ship it.")]
    assert digest["state"] != "awaiting-reply"
    assert digest["ending"] not in [t["text"] for t in digest["recent_turns"]]
    desk.record(verdict(digest))
    with path.open("a", encoding="utf-8") as handle:  # a watcher that ends later is no new work
        handle.write(json.dumps({"type": "user", "sessionId": "one", "message": {"content": NOTICE}}) + "\n")
    desk.age(path, 2)
    assert desk.pending()["skipped"]["reviewed"] == 1


def test_marks_are_checked(desk):
    desk.claude("one", ASK, DONE)
    desk.pending()
    desk.record(unfinished(desk.digests()[0], "Write the tests"))
    item = desk.open()["sessions"][0]["items"][0]["id"]
    assert "--ref" in desk.run("mark", item, "filed", ok=False).stderr
    assert "no item" in desk.run("mark", 999, "done", ok=False).stderr
    desk.run("mark", item, "done")
    assert desk.open()["sessions"] == []
    desk.run("mark", item, "open")
    assert len(desk.open()["sessions"]) == 1


def test_output_stays_out_of_agent_folders(desk):
    desk.claude("one", ASK, DONE)
    failed = desk.run("pending", "--out", desk.home / ".claude/run", ok=False)
    assert "outside" in failed.stderr and not (desk.home / ".claude/run").exists()


def test_open_works_before_the_first_review_and_after_cleanup(desk):
    assert desk.open()["sessions"] == []
    path = desk.claude("one", ASK, DONE)
    desk.pending()
    desk.record(unfinished(desk.digests()[0], "Write the tests"))
    assert desk.open()["sessions"][0]["resume"].startswith(("claude", "cd", "Set-Location"))
    path.unlink()
    session = desk.open()["sessions"][0]
    assert session["resume"] is None and session["items"][0]["text"] == "Write the tests"


def test_it_runs_from_the_plugin_layout(tmp_path):
    for source, name in (("flow-review-sessions", "review-sessions"), ("flow-resume", "resume")):
        shutil.copytree(SKILLS / source, tmp_path / "plugin/skills" / name, ignore=shutil.ignore_patterns("__pycache__"))
    desk = Desk(tmp_path, tmp_path / "plugin/skills/review-sessions/scripts/review.py")
    desk.claude("one", ASK, DONE)
    assert desk.pending()["pending"] == 1
    assert not list((tmp_path / "plugin").rglob("__pycache__"))


@pytest.mark.parametrize("command", ["/rename", "/mcp", "/plugin", "/config", "/model opus", "/rename My new title"])
def test_a_trailing_harness_command_is_no_new_work(desk, command):
    desk.claude("one", ASK, DONE)
    desk.pending()
    desk.record(verdict(desk.digests()[0]))
    desk.claude("one", ASK, DONE, ("user", command))
    assert desk.pending()["pending"] == 0


@pytest.mark.parametrize("text, kept", [
    ("/clear\nPlease also fix the footer", "Please also fix the footer"),
    ("/status of the deploy? please finish it", "/status of the deploy? please finish it"),
    ("/flow:loop", "/flow:loop"),
])
def test_text_beside_a_command_is_kept(desk, text, kept):
    desk.claude("one", ASK, DONE, ("user", text))
    desk.pending()
    assert desk.digests()[0]["requests"][-1]["text"] == kept


def test_an_old_run_does_not_replace_a_newer_review(desk):
    desk.claude("one", ASK, DONE)
    desk.pending()
    stale = unfinished(desk.digests()[0], "Write the tests")
    desk.out, first = desk.tmp / "run2", desk.out
    desk.claude("one", ASK, DONE, ("user", "And the tests."), ("assistant", "Done."))
    desk.pending()
    desk.record(verdict(desk.digests()[0]))
    desk.out, second = first, desk.out
    assert "since this run" in desk.record(stale, ok=False).stderr
    desk.out = second
    assert desk.open()["sessions"] == [] and desk.pending()["pending"] == 0


def test_unreadable_sessions_are_reported_with_a_project_filter(desk):
    sealed = desk.home / ".gemini/antigravity/conversations/sealed.pb"
    sealed.parent.mkdir(parents=True)
    sealed.write_bytes(b"x")
    desk.claude("one", ASK, DONE)
    desk.claude("other", ("user", "Elsewhere"), DONE, cwd=str(desk.tmp / "elsewhere"))
    report = desk.pending("--project", desk.tmp / "app")
    assert [d["id"] for d in desk.digests()] == ["one"]
    assert [u["id"] for u in report["unreadable"]] == ["sealed"]


def test_one_session_in_two_files_is_read_as_one(desk):
    first = desk.claude("one", ASK, DONE, ("user", "Next."), ("assistant", "Next is done."), days=5)
    second = desk.claude("tmp", ("user", "One more thing."), ("assistant", "Also done."), days=3)
    second.write_text(second.read_text(encoding="utf-8").replace('"sessionId": "tmp"', '"sessionId": "one"'), encoding="utf-8")
    desk.age(second, 3)
    assert desk.pending()["pending"] == 1
    digest = desk.digests()[0]
    assert [r["text"] for r in digest["requests"]] == ["Please add the export button.", "Next.", "One more thing."]
    assert digest["ending"] == "Also done."
    desk.record(verdict(digest))
    assert desk.pending()["skipped"]["reviewed"] == 1
    assert first.exists()


def test_the_same_words_in_another_project_are_another_session(desk):
    desk.claude("one", ASK, DONE)
    desk.claude("two", ASK, DONE, cwd=str(desk.tmp / "elsewhere"))
    report = desk.pending()
    assert (report["pending"], report["skipped"]["copies"]) == (2, 0)


def test_a_session_a_script_resumed_is_still_the_users(desk):
    path = desk.claude("one", ASK, DONE, entrypoint="cli")
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps({"type": "user", "sessionId": "one", "entrypoint": "sdk-cli", "message": {"content": "Check it"}}) + "\n")
    desk.age(path, 3)
    assert desk.pending()["pending"] == 1


@pytest.mark.parametrize("change", [{"id": ["one"]}, {"tool": {"a": 1}}, {"id": None}, {"reason": "bad \ud800 text"}])
def test_odd_json_values_are_refused_without_a_traceback(desk, change):
    desk.claude("one", ASK, DONE)
    desk.pending()
    failed = desk.record({**verdict(desk.digests()[0]), **change}, ok=False)
    assert failed.stderr.startswith("review.py:") and "Traceback" not in failed.stderr
    assert desk.pending()["pending"] == 1


def test_bad_options_are_refused(desk):
    for args in (("--days", 99999999), ("--sources", "claude,claud")):
        assert "Traceback" not in desk.run("pending", "--out", desk.out, *args, ok=False).stderr


def slash(name: str, args: str) -> str:
    return (f"<command-message>{name[1:]}</command-message>\n<command-name>{name}</command-name>\n"
            f"<command-args>{args}</command-args>")


def test_the_text_after_a_slash_command_is_part_of_the_request(desk):
    desk.claude("one", ("user", slash("/go", "fix the footer\nand the header")), DONE)
    desk.pending()
    digest = desk.digests()[0]
    assert digest["requests"][0]["text"] == "/go fix the footer and the header"
    desk.record(verdict(digest))
    desk.claude("one", ("user", slash("/go", "fix the footer\nand the header")), DONE, ("user", slash("/rename", "Footer work")))
    assert desk.pending()["pending"] == 0
