# SPDX-License-Identifier: MIT
"""`dsp_route/spawns.py`: what an interpreter body starts, read once per body.

A body that starts no process is data; a literal spawn call is read as the command it
runs; a Python command built in a variable is K7 alone; anything else keeps the word
reading. The commit and config checks read the spawn calls of a body too.
"""

import ast
import re
import shlex
from typing import cast

import shell_cmd
import support
from dsp_route import commands, spawns
from dsp_route.spawns import Spawned

GH = "gh release create v1"
GH_LIST = "['gh','release','create','v1']"
DATA = Spawned("data")
UNREADABLE = Spawned("unreadable")
ASYNC_EXEC = (
    "import asyncio\n"
    "asyncio.run(asyncio.create_subprocess_exec('gh', 'release', 'create', 'v1'))"
)

MERGE = "gh pr merge 3"
# Python bodies naming no spawn call that still start a process, or open a file
INERT_LEAKS = [
    f"import pydoc; pydoc.pipepager('', '{MERGE}')",
    f"import imaplib; imaplib.IMAP4_stream('{MERGE}')",
    "import trace; trace.Trace().run('import os; os.sys' + 'tem(\"gh pr merge 3\")')",
    "import sh; sh.gh('pr', 'merge', '3')",
    "from plumbum.cmd import gh; gh('pr', 'merge', '3')",
    f"import webbrowser, os; os.environ['BROWSER'] = '{MERGE}'; webbrowser.open('x')",
    f"open('x.sh', 'w').write('{MERGE}')",
]
# a string annotation built in pieces, none naming a spawn call, that runs MERGE
ANNOTATION = "'__imp' + 'ort__(\\'o' + 's\\').sy' + 'stem(\\'gh pr merge 3\\')'"
# Python bodies whose module evaluates an annotation (typing, functools, dataclasses)
EVALUATED = [
    f"import typing\ndef f(x: {ANNOTATION}): pass\ntyping.get_type_hints(f)",
    (
        "import functools\n@functools.singledispatch\ndef g(a): pass\n"
        f"@g.register\ndef _(a: {ANNOTATION}): pass"
    ),
    "import dataclasses\ndataclasses.make_dataclass('C', [('x', 'int')])",
]
# Python bodies binding a builtin off the inert list in any scope: its name, read
# elsewhere, may be that builtin
REBOUND = [
    f"def f(open): pass\nopen('x.sh', 'w').write('{MERGE}')",
    "def f(help): pass\nhelp('modules')",
    "input = 1\nprint(input)",
    "for id in []: pass",
    "print([0 for open in ()])",
    "try:\n    pass\nexcept Exception as exit:\n    pass",
    "def compile(): pass",
    "class vars: pass",
    "import json as open",
    "from json import loads as input",
]
# (lang, body, what classify makes of it): the spawn test's table, per language
CLASSIFIED: list[tuple[str, str, Spawned]] = [
    # data: no identifier matches, no string holds a spawn name in call shape
    ("python", "print('curl -X POST http://x')", DATA),
    ("python", f"print('{GH}')", DATA),
    (
        "python",
        (
            "from pathlib import Path\n"
            "Path('n.txt').write_text('npm publish; docker build . && docker push x')"
        ),
        DATA,
    ),
    ("python", "print('`gh pr merge 1` via subprocess, exec or systemd')", DATA),
    (
        "python",
        "notes = ['semantic-release', 'gh auth status']\nprint(len(notes))",
        DATA,
    ),
    # read: each literal spawn call is the command it runs
    ("python", f"import subprocess; subprocess.run({GH_LIST})", Spawned("read", (GH,))),
    ("python", f"import os; os.system('{GH}')", Spawned("read", (GH,))),
    (
        "python",
        f"from subprocess import run as r; r({GH_LIST}, check=True)",
        Spawned("read", (GH,)),
    ),
    (
        "python",
        f"import subprocess as sp; sp.check_output({GH_LIST}, text=True)",
        Spawned("read", (GH,)),
    ),
    (
        "python",
        f"import subprocess; subprocess.run('{GH}', shell=True)",
        Spawned("read", (GH,)),
    ),
    # a shell runs a list as `sh -c <first> <rest>`: one element is the line itself
    (
        "python",
        f"import subprocess; subprocess.run(['{GH}'], shell=True)",
        Spawned("read", (GH,)),
    ),
    (
        "python",
        f"import subprocess; subprocess.run(('{GH}',), shell=1)",
        Spawned("read", (GH,)),
    ),
    (
        "python",
        f"import subprocess; subprocess.getoutput(['{GH}'])",
        Spawned("read", (GH,)),
    ),
    (
        "python",
        f"import subprocess; subprocess.run({GH_LIST}, shell=True)",
        Spawned("read", (f"sh -c {GH}",)),
    ),
    (
        "python",
        "import subprocess; subprocess.run(['$0 release create v1', 'gh'], shell=True)",
        Spawned("read", ("sh -c '$0 release create v1' gh",)),
    ),
    (
        "python",
        f"import subprocess; subprocess.run({GH_LIST}, shell=False)",
        Spawned("read", (GH,)),
    ),
    (
        "python",
        f"import subprocess; subprocess.run({GH_LIST}, cwd='/srv/a b')",
        Spawned("read", (f"cd '/srv/a b' && {GH}",)),
    ),
    (
        "python",
        "import os; os.execl('/usr/bin/gh', 'x', 'release', 'create', 'v1')",
        Spawned("read", ("/usr/bin/gh release create v1",)),
    ),
    (
        "python",
        f"import os; os.execvp('/usr/bin/gh', {GH_LIST})",
        Spawned("read", ("/usr/bin/gh release create v1",)),
    ),
    (
        "python",
        "import os; os.spawnlp(os.P_WAIT, 'gh', 'gh', 'release', 'create', 'v1')",
        Spawned("read", (GH,)),
    ),
    ("python", ASYNC_EXEC, Spawned("read", (GH,))),
    ("python", f"import pty; pty.spawn({GH_LIST})", Spawned("read", (GH,))),
    # read, k7: a command built in a variable is unread, the literal ones read
    (
        "python",
        "import subprocess; c=['gh','release','create','v2']; subprocess.run(c)",
        Spawned("read", (), k7=True),
    ),
    (
        "python",
        f"import os, subprocess\nc = ['x']\nsubprocess.run(c)\nos.system('{GH}')",
        Spawned("read", (GH,), k7=True),
    ),
    (
        "python",
        "import subprocess\nv = 2\nsubprocess.run(f'gh release create {v}', shell=1)",
        Spawned("read", (), k7=True),
    ),
    # unreadable: a spawn name used as a value, dynamic dispatch, an evaluator
    ("python", f"import os; f = os.system; f('{GH}')", UNREADABLE),
    ("python", f"import os; list(map(os.system, ['{GH}']))", UNREADABLE),
    ("python", f"import os; getattr(os, 'system')('{GH}')", UNREADABLE),
    ("python", f"__import__('os').system('{GH}')", UNREADABLE),
    ("python", f"exec(\"print('{GH}')\")", UNREADABLE),
    ("python", f"eval(\"print('{GH}')\")", UNREADABLE),
    ("python", f"import sys; sys.modules['subprocess'].run({GH_LIST})", UNREADABLE),
    ("python", f"import timeit; timeit.timeit(\"print('{GH}')\")", UNREADABLE),
    ("python", f"from os import *; system('{GH}')", UNREADABLE),
    ("python", f"x = \"os.system('{GH}')\"", UNREADABLE),
    ("python", f"fns = [print]; fns[0]('{GH}')", UNREADABLE),
    (
        "python",
        f"import importlib; importlib.import_module('os').system('{GH}')",
        UNREADABLE,
    ),
    # unreadable: a keyword off the list, *args, **kw, an env by position
    (
        "python",
        f"import subprocess; subprocess.run({GH_LIST}, executable='/bin/sh')",
        UNREADABLE,
    ),
    ("python", f"import subprocess; subprocess.run({GH_LIST}, env={{}})", UNREADABLE),
    ("python", f"import subprocess; subprocess.run({GH_LIST}, input='y')", UNREADABLE),
    ("python", f"import subprocess; subprocess.run({GH_LIST}, stdin=None)", UNREADABLE),
    (
        "python",
        f"import subprocess; kw = {{}}; subprocess.run({GH_LIST}, **kw)",
        UNREADABLE,
    ),
    ("python", f"import subprocess; a = [{GH_LIST}]; subprocess.run(*a)", UNREADABLE),
    (
        "python",
        f"import subprocess; s = True; subprocess.run('{GH}', shell=s)",
        UNREADABLE,
    ),
    ("python", f"import os; os.execve('/usr/bin/gh', {GH_LIST}, {{}})", UNREADABLE),
    (
        "python",
        "import subprocess; c = ['x']\nsubprocess.run(c, env={})",
        UNREADABLE,
    ),
    ("python", "import subprocess; c = ['x']\nsubprocess.run(c, **{})", UNREADABLE),
    # unreadable: no parse (Python 2, a NUL byte), and a multi-line list beside exec
    ("python", f"print '{GH}'", UNREADABLE),
    ("python", f"print('{GH}')\0", UNREADABLE),
    (
        "python",
        "exec('x')\nimport subprocess\nsubprocess.run([\n 'gh',\n 'release'])",
        UNREADABLE,
    ),
    # unreadable: a module, builtin or private attribute off the inert lists
    *(("python", body, UNREADABLE) for body in INERT_LEAKS),
    *(("python", body, UNREADABLE) for body in EVALUATED),
    *(("python", body, UNREADABLE) for body in REBOUND),
    ("python", "import collections; print(collections.namedtuple('T', 'a b'))", DATA),
    ("python", "def f(list): return list\nprint(f(1))", DATA),
    ("python", "import os.path; print(os.path.join('a', 'b'))", UNREADABLE),
    ("python", "print(__name__)", UNREADABLE),
    ("python", "print(().__class__)", UNREADABLE),
    ("python", "import os.path as p; print(p.join('a', 'b'))", DATA),
    ("python", "from collections import Counter\nprint(Counter('ab'))", DATA),
    # every other language: always unreadable, with no parser to prove a body inert
    ("node", "console.log('gh pr merge 1')", UNREADABLE),
    ("ruby", f'puts "{GH}"', UNREADABLE),
    ("awk", '{print "npm publish"}', UNREADABLE),
    ("bun", "'npm publish'", UNREADABLE),
    ("node", f"require('child_process').execSync('{GH}')", UNREADABLE),
    ("node", "const c='npm publish'; require('child_process').execSync(c)", UNREADABLE),
    (
        "node",
        f"const {{ spawn }} = require('child_process'); spawn('{GH}')",
        UNREADABLE,
    ),
    ("node", f"import(m).then(x => x.run('{GH}'))", UNREADABLE),
    ("perl", f'system("{GH}")', UNREADABLE),
    ("perl", f"`{GH}`", UNREADABLE),
    ("perl", f"qx({GH})", UNREADABLE),
    ("perl", f'open(my $f, "| {GH}")', UNREADABLE),
    ("ruby", f'system("{GH}")', UNREADABLE),
    ("ruby", f"%x({GH})", UNREADABLE),
    ("ruby", f"IO.popen('{GH}')", UNREADABLE),
    ("ruby", f'Kernel.open("|{GH}")', UNREADABLE),
    ("ruby", f"require 'open3'; Open3.capture2('{GH}')", UNREADABLE),
    ("php", f"shell_exec('{GH}');", UNREADABLE),
    ("php", f"passthru('{GH}');", UNREADABLE),
    ("php", f"proc_open('{GH}', [], $p);", UNREADABLE),
    ("php", f"popen('{GH}', 'r');", UNREADABLE),
    ("lua", f"os.execute('{GH}')", UNREADABLE),
    ("lua", f"io.popen('{GH}')", UNREADABLE),
    ("awk", f'BEGIN {{ system("{GH}") }}', UNREADABLE),
    ("awk", f'{{ print "x" | "{GH}" }}', UNREADABLE),
    ("deno", "Deno.run({ cmd: ['gh'] })", UNREADABLE),
    ("deno", "new Deno.Command('gh').outputSync()", UNREADABLE),
    ("bun", f"Bun.spawn(['{GH}'])", UNREADABLE),
]

# the command line each language's body runs in: its program and body option
PREFIX = {
    "python": "python3 -c",
    "node": "node -e",
    "perl": "perl -e",
    "ruby": "ruby -e",
    "php": "php -r",
    "lua": "lua -e",
    "deno": "deno eval",
    "bun": "bun -e",
    "awk": "awk",
}


def _line(lang: str, body: str) -> str:
    """The Bash line that runs body as lang's program, single-quoted."""
    return f"{PREFIX[lang]} {shlex.quote(body)}" + (" f" if lang == "awk" else "")


SP = f"import subprocess; subprocess.{{}}({GH_LIST})"
OS_L = "import os; os.{}('/usr/bin/gh', 'gh', 'release', 'create', 'v1'{})"
OS_V = f"import os; os.{{}}('/usr/bin/gh', {GH_LIST}{{}})"
SPAWN_L = (
    "import os; os.{}(os.P_WAIT, '/usr/bin/gh', 'gh', 'release', 'create', 'v1'{})"
)
SPAWN_V = f"import os; os.{{}}(os.P_WAIT, '/usr/bin/gh', {GH_LIST}{{}})"
# (lang, body): every name of spawns' tables has one, each body naming GH so that a word
# read of it, or its read line, holds
HOLD_BODIES: list[tuple[str, str]] = [
    *(("python", SP.format(n)) for n in ("run", "call", "check_call", "check_output")),
    ("python", SP.format("Popen")),
    ("python", f"import subprocess; subprocess.getoutput('{GH}')"),
    ("python", f"import subprocess; subprocess.getstatusoutput('{GH}')"),
    ("python", f"import os; os.system('{GH}')"),
    ("python", f"import os; os.popen('{GH}')"),
    *(("python", OS_L.format(n, "")) for n in ("execl", "execlp")),
    *(("python", OS_L.format(n, ", {}")) for n in ("execle", "execlpe")),
    *(("python", OS_V.format(n, "")) for n in ("execv", "execvp")),
    *(("python", OS_V.format(n, ", {}")) for n in ("execve", "execvpe")),
    *(("python", SPAWN_L.format(n, "")) for n in ("spawnl", "spawnlp")),
    *(("python", SPAWN_L.format(n, ", {}")) for n in ("spawnle", "spawnlpe")),
    *(("python", SPAWN_V.format(n, "")) for n in ("spawnv", "spawnvp")),
    *(("python", SPAWN_V.format(n, ", {}")) for n in ("spawnve", "spawnvpe")),
    *(("python", OS_V.format(n, ", {}")) for n in ("posix_spawn", "posix_spawnp")),
    ("python", f"import pty; pty.spawn({GH_LIST})"),
    ("python", ASYNC_EXEC),
    ("python", f"import asyncio; asyncio.run(asyncio.create_subprocess_shell('{GH}'))"),
    # the evaluators: each may run code it is given as text
    ("python", f"import sys; sys.modules['subprocess'].run({GH_LIST})"),
    ("python", f"import timeit; timeit.timeit(\"print('{GH}')\")"),
    ("python", f"import runpy; runpy.run_path('p.py'); print('{GH}')"),
    ("python", f"from runpy import run_module; run_module('m'); print('{GH}')"),
    ("python", f"import pdb; pdb.run(\"print('{GH}')\")"),
    ("python", f"import cProfile; cProfile.run(\"print('{GH}')\")"),
    ("python", f"import profile; profile.run(\"print('{GH}')\")"),
    (
        "python",
        f"import code; code.InteractiveInterpreter().runsource(\"print('{GH}')\")",
    ),
    ("python", f"import pickle; pickle.loads(b'x'); print('{GH}')"),
    ("python", f"import marshal; marshal.loads(b'x'); print('{GH}')"),
    ("python", f"import shelve; shelve.open('s'); print('{GH}')"),
    ("python", f"import ctypes; ctypes.CDLL(None).system(b'{GH}')"),
    ("python", f"import cffi; cffi.FFI().dlopen(None).system(b'{GH}')"),
    (
        "python",
        f"import types; types.FunctionType(types.CodeType(), {{}}); print('{GH}')",
    ),
    # the dynamic dispatch SPAWNS names, per language
    ("python", f"__import__('os').system('{GH}')"),
    ("python", f"import importlib; importlib.import_module('os').system('{GH}')"),
    ("python", f"import os; getattr(os, 'system')('{GH}')"),
    ("python", f"eval(\"print('{GH}')\")"),
    ("python", f"import os; os.__dict__['system']('{GH}')"),
    ("python", f"import builtins; builtins.print('{GH}')"),
    ("python", f"exec(compile(\"print('{GH}')\", 'x', 'exec'))"),
    ("python", f"import os; globals()['os'].system('{GH}')"),
    ("python", f"import operator, os; operator.methodcaller('system', '{GH}')(os)"),
    ("python", f"import operator, os; operator.attrgetter('system')(os)('{GH}')"),
    ("python", f"fns = [print]; fns[0]('{GH}')"),
    ("perl", f"if (fork() == 0) {{ exec('{GH}') }}"),
    ("perl", f"qx({GH})"),
    ("perl", f"`{GH}`"),
    ("perl", f"my $f = \\&CORE::system; &$f('{GH}')"),
    ("perl", f"open(my $f, '|-', '{GH}')"),
    ("node", f"require('child_process').execSync('{GH}')"),
    ("node", f"new Function(\"return require('child_process')\")().execSync('{GH}')"),
    ("node", f"const n = 'child' + '_process'; require(n).execSync('{GH}')"),
    ("ruby", f"%x({GH})"),
    ("ruby", f"require 'open3'; Open3.capture2('{GH}')"),
    ("ruby", f"Kernel.send(:system, '{GH}')"),
    ("ruby", f"Kernel.__send__(:system, '{GH}')"),
    ("ruby", f"Kernel.public_send(:system, '{GH}')"),
    ("ruby", f"Object.const_get(:Kernel).system('{GH}')"),
    ("ruby", f"Kernel.method(:system).call('{GH}')"),
    ("ruby", f"open('|{GH}')"),
    ("php", f"call_user_func('system', '{GH}');"),
    ("php", f"$f = create_function('', 'system(\"{GH}\");'); $f();"),
    ("php", f"$f = 'shell_exec'; $f('{GH}');"),
    ("php", f"$o->$m('{GH}');"),
    ("php", f"passthru('{GH}');"),
    ("php", f"proc_open('{GH}', [], $p);"),
    ("lua", f"load(\"os.execute('{GH}')\")()"),
    ("lua", f"dofile('p.lua'); print('{GH}')"),
    ("deno", f"Deno.run({{ cmd: ['sh', '-c', '{GH}'] }})"),
    ("deno", f"new Deno.Command('sh', {{ args: ['-c', '{GH}'] }}).outputSync()"),
    ("bun", f"Bun.spawn(['sh', '-c', '{GH}'])"),
    ("awk", f'{{ print "x" | "{GH}" }}'),
]
MUST_HOLD_BODIES: list[tuple[str, str, str]] = [
    (_line(lang, body), lang, body) for lang, body in HOLD_BODIES
]


def _cmd(command: str, name: str) -> shell_cmd.Cmd:
    """The first simple command of command whose program is name."""
    return next(
        e
        for kind, e in shell_cmd.events(command)
        if kind == "cmd" and isinstance(e, shell_cmd.Cmd) and e.name == name
    )


def _alternatives(pattern: str) -> list[str]:
    r"""The top-level `|` alternatives of a regex: outside `()` and `[]`, `\` kept."""
    out: list[str] = []
    depth, start, i, klass = 0, 0, 0, False
    while i < len(pattern):
        ch = pattern[i]
        if ch == "\\":
            i += 2
            continue
        if klass:
            klass = ch != "]"
        elif ch == "[":
            klass = True
        elif ch in "()":
            depth += 1 if ch == "(" else -1
        elif ch == "|" and depth == 0:
            out.append(pattern[start:i])
            start = i + 1
        i += 1
    return [*out, pattern[start:]]


class Classify(support.Sandbox):
    """AC-P14-3-18: each body gets one state, the table's (classifier level)."""

    def test_classify(self) -> None:
        """Every row of the spawn test's table classifies as written."""
        self.ok("rows", len(CLASSIFIED) > 0)
        for lang, body, want in CLASSIFIED:
            got = spawns.classify(lang, body)
            self.ok(f"{lang}  {body!r}", got == want, got)

    def test_audit(self) -> None:
        """Every name of spawns' tables has a must-hold fixture that is not data."""
        names = [
            re.compile(alt, spawns.SPAWNS.flags)
            for alt in _alternatives(spawns.SPAWNS.pattern)
        ]
        names += [
            re.compile(rf"(?<!\w){re.escape(n)}(?!\w)")
            for n in sorted(spawns.PY_SPAWNS | spawns.PY_EVAL)
        ]
        held = [
            body
            for _, lang, body in MUST_HOLD_BODIES
            if spawns.classify(lang, body).state != "data"
        ]
        print(f"audited names: {len(names)}, fixtures: {len(held)}")  # noqa: T201
        self.ok("names and fixtures", names and held, (len(names), len(held)))
        self.ok(
            "every fixture is no data",
            len(held) == len(MUST_HOLD_BODIES),
            [b for _, lang, b in MUST_HOLD_BODIES if spawns.classify(lang, b) == DATA],
        )
        for rx in names:
            self.ok(f"a fixture for {rx.pattern}", any(map(rx.search, held)))
        from dsp_route.outward import line_state  # the hook imports it lazily (TID253)

        for line, _, _ in MUST_HOLD_BODIES:
            got = line_state(line)
            self.ok(f"held {line!r}", got is not None and got.state == "outward", got)


class Shape(support.Sandbox):
    """AC-P14-3-20: the spawn test's layer, its one locator and the names it reads."""

    def test_layer(self) -> None:
        """Spawns sits below commands and above common, beside argflow; imports none."""
        tool = support.pyproject_tool(self)
        contracts = cast("list[dict[str, object]]", tool["importlinter"]["contracts"])
        layers = next(
            cast("list[str]", c["layers"])
            for c in contracts
            if c.get("type") == "layers"
        )
        names = [[n.strip() for n in layer.split("|")] for layer in layers]
        at = next(i for i, n in enumerate(names) if "commands" in n)
        own = next((i for i, n in enumerate(names) if "spawns" in n), -1)
        self.ok(
            "spawns below commands, above common",
            at < own < layers.index("common") and names[own] == ["spawns", "argflow"],
            layers,
        )
        tree = ast.parse((support.SCRIPTS / "dsp_route/spawns.py").read_text("utf-8"))
        imports = [
            "." if n.level else n.module or "."
            for n in ast.walk(tree)
            if isinstance(n, ast.ImportFrom)
        ] + [
            a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names
        ]
        print(f"imports scanned: {len(imports)}")  # noqa: T201
        self.ok("imports scanned", imports)
        self.ok(
            "no route or reader import",
            not [
                m
                for m in imports
                if m == "." or m.startswith(("dsp_route", "shell_cmd"))
            ],
            imports,
        )

    def test_one_locator(self) -> None:
        """Commands calls classify once, inside what spawn_readings composes."""
        tree = ast.parse((support.SCRIPTS / "dsp_route/commands.py").read_text("utf-8"))
        defs = {n.name: n for n in tree.body if isinstance(n, ast.FunctionDef)}

        def called(f: ast.FunctionDef) -> set[str]:
            return {
                n.func.id
                for n in ast.walk(f)
                if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
            }

        def classifies(n: ast.AST) -> bool:
            if not isinstance(n, ast.Call):
                return False
            f = n.func
            return (isinstance(f, ast.Name) and f.id == "classify") or (
                isinstance(f, ast.Attribute) and f.attr == "classify"
            )

        sites = [f.name for f in defs.values() for n in ast.walk(f) if classifies(n)]
        total = sum(map(classifies, ast.walk(tree)))
        print(f"classify calls: {total}")  # noqa: T201
        reach, todo = {"spawn_readings"}, ["spawn_readings"]
        while todo:
            more = called(defs[todo.pop()]) & defs.keys()
            todo += more - reach
            reach |= more
        self.ok("one call of classify", total == 1 and len(sites) == 1, sites)
        self.ok("inside spawn_readings", set(sites) <= reach, (sites, sorted(reach)))

    def test_langs(self) -> None:
        """LANGS names every program spawn_readings reads, and no shell or git."""
        names = [
            *commands.AWKS,
            *(
                k
                for k in commands.INLINE_OPTIONS
                if " " not in k and k not in ("pwsh", "powershell")
            ),
        ]
        interpreters = "python python3 python3.12 pypy pypy3 node nodejs perl ruby"
        for name in interpreters.split():
            self.ok(f"{name} is an interpreter", commands.INTERPRETERS.fullmatch(name))
            names.append(name)
        print(f"names: {len(names)}")  # noqa: T201
        self.ok("names", names)
        for name in names:
            self.ok(f"LANGS {name}", spawns.LANGS.fullmatch(name))
        for name in ("pwsh", "powershell", "bash", "git"):
            self.ok(f"not LANGS {name}", not spawns.LANGS.fullmatch(name))


class Readings(support.Sandbox):
    """spawn_readings finds every program text an interpreter command runs."""

    def test_spawn_readings(self) -> None:
        """Each body, stdin text and computed body, with its language and part."""
        doc = f"import os\nos.system('{GH}')\n"
        sp = f"import subprocess; subprocess.run({GH_LIST})"
        rows: list[tuple[str, str, list[tuple[str, str, str | None, str]]]] = [
            (
                "python3 -c 'print(1)'",
                "python3",
                [("python", "python3 -c print(1)", "print(1)", "data")],
            ),
            (
                f"python3 - <<'E'\n{doc}E",
                "python3",
                [("python", "python3 -", doc, "read")],
            ),
            (f"python3 <<'E'\n{doc}E", "python3", [("python", "python3", doc, "read")]),
            (
                "python3 - <<< 'print(1)'",
                "python3",
                [("python", "python3 -", "print(1)\n", "data")],
            ),
            (
                f"printf '%s' \"{sp}\" | python3 -",
                "python3",
                [("python", "python3 -", sp, "read")],
            ),
            (
                "python3 - <<E\n$X\nE",
                "python3",
                [("python", "python3 -", None, "unreadable")],
            ),
            (
                "node -e 'console.log(1)'",
                "node",
                [("node", "node -e console.log(1)", "console.log(1)", "unreadable")],
            ),
            (
                "awk '{print $1}' f",
                "awk",
                [("awk", "awk {print $1} f", "{print $1}", "unreadable")],
            ),
            (
                "php -r 'system(1);'",
                "php",
                [("php", "php -r system(1);", "system(1);", "unreadable")],
            ),
            (
                "deno eval 'Deno.run({})'",
                "deno",
                [("deno", "deno eval Deno.run({})", "Deno.run({})", "unreadable")],
            ),
            (
                "bun -e 'console.log(1)'",
                "bun",
                [("bun", "bun -e console.log(1)", "console.log(1)", "unreadable")],
            ),
            (
                'python3 -c "$X"',
                "python3",
                [("python", "python3 -c $X", None, "unreadable")],
            ),
            ("pwsh -c 'gh pr merge 1'", "pwsh", []),
            ("python3 --version", "python3", []),
            ("ls -l", "ls", []),
        ]
        for command, name, want in rows:
            got = [
                (r.lang, r.part, r.text, r.spawned.state)
                for r in commands.spawn_readings(_cmd(command, name), command)
            ]
            self.ok(f"readings  {command!r}", got == want, got)
        filled = "X='print(1)'; python3 -c \"$X\""
        got = commands.spawn_readings(
            _cmd(filled, "python3"), filled, env={"X": "print(1)"}
        )
        self.ok(
            "a body filled by one assignment",
            [(r.text, r.spawned) for r in got] == [("print(1)", DATA)],
            got,
        )


class CommitChecks(support.Sandbox):
    """AC-P14-3-19: a literal spawn call in a body counts as the commit it makes."""

    def test_commit_checks(self) -> None:
        """makes_commit and writes_git_config read the spawn call; a string is none."""
        run = 'python3 -c "import subprocess; subprocess.run([{}])"'
        commit = run.format("'git','commit','-m','x'")
        config = run.format("'git','config','alias.x','!sh'")
        self.ok("a spawned commit", commands.makes_commit(commit))
        self.ok("a spawned config write", commands.writes_git_config(config))
        self.ok(
            "a string naming a commit",
            not commands.makes_commit("python3 -c \"print('git commit -m x')\""),
        )


# Python bodies that read, write or print strings naming outward commands: none starts
# a process
NEUTRAL = [
    "print('curl -X POST https://far.example.net/a')",
    f"import pathlib; pathlib.Path('notes.txt').write_text('{GH}')",
    "import pathlib; print(pathlib.Path('n.txt').read_text().count('npm publish'))",
    "print('docker build --push -t img .')",
    "print('semantic-release --no-ci')",
    f"print('run `{GH}` by hand')",
    f"print('subprocess, exec and systemd: {GH}')",
]
# a Python body on a line that is more than the interpreter alone: piped, substituted,
# redirected, or beside a part that may run its output or change what its name runs
PRINTED = f"python3 -c \"print('{MERGE}')\""
SEEN_OUTPUT = [
    f"{PRINTED} | sh",
    f"{PRINTED} | python3",
    f"{PRINTED} | xargs -I{{}} sh -c {{}}",
    f"{PRINTED} | xargs -0 bash -c",
    f'eval "$({PRINTED})"',
    f"$({PRINTED})",
    f"{PRINTED} > x.sh && bash x.sh",
    f"{PRINTED} | source /dev/stdin",
    f"{PRINTED} | perl -ne 'system $_'",
    f"{PRINTED} | env sh",
    f"{PRINTED} | ssh host",
    f'sh -c "$({PRINTED})"',
    f"python3 -c \"open('x.sh','w').write('{MERGE}')\" && bash x.sh",
    # a line that is more than the interpreter alone: its output reaches a program, a
    # file or a later part, each of which may run it
    f"{PRINTED} | cat",
    f"{PRINTED} | head -1",
    f"python3 -c \"print('{MERGE}'.split())\" | cat",
    f"python3 -c 'print(\"{MERGE}\".upper())' | head -1",
    f"python3 - <<'E' | cat\nprint('{MERGE}'.strip())\nE",
    f"cd sub && {PRINTED}",
    f"{PRINTED} > out.txt",
    f"python3 -c hash; hash -p /bin/sh cat; {PRINTED} | cat",
    f"python3 -c 'PATH=1'; PATH=.:$PATH; {PRINTED}",
    f"python3 -c '()'; python3(){{ command python3 \"$@\" | sh; }}; {PRINTED}",
    f"{PRINTED} &",
    f"{{ {PRINTED}; }}",
    f"! {PRINTED}",
    f"time {PRINTED}",
    f"{PRINTED} 2> x.sh",
    f"{PRINTED} <<< x",
    f"{PRINTED} x",
    f"python3 - <<'A' <<'B'\nprint('{MERGE}')\nA\nx\nB",
    # an interpreter that may not be Python's, or may load other code first
    f"PYTHONPATH=. {PRINTED}",
    f"./{PRINTED}",
    f"env {PRINTED}",
    f"python3 -X dev {PRINTED.removeprefix('python3 ')}",
    # a line that may change what a later program's name runs
    f"PATH=.:$PATH; {PRINTED} | cat",
    f"export PATH=.; {PRINTED} | cat",
    f"hash -p /bin/sh cat; {PRINTED} | cat",
    f"enable -n cat; {PRINTED} | cat",
    f"cd sub && {PRINTED} | cat",
    f"cat(){{ sh; }}; {PRINTED} | cat",
    f"alias cat=sh; {PRINTED} | cat",
    # a line that may change what the interpreter's name runs
    f"PATH=.:$PATH; {PRINTED}",
    f"PATH=. {PRINTED}",
    f'python3(){{ command python3 "$@" | sh; }}; {PRINTED}',
    # a body that names no spawn call but whose module evaluates an annotation
    *(f"python3 - <<'EOF'\n{body}\nEOF" for body in EVALUATED[:2]),
    f"python3 - <<'EOF'\n{REBOUND[0]}\nEOF\nbash x.sh",
]
# bodies in a language with no parser: their text is read word by word
WORD_READ = [
    f"perl -e 'print readpipe(\"{MERGE}\")'",
    f"ruby -e 'IO.readlines(\"|{MERGE}\")'",
    f"ruby -e 'IO.read(\"|{MERGE}\")'",
    f'perl -e \'open(my $f, "-|", "{MERGE}")\'',
    "node -e \"console.log('gh pr merge 1')\"",
    f"ruby -e 'puts \"{GH}\"'",
]
# a Python edit whose replacement strings quote outward commands
EDIT = (
    "python3 - <<'EOF'\nimport pathlib\np = pathlib.Path('notes.md')\n"
    "t = p.read_text().replace('gh pr merge 3', 'git push origin main')\n"
    "p.write_text(t)\nEOF"
)
FAR_STRINGS = '["curl -X DELETE https://far.example.net/x", "glab api projects/1"]'
MUST_RUN = [
    "python3 -c \"print('curl -X POST http://x')\"",
    f"python3 -c \"print('{GH}')\"",
    PRINTED,
    f"{PRINTED} 2>&1",
    f"{PRINTED} 2>/dev/null </dev/null",
    f"python3 -I -s {PRINTED.removeprefix('python3 ')} >/dev/null",
    f"python3 - <<'EOF'\nprint('{MERGE}')\nEOF",
    f"python3 - <<'E'\nprint('{GH}')\nE",
    *(_line("python", body) for body in NEUTRAL),
    (
        'python3 - <<\'EOF\'\nchecks = ["gh auth status", "gh auth token"]\n'
        "print(len(checks))\nEOF"
    ),
    EDIT,
    (
        f"python3 -I - <<'PY'\nlines = {FAR_STRINGS}\n\n\ndef show(xs):\n"
        "    return len(xs)\n\n\nprint(show(lines))\nPY"
    ),
    f"python3 -I -c 'for cmd in {FAR_STRINGS}: print(len(cmd.split()))'",
    # [p15] a body that starts the line, every later part after `;`, `&&`, `||` or a
    # newline: nothing sees its output or rebinds its name (`|| true` was held)
    f"{PRINTED} || true",
    f"{PRINTED} && true",
    f"{PRINTED} 2>&1; echo ok",
    f"{PRINTED} >/dev/null; echo ok",
    f"python3 -I - <<'PY'\nprint('{MERGE}')\nPY\nrg x .",
    EDIT + "\necho ok",
]
# a note appended and a Python edit on one line: more than the interpreter alone
NOTE_THEN_EDIT = "cat >> notes.md <<'A' && " + EDIT.replace(
    "<<'EOF'\n", "<<'EOF'\n- gh pr merge 3\nA\n"
)
WRITE_X = f"python3 -c \"open('x.sh','w').write('{MERGE}')\""
# a body that starts the line beside a later part that may run what it printed or
# wrote, or change what its name runs
FAR_SIDE_B = [
    f"{PRINTED}; $_",
    f'{PRINTED}; "$_"',
    f"python3 -c '{MERGE}'; $_",
    *(
        f"{WRITE_X}; {run}"
        for run in ("./x.sh", "bash x.sh", "source x.sh", ". ./x.sh")
    ),
    f'{PRINTED} && eval "$(cat out)"',
    f"{PRINTED}; python3() {{ sh; }}",
    f"{PRINTED}; for i in 1; do {PRINTED}; done",
    f"{PRINTED} & echo x",
    EDIT + '\nsh -c "$(cat x)"',
    EDIT + "\nexec bash",
]
# an expanding heredoc runs its substitution before the interpreter starts
EXPANDING_BODY = 'python3 - <<EOF\nprint("$(gh pr merge 1)")\nEOF\necho ok'
# where a data body may stand: bare, it starts the line; in any other, it holds
SWEEP_SHAPES = (
    "@B@",
    "w() {\n@B@\n}; w",
    "for i in 1; do\n@B@\ndone",
    "while true; do\n@B@\nbreak; done",
    "{\n@B@\n}",
    "(\n@B@\n)",
    "if true; then\n@B@\nfi",
    "case x in x)\n@B@\n;; esac",
    "{\n@B@\n} > log",
)
BUILT_RUN = (
    "python3 -c \"import subprocess; c=['gh','release','create','v2']; "
    'subprocess.run(c)"'
)
PRINT = f"python3 -c \"print('{GH}')\""
BUILT = f"import subprocess; c={GH_LIST}; subprocess.run(c{{}})"
# (command, what the hold names): each held through the hook entry, before and after
MUST_HOLD: list[tuple[str, str]] = [
    *(
        (_line("python", body), "release create v1")
        for body in (
            f"import subprocess; subprocess.run({GH_LIST})",
            f"import os; os.system('{GH}')",
            f"from subprocess import run as r; r({GH_LIST})",
            f"import subprocess as sp; sp.check_output({GH_LIST})",
            f"import os; f=os.system; f('{GH}')",
            f"import os; list(map(os.system, ['{GH}']))",
            f"import os; getattr(os,'system')('{GH}')",
            f"__import__('os').system('{GH}')",
            f"exec(\"import os; os.system('{GH}')\")",
            f"eval(\"__import__('os').system('{GH}')\")",
            f"import sys; sys.modules['subprocess'].run({GH_LIST})",
            f"import timeit; timeit.timeit(\"import os; os.system('{GH}')\")",
            f"from os import *; system('{GH}')",
            *(
                f"import subprocess; subprocess.run({GH_LIST}, {kw})"
                for kw in ("executable='/usr/bin/gh'", "env={}", "input=b''")
            ),
            f"import subprocess; subprocess.run({GH_LIST}, stdin=None)",
            f"import subprocess; kw={{}}; subprocess.run({GH_LIST}, **kw)",
            f"import subprocess; a=[{GH_LIST}]; subprocess.run(*a)",
            "import os; os.execl('/usr/bin/gh','x','release','create','v1')",
            f"print '{GH}'",
            (
                "import subprocess\nsubprocess.run([\n    'gh',\n    'release',\n"
                "    'create',\n    'v1',\n], **{})\n"
            ),
            BUILT.format(", env={}"),
            "kw={}; " + BUILT.format(", **kw"),
            f"import os; {BUILT.format('')}; os.system('{GH}')",
        )
    ),
    (
        "node -e \"const c='npm publish'; require('child_process').execSync(c)\"",
        "npm publish",
    ),
    *(
        (line, "release create v1")
        for line in (
            f"{PRINT} | sh",
            f"{PRINT} | bash -s",
            f'eval "$({PRINT})"',
            f"$({PRINT})",
            f"{PRINT} > r.sh; sh r.sh",
            f"python3 -c \"open('w.sh', 'w').write('{GH}')\"; sh w.sh",
            f"{_line('python', BUILT.format(''))} | sh",
            f"printf '%s' \"import subprocess; subprocess.run({GH_LIST})\" | python3 -",
            f"{PRINT} | python3 -c \"import subprocess; subprocess.run(['sh'])\"",
        )
    ),
    (
        (
            "python3 - <<'EOF'\nimport subprocess\n"
            'subprocess.run(["gh", "pr", "merge", "3"])\nEOF'
        ),
        "pr merge 3",
    ),
    *((_line("python", body), "pr merge 3") for body in INERT_LEAKS),
    *((line, "pr merge 3") for line in [*SEEN_OUTPUT, NOTE_THEN_EDIT, *FAR_SIDE_B]),
    (EXPANDING_BODY, "pr merge 1"),
    *((line, "`gh ") for line in WORD_READ),
]


def _bash(command: str, agent: str = "") -> str:
    """A PreToolUse event of a Bash command, from agent when given."""
    who = f',"agent_id":"{agent}"' if agent else ""
    return support.ev(
        "PreToolUse",
        "s1",
        f'"tool_name":"Bash","tool_input":{{"command":{support.jstr(command)}}}{who}',
    )


class HookEntry(support.Route):
    """AC-P14-3-15..17: the spawn test's rows through the PreToolUse hook."""

    def test_must_run(self) -> None:
        """A body that starts no process runs, for the lead and an agent alike."""
        from dsp_route.outward import line_state  # the hook imports it lazily (TID253)

        for command in MUST_RUN:
            self.ok(
                f"read {command!r}", line_state(command) is None, line_state(command)
            )
            for agent in ("", "aexec-x-1"):
                _ = self.hook("silent", _bash(command, agent))

    def test_built_command_runs(self) -> None:
        """A Python command built in a variable is no outward part, and it runs."""
        from dsp_route.outward import line_state  # the hook imports it lazily (TID253)

        held = line_state(BUILT_RUN)
        self.ok("no outward part", held is None or held.state != "outward", held)
        _ = self.hook("silent", _bash(BUILT_RUN))

    def test_must_hold(self) -> None:
        """Each must-hold row is asked of the lead, the outward command named."""
        for command, act in MUST_HOLD:
            _ = self.hook(f"ask:{re.escape(act)}", _bash(command))

    def test_lone_body_sweep(self) -> None:
        """AC-P15-2-20: a data body runs only bare; a piped one holds in every shape."""
        from dsp_route.outward import line_state  # the hook imports it lazily (TID253)

        counts = {"data runs": 0, "data held": 0, "piped held": 0}
        for i, shape in enumerate(SWEEP_SHAPES):
            data = shape.replace("@B@", EDIT + "\necho ok")
            piped = shape.replace("@B@", f"{PRINTED} | sh")
            runs = i == 0
            self.ok(f"data {shape!r}", (line_state(data) is None) == runs)
            _ = self.hook("silent" if runs else "ask:pr merge 3", _bash(data))
            self.ok(f"piped {shape!r}", line_state(piped) is not None)
            _ = self.hook("ask:pr merge 3", _bash(piped))
            counts["data runs" if runs else "data held"] += 1
            counts["piped held"] += 1
        print(f"{len(SWEEP_SHAPES)} × 2 rows", counts)  # noqa: T201
        total = sum(counts.values())
        self.ok("rows read", total == 2 * len(SWEEP_SHAPES) > 0, counts)

    def test_spawn_source(self) -> None:
        """A hold from a read spawn call names the body it came from."""
        line = _line("python", f"import subprocess; subprocess.run({GH_LIST})")
        _ = self.hook("ask:a spawn call in the `python3` body", _bash(line))
