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
    BUDGETS,
    REGISTRY,
    SLACK,
    Budget,
    RouteArgs,
    budgets,
    checked,
    load_json,
    route_args,
    save_budget,
)
from .spending import phases, spend
from .transcript import PROJECTS, answered_this_turn, leads, now, slug

# with no measured group of its own the route is sized on the newest this many task
# groups of earlier routes; a later change tunes the count, never a day window
PRIOR_GROUPS = 10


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
    estimate: float = 0.0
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
        line = f"measured fit: about {tasks} tasks a group ({named})"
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
        required=True,
        help="M units: the route's total, priced per costs.md — on a raise the new "
        "total, never the work left",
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
    _ = ap.add_argument("--phase", help="optional: this session's route's phase")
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
        ("--phase", a.phase, route.phase),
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
    a: BudgetArgs, earlier: list[Budget], marker: pathlib.Path
) -> float | None:
    """Print a raise's line; return the route's spend since its first record.

    None when the phase had no record before this one. A raise is the route's new
    total: one count from the first record, so a re-record never resets the window
    (F74).
    """
    if not earlier:
        return None
    first = earlier[0]
    spent = spend(leads({}, marker), first["at"], first["phase"])
    print(
        f"raise: {a.estimate:g}M total for phase {first['phase']}; "
        f"{spent / 1e6:.1f}M spent since {first['at']} (first record "
        f"{first['estimate']:g}M)"
    )
    return spent


def _print_ask(
    a: BudgetArgs,
    phase: str,
    marker: Mapping[str, object],
    answered: str | None,
    spent: float | None,
) -> None:
    """Print what the lead tells the user about the recorded figure.

    `spent` is the route's spend since its first record on a raise, None on the first.
    """
    then = (
        "again once the route's spend since its first record passes "
        f"{a.estimate * SLACK:.3g}M; a new lead session of the route keeps this figure "
        "and its answer."
    )
    if answered:
        print(
            f"The user answered your question at {answered}, earlier in this turn: "
            "that answer stands for this figure, so the hook lets exec- dispatches "
            "through, and holds them " + then
        )
    elif marker.get("rung") == "S" and spent is None and not a.base:
        # at S only the first figure is told: a raise or a base choice is asked (F74)
        print(
            "At S, tell the user this figure with the plan and go on: the hook does "
            "not wait for an answer, and holds exec- dispatches " + then
        )
    else:
        print(
            "Tell the user this figure and wait for their answer: the hook holds every "
            "exec- dispatch until they answer, and " + then
        )
        # the figure asked is the figure recorded: an ask of 0.5M against a record of
        # 0.8M was no answer to it, and cost a second ask (F93)
        ask = (
            f"{a.estimate:g}M for phase {phase}'s total — the lead, its reviews and "
            "agents"
            if spent is None
            else f"raise phase {phase}'s total to {a.estimate:g}M "
            f"({spent / 1e6:.1f}M spent so far)"
        )
        print(
            f'Ask exactly: "{a.budget}: {ask} — go ahead?", with the strongest reason '
            "against it and an option to run less."
        )


def budget(argv: Sequence[str]) -> int:
    """--budget: append the route's estimate to its planning dir's budget file.

    Returns:
        The exit code: 2 when the session has no such route, else 0.
    """
    a = _args(argv)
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
    record: Budget = {
        "label": a.budget,
        "estimate": a.estimate,
        "phase": phase,
        "at": now(),
        "session": session,
    }
    # the record's key stays groups: recorded budget files and the monitor read it
    if a.agents is not None:
        record["groups"] = a.agents
    from .report import round_moved

    moved = checked(round_moved, own, route) or []
    if a.base:
        record["base"], record["moved"] = a.base, moved
    if answered := answered_this_turn(session, a.estimate, a.budget):
        record["answered"] = answered
    earlier = budgets(own, marker, phase)
    save_budget(own, marker, record)
    print(
        f"budget recorded: {a.budget} — {a.estimate:g}M, phase {phase}, at "
        f"{record['at']}, in {own / BUDGETS}"
    )
    spent = _print_raise(a, earlier, path)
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
    _print_ask(a, phase, marker, answered, spent)
    return 0
