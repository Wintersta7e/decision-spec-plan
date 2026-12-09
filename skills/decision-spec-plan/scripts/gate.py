#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Run a gate and write its log: the evidence push_guard.py and route_state.py read.

    gate.py <planning-dir> <name> [--repo DIR] [--harness LABEL] [--wt LANE]
        -- <command> [args...]

Runs <command> in --repo (default: the current directory) and writes
<planning-dir>/lanes/<name>-gate.log (`<name>-<label>-gate.log` with --harness):

    sha=<HEAD> dirty=<tracked files changed>[ wt=<lane>] tree=<tree> started=<UTC>
    harness=<label>       (with --harness: a suite CI runs that the local gate does not)
    cmd=<command>
    <the command's output, stdout and stderr merged>
    exit=<status>

The output also streams to the terminal, and gate.py exits with the command's status.
One argument after `--` runs as `bash -c <argument>` (a compound gate:
`cargo test && npm test`); several run as they are.

The machine is the user's: the command runs at `nice -n 19` (and `ionice -c3` where it
exists), with Cargo, CMake and pytest-xdist's `auto` held to half the cores unless the
environment sets them, and in one of DSP_GATE_SLOTS gate slots shared by every route on
this machine (default: half the cores). A held slot's lock file in
~/.claude/dsp-routes/gate-slots/ holds `log=<log> pid=<gate.py pid> started=<UTC>`, and
a waiting gate names those logs. It waits for a free slot for up to DSP_GATE_WAIT_MIN
minutes (default 30), then runs anyway: a hung gate never holds the others
(failure-modes F100).

A gate whose output falls silent for DSP_GATE_STALL_MIN minutes (default 10; 0 turns
this off) gets a line in its log and on stderr, and another at 2, 4, 8 ... times that
silence:

    stalled=<minutes>m since=<UTC of the last byte> pid=<gate.py pid> running=<cmds>

`running=` names the deepest processes under the command (read from /proc, absent
elsewhere). gate.py never ends a command on silence: no threshold tells a hung step
from a slow live one. Stop it with `kill <pid>`: the run's process group ends (SIGKILL
ten seconds later if it holds on) and the log says `exit=143` (128 + the signal).

Why a runner: leads and agents hand-wrote that log, piped the gate through `tail` (the
log then lost its `exit=` line) and edited a red log green (failure-modes F97, F31). The
runner writes every line itself, before the command runs and after it ends, so a log
either holds the whole run or says it is still running.
"""

import argparse
import codecs
import contextlib
import datetime as dt
import os
import pathlib
import re
import shlex
import shutil
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Generator
from types import FrameType
from typing import IO, TYPE_CHECKING, cast

if TYPE_CHECKING:
    from io import BufferedReader

try:
    import fcntl
except ImportError:  # not POSIX: no slots
    fcntl = None

SLOTS = pathlib.Path.home() / ".claude/dsp-routes/gate-slots"
POLL_S = 5
STALL_UNIT_S = 60  # the seconds in a minute of DSP_GATE_STALL_MIN
WATCH_S = 15  # how often the watch thread looks at the output's silence
GRACE_S = 10  # from SIGTERM to SIGKILL of a stopped run's process group
# the signals that stop a run: gate.py ends its process group and writes exit=
STOPS = tuple(
    s
    for name in ("SIGTERM", "SIGINT", "SIGHUP")
    if isinstance(s := getattr(signal, name, None), signal.Signals)
)
# what push_guard.py reads from a log: a stall line's `running=` never spells it
CLAIMS = re.compile(r"\b(exit|dirty|sha)=")
RUNNING_MAX = 160
# the build tools' own parallelism settings, each held to half the cores when unset
JOBS = (
    "CARGO_BUILD_JOBS",
    "CMAKE_BUILD_PARALLEL_LEVEL",
    "PYTEST_XDIST_AUTO_NUM_WORKERS",
)


class _Args(argparse.Namespace):
    """The arguments before `--`."""

    planning_dir: str = ""
    name: str = ""
    repo: str = "."
    harness: str | None = None
    wt: str | None = None


def git(repo: pathlib.Path, *args: str) -> str:
    """Run git in repo and return its stdout; raise when it fails."""
    return subprocess.run(
        [shutil.which("git") or "git", "-C", str(repo), *args],
        env={**os.environ, "GIT_OPTIONAL_LOCKS": "0"},
        capture_output=True,
        text=True,
        check=True,
    ).stdout


def _env_int(name: str, default: int, least: int = 1) -> int:
    """Return the environment's integer `name` if at least `least`, else default."""
    raw = os.environ.get(name, "")
    return int(raw) if raw.isdigit() and int(raw) >= least else default


def _utc() -> str:
    """Return the time now, UTC, to the second."""
    return dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _holder(lock: pathlib.Path) -> str | None:
    """Return the log a busy slot's lock line names, None when it cannot be read."""
    try:
        m = re.match(r"log=(.*?) pid=\d+", lock.read_text(errors="replace"))
    except OSError:
        return None
    return m[1] if m else None


@contextlib.contextmanager
def slot(log: pathlib.Path) -> Generator[int | None]:
    """Hold one of the machine's gate slots while the gate runs; its index, or None.

    None when there are no slots here or the wait ran out. A held slot's lock file
    holds `log=<log> pid=<pid> started=<UTC>`, which a waiting gate prints.
    """
    if fcntl is None:
        yield None
        return
    n = _env_int("DSP_GATE_SLOTS", max(1, (os.cpu_count() or 1) // 2))
    deadline = time.monotonic() + 60 * _env_int("DSP_GATE_WAIT_MIN", 30, least=0)
    SLOTS.mkdir(parents=True, exist_ok=True)
    told = False
    while True:
        busy: list[pathlib.Path] = []
        for i in range(n):
            lock = SLOTS / f"{i}.lock"
            f = lock.open("a")
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                f.close()
                busy.append(lock)
                continue
            try:
                _ = f.truncate(0)
                _ = f.write(f"log={log} pid={os.getpid()} started={_utc()}\n")
                f.flush()
                yield i
            finally:
                f.close()  # closing the file releases the lock
            return
        if time.monotonic() >= deadline:
            print("gate.py: no gate slot came free; running anyway", file=sys.stderr)
            yield None
            return
        if not told:
            logs = [h for lock in busy if (h := _holder(lock))]
            held = f" ({', '.join(logs)})" if logs else ""
            print(
                f"gate.py: all {n} gate slots on this machine are busy{held}; waiting",
                file=sys.stderr,
            )
            told = True
        time.sleep(POLL_S)


def low_priority(run: list[str]) -> tuple[list[str], dict[str, str]]:
    """Return the command at low priority and its environment with half the cores."""
    half = str(max(1, (os.cpu_count() or 2) // 2))
    env = {**dict.fromkeys(JOBS, half), **os.environ}
    nice = [shutil.which("nice") or "nice", "-n", "19"]
    io = [ionice, "-c3"] if (ionice := shutil.which("ionice")) else []
    return [*io, *nice, *run], env


class _Output:
    """The run's output, to the terminal and the log, and when its last byte came."""

    def __init__(self, log: IO[str]) -> None:
        """Start the silence clock now, at the log's line start."""
        self.log: IO[str] = log
        self.lock: threading.Lock = threading.Lock()
        # a chunk may end inside a character: the decoder keeps its first bytes
        self.decoder: codecs.IncrementalDecoder = codecs.getincrementaldecoder("utf-8")(
            errors="replace"
        )
        self.last: float = time.monotonic()
        self.since: str = _utc()
        self.fresh: bool = True  # the log is at a line's start
        self.closed: bool = False

    def write(self, chunk: bytes) -> None:
        """Write a chunk of the command's output, flushed, and note when it came."""
        with self.lock:
            _ = sys.stdout.buffer.write(chunk)
            _ = sys.stdout.buffer.flush()
            _ = self.log.write(self.decoder.decode(chunk))
            self.log.flush()
            self.last, self.since = time.monotonic(), _utc()
            self.fresh = chunk.endswith(b"\n")

    def stall(self, seen: float, minutes: int, running: str) -> bool:
        """Write a stall line, unless output came after seen or the run ended."""
        with self.lock:
            if self.closed or self.last != seen:
                return False
            line = f"stalled={minutes}m since={self.since} pid={os.getpid()}"
            line += f" running={running}" if running else ""
            _ = self.log.write(("" if self.fresh else "\n") + line + "\n")
            self.log.flush()
            self.fresh = True
            print(f"gate.py: {line}", file=sys.stderr)
            return True

    def end(self, status: int) -> None:
        """Write the log's last line, `exit=<status>`, on a line of its own."""
        with self.lock:
            self.closed = True
            rest = self.decoder.decode(b"", final=True)
            fresh = rest.endswith("\n") if rest else self.fresh
            _ = self.log.write(rest + ("" if fresh else "\n") + f"exit={status}\n")


def _running(pid: int) -> str:
    """Return the command lines of the deepest processes under pid, "" without /proc.

    pid itself when it has none: a shell that ran its last command in its own place.
    """
    kids: dict[int, list[int]] = {}
    for stat in pathlib.Path("/proc").glob("[0-9]*/stat"):
        with contextlib.suppress(OSError, ValueError, IndexError):
            # `pid (comm) state ppid ...`: comm may hold spaces and parentheses
            ppid = int(stat.read_bytes().rpartition(b")")[2].split()[1])
            kids.setdefault(ppid, []).append(int(stat.parent.name))
    leaves: list[int] = []
    todo, seen = [pid], {pid}
    while todo:
        p = todo.pop()
        under = [k for k in kids.get(p, []) if k not in seen]
        seen.update(under)
        todo.extend(under)
        if not under:
            leaves.append(p)
    cmds: list[str] = []
    for p in sorted(leaves):
        with contextlib.suppress(OSError):
            raw = pathlib.Path(f"/proc/{p}/cmdline").read_bytes()
            if cmd := " ".join(raw.decode(errors="replace").replace("\0", " ").split()):
                cmds.append(cmd)
    return CLAIMS.sub(r"\1:", "; ".join(cmds))[:RUNNING_MAX]


def _watch(out: _Output, minutes: int, pid: int, done: threading.Event) -> None:
    """Write a stall line each time the output's silence reaches minutes times 2^k.

    k counts from 0 and starts again at any byte of output.
    """
    seen, k = out.last, 0
    while not done.wait(WATCH_S):
        if out.last != seen:
            seen, k = out.last, 0
        due = minutes << k
        if time.monotonic() - seen >= due * STALL_UNIT_S and out.stall(
            seen, due, _running(pid)
        ):
            k += 1


def _on_stop(proc: subprocess.Popen[bytes]) -> list[int]:
    """Make a stop signal end the run's process group; the signals gate.py got.

    SIGTERM to the group at once, SIGKILL GRACE_S seconds later.
    """
    got: list[int] = []

    def stop(sig: int, _frame: FrameType | None) -> None:
        """End the run: the read loop then sees the pipe close."""
        if got:
            return
        got.append(sig)
        if not hasattr(os, "killpg"):
            proc.kill()
            return
        with contextlib.suppress(ProcessLookupError):
            os.killpg(proc.pid, signal.SIGTERM)
        timer = threading.Timer(GRACE_S, _kill_group, (proc.pid,))
        timer.daemon = True
        timer.start()

    for sig in STOPS:
        _ = signal.signal(sig, stop)
    return got


def _kill_group(pgid: int) -> None:
    """SIGKILL a process group that outlived its grace."""
    with contextlib.suppress(ProcessLookupError):
        os.killpg(pgid, signal.SIGKILL)


def main() -> int:
    """Run the gate command and write its log; the command's exit status."""
    argv = sys.argv[1:]
    if "--" not in argv:
        sys.exit(__doc__)
    split = argv.index("--")
    ap = argparse.ArgumentParser(prog="gate.py", usage=__doc__)
    _ = ap.add_argument("planning_dir")
    _ = ap.add_argument("name")
    _ = ap.add_argument("--repo", default=".")
    _ = ap.add_argument("--harness")
    _ = ap.add_argument("--wt")
    a = ap.parse_args(argv[:split], namespace=_Args())
    command = argv[split + 1 :]
    if not command:
        sys.exit("gate.py: no command after --")
    repo = pathlib.Path(a.repo).resolve()
    sha = git(repo, "rev-parse", "HEAD").strip()
    tree = git(repo, "rev-parse", "HEAD^{tree}").strip()
    dirty = len(git(repo, "status", "--porcelain", "--untracked-files=no").splitlines())
    lanes = pathlib.Path(a.planning_dir, "lanes")
    lanes.mkdir(parents=True, exist_ok=True)
    log = lanes / (
        f"{a.name}-{a.harness}-gate.log" if a.harness else f"{a.name}-gate.log"
    )
    run, env = low_priority(
        [shutil.which("bash") or "bash", "-c", command[0]]
        if len(command) == 1
        else command
    )
    shown = command[0] if len(command) == 1 else shlex.join(command)
    minutes = _env_int("DSP_GATE_STALL_MIN", 10, least=0)
    with log.open("w", newline="\n") as f:
        wt = f" wt={a.wt}" if a.wt else ""
        # the start time orders a commit's runs: a file's mtime moves with touch or cp
        started = dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        _ = f.write(f"sha={sha} dirty={dirty}{wt} tree={tree} started={started}\n")
        if a.harness:
            _ = f.write(f"harness={a.harness}\n")
        _ = f.write(f"cmd={shown}\n")
        f.flush()
        with (
            slot(log),
            subprocess.Popen(
                run,
                cwd=repo,
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                # its own process group, which a stop ends whole
                start_new_session=hasattr(os, "killpg"),
            ) as proc,
        ):
            got = _on_stop(proc)
            out, done = _Output(f), threading.Event()
            if minutes:
                watch = (out, minutes, proc.pid, done)
                threading.Thread(target=_watch, args=watch, daemon=True).start()
            # stdout=PIPE with no text=: a buffered binary stream. read1 returns what
            # the pipe holds, a partial line too (a hung test's `test x ... `)
            stream: BufferedReader = cast("BufferedReader", proc.stdout)
            while chunk := stream.read1(65536):
                out.write(chunk)
            done.set()
            code = proc.wait()
        status = 128 + got[0] if got else 128 - code if code < 0 else code
        out.end(status)
    print(
        f"gate.py: {log} — sha={sha[:12]} dirty={dirty} exit={status}", file=sys.stderr
    )
    if dirty:
        print(
            "gate.py: the tree had uncommitted tracked changes, so this log gates no "
            "commit (push_guard.py wants dirty=0): commit first, then rerun",
            file=sys.stderr,
        )
    return status


if __name__ == "__main__":
    sys.exit(main())
