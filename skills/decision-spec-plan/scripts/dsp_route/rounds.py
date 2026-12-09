# SPDX-License-Identifier: MIT
"""Pre-push review rounds: what a review dispatch is, and the rounds of each branch.

A cycle is one branch and the commits of it that went out (`onto`); a round is the
review dispatches at one HEAD of a cycle, until its verdict is written. The rounds live
in `<planning-dir>/review-rounds.json`, every write one read-modify-write under the
file's own lock: the hook records rounds and seats, `--review` the user's answers.
Nothing the lead names, nor `--end`, resets the count; a push or a fetch that moves the
branch on a far remote starts a new cycle.
"""

import datetime as dt
import json
import os
import pathlib
import re
from collections.abc import Mapping
from typing import Literal, NamedTuple

from . import common
from .common import EXEC, RegistryEntry, StrPath, as_dict, as_list

ROUNDS = "review-rounds.json"
# a path under a pre-push review's directory: its stem, then `/`, `-s<k>/` or verdict
REVIEW_PATH = re.compile(r"reviews/(p\d+-push\d+)(?:/|-s\d+/|-verdict\.md)")
# the pair's names: a review dispatch even when the prompt names no path
PAIR_NAMES = ("hunt-state-", "hunt-product-")
UNKNOWN = "?"  # the stem of a round known by its seats' names alone


class Cycle(NamedTuple):
    """A branch, the sorted SHAs of it on far remotes, and the repository's HEAD."""

    branch: str
    onto: list[str]
    head: str


def _now() -> str:
    """Return UTC in the transcripts' format (transcript.now, a layer above)."""
    stamp = dt.datetime.now(dt.UTC).isoformat(timespec="milliseconds")
    return stamp.replace("+00:00", "Z")


def review_dispatch(event: Mapping[str, object], planning_dir: StrPath) -> str | None:
    """Return the review stem a lead's event dispatches, `?` by name alone; else None.

    An `Agent` call not named `exec-…` whose prompt names `reviews/p<P>-push<n>`
    followed by `/`, `-s<k>/` or `-verdict.md`; one named as the pair is (`hunt-state-`,
    `hunt-product-`) with no such path is `?`. A `SendMessage` to a seat this file
    records, its round closed, assigns that round's review again. A bug hunt, a spec
    review, an MR review or a task group is no review dispatch.
    """
    tool_input = as_dict(event.get("tool_input")) or {}
    if event.get("tool_name") == "Agent":
        name = str(tool_input.get("name") or "")
        if name.startswith(EXEC):
            return None
        if m := REVIEW_PATH.search(str(tool_input.get("prompt") or "")):
            return m[1]
        return UNKNOWN if name.startswith(PAIR_NAMES) else None
    if event.get("tool_name") == "SendMessage":
        to = str(tool_input.get("to") or "")
        for rnd in reversed(load(planning_dir)["rounds"]):
            if to and to in (as_list(rnd.get("seats")) or []):
                return None if is_open(planning_dir, rnd) else str(rnd.get("stem"))
    return None


def seats(planning_dir: StrPath) -> set[str]:
    """Return every agent name this file records as a seat of a round."""
    return {
        str(s)
        for rnd in load(planning_dir)["rounds"]
        for s in as_list(rnd.get("seats")) or []
    }


def _far(repo: StrPath, remote: str, gateway: str | None) -> bool:
    """Return whether every URL git pushes remote to names a far host.

    A local path, a `file:` URL, a loopback or WSL host, or URLs git cannot name are
    near: a lead could move such a remote's refs at will.
    """
    urls = common.push_urls(repo, remote, os.environ)
    return bool(urls) and all(
        common.near_url(u, gateway=gateway) is None for u in urls or []
    )


def cycle(repo: StrPath, planning_dir: StrPath) -> Cycle | None:
    """Return repo's cycle: its branch, the branch's SHAs on far remotes, and HEAD.

    A detached HEAD is branch "". None where repo has no HEAD. planning_dir names the
    route whose cycle it is; the key is read from the repository alone.
    """
    _ = planning_dir
    rc, head = common.git(repo, "rev-parse", "--verify", "-q", "HEAD")
    if rc:
        return None
    rc, branch = common.git(repo, "symbolic-ref", "--short", "-q", "HEAD")
    branch = "" if rc else branch
    onto: list[str] = []
    if branch:
        _, remotes = common.git(repo, "remote")
        gateway = common.wsl_gateway() if remotes else None
        for r in remotes.split():
            ref = f"refs/remotes/{r}/{branch}"
            rc, sha = common.git(repo, "rev-parse", "--verify", "-q", ref)
            if not rc and _far(repo, r, gateway):
                onto.append(sha)
    return Cycle(branch, sorted(onto), head)


def event_cycle(event: Mapping[str, object], entry: RegistryEntry) -> Cycle | None:
    """Return the cycle of the route's repository: its --repo, else the cwd's top."""
    marker = common.load_json(pathlib.Path(entry["marker"]))
    repo = common.route_args(marker).repo if marker else None
    if not repo:
        rc, repo = common.git(
            str(event.get("cwd") or "."), "rev-parse", "--show-toplevel"
        )
        if rc or not repo:
            return None
    return cycle(repo, entry["planning_dir"])


def _path(planning_dir: StrPath) -> pathlib.Path:
    """Return the planning dir's review-rounds.json."""
    return pathlib.Path(planning_dir) / ROUNDS


def load(planning_dir: StrPath) -> dict[str, list[dict[str, object]]]:
    """Return the rounds and answers recorded; none of either when absent or unread."""
    try:
        data = as_dict(common.parse_json(_path(planning_dir).read_text())) or {}
    except (OSError, ValueError):
        data = {}
    return {
        key: [d for x in as_list(data.get(key)) or [] if (d := as_dict(x)) is not None]
        for key in ("rounds", "answers")
    }


def is_open(planning_dir: StrPath, rnd: Mapping[str, object]) -> bool:
    """Return whether a round still runs: no verdict of its stem written after its at.

    A round known by name alone (`?`) has no verdict path, and never closes by one.
    """
    stem = str(rnd.get("stem") or UNKNOWN)
    if stem == UNKNOWN:
        return True
    verdict = pathlib.Path(planning_dir) / "reviews" / f"{stem}-verdict.md"
    try:
        written = verdict.stat().st_mtime
    except OSError:
        return True
    at = dt.datetime.fromisoformat(str(rnd.get("at"))).timestamp()
    return written <= at


def _same(rnd: Mapping[str, object], cyc: Cycle) -> bool:
    """Return whether a round or an answer belongs to cyc's cycle."""
    return rnd.get("branch") == cyc.branch and rnd.get("onto") == cyc.onto


def _at(record: Mapping[str, object]) -> float:
    """Return a round's or an answer's `at` as a POSIX time."""
    return dt.datetime.fromisoformat(str(record.get("at"))).timestamp()


def counted(
    state: Mapping[str, list[dict[str, object]]], cyc: Cycle
) -> tuple[list[dict[str, object]], int]:
    """Return the cycle's rounds since its latest rethink, oldest first, and the mores.

    A rethink answer starts the count again; a more answer given since allows one
    round past BASE_ROUNDS.
    """
    answers = [a for a in state.get("answers", []) if _same(a, cyc)]
    since = max(
        (_at(a) for a in answers if a.get("kind") == "rethink"), default=float("-inf")
    )
    mores = sum(1 for a in answers if a.get("kind") == "more" and _at(a) > since)
    mine = [r for r in state.get("rounds", []) if _same(r, cyc) and _at(r) > since]
    return mine, mores


BASE_ROUNDS = 3  # the pre-push review rounds a cycle has before the user is asked


def count(state: Mapping[str, list[dict[str, object]]], cyc: Cycle) -> tuple[int, int]:
    """Return the cycle's rounds since its latest rethink, and the rounds allowed."""
    mine, mores = counted(state, cyc)
    return len(mine), BASE_ROUNDS + mores


ROUND_LINE = (
    "review round {k} of {allowed} on {branch}: re-review only the delta "
    "{prev}..{head}, one seat, at the user's bar (execution.md)"
)
DELTA_FROM = 3  # the round from which a review covers only the delta


def round_line(planning_dir: StrPath, cyc: Cycle) -> str | None:
    """Return ROUND_LINE for a dispatch in an open round past the second, else None.

    From the third round on a review covers only the delta since the round before.
    """
    state = load(planning_dir)
    mine, _ = counted(state, cyc)
    _, allowed = count(state, cyc)
    k = next(
        (
            i
            for i in range(len(mine), 0, -1)
            if mine[i - 1].get("head") == cyc.head
            and is_open(planning_dir, mine[i - 1])
        ),
        0,
    )
    if k < DELTA_FROM:
        return None
    return ROUND_LINE.format(
        k=k,
        allowed=allowed,
        branch=cyc.branch,
        prev=str(mine[k - 2].get("head"))[:12],
        head=cyc.head[:12],
    )


def record_round(planning_dir: StrPath, cyc: Cycle, stem: str, seat: str) -> None:
    """Record an allowed review dispatch: seat joins HEAD's open round, else opens one.

    One read-modify-write under the file's lock, replaced whole: unlocked, two hooks
    at once lost a record. A write drops the branch's rounds and answers of an earlier
    `onto`, a cycle that ended when the branch moved on a far remote.
    """
    path = _path(planning_dir)
    with common.exclusive(path.with_name(f"{ROUNDS}.lock")):
        state = load(planning_dir)
        for key in ("rounds", "answers"):
            state[key] = [
                x
                for x in state[key]
                if x.get("branch") != cyc.branch or x.get("onto") == cyc.onto
            ]
        rnd: dict[str, object] | None = next(
            (
                r
                for r in reversed(state["rounds"])
                if _same(r, cyc)
                and r.get("head") == cyc.head
                and is_open(planning_dir, r)
            ),
            None,
        )
        if rnd is None:
            rnd = {
                "branch": cyc.branch,
                "onto": cyc.onto,
                "head": cyc.head,
                "at": _now(),
                "stem": stem,
                "seats": [],
            }
            state["rounds"].append(rnd)
        seats = as_list(rnd.get("seats")) or []
        if seat and seat not in seats:
            seats.append(seat)
        rnd["seats"] = seats
        common.write_atomic(path, json.dumps(state, indent=1) + "\n")


def backed(state: Mapping[str, list[dict[str, object]]], cyc: Cycle) -> set[str]:
    """Return the `at` of each of the user's words backing an answer of cyc's cycle."""
    return {
        str(a["source"])
        for a in state.get("answers", [])
        if _same(a, cyc) and a.get("source")
    }


def add_answer(
    planning_dir: StrPath,
    cyc: Cycle,
    kind: Literal["more", "rethink", "waive"],
    quote: str,
    source: str,
) -> bool:
    """Record the user's answer to the round cap, in their words, under the lock.

    more allows one round past the cap, rethink starts the count again; a waive
    is kept for the report. source is the `at` of the user's words that back it, and
    words that back an answer of the cycle back no other: False, nothing recorded.
    An empty source backs none, since backed cannot tell it was used. Why: one "one
    more round" quoted twice bought two rounds. Never called inside the marker's
    lock: one lock at a time.
    """
    if not source:
        return False
    path = _path(planning_dir)
    with common.exclusive(path.with_name(f"{ROUNDS}.lock")):
        state = load(planning_dir)
        if source in backed(state, cyc):
            return False
        answer: dict[str, object] = {"branch": cyc.branch, "onto": cyc.onto}
        answer |= {"at": _now(), "kind": kind, "quote": quote, "source": source}
        state["answers"].append(answer)
        common.write_atomic(path, json.dumps(state, indent=1) + "\n")
        return True


def summary(planning_dir: StrPath, repo: StrPath) -> list[str]:
    """Return the report's lines: repo's rounds of the cap, then each answer's quote.

    None at all without the file, so a route that never reviewed reports as before.
    """
    if not _path(planning_dir).exists() or (cyc := cycle(repo, planning_dir)) is None:
        return []
    state = load(planning_dir)
    n, allowed = count(state, cyc)
    lines = [f"review rounds: {n} of {allowed} on {cyc.branch or 'a detached HEAD'}"]
    lines += [
        f'  {a.get("kind")} ({a.get("at")}): "{a.get("quote")}"'
        for a in state["answers"]
        if _same(a, cyc)
    ]
    return lines
