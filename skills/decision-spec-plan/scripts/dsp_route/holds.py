# SPDX-License-Identifier: MIT
"""The PreToolUse holds on the lead's dispatches in an active route.

A harvester at rung S (F87), the decision ledger, and the route's budget with each
allowed dispatch's ETA (F74, F83). The hold on a route agent with no route (F79) is the
hook's own: it runs before any route is read.
"""

import contextlib
import io
import itertools
import pathlib
import re
import statistics
from collections.abc import Callable, Iterable, Mapping

import shell_cmd

from .common import (
    ASKED_HOLDS,
    EDITS,
    EXEC,
    HUNT,
    LEDGER_CHECKS,
    PLAN_ID,
    ROUTE_WIDE,
    SCRIPT,
    Budget,
    RegistryEntry,
    RouteArgs,
    StrPath,
    answered_line,
    as_dict,
    as_list,
    budgets,
    checked,
    deny,
    emit,
    git,
    load_json,
    parse_json,
    route_args,
    save_budget,
)
from .spending import phases, spend
from .transcript import (
    answered_since,
    context,
    finished_spans,
    first_finished,
    latest_effort,
    leads,
    recipient_state,
    session_transcripts,
    subagent_transcripts,
    turn_results,
)


def _tool_input(event: Mapping[str, object]) -> dict[str, object]:
    """Return a hook event's tool input, {} without one."""
    return as_dict(event.get("tool_input")) or {}


PYTHON = re.compile(r"python[0-9.]*")
ROUTE_STATE = re.compile(r"(?<!\w)route_state(?!\w)")
MARKER_NAME = re.compile(r"dsp-route.*\.json", re.IGNORECASE)
# route_state.py's modes that write the route's marker
MARKER_MODES = (
    "--activate",
    "--end",
    "--gate-rule",
    "--gate-unrule",
    "--grant",
    "--grant-drop",
    "--gate-only",
    "--install-pre-push",
)
# the account's registry: route sessions' entries and, under gates/, each gate's
REGISTRY_WORD = re.compile(r"(?<![\w-])dsp-routes(?![\w-])")
# the programs that remove or move what they name: one naming the registry turns a
# gate off (a search or a read of it is no hold)
REMOVERS = frozenset({"rm", "rmdir", "mv", "unlink", "shred", "truncate"})
# The programs that only read the files they name, with no output-file operand or
# option: a marker named as their argument, not as a `>` target, is no write. Not
# xxd (its second operand is written), less (`-o`/`--log-file` write a file) nor rg
# (`--pre`, `--hostname-bin` and its config file run a program).
MARKER_READERS = frozenset(
    {
        *("cat", "head", "tail", "more", "jq", "grep", "egrep", "fgrep"),
        *("wc", "diff", "cmp", "ls", "stat", "file", "od"),
        *("md5sum", "sha1sum", "sha256sum"),
    }
)
# A reader's options that write a file (file's compile): a call with one in any word,
# by any abbreviation, is no read. Short options by letter anywhere in a `-` word (a
# `-mC` magic file named C, or an operand `-C` after `--`, counts too).
READER_LONG = {"file": ("--compile",)}
READER_SHORT = {"file": "C"}
# what splits a program text into the words a marker mode is looked for in
TEXT_WORDS = re.compile(r"[\s'\"`,;()\[\]{}]+")
EXCERPT = 100
# the ledger hold lists this many of a round's failing lines; the check lists the rest
LEDGER_LINES = 10
# how the ledger hold opens in the tool_result of the dispatch it denied
LEDGER_HELD = "route_state.py (hook): the decision ledger fails"


def _base(path: str) -> str:
    """Return a path's last component, either separator."""
    return path.replace("\\", "/").rpartition("/")[2]


def _marker_mode(args: Iterable[str]) -> str | None:
    """Return the first of route_state.py's words that names a marker-writing mode.

    Any prefix argparse could expand counts: one it finds ambiguous fails the call.
    """
    return next(
        (
            name
            for name in (w.partition("=")[0] for w in args)
            if len(name) > 2  # noqa: PLR2004 - longer than the `--` flags start with
            and name.startswith("--")
            and any(mode.startswith(name) for mode in MARKER_MODES)
        ),
        None,
    )


def _short(w: str) -> tuple[bool, bool]:
    """Return whether Python's short options run a program string, and take a word.

    `-c` or `-m` runs a string or a module; `-W` or `-X` last in the word takes the
    next word as its value.
    """
    for end, ch in enumerate(w[1:], 2):
        if ch in "cm":
            return True, False
        if ch in "WX":
            return False, end == len(w)
    return False, False


def _runs_unread(args: list[str]) -> bool:
    """Return whether a Python interpreter's words run a program no file holds.

    `-c`, `-m`, `-` or no script word at all: a string, a module or stdin.
    """
    words = iter(args)
    for w in words:
        if w == "-":
            return True
        if w == "--":
            return next(words, None) is None
        if not w.startswith("-"):
            return False
        runs, valued = (
            (False, w == "--check-hash-based-pycs") if w[1] == "-" else _short(w)
        )
        if runs:
            return True
        if valued:
            _ = next(words, None)
    return True


def _marker_file(path: str) -> bool:
    """Return whether an edit of path writes a marker: its name, or its target's.

    Either matches `dsp-route*.json` in any case (a case-folding mount opens the
    marker by any); a path whose symlinks cannot be followed (a loop) counts.
    """
    if MARKER_NAME.fullmatch(_base(path)):
        return True
    p = pathlib.Path(path)
    try:
        try:
            target = p.resolve(strict=True)
        except FileNotFoundError:
            target = p.resolve()
    except (OSError, RuntimeError, ValueError):
        return True
    return MARKER_NAME.fullmatch(target.name) is not None


def _reads_only(c: shell_cmd.Cmd) -> bool:
    """Return whether c is a reader (MARKER_READERS) with no word an option that writes.

    Every word is scanned, `--` and the words after it too.
    """
    if c.name not in MARKER_READERS:
        return False
    longs, shorts = READER_LONG.get(c.name, ()), READER_SHORT.get(c.name, "")
    for w in c.argv[1:]:
        name = w.partition("=")[0]
        if name.startswith("--"):
            if len(name) > 2 and any(o.startswith(name) for o in longs):  # noqa: PLR2004
                return False
        elif w.startswith("-") and set(w[1:]) & set(shorts):
            return False
    return True


def _marker_named(c: shell_cmd.Cmd) -> str | None:
    """Return how c names a marker file: a `>` target it writes, or a non-reader's word.

    A word is the file, or names it as an option's value (`--log-file=<marker>`): the
    program may write it or run one that does, or only read it (`rg`, `less`), so
    the text says what is known, the name and that no plain read was found.
    """
    for op, w in c.redirects:
        if ">" in op and MARKER_NAME.fullmatch(_base(w.text)):
            return f"writes {w.text}, a route marker"
    if _reads_only(c):
        return None
    word = next(
        (
            w
            for w in c.argv
            if any(MARKER_NAME.fullmatch(_base(v)) for v in (w, w.partition("=")[2]))
        ),
        None,
    )
    if word is None:
        return None
    return (
        f"names {word}, a route marker, and the check cannot read that as a plain read"
    )


def _bash_writes_marker(command: str) -> str | None:
    """Return how a Bash command would write the route's marker (marker_write)."""
    cmds = [c for _, c in shell_cmd.events(command) if isinstance(c, shell_cmd.Cmd)]
    texts = [
        command,
        *(
            t
            for c in cmds
            for t in (*c.argv, *(w.text for _, w in c.redirects), c.fed_text or "")
        ),
    ]
    named = any(ROUTE_STATE.search(t) for t in texts)
    # a mode word anywhere in the call's text: a program string may hold its argv
    mode = _marker_mode(w for t in texts for w in TEXT_WORDS.split(t))
    for c in cmds:
        argv = c.argv
        part = " ".join(argv)[:EXCERPT]
        if how := _marker_named(c):
            return f"`{part}` {how}"
        bases = [_base(w) for w in argv]
        if "route_state.py" in bases and (
            word := _marker_mode(argv[bases.index("route_state.py") + 1 :])
        ):
            return f"`{part}` runs route_state.py's {word}, which writes the marker"
        python = next((i for i, b in enumerate(bases) if PYTHON.fullmatch(b)), None)
        if mode and named and python is not None and _runs_unread(argv[python + 1 :]):
            return (
                f"`{part}` runs a Python program, in a call that names route_state "
                f"and {mode}, which writes the marker"
            )
    return None


def marker_write(event: Mapping[str, object]) -> str | None:
    """Return how a call would write the route's marker (an agent's is refused).

    An edit tool's file, or the file its symlinks reach, named `dsp-route*.json` in
    any case. A Bash call where, in any simple command the shell reader finds
    (wrappers and `bash -c` bodies included), such a file is a `>` redirect's target
    or a word of a program that is no reader (MARKER_READERS) or is one with an option
    that writes a file (`file -C`); the words after the
    first whose base name is route_state.py name a marker-writing mode by any
    abbreviation; or a Python interpreter runs a string, module or stdin in a call
    whose text names route_state and a marker-writing mode. A read is no write: a
    reader of the marker, or `python3 -c 'import route_state'`, runs. A part the
    reader cannot read is the outward check's unknown, which runs. Not seen: a renamed
    copy of the script; a program, or a `-c` body, that builds the script's or the
    marker's name or a mode word, or writes the marker itself; a hard link made earlier
    under another name. The check catches an agent's mistake; it is not a sandbox.
    """
    tool_input = _tool_input(event)
    if event.get("tool_name") in EDITS:
        path = str(tool_input.get("file_path") or tool_input.get("notebook_path") or "")
        if not _marker_file(path):
            return None
        return f"{event['tool_name']} of {path} edits a route marker"
    if event.get("tool_name") != "Bash":
        return None
    return _bash_writes_marker(str(tool_input.get("command") or ""))


def gate_state_write(event: Mapping[str, object]) -> str | None:
    """Return how a call would turn a gate off or change its state (--gate-only).

    marker_write (the gate's marker and its entry are both named `dsp-route*.json`,
    and `--gate-only` is a marker-writing mode), or a call that names the registry
    `dsp-routes` as an edit tool's file, a `>` target, or a word of a program that
    removes or moves files (REMOVERS). Like marker_write it catches a mistake; it is
    not a sandbox.
    """
    if how := marker_write(event):
        return how
    tool_input = _tool_input(event)
    if event.get("tool_name") in EDITS:
        path = str(tool_input.get("file_path") or tool_input.get("notebook_path") or "")
        hit = REGISTRY_WORD.search(path)
        return (
            f"{event['tool_name']} of {path} edits the routes' registry"
            if hit
            else None
        )
    if event.get("tool_name") != "Bash":
        return None
    for _, c in shell_cmd.events(str(tool_input.get("command") or "")):
        if not isinstance(c, shell_cmd.Cmd):
            continue
        words = [w.text for op, w in c.redirects if ">" in op]
        words += c.argv if c.name in REMOVERS else []
        if word := next((w for w in words if REGISTRY_WORD.search(w)), None):
            part = " ".join(c.argv)[:EXCERPT]
            return f"`{part}` names {word}, the registry that holds a gate's entry"
    return None


# Each SendMessage call's recipient state, read once for both checks of the call
RECIPIENTS: dict[tuple[str, str], tuple[str, str, str]] = {}


def _recipient(
    event: Mapping[str, object], entry: RegistryEntry
) -> tuple[str, tuple[str, str, str]] | None:
    """Return the lead's message's recipient and its recipient_state, else None.

    One transcript pass a call, whichever check reads it first.
    """
    to = str(_tool_input(event).get("to") or "")
    if event.get("tool_name") != "SendMessage" or not to:
        return None
    call = str(event.get("tool_use_id") or "")
    if (call, to) not in RECIPIENTS:
        paths = leads(event, pathlib.Path(entry["marker"]))
        RECIPIENTS[call, to] = recipient_state(paths, to, skip=call)
    return to, RECIPIENTS[call, to]


def dead_recipient(event: Mapping[str, object], entry: RegistryEntry) -> str | None:
    """Return the refusal of the lead's message to an ended agent, else None (F64)."""
    found = _recipient(event, entry)
    if found is None or found[1][0] != "ended":
        return None
    to, (_, stamp, reason) = found
    return (
        f"{to} stopped for good at {stamp} ({reason or 'its run failed'}): its idle "
        "notice says its run ended, and a message never reaches it — after a spend "
        "limit one lead messaged such an agent twice and reported it running for 20 "
        "min. Dispatch a fresh agent with its brief, told to continue from its file's "
        "end (SKILL.md, F64)."
    )


def returned_recipient(event: Mapping[str, object], entry: RegistryEntry) -> str | None:
    """Return the line on the lead's first message to a returned `exec-` agent.

    Its latest idle notice since its dispatch is a return, with no message from the
    lead after it: the state alone decides, never the message's text, so the line
    comes once a return (F46). Else None.
    """
    if event.get("agent_id") or not isinstance(_tool_input(event).get("message"), str):
        return None
    found = _recipient(event, entry)
    if found is None or not found[0].startswith(EXEC) or found[1][0] != "returned":
        return None
    to, (_, stamp, _) = found
    return (
        f"route_state.py (hook): {to} returned at {stamp}. A message to a returned "
        "group only answers the question or blocker its return stopped on, asks for "
        "the rest of a cut-off return, or resumes it after a limit; a next task, a fix "
        "round or a ruling to apply after a done return goes to a fresh exec- agent "
        "from its checkpoint (`--next` prints the call; execution.md, F46). This "
        "message was already delivered."
    )


SEAT_PREFIXES = ("hunt-state-", "hunt-product-", "hunt-fixreg-")
SEAT_LIMIT = 150_000  # tokens of context past which a review seat is never resumed


def stale_seat(event: Mapping[str, object], entry: RegistryEntry) -> str | None:
    """Return the refusal of the lead's message to a review seat past SEAT_LIMIT.

    A seat is a pre-push pair name or a name review-rounds.json records as a seat; its
    transcript is the newest subagent transcript of that name among the route's leads,
    one not found passes (a false pass costs tokens, never publishes). The sins' seats,
    task groups and every other agent are untouched.
    """
    from . import rounds

    to = str(_tool_input(event).get("to") or "")
    if event.get("tool_name") != "SendMessage" or not to:
        return None
    if not to.startswith(SEAT_PREFIXES) and to not in rounds.seats(
        entry["planning_dir"]
    ):
        return None
    seats = [
        path
        for lead in leads(event, pathlib.Path(entry["marker"]))
        for path, _label, name in subagent_transcripts(lead, None)
        if name == to
    ]
    if not seats:
        return None
    k = context(max(seats, key=lambda p: p.stat().st_mtime))
    if k <= SEAT_LIMIT:
        return None
    return (
        f"{to} is a pre-push review seat at {k // 1000}k tokens of context, past "
        f"{SEAT_LIMIT // 1000}k: a resumed seat re-reads all of it each turn, and "
        "resumed reviewers ran at 5.5–9× the median reviewer. Dispatch a fresh seat "
        "told to continue from its report (execution.md, failure-modes F113)."
    )


ROUND_HELD = (
    "review round {next} on {branch} — this push has had {n} review rounds "
    "({heads}); execution.md caps the pre-push review at three, then the user. Open "
    "findings: {found}; the newest round's reports: {reports}. Spend: review seats "
    "{r} over {n} rounds; the route {s} since round 1 ({at}). Ask the user "
    'once, with these findings and this spend (AskUserQuestion, header "Review '
    'rounds"): **waive** the review (`route_state.py <planning-dir> --activate '
    '--review off --quote "<their words>"`; `--sins off` when the sins are on), '
    "**one more** round (`--review more --quote …`), or **rethink** the change "
    "(`--review rethink --quote …`). Each answer is checked against the user's own "
    "words."
)


def round_hold(event: Mapping[str, object], entry: RegistryEntry) -> str | None:
    """Return the deny of a review dispatch past its cycle's allowed rounds, else None.

    A dispatch at the HEAD of an open round of the cycle (the pair's second seat, a
    seat continued before the verdict) is never held; a new round past the allowed
    count is, its findings and spend named for the user's answer. A message to a seat
    of a closed round is such a dispatch. The spend is read only for a held dispatch.
    """
    from . import rounds

    planning = entry["planning_dir"]
    if not rounds.review_dispatch(event, planning):
        return None
    cyc = rounds.event_cycle(event, entry)
    if cyc is None:
        return None
    state = rounds.load(planning)
    mine, _ = rounds.counted(state, cyc)
    if any(r.get("head") == cyc.head and rounds.is_open(planning, r) for r in mine):
        return None
    n, allowed = rounds.count(state, cyc)
    if n < allowed:
        return None
    return _round_held(event, entry, cyc.branch, mine)


def _round_held(
    event: Mapping[str, object],
    entry: RegistryEntry,
    branch: str,
    mine: list[dict[str, object]],
) -> str:
    """Return ROUND_HELD filled for the cycle's counted rounds mine (one at least).

    The hold is already decided: each part read for its text falls back to
    `unreadable` on its own, so no failed read lets the round run.
    """
    reviews = pathlib.Path(entry["planning_dir"]) / "reviews"
    first = str(mine[0].get("at"))

    def found() -> str:
        for rnd in reversed(mine):
            verdict = reviews / f"{rnd.get('stem')}-verdict.md"
            if verdict.is_file():
                # the stamp is a line of the first 10: reviewed=<sha> base=<sha>
                # blocking=<n>; one pattern without nesting reads agent-written text
                with verdict.open(errors="replace") as lines:
                    for _, ln in zip(range(10), lines, strict=False):
                        if b := re.search(r"(?:^|[ \t])blocking=(\S*)", ln):
                            return f"{verdict}: blocking={b[1]}"
                return f"{verdict}: blocking=?"
        return "no verdict yet"

    def reports() -> str:
        folder = reviews / str(mine[-1].get("stem"))
        return ", ".join(sorted(str(p) for p in folder.rglob("*") if p.is_file()))

    def seat_spend() -> str:
        import usage_report  # lazily: a held dispatch alone prices the seats (TID253)

        seats = {str(s) for r in mine for s in as_list(r.get("seats")) or []}
        seen = set[pathlib.Path]()
        r = 0.0
        for path in leads(event, pathlib.Path(entry["marker"])):
            _, agents, _ = usage_report.route_cost(path, first, seen=seen)
            r += sum(a["units"] for a in agents if a["name"] in seats)
        return f"{r / 1e6:.1f}M"

    def route_spend() -> str:
        marker = pathlib.Path(entry["marker"])
        phase = route_args(load_json(marker)).phase
        return f"{spend(leads(event, marker), first, phase) / 1e6:.1f}M"

    return ROUND_HELD.format(
        next=len(mine) + 1,
        branch=branch,
        n=len(mine),
        heads=", ".join(str(x.get("head"))[:12] for x in mine),
        found=_or_unreadable(found),
        reports=_or_unreadable(reports) or "none",
        r=_or_unreadable(seat_spend),
        s=_or_unreadable(route_spend),
        at=first,
    )


def _or_unreadable(read: Callable[[], str]) -> str:
    """Return what read returns, or `unreadable` when it raises."""
    try:
        return read()
    except Exception:  # noqa: BLE001 — a part of a decided hold's text, never its decision
        return "unreadable"


def s_harvester(event: Mapping[str, object], entry: RegistryEntry) -> bool:
    """Return whether the lead dispatches a harvester on a rung-S route (F87).

    At S the lead harvests itself. A harvest named in the dispatch counts, not a task
    group, verifier or hunter whose work names one (`Fix harvest-date parsing`, `Hunt
    the harvest code`) or a review of harvested findings.
    """
    if event.get("tool_name") != "Agent":
        return False
    dispatch = _tool_input(event)
    name = str(dispatch.get("name") or "")
    if name.startswith((EXEC, "verify-", HUNT)):
        return False
    text = f"{name} {dispatch.get('description') or ''}"
    rung = load_json(pathlib.Path(entry["marker"])).get("rung")
    return rung == "S" and bool(
        re.search(r"\bharvest(?:ers?|ing|s)?\b", text, re.IGNORECASE)
    )


def effort_line(
    event: Mapping[str, object], paths: Iterable[pathlib.Path]
) -> str | None:
    """Return the line naming an Agent call's effort when it is not high, else None.

    Its own `effort`, else the lead's latest record's: a dispatch at another effort
    than the route roles' is named, never held; an effort that cannot be read says
    nothing.
    """
    if event.get("tool_name") != "Agent":
        return None
    effort = _tool_input(event).get("effort")
    if not (isinstance(effort, str) and effort):
        effort = next((e for p in paths if (e := latest_effort(p))), None)
    if effort is None or effort == "high":
        return None
    return (
        f"route_state.py (hook): this dispatch runs at effort {effort}; route roles "
        "run at high (SKILL.md)"
    )


def _runs_gate(c: shell_cmd.Cmd) -> bool:
    """Return whether a command runs gate.py, as its program or its first argument."""
    return "gate.py" in (w.rpartition("/")[2] for w in c.argv[:2])


def _runs_setup(c: shell_cmd.Cmd) -> bool:
    """Return whether a command runs `npm`, `make setup`, `./setup*` or gate.py."""
    argv = c.argv
    return bool(argv) and (
        c.name == "npm"
        or (c.name == "make" and argv[1:2] == ["setup"])
        or argv[0].startswith("./setup")
        or _runs_gate(c)
    )


# gate.py's --repo and the prefixes argparse takes for it
REPO_OPTION = frozenset({"--r", "--re", "--rep", "--repo"})


def _gate_dir(c: shell_cmd.Cmd, cwd: str) -> str | None:
    """Return the directory a gate.py command runs its gate in, None when computed.

    Its last `--repo DIR` or `--repo=DIR` before `--` (a relative one under cwd),
    else cwd, as gate.py's parser reads them; any word there with an expansion, or a
    `~`, is None: the directory is then not read.
    """
    at = next(i for i, w in enumerate(c.argv[:2]) if w.rpartition("/")[2] == "gate.py")
    words = list(
        itertools.takewhile(
            lambda w: not (w.static and w.text == "--"), c.words[at + 1 :]
        )
    )
    if not all(w.static for w in words):
        return None
    found = cwd
    for k, w in enumerate(words):
        name, eq, value = w.text.partition("=")
        if name not in REPO_OPTION:
            continue
        if not eq:
            value = words[k + 1].text if k + 1 < len(words) else ""
        if value.startswith("~"):
            return None
        found = str(pathlib.Path(cwd, value))
    return found


def _main_checkout(path: str, repo: str) -> bool:
    """Return whether path lies in the main worktree of repo's repository."""
    where = ("rev-parse", "--path-format=absolute", "--git-common-dir", "--git-dir")
    rc, here = git(path, *where)
    _, own = git(repo, *where)
    common, _, gitdir = here.partition("\n")
    if rc or not own or common != own.splitlines()[0]:
        return False
    return gitdir == common  # else a linked worktree: a lane's


def setup_line(event: Mapping[str, object], repo: str) -> str | None:
    """Return the line on the lead's build or setup run in the route's main checkout.

    A part the shell reader reads runs `npm`, `make setup` or `./setup*` with the
    event's cwd, or gate.py in the foreground with the directory it gates
    (_gate_dir), in the main worktree of repo's repository (not a linked one): a
    task's build belongs to its group, in its lane's worktree. Else None: a gate the
    lead runs on a lane's worktree, or in the background, is no setup run. This
    replaces the cwd-only test, which named a gate run from the main checkout on a
    lane's worktree.
    """
    cwd = event.get("cwd")
    if event.get("tool_name") != "Bash" or event.get("agent_id") or not cwd:
        return None
    tool_input = _tool_input(event)
    background = tool_input.get("run_in_background") is True
    dirs: list[str] = []
    for _, c in shell_cmd.events(str(tool_input.get("command") or "")):
        if not (isinstance(c, shell_cmd.Cmd) and _runs_setup(c)):
            continue
        if not _runs_gate(c):
            dirs.append(str(cwd))
        elif not background and (where := _gate_dir(c, str(cwd))) is not None:
            dirs.append(where)
    if not any(_main_checkout(d, repo) for d in dict.fromkeys(dirs)):
        return None
    return (
        "route_state.py (hook): execution belongs to an exec- group in a lane worktree "
        "(execution.md)"
    )


# The lead's line on its own background call: what to do until the call ends.
WAIT_LINE = (
    "route_state.py (hook): this runs in the background and its end wakes you. Until "
    "then take the route's next independent item — a returned agent's work to rule, "
    "the next ready item's harvest or preflight, a ready lane, the planning files — "
    "and end the turn only when none is left; never a build, suite or benchmark of "
    "your own beside it, nor a file this job or a running agent reads or writes "
    '(execution.md, "While a job or an agent runs").'
)


def wait_line(event: Mapping[str, object]) -> str | None:
    """Return WAIT_LINE on the lead's Bash call run in the background, else None.

    Only the boolean `run_in_background: true` counts; any other value, a string
    "true" included, says nothing.
    """
    if event.get("tool_name") != "Bash" or event.get("agent_id"):
        return None
    return WAIT_LINE if _tool_input(event).get("run_in_background") is True else None


def _verifier_hold(
    tool_input: Mapping[str, object], d: pathlib.Path, planning_dir: str, script: str
) -> str | None:
    """Return why a `verify-` dispatch's prompt is not one decision_check.py wrote."""
    prompt = str(tool_input.get("prompt") or "").strip()
    reviews = pathlib.Path(planning_dir) / "reviews"
    # the phase's, a review round's (`<round>/verify/`), a sins run's or its slice's
    files = [
        *d.glob("**/verify/*.prompt.md"),
        *reviews.glob("**/verify/*.prompt.md"),
    ]
    written = {p.read_text(errors="replace").strip() for p in files}
    if prompt in written:
        return None
    return (
        "a verifier's prompt is the file `decision_check.py --verifier R<n> --sha "
        "<commit>` wrote, unchanged: the finding and the commit, with no SETTLED list, "
        f"rationale or reviewer name ({script}; failure-modes F86)."
    )


def ledger_hold(event: Mapping[str, object], entry: RegistryEntry) -> str | None:
    """Return why the decision ledger holds an `exec-` or `verify-` dispatch."""
    import decision_check

    marker = as_dict(parse_json(pathlib.Path(entry["marker"]).read_text())) or {}
    phase = route_args(marker).phase
    d = pathlib.Path(entry["planning_dir"]) / "decisions" / f"phase{phase}"
    tool_input = _tool_input(event)
    script = pathlib.Path(decision_check.__file__).resolve()
    if str(tool_input.get("name") or "").startswith("verify-"):
        return _verifier_hold(tool_input, d, entry["planning_dir"], str(script))
    ledger = as_dict(marker.get("ledger")) or {}
    # the phase's index when bound, and each review round's own index unless it
    # predates the phase's first activation
    rounds = [d] if ledger.get(phase) else []
    rounds += [
        i.parent
        for i in sorted(d.glob("*/00-index.md"))
        if ledger.get(f"{phase}/{i.parent.name}", True)
    ]
    held: list[str] = []
    told: list[str] | None = None
    for r in rounds:
        if not (r / "00-index.md").exists():
            continue
        if not (fails := round_fails(r, marker, coverage=False)):
            continue
        if told is None:
            told = [
                t
                for t in turn_results(str(event.get("session_id") or ""))
                if LEDGER_HELD in t
            ]
        # the turn's earlier hold listed this round: its lines are in the lead's view
        if any(f"`{script} {r}`" in t for t in told):
            held.append(f"the decision ledger still fails {script} {r} (listed above)")
            continue
        lines = fails.splitlines()
        more = len(lines) - LEDGER_LINES
        held.append(
            f"the decision ledger fails `{script} {r}` — fix each line, then "
            "dispatch:\n"
            + "\n".join(lines[:LEDGER_LINES])
            + (f"\nand {more} more; run {script} {r}" if more > 0 else "")
        )
    return "\n".join(held) or None


def _reviews(entry: RegistryEntry) -> tuple[dict[str, object], list[pathlib.Path]]:
    """Return the route's marker and its phase's rounds whose index records a review."""
    import decision_check

    marker = as_dict(parse_json(pathlib.Path(entry["marker"]).read_text())) or {}
    phase = route_args(marker).phase
    d = pathlib.Path(entry["planning_dir"]) / "decisions" / f"phase{phase}"
    return marker, [
        i.parent
        for i in [d / "00-index.md", *sorted(d.glob("*/00-index.md"))]
        if i.exists() and decision_check.REVIEW.search(i.read_text(errors="replace"))
    ]


def unrecorded_review(entry: RegistryEntry) -> str | None:
    """Return why the route holds a review that no index records, else None (F104).

    A review itself (`gh pr review`, a POST to a pull request's reviews, a review
    mutation) needs a decision document for its check to read.
    """
    marker, reviews = _reviews(entry)
    if reviews:
        return None
    return (
        f"no decision document of phase {route_args(marker).phase} records the review. "
        "Record its range (`> **Review**: `<base-sha>..<head-sha>`` in the round's "
        "index, templates.md §1) with its verdict and Coverage, then post (F104)."
    )


def review_hold(entry: RegistryEntry) -> str | None:
    """Return why the route holds a review comment, else None (F104).

    Each round of the phase whose index records a review (`**Review**`) must pass
    decision_check.py. Where none records one, only a review itself is held
    (unrecorded_review): other comments answer a ticket or a reviewer, and a guard on
    every comment teaches agents to route around it (F96).
    """
    import decision_check

    marker, reviews = _reviews(entry)
    script = pathlib.Path(decision_check.__file__).resolve()
    held = [
        f"the review's decision document fails `{script} {r}` — fix each line, then "
        "post. A verdict rests on the files read and the probes run; while one is "
        "missing it says unfinished (templates.md §1, tasks.md):\n" + fails
        for r in reviews
        if (fails := round_fails(r, marker))
    ]
    return "\n".join(held) or None


def round_fails(
    r: pathlib.Path, marker: Mapping[str, object], *, coverage: bool = True
) -> str | None:
    """Return decision_check.py's output on round r when it fails, else None.

    A review's range is read in the route's repository (F104); `coverage` False leaves
    a review's Coverage unchecked.
    """
    import decision_check

    route = route_args(marker)
    ledger = as_dict(marker.get("ledger")) or {}
    legacy = (
        [] if ledger.get(f"{route.phase}#checks") == LEDGER_CHECKS else ["--legacy"]
    )
    repo = ["--repo", route.repo] if route.repo else []
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = decision_check.main(
            [str(r), "--rung", str(marker.get("rung") or "M"), *legacy, *repo],
            coverage=coverage,
        )
    return out.getvalue().strip() if code == 1 else None


def base_hold(
    event: Mapping[str, object],
    planning_dir: StrPath,
    route: RouteArgs,
    found: list[Budget],
) -> str | None:
    """Return what moved under the round, unless the user's latest choice covers it.

    What moved is report.moved_under's. Pin and merge cover any move, catch-up the
    moves it was recorded with (F91). A choice is an answered `--base` record: one the
    lead recorded and never asked covers nothing (F74).
    """
    from .report import round_moved

    # a check that raises holds nothing, and leaves the budget's own checks standing
    moved = checked(round_moved, planning_dir, route)
    if not moved:
        return None
    choice = next(
        (
            b
            for b in reversed(found)
            if b.get("base") and (b.get("answered") or _answer(event, b))
        ),
        None,
    )
    how = choice.get("base") if choice else None
    if how in ("pin", "merge"):
        return None
    if how == "catch-up" and choice and set(moved) <= set(choice.get("moved") or []):
        return None
    return (
        "what this round was planned on moved, as of the last fetch:\n"
        + "\n".join(f"  {ln}" for ln in moved)
        + "\nAsk the user with the budget: pin (build on the recorded base), catch up "
        "(re-check each ruling on the moved ref and re-plan, priced) or track by merge "
        "(merge the base into each lane as it goes); record the answer with `python3 "
        f'{SCRIPT} --budget "<route>" --estimate <M> --base pin|catch-up|merge`. One '
        "route's report flagged a moved base seven times, no lead raised it, and the "
        "catch-up rounds cost 44.8M (F91)."
    )


def _answer(event: Mapping[str, object], b: Budget) -> str | None:
    """Return when the user answered the budget in the session that recorded it."""
    # Only the recording session's transcripts: a new session's "read the handoff
    # and proceed" once approved a figure that session never told the user (F74). A
    # session with no prompt of the user's answers only its own dispatches
    # (headless `claude -p`).
    recorder = b.get("session") or ""
    rec = session_transcripts(recorder)
    answered = answered_since(rec, b["at"], b["estimate"], b["label"]) if rec else None
    if answered == b["at"] and recorder != event.get("session_id"):
        return None
    return answered


def _unanswered(event: Mapping[str, object], b: Budget, head: str, record: str) -> str:
    """Return the refusal of a dispatch whose budget the user has not answered."""
    return (
        f"{head}: the user has not answered it in the lead session that recorded "
        "it. Tell them the figure and wait for their answer before dispatching"
        + (
            " — or, the user gone from that session, record it again from this "
            f"one with {record}."
            if b.get("session") != event.get("session_id")
            else "."
        )
        + f" Their answer counts when the question holds {ASKED_HOLDS}."
    )


def _told(
    marker: Mapping[str, object], found: list[Budget], paths: Iterable[pathlib.Path]
) -> bool:
    """Return whether the latest record is told, not asked: at S, with no base choice.

    The first record, or one made before the route's first `exec-` agent finished, as
    the ETA reads finished task groups. A base choice, and a raise after a return, are
    asked at every rung: a re-record once reset the 125% window unasked (F74).
    """
    b = found[-1]
    if marker.get("rung") != "S" or b.get("base"):
        return False
    if len(found) == 1:
        return True
    first = first_finished(paths, EXEC)
    return first is None or b["at"] < first


def gate_dispatch(event: Mapping[str, object], entry: RegistryEntry) -> int:
    """Hold an `exec-` or `hunt-` dispatch to the budget; give an `exec-` one its ETA.

    Held until the route's budget is recorded and the user answered it in the lead
    session that recorded it — at S, a record made before the first task group
    returned is enough — and once the route's spend since its first record passes 125%
    of the latest total (execution.md, F74); an allowed one gets its ETA (F83). One
    budget a route: a hand-over to a new lead session keeps it (F74). Under the user's
    live budget grant a figure at or below its ceiling needs no answer, and the hold
    comes past that ceiling instead. A raise not yet answered holds only past the line
    the last answered figure set, or the grant's ceiling.

    Returns:
        The hook's exit code, always 0.
    """
    path = pathlib.Path(entry["marker"])
    marker = as_dict(parse_json(path.read_text())) or {}
    route = route_args(marker)
    phase = route.phase
    found = budgets(entry["planning_dir"], marker, phase)
    record = f'`python3 {SCRIPT} --budget "<route>" --estimate <M>`'
    if not found:
        return deny(
            f"phase {phase} has no budget. Price the route's total per costs.md "
            "(the lead, every review and agent of the stages left, the task groups at "
            "the group median, a seven-sins review at L's phase end), record it with "
            f"{record}, tell the user the figure and wait for their answer — at S, "
            "tell them and go on (execution.md)."
        )
    b = found[-1]
    # a route-wide record counts every phase's agents
    scope = found[0]["phase"]
    name = str(_tool_input(event).get("name") or "")
    if scope != ROUTE_WIDE and phases(name) - {str(phase)}:
        # spend() leaves another phase's agents out, so one dispatched here would run
        # uncounted
        return deny(
            f"{name} names another phase than this route's phase {phase}: activate "
            "that phase (`--activate --phase <P>`) and record its budget first (F74)."
        )
    paths = leads(event, path)
    head = f"budget '{b['label']}' ({b['estimate']:g}M, recorded {b['at']})"
    if held := base_hold(event, entry["planning_dir"], route, found):
        return deny(f"{head}: {held}")
    from . import grants  # lazily (TID253)

    # a figure at or under the user's granted ceiling is told, and the ceiling
    # replaces the 125% line; a record past it is asked as without a grant
    g = grants.budget_grant(marker)
    top = grants.ceiling(g, found) if g else None
    under = (
        f"grant {g.get('id')}'s ceiling of {top:g}M"
        if g and top is not None and b["estimate"] <= top
        else ""
    )
    # a kept answer's line is the figure the user answered, never the kept one's
    line = top if under and top is not None else answered_line(b)
    pending = False
    if not (b.get("answered") or under or _told(marker, found, paths)):
        answered = _answer(event, b)
        if answered and answered != b["at"]:
            # a user's answer is kept with the record, so a hand-over to a new lead
            # session asks nothing again; a headless session's pass is its own and is
            # never kept
            save_budget(entry["planning_dir"], marker, {**b, "answered": answered})
        # an unanswered raise holds only past the line the user's last answer set
        kept = None if answered else grants.pending_line(marker, found)
        if not answered and kept is None:
            return deny(_unanswered(event, b, head, record))
        line, pending = (line, False) if kept is None else (kept, True)
    # one budget a route: spend counts from its first record, and a raise moves only
    # the ceiling, never the base (F74)
    used = spend(paths, found[0]["at"], scope)
    if used > line * 1e6:
        return deny(
            _unanswered(event, b, head, record)
            if pending
            else f"{head}: {used / 1e6:.1f}M spent since the first record "
            f"({found[0]['at']}) — {f'past {under}' if under else 'more than 25% over'}"
            f". Record the route's new total "
            f"with {record}, tell the user what ran over and why, and wait for their "
            "answer (F74)."
        )
    if pending:
        emit(
            "PreToolUse",
            f"the pending raise to {b['estimate']:g}M is still to be asked",
        )
    # an ETA is task-group arithmetic: only an `exec-` dispatch gets one, and only
    # with a finished agent of its kind to measure it on
    if name.startswith(EXEC) and (told := eta(paths, name, entry["planning_dir"])):
        emit("PreToolUse", told)
    return 0


def lane_of(name: str) -> str | None:
    """Return the plan id an agent's name names, else None."""
    found = PLAN_ID.search(name)
    return found[0] if found else None


def gate_minutes(planning_dir: StrPath, lane: str) -> tuple[float, float] | None:
    """Return the minutes of the lane's plan's gates, or None.

    As (a group runs, the lead or CI runs).
    """
    import plan_lint

    plans = pathlib.Path(planning_dir) / "plans"
    plan = next(iter([*sorted(plans.glob(f"{lane}-*.md")), plans / f"{lane}.md"]))
    found = plan.exists() and plan_lint.gates(plan.read_text(errors="replace"))
    if not found:
        return None
    own = sum(m or 0 for _, m, runs in found if runs == "group")
    return own, sum(m or 0 for _, m, runs in found if runs != "group")


def eta(
    paths: Iterable[pathlib.Path], name: str, planning_dir: StrPath | None = None
) -> str:
    """Return the `exec-` dispatch `name`'s ETA (F83), "" with no figure to give.

    The median minutes of the route's finished agents of its kind — integrators
    (`exec-wave*`) or task groups — its lane's first, and the minutes of the gates its
    lane's plan names. With no finished agent of its kind there is no ETA: the gates'
    minutes alone are no figure for the group.
    """
    work = eta_work(paths, name)
    return work + gates_line(planning_dir, lane_of(name)) if work else ""


def gates_line(planning_dir: StrPath | None, lane: str | None) -> str:
    """Return the ETA's note of the minutes of the lane's plan's gates, "" without."""
    found = checked(gate_minutes, planning_dir, lane) if planning_dir and lane else None
    if not found:
        return ""
    own, other = found
    return (
        f" Its plan's gates: {own:g} min in the group that runs them, {other:g} min "
        "the lead's or CI's that the lane waits on — add them to that group's figure; "
        "the median alone said 77 min for a group that ran 341 (F83)."
    )


def eta_work(paths: Iterable[pathlib.Path], name: str) -> str:
    """Return the ETA's median minutes of the route's finished agents of its kind.

    "" while none has finished: a line that only says so told the user nothing.
    """
    wave = name.startswith(EXEC + "wave")
    kind = "integrator" if wave else "task group"
    spans = [
        (lane_of(agent), minutes)
        for agent, minutes in finished_spans(
            paths,
            lambda a: a.startswith(EXEC) and a.startswith(EXEC + "wave") == wave,
        )
    ]
    route = [m for _, m in spans]
    if not route:
        return ""
    lane = lane_of(name)
    mine = [m for own, m in spans if lane and own == lane]
    n = len(mine or route)
    finished = f"{n} finished {kind}{'' if n == 1 else 's'}"
    source = (
        f"the lane median of lane {lane}'s {finished} (route median "
        f"{statistics.median(route):.0f} min of {len(route)})"
        if mine
        else f"the route median of its {finished}"
    )
    return (
        f"ETA {name}: about {statistics.median(mine or route):.0f} min, {source}. "
        "Tell the user with this dispatch: this ETA and, for a lane, this × its groups "
        "left (F83)."
    )
