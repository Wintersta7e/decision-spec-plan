# SPDX-License-Identifier: MIT
"""Evidence of repeated work: procedures run by hand in this project's sessions.

The miner reads this project's own Claude Code transcripts, the lead's Bash commands
only: the *.jsonl files directly in ~/.claude/projects/<dir>/ of each worktree of the
project, changed in the last --days days (default 30); subagent and SDK transcripts are
counted, never read. It also reads CLAUDE.md, AGENTS.md and .claude/CLAUDE.md at the
project's top level, and the project skills in .claude/skills/. Each command is reduced
to a signature, a program and at most its subcommand or host; no other word of a
command reaches the output.

It prints, in order: each `section` of an instruction file holding 3 steps or more; at
most 3 `candidate` procedures, each with one indented line per repeated window; `covered
by <name>` for a procedure a project skill already lists; `declined <name>` for every
skill the user declined; `no candidates` when none is printed; and last, always, the
count line `read=<n> ... candidates=<n>`. --json prints one object of the same content.

--decline NAME records that the user declined the skill NAME, with the signatures it
covered (--steps), in ~/.claude/project-upkeep/<project-key>/declined.json; a procedure
sharing 3 consecutive steps with a declined one is not proposed again. An unreadable
store is reported, read as empty, and never written over. Remove the file by hand to
forget every decline.

Exit codes: 0 when a run completed, candidates or not; 2 on bad arguments, a --project
that is no directory, or a decline refused because the store is unreadable.

A session is a list of segments: a step discarded because it ran in another repository
ends a segment, so no window of steps spans work done elsewhere.
"""

import argparse
import json
import os
import re
import shlex
import sys
from collections import defaultdict
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from itertools import chain, islice, pairwise
from pathlib import Path
from typing import NamedTuple, cast

# `python -I` (and PYTHONSAFEPATH) leave the script's own directory off sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import upkeep_support

# a procedure holds 3 to 6 distinct steps
MIN_WINDOW = 3
MAX_WINDOW = 6
# a window counts as repeated work once it ran this often, in this many sessions
MIN_SESSIONS = 3
MIN_RUNS = 3
ARROW = " → "
# Claude Code names a directory's transcript dir by this rule: each match becomes `-`
SLUG_RE = r"[^A-Za-z0-9]"
TRANSCRIPTS = ".claude/projects"
SUBAGENTS = "subagents"
# an SDK session names its entrypoint near the top of its transcript
_SDK = re.compile(r'"entrypoint"\s*:\s*"sdk-')
_SDK_LINES = 20
_NOT_LITERAL = frozenset("$`*?[")
# `cd` and its one target
_CD_WORDS = 2
# the files that hold a project's standing instructions, in the order they are listed
INSTRUCTION_FILES = ("CLAUDE.md", "AGENTS.md", ".claude/CLAUDE.md")
SHELL_FENCES = frozenset({"sh", "bash", "shell"})
_HEADING = re.compile(r"^ {0,3}(#{1,6})\s+(.*?)[\s#]*$")
_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})\s*([^\s`]*)")
_NUMBERED = re.compile(r"^\s*\d+[.)]\s")

# wrappers run the next word as the command; their options and numbers are skipped
WRAPPERS = frozenset(
    {"env", "nice", "ionice", "nohup", "time", "timeout", "sudo", "command", "exec"}
)
# programs whose first operand names what they do
SUBCOMMANDED = frozenset(
    {
        "git",
        "gh",
        "cargo",
        "npm",
        "pnpm",
        "yarn",
        "docker",
        "podman",
        "kubectl",
        "make",
        "go",
        "dotnet",
        "uv",
        "pip",
        "pip3",
        "poetry",
        "systemctl",
    }
)
INTERPRETERS = frozenset(
    {"python", "python3", "bash", "sh", "node", "ruby", "perl", "pwsh"}
)
# signatures that only read: looking around is no procedure
READ_ONLY = frozenset(
    {
        *[
            "ls",
            "cat",
            "head",
            "tail",
            "grep",
            "rg",
            "find",
            "wc",
            "echo",
            "printf",
            "pwd",
            "cd",
            "which",
            "type",
            "stat",
            "diff",
        ],
        *[
            "less",
            "sort",
            "uniq",
            "jq",
            "true",
            "sleep",
            "date",
            "file",
            "tree",
            "du",
            "df",
            "ps",
        ],
        *(
            f"git {sub}"
            for sub in [
                "status",
                "log",
                "diff",
                "show",
                "rev-parse",
                "ls-files",
                "grep",
                "blame",
            ]
        ),
    }
)
# options whose next word is their operand: a directory, user or port, never a name
VALUE_OPTIONS: dict[str, frozenset[str]] = {
    "git": frozenset({"-C", "-c"}),
    "make": frozenset({"-C", "-f"}),
    "ssh": frozenset(
        [
            "-b",
            "-c",
            "-D",
            "-E",
            "-e",
            "-F",
            "-I",
            "-i",
            "-J",
            "-L",
            "-l",
            "-m",
            "-O",
            "-o",
            "-p",
            "-Q",
            "-R",
            "-S",
            "-W",
            "-w",
        ]
    ),
    "scp": frozenset(["-c", "-F", "-i", "-J", "-l", "-o", "-P", "-S"]),
    "sudo": frozenset(["-C", "-g", "-h", "-p", "-r", "-t", "-U", "-u"]),
    "env": frozenset({"-C", "-S", "-u"}),
    "timeout": frozenset({"-k", "-s"}),
    "nice": frozenset({"-n"}),
    "ionice": frozenset({"-c", "-n", "-p"}),
}
REMOTE = frozenset({"ssh", "scp", "rsync"})
_HEREDOC = re.compile(r"(?<!<)<<(?!<)([-~]?)['\"]?(\w+)")
_SEPARATORS = frozenset(";&|()\n")
_PUNCTUATION = frozenset(";&|()<>\n")
_ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
_NUMBER = re.compile(r"^\d+(\.\d+)?[smhd]?$")
_SUBCOMMAND = re.compile(r"^[a-z][a-z0-9-]{0,30}$")
_HOST = re.compile(r"^[A-Za-z0-9.-]+$")
# a short option cluster holding c or e runs inline code: `bash -lc`, `perl -ne`
_INLINE = re.compile(r"^-[A-Za-z]*[cCeE][A-Za-z]*$")


class Step(NamedTuple):
    """One counted step of a session: its signature and its UTC date (YYYY-MM-DD)."""

    sig: str
    date: str


@dataclass(frozen=True)
class Cluster:
    """Repeated windows that share a pair of consecutive steps: one procedure."""

    windows: tuple[tuple[str, ...], ...]
    sessions: int
    runs: int
    first: str
    last: str


class _Run(NamedTuple):
    """One occurrence of a window: its session, step index range and dates."""

    session: str
    start: int
    end: int
    first: str
    last: str


Window = tuple[str, ...]


def _collapse(segment: Sequence[Step]) -> list[Step]:
    """Drop each step whose signature equals the one before it."""
    kept: list[Step] = []
    for step in segment:
        if not kept or kept[-1].sig != step.sig:
            kept.append(step)
    return kept


def _windows(
    name: str, steps: Sequence[Step], offset: int
) -> Iterable[tuple[Window, _Run]]:
    """Yield every window of distinct signatures in one segment, with its run."""
    for start in range(len(steps)):
        for size in range(MIN_WINDOW, MAX_WINDOW + 1):
            part = steps[start : start + size]
            sigs = tuple(step.sig for step in part)
            # a longer window from the same start holds the same short end or repeat
            if len(part) < size or len(set(sigs)) < size:
                break
            dates = [step.date for step in part]
            begin = offset + start
            yield sigs, _Run(name, begin, begin + size - 1, min(dates), max(dates))


def _all_runs(
    sessions: Mapping[str, Sequence[Sequence[Step]]],
) -> dict[Window, list[_Run]]:
    """Map each window to its runs; step indexes run across a session's segments."""
    found: dict[Window, list[_Run]] = defaultdict(list)
    for name, segments in sessions.items():
        offset = 0
        for segment in segments:
            steps = _collapse(segment)
            for window, run in _windows(name, steps, offset):
                found[window].append(run)
            offset += len(steps)
    return found


def _session_count(runs: Iterable[_Run]) -> int:
    """The number of distinct sessions among runs."""
    return len({run.session for run in runs})


def _contains(longer: Window, short: Window) -> bool:
    """Tell whether short appears contiguously inside longer."""
    size = len(short)
    return any(longer[i : i + size] == short for i in range(len(longer) - size + 1))


def _kept(found: Mapping[Window, list[_Run]]) -> dict[Window, list[_Run]]:
    """Windows repeated often enough, less those a longer kept window already covers."""
    kept = {
        window: runs
        for window, runs in found.items()
        if _session_count(runs) >= MIN_SESSIONS and len(runs) >= MIN_RUNS
    }
    return {
        window: runs
        for window, runs in kept.items()
        if not any(
            len(longer) > len(window)
            and _contains(longer, window)
            and _session_count(other) == _session_count(runs)
            for longer, other in kept.items()
        )
    }


def _groups(windows: Iterable[Window]) -> list[list[Window]]:
    """Join windows that share a contiguous pair of signatures, transitively."""
    parent: dict[Window, Window] = {}

    def root(window: Window) -> Window:
        while parent[window] != window:
            window = parent[window]
        return window

    owner: dict[tuple[str, str], Window] = {}
    for window in windows:
        parent[window] = window
        for pair in pairwise(window):
            if pair in owner:
                parent[root(window)] = root(owner[pair])
            else:
                owner[pair] = window
    groups: dict[Window, list[Window]] = defaultdict(list)
    for window in parent:
        groups[root(window)].append(window)
    return list(groups.values())


def _build(
    windows: Sequence[Window], kept: Mapping[Window, list[_Run]]
) -> tuple[Cluster, list[_Run]]:
    """Make one cluster of windows, ranked within; return it with all its runs."""
    ordered = sorted(
        windows,
        key=lambda w: (-_session_count(kept[w]), -len(kept[w]), ARROW.join(w)),
    )
    runs = [run for window in ordered for run in kept[window]]
    cluster = Cluster(
        windows=tuple(ordered),
        sessions=_session_count(runs),
        runs=max(len(kept[window]) for window in ordered),
        first=min(run.first for run in runs),
        last=max(run.last for run in runs),
    )
    return cluster, runs


def _overlaps(one: _Run, other: _Run) -> bool:
    """Tell whether two runs share a step of one session."""
    return (
        one.session == other.session
        and one.start <= other.end
        and other.start <= one.end
    )


def clusters(sessions: Mapping[str, Sequence[Sequence[Step]]]) -> list[Cluster]:
    """Find the procedures repeated across sessions, best first.

    Each session is a list of segments of steps. Within a segment, a step repeating the
    one before it collapses into it; every run of 3 to 6 distinct signatures is one run
    of that window. A window is kept once seen in 3 sessions and 3 runs, unless a longer
    kept window holding it ran in as many sessions. Kept windows sharing a pair of
    consecutive signatures form one cluster. Clusters rank by sessions, then runs, then
    their first window's text; a cluster whose run overlaps, in one session, a run of a
    cluster ranked above it is the same procedure seen in part, and is dropped.
    """
    kept = _kept(_all_runs(sessions))
    built = [_build(group, kept) for group in _groups(kept)]
    built.sort(
        key=lambda item: (
            -item[0].sessions,
            -item[0].runs,
            ARROW.join(item[0].windows[0]),
        )
    )
    found: list[Cluster] = []
    taken: list[_Run] = []
    for cluster, runs in built:
        if any(_overlaps(run, other) for run in runs for other in taken):
            continue
        found.append(cluster)
        taken.extend(runs)
    return found


class Simple(NamedTuple):
    """One simple command's words, and whether it reads a heredoc or here-string."""

    words: tuple[str, ...]
    heredoc: bool


def _cut_heredocs(command: str) -> str:
    """Drop every heredoc body; the line that opens one stays."""
    kept: list[str] = []
    pending: list[tuple[str, bool]] = []
    for line in command.split("\n"):
        if pending:
            word, tabs = pending[0]
            end = line.rstrip("\r")
            if (end.lstrip("\t") if tabs else end) == word:
                _ = pending.pop(0)
            continue
        kept.append(line)
        pending = [(m.group(2), m.group(1) == "-") for m in _HEREDOC.finditer(line)]
    return "\n".join(kept)


def _tokens(text: str) -> list[str] | None:
    """Split text into shell words and operator tokens; None when it does not parse.

    `#` is an ordinary character here: shlex's own comment handling would also swallow
    the newline that ends the comment, joining two commands into one.
    """
    lexer = shlex.shlex(text, posix=True, punctuation_chars=";&|()<>\n")
    lexer.whitespace = " \t\r"
    lexer.whitespace_split = True
    lexer.commenters = ""
    try:
        return list(lexer)
    except ValueError:
        return None


def simple_commands(command: str) -> list[Simple] | None:
    """Split a command into its simple commands; None when it does not tokenise.

    Heredoc bodies are cut first. `;`, `&`, `|`, parentheses and newlines separate; a
    redirection drops itself and its target, and `<<`/`<<<` mark the command; a word
    starting with `#` begins a comment that runs to the next separator.
    """
    tokens = _tokens(_cut_heredocs(command))
    if tokens is None:
        return None
    found: list[Simple] = []
    words: list[str] = []
    heredoc = skip = comment = False
    for token in tokens:
        if token and set(token) <= _SEPARATORS:
            if words:
                found.append(Simple(tuple(words), heredoc))
            words, heredoc, skip, comment = [], False, False, False
        elif comment or skip:
            skip = False
        elif token and set(token) <= _PUNCTUATION:
            skip = True
            heredoc = heredoc or token.startswith("<<")
        elif token.startswith("#"):
            comment = True
        else:
            words.append(token)
    if words:
        found.append(Simple(tuple(words), heredoc))
    return found


def _basename(word: str) -> str:
    """The last path component of a word."""
    return word.rstrip("/").rpartition("/")[2]


def _program_index(words: Sequence[str]) -> int:
    """Index of the program word: past assignments, wrappers and their options."""
    index = 0
    while index < len(words):
        if _ASSIGNMENT.match(words[index]):
            index += 1
            continue
        wrapper = _basename(words[index])
        if wrapper not in WRAPPERS:
            break
        index += 1
        values = VALUE_OPTIONS.get(wrapper, frozenset())
        while index < len(words) and (
            words[index].startswith("-") or _NUMBER.match(words[index])
        ):
            index += 2 if words[index] in values else 1
    return index


def _operands(program: str, words: Sequence[str]) -> Iterator[str]:
    """Yield the words that are neither options nor an option's operand."""
    values = VALUE_OPTIONS.get(program, frozenset())
    skip = False
    for word in words:
        if skip:
            skip = False
        elif word.startswith("-"):
            skip = word in values
        else:
            yield word


def _subcommand(program: str, rest: Sequence[str]) -> str:
    """`program sub` when the first operand looks like a subcommand, else program."""
    sub = next(_operands(program, rest), "")
    return f"{program} {sub}" if _SUBCOMMAND.match(sub) else program


def _remote(program: str, rest: Sequence[str]) -> str:
    """`program host` from the remote operand, the user part dropped; else program."""
    operands = _operands(program, rest)
    if program == "ssh":
        word = next(operands, "")
    else:
        word = next((w for w in operands if ":" in w), "")
    host = word.partition(":")[0].rpartition("@")[2]
    return f"{program} {host}" if _HOST.match(host) else program


def _interpreter(program: str, rest: Sequence[str], *, heredoc: bool) -> str | None:
    """`program script`, `program -m mod` or program; None for code given inline."""
    if heredoc:
        return None
    words = iter(rest)
    for word in words:
        if word == "-" or _INLINE.match(word):
            return None
        if word == "-m":
            module = next(words, "")
            return f"{program} -m {module}" if module else program
        if not word.startswith("-"):
            return f"{program} {_basename(word)}"
    return program


def signature(simple: Simple) -> str | None:
    """Reduce a simple command to its program and at most a subcommand or host.

    None for a command that only reads, runs code given inline, or names no program.
    No other word of the command is kept.
    """
    words = simple.words
    index = _program_index(words)
    program = _basename(words[index]) if index < len(words) else ""
    rest = words[index + 1 :]
    if not program:
        return None
    if program in INTERPRETERS:
        found = _interpreter(program, rest, heredoc=simple.heredoc)
    elif program in SUBCOMMANDED:
        found = _subcommand(program, rest)
    elif program in REMOTE:
        found = _remote(program, rest)
    else:
        found = program
    return None if found in READ_ONLY else found


def slug(directory: Path) -> str:
    """Return the name of the transcript dir Claude Code keeps for a directory."""
    return re.sub(SLUG_RE, "-", str(directory))


@dataclass
class Scan:
    """The counted steps of each read transcript, and what the scan passed over."""

    sessions: dict[str, list[list[Step]]] = field(
        default_factory=dict[str, list[list[Step]]]
    )
    read: int = 0
    skipped_old: int = 0
    skipped_other: int = 0
    skipped_subagent: int = 0
    skipped_sdk: int = 0
    events: int = 0
    skipped_cwd: int = 0


class _Event(NamedTuple):
    """One Bash tool_use of the lead: where it ran, its UTC date and its command."""

    cwd: str | None
    date: str
    command: str


def _moved(
    cwd: str | None, words: Sequence[str], *, known: bool
) -> tuple[str | None, bool]:
    """Apply one `cd`: the new cwd, and whether the cwd is still known.

    Once a `cd` went somewhere the command computes, the rest of the command stays
    unattributable.
    """
    if not known:
        return None, False
    if len(words) == 1:
        return str(Path.home()), True
    target = words[1]
    if len(words) > _CD_WORDS or target.startswith("-") or set(target) & _NOT_LITERAL:
        return None, False
    if target == "~" or target.startswith("~/"):
        target = str(Path.home()) + target[1:]
    if not Path(target).is_absolute():
        if cwd is None:
            return None, True
        target = str(Path(cwd) / target)
    return os.path.normpath(target), True


def _field(value: object, key: str) -> object:
    """The value under key when value is a JSON object, else None."""
    return (
        cast("dict[str, object]", value).get(key) if isinstance(value, dict) else None
    )


def _bash_uses(record: object) -> Iterator[str]:
    """Yield the command of each Bash tool_use in an assistant record."""
    content = _field(_field(record, "message"), "content")
    for item in cast("list[object]", content) if isinstance(content, list) else []:
        command = _field(_field(item, "input"), "command")
        if (
            _field(item, "type") == "tool_use"
            and _field(item, "name") == "Bash"
            and isinstance(command, str)
        ):
            yield command


def _when(record: object) -> datetime | None:
    """The record's timestamp in UTC, or None when missing or unparsable."""
    stamp = _field(record, "timestamp")
    if not isinstance(stamp, str):
        return None
    try:
        when = datetime.fromisoformat(stamp)
    except ValueError:
        return None
    return when.replace(tzinfo=UTC) if when.tzinfo is None else when.astimezone(UTC)


def _events(lines: Iterable[str], since: datetime) -> Iterator[_Event]:
    """Yield the lead's Bash events recorded at or after since.

    Only a line naming both a tool_use and Bash is parsed; a record without a readable
    timestamp holds no event.
    """
    for line in lines:
        if '"tool_use"' not in line or '"Bash"' not in line:
            continue
        try:
            record = cast("object", json.loads(line))
        except json.JSONDecodeError:
            continue
        when = _when(record)
        if _field(record, "type") != "assistant" or when is None or when < since:
            continue
        cwd = _field(record, "cwd")
        place = cwd if isinstance(cwd, str) else None
        for command in _bash_uses(record):
            yield _Event(place, when.date().isoformat(), command)


class _Reader:
    """Read one project's transcripts into a Scan, attributing each step by its cwd."""

    def __init__(self, project: Path, since: datetime) -> None:
        """Start an empty scan of project's transcripts from since on."""
        self.project: Path = project
        self.since: datetime = since
        self.result: Scan = Scan()
        self._inside: dict[str, bool] = {}

    def counts(self, cwd: str | None) -> bool:
        """Tell whether a step run in cwd is this project's; memoised per cwd."""
        if cwd is None:
            return False
        if cwd not in self._inside:
            self._inside[cwd] = upkeep_support.inside_project(Path(cwd), self.project)
        return self._inside[cwd]

    def steps(self, event: _Event, segments: list[list[Step]]) -> None:
        """Add the event's counted steps to the last segment; a skipped one ends it."""
        cwd, known = event.cwd, True
        for simple in simple_commands(event.command) or []:
            if simple.words[0] == "cd":
                cwd, known = _moved(cwd, simple.words, known=known)
                continue
            sig = signature(simple)
            if sig is None:
                continue
            if self.counts(cwd):
                segments[-1].append(Step(sig, event.date))
            else:
                self.result.skipped_cwd += 1
                segments.append([])

    def transcript(self, path: Path) -> None:
        """Read one transcript file; skip it as old or SDK, else count its steps."""
        if datetime.fromtimestamp(path.stat().st_mtime, UTC) < self.since:
            self.result.skipped_old += 1
            return
        with path.open(encoding="utf-8", errors="replace") as lines:
            head = list(islice(lines, _SDK_LINES))
            if any(_SDK.search(line) for line in head):
                self.result.skipped_sdk += 1
                return
            self.result.read += 1
            segments: list[list[Step]] = [[]]
            for event in _events(chain(head, lines), self.since):
                self.result.events += 1
                self.steps(event, segments)
        kept = [segment for segment in segments if segment]
        if kept:
            self.result.sessions[str(path)] = kept
        else:
            self.result.skipped_other += 1

    def folder(self, folder: Path) -> None:
        """Read a transcript dir's lead transcripts; count its subagent files."""
        self.result.skipped_subagent += sum(
            1
            for path in folder.rglob("*.jsonl")
            if SUBAGENTS in path.relative_to(folder).parts[:-1]
        )
        for path in sorted(folder.glob("*.jsonl")):
            self.transcript(path)


def scan(project: Path, days: int, now: datetime) -> Scan:
    """Read the lead's Bash steps of every worktree's transcripts of the last days.

    Transcript dirs are those of the project's worktrees; a subagent transcript is
    counted and never opened, an SDK session or a file older than the window is
    skipped. A step counts when the cwd it ran in, as the record's cwd and each
    literal `cd` before it leave it, lies inside the project; any other step is
    counted as skipped and ends its segment. Dates are the events' UTC dates.
    """
    reader = _Reader(project, now - timedelta(days=days))
    folders = {
        Path.home() / TRANSCRIPTS / slug(root)
        for root in upkeep_support.worktrees(project)
    }
    for folder in sorted(folders):
        if folder.is_dir():
            reader.folder(folder)
    return reader.result


@dataclass(frozen=True)
class Section:
    """A heading of an instruction file whose section holds a procedure."""

    path: str
    line: int
    steps: int
    heading: str

    def text(self) -> str:
        """The section's report line."""
        return f"section {self.path}:{self.line} steps={self.steps} {self.heading}"


class _Heading(NamedTuple):
    """An ATX heading: its 1-based line, level and text."""

    line: int
    level: int
    text: str


def _outline(lines: Sequence[str]) -> tuple[list[_Heading], list[int]]:
    """The headings outside fences and the line numbers of every step.

    A step is a numbered line outside a fence, or a non-empty line not starting with
    `#` inside a shell fence.
    """
    headings: list[_Heading] = []
    steps: list[int] = []
    fence = ""
    shell = False
    for number, line in enumerate(lines, start=1):
        opened = _FENCE.match(line)
        if fence:
            if line.strip().startswith(fence) and not line.strip(fence[0]).strip():
                fence = ""
            elif shell and line.strip() and not line.lstrip().startswith("#"):
                steps.append(number)
        elif opened:
            fence, shell = opened.group(1), opened.group(2).lower() in SHELL_FENCES
        elif heading := _HEADING.match(line):
            headings.append(_Heading(number, len(heading.group(1)), heading.group(2)))
        elif _NUMBERED.match(line):
            steps.append(number)
    return headings, steps


def _file_sections(name: str, text: str) -> list[Section]:
    """The sections of one file holding at least 3 steps, in line order."""
    headings, steps = _outline(text.splitlines())
    found: list[Section] = []
    for index, heading in enumerate(headings):
        end = next(
            (h.line for h in headings[index + 1 :] if h.level <= heading.level),
            len(text.splitlines()) + 1,
        )
        count = sum(1 for step in steps if heading.line < step < end)
        if count >= MIN_WINDOW:
            found.append(Section(name, heading.line, count, heading.text))
    return found


def sections(top: Path) -> list[Section]:
    """List the CLAUDE.md and AGENTS.md sections at top holding 3 steps or more.

    A section runs from an ATX heading outside a fence to the next heading of the same
    or a higher level. A file is read only when it resolves inside the project.
    """
    found: list[Section] = []
    for name in INSTRUCTION_FILES:
        path = top / name
        if path.is_file() and upkeep_support.inside_project(path, top):
            text = path.read_text(encoding="utf-8", errors="replace")
            found.extend(_file_sections(name, text))
    return found


# the store of skills the user declined; a skill name is lowercase words joined by `-`
DECLINED = "declined.json"
NAME_RE = r"^[a-z0-9][a-z0-9-]*$"
SKILLS = ".claude/skills"
_WHITESPACE = re.compile(r"\s+")


@dataclass(frozen=True)
class Declined:
    """A skill the user declined: its name, the steps it covered and the UTC date."""

    name: str
    signature: tuple[str, ...]
    date: str


def _entry(item: object) -> Declined | None:
    """One stored entry, or None when its shape is wrong."""
    name, sigs, date = (_field(item, key) for key in ("name", "signature", "date"))
    if not isinstance(name, str) or not isinstance(date, str):
        return None
    if not isinstance(sigs, list):
        return None
    steps = cast("list[object]", sigs)
    if not all(isinstance(sig, str) for sig in steps):
        return None
    return Declined(name, tuple(cast("list[str]", steps)), date)


def load_declined(path: Path) -> list[Declined] | None:
    """Read the declined store: [] when absent, None when unreadable or wrong-shaped."""
    try:
        data = cast("object", json.loads(path.read_text(encoding="utf-8")))
    except FileNotFoundError:
        return []
    except (OSError, ValueError):
        return None
    if not isinstance(data, list):
        return None
    entries = [_entry(item) for item in cast("list[object]", data)]
    found = [entry for entry in entries if entry is not None]
    return found if len(found) == len(entries) else None


def save_declined(path: Path, entries: Sequence[Declined]) -> None:
    """Write the declined store through a temp file in its dir and a rename.

    The rename keeps a reader from ever seeing half a file; two declines at once may
    still lose one, which is then simply proposed and asked again.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    data = [
        {"name": e.name, "signature": list(e.signature), "date": e.date}
        for e in entries
    ]
    temp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    _ = temp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    _ = temp.replace(path)


def _runs_of_three(sigs: Sequence[str]) -> set[tuple[str, ...]]:
    """Every contiguous run of 3 signatures."""
    return {tuple(sigs[i : i + MIN_WINDOW]) for i in range(len(sigs) - MIN_WINDOW + 1)}


def declined_match(cluster: Cluster, entry: Declined) -> bool:
    """Tell whether a window of the cluster shares 3 consecutive steps with entry."""
    declined = _runs_of_three(entry.signature)
    return any(_runs_of_three(window) & declined for window in cluster.windows)


def covered_by(cluster: Cluster, top: Path) -> str | None:
    """Name the first project skill whose SKILL.md lists 3 of the cluster's steps.

    Whitespace in the skill's text is normalised before matching; a SKILL.md that
    resolves outside the project is never read.
    """
    sigs = {sig for window in cluster.windows for sig in window}
    for path in sorted((top / SKILLS).glob("*/SKILL.md")):
        if not path.is_file() or not upkeep_support.inside_project(path, top):
            continue
        text = _WHITESPACE.sub(" ", path.read_text(encoding="utf-8", errors="replace"))
        if sum(1 for sig in sigs if sig in text) >= MIN_WINDOW:
            return path.parent.name
    return None


# at most this many procedures are printed per run
MAX_CANDIDATES = 3
DAYS = 30
PROG = "upkeep_evidence.py"
USAGE = (
    "%(prog)s [--project DIR] [--days N] [--json]\n"
    "       %(prog)s [--project DIR] --decline NAME [--steps SIG …]"
)


class _Args(argparse.Namespace):
    """The command line."""

    project: str = "."
    days: int | None = None
    json: bool = False
    decline: str | None = None
    steps: list[str] | None = None


@dataclass(frozen=True)
class _Report:
    """What one mine run found, in output order."""

    sections: list[Section]
    candidates: list[Cluster]
    covered: list[str]
    declined: list[str]
    counts: dict[str, int]


def _days(text: str) -> int:
    """Read --days: a whole number of days, 1 or more."""
    value = int(text) if text.isascii() and text.isdigit() else 0
    if value < 1:
        message = f"not a whole number of days, 1 or more: {text}"
        raise argparse.ArgumentTypeError(message)
    return value


def _parse(argv: Sequence[str] | None) -> _Args:
    """Read the command line; a bad or contradictory one exits 2."""
    parser = argparse.ArgumentParser(
        prog=PROG,
        usage=USAGE,
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    _ = parser.add_argument("--project", metavar="DIR", default=".")
    _ = parser.add_argument("--days", metavar="N", type=_days)
    _ = parser.add_argument("--json", action="store_true")
    _ = parser.add_argument("--decline", metavar="NAME")
    _ = parser.add_argument("--steps", metavar="SIG", nargs="+")
    args = parser.parse_args(argv, namespace=_Args())
    if args.steps is not None and args.decline is None:
        parser.error("--steps goes with --decline")
    if args.decline is not None and (args.days is not None or args.json):
        parser.error("--decline takes neither --days nor --json")
    if args.decline is not None and not re.fullmatch(NAME_RE, args.decline):
        parser.error(f"not a skill name (a-z, 0-9 and -): {args.decline}")
    if not Path(args.project).is_dir():
        parser.error(f"--project is no directory: {args.project}")
    return args


def _top(project: Path) -> Path:
    """The project's top level: git's, else the directory itself."""
    code, out = upkeep_support.git(project, "rev-parse", "--show-toplevel")
    return Path(out).resolve() if code == 0 and out else project


def _unreadable(store: Path) -> str:
    """The line that reports an unreadable declined store."""
    return f"{DECLINED} unreadable: {store}"


def _counts(found: Scan, listed: int, shown: int) -> dict[str, int]:
    """The count line's values, in its order."""
    return {
        "read": found.read,
        "skipped_old": found.skipped_old,
        "skipped_other": found.skipped_other,
        "skipped_subagent": found.skipped_subagent,
        "skipped_sdk": found.skipped_sdk,
        "events": found.events,
        "skipped_cwd": found.skipped_cwd,
        "sections": listed,
        "candidates": shown,
    }


def _report(project: Path, days: int, entries: Sequence[Declined]) -> _Report:
    """Mine the project: its sections, and its procedures less covered and declined."""
    top = _top(project)
    found = scan(project, days, datetime.now(UTC))
    candidates: list[Cluster] = []
    covered: list[str] = []
    for cluster in clusters(found.sessions):
        name = covered_by(cluster, top)
        if name is not None:
            covered.append(name)
        elif not any(declined_match(cluster, entry) for entry in entries):
            candidates.append(cluster)
    shown = candidates[:MAX_CANDIDATES]
    listed = sections(top)
    return _Report(
        sections=listed,
        candidates=shown,
        covered=covered,
        declined=sorted({entry.name for entry in entries}),
        counts=_counts(found, len(listed), len(shown)),
    )


def _text(report: _Report) -> list[str]:
    """The report as output lines, the count line last."""
    lines = [section.text() for section in report.sections]
    for index, cluster in enumerate(report.candidates, start=1):
        lines.append(
            f"candidate {index}: sessions={cluster.sessions} runs={cluster.runs}"
            f" first={cluster.first} last={cluster.last}"
        )
        lines.extend(f"  {ARROW.join(window)}" for window in cluster.windows)
    lines.extend(f"covered by {name}" for name in report.covered)
    lines.extend(f"declined {name}" for name in report.declined)
    if not report.candidates:
        lines.append("no candidates")
    lines.append(" ".join(f"{key}={value}" for key, value in report.counts.items()))
    return lines


def _json(report: _Report) -> dict[str, object]:
    """The report as one JSON object of the same content."""
    return {
        "sections": [
            {"path": s.path, "line": s.line, "steps": s.steps, "heading": s.heading}
            for s in report.sections
        ],
        "candidates": [
            {
                "sessions": c.sessions,
                "runs": c.runs,
                "first": c.first,
                "last": c.last,
                "windows": [list(window) for window in c.windows],
            }
            for c in report.candidates
        ],
        "covered": report.covered,
        "declined": report.declined,
        "counts": report.counts,
    }


def _mine(project: Path, days: int, *, as_json: bool) -> int:
    """Print the evidence; an unreadable store is reported and read as empty."""
    store = upkeep_support.store_dir(project) / DECLINED
    entries = load_declined(store)
    if entries is None:
        # under --json stdout holds the one object and nothing else
        print(_unreadable(store), file=sys.stderr if as_json else sys.stdout)
    report = _report(project, days, entries or [])
    if as_json:
        print(json.dumps(_json(report)))
    else:
        print("\n".join(_text(report)))
    return 0


def _decline(project: Path, name: str, steps: Sequence[str]) -> int:
    """Record a declined skill, replacing an entry of its name; 2 when unreadable."""
    store = upkeep_support.store_dir(project) / DECLINED
    entries = load_declined(store)
    if entries is None:
        print(_unreadable(store), file=sys.stderr)
        return 2
    today = datetime.now(UTC).date().isoformat()
    kept = [entry for entry in entries if entry.name != name]
    save_declined(store, [*kept, Declined(name, tuple(steps), today)])
    print(f"declined {name}")
    print(f"store={store}")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """Run the command line; return the exit code."""
    args = _parse(argv)
    project = Path(args.project).resolve()
    if args.decline is not None:
        return _decline(project, args.decline, args.steps or [])
    return _mine(project, args.days or DAYS, as_json=args.json)


if __name__ == "__main__":
    sys.exit(main())
