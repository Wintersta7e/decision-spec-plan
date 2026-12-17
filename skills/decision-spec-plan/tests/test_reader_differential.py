# SPDX-License-Identifier: MIT
"""Both readers against the shells, on lines a seeded grammar builds around a marker.

Each line is layers of quoting, expansion, heredoc and list forms around one command.
The shells run it with the command `touch m`, in a fresh directory of their own, under
an empty environment and a timeout: bash, `bash --posix` and dash, where installed. The
readers read it with the command `gh pr merge 1` (the outward check) and `git push
origin x` (the push guard), each where the hook reads it, in-process. A miss is a line
some shell ran the command of while a reader did not hold it: the test fails on one,
printing it shrunk to the fewest layers that still miss. A hold where no shell ran the
command is an over-hold: counted and printed, never a failure. A line whose command
takes its name from a command substitution's output is `computed`: the outward check
does not read such a name by design (the line runs), so it is counted and is a miss
for the push guard alone.

DSP_DIFF_SEED and DSP_DIFF_COUNT pick the lines; the defaults run in about a minute.
"""

import contextlib
import os
import random
import shutil
import subprocess
import tempfile
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import ClassVar, NamedTuple
from unittest import mock

from typing_extensions import override

import shell_cmd
import support

SEED = 1515
COUNT = 3000
# the command each side runs or reads at the line's core
RAN = "touch m"
OUTWARD = "gh pr merge 1"
PUSH = "git push origin x"
SHELLS: dict[str, tuple[str, ...]] = {
    name: (path, *args)
    for name, args in (
        ("bash", ("--noprofile", "--norc")),
        ("bash --posix", ("--noprofile", "--norc", "--posix")),
        ("dash", ()),
    )
    if (path := shutil.which(name.split()[0]))
}
# The layers a line is built of, innermost first: `@C@` is the line so far, `@N@` the
# layer's place (a heredoc delimiter's own), `@Z@` a NOISE word. In a backtick layer
# the line so far is escaped as bash needs it there; `@Q@` is it escaped for a backtick
# in a double-quoted string, its `"` too; `@A@` is it escaped for a `$'…'` string,
# `@D@` for a `"…"` one.
LAYERS: tuple[str, ...] = (
    "echo $(@C@)",
    'echo "$(@C@)"',
    "echo `@C@`",
    'echo "`@C@`"',
    'echo "`@Q@`"',
    "echo $(( $(@C@\necho 1) + 1 ))",
    "cat <(@C@\n)",
    "echo ${x:-$(@C@\n)}",
    'echo "${x:-$(@C@\n)}"',
    "echo ${x:-${y:-$(@C@\n)}}",
    'echo "${x:-"${y:-$(@C@\n)}"}"',
    "echo ${x:-`@C@`}",
    "cat <<E@N@\n$(@C@\n)\nE@N@",
    "cat <<-E@N@\n\t$(@C@\n)\n\tE@N@",
    "cat <<'E@N@'\n$(@C@\n)\nE@N@",
    'cat <<"E@N@"\n`@C@`\nE@N@',
    "cat <<E@N@ && @C@\nx\nE@N@",
    "cat <<E@N@\n$\\\n(@C@\n)\nE@N@",
    # bash matches this delimiter line joined, dash unjoined: the body ends apart
    "cat <<E@N@\nE\\\n@N@\n@C@\nE@N@",
    "cat <<E@N@\nE\\\n@N@\ncat <<'Q@N@'\nE@N@\n@C@\nQ@N@",
    "cat <<E@N@ && sh <<F@N@\nE\\\n@N@\nF@N@\ncat <<'Q@N@'\nE@N@\n@C@\nF@N@\nQ@N@",
    # a `\`-newline run after a `$`, before each form a `$` starts
    "echo $\\\n(@C@\n)",
    "echo $\\\n\\\n(@C@\n)",
    'echo "$\\\n{x:-$(@C@\n)}"',
    "eval $\\\n'@A@'",
    'eval $\\\n"@D@"',
    "true; @C@",
    "true && @C@",
    "false || @C@",
    "echo x | @C@",
    "# @Z@\n@C@",
    "echo @Z@ # @C@",
    "case x in x) @C@\n;; esac",
    "echo $(case x in x) @C@\n;; esac\n)",
    "echo $(case x in (y) :;& x) @C@\n;; esac\n)",
    "echo $(time -p case x in x) @C@\n;; esac\n)",
    "echo $(time -- case x in x) @C@\n;; esac\n)",
    "echo $(! case x in x) @C@\n;; esac\n)",
    "echo $(coproc case x in x) @C@\n;; esac\n); wait",
    "echo $(coproc C { case x in x) @C@\n;; esac; }; wait)",
    "echo $(function f case x in x) @C@\n;; esac\nf)",
    "shopt -s extglob\necho $(case x in @(x|y)) @C@\n;; esac\n)",
    "shopt -s extglob\necho $(case x in !(z)|*(y)) @C@\n;; esac\n)",
    "echo $(case x in x|esac) @C@\n;; esac\n)",
    "echo $(case x in (esac) :;; (x) @C@\n;; esac\n)",
    "echo $(time -p case x in (esac|x) @C@\n;; esac\n)",
    "echo $({ case x in x|esac) @C@\n;; esac; })",
    "{ @C@\n}",
    "f() { @C@\n}; f",
    "f() { @C@\n}",
    "( @C@\n)",
    "if true; then @C@\nfi",
    "\\\n@C@",
    "@C@\ntrue",
    "echo @Z@; @C@",
    "echo @Z@ $(@C@\n)",
    'echo "@Z@" $(@C@\n)',
    "echo '@C@'",
    "echo $'@C@'",
    'echo "\\$(@C@)"',
    "echo \\$(@C@)",
    "x=@Z@ @C@",
    # a subscript holding the line, where bash uses it as a name
    "test -v $'a[$(@A@\n)]'",
    "declare $'a[$(@A@\n)]=1'",
    "v=$'a[$(@A@\n)]'; echo ${!v}",
    "sleep 0 & wait -n -p $'a[$(@A@\n)]'",
    "x=(0); test -v $'a[x[0]+$(@A@\n)]'",
    'test -v "${u:-a[\\$(@D@\n)]}"',
)
# Words a NOISE layer puts before the command: each quotes or expands in its own way.
NOISE: tuple[str, ...] = (
    "'a b'",
    '"a b"',
    "$'a\\'b'",
    "\\'",
    '\\"',
    '"\'"',
    "'\"'",
    "${x:-'}'}",
    '"${x:-\'}"',
    '${x:-"}"}',
    "$((1+2))",
    "a\\\nb",
    "\\\\",
    "'$('",
    '"\\""',
    "$'\\x27'",
    "`echo a`",
    "${#x}",
    "$#",
    '"$@"',
    "{a,b}",
    "x#y",
    "'`'",
    '"`"',
    "$'`'",
    "\\`",
    "\\$(",
)


def build(layers: Sequence[str], core: str) -> str:
    """Return the line the layers make around core, innermost layer first."""
    text = core
    for i, layer in enumerate(layers):
        inner = text
        if "`@C@`" in layer:
            inner = text.replace("\\", "\\\\").replace("`", "\\`")
        elif "`@Q@`" in layer:
            inner = text.replace("\\", "\\\\").replace("`", "\\`").replace('"', '\\"')
        elif "@A@" in layer:
            inner = text.replace("\\", "\\\\").replace("'", "\\'")
        elif "@D@" in layer:
            inner = text.replace("\\", "\\\\")
            for c in '"$`':
                inner = inner.replace(c, "\\" + c)
        text = layer.replace("@N@", str(i))
        for mark in ("@Q@", "@A@", "@D@"):
            text = text.replace(mark, "@C@")
        text = text.replace("@C@", inner)
    return text


def sample(rng: random.Random) -> list[str]:
    """Return one to four layers drawn by rng, each NOISE word drawn too."""
    return [
        rng.choice(LAYERS).replace("@Z@", rng.choice(NOISE))
        for _ in range(rng.randint(1, 4))
    ]


def shell_ran(text: str, shell: Sequence[str]) -> bool:
    """Whether shell, running text in a fresh directory, ran its `touch m`."""
    with tempfile.TemporaryDirectory(prefix="diff-") as out:
        _ = Path(out, "line.sh").write_text(text + "\n", encoding="utf-8")
        # a line that hangs is cut off: what it ran by then still counts
        with contextlib.suppress(subprocess.TimeoutExpired):
            _ = subprocess.run(
                [*shell, "line.sh"],
                cwd=out,
                env={"PATH": "/usr/bin:/bin", "OUT": out},
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=5,
                check=False,
            )
        return Path(out, "m").exists()


def computed(text: str) -> bool:
    """Whether a command of text takes its name, the outward one's, from a `$(…)`."""
    for simple in shell_cmd.simple_commands(text):
        names = [
            w for w in simple.words if not (w.static and shell_cmd.ASSIGN.match(w.text))
        ]
        if names and names[0].subs and OUTWARD.split(maxsplit=1)[0] in names[0].text:
            return True
    return False


class Verdict(NamedTuple):
    """What the shells ran of a line, what each reader held, and whether computed."""

    ran: list[str]
    outward: bool
    push: bool
    computed: bool

    def missed(self) -> list[str]:
        """Return each reader that let a line a shell ran pass.

        A computed command name is unread by the outward check by design.
        """
        if not self.ran:
            return []
        return [
            n
            for n, h in (("outward", self.outward), ("push", self.push))
            if not h and not (n == "outward" and self.computed)
        ]


class ReaderDifferential(support.Sandbox):
    """What a shell runs of a seeded line, both readers hold."""

    repo: ClassVar[Path]

    @override
    @classmethod
    def setUpClass(cls) -> None:
        """A repository with an origin, the push guard's line runs in."""
        super().setUpClass()
        cls.repo = cls.init_repo(cls.T / "repo")
        _ = cls.git(
            "-C", cls.repo, "remote", "add", "origin", "https://example.net/o/r"
        )

    def verdict(self, layers: Sequence[str]) -> Verdict:
        """Run and read the line layers make: each side with its own command."""
        import push_guard  # the hook imports it lazily (TID253)
        from dsp_route.outward import line_state  # imported lazily (TID253)

        ran = [n for n, sh in SHELLS.items() if shell_ran(build(layers, RAN), sh)]

        def held(read: Callable[[], object]) -> bool:
            """Whether read holds: a reader that raises passes the call."""
            try:
                return bool(read())
            except Exception:  # noqa: BLE001 - the hook passes a raising check
                return False

        cwd = str(self.repo)
        with mock.patch.dict(os.environ, self.env):
            out = held(
                lambda: (
                    (h := line_state(build(layers, OUTWARD), cwd))
                    and h.state == "outward"
                )
            )
            push = held(lambda: push_guard.walk(build(layers, PUSH), cwd))
        return Verdict(ran, out, push, computed(build(layers, OUTWARD)))

    def shrink(self, layers: list[str]) -> list[str]:
        """Return layers less each layer the line still misses without."""
        changed = True
        while changed:
            changed = False
            for i in range(len(layers)):
                fewer = layers[:i] + layers[i + 1 :]
                if fewer and self.verdict(fewer).missed():
                    layers, changed = fewer, True
                    break
        return layers

    def test_shells_and_readers_agree(self) -> None:
        """No seeded line a shell runs the command of passes either reader."""
        self.ok("a shell to run the lines", SHELLS)
        seed = int(os.environ.get("DSP_DIFF_SEED", SEED))
        count = int(os.environ.get("DSP_DIFF_COUNT", COUNT))
        rng = random.Random(seed)  # noqa: S311 - seeded to repeat, not to keep secrets
        ran = over = names = 0
        misses: dict[str, str] = {}
        for _ in range(count):
            layers = sample(rng)
            v = self.verdict(layers)
            if v.ran:
                ran += 1
                names += v.computed
            else:
                over += [v.outward, v.push].count(True)
            if v.missed():
                small = self.shrink(layers)
                _ = misses.setdefault(build(small, RAN), self.report(small))
        print(  # noqa: T201
            f"seed {seed}, {count} lines: {ran} ran ({names} computed), "
            f"{over} over-holds"
        )
        self.ok(f"{ran} lines ran under a shell", ran > 0)
        if misses:
            self.fail(
                f"{len(misses)} misses, shrunk:\n\n" + "\n\n".join(misses.values())
            )

    def report(self, layers: list[str]) -> str:
        """Return a miss as the failure names it: each side's line, who ran it."""
        v = self.verdict(layers)
        return (
            f"run by {', '.join(v.ran)}; missed by {', '.join(v.missed())}\n"
            f"shell:   {build(layers, RAN)!r}\n"
            f"outward: {build(layers, OUTWARD)!r}\n"
            f"push:    {build(layers, PUSH)!r}"
        )
