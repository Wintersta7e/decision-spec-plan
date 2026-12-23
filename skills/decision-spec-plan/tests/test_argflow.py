# SPDX-License-Identifier: MIT
"""A shell function's arguments, read with the function the line defines.

- A function whose body runs a command its arguments name holds, through the hook
  entry: `f() { "$1" pr merge 1; }; f gh` runs `gh pr merge 1`.
- A function that runs, evaluates or passes on its arguments any other way stays held,
  for a host tool and for a `git push` alike.
- A function proved never to run an argument keeps it data: the tool word in it runs,
  wherever the call stands; a definition the reader cannot place keeps it held.
- The body commands read for one line are capped: a fan-out line stays fast, a line
  past the cap reads as it did without function bodies, and each reading gets the cap.
"""

import ast
import os
import pathlib
import re
import tempfile
import time
from collections.abc import Callable
from unittest import mock

import shell_cmd
import support
import test_route_outward as outward_rows
import test_shell_cmd
from dsp_route import argflow

# Functions whose body runs a command named by their argument: AC-P15-2-24's PA3 rows
# and the one whose callee runs a name its caller set (bash's dynamic scope)
PA3_ROWS = [
    "f(){ local t=$1; $t pr merge 1; }; f gh",
    'f(){ "$1" pr merge 1; }; f gh',
    "g() { $t pr merge 1; }; f() { local t=$1; g; }; f gh",
]
# Calls that run their arguments, @T@ the command they get: each held with a host
# tool's merge and with a `git push` that deletes a remote branch
HELD_TWINS = {
    "runs them": 'f() { "$@"; }; f @T@',
    "eval": 'f() { eval "$*"; }; f @T@',
    "a shell's -c": 'f() { bash -c "$*"; }; f @T@',
    "after a shift": 'f() { local t=$1; shift; "$t" "$@"; }; f @T@',
    "a written script": "f() { printf '%s ' \"$@\" > x.sh; bash x.sh; }; f @T@",
    "a pipe to a shell": 'f() { echo "$@" | sh; }; f @T@',
    "xargs": 'f() { xargs "$@" </dev/null; }; f @T@',
    "an exported string": 'f() { export T="$*"; bash -c "$T"; }; f @T@',
    "an indirect name": 'f() { local i=1; "${!i}" "${@:2}"; }; f @T@',
    "a conditional shift": (
        'f() { if [ -n "$X" ]; then shift; fi; echo "$1"; "$@"; }; f @T@'
    ),
    "a second definition": 'f() { echo "$1"; }; f() { "$@"; }; f @T@',
    "an alias of the name": 'f() { echo "$1"; }\nalias f=env\nf @T@',
    "a call before the definition": 'f @T@; f() { echo "$1"; }',
    "an unknown position": 'f() { echo "$1"; }; f "${a[@]}" @T@',
    "an arithmetic test": "f() { [[ $1 -eq 0 ]]; }; f @T@",
    "a trap": 'f() { trap "$*" EXIT; }; f @T@',
    "its output piped to a shell": 'f() { echo "$@"; }; f @T@ | sh',
    "its output in a substitution": 'f() { echo "$@"; }; x=$(f @T@)',
    "a caller piped to a shell": 'f() { echo "$@"; }; w() { f @T@; }; w | sh',
}
TWINS = {"gh pr merge 1": "pr merge 1", "git push origin --delete x": "push origin"}
# A substitution in an argument runs in the calling shell, whatever the function does
BINDING_ROW = 'st_case() { :; }; st_case "$(gh pr merge 1)"'
# Functions proved never to run the tool word they get (AC-P15-2-23): it is a `case`
# subject, a string test's operand or printed data
D_ROWS = {
    "D-a1": ('case_fn() { local token=$1; echo "$token"; }', "case_fn gh - 0"),
    "D-a2": (
        (
            "audit_case() { local a=$1 b=$2 c=$3 d=$4 e=$5 token=$6 f=$7 g=$8; "
            "shift 8; "
            'printf \'%s\\n\' "$@" >"$d/lines"; '
            'case "$token" in gh) printf x >"$d/gh";; esac; }'
        ),
        'audit_case L r 0 T y gh - 0 "${rows[@]}"',
    ),
    "D-a3": ('f() { local t=$1; [[ "$t" == x ]] && echo "$t"; }', "f gh - 0"),
}
# The eight places a call or a definition is wrapped in, @@ the wrapped text
WRAPPERS = (
    "w() { @@\n}; w",
    "for i in 1; do @@\ndone",
    "while true; do @@\nbreak; done",
    "{ @@\n}",
    "( @@\n)",
    "if true; then @@\nfi",
    "case x in x) @@\n;; esac",
    "@@ > log",
)
# One must-hold body per EVALUATORS entry, beside `echo "$@"`, which alone runs
EVALUATOR_ROWS = {
    "eval": "eval :",
    "source": "source /dev/null",
    ".": ". /dev/null",
    "trap": "trap : EXIT",
    "enable": "enable -n kill",
    "fc": "fc -l",
    "read": "read -r v </dev/null",
    "mapfile": "mapfile v </dev/null",
    "getopts": "getopts a v",
    "mapfile -C": "mapfile -C : v </dev/null",
    "readarray -C": "readarray -C : v </dev/null",
    "set -a": "set -a",
    "set -o allexport": "set -o allexport",
    "printf -v": "printf -v v %s x",
    "PS0": "PS0=x",
    "PS1": "PS1=x",
    "PS2": "PS2=x",
    "PS3": "PS3=x",
    "PS4": "PS4=x",
    "PROMPT_COMMAND": "PROMPT_COMMAND=x",
    "${…@P}": "v=${v@P}",
    "export $…": 'export "$v"',
    "declare $…": 'declare "$v"',
    "local $…": 'local "$v"',
    "typeset $…": 'typeset "$v"',
    "readonly $…": 'readonly "$v"',
}
EVALUATOR_ROW = 'f() { @@; echo "$@"; }; f gh pr merge 1'
# The existing must-hold tables, each with the files its own test reads beside it
TABLES: dict[str, tuple[tuple[tuple[str, str | None], ...], dict[str, str]]] = {
    "WRAPPED_PUBLISH": (outward_rows.WRAPPED_PUBLISH, {}),
    "RUNNER_ROWS": (outward_rows.RUNNER_ROWS, {"pub.sh": "npm publish\n"}),
    "RUNNER_OPTION_ROWS": (
        outward_rows.RUNNER_OPTION_ROWS,
        {
            "pub.sh": "echo hi\n",
            "stdin.sh": "npm publish\n",
            "d/pub.sh": "npm publish\n",
        },
    ),
    "RUNNER_FORM_ROWS": (
        outward_rows.RUNNER_FORM_ROWS,
        {"stdin.sh": "npm publish\n", "-x/pub.sh": "npm publish\n"},
    ),
    "FILL_ROWS": (outward_rows.FILL_ROWS, {}),
}
# A function calling one that calls another, 45 times at each level, and 300 calls of
# it with distinct words: without the cap its reading multiplies by each level's calls.
# The last body's 30 words make each body command cost enough that the cap lifted 4x
# reads past 3x the reading without bodies, and the cap itself within it.
FAN_OUT = (
    "h() { "
    + " ".join(['"$1"'] * 30)
    + "; }\n"
    + "g() { "
    + "; ".join(['h "$1"'] * 45)
    + "; }\n"
    + "f() { "
    + "; ".join(['g "$1"'] * 45)
    + "; }\n"
    + "\n".join(f"f a{n}" for n in range(300))
)
# Function bodies past the cap, then a call whose body runs its argument: read as it
# was without function bodies, a documented limit
PAST_CAP_HEAD = "big() { " + "; ".join([":"] * (argflow.FILL_MAX + 1)) + "; }\nbig x\n"
PAST_CAP_CALL = 'f() { "$1" pr merge 1; }; f gh'
# A function comparing its argument, one calling it 300 times with distinct words, one
# calling that 45 times, and 10 calls of it with a tool word: without the cap on proof
# steps each call's proof multiplies by each level's calls
PROOF_FAN = (
    'h() { case "$1" in x) :;; esac; }\n'
    "g() { "
    + "; ".join(f'h "$1" a{k}' for k in range(300))
    + "; }\n"
    + "f() { "
    + "; ".join(f'g "$1" b{k}' for k in range(45))
    + "; }\n"
    + "\n".join(f"f gh c{k}" for k in range(10))
)


def _bash(command: str) -> str:
    """A PreToolUse event of a Bash command."""
    return support.ev(
        "PreToolUse",
        "s1",
        f'"tool_name":"Bash","tool_input":{{"command":{support.jstr(command)}}}',
    )


def _ran(text: str, cwd: str | None = None) -> bool:
    """Whether the outward reader lets text run (from cwd, when given)."""
    from dsp_route.outward import line_state  # the hook imports it lazily (TID253)

    return (line_state(text, cwd) if cwd else line_state(text)) is None


class ArgumentRuns(support.Route):
    """AC-P15-2-24: a function that runs or passes on its arguments holds."""

    def test_filled_body_holds(self) -> None:
        """A body command named by the call's word is read with that word: O1."""
        from dsp_route.outward import line_state  # the hook imports it lazily (TID253)

        for row in PA3_ROWS:
            held = line_state(row)
            self.ok(f"{row!r}: O1", held is not None and held.kind == "O1", held)
            _ = self.hook("ask:pr merge 1", _bash(row))

    def test_held_twins(self) -> None:
        """Each far-side row holds with a host tool and with a `git push` twin."""
        from dsp_route.outward import line_state  # the hook imports it lazily (TID253)

        rows = 0
        for name, shape in HELD_TWINS.items():
            for call, act in TWINS.items():
                row = shape.replace("@T@", call)
                held = line_state(row)
                self.ok(f"{name}: {call}", held is not None, row)
                _ = self.hook(f"ask:{re.escape(act)}", _bash(row))
                rows += 1
        print(f"{rows} far-side rows held")  # noqa: T201
        self.ok("rows read", rows == 2 * len(HELD_TWINS) > 0, rows)

    def test_substitution_in_argument(self) -> None:
        """A `$( )` in a function's argument runs before the function is called."""
        _ = self.hook("ask:pr merge 1", _bash(BINDING_ROW))


class ArgumentData(support.Route):
    """AC-P15-2-23, -26, -27, -29: an argument a function never runs is data."""

    def test_data_rows(self) -> None:
        """Each D row runs; with its body running its arguments, it holds."""
        for name, (define, call) in D_ROWS.items():
            _ = self.hook("silent", _bash(f"{define}\n{call}"))
            run = define.replace("{ ", '{ "$@"; ', 1)
            _ = self.hook("ask:", _bash(f"{run}\n{call}"))
            self.ok(f"{name}: runs", _ran(f"{define}\n{call}"))

    def test_d2a_sweep(self) -> None:
        """A wrapped call runs, as a line or a script; a wrapped definition holds."""
        rows = 0
        with tempfile.TemporaryDirectory(prefix="dsp-test-") as d:
            for name, (define, call) in D_ROWS.items():
                for wrap in WRAPPERS:
                    line = f"{define}\n{wrap.replace('@@', call)}"
                    _ = (pathlib.Path(d) / "ci.sh").write_text(line + "\n")
                    self.ok(f"{name} {wrap!r}: line runs", _ran(line))
                    self.ok(f"{name} {wrap!r}: script runs", _ran("bash ci.sh", d))
                    held = f"{wrap.replace('@@', define)}\n{call}"
                    self.ok(f"{name} {wrap!r}: definition holds", not _ran(held))
                    rows += 1
        print(f"{rows} rows: {len(D_ROWS)} x {len(WRAPPERS)}, each 2 x 8")  # noqa: T201
        self.ok("rows swept", rows == len(D_ROWS) * len(WRAPPERS) > 0, rows)

    def test_evaluator_audit(self) -> None:
        """Every EVALUATORS entry has a must-hold row, and every row an entry."""
        self.ok("rows match entries", set(EVALUATOR_ROWS) == set(argflow.EVALUATORS))
        self.ok("the bare row runs", _ran(EVALUATOR_ROW.replace("@@", ":")))
        for entry, body in EVALUATOR_ROWS.items():
            row = EVALUATOR_ROW.replace("@@", body)
            self.ok(f"{entry}: held", not _ran(row), row)
            call = next(
                e
                for _, e in shell_cmd.events(row)
                if isinstance(e, shell_cmd.Cmd) and e.argv[:1] == ["f"]
            )
            budget = [0, argflow.PROOF_MAX]
            data = frozenset({"echo"})
            proof = argflow.runs_argument(call, 1, row, 3, data, budget=budget)
            self.ok(f"{entry}: no proof", proof, row)
        print(f"{len(EVALUATOR_ROWS)} evaluator rows")  # noqa: T201
        self.ok("rows read", len(EVALUATOR_ROWS) > 0)

    def test_existing_tables(self) -> None:
        """The must-hold runner, wrapper and fill rows keep their class."""
        from dsp_route.outward import line_state  # the hook imports it lazily (TID253)

        rows = 0
        for table, (found, files) in TABLES.items():
            with tempfile.TemporaryDirectory(prefix="dsp-test-") as d:
                root = pathlib.Path(d)
                for rel, body in files.items():
                    (root / rel).parent.mkdir(parents=True, exist_ok=True)
                    _ = (root / rel).write_text(body)
                    (root / rel).chmod(0o755)
                (root / "home").mkdir()
                with mock.patch.dict(os.environ, {"HOME": str(root / "home")}):
                    for command, kind in found:
                        held = line_state(command, d)
                        self.ok(f"{table}: {command}", (held and held.kind) == kind)
                        rows += 1
        print(f"{rows} existing rows")  # noqa: T201
        self.ok("rows read", rows)

    def test_one_home(self) -> None:
        """One runs_argument and one filled_calls, in argflow; _tools calls it."""
        scripts = pathlib.Path(shell_cmd.__file__).parent
        files = sorted(scripts.rglob("*.py"))
        print(f"{len(files)} files scanned")  # noqa: T201
        self.ok("files scanned", files)
        defs: dict[str, list[str]] = {"runs_argument": [], "filled_calls": []}
        for f in files:
            for node in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
                if isinstance(node, ast.FunctionDef) and node.name in defs:
                    defs[node.name].append(f.relative_to(scripts).as_posix())
        for name, where in defs.items():
            self.ok(name, where == ["dsp_route/argflow.py"], where)
        tree = ast.parse((scripts / "dsp_route/commands.py").read_text("utf-8"))
        tools = next(
            n
            for n in ast.walk(tree)
            if isinstance(n, ast.FunctionDef) and n.name == "_tools"
        )
        calls = [
            n
            for n in ast.walk(tools)
            if isinstance(n, ast.Attribute)
            and n.attr == "runs_argument"
            and isinstance(n.value, ast.Name)
            and n.value.id == "argflow"
        ]
        self.ok("_tools calls argflow.runs_argument", calls)
        own = ast.parse((scripts / "dsp_route/argflow.py").read_text("utf-8"))
        imported = [
            n.module or "" for n in ast.walk(own) if isinstance(n, ast.ImportFrom)
        ] + [
            a.name for n in ast.walk(own) if isinstance(n, ast.Import) for a in n.names
        ]
        own_layer = [m for m in imported if m.startswith("dsp_route")]
        self.ok("argflow imports no dsp_route module", not own_layer, imported)


class FillCap(support.Route):
    """The cap on body commands read for one line keeps a fan-out line fast."""

    @staticmethod
    def fastest(
        cpu: Callable[[], float], name: str, stand_in: Callable[..., object]
    ) -> tuple[float, float]:
        """The least cpu() with stand_in for argflow's name, and the least without.

        The two take turns, so a busy moment of the machine slows both, not one.
        """
        base = took = float("inf")
        for _ in range(7):
            with mock.patch.object(argflow, name, stand_in):
                base = min(base, cpu())
            took = min(took, cpu())
        return base, took

    def test_fan_out_time(self) -> None:
        """A fan-out line reads within 3x its reading without function bodies."""
        from dsp_route.outward import line_state  # the hook imports it lazily (TID253)

        def cpu() -> float:
            """CPU seconds of one fresh reading of FAN_OUT."""
            test_shell_cmd.clear_caches()
            start = time.process_time()
            _ = line_state(FAN_OUT)
            return time.process_time() - start

        def none(*_: object) -> list[shell_cmd.Cmd]:
            """No filled calls: the reading before function bodies were read."""
            return []

        base, took = self.fastest(cpu, "filled_calls", none)
        print(f"base {base:.3f}s, capped {took:.3f}s")  # noqa: T201
        self.ok("base measured", base > 0, base)
        self.ok("within 3x the base", took <= 3 * base, (took, base))

    def test_past_cap(self) -> None:
        """Past the cap, a call reads as before function bodies were read: it runs.

        Its body's computed command name is unread (K3), and an unread command runs.
        """
        from dsp_route.outward import line_state  # the hook imports it lazily (TID253)

        past = line_state(PAST_CAP_HEAD + PAST_CAP_CALL)
        self.ok("past the cap: unread", past is not None and past.kind == "K3", past)
        _ = self.hook("silent", _bash(PAST_CAP_HEAD + PAST_CAP_CALL))
        below = line_state(PAST_CAP_CALL)
        self.ok("below it: held", below is not None and below.kind == "O1", below)

    def test_cap_per_reading(self) -> None:
        """Each reading gets the whole cap: FILL_MAX readings on, a row still holds."""
        from dsp_route.outward import line_state  # the hook imports it lazily (TID253)

        found = [line_state(PA3_ROWS[0]) for _ in range(argflow.FILL_MAX + 10)]
        late = [n for n, held in enumerate(found) if held is None or held.kind != "O1"]
        print(f"{len(found)} readings")  # noqa: T201
        self.ok("every reading O1", found and not late, late[:3])

    def test_proof_time(self) -> None:
        """A wide fan-out of proofs reads within 3x its reading without them."""
        from dsp_route.outward import line_state  # the hook imports it lazily (TID253)

        line = PROOF_FAN + "\ngh pr merge 1"

        def cpu() -> float:
            """CPU seconds of one fresh reading of the line; its merge holds."""
            test_shell_cmd.clear_caches()
            start = time.process_time()
            held = line_state(line)
            took = time.process_time() - start
            self.ok("the merge holds", held is not None, held)
            return took

        def executable(*_: object) -> bool:
            """No proof: the reading before function arguments were proved data."""
            return True

        base, took = self.fastest(cpu, "runs_argument", executable)
        print(f"base {base:.3f}s, proofs capped {took:.3f}s")  # noqa: T201
        self.ok("base measured", base > 0, base)
        self.ok("within 3x the base", took <= 3 * base, (took, base))

    def test_past_proof_cap(self) -> None:
        """Past the proof cap, a word given to a function stays executable: it holds."""
        define, call = D_ROWS["D-a1"]
        self.ok("alone: runs", _ran(f"{define}\n{call}"))
        self.ok("past the cap: held", not _ran(f"{PROOF_FAN}\n{define}\n{call}"))
