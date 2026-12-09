# SPDX-License-Identifier: MIT
"""--budget: record the route's total; a later record is a raise of it.

The hook then holds the lead's `exec-` dispatches to it (execution.md, F74).
"""

import argparse
import os
import pathlib
from collections.abc import Mapping, Sequence
from typing import TypedDict

from .common import (
    ASKED_HOLDS,
    BUDGETS,
    EXEC,
    REGISTRY,
    ROUTE_WIDE,
    Budget,
    RouteArgs,
    answered_line,
    budgets,
    checked,
    load_json,
    route_args,
    save_budget,
)
from .spending import phases, spend
from .transcript import (
    PROJECTS,
    answered_since,
    answered_this_turn,
    first_finished,
    leads,
    names_choice,
    now,
    session_transcripts,
    slug,
    user_words,
)

# with no measured group of its own the route is sized on the newest this many task
# groups of earlier routes; a later change tunes the count, never a day window
PRIOR_GROUPS = 10
# a re-record at most this share above the last answered figure keeps its answer
KEEP_BAND = 0.05


class Fit(TypedDict):
    """The plan tasks that fit a task group, where they were measured, and its line."""

    tasks: int
    source: str
    line: str


class BudgetArgs(argparse.Namespace):
    """The arguments of --budget.

    Each value is the option's default: argparse leaves a value the namespace already
    has until the option is given.
    """

    budget: str = ""
    estimate: float | None = None
    agents: int | None = None
    tasks: int | None = None
    planning_dir: str | None = None
    phase: str | None = None
    repo: str | None = None
    base: str | None = None


def measured_fit(marker: pathlib.Path, plan: str | None) -> Fit | None:
    """Return the plan tasks that fit a task group, measured by usage_report.

    On the groups of this lane (`plan`), else of this route, else the newest
    PRIOR_GROUPS of earlier routes in the route's project and its leads' dirs; only
    groups that finished a task count. None when no group did.
    """
    import usage_report

    route = route_args(load_json(marker))
    lead_paths = leads({}, marker)

    def stats_of(path: pathlib.Path) -> list[tuple[str, str, usage_report.GroupStats]]:
        return [
            (a["name"], a["last"] or "", usage_report.group_stats(a, None))
            for a in usage_report.subagents(path, None)
            if usage_report.TASK_GROUP.fullmatch(a["name"])
        ]

    def fit_of(source: str, groups: list[usage_report.GroupStats]) -> Fit | None:
        fit = usage_report.task_fit(groups)
        if fit is None:
            return None
        n = fit["groups"]
        named = source.format(f"{n} {'group' if n == 1 else 'groups'}")
        tasks = fit["fit"]
        # a fit of 0 tasks is a group that ran out before its first task finished
        line = (
            f"measured fit: about {tasks} tasks a group ({named})"
            if tasks
            else f"measured fit: under one task fits a group ({named})"
        )
        return {"tasks": tasks, "source": named, "line": line}

    route_groups = [g for lead in lead_paths for g in stats_of(lead)]
    chosen = [
        (
            "this route's {}",
            [s for name, _, s in route_groups if route.phase in phases(name)],
        )
    ]
    if plan:
        lane = [s for name, _, s in route_groups if name.startswith(f"exec-{plan}-g")]
        chosen.insert(0, ("this lane's {}", lane))
    for source, groups in chosen:
        if fit := fit_of(source, groups):
            return fit
    dirs = [PROJECTS / slug(route.repo)] if route.repo else []
    dirs += [lead.parent for lead in lead_paths]
    sessions = dict.fromkeys(
        s.resolve()
        for d in dict.fromkeys(d.resolve() for d in dirs)
        for s in d.glob("*.jsonl")
    )
    prior: list[tuple[str, usage_report.GroupStats]] = []
    for session in sorted(sessions, key=lambda s: s.stat().st_mtime, reverse=True):
        prior += [(last, s) for _, last, s in stats_of(session) if s["tasks"]]
        if len(prior) >= PRIOR_GROUPS:
            break
    newest = sorted(prior, key=lambda g: g[0], reverse=True)[:PRIOR_GROUPS]
    return fit_of("prior: newest {} of earlier routes", [s for _, s in newest])


def _args(argv: Sequence[str]) -> BudgetArgs:
    """Return the parsed arguments of --budget."""
    ap = argparse.ArgumentParser(
        prog="route_state.py --budget",
        description="Record the route's total: the lead, every review and agent of "
        "the stages left (execution.md); a later record raises it.",
    )
    _ = ap.add_argument(
        "--budget", required=True, metavar="LABEL", help="the route's label"
    )
    _ = ap.add_argument(
        "--estimate",
        type=float,
        help="M units: the route's total, priced per costs.md — on a raise the new "
        "total, never the work left; with --base alone, the latest record's",
    )
    _ = ap.add_argument(
        "--agents",
        "--groups",
        dest="agents",
        type=int,
        help="optional: the exec- agents it covers (task groups, fix groups, "
        "integrators), checked with --tasks against the measured group fit",
    )
    _ = ap.add_argument(
        "--tasks",
        type=int,
        help="optional: the plan tasks its task groups carry",
    )
    _ = ap.add_argument(
        "planning_dir", nargs="?", help="optional: this session's route's planning dir"
    )
    _ = ap.add_argument(
        "--phase",
        help=f"optional: this session's route's phase, or {ROUTE_WIDE}: one figure for "
        "every phase of the route",
    )
    _ = ap.add_argument("--repo", help="optional: this session's route's repository")
    _ = ap.add_argument(
        "--base",
        choices=("pin", "catch-up", "merge"),
        help="the user's answer when what the round was planned on moved (F91): pin "
        "the recorded base, catch up to the moves seen now, or merge the base into "
        "each lane",
    )
    return ap.parse_args(argv, namespace=BudgetArgs())


def _mismatch(a: BudgetArgs, route: RouteArgs) -> str | None:
    """Return the refusal when --phase or --repo names another route, else None."""
    repo = str(pathlib.Path(a.repo).resolve()) if a.repo else a.repo
    for flag, given, have in (
        ("--phase", None if a.phase == ROUTE_WIDE else a.phase, route.phase),
        ("--repo", repo, route.repo),
    ):
        if given and have and given != have:
            return f"--budget: {flag} {given} is not this session's route ({have})"
    return None


def _print_fit(a: BudgetArgs, marker: pathlib.Path) -> None:
    """Print the measured group fit, and a group count it says is short."""
    # sized by count, one route's groups ran 5 -> 11 where its own measure fit
    # two commits (F60)
    fit = checked(measured_fit, marker, None)
    if fit is None:
        return
    print(fit["line"])
    size = max(fit["tasks"], 1)
    need = -(-a.tasks // size) if a.tasks else 0
    if a.agents is not None and need > a.agents:
        print(
            f"{a.tasks} tasks need at least {need} task groups, not {a.agents}: size "
            f"each group to {size} tasks, re-price, and record the figure again "
            "(execution.md)."
        )


def _print_raise(
    record: Budget, earlier: list[Budget], marker: pathlib.Path, answered: str | None
) -> float | None:
    """Print a raise's or a re-record's line; return the spend since the first record.

    None when the phase had no record before this one. A raise is the route's new
    total: one count from the first record, so a re-record never resets the window
    (F74). Only a figure above the previous one, with spend behind it, is a raise; any
    other re-record names the answer that stands for it.
    """
    if not earlier:
        return None
    first, previous = earlier[0], earlier[-1]
    spent = spend(leads({}, marker), first["at"], first["phase"])
    estimate = record["estimate"]
    if estimate > previous["estimate"] and round(spent / 1e6, 1) > 0:
        print(
            f"raise: {estimate:g}M total for phase {first['phase']}; "
            f"{spent / 1e6:.1f}M spent since {first['at']} (first record "
            f"{first['estimate']:g}M)"
        )
    else:
        stands = f"; the answer of {answered} stands" if answered else ""
        print(
            f"re-recorded: {estimate:g}M (previous {previous['estimate']:g}M)" + stands
        )
    return spent


def _then(b: Budget) -> str:
    """Return the tail of each told or asked line about record b: when the hook holds.

    At the line the hook reads for b (common.answered_line).
    """
    return (
        "again once the route's spend since its first record passes "
        f"{answered_line(b):.3g}M; a new lead session of the route keeps this figure "
        "and its answer."
    )


def _stands(b: Budget, kept: str | None, *, told: bool) -> str | None:
    """Return the line of record b when it needs no new answer, else None.

    `kept` is the earlier answer this figure keeps; `told` a figure at S made before
    the route's first task group returned, with no base choice: a raise after a
    return, and a base choice, are asked at every rung, as F74 found.
    """
    if kept:
        return (
            f"The user's answer of {kept} stands for this figure, at most "
            f"{KEEP_BAND:.0%} above the figure it answered, so the hook lets exec- "
            "dispatches through, and holds them " + _then(b)
        )
    if told:
        return (
            "At S, tell the user this figure with the plan and go on: the hook does "
            "not wait for an answer, and holds exec- dispatches " + _then(b)
        )
    return None


def _print_ask(
    marker: Mapping[str, object],
    answered: str | None,
    spent: float | None,
    found: Sequence[Budget],
) -> None:
    """Print what the lead tells the user about the recorded figure.

    `spent` is the route's spend since its first record on a raise, None on the first;
    `found` the phase's records, this one last.
    """
    from . import grants  # lazily (TID253)

    b = found[-1]
    then, phase, estimate = _then(b), b["phase"], b["estimate"]
    if answered:
        print(
            f"The user answered your question at {answered}, earlier in this turn: "
            "that answer stands for this figure, so the hook lets exec- dispatches "
            "through, and holds them " + then
        )
    else:
        line = grants.pending_line(marker, found)
        held = (
            "holds every exec- dispatch until they answer"
            if line is None
            else "lets exec- dispatches through until the route's spend since its "
            f"first record passes {line:.3g}M, the line their last answer set, and "
            "holds them after that until they answer"
        )
        print(
            f"Tell the user this figure and wait for their answer: the hook {held}, "
            "and " + then
        )
        # the figure asked is the figure recorded: an ask of 0.5M against a record of
        # 0.8M was no answer to it, and cost a second ask (F93)
        ask = (
            f"{estimate:g}M for phase {phase}'s total — the lead, its reviews and "
            "agents"
            if spent is None
            else f"raise phase {phase}'s total to {estimate:g}M "
            f"({spent / 1e6:.1f}M spent so far)"
        )
        print(
            f'Ask exactly: "{b["label"]}: {ask} — go ahead?", with the strongest '
            "reason against it and an option to run less. Their answer counts when the "
            f"question holds {ASKED_HOLDS}."
        )


def budget(argv: Sequence[str]) -> int:
    """--budget: append the route's estimate to its planning dir's budget file.

    Returns:
        The exit code: 2 when the session has no such route, else 0.
    """
    a = _args(argv)
    if a.estimate is None and not a.base:
        print("--budget: --estimate is needed unless --base records a choice")
        return 2
    session = os.environ.get("CLAUDE_CODE_SESSION_ID", "")
    entry = load_json(REGISTRY / f"{session}.json") if session else {}
    path = pathlib.Path(str(entry.get("marker", "")))
    marker = load_json(path) if entry else {}
    if not marker.get("args"):
        print(
            "--budget: no route is registered for this session — run route_state.py "
            "--activate first"
        )
        return 2
    own = pathlib.Path(str(entry.get("planning_dir", ""))).resolve()
    if a.planning_dir and pathlib.Path(a.planning_dir).resolve() != own:
        print(f"--budget: {a.planning_dir} is not this session's route ({own})")
        return 2
    route = route_args(marker)
    phase = route.phase
    if refusal := _mismatch(a, route):
        print(refusal)
        return 2
    scope = ROUTE_WIDE if a.phase == ROUTE_WIDE else phase
    earlier = budgets(own, marker, scope)
    made = _record(a, marker, session, scope, earlier)
    if isinstance(made, str):
        print(made)
        return 2
    record, kept = made
    answered = None if kept else record.get("answered")
    from .report import round_moved

    moved = checked(round_moved, own, route) or []
    if a.base:
        record["base"], record["moved"] = a.base, moved
    save_budget(own, marker, record)
    print(
        f"budget recorded: {a.budget} — {record['estimate']:g}M, phase {scope}, at "
        f"{record['at']}, in {own / BUDGETS}"
    )
    spent = _print_raise(record, earlier, path, answered or kept)
    _print_fit(a, path)
    if moved and not a.base:
        print(
            "What the round was planned on moved, as of the last fetch (F91):\n"
            + "\n".join(f"  {ln}" for ln in moved)
            + "\nAsk with this figure: pin the recorded base, catch up (re-check each "
            "ruling on the moved ref and re-plan, priced) or track by merge — the hook "
            "holds exec- dispatches until you record the answer with --base "
            "pin|catch-up|merge."
        )
    found = [*earlier, record]
    told = not answered and _told(a, marker, earlier, path)
    if line := _under_grant(marker, found) or _stands(record, kept, told=told):
        print(line)
    else:
        _print_ask(marker, answered, spent, found)
    return 0


def _record(
    a: BudgetArgs,
    marker: Mapping[str, object],
    session: str,
    scope: str,
    earlier: list[Budget],
) -> tuple[Budget, str | None] | str:
    """Return the new record and the earlier answer it keeps, else why none is made.

    Its figure is --estimate, or with --base alone the latest record's; its answer the
    user's in this turn, or the one an earlier figure keeps (_kept).
    """
    latest = None
    if a.estimate is None:
        chosen = _base_alone(a, marker, session, earlier)
        if isinstance(chosen, str):
            return chosen
        latest, answered = chosen
        estimate, agents = latest["estimate"], latest.get("groups", a.agents)
    else:
        estimate, agents = a.estimate, a.agents
        answered = answered_this_turn(session, estimate, a.budget)
    record: Budget = {
        "label": a.budget,
        "estimate": estimate,
        "phase": scope,
        "at": now(),
        "session": session,
    }
    # the record's key stays groups: recorded budget files and the monitor read it
    if agents is not None:
        record["groups"] = agents
    keeps = None if answered or a.base else _kept(estimate, earlier)
    if answered:
        record["answered"] = answered
        # a choice on a kept figure keeps the line the user's figure set
        if latest and "kept_from" in latest:
            record["kept_from"] = latest["kept_from"]
    elif keeps:
        record["answered"], record["kept_from"] = keeps
    return record, keeps[0] if keeps else None


def _base_alone(
    a: BudgetArgs, marker: Mapping[str, object], session: str, earlier: list[Budget]
) -> tuple[Budget, str] | str:
    """Return the record a base choice alone records on and its answer, else why not.

    The latest record, when the user answered it or a live budget grant covers it, and
    the user's own words in this turn name the choice: the lead's choice alone, or a
    figure nobody agreed to, would stand in for an answer the user never gave.
    """
    if not earlier:
        return (
            "--budget: --base alone records on the latest figure, and none is recorded"
        )
    latest = earlier[-1]
    if not (_answered(latest, session) or _under_grant(marker, earlier)):
        return (
            f"--budget: --base alone records on an answered or granted figure, and the "
            f"latest, {latest['estimate']:g}M of {latest['at']}, is neither: record "
            "it with --estimate and --base, and ask"
        )
    said = [at for text, at in user_words(session) if names_choice(text, a.base or "")]
    if not said:
        return (
            f"--budget: the user's words in this turn name no {a.base}: ask them with "
            "the budget, then record their answer"
        )
    return latest, said[-1]


def _answered(b: Budget, session: str) -> str | None:
    """Return when the user answered record b, as the hook reads it, else None.

    Kept with the record, else in the transcripts of the session that recorded it: a
    dispatch the moved base held never saved the answer. That session's own figure
    passes headless; another's does not (holds._answer).
    """
    if b.get("answered"):
        return b.get("answered")
    recorder = b.get("session") or ""
    rec = session_transcripts(recorder)
    answered = answered_since(rec, b["at"], b["estimate"], b["label"]) if rec else None
    return None if answered == b["at"] and recorder != session else answered


def _told(
    a: BudgetArgs,
    marker: Mapping[str, object],
    earlier: Sequence[Budget],
    path: pathlib.Path,
) -> bool:
    """Return whether the new figure is told at S: no base choice, and the first.

    Or made before the route's first `exec-` agent finished, as the ETA reads
    finished task groups.
    """
    if marker.get("rung") != "S" or a.base:
        return False
    return not earlier or first_finished(leads({}, path), EXEC) is None


def _kept(estimate: float, earlier: Sequence[Budget]) -> tuple[str, float] | None:
    """Return the answer a new figure keeps and the figure it answered, else None.

    The latest answered record's, when the figure is at most KEEP_BAND above the
    figure the user answered: a re-record of the same, a lower or a nearly equal figure
    asks nothing again. The band is the user's figure's, never a kept record's own, so
    kept re-records cannot climb by KEEP_BAND each.
    """
    last = next((b for b in reversed(earlier) if b.get("answered")), None)
    if last is None:
        return None
    origin = last.get("kept_from", last["estimate"])
    if estimate > origin * (1 + KEEP_BAND):
        return None
    return last.get("answered", ""), origin


def _under_grant(marker: Mapping[str, object], found: list[Budget]) -> str | None:
    """Return the told line of the latest figure at or under a live grant's ceiling.

    The user granted the ceiling, so a figure within it is told, not asked.
    """
    from . import grants  # lazily (TID253)

    g = grants.budget_grant(marker)
    top = grants.ceiling(g, found) if g else None
    if g is None or top is None or found[-1]["estimate"] > top:
        return None
    return (
        f"Under grant {g.get('id')} (ceiling {top:g}M), tell the user the figure in "
        "one line and go on."
    )
