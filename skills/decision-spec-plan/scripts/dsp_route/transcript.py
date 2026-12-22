# SPDX-License-Identifier: MIT
"""Claude Code's session transcripts, read for the hooks.

The only module that knows where they live and the shape of their JSONL records — record
types, `message.content` tool_use and tool_result blocks, `usage`, timestamps,
`origin.kind`, `toolUseResult`, task notifications, agent transcripts and their meta
files. usage_report.py prices them.
"""

import datetime as dt
import glob
import json
import os
import pathlib
import re
import tempfile
from collections.abc import Callable, Container, Iterable, Iterator, Mapping
from typing import NamedTuple, TypedDict

from .common import (
    REGISTRY,
    StrPath,
    as_dict,
    as_list,
    git,
    is_return,
    load_json,
    parse_json,
    routes,
)

PROJECTS = pathlib.Path.home() / ".claude" / "projects"
# How close a figure in an answer must be to the estimate to name it.
FIGURE_TOLERANCE = 1e-9
# A figure `<n>M`, or a range `<a>–<b>M` / `<a>-<b>M`; not a number inside an id
# (`p1-15M`).
FIGURE = re.compile(r"(?<![\w.–-])(\d+(?:\.\d+)?)(?:\s*[–-]\s*(\d+(?:\.\d+)?))?\s*M\b")
# How much of an agent transcript's end context() reads for its latest turn.
TAIL_BYTES = 262_144

Record = dict[str, object]
# (id, what it runs, output file or None for a monitor) of a background job
Job = tuple[str, str | None, str | None]


class Request(TypedDict):
    """One API request of a transcript, as requests() yields it."""

    stamp: str | None
    model: str | None
    effort: str | None
    fresh: int
    write_all: int
    write_1h: int
    read: int
    out: int
    gap: float
    waited: bool


def _text(value: object) -> str | None:
    """Return value when it is a string, else None."""
    return value if isinstance(value, str) else None


def _tokens(usage: Mapping[str, object], key: str) -> int:
    """Return a `usage` token count, 0 when it is missing or no number."""
    value = usage.get(key)
    return value if isinstance(value, int) else 0


def now() -> str:
    """Return UTC in the transcripts' format, so the two compare as strings."""
    stamp = dt.datetime.now(dt.UTC).isoformat(timespec="milliseconds")
    return stamp.replace("+00:00", "Z")


def epoch(stamp: object) -> float | None:
    """Return the epoch seconds of an ISO timestamp (UTC when zoneless), or None."""
    if not isinstance(stamp, str):
        return None
    try:
        moment = dt.datetime.fromisoformat(stamp)
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=dt.UTC)
    return moment.timestamp()


def timestamp(text: str) -> str:
    """Return `--since` in the transcripts' format (UTC, milliseconds, `Z`).

    requests() compares the two as strings.
    """
    seconds = epoch(text)
    if seconds is None:
        raise ValueError(text)
    moment = dt.datetime.fromtimestamp(seconds, dt.UTC)
    return moment.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def session_transcripts(session: str) -> list[pathlib.Path]:
    """Return the lead transcripts of a session id, one per project it ran in."""
    return list(PROJECTS.glob(f"*/{session}.jsonl"))


def read_records(path: StrPath) -> Iterator[Record]:
    """Return each JSON object of a transcript."""
    with pathlib.Path(path).open(encoding="utf-8", errors="replace") as fh:
        for line in fh:
            try:
                record = as_dict(parse_json(line))
            except ValueError:
                continue
            if record is not None:
                yield record


def tool_uses(record: Mapping[str, object], kind: str = "tool_use") -> list[Record]:
    """Return the content blocks of a record's message of one type (tool_use)."""
    message = as_dict(record.get("message"))
    content = as_list(message.get("content")) if message is not None else None
    if content is None:
        return []
    return [
        b
        for item in content
        if (b := as_dict(item)) is not None and b.get("type") == kind
    ]


# The texts the host opens an AskUserQuestion result with, measured in its transcripts
ANSWER_FORMS = ("Your questions have been answered:", "The user answered:")
ANSWER_FORM_LINE = (
    "answer format: AskUserQuestion results in this session carry no known form, so "
    "answers in this session will not count — Claude Code changed its format; update "
    "the plugin"
)


def result_text(record: Mapping[str, object]) -> str:
    """Return the text of a record's tool_result blocks: a string or text blocks."""
    return " ".join(
        _blocks_text(b.get("content")) for b in tool_uses(record, "tool_result")
    )


def answered_by_user(record: Mapping[str, object]) -> bool:
    """Return whether a record is the user's answer to AskUserQuestion.

    It carries an answers map and its result text opens with one of the host's forms.
    Why: an answers map in any other text — a tool or a hook that wrote one — is no
    choice the user made, and a ruling read from it would be one they never gave.
    """
    result = as_dict(record.get("toolUseResult"))
    return (
        result is not None
        and "answers" in result
        and result_text(record).lstrip().startswith(ANSWER_FORMS)
    )


def answer_form_line(session: str) -> str | None:
    """Return the line --activate prints when the session's answers carry no form.

    None when one of its AskUserQuestion results opens with a known form, or when it
    has none yet: a format change would otherwise drop every answer unannounced.
    """
    found = False
    for path in session_transcripts(session):
        for r in read_records(path):
            result = as_dict(r.get("toolUseResult"))
            if result is None or "answers" not in result:
                continue
            if answered_by_user(r):
                return None
            found = True
    return ANSWER_FORM_LINE if found else None


def human(record: Mapping[str, object]) -> bool:
    """Return whether a record is a prompt the user typed or queued, or their answer.

    An answer is one to AskUserQuestion, in one of the host's forms.
    """
    if record.get("isMeta") or record.get("isCompactSummary"):
        return False
    if answered_by_user(record):
        return True
    attachment = as_dict(record.get("attachment"))
    origin = as_dict(
        record.get("origin")
        or (attachment.get("origin") if attachment is not None else None)
    )
    return origin is not None and origin.get("kind") == "human"


def requests(
    path: StrPath, since: str | None, until: str | None = None
) -> Iterator[Request]:
    """Return each API request a transcript records in [since, until].

    Once per (message id, request id) since streamed snapshots repeat it: its timestamp,
    model, effort and token counts, the seconds since the request before it and whether
    the user prompted or answered in between — both measured against every request, in
    the span or not.
    """
    seen: set[tuple[object, object]] = set()
    previous: object = None
    asked = False  # the user prompted or answered since the last request
    for record in read_records(path):
        raw = record.get("timestamp")
        message = as_dict(record.get("message"))
        if record.get("type") != "assistant" or message is None:
            asked = asked or human(record)
            continue
        usage = as_dict(message.get("usage"))
        key = (message.get("id"), record.get("requestId"))
        if not usage or key in seen or message.get("model") == "<synthetic>":
            continue
        seen.add(key)
        at, before = epoch(raw), epoch(previous)
        gap = at - before if at is not None and before is not None else 0
        previous = raw or previous
        waited, asked = asked, False
        stamp = _text(raw)
        if stamp and ((since and stamp < since) or (until and stamp > until)):
            continue
        yield {
            "stamp": stamp,
            "model": _text(message.get("model")),
            "effort": _text(record.get("effort")),
            "fresh": _tokens(usage, "input_tokens"),
            "write_all": _tokens(usage, "cache_creation_input_tokens"),
            "write_1h": _tokens(
                as_dict(usage.get("cache_creation")) or {}, "ephemeral_1h_input_tokens"
            ),
            "read": _tokens(usage, "cache_read_input_tokens"),
            "out": _tokens(usage, "output_tokens"),
            "gap": gap,
            "waited": waited,
        }


def latest_effort(path: pathlib.Path) -> str | None:
    """Return the effort the latest assistant record naming one has, else None.

    Read as requests reads it: the record's own `effort` field.
    """
    found: str | None = None
    for record in read_records(path):
        if record.get("type") == "assistant" and (e := _text(record.get("effort"))):
            found = e
    return found


def tool_calls(
    path: StrPath, since: str | None, until: str | None = None
) -> Iterator[tuple[int, str | None, Record]]:
    """Return (context, name, input) of each tool call a transcript records in a span.

    The span is [since, until], once per call id: context is the prompt's tokens at the
    latest request by then.
    """
    seen: set[object] = set()
    context = 0
    for record in read_records(path):
        stamp = _text(record.get("timestamp"))
        if stamp and ((since and stamp < since) or (until and stamp > until)):
            continue
        message = as_dict(record.get("message"))
        if record.get("type") != "assistant" or message is None:
            continue
        usage = as_dict(message.get("usage"))
        if usage and message.get("model") != "<synthetic>":
            context = sum(
                _tokens(usage, k)
                for k in (
                    "input_tokens",
                    "cache_creation_input_tokens",
                    "cache_read_input_tokens",
                )
            )
        for block in tool_uses(record):
            if block.get("id") in seen:
                continue
            seen.add(block.get("id"))
            yield context, _text(block.get("name")), as_dict(block.get("input")) or {}


ENTRYPOINT = re.compile(r'"entrypoint":"([^"]*)"')
CWD = re.compile(r'"cwd":"([^"]*)"')


def entrypoint(path: StrPath) -> str:
    """Return how a session was started (`cli`, `sdk-*`), from its first lines."""
    with pathlib.Path(path).open(encoding="utf-8", errors="replace") as fh:
        for _, line in zip(range(20), fh, strict=False):
            if m := ENTRYPOINT.search(line):
                return m[1]
    return ""


def common_dir(path: StrPath) -> str | None:
    """Return the git common dir of the first `cwd` a transcript records, or None.

    None when it is gone or in no repository.
    """
    cwd = first_cwd(path)
    return repository(cwd) if cwd else None


def first_cwd(path: StrPath) -> str | None:
    """Return the first `cwd` a transcript records, or None."""
    with pathlib.Path(path).open(encoding="utf-8", errors="replace") as fh:
        for _, line in zip(range(20), fh, strict=False):
            if m := CWD.search(line):
                return m[1]
    return None


def ran_in(path: StrPath, repo: str, checkout: pathlib.Path | None) -> bool:
    """Return whether a transcript's session ran in `repo`, checked out at `checkout`.

    A directory gone from inside the checkout was one of its worktrees: a wave removes
    its own, and their hook sessions stopped counting. One gone from anywhere else is
    unknown — beside the checkout it may have been another clone named alike, and no
    record ties its sessions to this repository (their `gitBranch` is deleted with it).
    """
    cwd = first_cwd(path)
    if cwd is None:
        return False
    if not pathlib.Path(cwd).is_dir():
        return checkout is not None and pathlib.Path(cwd).is_relative_to(checkout)
    return repository(cwd) == repo


def repository(directory: StrPath) -> str | None:
    """Return the git common dir of a directory, or None when it is in none."""
    rc, out = git(directory, "rev-parse", "--path-format=absolute", "--git-common-dir")
    return out if rc == 0 else None


def route_repository(session: str) -> str | None:
    """Return the git common dir of the route a session registered, or None.

    `--activate` writes the route's marker into that dir.
    """
    marker = load_json(REGISTRY / f"{session}.json").get("marker")
    return str(pathlib.Path(marker).parent) if isinstance(marker, str) else None


def slug(directory: StrPath) -> str:
    """Return the name of the transcript dir Claude Code keeps for a directory."""
    return re.sub(r"[^A-Za-z0-9]", "-", str(directory))


def event_transcript(event: Mapping[str, object]) -> pathlib.Path | None:
    """Return the transcript file a hook event names, resolved, or None."""
    path = pathlib.Path(_text(event.get("transcript_path")) or "")
    return path.resolve() if path.suffix == ".jsonl" and path.is_file() else None


def leads(event: Mapping[str, object], marker: pathlib.Path) -> list[pathlib.Path]:
    """Return the route's lead transcripts: this session's and any other registered."""
    own = event_transcript(event)
    found = [own] if own else []
    for sid, e in routes():
        if e.get("marker") == str(marker):
            found += [p.resolve() for p in session_transcripts(sid)]
    return list(dict.fromkeys(found))


def find_lead(project: pathlib.Path | None, session: str | None) -> pathlib.Path:
    """Return the lead transcript usage_report.py reports.

    `project` is the transcript dir or the project's own directory (a lead passed that,
    live), None for the working directory's; without a session id, the running
    session's own if it is in this project: the newest transcript may be a hook's or
    another lead's.
    """
    if not (project and any(project.glob("*.jsonl"))):
        project = PROJECTS / slug((project or pathlib.Path.cwd()).resolve())
    own = project / f"{os.environ.get('CLAUDE_CODE_SESSION_ID')}.jsonl"
    if session:
        return project / f"{session}.jsonl"
    if os.environ.get("CLAUDE_CODE_SESSION_ID") and own.exists():
        return own
    candidates = sorted(project.glob("*.jsonl"), key=lambda p: p.stat().st_mtime)
    return candidates[-1] if candidates else project / "missing.jsonl"


def project_sessions(lead: pathlib.Path, after: float) -> list[pathlib.Path]:
    """Return the transcripts of `lead`'s project last written at or after `after`."""
    return [p for p in lead.parent.glob("*.jsonl") if p.stat().st_mtime >= after]


def subagent_transcripts(
    lead: pathlib.Path, since: str | None
) -> Iterator[tuple[pathlib.Path, str, str]]:
    """Return (path, label, name) of each subagent transcript of a lead's since `since`.

    The label is its description or type, the name the one it was dispatched with.
    """
    floor = epoch(since)
    for path in sorted((lead.parent / lead.stem / "subagents").glob("agent-*.jsonl")):
        if floor and path.stat().st_mtime < floor:
            continue
        meta_path = path.with_name(path.stem + ".meta.json")
        meta = (
            as_dict(parse_json(meta_path.read_text())) or {}
            if meta_path.exists()
            else {}
        )
        label = meta.get("description") or meta.get("agentType") or path.stem
        yield path, str(label), str(meta.get("name") or meta.get("agentType") or "")


def sdk_transcripts(
    project: pathlib.Path,
    lead: pathlib.Path,
    since: str | None,
    repo: str | None = None,
) -> Iterator[pathlib.Path]:
    """Return sessions with an `sdk-*` entrypoint in the project dir or a worktree's.

    A worktree's is `<project>-*`. The lead's repository (`repo`, a git common dir) is
    the one its working directory is in, else the one its route was registered for
    (`route_state.py --activate`): its checkout's dir and `<checkout>-*` are searched
    too, as a lead run from outside the repository has its hooks run inside it — two
    such rounds reported none of theirs. A route's lead is a lead even when headless
    (`sdk-cli`). A dir other than the project's counts only for the sessions that ran
    in the lead's repository (ran_in: a removed worktree inside the checkout did): one
    named alike, or whose repository is unknown, is another project — counted, its
    headless sessions held a route's wave over a budget it had not spent.
    """
    floor = epoch(since)
    repo = repo or common_dir(lead) or route_repository(lead.stem)
    dirs = [project, *sorted(project.parent.glob(project.name + "-*"))]
    checkout = None
    if repo and (git_dir := pathlib.Path(repo)).name == ".git":
        checkout = git_dir.parent
        home = project.parent / slug(checkout)
        dirs += [home, *sorted(project.parent.glob(home.name + "-*"))]
    for directory in dict.fromkeys(dirs):
        for path in sorted(directory.glob("*.jsonl")):
            if path == lead or (floor and path.stat().st_mtime < floor):
                continue
            if (REGISTRY / f"{path.stem}.json").exists():
                continue
            if not entrypoint(path).startswith("sdk"):
                continue
            if directory == project or (repo and ran_in(path, repo, checkout)):
                yield path


# The checks that read each record shape, named as --activate reports them. Each fails
# open on a shape it cannot find, so a format change turns them off without a word
# (shape_line).
BUDGET, EARLIER, ETAS = "the budget hold", "--budget's earlier-answer credit", "ETAs"
CONTEXT, RULINGS, JOBS = "the context stop", "the rulings check", "the own-jobs wait"
SHAPES: dict[str, tuple[str, ...]] = {
    "parseable timestamps": (BUDGET, ETAS, RULINGS, EARLIER),
    "tool_use blocks": (BUDGET, RULINGS, JOBS),
    "tool_result blocks": (BUDGET, JOBS),
    "usage": (BUDGET, CONTEXT),
    "message ids": (BUDGET,),
    "stop_reason": (ETAS, EARLIER),
    "toolUseResult": (JOBS, EARLIER),
    "prompts marked origin.kind human": (BUDGET,),
}


def _reply_shapes(
    record: Record, message: Record, calls: dict[object, object]
) -> set[str]:
    """Return the SHAPES keys an assistant record shows; its calls go in calls by id."""
    found: set[str] = set()
    latest = message.get("id")
    if epoch(record.get("timestamp")) is not None:
        found.add("parseable timestamps")
    usage = as_dict(message.get("usage"))
    if usage is not None and "input_tokens" in usage:
        found.add("usage")
    if latest:
        found.add("message ids")
    if "stop_reason" in message:
        found.add("stop_reason")
    for block in tool_uses(record):
        if (
            block.get("id")
            and block.get("name")
            and isinstance(block.get("input"), dict)
        ):
            found.add("tool_use blocks")
            calls[block["id"]] = latest
    return found


def shape_gaps(path: StrPath) -> list[str]:
    """Return the SHAPES keys a lead transcript lacks.

    A shape only some records show is wanted only where one is due: a tool result once
    a call before the latest turn exists (the --activate call itself has none yet), a
    call and toolUseResult once a tool result does, and a typed prompt unless the
    session is headless (an `sdk-*` entrypoint), which types none. Nothing is due before
    the model's first reply (an --activate the user typed with `!`), found by the API's
    role rather than the record type, so a renamed type still counts as a reply.
    """
    found: set[str] = set()
    calls: dict[object, object] = {}
    results: set[object] = set()
    latest: object = None
    headless, resulted, replied = False, False, False
    for r in read_records(path):
        headless = headless or str(r.get("entrypoint") or "").startswith("sdk")
        if human(r):
            found.add("prompts marked origin.kind human")
        message = as_dict(r.get("message"))
        replied = replied or (
            message is not None and message.get("role") == "assistant"
        )
        if r.get("type") == "assistant" and message is not None:
            latest = message.get("id")
            found |= _reply_shapes(r, message, calls)
        ids = {b.get("tool_use_id") for b in tool_uses(r, "tool_result")}
        results |= ids
        resulted = resulted or bool(ids)
        if ids and "toolUseResult" in r:
            found.add("toolUseResult")
    if not replied:
        return []
    earlier = {c for c, turn in calls.items() if turn != latest}
    if not earlier or earlier & results:
        found.add("tool_result blocks")
    if not resulted:
        found |= {"toolUseResult", "tool_use blocks"}
    if headless:
        found.add("prompts marked origin.kind human")
    return [s for s in SHAPES if s not in found]


def shape_line(session: str) -> str | None:
    """Return the line --activate prints when the session's transcript lacks a shape.

    It names the checks that are off; None when the transcript has every shape the hooks
    read or does not exist yet.
    """
    paths = session_transcripts(session)
    if not paths:
        return None
    path = max(paths, key=lambda p: p.stat().st_mtime)
    gaps = shape_gaps(path)
    if not gaps:
        return None
    off = [
        c
        for c in (BUDGET, EARLIER, ETAS, CONTEXT, RULINGS, JOBS)
        if any(c in SHAPES[g] for g in gaps)
    ]
    return (
        f"transcript format: {path.name} has no {', '.join(gaps)}, so these checks are "
        f"off: {', '.join(off)} — Claude Code changed its transcript; update the plugin"
    )


def skill_loaded(transcript_path: StrPath) -> bool:
    """Return whether the transcript at `transcript_path` loaded the skill."""
    try:
        text = pathlib.Path(transcript_path).read_text(errors="replace")
    except OSError:
        text = ""
    # every load, by the Skill tool or a slash command, injects the skill's base
    # directory
    return bool(
        re.search(
            r'"skill":\s*"(?:[\w-]+:)?decision-spec-plan"'
            r"|Base directory for this skill: \S*decision-spec-plan",
            text,
        )
    )


def names_figure(text: str, estimate: float) -> bool:
    """Return whether text names `<estimate>M`, alone or in a range `a–bM` with it."""
    for m in FIGURE.finditer(text):
        low = float(m[1])
        high = float(m[2]) if m[2] else low
        if low - FIGURE_TOLERANCE <= estimate <= high + FIGURE_TOLERANCE:
            return True
    return False


def _blocks_text(content: object) -> str:
    """Return a message content's text: the string, or its text blocks joined."""
    blocks = as_list(content)
    if blocks is None:
        return str(content or "")
    return " ".join(
        str(b.get("text") or "") for item in blocks if (b := as_dict(item)) is not None
    )


def _budget_answer(result: Mapping[str, object], estimate: float, label: str) -> bool:
    """Return whether an AskUserQuestion result answers the budget's figure.

    A question that names "budget" or the record's label, in its text or its header,
    and whose text or answer names the figure: a design question's answer that happens
    to name a number covers nothing (F74).
    """
    headers = {
        str(q.get("question") or ""): str(q.get("header") or "")
        for item in as_list(result.get("questions")) or []
        if (q := as_dict(item)) is not None
    }
    for question, answer in (as_dict(result.get("answers")) or {}).items():
        named = f"{question} {headers.get(question, '')}"
        if ("budget" in named.lower() or (label and label in named)) and (
            names_figure(f"{question} {answer}", estimate)
        ):
            return True
    return False


def _replies(
    paths: Iterable[pathlib.Path], estimate: float, label: str
) -> Iterator[tuple[str, str | None, bool]]:
    """Yield (kind, stamp, covers) of each turn's end and each reply of the user's.

    Kind is `end`, `answer` (to an AskUserQuestion) or `prompt` (typed); covers says
    whether it answers the figure: a budget question's answer naming it, or a typed
    prompt — an agent's return is none — after the lead's text that named it.
    """
    for path in paths:
        said = ""
        for r in read_records(path):
            message = as_dict(r.get("message"))
            if r.get("type") == "assistant" and message is not None:
                said = _blocks_text(message.get("content")).strip() or said
                if message.get("stop_reason") == "end_turn":
                    yield "end", None, False
                continue
            if not human(r):
                continue
            stamp = _text(r.get("timestamp"))
            result = as_dict(r.get("toolUseResult"))
            if result is not None and "answers" in result:
                yield "answer", stamp, _budget_answer(result, estimate, label)
                continue
            attachment = as_dict(r.get("attachment")) or {}
            prompt = attachment.get("prompt") or (message or {}).get("content")
            yield (
                "prompt",
                stamp,
                not is_return(_blocks_text(prompt)) and names_figure(said, estimate),
            )


REMINDER = re.compile(r"<system-reminder>.*?</system-reminder>", re.DOTALL)
SESSION_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


class Source(NamedTuple):
    """One of the user's own words: a prompt they typed or a label they selected."""

    text: str
    at: str  # the record's timestamp
    kind: str  # "prompt" or "answer"
    result: str  # an answer's tool_result text; "" for a prompt
    answers: Mapping[str, object]  # an answer's whole answers map; {} for a prompt
    asked: str = ""  # the question it answers (_bound, an answer's key); else ""
    # an answer's selected option's description, None when the record gives it not
    # once (_option); else ""
    about: str | None = ""
    others: tuple[str, ...] = ()  # an answer's other options' labels; else ()


# A record as _bound walks it: "system", "compact" (a compaction's boundary), "end"
# (the lead's finished turn, with its text) or "other"; that text; its parentUuid.
Link = tuple[str, str, str | None]


def _link(record: Mapping[str, object]) -> Link:
    """Return record as _bound walks it (Link): kind, a finished turn's text, parent.

    Only what the walk reads is kept, so the map of a long transcript stays small.
    """
    kind, said = str(record.get("type") or ""), ""
    message = as_dict(record.get("message")) or {}
    if kind == "system" and record.get("subtype") == "compact_boundary":
        kind = "compact"
    elif kind == "assistant" and message.get("stop_reason") == "end_turn":
        kind, said = "end", _blocks_text(message.get("content")).strip()
    elif kind != "system":
        kind = "other"
    parent = record.get("parentUuid")
    return kind, said, parent if isinstance(parent, str) else None


def _bound(record: Mapping[str, object], links: Mapping[str, Link]) -> str:
    """Return the text of the lead's finished turn a typed prompt answers, else "".

    Its `parentUuid` chain (links: each record's Link by its uuid), through `system`
    records only, must reach an assistant record that ended its turn (`end_turn`) with
    text. Why: only an unbroken chain proves the user saw that text last; a user or
    attachment record (another prompt, a tool result, a queued prompt) on it, a
    compaction (`compact_boundary`), a missing or revisited parent, or a record without
    its ids proves no question.
    """
    if not isinstance(record.get("uuid"), str):
        return ""
    kind, said, parent = "system", "", _link(record)[2]
    seen: set[str] = set()
    while kind == "system":
        if parent is None or parent in seen or parent not in links:
            return ""
        seen.add(parent)
        kind, said, parent = links[parent]
    return said if kind == "end" else ""


def _answer_sources(
    record: Mapping[str, object], result: Mapping[str, object], stamp: str
) -> list[Source]:
    """Return an answer record's sources: each label, bound to the question it answers.

    Each label of a multi-select answer on its own, with its option's description and
    the other options' labels (_option); result is its `toolUseResult`.
    """
    answers = as_dict(result.get("answers")) or {}
    said = result_text(record)
    return [
        Source(s, stamp, "answer", said, answers, q, *_option(result, q, s))
        for q, v in answers.items()
        for s in as_list(v) or [v]
        if isinstance(s, str)
    ]


def _option(
    result: Mapping[str, object], question: str, label: str
) -> tuple[str | None, tuple[str, ...]]:
    """Return the description of question's option labelled label, the others' labels.

    result is an AskUserQuestion `toolUseResult`, its `questions` as asked. The
    description is None unless the question is asked once there, one option carries
    label and its description is text. Why: a question or a label the record does not
    hold, or holds twice, once read as no description, so as no doubt.
    """
    found = [
        q
        for asked in as_list(result.get("questions")) or []
        if (q := as_dict(asked) or {}).get("question") == question
    ]
    if len(found) != 1:
        return None, ()
    options = [as_dict(o) or {} for o in as_list(found[0].get("options")) or []]
    labels = [o.get("label") for o in options]
    others = tuple(x for x in labels if isinstance(x, str) and x != label)
    if labels.count(label) != 1:
        return None, others
    about = options[labels.index(label)].get("description")
    return (about if isinstance(about, str) else None), others


def user_sources(session: str, *, whole: bool = False) -> list[Source]:
    """Return the user's own words in the current turn, one Source each.

    The turn: the records after the lead's newest `end_turn` (whole: every turn). A
    source is a prompt the user typed (`<system-reminder>` spans removed; an agent's
    return is none) or a label of an AskUserQuestion answer (each of a list's on its
    own). Why: the questions and their options, the lead's own text, hook output and
    agent returns are words the user never said, and a quote found there would record
    a ruling they never gave. No words without a UUID-shaped session id that names
    exactly one transcript: an id such as `*` would read every session's words. Each
    source's `asked` binds it to its question: a typed prompt's, the lead's text it
    answers (_bound); an answer's, its question; a queued prompt's, none (the user
    typed it before the lead's text it follows).
    """
    words: list[Source] = []
    if not SESSION_ID.fullmatch(session):
        return words
    paths = list(PROJECTS.glob(f"*/{glob.escape(session)}.jsonl"))
    links: dict[str, Link] = {}
    for path in paths if len(paths) == 1 else ():
        for r in read_records(path):
            if isinstance(uuid := r.get("uuid"), str):
                links[uuid] = _link(r)
            message = as_dict(r.get("message")) or {}
            if r.get("type") == "assistant":
                if message.get("stop_reason") == "end_turn" and not whole:
                    words = []
                continue
            if not human(r):
                continue
            stamp = _text(r.get("timestamp")) or ""
            result = as_dict(r.get("toolUseResult"))
            if result is not None:
                words += _answer_sources(r, result, stamp)
                continue
            attachment = as_dict(r.get("attachment"))
            prompt = (attachment or {}).get("prompt") or message.get("content")
            text = REMINDER.sub("", _blocks_text(prompt))
            if not is_return(text):
                asked = "" if attachment is not None else _bound(r, links)
                words.append(Source(text, stamp, "prompt", "", {}, asked))
    return words


# the words of the user's that name each base choice, word-bounded
BASE_CHOICES = {
    "pin": re.compile(r"\bpin\b", re.IGNORECASE),
    "catch-up": re.compile(r"\bcatch[ -]up\b", re.IGNORECASE),
    "merge": re.compile(r"\bmerge\b", re.IGNORECASE),
}


def names_choice(text: str, choice: str) -> bool:
    """Return whether text names the base choice (pin, catch-up or merge)."""
    rx = BASE_CHOICES.get(choice)
    return rx is not None and rx.search(text) is not None


def turn_results(session: str) -> list[str]:
    """Return the text of each tool_result in the session's current turn.

    The turn as user_sources reads it: the records after the newest `end_turn`; none
    without a UUID-shaped session id that names exactly one transcript.
    """
    texts: list[str] = []
    if not SESSION_ID.fullmatch(session):
        return texts
    paths = list(PROJECTS.glob(f"*/{glob.escape(session)}.jsonl"))
    for path in paths if len(paths) == 1 else ():
        for r in read_records(path):
            message = as_dict(r.get("message")) or {}
            if (
                r.get("type") == "assistant"
                and message.get("stop_reason") == "end_turn"
            ):
                texts = []
            elif text := result_text(r):
                texts.append(text)
    return texts


def user_words(session: str) -> list[tuple[str, str]]:
    """Return (text, timestamp) of each of the user's own words in the current turn.

    user_sources' text and timestamp.
    """
    return [(s.text, s.at) for s in user_sources(session)]


def turn_answer(
    paths: Iterable[pathlib.Path], estimate: float, label: str
) -> str | None:
    """Return when the current turn of these transcripts answered the figure, else None.

    A budget question's answer in the turn, or the typed prompt that opened it after
    the lead's text that named the figure (F74).
    """
    answered, opened = None, False
    for kind, stamp, covers in _replies(paths, estimate, label):
        if kind == "end":
            answered, opened = None, False
            continue
        if covers and (kind == "answer" or not opened):
            answered = stamp
        opened = opened or kind == "prompt"
    return answered


def answered_this_turn(session: str, estimate: float, label: str) -> str | None:
    """Return when the user answered the figure in the lead's current turn, else None.

    Why: a lead that asked "raise the budget to 45M?" and recorded it after the answer
    was held for a second answer, and that question sat 1 h 52 min while finished groups
    waited (F93); a design question's answer that named 47M was once taken for the
    budget's (F74).
    """
    return turn_answer(session_transcripts(session), estimate, label)


def answered_since(
    paths: Iterable[pathlib.Path], since: str, estimate: float, label: str
) -> str | None:
    """Return when the user first answered the figure from `since` on, else None.

    In these transcripts of the lead session that recorded a budget, by the rule of
    turn_answer, in any turn: a prompt counts only after the lead told the figure — the
    hook proves the user saw it. An answer in another lead session never counts: "read
    the handoff and proceed" there once approved a figure that session never told
    (F74). No prompt of the user's anywhere (headless `claude -p`, or a changed
    transcript format) answers at `since`: the hold never waits on it.
    """
    ever = False
    for kind, stamp, covers in _replies(paths, estimate, label):
        if kind == "end":
            continue
        ever = True
        if covers and (stamp or "") >= since:
            return stamp or since
    return None if ever else since


def finished_spans(
    paths: Iterable[pathlib.Path], want: Callable[[str], bool]
) -> list[tuple[str, float]]:
    """Return (name, minutes) of each finished agent of these lead transcripts.

    Each agent whose name `want` accepts: from its first record to its last turn that
    ended with no tool call pending.
    """
    spans: list[tuple[str, float]] = []
    for agent, first, last in _finished(paths, want):
        start, end = epoch(first), epoch(last)
        if start is not None and end is not None:
            spans.append((agent, (end - start) / 60))
    return spans


def first_finished(paths: Iterable[pathlib.Path], prefix: str) -> str | None:
    """Return when the first agent named `prefix`… of these lead transcripts finished.

    Finished as finished_spans reads it; None while none has.
    """
    ends = [last for _, _, last in _finished(paths, lambda a: a.startswith(prefix))]
    return min(ends) if ends else None


def _finished(
    paths: Iterable[pathlib.Path], want: Callable[[str], bool]
) -> Iterator[tuple[str, str, str]]:
    """Yield (name, first, last) stamps of each finished agent of these transcripts.

    Each agent whose name `want` accepts: its first record's stamp and that of its last
    turn, when that turn ended with no tool call pending.
    """
    for path in paths:
        for meta in (path.parent / path.stem / "subagents").glob("agent-*.meta.json"):
            agent = str(load_json(meta).get("name") or "")
            if not want(agent):
                continue
            first: object = None
            last: object = None
            for r in read_records(
                meta.with_name(meta.name[: -len(".meta.json")] + ".jsonl")
            ):
                first = first or r.get("timestamp")
                message = as_dict(r.get("message"))
                if r.get("type") == "assistant" and message is not None:
                    # Finished: its last turn ended with no tool call pending.
                    last = (
                        r.get("timestamp")
                        if message.get("stop_reason") == "end_turn"
                        else None
                    )
            if (
                isinstance(first, str)
                and isinstance(last, str)
                and epoch(first) is not None
                and epoch(last) is not None
            ):
                yield agent, first, last


def _idle_notice(record: Mapping[str, object], tag: str) -> Record | None:
    """Return the idle notice a lead's record carries inside `tag`, else None."""
    message = as_dict(record.get("message"))
    content = message.get("content") if message is not None else None
    if not (isinstance(content, str) and tag in content):
        return None
    body = content.partition(tag)[2].partition(">")[2]
    try:
        notice = as_dict(parse_json(body.partition("</teammate-message>")[0]))
    except ValueError:
        return None
    return notice if notice and notice.get("type") == "idle_notification" else None


def _notice_state(notice: Mapping[str, object]) -> str:
    """Return what an idle notice says of its agent: `ended`, `limit` or `returned`."""
    if notice.get("completedStatus") == "failed":
        return "ended"
    return "limit" if notice.get("idleReason") == "failed" else "returned"


def recipient_state(
    paths: Iterable[pathlib.Path], name: str, *, skip: str = ""
) -> tuple[str, str, str]:
    """Return (state, stamp, reason) of agent `name` since its last dispatch.

    One pass over these lead transcripts serves both readers of a lead's message, the
    ended-agent refusal and the returned-group line. By its latest idle notice after
    its last dispatch: `ended` when the notice says its run ended (`completedStatus:
    failed`), with its failure reason; `limit` when it has only `idleReason: failed`,
    an agent stopped at a limit that a message resumes (all seven such agents messaged
    did); `returned` for any other notice; `messaged` when, after a `returned` or
    `limit` notice, the lead sent it a message (but the call `skip` names, the one
    being checked); `running`, with no stamp, when no notice came since.
    """
    tag = f'<teammate-message teammate_id="{name}"'
    last: tuple[str, str, str] | None = None
    dispatched = messaged = ""
    for path in paths:
        for r in read_records(path):
            at = _text(r.get("timestamp")) or ""
            for block in tool_uses(r):
                given = as_dict(block.get("input")) or {}
                if given.get("name") == name:
                    dispatched = max(dispatched, at)
                elif (block.get("name"), given.get("to")) == ("SendMessage", name):
                    messaged = max(messaged, at if block.get("id") != skip else "")
            notice = _idle_notice(r, tag)
            stamp = str((notice or {}).get("timestamp") or at)
            if notice is None or (last and stamp < last[1]):
                continue
            reason = str(notice.get("failureReason") or "")
            last = (_notice_state(notice), stamp, reason)
    if last is None or last[1] <= dispatched:
        return "running", "", ""
    if last[0] != "ended" and messaged > last[1]:
        return "messaged", last[1], last[2]
    return last


def notified(record: Mapping[str, object]) -> set[str]:
    """Return the ids of the background jobs a task notification here reports ended.

    One with a `<status>` (a monitor's event in between has none).
    """
    attachment = as_dict(record.get("attachment")) or {}
    origin = as_dict(record.get("origin") or attachment.get("origin"))
    if origin is None or origin.get("kind") != "task-notification":
        return set()
    message = as_dict(record.get("message"))
    content = message.get("content") if message is not None else None
    text = str(attachment.get("prompt") or "") + json.dumps(content)
    return {
        m[1]
        for block in re.finditer(
            r"<task-notification>(.*?)</task-notification>", text, re.DOTALL
        )
        if "<status>" in block[1]
        and (m := re.search(r"<task-id>(\w+)</task-id>", block[1]))
    }


def _started_job(record: Record, block: Record, what: str | None) -> Job | None:
    """Return the job a tool result block of record says its call started, or None."""
    text = json.dumps(block.get("content"))
    # The id Claude Code records with a result that started a job: an output that
    # quotes another job's start message (a file or transcript read back) starts none.
    job = r"\w+"
    if "toolUseResult" in record:
        result = as_dict(record["toolUseResult"])
        if result is None:
            return None
        own = result.get("backgroundTaskId") or result.get("taskId")
        if not own:
            return None
        job = re.escape(str(own))
    # run_in_background, or a foreground command moved there at its timeout or, an
    # unnamed or headless agent's, after 180 s
    if m := re.search(
        rf"(?:in background with ID: |moved to the background \(ID: )({job})"
        r"\)?(?: after running for \d+s)?\. "
        r"Output is being written to: (\S+?\.output)",
        text,
    ):
        return m[1], what, m[2]
    if m := re.search(rf"Monitor started \(task ({job})", text):
        return m[1], what, None
    return None


def started_jobs(
    transcript: StrPath,
) -> tuple[list[Job], set[str], pathlib.Path | None]:
    """Return the background shells and monitors an agent's transcript started.

    Returns (jobs, ended, tasks): jobs as (id, what, output file or None for a monitor),
    the ids a task notification or a TaskStop of its own ended, and the directory a
    shell's output was written to (None when no shell started).
    """
    calls: dict[object, str | None] = {}
    stops: dict[object, object] = {}
    ended: set[str] = set()
    jobs: list[Job] = []
    # An api-request-blob record repeats earlier results without their toolUseResult:
    # read as its own, a printed start message started a job, and a real one twice.
    written = (
        r for r in read_records(transcript) if r.get("type") != "api-request-blob"
    )
    for r in written:
        ended |= notified(r)
        message = as_dict(r.get("message"))
        content = as_list(message.get("content")) if message is not None else None
        for item in content or []:
            c = as_dict(item)
            if c is None:
                continue
            arg = as_dict(c.get("input")) or {}
            kind, use_id = c.get("type"), c.get("tool_use_id")
            if kind == "tool_use" and c.get("name") in ("Bash", "Monitor"):
                calls[c.get("id")] = _text(arg.get("command")) or _text(
                    arg.get("description")
                )
            elif kind == "tool_use" and c.get("name") == "TaskStop":
                stops[c.get("id")] = arg.get("task_id") or arg.get("shell_id")
            elif kind == "tool_result" and use_id in stops:
                if not c.get("is_error"):
                    ended.add(str(stops[use_id]))
            elif kind == "tool_result" and use_id in calls:
                job = _started_job(r, c, calls[use_id])
                if job is not None:
                    jobs.append(job)
    outputs = [output for _, _, output in jobs if output is not None]
    return jobs, ended, pathlib.Path(outputs[-1]).parent if outputs else None


def tasks_dir(transcript: pathlib.Path, session: str) -> pathlib.Path:
    """Return where an agent's monitors write their output when no shell of its said.

    A monitor's output sits beside the shells', mostly in
    <temp root>/claude-<uid>/<project>/<session>/tasks — one team's sat under another
    id. Claude Code's temp root is $CLAUDE_CODE_TMPDIR, else the system temp dir
    ($TMPDIR, else /tmp): a fixed /tmp missed both.
    """
    return pathlib.Path(
        os.environ.get("CLAUDE_CODE_TMPDIR") or tempfile.gettempdir(),
        f"claude-{os.getuid()}",
        transcript.parents[2].name,
        session,
        "tasks",
    )


def agent_transcript(
    event: Mapping[str, object], session: str, agent: str
) -> pathlib.Path | None:
    """Return the transcript of agent id `agent` of a session, or None.

    The hook event's own transcript when it is the agent's, else one under it or under
    any project's dir of the session.
    """
    name = f"agent-{agent}.jsonl"
    given = pathlib.Path(_text(event.get("transcript_path")) or "")
    candidates = [given] if given.name == name else []
    if given.suffix == ".jsonl":
        candidates.append(given.parent / given.stem / "subagents" / name)
    candidates += PROJECTS.glob(f"*/{session}/subagents/{name}")
    return next((p for p in candidates if p.is_file()), None)


def agent_name(transcript: pathlib.Path) -> str | None:
    """Return the name an agent was dispatched with, from its meta file, or None."""
    meta = load_json(transcript.with_name(transcript.stem + ".meta.json"))
    return _text(meta.get("name"))


def context(transcript: pathlib.Path) -> int:
    """Return the tokens of context of an agent's latest turn."""
    with transcript.open("rb") as fh:
        _ = fh.seek(max(0, transcript.stat().st_size - TAIL_BYTES))
        lines = fh.read().decode("utf-8", "replace").splitlines()
    for line in reversed(lines):
        try:
            r = as_dict(parse_json(line))
        except ValueError:
            continue
        message = as_dict(r.get("message")) if r is not None else None
        usage = as_dict(message.get("usage")) if message is not None else None
        if (
            r is not None
            and r.get("type") == "assistant"
            and message is not None
            and usage
            and message.get("model") != "<synthetic>"
        ):
            return sum(
                _tokens(usage, k)
                for k in (
                    "input_tokens",
                    "cache_read_input_tokens",
                    "cache_creation_input_tokens",
                )
            )
    return 0


def dispatch_text(transcript: StrPath) -> str:
    """Return the prompt an agent was dispatched with: its first user record's."""
    for r in read_records(transcript):
        if r.get("type") == "user":
            content = (as_dict(r.get("message")) or {}).get("content")
            blocks = as_list(content)
            if blocks is not None:
                content = " ".join(
                    str(b.get("text") or "")
                    for item in blocks
                    if (b := as_dict(item)) is not None
                )
            return str(content or "")
    return ""


def last_reads(
    transcript: StrPath, files: Iterable[pathlib.Path], tools: Container[object]
) -> dict[pathlib.Path, float]:
    """Return {file: when the agent last named it in a call of one of `tools`}."""
    last: dict[pathlib.Path, float] = {}
    for r in read_records(transcript):
        # An api-request-blob record repeats an earlier tool_use with no timestamp;
        # letting it overwrite would erase the read the timestamped record already
        # counted.
        stamp = epoch(r.get("timestamp") or "")
        if stamp is None:
            continue
        for block in tool_uses(r):
            said = json.dumps(block.get("input"))
            for f in files:
                if block.get("name") in tools and f.name in said:
                    last[f] = stamp
    return last
