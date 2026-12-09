# SPDX-License-Identifier: MIT
"""shell_cmd.py's reading of a command line, checked against bash where bash can say.

- Words: a simple command's words, quotes and escapes read, against bash's `set --` of
  the same text.
- Lists: the simple commands a line of `&&`, `||`, `;`, `|`, groups, subshells,
  comments, continuations and heredocs runs, against the commands bash runs: with PATH
  empty every command falls to command_not_found_handle, which records its words.
- Where shell_cmd differs from bash on purpose (it expands nothing, and reads a CR as a
  blank), the difference is asserted as expected, and bash is run to show it is one.
- Unwrapping (`env`, `timeout`, `bash -c`, `eval`) bash cannot show: expected events,
  by hand.

The bash checks skip when bash is absent.
"""

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import ClassVar

from typing_extensions import override

import shell_cmd

BASH = shutil.which("bash") or ""
# a backslash: the `$'\u…'` cases are built with it, so no `\u` sits in a string literal
BS = chr(92)
# the shells fed a file on stdin, and the commands run through an alias, read by hand
FED_ROWS = 37
ALIAS_ROWS = 7

# Simple commands whose words bash and shell_cmd must read alike.
WORDS = [
    "git push origin main",
    "git  push\torigin   main",
    "'git' \"push\" origin",
    r"g\it p\ush origin",
    "git \\\n push origin",
    "echo \"a b\" 'c d' e\\ f",
    'echo "it\'s" \'say "hi"\'',
    r'echo "a\"b" "c\\d" "e\$f" "g\`h"',
    r'echo "\a\b" "\n"',
    r"echo 'a\nb' 'a\'",
    r"echo 'a'\''b'",
    'echo "line one\\\ncontinued"',
    "echo '' \"\" a''b",
    "echo \"a\"b'c'$'d'",
    r"echo a\\b a\ ",
    "echo a#b # a comment && git push",
    r"echo \#not-a-comment",
    r"echo x\\",
    'echo café "naïve"',
    "echo -- -n -e",
    "FOO='a b' BAR=1 git -C \"/a b/wt\" commit -m 'x y'",
    "env FOO=1 nice -n 5 git push",
    "echo *.no-such-file",
    'echo $"locale string"',
    r"echo $'a\nb' $'tab\there' $'q\'s' $'\"' $'\?' $'\\'",
    r"echo $'\x70ush' $'\160ush' $'\101\102' $'\x41B' $'\x4' $'it\x27s'",
    r"echo $'\e[0m' $'\E' $'\a\b\f\v\r'",
    f"git $'{BS}u0070ush' $'{BS}U00000070ush'",
    f"echo $'{BS}u263a' $'{BS}u' $'{BS}U'",
    r"echo $'\cA' $'\cz' $'\c'",
    r"echo $'\q' $'\x' $'p\ush'",
    # inside double quotes `$'` and `$"` are plain text
    'echo "$\'x\'" "a$"\'b\' "$\'"',
]

# Lines of several commands, every word static and no command a builtin: the commands
# bash runs, in order. `fail` is a command whose handler returns 1, so `||` runs what
# follows it.
LISTS = [
    "git a && git b",
    "git a;git b",
    "git a&&git b",
    "fail a || git b",
    "git a\ngit b",
    "# only a comment\ngit a # && git b",
    "git a && \\\ngit b",
    "(cd /tmp && ls) && git b",
    "{ git a; git b; }",
    "! git a; git b",
    "if git a; then git b; fi",
    "time git a",
    "FOO=1 BAR=2 git a && X=1 git b",
    "git a >out 2>&1 && git b </dev/null",
    "cat <<EOF && git b\nfoo && bar\nEOF\ngit c",
    "cat <<'EOF'\ngit push origin main\nEOF",
    'cat <<"E"OF\n$(git push)\nEOF\ngit d',
    "cat <<-EOF\n\tgit push\n\tEOF\ngit e",
    "cat <<A <<B\na\nA\nb\nB\ngit f",
    'cat <<< "git a && git b"; git c',
    r"\git a; 'git' b; g\it c",
    "echo 'git push' && git log --grep push",
    "git a | git b",
    "git a & git b",
]

# What shell_cmd reads where bash reads otherwise on purpose: (text, shell_cmd's words,
# static).
EXPECTED_DIFFERENCES = [
    ("echo $HOME", ["echo", "$HOME"], False),
    ("echo ${HOME}/x", ["echo", "${HOME}/x"], False),
    ("echo $(echo hi)", ["echo", "$(echo hi)"], False),
    ("echo `echo hi`", ["echo", "`echo hi`"], False),
    ("echo $((1 + 2))", ["echo", "$((1 + 2))"], False),
    ("echo ~/x", ["echo", "~/x"], True),
    ("echo {a,b}", ["echo", "{a,b}"], True),
    ("echo a\rb", ["echo", "a", "b"], True),
]


def token_text(token: shell_cmd.Token) -> str:
    """A word's text, or an operator token as it is."""
    return token.text if isinstance(token, shell_cmd.Word) else token


def commands(text: str) -> list[shell_cmd.Cmd]:
    """The simple commands among the events of text."""
    return [e[1] for e in shell_cmd.events(text) if e[0] == "cmd"]


def bash_words(text: str, cwd: str) -> list[str]:
    """Bash's words of a simple command, as `set --` reads it."""
    r = subprocess.run(
        [
            BASH,
            "--norc",
            "--noprofile",
            "-c",
            'eval "set -- $1"; printf "%s\\0" "$@"',
            "_",
            text,
        ],
        capture_output=True,
        cwd=cwd,
        env={"PATH": "/nonexistent-dsp", "HOME": cwd, "LANG": "C.UTF-8"},
        check=False,
    )
    return r.stdout.decode("utf-8", "surrogateescape").split("\0")[:-1]


HANDLER = r"""
command_not_found_handle() {
    # one printf, one write: a pipeline's commands run at once and interleaved two
    printf '%s\0' "$@" $'\1' >&3
    [ "$1" != fail ]
}
{ eval "$1"; wait; } 3>"$2" >/dev/null 2>&1
"""


def bash_runs(text: str, cwd: str) -> list[list[str]]:
    """The argv of each command bash runs for text that it cannot find.

    That is every command that is not a builtin.
    """
    out = Path(cwd) / "runs"
    _ = subprocess.run(
        [BASH, "--norc", "--noprofile", "-c", HANDLER, "_", text, out],
        cwd=cwd,
        env={"PATH": "/nonexistent-dsp", "HOME": cwd, "LANG": "C.UTF-8"},
        capture_output=True,
        check=False,
    )
    fields = out.read_bytes().decode("utf-8", "surrogateescape").split("\0")[:-1]
    runs: list[list[str]] = []
    cur: list[str] = []
    for field in fields:
        if field == "\1":
            runs.append(cur)
            cur = []
        else:
            cur.append(field)
    return runs


class ShellCmdAgainstBash(unittest.TestCase):
    """The words and commands shell_cmd reads, against the ones bash reads."""

    _tmp: ClassVar[tempfile.TemporaryDirectory[str]]
    cwd: ClassVar[str]
    builtins: ClassVar[set[str]]

    @override
    @classmethod
    def setUpClass(cls) -> None:
        """Skip without bash; else make a working directory and list bash's builtins."""
        if not BASH:
            msg = "bash is not installed"
            raise unittest.SkipTest(msg)
        cls._tmp = tempfile.TemporaryDirectory(prefix="dsp-sh-")
        cls.cwd = cls._tmp.name
        r = subprocess.run(
            [BASH, "--norc", "--noprofile", "-c", "compgen -b"],
            capture_output=True,
            text=True,
            check=True,
        )
        cls.builtins = set(r.stdout.split())

    @override
    @classmethod
    def tearDownClass(cls) -> None:
        """Remove the working directory."""
        cls._tmp.cleanup()

    def test_words(self) -> None:
        """A simple command's words are the ones bash's `set --` reads."""
        for text in WORDS:
            with self.subTest(text):
                tokens = shell_cmd.scan(text)[0]
                assert all(
                    isinstance(t, shell_cmd.Word) and t.static for t in tokens
                ), f"corpus case is not one static simple command: {tokens}"
                words = [t for t in tokens if isinstance(t, shell_cmd.Word)]
                assert [w.text for w in words] == bash_words(text, self.cwd)

    def test_lists(self) -> None:
        """A line's simple commands are the ones bash runs, in order."""
        for text in LISTS:
            with self.subTest(text):
                cmds = commands(text)
                assert all(w.static for c in cmds for w in c.words), (
                    "corpus case has a computed word"
                )
                mine = [c.argv for c in cmds if c.words and c.name not in self.builtins]
                theirs = bash_runs(text, self.cwd)
                if any(op in text for op in ("|", "&")) and "&&" not in text:
                    # a pipeline's and a background job's commands run at once
                    mine, theirs = sorted(mine), sorted(theirs)
                assert mine == theirs

    def test_expected_differences(self) -> None:
        """Where shell_cmd reads otherwise on purpose, bash does read otherwise."""
        for text, words, static in EXPECTED_DIFFERENCES:
            with self.subTest(text):
                tokens = shell_cmd.scan(text)[0]
                assert [token_text(t) for t in tokens] == words
                assert (
                    all(isinstance(t, shell_cmd.Word) and t.static for t in tokens)
                    == static
                )
                assert bash_words(text, self.cwd) != words, "bash reads it alike"


# (text, [(argv, assignment names, the operator before it)] of its commands)
UNWRAP_CASES: list[tuple[str, list[tuple[list[str], list[str], str | None]]]] = [
    ("env FOO=1 BAR=2 git push", [(["git", "push"], ["FOO", "BAR"], None)]),
    # a bare `-` is env's -i: the command after it runs
    ("env - git push o main", [(["git", "push", "o", "main"], [], None)]),
    ("timeout 60 git push origin", [(["git", "push", "origin"], [], None)]),
    ("nice -n 5 nohup git push", [(["git", "push"], [], None)]),
    ("command -v git", [(["command", "-v", "git"], [], None)]),
    (
        "bash -c 'git push; cd x'",
        [(["git", "push"], [], None), (["cd", "x"], [], ";")],
    ),
    ("eval git push", [(["git", "push"], [], None)]),
    ("sudo git push", [(["sudo", "git", "push"], [], None)]),
    (
        "cd a && cd b; cd - || ls",
        [
            (["cd", "a"], [], None),
            (["cd", "b"], [], "&&"),
            (["cd", "-"], [], ";"),
            (["ls"], [], "||"),
        ],
    ),
    (
        "X=$(git rev-parse HEAD) git push",
        [(["git", "rev-parse", "HEAD"], [], None), (["git", "push"], ["X"], None)],
    ),
    (
        "echo `git push`",
        [(["git", "push"], [], None), (["echo", "`git push`"], [], None)],
    ),
]


class Unwrapping(unittest.TestCase):
    """What the reader makes of wrappers, nested shells and `cd` chains.

    No bash run shows these.
    """

    def test_events(self) -> None:
        """A wrapper, nested shell or `cd` chain yields the commands it runs."""
        for text, want in UNWRAP_CASES:
            with self.subTest(text):
                got = [
                    (c.argv, [name for name, _ in c.assigns], c.after)
                    for c in commands(text)
                ]
                assert got == want

    def test_spans(self) -> None:
        """A scanned word's span is its raw text in the line it was read from."""
        text = "a 'b c'd \"e\"$(f g)>h <(i) j\\ k\nl"
        tokens, _ = shell_cmd.scan(text)
        words = [t for t in tokens if isinstance(t, shell_cmd.Word)]
        got = [text[w.start : w.end] for w in words]
        assert got == ["a", "'b c'd", '"e"$(f g)', "h", "<(i)", "j\\ k", "l"]
        assert all(w.source is text for w in words)
        assert shell_cmd.literal("x").source is None

    def test_opaque(self) -> None:
        """Text a shell runs that cannot be read is an opaque event."""
        for text in ("bash script.sh", "source ./env.sh", 'eval "$X"', "echo x | bash"):
            with self.subTest(text):
                kinds = [kind for kind, _ in shell_cmd.events(text)]
                assert "opaque" in kinds

    def test_fed_script(self) -> None:
        """A shell fed a static file on stdin runs it as a script; else it is unread."""
        rows = [
            ("bash < f", "f"),
            ("sh -s < f", "f"),
            ("bash - < f", "f"),
            ("cat f | bash", "f"),
            ("cat f | bash -s", "f"),
            ("cd d && bash < f", "f"),
            ("cd d && cat f | bash", "f"),
            ("cat a b | bash", None),
            ("bash < $F", None),
            ("cat f | grep x | bash", None),
            # only a file the shell is shown to read: one `<` on fd 0, or a pipe from
            # a `cat` the text leaves alone when the shell has no stdin of its own
            ("bash 0< f", "f"),
            # and only for one shell fed a file alone: anything beside it may change
            # what the shell or `cat` runs first
            ("bash -s x < f", None),
            ("bash -x < f", None),
            ("bash 2< g < f", None),
            ("bash {v}< g < f", None),
            ("cat g | bash {v}< f", None),
            ("cat g | bash < f", None),
            ("X=1 bash < f", None),
            ("cd d; bash < f", None),
            ("trap 'source defs.sh' DEBUG; cat f | bash", None),
            ("mapfile -C 'source defs.sh' -c 1 a < f; cat f | bash", None),
            ("""bind -x '"\\C-x": source defs.sh'; cat f | bash""", None),
            ("PROMPT_COMMAND='source defs.sh'; cat f | bash", None),
            ("bash < f 0<<< x", None),
            ("bash < f < g", None),
            ("bash < f <> g", None),
            ("cat f | bash 0<<< x", None),
            ("cat() { :; }; cat f | bash", None),
            ("alias cat=x; cat f | bash", None),
            # a `cat` defined, or text run in the shell, by its parsed name
            ("function 'cat' { :; }; cat f | bash", None),
            ("eval :; bash < f", None),
            ("command eval :; cat f | bash", None),
            ("cat -n f | bash", None),
            ("cat - | bash", None),
            ("bash < /dev/stdin", None),
            ("cat f | { bash; }", None),
            ("bash -c 'cat f | bash'", None),
        ]
        for text, want in rows:
            with self.subTest(text):
                found = [
                    c
                    for _, c in shell_cmd.events(text)
                    if isinstance(c, shell_cmd.Opaque)
                ]
                assert len(found) == 1
                script = found[0].script
                assert (script.text if script else None) == want
        assert len(rows) == FED_ROWS

    def test_aliases(self) -> None:
        """A first word the text made an alias runs the alias's words before its own."""
        rows = [
            ("alias p='git push origin main'; p", ["git", "push", "origin", "main"]),
            ("alias p='git push'; p origin main", ["git", "push", "origin", "main"]),
            ("alias p=ls; 'p'", ["p"]),
            (f"alias p=ls; {BS}p", ["p"]),
            ("alias a=x b='git push'; b", ["git", "push"]),
            ("p; alias p=ls", ["p"]),
            ("alias p='p -l'; p", ["p", "-l"]),
        ]
        for text, want in rows:
            with self.subTest(text):
                got = [c.argv for c in commands(text) if c.name != "alias"]
                assert got == [want]
        assert len(rows) == ALIAS_ROWS

    def test_alias_unread(self) -> None:
        """An alias of a command list or a computed value is opaque where it runs."""
        rows = (
            "alias p='cd x && git push'; p",
            'alias p="$X"; p',
            # bash reads the next word as an alias, or the alias the body names
            'alias a="b "; alias b=git; a push',
            "alias a=b; alias b=git; a push",
        )
        for text in rows:
            with self.subTest(text):
                kinds = [kind for kind, _ in shell_cmd.events(text)]
                assert kinds[-1] == "opaque"

    def test_escape_past_unicode_reads(self) -> None:
        r"""A `\U` escape past the last code point is read, not raised on."""
        tokens = shell_cmd.scan(r"echo $'\UFFFFFFFF' $'\U110000'")[0]
        want = 3  # echo and its two words
        assert len(tokens) == want


def simple(text: str) -> list[shell_cmd.Word]:
    """The words of text's tokens: operators and redirect operators left out."""
    return [t for t in shell_cmd.scan(text)[0] if isinstance(t, shell_cmd.Word)]


# (a runner's command line, the words it runs as a command)
RUN_ROWS: list[tuple[str, list[str]]] = [
    ("sudo -Eu root x", ["x"]),
    ("sudo --user=root x", ["x"]),
    ("sudo --user root x", ["x"]),
    ("sudo --preserve-env=PATH x", ["x"]),
    ("sudo -l", []),
    ("doas -u root x", ["x"]),
    ("runuser -u u -- x", ["x"]),
    ("su root s.sh", ["sh", "s.sh"]),
    ("su - root", []),
    ("uv run --with w x", ["x"]),
    ("uv run -m pytest x", ["python", "-m", "pytest", "x"]),
    ("uv run --script s.py a", ["python", "s.py", "a"]),
    ("uv --directory d run x", ["x"]),
    ("ssh host", []),
]
# (a runner's command line, the shell line it runs)
LINE_ROWS = [
    ("su - root -c 'x y'", "x y"),
    ("su -lc 'x y' root", "x y"),
    ("ssh -p 22 -o X=y host x y", "x y"),
    ("ssh host -t x", "x"),
]
# (a runner's command line, the option word the grammar does not know)
UNKNOWN_OPTIONS = [
    ("sudo --frobnicate x", "--frobnicate"),
    ("ssh -Z host x", "-Z"),
    ("doas -Eu root x", "-Eu"),
    ("ssh -F cfg h", "-F"),
    ("ssh -o Include=x h", "-o Include=x"),
    ("su -s /usr/bin/python3 -c x u", "/usr/bin/python3"),
    ("su -s /usr/bin/python3 u", "/usr/bin/python3"),
    ("uv --frobnicate run x", "--frobnicate"),
]
# (a runner's command line with no command, whether it starts a shell, runs nothing)
NO_COMMAND_ROWS = [
    ("sudo -s", True, False),
    ("sudo --login", True, False),
    ("doas -s", True, False),
    ("su - root", True, False),
    ("ssh host", True, False),
    ("sudo -l", False, True),
    ("sudo -ks", True, False),
    ("ssh -V", False, True),
    ("sudo -u root", False, False),
    ("runuser -u u", False, False),
    ("ssh", False, False),
]


class WrapperGrammar(unittest.TestCase):
    """AC-P13-3-10: sudo, doas, su, runuser, ssh and `uv run` read as each tool does.

    An option the grammar does not know is named, never guessed.
    """

    def test_runs(self) -> None:
        """A runner's options are read past: what it runs is the rest."""
        for text, want in RUN_ROWS:
            with self.subTest(text):
                ran = shell_cmd.runs(simple(text))
                assert ran is not None
                assert ran.unknown is None
                assert [w.text for w in ran.words] == want
                assert ran.line is None

    def test_lines(self) -> None:
        """`su -c` and ssh's remote words are a shell line, as each runs them."""
        for text, want in LINE_ROWS:
            with self.subTest(text):
                ran = shell_cmd.runs(simple(text))
                assert ran is not None
                assert ran.unknown is None
                assert ran.line is not None
                assert ran.line.static
                assert ran.line.text == want
                assert ran.words == []

    def test_computed_line(self) -> None:
        """A remote command with an expansion in it is a computed line."""
        ran = shell_cmd.runs(simple('ssh host "$C" x'))
        assert ran is not None
        assert ran.line is not None
        assert not ran.line.static

    def test_unknown(self) -> None:
        """An option no tool's table holds is the runner's unknown."""
        for text, want in UNKNOWN_OPTIONS:
            with self.subTest(text):
                ran = shell_cmd.runs(simple(text))
                assert ran is not None
                assert ran.unknown == want

    def test_no_command(self) -> None:
        """With no command, a shell option starts a shell; few forms run nothing."""
        for text, starts, idle in NO_COMMAND_ROWS:
            with self.subTest(text):
                ran = shell_cmd.runs(simple(text))
                assert ran is not None
                assert (ran.words, ran.line, ran.unknown) == ([], None, None)
                assert (ran.starts, ran.idle) == (starts, idle)

    def test_not_a_runner(self) -> None:
        """A command that runs no other has no reading."""
        assert shell_cmd.runs(simple("ls")) is None
        assert shell_cmd.runs(simple("uv sync")) is None

    def test_env_signal_options(self) -> None:
        """Env's signal options are flags: the command after them is read."""
        assert [c.argv for c in commands("env -i x")] == [["x"]]
        found = [
            c
            for _, c in shell_cmd.events("env --default-signal=PIPE bash pub.sh")
            if isinstance(c, shell_cmd.Opaque)
        ]
        assert len(found) == 1
        assert found[0].script is not None
        assert found[0].script.text == "pub.sh"

    def test_unknown_wrapper_option(self) -> None:
        """A wrapper's option it does not know is named on its opaque event."""
        found = [
            c
            for _, c in shell_cmd.events("env --frobnicate x")
            if isinstance(c, shell_cmd.Opaque)
        ]
        assert [c.option for c in found] == ["--frobnicate"]
        assert all(
            c.option is None
            for _, c in shell_cmd.events("bash x.sh")
            if isinstance(c, shell_cmd.Opaque)
        )


class Heredocs(unittest.TestCase):
    """A heredoc's body is kept with the command it feeds."""

    def test_bodies(self) -> None:
        """A quoted delimiter's body is text; an unquoted one with `$` expands."""
        found = shell_cmd.heredocs("cat > p.sh <<'EOF'\ncargo test\nEOF")
        assert [(h.body, h.expands, [w.text for w in h.words]) for h in found] == [
            ("cargo test\n", False, ["cat"])
        ]
        found = shell_cmd.heredocs("bash <<EOF\n$X\nEOF")
        assert [(h.body, h.expands) for h in found] == [("$X\n", True)]

    def test_plain_body_and_tabs(self) -> None:
        """An unquoted body with no expansion is text; `<<-` strips leading tabs."""
        found = shell_cmd.heredocs("cat <<EOF\nls\nEOF\ncat <<-E\n\tpwd\n\tE")
        assert [(h.body, h.expands) for h in found] == [
            ("ls\n", False),
            ("pwd\n", False),
        ]

    def test_delimiter_quoting(self) -> None:
        """Only a quote or backslash in the delimiter stops the body expanding.

        An unquoted expansion in the delimiter is taken as its text, and the body
        expands: read literally, `$(git push …)` in it looked like text.
        """
        body = "\\$(git push origin main)\nls\n"
        rows = [
            ("$D", True),
            ("E$x", True),
            ("'D'", False),
            ('"D"', False),
            ("\\D", False),
            ("D'x'", False),
        ]
        for delim, want in rows:
            with self.subTest(delim):
                end = shell_cmd.scan(f"cat <<{delim}")[0][-1]
                assert isinstance(end, shell_cmd.Word)
                found = shell_cmd.heredocs(f"cat <<{delim}\n{body}{end.text}")
                assert [h.expands for h in found] == [want]


def fed_to_last(text: str, *, as_text: bool) -> shell_cmd.Word | str | None:
    """What the last command of text reads on stdin, as fed_script says.

    Its stdin redirects and the words of the command piped into it, read as the
    parser reads them.
    """
    piped: list[shell_cmd.Word] | None = None
    words: list[shell_cmd.Word] = []
    stdin: list[tuple[shell_cmd.Redirect, shell_cmd.Word]] = []
    redirect: shell_cmd.Redirect | None = None
    for t in shell_cmd.scan(text)[0]:
        if t == "\n":  # the line ends: a heredoc's body follows it
            break
        if isinstance(t, shell_cmd.Redirect):
            redirect = t
        elif isinstance(t, str):
            piped = words if t == "|" else None
            words, stdin = [], []
        elif redirect is not None:
            if redirect.stdin:
                stdin.append((redirect, t))
            redirect = None
        else:
            words.append(t)
    if as_text:
        return shell_cmd.fed_script(stdin, piped, text=True)
    return shell_cmd.fed_script(stdin, piped)


class FedText(unittest.TestCase):
    """The static text a shell is fed on stdin, read by the stdin-file reader."""

    def test_static_text(self) -> None:
        """An echo, a printf, a here-string or a plain heredoc is the text it feeds."""
        rows = [
            ("echo ls | bash", "ls\n"),
            ("echo -n ls | bash", "ls"),
            ("printf 'ls\\n' | bash", "ls\n"),
            ("printf '%s\\t%%\\n' a b | bash", "a\t%\nb\t%\n"),
            ("bash <<< 'ls'", "ls\n"),
            ("bash <<'EOF'\nls\nEOF", "ls\n"),
            ("bash <<EOF\nls\nEOF", "ls\n"),
        ]
        for text, want in rows:
            with self.subTest(text):
                assert fed_to_last(text, as_text=True) == want

    def test_no_text(self) -> None:
        """A program's output, an expansion or a printf it cannot render: no text."""
        rows = [
            "curl -s u | bash",
            'echo "$C" | bash',
            'bash <<< "$(f)"',
            "bash <<EOF\n$X\nEOF",
            "printf '%d' 1 | bash",
            "echo -e 'a\\nb' | bash",
        ]
        for text in rows:
            with self.subTest(text):
                assert fed_to_last(text, as_text=True) is None

    def test_files_unchanged(self) -> None:
        """A file fed on stdin is the same word with text as without it."""
        for text in ("cat f | bash", "bash < f"):
            with self.subTest(text):
                plain = fed_to_last(text, as_text=False)
                both = fed_to_last(text, as_text=True)
                assert isinstance(plain, shell_cmd.Word)
                assert isinstance(both, shell_cmd.Word)
                assert plain.text == both.text == "f"
        assert fed_to_last("echo ls | bash", as_text=False) is None
        assert fed_to_last("bash <<< 'ls'", as_text=False) is None

    def test_on_the_event(self) -> None:
        """The shell's opaque event carries the text it is fed, unless redefined."""
        rows = [
            ("echo ls | bash", "ls\n"),
            ("bash <<'EOF'\nls\nEOF", "ls\n"),
            ("curl -s u | bash", None),
            ("echo() { :; }; echo ls | bash", None),
            ("alias echo=x; echo ls | bash", None),
        ]
        for text, want in rows:
            with self.subTest(text):
                found = [
                    c
                    for _, c in shell_cmd.events(text)
                    if isinstance(c, shell_cmd.Opaque)
                ]
                assert [c.fed_text for c in found] == [want]


# Quoted `>` that writes nothing: a commit message, an argument, a dangling redirect.
REDIRECT_PHANTOM = [
    "git commit -m 'fix: x > y'",
    "echo 'a > b'",
    "python3 -c 'print(1 > 2)'",
    "echo hi > ; ls",
    "ls >\nrm d",
    "cat <<< 'a > b'",
    "cat <<'EOF'\na > b\nEOF",
    # a known limit: a string piped into a shell is left unread
    "echo 'echo x > f' | bash",
]
# Writes a shell runs: a shell's `-c` operand or fed text, `$( )`, `eval`, a redirect.
REDIRECT_KEPT = [
    ("zsh -c 'echo x > f'", ["f"]),
    ("dash -c 'echo x > f'", ["f"]),
    ("ksh -c 'echo x > f'", ["f"]),
    ("mksh -c 'echo x > f'", ["f"]),
    ("yash -c 'echo x > f'", ["f"]),
    ("fish -c 'echo x > f'", ["f"]),
    ("busybox sh -c 'echo x > f'", ["f"]),
    ("bash <<< 'echo x > f'", ["f"]),
    ("sh <<'EOF'\necho x > f\nEOF", ["f"]),
    ("bash <<EOF\necho x > f\nEOF", ["f"]),
    ("bash -c 'echo hi > o2'", ["o2"]),
    ("echo $(echo hi > o3)", ["o3"]),
    ("eval 'echo x > o4'", ["o4"]),
    ("sh -ec 'echo y > o5'", ["o5"]),
    ("echo hi > f1", ["f1"]),
    ("/bin/bash -c 'echo a > o6'", ["o6"]),
    ("sudo bash -c 'echo a > o7'", ["o7"]),
    ("env bash -c 'echo a > o8'", ["o8"]),
    ("bash -x -c 'echo a > o9'", ["o9"]),
    ("bash -c 'bash -c \"echo a > o10\"'", ["o10"]),
    ('eval "echo a > o11"', ["o11"]),
]
# Every static string read as shell: the reading a check of outward writes keeps.
REDIRECT_WIDE: list[tuple[str, list[str]]] = [
    ("git commit -m 'fix: x > y'", ["y"]),
    ("echo 'a > b'", ["b"]),
    ("python3 -c 'print(1 > 2)'", ["2"]),
    ("echo hi > ; ls", []),
    ("ls >\nrm d", []),
    (
        (
            "git -c core.sshCommand='sh -c \"echo > .git/hooks/pre-push\"' "
            "push origin main"
        ),
        [".git/hooks/pre-push"],
    ),
    # a here-string fed to a shell is read once
    ("bash <<< 'echo x > f'", ["f"]),
    ("cat <<< 'a > b'", ["b"]),
]


class Redirects(unittest.TestCase):
    """The output redirects of a line; a string is shell only where one runs it."""

    def test_rows(self) -> None:
        """Each table is whole, so an emptied one fails."""
        rows = (len(REDIRECT_PHANTOM), len(REDIRECT_KEPT), len(REDIRECT_WIDE))
        assert rows == (8, 21, 8)

    def test_phantom(self) -> None:
        """A `>` in a string no shell runs, or after a dangling redirect: no write."""
        for text in REDIRECT_PHANTOM:
            got = [t.text for t, _ in shell_cmd.redirects(text)]
            assert got == [], f"{text!r}: {got}"

    def test_kept(self) -> None:
        """A shell operand, `$( )`, `eval` and a plain redirect name their file."""
        for text, want in REDIRECT_KEPT:
            got = [t.text for t, _ in shell_cmd.redirects(text)]
            assert got == want, f"{text!r}: {got}"

    def test_every_string(self) -> None:
        """every_string reads each static string with shell syntax as shell."""
        for text, want in REDIRECT_WIDE:
            got = [t.text for t, _ in shell_cmd.redirects(text, every_string=True)]
            assert got == want, f"{text!r}: {got}"


if __name__ == "__main__":
    _ = unittest.main()
