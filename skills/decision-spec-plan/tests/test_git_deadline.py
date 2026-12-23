# SPDX-License-Identifier: MIT
"""`common.git` under a deadline: a block of git calls bounded in wall time.

The deadline is absolute for its block, raises before a spawn once passed, turns a git
that outlives it into `GitDeadlineError`, and is local to its thread. Unset, git runs
as before, stdin included.
"""

import ast
import contextlib
import io
import json
import os
import re
import shutil
import sys
import tempfile
import threading
import time
import unittest
from collections.abc import Mapping
from pathlib import Path
from typing import ClassVar
from unittest import mock

from typing_extensions import override

import support
from dsp_route import common, transcript
from support import Result, grep

MAX_SPAWNS = 3  # 0.5 s at 0.2 s per git: two finish, the third is killed
WALL_MAX_S = 1.5  # a 0.2 s deadline on a 2 s git
SLOW_CALLS = 3  # the calls the thread with the long deadline makes

DEADLINE = 0.5  # the hook deadline the guard rows run under
SLEEP = 3  # the seconds the sleeping git waits before it runs
FAST = 2  # the seconds a held run may take past the deadline, at least
CALIBRATED = 20  # the bound's multiple of a guard run on a fast git, timed just before
BASH_ROWS = 6
SAFETY_ROWS = 6  # the --hook rows run in process
SLEEPING_ROWS = 4  # the --hook rows run on the sleeping git
HELD = 2  # the exit code of a held Bash call
TIMED_OUT = r"git [^\n]+: (?:deadline passed|stopped at the deadline)"
TD1 = (
    "[push_guard] {e} — git took longer than {n} s while a decision-spec-plan route "
    "is active, so this command's pushes could not be checked — BLOCKED. Run it "
    "again; if git stays slow, find what holds it (a lock, a slow PATH entry) first."
)
TD2 = (
    "[push_guard] pre-push: {e} — git took longer than {n} s, so this push could not "
    "be checked — BLOCKED. Push again; if git stays slow, find what holds it first."
)
# a test-only entry point: the guard (argv[1]) run under the deadline in DEADLINE, with
# DEADLINE_PATH, when set, put first on PATH; product code holds no override
RUNNER = (
    "import os, runpy, sys\n"
    f"sys.path.insert(0, {str(support.SCRIPTS)!r})\n"
    "from dsp_route import common\n"
    "common.HOOK_GIT_SECONDS = float(os.environ['DEADLINE'])\n"
    "if os.environ.get('DEADLINE_PATH'):\n"
    "    os.environ['PATH'] = os.environ['DEADLINE_PATH'] + os.pathsep + "
    "os.environ['PATH']\n"
    "sys.argv = sys.argv[1:]\n"
    "runpy.run_path(sys.argv[0], run_name='__main__')\n"
)


def spawns(log: Path) -> int:
    """The number of git spawns the shim logged."""
    return len(log.read_text().splitlines()) if log.exists() else 0


class GitDeadlineAPI(support.Sandbox):
    """`git_deadline`, `GIT_DEADLINE` and `GitDeadlineError`, run in process."""

    @override
    @classmethod
    def setUpClass(cls) -> None:
        """A repository with one commit."""
        super().setUpClass()
        cls.R: Path = cls.init_repo(cls.T / "r")
        cls.SHA: str = cls.rev(cls.R)

    def head(self) -> tuple[int, str]:
        """`git rev-parse HEAD` in R, through `common.git`."""
        return common.git(self.R, "rev-parse", "HEAD")

    def test_unset_runs_as_before(self) -> None:
        """No deadline: git answers, and stdin reaches it with or without one."""
        got = self.head()
        self.ok(
            "unset: git runs and no deadline is set",
            got == (0, self.SHA) and common.GIT_DEADLINE.get() is None,
            got,
        )
        args = ("cat-file", "--batch-check=%(objectname)")
        unset = common.git(self.R, *args, stdin="HEAD\n")
        with common.git_deadline(30):
            inside = common.git(self.R, *args, stdin="HEAD\n")
        self.ok(
            "stdin reaches git, unset and under a deadline",
            unset == (0, self.SHA) and inside == (0, self.SHA),
            f"{unset} {inside}",
        )

    def test_passed_deadline_spawns_nothing(self) -> None:
        """A block's calls stop at its deadline; a call past it spawns no git."""
        env, log = self.git_shim(self.T / "slow", sleep=0.2)
        raised = again = False
        with mock.patch.dict(os.environ, env), common.git_deadline(0.5):
            for _ in range(20):
                try:
                    _ = self.head()
                except common.GitDeadlineError:
                    raised = True
                    break
            n = spawns(log)
            try:
                _ = self.head()
            except common.GitDeadlineError:
                again = True
            extra = spawns(log) - n
        self.ok(
            f"deadline 0.5 s at 0.2 s per git: {n} spawns, then GitDeadlineError",
            raised and 0 < n <= MAX_SPAWNS,
            log.read_text() if log.exists() else "no log",
        )
        self.ok(
            f"a call past the deadline raises and adds {extra} spawns",
            again and extra == 0,
        )

    def test_timeout_becomes_gitdeadline(self) -> None:
        """A git that outlives the deadline is stopped, raised as GitDeadlineError."""
        env, log = self.git_shim(self.T / "slower", sleep=2)
        err: BaseException | None = None
        start = time.monotonic()
        with mock.patch.dict(os.environ, env), common.git_deadline(0.2):
            try:
                _ = self.head()
            except common.GitDeadlineError as e:
                err = e
        wall = time.monotonic() - start
        self.ok(
            f"a 2 s git under a 0.2 s deadline: GitDeadlineError after {wall:.2f} s, "
            f"{spawns(log)} spawns",
            isinstance(err, TimeoutError) and wall < WALL_MAX_S and spawns(log) > 0,
            repr(err),
        )

    def test_reset_and_threads(self) -> None:
        """The deadline ends with its block and stays in its own thread."""
        with common.git_deadline(30):
            pass
        self.ok(
            "after the block: no deadline, git runs",
            common.GIT_DEADLINE.get() is None and self.head() == (0, self.SHA),
        )
        env, _log = self.git_shim(self.T / "threads", sleep=0.2)
        short: list[str] = []
        long: list[str] = []
        seen: list[float | None] = []

        def run(seconds: float, calls: int, out: list[str]) -> None:
            with common.git_deadline(seconds):
                for _ in range(calls):
                    try:
                        out.append(self.head()[1])
                    except common.GitDeadlineError:
                        out.append("deadline")
                        return

        with mock.patch.dict(os.environ, env):
            threads = [
                threading.Thread(target=run, args=(0.3, 10, short)),
                threading.Thread(target=run, args=(30, SLOW_CALLS, long)),
            ]
            for t in threads:
                t.start()
            with common.git_deadline(0.01):
                third = threading.Thread(
                    target=lambda: seen.append(common.GIT_DEADLINE.get())
                )
                third.start()
                third.join()
            for t in threads:
                t.join()
        self.ok(
            f"threads: the 0.3 s one ends at GitDeadlineError after {len(short) - 1} "
            f"calls, the 30 s one makes all {len(long)}",
            short[-1:] == ["deadline"] and long == [self.SHA] * SLOW_CALLS,
            f"{short} {long}",
        )
        self.ok(
            "a thread started inside a block has no deadline",
            seen == [None],
            seen,
        )


def blocked(text: str, template: str) -> bool:
    """Whether text is template's hold at DEADLINE: `{n}` the bound, `{e}` the error."""
    rx = re.escape(template.format(e="@E@", n=f"{DEADLINE:g}"))
    return bool(re.fullmatch(rx.replace("@E@", TIMED_OUT), text.strip()))


def deadline_calls(path: Path) -> tuple[list[str], int, int]:
    """In path's code: each `git_deadline(` argument, `timeout=` and `subprocess.run`.

    The arguments as source text, then the counts of the other two.
    """
    tree = ast.parse(path.read_text())
    calls = [c for c in ast.walk(tree) if isinstance(c, ast.Call)]

    def named(c: ast.Call, name: str) -> bool:
        f = c.func
        return (isinstance(f, ast.Name) and f.id == name) or (
            isinstance(f, ast.Attribute) and f.attr == name
        )

    args = [
        ", ".join(ast.unparse(a) for a in c.args)
        for c in calls
        if named(c, "git_deadline")
    ]
    timeouts = sum(kw.arg == "timeout" for c in calls for kw in c.keywords)
    runs = sum(
        isinstance(c.func, ast.Attribute)
        and c.func.attr == "run"
        and isinstance(c.func.value, ast.Name)
        and c.func.value.id == "subprocess"
        for c in calls
    )
    return args, timeouts, runs


class GuardDeadline(support.Route):
    """AC-P13-2-10: push_guard.py's git calls share one deadline; past it a push holds.

    Run through RUNNER, which sets `common.HOOK_GIT_SECONDS` to DEADLINE before the
    guard runs, with a git that sleeps SLEEP seconds first on PATH.
    """

    # the per-repository shim: the leg where git itself runs the guard
    no_hooks: ClassVar[bool] = False

    @override
    @classmethod
    def setUpClass(cls) -> None:
        """The runner, the sleeping git, a script that runs an alias, a bare origin."""
        super().setUpClass()
        cls.runner: Path = cls.write(cls.T / "deadline_run.py", RUNNER)
        cls.slow: dict[str, str] = cls.git_shim(cls.T / "slow", sleep=SLEEP)[0]
        cls.slow_dir: Path = cls.T / "slow"
        _ = cls.write(cls.R / "x.sh", "git sv origin main\n")
        cls.chmod_x(cls.R / "x.sh")
        cls.bare: Path = cls.T / "gd.git"
        _ = cls.git("init", "-q", "--bare", cls.bare)

    def run_guard(
        self, command: str, env: Mapping[str, str] | None = None
    ) -> tuple[float, Result]:
        """The seconds the Bash hook takes on command from R, and its run, env added."""
        event = {"tool_input": {"command": command}, "cwd": str(self.R)}
        start = time.monotonic()
        r = self.run_(
            [support.PY, self.runner, support.GUARD],
            input=json.dumps(event),
            env={"DEADLINE": f"{DEADLINE}", **(env or {})},
            merge=True,
        )
        return time.monotonic() - start, r

    def bound(self) -> float:
        """DEADLINE plus FAST, or CALIBRATED times a guard run on a fast git if more."""
        calibration, _ = self.run_guard("ls")
        return DEADLINE + max(FAST, CALIBRATED * calibration)

    def test_bash_hook(self) -> None:
        """Past the deadline a route blocks a spelled push; any other passes."""
        bound = self.bound()
        home = self.T / "no-route"
        home.mkdir(exist_ok=True)
        rows: list[tuple[str, str, dict[str, str], int]] = [
            ("route: a push after git sv", "git sv; git push origin main", {}, HELD),
            ("route: a quoted value", "git -c a.b='c d' push origin main", {}, HELD),
            ("route: a split word", 'git \\\n pu"sh" origin main', {}, HELD),
            ("route: git sv origin main", "git sv origin main", {}, 0),
            ("route: ./x.sh runs git sv", "./x.sh", {}, 0),
            ("no route: git sv && ls", "git sv && ls", {"HOME": str(home)}, 0),
        ]
        for name, command, env, want in rows:
            took, r = self.run_guard(command, {**self.slow, **env})
            held = blocked(r.out, TD1) if want else not r.out
            self.ok(
                f"{name}: exit {r.code} in {took:.1f} s (< {bound:.1f})",
                r.code == want and held and took < bound,
                r.out[:600],
            )
        self.ok(f"{len(rows)} Bash rows", len(rows) == BASH_ROWS)

    def test_pre_push(self) -> None:
        """`--pre-push` holds at the deadline; git running the shim keeps the ref."""
        bound = self.bound()
        sha = self.rev(self.R)
        start = time.monotonic()
        r = self.run_(
            [support.PY, self.runner, support.GUARD, "--pre-push", "origin"],
            input=f"refs/heads/main {sha} refs/heads/main {'0' * 40}\n",
            env={
                "DEADLINE": f"{DEADLINE}",
                "CLAUDE_CODE_SESSION_ID": "s1",
                **self.slow,
            },
            cwd=self.R,
            merge=True,
        )
        took = time.monotonic() - start
        self.ok(
            f"--pre-push: exit {r.code} in {took:.1f} s (< {bound:.1f})",
            r.code == 1 and blocked(r.out, TD2) and took < bound,
            r.out[:600],
        )
        shim = self.R / ".git/hooks/pre-push"
        self.ok("R has the per-repository shim", shim.is_file(), shim)
        fake = self.write(
            self.T / "py/python3",
            f'#!/bin/sh\nexec {support.PY} {self.runner} "$@"\n',
        )
        self.chmod_x(fake)
        real = shutil.which("git", path=self.env["PATH"]) or "git"
        r = self.run_(
            [real, "-C", self.R, "push", "-q", self.bare, "main"],
            env={
                "PATH": f"{fake.parent}{os.pathsep}{self.slow['PATH']}",
                "DEADLINE": f"{DEADLINE}",
                # git puts its exec-path first on a hook's PATH: the runner puts the
                # sleeping git back in front of it
                "DEADLINE_PATH": str(self.slow_dir),
                "CLAUDECODE": "1",
                "CLAUDE_CODE_SESSION_ID": "s1",
            },
            merge=True,
        )
        ref = self.git(
            "-C",
            self.bare,
            "rev-parse",
            "-q",
            "--verify",
            "refs/heads/main",
            check=False,
        )
        self.ok(
            f"git's shim: push exit {r.code}, the bare ref unchanged",
            r.code != 0 and ref.code != 0 and grep(r.out, "pre-push: git ", F=True),
            r.out[:600],
        )


class OneDeadline(support.Route):
    """AC-P13-2-12: one constant bounds the guard's git calls, read as a run starts."""

    def test_push_guard_half(self) -> None:
        """A patched HOOK_GIT_SECONDS bounds `_bash_hook`; the guard has no other."""
        import push_guard

        env, _log = self.git_shim(self.T / "slow", sleep=SLEEP)
        event = {
            "tool_input": {"command": "git sv; git push origin main"},
            "cwd": str(self.R),
            "session_id": "s1",
        }
        err = io.StringIO()
        push_guard.builtins.cache_clear()
        push_guard.alias.cache_clear()
        start = time.monotonic()
        with (
            mock.patch.object(common, "HOOK_GIT_SECONDS", DEADLINE),
            mock.patch.object(sys, "stdin", io.StringIO(json.dumps(event))),
            mock.patch.dict(os.environ, {**self.env, **env}),
            mock.patch.object(push_guard, "REGISTRY", self.HOME / ".claude/dsp-routes"),
            contextlib.redirect_stderr(err),
        ):
            code = push_guard._bash_hook()  # noqa: SLF001  # pyright: ignore[reportPrivateUsage]
        took = time.monotonic() - start
        push_guard.builtins.cache_clear()
        push_guard.alias.cache_clear()
        self.ok(
            f"in process: _bash_hook exit {code} in {took:.1f} s (< {DEADLINE + FAST})",
            code == HELD and blocked(err.getvalue(), TD1) and took < DEADLINE + FAST,
            err.getvalue()[:600],
        )
        args, timeouts, runs = deadline_calls(support.GUARD)
        self.ok(
            f"push_guard.py: {len(args)} git_deadline calls, each on HOOK_GIT_SECONDS",
            args and set(args) == {"common.HOOK_GIT_SECONDS"},
            args,
        )
        self.ok(
            f"push_guard.py: {timeouts} timeout= keywords, {runs} subprocess.run calls",
            timeouts == 0 and runs == 0,
        )

    def test_hook_half(self) -> None:
        """A patched HOOK_GIT_SECONDS bounds `hook()`'s git calls at its value."""
        from dsp_route import gate_log  # imported lazily by the hook (TID253)

        env, _log = self.git_shim(self.T / "slow-hook", sleep=SLEEP)

        def slow(_event: object) -> str | None:
            """A gate-log check whose git outlives the deadline."""
            _ = common.git(self.R, "status")
            return None

        for seconds in (DEADLINE, 2 * DEADLINE):
            event = lead_event("PreToolUse", "ls")
            with mock.patch.dict(os.environ, {**self.env, **env}):
                code, out, took = in_process(
                    self.T, event, (gate_log, "gate_log_edit", slow), seconds
                )
            self.ok(
                f"hook() at {seconds:g} s: exit {code}, the deny in {took:.1f} s",
                code == 0
                and support.hook_matches(rf"deny:within {seconds:g} s\)(.|\n)*F97", out)
                and seconds <= took < seconds + FAST,
                out[:600],
            )


# Each check `hook.py` runs through `failed_closed(`: a deadline holds the call.
SAFETY: dict[str, str] = {
    "review_post": "a review comment posts with its document unchecked (F104)",
    "review_hold": "a review comment posts with its document unchecked (F104)",
    "unrecorded_review": "a review posts with no document behind it (F104)",
    "gate_log_edit": "a hand-written gate log passes as the gate's (F97)",
}
# Each check it runs through `checked(`: a deadline passes the call, as any failure.
DISCIPLINE: dict[str, str] = {
    "outward": "it holds only what it read as outward; a push is the pre-push hook's",
    "_granted": "it only lifts an ask: cut short, the call is asked as before",
    "marker_write": "it catches an agent's mistake, as the outward check (Msg37)",
    "gate_state_write": "it catches a gate turned off by mistake, as marker_write",
    "agent_pre": "its hunt- branch refuses inside hunter_pre; exec- is discipline",
    "dead_recipient": "a message to an ended agent is only named",
    "stale_seat": "a resumed review seat costs tokens, never publishes",
    "s_harvester": "rung S's own harvest is the route's discipline",
    "ledger_hold": "the budget hold is the route's discipline",
    "asks_hold": "the ask list is the route's discipline",
    "gate_dispatch": "a gate dispatch hold is the route's discipline",
    "bwrap": "it only says whether bubblewrap runs",
    "edit_hold": "the lead's third file is the route's discipline",
    "record_edit": "it only counts the lead's files",
    "took": "it only tallies answers",
    "record": "it only records the event for the monitor",
    "sweep": "it only prunes the monitor's log",
    "handed_hold": "a handed command is the route's discipline",
    "keep": "it only adds compaction instructions",
    "record_ask": "it only numbers a user message",
    "unloaded": "it only names the unloaded skill",
    "returned_recipient": "it only names a message to a group that returned",
    "_effort": "a dispatch's effort is only named, never held",
    "round_hold": "a review round past the cap costs tokens, never publishes",
    "_record_round": "it only records an allowed review dispatch",
    "setup": "it only names a setup step the lead runs itself",
    "wait_line": "it only says what to do while the lead's own job runs",
    "reattach": "it only re-attaches a resumed lead's route",
    "after_end": "it only guides the lead after the route ended",
}
HUNTER = "ahunt-x-0123456789abcdef"
EXECUTOR = "aexec-x-0123456789abcdef"


def lead_event(name: str, command: str, **extra: str) -> dict[str, object]:
    """Session s1's hook event name of a Bash command, extra keys added."""
    return {
        "session_id": "s1",
        "hook_event_name": name,
        "tool_name": "Bash",
        "tool_input": {"command": command},
        "cwd": tempfile.gettempdir(),
        **extra,
    }


def in_process(
    root: Path,
    event: Mapping[str, object],
    patch: tuple[object, str, object],
    seconds: float = DEADLINE,
) -> tuple[int, str, float]:
    """`hook.hook()` on event under seconds, a registered empty entry, patch applied.

    patch: (module, name, side effect). Its exit code, stdout and seconds taken.
    """
    from dsp_route import hook, switch  # imported lazily (TID253)

    registry = root / "in-process"
    registry.mkdir(exist_ok=True)
    _ = (registry / "s1.json").write_text("{}")
    module, name, effect = patch
    out = io.StringIO()
    start = time.monotonic()
    with (
        mock.patch.dict(os.environ, {switch.NAME: "0"}),
        mock.patch.object(hook, "REGISTRY", registry),
        mock.patch.object(transcript, "PROJECTS", root / "no-projects"),
        mock.patch.object(common, "HOOK_GIT_SECONDS", seconds),
        mock.patch.object(module, name, side_effect=effect),
        mock.patch("sys.stdin", io.StringIO(json.dumps(event))),
        contextlib.redirect_stdout(out),
    ):
        code = hook.hook()
    return code, out.getvalue(), time.monotonic() - start


def check_callers(path: Path) -> list[tuple[str, str]]:
    """Each `checked(` or `failed_closed(` call in path: the helper, the check."""
    calls: list[tuple[str, str]] = []
    for c in ast.walk(ast.parse(path.read_text())):
        if not isinstance(c, ast.Call) or not c.args:
            continue
        f = c.func
        helper = f.id if isinstance(f, ast.Name) else getattr(f, "attr", "")
        if helper in ("checked", "failed_closed"):
            calls.append((helper, ast.unparse(c.args[0])))
    return calls


class HookDeadline(support.Route):
    """AC-P13-2-11: `--hook` at the deadline: safety checks hold, discipline passes."""

    @override
    @classmethod
    def setUpClass(cls) -> None:
        """A review of main..mr recorded in phase 1's index, its Coverage short."""
        super().setUpClass()
        _ = cls.git("-C", cls.R, "checkout", "-q", "-b", "mr")
        _ = cls.write(cls.R / "src/app.py", "x\n")
        _ = cls.git("-C", cls.R, "add", "src/app.py")
        _ = cls.git("-C", cls.R, "commit", "-q", "-m", "change")
        head = cls.rev(cls.R)
        _ = cls.git("-C", cls.R, "checkout", "-q", "main")
        text = support.decision_index("| S1 | **x** | U2 |").replace(
            "# Phase 1\n", f"# Phase 1\n> **Review**: `{cls.MAIN}..{head}` — an MR\n"
        )
        index = cls.P / "decisions/phase1/00-index.md"
        _ = cls.write(index, text + "\n## Coverage\n| File | Read |\n|---|---|\n")
        cls.runner: Path = cls.write(cls.T / "deadline_run.py", RUNNER)
        cls.slow: dict[str, str] = cls.git_shim(cls.T / "slow", sleep=SLEEP)[0]
        for agent in (HUNTER, EXECUTOR):
            _ = cls.write(cls.T / f"agent-{agent}.jsonl", "")

    def run_hook(
        self, event: Mapping[str, object], env: Mapping[str, str]
    ) -> tuple[float, Result]:
        """The seconds RUNNER's `route_state.py --hook` takes on event, and its run."""
        start = time.monotonic()
        r = self.run_(
            [support.PY, self.runner, support.RS, "--hook"],
            input=json.dumps(event) + "\n",
            env={"DEADLINE": f"{DEADLINE}", **env},
            merge=True,
        )
        return time.monotonic() - start, r

    def test_callers_classed(self) -> None:
        """Every check hook.py runs is in one table, through that table's helper."""
        calls = check_callers(support.SCRIPTS / "dsp_route/hook.py")
        self.ok(f"hook.py: {len(calls)} checked/failed_closed calls", calls)
        for helper, name in calls:
            want = (
                "failed_closed"
                if name in SAFETY
                else "checked"
                if name in DISCIPLINE
                else "a table"
            )
            self.ok(f"{name} runs through {want}", helper == want, helper)

    def test_safety_in_process(self) -> None:
        """A check raising the deadline: outward and marker pass, F97 and hunt deny."""
        from dsp_route import agent, gate_log, holds, outward  # lazily (TID253)

        late = common.GitDeadlineError("git x: stopped at the deadline")
        td3 = rf"git did not finish within {DEADLINE:g} s"
        hunter = lead_event(
            "PreToolUse",
            "ls",
            agent_id=HUNTER,
            transcript_path=str(self.T / f"agent-{HUNTER}.jsonl"),
        )
        rows = [
            # the outward check holds only what it read: a check cut short passes
            ("outward, lead", lead_event("PreToolUse", "gh pr merge 5"), outward,
             "outward", "silent"),
            ("outward, agent", lead_event("PreToolUse", "gh pr merge 5", agent_id="a1"),
             outward, "outward", "silent"),
            # the marker check catches an agent's mistake: cut short, it passes too
            ("marker_write, agent", lead_event("PreToolUse", "ls", agent_id="a1"),
             holds, "marker_write", "silent"),
            ("gate_log_edit", lead_event("PreToolUse", "ls"), gate_log, "gate_log_edit",
             (rf"deny:this call may write a gate log, and its check did not finish "
              rf"\({td3}\)(.|\n)*F97")),
            ("hunt_hold, a hunt- agent", hunter, agent, "hunt_hold",
             r"deny:the read-only boundary could not be set up"),
            # the post's own reader timed out: the command stands for the post
            ("review_post", lead_event("PreToolUse", "gh  pr comment 5 -b ok"), outward,
             "review_post",
             (r"deny:\(hook\): `gh pr comment 5 -b ok` posts a review comment; its "
              rf"check did not finish \({td3}\)")),
        ]  # fmt: skip
        for name, event, module, attr, want in rows:
            code, out, took = in_process(self.T, event, (module, attr, late))
            self.ok(
                f"{name}: exit {code}, {want.split(':')[0]} in {took:.1f} s",
                code == 0
                and support.hook_matches(want, out)
                and took < DEADLINE + FAST,
                out[:600],
            )
        self.ok(f"{len(rows)} in-process rows", len(rows) == SAFETY_ROWS)

    def test_sleeping_git(self) -> None:
        """A review post holds at the deadline; a lead's report and an exec- pass."""
        calibration, _ = self.run_hook(lead_event("PreToolUse", "ls"), {})
        bound = DEADLINE + max(FAST, CALIBRATED * calibration)
        post = "gh pr comment 5 -b ok"
        td4 = (
            rf"deny:`{post}` posts a review comment; its check did not finish \(git "
            rf"did not finish within {DEADLINE:g} s\), so it cannot pass the post — "
            r"retry it \(F104\)\.$"
        )
        executor = {
            "agent_id": EXECUTOR,
            "transcript_path": str(self.T / f"agent-{EXECUTOR}.jsonl"),
        }
        rows = [
            ("F104, lead", lead_event("PreToolUse", post), td4),
            ("F104, agent", lead_event("PreToolUse", post, agent_id="a1"), td4),
            ("lead PostToolUse", lead_event("PostToolUse", "ls"), ""),
            (
                "exec- agent's Bash",
                lead_event("PreToolUse", "git commit -q -m x", **executor),
                "",
            ),
        ]
        for name, event, want in rows:
            took, r = self.run_hook(event, self.slow)
            met = (
                support.hook_matches(want, r.out)
                if want
                else "permissionDecision" not in r.out
            )
            self.ok(
                f"{name}: exit {r.code} in {took:.1f} s (< {bound:.1f})",
                r.code == 0 and met and took < bound,
                r.out[:600],
            )
        self.ok(f"{len(rows)} sleeping-git rows", len(rows) == SLEEPING_ROWS)


if __name__ == "__main__":
    _ = unittest.main()
