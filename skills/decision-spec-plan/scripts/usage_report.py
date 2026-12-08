#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Cost of a decision-spec-plan run, read from Claude Code's session transcripts.

Prints the lead's and every subagent's cost with turns and mean/max context per turn, so
a gate can report what the round cost and which agent ran long, and each one's model and
effort (every effort its requests ran at, `high/xhigh` for a change mid-run), so a
role's tier can be judged afterwards. Units are Opus 5.5 input tokens — 1M units is
about $4 at API prices (read 2026-10-17): 5-minute cache write x1.25, 1-hour cache write
x2, output x5, cache read x0.05; Sonnet 5.5 costs x0.5 of that with the same cache-read
share, Haiku 5.5 x0.025 (x0.125 for a prompt over 100k tokens) with cache reads at x0.1
of its input, Fable 5.2 x2 with cache reads at x0.025 of its input (read 2026-11-03); a
model no family names is priced as Opus and named on an `unknown model` line. Before
2026-10-17 the units read cache at x0.1 and Sonnet at x0.6 (costs.md has the
conversion). Output is a lower bound: transcripts store thinking
redacted and streamed snapshots undercount it.

Usage:
    usage_report.py [session-id] [--project-dir DIR] [--since ISO-TIMESTAMP]
        [--until ISO-TIMESTAMP] [--top N] [--groups] [--repo DIR]

Without a session id it reports the running session ($CLAUDE_CODE_SESSION_ID) of the
project whose directory is the current working directory, else that project's newest
session. `--project-dir` is the transcript dir (~/.claude/projects/<slug>) or the
project's own directory. `--since` and `--until` count only records in that span (e.g.
from the skill's start). Sessions a hook or plugin started through the Agent SDK in the
project or one of its worktrees (entrypoint `sdk-*`, e.g. a security review of every
commit) are counted too, over the same span — up to the last record of the lead or its
agents without `--until`: 53 and 87 of them cost two runs 3.0M each in a day, uncounted.
So are those in the lead's repository and its worktrees when the lead ran outside it:
the repository is `--repo`'s, else the one the lead's route was activated for
(`route_state.py --activate`) — two rounds led from outside the repository reported
none of their 28 and 118. A worktree removed from inside the checkout still counts; one
removed from beside it does not, as nothing it recorded tells it from another clone
named alike.
After the agent lines, `effort <k> of <n> agents not at high` counts every agent whose
requests ran at anything but `high` alone, and names them.
`--groups` adds a line per `exec-` agent: a task group (`exec-<plan-id>-g<n>`) shows its
context at its first edit, its peak, the plan tasks it finished (its dispatch's `Your
tasks:` list against its last checkpoint's `Next task:`), the context each task added
and its compactions; any other `exec-` agent shows `tasks=-` and stays out of the
medians. A group whose dispatch says its tasks are prose (`[doc]` tasks) ends its line
with `doc` and stays out of the fit. Then the medians, how many tasks fit between the
median first edit and the context stop — the size `--next` gives the lane's next
groups — and how many groups finished no task; and each group's cache rewrites: turns
that wrote the whole prompt again after a gap past the cache's 5 minutes. A line
`cache` sums those rewrites over every agent.
Exit 0 on a report, 2 when no transcript is found or `--repo` is in no repository.
"""

import argparse
import pathlib
import re
import statistics
import sys
from collections.abc import Sequence
from typing import TypedDict

from dsp_route import transcript
from dsp_route.common import CONTEXT_STOP, NEXT

WEIGHTS = {"input": 1.0, "write_5m": 1.25, "write_1h": 2.0, "output": 5.0}
# (model family, price against Opus 5.5, cache read against the model's input); a model
# no family names is priced at OPUS, the fallback, and named in the report
MODELS = (
    ("haiku", 0.025, 0.1),
    ("sonnet", 0.5, 0.05),
    ("fable", 2.0, 0.025),
    ("opus", 1.0, 0.05),
)
OPUS = (1.0, 0.05)
HAIKU_LONG = 100_000
CACHE_LIFE = 300  # seconds: the default prompt-cache lifetime
LONG_TURNS = 150
LONG_CONTEXT = 300_000
EDITS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}
# a task group's agent name (execution.md); any other exec- agent is no task group
TASK_GROUP = re.compile(r"exec-p\d+-\d+[a-z]?-g\d+")
# the task list next_groups' dispatch prompt names
YOUR_TASKS = re.compile(r"\bYour tasks: (\d+(?:, \d+)*)\.")
# the sentence next_groups' dispatch prompt adds after the task list of a doc group
DOC_TASKS = "Each is a [doc] task: prose only."


class Row(TypedDict):
    """One transcript's cost, as scan() returns it."""

    units: float
    idle: float
    rewrites: int
    rewrite_units: float
    contexts: list[int]
    model: str | None
    effort: str
    first: str | None
    last: str | None
    # requests with tokens priced as Opus because no family names their model ("-":
    # none recorded)
    unknown: dict[str, int]


class Agent(Row):
    """A subagent's scan() row, with its label, name and transcript."""

    label: str
    name: str
    path: pathlib.Path


class GroupStats(TypedDict):
    """An exec- agent's context at its first edit and peak, tasks and compactions.

    tasks is None for an agent that is no task group or whose dispatch names no tasks;
    doc is true for a task group whose dispatch says its tasks are prose (DOC_TASKS).
    """

    first_edit: int | None
    peak: int
    tasks: int | None
    compacted: int
    doc: bool


class TaskFit(TypedDict):
    """The plan tasks that fit a group, over the groups that finished one or more."""

    fit: int
    groups: int
    first: float
    growth: float


class Args(argparse.Namespace):
    """The command line, as main() parses it.

    Each value is the option's default: argparse leaves a value the namespace already
    has until the option is given.
    """

    session: str | None = None
    project_dir: pathlib.Path | None = None
    since: str | None = None
    until: str | None = None
    top: int = 40
    groups: bool = False
    repo: pathlib.Path | None = None


def family(model: str | None) -> tuple[str, float, float] | None:
    """Return the MODELS row whose family the model's name holds, None for no match."""
    return next((row for row in MODELS if row[0] in (model or "")), None)


def rates(model: str | None, prompt: int) -> tuple[float, float]:
    """Return (price factor, cache-read weight) of one request.

    A Haiku prompt over 100k costs 5x; a model no family names is priced as Opus.
    """
    row = family(model)
    if row is None:
        return OPUS
    name, factor, read = row
    long = name == "haiku" and prompt > HAIKU_LONG
    return (factor * 5 if long else factor), read


def scan(path: pathlib.Path, since: str | None, until: str | None = None) -> Row:
    """Return one transcript's weighted units, context sizes, model and time span."""
    units = idle = rewrite_units = 0.0
    rewrites = 0
    contexts: list[int] = []
    model = None
    efforts: list[str] = []
    unknown: dict[str, int] = {}
    first = last = None
    for q in transcript.requests(path, since, until):
        stamp = q["stamp"]
        model = q["model"] or model
        if q["effort"] and q["effort"] not in efforts:
            efforts.append(q["effort"])
        first = first or stamp
        last = stamp or last
        fresh, write_all, write_1h = q["fresh"], q["write_all"], q["write_1h"]
        read, out = q["read"], q["out"]
        if fresh + write_all + read + out > 0 and family(model) is None:
            unknown[model or "-"] = unknown.get(model or "-", 0) + 1
        factor, read_weight = rates(model, fresh + write_all + read)
        writes = factor * (
            WEIGHTS["write_5m"] * (write_all - write_1h)
            + WEIGHTS["write_1h"] * write_1h
        )
        units += writes + factor * (
            WEIGHTS["input"] * fresh + read_weight * read + WEIGHTS["output"] * out
        )
        # past the cache's life the whole prompt is written again: when the user ended
        # the wait, that is the wait's cost; after a task group's return it is the
        # wave's (F93)
        if q["gap"] >= CACHE_LIFE and write_all > read:
            rewrites += 1
            rewrite_units += writes
            if q["waited"]:
                idle += writes
        contexts.append(fresh + write_all + read)
    return {
        "units": units,
        "idle": idle,
        # every rewrite after a gap past the cache's life, waited for or not: an
        # agent's own 10-minute wait loop or long foreground command cost 56M of 274M
        # in one window (F92)
        "rewrites": rewrites,
        "rewrite_units": rewrite_units,
        "contexts": contexts,
        "model": model,
        # every effort its requests ran at, in order: the lead may set it per dispatch
        "effort": "/".join(efforts) or "-",
        "first": first,
        "last": last,
        "unknown": unknown,
    }


def dispatch_tasks(text: str) -> list[int] | None:
    """Return the plan tasks a dispatch prompt names in its `Your tasks:` line."""
    m = YOUR_TASKS.search(text)
    return [int(n) for n in m[1].split(", ")] if m else None


def finished(tasks: list[int], next_task: str | None) -> int:
    """Return how many of a dispatch's tasks lie before its last `Next task:` value.

    The tasks run in the dispatch's order; a value between them that is none of them
    counts the tasks below it.
    """
    if next_task is None:
        return 0
    if next_task.lower() == "none" or int(next_task) > max(tasks):
        return len(tasks)
    if int(next_task) in tasks:
        return tasks.index(int(next_task))
    return sum(1 for t in tasks if t < int(next_task))


def group_stats(
    agent: Agent, since: str | None, until: str | None = None
) -> GroupStats:
    """Return an exec- agent's first-edit and peak context, tasks and compactions.

    Its tasks are those of its dispatch's list before the `Next task:` of its last
    checkpoint write.
    """
    path = agent["path"]
    first_edit = None
    next_task = None
    for context, name, arg in transcript.tool_calls(path, since, until):
        if name in EDITS and first_edit is None:
            first_edit = context
        text = arg.get("content") if name == "Write" else arg.get("new_string")
        target = str(arg.get("file_path") or "")
        if target.endswith("-checkpoint.md") and (m := NEXT.search(str(text or ""))):
            next_task = m[1]
    dispatch = (
        transcript.dispatch_text(path) if TASK_GROUP.fullmatch(agent["name"]) else None
    )
    listed = None if dispatch is None else dispatch_tasks(dispatch)
    compacted = 0
    for record in transcript.read_records(path):
        stamp = str(record.get("timestamp") or "")
        if stamp and ((since and stamp < since) or (until and stamp > until)):
            continue
        compacted += record.get("isCompactSummary") is True
    return {
        "first_edit": first_edit,
        "peak": max(agent["contexts"]),
        "tasks": None if listed is None else finished(listed, next_task),
        "compacted": compacted,
        "doc": dispatch is not None and DOC_TASKS in dispatch,
    }


def task_fit(groups: Sequence[GroupStats]) -> TaskFit | None:
    """Return the tasks that fit a group, over the groups that finished one or more.

    None when no group did. A doc group stays out: its prose tasks would understate
    a code task's context.
    """
    firsts: list[int] = []
    growths: list[float] = []
    for g in groups:
        first, tasks = g["first_edit"], g["tasks"]
        if tasks and first is not None and not g["doc"]:
            firsts.append(first)
            growths.append((g["peak"] - first) / tasks)
    if not firsts:
        return None
    first, growth = statistics.median(firsts), statistics.median(growths)
    # the floor only guards a zero median growth
    fit = max(0, int((CONTEXT_STOP - first) // max(growth, 1.0)))
    return {"fit": fit, "groups": len(firsts), "first": first, "growth": growth}


def sdk_sessions(
    lead_path: pathlib.Path,
    since: str | None,
    until: str | None,
    *,
    repo: str | None = None,
    seen: set[pathlib.Path] | None = None,
) -> list[Row]:
    """Return the scan() rows of the hook sessions beside a lead.

    The sessions are transcript.sdk_transcripts' in `repo`; one in `seen` is left out,
    and each counted one is added to it.
    """
    seen = set() if seen is None else seen
    rows: list[Row] = []
    for path in transcript.sdk_transcripts(lead_path.parent, lead_path, since, repo):
        if path in seen:
            continue
        row = scan(path, since, until)
        if row["contexts"]:
            rows.append(row)
            seen.add(path)
    return rows


def route_cost(
    lead_path: pathlib.Path,
    since: str | None,
    until: str | None = None,
    *,
    repo: str | None = None,
    seen: set[pathlib.Path] | None = None,
) -> tuple[Row, list[Agent], list[Row]]:
    """Return (lead, agents, sdk sessions) of a lead session in [since, until].

    Each is a scan() row; `repo` and `seen` are sdk_sessions'.
    """
    lead = scan(lead_path, since, until)
    agents = subagents(lead_path, since, until)
    # Hook sessions go on after the round: without --until, up to its last record.
    end = until or max((r["last"] for r in [lead, *agents] if r["last"]), default=None)
    sdk = sdk_sessions(lead_path, since or lead["first"], end, repo=repo, seen=seen)
    return lead, agents, sdk


def subagents(
    lead_path: pathlib.Path, since: str | None, until: str | None = None
) -> list[Agent]:
    """Return the scan() rows of a session's subagents, each with label, name, path."""
    agents: list[Agent] = []
    for path, label, name in transcript.subagent_transcripts(lead_path, since):
        row = scan(path, since, until)
        if row["contexts"]:
            agents.append(Agent(**row, label=label, name=name, path=path))
    return agents


def unknown_lines(rows: Sequence[Row]) -> list[str]:
    """Return a line per model no family matched, its requests over rows, by name."""
    unknown: dict[str, int] = {}
    for row in rows:
        for name, n in row["unknown"].items():
            unknown[name] = unknown.get(name, 0) + n
    return [
        f"unknown model {name} priced as Opus: {unknown[name]} requests"
        for name in sorted(unknown)
    ]


def describe(row: Row) -> str:
    """Return a row's units, turns and mean and peak context, flagged LONG if so."""
    turns = len(row["contexts"])
    mean = statistics.mean(row["contexts"]) if turns else 0
    peak = max(row["contexts"]) if turns else 0
    flag = " LONG" if turns > LONG_TURNS or mean > LONG_CONTEXT else ""
    return (
        f"{row['units'] / 1e6:6.1f}M  turns={turns:4d}  mean={mean / 1e3:4.0f}k  "
        f"max={peak / 1e3:4.0f}k{flag}"
    )


def kilo(tokens: float | None) -> str:
    """Return a token count in thousands, `-` for none."""
    return "    -" if tokens is None else f"{tokens / 1e3:4.0f}k"


def group_lines(
    agents: list[Agent], since: str | None, until: str | None = None
) -> list[str]:
    """Return a line per `exec-` agent, then the task groups' medians and fit."""
    lines: list[str] = []
    counted: list[GroupStats] = []
    minutes: list[float] = []
    costs: list[float] = []
    for row in sorted(agents, key=lambda a: a["first"] or ""):
        name = row["name"]
        if not name.startswith("exec-"):
            continue
        stats = group_stats(row, since, until)
        first, peak, tasks = stats["first_edit"], stats["peak"], stats["tasks"]
        growth = (peak - first) / tasks if first is not None and tasks else None
        span = (
            (transcript.epoch(row["last"]) or 0) - (transcript.epoch(row["first"]) or 0)
        ) / 60
        if tasks is not None:
            counted.append(stats)
            minutes.append(span)
            costs.append(row["units"])
        done = "tasks=-" if tasks is None else f"tasks={tasks:2d}"
        lines.append(
            f"group  {name[:32]:32s}  turns={len(row['contexts']):4d}  "
            f"first-edit={kilo(first)}  peak={kilo(peak)}  {done}  "
            f"per-task={kilo(growth)}  compacted={stats['compacted']}  "
            f"{span:4.0f} min  {row['units'] / 1e6:5.1f}M  rewrites={row['rewrites']}"
            + (" doc" if stats["doc"] else "")
        )
    if not counted:
        return lines
    stop = f"{CONTEXT_STOP // 1000}k"
    summary = (
        f"groups {len(counted)}: median {statistics.median(minutes):.0f} min, "
        f"{statistics.median(costs) / 1e6:.1f}M"
    )
    fit = task_fit(counted)
    if fit is not None:
        n = fit["fit"]
        # 0: the first task alone runs past the stop, which "about 0" hid
        fits = (
            "under one task fits"
            if n == 0
            else f"about {n} {'task fits' if n == 1 else 'tasks fit'}"
        )
        summary += (
            f"; first edit at {kilo(fit['first']).strip()}, "
            f"+{kilo(fit['growth']).strip()} context per task: {fits} under {stop}"
        )
    none = sum(1 for g in counted if g["tasks"] == 0)
    past = sum(1 for g in counted if g["peak"] >= CONTEXT_STOP)
    compacted = sum(1 for g in counted if g["compacted"])
    summary += (
        f"; {none} of {len(counted)} groups finished no task ({past} peaked past "
        f"{stop}, {compacted} compacted)"
    )
    return [*lines, summary]


def main() -> int:
    """Print the cost report of a session.

    Returns:
        The exit code: 0 on a report, 2 when no transcript is found.
    """
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    _ = parser.add_argument("session", nargs="?")
    _ = parser.add_argument("--project-dir", type=pathlib.Path)
    _ = parser.add_argument("--since", type=transcript.timestamp)
    _ = parser.add_argument("--until", type=transcript.timestamp)
    _ = parser.add_argument("--top", type=int)
    _ = parser.add_argument("--groups", action="store_true")
    _ = parser.add_argument("--repo", type=pathlib.Path)
    args = parser.parse_args(namespace=Args())
    repo = transcript.repository(args.repo) if args.repo else None
    if args.repo and repo is None:
        parser.error(f"--repo {args.repo} is in no git repository")

    lead_path = transcript.find_lead(args.project_dir, args.session)
    if not lead_path.exists():
        print(f"no transcript at {lead_path}", file=sys.stderr)
        return 2

    lead, agents, sdk = route_cost(lead_path, args.since, args.until, repo=repo)
    agent_units = sum(a["units"] for a in agents)
    sdk_units = sum(s["units"] for s in sdk)
    total = lead["units"] + agent_units + sdk_units
    print(f"session {lead_path.stem}  {lead['first'] or '-'} .. {lead['last'] or '-'}")
    print(
        f"total {total / 1e6:.1f}M = lead {lead['units'] / 1e6:.1f}M + {len(agents)} "
        f"agents {agent_units / 1e6:.1f}M + {len(sdk)} hook sessions "
        f"{sdk_units / 1e6:.1f}M"
    )
    print(f"lead   {describe(lead)}  effort {lead['effort']}")
    ordered = sorted(agents, key=lambda a: -a["units"])
    for row in ordered[: args.top]:
        print(
            f"agent  {describe(row)}  {str(row['model'])[:18]:18s}  "
            f"{row['effort']:11s}  {row['label'][:60]}"
        )
    if len(agents) > args.top:
        print(f"... {len(agents) - args.top} more agents")
    # every dispatch names effort high: a mid-run change or none is a dispatch error
    off = [a["name"] or a["label"] for a in ordered if a["effort"] != "high"]
    print(
        f"effort {len(off)} of {len(agents)} agents not at high"
        + (f": {', '.join(off)}" if off else "")
    )
    if args.groups:
        print(
            "\n".join(group_lines(agents, args.since, args.until))
            or "no exec- task groups"
        )
    rewrites = sum(a["rewrites"] for a in agents)
    if rewrites:
        print(
            f"cache  {sum(a['rewrite_units'] for a in agents) / 1e6:6.1f}M  {rewrites} "
            "agent turns wrote the whole prompt again after a gap past the cache's 5 "
            "minutes (dsp-deep: wait in calls under 4 minutes, long commands in the "
            "background; F92)"
        )
    if sdk:
        print(
            f"hook   {sdk_units / 1e6:6.1f}M  {len(sdk)} sessions a hook or plugin "
            "started through the Agent SDK in this project and its worktrees "
            "(entrypoint sdk-*)"
        )
    for line in unknown_lines((lead, *agents, *sdk)):
        print(line)
    print(
        f"LONG = more than {LONG_TURNS} turns or a mean context above "
        f"{LONG_CONTEXT // 1000}k per turn"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
