# SPDX-License-Identifier: MIT
"""What the parts of route_state.py share.

The route's marker and the session registry, git, the arguments a marker records, the
hook's output, and the narrowing of parsed JSON to typed values.
"""

import argparse
import contextlib
import contextvars
import datetime as dt
import functools
import hashlib
import json
import os
import pathlib
import re
import subprocess
import time
from collections.abc import Callable, Generator, Mapping, Sequence
from typing import Literal, NotRequired, TypedDict, TypeVar, TypeVarTuple, cast

try:
    import fcntl
except ImportError:  # Windows: budget saves go unlocked
    fcntl = None

MARKER = "dsp-route.json"
REGISTRY = pathlib.Path.home() / ".claude" / "dsp-routes"
# One entry per repository with the gate on alone (route_state.py --gate-only), naming
# its marker. Apart from REGISTRY's session entries: those arm the route's other hooks.
GATES = REGISTRY / "gates"
# The entry point the messages name: hooks.json and the docs call it, never this
# package.
SCRIPT = pathlib.Path(__file__).resolve().parents[1] / "route_state.py"
SKILL_DIR = SCRIPT.parents[1]
SKILL = SKILL_DIR / "SKILL.md"
# How an agent's return opens the lead's turn as a prompt. A teammate's message does not
# fire UserPromptSubmit (measured, Claude Code 2.1.296-2.1.299); the lead's next tool
# call reports it.
RETURNS = (
    "<agent-message",
    "<teammate-message",
    "<task-notification",
    # another session's message: a peer's, never the user's
    "<cross-session-message",
)
# Claude Code's own prompt once a usage limit resets: no message of the user's.
LIMIT_RESET = "Your claude.ai usage limit has reset."
# Stage 5 agents are named `exec-<plan-id>-<group>` (execution.md); an agent's id is
# `a<name>-<hash>`.
EXEC = "exec-"
# A bug hunt's agents are named `hunt-<seat>` (briefs/hunt-brief.md): find-only (F109).
HUNT = "hunt-"
# The tools that edit a file.
EDITS = ("Edit", "Write", "MultiEdit", "NotebookEdit")
SLACK = 1.25
# a task group past this context finishes its task and returns (F75)
CONTEXT_STOP = 200_000
# a checkpoint's line naming the task its lane's next group starts at
NEXT = re.compile(r"^Next task:\s*(\d+|none)\b", re.MULTILINE | re.IGNORECASE)
# the decision_check version a phase is bound under; 2 added the decisions table's
# Serves column
LEDGER_CHECKS = 2
PLAN_ID = re.compile(r"p\d+-\d+[a-z]?(?=-|$)")
# The route's budgets live in its planning dir, which a hand-over carries: kept per lead
# session in the marker, both were asked again after a lead moved to another machine
# (F74).
BUDGETS = "route-budget.json"
# The phase of a route-wide budget record: it counts every phase while it stands
ROUTE_WIDE = "all"
# what a budget question holds for its answer to count (transcript._budget_answer)
ASKED_HOLDS = 'the figure, and "Budget" or the label in its header'
# How long a reader waits before reading a missing marker once more: on drvfs a reader
# of an os.replace'd file saw it briefly missing (1 FileNotFoundError and 2 OSError in
# about 8,100 reads), and a missed read there splits a live run.
ABSENT_RETRY_S = 0.02
# A grant scope's grammar, one text: `--grant`'s help and its refusal carry it whole
# (grants.SCOPE_GRAMMAR names it beside the parser, which this module cannot import).
SCOPE_GRAMMAR = (
    "outward [<remote>:]<verb>[,<verb>…]<target>[,<target>…]: @<ref-or-glob> for push, "
    "force-push, tag-push, delete-ref, ci-run, release, mr-create; !<n>, #<n> (kept as "
    "!<n>) or @<branch-or-glob> for mr-edit, mr-comment, mr-approve, mr-merge, "
    "mr-close; #<n> or @<branch-or-glob> for issue-edit, issue-comment, issue-close; "
    "none for issue-create; one @<path> for api-write, one @<host[:port]>/<path> for "
    "http-write; a list holds targets of one sigil; spaces around a comma are ignored. "
    "budget <F>M, <F> (read as <F>M) or standing."
)

StrPath = str | os.PathLike[str]
T = TypeVar("T")
Ts = TypeVarTuple("Ts")


class Budget(TypedDict):
    """One record of the route's budget file, as `--budget` writes it."""

    label: str
    estimate: float
    phase: str
    at: str
    session: str
    groups: NotRequired[int]
    base: NotRequired[str]
    moved: NotRequired[list[str]]
    answered: NotRequired[str]
    # the figure the user answered, on a record that kept that answer; absent on a
    # record the user answered (and on any written before kept answers)
    kept_from: NotRequired[float]


def answered_line(b: Budget) -> float:
    """Return the spend line (M) an answered record sets: its figure × SLACK.

    A kept record's figure is never above the one the user answered, so a chain of
    kept re-records cannot raise the line past what the user agreed to.
    """
    return min(b["estimate"], b.get("kept_from", b["estimate"])) * SLACK


class PreviousRoute(TypedDict):
    """A route a session left, as its registry entry lists it."""

    marker: str
    planning_dir: str
    # None for an entry written before run ids
    run: str | None


class RegistryEntry(TypedDict):
    """A registered session's entry in REGISTRY, as `--activate` writes it."""

    marker: str
    planning_dir: str
    activated: float
    ledger: dict[str, int]
    skill_seen: NotRequired[float]
    # each skill file's text, as the session's last change check hashed it
    skill_digests: NotRequired[dict[str, str]]
    # the marker's run id and arguments when the session activated it
    run: NotRequired[str]
    args: NotRequired[list[str]]
    # the routes the session left, newest first
    previous: NotRequired[list[PreviousRoute]]


class RouteArgs(argparse.Namespace):
    """The route's arguments, as parser() parses them.

    One attribute per dest of parser() (`help` stores none). Each value is the option's
    default: argparse leaves a value the namespace already has until the option is
    given, and checks the required ones (planning_dir, --phase) itself.
    """

    planning_dir: str = ""
    phase: str = ""
    repo: str | None = None
    main: str | None = None
    sections: str | None = None
    spec_dir: str | None = None
    all: bool = False
    rung: Literal["S", "M", "L"] | None = None
    sins: Literal["on", "off"] | None = None
    ci_harness: str | None = None
    gate_rule: str | None = None
    quote: str | None = None
    gate_unrule: str | None = None
    grant: list[str] | None = None  # KIND SCOPE
    grant_drop: str | None = None
    review: Literal["on", "off", "more", "rethink"] | None = None
    activate: bool = False
    end: bool = False
    next: bool = False
    group_size: int | None = None
    install_pre_push: bool = False


def parse_json(text: str | bytes) -> object:
    """Parse JSON text into an untyped value, for the caller to narrow."""
    return cast("object", json.loads(text))


def as_dict(value: object) -> dict[str, object] | None:
    """Return value as a JSON object, or None when it is none."""
    return cast("dict[str, object]", value) if isinstance(value, dict) else None


def as_list(value: object) -> list[object] | None:
    """Return value as a JSON array, or None when it is none."""
    return cast("list[object]", value) if isinstance(value, list) else None


NearKind = Literal["loopback", "WSL host", "file", "no host", "path"]


def near_url(text: str, *, gateway: str | None = None) -> NearKind | None:
    r"""Return which near place a static URL or host word names, or None.

    `loopback`: localhost, httpie's `:<port>/…`, or a loopback IP that is not
    IPv4-mapped (3.11 and 3.12 disagree on `::ffff:127.0.0.1`; it is held on both).
    `WSL host`: the host is gateway, compared as text. `file`: a `file:` URL whose host
    is empty, localhost or loopback and whose path names no network share (no `\`,
    no `//` or `/\` opening it). `no host`: `-`. `path`: no scheme and no `:`
    before the first `/`, which git reads as a local path. Any other host is None.
    """
    import ipaddress  # noqa: PLC0415 — only the reader that meets a URL pays for it

    if text == "-":
        return "no host"
    m = re.fullmatch(
        r"(?:[A-Za-z][\w+.-]*://)?(?:[^/?#@]*@)?(\[[^\]]*\]|[^/?#:\[\]]*)(?::\d*)?"
        r"(?:[/?#].*)?",
        text,
        re.DOTALL,
    )
    if not m:
        return None
    host = m[1].strip("[]").lower()
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None
    mapped = getattr(ip, "ipv4_mapped", None) is not None
    loopback = host == "localhost" or bool(ip and not mapped and ip.is_loopback)
    scheme = re.match(r"([A-Za-z][\w+.-]*)://", text)
    kind: NearKind | None = None
    if scheme and scheme[1].lower() == "file":
        # a path opening `//` or `/\`, or any `\`, a Windows program reads as a share
        after = text[len(scheme[0]) :]
        path = after[after.find("/") :] if "/" in after else ""
        share = "\\" in text or path.startswith(("//", "/\\"))
        kind = "file" if (not host or loopback) and not share else None
    elif loopback or (not host and text.startswith(":")):
        kind = "loopback"
    elif gateway is not None and host == gateway:
        kind = "WSL host"
    elif text and "://" not in text and ":" not in text.split("/", 1)[0]:
        kind = "path"
    return kind


def wsl_gateway(
    environ: Mapping[str, str] = os.environ,
    proc: str = "/proc",
    wslinfo: str = "wslinfo",
) -> str | None:
    """Return the WSL default-route gateway, the Windows host as WSL sees it, or None.

    WSL when environ names a distro (WSL_DISTRO_NAME) or the kernel's version names
    microsoft; then the one gateway of proc's route table rows with an all-zero
    destination and mask that are up and through a gateway, while `wslinfo
    --networking-mode` prints `nat` (mirrored networking's gateway is the LAN's
    router). None outside WSL, with no such row, rows that disagree, a file that cannot
    be read, or a wslinfo that is missing, fails or prints anything else. With every
    default the answer is read once a process (_host_gateway).
    """
    if environ is os.environ and proc == "/proc" and wslinfo == "wslinfo":
        return _host_gateway()
    return _gateway_read(environ, proc, wslinfo)


@functools.cache
def _host_gateway() -> str | None:
    """Return this process's own WSL gateway (wsl_gateway), read the first time only."""
    return _gateway_read(os.environ, "/proc", "wslinfo")


def _gateway_read(environ: Mapping[str, str], proc: str, wslinfo: str) -> str | None:
    """Return the WSL gateway environ, the files under proc and wslinfo name."""
    gateway = _route_gateway(environ, proc)
    if gateway is None:
        return None
    try:
        mode = subprocess.run(
            [wslinfo, "--networking-mode"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return gateway if mode.returncode == 0 and mode.stdout.strip() == "nat" else None


def _route_gateway(environ: Mapping[str, str], proc: str) -> str | None:
    """Return the one default-route gateway under WSL from proc's files."""
    import ipaddress  # noqa: PLC0415 — only the reader that meets a URL pays for it

    root = pathlib.Path(proc)
    found: set[str] = set()
    try:
        if not environ.get("WSL_DISTRO_NAME") and "microsoft" not in (
            (root / "version").read_text(encoding="utf-8").lower()
        ):
            return None
        rows = (root / "net" / "route").read_text(encoding="utf-8").splitlines()[1:]
        for row in rows:
            cols = [c.strip() for c in row.split("\t")]
            if (
                len(cols) > 7  # noqa: PLR2004 — the Mask column
                and cols[1] == cols[7] == "00000000"
                and int(cols[3], 16) & 0x3 == 0x3  # noqa: PLR2004 — up, gateway
            ):
                raw = int.from_bytes(bytes.fromhex(cols[2]), "little")
                found.add(str(ipaddress.IPv4Address(raw)))
    except (OSError, ValueError):
        return None
    return found.pop() if len(found) == 1 else None


# The one static lookup of the WSL gateway the reader fills: `ip route` narrowed to
# its default row, its third field taken (gateway_word; `default` named once)
GATEWAY_FORM = re.compile(
    r"ip (?:-4 )?route(?: (?:show|list))?(?: default)?"
    r"(?: \| grep(?: -m ?1)? default \| | \| )"
    r"(?:awk '\{ ?print \$3 ?\}'|cut -d' ' -f ?3)(?: \| head -(?:n ?)?1)?"
)


def gateway_word(part: str) -> str | None:
    """Return the WSL gateway a command substitution part looks up, or None.

    part is one `$(…)` or backquoted substitution's text; its inner text, blanks
    collapsed, must be GATEWAY_FORM naming `default` once, and the machine WSL
    (wsl_gateway). Nothing is run.
    """
    m = re.fullmatch(r"\$\((.*)\)|`(.*)`", part, re.DOTALL)
    if not m:
        return None
    inner = " ".join((m[1] if m[1] is not None else m[2]).split())
    if inner.count("default") != 1 or not GATEWAY_FORM.fullmatch(inner):
        return None
    return wsl_gateway()


def _budget_list(value: object) -> list[Budget]:
    """Return the budget records of a JSON array, an empty list for anything else."""
    return [cast("Budget", b) for b in as_list(value) or [] if as_dict(b) is not None]


def budgets(
    planning_dir: StrPath, marker: Mapping[str, object], phase: str
) -> list[Budget]:
    """Return the phase's recorded budgets, oldest first.

    The planning dir's, else a marker's from before they moved there. While a
    route-wide record (phase ROUTE_WIDE) stands, the route-wide records only: the user
    priced the route as a whole, and a phase's own figure waits behind it.
    """
    found = _budget_list(
        load_json(pathlib.Path(planning_dir) / BUDGETS).get("budgets")
    ) or _budget_list(marker.get("budgets", []))
    wide = [b for b in found if b.get("phase") == ROUTE_WIDE]
    return wide or [b for b in found if b.get("phase") == phase]


def save_budget(
    planning_dir: StrPath, marker: Mapping[str, object], record: Budget
) -> None:
    """Append or update (by its `at`) one budget record in the planning dir's file.

    Under an exclusive lock on `<file>.lock`, and replaced whole (write_atomic): each
    parallel dispatch's hook saves the answered record, and an unlocked, truncating
    save lost the records another had just read (97 trials of 300).
    """
    path = pathlib.Path(planning_dir) / BUDGETS
    with exclusive(path.with_name(f"{path.name}.lock")):
        found = _budget_list(load_json(path).get("budgets")) or _budget_list(
            marker.get("budgets", [])
        )
        found = [b for b in found if b.get("at") != record["at"]] + [record]
        found.sort(key=lambda b: b.get("at") or "")
        write_atomic(path, json.dumps({"budgets": found}, indent=1) + "\n")


@contextlib.contextmanager
def exclusive(lock: pathlib.Path) -> Generator[None, None, None]:
    """Hold an exclusive lock on the file lock (created, never removed) in the block.

    Unlocked where fcntl is missing (Windows). A holder takes no second lock inside.
    """
    with lock.open("a") as f:
        if fcntl is not None:
            fcntl.flock(f, fcntl.LOCK_EX)
        yield


def marker_lock(path: pathlib.Path) -> pathlib.Path:
    """Return the lock file of the marker at path: `<marker>.lock` beside it."""
    return path.with_name(f"{path.name}.lock")


def asks_log(marker: pathlib.Path) -> pathlib.Path:
    """Return the route's log of the user's messages: `REGISTRY/<marker stem>.asks`."""
    return REGISTRY / f"{marker.stem}.asks"


def read_marker(path: pathlib.Path) -> dict[str, object] | None:
    """Return the marker at path: None when absent, {} when it is no JSON object.

    A file missing or unreadable is read once more after ABSENT_RETRY_S: on drvfs an
    os.replace'd file looks briefly missing, and taking it for absent would mint a
    second run for a live route. A file that does not parse is no marker, at once.
    """
    try:
        try:
            text = path.read_text()
        except OSError:
            time.sleep(ABSENT_RETRY_S)
            text = path.read_text()
    except OSError:
        return None
    try:
        return as_dict(parse_json(text)) or {}
    except ValueError:
        return {}


def update_marker(
    path: pathlib.Path,
    change: Callable[[dict[str, object]], int],
    *,
    create: bool = False,
) -> int:
    """Change the marker at path in place under its lock; change's code, else 0.

    The marker is read inside the lock, change edits the dict, and the marker is
    replaced whole (write_atomic) only when change returns 0. An absent marker is
    changed from {} only with create: an ended route's marker is never made again.
    Unlocked, a re-activation and the hook's answer tally overwrote each other.
    """
    with exclusive(marker_lock(path)):
        m = read_marker(path)
        if m is None and not create:
            return 0
        m = m if m is not None else {}
        if rc := change(m):
            return rc
        write_atomic(path, json.dumps(m) + "\n")
        return 0


def is_return(prompt: object) -> bool:
    """Return whether a prompt is no message of the user's.

    An agent's or a peer's return (its head holds one of RETURNS), or the usage-limit
    prompt.
    """
    head = str(prompt or "").strip()[:500]
    return head.startswith(LIMIT_RESET) or any(t in head for t in RETURNS)


def ago(seconds: float) -> str:
    """Return a duration as its largest whole unit: `3d`, `2h`, `5m`, `40s`."""
    for unit, size in (("d", 86400), ("h", 3600), ("m", 60)):
        if seconds >= size:
            return f"{int(seconds // size)}{unit}"
    return f"{int(seconds)}s"


GIT_DEADLINE: contextvars.ContextVar[float | None] = contextvars.ContextVar(
    "GIT_DEADLINE", default=None
)
"""The `time.monotonic()` by which the context's git calls must end; None: no bound."""

LAST_DECISION: contextvars.ContextVar[tuple[str, str] | None] = contextvars.ContextVar(
    "LAST_DECISION", default=None
)
"""The call's `(decision, reason)`, as `deny` printed it; None: the call was allowed."""


class GitDeadlineError(TimeoutError):
    """A git call reached the deadline `git_deadline` set: not started, or stopped."""


@contextlib.contextmanager
def git_deadline(seconds: float) -> Generator[None, None, None]:
    """Bound every `git()` call in the block to end within seconds from now."""
    token = GIT_DEADLINE.set(time.monotonic() + seconds)
    try:
        yield
    finally:
        GIT_DEADLINE.reset(token)


# One bound for every git call of one hook run: ≈39× the costliest hook git call
# measured (a 20-commit range-diff, ≈0.76 s on a Windows mount) and 1/20 of Claude
# Code's 600 s hook default, so it fires on a hang, not on a slow repository.
HOOK_GIT_SECONDS: float = 30


def timed_out() -> str:
    """Return what a hook names when its git calls passed HOOK_GIT_SECONDS."""
    return f"git did not finish within {HOOK_GIT_SECONDS:g} s"


def time_left(args: Sequence[str]) -> float | None:
    """Return the seconds left for git args under `git_deadline`; None: no bound.

    It raises `GitDeadlineError` once the deadline has passed.
    """
    deadline = GIT_DEADLINE.get()
    if deadline is None:
        return None
    left = deadline - time.monotonic()
    if left <= 0:
        msg = f"git {' '.join(args)}: deadline passed"
        raise GitDeadlineError(msg)
    return left


def run_git(
    repo: StrPath,
    *args: str,
    stdin: str | None = None,
    env: Mapping[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    """Return git run in repo, fed stdin, its stdout and stderr captured.

    env, when given, replaces the hook's own environment as the child's. Under
    `git_deadline`, a call raises `GitDeadlineError` without spawning git once the
    deadline has passed, and stops a git that outlives it.
    """
    timeout = time_left(args)
    # shutil loads bz2, lzma and zlib, and the no-route hook never spawns git
    from shutil import which

    try:
        return subprocess.run(
            [which("git") or "git", "-C", str(repo), *args],
            input=stdin,
            env={**(os.environ if env is None else env), "GIT_OPTIONAL_LOCKS": "0"},
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired as e:
        msg = f"git {' '.join(args)}: stopped at the deadline"
        raise GitDeadlineError(msg) from e


def git(repo: StrPath, *args: str, stdin: str | None = None) -> tuple[int, str]:
    """Run git in repo, fed stdin; its exit code and its stripped stdout (run_git)."""
    r = run_git(repo, *args, stdin=stdin)
    return r.returncode, r.stdout.strip()


def push_urls(repo: StrPath, remote: str, env: Mapping[str, str]) -> list[str] | None:
    """Return the URLs git pushes to for remote in repo, as git itself resolves them.

    A configured remote's push URLs, rewrites applied (`git remote get-url --push
    --all`). A word that is no remote but a URL or path (a `/` or `:` in it) is itself,
    unless a `url.<base>.insteadOf` or `pushInsteadOf` base is a prefix of it: git
    would rewrite it, and this never applies a rewrite by hand. None otherwise. A git
    call past its deadline raises (GitDeadlineError): unreadable is not absent.
    """
    r = run_git(repo, "remote", "get-url", "--push", "--all", remote, env=env)
    if r.returncode == 0:
        return [u for u in r.stdout.splitlines() if u]
    if not re.search(r"[/:]", remote):
        return None
    rx = r"^url\..*\.(insteadof|pushinsteadof)$"
    r = run_git(repo, "config", "-z", "--get-regexp", rx, env=env)
    if r.returncode not in (0, 1):  # 1: no such key
        return None
    bases = [e.partition("\n")[2] for e in r.stdout.split("\0") if e]
    return None if any(remote.startswith(b) for b in bases) else [remote]


def parser(description: str | None = None) -> argparse.ArgumentParser:
    """Return the route's arguments; route_state.py passes its docstring as --help."""
    ap = argparse.ArgumentParser(
        description=description, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    _ = ap.add_argument("planning_dir")
    _ = ap.add_argument("--phase", required=True)
    _ = ap.add_argument("--repo")
    _ = ap.add_argument(
        "--main", help="the main branch (default: the repository's default)"
    )
    _ = ap.add_argument(
        "--sections", help="the phase's spec sections, e.g. 38-48, or 38- for §38 on"
    )
    _ = ap.add_argument(
        "--spec-dir", help="where the spec sections live (default <planning-dir>/spec)"
    )
    _ = ap.add_argument("--all", action="store_true")
    _ = ap.add_argument(
        "--rung",
        choices=("S", "M", "L"),
        help="with --activate: the route's rung",
    )
    _ = ap.add_argument(
        "--sins",
        choices=("on", "off"),
        help="with --activate: on — push_guard.py holds each push until a seven-sins "
        "verdict covers it: at rung L for the phase's last push, at any rung when the "
        "user asked for the review. Kept across re-activations; `off` clears it",
    )
    _ = ap.add_argument(
        "--ci-harness",
        metavar="LABEL",
        help="with --activate: a suite CI runs that the local full gate does not "
        "(another database, container tests); push_guard.py then also requires a gate "
        "log with `harness=<LABEL>` for each pushed commit. Kept across "
        "re-activations; `none` clears it",
    )
    _ = ap.add_argument(
        "--gate-rule",
        metavar="KIND[:ARG]",
        help="with --activate and --quote: record the user's ruling on a check — "
        "skip:<check> (the plans leave it out), final:<check> (it runs once, as "
        "gate.py --harness <check>, before a push to main) or ungated[:<branch-glob>] "
        "(CI is that branch's gate; never main or the default branch). Kept until "
        "--end",
    )
    _ = ap.add_argument(
        "--quote",
        metavar="WORDS",
        help="with --gate-rule, --grant, --review off|more|rethink or --sins off: the "
        "user's words, "
        "verbatim from a prompt they typed or the answer they selected in this turn",
    )
    _ = ap.add_argument(
        "--gate-unrule",
        metavar="GR<n>",
        help="with --activate: drop the gate ruling GR<n> the user withdrew",
    )
    _ = ap.add_argument(
        "--grant",
        nargs=2,
        metavar=("KIND", "SCOPE"),
        help="with --activate and --quote: record what the user's own words grant the "
        "route, KIND then SCOPE: "
        + SCOPE_GRAMMAR
        + " The remote defaults to the repository's only one. Kept until --end",
    )
    _ = ap.add_argument(
        "--grant-drop",
        metavar="G<n>",
        help="with --activate: drop the grant G<n>",
    )
    _ = ap.add_argument(
        "--review",
        choices=("on", "off", "more", "rethink"),
        help="with --activate: on — push_guard.py holds each push until a review "
        "verdict covers it, for a review the user asked for (the pre-push pair, "
        "execution.md); off clears it, with --quote unless that review's push is out. "
        "Kept across re-activations. At the review-round cap, with --quote: more "
        "allows one round past it, rethink starts the count again",
    )
    _ = ap.add_argument(
        "--activate",
        action="store_true",
        help="also write these arguments to <git-common-dir>/dsp-route-<id>.json (one "
        "per planning dir) and register this session",
    )
    _ = ap.add_argument(
        "--end",
        action="store_true",
        help="end the route: remove this planning dir's marker and every session's "
        "registry entry that names it, and print each removed",
    )
    _ = ap.add_argument(
        "--next",
        action="store_true",
        help="print the Agent call of each lane that can take a task group now, and "
        "why each other lane takes none",
    )
    _ = ap.add_argument(
        "--group-size",
        type=int,
        default=None,
        help="with --next: at most N tasks a group (default: the measured fit, else "
        "5; 2 when they run an end-to-end or GUI suite)",
    )
    _ = ap.add_argument(
        "--install-pre-push",
        action="store_true",
        help="write this plugin's pre-push hook into the user-level core.hooksPath "
        "directory (global config only; a repository's or worktree's hooks directory "
        "is refused), keeping an existing pre-push as pre-push.dsp-orig, run after "
        "the guard; no other file there is touched. Run it only on the user's answer. "
        "To remove: delete <hooks>/pre-push and rename pre-push.dsp-orig back if one "
        "was kept",
    )
    return ap


def route_args(marker: Mapping[str, object]) -> RouteArgs:
    """Return the route's arguments a marker records; KeyError without any."""
    args = as_list(marker["args"]) or []
    return parser().parse_args([str(a) for a in args], namespace=RouteArgs())


def route_slug(planning: str) -> str:
    """Return the route's slug: the first 10 hex digits of its planning dir's sha1.

    Args:
        planning: The planning dir as the marker's arguments name it.

    Returns:
        The slug the marker's file name and the monitor's route key share.
    """
    return hashlib.sha1(planning.encode(), usedforsecurity=False).hexdigest()[:10]


def id_name(agent_id: str) -> str:
    """Return the name in an agent id `a<name>-<hash>`, for a meta file without one.

    Args:
        agent_id: The agent id a hook event carries.

    Returns:
        The id without its leading `a` and its trailing hash of 8 or more hex digits.
    """
    return re.sub(r"-[0-9a-f]{8,}$", "", agent_id.removeprefix("a"))


def marker_path(directory: StrPath, planning: str | None = None) -> pathlib.Path | None:
    """Return the route's marker, one per planning dir, else the old one per repository.

    Why: two routes in one repository shared one marker, so the second's --activate
    replaced the first's phase and budgets and the hold counted both routes' spend:
    three false holds in one lane (F93).
    """
    rc, common = git(
        directory, "rev-parse", "--path-format=absolute", "--git-common-dir"
    )
    if rc != 0 or not common:
        return None
    if planning is None:
        return pathlib.Path(common) / MARKER
    slug = route_slug(planning)
    return pathlib.Path(common) / f"dsp-route-{slug}.json"


def default_branch(repo: StrPath) -> str:
    """Return origin's HEAD, else the main worktree's branch, else main or master."""
    rc, ref = git(
        repo, "symbolic-ref", "--quiet", "--short", "refs/remotes/origin/HEAD"
    )
    if rc == 0 and "/" in ref:
        return ref.split("/", 1)[1]
    rc, wt = git(repo, "worktree", "list", "--porcelain")
    for line in wt.split("\n\n")[0].splitlines():
        if line.startswith("branch refs/heads/"):
            return line.removeprefix("branch refs/heads/")
    # a detached main worktree
    for name in ("main", "master"):
        if git(repo, "rev-parse", "--verify", "--quiet", f"refs/heads/{name}")[0] == 0:
            return name
    return "main"


def routes(skip_session: str | None = None) -> list[tuple[str, RegistryEntry]]:
    """Return (session id, registry entry) of each registered session with a marker."""
    out: list[tuple[str, RegistryEntry]] = []
    for f in sorted(REGISTRY.glob("*.json")):
        try:
            parsed = parse_json(f.read_text())
        except ValueError:
            continue
        entry = as_dict(parsed)
        if entry is None:
            continue
        # A `<session>.waits.json` sidecar has no marker, and Path("") is "." (always
        # exists).
        marker = entry.get("marker")
        if f.stem != skip_session and marker and pathlib.Path(str(marker)).exists():
            out.append((f.stem, cast("RegistryEntry", parsed)))
    return out


def load_json(path: pathlib.Path) -> dict[str, object]:
    """Return the JSON object in a file, or an empty one when it holds none."""
    try:
        return as_dict(parse_json(path.read_text())) or {}
    except (OSError, ValueError):
        return {}


def gate_markers() -> list[str]:
    """Return the markers of this account's gate-only repositories that still exist."""
    found: list[str] = []
    for f in sorted(GATES.glob("*.json")):
        marker = load_json(f).get("marker")
        if isinstance(marker, str) and marker and pathlib.Path(marker).is_file():
            found.append(marker)
    return found


def write_atomic(path: pathlib.Path, text: str) -> None:
    """Replace path's contents with text, so a reader never sees a torn file.

    The text goes to `<name>.<pid>.tmp` beside path, which then replaces path; a failed
    write leaves path untouched and removes the temp file. It raises what the write
    raises.
    """
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    try:
        _ = tmp.write_text(text)
        _ = tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def run_time(log: pathlib.Path, first: str) -> float:
    """Return when a gate log's run started: its sha= line's `started=`, else its mtime.

    gate.py writes started= inside the log; a file's mtime moves with `touch` or `cp`,
    so it orders only the logs written before started= existed. push_guard.py and the
    report order the runs of one commit by it: the newest decides.
    """
    if m := re.search(r"\sstarted=(\S+)", first):
        with contextlib.suppress(ValueError):
            return dt.datetime.fromisoformat(m[1]).timestamp()
    return log.stat().st_mtime


def checked(check: Callable[[*Ts], T], *args: *Ts) -> T | None:
    """Return `check(*args)`, or None when it fails.

    A broken check never blocks the call, nor skips the checks after it — a ledger check
    that raised once let a dispatch past the budget hold.
    """
    try:
        return check(*args)
    except (Exception, SystemExit):  # noqa: BLE001
        return None


def failed_closed(check: Callable[[*Ts], T], *args: *Ts) -> tuple[T | None, str | None]:
    """Return `check(*args)` and None, or None and the type of what it raised.

    For a check whose failure must not pass the call (a review post, a gate log write):
    checked's None would read as "nothing to hold". A check stopped at the deadline
    (GitDeadlineError) returns `timed_out()` instead.
    """
    try:
        return check(*args), None
    except GitDeadlineError:
        return None, timed_out()
    except (Exception, SystemExit) as e:  # noqa: BLE001
        return None, type(e).__name__


OUTPUT: contextvars.ContextVar[list[tuple[str, str]] | None] = contextvars.ContextVar(
    "OUTPUT", default=None
)
"""The run's `(event name, line)` context lines `one_output` holds; None: print each."""


def _print_decision(decision: str, reason: str) -> None:
    """Print the PreToolUse hook output of decision (deny or ask) and its reason."""
    print(
        json.dumps(
            {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": decision,
                    "permissionDecisionReason": f"route_state.py (hook): {reason}",
                }
            }
        )
    )


def _print_context(name: str, text: str) -> None:
    """Print the hook output that adds text to the context of hook event `name`."""
    print(
        json.dumps(
            {"hookSpecificOutput": {"hookEventName": name, "additionalContext": text}}
        )
    )


@contextlib.contextmanager
def one_output() -> Generator[None, None, None]:
    """Hold what deny and emit print in the block, and print it as one document.

    On exit: the decision when the block made one, else the context lines joined by
    newlines under the first line's event name, else nothing. Why: the host reads one
    JSON document from a hook, and a deny and a context line printed in one run made
    two.
    """
    lines: list[tuple[str, str]] = []
    token = OUTPUT.set(lines)
    before = LAST_DECISION.get()
    try:
        yield
    finally:
        OUTPUT.reset(token)
        decision = LAST_DECISION.get()
        if decision is not None and decision is not before:
            _print_decision(*decision)
        elif lines:
            _print_context(lines[0][0], "\n".join(text for _, text in lines))


def deny(reason: str, decision: str = "deny") -> int:
    """Print the PreToolUse hook output that denies (or asks about) the call; 0.

    The decision is kept in LAST_DECISION, so the recorder logs what the call printed;
    inside one_output it is printed on the block's exit.
    """
    _ = LAST_DECISION.set((decision, reason))
    if OUTPUT.get() is None:
        _print_decision(decision, reason)
    return 0


def emit(name: str, text: str) -> None:
    """Print the hook output that adds text to the context of hook event `name`.

    Inside one_output the text is held and printed on the block's exit.
    """
    if (lines := OUTPUT.get()) is not None:
        lines.append((name, text))
    else:
        _print_context(name, text)
