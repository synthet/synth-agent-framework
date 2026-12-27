"""session-reconcile: an unread PC is never an empty one, overlaps carry evidence, and only reading commands are run."""
from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / ".claude/skills/session-reconcile/scripts/reconcile.py"
SPEC = importlib.util.spec_from_file_location("session_reconcile", SCRIPT)
rec = importlib.util.module_from_spec(SPEC)
sys.modules["session_reconcile"] = rec
SPEC.loader.exec_module(rec)

OWN, OTHER, THIRD = "c08b6caf-9c47-4d1b-95e3-5da1692afea4", "339c11f0-2ac6-4593-9a52-56262ee1eb87", "7d1e22aa-0000-4000-8000-000000000003"
FUTURE, PAST = "2999-01-01T00:00:00.000Z", "2020-01-01T00:00:00.000Z"


def repo(name="gallery", top=None, branch="main", root="r1"):
    return {"top": top or f"/src/{name}", "main": f"/src/{name}", "remote": f"example.com/me/{name}", "root": root, "branch": branch,
            "uncommitted": 2, "unpushed": 0}


def session(session_id, terminal, name="work", where=None, agent="claude-code", screen=None, status="idle"):
    return {"agent": agent, "name": name, "status": status, "waiting_for": None, "age_seconds": 60, "session_id": session_id,
            "terminal": terminal, "cwd": "/src", "repo": where, "screen": screen}


def ticket(status="claimed", owner=None, version=1, lease=FUTURE, remote="example.com/me/gallery"):
    return {"status": status, "owner": owner, "version": version, "updated_at": PAST, "lease_until": lease, "branch": None,
            "folder": "/src/gallery", "remote": remote}


@pytest.fixture
def pcs(monkeypatch):
    """Pretend PCs: {"parts": what each one answers, or an error; "state": what Herdr says about the others}."""
    fake = {"parts": {rec.HERE: {"sessions": [], "tickets": {}, "notes": []}}, "state": {}}

    def answer(name):
        piece = fake["parts"][name]
        if isinstance(piece, Exception):
            raise piece
        return piece

    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", OWN)
    monkeypatch.setattr(rec, "machines", lambda: fake["state"])
    monkeypatch.setattr(rec, "part", lambda screens=False: answer(rec.HERE))
    monkeypatch.setattr(rec, "there", lambda name, screens: answer(name))

    def put(name, sessions=(), tickets=None, state="connected"):
        fake["parts"][name] = {"sessions": list(sessions), "tickets": tickets or {}, "notes": []}
        if name != rec.HERE:
            fake["state"][name] = state

    fake["put"] = put
    return fake


def test_a_pc_that_cannot_be_read_is_unknown_never_empty(pcs, capsys):
    pcs["put"]("laptop", state="disconnected")
    pcs["state"]["desk"], pcs["parts"]["desk"] = "connected", rec.watch.HerdrError("no python")
    result = rec.scan()
    assert result["read"] == {rec.HERE: 0} and result["unread"] == {"laptop": "Herdr says disconnected", "desk": "no python"}
    assert "NOT READ: desk: no python" in "\n".join(rec.report(result))
    assert rec.main(["check", "--branch", "af/new"]) == 4 and "UNKNOWN" in capsys.readouterr().out


def test_a_failing_machine_list_is_unknown_too(pcs, monkeypatch):
    def fail():
        raise rec.watch.HerdrError("hc isn't installed")
    monkeypatch.setattr(rec, "machines", fail)
    assert "other PCs" in rec.scan()["unread"]


def test_two_agents_in_one_folder_are_a_strong_overlap(pcs):
    pcs["put"](rec.HERE, [session(OTHER, "t1", "a", repo()), session(None, "t2", "b", repo(), agent="codex")])
    [found] = rec.overlaps(rec.scan())
    assert found["strength"] == "STRONG" and found["sessions"] == ["t1", "t2"] and "same folder /src/gallery (2 uncommitted)" in found["reasons"]


def test_the_same_path_on_two_pcs_is_not_the_same_folder(pcs):
    pcs["put"](rec.HERE, [session(OTHER, "t1", "a", repo())])
    pcs["put"]("laptop", [session(THIRD, "t1", "b", repo())])
    [found] = rec.overlaps(rec.scan())
    assert found == {"strength": "weak", "sessions": ["t1", "laptop/t1"], "reasons": ["same repository example.com/me/gallery, other checkout"]}


def test_the_same_branch_on_two_pcs_is_strong(pcs):
    pcs["put"](rec.HERE, [session(OTHER, "t1", "a", repo(branch="fix"))])
    pcs["put"]("laptop", [session(THIRD, "t1", "b", repo(top="/home/x/gal", branch="fix"))])
    assert rec.overlaps(rec.scan())[0]["reasons"] == ["same branch fix of example.com/me/gallery"]


def test_the_same_title_with_different_work_is_only_weak(pcs):
    pcs["put"](rec.HERE, [session(OTHER, "t1", "Watch", repo("one", root="r1"))])
    pcs["put"]("laptop", [session(THIRD, "t1", "watch", repo("two", root="r2")), session(None, "t2", "(unnamed)")])
    assert rec.overlaps(rec.scan()) == [{"strength": "weak", "sessions": ["t1", "laptop/t1"], "reasons": ["same title"]}]


def test_a_renamed_repository_is_a_hint(pcs):
    pcs["put"](rec.HERE, [session(OTHER, "t1", "a", repo("old")), session(THIRD, "t2", "b", repo("new"))])
    assert "perhaps one repository under two names" in rec.overlaps(rec.scan())[0]["reasons"][0]


def test_the_same_ticket_by_claim_and_by_branch(pcs):
    tickets = {"af-0abcd": ticket(owner="claude:339c11f0")}
    pcs["put"](rec.HERE, [session(OTHER, "t1", "a", repo("one", root="r1"))], tickets)
    pcs["put"]("laptop", [session(THIRD, "t1", "b", repo("two", branch="af/af-0abcd-title", root="r2"))])
    [found] = rec.overlaps(rec.scan())
    assert found["strength"] == "STRONG" and "same ticket af-0abcd: claimed / its branch" in found["reasons"]


def test_a_screen_that_names_another_sessions_work_is_a_weak_hint_except_my_own(pcs):
    tickets = {"af-0abcd": ticket(owner="claude:339c11f0")}
    said = "install gallery, see af-0abcd"
    pcs["put"](rec.HERE, [session(OTHER, "t1", "a", repo()), session(THIRD, "t2", "b", repo("two", root="r2"), screen=said),
                          session(OWN, "t3", "c", repo("three", root="r3"), screen=said)], tickets)
    [found] = rec.overlaps(rec.scan())
    assert found["sessions"] == ["t1", "t2"] and found["strength"] == "weak"
    assert found["reasons"] == ["t2's screen names af-0abcd, which t1 holds", "t2's screen names gallery, where t1 works"]


def test_only_known_ids_count_as_tickets():
    known = {"vault-0abcd": {}, "my-app-1wxyz": {}}
    assert rec.ids_in("vault-herdr-core af/vault-0abcd-fix", known) == {"vault-0abcd"}
    assert rec.ids_in("my-app-1wxyz", known) == {"my-app-1wxyz"} and rec.ids_in(None, known) == set()


def test_two_owners_are_a_conflict_and_the_newest_copy_wins(pcs):
    pcs["put"](rec.HERE, [session(OTHER, "t1", "a")], {"af-0abcd": ticket(owner="claude:339c11f0", version=3), "af-1done": ticket(owner="claude:339c11f0")})
    pcs["put"]("laptop", [session(THIRD, "t1", "b")], {"af-0abcd": ticket(owner="claude:7d1e22aa", version=5), "af-1done": ticket("done", version=9)})
    result = rec.scan()
    [found] = rec.claims(result)
    assert found["strength"] == "STRONG" and "claude:339c11f0 on this PC; claude:7d1e22aa on laptop" in found["why"]
    assert "newest copy names claude:7d1e22aa" in found["why"] and result["tickets"]["af-1done"]["status"] == "done"


def test_claims_without_a_running_owner_are_grouped_and_reviews_left_out(pcs):
    gone = "claude:11112222"
    pcs["put"](rec.HERE, [], {"af-0aaaa": ticket(owner=gone, lease=PAST), "af-0bbbb": ticket("in_progress", gone, lease=PAST),
                              "af-0cccc": ticket("review", gone), "af-0dddd": ticket(owner="codex:plan")})
    first, second = rec.claims(rec.scan())
    assert first["tickets"] == ["af-0aaaa", "af-0bbbb"] and "no running session" in first["why"] and "lease expired" in first["why"]
    assert second["tickets"] == ["af-0dddd"] and "can't be told" in second["why"]
    pcs["put"]("laptop", state="disconnected")
    assert "a PC that wasn't read" in rec.claims(rec.scan())[0]["why"]


@pytest.mark.parametrize("args, code, text", [
    (["--ticket", "af-0free"], 0, "FREE"),
    (["--ticket", "af-0mine"], 0, "FREE"),
    (["--ticket", "af-0held"], 3, "held by laptop/t1"),
    (["--ticket", "AF-0DONE"], 3, "already done"),
    (["--ticket", "af-0lost"], 3, "no running session"),
    (["--ticket", "af-0none"], 4, "in no tracker"),
    (["--branch", "af/af-0held-title"], 3, "held by laptop/t1"),
    (["--branch", "fix"], 3, "laptop/t1 is on branch fix"),
    (["--branch", "new"], 0, "FREE"),
])
def test_check_says_free_taken_or_unknown(pcs, capsys, args, code, text):
    pcs["put"](rec.HERE, [session(OWN, "t9", "me", repo())], {
        "af-0free": ticket("ready"), "af-0mine": ticket(owner="claude:c08b6caf"), "af-0done": ticket("done"), "af-0held": ticket("ready"),
        "af-0lost": ticket(owner="claude:11112222")})
    pcs["put"]("laptop", [session(OTHER, "t1", "a", repo(branch="fix"))], {"af-0held": ticket(owner="claude:339c11f0", version=2)})
    assert rec.main(["check", *args]) == code
    assert text in capsys.readouterr().out


def test_check_repo_means_this_checkout_and_mentions_the_others(pcs, monkeypatch, capsys):
    monkeypatch.setattr(rec, "repository", lambda folder: repo())
    pcs["put"](rec.HERE, [session(OWN, "t9", "me", repo())])
    pcs["put"]("laptop", [session(OTHER, "t1", "a", repo())])
    assert rec.main(["check", "--repo", "x"]) == 0 and "also: laptop/t1 works in another checkout" in capsys.readouterr().out
    pcs["put"](rec.HERE, [session(THIRD, "t2", "b", repo())])
    assert rec.main(["check", "--repo", "x"]) == 3


def test_check_needs_something_to_check():
    with pytest.raises(SystemExit) as stop:
        rec.main(["check"])
    assert stop.value.code == 2


@pytest.mark.parametrize("url", ["https://user:secret@Example.com/Me/App.git", "git@example.com:me/app.git", "ssh://git@example.com:22/me/app/"])
def test_a_remote_is_compared_without_its_form_or_its_password(url):
    assert rec.address(url) == "example.com/me/app"


def test_a_local_or_missing_remote_has_no_address():
    assert rec.address(None) is None and rec.address("C:/src/app") is None and rec.address("../app") is None


def test_repository_and_trackers_read_real_checkouts(tmp_path):
    main, beside = tmp_path / "app", tmp_path / "beside"
    for folder in (main, beside):
        (folder / ".agent-flow").mkdir(parents=True)
    run = lambda *a: subprocess.run(["git", "-C", str(main), "-c", "user.name=t", "-c", "user.email=t@example.invalid", *a], check=True, capture_output=True)
    run("init", "-q", "-b", "work")
    run("commit", "-q", "--allow-empty", "-m", "one")
    run("worktree", "add", "-q", str(tmp_path / "tree"), "-b", "af/af-0abcd-x")
    lines = [{"id": "af-0abcd", "status": "claimed", "version": 1, "owner": "claude:339c11f0", "title": "T"}, "broken", {"id": "af-0abcd", "status": "done", "version": 2}]
    (beside / ".agent-flow" / "tickets.jsonl").write_text("\n".join(line if isinstance(line, str) else json.dumps(line) for line in lines), encoding="utf-8")
    found = rec.repository(str(tmp_path / "tree"))
    assert found["branch"] == "af/af-0abcd-x" and Path(found["main"]).resolve() == main.resolve() and found["remote"] is None and found["root"]
    assert (found["uncommitted"], found["unpushed"]) == (0, 1)
    assert rec.trackers([found["main"]])["af-0abcd"]["status"] == "done" and rec.repository(str(tmp_path)) is None


def test_a_users_own_folder_is_never_listed(tmp_path, monkeypatch):
    monkeypatch.setattr(rec.Path, "home", classmethod(lambda cls: tmp_path))
    beside = tmp_path / "phone" / ".agent-flow"
    beside.mkdir(parents=True)
    (beside / "tickets.jsonl").write_text('{"id": "af-0abcd", "status": "ready"}', encoding="utf-8")
    assert rec.trackers([str(tmp_path / "app")]) == {} and rec.trackers([str(tmp_path)]) == {}


def test_part_adds_other_agents_and_admits_what_it_cannot_match(monkeypatch):
    shown = {"t1": {"app": "claude-code", "state": "idle"}, "t2": {"app": "codex", "state": "blocked", "msg": "approve"},
             "t3": {"app": "claude-code", "state": "idle"}, "t4": {}}

    def herdr(program, command, *args):
        if command == "ls":
            return {"terminals": [{"address": name} for name in (*shown, "laptop/t1")]}
        return {"address": args[0], "state": "live", "status": shown[args[0]], "title": "⠧ Plan", "cwd": "/start", "foreground": {"cwd": "/now"}}

    def add(found):
        found[0].update(terminal="t1", where="gallery / a")

    monkeypatch.setattr(rec.watch, "rows", lambda: [{"name": "a", "status": "idle", "session_id": OTHER, "cwd": None}])
    monkeypatch.setattr(rec.watch, "add_terminals", add)
    monkeypatch.setattr(rec.watch, "herdr", herdr)
    monkeypatch.setattr(rec, "repository", lambda folder: None)
    result = rec.part()
    assert [(s["agent"], s["terminal"], s["name"]) for s in result["sessions"]] == [("claude-code", "t1", "a"), ("codex", "t2", "Plan")]
    assert result["sessions"][1]["cwd"] == "/now" and result["sessions"][1]["waiting_for"] == "approve"
    assert result["notes"] == ["t3 shows Claude Code, but which session it is can't be told"]


def test_another_pc_runs_only_this_code_and_the_program_works(monkeypatch):
    calls = []

    def hc(*args, stdin=None, timeout=0):
        calls.append(args)
        head, call, tail = stdin.rpartition("print(json.dumps(module.part(")
        code = f"{head}module.part = lambda screens: {{'sessions': [], 'screens': screens}}\n{call}{tail}"
        return subprocess.run([sys.executable, "-X", "utf8", "-"], input=code, capture_output=True, encoding="utf-8")

    monkeypatch.setattr(rec, "hc", hc)
    assert rec.there("laptop", True) == {"sessions": [], "screens": True}
    assert calls == [("exec", "--on", "laptop", "--timeout", "60", "-i", "--", "python", "-X", "utf8", "-")]
    for bad in ("--on", "a b", "", "x;y"):
        with pytest.raises(rec.watch.HerdrError):
            rec.there(bad, False)
    assert len(calls) == 1


def test_an_answer_that_is_no_session_list_is_an_error(monkeypatch):
    monkeypatch.setattr(rec, "hc", lambda *a, **k: subprocess.CompletedProcess(a, 1, "", "python: not found"))
    with pytest.raises(rec.watch.HerdrError, match="not found"):
        rec.there("laptop", False)


def test_the_script_only_ever_reads():
    source = SCRIPT.read_text(encoding="utf-8")
    assert set(rec.watch.HERDR["hc"][1]) == {("ls",), ("get",), ("read",)}  # what watch.herdr() lets through
    code = source.split('"""', 2)[2]
    assert code.count("hc(") == 3  # its definition, "machine ls" and "exec"
    assert 'hc("machine", "ls", "--json")' in code and 'hc("exec", "--on", machine' in code
    for word in ('"send"', '"keys"', '"kill"', '"interrupt"', '"label"', "write_text", "unlink", '"push"', '"fetch"', '"stash"'):
        assert word not in code


def test_output_has_no_control_characters(pcs, capsys):
    pcs["put"](rec.HERE, [session(OTHER, "t1", "a\x1b[31m\nfake | row", repo())])
    assert rec.main(["scan"]) == 0
    out = capsys.readouterr().out
    assert "\x1b" not in out and "\nfake" not in out
