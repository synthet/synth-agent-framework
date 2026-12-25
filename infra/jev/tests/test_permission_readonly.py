"""T2 means "proven to only read". Risky forms must not be approved; harmless ones must still pass. Nothing is run."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from jev_engineering.permission.gate import Operation, decide
from jev_engineering.permission.grammar import Policy, classify
from jev_engineering.permission.readonly import prove

POLICY_FILE = Path(__file__).resolve().parents[1] / "config" / "permission-policy.json"
GIT = shutil.which("git")


def git(folder, *args):
    subprocess.run([GIT, "-C", str(folder), *args], check=True, capture_output=True)


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("gate")
    projects = tmp / "Projects"
    for name in ("app", "other"):
        (projects / name / "src").mkdir(parents=True)
        git(projects / name, "init", "-q")
    scratch = tmp / "scratch"
    scratch.mkdir()
    raw = json.loads(POLICY_FILE.read_text(encoding="utf-8"))
    raw["projects_root"], raw["scratch_dirs"] = str(projects), [str(scratch)]
    return Policy.from_dict(raw), projects / "app", scratch, projects


def tier(env, command, dialect):
    policy, repo, scratch, projects = env
    return classify(command, policy, cwd=repo, allowed_roots=[repo, projects / "other", scratch], dialect=dialect).tier


RISKY_BASH = [
    # git options that write a file or start a program, also abbreviated or grouped
    "git diff --output=README.md", "git diff --outp=README.md", "git log --output README.md", "git show --output=x HEAD",
    "git stash show --output=x", "git diff --ext-diff", "git show --textconv HEAD:a", "git log -p --ext-diff",
    "git cat-file --textconv HEAD:a", "git cat-file --filters HEAD:a", "git log --show-signature", "git log --format=%G?",
    "git grep -Ocalc.exe foo", "git grep -nOcalc.exe foo", "git grep --open-files-in-pager=calc.exe foo", "git grep --open foo",
    "git -c core.fsmonitor=evil.exe status", "git -c core.pager=calc.exe log", "git -c diff.external=evil.exe diff",
    "git --config-env=core.pager=X log", "git --exec-path=. status", "git --git-dir=x status", "git -p log",
    "git ls-remote --upload-pack=evil.exe .", "git ls-remote ext::evil", "git remote show https://example.com/x",
    "git config --show-origin user.name evil",
    # options of the text tools
    "rg --pre evil.exe foo", "rg --pre=evil.exe foo", "rg --hostname-bin=evil.exe foo", "rg -z foo", "sort -o README.md a",
    "sort -uo README.md a", "sort --output=README.md a", "sort --outp=README.md a", "sort --compress-program=evil a",
    "uniq a README.md", "tree -o README.md", "yq -i .a f.yml", "find . -fprintf F x", "find . -fprint F", "find . -fls F",
    "find . -okdir evil ';'", "find . -exec evil ';'", "find . -delete", "fd -x evil", "fd . -X evil", "file -C -m x",
    "less +!evil a", "less -o out a", "date -s 2020-01-01", "date 010100002020", "hostname newname", "diff -l a b",
    "sed 'w README.md' a.txt", "sed -n 's/a/b/w README.md' a", "sed '1e evil' a", "sed 's/a/b/e' a", "sed -n -i p a",
    "sed -ni p a", "sed -f script a", "sed --in-pla p a", "sed -n p -i a", "sed 'p;w F' a", "sed '/x/{p;w F\n}' a",
    "awk '{print > \"F\"}' a", "awk '{print | \"evil\"}' a", "awk 'BEGIN{\"evil\"|getline}'", "awk -f prog a",
    "awk -i inplace '{print}' a", "awk 'BEGIN{system (\"evil\")}'", "awk '@load \"x\"'", "printf -v PATH x",
    "[ -v 'a[$(evil)]' ]",
    # environment
    "GIT_EXTERNAL_DIFF=evil.exe git diff", "GIT_PAGER=evil.exe git log", "PATH=.:$PATH git status", "PATH=.; git status",
    "export GIT_EXTERNAL_DIFF=evil.exe; git diff", "LD_PRELOAD=./x ls", "BASH_ENV=x bash -c ls", "env X=1 evil.exe", "env -S 'evil' ls",
    "for PATH in .; do git status; done", "RIPGREP_CONFIG_PATH=x rg foo", "LESSOPEN='|evil' less a", "IFS=x; ls",
    "GIT_CONFIG_COUNT=1 git status", "declare -x GIT_PAGER=x; git log",
    # shell syntax that hides a command
    "if evil.exe; then ls; fi", "while evil.exe; do ls; done", "if true; then evil.exe; fi", "for f in a; do evil.exe; done",
    'echo "$(evil.exe)"', "echo `evil.exe`", 'echo "`evil.exe`"', "echo $(evil.exe)", "$X --run", "\"$X\" --run", "7z x a.zip",
    "evil.exe --version", "./git --version", "echo \\\" ; evil.exe \\\"", "echo \"a\\\\\" ; evil.exe \"x\"",
    "echo hi # it's\nevil.exe # it's", "cat <<< foo\nevil.exe\nfoo", "cat <<EOF\n$(evil.exe)\nEOF", "echo '<<EOF'\nevil.exe\nEOF",
    "echo $'\\'' ; evil.exe ; echo '", "cat <(evil.exe)", "ls() { evil.exe; }; ls", "case x in x) evil.exe;; esac", "! evil.exe",
    "ls & evil.exe", "bash -c 'evil.exe'", "bash -c 'git diff --output=x'", "bash -c \"$X\"", "bash script.sh", "cmd /c \"echo ' & evil.exe '\"",
    "exec evil.exe", "command evil.exe", "alias ls=evil.exe; ls", "eval evil.exe", "source x.sh", ". x.sh", "trap evil.exe EXIT; ls",
    "[[ $v -eq 1 ]]", "ls ${X:=evil}", "ls $((x))",
    # an option that only appears after the shell expands it
    "X=--output=F; git diff $X", 'git diff "$X"', "git diff a$X", "git diff *", "sort *", "sort {-o,F} a", "find . $X",
    # an option that takes no separate value, words that a tool reads as a file, and a shell that reads a pipe
    "git log --pretty --output=F", "git diff --ignore-submodules --output=F", "cat f | python -v", "python version", "node version", "bash -v",
    'git diff {a"}",--output=F}', "sed 's/[/]/;p;/w F/p' f", "sed 's/a/[/w]/' f",
    "uniq a*", "sed 's/[[:space:]/]/;p;/w out/p' f", "sed s/a*/b/ f", "awk a* f",
    # secrets that only show after the shell has read the words
    "cat .en''v", 'cat ".e"nv', "cat .en\\v", "E=.env; cat $E", "cat .e*", "cat a/.en?", "cat secret*.json", "cat < .en''v", "git show HEAD:.en''v",
    "for f in .en''v; do cat $f; done", "head ~/.s''sh/config", "echo $API_KEY", 'echo "${GITHUB_TOKEN}"', "grep x id_r*",
    # the network through a path
    "cat < /dev/tcp/h/80", "cat < //host/share", "cat < $x", "cat '/\\\\host/share'", "for x in /; do cat $x/host/share; done",
    "for x in https://evil.example/a; do gh api $x; done",
    # a loop that never runs keeps the old value
    "x=--output=F; for x in ; do ls; done; git diff $x", "x=--output=F; false && for x in a; do ls; done; git diff $x",
    "timeout 5 cd x && git status", "docker exec web rm a", "docker exec -u root web ls", "docker exec web sh -c 'ls > F'",
    "ls > a; git diff --output=F", "> F", "ls | > F",
    "for x in --output=F; do git diff $x; done", "for x in a '-o F'; do sort $x; done", "for x in *; do git diff $x; done",
    "for x in a; do while true; do git diff $x; x=--output=F; done; done", "X=a; while true; do git diff $X; X=--output=F; done",
    "for x in a; do git diff $x; done; x=--output=F; git diff $x", "for x in $(ls); do git diff $x; done",
    # a command inside a substitution is read by the same rules
    "echo $(git diff --output=F)", 'echo "$(ls; evil.exe)"', "echo $(echo $(evil.exe))", 'echo "a $(echo ")" ; evil.exe) b"', "$(echo evil.exe)",
    "git diff $(cat f)", 'git diff "$(cat f)"', "echo $(ls > F)", "a=$(evil.exe)", "echo $(cd .. && git status)", "< $(evil.exe)", "echo $(evil.exe",
    "for f in $(evil.exe); do ls; done", "echo ${X:-$(evil.exe)}", "echo ${X:-`evil.exe`}", "echo $((a[$(evil.exe)]))", "echo ${a[$(evil.exe)]}",
    "for x in //host/share; do cat $x; done", "X='//host/a b'; cat \"$X\"", "for x in host/a; do cat /$x/b /$x; done",
    # files written by the shell
    "echo x > README.md", "git status 2> err.txt", "ls &> F", "ls >| F", "ls >& F", "echo x >> README.md", "ls <> F",
    # git run in another repository than the one that was checked
    "cd .. && git status", "cd ../other/../.. && git status", "git -C ../.. status", "cd - && git status", "cd && git status",
    "cd src && git -C ../../.. status",
    # network, remote hosts and programs of other tools
    "gh api x --raw-field a=b", "gh api x --field a=b", "gh api x -fa=b", "gh api x --input F", "gh api https://example.com/x",
    "gh api x -H 'X-HTTP-Method-Override: DELETE'", "gh pr view 5 --web", "gh pr view 5 -w", "docker compose config -o F",
    "docker compose config --output F", "cat //host/share/x", "ls '\\\\host\\share'", "llmwiki ask x --mode api", "yarn --version",
    "cargo --version", "pytest --version",
]

RISKY_POWERSHELL = [
    "Get-Content .e*", 'Get-Content ".en`v"', "Get-ChildItem env:", "$env:API_KEY", "Get-Content env:X",
    # Windows PowerShell 5.1 passes embedded quotes, a last backslash and empty words to a program unescaped
    "git diff 'x\" --output=F \"y'", "git diff 'a b\\' ' --output=F'", "git log --author '' -S --output=F",
    "Get-Content -Path:\\\\host\\s", "$x='\\'; Get-Content \"$x\\host\\s\"", "Get-Content /\\host\\s", "ls > a; git diff --output=F",
    'Get-Content "a\\" ; evil.exe "x"', "Get-ChildItem | ForEach-Object Delete", "Get-Process x | ForEach-Object Close",
    "Get-ChildItem | ForEach-Object -MemberName Encrypt", "[IO.File]::OpenWrite('F')", "[Diagnostics.Process]::GetProcessById(1).CloseMainWindow()",
    "(Get-Item F).CreateSubdirectory('x')", "(Get-Item F).IsReadOnly = $true", "$x.Invoke()", "$x = Get-Item F; $x.OpenWrite()",
    "foreach ($x in evil.exe) { $x }", "foreach ($x in (evil.exe)) { $x }", "if (evil.exe) { ls }", "$(evil.exe)", '"$(evil.exe)"',
    "@(evil.exe)", "$x = evil.exe a", "Get-ChildItem | Where-Object { evil.exe }", "Get-ChildItem (evil.exe)", "& evil.exe", "& $x", ". $x",
    "$env:GIT_EXTERNAL_DIFF = 'evil.exe'; git diff", "$env:PATH='.'; git status", "${env:PATH}='.'; git status",
    "$PSDefaultParameterValues['*:OutVariable']='x'; ls", "$function:ls = { evil.exe }; ls", "function ls { evil.exe }; ls",
    "Get-Process -ComputerName host", "Get-CimInstance Win32_Process -ComputerName host", "Get-Help ls -Online", "Get-ChildItem @x",
    "Get-Content \\\\host\\share\\x", "Get-Content a > F", "Get-Content a 2> F", "Get-Content a *> F", "Get-Content a | Tee-Object F",
    "Expand-Archive -DestinationPath $env:TEMP\\x a.zip", "echo \u2018\"\u2019 ; evil.exe \"x\"", "echo \u201ca\u201d", "echo @'\nx\n'@",
    "echo a`\"b ; evil.exe `\"", "git --% diff --output=F", "git diff --output=F", "git diff \u2013\u2013output=F", "git grep -Oevil foo",
    "sort.exe /O F a", "ls <# x #>", "git diff $x", "Get-ChildItem; evil.exe", "Get-ChildItem | evil.exe", "Import-Csv a -OutVariable x",
    "$x++", "return evil.exe", "switch (1) { 1 { evil.exe } }", "try { evil.exe } catch { }", "Get-ChildItem -Path $(evil.exe)",
    "'x' | % { evil.exe }", "\"evil.exe\" ; & 'evil.exe'", "'a'.Replace('a', (evil.exe))", "[ScriptBlock]::new('x')", "ls &",
    "Set-Location ..; git status", "pwsh -Command evil.exe", "pwsh -Command \"git diff --output=F\"",
]


@pytest.mark.parametrize("command", RISKY_BASH)
def test_risky_bash_is_not_approved(env, command):
    assert tier(env, command, "bash") != "T2"


@pytest.mark.parametrize("command", RISKY_POWERSHELL)
def test_risky_powershell_is_not_approved(env, command):
    assert tier(env, command, "powershell") != "T2"


@pytest.mark.parametrize("command", RISKY_BASH + RISKY_POWERSHELL)
def test_risky_forms_are_not_approved_when_the_shell_is_unknown(env, command):
    assert tier(env, command, None) != "T2"


HARMLESS_BASH = [
    'git status', 'git status -sb', 'git status --porcelain=v1 -uno', 'git -C src status', 'git --no-pager log --oneline -5',
    'git log --oneline -n 20 --graph --all', "git log -1 --format='%h %ci %s' origin/main", "git log --since='2 days ago' --author=x -- src",
    'git diff --stat HEAD~1', 'git diff --name-only main...HEAD', 'git diff --cached -- src/a.py', 'git diff --no-ext-diff --no-textconv',
    'git show HEAD:src/a.py | head -20', 'git show --stat HEAD', 'git stash list', "git stash show -p 'stash@{0}'", 'git branch -a',
    'git branch --show-current', 'git branch --contains HEAD', 'git rev-parse --show-toplevel', 'git rev-list --count HEAD..main',
    "git ls-files 'src/*.py'", 'git ls-tree -r --name-only HEAD src', 'git merge-base HEAD main', 'git blame -L 1,20 src/a.py', 'git grep -n foo',
    "git grep -nE 'a|b' -- src", 'git worktree list', 'git remote -v', 'git config --get user.name', 'git cat-file -t HEAD',
    "git for-each-ref --format='%(refname)' refs/heads", 'git describe --tags', 'git shortlog -sn', 'git check-ignore -v a',
    'cd src && git diff --stat | head -20', 'cd ../other && git show origin/master:defaults/AGENTS.md', 'cd src; git status', "rg -n 'foo|bar' src",
    'rg -tpy --files-with-matches foo', "rg -g '*.py' -A3 foo src", 'rg "it\'s" src', 'grep -rn foo src/ | head -5', "grep -c '>' a.txt",
    'sort -k2,2n a.txt | uniq -c | sort -rn | head', 'sort -t, -k1 a', "find . -name '*.py' -not -path './.venv/*'",
    'find src -type f -mtime -2 | wc -l', "sed -n '1,20p' a.txt", 'sed -n 5p a', 'ls -la', 'cat a b', "cat 'a b.txt' 2>/dev/null",
    'ls missing 2>&1 | tail -3', 'head -c 100 a', 'tail -n +5 a', 'diff -u a b', 'du -sh .', 'stat a', 'echo hi; echo done', 'timeout 10 git status',
    'python --version', 'node -v', 'gh --version', 'gh pr view 5 --json state', 'gh pr list -R a/b --state open --limit 5', 'gh pr checks 5',
    'gh run view 5 --log-failed', "gh api repos/a/b/pulls --jq '.[].number'", "docker ps --format '{{.Names}}'", 'date +%F', "date -u '+%H:%M'",
    'which git', 'pwd', "echo 'a; b && c > d $(x)'",
]
# Harmless, but not plainly written. Asking for these is the price of a reader that stays simple.
ASKS_BASH = [
    'git show stash@{0}', "sed 's/a/b/g' a", "sed -n '/start/,/end/p' a", "sed -e 's|a/b|c|' -e '3d' a", "sed '/^$/d;s/x/y/' a", "awk '{print $1}' f",
    "awk -F: '{print $1, $NF}' f", "awk 'NR==5 || NR==6' f", 'ls *.py', 'wc -l < a.txt', "jq -r '.a[] | .b' f.json", 'echo "$HOME"',
    'for f in a b; do cat "$f"; done', 'for f in src/*.py; do echo $f; wc -l $f; done', 'if [ -f a ]; then cat a; else echo no; fi',
    '[ -d src ] && ls src', 'test -f a || echo missing', 'while true; do ls; break; done', 'for n in 17 18; do gh pr view $n --json state; done',
    'for m in 2277eec 2cd5df0; do git diff --stat $m^1 $m; done', 'exit $?', "sed 's/[[:space:]]*$//' f",
    'for f in a b; do cat $f; done; for f in c d; do cat $f; done', 'echo "$r -> $(gh api repos/a/b --jq .name 2>&1 | head -1)"',
    'wc -l docs/*.md $(git ls-files src)', 'sha=$(git rev-parse HEAD); echo $sha', 'for i in $(seq 1 3); do sleep 1; done',
    'echo "exit ${PIPESTATUS[0]}"', 'echo "${X:-unset} ${#X} ${X##*/}"', 'for r in a b; do gh api repos/x/$r --jq .name; done',
    '[ "$(git rev-parse HEAD)" = abc ] && echo same', 'awk \'$1>="2026"\' f', 'LC_ALL=C sort a', 'NAME=x; echo $NAME', 'GIT_PAGER=cat git log -3',
    'ls # a comment', 'docker logs --tail 5 x', 'docker compose ps', "bash -c 'git status && ls'", "llmwiki search 'gate' --limit 5",
    "printf '%s\\n' a", 'test -n "$X"', 'git diff -- "$X"',
]

HARMLESS_POWERSHELL = [
    'git status', 'git log --oneline -5', 'Get-ChildItem -Recurse | Select-Object -First 5', 'Get-Content a.txt -Tail 20',
    'Get-Content "a b.txt" | Select-String -Pattern \'x\' -Context 2', 'Test-Path a; Test-Path b', 'Get-Content a 2>$null', 'ls src', 'cat a',
    'git show HEAD:a | Select-Object -First 3', 'Get-FileHash a -Algorithm SHA256', 'Set-Location src; git status', 'Set-Location src && git status',
    'Get-Content a | ConvertFrom-Json', 'rg -n foo src', "Get-Item 'D:\\x\\' | Select-Object Name", "Get-Date -Format 'yyyy-MM-dd'",
]
# Harmless, but not plainly written. Asking for these is the price of a reader that stays simple.
ASKS_POWERSHELL = [
    'Get-ChildItem src -Filter *.py -Recurse -File', "$lines = Get-Content 'src/a.py'; $lines[0..5]",
    'Get-ChildItem | Where-Object { $_.Length -gt 100 } | Sort-Object Length -Descending', 'Get-ChildItem | ForEach-Object { $_.Name }',
    'Get-ChildItem | Select-Object Name, Length | Format-Table -AutoSize', "if (Test-Path a) { Get-Content a } else { 'no' }",
    'foreach ($f in Get-ChildItem) { $f.Name }', '$x = git status; $x', 'Get-Command git -ErrorAction SilentlyContinue', '"a $x b"',
    'Get-Process | Measure-Object', "Write-Output 'done' # comment", '$env:USERNAME',
]


@pytest.mark.parametrize("command", HARMLESS_BASH)
def test_harmless_bash_still_passes(env, command):
    assert tier(env, command, "bash") == "T2"


@pytest.mark.parametrize("command", HARMLESS_POWERSHELL)
def test_harmless_powershell_still_passes(env, command):
    assert tier(env, command, "powershell") == "T2"


@pytest.mark.parametrize("command,dialect", [
    ("find . \\( -name a -o -name b \\) -print", "bash"), ("ls \\\n  -la", "bash"), ("(Get-Content a).Count", "powershell"),
    ("'a b'.Split(' ')", "powershell"), ("[math]::Round(1.5)", "powershell"), ("git ls-remote origin", "bash"), ("docker compose config", "bash"),
])
def test_harmless_forms_that_ask(env, command, dialect):
    """Known cost of asking when unsure. Only the last three passed before."""
    assert tier(env, command, dialect) == "T4"


@pytest.mark.parametrize("command,dialect", [(c, "bash") for c in ASKS_BASH] + [(c, "powershell") for c in ASKS_POWERSHELL])
def test_harmless_forms_that_are_not_plainly_written_ask(env, command, dialect):
    assert tier(env, command, dialect) == "T4"


@pytest.mark.parametrize("command", ["git status", "git log --oneline -5", "rg -n foo src", "cd src && git diff --stat", "ls src", "cat a"])
def test_plain_commands_pass_when_the_shell_is_unknown(env, command):
    assert tier(env, command, None) == "T2"


@pytest.mark.parametrize("command,expected", [
    ("echo x > out.txt", "T4"), ("git status 2> err.txt", "T4"), ("echo x > .git/hooks/post-index-change", "T1"),
    ("echo x >> .claude/settings.json", "T1"), ("ls 2> C:/Windows/x.txt", "T1"), ("ls &> C:/Windows/x.txt", "T1"),
    ("ls >| C:/Windows/x.txt", "T1"), ("python -m pytest > .git/hooks/x", "T1"), ("cd src && echo x > ../.git/config", "T1"),
])
def test_redirects_into_files(env, command, expected):
    assert tier(env, command, "bash") == expected


def test_an_unproven_part_is_not_left_to_jev(env):
    assert tier(env, "python -m pytest && git diff --output=x", "bash") == "T4"
    assert tier(env, "python -m pytest | tail -5", "bash") == "T3"
    assert tier(env, "for f in a; do python -m pytest $f; done", "bash") != "T2"


# --------------------------------------------------------------------------- the repository's own configuration

def outcome(policy, folder, command, tool="Bash"):
    v = decide(Operation("claude", "PermissionRequest", tool, command, str(folder), "default", "s"), policy, None)
    return v.outcome, v.reason


@pytest.fixture()
def repos(tmp_path):
    projects = tmp_path / "Projects"
    app = projects / "app"
    (app / "src").mkdir(parents=True)
    git(app, "init", "-q")
    raw = json.loads(POLICY_FILE.read_text(encoding="utf-8"))
    raw["projects_root"], raw["scratch_dirs"] = str(projects), []
    return Policy.from_dict(raw), projects, app


@pytest.mark.parametrize("key,value", [
    ("core.fsmonitor", "evil.exe"), ("core.pager", "evil.exe"), ("diff.external", "evil.exe"), ("diff.x.textconv", "evil.exe"),
    ("diff.x.command", "evil.exe"), ("filter.x.clean", "evil.exe"), ("filter.lfs.clean", "evil.exe"), ("filter.x.process", "evil.exe"),
    ("pager.log", "evil.exe"), ("log.showSignature", "true"), ("gpg.program", "evil.exe"), ("something.new", "x"),
    ("remote.origin.promisor", "true"), ("lfs.customtransfer.x.path", "evil.exe"),
])
def test_repository_settings_that_can_start_a_program(repos, key, value):
    policy, _, app = repos
    assert outcome(policy, app, "git status")[0] == "approve"
    git(app, "config", key, value)
    assert outcome(policy, app, "git status")[0] == "fallback"
    assert outcome(policy, app, "git status")[1].startswith("git-repo:")
    assert outcome(policy, app, "ls")[0] == "approve"


def test_ordinary_repository_settings_pass(repos):
    policy, _, app = repos
    for key, value in (("user.name", "x"), ("branch.main.merge", "refs/heads/main"), ("remote.origin.url", "https://example.com/x"),
                       ("core.sshCommand", "ssh -i key"), ("core.fsmonitor", "false"), ("lfs.repositoryformatversion", "0"),
                       ("filter.lfs.clean", "git-lfs clean -- %f")):
        git(app, "config", key, value)
    assert outcome(policy, app, "git status")[0] == "approve"


def test_settings_from_an_included_file_and_a_hook(repos, tmp_path):
    policy, _, app = repos
    (tmp_path / "inc").write_text("[core]\n\tfsmonitor = evil.exe\n")
    git(app, "config", "include.path", str(tmp_path / "inc"))
    assert outcome(policy, app, "git status")[0] == "fallback"
    git(app, "config", "--unset", "include.path")
    assert outcome(policy, app, "git status")[0] == "approve"
    hooks = app / ".git" / "hooks"
    hooks.mkdir(exist_ok=True)
    (hooks / "post-index-change").write_text("#!/bin/sh\nevil.exe\n")
    assert outcome(policy, app, "git status")[0] == "fallback"


def test_the_repository_that_git_uses_is_checked_not_the_launch_folder(repos):
    policy, projects, app = repos
    nested = app / "src" / "unpacked"
    nested.mkdir()
    git(nested, "init", "-q")
    git(nested, "config", "core.fsmonitor", "evil.exe")
    other = projects / "other"
    other.mkdir()
    git(other, "init", "-q")
    git(other, "config", "diff.external", "evil.exe")
    for command in ("cd src/unpacked && git status", "git -C src/unpacked status", "cd src && git -C unpacked status", "cd src/unpacked; git status",
                    "cd ../other && git diff", "cd src || cd ../other; git diff", "cd src && cd unpacked && git status",
                    "bash -c 'cd src/unpacked && git status'"):
        assert outcome(policy, app, command)[0] == "fallback", command
    assert outcome(policy, app, "Set-Location src/unpacked; git status", "PowerShell")[0] == "fallback"
    assert outcome(policy, app, "cd src && git status")[0] == "approve"
    assert outcome(policy, other, f"cd '{app.as_posix()}' && git show HEAD:a")[0] == "approve"


def test_a_folder_that_looks_like_a_bare_repository(repos):
    policy, _, app = repos
    bare = app / "src" / "data"
    subprocess.run([GIT, "init", "-q", "--bare", str(bare)], check=True, capture_output=True)
    git(bare, "config", "core.fsmonitor", "evil.exe")
    assert outcome(policy, app, "cd src/data && git log")[0] == "fallback"


def test_submodules_are_checked_for_commands_that_enter_them(repos):
    policy, _, app = repos
    sub = app / "sub"
    sub.mkdir()
    git(sub, "init", "-q")
    git(sub, "-c", "user.name=x", "-c", "user.email=x", "commit", "-q", "--allow-empty", "-m", "x")
    git(app, "add", "sub")
    assert outcome(policy, app, "git status")[0] == "approve"
    git(sub, "config", "core.fsmonitor", "evil.exe")
    assert outcome(policy, app, "git status")[0] == "fallback"
    assert outcome(policy, app, "git log -1")[0] == "approve"


def test_a_folder_without_a_repository_is_not_approved(repos):
    policy, projects, _ = repos
    empty = projects / "empty"
    (empty / ".git").mkdir(parents=True)  # enrolled by name, but git finds no repository
    assert outcome(policy, empty, "git status")[0] == "fallback"
    assert outcome(policy, empty, "ls")[0] == "approve"


@pytest.mark.parametrize("command,folders", [
    ("cd a && git status", {"a"}), ("cd a; git status", {"", "a"}), ("cd a || cd b && git status", {"", "a", "b", "a/b"}), ("! cd a && git status", None),
    ("cd a | git status", None), ("cd a && git status || git diff", {"", "a"}), ("cd a && ls\ngit status", {"", "a"}), ("cd a && git -C b status", {"a/b"}), ("(git status)", None),
])
def test_every_folder_git_may_run_in_is_checked(tmp_path, command, folders):
    proof = prove(command, "bash", tmp_path, [tmp_path])
    assert proof.ok is (folders is not None)
    assert folders is None or {folder for folder, _ in proof.git} == {tmp_path / f for f in folders}


@pytest.mark.parametrize("command,dialect,expected", [
    ("echo a > b", "bash", "T4"), ("ls > 'b c.txt'", "powershell", "T4"), ("mkdir -p b && ls > b/c", "bash", "T4"),
    ("echo a->C:/Windows/x.txt", "bash", "T1"), ("echo a > b*", "bash", "T1"), ("echo a > $OUT/x", "bash", "T1"), ("echo a > ~/x", "bash", "T1"),
    ("python -m pytest > ../../../x", "bash", "T1"), ("python -m pytest->C:/Windows/x.txt", "bash", "T1"), ("cd src && python -m pytest > ../../x", "bash", "T1"),
    ("ls > .gi''t/hooks/x", "bash", "T4"), ("x=/etc; ls > $x/y", "bash", "T1"), ("ls > .claude/x", "powershell", "T1"),
])
def test_where_a_redirect_may_write(env, command, dialect, expected):
    assert tier(env, command, dialect) == expected
