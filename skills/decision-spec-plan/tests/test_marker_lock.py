# SPDX-License-Identifier: MIT
"""The route marker's lock: every marker write is one locked read-modify-write.

A re-activation and the hook's answer tally each read the marker, change it and write
it back; unlocked, each overwrote what the other had just written.
"""

import ast
import json
import subprocess
from typing import ClassVar, cast

import support
from support import RS, SCRIPTS, jline
from test_gate_rulings import ended, typed

TIMES = 40  # activations and answers in the race, each
SID = (
    "3e4f5a6b-7c8d-4e9f-8a0b-1c2d3e4f5a6b"  # a UUID: only such a session's words count
)

# Run in the sandbox: argv[2] names the mode.
#   activate <n> <plan> <repo>         activate() of phase 1 n times
#   grant <n> <plan> <repo>            activate() with --grant push@feat-<i>, i < n
#   took <n> <marker> <event> <pause>  inject.took(event) n times, pause s apart
#   refuse 0 <marker>                  update_marker with a change that refuses (2)
PROBE = """import contextlib, io, json, pathlib, sys, time
sys.path.insert(0, sys.argv[1])
from dsp_route import activate, common, inject
mode, n = sys.argv[2], int(sys.argv[3])
if mode == "activate":
    a = common.parser().parse_args(
        [sys.argv[4], "--phase", "1", "--repo", sys.argv[5], "--activate"],
        namespace=common.RouteArgs(),
    )
    for _ in range(n):
        with contextlib.redirect_stdout(io.StringIO()):
            activate.activate(a, "main")
elif mode == "grant":
    for i in range(n):
        a = common.parser().parse_args(
            [sys.argv[4], "--phase", "1", "--repo", sys.argv[5], "--activate",
             "--grant", "outward", f"push@feat-{i}",
             "--quote", f"you can push feat-{i}"],
            namespace=common.RouteArgs(),
        )
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = activate.activate(a, "main")
        if code == 2:
            sys.exit(out.getvalue())
elif mode == "took":
    entry = {"marker": sys.argv[4]}
    event = json.loads(sys.argv[5])
    for _ in range(n):
        inject.took(event, entry)
        time.sleep(float(sys.argv[6]))
else:
    print(common.update_marker(pathlib.Path(sys.argv[4]), lambda m: 2))
"""

# (file, enclosing function, first argument) of each write_atomic that writes no
# marker: a registry entry, the gate's entry; "*" matches any
ALLOWED = {
    ("activate.py", "_register", "entry_path"),
    ("inject.py", "skill_changes", "entry_path"),
    ("gate_only.py", "gate_only", "entry"),
    ("rounds.py", "*", "*"),
}
LOCKED = {"update_marker", "save_budget"}


def answered() -> dict[str, object]:
    """An AskUserQuestion PostToolUse whose one answer took the recommended option."""
    return {
        "hook_event_name": "PostToolUse",
        "session_id": "s1",
        "tool_name": "AskUserQuestion",
        "tool_input": {
            "questions": [
                {
                    "question": "Q?",
                    "options": [{"label": "Keep it (Recommended)"}, {"label": "Drop"}],
                }
            ]
        },
        "tool_response": {"answers": {"Q?": "Keep it (Recommended)"}},
    }


def write_sites() -> list[tuple[str, int, str, str]]:
    """Every write_atomic call under scripts: (file, line, function, first argument)."""
    sites: list[tuple[str, int, str, str]] = []
    for path in sorted(SCRIPTS.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for fn in ast.walk(tree):
            if not isinstance(fn, ast.FunctionDef):
                continue
            for node in ast.walk(fn):
                if not isinstance(node, ast.Call):
                    continue
                f = node.func
                name = f.id if isinstance(f, ast.Name) else getattr(f, "attr", "")
                if name != "write_atomic" or not node.args:
                    continue
                first = node.args[0]
                arg = first.id if isinstance(first, ast.Name) else ast.unparse(first)
                sites.append((path.name, node.lineno, fn.name, arg))
    # a call in a nested function is found under each enclosing one: keep the innermost
    inner: dict[tuple[str, int], tuple[str, int, str, str]] = {}
    for s in sites:
        inner[s[0], s[1]] = s
    return sorted(inner.values())


class MarkerRace(support.Route):
    """Re-activations and the answer tally on one marker at once."""

    def test_no_lost_write(self) -> None:
        """AC-P14-2-1: 40 activations beside 40 tallied answers keep all 40 answers."""
        before = len(self.marker().get("asks", []))
        mk = self.MK(self.R)
        env = {**self.env, "CLAUDE_CODE_SESSION_ID": "s1"}
        run = [support.PY, "-c", PROBE, SCRIPTS]
        a = subprocess.Popen(
            [*run, "activate", str(TIMES), self.P, self.R],
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
        )
        b = subprocess.Popen(
            [*run, "took", str(TIMES), mk, jline(answered()), "0.005"],
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
        )
        _, a_err = a.communicate(timeout=300)
        _, b_err = b.communicate(timeout=300)
        asks = len(self.marker().get("asks", [])) - before
        self.ok(
            f"{TIMES} activations beside {TIMES} answers: {asks} answers tallied",
            (a.returncode, b.returncode, asks) == (0, 0, TIMES),
            (a.returncode, a_err, b.returncode, b_err),
        )

    def test_no_lost_grant(self) -> None:
        """AC-P14-2-1: 40 recorded grants beside 40 tallied answers keep every one."""
        _ = self.git("-C", self.R, "remote", "add", "origin", "https://example.net/o/r")
        prompts = [typed(-50, f"you can push feat-{i}") for i in range(TIMES)]
        lead = self.HOME / ".claude/projects/p" / f"{SID}.jsonl"
        _ = self.write(lead, "\n".join([ended(-100), *prompts]) + "\n")
        before = len(self.marker().get("asks", []))
        mk = self.MK(self.R)
        data = cast("dict[str, object]", json.loads(mk.read_text()))
        data["run_at"] = 0  # the prompts below fall in the run
        _ = mk.write_text(json.dumps(data))
        env = {**self.env, "CLAUDE_CODE_SESSION_ID": SID}
        run = [support.PY, "-c", PROBE, SCRIPTS]
        a = subprocess.Popen(
            [*run, "grant", str(TIMES), self.P, self.R],
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
        )
        b = subprocess.Popen(
            [*run, "took", str(TIMES), mk, jline(answered()), "0.005"],
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
        )
        _, a_err = a.communicate(timeout=300)
        _, b_err = b.communicate(timeout=300)
        m = cast("dict[str, list[dict[str, object]]]", json.loads(mk.read_text()))
        asks = len(m.get("asks", [])) - before
        refs = {g.get("ref") for g in m.get("grants", [])}
        self.ok(
            f"{TIMES} grants beside {TIMES} answers: {len(refs)} kept, {asks} tallied",
            (a.returncode, b.returncode, asks) == (0, 0, TIMES)
            and refs == {f"feat-{i}" for i in range(TIMES)},
            (a.returncode, a_err, b.returncode, b_err),
        )


class EveryWrite(support.Sandbox):
    """No marker write outside the lock."""

    def test_every_write_classified(self) -> None:
        """AC-P14-2-2: each write_atomic is under the lock or writes no marker."""
        sites = write_sites()
        locked = [s for s in sites if s[0] == "common.py" and s[2] in LOCKED]
        allowed = [
            s
            for s in sites
            if (s[0], s[2], s[3]) in ALLOWED or (s[0], "*", "*") in ALLOWED
        ]
        rest = [s for s in sites if s not in locked and s not in allowed]
        self.ok(
            f"write_atomic sites: {len(sites)} ({len(locked)} marker, "
            f"{len(allowed)} allowlisted); unclassified: "
            + (", ".join(f"{f}:{n} ({fn})" for f, n, fn, _ in rest) or "none"),
            sites and not rest,
            sites,
        )


class NoResurrection(support.Route):
    """An ended route's marker stays gone; a refused change writes nothing."""

    activate: ClassVar[bool] = False

    def probe(self, *argv: object) -> support.Result:
        """PROBE run with argv in the sandbox."""
        return self.run_([support.PY, "-c", PROBE, SCRIPTS, *argv], merge=True)

    def test_refused_change_writes_nothing(self) -> None:
        """AC-P14-2-3: a refusing change leaves the marker's bytes as they were."""
        _ = self.activate_route(session="s1")
        git = self.R / ".git"
        before = support.snapshot(git)
        r = self.probe("refuse", 0, self.MK(self.R))
        self.ok(
            "update_marker with a change returning 2: rc 2, the git dir unchanged",
            r.out == "2" and support.snapshot(git) == before,
            r.out,
        )

    def test_ended_route_not_remade(self) -> None:
        """AC-P14-2-3: a tallied answer after --end makes no marker."""
        _ = self.activate_route(session="s1")
        mk = self.MK(self.R)
        end = self.py(RS, self.P, "--phase", "1", "--repo", self.R, "--end", merge=True)
        r = self.probe("took", 1, mk, jline(answered()), "0")
        self.ok(
            "after --end, an answer's tally leaves no marker",
            end.code == 0 and r.out == "" and not mk.exists(),
            (end.out, r.out),
        )
