# SPDX-License-Identifier: MIT
"""What an interpreter body starts: one classification per body (classify).

A Python body that is plainly inert is data: it imports only SAFE_MODULES, names only
SAFE_BUILTINS and its own values, and a string naming a command runs nothing. A body
whose every process start is a call the reader can read is read as the command lines
those calls run. Any other body is unreadable and keeps the word-by-word reading. Only
Python has a standard-library grammar (`ast`); a body in any other language is always
unreadable.
"""

import functools
import re
import shlex
from typing import TYPE_CHECKING, Literal, NamedTuple

if TYPE_CHECKING:
    import ast

# What in an interpreter body may start a process, which may run any command: the
# design's names, `popen`, perl's `qx`, ruby's `%x`, and each language's dynamic
# dispatch, which reaches a call by a name it builds: python's `__import__`, `getattr`
# (`__getattribute__`), `__dict__`, `builtins`, `eval`, `exec`, `compile`, `globals()`,
# `vars()`, `locals()`, `methodcaller`, `attrgetter`; node's computed member call
# (`x[n](`), `Function(`, a `require(` or `import(` of no literal name; ruby's `send`,
# `public_send`, `const_get`, `.method(`; php's `call_user_func`, `create_function`,
# `$f(`, `->$m(`; lua's `load`, `loadstring`, `loadfile`, `dofile`; perl's `&$f`,
# `&{…}`, `->$m`. A name counts inside a longer one, in any case: bounded,
# `os.posix_spawn` and `create_subprocess_shell` passed; `compile` and lua's loaders
# only alone (`re.compile`, `json.load` name no call).
SPAWNS = re.compile(
    r"subprocess|spawn|popen|fork|exec|system|pty|child_process|open3|__import__"
    r"|importlib|getattr|eval|\bqx\b|`|%x\W"
    r"|__dict__|builtins|(?<![\w.])compile\b|(?<![\w.])(?:globals|vars|locals)\s*\("
    r"|methodcaller|attrgetter|\]\s*\(|(?-i:\bFunction\s*\()"
    r"|(?<![\w.$])(?:require\s*\(|import\()(?!\s*(?:\"[^\"]*\"|'[^']*')\s*\))"
    r"|\.send\b|__send__|public_send|const_get|\.method\s*\("
    r"|call_user_func|create_function|\$\w+\s*\(|->\s*\$"
    r"|(?<![\w.:])(?:load(?:string|file)?|dofile)\s*\(|(?<!&)&[$\{]",
    re.IGNORECASE,
)
# An awk pipe to or from a command (any `|` or `|&` but `||`): K7 too.
AWK_PIPES = re.compile(r"(?<!\|)\|(?!\|)")
# Python's calls that start a process: the one callee a body may name a spawn by.
PY_SPAWNS = frozenset(
    {
        *(
            f"subprocess.{n}"
            for n in [
                "run",
                "call",
                "check_call",
                "check_output",
                "Popen",
                "getoutput",
                "getstatusoutput",
            ]
        ),
        *(
            f"os.{n}"
            for n in [
                "system",
                "popen",
                "execl",
                "execle",
                "execlp",
                "execlpe",
                "execv",
                "execve",
                "execvp",
                "execvpe",
                "spawnl",
                "spawnle",
                "spawnlp",
                "spawnlpe",
                "spawnv",
                "spawnve",
                "spawnvp",
                "spawnvpe",
                "posix_spawn",
                "posix_spawnp",
            ]
        ),
        "pty.spawn",
        "asyncio.create_subprocess_exec",
        "asyncio.create_subprocess_shell",
    }
)
# The keywords a spawn call may pass and stay read: `shell` a constant, `cwd` a string.
PY_KEYWORDS = frozenset(
    [
        "check",
        "capture_output",
        "text",
        "stdout",
        "stderr",
        "timeout",
        "encoding",
        "errors",
        "universal_newlines",
        "close_fds",
        "bufsize",
        "start_new_session",
        "shell",
        "cwd",
    ]
)
# Python's names that run code or reach a name given as text, beyond SPAWNS.
PY_EVAL = frozenset(
    [
        "modules",
        "timeit",
        "runpy",
        "run_path",
        "run_module",
        "pdb",
        "cProfile",
        "profile",
        "code",
        "InteractiveInterpreter",
        "pickle",
        "marshal",
        "shelve",
        "ctypes",
        "cffi",
        "FunctionType",
        "CodeType",
    ]
)
# The spawn calls that take the environment by position (the twin of `env=`).
PY_ENV_ARGS = frozenset(
    f"os.{n}"
    for n in [
        "execle",
        "execlpe",
        "execve",
        "execvpe",
        "spawnle",
        "spawnlpe",
        "spawnve",
        "spawnvpe",
        "posix_spawn",
        "posix_spawnp",
    ]
)
# The modules a Python body that starts no process may import, each with what lies
# inside it: none starts a process (uuid's node lookup runs `ip` and `ifconfig`) or
# evaluates text as code (typing, functools and dataclasses resolve a string
# annotation by eval; collections' namedtuple checks its names before its own).
SAFE_MODULES = frozenset(
    {
        *("json", "re", "sys", "math", "string", "textwrap", "itertools"),
        *("collections", "operator", "datetime", "time", "csv", "pathlib"),
        *("os.path", "difflib", "hashlib", "base64", "statistics", "fnmatch"),
        *("glob", "pprint", "decimal", "fractions", "random", "enum", "shlex"),
    }
)
# The builtins such a body may name: none opens a file, runs code, reaches a name
# given as text or reads the terminal.
SAFE_BUILTINS = frozenset(
    {
        *("print", "len", "range", "str", "int", "float", "bool", "bytes", "list"),
        *("dict", "set", "tuple", "frozenset", "sorted", "reversed", "enumerate"),
        *("zip", "map", "filter", "min", "max", "sum", "abs", "round", "any", "all"),
        *("isinstance", "issubclass", "repr", "format", "chr", "ord", "hex", "oct"),
        *("bin", "divmod", "pow", "hash", "iter", "next", "slice", "callable"),
        *("bytearray", "complex", "ascii", "super", "property", "staticmethod"),
        *("classmethod", "Exception", "ValueError", "KeyError", "TypeError"),
        *("IndexError", "RuntimeError", "OSError", "StopIteration", "SystemExit"),
    }
)
# The program names whose bodies the reader classifies, lowercased with `.exe` off: a
# caller tests a name here before it imports the reader.
LANGS = re.compile(
    r"(?:python|pypy)(?:[23](?:\.\d+)?)?|nodejs|node|perl|ruby|g?awk|mawk|nawk|php|lua"
    r"|deno|bun"
)
# A string holding a SPAWNS name in call shape (`os.system('…')`), which code may run.
CALL_SHAPE = re.compile(rf"(?:{SPAWNS.pattern})[\w.]*\s*\(", SPAWNS.flags)


class Spawned(NamedTuple):
    """What a body starts (classify).

    state, "data" for no process, "read" when each start is a spawn call the reader
    reads, "unreadable" for any other; lines, the command line each literal spawn call
    of a read body runs; k7, whether a spawn call of a read body runs a command it
    builds (a name, an f-string), left unread.
    """

    state: Literal["data", "read", "unreadable"]
    lines: tuple[str, ...] = ()
    k7: bool = False


class BodyReading(NamedTuple):
    """A program text a command runs, classified.

    lang, its language (classify); part, the command running it, as a hold quotes it;
    text, the body, None when computed; spawned, what it starts.
    """

    lang: str
    part: str
    text: str | None
    spawned: Spawned


DATA = Spawned("data")
UNREADABLE = Spawned("unreadable")


class _UnreadableError(Exception):
    """A cause in a Python body that makes it unreadable (_python)."""


@functools.lru_cache(maxsize=128)
def classify(lang: str, text: str) -> Spawned:
    """Return what a body in lang (`python`, `node`, `perl`, `awk`, …) starts.

    Python is parsed (_python); a body it fails on is unreadable. Any other language's
    is always unreadable: with no parser there, no pattern proves a body inert.
    """
    if lang != "python":
        return UNREADABLE
    import ast  # noqa: PLC0415 — only a Python body needs it; the hook runs on every call

    try:
        return _python(ast.parse(text))
    except (SyntaxError, ValueError, RecursionError, MemoryError, _UnreadableError):
        return UNREADABLE


def _python(tree: "ast.Module") -> Spawned:
    """Return what a parsed Python body starts; raise _UnreadableError on a cause.

    Read when every identifier matching SPAWNS or PY_EVAL is the callee of a PY_SPAWNS
    call (its own imports resolved) with only PY_KEYWORDS, each literal command's line
    read (_line), k7 for one it builds. A cause: any other matching identifier, a star
    import, a callee that is a subscript or a call (`x[n](…)`), a spawn call's other
    keyword, `*args`, `**kw`, environment or extra positional, and a string outside a
    spawn call's command holding a SPAWNS name in call shape. Data with no spawn call.
    """
    import ast  # noqa: PLC0415 — see classify

    alias, skip = _imports(tree)
    lines: list[str] = []
    k7 = False
    inside: set[int] = set()
    callees: set[int] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        callees.add(id(node.func))
        if isinstance(node.func, (ast.Subscript, ast.Call)):
            raise _UnreadableError
        name = _dotted(node.func, alias)
        if name not in PY_SPAWNS:
            continue
        skip |= _chain(node.func)
        args = _command(name, node)
        inside |= {id(n) for a in args for n in ast.walk(a)}
        line = _line(name, node, args)
        k7 = k7 or line is None
        lines += [] if line is None else [line]
    _names(tree, skip, inside, callees)
    _inert(tree, skip)
    return Spawned("read", tuple(lines), k7) if lines or k7 else DATA


def _safe(module: str) -> bool:
    """Return whether module is one of SAFE_MODULES or lies inside one."""
    return any(module == m or module.startswith(f"{m}.") for m in SAFE_MODULES)


def _inert(tree: "ast.Module", skip: set[int]) -> None:
    """Raise _UnreadableError unless all but a body's spawn calls is plainly inert.

    Each import binds a SAFE_MODULES module or what lies inside one (`import a.b`
    binds a, so a must be one), or a spawn call's module (skip); each name read that
    the body does not bind is a SAFE_BUILTINS builtin; no attribute is private (`_x`,
    `__x__`); no name the body binds, in any scope, is another builtin (bound is one
    set for the whole body, so `def f(open)` would let a module-level `open` pass). A
    call then reaches only those modules, those builtins and the body's own values.
    """
    import ast  # noqa: PLC0415 — see classify
    import builtins  # noqa: PLC0415 — as ast

    bound: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node.attr.startswith("_"):
            raise _UnreadableError
        bound |= _imported(node, skip) | _bound(node)
    if bound & (set(dir(builtins)) - SAFE_BUILTINS):
        raise _UnreadableError
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Name)
            and isinstance(node.ctx, ast.Load)
            and node.id not in bound | SAFE_BUILTINS
        ):
            raise _UnreadableError


def _imported(node: "ast.AST", skip: set[int]) -> set[str]:
    """Return the names an import binds; raise _UnreadableError for one off the lists.

    A SAFE_MODULES module or what lies inside one (`import a.b` binds a, so a must be
    one; no relative import), or a spawn call's module (skip).
    """
    import ast  # noqa: PLC0415 — see classify

    out: set[str] = set()
    if isinstance(node, ast.Import):
        for a in node.names:
            first = a.name.partition(".")[0]
            if id(a) not in skip and not _safe(a.name if a.asname else first):
                raise _UnreadableError
            out.add(a.asname or first)
    elif isinstance(node, ast.ImportFrom):
        module = node.module or ""
        for a in node.names:
            safe = _safe(module) or _safe(f"{module}.{a.name}")
            if id(a) not in skip and (node.level or not safe):
                raise _UnreadableError
            out.add(a.asname or a.name)
    return out


def _bound(node: "ast.AST") -> set[str]:
    """Return the name node binds: an assignment's, def's, argument's or catch's."""
    import ast  # noqa: PLC0415 — see classify

    if isinstance(node, ast.Name) and not isinstance(node.ctx, ast.Load):
        return {node.id}
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        return {node.name}
    if isinstance(node, ast.arg):
        return {node.arg}
    if isinstance(node, ast.ExceptHandler) and node.name:
        return {node.name}
    return set()


def _imports(tree: "ast.Module") -> tuple[dict[str, str], set[int]]:
    """Return the names a body's imports bind, each to what it names, and their nodes.

    Raise _UnreadableError for a star import and for one binding a name that matches
    SPAWNS or PY_EVAL, unless it binds a PY_SPAWNS call or its module (`import
    subprocess`, `from os import system`).
    """
    import ast  # noqa: PLC0415 — see classify

    alias: dict[str, str] = {}
    skip: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            bound = [
                (a, a.name, a.asname or a.name.partition(".")[0]) for a in node.names
            ]
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            bound = [(a, f"{module}.{a.name}", a.asname or a.name) for a in node.names]
        else:
            continue
        for a, full, name in bound:
            if a.name == "*":
                raise _UnreadableError
            alias[name] = full if a.asname or isinstance(node, ast.ImportFrom) else name
            if full in PY_SPAWNS or any(s.startswith(f"{full}.") for s in PY_SPAWNS):
                skip.add(id(a))
            elif SPAWNS.search(full) or not PY_EVAL.isdisjoint(full.split(".")):
                raise _UnreadableError
    return alias, skip


def _dotted(node: "ast.expr", alias: dict[str, str]) -> str | None:
    """Return the dotted name a callee spells, its first name resolved (alias).

    None for a callee that is no name or attribute of one.
    """
    import ast  # noqa: PLC0415 — see classify

    parts: list[str] = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if not isinstance(node, ast.Name):
        return None
    return ".".join([alias.get(node.id, node.id), *reversed(parts)])


def _chain(node: "ast.expr") -> set[int]:
    """Return the nodes of a spawn call's callee: each attribute and its first name."""
    import ast  # noqa: PLC0415 — see classify

    out = {id(node)}
    while isinstance(node, ast.Attribute):
        node = node.value
        out.add(id(node))
    return out


def _command(name: str, call: "ast.Call") -> list["ast.expr"]:
    """Return the arguments a spawn call's command is read from; raise on a cause.

    os.exec*'s and os.spawn*'s every positional (the mode off) and
    create_subprocess_exec's; any other call's one. A cause: an environment by position
    (PY_ENV_ARGS), a keyword off PY_KEYWORDS, a computed `shell` or `cwd`, `*args`,
    `**kw`, no command, or a positional past it (Popen's `executable`).
    """
    import ast  # noqa: PLC0415 — see classify

    if name in PY_ENV_ARGS:
        raise _UnreadableError
    for kw in call.keywords:
        if (
            kw.arg not in PY_KEYWORDS
            or (kw.arg == "shell" and not isinstance(kw.value, ast.Constant))
            or (kw.arg == "cwd" and _text(kw.value) is None)
        ):
            raise _UnreadableError
    if any(isinstance(a, ast.Starred) for a in call.args):
        raise _UnreadableError
    args = call.args[1:] if name.startswith("os.spawn") else call.args
    vector = name.startswith(("os.exec", "os.spawn", "asyncio.create_subprocess_exec"))
    if not args or (len(args) > 1 and not vector):
        raise _UnreadableError
    return args


def _line(name: str, call: "ast.Call", args: list["ast.expr"]) -> str | None:
    """Return the command line a spawn call runs, None when its command is built.

    A string verbatim, a list or tuple of strings as shlex.join; os.exec* and os.spawn*
    from their path, argv[0] off (_exec_line); create_subprocess_exec's arguments
    joined. A list run by a shell (a truthy `shell=`, getoutput, getstatusoutput) is
    `sh -c <first> <rest>`, so read as that: its one string is the line itself, more
    its `$0`, `$1`…. A string `cwd=` runs it there: `cd <cwd> && <line>`.
    """
    import ast  # noqa: PLC0415 — see classify

    shell = name in {"subprocess.getoutput", "subprocess.getstatusoutput"} or any(
        k.arg == "shell" and isinstance(k.value, ast.Constant) and bool(k.value.value)
        for k in call.keywords
    )
    if name.startswith(("os.exec", "os.spawn")):
        line = _exec_line(name, args)
    elif name == "asyncio.create_subprocess_exec":
        words = [t for a in args if (t := _text(a)) is not None]
        line = shlex.join(words) if len(words) == len(args) else None
    elif (line := _text(args[0])) is None:
        words = _words(args[0])
        if words is not None and shell:
            line = words[0] if len(words) == 1 else shlex.join(["sh", "-c", *words])
        else:
            line = None if words is None else shlex.join(words)
    cwd = next((_text(k.value) for k in call.keywords if k.arg == "cwd"), None)
    return f"cd {shlex.quote(cwd)} && {line}" if cwd and line is not None else line


def _exec_line(name: str, args: list["ast.expr"]) -> str | None:
    """Return the line an os.exec* or os.spawn* call runs: its path, argv[0] off.

    The `l` forms take argv as positionals, the `v` forms as one list or tuple; None
    when a word is built.
    """
    path = _text(args[0])
    if name.removeprefix("os.exec").removeprefix("os.spawn").startswith("v"):
        if len(args) != 2:  # noqa: PLR2004 — the path and its argv
            raise _UnreadableError
        argv = _words(args[1])
    else:
        argv = [t for a in args[1:] if (t := _text(a)) is not None]
        argv = argv if len(argv) == len(args) - 1 else None
    if path is None or argv is None:
        return None
    return shlex.join([path, *argv[1:]])


def _text(node: "ast.expr") -> str | None:
    """Return a string constant's value, None for any other node."""
    import ast  # noqa: PLC0415 — see classify

    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def _words(node: "ast.expr") -> list[str] | None:
    """Return a list or tuple of string constants as its words, None for any other."""
    import ast  # noqa: PLC0415 — see classify

    if not isinstance(node, (ast.List, ast.Tuple)):
        return None
    words = [t for e in node.elts if (t := _text(e)) is not None]
    return words if len(words) == len(node.elts) else None


def _names(
    tree: "ast.Module", skip: set[int], inside: set[int], callees: set[int]
) -> None:
    """Raise _UnreadableError for an identifier or string that may start a process.

    A name tested as itself (and with `(` as a callee), an attribute as `.attr`, each
    matching SPAWNS or in PY_EVAL, skip's spawn callees aside; a string outside a spawn
    call's command (inside) holding a SPAWNS name in call shape (CALL_SHAPE).
    """
    import ast  # noqa: PLC0415 — see classify

    for node in ast.walk(tree):
        if id(node) in skip:
            continue
        if isinstance(node, ast.Name):
            word, name = node.id, node.id
        elif isinstance(node, ast.Attribute):
            word, name = f".{node.attr}", node.attr
        else:
            text = _text(node) if isinstance(node, ast.expr) else None
            if text is not None and id(node) not in inside and CALL_SHAPE.search(text):
                raise _UnreadableError
            continue
        call = id(node) in callees and SPAWNS.search(f"{word}(")
        if SPAWNS.search(word) or call or name in PY_EVAL:
            raise _UnreadableError
