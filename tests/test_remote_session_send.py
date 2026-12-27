"""The send block of cross-pc-remote-session, run with a stand-in for hc: it sends once, or not at all."""

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

SKILL = Path(__file__).resolve().parents[1] / ".claude/skills/cross-pc-remote-session/SKILL.md"


def _bash():
    if os.name != "nt":
        return shutil.which("bash")
    # Plain "bash" on Windows can be the WSL launcher, so take the one that comes with Git.
    git = shutil.which("git")
    for parent in Path(git).resolve().parents if git else ():
        if (parent / "bin/bash.exe").is_file():
            return str(parent / "bin/bash.exe")
    return None


BASH = _bash()
pytestmark = pytest.mark.skipif(not BASH or not shutil.which("jq"), reason="needs bash and jq")

STAND_IN = r"""
hc() {
  if [ "$1" = get ]; then printf '{"state":"live","status":{"state":"%s"}}\n' "$AGENT_STATE"; return; fi
  printf '%s' "${@: -1}" > "sent.$(ls sent.* 2>/dev/null | wc -l | tr -d ' ')"
  printf '%s\n' "$*" >> calls
}
"""


def _send(tmp_path, state, message):
    blocks = [b for b in re.findall(r"```bash\n(.*?)```", SKILL.read_text(encoding="utf-8"), re.S) if "hc send" in b]
    assert len(blocks) == 1
    folder = tmp_path / "scratch folder"
    folder.mkdir()
    if message is not None:
        (folder / "message-1.txt").write_bytes(message.encode())
    block = blocks[0].replace("<scratch>", "scratch folder").replace("<peer>/<terminal>", "peer/t7")
    assert "message-1.txt" in block and "<" not in block
    done = subprocess.run(
        [BASH, "-c", STAND_IN + block], cwd=tmp_path, env={**os.environ, "AGENT_STATE": state},
        capture_output=True, text=True, timeout=60,
    )
    sent = [p.read_bytes().decode() for p in sorted(tmp_path.glob("sent.*"))]
    calls = (tmp_path / "calls").read_text() if (tmp_path / "calls").exists() else ""
    return sent, calls, done.stdout


@pytest.mark.parametrize("state", ["idle", "done"])
@pytest.mark.parametrize("message", [None, "", "\n", "  \n\t\n"], ids=["missing", "empty", "newline", "blank"])
def test_no_message_text_sends_nothing(tmp_path, state, message):
    sent, _, out = _send(tmp_path, state, message)
    assert sent == []
    assert "not sent: no message text" in out


@pytest.mark.parametrize("state", ["idle", "done"])
def test_stopped_agent_gets_the_message_once_and_unchanged(tmp_path, state):
    message = "From the session on PC A: `id` $(id) \"quoted\" 'single' C:\\a b\\c\nsecond line, name=/tmp/x"
    sent, calls, _ = _send(tmp_path, state, message)
    assert sent == [message]
    assert ("--if idle" in calls) == (state == "idle")
    assert "--force" not in calls


@pytest.mark.parametrize("state", ["working", "blocked", "error", "null", ""])
def test_other_states_send_nothing(tmp_path, state):
    sent, _, out = _send(tmp_path, state, "hello")
    assert sent == []
    assert "not sent" in out
