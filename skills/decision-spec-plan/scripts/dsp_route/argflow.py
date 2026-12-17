# SPDX-License-Identifier: MIT
"""Which words a shell function the text defines runs as a command.

A word is data only when the reader holds the text of the program that receives it and
proves that program never runs it. Every other word a receiver gets is executable: a
receiver the reader cannot see into (a binary, a wrapper, a runner, a script) keeps its
argument words executable. Here the receiver is a function defined in the text the call
was read from; its body is that text's, read with the call's words in it.

filled_calls returns the commands a function runs whose program comes from the call's
words (`f() { "$1" pr merge 1; }; f gh` runs `gh pr merge 1`): read as they are, the
body's `"$1" pr merge 1` names no program and the call's `gh` none of its words.
"""

import functools
import re
from typing import NamedTuple

import shell_cmd

# How many body commands filled_calls reads for one reading of a line, all its calls
# together: a function that calls others many times, called many times, would
# otherwise multiply the reading by each level's calls. Past it, a call reads as it
# did without them. Each reading starts with the whole cap.
FILL_MAX = 2048
# How many word visits runs_argument's proofs make for one reading of a line, all its
# calls together: a body that calls others with distinct words, itself called many
# times, would otherwise multiply the proof by each level's calls. Past it, an argument
# stays executable, as it was without the proof.
PROOF_MAX = 20000
# A lone reference to a positional (`$1`, `${1}`) or a name (`$t`, `${t}`)
REFERENCE = re.compile(r"\$(?:([0-9])|\{([0-9]+|[A-Za-z_]\w*)\}|([A-Za-z_]\w*))")
NAME = re.compile(r"[A-Za-z_]\w*")


@functools.lru_cache(maxsize=16)
def _definitions(text: str) -> dict[str, list[shell_cmd.FunctionDef]]:
    """Return text's function definitions by name; none when text cannot be read.

    Text no definition can stand in (shell_cmd.REDEFINES) is not read again.
    """
    defs: dict[str, list[shell_cmd.FunctionDef]] = {}
    if not shell_cmd.REDEFINES.search(text):
        return defs
    try:
        found = shell_cmd.function_defs(text)
    except RecursionError:  # TooManyReadingsError too: no receiver is identified
        return defs
    for d in found:
        defs.setdefault(d.name, []).append(d)
    return defs


@functools.lru_cache(maxsize=16)
def _hidden(text: str) -> frozenset[str] | None:
    """Return the names an `alias` in text sets; None when text may hide a definition.

    A `source`, `.`, an `eval` of a computed string or an `alias` the reader cannot
    name may define a function the reader does not see; so may text it cannot read.
    """
    aliased: set[str] = set()
    try:
        found = shell_cmd.events(text)
    except RecursionError:
        return None
    for _, e in found:
        if isinstance(e, shell_cmd.Opaque) and (e.sourced or e.evaluated_by == "eval"):
            return None
        if isinstance(e, shell_cmd.Cmd) and e.name == "alias":
            if not all(w.static for w in e.words[1:]):
                return None
            aliased.update(w.text.partition("=")[0] for w in e.words[1:])
    return frozenset(aliased)


@functools.lru_cache(maxsize=64)
def _body_commands(body: str) -> tuple[shell_cmd.Cmd, ...]:
    """Return the simple commands of a function's body, in order; none unreadable."""
    try:
        return tuple(
            c for _, c in shell_cmd.events(body) if isinstance(c, shell_cmd.Cmd)
        )
    except RecursionError:
        return ()


def _receivers(
    call: shell_cmd.Cmd, text: str, at: int | None = None
) -> list[shell_cmd.FunctionDef] | None:
    """Return every definition of the function call runs, None when none is proved.

    The command name is a static word with no `/`, run by no wrapper (a wrapper runs a
    program, never the function) and not cut loose; text defines that name at its top
    level, before the call (at, the call's offset in text, else its first word's); no
    `alias` of the name, `source`, `.` or `eval` of a computed string is in text.
    """
    if call.via or call.loose or not call.words:
        return None
    head = call.words[0]
    if not head.static or "/" in head.text:
        return None
    defs = _definitions(text).get(head.text, [])
    tops = [d.start for d in defs if d.top]
    if at is None and head.source == text:
        at = head.start
    if not tops or at is None or at <= tops[0]:
        return None
    aliased = _hidden(text)
    return defs if aliased is not None and head.text not in aliased else None


def _reference(w: shell_cmd.Word) -> str | None:
    """Return the positional or name w alone refers to (`"$1"`, `${t}`), else None."""
    if len(w.parts) != 1 or w.parts[0][0] != "exp":
        return None
    m = REFERENCE.fullmatch(w.parts[0][1])
    return (m[1] or m[2] or m[3]) if m else None


def _value(
    ref: str, args: list[shell_cmd.Word], names: dict[str, shell_cmd.Word]
) -> shell_cmd.Word | None:
    """Return the call's static word a reference stands for, None when none is known."""
    if not ref.isdigit():
        return names.get(ref)
    n = int(ref)
    word = args[n - 1] if 0 < n <= len(args) else None
    return word if word is not None and word.static else None


def _track(
    c: shell_cmd.Cmd, args: list[shell_cmd.Word], names: dict[str, shell_cmd.Word]
) -> None:
    """Follow the names c sets: each one set to a tracked value is tracked, else not.

    A plain assignment (`t=$1`) and a `local`, `declare` or `typeset` word (`local
    t=$1`).
    """
    sets: list[tuple[str, shell_cmd.Word | None]] = []
    if not c.words:
        sets = [(name, value) for name, value in c.assigns]
    elif c.words[0].static and c.words[0].text in shell_cmd.DECLARERS:
        for w in c.words[1:]:
            name, eq, _ = w.text.partition("=")
            if NAME.fullmatch(name):
                value = shell_cmd.Word()
                value.parts = w.parts[1:] if w.parts[0] == ("lit", name + eq) else []
                sets.append((name, value if eq else None))
    for name, value in sets:
        ref = _reference(value) if value is not None else None
        known = _value(ref, args, names) if ref is not None else None
        if known is None:
            _ = names.pop(name, None)
        else:
            names[name] = known


def _fill(
    call: shell_cmd.Cmd,
    text: str,
    depth: int,
    scope: tuple[int, dict[str, shell_cmd.Word]],
    budget: list[int],
) -> list[shell_cmd.Cmd]:
    """Return the commands call's receivers run whose program its words name.

    scope: the call's offset in text and the names tracked where it runs (a callee sees
    its caller's: bash's dynamic scope); budget, the body commands left to read.
    """
    at, outer = scope
    defs = _receivers(call, text, at) if depth > 0 else None
    out: list[shell_cmd.Cmd] = []
    args = call.words[1:]
    for d in defs or []:
        names = dict(outer)
        for c in _body_commands(d.body):
            budget[0] -= 1
            if budget[0] < 0:
                return out
            _track(c, args, names)
            if not c.words:
                continue
            words = [
                v
                if (r := _reference(w)) is not None
                and (v := _value(r, args, names)) is not None
                else w
                for w in c.words
            ]
            if words[0] is not c.words[0]:
                filled = shell_cmd.Cmd([], words)
                filled.origin, filled.line_at = f"function `{d.name}`", call.line_at
                out.append(filled)
            elif words[0].static:
                inner = shell_cmd.Cmd([], words)
                inner.line_at = call.line_at
                out += _fill(inner, text, depth - 1, (at, names), budget)
    return out


def filled_calls(
    call: shell_cmd.Cmd, text: str, depth: int, budget: list[int]
) -> list[shell_cmd.Cmd]:
    """Return the commands a function call runs whose program the call's words name.

    call was read from text and runs a function text defines (_receivers); each
    command of its body, and of the in-text functions it calls down to depth levels,
    whose command word is a positional (`$1`, `"$1"`) or a name set from one (`local
    t=$1`), with each such reference replaced by the call's static word at that
    position (one with no static word stays as it is) and origin naming the function.
    Empty when the receiver is not proved or depth is 0: it only adds readings.
    budget, the body commands the reading may still read, all its calls together
    (FILL_MAX at its start): past it, a call reads as it did without them.
    """
    if depth <= 0 or not call.words:
        return []
    head = call.words[0]
    at = head.start if head.source == text else None
    if at is None:
        return []
    return _fill(call, text, depth, (at, {}), budget) if budget[0] > 0 else []


# Bash's text evaluators and name-setters, one entry each: a command, a command with the
# option that makes it one, a variable bash evaluates, an expansion, a declaration whose
# name is computed. A receiver whose body, or an in-text callee's, holds one proves
# nothing.
EVALUATORS: tuple[str, ...] = (
    "eval",
    "source",
    ".",
    "trap",
    "enable",
    "fc",
    "read",
    "mapfile",
    "getopts",
    "mapfile -C",
    "readarray -C",
    "set -a",
    "set -o allexport",
    "printf -v",
    "PS0",
    "PS1",
    "PS2",
    "PS3",
    "PS4",
    "PROMPT_COMMAND",
    "${…@P}",
    "export $…",
    "declare $…",
    "local $…",
    "typeset $…",
    "readonly $…",
)
EVAL_COMMANDS = frozenset(e for e in EVALUATORS if re.fullmatch(r"[a-z.]+", e))
EVAL_OPTIONS = frozenset(
    (e.split()[0], e.split()[-1]) for e in EVALUATORS if re.fullmatch(r"[a-z]+ -.*", e)
)
EVAL_VARS = "|".join(e for e in EVALUATORS if re.fullmatch(r"[A-Z][A-Z0-9_]*", e))
EVAL_NAMES = re.compile(rf"\b(?:{EVAL_VARS})\b")
EVAL_SUFFIXES = tuple(e.removeprefix("${…") for e in EVALUATORS if e.startswith("${…"))
COMPUTED_NAMES = frozenset(e.split()[0] for e in EVALUATORS if e.endswith(" $…"))
# Names whose value is any word the call was given: the last word of the command before
# (`$_`) and bash's own argument stack
CARRIERS = frozenset({"_", "BASH_ARGV"})
# Names whose value changes what runs or how words split; any `BASH…` name too
CHANGES_RUN = frozenset(
    {"PATH", "BASH_ENV", "ENV", "IFS", "CDPATH", "GLOBIGNORE", "SHELLOPTS", "BASHOPTS"}
)
# A reference the proof follows: a positional, `$@`/`$*` or a name, alone or with a
# default, error, alternative or trim operator and literal text after it
REF = re.compile(
    r"\$(?:(?P<a>[0-9@*]|[A-Za-z_]\w*)"
    r"|\{(?P<b>[0-9]+|[@*]|[A-Za-z_]\w*)(?:(?::?[-?+]|##?|%%?)[^$`\[(}]*)?\})"
)
# An expansion whose text the walk reads as tokens of its own (Word.subs)
SUBSTITUTIONS = ("$(", "`", "<(", ">(", "$[")
ASSIGN = re.compile(r"([A-Za-z_]\w*)\+?=")
# The `[[ ]]` operators whose operands bash compares as strings, never evaluates
STRING_TESTS = frozenset({"==", "=", "!=", "=~"})
# The reserved words that open a compound command, by the kind of frame they open, and
# the header state a `case` or `for` starts in
OPENS = {
    "{": "{",
    "if": "if",
    "while": "loop",
    "until": "loop",
    "for": "loop",
    "select": "loop",
    "case": "case",
}
STATES = {"case": "subject", "for": "name", "select": "name"}
CLOSES = {"}": "{", "fi": "if", "done": "loop", "esac": "case"}
RESERVED = frozenset({*OPENS, *CLOSES, "then", "do", "else", "elif", "!", "time", "[["})
PIPES = frozenset({"|", "|&"})
# The operators around a command that runs whatever the commands beside it do
PLAIN = frozenset({";", "\n"})
# The word an argument proved data stands as: never read as a name
VALUE = "\x00"


class _Frame:
    """A compound command a walk is inside, and where its output goes.

    kind, its opening word (`{`, `(`, `if`, `loop` for any loop, `case`); state, where
    a `case` or `for` is in its header; define, the function it is the body of, else
    empty; piped, whether a pipe takes its output; redirects, those after its end.
    """

    def __init__(self, kind: str, define: str, state: str = "") -> None:
        """Open the compound command."""
        self.kind: str = kind
        self.define: str = define
        self.state: str = state
        self.piped: bool = False
        self.redirects: list[tuple[shell_cmd.Redirect, shell_cmd.Word]] = []


class _Simple:
    """A simple command a walk reads, with what runs around it.

    frames, the compound commands it is inside, outermost first; container, the word
    whose substitution holds it, else None; before and after, the operators around it
    (None at a list's edge); piped, whether a pipe takes its output.
    """

    def __init__(
        self,
        frames: tuple[_Frame, ...],
        container: shell_cmd.Word | None,
        before: str | None,
    ) -> None:
        """Start the command with no words."""
        self.frames: tuple[_Frame, ...] = frames
        self.container: shell_cmd.Word | None = container
        self.before: str | None = before
        self.after: str | None = None
        self.piped: bool = False
        self.words: list[shell_cmd.Word] = []
        self.assigns: list[shell_cmd.Word] = []
        self.redirects: list[tuple[shell_cmd.Redirect, shell_cmd.Word]] = []

    @property
    def argv(self) -> list[str]:
        """The text of each word."""
        return [w.text for w in self.words]

    @property
    def top(self) -> bool:
        """Whether it runs, unconditionally, in the body's own list.

        Inside its `{ }` only, in no substitution, and with no `&&`, `||`, pipe or `&`
        on either side.
        """
        return (
            self.container is None
            and [f.kind for f in self.frames] == ["{"]
            and self.before in PLAIN | {None}
            and self.after in PLAIN | {None}
        )


class _Walk:
    """A text's commands and every word in it, each in the place bash reads it.

    cmds, its simple commands, those in substitutions too; slots, each word with its
    place ("head", "arg", "assign", "redirect", "subject" or "pattern" of a `case`,
    "test" for a `[[ ]]` string operand, "list" of a `for`, "other") and its command;
    inner, the words of each word's substitutions, by the word's id; names, the name
    and the length of the `NAME=` an assigning word starts with, by its id; confused,
    whether the walk met a shape it does not follow; for_all, whether a `for` loops
    over the positionals; exec_out, whether an `exec` moves stdout or stderr.
    """

    def __init__(self, text: str) -> None:
        """Walk text's tokens once."""
        self.cmds: list[_Simple] = []
        self.slots: list[tuple[str, shell_cmd.Word, _Simple | None]] = []
        self.inner: dict[int, list[shell_cmd.Word]] = {}
        self.names: dict[int, tuple[str, int]] = {}
        self.confused: bool = False
        self.for_all: bool = False
        try:
            _Reader(self, shell_cmd.scan(text)[0], None, []).run()
        except RecursionError:  # TooManyReadingsError too
            self.confused = True
        self.exec_out: bool = any(
            c.argv[:1] == ["exec"] and not all(_benign(*r) for r in c.redirects)
            for c in self.cmds
        )

    def word(
        self,
        w: shell_cmd.Word,
        slot: str,
        cmd: _Simple | None,
        sink: list[shell_cmd.Word],
    ) -> None:
        """Record w in its slot, then walk its array elements and substitutions."""
        sink.append(w)
        self.slots.append((slot, w, cmd))
        inner = self.inner.setdefault(id(w), [])
        for e in w.array or []:
            self.word(e, "other", cmd, inner)
        for sub in w.subs:
            _Reader(self, sub, w, inner).run()


class _Reader:
    """One token list's walk: a text's, or a substitution's inside container.

    stack, the compound commands open; cmd, the simple command being read; closed, the
    compound command that just ended (a redirect or pipe after it is its); before, the
    operator before the next command; start, whether a reserved word may stand next;
    define, the function whose body the next compound command is.
    """

    def __init__(
        self,
        walk: _Walk,
        tokens: list[shell_cmd.Token],
        container: shell_cmd.Word | None,
        sink: list[shell_cmd.Word],
    ) -> None:
        """Start before the first token."""
        self.walk: _Walk = walk
        self.tokens: list[shell_cmd.Token] = tokens
        self.container: shell_cmd.Word | None = container
        self.sink: list[shell_cmd.Word] = sink
        self.stack: list[_Frame] = []
        self.cmd: _Simple | None = None
        self.closed: _Frame | None = None
        self.before: str | None = None
        self.start: bool = True
        self.define: str = ""
        self.i: int = 0

    @property
    def top(self) -> _Frame | None:
        """The innermost compound command open."""
        return self.stack[-1] if self.stack else None

    def run(self) -> None:
        """Walk every token."""
        while self.i < len(self.tokens):
            t = self.tokens[self.i]
            self.i += 1
            if isinstance(t, shell_cmd.Redirect):
                self.redirect(t)
            elif isinstance(t, str):
                self.operator(t)
            elif not self.header(t) and not self.keyword(t):
                self.plain(t)

    def word(self, w: shell_cmd.Word, slot: str) -> None:
        """Record w in its slot, with the command being read."""
        self.walk.word(w, slot, self.cmd, self.sink)

    def simple(self) -> _Simple:
        """Return the simple command being read, started here if none is."""
        if self.cmd is None:
            self.cmd = _Simple(tuple(self.stack), self.container, self.before)
            self.walk.cmds.append(self.cmd)
            self.start, self.define = False, ""
        return self.cmd

    def redirect(self, op: shell_cmd.Redirect) -> None:
        """Give the redirect to the command being read, or the compound just ended."""
        target = self.tokens[self.i] if self.i < len(self.tokens) else None
        if not isinstance(target, shell_cmd.Word):
            self.walk.confused = True
            return
        self.i += 1
        owner = self.closed or self.simple()
        owner.redirects.append((op, target))
        self.word(target, "redirect")

    def operator(self, t: str) -> None:
        """Follow a list operator, a parenthesis or a `case` clause's end."""
        top = self.top
        if top is not None and top.kind == "case" and top.state:
            self.patterns(t, top)
            return
        if self.cmd is not None:
            self.cmd.after, self.cmd.piped = t, t in PIPES
        elif self.closed is not None and t in PIPES:
            self.closed.piped = True
        self.cmd, self.closed, self.start = None, None, True
        if t in ("(", ")"):
            self.paren(t, top)
            return
        if top is not None and top.kind == "case":
            if t == ";;" or (t == "&" and self.before == ";"):
                top.state = "pattern"
        elif t == ";;":
            self.walk.confused = True
        if top is not None and top.state in ("in", "list") and t in PLAIN:
            self.walk.for_all = self.walk.for_all or top.state == "in"
            top.state = "do"
        self.before = t

    def patterns(self, t: str, top: _Frame) -> None:
        """Follow an operator in a `case` header: a pattern's `(`, `|` or `)`."""
        if t == ")" and top.state == "pattern":
            top.state, self.start, self.before = "", True, None
        elif t not in ("(", "|", "\n", "&") or top.state == "subject":
            self.walk.confused = True

    def paren(self, t: str, top: _Frame | None) -> None:
        """Open or close a subshell, or walk an arithmetic `(( ))`."""
        if t == ")":
            if top is not None and top.kind == "(":
                self.closed, self.start = self.stack.pop(), False
            else:
                self.walk.confused = True
        elif self.tokens[self.i : self.i + 1] == ["("]:
            self.arithmetic()
            if top is not None and top.state == "name":
                top.state = "do"
        elif top is not None and top.state == "name":
            self.walk.confused = True
        else:
            self.stack.append(_Frame("(", self.define))
            self.define, self.before = "", None

    def header(self, t: shell_cmd.Word) -> bool:
        """Whether t is a word of a `case` or `for` header, recorded as such."""
        top = self.top
        if top is None or not top.state:
            return False
        bare = _is(t, t.text)
        if top.kind == "case" and top.state == "subject":
            self.word(t, "subject")
            top.state = "in"
        elif top.kind == "case" and top.state == "pattern":
            if bare and t.text == "esac":
                self.closed, self.start = self.stack.pop(), False
            else:
                self.word(t, "pattern")
        elif top.state == "name":
            self.word(t, "other")
            top.state = "in"
        elif top.state == "list":
            self.word(t, "list")
        elif bare and t.text == "in" and top.state == "in":
            top.state = "pattern" if top.kind == "case" else "list"
        elif bare and t.text == "do" and top.state in ("in", "do"):
            self.walk.for_all = self.walk.for_all or top.state == "in"
            top.state, self.start, self.before = "", True, None
        else:
            self.walk.confused = True
        return True

    def keyword(self, t: shell_cmd.Word) -> bool:
        """Whether t is a reserved word or a function header, followed as such."""
        if self.cmd is not None or not self.start or not _is(t, t.text):
            return False
        kw, top = t.text, self.top
        if kw in OPENS:
            self.stack.append(_Frame(OPENS[kw], self.define, STATES.get(kw, "")))
            self.define, self.before = "", None
        elif kw in CLOSES:
            if top is None or top.kind != CLOSES[kw]:
                self.walk.confused = True
            else:
                self.closed, self.start = self.stack.pop(), False
        elif kw in ("then", "do", "else", "elif"):
            self.before = None
        elif kw == "[[":
            self.test()
        elif kw == "function" or self.tokens[self.i : self.i + 2] == ["(", ")"]:
            self.header_of(kw)
        return kw in RESERVED or self.define != ""

    def header_of(self, kw: str) -> None:
        """Skip a function's header: `function` and its name, or the `()` after one."""
        if kw == "function":
            name = self.tokens[self.i] if self.i < len(self.tokens) else None
            self.define = name.text if isinstance(name, shell_cmd.Word) else ""
            self.i += 1
        else:
            self.define = kw
        if self.tokens[self.i : self.i + 2] == ["(", ")"]:
            self.i += 2

    def plain(self, t: shell_cmd.Word) -> None:
        """Add t to the simple command being read: an assignment, its name or an arg."""
        cmd = self.simple()
        m = ASSIGN.match(t.parts[0][1]) if t.parts[0][0] == "lit" else None
        if m and not cmd.words:
            self.walk.names[id(t)] = (m[1], m.end())
            cmd.assigns.append(t)
            self.word(t, "assign")
            return
        if m and cmd.argv[:1] and cmd.argv[0] in COMPUTED_NAMES:
            self.walk.names[id(t)] = (m[1], m.end())
        cmd.words.append(t)
        self.word(t, "arg" if len(cmd.words) > 1 else "head")

    def test(self) -> None:
        """Walk a `[[ ]]` up to its `]]`.

        An operand of `==`, `=`, `!=`, `=~`, `-z` or `-n` is a "test" slot: bash
        compares it as a string. Any other word is "other": an arithmetic operator or
        `-v` evaluates its operand.
        """
        seq: list[shell_cmd.Token] = []
        while self.i < len(self.tokens) and not _is(self.tokens[self.i], "]]"):
            seq.append(self.tokens[self.i])
            self.i += 1
        self.walk.confused = self.walk.confused or self.i == len(self.tokens)
        self.i += 1
        self.start = False
        for j, t in enumerate(seq):
            if isinstance(t, shell_cmd.Word):
                prev, nxt = seq[j - 1] if j else None, seq[j + 1 : j + 2] or [None]
                ok = _is(prev, "-z", "-n", *STRING_TESTS) or _is(nxt[0], *STRING_TESTS)
                self.word(t, "test" if ok else "other")

    def arithmetic(self) -> None:
        """Walk a `(( ))` whose second `(` is next; every word in it is "other"."""
        depth = 1
        while self.i < len(self.tokens) and depth:
            t = self.tokens[self.i]
            self.i += 1
            if isinstance(t, shell_cmd.Word):
                self.word(t, "other")
            elif t in ("(", ")"):
                depth += 1 if t == "(" else -1
        self.start = False


def _is(t: shell_cmd.Token | None, *texts: str) -> bool:
    """Whether t is an unquoted word whose text is one of texts."""
    return (
        isinstance(t, shell_cmd.Word)
        and len(t.parts) == 1
        and t.parts[0][0] == "lit"
        and t.parts[0][1] in texts
    )


def _benign(op: shell_cmd.Redirect, target: shell_cmd.Word) -> bool:
    """Whether a redirect leaves stdout and stderr where they were, or drops them.

    An input, a copy of one std stream to the other, `/dev/null`.
    """
    if op.startswith("<") and op != "<>":
        return True
    if op == ">&" and target.text in ("1", "2", "-"):
        return True
    return op in (">", ">>", ">|", ">&", "&>", "&>>") and target.parts == [
        ("lit", "/dev/null")
    ]


def _single(w: shell_cmd.Word) -> str | None:
    """Return w's text when bash passes it as one argument as written, else None."""
    if not w.static or w.array is not None:
        return None
    if any(k == "lit" and re.search(r"[*?\[{~]", s) for k, s in w.parts):
        return None
    return w.text


@functools.lru_cache(maxsize=64)
def _walked(text: str) -> _Walk:
    """Return text's walk."""
    return _Walk(text)


class _Given(NamedTuple):
    """What a body is given.

    positions, the arguments holding a value; tracked, the names holding one where it
    starts (its caller's: bash's dynamic scope); args, the call's argument words as
    written (_single; VALUE where a value stands).
    """

    positions: frozenset[int]
    tracked: frozenset[str]
    args: tuple[str | None, ...]


class _SpentError(Exception):
    """The reading's proof budget ran out: the argument stays executable."""


class _Proof:
    """Whether a function body keeps the values it gets data (runs_argument).

    given, what the body is given (_Given); depth, how many levels of in-text
    functions may still be read; printed, set when a value reaches the body's stdout;
    budget, the reading's (filled_calls' and the proofs', index 1 here).
    """

    def __init__(  # noqa: PLR0913 - the reading's budget rides along
        self,
        text: str,
        body: str,
        given: _Given,
        depth: int,
        data_only: frozenset[str],
        *,
        budget: list[int],
    ) -> None:
        """Hold one body's proof."""
        self.budget: list[int] = budget
        self.text: str = text
        self.body: str = body
        self.positions: frozenset[int] = given.positions
        self.args: tuple[str | None, ...] = given.args
        self.depth: int = depth
        self.data_only: frozenset[str] = data_only
        self.walk: _Walk = _walked(body)
        self.shifts: list[tuple[int, int]] | None = []
        self.printed: bool = False
        self.tracked: set[str] = set(CARRIERS) | self._kept(given.tracked)
        self.bare: re.Pattern[str] = re.compile(r"(?!)")

    def charge(self, steps: int) -> None:
        """Spend steps of the reading's proof budget; raise _SpentError past it."""
        self.budget[1] -= steps
        if self.budget[1] < 0:
            raise _SpentError

    def run(self) -> tuple[bool, bool]:
        """Return whether every use of a value is a data position, and printed.

        Each pass over the body's words is charged to the reading's budget.
        """
        w = self.walk
        self.charge(len(w.slots) + 1)
        if (
            w.confused
            or not self.body.startswith("{")
            or shell_cmd.REDEFINES.search(self.body)
            or self._evaluates()
            or (w.for_all and self.positions)
        ):
            return False, False
        self._shift_map()
        self._fix()
        ok = (
            all(self._slot(*s) for s in w.slots)
            and self._declared()
            and self._callees()
        )
        return ok, self.printed

    def _kept(self, tracked: frozenset[str]) -> set[str]:
        """Return the caller's tracked names this body does not declare first.

        A name the body declares `local` (`declare`, `typeset`) with a value that
        expands nothing, unconditionally at its top and before any other mention, is
        the body's own.
        """
        kept = set(tracked)
        for c in self.walk.cmds:
            if not (c.top and c.argv[:1] and c.argv[0] in shell_cmd.DECLARERS):
                continue
            if any(x.startswith(("-", "+")) for x in c.argv[1:]):
                continue
            for x in c.words[1:]:
                name = self.walk.names.get(id(x), (x.text, 0))[0]
                if name not in kept or not x.static:
                    continue
                first = re.search(rf"\b{re.escape(name)}\b", self.body)
                if first and first.start() == x.start:
                    kept.discard(name)
        return kept

    def _evaluates(self) -> bool:
        """Whether the body holds an evaluator, a computed command name or a coproc."""
        if EVAL_NAMES.search(self.body) or any(s in self.body for s in EVAL_SUFFIXES):
            return True
        for c in self.walk.cmds:
            if not c.words:
                continue
            if not c.words[0].static or c.argv[0] == "coproc":
                return True
            argv = c.argv
            heads = argv[:2] if argv[0] in ("command", "builtin") else argv[:1]
            if any(h in EVAL_COMMANDS for h in heads):
                return True
            for cmd, opt in EVAL_OPTIONS:
                if cmd in heads and any(_option(x, opt) for x in argv[1:]):
                    return True
        return False

    def _shift_map(self) -> None:
        """Set shifts: each top-level `shift N` by offset; None when one is unknown.

        A `shift` with a computed count, one not at the body's top or past the
        arguments the call is known to have, and a `set` that may set the positionals,
        leave every positional unknown.
        """
        known = next((j for j, a in enumerate(self.args) if a is None), len(self.args))
        total = 0
        shifts: list[tuple[int, int]] = []
        for c in self.walk.cmds:
            argv = c.argv
            if argv[:1] == ["set"] and _sets_positionals(argv[1:]):
                self.shifts = None
                return
            if argv[:1] != ["shift"]:
                continue
            n = "" if argv[2:] else (argv[1:] or ["1"])[0]
            if not (c.top and n.isdigit() and c.words[-1].static):
                self.shifts = None
                return
            total += int(n)
            if total > known:
                self.shifts = None
                return
            shifts.append((c.words[0].start, int(n)))
        self.shifts = shifts

    def _shift(self, at: int) -> int:
        """Return how far the positionals moved before offset at."""
        return sum(n for s, n in self.shifts or [] if s < at)

    def _covers(self, ref: str, at: int) -> bool:
        """Whether a reference at offset at may expand to a value."""
        if ref in ("@", "*") or ref.isdigit():
            if not self.positions:
                return False
            if self.shifts is None:
                return True
            moved = self._shift(at)
            if ref.isdigit():
                return int(ref) + moved in self.positions
            return max(self.positions) > moved
        return ref in self.tracked

    def _mentions(self, s: str) -> bool:
        """Whether an expansion the proof does not follow may read a value."""
        if "${!" in s or self.bare.search(s):
            return True
        return bool(self.positions) and re.search(r"\$\{?#?[0-9@*]", s) is not None

    def _use(self, w: shell_cmd.Word) -> str | None:
        """Return "carry" when w's value may hold a value, "unsafe" when w reads one.

        "unsafe": a value in an expansion the proof does not follow (an operator, a
        subscript, an indirect name), or a tracked name as bare text (arithmetic, a
        nameref, `unset`). Its own `NAME=` aside.
        """
        found: str | None = None
        skip = self.walk.names.get(id(w), ("", 0))[1]
        for j, (kind, part) in enumerate(w.parts):
            s = part[skip:] if j == 0 else part
            if kind != "exp":
                if self.bare.search(s):
                    return "unsafe"
            elif not s.startswith(SUBSTITUTIONS):
                m = REF.fullmatch(s)
                if m is None and self._mentions(s):
                    return "unsafe"
                if m is not None and self._covers(m["a"] or m["b"], w.start):
                    found = "carry"
        if w.heredoc is not None and w.expands:
            refs = REF.finditer(w.heredoc)
            if self._mentions(w.heredoc) or any(
                self._covers(m["a"] or m["b"], w.start) for m in refs
            ):
                found = "carry"
        if any(self._use(x) for x in self.walk.inner.get(id(w), [])):
            found = "carry"
        return found

    def _fix(self) -> None:
        """Track every name the body sets from a value, until no more are found."""
        while True:
            names = "|".join(re.escape(n) for n in sorted(self.tracked))
            self.bare = re.compile(rf"\b(?:{names})\b")
            self.charge(len(self.walk.slots))
            grew = False
            for _, w, _ in self.walk.slots:
                name = self.walk.names.get(id(w))
                if name and name[0] not in self.tracked and self._use(w):
                    self.tracked.add(name[0])
                    grew = True
            if not grew:
                return

    def _slot(self, slot: str, w: shell_cmd.Word, c: _Simple | None) -> bool:
        """Whether w, in its slot, keeps every value it holds data."""
        use = self._use(w)
        if use is None or (use == "carry" and slot in ("subject", "pattern", "test")):
            return True
        if use == "unsafe" or c is None or slot not in ("assign", "arg"):
            return False
        name = self.walk.names.get(id(w), ("", 0))[0]
        if slot == "assign":
            return not c.words and _settable(name)
        head = c.argv[0]
        if head in shell_cmd.DECLARERS:
            return bool(name) and _settable(name) and not _options(c)
        return head in _definitions(self.text) or self._prints(c)

    def _prints(self, c: _Simple) -> bool:
        """Whether c is a data_only command that keeps its arguments data (T4).

        Not `test -v`, nor `grep` or `rg` with an option (`--pre` runs a program); its
        output reaches the body's stdout, the terminal, /dev/null or a substitution.
        A callee of that name is read as the function (_callees).
        """
        head = c.argv[0]
        if head not in self.data_only or c.assigns or not _flows(c, self.walk):
            return False
        if head in ("test", "[") and "-v" in c.argv:
            return False
        if head in ("grep", "egrep", "fgrep", "rg") and _options(c):
            return False
        self.printed = self.printed or c.container is None
        return True

    def _declared(self) -> bool:
        """Whether each computed name a declaration sets reads as a static word.

        Only a positional whose call word is static, or a name set only from one, read
        as that word; never a value, nor a name that changes what runs.
        """
        for c in self.walk.cmds:
            if not c.argv[:1] or c.argv[0] not in COMPUTED_NAMES:
                continue
            for x in c.words[1:]:
                if x.parts[0][0] != "exp":
                    continue
                m = REF.fullmatch(x.parts[0][1]) if len(x.parts) == 1 else None
                ref = (m["a"] or m["b"]) if m else ""
                at = self._position(ref, x.start) if ref.isdigit() else self._fixed(ref)
                word = self.args[at - 1] if at and 0 < at <= len(self.args) else None
                if word is None or not (word == "-" or _settable(word)):
                    return False
                if word in self.tracked:
                    return False
        return True

    def _position(self, ref: str, at: int) -> int | None:
        """Return the call argument a positional reference at offset at reads."""
        return None if self.shifts is None else int(ref) + self._shift(at)

    def _fixed(self, name: str) -> int | None:
        """Return the call argument every assignment of name reads, else None."""
        found: set[int | None] = set()
        for _, w, _ in self.walk.slots:
            if self.walk.names.get(id(w), ("", 0))[0] != name:
                continue
            skip = self.walk.names[id(w)][1]
            rest = [(k, s[skip:] if j == 0 else s) for j, (k, s) in enumerate(w.parts)]
            rest = [p for p in rest if p[1]]
            m = REF.fullmatch(rest[0][1]) if len(rest) == 1 else None
            ref = (m["a"] or m["b"]) if m else ""
            found.add(self._position(ref, w.start) if ref.isdigit() else None)
        return found.pop() if len(found) == 1 else None

    def _callees(self) -> bool:
        """Whether every in-text function the body calls proves data too (T5).

        Each is read at one level less, with the body's tracked names (bash's dynamic
        scope) and, as its positions, the arguments the call gives it a value in, each
        a lone reference. A callee whose output holds a value must print where the
        body's own command would.
        """
        defs = _definitions(self.text)
        aliased = _hidden(self.text)
        for c in self.walk.cmds:
            if not c.argv[:1] or c.argv[0] not in defs:
                continue
            if aliased is None or c.argv[0] in aliased or self.depth <= 1:
                return False
            positions: set[int] = set()
            args: list[str | None] = []
            for j, x in enumerate(c.words[1:], 1):
                use = self._use(x)
                m = REF.fullmatch(x.parts[0][1]) if len(x.parts) == 1 else None
                if use is None:
                    args.append(_single(x))
                    continue
                if use == "unsafe" or m is None or (m["a"] or m["b"]) in ("@", "*"):
                    return False
                positions.add(j)
                args.append(VALUE)
            for d in defs[c.argv[0]]:
                given = _Given(
                    frozenset(positions), frozenset(self.tracked), tuple(args)
                )
                ok, printed = _Proof(
                    self.text,
                    d.body,
                    given,
                    self.depth - 1,
                    self.data_only,
                    budget=self.budget,
                ).run()
                if not ok or (printed and not _flows(c, self.walk)):
                    return False
                if printed and c.container is not None:
                    return False
                self.printed = self.printed or printed
        return True


def _option(word: str, opt: str) -> bool:
    """Whether word sets opt: a short option in a cluster (`-ea`), else the word."""
    if opt.startswith("-"):
        return word.startswith("-") and not word.startswith("--") and opt[1] in word
    return word == opt


def _options(c: _Simple) -> bool:
    """Whether any argument of c is an option."""
    return any(x.startswith(("-", "+")) for x in c.argv[1:])


def _sets_positionals(args: list[str]) -> bool:
    """Whether `set` with args may set the positionals: any word not an option."""
    after_o = False
    for a in args:
        if not after_o and (a in ("-", "--") or not a.startswith(("-", "+"))):
            return True
        after_o = a in ("-o", "+o")
    return False


def _settable(name: str) -> bool:
    """Whether a value may be assigned to name and stay data."""
    return (
        NAME.fullmatch(name) is not None
        and name not in CHANGES_RUN
        and not name.startswith("BASH")
        and not EVAL_NAMES.fullmatch(name)
    )


def _flows(c: _Simple, walk: _Walk) -> bool:
    """Whether c's output reaches its body's stdout, the terminal or /dev/null.

    No pipe takes it, from c or a compound command around it; every redirect keeps or
    drops it; no `exec` moves it.
    """
    if c.piped or walk.exec_out or any(f.piped for f in c.frames):
        return False
    redirects = [*c.redirects, *(r for f in c.frames for r in f.redirects)]
    return all(_benign(*r) for r in redirects)


def _reaches(walk: _Walk, at: int, seen: set[str]) -> bool:
    """Whether what the command at offset at prints reaches the terminal.

    It is in no substitution and no pipe takes it, from it or a compound command
    around it; a redirect to a file is the reader's cross-call limit. Inside a
    function's body, every call of that function must reach it too.
    """
    c = next((c for c in walk.cmds if c.words and c.words[0].start == at), None)
    if c is None or c.container is not None:
        return False
    if c.piped or any(f.piped for f in c.frames):
        return False
    for f in c.frames:
        if f.define:
            if f.define in seen:
                return False
            seen.add(f.define)
            calls = [x for x in walk.cmds if x.argv[:1] == [f.define]]
            if not all(_reaches(walk, x.words[0].start, seen) for x in calls):
                return False
    return True


def runs_argument(  # noqa: PLR0913 - the reading's budget rides along
    call: shell_cmd.Cmd,
    k: int,
    text: str,
    depth: int,
    data_only: frozenset[str],
    *,
    budget: list[int],
) -> bool:
    """Whether the function call runs may run its argument k (1-based) as written.

    False only when the receiver (_receivers: a function text defines at its top,
    before the call, with no alias, source or computed eval) is proved, in every
    definition, to keep the value data. Every word before k is one static argument;
    the value is followed through positionals (a literal top-level `shift` moves
    them), assignments, substitutions and in-text callees to depth levels, and each
    use is one of five data positions: a tracked assignment's value, a `case` subject
    or pattern, a string operand of `[[ ]]`, an argument of a data_only command
    whose output reaches the terminal or a substitution, an argument of a callee
    proved the same way. Any other use, and any EVALUATORS entry in a body read,
    keeps the argument executable; so does depth 0. A value the function prints
    must reach the terminal from the call. budget, the reading's (filled_calls'):
    every proof step of the reading is charged to its second entry (PROOF_MAX at the
    reading's start), and past it the argument stays executable.
    """
    if depth <= 0 or not 0 < k < len(call.words) or budget[1] <= 0:
        return True
    defs = _receivers(call, text)
    if defs is None:
        return True
    args = [_single(w) for w in call.words[1:]]
    value = args[k - 1]
    if None in args[:k] or value is None or not re.fullmatch(r"[^\s*?\[]+", value):
        return True
    args[k - 1] = VALUE
    walk = _walked(text)
    start = call.words[0].start
    for d in defs:
        given = _Given(frozenset({k}), frozenset(), tuple(args))
        try:
            proof = _Proof(text, d.body, given, depth, data_only, budget=budget)
            ok, printed = proof.run()
        except _SpentError:
            return True
        if not ok or (printed and (walk.confused or not _reaches(walk, start, set()))):
            return True
    return False
