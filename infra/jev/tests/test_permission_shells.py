"""``readonly.read`` must cut a command into the same words as the real shells.

Random texts are built from awkward pieces. Those that ``read`` accepts go to Bash and to the parsers of Windows PowerShell 5.1
and PowerShell 7. Nothing else is run: in Bash every name is a function that records its arguments, and ``PATH`` is empty.
A new accepted form in ``read`` needs its pieces here.
"""

import json
import os
import random
import re
import shutil
import subprocess
import sys

import pytest

from jev_engineering.permission.readonly import EXPANDED_AGAIN, Unproven, read

BASH_SAMPLES = 400  # Bash starts slowly on Windows
NAMES = ["git", "cat", "rg", "ls", "echo", "cd"]
PIECES = [
    "a", "b", "-n", "-la", "-5", "-", "--", "--x", "--x=y", "--x=", "-a.b", "-a:b", "-a:", "--%", "%h", "1", "2", "1kb", "0x10", "1..3", ".5", "a.b", ".b", "a=b", "=b", "+x",
    "a,b", ",", "@x", "@", "HEAD~1", "HEAD^", "^a", "~", "~/x", "~root", "a:b", ":", "C:/x", "C:\\x", "\\", "\\\\", "/", "//h", "dir/*", "dir/*.py", "*", "?", "[a]", "a*",
    "'q'", "'q r'", "'a|b'", "'$x `y'", "'a\\'", "'*'", "''", "'a\"b'", "'", "\"q\"", "\"q r\"", "\"a|b;c\"", "\"a\\|b\"", "\"a\\\\\"", "\"a\\\"b\"", "\"\\$x\"", "\"it's\"", "\"\"", "\"$x\"",
    "\"`x\"", "\"", "\"a!b\"", "--f='q r'", "--f=\"q r\"", "--f=\"a\\|b\"", "--f='*'", "--f=a'b'", "$x", "${x}", "$(a)", "`", "`n", "#", "#c", "a#b", "<#", "{", "}", "{a,b}", "(", ")", "!",
    "if", "then", "fi", "for", "in", "do", "done", "function", "return", "x=1", "\u00a0", "\u2019", "\u2013x", "\u201cq\u201d", "\u00e9", "'\u00e9'", "'\u2019'", "\"\u201d\"", "\\\n", "`\n",
    "2>&1", ">&2", "2>/dev/null", ">/dev/null", "2> /dev/null", "&>/dev/null", "2>$null", "</dev/null", "2>&1x", "1>&2",
    ";", "&&", "||", "|", "|&", "&", "\n", "\r\n", "\r", "\t", ";;",
]


def samples(dialect, count, seed):
    """Accepted texts, with the words that ``read`` found."""
    rng, found = random.Random(seed), {}
    for _ in range(400_000):
        text = rng.choice(NAMES)
        for _ in range(rng.randint(1, 6)):
            text += rng.choice([" ", " ", " ", "", "", "  "]) + rng.choice(PIECES + NAMES + ["; git ", " && cat ", " | rg ", "\nls "])
        if re.fullmatch(r"[\w ;|&\n-]*", text):
            continue  # too easy
        try:
            commands = read(text, dialect)
        except Unproven:
            continue
        if text not in found and all(c.name in NAMES for c in commands):
            found[text] = [[w.text for w in c.words] for c in commands]
            if len(found) == count:
                return found
    raise AssertionError(f"only {len(found)} accepted")


def git_bash():
    git = shutil.which("git")
    places = [os.path.join(p, "bin", "bash.exe") for p in _parents(git)] if os.name == "nt" and git else [shutil.which("bash")]
    return next((p for p in places if p and os.path.isfile(p)), None)


def _parents(path):
    while os.path.dirname(path) != path:
        path = os.path.dirname(path)
        yield path


BASH_SCRIPT = r"""
record() { printf '%s\0' "$@" $'\001' >&3; return $status; }
for name in git cat rg ls cd; do eval "$name() { record $name \"\$@\"; }"; done
echo() { record echo "$@"; }
command_not_found_handle() { printf '%s\0' UNKNOWN "$1" $'\001' >&3; }
PATH=; readonly PATH
while IFS= read -r -d '' text; do
  for status in 0 1; do ( eval "$text" ) 3>&1 >/dev/null 2>/dev/null </dev/null; done
  printf '\002\0'
done
"""


@pytest.mark.skipif(not git_bash(), reason="no Bash")
@pytest.mark.parametrize("seed", range(4))
def test_bash_reads_the_same_words(tmp_path, seed):
    found = samples("bash", BASH_SAMPLES, seed)
    for name in ("one", "two"):  # so that a bare "*" becomes something else
        (tmp_path / name).touch()
    env = {k: v for k, v in os.environ.items() if k.upper() in ("SYSTEMROOT", "TEMP", "TMP")} | {"HOME": "/home/me", "LC_ALL": "C.UTF-8"}
    out = subprocess.run([git_bash(), "--noprofile", "--norc", "-c", BASH_SCRIPT], input="".join(t + "\0" for t in found).encode(), stdout=subprocess.PIPE,
                         cwd=tmp_path, env=env, timeout=300, check=True).stdout.decode()
    blocks = out.split("\2\0")[:-1]
    assert len(blocks) == len(found)
    for (text, expected), block in zip(found.items(), blocks):
        real = {tuple(call.split("\0")[:-1]) for call in block.split("\1\0")[:-1]}
        # "a && b" runs b only after success and "a || b" only after failure; each text ran once with either result.
        assert real == {tuple("/home/me" + w[1:] if w.startswith("~/") else w for w in words) for words in expected}, repr(text)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["one", "two"]


POWERSHELL_SCRIPT = r"""
param($in, $out)
$rows = [IO.File]::ReadAllText($in) | ConvertFrom-Json
$result = foreach ($text in $rows) {
  $tokens = $null; $errors = $null
  $tree = [Management.Automation.Language.Parser]::ParseInput([string]$text, [ref]$tokens, [ref]$errors)
  $all = @($tree.FindAll({ $true }, $true))
  $kinds = @($all | ForEach-Object { $_.GetType().Name } | Sort-Object -Unique)
  $calls = @($all | Where-Object { $_ -is [Management.Automation.Language.CommandAst] } | ForEach-Object {
    ,@($_.CommandElements | ForEach-Object { if ($_ -is [Management.Automation.Language.StringConstantExpressionAst]) { $_.Value } else { $_.Extent.Text } }) })
  @{ errors = @($errors | ForEach-Object { $_.ErrorId }); kinds = $kinds; calls = @($calls | ForEach-Object { @{ words = @($_ | ForEach-Object { [string]$_ }) } }) }
}
[IO.File]::WriteAllText($out, (ConvertTo-Json @($result) -Depth 6 -Compress))
"""
PLAIN_KINDS = {"ScriptBlockAst", "NamedBlockAst", "PipelineAst", "PipelineChainAst", "CommandAst", "StringConstantExpressionAst", "ConstantExpressionAst",
               "CommandParameterAst", "MergingRedirectionAst", "FileRedirectionAst", "VariableExpressionAst"}  # the last two: 2>$null


@pytest.mark.skipif(os.name != "nt", reason="Windows only")
@pytest.mark.parametrize("shell", ["powershell", "pwsh"])
def test_powershell_reads_the_same_words(tmp_path, shell):
    if not shutil.which(shell):
        pytest.skip(f"no {shell}")
    found = samples("powershell", 4000, 7)
    if shell == "powershell":  # 5.1 doesn't know && and ||, and then runs nothing
        found = {t: w for t, w in found.items() if "&&" not in t and "||" not in t}
    (tmp_path / "in.json").write_text(json.dumps(list(found)), encoding="utf-8")
    (tmp_path / "parse.ps1").write_text(POWERSHELL_SCRIPT, encoding="ascii")
    subprocess.run([shell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(tmp_path / "parse.ps1"), str(tmp_path / "in.json"), str(tmp_path / "out.json")],
                   check=True, timeout=300)
    results = json.loads((tmp_path / "out.json").read_text(encoding="utf-8"))
    assert len(results) == len(found) > 500
    for (text, expected), result in zip(found.items(), results):
        assert not result["errors"] and set(result["kinds"]) <= PLAIN_KINDS, (text, result)
        assert ("FileRedirectionAst" in result["kinds"]) == ("2>$null" in text) and ("VariableExpressionAst" in result["kinds"]) == ("2>$null" in text), text
        assert [call["words"] for call in result["calls"]] == expected, repr(text)


@pytest.mark.skipif(os.name != "nt", reason="Windows only")
@pytest.mark.parametrize("shell", ["powershell", "pwsh"])
def test_programs_receive_the_same_words_from_powershell(tmp_path, shell):
    """Really starts a program: Python, called ``git``, which prints its arguments and stops."""
    if not shutil.which(shell):
        pytest.skip(f"no {shell}")
    words = {w for calls in samples("powershell", 4000, 11).values() for call in calls for w in call[1:] if not EXPANDED_AGAIN.search(w)}
    words = sorted(words)
    rows = [["x", *words[i:i + 12]] for i in range(0, len(words), 12)]  # after "x", Python takes no options of its own
    (tmp_path / "sitecustomize.py").write_text("import json, os, sys\nprint(json.dumps(sys.orig_argv[1:]), flush=True)\nos._exit(0)\n")
    lines = ["Set-Alias git $env:TEST_PYTHON"] + ["git " + " ".join(_quote(w) for w in row) for row in rows]
    (tmp_path / "run.ps1").write_text("\n".join(lines), encoding="ascii")
    for line, row in zip(lines[1:], rows):
        assert [w.text for w in read(line, "powershell")[0].words[1:]] == row
    out = subprocess.run([shell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(tmp_path / "run.ps1")], capture_output=True, text=True, check=True, timeout=300,
                         env=os.environ | {"PYTHONPATH": str(tmp_path), "TEST_PYTHON": sys.executable}).stdout
    assert [json.loads(line) for line in out.splitlines()] == rows


def _quote(word):
    try:
        return word if [w.text for w in read("git " + word, "powershell")[0].words[1:]] == [word] else f"'{word}'"
    except Unproven:
        return f"'{word}'"
