# SPDX-License-Identifier: MIT
"""A Bash tool call's command text as the simple commands it runs.

For the hooks that read one. Quotes (`$'…'` and `$"…"` too), escapes, comments,
heredocs, line continuations, `$( )`, backticks and `<( )` are read as bash reads them;
`bash -c`, `eval` and the pass-through wrappers (`env`, `timeout`, `nice`, …) are
unwrapped. Not a shell: no globbing, aliases or functions, and a variable expands only
to a literal value. Regexes over the raw text missed `if …; then git push`,
`timeout 60 git push`, `(cd x) &&` and a quoted `-C` path, and matched
`echo "… git push"` and `git log --grep push`.

events(text) returns ("open", None) and ("close", None) around a subshell — `( )`,
`$( )`, `bash -c`, a pipeline's commands, a command run with `&` — ("cmd", Cmd) for each
simple command, in the order bash starts them, and ("opaque", Opaque) for text a shell
runs that the reader cannot see: a script or stdin fed to a shell, `source`, a `bash -c`
or `eval` of a computed string. An Opaque's script is the word naming a script file,
which read_script() reads for the caller to check in turn.
"""

import copy
import os
import pathlib
import re
import sys
import weakref
from collections.abc import Generator, Iterable, Iterator, Mapping, Sequence
from typing import Literal, NamedTuple, Self, overload

OPS = sorted(
    (
        "&&", "||", ";;", "|&", "&>>", "&>", ">>", ">&", "<&", "<>", ">|",
        "<<<", "<<-", "<<", ";", "&", "|", "(", ")", "<", ">", "\n",
    ),
    key=len,
    reverse=True,
)  # fmt: skip
# the first characters of OPS: each one is itself an operator
OP_FIRST = frozenset(o[0] for o in OPS)
REDIRECTS = {"<", ">", ">>", ">&", "<&", "<>", ">|", "&>", "&>>", "<<<", "<<", "<<-"}
# the redirects aimed at stdin when no descriptor is written before them
INPUTS = {"<", "<&", "<>", "<<<", "<<", "<<-"}
# Words that open or close a compound command; the command after them is still a
# command.
KEYWORDS = {
    "if",
    "then",
    "else",
    "elif",
    "fi",
    "do",
    "done",
    "while",
    "until",
    "!",
    "{",
    "}",
    "esac",
    "time",
}
# Words whose command is no command: `for x in a b`, `case $x in`.
NOT_COMMANDS = {"for", "select", "case", "function", "[[", "]]"}
# The keywords that open and close a compound command, which a pipeline runs in one
# subshell.
OPENERS = {"{", "if", "while", "until", "for", "select", "case"}
CLOSERS = {"}", "fi", "done", "esac"}
# Operators that run what they join in subshells: a pipeline, a command run in the
# background.
ASYNC = {"|", "|&", "&"}
# Operators that end one element of a list: what comes after is a command of its own.
LIST_OPS = {";", "&", "&&", "||", "\n"}
# Pass-through wrappers: their options (and the options' values) skipped, the rest is
# the command.
WRAPPERS: dict[str, set[str]] = {
    "env": {"-u", "--unset", "-C", "--chdir", "-S", "--split-string"},
    "command": set(),
    "exec": {"-a"},
    "nice": {"-n", "--adjustment"},
    "nohup": set(),
    "time": set(),
    "timeout": {"-s", "--signal", "-k", "--kill-after"},
    "stdbuf": {"-i", "-o", "-e", "--input", "--output", "--error"},
    "ionice": {"-c", "-n", "-p", "--class", "--classdata"},
    "setsid": set(),
    "builtin": set(),
    "chronic": set(),
    "unbuffer": set(),
    "coproc": set(),
    "taskset": set(),
    "ssh-agent": {"-a", "-E", "-t", "-P", "-O"},
    "strace": {
        "-o",
        "-e",
        "-p",
        "-s",
        "-u",
        "-E",
        "-a",
        "-b",
        "-I",
        "-O",
        "-S",
        "-P",
        "-X",
        "--output",
        "--trace",
        "--attach",
        "--string-limit",
        "--user",
        "--env",
        "--columns",
        "--signal",
        "--status",
        "--trace-path",
        "--trace-fds",
        "--inject",
        "--fault",
        "--summary-sort",
        "--summary-columns",
        "--const-print-style",
    },
}
# Long options of a wrapper that take no value. getopt_long takes any unique prefix of a
# long option; one that is no prefix of a known option makes the rest of the command
# unreadable.
FLAGS_LONG = {
    "env": {
        "--ignore-environment",
        "--null",
        "--debug",
        "--help",
        "--version",
        # each takes an optional `=SIG` list, read by _option's long-name partition
        "--default-signal",
        "--ignore-signal",
        "--block-signal",
        "--list-signal-handling",
    },
    "timeout": {
        "--preserve-status",
        "--foreground",
        "--verbose",
        "--help",
        "--version",
    },
    "nice": {"--help", "--version"},
    "nohup": {"--help", "--version"},
    "stdbuf": {"--help", "--version"},
    "ionice": {"--ignore", "--pid", "--pgid", "--uid", "--help", "--version"},
    "setsid": {"--ctty", "--fork", "--wait", "--help", "--version"},
    "taskset": {"--all-tasks", "--pid", "--cpu-list", "--help", "--version"},
    "strace": {
        "--follow-forks",
        "--output-separately",
        "--summary-only",
        "--summary",
        "--summary-wall-clock",
        "--no-abbrev",
        "--verbose",
        "--raw",
        "--relative-timestamps",
        "--absolute-timestamps",
        "--syscall-times",
        "--instruction-pointer",
        "--stack-trace",
        "--decode-fds",
        "--decode-pids",
        "--quiet",
        "--debug",
        "--seccomp-bpf",
        "--daemonize",
        "--help",
        "--version",
    },
}
# Wrappers whose first plain words are values, not the command: `timeout 60`,
# `taskset 0x3`.
POSITIONAL = {"timeout": 1, "taskset": 1}
# Options after which a wrapper's rest is a lookup, not a command: `command -v git`.
WRAPPER_STOPS = {"command": {"-v", "-V"}}
SHELLS = {"bash", "sh", "zsh", "dash", "ksh"}
# A shell's options that take the next word as their value.
SHELL_VALUED = {"-o", "+o", "-O", "+O", "--rcfile", "--init-file"}
ASSIGN = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")
TEMP = "\0temp"  # a `$(mktemp …)` value: a fresh directory, in no repository
# A run of characters with no meaning to the scanner, read at once: one at a time was
# quadratic.
LITERAL = re.compile(r"[^ \t\r\n\\'\"$`;&|()<>]+|.", re.DOTALL)
DQ_LITERAL = re.compile(r'[^"\\$`]+|.', re.DOTALL)
# where a here-document body may expand: an escape, `$(`, `${` (a `\`-newline run
# after the `$` dropped), a backtick
EXPANDS = re.compile(r"\\.|`|\$(?:\\\n)*[({]", re.DOTALL)
SYNTAX = re.compile(r"[ \t\r\n\\'\"$`;&|()<>]")
ANSI_C = {
    "n": "\n",
    "t": "\t",
    "r": "\r",
    "a": "\a",
    "b": "\b",
    "f": "\f",
    "v": "\v",
    "e": "\x1b",
    "E": "\x1b",
}

PartKind = Literal["lit", "q", "exp"]


class Word:
    """One shell word.

    Its parts of ("lit", unquoted text), ("q", quoted text) or ("exp", the expansion's
    source text), and the token lists of the command substitutions in it. A heredoc's
    delimiter word holds the heredoc's body (heredoc), and whether bash expands what
    the body holds (expands). A scanned word's source is the text it was read from and
    start, end its raw span there; a word built otherwise has no source. An array
    assignment's word (`A=(a b)`) holds its elements (array), its value an expansion.
    """

    def __init__(self) -> None:
        """Start an empty word."""
        self.parts: list[tuple[PartKind, str]] = []
        self.subs: list[list[Token]] = []
        self.heredoc: str | None = None
        self.expands: bool = False
        self.array: list[Word] | None = None
        self.source: str | None = None
        self.start: int = 0
        self.end: int = 0

    def add(self, kind: PartKind, s: str) -> None:
        """Append text of a kind, joined to a last part of that kind (not `exp`)."""
        if self.parts and self.parts[-1][0] == kind and kind != "exp":
            self.parts[-1] = (kind, self.parts[-1][1] + s)
        else:
            self.parts.append((kind, s))

    @property
    def text(self) -> str:
        """The word's text with its quotes and escapes read."""
        return "".join(s for _, s in self.parts)

    @property
    def static(self) -> bool:
        """Whether no part of the word is an expansion."""
        return all(k != "exp" for k, _ in self.parts)

    def expand(self, env: Mapping[str, str | None]) -> str | None:
        """Return the word's value, or None when any expansion in it is unknown.

        `$NAME`/`${NAME}` read from env (None: not known), `~` as HOME, a
        `$(mktemp …)` as TEMP; None when any other expansion is in it.
        """
        out: list[str] = []
        for i, (kind, s) in enumerate(self.parts):
            if kind == "exp":
                if re.match(r"(\$\(|`)\s*mktemp\b", s):
                    out.append(TEMP)
                    continue
                m = re.fullmatch(r"\$(?:([A-Za-z_]\w*)|\{([A-Za-z_]\w*)\})", s)
                value = env.get(m[1] or m[2]) if m else None
                if value is None:
                    return None
                out.append(value)
            elif kind == "lit" and i == 0 and (s == "~" or s.startswith("~/")):
                home = env.get("HOME", "~")
                if home is None:  # HOME set to what the reader cannot compute
                    return None
                out.append(home + s[1:])
            else:
                out.append(s)
        return "".join(out)


class Redirect(str):
    """A redirect operator, with the descriptor written before it (`2>`, `{fd}<`)."""

    __slots__: tuple[str, ...] = ("__dict__",)
    fd: str | None

    def __new__(cls, op: str, fd: str | None = None) -> Self:
        """Make the operator op on descriptor fd, None when none is written."""
        self = super().__new__(cls, op)
        self.fd = fd
        return self

    @property
    def stdin(self) -> bool:
        """Whether it changes what descriptor 0 reads."""
        if self.fd is None:
            return self in INPUTS
        return self.fd.isdigit() and int(self.fd) == 0


Token = Word | str
Assign = tuple[str, Word]


def literal(text: str) -> Word:
    """Return a static word whose value is text."""
    w = Word()
    w.add("q", text)
    return w


# Where flat_words cuts a line: blanks and every quote, expansion, grouping, list and
# redirect character.
FLAT_CUT = re.compile(r"[\s'\"`$(){};|&<>]+")
# What a joined flat text deletes last: each quote, with the `$` of `$'…'` and `$"…"`.
FLAT_QUOTES = re.compile(r"\$?['\"]")
# The parameter expansions a joined flat text deletes first: each may be empty, or hold
# a value the reader cannot know. A name ends at a quote or `\`, as bash ends it.
FLAT_PARAMS = re.compile(r"\$(?:[@*#?!$0-9-]|[A-Za-z_][A-Za-z0-9_]*)")
# A `${…}`'s opening and its end, which the first joined text deletes with all between.
FLAT_BRACES = re.compile(r"\$\{|\}")
# A `${…}`'s name and operator, and each `}`: the second joined text deletes them, so
# that an operand is kept.
FLAT_HEADS = re.compile(
    r"\$\{[#!]?(?:[A-Za-z_][A-Za-z0-9_]*|[@*#?!$0-9-])?(?:\[[^]]*\])?"
    r"(?::?[-=+?]|##?|%%?|//?|\^\^?|,,?|:)?|\}"
)


def flat_texts(text: str) -> tuple[str, str, str]:
    r"""Return text read flat: as written, then as bash may join it, two ways.

    For a line nested deeper than the reader recurses. A `\`-newline is joined first.
    The first text only drops each `\` (`\g\h` is `gh`). The joined texts delete each
    parameter expansion that may be empty (`$@`, `$NAME`), then each quote, `$'`/`$"`
    and `\`: `g'i't`, `gi""t`, `g$@it` and `"$X"git` are all `git`. The first joined
    text deletes a whole `${…}`, which may be empty; the second only its name and
    operator, which may leave the operand (`${x:-gh}` is `gh`). A reading of all three
    only adds holds: a line over-holds, never misses. Linear in text.
    """
    text = text.replace("\\\n", "")
    kept: list[str] = []
    depth = at = 0
    for m in FLAT_BRACES.finditer(text):
        if not depth:
            kept.append(text[at : m.start()])
        if m[0] == "}" and not depth:
            kept.append("}")  # a brace group's end
        depth = max(0, depth + (1 if m[0] == "${" else -1))
        at = m.end()
    kept.append(text[at:] if not depth else "")
    whole, heads = (
        FLAT_QUOTES.sub("", FLAT_PARAMS.sub("", t)).replace("\\", "")
        for t in ("".join(kept), FLAT_HEADS.sub("", text))
    )
    return text.replace("\\", ""), whole, heads


def flat_words(text: str) -> list[Word]:
    """Return the words of text's flat_texts: cut at every FLAT_CUT character, static.

    For a line nested deeper than the reader recurses: a command word stands alone
    there however deep bash finds it, its own words after it. Linear in text.
    """
    return [literal(t) for f in flat_texts(text) for t in FLAT_CUT.split(f) if t]


class Pipeline:
    """A pipeline of a command list: its commands run at once.

    background, whether it runs beside the commands after it (`&`, `coproc`).
    """

    background: bool = False


# Where a command runs: for each list holding it, outermost first, its pipeline and its
# place in that pipeline. A compound command (`( )`, `{ }`, a loop) holding a pipe or
# `&` gives each of its commands a place of its own in one background pipeline.
At = tuple[tuple[Pipeline, int], ...]


class Cmd:
    """A simple command: its NAME=value assignments and its words, wrappers removed.

    after is the operator before it (`&&`, `;`, `|`, …), None first in its list; loose,
    whether its words come in no known order (cut from text the reader cannot follow);
    via, the wrappers it runs through (`timeout`, `coproc`, `eval`, and `trap`,
    `mapfile` or `readarray` for an action or callback they run), outermost first;
    fed, the file its stdin reads (fed_script), which a program that runs its input as
    commands (`sudo bash < f`, `at now < f`) runs; fed_text, the static text its stdin
    reads instead (`echo ls | sudo bash`); redirects, each (operator, target word) of
    the simple command it was parsed from and of each one whose body holds it
    (`bash -c 'a' > f`); at, where it runs among the commands of its text (At);
    listed, whether it is a `for` list's head: its assigns, the values of one name;
    origin, where a part read from other text came from (a script's file and line, a
    body read word by word), as a hold names it; line_at, the offset in the Bash line
    of the line's own command it was read from, None when not known.
    """

    loose: bool = False
    origin: str = ""
    line_at: int | None = None
    via: tuple[str, ...] = ()
    fed: "Word | None" = None
    fed_text: str | None = None
    redirects: "tuple[tuple[Redirect, Word], ...]" = ()
    at: "At" = ()
    listed: bool = False

    def __init__(
        self, assigns: list[Assign], words: list[Word], after: str | None = None
    ) -> None:
        """Hold a command's assignments, words and the operator before it."""
        self.assigns: list[Assign] = assigns
        self.words: list[Word] = words
        self.after: str | None = after

    @property
    def argv(self) -> list[str]:
        """The text of each word."""
        return [w.text for w in self.words]

    @property
    def name(self) -> str:
        """The base name of the command word, empty when there is none."""
        return self.words[0].text.rpartition("/")[2] if self.words else ""


class Opaque(str):
    """What an ("opaque", …) event runs, as text.

    script is the word naming the script file (`source x`, `bash x`, `bash < x`), None
    for a computed string or a stdin not read from a static file; sourced, whether it
    runs in the command's own shell (`source`, `.`), so its `cd` and variables hold
    after it; words, those of a computed `eval` or `bash -c` string; assigns, the
    (name, Word) prefixes it runs with (`GIT_DIR=x bash deploy.sh`); held, whether it
    may push whatever its words say; fed_to, the shell that reads script on its stdin
    (`bash < x`), else empty; fed_text, the static text a shell reads on stdin instead
    (`echo ls | bash`, `bash <<'EOF'`), else None; option, the wrapper option word the
    reader does not know (`env --frobnicate`), else None; redirects and at, as Cmd's;
    args, the words after a script a shell runs (`bash x a b`), else empty;
    evaluated_by, the builtin that runs its words as `eval` does (`eval`, `trap`,
    `mapfile`), else None; shell, the shell that runs it, else None.
    """

    __slots__: tuple[str, ...] = ("__dict__",)
    script: Word | None
    sourced: bool
    words: list[Word]
    assigns: list[Assign]
    held: bool
    fed_to: str
    fed_text: str | None
    option: str | None
    redirects: tuple[tuple["Redirect", Word], ...]
    at: At
    args: list[Word]
    evaluated_by: str | None
    shell: str | None

    def __new__(  # noqa: PLR0913 - one keyword per field
        cls,
        what: str,
        script: Word | None = None,
        *,
        sourced: bool = False,
        words: Iterable[Word] = (),
        assigns: Iterable[Assign] = (),
        fed_to: str = "",
    ) -> Self:
        """Make the text what with its script, words and prefixes; held is False."""
        self = super().__new__(cls, what)
        self.script = script
        self.sourced = sourced
        self.words = list(words)
        self.assigns = list(assigns)
        self.held = False
        self.fed_to = fed_to
        self.fed_text = None
        self.option = None
        self.redirects = ()
        self.at = ()
        self.args = []
        self.evaluated_by = None
        self.shell = None
        return self


Event = (
    tuple[Literal["open", "close"], None]
    | tuple[Literal["cmd"], Cmd]
    | tuple[Literal["opaque"], Opaque]
)

SCRIPT_MAX = 1_000_000
# Text that may define a function or an alias, anywhere: the static text an `echo` or
# `printf` feeds a shell is then not read (fed_text).
REDEFINES = re.compile(r"\(\s*\)|\b(?:alias|function)\b")
# A `#!` line that runs a shell: `#!/bin/bash`, `#!/usr/bin/env -S bash -e`.
SHELL_SHEBANG = re.compile(r"#!\s*\S*/(?:env\s+(?:-\S*\s+)*)?(?:ba|da|k|z)?sh\b")


def read_script(
    word: Word | None,
    cwd: str | os.PathLike[str] | None,
    *,
    executable: bool = False,
) -> str | None:
    """Return the text of the script file a static word names, or None.

    `~` and a path relative to cwd read as bash reads them; None when it cannot be read
    now: computed, missing, binary or huge, or with executable, not executable. An agent
    moved a command the guard held into a script file it then ran (2026-10-31).
    """
    # A trailing `/` or `/.` names a directory, which no Path keeps.
    if word is None or not word.static or word.text.endswith(("/", "/.")):
        return None
    try:
        path = pathlib.Path(word.text).expanduser()
    except RuntimeError:  # `~user` of no user: the word stays as it is
        path = pathlib.Path(word.text)
    try:
        # pathlib's is_dir/is_file raise PermissionError where os.path's answered False
        if not path.is_absolute():
            if not cwd or not pathlib.Path(cwd).is_dir():
                return None
            path = pathlib.Path(cwd) / path
        if (
            not path.is_file()
            or path.stat().st_size > SCRIPT_MAX
            or (executable and not os.access(path, os.X_OK))
        ):
            return None
        data = path.read_bytes()
    except OSError:
        return None
    return None if b"\0" in data[:4096] else data.decode(errors="replace")


def lone_fed(tokens: list[Token]) -> bool:
    """Whether tokens are one shell fed a file and nothing else.

    `cat FILE | <sh> [-s] [-]` or `<sh> [-s] [-] < FILE`, perhaps after `cd <path> &&`,
    in static words. Anything beside it (a sourced file, a trap, a prompt command, an
    assignment, a shell option) may change what the shell or `cat` runs before the file
    is read, so events() reads the file only here.
    """
    if not all(isinstance(t, str) or (t.static and not t.subs) for t in tokens):
        return False
    match tokens:
        case [Word() as cd, Word() as to, "&&", *rest] if cd.text == "cd" and not (
            to.text.startswith("-")
        ):
            tokens = rest
        case _:
            pass
    match tokens:
        case [Word() as cat, Word(), "|", Word() as sh, *opts] if cat.text == "cat":
            pass
        case [Word() as sh, *opts, Redirect() as r, Word()] if r == "<" and r.stdin:
            pass
        case _:
            return False
    texts = [o.text if isinstance(o, Word) else None for o in opts]
    return sh.text.rpartition("/")[2] in SHELLS and texts in (
        [],
        ["-s"],
        ["-"],
        ["-s", "-"],
    )


def _printed(words: list[Word]) -> str | None:
    r"""Return what a static `echo` or `printf` writes, None when it cannot say.

    echo's `-n`, `-e` and `-E` read (an escape under `-e` is not rendered); a printf
    format rendered only for `%s`, `%%`, `\n` and `\t`, reused while arguments remain.
    """
    if not words or not all(w.static and not w.subs for w in words):
        return None
    name, args = words[0].text, [w.text for w in words[1:]]
    if name == "echo":
        flags = ""
        while args and re.fullmatch(r"-[neE]+", args[0]):
            flags += args.pop(0)
        text = " ".join(args)
        if "e" in flags and "\\" in text:
            return None
        return text if "n" in flags else text + "\n"
    if name != "printf" or not args or args[0].startswith("-"):
        return None
    return _printf(args[0], args[1:])


def _printf(fmt: str, args: list[str]) -> str | None:
    r"""Return what `printf fmt args…` writes, None past `%s`, `%%`, `\n` and `\t`."""
    pieces = re.split(r"(%s|%%|\\n|\\t)", fmt)
    if any("%" in p or "\\" in p for p in pieces[::2]):
        return None
    out: list[str] = []
    fills = {"%%": "%", "\\n": "\n", "\\t": "\t"}
    while True:
        for i, p in enumerate(pieces):
            if i % 2 == 0:
                out.append(p)
            else:
                out.append((args.pop(0) if args else "") if p == "%s" else fills[p])
        if not args or "%s" not in pieces[1::2]:
            return "".join(out)


class HeredocText(str):
    """A heredoc's or here-string's static text: no function on the line alters it."""

    __slots__: tuple[str, ...] = ()


def _fed_text(op: Redirect, word: Word) -> str | None:
    """Return the static text a here-string or heredoc feeds, None when it expands."""
    if op == "<<<":
        return HeredocText(word.text + "\n") if word.static and not word.subs else None
    if op in ("<<", "<<-") and not word.expands and word.heredoc is not None:
        return HeredocText(word.heredoc)
    return None


@overload
def fed_script(
    stdin: list[tuple[Redirect, Word]],
    piped: list[Word] | None,
    *,
    text: Literal[False] = False,
) -> Word | None: ...


@overload
def fed_script(
    stdin: list[tuple[Redirect, Word]],
    piped: list[Word] | None,
    *,
    text: Literal[True],
) -> Word | str | None: ...


def fed_script(
    stdin: list[tuple[Redirect, Word]],
    piped: list[Word] | None,
    *,
    text: bool = False,
) -> Word | str | None:
    """Return the static file a shell reads its program from on stdin, or None.

    stdin, the shell's redirects of descriptor 0 and their targets: its one `<`, else
    with none the operand of exactly `cat FILE` piped into it (piped None where the
    `cat` may be another). Never `-` or a device. Both readers of a command take it from
    events(): the push guard walks the file as the script it is, and the outward check
    reads the same file, so the two agree on it. With text, the static text fed instead
    is returned too: a static `echo` or `printf` piped in (_printed), or its one
    here-string or heredoc with no expansion (_fed_text).
    """
    if len(stdin) == 1 and stdin[0][0] == "<":
        file = stdin[0][1]
    elif len(stdin) == 1 and text:
        return _fed_text(*stdin[0])
    elif not stdin and piped and len(piped) == 2 and piped[0].text == "cat":  # noqa: PLR2004 - `cat FILE`
        cat, file = piped
        if not cat.static or file.text.startswith("-"):
            return None
    elif not stdin and piped and text:
        return _printed(piped)
    else:
        return None
    if not file.static or file.text == "-" or file.text.startswith(("/dev/", "/proc/")):
        return None
    return file


def run_script(word: Word | None, cwd: str | os.PathLike[str] | None) -> str | None:
    """Return the text of the shell script a command runs by its path (`./ship.sh`).

    An executable file with a shell's `#!` line or none, which bash runs as a shell
    script. None for anything else (a binary, a Python script, a name looked up on
    PATH).
    """
    if word is None or "/" not in word.text:
        return None
    text = read_script(word, cwd, executable=True)
    if text is None or (text.startswith("#!") and not SHELL_SHEBANG.match(text)):
        return None
    return text


def _run(pattern: re.Pattern[str], text: str, i: int) -> str:
    """Return the match of pattern at text[i], else the one character there."""
    m = pattern.match(text, i)
    return m[0] if m else text[i]


class _Reading:
    """How the scan() under way reads a `'` in a double-quoted `${…}`'s operand.

    bash takes it as a quote; `sh` (dash) and `bash --posix` take it as text, so the
    first `}` ends the operand there. scan() reads a line bash's way and notes the first
    such `'` it meets (met, and at: the `${`'s index in the line, -1 in another text);
    then it reads the line again the other way (posix). A `case` read as a keyword after
    `time`, `coproc` or `function`, which `sh` reads as plain words, is met too (at -1),
    and a `$'` or `$"`, which dash reads as a `$` and a quote (at: the `$`'s index).
    bodies: each `$(` or `<(` body read (_closed_body), by its text, start and reading,
    with the extra readings in it. extra: the extra readings the line holds so far.
    """

    def __init__(self) -> None:
        """No scan under way."""
        self.depth: int = 0
        self.posix: bool = False
        self.met: bool = False
        self.at: int = -1
        self.text: str = ""
        self.bodies: dict[
            tuple[int, int, bool], tuple[str, list[list[Token]], int, int]
        ] = {}
        self.extra: int = 0


_READING = _Reading()
# The extra readings one line may hold (a body read again with `case` as the keyword,
# the line read again as `sh` reads it), each counted as often as a reader meets it:
# past them, a reader reads the line flat (TooManyReadingsError).
READINGS = 64


class TooManyReadingsError(RecursionError):
    """A line holding more than READINGS extra readings, which no reader would finish.

    A RecursionError: each reader reads such a line flat, as one nested too deep.
    """


def _spend(n: int) -> None:
    """Count n more extra readings in the line; past READINGS, TooManyReadingsError."""
    _READING.extra += n
    if _READING.extra > READINGS:
        raise TooManyReadingsError(READINGS)


def _dquote(text: str, i: int, word: Word) -> int:
    r"""Read a double-quoted string from text[i] (after the quote) into word.

    Returns the index after it. A `$'` or `$"` in it is text: bash opens no quote there,
    a `\`-newline run between the two dropped.
    """
    n = len(text)
    while i < n:
        c = text[i]
        if c == '"':
            return i + 1
        if c == "\\" and i + 1 < n and text[i + 1] in '$`"\\\n':
            if text[i + 1] != "\n":
                word.add("q", text[i + 1])
            i += 2
        elif c == "$" and text.startswith(("'", '"'), k := _past_joins(text, i + 1)):
            word.add("q", "$")
            i = k
        elif c in "$`":
            i = _dollar(text, i, word, dq=True)
        else:
            run = _run(DQ_LITERAL, text, i)
            word.add("q", run)
            i += len(run)
    return n


def ansi_c(s: str) -> str:
    r"""Return the value of a `$'…'` string's text, as bash reads it.

    `\uHHHH`, `\UHHHHHHHH` and `\cX` too, and an escape it does not know (or `\x`, `\u`,
    `\c` with nothing after) keeps its backslash.
    """

    def one(m: re.Match[str]) -> str:
        e = m[1]
        if e[0] in "xuU" and len(e) > 1:
            code = int(e[1:], 16)
            return chr(code) if code <= sys.maxunicode else ""
        if e[0] in "01234567":
            return chr(int(e, 8))
        if e[0] == "c" and len(e) > 1:
            return chr(ord(e[1]) & 0x1F)
        if e in ANSI_C:
            return ANSI_C[e]
        return e if e in "\\'\"?" else "\\" + e

    return re.sub(
        r"\\(x[0-9a-fA-F]{1,2}|u[0-9a-fA-F]{1,4}|U[0-9a-fA-F]{1,8}|[0-7]{1,3}|c.|.)",
        one,
        s,
        flags=re.DOTALL,
    )


def _past_joins(text: str, i: int) -> int:
    r"""Return the index past the `\`-newline run at text[i], dropped after a `$`."""
    while text.startswith("\\\n", i):
        i += 2
    return i


def _dollar_quote(text: str, i: int, k: int, word: Word) -> int:
    """Read the `$'…'` or `$"…"` at text[i], its quote at text[k], into word.

    Returns the index after it. dash reads a `$` and a quote: met (_Reading), the
    second reading reads it that way, the `$` alone: the index of the quote.
    """
    if _READING.posix:
        word.add("lit", "$")
        return k
    if _READING.depth and not _READING.met:
        _READING.met = True
        _READING.at = i if text is _READING.text else -1
    if text[k] == '"':
        return _dquote(text, k + 1, word)
    n = len(text)
    j = k + 1
    while j < n and text[j] != "'":
        j += 2 if text[j] == "\\" else 1
    word.add("q", ansi_c(text[k + 1 : j]))
    return j + 1


def _dollar(text: str, i: int, word: Word, *, dq: bool = False) -> int:
    r"""Read the expansion (`$…`, a backtick) at text[i] into word; the index after.

    dq: it stands in a double-quoted string. A `\`-newline run right after a `$` is
    dropped before what follows is read, as bash and dash drop it.
    """
    n = len(text)
    k = _past_joins(text, i + 1)
    if text[i] == "$" and text.startswith(("'", '"'), k):
        return _dollar_quote(text, i, k, word)
    if text[i] == "`":
        j = i + 1
        while j < n and text[j] != "`":
            j += 2 if text[j] == "\\" else 1
        raw = text[i + 1 : j]
        # bash reads the body with `\\`, `\`` and `\$` unescaped, at each nesting level
        # anew, and `\"` too in a double-quoted string; the body with `\`` alone
        # unescaped, and the one without `\"` undone, stay more readings
        bodies = dict.fromkeys(
            (
                re.sub(r"\\([\\`$])", r"\1", raw),
                raw.replace("\\`", "`"),
                *((re.sub(r'\\([\\`$"])', r"\1", raw),) if dq else ()),
            )
        )
        for body in bodies:
            sub = _scan(body, 0, close=False, cuts=None)[0]
            if body == raw:
                # in place, as a `$( )`'s: a word is matched across reads by its span
                _rebase([sub], body, text, i + 1)
            word.subs.append(sub)
        word.add("exp", text[i : j + 1])
        return j + 1
    return _substitution(text, i, k, word, dq=dq)


def _rebase(tokens: Iterable[Iterable[Token]], part: str, text: str, at: int) -> None:
    """Point each word read from part, which is text[at:…], back into text."""
    for sub in tokens:
        for t in sub:
            if isinstance(t, Word):
                if t.source is part:
                    t.source, t.start, t.end = text, t.start + at, t.end + at
                _rebase(t.subs, part, text, at)
                _rebase([t.array or []], part, text, at)


def _substitution(text: str, i: int, k: int, word: Word, *, dq: bool = False) -> int:
    r"""Read the `$(…)`, `${…}` or `$NAME` at text[i] into word; the index after it.

    k: the index after the `$` and the `\`-newline run after it (_past_joins). dq: it
    stands in a double-quoted string.
    """
    # its text as bash reads it: the run dropped
    if text.startswith("(", k):
        j = _closed_body(text, k + 1, word)
        word.add("exp", "$" + text[k:j])
        return j
    if text.startswith("{", k):
        return _brace(text, i, word, dq=dq)
    m = re.compile(r"[A-Za-z_]\w*|[0-9@#?$!*-]").match(text, k)
    if m:
        word.add("exp", "$" + m[0])
        return m.end()
    word.add("lit", "$")
    return i + 1


# A pattern list opening with `(esac`: bash reads the body holding it again
ESAC_OPEN = re.compile(r"\(\s*esac\b")
# The heredoc delimiters whose quoted body _requote read as one that expands
_REQUOTED: "weakref.WeakSet[Word]" = weakref.WeakSet()


def _requote(lists: Iterable[list[Token]]) -> None:
    """Read each quoted heredoc body in lists, nested bodies too, as one that expands.

    bash reads a body holding `(esac` again from its own printout, which drops each
    delimiter's quotes; which heredocs then expand differs from one bash to another,
    so every one in the body is read (an over-hold where bash leaves it data). Each
    delimiter's body is read so once.
    """
    for tokens in lists:
        for t in tokens:
            if not isinstance(t, Word):
                continue
            if t.heredoc is not None and not t.expands and t not in _REQUOTED:
                _REQUOTED.add(t)
                t.subs += _expanding_subs(t.heredoc, 0, len(t.heredoc))
            _requote(t.subs)


def _closed_body(text: str, i: int, word: Word) -> int:
    """Read the `$(` or `<(` body at text[i] into word's subs; the index after its `)`.

    A body holding a word `case` may have ended at a pattern's `)`, the `case` being a
    keyword after a prefix the scan does not read as one (an alias): it is read once
    more with each word `case` taken as the keyword, and that reading is one more of
    word's subs. A wrong one only reads more. Each body is read once per scan() and
    reading: a body nested in one read twice is not read twice again (linear). Its extra
    readings count again wherever it is met (_spend): the readers walk it each time. A
    body whose text holds `(esac` has each quoted heredoc in it read as expanding
    (_requote).
    """
    reading = _READING
    key = (id(text), i, reading.posix)
    known = reading.bodies.get(key) if reading.depth else None
    if known is not None and known[0] is text:
        _, subs, j, extra = known
        _spend(extra)
    else:
        before = reading.extra
        tokens, j = _scan(text, i, close=True, cuts=None)
        subs = [tokens]
        if any(isinstance(t, Word) and t.static and t.text == "case" for t in tokens):
            mark = reading.extra
            cased, end = _scan(text, i, close=True, cuts=None, cased=True)
            if end != j:
                subs.append(cased)
                _spend(1)
            else:
                # ending where the first did, it read the same tokens: nothing more
                reading.extra = mark
        # a `\`-newline inside `(esac` joins it as bash reads it
        if ESAC_OPEN.search(text, i, j) or (
            text.find("\\\n", i, j) >= 0
            and ESAC_OPEN.search(text[i:j].replace("\\\n", ""))
        ):
            _requote(subs)
        if reading.depth:
            # the text is kept with them: its id names no other text while they live
            reading.bodies[key] = (text, subs, j, reading.extra - before)
    word.subs += subs
    return j


def _expanding_subs(text: str, start: int, end: int) -> list[list[Token]]:
    r"""Return the command substitutions bash runs when text[start:end] expands.

    Read as a here-document body: a `\` escapes the next character, a `'` and a `"` are
    literal, and `$(`, `$((`, `${` and a backtick expand; `$[` and `<(` are text. A `$(`
    left open stops at end: bash expands that text alone, and the scan reads what
    follows it anyway (read on, each body would re-read the rest of the line). The
    words read keep their place in text.
    """
    part = text[start:end]
    inner = Word()
    j = 0
    while (m := EXPANDS.search(part, j)) is not None:
        j = m.end() if m[0][0] == "\\" else _dollar(part, m.start(), inner)
    _rebase(inner.subs, part, text, start)
    return inner.subs


def _fed_program(body: str) -> list[Token]:
    r"""Return the tokens of a heredoc body a shell reads on stdin as its program.

    As bash and dash pass the body on: a `\` before a `$`, a backtick, a `\` or a
    newline dropped (the newline too), each expansion left as written for the shell
    to run. One extra reading (_spend).
    """
    _spend(1)
    program = re.sub(r"\\([$`\\\n])", lambda m: "" if m[1] == "\n" else m[1], body)
    return _scan(program, 0, close=False, cuts=None)[0]


def _operand_quote(text: str, j: int, i: int, word: Word, *, dq: bool) -> int:
    """Read the `'…'` or `$'…'` run at text[j], in the `${` at text[i]'s operand.

    Its command substitutions go to word.subs; returns the index after it. In a
    double-quoted `${` (dq) the scan reads it as a quote first, noting it (_Reading),
    then, reading as `sh` does (_Reading.posix), as text: the index after the `'`.
    """
    n = len(text)
    c = text[j]
    # the quote's index: past a `$`'s `\`-newline run (_past_joins)
    q = j if c == "'" else _past_joins(text, j + 1)
    if dq and _READING.posix:
        return q + 1
    if dq and not _READING.met:
        _READING.met = True
        _READING.at = i if text is _READING.text else -1
    a = k = q + 1
    while k < n and text[k] != "'":
        k += 2 if c == "$" and text[k] == "\\" else 1
    # the run alone: a `$(` left open in it stops at its quote, read once
    run = text[a:k]
    word.subs += _expanding_subs(run, 0, len(run))
    return k + 1


def _brace(text: str, i: int, word: Word, *, dq: bool = False) -> int:
    """Read the `${…}` at text[i] into word, as one expansion; the index after it.

    It ends at the first `}` outside an escape, a quoted run (`'…'`, `$'…'`, `"…"`) and
    a nested expansion (`${…}`, `$(…)`, a backtick), as bash ends it, whether or not the
    `${` is itself double-quoted (dq); a bare `{` nests nothing. The command
    substitutions inside, at any depth, go to word.subs, those in a `'…'` or `$'…'` run
    too: bash runs them when the `${` is double-quoted. There `sh` and `bash --posix`
    read a `'` as text instead: scan() reads the line that way too (_Reading). With no
    closing quote or `}` it runs to the first `}`, else to the end, its substitutions
    read all the same.
    """
    n = len(text)
    inner = Word()
    # the `{`: past a `\`-newline run after the `$`, dropped from the text as bash does
    b = _past_joins(text, i + 1)
    j = b + 1
    while j < n and text[j] != "}":
        c = text[j]
        if c == "\\":
            j += 2
        elif c == "'" or (c == "$" and text.startswith("'", _past_joins(text, j + 1))):
            j = _operand_quote(text, j, i, inner, dq=dq)
        elif c == '"':
            j = _dquote(text, j + 1, inner)
        elif text.startswith("${", j):
            j = _brace(text, j, inner, dq=dq)
        elif c in "$`":
            j = _dollar(text, j, inner, dq=dq)
        else:
            j += 1
    # kept unclosed too: a heredoc in a `$( )` that bash ends at a delimiter line
    # closing the `$( )` runs on to the end here
    word.subs += inner.subs
    if j >= n:
        j = text.find("}", i)
        j = n - 1 if j < 0 else j
    word.add("exp", "$" + text[b : j + 1])
    return j + 1


def _heredoc_line(text: str, i: int, *, joins: bool) -> tuple[str, int, bool]:
    r"""Read the heredoc line at text[i]: its text, the index after it, whether joined.

    With joins (an unquoted delimiter) a line that ends in an unescaped `\` (an odd
    run of them) loses it and goes on into the next line, as bash reads the body and
    the line it matches the delimiter against.
    """
    n = len(text)
    parts: list[str] = []
    while True:
        j = text.find("\n", i)
        j = n if j < 0 else j
        part, i = text[i:j], j + 1
        if not (joins and j < n and (len(part) - len(part.rstrip("\\"))) % 2):
            parts.append(part)
            return "".join(parts), i, len(parts) > 1
        parts.append(part[:-1])
        if i >= n:
            return "".join(parts), i, True


def _heredoc_end(
    text: str, i: int, delim: str, *, tabs: bool, joins: bool
) -> tuple[str, int, int, bool]:
    """Read a heredoc body from text[i] to its delimiter line delim, joins as taken.

    Returns its text (`<<-` lines without leading tabs, tabs), where its delimiter
    line starts, the index after that line, and whether a line of it was joined.
    """
    n = len(text)
    lines: list[str] = []
    end = i
    joined = False
    while i < n:
        end = i
        line, i, cont = _heredoc_line(text, i, joins=joins)
        joined = joined or cont
        line = line.lstrip("\t") if tabs else line
        if line == delim:
            break
        lines.append(line + "\n")
    else:
        end = n
    return "".join(lines), end, i, joined


class _Scanner:
    """The state of one scan(): the tokens read so far and the word being read."""

    def __init__(
        self, text: str, *, close: bool, cuts: list[int] | None, cased: bool = False
    ) -> None:
        """Start reading text; close and cuts as scan() takes them.

        cased: read each word `case` as the keyword, wherever it stands (_closed_body).
        """
        self.text: str = text
        self.n: int = len(text)
        self.close: bool = close
        self.cuts: list[int] | None = cuts
        self.closed: bool = False
        self.tokens: list[Token] = []
        self.word: Word | None = None
        self.depth: int = 0
        self.heredocs: list[tuple[Word, bool]] = []
        self.delimiter_next: str | None = None
        # compound commands open (`{`, `if`, `case`, `do`), and whether the next word is
        # a command's first, where such a word is a keyword
        self.groups: int = 0
        self.first: bool = True
        # each open `case`, innermost last: what it reads next ("subject", "in"), or
        # whether it is where a clause's patterns start ("pattern"), past their start
        # ("patterns": `esac` there is a pattern) or in its commands ("body"):
        # a pattern's `)` closes no parenthesis
        self.cases: list[str] = []
        self.cased: bool = cased
        # the extglob parentheses (`@(`, `!(`, `*(`, `+(`, `?(`) open in a pattern: only
        # a `)` outside them ends it
        self.globs: int = 0
        # the word before, where it lets bash read a reserved word next: `time`, its
        # option (`-p`, `--`), and `coproc` or `function` before their name
        self.after: str = ""
        # whether a bash-only reserved word (`time`, `coproc`, `function`) was read
        self.bashed: bool = False
        # whether a `$(` or `<(` body read a pattern list opening with `(esac`: bash
        # reads such a body again from its own printout, which drops a heredoc
        # delimiter's quotes, so each later quoted heredoc body expands too
        self.requoted: bool = False
        # where the step being read starts: a word starts or ends there
        self.at: int = 0

    def current(self) -> Word:
        """Return the word being read, started when there is none."""
        if self.word is None:
            self.word = Word()
            self.word.source, self.word.start = self.text, self.at
        return self.word

    def end_word(self) -> None:
        """End the word being read, if any, as a token."""
        word = self.word
        if word is None:
            return
        word.end = self.at
        if self.delimiter_next:
            self.heredocs.append((word, self.delimiter_next == "<<-"))
            self.delimiter_next = None
        case = self.cases[-1] if self.cases else ""
        t = word.text if word.static else ""
        after, self.after = self.after, ""
        if case == "subject" or (case == "in" and t == "in"):
            self.cases[-1], self.first = (
                ("in" if case == "subject" else "pattern"),
                False,
            )
        elif case == "patterns" or (case == "pattern" and t != "esac"):
            self.cases[-1], self.first = "patterns", False
            if self.close and t == "esac" and self.tokens[-1:] == ["("]:
                self.requoted = True
        elif (self.first or case == "pattern" or (self.cased and t == "case")) and t:
            self.keyword(t, case)
        else:
            self.first = False
        self.reserved_after(after, t)
        self.tokens.append(word)
        self.word = None

    def keyword(self, t: str, case: str) -> None:
        """Read the word t where a reserved word may stand; case: the open `case`'s.

        bash reads a reserved word after `time` and `coproc`, and after the name of a
        `coproc` or `function`; `sh` reads those three as plain words, as the line's
        second reading (_Reading.posix) does. A `case` after one has the line read that
        way too: its pattern's `)` may close a `$(` bash's reading reads on past.
        """
        bash_only = t in ("time", "coproc", "function")
        if bash_only and _READING.posix:
            self.first = False
            return
        self.groups += (t in ("{", "if", "case", "do")) - (t in CLOSERS)
        self.first = t in KEYWORDS
        if t == "case":
            self.cases.append("subject")
            if self.bashed and _READING.depth and not _READING.met:
                _READING.met, _READING.at = True, -1
        elif t == "esac" and case:
            _ = self.cases.pop()
        elif bash_only:
            self.bashed = True
            self.first, self.after = t != "function", t

    def reserved_after(self, after: str, t: str) -> None:
        """Let a keyword follow the word t, read after the word after, where bash does.

        After `time`, its options `-p` and `--` (after `time` or `-p`), and the name a
        `coproc` or `function` takes.
        """
        if (after == "time" and t == "-p") or (after in ("time", "-p") and t == "--"):
            self.first, self.after = True, t
        elif after in ("coproc", "function") and t not in KEYWORDS | NOT_COMMANDS:
            self.first = True

    def step(self, i: int) -> int:
        """Read what starts at text[i]; the index after it."""
        text = self.text
        self.at = i
        c = text[i]
        if c == "\\" and i + 1 < self.n:
            if text[i + 1] != "\n":
                self.current().add("q", text[i + 1])
            return i + 2
        if c in "'\"$`":
            return self.quoted(i)
        if c == "#" and self.word is None:
            j = text.find("\n", i)
            return self.n if j < 0 else j
        if c in " \t\r":
            self.end_word()
            return i + 1
        if c in OP_FIRST and (op := next(o for o in OPS if text.startswith(o, i))):
            return self.operator(op, i)
        run = _run(LITERAL, text, i)
        self.current().add("lit", run)
        return i + len(run)

    def quoted(self, i: int) -> int:
        """Read the quoted string or expansion at text[i]; the index after it."""
        text, word = self.text, self.current()
        if text[i] == "'":
            j = text.find("'", i + 1)
            j = self.n if j < 0 else j
            word.add("q", text[i + 1 : j])
            return j + 1
        if text[i] == '"':
            return _dquote(text, i + 1, word)
        return _dollar(text, i, word)

    def nested(self, op: str, i: int) -> int | None:
        """Read the word op at text[i] opens: the index after it, None for none.

        A process substitution `<(cmd)` is a word whose value is a command's output. An
        array assignment's `(a b)` holds the word's elements (Word.array), no subshell;
        their command substitutions are the word's own.
        """
        if op in ("<", ">") and self.text.startswith("(", i + 1):
            word = self.current()
            end = _closed_body(self.text, i + 2, word)
            word.add("exp", "<(…)")
            return end
        word = self.word
        if op != "(" or word is None or any(k != "lit" for k, _ in word.parts):
            return None
        if not ASSIGN.fullmatch(word.text):
            return None
        sub, end = _scan(self.text, i + 1, close=True, cuts=None)
        word.array = [t for t in sub if isinstance(t, Word)]
        for element in word.array:
            word.subs += element.subs
        word.add("exp", "(…)")
        return end

    def case_op(self, op: str, *, glob: bool = False) -> bool:
        """Follow the open `case` past op; whether op is a pattern list's parenthesis.

        `;;`, `;&` and `;;&` end a clause's commands: the next clause's patterns follow.
        A pattern list's optional `(` and its `)` open and close no subshell, nor do an
        extglob's (glob: op is a `(` right after `@`, `!`, `*`, `+` or `?`) and the
        parentheses inside one; the `)` outside them ends the patterns.
        """
        case = self.cases[-1] if self.cases else ""
        if case == "body" and (op == ";;" or (op == "&" and self.tokens[-1:] == [";"])):
            self.cases[-1] = "pattern"
        if case not in ("pattern", "patterns") or op not in ("(", ")"):
            return False
        self.cases[-1] = "patterns"  # `esac` after a `(` is a pattern
        if op == "(" and (glob or self.globs):
            self.globs += 1
        elif op == ")" and self.globs:
            self.globs -= 1
        elif op == ")":
            self.cases[-1] = "body"
        return True

    def operator(self, op: str, i: int) -> int:
        """Read the operator op at text[i]; the index after it."""
        if (end := self.nested(op, i)) is not None:
            return end
        fd = None
        if (
            self.word is not None
            and op[0] in "<>"
            and all(k == "lit" for k, _ in self.word.parts)
            and re.fullmatch(r"\d+|\{[A-Za-z_]\w*\}", self.word.text)
        ):
            # the descriptor of `2>&1` or `{fd}<f`, no argument
            fd, self.word = self.word.text, None
        last = (
            self.word.parts[-1] if self.word is not None and self.word.parts else None
        )
        glob = (
            op == "("
            and last is not None
            and last[0] == "lit"
            and last[1][-1] in "@!*+?"
        )
        self.end_word()
        self.after = ""
        i += len(op)
        # a case pattern's parenthesis is no subshell's
        pattern = self.case_op(op, glob=glob)
        if op == "(" and not pattern:
            self.depth += 1
        elif op == ")" and not pattern:
            if self.close and self.depth == 0:
                self.closed = True
                return i
            self.depth -= 1
        self.tokens.append(Redirect(op, fd) if op in REDIRECTS else op)
        if op not in REDIRECTS:
            self.first = True
        if op in ("<<", "<<-"):
            self.delimiter_next = op
        elif op == "\n":
            i = self.heredoc_bodies(i)
        if self.cuts is not None and op in LIST_OPS and self.depth == self.groups == 0:
            self.cuts.append(i)
        return i

    def heredoc_bodies(self, i: int) -> int:
        r"""Skip each pending heredoc's body from text[i]; the index after the last.

        A body runs to its delimiter line. Its text is data; when it expands, the
        command substitutions in it run, and go to its delimiter word's subs. It is
        kept on its delimiter word (`<<-` lines without their leading tabs), which
        expands when no part of the delimiter is quoted (a quote or backslash: a `q`
        part) and the delimiter holds an expansion, which bash takes as its text, or
        the body holds a `$`, backtick or backslash. Under an unquoted delimiter a
        line ending in an unescaped `\` is joined to the next (_heredoc_line), for
        the delimiter match and the body alike, as bash joins them; dash matches the
        delimiter against the lines unjoined. Both readings hold: the body of each is
        read, and where they end apart the line runs on from each end as its own
        command stream (stream), dash's one more of the delimiter's subs. In a body
        bash reads again with the quotes dropped (requoted), its substitutions go to the
        delimiter's subs whatever its quotes; it stays data to every other reading. A
        body that expands fed to a shell (feeds_shell) is its program: its tokens are
        one more of the delimiter's subs (_fed_program), each body where two readings
        end apart.
        """
        text = self.text
        for n, (delim, tabs) in enumerate(self.heredocs):
            kinds = {k for k, _ in delim.parts}
            joins, start = "q" not in kinds, i
            delim.heredoc, end, i, joined = _heredoc_end(
                text, start, delim.text, tabs=tabs, joins=joins
            )
            delim.expands = "q" not in kinds and (
                "exp" in kinds or bool(re.search(r"[$`\\]", delim.heredoc))
            )
            if joined:
                # dash's reading: the delimiter matched against the lines unjoined
                body, dash_end, dash_i, _ = _heredoc_end(
                    text, start, delim.text, tabs=tabs, joins=False
                )
                delim.subs += _expanding_subs(text, start, dash_end)
                if self.feeds_shell(delim):
                    delim.subs.append(_fed_program(body))
                if dash_i != i:
                    delim.subs.append(self.stream(dash_i, n, body))
            if delim.expands and joined:
                # read as bash reads it: the joined text
                delim.subs += _expanding_subs(delim.heredoc, 0, len(delim.heredoc))
            elif delim.expands or self.requoted:
                delim.subs += _expanding_subs(text, start, end)
            if delim.expands and self.feeds_shell(delim):
                delim.subs.append(_fed_program(delim.heredoc))
        self.heredocs = []
        return i

    def feeds_shell(self, delim: Word) -> bool:
        """Return whether the heredoc of delim is the stdin of a command naming a shell.

        Any static word of its simple command named as a shell is (`sh <<E`, `env sh
        <<E`, `sudo -u x bash <<E`): a wrapper's reach read wide reads more, never less.
        """
        k = next((k for k, t in enumerate(self.tokens) if t is delim), None)
        if not k or not (isinstance(op := self.tokens[k - 1], Redirect) and op.stdin):
            return False
        a = b = k
        while a > 0 and isinstance(self.tokens[a - 1], (Word, Redirect)):
            a -= 1
        while b + 1 < len(self.tokens) and isinstance(
            self.tokens[b + 1], (Word, Redirect)
        ):
            b += 1
        return any(
            isinstance(t, Word) and t.static and t.text.rpartition("/")[2] in SHELLS
            for t in self.tokens[a : b + 1]
        )

    def stream(self, i: int, n: int, body: str) -> list[Token]:
        """Return the tokens of the line read on from text[i] as a command stream.

        It starts in this scan's state, at the n-th pending heredoc's other end, body
        that heredoc's text there. Its tokens open with this line's so far, each
        pending delimiter word a copy of its own: each stream feeds its own bodies. It
        ends where this scan would end. One extra reading (_spend).
        """
        _spend(1)
        copies: dict[int, Word] = {}
        for w, _ in self.heredocs[n:]:
            copies[id(w)] = c = copy.copy(w)
            c.subs = list(w.subs)
        first = copies[id(self.heredocs[n][0])]
        first.heredoc = body
        first.expands = first.expands or bool(re.search(r"[$`\\]", body))
        # the line so far: past the last line break before the one just read
        breaks = [k for k, t in enumerate(self.tokens[:-1]) if t == "\n"]
        start = breaks[-1] + 1 if breaks else 0
        other = copy.copy(self)
        other.tokens = [
            copies.get(id(t), t) if isinstance(t, Word) else t
            for t in self.tokens[start:]
        ]
        other.cases, other.cuts = list(self.cases), None
        other.heredocs = [(copies[id(w)], tabs) for w, tabs in self.heredocs[n + 1 :]]
        i = other.heredoc_bodies(i)
        while i < other.n and not other.closed:
            i = other.step(i)
        if not other.closed:
            other.at = other.n
            other.end_word()
        return other.tokens


# `[[ … ]]` operators whose operands bash evaluates as arithmetic
ARITH_TESTS = frozenset({"-eq", "-ne", "-lt", "-le", "-gt", "-ge"})
IDENT = re.compile(r"[A-Za-z_]\w*")
# the name of a `NAME=` or `NAME+=` assignment
ASSIGNED = re.compile(r"([A-Za-z_]\w*)\+?=")
# the subscript of a `NAME[…]=` assignment, of a `${NAME[…]}`; an old `$[…]`
SUBSCRIPT_ASSIGN = re.compile(r"[A-Za-z_]\w*\[(.*)\]\+?=", re.DOTALL)
SUBSCRIPT_EXP = re.compile(r"\$\{[#!]?[A-Za-z_]\w*\[([^]]*)\]")
OLD_ARITH = re.compile(r"\$\[([^]]*)\]")
PROMPT_EXP = re.compile(r"\$\{([A-Za-z_]\w*)@P\}")
# a `NAME[` anywhere before a substitution: bash runs it where the text is used as a
# name, by whatever command, past a nested subscript too (`a[x[0]+$(…)]`)
SUBSCRIPT_SHAPE = re.compile(r"[A-Za-z_]\w*\[.*?(?:\$[({]|`)", re.DOTALL)
NAME_OPEN = re.compile(r"[A-Za-z_]\w*\[")
# a `\` and the character it escapes, as quote removal leaves that character
ESCAPED = re.compile(r"\\(.)", re.DOTALL)
# what quote removal takes from a `${…}` outside `"…"`: a `$'…'`, a `'…'`, a `\`
# and the character it escapes, a `"`
QUOTING = re.compile(r"\$'((?:[^'\\]|\\.)*)'|'([^']*)'|\\(.)|\"", re.DOTALL)
# read's options that take a value, joined or the next word
READ_VALUED = frozenset("adinNptu")
# the builtins giving a name the integer attribute with `-i`
DECLARERS = frozenset({"declare", "local", "typeset"})


class _Evaluated:
    """What one pass over a token tree finds bash evaluates a second time.

    values: each name's static values, as (word, where the value starts in its
    _static_view); names: the names whose value bash evaluates again; words: the
    words bash evaluates again themselves, as (word, where that text starts);
    unquoted: a word's `${…}` text after quote removal that bash evaluates again,
    as (word, that text, where it starts).
    """

    def __init__(self) -> None:
        """Start with nothing found."""
        self.values: dict[str, list[tuple[Word, int]]] = {}
        self.names: set[str] = set()
        self.words: list[tuple[Word, int]] = []
        self.unquoted: list[tuple[Word, str, int]] = []
        # (word, text) pairs apply has read already, each to the smallest start read
        self.applied: dict[tuple[int, str], int] = {}

    def arithmetic(self, w: Word) -> None:
        """Record w as arithmetic text: each name in it, and w itself when static."""
        self.names.update(IDENT.findall(w.text))
        if w.static:
            self.words.append((w, 0))

    def word(self, w: Word) -> None:
        """Record a word's static assignment, and the names its expansions evaluate."""
        if w.parts and w.parts[0][0] == "lit":
            if w.static and (m := ASSIGNED.match(w.parts[0][1])):
                self.values.setdefault(m[1], []).append((w, m.end()))
            if m := SUBSCRIPT_ASSIGN.match(w.text):
                self.names.update(IDENT.findall(m[1]))
        for kind, s in w.parts:
            self.part(kind, s)
        if w.heredoc is not None and w.expands:
            self.names.update(PROMPT_EXP.findall(w.heredoc))
        if m := SUBSCRIPT_SHAPE.search(_static_view(w)):
            self.words.append((w, m.start()))
        self.subscripted(w)

    def subscripted(self, w: Word) -> None:
        r"""Record the expansions of w that fill a subscript bash evaluates again.

        The names an expansion after a `NAME[` expands (`"a[$v]"`), whose static
        values are read; a `${…}` holding the shape once quote removal has run on it
        (`"${u:-a[\$(…)]}"`, `${u:-$'a[\x24(…)]'}`), read as its words are.
        """
        before = ""
        for kind, s in w.parts:
            if kind == "exp":
                if NAME_OPEN.search(before) and not s.startswith(("$(", "`")):
                    self.names.update(IDENT.findall(s))
                # inside `"…"` a `'` is text and every `\` goes: both are read
                texts = (ESCAPED.sub(r"\1", s), _quote_removed(s))
                for text in dict.fromkeys(texts) if s.startswith("${") else ():
                    if text != s and (m := SUBSCRIPT_SHAPE.search(text)):
                        self.unquoted.append((w, text, m.start()))
            before += "0" if kind == "exp" else s

    def part(self, kind: PartKind, s: str) -> None:
        """Record the names one part of a word, of kind and text s, evaluates."""
        if kind != "exp":
            for m in OLD_ARITH.finditer(s):
                self.names.update(IDENT.findall(m[1]))
            return
        self.names.update(PROMPT_EXP.findall(s))
        for m in SUBSCRIPT_EXP.finditer(s):
            self.names.update(IDENT.findall(m[1]))
        if s.startswith("$(("):
            self.names.update(IDENT.findall(s))

    def operands(self, words: list[Word]) -> None:
        """Record each static word of words: bash evaluates its subscript."""
        self.words += [(w, 0) for w in words if w.static]

    def xtrace(self, rest: list[Word]) -> None:
        """Record `PS4` when a `set` with operands rest turns on `-x`/`-o xtrace`."""
        for k, w in enumerate(rest):
            t = w.text
            if not w.static or not t.startswith("-") or t.startswith("--"):
                continue
            after = rest[k + 1].text if k + 1 < len(rest) else ""
            if "x" in t[1:] or (t.endswith("o") and after == "xtrace"):
                self.names.add("PS4")

    def declared(self, rest: list[Word]) -> None:
        """Record each name operand of a `declare -i` (`local`, `typeset`): rest."""
        if any(w.static and w.text.startswith("-") and "i" in w.text for w in rest):
            self.names.update(m[0] for w in rest if (m := IDENT.match(w.text)))

    def printf_v(self, rest: list[Word]) -> None:
        """Record the static NAME of a `printf -v NAME` (`-vNAME`): operands rest."""
        if not rest or not rest[0].static or not rest[0].text.startswith("-v"):
            return
        if rest[0].text != "-v":
            self.words.append((rest[0], 2))
        elif len(rest) > 1:
            self.operands(rest[1:2])

    def read_names(self, rest: list[Word]) -> None:
        """Record the static name operands of a `read` with operands rest."""
        i = 0
        while i < len(rest) and rest[i].static and rest[i].text.startswith("-"):
            t = rest[i].text
            i += 1
            if t == "--":
                break
            for k, c in enumerate(t[1:], 1):
                if c in READ_VALUED:
                    if k + 1 == len(t):  # the value is the next word
                        i += 1
                    break
        self.operands(rest[i:])

    def unset_names(self, rest: list[Word]) -> None:
        """Record the static name operands of an `unset` with operands rest."""
        i = 0
        while i < len(rest) and rest[i].static and rest[i].text.startswith("-"):
            i += 1
            if rest[i - 1].text == "--":
                break
        self.operands(rest[i:])

    def command(self, words: list[Word]) -> None:
        """Record what the builtin one simple command's words run evaluates again."""
        words = _skip_keywords(words)
        while words and (
            _split_assign(words[0])
            or (words[0].static and words[0].text in ("builtin", "command"))
        ):
            words = words[1:]
        if not words or not words[0].static:
            return
        name, rest = words[0].text, words[1:]
        if name == "let":
            for w in rest:
                self.arithmetic(w)
        elif name in DECLARERS:
            self.declared(rest)
        else:
            readers = {
                "set": self.xtrace,
                "printf": self.printf_v,
                "read": self.read_names,
                "unset": self.unset_names,
            }
            if name in readers:
                readers[name](rest)

    def arith(self, tokens: list[Token], k: int) -> int:
        """Record the words of the `((…))` whose text starts at tokens[k]; past it."""
        while k < len(tokens) and not (
            tokens[k] == ")" and k + 1 < len(tokens) and tokens[k + 1] == ")"
        ):
            if isinstance(t := tokens[k], Word):
                self.word(t)
                self.arithmetic(t)
            k += 1
        return k + 2

    def test(self, tokens: list[Token], k: int) -> int:
        """Record the arithmetic operands of the `[[ … ]]` from tokens[k]; past it."""
        region: list[Token] = []
        while k < len(tokens) and not (
            isinstance(t := tokens[k], Word) and t.static and t.text == "]]"
        ):
            region.append(t)
            k += 1
        for j, t in enumerate(region):
            if not isinstance(t, Word):
                continue
            self.word(t)
            before = region[j - 1] if j else None
            after = region[j + 1] if j + 1 < len(region) else None
            if t.static and t.text in ARITH_TESTS:
                operands = [before, after]
            elif t.static and t.text == "-v":
                operands = [after]
            else:
                continue
            for o in operands:
                if isinstance(o, Word):
                    self.arithmetic(o)
        return k + 1

    def tokens(self, tokens: list[Token]) -> None:
        """Record what a token list's commands, `((…))` and `[[ … ]]` evaluate again."""
        words: list[Word] = []
        k = 0
        while k < len(tokens):
            t = tokens[k]
            if isinstance(t, Word) and t.static and t.text == "[[":
                k = self.test(tokens, k + 1)
                continue
            if isinstance(t, Word):
                self.word(t)
                words.append(t)
            elif isinstance(t, Redirect):
                if k + 1 < len(tokens) and isinstance(target := tokens[k + 1], Word):
                    self.word(target)
                    k += 1
            else:
                self.command(words)
                words = []
                if t == "(" and k + 1 < len(tokens) and tokens[k + 1] == "(":
                    k = self.arith(tokens, k + 2)
                    continue
            k += 1
        self.command(words)

    def apply(self) -> list[list[Token]]:
        """Give each value and word bash evaluates again what it runs then, once.

        Return the token lists given: text bash evaluates again may hold more. Read
        as bash reads it (a `$'…'` in it decoded), and as `sh` too when the line was
        read that way (_Reading.posix).
        """
        starts: dict[int, tuple[Word, int]] = {}
        found = [p for name in self.names for p in self.values.get(name, ())]
        for w, start in found + self.words:
            if id(w) not in starts or start < starts[id(w)][1]:
                starts[id(w)] = (w, start)
        reads = [(w, _static_view(w), start) for w, start in starts.values()]
        added: list[list[Token]] = []
        posix = _READING.posix
        try:
            for w, text, start in reads + self.unquoted:
                if self.applied.get((id(w), text), start + 1) <= start:
                    continue  # read from this start or an earlier one already
                self.applied[id(w), text] = start
                if not EXPANDS.search(text, start):
                    continue
                for mode in dict.fromkeys((False, posix)):
                    _READING.posix = mode
                    subs = _expanding_subs(text, start, len(text))
                    w.subs += subs
                    added += subs
        finally:
            _READING.posix = posix
        return added


def _quote_removed(s: str) -> str:
    r"""Return s after quote removal, its `$'…'` decoded as bash decodes it.

    A `'…'` keeps its text, a `\` its character; a `"` is dropped. A quoting form
    each shell reads differently is taken as text either way: only more is read.
    """

    def one(m: re.Match[str]) -> str:
        if m[1] is not None:
            return ansi_c(m[1])
        return m[2] if m[2] is not None else m[3] or ""

    return QUOTING.sub(one, s)


def _static_view(w: Word) -> str:
    """Return w's text with each expansion as `0`: what bash may evaluate again.

    An expansion's own substitutions are read already; its quoted and literal text
    is not.
    """
    return "".join("0" if kind == "exp" else s for kind, s in w.parts)


def _second_evaluation(tokens: list[Token]) -> None:
    """Read the text on the line that bash evaluates a second time (_Evaluated).

    One pass over tokens, their words' substitutions and array elements, each token
    list once, then over the substitutions that gives, until it gives none: a static
    value of a name bash evaluates again (`${x@P}`, `PS4` under `set -x`, a name in
    arithmetic or given `-i`), and a word it evaluates again (a
    static arithmetic operand, a `printf -v`/`read`/`unset` name; any word from a
    subscript holding a substitution, whatever command it belongs to), gets the
    substitutions bash runs when it expands that text. A value assembled at run time
    is not on the line: not read.
    """
    found = _Evaluated()
    stack, seen = [tokens], set[int]()
    while stack:
        toks = stack.pop()
        if id(toks) not in seen:
            seen.add(id(toks))
            found.tokens(toks)
            for t in toks:
                if isinstance(t, Word):
                    stack += t.subs
                    for e in t.array or ():
                        found.word(e)
                        stack += e.subs
        if not stack:  # what bash evaluates again is walked in turn
            stack = found.apply()


def scan(
    text: str, i: int = 0, *, close: bool = False, cuts: list[int] | None = None
) -> tuple[list[Token], int]:
    """Return the words and operator strings of text[i:], and the index after them.

    With close, up to the `)` that closes a `$(`. With cuts, a list, the index after
    each list separator outside a subshell and a compound command is appended to it.
    When a `'` stands in a double-quoted `${…}`'s operand, the line is read a second
    time as `sh` and `bash --posix` read it (_Reading), and that reading's tokens are
    one more substitution of the word holding the `${` (else of the first word): what
    either shell runs is read, in two passes at most. A line holding more than READINGS
    extra readings raises TooManyReadingsError.
    """
    reading = _READING
    if reading.depth:
        return _scan(text, i, close=close, cuts=cuts)
    reading.depth, reading.text, reading.extra = 1, text, 0
    try:
        tokens, end = _scan(text, i, close=close, cuts=cuts)
        if reading.met:
            _spend(1)
            reading.posix = True
            words = [t for t in tokens if isinstance(t, Word)]
            holder = next(
                (
                    w
                    for w in words
                    if w.source is text and w.start <= reading.at < w.end
                ),
                words[0] if words else None,
            )
            if holder is not None:
                holder.subs.append(_scan(text, i, close=close, cuts=None)[0])
        if not close:
            _second_evaluation(tokens)
    finally:
        reading.depth, reading.posix, reading.met, reading.at = 0, False, False, -1
        reading.text, reading.bodies = "", {}
    return tokens, end


def _scan(
    text: str, i: int, *, close: bool, cuts: list[int] | None, cased: bool = False
) -> tuple[list[Token], int]:
    """Read text[i:] as scan() does, once: its tokens and the index after them.

    cased: as _Scanner takes it.
    """
    scanner = _Scanner(text, close=close, cuts=cuts, cased=cased)
    while i < scanner.n:
        i = scanner.step(i)
        if scanner.closed:
            return scanner.tokens, i
    scanner.at = scanner.n
    scanner.end_word()
    return scanner.tokens, scanner.n


def _split_assign(w: Word) -> Assign | None:
    """Return (name, value word) of a `NAME=value` word, else None."""
    if not w.parts or w.parts[0][0] != "lit":
        return None
    m = ASSIGN.match(w.parts[0][1])
    if not m:
        return None
    value = Word()
    value.subs, value.array = w.subs, w.array
    rest = w.parts[0][1][m.end() :]
    if rest:
        value.add("lit", rest)
    for kind, s in w.parts[1:]:
        value.add(kind, s)
    return m[0][:-1], value


def _tail(w: Word, n: int) -> Word | None:
    """Return the word w with its first n characters cut: the value of `-o/x`, `--o=x`.

    None when they do not all lie in its first, unexpanded part.
    """
    kind, first = w.parts[0]
    if kind == "exp" or len(first) < n:
        return None
    value = Word()
    value.subs = w.subs
    if first[n:]:
        value.add(kind, first[n:])
    for part_kind, s in w.parts[1:]:
        value.add(part_kind, s)
    return value


def _option(
    t: str, valued: set[str], flags: Iterable[str] = ()
) -> tuple[str | None, int | None]:
    """Return (option, cut) of an option word as getopt reads it.

    The valued option it sets, and how many characters precede the value it carries
    (None: the value is the next word); (None, None) for flags only; ("?", None) for a
    long option that is no unique prefix of a known one. `-fo x` sets -o; `-o/x`,
    `--output=x` and `--out=x` carry their value.
    """
    if t.startswith("--"):
        name, eq, _ = t.partition("=")
        known = valued | set(flags)
        hits = [name] if name in known else [o for o in known if o.startswith(name)]
        if len(hits) != 1:
            return "?", None
        if hits[0] not in valued:
            return None, None
        return hits[0], len(name) + 1 if eq else None
    for k in range(1, len(t)):
        if f"-{t[k]}" in valued:
            return f"-{t[k]}", (k + 1 if k + 1 < len(t) else None)
    return None, None


def _prefixed(assigns: list[Assign], found: Iterable[Event]) -> Iterator[Event]:
    """Return the events found, each command and opaque text run with assigns first."""
    for event in found:
        c = event[1]
        if c is not None and assigns:
            c.assigns = assigns + c.assigns
        yield event


class _Stop(NamedTuple):
    """The option that ends a wrapper's options: "?" (unknown), env's -S or -C."""

    opt: str
    value: Word | None
    after: list[Word]
    cut: int | None


def _one_option(name: str, rest: list[Word]) -> tuple[list[Word], _Stop | None]:
    """Read the option word rest[0] of wrapper name.

    Returns the words after it and its value, and the option when it ends the
    wrapper's options.
    """
    opt, cut = _option(rest[0].text, WRAPPERS[name], FLAGS_LONG.get(name, ()))
    if opt is None:
        return rest[1:], None
    if opt == "?":
        return rest, _Stop(opt, None, [], None)
    if cut is None:
        value, after = (rest[1:2] or [None])[0], rest[2:]
    else:
        value, after = _tail(rest[0], cut), rest[1:]
    if name == "env" and opt not in ("-u", "--unset"):
        return after, _Stop(opt, value, after, cut)
    return after, None


def _skip_options(
    name: str, rest: list[Word], assigns: list[Assign]
) -> tuple[list[Word], _Stop | None]:
    """Read the options of wrapper name, and their values, from rest.

    Returns the words after them and the option that ends them, if any. env's
    `NAME=value` words are appended to assigns.
    """
    positional, stops = POSITIONAL.get(name, 0), WRAPPER_STOPS.get(name, ())
    while rest:
        t = rest[0].text
        if t in stops:
            break
        if t == "--":
            return rest[1:], None
        if name == "env" and t == "-":
            # `env -` is `env -i`
            rest = rest[1:]
            continue
        if t.startswith("-") and t != "-":
            rest, stop = _one_option(name, rest)
            if stop is not None:
                return rest, stop
            continue
        if name == "env" and (a := _split_assign(rest[0])):
            assigns.append(a)
            rest = rest[1:]
        elif positional:
            positional -= 1
            rest = rest[1:]
        else:
            break
    return rest, None


def _split_string(
    value: Word | None, after: list[Word], assigns: list[Assign]
) -> Iterator[Event]:
    """Return the events of `env -S '<cmd line>'`.

    It splits a string, reading escapes and `${VAR}` in it that a shell does not.
    """
    line = [w for w in [value, *after] if w is not None]
    text = " ".join(w.text for w in line)
    static = value is not None and all(w.static for w in line)
    if static and not re.search(r"[\\$]", text):
        # env reads the split words as its own options and command: `env -S '-i git'
        # push` runs git with a cleared environment
        yield from _prefixed(assigns, _parse(scan(f"env {text}")[0]))
        return
    what = "`env -S` of a string it rewrites"
    # every escape read as a separator (`\_`, `\t`; `\c` ends it), so `git\_push` names
    # push; a `${VAR}` it fills in is held outright
    seen = [*line, literal(re.sub(r"\\.", " ", text))]
    opaque = Opaque(what, words=seen, assigns=assigns)
    opaque.held = "$" in text
    yield "opaque", opaque


def _stopped(
    name: str, rest: list[Word], stop: _Stop, assigns: list[Assign]
) -> Iterator[Event]:
    """Return the events of wrapper name whose options end at stop."""
    if stop.opt == "?":
        # it may take the next word as its value or not: the command is unknown
        what = f"`{name}` with an option {rest[0].text} the reader does not know"
        opaque = Opaque(what, words=rest, assigns=assigns)
        opaque.option = rest[0].text
        yield "opaque", opaque
    elif stop.opt in ("-S", "--split-string"):
        yield from _split_string(stop.value, stop.after, assigns)
    else:
        # `env -C <dir> cmd` runs cmd there
        yield "open", None
        if stop.value is None and stop.cut is not None:
            yield "opaque", Opaque("`env -C` of a computed directory")
        elif stop.value is not None:
            yield "cmd", Cmd([], [literal("cd"), stop.value])
        after = stop.after
        if after and after[0].text.startswith("-"):
            # env reads its options on after the directory: `env -C d -i cmd`
            after = [literal(name), *after]
        yield from _prefixed(assigns, _command(after))
        yield "close", None


def _wrapped(
    name: str, words: list[Word], assigns: list[Assign]
) -> Generator[Event, None, list[Word] | None]:
    """Yield the events of wrapper name that ends the command.

    Returns the words it runs as the command, None when it ends the command.
    """
    rest, stop = _skip_options(name, words[1:], assigns)
    if stop is not None:
        yield from _stopped(name, rest, stop, assigns)
        return None
    if rest and rest[0].text in WRAPPER_STOPS.get(name, ()):
        yield "cmd", Cmd(assigns, words)
        return None
    if name == "coproc":
        # `coproc NAME { …; }`: a NAME before a compound command names the coprocess
        if len(rest) > 1 and rest[1].static and rest[1].text in KEYWORDS:
            rest = rest[1:]
        yield from _prefixed(assigns, _command(rest))
        return None
    return rest


def _shell(
    name: str, words: list[Word], assigns: list[Assign], fed: Word | str | None
) -> Iterator[Event]:
    """Return the events of a shell run on a `-c` string, a script or stdin.

    fed is the file its stdin reads (fed_script), which it runs as its script, or the
    static text its stdin reads, kept on the opaque stdin event as fed_text.
    """
    fed_text = fed if isinstance(fed, str) else None
    fed = fed if isinstance(fed, Word) else None
    i = 1
    shell_c = shell_s = False
    while i < len(words) and words[i].text[:1] in "-+" and words[i].text != "--":
        t = words[i].text
        shell_c |= not t.startswith("--") and "c" in t
        shell_s |= t.startswith("-") and not t.startswith("--") and "s" in t
        i += 2 if t in SHELL_VALUED else 1
    # `--` ends the options: the next word is the `-c` string or the script
    if i < len(words) and words[i].text == "--":
        i += 1
    if shell_c and i < len(words) and words[i].static:
        yield "open", None
        yield from _prefixed(assigns, _parse(scan(words[i].text)[0]))
        yield "close", None
    elif not shell_c and fed and (shell_s or i >= len(words) or words[i].text == "-"):
        what = f"`{name}` running {fed.text} fed on stdin"
        opaque = Opaque(what, fed, assigns=assigns, fed_to=name)
        opaque.shell = name
        yield "opaque", opaque
    elif shell_c or shell_s or i >= len(words) or words[i].text == "-":
        what = f"`{name}` running a computed string or stdin"
        opaque = Opaque(what, words=words[i:], assigns=assigns)
        opaque.fed_text = None if shell_c else fed_text
        opaque.shell = name
        yield "opaque", opaque
    else:
        what = f"`{name}` running a script"
        opaque = Opaque(what, words[i], assigns=assigns)
        opaque.args = words[i + 1 :]
        opaque.shell = name
        yield "opaque", opaque


def _eval(
    words: list[Word], assigns: list[Assign], name: str = "eval"
) -> Iterator[Event]:
    """Return the events of an `eval` of its words; name, the command evaluating."""
    if all(w.static for w in words[1:]):
        text = " ".join(w.text for w in words[1:])
        yield from _prefixed(assigns, _parse(scan(text)[0]))
    else:
        what = f"`{name}` of a computed string"
        opaque = Opaque(what, words=words[1:], assigns=assigns)
        opaque.evaluated_by = name
        yield "opaque", opaque


# mapfile's and readarray's options that take a value, joined or the next word
MAPFILE_VALUED = frozenset("cdnOsuC")


def _trap_action(rest: list[Word]) -> list[Word]:
    """Return the words of a `trap` with operands rest that bash may run as its action.

    After one `--`, when a signal follows it and it neither resets (`-`, one operand)
    nor ignores (empty); none after an option (`-p`, `-l`). A computed word where the
    action or an option stands may be either, or expand to nothing: it and every word
    after it, each read as `eval`'s operand is.
    """
    option = bool(rest) and rest[0].text.startswith("-") and rest[0].text != "-"
    if rest and rest[0].static and rest[0].text == "--":
        rest, option = rest[1:], False
    elif option and rest[0].static:
        return []
    if len(rest) < 2 or (rest[0].static and rest[0].text in ("-", "")):  # noqa: PLR2004 - an action and a signal
        return []
    if not rest[0].static:
        # a computed option is not the action; a computed action is read as before
        return rest[int(option) :]
    return [rest[0]]


def _mapfile_callback(rest: list[Word]) -> list[Word]:
    """Return the words of a `mapfile` with operands rest that may be its `-C` callback.

    The callback past the options before it (`-C cb`, `-Ccb`); none past an unknown
    option. A computed option word may be `-C`: every word after it.
    """
    i = 0
    while i < len(rest) and (not rest[i].static or rest[i].text.startswith("-")):
        if not rest[i].static:
            return rest[i + 1 :]
        t = rest[i].text
        for k, c in enumerate(t[1:], 1):
            if c == "t":
                continue
            if c not in MAPFILE_VALUED:
                return []
            value = _tail(rest[i], k + 1) if k + 1 < len(t) else None
            if value is None:
                i += 1
                value = rest[i] if i < len(rest) else None
            if c == "C":
                return [value] if value is not None else []
            break
        i += 1
    return []


def _evaluated_operand(name: str, words: list[Word]) -> list[Word]:
    """Return the operands of a `trap` or `mapfile` bash may evaluate as code.

    `trap`'s action (_trap_action); `mapfile`'s and `readarray`'s `-C` callback
    (_mapfile_callback).
    """
    if name == "trap":
        return _trap_action(words[1:])
    if name in ("mapfile", "readarray"):
        return _mapfile_callback(words[1:])
    return []


def _evaluated(
    name: str, words: list[Word], assigns: list[Assign], via: list[str]
) -> Iterator[Event]:
    """Return the events of the code a builtin named name evaluates, as `eval` runs it.

    Each `trap` action or `mapfile -C` callback it may run (_evaluated_operand), name
    in via while its events are read; none for any other command.
    """
    for w in _evaluated_operand(name, words):
        via.append(name)
        yield from _eval([words[0], w], assigns, name)
        _ = via.pop()


def _skip_keywords(words: list[Word]) -> list[Word]:
    """Return words after the keywords before the command.

    `function f { …` runs its body here; `time -p`.
    """
    while words and words[0].static and words[0].text in KEYWORDS | {"function"}:
        t = words[0].text
        words = words[2:] if t == "function" else words[1:]
        while t == "time" and words and words[0].text in ("-p", "--"):
            words = words[1:]
    return words


def _define(words: list[Word], aliases: dict[str, Word]) -> None:
    """Record each `NAME=VALUE` of an `alias` command; a computed VALUE as it is."""
    for w in words:
        if m := re.match(r"([^=/$`'\"\\\s]+)=", w.text):
            value = literal(w.text[m.end() :]) if w.static else _tail(w, m.end())
            aliases[m[1]] = value or w


def _aliased(
    words: list[Word], assigns: list[Assign], aliases: dict[str, Word] | None
) -> list[Word] | Opaque:
    """Return words with an alias the text defined run in place of the first.

    Bash reads an alias only for a bare, unquoted first word. An alias of a command
    list or a computed value, and one bash reads on as an alias (its body ends in a
    blank, or starts with another alias), is an Opaque of its words. Without aliases (a
    command another runs), words as they are.
    """
    if aliases is None or not words:
        return words
    head = words[0]
    if head.static and head.text == "alias":
        _define(words[1:], aliases)
    if not all(k == "lit" for k, _ in head.parts) or head.text not in aliases:
        return words
    value = aliases[head.text]
    body = scan(value.text)[0] if value.static else [value]
    found = [t for t in body if isinstance(t, Word)]
    chained = value.text.endswith((" ", "\t")) or (
        bool(found) and found[0].text != head.text and found[0].text in aliases
    )
    if value.static and len(found) == len(body) and not chained:
        return [*found, *words[1:]]
    what = f"alias `{head.text}` of a command list, another alias or a computed value"
    return Opaque(what, words=[*found, *words[1:]], assigns=assigns)


def _alias_read(
    written: list[Word],
    words: list[Word],
    assigns: list[Assign],
    aliases: dict[str, Word] | None,
    fed: Word | str | None,
) -> Generator[Event, None, list[Word] | None]:
    """Yield the reading of written, the command as typed, when an alias names it.

    Bash applies no alias without `expand_aliases`, nor on the line that defines it,
    so an alias only adds a reading. Return the words the alias gives (words when
    none does), None when it is opaque: its event is yielded.
    """
    aliased = _aliased(words, assigns, aliases)
    if aliased is not words:
        yield from _command(written, fed)
    if isinstance(aliased, Opaque):
        yield "opaque", aliased
        return None
    return aliased


def _listed(words: list[Word]) -> bool:
    """Return whether words are a `for` or `select` loop's head with a list."""
    return (
        bool(words[3:])
        and all(w.static for w in words[:3])
        and words[0].text in ("for", "select")
        and re.fullmatch(r"[A-Za-z_]\w*", words[1].text) is not None
        and words[2].text == "in"
    )


def _command(
    words: list[Word],
    fed: Word | str | None = None,
    aliases: dict[str, Word] | None = None,
) -> Iterator[Event]:
    """Return the events of the words of one simple command.

    fed is the file a shell it runs reads on stdin (fed_script); aliases, those the
    text defined before it, which an `alias` command adds to. Each command run through
    a wrapper or `eval` has it in its via.
    """
    head = _skip_keywords(words)
    if _listed(head):
        # `for V in a b`: one assignment of V, to each value of its list in turn
        listed = Cmd([(head[1].text, w) for w in head[3:]], [])
        listed.listed = True
        yield "cmd", listed
        return
    via: list[str] = []
    for event in _unwrapped(words, fed, aliases, via):
        c = event[1]
        if isinstance(c, Cmd) and via:
            c.via = (*via, *c.via)
        yield event


def _unwrapped(
    words: list[Word],
    fed: Word | str | None,
    aliases: dict[str, Word] | None,
    via: list[str],
) -> Iterator[Event]:
    """Return the events of one simple command, as _command reads them.

    Each wrapper it passes is appended to via before the events it runs.
    """
    words = _skip_keywords(words)
    if not words or (words[0].static and words[0].text in NOT_COMMANDS):
        return
    written = words
    assigns: list[Assign] = []
    while words and (a := _split_assign(words[0])):
        assigns.append(a)
        words = words[1:]
    aliased = yield from _alias_read(written, words, assigns, aliases, fed)
    if aliased is None:
        return
    words = aliased
    while words:
        name = words[0].text.rpartition("/")[2]
        if name in WRAPPERS:
            via.append(name)
            rest = yield from _wrapped(name, words, assigns)
            if rest is None:
                return
            words = rest
            continue
        if name in SHELLS:
            yield from _shell(name, words, assigns, fed)
            return
        if name == "eval":
            via.append(name)
            yield from _eval(words, assigns)
            return
        if name in ("source", "."):
            script = words[1] if len(words) > 1 else None
            what = f"`{name}` of a script"
            yield "opaque", Opaque(what, script, sourced=True, assigns=assigns)
            return
        # a trap action or mapfile callback runs as `eval` runs its string; the
        # builtin's own command stays, as shell state
        yield from _evaluated(name, words, assigns, via)
        break
    cmd = Cmd(assigns, words)
    cmd.fed = fed if isinstance(fed, Word) else None
    cmd.fed_text = fed if isinstance(fed, str) else None
    yield "cmd", cmd


def command_events(words: list[Word]) -> list[Event]:
    """Return the events of one simple command's words, as events() reads a command.

    For a command another runs (`sudo bash -c '…'`): its shell, `eval` and wrappers
    unwrapped.
    """
    return list(_command(words))


def _nesting(words: list[Word]) -> int:
    """Return how far the compound-command keywords words open with change the nesting.

    `function f { …` and `coproc NAME { …`: the `{` after the name opens the body.
    """
    head = words[0].text if words and words[0].static else ""
    skip = 0
    if head == "function":
        skip = 2
    elif head == "coproc":
        named = any(w.static and w.text in KEYWORDS for w in words[2:3])
        skip = 2 if named else 1
    nest = 0
    for w in words[skip:]:
        if not (w.static and w.text in KEYWORDS | NOT_COMMANDS):
            break
        nest += (w.text in OPENERS) - (w.text in CLOSERS)
    return nest


def _command_events(
    words: list[Word],
    last: str | None,
    fed: Word | str | None,
    aliases: dict[str, Word],
) -> list[Event]:
    """Return the events of a simple command's words, after the operator last.

    fed and aliases as _command reads them.
    """
    out: list[Event] = []
    for event in _command(words, fed, aliases):
        c = event[1]
        if isinstance(c, Cmd) and c.after is None:
            # the "cmd" events; a `bash -c` or `eval` body keeps its own operators
            # after its first command
            c.after = last
        out.append(event)
    return out


def _fed_events(
    words: list[Word],
    last: str | None,
    stdin: list[tuple[Redirect, Word]],
    piped: list[Word] | None,
    aliases: dict[str, Word],
) -> list[Event]:
    """Return the events of a simple command's words, with the file its shell reads.

    stdin and piped as fed_script reads them; last and aliases as _command_events
    reads them.
    """
    # a group's or loop's stdin is set after its body: `cat f | { bash; } <<< x`
    whole = words and words[0].text not in KEYWORDS
    fed = fed_script(stdin, piped if whole else None, text=True)
    return _command_events(words, last, fed, aliases)


def _element(element: list[Event], before: str | None, op: str | None) -> list[Event]:
    """Return a list element's events, in a subshell when a pipe or `&` joins it."""
    if before in ASYNC or op in ASYNC:
        return [("open", None), *element, ("close", None)]
    return element


class _Joints:
    """The pipelines of one token list's elements, as _parse reads them (At).

    inner, whether the element being read holds a pipe or `&` inside a compound
    command; background, whether it starts a `coproc`.
    """

    def __init__(self) -> None:
        """Start before the list's first element."""
        self.pipe: Pipeline = Pipeline()
        self.k: int = -1
        self.piped: bool = False
        self.inner: bool = False
        self.background: bool = False

    def mark(self, element: list[Event], op: str | None) -> None:
        """Give each command of an element its place (Cmd.at); op, the one after it."""
        found = [e for _, e in element if e is not None]
        if not found:  # `a |` before a newline: the pipeline goes on
            return
        if not self.piped:
            self.pipe, self.k = Pipeline(), -1
        self.k += 1
        inner = Pipeline() if self.inner else None
        if inner is not None:
            inner.background = True
        for j, e in enumerate(found):
            own = ((inner, j),) if inner is not None else ()
            e.at = ((self.pipe, self.k), *own, *e.at)
        self.piped = op in ("|", "|&")
        if op == "&" or self.background:
            self.pipe.background = True
        self.inner = self.background = False


def _parse(tokens: list[Token]) -> list[Event]:
    """Return the events of a token list.

    Each command of a pipeline, and a list run with `&`, runs in a subshell of its own,
    so a `cd` in it leaves the next command where it was. A simple command's stdin
    redirects and the words of the one piped into it say what a shell in it reads
    (fed_script); an `alias` defines a name for the commands after it in these tokens.
    Each command knows where it runs (Cmd.at).
    """
    out: list[Event] = []
    element: list[Event] = []
    words: list[Word] = []
    redirect: Redirect | None = None
    nest = 0
    before: str | None = None
    last: str | None = None
    stdin: list[tuple[Redirect, Word]] = []
    redirs: list[tuple[Redirect, Word]] = []
    piped: list[Word] | None = None
    aliases: dict[str, Word] = {}
    joints = _Joints()
    for t in tokens:
        if isinstance(t, str):
            if isinstance(t, Redirect):
                redirect = t
                continue
            nest += _nesting(words)
            joints.background |= _detached(words)
            found = _fed_events(words, last, stdin, piped, aliases)
            element = _redirected(element, found, redirs)
            piped = words if t == "|" else None
            words, stdin, redirs = [], [], []
            if t in ("(", ")"):
                nest += 1 if t == "(" else -1
                element.append(("open", None) if t == "(" else ("close", None))
                continue
            if nest <= 0:
                joints.mark(element, t)
                out += _element(element, before, t)
                element, before = [], t
            else:
                joints.inner |= t in ASYNC
            last = t
            continue
        for sub in t.subs:
            element.append(("open", None))
            element += _parse(sub)
            element.append(("close", None))
        if redirect:
            redirs.append((redirect, t))
            if redirect.stdin:
                stdin.append((redirect, t))
            redirect = None
        else:
            words.append(t)
    joints.background |= _detached(words)
    found = _fed_events(words, last, stdin, piped, aliases)
    element = _redirected(element, found, redirs)
    joints.mark(element, None)
    out += _element(element, before, None)
    return out


def _detached(words: list[Word]) -> bool:
    """Return whether a simple command runs beside the commands after it.

    A `coproc`, or a `setsid` without `-w` (`--wait`), which forks and returns when it
    leads its process group, either after the wrappers before it (`nice setsid …`).
    env's options go on after `-C dir`; any other option that ends a wrapper's options
    (`-S`, one the reader does not know) may hide a setsid: it counts as one.
    """
    rest = words
    while rest and (name := rest[0].text.rpartition("/")[2]) in WRAPPERS:
        after, stop = _skip_options(name, rest[1:], [])
        opts = rest[1 : len(rest) - len(after)]
        waits = any(
            w.text.startswith("--w") or re.fullmatch(r"-[a-z]*w[a-z]*", w.text)
            for w in opts
        )
        if name == "coproc" or (name == "setsid" and not waits):
            return True
        if stop is not None and stop.opt not in ("-C", "--chdir"):
            return True
        rest = after if stop is None else [rest[0], *after]
    return False


def _redirected(
    element: list[Event], found: list[Event], redirs: list[tuple[Redirect, Word]]
) -> list[Event]:
    """Return element with the events found after it, each command holding redirs.

    A simple command that runs nothing (`}`, `done`, the redirects after a `)`)
    redirects the commands of the element it closes.
    """
    to = found if any(e is not None for _, e in found) else element
    for _, e in to if redirs else ():
        if e is not None:
            e.redirects = (*e.redirects, *redirs)
    return [*element, *found]


def events(text: str, *, pipes: bool = True) -> list[Event]:
    """Return the events of the command text.

    ("open" | "close", None) around each subshell, ("cmd", Cmd) for each simple command
    and ("opaque", what) for text run that cannot be read. A shell is fed FILE (`bash <
    FILE`, `cat FILE | bash`) only with pipes (nothing ran before this text) where the
    text is that shell alone (lone_fed): else each shell a file would feed is held as
    one running stdin.
    """
    tokens = scan(text)[0]
    found = _parse(tokens)
    if REDEFINES.search(text):
        # a function or alias may make `echo` or `printf` print anything; the text
        # of a heredoc or here-string stays as written
        for _, c in found:
            if c is not None and not isinstance(c.fed_text, HeredocText):
                c.fed_text = None
    if pipes and lone_fed(tokens):
        return found
    out: list[Event] = []
    for event in found:
        c = event[1]
        if isinstance(c, Opaque) and c.fed_to:
            stdin = Opaque(f"`{c.fed_to}` running a computed string or stdin")
            stdin.assigns, stdin.held, stdin.redirects = c.assigns, True, c.redirects
            stdin.at, stdin.shell = c.at, c.fed_to
            out.append(("opaque", stdin))
        else:
            out.append(event)
    return out


def words(text: str) -> list[Word]:
    """Return every word of text with its quotes and escapes read.

    Redirect targets and the words of each `$( )` included: what a check for a name in
    the text should search. A static word that still holds shell syntax (a `bash -c` or
    `eval` string) is read again, as deep as it nests: reading a word only drops quotes
    and escapes, so each level is shorter until one reads as itself.
    """
    out: list[Word] = []

    def collect(tokens: list[Token], text: str) -> None:
        for t in tokens:
            if not isinstance(t, str):
                out.append(t)
                for sub in t.subs:
                    collect(sub, text)
                if t.static and t.text != text and SYNTAX.search(t.text):
                    collect(scan(t.text)[0], t.text)

    collect(scan(text)[0], text)
    return out


def elements(text: str) -> list[str]:
    """Return the text of each element of text's top-level lists.

    A heredoc's body with its command: a subshell, a `{ }` group, `if … fi`,
    `case … esac` and `do … done` stay whole, with the redirects on them.
    """
    cuts: list[int] = []
    _ = scan(text, cuts=cuts)
    out: list[str] = []
    start = 0
    for end in [*cuts, len(text)]:
        out.append(text[start:end])
        start = end
    return [part for part in out if part.strip()]


class FunctionDef(NamedTuple):
    """A shell function a text defines.

    name, its name; body, the text of its `{ }` group from the `{` to the `}`, or, for
    any other compound command or a definition with a redirect, the text from the end
    of the name to the end of the text: more than the body, never less; start, the
    offset of the name in the text; top, whether the definition is an item of the
    text's top-level list that the shell runs in its own process (a script's column-0
    definition), not after `&&` or `||`, in a pipeline or in the background.
    """

    name: str
    body: str
    start: int
    top: bool


def _bare(t: Token | None, *texts: str) -> bool:
    """Whether t is an unquoted word whose text is one of texts."""
    return (
        isinstance(t, Word)
        and len(t.parts) == 1
        and t.parts[0][0] == "lit"
        and t.parts[0][1] in texts
    )


# What an open `case` reads next, as _Heads follows it: its subject, its `in`, the
# start of a clause's patterns, the rest of them, or the clause's commands
CaseState = Literal["subject", "in", "pattern", "patterns", "body"]
# The operators that end a list item, and those that also join one to the next
ITEM_ENDS = frozenset({";", "\n", "&"})
ITEM_OPS = ITEM_ENDS | {"&&", "||", "|", "|&"}


class _Heads:
    """Where bash reads a reserved word in one token list, and how deep each token sits.

    heads: the index of each word standing where bash's parser accepts a reserved word
    (a command's first word; the word after a list operator, `(`, `)`, a reserved word
    or a `function`/`coproc` name); never a `case` pattern, a `[[ ]]` operand or a
    redirect's target. Only an unquoted word there is one. depths: for each token, the
    subshells and compound commands open before it. groups: the index of each `{`'s
    `}`, by the `{`'s index.
    """

    def __init__(self, tokens: list[Token]) -> None:
        """Read tokens once."""
        self.heads: set[int] = set()
        self.depths: list[int] = []
        self.groups: dict[int, int] = {}
        # the openers of what is open, innermost last
        self.opened: list[int] = []
        self.pos: bool = True
        self.test: bool = False
        self.target: bool = False
        # `function` or `coproc` read: its name may come next
        self.named: str = ""
        self.globs: int = 0
        self.cases: list[CaseState] = []
        for i, t in enumerate(tokens):
            self.depths.append(len(self.opened))
            if isinstance(t, Word):
                self.word(i, t, tokens)
            else:
                self.operator(i, t, tokens)

    def close(self, i: int, tokens: list[Token]) -> None:
        """Close what is open innermost at the closer tokens[i]."""
        if not self.opened:
            return
        k = self.opened.pop()
        if _bare(tokens[k], "{") and _bare(tokens[i], "}"):
            self.groups[k] = i

    def operator(self, i: int, t: str, tokens: list[Token]) -> None:
        """Read the operator t at index i of tokens."""
        case = self.cases[-1] if self.cases else ""
        prev = tokens[i - 1] if i else None
        if self.test:
            return
        if isinstance(t, Redirect):
            self.target = True
        elif case in ("pattern", "patterns"):
            self.pattern(t, prev)
        else:
            if case == "body" and (t == ";;" or (t == "&" and prev == ";")):
                self.cases[-1] = "pattern"
            if t == "(":
                self.opened.append(i)
            elif t == ")":
                self.close(i, tokens)
            self.pos, self.named = True, ""

    def pattern(self, t: str, prev: Token | None) -> None:
        """Read the operator t among a clause's patterns, after the token prev.

        `|` joins them, an extglob's parentheses nest, the first `)` outside them ends
        them.
        """
        glob = isinstance(prev, Word) and prev.text.endswith(tuple("@!*+?"))
        if t == "(" and (self.globs or glob):
            self.globs += 1
        elif t == ")" and self.globs:
            self.globs -= 1
        elif t == ")":
            self.cases[-1], self.pos = "body", True
            return
        if t in ("(", ")"):
            self.cases[-1] = "patterns"

    def word(self, i: int, t: Word, tokens: list[Token]) -> None:
        """Read the word t at index i of tokens."""
        case = self.cases[-1] if self.cases else ""
        if self.test:
            if _bare(t, "]]"):
                self.test, self.pos = False, True
        elif self.target:
            self.target = self.pos = False
        elif case == "subject" or (case == "in" and _bare(t, "in")):
            self.cases[-1] = "in" if case == "subject" else "pattern"
        elif case == "pattern" and _bare(t, "esac"):
            _ = self.cases.pop()
            self.close(i, tokens)
            self.pos = True
        elif case in ("in", "pattern", "patterns"):
            if case != "in":
                self.cases[-1] = "patterns"
        elif self.named == "function":
            self.named, self.pos = "", True
        elif self.pos:
            self.heads.add(i)
            self.reserved(i, t, tokens)

    def reserved(self, i: int, t: Word, tokens: list[Token]) -> None:
        """Read the word t at index i of tokens, where a reserved word may stand."""
        case = self.cases[-1] if self.cases else ""
        prev = tokens[i - 1] if i else None
        self.pos = self.named == "coproc" or _bare(t, *KEYWORDS)
        self.named = ""
        if _bare(t, *OPENERS):
            self.opened.append(i)
        elif _bare(t, "}", "fi", "done") or (_bare(t, "esac") and case == "body"):
            self.close(i, tokens)
        if _bare(t, "case"):
            self.cases.append("subject")
        elif _bare(t, "esac") and case == "body":
            _ = self.cases.pop()
        elif _bare(t, "[["):
            self.test = True
        elif _bare(t, "function", "coproc"):
            self.named = t.text
            self.pos = t.text == "coproc"
        elif _bare(prev, "time", "-p") and _bare(t, "-p", "--"):
            self.pos = True


def _header(tokens: list[Token], i: int) -> tuple[Word, int] | None:
    """Return the name of a function whose definition starts at tokens[i].

    With it, the index after the header; None when no definition starts there.
    """
    t = tokens[i]
    if _bare(t, "function"):
        name = tokens[i + 1] if i + 1 < len(tokens) else None
        j = i + 4 if tokens[i + 2 : i + 4] == ["(", ")"] else i + 2
    elif not _bare(t, *KEYWORDS, *NOT_COMMANDS, "coproc"):
        name, j = t, i + 3
        if tokens[i + 1 : j] != ["(", ")"]:
            return None
    else:
        return None
    if not isinstance(name, Word) or not name.static:
        return None
    return name, j


def _items(tokens: list[Token], depths: list[int]) -> tuple[list[int], list[int]]:
    """Return where the next list operator and the next item end stand at depth 0.

    For each index of tokens, the index of the first of ITEM_OPS and of ITEM_ENDS at or
    after it outside every subshell and compound command; len(tokens) for none.
    """
    n = len(tokens)
    ops, ends = [n] * (n + 1), [n] * (n + 1)
    for k in range(n - 1, -1, -1):
        t = tokens[k]
        listed = depths[k] == 0 and isinstance(t, str) and not isinstance(t, Redirect)
        ops[k] = k if listed and t in ITEM_OPS else ops[k + 1]
        ends[k] = k if listed and t in ITEM_ENDS else ends[k + 1]
    return ops, ends


def _body(tokens: list[Token], close: int | None, j: int) -> str:
    """Return the text of the `{ }` group from tokens[j] to tokens[close].

    Empty when close is None or a redirect follows the `}`: the shell performs that
    redirect each time the function runs, so the group alone is not all it runs.
    """
    if close is None or any(
        isinstance(t, Redirect) for t in tokens[close + 1 : close + 2]
    ):
        return ""
    open_, end = tokens[j], tokens[close]
    if not (isinstance(open_, Word) and isinstance(end, Word) and open_.source):
        return ""
    return open_.source[open_.start : end.end]


def _alone(
    tokens: list[Token], items: tuple[list[int], list[int]], i: int, j: int
) -> bool:
    """Return whether the definition at tokens[i] is a list item run in its process.

    items as _items returns them; j, the index of its compound command. It follows
    the text's start, a `;` or a newline, and no pipe joins it and no `&` ends its item.
    """
    n = len(tokens)
    first, last = items[0][j], items[1][j]
    return (
        (i == 0 or tokens[i - 1] in ("\n", ";"))
        and (first == n or tokens[first] not in ("|", "|&"))
        and (last == n or tokens[last] != "&")
    )


def _defs(
    tokens: list[Token],
    text: str,
    out: dict[int, FunctionDef],
    seen: set[int],
    *,
    own: bool,
) -> None:
    """Add each function tokens define to out by its start, then those of their subs.

    own: whether tokens are text's own list, not a substitution's; seen, the ids of the
    token lists read already.
    """
    seen.add(id(tokens))
    found = _Heads(tokens)
    n = len(tokens)
    items = _items(tokens, found.depths) if own else None
    for i in sorted(found.heads):
        header = _header(tokens, i)
        if header is None or header[0].source is not text:
            continue
        name, j = header
        while j < n and tokens[j] == "\n":
            j += 1
        body = _body(tokens, found.groups.get(j), j) or text[name.end :]
        top = items is not None and found.depths[i] == 0 and _alone(tokens, items, i, j)
        _ = out.setdefault(name.start, FunctionDef(name.text, body, name.start, top))
    for t in tokens:
        if isinstance(t, Word):
            for sub in t.subs:
                if id(sub) not in seen:
                    _defs(sub, text, out, seen, own=False)


def function_defs(text: str) -> list[FunctionDef]:
    """Return each shell function text defines, nested ones too, in the text's order.

    Read from scan()'s tokens as bash's parser reads a definition: `f() …`,
    `function f …` and `function f() …` where a command starts, then its compound
    command; quoted text, a `case` pattern and a `[[ ]]` operand define nothing. A
    definition inside a `$( )` is listed, never top. Raises as scan() does.
    """
    out: dict[int, FunctionDef] = {}
    _defs(scan(text)[0], text, out, set(), own=True)
    return sorted(out.values(), key=lambda d: d.start)


OUTPUTS = {">", ">>", ">|", "&>", "&>>"}
# Every shell whose `-c` operand or fed text redirects() reads as shell code.
ANY_SHELL = SHELLS | {"mksh", "yash", "fish"}


def _writes(op: str, target: Word) -> bool:
    """Whether the redirect op writes its target.

    `<>` opens its file to write, `>&` one that names no descriptor.
    """
    return (
        op in OUTPUTS
        or op == "<>"
        or (op == ">&" and not re.fullmatch(r"\d+-?|-", target.text))
    )


def _runs_shell(words: list[Word]) -> bool:
    """Whether a word of the command is a shell of ANY_SHELL, by basename."""
    return any(w.text.rsplit("/", 1)[-1] in ANY_SHELL for w in words)


def _shell_operand(words: list[Word]) -> bool:
    """Whether the next word is a string a shell runs: after `eval`, or a shell's `-c`.

    words are the command's words before that string; `-c` may sit in a cluster (`-ec`).
    """
    if not words:
        return False
    if words[0].text == "eval":
        return True
    return bool(re.fullmatch(r"-[A-Za-z]*c[A-Za-z]*", words[-1].text)) and _runs_shell(
        words[:-1]
    )


def _shell_text(
    t: Word, op: str | None, before: list[Word], *, every_string: bool
) -> str | None:
    """Return the text of word t a shell runs as code, None when none does.

    op is the redirect t is the target of, before the command's words up to t: a
    here-string or heredoc fed to a shell, a shell's `-c` operand or `eval`'s string,
    or with every_string any static word.
    """
    if op and _runs_shell(before) and (fed := _fed_text(Redirect(op), t)) is not None:
        return fed
    if t.static and (every_string or _shell_operand(before[:-1])):
        return t.text
    return None


def redirects(
    text: str, *, every_string: bool = False
) -> list[tuple[Word, list[Word]]]:
    """Return (target word, the words of the command before it) of each output redirect.

    `$( )` included; a static string with shell syntax is read as shell only when it is
    a shell's `-c` operand, a here-string or heredoc fed to a shell, or follows `eval`,
    or for every string with every_string (a string git or a wrapper may run as shell).
    The words are only `}` after a group and none after a `)`; an operator after a
    dangling redirect ends it.
    """
    out: list[tuple[Word, list[Word]]] = []

    def collect(tokens: list[Token], text: str) -> None:
        before: list[Word] = []
        op: str | None = None
        for t in tokens:
            if isinstance(t, str):
                if t in REDIRECTS:
                    op = t
                else:
                    before = []
                    op = None
                continue
            if op and _writes(op, t):
                out.append((t, list(before)))
            if not op:
                before.append(t)
            fed = _shell_text(t, op, before, every_string=every_string)
            op = None
            for sub in t.subs:
                collect(sub, text)
            if fed is not None and fed != text and SYNTAX.search(fed):
                collect(scan(fed)[0], fed)

    collect(scan(text)[0], text)
    return out


GitOptions = list[tuple[str, Word | None]]


def git_args(cmd: Cmd) -> tuple[GitOptions, str | None, list[Word]] | None:
    """Return (git's own options, subcommand, its argument words) when cmd runs git.

    The options as [(option, value or None)]; the subcommand is None when its word is
    not static. None when cmd does not run git.
    """
    if cmd.name != "git":
        return None
    words, i = cmd.words, 1
    opts: GitOptions = []
    valued = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--super-prefix"}
    valued.add("--config-env")
    while i < len(words) and words[i].text.startswith("-"):
        t = words[i].text
        if t in valued and i + 1 < len(words):
            opts.append((t, words[i + 1]))
            i += 2
        else:
            opts.append((t, None))
            i += 1
    if i >= len(words):
        return opts, "", []
    return opts, words[i].text if words[i].static else None, words[i + 1 :]


# git subcommands' long options whose value git runs through a shell: the program for
# the remote end (`--upload-pack='x; git-upload-pack'`, `--exec`) and grep's pager
# (`--open-files-in-pager`); and their short options that take a value, the one naming
# that line first (clone's `-u`, grep's `-O`).
GIT_SHELL_OPTIONS = {
    "fetch": ("--upload-pack",),
    "pull": ("--upload-pack",),
    "remote": ("--upload-pack",),
    "clone": ("--upload-pack",),
    "fetch-pack": ("--upload-pack", "--exec"),
    "ls-remote": ("--upload-pack", "--exec"),
    "archive": ("--exec",),
    "grep": ("--open-files-in-pager",),
    "send-pack": ("--receive-pack", "--exec"),
}
# The short option naming that line, and grep's other short and long options taking a
# value (git 2.43's `-h`)
GIT_SHELL_SHORTS = {"clone": "u", "ls-remote": "u", "grep": "O"}
GREP_VALUED = "ABCefm"
GREP_LONG_VALUED = (
    "--after-context",
    "--before-context",
    "--context",
    "--max-count",
    "--max-depth",
    "--threads",
)
# Those whose line git takes only attached (`-O[x]`, `--open-files-in-pager[=x]`): a
# bare one runs the configured pager and leaves the next word to the subcommand
GIT_SHELL_OPTIONAL = frozenset({"grep"})


class GitSubOptions(NamedTuple):
    """A git subcommand's options, from git 2.43's `-h`.

    Long flags, long options taking a value (the next word when not attached), short
    flags, short ones taking a value.
    """

    flags: frozenset[str]
    valued: frozenset[str]
    short_flags: str
    short_valued: str


# The options of git's subcommands that contact a remote end, but those naming a line
# git runs through a shell (GIT_SHELL_OPTIONS, read as one), and clone's config
# (`-c core.sshCommand=…`) and template (its hooks): any other option may make git
# run what the reader does not see (git_options). archive's only with `--remote`.
GIT_REMOTE_OPTIONS = {
    "fetch": GitSubOptions(
        frozenset(
            {"all", "append", "atomic", "auto-gc", "auto-maintenance", "dry-run"}
            | {"force", "ipv4", "ipv6", "keep", "multiple", "negotiate-only"}
            | {"porcelain", "prefetch", "progress", "prune", "prune-tags", "quiet"}
            | {"recurse-submodules", "refetch", "set-upstream", "show-forced-updates"}
            | {"stdin", "tags", "unshallow", "update-head-ok", "update-shallow"}
            | {"verbose", "write-commit-graph", "write-fetch-head"}
        ),
        frozenset(
            {"deepen", "depth", "filter", "jobs", "negotiation-tip", "refmap"}
            | {"server-option", "shallow-exclude", "shallow-since"}
        ),
        "46Pafkmnpqtuv",
        "jo",
    ),
    "pull": GitSubOptions(
        frozenset(
            {"all", "allow-unrelated-histories", "append", "autostash", "commit"}
            | {"dry-run", "edit", "ff", "ff-only", "force", "gpg-sign", "ipv4", "ipv6"}
            | {"jobs", "keep", "log", "progress", "prune", "quiet", "rebase"}
            | {"recurse-submodules", "set-upstream", "show-forced-updates", "signoff"}
            | {"squash", "stat", "tags", "unshallow", "update-shallow", "verbose"}
            | {"verify", "verify-signatures"}
        ),
        frozenset(
            {"cleanup", "deepen", "depth", "negotiation-tip", "refmap", "server-option"}
            | {"shallow-exclude", "shallow-since", "strategy", "strategy-option"}
        ),
        "46Safjknpqrtv",
        "Xos",
    ),
    "clone": GitSubOptions(
        frozenset(
            {"also-filter-submodules", "bare", "checkout", "dissociate", "hardlinks"}
            | {"ipv4", "ipv6", "local", "mirror", "no-checkout", "no-hardlinks"}
            | {"no-tags", "progress", "quiet", "recurse-submodules", "recursive"}
            | {"reject-shallow", "remote-submodules", "shallow-submodules", "shared"}
            | {"single-branch", "sparse", "tags", "verbose"}
        ),
        frozenset(
            {"branch", "bundle-uri", "depth", "filter", "jobs", "origin", "reference"}
            | {"reference-if-able", "separate-git-dir", "server-option"}
            | {"shallow-exclude", "shallow-since"}
        ),
        "46lnqsv",
        "bjo",
    ),
    "ls-remote": GitSubOptions(
        frozenset({"exit-code", "get-url", "heads", "quiet", "refs", "symref", "tags"}),
        frozenset({"server-option", "sort"}),
        "hqt",
        "o",
    ),
    "archive": GitSubOptions(
        frozenset({"list", "verbose", "worktree-attributes"}),
        frozenset({"add-file", "add-virtual-file", "format", "mtime", "output"})
        | frozenset({"prefix", "remote"}),
        "0123456789lv",
        "o",
    ),
}


def _git_long_kind(name: str, known: GitSubOptions) -> str | None:
    """Return "flag" or "valued" for a long option name as git reads it, None unknown.

    An exact name, else the options it is a prefix of (`--dep` is `--depth`); a
    `no-` form of a known one is a flag; a prefix of options of both kinds git
    refuses as ambiguous, which runs nothing: a flag.
    """
    if name in known.valued:
        return "valued"
    if name in known.flags:
        return "flag"
    kinds = {
        kind
        for kind, names in (("flag", known.flags), ("valued", known.valued))
        for n in names
        if n.startswith(name)
    }
    if name.startswith("no-") and _git_long_kind(name[3:], known) is not None:
        return "flag"
    return None if not kinds else "valued" if kinds == {"valued"} else "flag"


def git_long(word: str, names: Sequence[str]) -> bool:
    """Return whether word is one of git's long options names, as git reads a prefix.

    Git takes any unambiguous prefix of a long option (`--upload=x` is
    `--upload-pack=x`); an ambiguous one git refuses, so any prefix counts. A `=value`
    is ignored.
    """
    head = word.partition("=")[0]
    return (
        head.startswith("--")
        and head != "--"
        and any(n.startswith(head) for n in names)
    )


def git_options(
    sub: str | None, args: Sequence[str]
) -> tuple[list[tuple[int, str]], bool]:
    """Return each shell line a git subcommand runs, and whether an option is unread.

    Each line as (its arg index, text): a GIT_SHELL_OPTIONS option's value, attached
    (`=`) or the next word, and the GIT_SHELL_SHORTS one clustered or attached too
    (`-qu x`, `-ux`), up to a `--` that is no option's value (`--branch --`); of
    GIT_SHELL_OPTIONAL's, an attached value only. Of GIT_REMOTE_OPTIONS' subcommands
    (archive with `--remote`), any other option is unread: git may run what it names
    (`clone -c core.sshCommand=…`).
    """
    longs = GIT_SHELL_OPTIONS.get(sub or "", ())
    remote = sub != "archive" or any(git_long(t, ("--remote",)) for t in args)
    known = GIT_REMOTE_OPTIONS.get(sub or "") if remote else None
    shell = GIT_SHELL_SHORTS.get(sub or "", "")
    valued = known.short_valued if known else GREP_VALUED if sub == "grep" else ""
    optional = sub in GIT_SHELL_OPTIONAL
    out: list[tuple[int, str]] = []
    unread = False
    k = 0
    while longs and k < len(args) and (t := args[k]) != "--":
        has = k + 1 < len(args)
        if git_long(t, longs):
            if "=" in t:
                out.append((k, t.partition("=")[2]))
            elif has and not optional:
                out.append((k + 1, args[k + 1]))
                k += 1
        elif t.startswith("--") and known is not None:
            kind = _git_long_kind(t[2:].partition("=")[0], known)
            unread = unread or kind is None
            if kind == "valued" and "=" not in t and has:
                k += 1
        elif t.startswith("-") and len(t) > 1 and not t.startswith("--"):
            line, takes, odd = _git_cluster(t, shell, valued, known, optional=optional)
            unread = unread or odd
            if line:
                out.append((k, line))
            elif takes and has:
                out += [(k + 1, args[k + 1])] if line is not None else []
                k += 1
        k += 1
    return out, unread


def _git_cluster(
    t: str, shell: str, valued: str, known: GitSubOptions | None, *, optional: bool
) -> tuple[str | None, bool, bool]:
    """Read a word of short options as git_options does.

    The shell line attached to the shell option (`-ux`; "" when the next word is it)
    or None, whether the next word is an option's value, and whether a short option
    is one known does not hold. An optional shell option's value is attached or none.
    """
    for i, ch in enumerate(t[1:], 1):
        if ch == shell or ch in valued:
            rest = t[i + 1 :]
            if ch == shell and optional:
                return rest or None, False, False
            return (rest if ch == shell else None), not rest, False
        if known is not None and ch not in known.short_flags:
            return None, False, True
    return None, False, False


def git_options_end(sub: str | None, args: Sequence[str]) -> tuple[int, int]:
    """Return the index of the `--` that may end git's options, and the one that does.

    len(args) for none. A `--` an option takes as its value ends none: by the tables
    (GIT_REMOTE_OPTIONS, grep's) the option before it eats it or not; one off them, or
    of a subcommand without one, may (`git log --author --`): that `--` may end them,
    a later one surely does.
    """
    remote = sub != "archive" or any(git_long(t, ("--remote",)) for t in args)
    known = GIT_REMOTE_OPTIONS.get(sub or "") if remote else None
    may: int | None = None
    k = 0
    while k < len(args):
        if args[k] == "--":
            return (k if may is None else may), k
        eats = _git_eats(sub, args[k], known)
        if k + 1 < len(args) and (eats or (eats is None and args[k + 1] == "--")):
            may = k + 1 if eats is None and may is None else may
            k += 1
        k += 1
    return (len(args) if may is None else may), len(args)


def _git_eats(sub: str | None, t: str, known: GitSubOptions | None) -> bool | None:
    """Return whether option word t takes the next word as its value; None, unknown."""
    if not t.startswith("-") or t == "-" or "=" in t:
        return False
    optional = sub in GIT_SHELL_OPTIONAL
    if t.startswith("--"):
        if git_long(t, GIT_SHELL_OPTIONS.get(sub or "", ())):
            return not optional
        if known is not None:
            kind = _git_long_kind(t[2:], known)
            return None if kind is None else kind == "valued"
        return git_long(t, GREP_LONG_VALUED) if sub == "grep" else None
    if known is None and sub != "grep":
        return None
    shell = GIT_SHELL_SHORTS.get(sub or "", "")
    valued = known.short_valued if known else GREP_VALUED
    _, takes, odd = _git_cluster(t, shell, valued, known, optional=optional)
    return None if odd else takes


class Heredoc(NamedTuple):
    """A heredoc: the words of the command it feeds, its body, whether it expands."""

    words: list[Word]
    body: str
    expands: bool


def heredocs(text: str) -> list[Heredoc]:
    """Return each heredoc of text, with the words of the command it is a redirect of.

    `$( )` and `bash -c` strings included as words() reads them; a redirect's target
    is no word of the command (`cat > p.sh <<'EOF'` feeds `cat`).
    """
    out: list[Heredoc] = []

    def collect(tokens: list[Token], text: str) -> None:
        before: list[Word] = []
        op: str | None = None
        for t in tokens:
            if isinstance(t, str):
                if t in REDIRECTS:
                    op = t
                else:
                    before = []
                continue
            if op:
                if op in ("<<", "<<-") and t.heredoc is not None:
                    out.append(Heredoc(list(before), t.heredoc, t.expands))
                op = None
            else:
                before.append(t)
            for sub in t.subs:
                collect(sub, text)
            if t.static and t.text != text and SYNTAX.search(t.text):
                collect(scan(t.text)[0], t.text)

    collect(scan(text)[0], text)
    return out


class Simple(NamedTuple):
    """A simple command as scanned: its words, its redirects, and where it was found.

    redirects, each (operator, target word), a heredoc's delimiter word holding its
    body; quoted, whether it was read out of a static word (`bash -c '…'`, a commit
    message) that may never run as a command.
    """

    words: list[Word]
    redirects: list[tuple[Redirect, Word]]
    quoted: bool


def simple_commands(text: str) -> list[Simple]:
    """Return each simple command of text, wrappers kept, with its redirects.

    `$( )` and every static string that holds shell syntax read, as
    redirects(every_string=True) reads them.
    """
    out: list[Simple] = []

    def collect(tokens: list[Token], text: str, *, quoted: bool) -> None:
        words: list[Word] = []
        redirs: list[tuple[Redirect, Word]] = []
        op: Redirect | None = None
        for t in [*tokens, ";"]:
            if isinstance(t, Redirect):
                op = t
                continue
            if isinstance(t, str):
                if words or redirs:
                    out.append(Simple(words, redirs, quoted))
                words, redirs = [], []
                continue
            if op is not None:
                redirs.append((op, t))
                op = None
            else:
                words.append(t)
            for sub in t.subs:
                collect(sub, text, quoted=quoted)
            if t.static and t.text != text and SYNTAX.search(t.text):
                collect(scan(t.text)[0], t.text, quoted=True)

    collect(scan(text)[0], text, quoted=False)
    return out


def _options(*names: str) -> frozenset[str]:
    """Return the option names given, as one frozenset."""
    return frozenset(names)


# The runners' options, as each tool's manual gives them: (valued, flags). A valued
# option takes the rest of its word or the next word; a long one also `--opt=value`.
_SU_VALUED = (
    *("-c", "--command", "--session-command", "-g", "--group", "-G"),
    *("--supp-group", "-s", "--shell", "-w", "--whitelist-environment"),
)
_SU_FLAGS = (
    *("-", "-l", "--login", "-m", "-p", "--preserve-environment", "-f"),
    *("--fast", "-P", "--pty", "-h", "--help", "-V", "--version"),
)
RUN_AS_OPTIONS: Mapping[str, tuple[frozenset[str], frozenset[str]]] = {
    "sudo": (
        _options(
            *("-C", "-D", "-g", "-h", "-p", "-R", "-r", "-T", "-t", "-U", "-u"),
            *("--chdir", "--close-from", "--command-timeout", "--group", "--host"),
            *("--other-user", "--prompt", "--chroot", "--role", "--type", "--user"),
        ),
        _options(
            *("-A", "-B", "-b", "-E", "-e", "-H", "-i", "-K", "-k", "-l", "-N", "-n"),
            *("-P", "-S", "-s", "-V", "-v", "--askpass", "--background", "--bell"),
            *("--edit", "--help", "--login", "--list", "--non-interactive"),
            *("--preserve-groups", "--preserve-env", "--remove-timestamp"),
            *("--reset-timestamp", "--set-home", "--shell", "--stdin", "--validate"),
            "--version",
        ),
    ),
    "doas": (_options("-C", "-u"), _options("-L", "-n", "-s")),
    "su": (_options(*_SU_VALUED), _options(*_SU_FLAGS)),
    "runuser": (_options(*_SU_VALUED, "-u", "--user"), _options(*_SU_FLAGS)),
    "ssh": (
        _options(*(f"-{c}" for c in "BbcDEeFIiJLlmOopQRSWw")),
        _options(*(f"-{c}" for c in "46AaCfGgKkMNnqsTtVvXxYy")),
    ),
    # `uv run --help`, uv 0.13.9
    "uv": (
        _options(
            *("--extra", "--no-extra", "--group", "--no-group", "--only-group"),
            *("--no-editable-package", "--env-file", "-w", "--with"),
            *("--with-editable", "--with-requirements", "--package"),
            *("--python-platform", "--index", "--default-index", "-i"),
            *("--index-url", "--extra-index-url", "-f", "--find-links"),
            *("--index-strategy", "--keyring-provider", "-P", "--upgrade-package"),
            *("--upgrade-group", "--resolution", "--prerelease"),
            *("--prerelease-package", "--fork-strategy", "--exclude-newer"),
            *("--exclude-newer-package", "--no-sources-package"),
            *("--reinstall-package", "--link-mode", "-C", "--config-setting"),
            *("--config-settings-package", "--no-build-isolation-package"),
            *("--no-build-package", "--no-binary-package", "--cache-dir"),
            *("--refresh-package", "-p", "--python", "--color"),
            *("--allow-insecure-host", "--directory", "--project", "--config-file"),
        ),
        _options(
            *("--all-extras", "--no-dev", "--only-dev", "--no-default-groups"),
            *("--all-groups", "-m", "--module", "--no-editable", "--exact"),
            *("--no-env-file", "--isolated", "--active", "--no-sync", "--locked"),
            *("--frozen", "-s", "--script", "--gui-script", "--all-packages"),
            *("--no-project", "--no-index", "-U", "--upgrade", "--no-sources"),
            *("--reinstall", "--compile-bytecode", "--no-build-isolation"),
            *("--no-build", "--no-binary", "--require-build-hashes"),
            *("--no-require-build-hashes", "-n", "--no-cache", "--refresh"),
            *("--managed-python", "--no-managed-python", "--no-python-downloads"),
            *("-q", "--quiet", "-v", "--verbose", "--system-certs", "--offline"),
            *("--no-progress", "--no-config", "-h", "--help"),
        ),
    ),
    # `watch --help`, procps-ng 4.0.4
    "watch": (
        _options("-n", "--interval", "-q", "--equexit"),
        _options(
            *("-b", "--beep", "-c", "--color", "-C", "--no-color", "-d"),
            *("--differences", "-e", "--errexit", "-g", "--chgexit", "-p"),
            *("--precise", "-r", "--no-rerun", "-t", "--no-title", "-w"),
            *("--no-wrap", "-x", "--exec", "-h", "--help", "-v", "--version"),
        ),
    ),
    # GNU parallel 20231122, only the options that leave what it runs, where it runs it
    # and the files it writes as the template says: one that changes the replacement
    # strings (`-I`), the quoting (`-q`), the host (`-S`) or the directory, or writes a
    # file (`--joblog`, `--results`), is no option the reader knows
    "parallel": (
        _options(
            *("-j", "--jobs", "-P", "--max-procs", "--delay", "--timeout"),
            *("--retries", "-n", "--max-args", "-N", "-L", "--max-lines", "-s"),
            *("--max-chars", "--load", "--memfree", "--nice", "-C", "--colsep"),
            *("-d", "--delimiter", "-E", "--tagstring", "--tag-string", "--header"),
            *("--block", "--block-size", "--recend", "--recstart", "--halt"),
            *("--halt-on-error", "--termseq", "-a", "--arg-file"),
        ),
        _options(
            *("-k", "--keep-order", "-X", "-m", "-u", "--ungroup", "--group"),
            *("--line-buffer", "--lb", "-v", "--verbose", "--eta", "--progress"),
            *("--bar", "-0", "--null", "--no-notice", "--will-cite", "-t", "--shuf"),
            *("--pipe", "-r", "--no-run-if-empty", "--tag", "--ctag", "--xargs"),
            *("-p", "--interactive", "--version", "-h", "--help"),
        ),
    ),
}
# The words that end GNU parallel's command template: its argument sources.
PARALLEL_ARGS = frozenset({":::", "::::", ":::+", "::::+"})
# A GNU parallel replacement string (`{}`, `{.}`, `{2/}`, `{#}`): one argument.
PLACEHOLDER = re.compile(r"\{[^\s{}'\"\\]*\}")
# The options that make a runner given no command start a shell, and sudo's that make
# it run nothing (list, validate, reset or remove the timestamp, version).
RUN_SHELL = {
    "sudo": frozenset({"-s", "--shell", "-i", "--login"}),
    "doas": frozenset({"-s"}),
}
SUDO_IDLE = frozenset(
    {"-l", "--list", "-v", "--validate", "-k", "--reset-timestamp", "-K"}
    | {"--remove-timestamp", "-V", "--version"}
)


class Runs(NamedTuple):
    """What a runner runs: its words as a command, or a shell line, or nothing.

    program, the runner's name; words, the command it runs (empty: none); line, the
    word whose text it runs as a shell line (`su -c`, ssh's remote command), computed
    where any word it joins is; unknown, the option word its table does not know, after
    which nothing it runs can be read; local, the shell lines it runs on this host
    besides (ssh's ProxyCommand); chdir, the directory it runs them in (`sudo -D d`);
    away, whether they start where the reader cannot name the directory: a login's
    home, a chroot, a remote host; starts, whether it starts a shell with no command,
    which runs what it is fed on stdin (`sudo -s`, `su - root`, `ssh host`); idle,
    whether it is one of the few forms that run nothing (`sudo -l`, `ssh -V`).
    """

    program: str
    words: list[Word]
    line: Word | None
    unknown: str | None
    local: tuple[Word, ...] = ()
    chdir: Word | None = None
    away: bool = False
    starts: bool = False
    idle: bool = False


Options = list[tuple[str, Word | None]]


def _long(
    w: Word, after: Word | None, known: tuple[frozenset[str], frozenset[str]]
) -> tuple[str, Word | None, int] | None:
    """Read a long option word: (option, value, words used), None when unknown.

    Any unique prefix of a known option is that option, as getopt_long reads it.
    """
    valued, flags = known
    name, eq, _ = w.text.partition("=")
    hits = [name] if name in valued | flags else []
    hits = hits or [
        o for o in valued | flags if o.startswith("--") and o.startswith(name)
    ]
    if len(hits) != 1:
        return None
    if hits[0] not in valued:
        return hits[0], None, 1
    if eq:
        return hits[0], _tail(w, len(name) + 1), 1
    return hits[0], after, 2


def _cluster(
    w: Word, after: Word | None, known: tuple[frozenset[str], frozenset[str]]
) -> tuple[Options, int] | None:
    """Read a short option cluster (`-Eu root`): its options and words used, or None.

    Each character is a flag until a valued one, which takes the rest of the word or
    the next word; a character in neither set makes the cluster unknown.
    """
    valued, flags = known
    t = w.text
    opts: Options = []
    for k in range(1, len(t)):
        o = f"-{t[k]}"
        if o in valued:
            if k + 1 < len(t):
                return [*opts, (o, _tail(w, k + 1))], 1
            return [*opts, (o, after)], 2
        if o not in flags:
            return None
        opts.append((o, None))
    return opts, 1


def _getopt(
    words: list[Word],
    known: tuple[frozenset[str], frozenset[str]],
    *,
    permute: bool = False,
) -> tuple[Options, list[Word], str | None]:
    """Return a runner's options, its operands, and the option word it does not know.

    The options end at the first operand, or with permute (GNU getopt's order) only at
    `--`; a computed word that may be an option, or one no table holds, is unknown, and
    the words from it on are the operands.
    """
    opts: Options = []
    operands: list[Word] = []
    i = 0
    while i < len(words):
        w, t = words[i], words[i].text
        after = words[i + 1] if i + 1 < len(words) else None
        if t == "--":
            return opts, operands + words[i + 1 :], None
        if not t.startswith("-") or (t == "-" and t not in known[1]):
            if not permute:
                return opts, words[i:], None
            operands.append(w)
            i += 1
            continue
        if t in known[1]:
            read: tuple[Options, int] | None = ([(t, None)], 1)
        elif not w.static:
            read = None
        elif t.startswith("--"):
            one = _long(w, after, known)
            read = ([(one[0], one[1])], one[2]) if one else None
        else:
            read = _cluster(w, after, known)
        if read is None:
            return opts, operands + words[i:], t
        opts += read[0]
        i += read[1]
    return opts, operands, None


def _joined(words: list[Word]) -> Word | None:
    """Return words joined by one space as one word, computed if any is, or None."""
    if not words:
        return None
    out = Word()
    for k, w in enumerate(words):
        if k:
            out.add("q", " ")
        for kind, s in w.parts:
            out.add(kind, s)
        out.subs += w.subs
    return out


def _value(opts: Options, *names: str) -> Word | None:
    """Return the value of the last of the options names that has one, else None."""
    return next((v for o, v in reversed(opts) if o in names and v is not None), None)


def _su(
    program: str, rest: list[Word], known: tuple[frozenset[str], frozenset[str]]
) -> Runs:
    """Read `su` or `runuser` after its name.

    `-c` (or `--command`, `--session-command`) is the shell line; the first operand
    is the user, any after it the shell's arguments, among which su reads its options
    too (`su - root -c x`); runuser `-u` runs its operands as the command. A login
    (`-`, `-l`) starts in the user's home; with no line and no arguments it starts the
    shell, which runs its stdin. A `-s` that is no shell of SHELLS is unknown whatever
    follows: that program reads its `-c` line, arguments or stdin in its own language.
    """
    opts, operands, unknown = _getopt(rest, known)
    if unknown is None and program == "runuser" and _value(opts, "-u", "--user"):
        return Runs(program, operands, None, None, away=_login(opts))
    if unknown is None and operands:
        more, operands, unknown = _getopt(operands[1:], known, permute=True)
        opts += more
    if unknown is not None:
        return Runs(program, [], None, unknown)
    line = _value(opts, "-c", "--command", "--session-command")
    shell = _value(opts, "-s", "--shell")
    if shell is not None and (
        not shell.static or shell.text.rpartition("/")[2] not in SHELLS
    ):
        return Runs(program, [], None, shell.text)
    if line is not None:
        return Runs(program, [], line, None, away=_login(opts))
    words = [shell or literal("sh"), *operands] if operands else []
    return Runs(program, words, None, None, away=_login(opts), starts=not words)


def _login(opts: Options) -> bool:
    """Return whether su's or runuser's options start a login, in the user's home."""
    return any(o in ("-", "-l", "--login") for o, _ in opts)


def runs(words: list[Word]) -> Runs | None:
    """Return what a runner command (RUN_AS_OPTIONS) runs, None for any other command.

    `sudo`, `doas` and `uv run` run their operands; `su`/`runuser` a `-c` line or a
    shell (_su); ssh the words after its host and any options there, joined as one
    line, as ssh sends them (_ssh); watch and GNU parallel a shell line (_watch,
    _parallel). `uv run -m M` and `--script F` run python; uv's
    options before `run` are read too. An option the runner's table does not hold sets
    unknown: the reader once guessed sudo's options and passed `sudo -Eu root bash
    pub.sh` unread. A directory option (`sudo -D`, `uv --directory`) is chdir; a login
    or a chroot (`sudo -i`, `sudo -R`) runs away.
    """
    program = words[0].text.rpartition("/")[2] if words else ""
    if program not in RUN_AS_OPTIONS:
        return None
    rest, known = words[1:], RUN_AS_OPTIONS[program]
    if program in ("su", "runuser"):
        return _su(program, rest, known)
    grammars = {"uv": _uv, "ssh": _ssh, "watch": _watch, "parallel": _parallel}
    if (grammar := grammars.get(program)) is not None:
        return grammar(rest, known)
    return _run_as(program, rest, known, [])


def _watch(rest: list[Word], known: tuple[frozenset[str], frozenset[str]]) -> Runs:
    """Read watch after its name: the shell line it runs again and again.

    It joins its operands into one `sh -c` line, as watch does, or with `-x` runs them
    as the command; with no operand it runs nothing. Unquoted or quoted, `watch -n1
    'gh pr merge 1'` is read as that command.
    """
    opts, operands, unknown = _getopt(rest, known)
    if unknown is not None:
        return Runs("watch", [], None, unknown)
    if not operands:
        return Runs("watch", [], None, None, idle=True)
    if any(o in ("-x", "--exec") for o, _ in opts):
        return Runs("watch", operands, None, None)
    return Runs("watch", [], _joined(operands), None)


def _parallel(rest: list[Word], known: tuple[frozenset[str], frozenset[str]]) -> Runs:
    """Read GNU parallel after its name: its command template, as a shell line.

    The template, its operands before the first argument source (PARALLEL_ARGS), runs
    as a shell line with each argument where a replacement string stands, or appended
    (_template); with none it runs each argument as a command: a computed line. A long
    option is read by its full name only (Getopt::Long takes a prefix of any of its
    many options), a computed template, one _template cannot read, or a `{= … =}`
    string in any option's value (perl, `--tagstring`) is unknown; so is a computed
    option value, which may hold one (`--tagstring "$T"`).
    """
    opts, operands, unknown = _getopt(rest, known)
    used = rest[: len(rest) - len(operands)]
    names = known[0] | known[1]
    long = (w.text for w in used if w.text.startswith("--") and w.text != "--")
    unknown = unknown or next(
        (t for t in long if t.partition("=")[0] not in names), None
    )
    values = [v for _, v in opts if v is not None]
    if unknown is None:
        unknown = next((v.text for v in values if not v.static), None)
    if unknown is None and any("{=" in v.text for v in values):
        unknown = "{="
    if unknown is not None:
        return Runs("parallel", [], None, unknown)
    if not operands and any(o in ("--version", "-h", "--help") for o, _ in opts):
        return Runs("parallel", [], None, None, idle=True)
    end = next((k for k, w in enumerate(operands) if w.text in PARALLEL_ARGS), None)
    template = operands[:end]
    if not all(w.static for w in template):
        return Runs(
            "parallel", [], None, next(w.text for w in template if not w.static)
        )
    line = _template(" ".join(w.text for w in template))
    if line is None:
        return Runs("parallel", [], None, "{")
    return Runs("parallel", [], literal(line), None)


def _template(text: str) -> str | None:
    """Return a GNU parallel template as the shell line it runs, None if unreadable.

    Each replacement string (PLACEHOLDER) is an argument parallel quotes for a place
    no quote is open: here `"$1"`, one computed word; a template with none has the
    argument appended. None where that quoting does not hold — a replacement string
    in an open quote or after a backslash, where the argument's own quote may end it
    (`'echo "{}"' ::: 'x"; gh pr merge 1; "'`) — and for a `{= … =}` string, perl.
    """
    if "{=" in text:
        return None
    out: list[str] = []
    quote, i, found = "", 0, False
    while i < len(text):
        if m := PLACEHOLDER.match(text, i):
            if quote:
                return None
            out.append('"$1"')
            i, found = m.end(), True
            continue
        ch = text[i]
        step = 1
        if ch == "\\" and quote != "'":
            if PLACEHOLDER.match(text, i + 1):
                return None
            step = 2
        elif not quote and text.startswith("$'", i):
            quote, step = "$'", 2
        elif not quote and ch in "'\"":
            quote = ch
        elif quote and ch == quote[-1]:
            quote = ""
        out.append(text[i : i + step])
        i += step
    line = "".join(out)
    return line if found else f'{line} "$1"'


def _uv(rest: list[Word], known: tuple[frozenset[str], frozenset[str]]) -> Runs | None:
    """Read uv after its name: its options, then `run` (_run_as); None for no `run`."""
    head, rest, unknown = _getopt(rest, known)
    if unknown is not None and any(w.text == "run" for w in rest):
        return Runs("uv", [], None, unknown)
    if unknown is not None or not rest or rest[0].text != "run":
        return None
    return _run_as("uv", rest[1:], known, head)


def _run_as(
    program: str,
    rest: list[Word],
    known: tuple[frozenset[str], frozenset[str]],
    head: Options,
) -> Runs:
    """Read sudo, doas or `uv run` after its name: options, then the command it runs.

    head, the options already read before (uv's before `run`). With no command, a
    shell option (`sudo -s`, `sudo -i`, `doas -s`) starts the shell, which runs its
    stdin; only sudo's -l, -v, -k, -K and -V run nothing.
    """
    opts, operands, unknown = _getopt(rest, known)
    if unknown is not None:
        return Runs(program, [], None, unknown)
    opts = head + opts
    given = {o for o, _ in opts}
    if program == "uv" and operands and given & {"-m", "--module"}:
        operands = [literal("python"), literal("-m"), *operands]
    elif program == "uv" and operands and given & {"-s", "--script"}:
        operands = [literal("python"), *operands]
    chdir = _value(opts, "-D", "--chdir", "--directory")
    away = bool(given & {"-i", "--login", "-R", "--chroot"}) and program == "sudo"
    shells = RUN_SHELL.get(program, frozenset())
    starts = not operands and bool(given & shells)
    idle = not (operands or starts) and bool(given & SUDO_IDLE) and program == "sudo"
    return Runs(
        program, operands, None, None, chdir=chdir, away=away, starts=starts, idle=idle
    )


# ssh_config(5) keywords whose value is a command ssh runs on this host; RemoteCommand
# runs on the remote one, and a config file (`-F`, Include, Match) may set any of them.
SSH_LOCAL = frozenset({"proxycommand", "localcommand", "knownhostscommand"})
SSH_UNREAD = frozenset({"include", "match"})
# an `-o` value's keyword and the separator after it: `K=v`, `K v`, `K = v`
SSH_KEYWORD = re.compile(r"\s*([A-Za-z]+)(?:\s*=\s*|\s+|$)")


def _ssh(rest: list[Word], known: tuple[frozenset[str], frozenset[str]]) -> Runs:
    """Read ssh after its name: options, the host, options after it, the remote words.

    The remote command (the words after the host, and any RemoteCommand) is the line,
    run away; a ProxyCommand, LocalCommand or KnownHostsCommand is a local line. A
    config file it is given, or an `-o` keyword ssh may take one from, is unknown. A
    host and no remote command starts the remote shell, which runs ssh's stdin; `-V`
    runs nothing.
    """
    opts, operands, unknown = _getopt(rest, known)
    host = bool(operands)
    if unknown is None and operands:
        more, operands, unknown = _getopt(operands[1:], known)
        opts += more
    if unknown is None and any(o == "-F" for o, _ in opts):
        unknown = "-F"
    remote: list[Word] = []
    local: list[Word] = []
    for o, v in opts if unknown is None else []:
        m = SSH_KEYWORD.match(v.text) if o == "-o" and v and v.static else None
        key = m[1].lower() if m else ""
        value = _tail(v, m.end()) if m and v else None
        if o == "-o" and (m is None or key in SSH_UNREAD):
            unknown = f"-o {v.text if v else ''}"
        elif key in SSH_LOCAL | {"remotecommand"} and value is None:
            unknown = f"-o {key}"
        elif value is not None and key in SSH_LOCAL:
            local.append(value)
        elif value is not None and key == "remotecommand":
            remote += [value, literal(";")]
    if unknown is not None:
        return Runs("ssh", [], None, unknown)
    line = _joined([*remote, *operands])
    idle = line is None and any(o == "-V" for o, _ in opts)
    starts = line is None and host and not idle
    return Runs(
        "ssh", [], line, None, local=tuple(local), away=True, starts=starts, idle=idle
    )
