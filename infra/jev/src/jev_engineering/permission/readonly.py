"""Proof that a command only reads. The single way into tier T2.

The policy's T2 patterns look at how a segment starts. That is not enough: an option, an environment variable,
a quote or a shell keyword can still write a file or start a program (``git diff --output=F``, ``if evil.exe``).
So a T2 candidate must also be read completely here. The reader knows a small part of Bash and PowerShell and a
list of allowed options per command. Everything it doesn't know raises ``Unproven``, and the user is asked.

Rules for changes:

- Add what is allowed, never what is forbidden. Git and GNU tools accept shortened and grouped options.
- An argument that starts with a variable or a wildcard can turn into an option. Only commands without a writing
  or starting option (``FREE``) may take one.
- Bash and PowerShell read quotes differently. When the shell is unknown, both readings must be proven.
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
    writes: bool = False  # everything is proven except a plain redirect into a file
    git: list[tuple[Path | None, str]] = field(default_factory=list)  # (folder, subcommand) of each git call


@dataclass
class Arg:
    """One word. In ``value``, an expansion of variable ``x`` is written as ``\\0x\\0``, or as ``\\1x\\1`` when it
    can only hold a plain word: no option, no spaces, no wildcard."""

    value: str
    quoted: bool = False  # any part was quoted or escaped
    loose: bool = False   # an unquoted expansion or wildcard: the shell may turn it into several words
    glob: bool = False    # an unquoted wildcard
    raw: str = ""
    may_be_empty: bool = False  # only variables, so there may be no word at all

    @property
    def expands(self) -> bool:
        return "\0" in self.value or "\1" in self.value


EXPANSION = re.compile(r"\0([^\0]*)\0")
MARKED = re.compile(r"[\0\1]([^\0\1]*)[\0\1]")
UNC = re.compile(r"^(?:-\w|--[\w-]+=)?(?:[/\\]{2,}[\w.$?\0\1]|[/\\][\0\1])")
PLAIN = re.compile(r"(?![\\/]{2}|[\\/]$|.*://|.*inet)[\w./\\:@^~%+=][\w./\\:@^~%+=,-]*", re.A)
ATOM = re.compile(r"\w[\w.-]*", re.A)
# The policy looks for secret files in the command as written. These cover what the shell puts together: quotes, variables, wildcards.
SECRET_FILES = (".env", ".env.local", ".git-credentials", ".netrc", ".npmrc", "id_ecdsa", "secrets.json", ".credentials.json", "credentials", "id_rsa", "id_ed25519", "auth.json", "oauth_creds.json",
                "server.pem", "server.key")
SECRET_FOLDERS = re.compile(r"(?:^|[\\/])\.(?:ssh|gnupg|aws|azure|kube)(?:[\\/]|$)", re.I)
SECRET_NAME = re.compile(r"KEY|TOKEN|SECRET|PASSW|CREDENTIAL|(?:^|[_:])PAT(?:_|$)", re.I)
SECRET_FILE = re.compile(r"\.env(?:\..*)?|secrets?\.json|\.credentials\.json|\.git-credentials|[._]netrc|\.npmrc|\.pypirc|id_(?:rsa|dsa|ecdsa|ed25519)|"
                         r"hosts\.yml|auth\.json|oauth_creds\.json|\w[\w.-]*\.(?:pem|key|p12|pfx)", re.I)
BRACKET = re.compile(r"\[[!^]?\]?(?:\[[:.=]\w+[:.=]\]|[^\]])*\]")
READS_ENVIRONMENT = re.compile(r"(?<![\w.\"-])\$?(?:env|ENV)\b")  # in a jq program
# A file in one of these folders can start programs or change what an agent may do.
PROTECTED = re.compile(r"(?:^|[\\/])(?:\.git|\.claude|\.codex|\.cursor|\.gemini|\.grok|\.agents?|\.husky|\.vscode)(?:[\\/]|$)", re.I)
SPECIAL_CHARS = re.compile("[\u2018-\u201f\u2010-\u2015\u2212]")  # PowerShell reads these as quotes and dashes


# --------------------------------------------------------------------------- where the command runs

@dataclass
class Context:
    roots: list[Path] | None
    here: set[Path | None]              # folders the next command may run in
    seen: set[Path | None] = field(default_factory=set)
    variables: dict[str, str] = field(default_factory=dict)     # what each one may hold, see assign()
    values: dict[str, set[str]] = field(default_factory=dict)   # texts assigned to them
    powershell: bool = False
    used: set[str] = field(default_factory=set)    # variables that an earlier command relied on
    git: list[tuple[Path | None, str]] = field(default_factory=list)
    loops: int = 0
    either: bool = False                # after "||" or "!": a later "&&" doesn't prove that the last cd worked
    redirects: list[Arg] = field(default_factory=list)  # PowerShell: files that some command redirects into
    writes: bool = False                # a plain redirect into a file; the policy judges its target
    container: bool = False
    depth: int = 0

    def __post_init__(self) -> None:
        self.seen |= self.here

    def separator(self, sep: str) -> None:
        if sep != "&&":
            self.either = sep == "||"
            # The last cd may have failed or run in a subshell: any earlier folder is possible
            self.here = set(self.seen)

    def folders(self, target: Arg, base: set[Path | None]) -> set[Path | None]:
        from .grammar import _resolve_target, is_within

        target = self.resolve(target)
        if "\0" in target.value or target.glob or target.may_be_empty or target.value in ("", "-") or "\n" in target.value:
            raise Unproven("folder")
        if self.container:
            return {None}
        found: set[Path | None] = set()
        for text in self.possible(target):
            for folder in base:
                resolved = _resolve_target(text, folder) if text else str(folder)
                if resolved is None or not is_within(resolved, self.roots or []):
                    raise Unproven("folder-outside")
                found.add(Path(resolved))
        return found

    def write(self, target: Arg, base: set[Path | None]) -> None:
        """A redirect into a file: only below an allowed folder and not where programs or agents are set up."""
        if any(PROTECTED.search(str(path)) for path in self.folders(target, base)):
            raise Unproven("redirect-protected")
        self.writes = True

    def cd(self, target: Arg) -> None:
        if self.loops:
            raise Unproven("cd-in-loop")
        self.here = self.folders(target, self.here)
        self.seen |= self.here
        if self.either:
            self.here = set(self.seen)

    def subshell(self) -> Context:
        return Context(self.roots, set(self.here), variables=dict(self.variables), values=dict(self.values), used=self.used,
                       git=self.git, loops=self.loops, powershell=self.powershell, container=self.container, depth=self.depth + 1)

    def assign(self, name: str, values: list[Arg] | None) -> None:
        """Note what a variable may hold. A value is never used to approve a command, only its kind:

        ``atom`` is one word without a slash or colon, ``path`` is one word that is no option, "" is anything else.
        The weakest kind of all assignments counts. Whether one of them really happens doesn't matter, because
        ``_command`` also checks the command with the variable empty.
        """
        if name.upper() in {k.upper() for k in os.environ} or ENVIRONMENT.match(name):
            raise Unproven(f"variable:{name}")
        kinds = [self.variables[name]] if name in self.variables else []
        for value in values if values is not None else [Arg("\0(\0")]:
            _check_paths([value], self)
            if any(re.fullmatch(r"[/\\]+", part) for part in value.value.split()):
                raise Unproven("network-path")  # half of one
            literal = not value.expands and not value.glob
            kinds.append("atom" if literal and ATOM.fullmatch(value.value) else "path" if literal and PLAIN.fullmatch(value.value) else "")
            if literal:
                self.values.setdefault(name, set()).add(value.value)
        kind = min(kinds, key=["", "path", "atom"].index, default="atom")
        if name in self.used and kind != self.variables.get(name):
            raise Unproven(f"variable-changes:{name}")  # a loop may run the earlier command again
        self.variables[name] = kind

    def resolve(self, arg: Arg) -> Arg:
        """Mark variables that can only hold a plain word (or nothing)."""
        names = EXPANSION.findall(arg.value)
        if not names or not all(self.variables.get(n) for n in names):
            return arg
        self.used.update(names)
        empty = not EXPANSION.sub("", arg.value) and (arg.loose or self.powershell)
        return Arg(EXPANSION.sub("\1\\1\1", arg.value), arg.quoted, arg.glob, arg.glob, arg.raw, empty)

    def possible(self, arg: Arg) -> list[str]:
        """The texts this word may become, as far as the command shows them. Only for refusing."""
        texts = [arg.value]
        for name in dict.fromkeys(MARKED.findall(arg.value)):
            texts = [re.sub(f"[\0\1]{re.escape(name)}[\0\1]", lambda _: value, text)
                     for text in texts for value in ("", *self.values.get(name, ()))]
            if len(texts) > 64:
                raise Unproven("too-many-values")
        return texts


# Variables that programs read. Setting one can start a program or change what a command does.
ENVIRONMENT = re.compile(
    r"^(?:PATH|PATHEXT|IFS|ENV|HOME|CDPATH|GLOBIGNORE|SHELL|SHELLOPTS|COMSPEC|SYSTEMROOT|WINDIR|TE?MP|TMPDIR|VISUAL|PS\w*|_|RANDOM|SECONDS|LINENO|REPLY|OPT\w+|DIRSTACK|PIPESTATUS|FUNCNAME|GROUPS|E?UID|PPID|HOST\w*|MACHTYPE|OSTYPE|"
    r"OLDPWD|PWD|SHLVL|EPOCH\w*|COPROC|MAPFILE|HIST\w*|TIMEFORMAT|\w*IGNORE|INPUTRC|MAIL\w*|"
    r"matches|foreach|switch|this|psitem|lastexitcode|ofs|pid|true|false|null|sender|event\w*|myinvocation|stacktrace|nestedpromptlevel|"
    r"profile|shellid|consolefilename|is(?:windows|linux|macos|coreclr)|\w*Preference|"
    r"(?:PROMPT|BASH|GIT|GH|GITHUB|DOCKER|COMPOSE|LD|DYLD|LESS|RIPGREP|GREP|PYTHON|NODE|NPM|XDG|MSYS|MSYS2|CYGWIN|AWK|GAWK|"
    r"POSIX\w*|TERM|SSH|GPG|GNUPG|LC|LANG|JQ|JAVA|JDK|UV|OPENSSL|CLAUDE|CODEX|LLMWIKI|USERPROFILE|APPDATA|LOCALAPPDATA)(?:_?\w*)|"
    r"\w*(?:PAGER|EDITOR|PROXY|PRELOAD|_COMMAND|OPTIONS|OPTS)|Error\w*|OutputEncoding|input|args|executioncontext)$", re.I)
SAFE_ENVIRONMENT = {"LC_ALL", "LC_CTYPE", "LANG", "TZ", "NO_COLOR", "COLUMNS", "MSYS_NO_PATHCONV", "MSYS2_ARG_CONV_EXCL",
                    "PYTHONIOENCODING", "PYTHONUTF8", "PYTHONDONTWRITEBYTECODE", "GIT_OPTIONAL_LOCKS", "GIT_TERMINAL_PROMPT"}
PAGER_ENVIRONMENT = {"GIT_PAGER", "PAGER", "GH_PAGER"}


def _environment(name: str, value: Arg) -> None:
    if value.expands or value.glob:
        raise Unproven(f"environment:{name}")
    if name in SAFE_ENVIRONMENT and re.fullmatch(r"[\w.,:*/+-]*", value.value):
        return
    if name in PAGER_ENVIRONMENT and value.value in ("", "cat"):
        return
    raise Unproven(f"environment:{name}")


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
    positional: int | None = None
    first: str = ""            # the first word must be one of these, before any option or "--"
    check: Callable[[list[str], list[tuple[str, str]]], None] | None = None

    def read(self, args: list[Arg]) -> list[str]:
        if self.first and (not args or args[0].expands or args[0].value not in self.first.split()):
            raise Unproven("subcommand")
        long, long_values, words = self.long.split(), self.long_values.split(), self.words.split()
        rest: list[str] = []
        used: list[tuple[str, str]] = []
        i = 0

        def following(option: str) -> str:
            nonlocal i
            i += 1
            # Some options take a value only after "=". Then the next word is an option of its own (--pretty --output=F).
            if i >= len(args) or args[i].loose or args[i].value[:1] in ("-", "\0"):
                raise Unproven(f"option-value:{option}")
            return args[i].value

        while i < len(args):
            arg = args[i]
            text = arg.value
            if text == "--" and not arg.expands:
                rest += [a.value for a in args[i + 1:]]
                break
            if arg.loose and (arg.expands or text[:1] in "*?[") or text.startswith("\0"):
                raise Unproven("argument-may-be-an-option")
            if not text.startswith("-") or text == "-":
                rest.append(text)
            elif arg.expands and "=" not in text.split("\0")[0]:
                raise Unproven("option-with-variable")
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
        return rest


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
        if name in ("format", "pretty", "sort") and re.search(r"%[^A-Za-z]{0,3}G|signature|[\0\1]", value):  # %G?, %+G?, % GS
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


def _git(args: list[Arg], ctx: Context) -> None:
    here, i = set(ctx.here), 0
    while i < len(args) and args[i].value.startswith("-"):
        option = args[i]
        if option.value == "-C" and i + 1 < len(args):
            here = ctx.folders(args[i + 1], here)
            i += 1
        elif option.value not in ("--no-pager", "--no-optional-locks"):
            raise Unproven(f"git-option:{option.value.split('=')[0]}")
        i += 1
    if i >= len(args) or args[i].expands or args[i].loose:
        raise Unproven("git-subcommand")
    name = args[i].value
    if name not in GIT:
        raise Unproven(f"git-{name}")
    GIT[name].read(args[i + 1:])
    ctx.git += [(folder, name) for folder in here]


# --------------------------------------------------------------------------- sed, awk, find, test, gh, docker

def _sed_script(script: str) -> None:
    """Allow addresses, blocks, p d = q l n and s/// or y/// without a flag that writes or runs."""
    i, n = 0, len(script)

    def delimited(delimiter: str) -> None:
        nonlocal i
        while i < n and script[i] != delimiter:
            if script[i] == "[":  # sed reads the delimiter inside [...] as text
                m = re.compile(r"\[\^?\]?(?:\[[:.=][^\]]*[:.=]\]|[^\]\[])*\]").match(script, i)
                if not m or delimiter in m.group() or "\\]" in m.group():
                    raise Unproven("sed-brackets")
                i = m.end()
            else:
                i += 2 if script[i] == "\\" else 1
        if i >= n:
            raise Unproven("sed-script")
        i += 1

    def address() -> bool:
        nonlocal i
        if i < n and script[i] == "/":
            i += 1
            delimited("/")
            while i < n and script[i] in "IM":
                i += 1
            return True
        m = re.compile(r"\d+(?:~\d+)?|\$|[+~]\d+").match(script, i)
        i = m.end() if m else i
        return bool(m)

    if "\0" in script or "\1" in script:
        raise Unproven("sed-script-with-variable")
    while i < n:
        if script[i] in " \t\n;}":
            i += 1
            continue
        if address():
            while i < n and script[i] == " ":
                i += 1
            if i < n and script[i] == ",":
                i += 1
                if not address():
                    raise Unproven("sed-script")
        while i < n and script[i] in " !":
            i += 1
        command = script[i:i + 1]
        i += 1
        if command == "{":
            continue
        if command in ("s", "y"):
            delimiter = script[i:i + 1]
            i += 1
            if not delimiter or delimiter in "\\\n":
                raise Unproven("sed-script")
            delimited(delimiter)
            delimited(delimiter)
            while command == "s" and i < n and script[i] in "gpiI0123456789":
                i += 1
        elif command == "q":
            while i < n and script[i].isdigit():
                i += 1
        elif not command or command not in "pd=lnNDPhHgGx":
            raise Unproven("sed-script")
        while i < n and script[i] in " \t":
            i += 1
        if i < n and script[i] not in ";\n}":
            raise Unproven("sed-script")


def _plain_script(script: str, args: list[Arg]) -> None:
    if any(a.glob and a.value == script for a in args):
        raise Unproven("script-with-wildcard")  # a matching file name would replace the script


def _sed(args: list[Arg], _ctx: Context) -> None:
    def check(rest: list[str], used: list[tuple[str, str]]) -> None:
        scripts = [value for name, value in used if name in ("e", "expression")] or rest[:1]
        if not scripts:
            raise Unproven("sed-script")
        for script in scripts:
            _plain_script(script, args)
            _sed_script(script)
    Options(flags="nErsuz", values="e", long="quiet silent regexp-extended separate unbuffered null-data", long_values="expression", check=check).read(args)


def _awk(args: list[Arg], ctx: Context) -> None:
    if any("inet" in text for arg in args for text in ctx.possible(arg)):
        raise Unproven("awk-network")  # awk opens /inet/tcp/0/host/port as a connection

    def check(rest: list[str], _used: list[tuple[str, str]]) -> None:
        program = rest[0] if rest else "\0"
        _plain_script(program, args)
        if "\0" in program or "\1" in program or re.search(r"[>@]|getline|system|\||ENVIRON|PROCINFO|ARGV|ARGC|SYMTAB|FUNCTAB", program.replace("||", "").replace(">=", "")):
            raise Unproven("awk-program")
    Options(values="Fv", grouped=False, check=check).read(args)


FIND_TESTS = {"-empty", "-print", "-print0", "-ls", "-prune", "-not", "!", "-o", "-or", "-a", "-and", "(", ")", "-xdev", "-mount", "-quit",
              "-true", "-false", "-readable", "-writable", "-executable", "-follow", "-L", "-H", "-P", "-depth", "-daystart"}
FIND_VALUES = {"-name", "-iname", "-path", "-ipath", "-wholename", "-regex", "-iregex", "-type", "-size", "-mtime", "-mmin", "-atime", "-amin",
               "-ctime", "-cmin", "-newer", "-newermt", "-maxdepth", "-mindepth", "-perm", "-user", "-group", "-links", "-inum", "-samefile",
               "-printf", "-regextype", "-xtype", "-lname"}


def _find(args: list[Arg], _ctx: Context) -> None:
    i = 0
    while i < len(args):
        arg = args[i]
        if arg.loose or arg.value.startswith("\0"):
            raise Unproven("argument-may-be-an-option")
        if arg.value in FIND_VALUES:
            i += 1
            if i >= len(args) or args[i].loose:
                raise Unproven("find-value")
        elif arg.value not in FIND_TESTS and arg.value[:1] in "-(!),":
            raise Unproven(f"find:{arg.value}")
        i += 1


TEST_UNARY = set("-e -f -d -n -z -r -w -x -s -L -h".split())
TEST_BINARY = set("= == != -eq -ne -gt -ge -lt -le -nt -ot".split())


def _test(args: list[Arg], _ctx: Context) -> None:
    """The operator must be written out. An operand that turns into -v makes Bash run a command in the next one."""
    def written(i: int, operators: set[str]) -> bool:
        return not args[i].expands and args[i].value in operators

    if any(a.loose and a.value not in ("\0?\0", "\0#\0") for a in args):
        raise Unproven("test")
    if args and written(0, {"!"}):
        args = args[1:]
    if not (len(args) == 1 or len(args) == 2 and written(0, TEST_UNARY) or len(args) == 3 and written(1, TEST_BINARY)):
        raise Unproven("test")


def _date(rest: list[str], _used: list[tuple[str, str]]) -> None:
    if any(not word.startswith("+") for word in rest):
        raise Unproven("date-sets-the-clock")


def _pager(rest: list[str], _used: list[tuple[str, str]]) -> None:
    if any(word.startswith("+") for word in rest):
        raise Unproven("pager-command")


def _printf(args: list[Arg], _ctx: Context) -> None:
    template = args[0].value if args else "-"
    if template.startswith("-") or args[0].expands or "%" in re.sub(r"%(?:%|[-+ #0]*[\d*]*(?:\.[\d*]*)?[sdiouxXeEfgGcbq])", "", template):
        raise Unproven("printf")  # %n sets a variable, such as PATH


GH_READ = {"pr": "view list diff checks status", "issue": "view list status", "run": "view list watch", "repo": "view", "release": "view list",
           "search": "code commits issues prs repos", "workflow": "view list", "label": "list", "project": "view list item-list field-list"}
GH = Options(flags="c", values="RqLsAlSHBjbaetu", long="comments log log-failed name-only patch required exit-status watch fail-fast verbose draft "
             "closed archived include-prs merged compact", long_values="repo json jq template limit state author label search head base job workflow "
             "branch event status user commit interval attempt assignee app milestone mention owner format color order sort language "
             "created updated match extension filename visibility")


def _gh_values(rest: list[str], used: list[tuple[str, str]]) -> None:
    for name, value in used:
        if name in ("q", "jq") and READS_ENVIRONMENT.search(value):
            raise Unproven("prints-environment")
        if name in ("R", "repo") and not re.fullmatch(r"[\w.\1-]+/[\w.\1-]+", value):
            raise Unproven("gh-other-host")
    for word in rest:  # a number, name, owner/repo or github.com address
        if not re.fullmatch(r"https://github\.com/[\w./#\1-]+|#?[\w.\1-]+(?:/[\w.\1-]+)?", word):
            raise Unproven("gh-other-host")


GH.check = _gh_values
GH_SEARCH = replace(GH, check=lambda _rest, used: _gh_values([], used))  # every other word is part of the query


def _jq(args: list[Arg], ctx: Context) -> None:
    texts = [text for a in args for text in ctx.possible(a)]
    if any(READS_ENVIRONMENT.search(text) or re.match(r"-[A-Za-z]*[fL]|--from-file|--library-path", text) for text in texts):
        raise Unproven("prints-environment")


def _gh_api(rest: list[str], used: list[tuple[str, str]]) -> None:
    endpoint = re.sub("\1[^\1]*\1", "x", rest[0]) if len(rest) == 1 else ""
    if not re.fullmatch(r"/?(?:repos|orgs|users|user|search|gists|issues|rate_limit|meta|notifications|licenses)(?:[/?][\w./?=&%:+,{}-]*)?", endpoint):
        raise Unproven("gh-api")
    _gh_values([], used)
    if any(name in ("H", "header") and not re.match(r"(?:Accept|X-GitHub-Api-Version):", value) for name, value in used):
        raise Unproven("gh-api-header")


def _gh(args: list[Arg], ctx: Context) -> None:
    if any(ctx.variables.get(name) != "atom" for a in args for name in re.findall("\1([^\1]*)\1", a.value)):
        raise Unproven("gh-variable")  # a slash or colon in it can name another host
    words = [a.value for a in args[:2]]
    if words[:1] == ["api"]:
        Options(flags="i", values="qtH", long="paginate slurp include", long_values="jq template cache header", check=_gh_api).read(args[1:])
    elif len(words) == 2 and words[1] in GH_READ.get(words[0], "").split():
        (GH_SEARCH if words[0] == "search" else GH).read(args[2:])
    else:
        raise Unproven("gh")


COMPOSE = {"ps": "services quiet all", "logs": "timestamps no-color no-log-prefix follow", "ls": "all quiet",
           "config": "services images volumes profiles quiet"}


def _compose_config(_rest: list[str], used: list[tuple[str, str]]) -> None:
    if not used:
        raise Unproven("compose-config-prints-values")  # the full output holds the values of the environment file


def _docker(args: list[Arg], _ctx: Context) -> None:
    words = [a.value for a in args[:2]]
    if words[:1] == ["compose"] and len(words) == 2 and words[1] in COMPOSE:
        Options(flags="aqtf" if words[1] != "config" else "q", long=COMPOSE[words[1]],
                long_values="tail since until format filter status" if words[1] != "config" else "",
                check=_compose_config if words[1] == "config" else None).read(args[2:])
    elif words[:1] and words[0] in ("ps", "inspect", "logs", "images", "version", "info", "stats"):
        if words[0] == "stats" and "--no-stream" not in [a.value for a in args]:
            raise Unproven("docker-stats")
        Options(flags="aqslt", values="fn", long="all quiet size latest no-trunc digests timestamps details no-stream",
                long_values="format filter tail since until type last").read(args[1:])
    else:
        raise Unproven("docker")


def _docker_follow(args: list[Arg], ctx: Context) -> None:
    if args and args[0].value == "logs":  # here -f is "follow", without a value
        args = [a for a in args if a.value != "-f"]
    _docker(args, ctx)


def _llmwiki(args: list[Arg], _ctx: Context) -> None:
    if not args or args[0].value not in ("search", "stats", "sources", "get", "list"):
        raise Unproven("llmwiki")
    Options(long="json", long_values="limit offset id").read(args[1:])


def _shell(args: list[Arg], ctx: Context, dialect: str) -> None:
    flags = ("-c", "-lc") if dialect == "bash" else ("-command", "-c")
    skip = 0
    while dialect == "powershell" and skip < len(args) and args[skip].value.lower() in ("-noprofile", "-noninteractive", "-nologo"):
        skip += 1
    args = args[skip:]
    if len(args) != 2 or args[0].value.lower() not in flags or args[1].expands or args[1].loose or ctx.depth > 1:
        raise Unproven("nested-shell")
    inner = Context(ctx.roots, set(ctx.here), container=ctx.container, depth=ctx.depth + 1)
    READERS[dialect](args[1].value, inner)
    if inner.writes:
        raise Unproven("nested-write")
    ctx.git += inner.git


# --------------------------------------------------------------------------- commands

# No option of these writes a file or starts a program, so any argument is fine.
FREE = {"ls", "dir", "cat", "head", "tail", "wc", "cut", "tr", "nl", "cmp", "stat", "du", "df", "which", "whoami", "pwd", "echo", "true", "false",
        ":", "basename", "dirname", "realpath", "readlink", "sha256sum", "sha1sum", "md5sum", "column", "seq", "sleep", "grep", "egrep", "fgrep",
        "findstr", "netstat", "type", "where"}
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
    "less": Options(flags="RFXSN", check=_pager), "more": Options(check=_pager),
    "file": Options(flags="biLs", long="brief mime mime-type mime-encoding dereference"),
    "tree": Options(flags="adfishDCFpugJXA", values="LIP", long="noreport dirsfirst gitignore prune du"),
    "fd": Options(flags="HIsigaLpF0u", values="tedEjcS", long="hidden no-ignore glob absolute-path full-path fixed-strings follow print0",
                  long_values="type extension max-depth min-depth exclude color size changed-within changed-before"),
    "hostname": Options(positional=0),
    "date": Options(flags="uRI", values="dr", long="utc universal iso-8601 rfc-3339 rfc-email", long_values="date reference", words="-Iseconds -Idate",
                    check=_date),
    "graphify": Options(first="query search stats get list"),
}
CHECKS: dict[str, Callable[[list[Arg], Context], None]] = {
    "git": _git, "sed": _sed, "awk": _awk, "find": _find, "test": _test, "printf": _printf, "gh": _gh, "jq": _jq, "docker": _docker_follow, "llmwiki": _llmwiki,
    "bash": lambda a, c: _shell(a, c, "bash"), "sh": lambda a, c: _shell(a, c, "bash"),
    "pwsh": lambda a, c: _shell(a, c, "powershell"), "powershell": lambda a, c: _shell(a, c, "powershell"),
}
# Tools that take their version from the project (cargo, yarn, dotnet, go, pytest) can run its files: not listed.
# Only words that the tool itself knows: "python version" runs a file, and "python -v" runs what it reads from a pipe.
VERSION_TOOLS = {name: {"--version", "--help", *extra.split()} for name, extra in {
    "python": "-V -h", "python3": "-V -h", "py": "-V -h", "node": "-v -h", "npm": "-v -h", "npx": "-v -h", "uv": "-V -h", "java": "-version",
    "pwsh": "-v -h", "git": "version -v -h", "gh": "version -h", "docker": "version -v -h", "codex": "-V -h", "claude": "-v -h", "agy": "",
    "grok": "-V -h", "rg": "-V -h", "jq": "-V -h", "ruff": "-V -h", "bash": ""}.items()}


NO_CONTENT = {"ls", "dir", "echo", "printf", "test", "stat", "du", "find", "which", "where"}  # these show no file content


def _no_secrets(args: list[Arg]) -> None:
    text = " ".join(re.sub("\1[^\1]*\1", "", EXPANSION.sub("", a.value)).replace(":", " ") for a in args)  # HEAD:.env
    if screen(text)["reason"] == "sensitive_path_or_secret" or any(
            SECRET_FOLDERS.search(a.value) or SECRET_FILE.fullmatch(re.split(r"[\\/:=]", a.value)[-1]) for a in args):
        raise Unproven("secret-file")
    for arg in args:
        # "*" also matches hidden files in PowerShell. A wildcard without a fixed part ("*", "docs/*") names nothing secret on purpose.
        # Bash and Python read [...] differently, so it counts as any character.
        for pattern in re.split(r"[\\/:]", BRACKET.sub("?", arg.value).replace("[", "?").lower()) if arg.glob else ():
            if re.search(r"[*?]", pattern) and re.search(r"^\.|\w\w", pattern) and any(
                    fnmatch.fnmatchcase(name, pattern) for name in (*SECRET_FILES, ".ssh", ".gnupg", ".aws", ".azure", ".kube")):
                raise Unproven("secret-file")


FOLDER_COMMANDS = ("cd", "pushd", "chdir", "set-location", "push-location", "sl")


def _odd_path(text: str) -> bool:
    """A network share, or the part of /proc that shows devices, shares and the environment."""
    parts = re.split(r"[\\/]+", BRACKET.sub("?", text.partition("=")[2] if text.startswith("-") else text).lower())
    return bool(UNC.search(text) or re.match(r"[\\/]\?\?", text) or any(
        before in ("", ".", "..") and fnmatch.fnmatchcase("proc", part) and part.strip("*") for before, part in zip(parts, parts[1:])))


def _check_paths(args: list[Arg], ctx: Context, content: bool = True) -> None:
    for arg in args:
        for text in dict.fromkeys([arg.value, *ctx.possible(arg)]):
            for part in dict.fromkeys([text, *text.split()]):
                if _odd_path(part):
                    raise Unproven("network-path")
            if content:
                _no_secrets([Arg(text, arg.quoted, glob=arg.glob or bool(arg.loose and re.search(r"[*?\[]", text)))])
    if content:
        _no_secrets(args)


def _command(words: list[Arg], ctx: Context) -> None:
    head, args = words[0], [ctx.resolve(w) for w in words[1:]]
    if head.expands or head.glob:
        raise Unproven("command-from-variable")
    _check_paths(args, ctx, content=head.value not in NO_CONTENT)
    empty = [i for i, a in enumerate(args) if a.may_be_empty] if head.value not in FREE else []
    if len(empty) > 3:
        raise Unproven("too-many-variables")
    for chosen in range(2 ** len(empty)):  # an empty variable without quotes is no word: check with and without it
        gone = {i for bit, i in enumerate(empty) if chosen >> bit & 1}
        _run(head.value, [a for i, a in enumerate(args) if i not in gone], ctx)


def _run(name: str, args: list[Arg], ctx: Context) -> None:
    if name in VERSION_TOOLS and len(args) == 1 and args[0].value in VERSION_TOOLS[name]:
        return
    if name in FOLDER_COMMANDS:
        if len(args) != 1:
            raise Unproven("cd")
        ctx.cd(args[0])
    elif name in FREE:
        return
    elif name in OPTIONS:
        OPTIONS[name].read(args)
    elif name in CHECKS:
        CHECKS[name](args, ctx)
    else:
        raise Unproven(f"command:{name}")


# --------------------------------------------------------------------------- Bash

BASH_NAME = re.compile(r"[A-Za-z_]\w*|[0-9?#@*!$-]")
ASSIGNMENT = re.compile(r"([A-Za-z_]\w*)(\+?)=")
# ${x}, ${#x}, ${x[0]}, ${x:-text}, ${x##*/} and ${x:0:7}. Not ${x:=text}, which sets the variable.
BRACES = re.compile(r"\{(#?)([A-Za-z_]\w*)((?:\[(?:\d+|@|\*)\])?(?:(?::?-|##?|%%?)[\w./*-]*|:\d+(?::\d+)?)?)\}")
NULL = "/dev/null"


@dataclass
class Statement:
    separator: str                                      # what stands before it
    words: list[Arg]
    inner: list[list[Statement]] = field(default_factory=list)  # its $(...) commands
    writes: list[Arg] = field(default_factory=list)             # files it redirects into


def _bash_words(text: str, ctx: Context, i: int = 0, nested: bool = False) -> tuple[list[Statement], int]:
    """Split into statements. ``nested``: stop after the ``)`` that closes a ``$(``. Raises outside the known subset."""
    out: list[Statement] = []
    words: list[Arg] = []
    inner: list[list[Statement]] = []
    before = ";"
    writes: list[Arg] = []
    n = len(text)

    def end(sep: str) -> None:
        nonlocal words, before, inner, writes
        if writes and not words:
            raise Unproven("redirect-without-command")
        if words:
            out.append(Statement(before, words, inner, writes))
            before = sep
        elif inner:
            raise Unproven("substitution")
        elif sep not in ("\n", ";"):
            raise Unproven("empty-command")
        elif before in ("\n", ";"):
            before = sep
        words, inner, writes = [], [], []

    def variable(quoted: bool) -> str:
        nonlocal i
        m = BASH_NAME.match(text, i + 1)
        if text.startswith("${", i):
            m = BRACES.match(text, i + 1)
            if not m:
                raise Unproven("expansion")
            i = m.end()
            if SECRET_NAME.search(m.group(2)):
                raise Unproven("secret-variable")
            return "\0(\0" if m.group(1) or m.group(3) else f"\0{m.group(2)}\0"
        if text.startswith("$(", i) and not text.startswith("$((", i):
            statements, i = _bash_words(text, ctx, i + 2, True)
            inner.append(statements)
            return "\0(\0"
        if not m:
            if text[i + 1:i + 2] in ("(", "[") or (not quoted and text[i + 1:i + 2] in ("'", '"')):
                raise Unproven("substitution")
            i += 1
            return "$"
        i = m.end()
        if SECRET_NAME.search(m.group(0)):
            raise Unproven("secret-variable")
        return f"\0{m.group(0)}\0"

    def word() -> Arg:
        nonlocal i
        value, quoted, loose, glob, brace, start = "", False, False, False, False, i
        while i < n:
            ch = text[i]
            if ch in " \t\n;|&<>":
                break
            if ch == ")" and nested:
                break
            if ch in "()`":
                raise Unproven("shell-syntax")
            if ch == "'":
                j = text.find("'", i + 1)
                if j < 0:
                    raise Unproven("quote")
                value, quoted, i = value + text[i + 1:j], True, j + 1
            elif ch == '"':
                quoted, i = True, i + 1
                while True:
                    if i >= n:
                        raise Unproven("quote")
                    if text[i] == '"':
                        i += 1
                        break
                    if text[i] == "`":
                        raise Unproven("substitution")
                    if text[i] == "\\" and text[i + 1:i + 2] in tuple('$`"\\\n'):
                        value, i = value + text[i + 1].replace("\n", ""), i + 2
                    elif text[i] == "$":
                        value += variable(True)
                    else:
                        value, i = value + text[i], i + 1
            elif ch == "\\":
                if i + 1 >= n:
                    raise Unproven("escape")
                if text[i + 1] != "\n":
                    value, quoted = value + text[i + 1], True
                i += 2
            elif ch == "$":
                value, loose = value + variable(False), True
            else:
                if ch in "*?[":
                    glob = loose = True
                brace = brace or ch == "{"
                value, i = value + ch, i + 1
        if brace and re.search(r"\{.*(?:,|\.\.).*\}", text[start:i], re.S):
            raise Unproven("brace-expansion")
        return Arg(value, quoted, loose, glob, text[start:i])

    while i < n:
        ch = text[i]
        if ch in " \t":
            i += 1
        elif ch == ")" and nested:
            if words or inner or writes:
                end(";")
            return out, i + 1
        elif text.startswith("\\\n", i):
            i += 2
        elif ch == "#":
            i = text.find("\n", i)
            i = n if i < 0 else i
        elif text.startswith((";;", ";&"), i):
            raise Unproven("case")
        elif text.startswith(("&&", "||"), i):
            end(text[i:i + 2])
            i += 2
        elif m := re.compile(r"(\d*|&)(>>|>\||>&|<>|<<|<&|<|>)").match(text, i):
            operator = m.group(2)
            i = m.end()
            if operator in ("<<", "<>") or (operator == "<" and text[i:i + 1] == "("):
                raise Unproven("heredoc")
            if operator in (">&", "<&") and (d := re.compile(r"(?:\d|-)(?=[\s;|&)]|$)").match(text, i)):
                i = d.end()
                continue
            while text[i:i + 1] in (" ", "\t"):
                i += 1
            target = word()
            if not target.raw:
                raise Unproven("redirect")
            if operator == "<":
                if target.expands or target.glob or UNC.search(target.value) or target.value.startswith("/dev/") and target.value != NULL:
                    raise Unproven("input-redirect")  # /dev/tcp/host/port opens a connection
                _no_secrets([target])
            elif target.value != NULL:
                writes.append(target)
        elif ch in ";|&\n":
            end("|" if ch == "&" else ch)
            i += 2 if text.startswith("|&", i) else 1
        else:
            words.append(word())
    if nested:
        raise Unproven("substitution")
    if words or inner or writes:
        end(";")
    return out, i


def _bash(text: str, ctx: Context) -> None:
    if "\\\r" in text:  # the backslash applies to the carriage return, so the next line is a command
        raise Unproven("control-character")
    text = text.replace("\r\n", "\n")
    if re.search(r"[\x00-\x08\x0b-\x1f\x7f]", text):
        raise Unproven("control-character")
    _bash_statements(_bash_words(text, ctx)[0], ctx)


def _bash_statements(statements: list[Statement], ctx: Context) -> None:
    for statement in statements:
        ctx.separator(statement.separator)
        for inner in statement.inner:
            shell = ctx.subshell()
            _bash_statements(inner, shell)
            ctx.writes |= shell.writes
        for target in statement.writes:
            if target.value.startswith("/dev/"):
                raise Unproven("redirect-device")
            ctx.write(target, ctx.here)
        _bash_command(statement.words, ctx)


def _bash_command(words: list[Arg], ctx: Context) -> None:
    while words:
        word = words[0].raw  # a keyword only counts when it is written without quotes
        if word in ("if", "elif", "then", "else", "do", "while", "until", "!", "time"):
            ctx.loops += word in ("while", "until")
            ctx.either |= word == "!"
            words = words[1:]
            continue
        if word in ("done", "fi", "break", "continue"):
            ctx.loops -= word == "done" and ctx.loops > 0
            if len(words) > 1:
                raise Unproven("keyword")
            return
        if word == "for":
            if len(words) < 3 or words[2].raw != "in" or not re.fullmatch(r"[A-Za-z_]\w*", words[1].raw):
                raise Unproven("for")
            if any(re.fullmatch(r"[/\\]+", w.value) for w in words[3:]):
                raise Unproven("network-path")
            ctx.assign(words[1].raw, words[3:])
            ctx.loops += 1
            return
        if ASSIGNMENT.match(word):
            _bash_assignment(words, ctx)
            return
        if word in ("export", "exit", "set"):
            _bash_builtin(word, words[1:])
            return
        if word == "timeout" and len(words) > 2 and re.fullmatch(r"\d+[smh]?", words[1].raw):
            if words[2].value in FOLDER_COMMANDS:
                raise Unproven("timeout-cd")  # a child process can't change this shell's folder
            _command(words[2:], ctx)
            return
        if word == "[":
            if words[-1].raw != "]":
                raise Unproven("test")
            _test(words[1:-1], ctx)
            return
        _command(words, ctx)
        return


def _bash_assignment(words: list[Arg], ctx: Context) -> None:
    """``X=a`` or ``LANG=C command``. After an assignment Bash knows no keywords: ``LANG=C fi`` runs a program."""
    for i, word in enumerate(words):
        m = ASSIGNMENT.match(word.raw)
        if not m:
            _command(words[i:], ctx)
            return
        value = Arg(word.value[m.end():], word.quoted, word.loose, word.glob)
        if len(words) == 1:
            ctx.assign(m.group(1), None if m.group(2) else [value])
        else:
            _environment(m.group(1), value)


def _bash_builtin(name: str, args: list[Arg]) -> None:
    for arg in args:
        if name == "export" and (m := ASSIGNMENT.match(arg.raw)) and not m.group(2):
            _environment(m.group(1), Arg(arg.value[m.end():], arg.quoted, arg.loose, arg.glob))
        elif not (name == "exit" or name == "set" and arg.raw in ("-e", "-u", "-x", "-eu", "-ex", "-euo", "-o", "pipefail")):
            raise Unproven(name)


# --------------------------------------------------------------------------- PowerShell

@dataclass
class Token:
    kind: str           # word, str, var, or the punctuation itself
    text: str = ""
    glued: bool = False  # no space before it


PS_ALIASES = {"ls": "get-childitem", "dir": "get-childitem", "cat": "get-content", "type": "get-content", "echo": "write-output",
              "sort": "sort-object", "diff": "compare-object", "sleep": "start-sleep", "pwd": "get-location", "where": "where-object"}
PS_CMDLETS = set((
    "get-content get-childitem get-item get-itemproperty get-location get-date get-process get-command get-help get-member get-filehash "
    "get-ciminstance get-psdrive get-service get-variable get-acl get-host get-culture get-timezone get-computerinfo get-nettcpconnection "
    "start-sleep select-object select-string where-object foreach-object sort-object group-object measure-object compare-object format-table "
    "format-list format-wide format-custom out-string out-null out-host convertto-json convertto-csv convertfrom-json convertfrom-csv join-path "
    "split-path resolve-path test-path write-output write-host write-verbose import-csv").split())
PS_BLOCKS = {"where-object", "foreach-object", "sort-object", "group-object", "select-object", "measure-object", "format-table", "format-list"}
PS_OPERATORS = set("-eq -ne -gt -ge -lt -le -like -notlike -match -notmatch -contains -notcontains -in -notin -and -or -xor -is -isnot -split -join "
                   "-replace -f -ceq -cne -clike -cmatch -ieq -ilike -imatch + - * / % ..".split())
PS_PARAMETERS = PS_OPERATORS | set((
    "-path -literalpath -filter -include -exclude -recurse -depth -force -name -file -directory -hidden -system -attributes -raw -tail -head -first "
    "-last -skip -totalcount -encoding -delimiter -property -expandproperty -excludeproperty -unique -index -descending -casesensitive -pattern "
    "-simplematch -allmatches -list -context -notmatch -quiet -line -word -character -sum -average -maximum -minimum -object -inputobject -nonewline "
    "-foregroundcolor -backgroundcolor -separator -autosize -wrap -groupby -hidetableheaders -width -stream -compress -asarray -format -uformat -date "
    "-algorithm -pathtype -parent -leaf -leafbase -extension -qualifier -noqualifier -childpath -resolve -relative -id -processname -classname "
    "-listavailable -all -commandtype -seconds -milliseconds -erroraction -ea -warningaction -ashashtable -notypeinformation -referenceobject "
    "-differenceobject -includeequal -excludedifferent -membertype -static -begin -process -end -filterscript -not -psprovider -localport -state "
    "-localaddress -noenumerate -isvalid -olderthan -newerthan -nonewwindow -module -header").split())
PS_NUMBER = re.compile(r"-?\d[\d.]*(?:[kmg]b)?$|\d+\.\.-?\d+$", re.I)
PS_CLOSERS = {";", "\n", "|", "&&", "||", ")", "}"}


def _ps_tokens(text: str, ctx: Context) -> list[Token]:
    text = text.replace("\r\n", "\n")
    if SPECIAL_CHARS.search(text) or re.search(r"[\x00-\x08\x0b-\x1f\x7f]|[^\S \t\n]", text):  # a lone \r ends a line here
        raise Unproven("special-character")
    out: list[Token] = []
    i, n = 0, len(text)
    glued = False

    def variable() -> str:
        nonlocal i
        m = re.compile(r"\$((?:[A-Za-z]+:)?\w+|[?^$])").match(text, i)
        if not m:
            raise Unproven("expansion")
        i = m.end()
        if SECRET_NAME.search(m.group(1)):
            raise Unproven("secret-variable")
        return m.group(1).lower()  # names ignore case

    while i < n:
        ch = text[i]
        start = i
        if ch in " \t":
            i, glued = i + 1, False
            continue
        if text.startswith("`\n", i):
            i, glued = i + 2, False
            continue
        if ch == "#" and not glued:
            i = text.find("\n", i)
            i = n if i < 0 else i
            continue
        if ch == "'":
            value = ""
            i += 1
            while True:
                j = text.find("'", i)
                if j < 0:
                    raise Unproven("quote")
                value, i = value + text[i:j], j + 1
                if text[i:i + 1] != "'":
                    break
                value, i = value + "'", i + 1
            out.append(Token("str", value, glued))
        elif ch == '"':
            value, i = "", i + 1
            while True:
                if i >= n:
                    raise Unproven("quote")
                if text[i] == "`":
                    # Only escapes that every version reads the same way. `u{2d} is a dash in PowerShell 7.
                    escaped = {"$": "$", '"': '"', "`": "`", "n": "\n", "t": "\t"}.get(text[i + 1:i + 2])
                    if escaped is None:
                        raise Unproven("escape")
                    value, i = value + escaped, i + 2
                elif text.startswith('""', i):
                    value, i = value + '"', i + 2
                elif text[i] == '"':
                    i += 1
                    break
                elif text[i] == "$" and re.match(r"[\w({?^$:]", text[i + 1:i + 2]):
                    value += f"\0{variable()}\0"
                else:
                    value, i = value + text[i], i + 1
            out.append(Token("str", value, glued))
        elif ch == "$":
            out.append(Token("var", variable(), glued))
        elif text.startswith(("&&", "||"), i):
            i += 2
            out.append(Token(text[start:i], "", glued))
        elif m := re.compile(r"(?:[1-6*])?>>?(&1)?").match(text, i):
            i = m.end()
            if not m.group(1):
                target = re.compile(r"\s*\$null(?![\w:.\[])", re.I).match(text, i)
                if not target:
                    target = re.compile(r"""\s*(?:'[^']+'|"[^"$`]+"|[^\s;|&(){}'"`,$<>@]+)(?=[\s;|)}]|$)""").match(text, i)
                    if not target:
                        raise Unproven("redirect")
                    ctx.redirects.append(Arg(target.group().strip().strip("'\""), glob=bool(re.search(r"[*?\[]", target.group()))))
                i = target.end()
        elif m := re.compile(r"[+-]?=").match(text, i) if out and out[-1].kind == "var" else None:
            i = m.end()
            out.append(Token("=", m.group(0), glued))
        elif ch in ";\n|(){},":
            i += 1
            out.append(Token(ch, "", glued))
        elif ch == "[" and glued and out[-1].kind == "var":
            m = re.compile(r"\[\s*(?:-?\d+(?:\.\.-?\d+)?(?:\s*,\s*-?\d+)*|\$\w+|'[^']*')\s*\]").match(text, i)
            if not m:
                raise Unproven("index")
            i = m.end()
            out.append(Token("index", "", True))
        elif ch in "&@`<[":
            raise Unproven("shell-syntax")
        else:
            m = re.compile(r"[^\s;|&(){}'\"`,$<>]+").match(text, i)
            assert m
            i = m.end()
            if m.group(0) == "--%":
                raise Unproven("stop-parsing")
            out.append(Token("word", m.group(0), glued))
        if out and out[-1].kind in ("str", "word"):
            _ps_text(out[-1].text, regex=len(out) > 1 and out[-2].text.lower() in PS_REGEX_OPERATORS)
        glued = True
    return out


PS_REGEX_OPERATORS = {"-match", "-notmatch", "-cmatch", "-imatch", "-replace", "-split", "-pattern"}
PS_COMPARE = PS_REGEX_OPERATORS | {"-like", "-notlike", "-clike", "-ilike", "-eq", "-ne", "-ceq", "-ieq", "-contains", "-notcontains", "-in", "-notin"}


def _ps_text(text: str, regex: bool) -> None:
    """Any text can end up as a path, also through a pipe or parentheses."""
    if "win32_product" in text.lower():
        raise Unproven("starts-installer")  # listing it makes Windows check and repair each package
    path = re.sub(r"^-\w+:", "", text.strip()).strip().lower()
    if re.match(r"(?:env|variable|function|alias|cert|wsman|hk\w+):|[\w.\\]+::", path):
        raise Unproven("provider-path")  # such as env:, which holds tokens
    if not regex and re.match(r"[\\/]{2,}[\w.?$\0]", path):
        raise Unproven("network-path")


class _PowerShell:
    def __init__(self, text: str, ctx: Context) -> None:
        self.tokens, self.i, self.ctx = _ps_tokens(text, ctx), 0, ctx

    def peek(self, offset: int = 0) -> Token:
        j = self.i + offset
        return self.tokens[j] if j < len(self.tokens) else Token("end")

    def take(self, kind: str) -> Token:
        token = self.peek()
        if token.kind != kind:
            raise Unproven(f"syntax:{token.kind.strip() or 'newline'}")
        self.i += 1
        return token

    def skip_lines(self) -> None:
        while self.peek().kind == "\n":
            self.i += 1

    def block(self, closer: str) -> None:
        while True:
            while self.peek().kind in ("\n", ";"):
                self.i += 1
                self.ctx.separator(";")
            if self.peek().kind == closer:
                return
            self.statement()
            if self.peek().kind not in ("\n", ";", closer, "}"):
                raise Unproven("syntax")
            if self.peek().kind == "}" and closer != "}":
                raise Unproven("syntax")

    def braces(self) -> None:
        self.skip_lines()
        self.take("{")
        self.block("}")
        self.take("}")

    def statement(self) -> None:
        token, following = self.peek(), self.peek(1)
        word = token.text.lower() if token.kind == "word" else ""
        if token.kind == "var" and following.kind == "=":
            self.i += 2
            literal = self.peek().kind == "str" and following.text == "=" and self.peek(1).kind in (";", "\n", "}", "end")
            self.ctx.assign(token.text, [Arg(self.peek().text, True)] if literal else None)
            if ":" in token.text:
                raise Unproven("scoped-variable")
            self.chain()
        elif word in ("if", "elseif", "while"):
            self.i += 1
            self.ctx.loops += word == "while"
            self.take("(")
            self.chain()
            self.take(")")
            self.braces()
            self.ctx.loops -= word == "while"
            if self.peek().kind == "word" and self.peek().text.lower() in ("elseif", "else"):
                self.statement()
        elif word == "else":
            self.i += 1
            self.braces()
        elif word == "foreach" and following.kind == "(":
            self.i += 2
            self.ctx.loops += 1
            self.ctx.assign(self.take("var").text, None)  # its values are not read here
            if self.take("word").text.lower() != "in":
                raise Unproven("foreach")
            self.chain()
            self.take(")")
            self.braces()
            self.ctx.loops -= 1
        elif word in ("break", "continue", "exit"):
            self.i += 1
        else:
            if word == "return":
                self.i += 1
            self.chain()

    def chain(self) -> None:
        self.pipeline()
        while self.peek().kind in ("&&", "||"):
            self.ctx.separator(self.peek().kind)
            self.i += 1
            self.skip_lines()
            self.pipeline()

    def pipeline(self) -> None:
        token = self.peek()
        if token.kind in ("str", "var", "(") or token.kind == "word" and (
                PS_NUMBER.match(token.text) or token.text == "!" or token.text.lower() == "-not"):
            self.expression()
        else:
            self.command()
        while self.peek().kind == "|":
            self.i += 1
            self.skip_lines()
            self.command()

    def expression(self) -> None:
        self.term()
        while True:
            token = self.peek()
            if token.kind != "," and not (token.kind == "word" and token.text.lower() in PS_OPERATORS):
                return
            self.i += 1
            self.skip_lines()
            self.term(compared=token.text.lower() in PS_COMPARE)

    def term(self, compared: bool = False) -> None:
        token = self.peek()
        self.i += 1
        if token.kind == "str" and not compared:
            text = Arg(token.text, True, glob=bool(re.search(r"[*?\[]", token.text)))
            _check_paths([text], self.ctx)
            for possible in self.ctx.possible(text):
                _ps_text(possible, regex=False)
        if token.kind == "word" and (token.text == "!" or token.text.lower() == "-not"):
            self.term()
        elif token.kind == "(":
            self.chain()
            self.take(")")
        elif token.kind == "var":
            while self.peek().glued and (self.peek().kind == "index" or
                                         self.peek().kind == "word" and re.fullmatch(r"(?:\.[A-Za-z_]\w*)+", self.peek().text)):
                self.i += 1
        elif not (token.kind == "str" or token.kind == "word" and PS_NUMBER.match(token.text)):
            raise Unproven("expression")
        following = self.peek()
        if following.glued and following.kind not in PS_CLOSERS | {",", "end"}:
            raise Unproven("member-call")

    def command(self) -> None:
        token = self.take("word")
        head = token.text.lower() if token.text.lower() in PS_ALIASES or "-" in token.text else token.text
        head = PS_ALIASES.get(head, head)
        cmdlet = head in PS_CMDLETS
        args: list[Arg] = []
        lists = False
        while self.peek().kind not in PS_CLOSERS | {"end"}:
            token = self.peek()
            if token.kind == ",":
                self.i, lists = self.i + 1, True
            elif token.kind == "{" and head in PS_BLOCKS and not token.glued:
                self.ctx.loops += 1
                self.braces()
                self.ctx.loops -= 1
            elif token.kind == "(" and cmdlet and not token.glued and head != "get-ciminstance":
                self.i += 1
                self.chain()
                self.take(")")
                if self.peek().glued and self.peek().kind not in PS_CLOSERS | {","}:
                    raise Unproven("member-call")
            else:
                args.append(self.argument())
        if cmdlet:
            self.cmdlet(head, args)
        elif "-" in head and head not in ("set-location", "push-location"):
            raise Unproven(f"command:{head}")
        else:
            if lists:  # versions differ in whether "a,b" reaches a program as one word or two
                raise Unproven("native-argument-list")
            # Windows PowerShell passes these to a program unescaped, so one argument can become two or none.
            if any('"' in a.value or not a.value or a.value.endswith("\\") and re.search(r"\s", a.value) for a in args):
                raise Unproven("native-argument-quoting")
            _command([Arg(head), *args], self.ctx)

    def argument(self) -> Arg:
        value, quoted, loose, first = "", False, False, True
        while self.peek().kind in ("word", "str", "var", "index") and (first or self.peek().glued):
            token = self.peek()
            if token.kind == "var":
                following = self.peek(1)  # $x[0] and $x.Name are something else than $x
                part = following.glued and (following.kind == "index" or following.kind == "word" and following.text.startswith("."))
                value, loose = value + ("\0(\0" if part else f"\0{token.text}\0"), True
            else:
                value, quoted = value + token.text, quoted or token.kind == "str"
            self.i, first = self.i + 1, False
        if first or self.peek().glued and self.peek().kind in ("(", "{", "="):
            raise Unproven("argument")
        return Arg(value, quoted, loose, bool(re.search(r"[*?\[]", value)))

    def cmdlet(self, head: str, args: list[Arg]) -> None:
        _check_paths(args, self.ctx, content=head not in ("get-childitem", "test-path", "write-output", "write-host", "join-path", "split-path"))
        for i, arg in enumerate(args):
            text = arg.value.lower()
            for possible in self.ctx.possible(arg):
                _ps_text(possible, regex=True)
            if any(UNC.search(part) for part in (text, text.partition(":")[2])):
                raise Unproven("network-path")
            if text.startswith("-") and not arg.quoted and text.split(":")[0] not in PS_PARAMETERS and not PS_NUMBER.match(text):
                raise Unproven(f"parameter:{text}")
            if head == "get-ciminstance" and re.search(r"[\0\1*?\[]", text) and (not i or args[i - 1].value.lower() != "-filter"):
                raise Unproven("class-not-written-out")
            if head == "foreach-object":
                raise Unproven("foreach-object-member")  # a name here can call a method, such as Delete


def _powershell(text: str, ctx: Context) -> None:
    ctx.powershell = True
    parser = _PowerShell(text, ctx)
    parser.block("end")
    for target in ctx.redirects:
        ctx.write(target, ctx.seen)


# --------------------------------------------------------------------------- entry point

READERS: dict[str, Callable[[str, Context], None]] = {"bash": _bash, "powershell": _powershell}


def prove(command: str, dialect: str | None, cwd: Path | None, roots: list[Path] | None, *, container: bool = False) -> Proof:
    """``dialect`` is ``bash``, ``powershell`` or None (unknown: both readings must hold)."""
    git: list[tuple[Path | None, str]] = []
    writes = False
    for name in (dialect,) if dialect else ("bash", "powershell"):
        if name not in READERS:
            return Proof(False, f"shell:{name}")
        ctx = Context(roots, {cwd}, container=container)
        try:
            READERS[name](command, ctx)
        except Unproven as exc:
            return Proof(False, exc.reason)
        except RecursionError:
            return Proof(False, "too-deep")
        git += [use for use in ctx.git if use not in git]
        writes = writes or ctx.writes
    return Proof(not writes, "writes-a-file" if writes else "", writes, git)
