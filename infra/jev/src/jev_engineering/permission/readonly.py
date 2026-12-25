"""Proof that a command only reads. The single way into tier T2.

The policy's T2 patterns look at how a segment starts. That is not enough: an option, a variable, a quote or a
shell keyword can still write a file or start a program (``git diff --output=F``, ``if evil.exe``).
So a T2 candidate must also be read completely here.

``read`` accepts only plainly written commands: bare words and whole quoted words with a space between them, joined
by ``&&``, ``||``, ``;``, ``|`` or a line break. It doesn't interpret variables, substitutions, assignments, loops,
glued quotes, comments or redirects into files. Those raise ``Unproven``, and the user is asked.

Rules for changes:

- Don't teach ``read`` more syntax. Three versions that did were rejected, because the shell disagreed somewhere.
  ``tests/test_permission_shells.py`` compares ``read`` with the real shells; every accepted form must be covered there.
- Add what is allowed, never what is forbidden. Git and GNU tools accept shortened and grouped options.
- When the shell is unknown, the command must be proven for Bash and for PowerShell.
"""

from __future__ import annotations

import fnmatch
import os
import re
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path

from ..policy import screen


class Unproven(Exception):
    """The command isn't proven to only read."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason[:80]


@dataclass
class Proof:
    ok: bool
    reason: str = ""
    git: list[tuple[Path | None, str]] = field(default_factory=list)  # (folder, subcommand) of each git call


@dataclass
class Word:
    text: str           # exactly what the program receives, or a wildcard behind a folder ("src/*.py")
    glob: bool = False
    home: bool = False  # "~/" without quotes, which Bash replaces


@dataclass
class Command:
    words: list[Word]
    before: str = ""    # the separator on each side: "", ";", "&&", "||" or "|"
    after: str = ""

    @property
    def name(self) -> str:
        return self.words[0].text


# --------------------------------------------------------------------------- reading

SEPARATOR = re.compile(r"[ \t]*(\r?\n|&&|\|\||;|\|)[ \t\r\n]*")
SPACE = re.compile(r"[ \t]+")
_END = r"(?=[ \t\r\n;|]|&&|$)"
_SINGLE = r"'(?P<single>[^'\x00-\x1f\x7f-\x9f]*)'"
# Bash: a backslash in double quotes counts only before " $ ` and itself.
BASH_WORD = re.compile(
    rf"""(?:(?P<bare>[A-Za-z0-9_./:=@%+,^-][A-Za-z0-9_./:=@%+,~^-]*|~/[A-Za-z0-9_./-]*)|(?P<glob>[A-Za-z0-9_.][A-Za-z0-9_./-]*/[A-Za-z0-9_./*-]*)|
    (?P<option>--[a-z][a-z-]*=)?(?:{_SINGLE}|"(?P<double>(?:[^"$`\\\x00-\x1f\x7f-\x9f]|\\[^\x00-\x1f\x7f-\x9f])*)")){_END}""", re.X)
# PowerShell cuts "-a.b" in two, so an option with one dash is letters or digits only. "--%" ends normal reading.
POWERSHELL_WORD = re.compile(
    rf"""(?:(?P<bare>--(?!%)[A-Za-z0-9_./:\\=%+^-]*|-(?:[A-Za-z]+|[0-9]+)|[A-Za-z0-9_./:\\=%+^][A-Za-z0-9_./:\\=%+^~-]*)|
    '(?P<single>[^'"\x00-\x1f\x7f-\uffff]*)'|"(?P<double>[^"$`\x00-\x1f\x7f-\uffff]*)"){_END}""", re.X)
SILENCE = {"bash": re.compile(rf"(?:2>&1|[12]?>[ ]?/dev/null|&>[ ]?/dev/null){_END}"), "powershell": re.compile(rf"(?:2>&1|2>\$null){_END}")}


def read(command: str, dialect: str) -> list[Command]:
    """Cut a plainly written command into words, exactly as the shell does, or raise ``Unproven``."""
    if dialect not in SILENCE:
        raise Unproven(f"shell:{dialect}")
    if dialect == "bash" and "\r" in command:
        raise Unproven("carriage-return")  # part of the word for Bash
    if any(ord(c) > 0xffff for c in command) and dialect == "powershell":
        raise Unproven("character")
    word = BASH_WORD if dialect == "bash" else POWERSHELL_WORD
    text = command.strip(" \t\r\n" if dialect == "powershell" else " \t\n")
    commands: list[Command] = []
    words: list[Word] = []
    before, silenced, i = "", False, 0
    while i < len(text):
        if m := SEPARATOR.match(text, i):
            if not words:
                raise Unproven("empty-command")
            after = m.group(1) if m.group(1).strip() else ";"
            commands.append(Command(words, before, after))
            words, before, silenced, i = [], after, False, m.end()
            continue
        if words:
            m = SPACE.match(text, i)
            if not m:
                raise Unproven("syntax")
            i = m.end()
            if SEPARATOR.match(text, i):
                continue
            if (m := SILENCE[dialect].match(text, i)) and not (silenced and dialect == "powershell"):  # an error there
                silenced, i = True, m.end()
                continue
            if silenced:
                raise Unproven("word-after-redirect")
        m = word.match(text, i)
        if not m:
            raise Unproven(f"syntax:{_shape(text[i:i + 80])}")
        words.append(_word(m, dialect, first=not words))
        i = m.end()
    if words:
        commands.append(Command(words, before))
    elif before != ";":
        raise Unproven("empty-command")
    return commands


def _word(m: re.Match[str], dialect: str, first: bool) -> Word:
    parts = m.groupdict()
    if first and not (parts["bare"] and re.fullmatch(r"[A-Za-z][\w-]*", parts["bare"])):
        raise Unproven("command-name")
    if parts["bare"] is not None:
        if re.search(r"[=:]~", parts["bare"]):
            raise Unproven("syntax:tilde")  # Bash puts the home folder there
        return Word(parts["bare"], home=parts["bare"].startswith("~/"))
    if parts.get("glob") is not None:
        if ".." in parts["glob"] or any(name.startswith(".") and "*" in name for name in parts["glob"].split("/")):
            raise Unproven("syntax:wildcard")  # ".*" also stands for "..", so it could reach any folder, such as /proc
        return Word(parts["glob"], glob=True)
    text = parts["single"]
    if text is None:
        text = parts["double"]
        if dialect == "bash":
            text = re.sub(r"\\([\"$`\\])", r"\1", text)
    return Word((parts.get("option") or "") + text)


def _shape(rest: str) -> str:
    """What stopped the reader, for the log. Never the text itself."""
    start = re.split(r"[ \t\r\n;|]", rest, maxsplit=1)[0]
    for name, pattern in (("substitution", r"\$\(|`"), ("variable", r"\$"), ("redirect", r"[<>]"), ("comment", r"^#"), ("background", r"^&"),
                          ("wildcard", r"[*?\[]"), ("brackets", r"[(){}\]]"), ("quotes", r"['\"]"), ("backslash", r"\\")):
        if re.search(pattern, start):
            return name
    return "character"


# --------------------------------------------------------------------------- paths and secrets

# The policy looks for secret files in the command as written. These cover quotes, wildcards and values glued to an option.
SECRET_FILES = (".env", ".env.local", ".git-credentials", ".netrc", ".npmrc", "id_ecdsa", "secrets.json", ".credentials.json", "credentials", "id_rsa",
                "id_ed25519", "auth.json", "oauth_creds.json", "server.pem", "server.key")
SECRET_FOLDERS = re.compile(r"(?:^|[\\/])\.(?:ssh|gnupg|aws|azure|kube)(?:[\\/]|$)", re.I)
SECRET_FILE = re.compile(r"\.env(?:\..*)?|secrets?\.json|\.credentials\.json|\.git-credentials|[._]netrc|\.npmrc|\.pypirc|id_(?:rsa|dsa|ecdsa|ed25519)|"
                         r"hosts\.yml|auth\.json|oauth_creds\.json|\w[\w.-]*\.(?:pem|key|p12|pfx)", re.I)
READS_ENVIRONMENT = re.compile(r"\benv\b", re.I)  # in a jq program
# A file in one of these folders can start programs or change what an agent may do.
PROTECTED = re.compile(r"(?:^|[\\/])(?:\.git|\.claude|\.codex|\.cursor|\.gemini|\.grok|\.agents?|\.husky|\.vscode)(?:[\\/]|$)", re.I)

# A share (//host/x), also behind an option letter, "=", ":" or a space. Web addresses are checked where a command takes them.
SHARE = re.compile(r"(?:^|[\s=,;:|('\"])[\\/]{2}|^-[^\\/]*[\\/]{2}")
WEB_ADDRESS = re.compile(r"https://github\.com/[\w./#-]+")


def _check_path(word: Word) -> None:
    """Any word can be a path. Refuse shares, devices and the environment of processes, before a command looks at its words."""
    if WEB_ADDRESS.fullmatch(word.text):
        return
    if SHARE.search(word.text) or "??" in word.text and re.search(r"[\\/]\?\?", word.text):
        raise Unproven("network-path")
    parts = re.split(r"[\\/=]+", word.text.lower())
    leaves = re.match(r"(?:-[^\\/]*)?[\\/]", word.text) or ".." in parts  # not surely below the current folder
    if "proc" in parts[0 if word.glob else 1:] or leaves and "dev" in parts and not word.text.endswith("/dev/null"):
        raise Unproven("device-path")


def _check_secret(word: Word) -> None:
    text = word.text
    names = re.split(r"[\\/:=]", text)
    if text.startswith("-") and not text.startswith("--"):  # -f.netrc, -rf.netrc
        names += [names[0][i:] for i in range(1, len(names[0]))]
    if screen(text.replace(":", " "))["reason"] == "sensitive_path_or_secret" or SECRET_FOLDERS.search(text) or any(map(SECRET_FILE.fullmatch, names)):
        raise Unproven("secret-file")
    # A wildcard without a fixed part ("docs/*") names nothing secret on purpose.
    for pattern in re.split(r"[\\/:]", text.lower()) if "*" in text or "?" in text or "[" in text else ():
        pattern = re.sub(r"\[[^\]]*\]?", "?", pattern)
        if re.search(r"[*?]", pattern) and re.search(r"^\.|\w", pattern) and any(
                fnmatch.fnmatchcase(name, pattern) for name in (*SECRET_FILES, ".ssh", ".gnupg", ".aws", ".azure", ".kube")):
            raise Unproven("secret-file")


# --------------------------------------------------------------------------- options

@dataclass
class Options:
    """Allowed options, exact and case-sensitive. ``flags``/``values`` are single letters."""

    flags: str = ""
    values: str = ""
    long: str = ""             # long options without a value, or with one after "="
    long_values: str = ""      # long options that take the next word, or a value after "="
    words: str = ""            # complete words, such as "-sb"
    number: bool = False       # -5
    grouped: bool = True       # -abc means -a -b -c
    glued: bool = True         # -L5 means -L 5
    positional: int | None = None
    first: str = ""            # the first word must be one of these, before any option or "--"
    check: Callable[[list[str], list[tuple[str, str]]], None] | None = None

    def read(self, args: list[Word]) -> None:
        if self.first and (not args or args[0].text not in self.first.split()):
            raise Unproven("subcommand")
        long, long_values, words = self.long.split(), self.long_values.split(), self.words.split()
        rest: list[str] = []
        used: list[tuple[str, str]] = []
        i = 0

        def following(option: str) -> str:
            nonlocal i
            i += 1
            # Some options take a value only after "=". Then the next word is an option of its own (--pretty --output=F).
            if i >= len(args) or args[i].glob or args[i].text.startswith("-"):
                raise Unproven(f"option-value:{option}")
            return args[i].text

        while i < len(args):
            text = args[i].text
            if text == "--":
                rest += [a.text for a in args[i + 1:]]
                # If the option before "--" takes a value after all, the program still reads options here.
                if any(a.text.startswith("-") for a in args[i + 1:]):
                    raise Unproven("option-after--")
                break
            if not text.startswith("-") or text == "-":
                rest.append(text)
            elif text in words:
                used.append((text, ""))
            elif self.number and re.fullmatch(r"-\d+", text):
                pass
            elif text.startswith("--"):
                name, eq, value = text[2:].partition("=")
                if name in long_values:
                    used.append((name, value if eq else following(name)))
                elif name in long:
                    used.append((name, value))
                else:
                    raise Unproven(f"option:--{name}")
            else:
                j = 1
                while j < len(text):
                    letter = text[j]
                    if letter in self.values:
                        if len(text) > 2 and not self.glued:
                            raise Unproven(f"option-value:{letter}")
                        used.append((letter, text[j + 1:] or following(letter)))
                        break
                    if letter not in self.flags or (not self.grouped and len(text) > 2):
                        raise Unproven(f"option:-{letter}")
                    used.append((letter, ""))
                    j += 1
            i += 1
        if self.positional is not None and (len(rest) > self.positional or any(a.glob for a in args)):
            raise Unproven("too-many-arguments")
        if self.check:
            self.check(rest, used)


# --------------------------------------------------------------------------- git

LOG_OPTIONS = (
    "stat numstat shortstat dirstat summary name-only name-status patch no-patch raw oneline graph all branches remotes tags decorate "
    "no-decorate abbrev-commit no-abbrev-commit abbrev reverse first-parent merges no-merges follow cached staged word-diff color "
    "no-color ignore-all-space ignore-space-change ignore-space-at-eol ignore-blank-lines ignore-cr-at-eol find-renames find-copies "
    "no-renames no-ext-diff no-textconv minimal patience histogram merge-base no-index exit-code quiet check function-context "
    "full-index binary topo-order date-order author-date-order left-right left-only right-only cherry-pick cherry-mark boundary "
    "simplify-by-decoration full-history ancestry-path source text root cc pickaxe-regex pickaxe-all invert-grep "
    "regexp-ignore-case all-match fixed-strings extended-regexp perl-regexp relative walk-reflogs count objects parents children "
    "full-diff no-prefix notes no-notes")
LOG_VALUES = ("format pretty date since until after before author committer grep max-count skip unified diff-filter diff-algorithm "
              "inter-hunk-context max-parents min-parents glob exclude encoding ignore-submodules")


def _no_signature(_rest: list[str], used: list[tuple[str, str]]) -> None:
    for name, value in used:
        if name in ("format", "pretty", "sort") and re.search(r"%[^A-Za-z]{0,3}G|signature", value):  # %G?, %+G?, % GS
            raise Unproven("format-runs-gpg")


def _log(**extra: str) -> Options:
    return Options(flags="psuwbzRacmigEFPq" + extra.get("flags", ""), values="nSGLUMC", long=LOG_OPTIONS + " " + extra.get("long", ""),
                   long_values=LOG_VALUES, words="-M -C -sn -sne -ns " + extra.get("words", ""), number=True, grouped=False, check=_no_signature)


def _branch(rest: list[str], used: list[tuple[str, str]]) -> None:
    lists = {"list", "contains", "no-contains", "merged", "no-merged", "points-at"}
    if rest and not lists & {name for name, _ in used}:
        raise Unproven("git-branch-with-a-name")
    _no_signature(rest, used)


def _config(rest: list[str], used: list[tuple[str, str]]) -> None:
    names = {name for name, _ in used}
    if not ({"get", "get-all"} & names or ({"list", "l"} & names and not rest)):
        raise Unproven("git-config")


def _remote(rest: list[str], _used: list[tuple[str, str]]) -> None:
    if rest and not (rest[0] == "get-url" and len(rest) == 2):
        raise Unproven("git-remote")


_stash = _log()
_stash.first = "list show"
GIT = {
    "status": Options(flags="sbvz", long="short branch porcelain untracked-files ignored ignore-submodules show-stash ahead-behind no-ahead-behind "
                      "long no-renames renames", words="-u -uno -unormal -uall -sb -bs -sbuno"),
    "diff": _log(), "log": _log(), "show": _log(), "rev-list": _log(), "shortlog": _log(flags="ne", long="summary numbered email"), "stash": _stash,
    "branch": Options(flags="arv", long="all remotes verbose list show-current merged no-merged contains no-contains no-color ignore-case",
                      long_values="sort format points-at", words="-vv -av -avv -rv -ra", check=_branch),
    "rev-parse": Options(flags="q", long="verify quiet short abbrev-ref symbolic symbolic-full-name all branches tags remotes show-toplevel "
                         "show-prefix show-cdup show-superproject-working-tree git-dir absolute-git-dir git-common-dir is-inside-work-tree "
                         "is-inside-git-dir is-bare-repository is-shallow-repository show-object-format revs-only no-revs",
                         long_values="git-path path-format default prefix"),
    "ls-files": Options(flags="cdmoiskutvz", values="x", long="cached deleted modified others ignored stage unmerged killed exclude-standard "
                        "error-unmatch full-name eol abbrev directory no-empty-directory deduplicate", long_values="exclude format"),
    "ls-tree": Options(flags="drtlz", long="long name-only name-status object-only full-name full-tree abbrev", long_values="format"),
    "merge-base": Options(flags="a", long="all octopus independent is-ancestor fork-point"),
    "describe": Options(long="all tags contains always long exact-match dirty broken first-parent", long_values="abbrev candidates match exclude"),
    "blame": Options(flags="wbcfnsletp", values="LMC", long="porcelain line-porcelain show-name show-number show-email root", number=False,
                     long_values="since date abbrev ignore-rev", words="-M -C"),
    "grep": Options(flags="niIlLcwvEFPGohHqpWa", values="eABCm", number=True, long="line-number ignore-case files-with-matches name-only "
                    "files-without-match count word-regexp invert-match extended-regexp fixed-strings perl-regexp basic-regexp cached untracked "
                    "no-index all-match and or not heading break show-function function-context only-matching column full-name quiet no-color "
                    "color text", long_values="max-depth context after-context before-context threads max-count"),
    "check-ignore": Options(flags="qvnz", long="quiet verbose non-matching no-index"),
    "cat-file": Options(flags="tspe", long="batch batch-check batch-all-objects unordered follow-symlinks"),
    "for-each-ref": Options(long="ignore-case omit-empty merged no-merged contains no-contains", long_values="format sort count points-at exclude",
                            check=_no_signature),
    "name-rev": Options(long="tags all always name-only no-undefined", long_values="refs exclude"),
    "remote": Options(flags="v", long="verbose all push", check=_remote),
    "worktree": Options(flags="vz", long="porcelain verbose", positional=1, first="list"),
    "config": Options(flags="lz", long="list get get-all show-origin show-scope global local system worktree name-only null includes", positional=2,
                      check=_config),
}


def _git_target(args: list[Word]) -> tuple[list[Word], int]:
    """The ``-C`` folders and the position of the subcommand. Other options before it are refused."""
    targets: list[Word] = []
    i = 0
    while i < len(args) and args[i].text.startswith("-"):
        if args[i].text == "-C" and i + 1 < len(args):
            targets.append(args[i + 1])
            i += 1
        elif args[i].text not in ("--no-pager", "--no-optional-locks"):
            raise Unproven(f"git-option:{args[i].text.split('=')[0]}")
        i += 1
    if i >= len(args):
        raise Unproven("git-subcommand")
    return targets, i


def _git(args: list[Word]) -> None:
    _, i = _git_target(args)
    if args[i].text not in GIT:
        raise Unproven(f"git-{args[i].text}")
    GIT[args[i].text].read(args[i + 1:])


# --------------------------------------------------------------------------- other commands

SED_LINES = re.compile(r"(?:\d+|\$)(?:,(?:\d+|\$))?p(?:; ?(?:\d+|\$)(?:,(?:\d+|\$))?p)*")


def _sed(rest: list[str], used: list[tuple[str, str]]) -> None:
    if ("n", "") not in used or not rest or not SED_LINES.fullmatch(rest[0]):
        raise Unproven("sed")  # only: sed -n 1,20p file


FIND_TESTS = {"-empty", "-print", "-print0", "-ls", "-prune", "-not", "!", "-o", "-or", "-a", "-and", "(", ")", "-xdev", "-mount", "-quit",
              "-true", "-false", "-readable", "-writable", "-executable", "-follow", "-L", "-H", "-P", "-depth", "-daystart"}
FIND_VALUES = {"-name", "-iname", "-path", "-ipath", "-wholename", "-regex", "-iregex", "-type", "-size", "-mtime", "-mmin", "-atime", "-amin",
               "-ctime", "-cmin", "-newer", "-newermt", "-maxdepth", "-mindepth", "-perm", "-user", "-group", "-links", "-inum", "-samefile",
               "-printf", "-regextype", "-xtype", "-lname"}


def _find(args: list[Word]) -> None:
    i = 0
    while i < len(args):
        if args[i].text in FIND_VALUES:
            i += 1
            if i >= len(args) or args[i].glob:
                raise Unproven("find-value")
        elif args[i].text not in FIND_TESTS and args[i].text[:1] in ("", "-", "(", "!", ")", ","):
            raise Unproven(f"find:{args[i].text}")
        i += 1


def _netstat(_rest: list[str], used: list[tuple[str, str]]) -> None:
    if ("n", "") not in used:
        raise Unproven("netstat-looks-up-names")


def _date(rest: list[str], _used: list[tuple[str, str]]) -> None:
    if any(not word.startswith("+") for word in rest):
        raise Unproven("date-sets-the-clock")


GH_READ = {"pr": "view list diff checks status", "issue": "view list status", "run": "view list watch", "repo": "view", "release": "view list",
           "search": "code commits issues prs repos", "workflow": "view list", "label": "list", "project": "view list item-list field-list"}
GH = Options(flags="c", values="RqLsAlSHBjbaetu", grouped=False, glued=False, long="comments log log-failed name-only patch required exit-status watch fail-fast verbose draft "
             "closed archived include-prs merged compact", long_values="repo json jq template limit state author label search head base job workflow "
             "branch event status user commit interval attempt assignee app milestone mention owner format color order sort language "
             "created updated match extension filename visibility")


def _gh_values(rest: list[str], used: list[tuple[str, str]]) -> None:
    for name, value in used:
        if name in ("q", "jq") and READS_ENVIRONMENT.search(value):
            raise Unproven("prints-environment")
        if name in ("R", "repo") and not re.fullmatch(r"[\w.-]+/[\w.-]+", value):
            raise Unproven("gh-other-host")
    for word in rest:  # a number, name, owner/repo or github.com address
        if not WEB_ADDRESS.fullmatch(word) and not re.fullmatch(r"#?[\w.-]+(?:/[\w.-]+)?", word):
            raise Unproven("gh-other-host")


GH.check = _gh_values
# In a search, some of the flags above take a value. Every other word is part of the query.
GH_SEARCH = replace(GH, flags="", long="archived", long_values=GH.long_values + " comments closed merged",
                    check=lambda _rest, used: _gh_values([], used))


def _gh_api(rest: list[str], used: list[tuple[str, str]]) -> None:
    if len(rest) != 1 or not re.fullmatch(
            r"/?(?:repos|orgs|users|user|search|gists|issues|rate_limit|meta|notifications|licenses)(?:[/?][\w./?=&%:+,{}-]*)?", rest[0]):
        raise Unproven("gh-api")
    _gh_values([], used)


GH_API = Options(flags="i", values="q", grouped=False, glued=False, long="paginate slurp include", long_values="jq cache", check=_gh_api)


def _gh(args: list[Word]) -> None:
    words = [a.text for a in args[:2]]
    if words[:1] == ["api"]:
        GH_API.read(args[1:])
    elif len(words) == 2 and words[1] in GH_READ.get(words[0], "").split():
        (GH_SEARCH if words[0] == "search" else GH).read(args[2:])
    else:
        raise Unproven("gh")


# No option of these writes a file or starts a program, so any argument is fine.
FREE = {"ls", "cat", "head", "tail", "wc", "cut", "tr", "nl", "cmp", "stat", "du", "df", "which", "whoami", "pwd", "echo", "true", "false",
        "basename", "dirname", "realpath", "readlink", "sha256sum", "sha1sum", "md5sum", "column", "seq", "sleep", "grep", "egrep", "fgrep"}
OPTIONS = {
    "rg": Options(flags="iSsvwxclnNoFUHILaqupP0.", values="ABCegtTmMrfdjE", long="files files-with-matches files-without-match hidden no-ignore "
                  "no-ignore-vcs no-ignore-parent no-ignore-global line-number no-line-number heading no-heading count count-matches ignore-case "
                  "smart-case case-sensitive fixed-strings multiline multiline-dotall only-matching stats json vimgrep word-regexp line-regexp "
                  "invert-match pcre2 with-filename no-filename no-messages trim type-list passthru follow null text no-config column pretty "
                  "unrestricted quiet no-unicode crlf byte-offset one-file-system",
                  long_values="glob iglob type type-not max-count max-depth max-columns max-filesize context after-context before-context "
                  "color sort sortr replace encoding regexp file threads context-separator path-separator"),
    "sort": Options(flags="bdfghiMnRrVcCmsuz", values="ktS", long="numeric-sort reverse unique human-numeric-sort version-sort ignore-case "
                    "general-numeric-sort month-sort ignore-leading-blanks dictionary-order check merge stable zero-terminated",
                    long_values="key field-separator buffer-size"),
    "uniq": Options(flags="cdDiuz", values="fsw", long="count repeated all-repeated unique ignore-case zero-terminated", positional=1,
                    long_values="skip-fields skip-chars check-chars"),
    "diff": Options(flags="uqrsNwbBiaycpt", values="UCxW", long="brief unified recursive report-identical-files new-file ignore-all-space "
                    "ignore-space-change ignore-blank-lines ignore-case ignore-trailing-space text side-by-side suppress-common-lines "
                    "strip-trailing-cr color minimal", long_values="exclude label width"),
    "file": Options(flags="biLs", long="brief mime mime-type mime-encoding dereference"),
    "tree": Options(flags="adfishDCFpugJXA", values="LIP", long="noreport dirsfirst gitignore prune du"),
    "hostname": Options(positional=0), "netstat": Options(flags="ano", positional=0, check=_netstat),
    "date": Options(flags="uRI", values="dr", long="utc universal iso-8601 rfc-3339 rfc-email", long_values="date reference", words="-Iseconds -Idate",
                    check=_date),
    "docker": Options(flags="aqsl", values="fn", long="all quiet size latest no-trunc digests", long_values="format filter last", first="ps images"),
    "sed": Options(flags="nE", check=_sed),
}
CHECKS: dict[str, Callable[[list[Word]], None]] = {"git": _git, "gh": _gh, "find": _find}
# Tools that take their version or start file from the project (cargo, yarn, dotnet, go, pytest, npm, npx) can run its files: not listed.
# Only words that the tool itself knows: "python version" runs a file, and "python -v" runs what it reads from a pipe.
VERSION_TOOLS = {name: {"--version", "--help", *extra.split()} for name, extra in {
    "python": "-V -h", "python3": "-V -h", "py": "-V -h", "node": "-v -h", "uv": "-V -h", "java": "-version",
    "pwsh": "-v -h", "git": "version -v -h", "gh": "version -h", "docker": "version -v -h", "codex": "-V -h", "claude": "-v -h", "agy": "",
    "grok": "-V -h", "rg": "-V -h", "jq": "-V -h", "ruff": "-V -h", "bash": ""}.items()}

NO_CONTENT = {"ls", "echo", "stat", "du", "find", "which"}  # these show no file content

# PowerShell: these programs, and cmdlets with written-out parameters. Elsewhere its aliases replace programs such as sort and diff.
PS_PROGRAMS = {"git", "gh", "rg"}
PS_ALIASES = {"ls": "get-childitem", "dir": "get-childitem", "gci": "get-childitem", "cat": "get-content", "type": "get-content",
              "gc": "get-content", "echo": "write-output", "pwd": "get-location", "select": "select-object", "sls": "select-string",
              "measure": "measure-object", "ft": "format-table", "fl": "format-list", "sleep": "start-sleep"}
PS_CMDLETS = {name: {"-" + p for p in parameters.split()} for name, parameters in {
    "get-content": "path literalpath tail head totalcount raw encoding",
    "get-childitem": "path literalpath filter include exclude recurse depth force name file directory",
    "get-item": "path literalpath force", "get-location": "", "get-date": "format uformat date", "get-filehash": "path literalpath algorithm",
    "test-path": "path literalpath pathtype", "resolve-path": "path literalpath relative", "split-path": "path literalpath parent leaf",
    "select-string": "path literalpath pattern simplematch allmatches list context notmatch quiet casesensitive",
    "select-object": "property expandproperty first last skip unique index", "sort-object": "property descending unique casesensitive",
    "measure-object": "property line word character sum average maximum minimum", "format-table": "property autosize wrap hidetableheaders",
    "format-list": "property", "out-string": "width stream", "convertfrom-json": "", "write-output": "", "start-sleep": "seconds milliseconds",
}.items()}


def _cmdlet(name: str, args: list[Word]) -> None:
    for i, arg in enumerate(args):
        text = arg.text.lower()
        if name != "get-date" and ":" in re.sub(r"^[a-z]:[\\/]", "", text) or "environment" in text or text.startswith("~"):
            raise Unproven("provider-path")  # such as env: and variable:, which hold tokens
        if text.startswith("-") and not re.fullmatch(r"-\d+", text) and text not in PS_CMDLETS[name]:
            if text != "-erroraction" or [a.text.lower() for a in args[i + 1:i + 2]] not in (["silentlycontinue"], ["ignore"], ["stop"]):
                raise Unproven(f"parameter:{text}")


# Git for Windows expands these itself when PowerShell starts one of its programs.
EXPANDED_AGAIN = re.compile(r"[\"'*?\[\](){}]|^[@~]|^$|\\$")


def _check(command: Command, dialect: str) -> None:
    """Raise unless this command only reads. ``cd`` is judged by its folder, in ``_folders``."""
    name, args = command.name, command.words[1:]
    if dialect == "powershell":
        name = PS_ALIASES.get(name.lower(), name.lower())
    for word in args:
        _check_path(word)
        if dialect == "powershell" or name not in NO_CONTENT:  # in PowerShell, the next command can read a listed file
            _check_secret(word)
    if name in FOLDER_COMMANDS:
        return
    if dialect == "powershell" and name in PS_CMDLETS:
        _cmdlet(name, args)
        return
    if dialect == "powershell":
        if command.name not in PS_PROGRAMS:
            raise Unproven(f"command:{name}")
        if any(EXPANDED_AGAIN.search(word.text) for word in args):
            raise Unproven("argument-quoting")
    if name in VERSION_TOOLS and len(args) == 1 and args[0].text in VERSION_TOOLS[name]:
        return
    if name == "timeout" and len(args) > 1 and re.fullmatch(r"\d+[smh]?", args[0].text):
        if args[1].text not in ("git", "gh", "rg", "ls", "cat", "grep", "find"):
            raise Unproven("timeout")
        _check(Command(args[1:]), dialect)
    elif name in FREE:
        return
    elif name in OPTIONS:
        OPTIONS[name].read(args)
    elif name in CHECKS:
        CHECKS[name](args)
    else:
        raise Unproven(f"command:{name}")


# --------------------------------------------------------------------------- where git runs

FOLDER_COMMANDS = {"cd", "set-location"}
# Also inside another word, such as a script text.
GIT_WORD = re.compile(r"(?<![\w.-])git(?:\.(?:exe|cmd|bat|com))?(?![\w.-])", re.I)


# One folder name. Spaces at the ends, quotes and a last dot would be read differently by Windows, git or this check.
FOLDER = r"[\w.+@=,-](?:[\w .+@=,-]*[\w+@=,-])?"
FOLDER_PATH = {
    "bash": re.compile(rf"(?:[A-Za-z]:[\\/]|~/|/)?{FOLDER}(?:[\\/]{FOLDER})*[\\/]?|\.\.?(?:/\.\.)*(?:/{FOLDER})*/?"),
    "powershell": re.compile(rf"(?:[A-Za-z]:[\\/])?{FOLDER}(?:[\\/]{FOLDER})*[\\/]?|\.\.?(?:[\\/]\.\.)*(?:[\\/]{FOLDER})*[\\/]?"),
}


def _folders(commands: list[Command], cwd: Path | None, roots: list[Path], container: bool, dialect: str) -> list[tuple[Command, set[Path | None]]]:
    """Every folder each command may run in. A ``cd`` may fail, so only ``cd x && command`` is sure to have left the old one."""
    from .grammar import _resolve_target, is_within

    def move(base: set[Path | None], word: Word) -> set[Path | None]:
        if container:
            return {None}
        target = word.text
        names = re.split(r"[\\/]", target)
        up = ".." in names
        if word.glob or target in ("+", "-") or target.startswith("~") != word.home or not FOLDER_PATH[dialect].fullmatch(target) or any(name.endswith(".") and name not in (".", "..") for name in names):
            raise Unproven("folder")
        if up and re.search(r"(?:^|[\\/])(?!\.\.?[\\/])[^\\/]+[\\/](?:.*[\\/])?\.\.(?:[\\/]|$)", target):
            raise Unproven("folder")  # a/..
        if up and any(folder is None or os.path.normcase(os.path.realpath(folder)) != os.path.normcase(folder) for folder in base):
            raise Unproven("folder-behind-a-link")  # git goes to the parent of the real folder, cd to the parent by name
        found: set[Path | None] = set()
        for folder in base:
            resolved = _resolve_target(target, folder)
            if resolved is None or not is_within(resolved, roots):
                raise Unproven("folder-outside")
            found.add(Path(resolved))
        return {p for p in found if p and p.is_dir()} or found

    here: set[Path | None] = {cwd}
    seen: set[Path | None] = {cwd}
    sure = True
    result: list[tuple[Command, set[Path | None]]] = []
    for command in commands:
        if command.before in (";", "||"):
            here, sure = set(seen), command.before == ";"
        if command.name.lower() in FOLDER_COMMANDS:
            if len(command.words) != 2 or command.words[1].glob or command.words[1].text.startswith("-") or "|" in (command.before, command.after):
                raise Unproven("cd")
            here = move(here, command.words[1])
            seen |= here
            if not sure:
                here = set(seen)
            result.append((command, set()))
            continue
        places = set(here)
        words = command.words[2:] if command.name == "timeout" else command.words
        if words and words[0].text == "git" and not (len(words) == 2 and words[1].text in VERSION_TOOLS["git"]):
            for target in _git_target(words[1:])[0]:
                places = move(places, target)
        result.append((command, places))
    return result


# --------------------------------------------------------------------------- entry points

def prove(command: str, dialect: str | None, cwd: Path | None, roots: list[Path] | None, *, container: bool = False) -> Proof:
    """``dialect`` is ``bash``, ``powershell`` or None (unknown: both readings must hold)."""
    git: list[tuple[Path | None, str]] = []
    try:
        for name in (dialect,) if dialect else ("bash", "powershell"):
            commands = read(command, name)
            for part in commands:
                _check(part, name)
            for part, places in _folders(commands, cwd, roots or [], container, name):
                words = part.words[2:] if part.name == "timeout" else part.words
                if words[0].text == "git" and not (len(words) == 2 and words[1].text in VERSION_TOOLS["git"]):
                    subcommand = words[1:][_git_target(words[1:])[1]].text
                    git += [use for use in ((folder, subcommand) for folder in places) if use not in git]
    except Unproven as exc:
        return Proof(False, exc.reason)
    return Proof(True, git=git)
