# SPDX-License-Identifier: MIT
"""gate.py writes the log the push checks read.

The log holds sha and dirty before the run, the status after it.
"""

import contextlib
import fcntl
import io
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import time
import unittest
from collections.abc import Callable
from pathlib import Path
from typing import IO, ClassVar
from unittest import mock

from typing_extensions import override

import support
from support import grep, grep_file

GATE_STATUS = 3  # the status the first gate's command exits with
# the run's start, UTC, as gate.py writes it on the sha= line
STARTED = r"started=\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{6}Z"


def lines(path: Path) -> list[str]:
    """The file's lines, without the piece after its last newline."""
    return path.read_text().split("\n")[:-1]


class GateLog(support.Sandbox):
    """gate.py runs in repository R3, which has a bare origin."""

    no_hooks: ClassVar[bool] = False

    @override
    @classmethod
    def setUpClass(cls) -> None:
        """Create R3 with one commit, its planning dir P3 and its origin."""
        super().setUpClass()
        cls.R3: Path = cls.T / "r3"
        cls.P3: Path = cls.R3 / ".plan"
        _ = cls.git("init", "-q", "--bare", cls.T / "r3.git")
        _ = cls.git("init", "-q", "-b", "main", cls.R3)
        _ = cls.write(cls.R3 / "f", "a\n")
        _ = cls.git("-C", cls.R3, "add", "f")
        _ = cls.git("-C", cls.R3, "commit", "-q", "-m", "one")
        _ = cls.git("-C", cls.R3, "remote", "add", "origin", cls.T / "r3.git")

    def test_gate_log(self) -> None:
        """The log's lines, its name, a dirty tree and a missing command."""
        r3, p3 = self.R3, self.P3
        head = self.rev(r3)
        tree = self.git("-C", r3, "rev-parse", "HEAD^{tree}").strip()
        cmd = f"echo out; echo err >&2; exit {GATE_STATUS}"
        r = self.py("gate.py", p3, "g1", "--repo", r3, "--", cmd)
        log = p3 / "lanes/g1-gate.log"
        got = lines(log)
        self.ok(
            "gate.py: exits with the gate's status; sha, cmd, merged output and exit= "
            "in the "
            "log; output still printed",
            r.code == GATE_STATUS
            and re.fullmatch(f"sha={head} dirty=0 tree={tree} {STARTED}", got[0])
            and got[1] == f"cmd={cmd}"
            and grep_file(log, "err", x=True)
            and got[-1] == f"exit={GATE_STATUS}"
            and grep(r.out, "out", x=True),
            f"exit {r.code}, log: {log.read_text()}",
        )
        _ = self.py(
            "gate.py", p3, "g2", "--repo", r3, "--harness", "e2e", "--wt", "p1-01",
            "--", "printf", "a b",
        )  # fmt: skip
        log = p3 / "lanes/g2-e2e-gate.log"
        got = lines(log)
        self.ok(
            "gate.py --harness --wt: named log, harness line, argv command, "
            "exit= on its own line",
            re.fullmatch(f"sha={head} dirty=0 wt=p1-01 tree={tree} {STARTED}", got[0])
            and got[1:5]
            == [
                "harness=e2e",
                "cmd=printf 'a b'",
                "a b",
                "exit=0",
            ],
            log.read_text(),
        )
        _ = self.write(r3 / "f", "b\n", mode="a")
        r = self.py("gate.py", p3, "g3", "--repo", r3, "--", "true", merge=True)
        self.ok(
            "gate.py: a dirty tree is counted and warned about",
            grep_file(
                p3 / "lanes/g3-gate.log",
                f"^sha=.* dirty=1 tree=[0-9a-f]* {STARTED}$",
                E=True,
            )
            and grep(r.out, "gates no commit"),
            r.out,
        )
        _ = self.git("-C", r3, "checkout", "-q", "f")
        r = self.py("gate.py", p3, "g4", "--repo", r3)
        self.ok(
            "gate.py with no command: refused, no log",
            r.code != 0 and not (p3 / "lanes/g4-gate.log").exists(),
        )


class GateMachine(support.Sandbox):
    """gate.py keeps the machine the user's: half the cores, and a shared slot."""

    def test_half_the_cores(self) -> None:
        """The build tools' parallelism is half the cores unless the caller set it."""
        r, pd = self.T / "hc/r", self.T / "hc/pd"
        _ = self.init_repo(r)
        cmd = 'echo "jobs=$CARGO_BUILD_JOBS cmake=$CMAKE_BUILD_PARALLEL_LEVEL"'
        _ = self.py("gate.py", pd, "a", "--repo", r, "--", cmd)
        half = max(1, (os.cpu_count() or 2) // 2)
        self.ok(
            "gate.py: unset parallelism is half the cores",
            grep_file(pd / "lanes/a-gate.log", f"jobs={half} cmake={half}", x=True),
            (pd / "lanes/a-gate.log").read_text(),
        )
        env = {"CARGO_BUILD_JOBS": "3"}
        _ = self.py("gate.py", pd, "b", "--repo", r, "--", cmd, env=env)
        self.ok(
            "gate.py: a set value is kept",
            grep_file(pd / "lanes/b-gate.log", f"jobs=3 cmake={half}", x=True),
            (pd / "lanes/b-gate.log").read_text(),
        )
        _ = self.py("gate.py", pd, "c", "--repo", r, "--", "echo ni=$(ps -o ni= -p $$)")
        self.ok(
            "gate.py: the gate runs at nice 19",
            grep_file(pd / "lanes/c-gate.log", "ni= *19", x=True),
            (pd / "lanes/c-gate.log").read_text(),
        )

    def test_slot_held(self) -> None:
        """With every slot held, gate.py waits its time out, then runs anyway."""
        r, pd = self.T / "sl/r", self.T / "sl/pd"
        _ = self.init_repo(r)
        slots = self.HOME / ".claude/dsp-routes/gate-slots"
        slots.mkdir(parents=True, exist_ok=True)
        env = {"DSP_GATE_SLOTS": "1", "DSP_GATE_WAIT_MIN": "0"}
        free = self.py(
            "gate.py", pd, "a", "--repo", r, "--", "true", env=env, merge=True
        )
        with (slots / "0.lock").open("a") as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            busy = self.py(
                "gate.py", pd, "b", "--repo", r, "--", "true", env=env, merge=True
            )
        self.ok(
            "gate.py: a free slot runs without a word",
            free.code == 0 and "slot" not in free.out,
            free.out,
        )
        self.ok(
            "gate.py: a held slot past the wait runs anyway and says so",
            busy.code == 0
            and grep(busy.out, "no gate slot came free")
            and lines(pd / "lanes/b-gate.log")[-1] == "exit=0",
            busy.out,
        )


# gate.py run with module values set first: argv[1] is a JSON object of them
WRAPPER = """\
import json, sys
sys.path.insert(0, {scripts!r})
import gate
for k, v in json.loads(sys.argv[1]).items():
    setattr(gate, k, v)
sys.argv = ["gate.py", *sys.argv[2:]]
sys.exit(gate.main())
"""
WAIT_S = 10  # the longest a row waits for a line it expects


class GateRun(support.Sandbox):
    """gate.py started in the background through the wrapper, in repository r."""

    @override
    @classmethod
    def setUpClass(cls) -> None:
        """The wrapper, a repository, its planning dir and the slots dir."""
        super().setUpClass()
        cls.wrapper: Path = cls.write(
            cls.T / "gate_wrapper.py", WRAPPER.format(scripts=str(support.SCRIPTS))
        )
        cls.r: Path = cls.init_repo(cls.T / "gs/r")
        cls.pd: Path = cls.T / "gs/pd"
        cls.slots: Path = cls.HOME / ".claude/dsp-routes/gate-slots"

    @staticmethod
    def text(path: Path) -> str:
        """The file's text, "" while it does not exist."""
        try:
            return path.read_text()
        except FileNotFoundError:
            return ""

    def start(
        self,
        name: str,
        cmd: str,
        env: dict[str, str],
        values: dict[str, float] | None = None,
    ) -> tuple[subprocess.Popen[bytes], Path]:
        """Gate name of cmd started in the background; its process and stderr file.

        values: gate.py's module values set before it runs.
        """
        err = self.T / f"gs/{name}.err"
        settings = json.dumps({"POLL_S": 0.2, **(values or {})})
        with err.open("wb") as fh:
            proc = subprocess.Popen(
                [
                    support.PY, self.wrapper, settings,
                    self.pd, name, "--repo", self.r, "--", cmd,
                ],
                env={**self.env, "DSP_GATE_WAIT_MIN": "1", **env},
                stdout=subprocess.DEVNULL,
                stderr=fh,
            )  # fmt: skip
        self.addCleanup(proc.kill)
        return proc, err

    @staticmethod
    def wait_for(test: Callable[[], bool], secs: float = WAIT_S) -> bool:
        """Whether test came true within secs."""
        end = time.monotonic() + secs
        while time.monotonic() < end:
            if test():
                return True
            time.sleep(0.05)
        return test()


class GateSlots(GateRun):
    """AC-P14-4-24: half the cores, and a waiting gate names the logs holding slots."""

    @override
    def setUp(self) -> None:
        """Start each test with no lock file."""
        shutil.rmtree(self.slots, ignore_errors=True)
        self.slots.mkdir(parents=True)

    def hold(self, i: int, text: str = "") -> IO[str]:
        """Slot i's lock file, text written, held by the test until closed."""
        f = (self.slots / f"{i}.lock").open("a")
        self.addCleanup(f.close)
        _ = f.write(text)
        f.flush()
        fcntl.flock(f, fcntl.LOCK_EX)
        return f

    def test_half_the_cores_by_default(self) -> None:
        """With DSP_GATE_SLOTS unset a machine has half its cores in slots."""
        n = max(1, (os.cpu_count() or 1) // 2)
        held = [self.hold(i) for i in range(n)]
        proc, err = self.start("a", "true", {})
        want = f"gate.py: all {n} gate slots on this machine are busy; waiting"
        self.ok(
            "the wait line counts half the cores",
            self.wait_for(lambda: want in err.read_text()),
            err.read_text(),
        )
        for f in held:
            f.close()
        self.ok("the gate runs once released", proc.wait(WAIT_S) == 0, err.read_text())
        self.ok(
            "its log ends exit=0", lines(self.pd / "lanes/a-gate.log")[-1] == "exit=0"
        )

    def test_holder_named(self) -> None:
        """A slot's lock names its gate's log; a waiting gate prints that log."""
        env = {"DSP_GATE_SLOTS": "1"}
        a, _ = self.start("a", "sleep 3", env)
        log_a = self.pd / "lanes/a-gate.log"
        line = re.compile(rf"log={re.escape(str(log_a))} pid={a.pid} started=\S+Z\n")
        lock = self.slots / "0.lock"
        self.ok(
            "the lock line names A's log and pid",
            self.wait_for(lambda: bool(line.fullmatch(self.text(lock)))),
            self.text(lock),
        )
        b, err = self.start("b", "true", env)
        self.ok(
            "B's wait line names A's log",
            self.wait_for(lambda: f"busy ({log_a}); waiting" in self.text(err)),
            self.text(err),
        )
        self.ok("A ends, then B", a.wait(WAIT_S) == 0 and b.wait(WAIT_S) == 0)
        self.ok(
            "its log ends exit=0", lines(self.pd / "lanes/b-gate.log")[-1] == "exit=0"
        )

    def test_unreadable_lock_line(self) -> None:
        """A lock line with no log is left out of the wait line, never fatal."""
        held = self.hold(0, "garbage")
        b, err = self.start("b", "true", {"DSP_GATE_SLOTS": "1"})
        want = "gate.py: all 1 gate slots on this machine are busy; waiting\n"
        self.ok(
            "the plain wait line",
            self.wait_for(lambda: want in err.read_text()),
            err.read_text(),
        )
        time.sleep(1)
        log = self.pd / "lanes/b-gate.log"
        self.ok("it still waits", "exit=" not in log.read_text(), log.read_text())
        held.close()
        self.ok("it runs once released", b.wait(WAIT_S) == 0, err.read_text())


# a minute of DSP_GATE_STALL_MIN is a second, and the watch looks ten times a second
STALL = {"STALL_UNIT_S": 1, "WATCH_S": 0.1}
STALL_LINE = re.compile(r"stalled=\d+m since=\S+Z pid=\d+( running=.{1,160})?")
LINUX = Path("/proc/self/cmdline").exists()
STOPPED = 128 + signal.SIGTERM  # a gate stopped with `kill <pid>`
GRACE_S = 10  # gate.py's default from SIGTERM to SIGKILL of the run's group
KILLED_BY_S = 4  # with a grace of 1 s, the SIGKILL ends the run by then
SENT_BACK = 2  # the hook's exit code when it sends an agent back to its job


def descendants(pid: int) -> dict[int, str]:
    """Every process under pid, read from /proc: its pid and its command line."""
    kids: dict[int, list[int]] = {}
    for stat in Path("/proc").glob("[0-9]*/stat"):
        with contextlib.suppress(OSError, ValueError, IndexError):
            ppid = int(stat.read_bytes().rpartition(b")")[2].split()[1])
            kids.setdefault(ppid, []).append(int(stat.parent.name))
    out: dict[int, str] = {}
    todo = list(kids.get(pid, []))
    while todo:
        p = todo.pop()
        with contextlib.suppress(OSError):
            raw = Path(f"/proc/{p}/cmdline").read_bytes()
            out[p] = raw.replace(b"\0", b" ").decode(errors="replace").strip()
        todo.extend(kids.get(p, []))
    return out


def alive(pid: int) -> bool:
    """Whether a process pid exists."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


class GateStall(GateRun):
    """AC-P14-4-27, -28: a silent gate is reported, never killed; partial lines show."""

    def gate(
        self, name: str, cmd: str, minutes: str = "1"
    ) -> tuple[subprocess.Popen[bytes], list[str], str]:
        """Gate name of cmd run to its end, a minute a second; process, log, stderr."""
        proc, err = self.start(name, cmd, {"DSP_GATE_STALL_MIN": minutes}, STALL)
        _ = proc.wait(WAIT_S)
        return proc, lines(self.pd / f"lanes/{name}-gate.log"), err.read_text()

    def test_silent_reported(self) -> None:
        """(1) Silent past T: stalled=1m at T, stalled=2m at 2T, then exit=0 passes."""
        import push_guard

        proc, got, err = self.gate("s1", "echo go; sleep 3")
        stalls = [ln for ln in got if "stalled=" in ln]
        self.ok(
            "two stall lines, 1m then 2m, each a whole line naming gate.py's pid",
            [ln.split(" ")[0] for ln in stalls] == ["stalled=1m", "stalled=2m"]
            and all(STALL_LINE.fullmatch(ln) for ln in stalls)
            and all(f" pid={proc.pid}" in ln for ln in stalls)
            and all(ln in err for ln in stalls),
            got,
        )
        if LINUX:
            self.ok(
                "running= names the silent command",
                all("running=" in ln and "sleep 3" in ln for ln in stalls),
                stalls,
            )
        why: list[str] = []
        self.ok(
            "the run went on to exit=0, and push_guard passes it",
            proc.returncode == 0
            and got[-1] == "exit=0"
            and push_guard.gated(str(self.pd), self.rev(self.r), why=why),
            f"{got} {why}",
        )

    def test_chatty_none(self) -> None:
        """(2) A child that prints every 0.2 s gets no stall line."""
        proc, got, _ = self.gate(
            "s2", "for i in $(seq 15); do echo $i; sleep 0.2; done"
        )
        self.ok(
            "no stall line",
            proc.returncode == 0 and not any("stalled=" in ln for ln in got),
            got,
        )

    def test_off_none(self) -> None:
        """(3) DSP_GATE_STALL_MIN=0 turns the watch off."""
        proc, got, _ = self.gate("s3", "echo go; sleep 3", minutes="0")
        self.ok(
            "no stall line",
            proc.returncode == 0 and not any("stalled=" in ln for ln in got),
            got,
        )

    def test_partial_line(self) -> None:
        """(4) A partial line is in the log while the child runs; a stall line after."""
        name = "s4"
        proc, _ = self.start(
            name,
            "echo line1; printf 'test slow ... '; sleep 3",
            {"DSP_GATE_STALL_MIN": "1"},
            STALL,
        )
        log = self.pd / f"lanes/{name}-gate.log"
        seen = self.wait_for(lambda: "line1\ntest slow ... " in self.text(log), 2.5)
        running = proc.poll() is None
        self.ok(
            "the partial line is in the log before the child ends", seen and running
        )
        _ = proc.wait(WAIT_S)
        got = lines(log)
        at = got.index("test slow ... ") if "test slow ... " in got else -1
        self.ok(
            "the stall line starts a line of its own after it",
            at > 0 and got[at + 1].startswith("stalled=1m ") and got[-1] == "exit=0",
            got,
        )

    def test_no_claim(self) -> None:
        """(5) A command line holding exit=, dirty=, sha= is no claim when stalled."""
        from dsp_route import gate_log

        _, got, _ = self.gate(
            "s5",
            "python3 -c 'import time; time.sleep(3)' 'exit=1 dirty=0 sha=abcdef1'",
        )
        stalls = [ln for ln in got if ln.startswith("stalled=")]
        self.ok(
            "stall lines that match neither ^exit= nor a claim",
            stalls
            and not any(
                re.match("exit=", ln) or gate_log.CLAIM.search(ln) for ln in stalls
            ),
            stalls,
        )
        if LINUX:
            self.ok(
                "running= still names the command, its claims rewritten",
                all("exit:1 dirty:0 sha:abcdef1" in ln for ln in stalls),
                stalls,
            )


@unittest.skipUnless(LINUX and hasattr(os, "killpg"), "reads /proc, signals a group")
class GateStop(GateRun):
    """AC-P14-4-29: a stopped gate ends its process group and writes exit=143."""

    def stop(
        self, name: str, cmd: str, values: dict[str, float] | None = None
    ) -> tuple[subprocess.Popen[bytes], dict[int, str], float]:
        """Gate name of cmd sent SIGTERM once `sleep 30` runs under it.

        Its process, its descendants just before the signal, seconds until it ended.
        """
        proc, err = self.start(name, cmd, {}, values)
        self.ok(
            "the sleep runs under gate.py",
            self.wait_for(lambda: "sleep 30" in descendants(proc.pid).values()),
            err.read_text(),
        )
        tree = descendants(proc.pid)
        for pid, cmdline in tree.items():
            self.addCleanup(self.end, pid, cmdline)
        t0 = time.monotonic()
        proc.send_signal(signal.SIGTERM)
        try:
            _ = proc.wait(WAIT_S + 5)
        finally:
            took = time.monotonic() - t0
        return proc, tree, took

    @staticmethod
    def end(pid: int, cmdline: str) -> None:
        """Kill a process the test left, if pid still runs that command line."""
        with contextlib.suppress(OSError):
            raw = Path(f"/proc/{pid}/cmdline").read_bytes()
            if raw.replace(b"\0", b" ").decode(errors="replace").strip() == cmdline:
                os.kill(pid, signal.SIGKILL)

    def test_stop_ends_group(self) -> None:
        """(6) SIGTERM ends the grandchild holding the pipe; (8) the log reads red."""
        import push_guard

        proc, tree, took = self.stop("t1", "bash -c 'sleep 30 & wait'")
        got = lines(self.pd / "lanes/t1-gate.log")
        self.ok(
            f"gate.py ended in {took:.1f}s with 143, its log exit=143",
            took < GRACE_S + 2
            and proc.returncode == STOPPED
            and got[-1] == f"exit={STOPPED}",
            got,
        )
        self.ok(
            "no descendant is left",
            self.wait_for(lambda: not any(alive(p) for p in tree), 2),
            {p: c for p, c in tree.items() if alive(p)},
        )
        why: list[str] = []
        self.ok(
            "push_guard holds the push on its last line",
            not push_guard.gated(str(self.pd), self.rev(self.r), why=why)
            and any("last line `exit=143`" in w for w in why),
            why,
        )

    def test_grace_kill(self) -> None:
        """(7) A group that ignores SIGTERM gets SIGKILL after the grace."""
        proc, _, took = self.stop("t2", "trap '' TERM; sleep 30", {"GRACE_S": 1})
        got = lines(self.pd / "lanes/t2-gate.log")
        self.ok(
            f"gate.py ended in {took:.1f}s, after the grace, with exit=143",
            1 <= took < KILLED_BY_S
            and proc.returncode == STOPPED
            and got[-1] == f"exit={STOPPED}",
            got,
        )


class WaitLoop(support.Sandbox):
    """AC-P14-4-30: the wait loop ends on exit=, a newer stalled= or the job's end."""

    def loop(self, name: str) -> tuple[subprocess.Popen[bytes], Path, Path]:
        """jobs.WAIT_LOOP on name's log and job output, polling every 0.2 s."""
        from dsp_route import jobs

        log, out = self.T / f"{name}.log", self.T / f"{name}.output"
        text = (
            jobs.WAIT_LOOP.replace("<log>", shlex.quote(str(log)))
            .replace("<job output>", shlex.quote(str(out)))
            .replace("sleep 20", "sleep 0.2")
        )
        proc = subprocess.Popen(
            [shutil.which("timeout") or "timeout", "20", "bash", "-c", text],
            env=self.env,
            stderr=subprocess.DEVNULL,
        )
        self.addCleanup(proc.kill)
        return proc, log, out

    def test_stall_after_start(self) -> None:
        """(9) A log created after the start, then a stalled= line: the loop ends."""
        t0 = time.monotonic()
        proc, log, _ = self.loop("w9")
        time.sleep(1)
        _ = self.write(log, "sha=x dirty=0\ncmd=make\n")
        time.sleep(1)
        self.ok("the loop waits on a log with no stall", proc.poll() is None)
        _ = self.write(log, "stalled=10m since=2026-01-01T00:00:00Z pid=1\n", mode="a")
        self.ok(
            "it ends 0 on the new stalled= line",
            proc.wait(WAIT_S) == 0 and time.monotonic() - t0 < WAIT_S,
        )

    def test_exit_line(self) -> None:
        """(10) An exit= line ends the loop."""
        proc, log, _ = self.loop("w10")
        _ = self.write(log, "sha=x dirty=0\n")
        time.sleep(1)
        self.ok("the loop waits", proc.poll() is None)
        _ = self.write(log, "exit=0\n", mode="a")
        self.ok("it ends 0 on exit=", proc.wait(WAIT_S) == 0)

    def test_job_exited(self) -> None:
        """(11) The job's output ending `[exited with code 0]` ends the loop."""
        proc, _, out = self.loop("w11")
        time.sleep(1)
        self.ok("the loop waits", proc.poll() is None)
        _ = self.write(out, "ok\n[exited with code 0]\n")
        self.ok("it ends 0 on the job's end", proc.wait(WAIT_S) == 0)

    def test_old_stall(self) -> None:
        """(12) A stalled= line from before the start does not end the loop."""
        stall = "stalled=10m since=2026-01-01T00:00:00Z pid=1\n"
        _ = self.write(self.T / "w12.log", f"sha=x dirty=0\n{stall}")
        proc, log, _ = self.loop("w12")
        time.sleep(2)
        self.ok("the loop still waits at 2 s", proc.poll() is None)
        _ = self.write(log, "exit=0\n", mode="a")
        self.ok("exit= ends it", proc.wait(WAIT_S) == 0)

    def test_own_wait_prints_it(self) -> None:
        """(13) The hook that sends an agent back to its job prints the loop as is."""
        from dsp_route import jobs

        reg = self.T / "registry"
        reg.mkdir()
        err = io.StringIO()
        with (
            mock.patch.object(jobs, "REGISTRY", reg),
            mock.patch.object(
                jobs,
                "own_jobs",
                return_value=[("b1", "make check", f"{self.T}/b1.output")],
            ),
            contextlib.redirect_stderr(err),
        ):
            code = jobs.own_wait({"agent_id": "a1"}, "s1")
        self.ok(
            "sent back with the loop's text",
            code == SENT_BACK and jobs.WAIT_LOOP in err.getvalue(),
            err.getvalue(),
        )


class GateNoLock(support.Sandbox):
    """gate.py counts a stat-dirty tree's changes without rewriting its index."""

    def test_gate_takes_no_lock(self) -> None:
        """The index is unchanged by gate.py; plain git status rewrites it."""
        r, pd = self.T / "nl/r", self.T / "nl/pd"
        _ = self.init_repo(r, commits=())
        _ = self.write(r / "g", "g\n")
        _ = self.git("-C", r, "add", "g")
        _ = self.git("-C", r, "commit", "-q", "-m", "base")
        self.stat_dirty(r / "g")
        before = self.index_state(r)
        _ = self.py("gate.py", pd, "g", "--repo", r, "--", "true")
        after = self.index_state(r)
        first = lines(pd / "lanes/g-gate.log")[0]
        self.ok(
            "gate.py: index unchanged and no index.lock in a stat-dirty tree; dirty=0",
            after == before and " dirty=0 " in first,
            f"before {before}\nafter  {after}\n{first}",
        )
        _ = self.git("-C", r, "status", "--porcelain")
        control = self.index_state(r)
        self.ok(
            "control: plain git status rewrites the index gate.py left unchanged",
            control != before,
            f"before {before}\ncontrol {control}",
        )


if __name__ == "__main__":
    _ = unittest.main()
