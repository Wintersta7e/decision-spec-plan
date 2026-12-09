# SPDX-License-Identifier: MIT
"""gate.py writes the log the push checks read.

The log holds sha and dirty before the run, the status after it.
"""

import fcntl
import json
import os
import re
import shutil
import subprocess
import time
import unittest
from collections.abc import Callable
from pathlib import Path
from typing import IO, ClassVar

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


class GateSlots(support.Sandbox):
    """AC-P14-4-24: half the cores, and a waiting gate names the logs holding slots."""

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

    @override
    def setUp(self) -> None:
        """Start each test with no lock file."""
        shutil.rmtree(self.slots, ignore_errors=True)
        self.slots.mkdir(parents=True)

    @staticmethod
    def text(path: Path) -> str:
        """The file's text, "" while it does not exist."""
        try:
            return path.read_text()
        except FileNotFoundError:
            return ""

    def start(
        self, name: str, cmd: str, env: dict[str, str]
    ) -> tuple[subprocess.Popen[bytes], Path]:
        """Gate name of cmd started in the background; its process and stderr file."""
        err = self.T / f"gs/{name}.err"
        with err.open("wb") as fh:
            proc = subprocess.Popen(
                [
                    support.PY, self.wrapper, json.dumps({"POLL_S": 0.2}),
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
