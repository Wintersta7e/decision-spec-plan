# SPDX-License-Identifier: MIT
"""`route_state.py --hook`: every hook event of a session `--activate` registered.

Each event is dispatched to the check or report it calls for. It runs on every tool
call of every session, most with no route, so each branch imports only the modules it
uses: a module is a few milliseconds to load from a slow mount, and importing them all
up front made the no-route call 70% slower.
"""

import contextlib
import io
import json
import os
import pathlib
import sys
import time
from collections.abc import Mapping
from typing import TYPE_CHECKING, Literal, cast

from . import common
from .common import (
    EDITS,
    EXEC,
    HUNT,
    LAST_DECISION,
    REGISTRY,
    SCRIPT,
    SKILL,
    SKILL_DIR,
    RegistryEntry,
    RouteArgs,
    as_dict,
    checked,
    deny,
    emit,
    failed_closed,
    is_return,
    load_json,
    one_output,
    parse_json,
    route_args,
    update_marker,
)

if TYPE_CHECKING:
    from .outward import Held

THROTTLE_S = 20
# The agent types only the route dispatches (agents/dsp-*.md), bare or plugin-qualified.
ROUTE_AGENTS = ("dsp-deep", "dsp-mechanical")
# The events hooks.json registers for the monitor alone, each guarded by its switch:
# recorded, never checked or reported on.
RECORD_ONLY = frozenset(
    {
        "SubagentStart",
        "PostToolUseFailure",
        "PostCompact",
        "Notification",
        "StopFailure",
        "SessionEnd",
    }
)
# The PreToolUse tools hooks.json registers for the monitor alone, guarded the same way:
# no check may see them, as no other PreToolUse entry matches them.
RECORD_ONLY_TOOLS = frozenset({"AskUserQuestion"})


def record_only(name: str, event: Mapping[str, object]) -> bool:
    """Return whether the event came from a guarded, recording-only registration."""
    if name == "PreToolUse":
        return event.get("tool_name") in RECORD_ONLY_TOOLS
    return name in RECORD_ONLY


def unrouted(event: Mapping[str, object], entry_path: pathlib.Path) -> bool:
    """Return whether the lead dispatches a route agent with no active route (F79).

    A `dsp-deep` or `dsp-mechanical` agent: the skill was never loaded or the route
    ended, and every hook is off.
    """
    if event.get("agent_id") or event.get("tool_name") != "Agent":
        return False
    tool_input = as_dict(event.get("tool_input")) or {}
    kind = str(tool_input.get("subagent_type") or "")
    if kind.rpartition(":")[2] not in ROUTE_AGENTS:
        return False
    marker = load_json(entry_path).get("marker")
    return not (marker and pathlib.Path(str(marker)).exists())


# What each outward class (outward.outward_kind) does, as a hold names it.
OUTWARD_ACTS = {
    "O1": "acts on the hosted repository",
    "O2": "publishes a package, image or release to the hosted repository or a "
    "registry",
    "O3": "deletes a ref (a branch or tag) on a remote",
    "O4": "sends an HTTP write to a host that is not loopback",
}


def _outward(event: Mapping[str, object], kind: str, act: str, reason: str = "") -> int:
    """Refuse an agent's outward action; ask the user about the lead's (F81).

    The text names the action's class: one text for all four once told an HTTP POST
    that it acted on the hosted repository. An HTTP write to a local URL names its
    reason, what may take it to another host, in place of "not loopback".
    """
    does = f"`{act}` {OUTWARD_ACTS[kind]}"
    if kind == "O4" and reason:
        does = f"`{act}` sends an HTTP write that {reason} may send to another host"
    if event.get("agent_id"):
        return deny(
            f"{does}, and a route agent never runs one: name it in your return and "
            "the lead asks the user (F81)."
        )
    return deny(
        f"{does}: the user approves it here, each time — an earlier answer authorizes "
        "only what it named, and a standing 'later' rules it out until they lift it "
        "(F81).",
        "ask",
    )


def _effort(event: Mapping[str, object], entry: RegistryEntry) -> str | None:
    """Return the line naming an Agent call's effort, read against the route's leads."""
    from .holds import effort_line
    from .transcript import leads  # noqa: PLC0415 — holds loads it on this path anyway

    return effort_line(event, leads(event, pathlib.Path(entry["marker"])))


def _lead_dispatch(
    event: Mapping[str, object], session: str, entry: RegistryEntry
) -> int:
    """Run the lead's PreToolUse holds: its recipient, rung S, ledgers and budget."""
    from .asks import asks_hold
    from .holds import (
        gate_dispatch,
        ledger_hold,
        returned_recipient,
        round_hold,
        s_harvester,
    )

    if held := _recipient_hold(event, entry):
        return deny(held)
    if line := checked(returned_recipient, event, entry):
        emit("PreToolUse", line)
    if checked(s_harvester, event, entry):
        return deny(
            "rung S has no harvester: read the diff, the ticket and the code yourself "
            "(SKILL.md, Stage 0). At S a harvest cost 2–8× the review it fed, and the "
            "reviews without one needed no correction (F87). A question only an agent "
            "can answer means the round is not S: re-announce it at M."
        )
    dispatch = as_dict(event.get("tool_input"))
    agent_name = str(dispatch.get("name") or "") if dispatch is not None else ""
    if event.get("tool_name") != "Agent":
        # a message that assigned a review round is recorded in it
        to = str(dispatch.get("to") or "") if dispatch is not None else ""
        _ = checked(_record_round, event, entry, to)
        return 0
    # a review round past the cycle's allowed count waits for the user's answer
    held = checked(round_hold, event, entry)
    if agent_name.startswith((EXEC, "verify-")):
        held = (
            checked(ledger_hold, event, entry)
            or (
                checked(asks_hold, session, entry)
                if agent_name.startswith(EXEC)
                else None
            )
            or held
        )
    if held:
        return deny(held)
    # a dispatch below or above the route roles' effort is named, never held
    if line := checked(_effort, event, entry):
        emit("PreToolUse", line)
    # a hunt is held to the budget as a task group is; the ledger and asks are not its
    if agent_name.startswith(EXEC):
        return checked(gate_dispatch, event, entry) or 0
    if agent_name.startswith(HUNT):
        _hunt_dispatch(event, entry)
    _ = checked(_record_round, event, entry, agent_name)
    return 0


def _recipient_hold(event: Mapping[str, object], entry: RegistryEntry) -> str | None:
    """Return the deny of the lead's message, else None.

    An ended agent, a review seat past its context limit, then a message to a seat of
    a closed round, which assigns a new review round and meets the cap an Agent call
    does.
    """
    from .holds import dead_recipient, round_hold, stale_seat

    if event.get("tool_name") != "SendMessage":
        return None
    return (
        checked(dead_recipient, event, entry)
        or checked(stale_seat, event, entry)
        or checked(round_hold, event, entry)
    )


def _hunt_dispatch(event: Mapping[str, object], entry: RegistryEntry) -> None:
    """Hold a hunt to the budget; name a missing bubblewrap when it is allowed."""
    from .agent import bwrap
    from .holds import gate_dispatch

    _ = checked(gate_dispatch, event, entry)
    if LAST_DECISION.get() is None and not checked(bwrap):
        emit(
            "PreToolUse",
            "route_state.py (hook): no bubblewrap here: find-only rests on the "
            "brief and the fingerprint — run `route_state.py --fingerprint "
            "<repo>` before this hunt's first dispatch and after its last return "
            "(prompts.md §8, F109).",
        )


def _record_round(event: Mapping[str, object], entry: RegistryEntry, seat: str) -> None:
    """Hold a pre-push review dispatch to the budget; record it in its round if allowed.

    Every review dispatch meets the budget, whatever its seat's name (a hunt's Agent
    call met it already). From the third round on, the dispatch is told to review
    only the delta.
    """
    from . import rounds
    from .holds import gate_dispatch

    planning = entry["planning_dir"]
    if LAST_DECISION.get() is not None:
        return
    if not (stem := rounds.review_dispatch(event, planning)):
        return
    if event.get("tool_name") != "Agent" or not seat.startswith(HUNT):
        _ = checked(gate_dispatch, event, entry)
    if LAST_DECISION.get() is None and (cyc := rounds.event_cycle(event, entry)):
        rounds.record_round(planning, cyc, stem, seat)
        _review_on(entry, seat)
        if line := rounds.round_line(planning, cyc):
            emit("PreToolUse", line)


def _review_on(entry: RegistryEntry, seat: str) -> None:
    """Turn the review hold on at a route's first review dispatch, as by the dispatch.

    A marker with the review or the sins keeps its own. Called once the rounds file's
    lock is let go: the marker's lock is never taken inside another.
    """
    from .transcript import now  # noqa: PLC0415 — the rounds' check loads it anyway

    def change(m: dict[str, object]) -> int:
        if "review" in m or "sins" in m:
            return 1  # nothing to write
        reviews = pathlib.Path(entry["planning_dir"], "reviews").glob("*-verdict.md")
        prior = sorted(p.name for p in reviews)
        m["review"] = {"at": now(), "prior": prior, "by": "dispatch", "agent": seat}
        return 0

    _ = update_marker(pathlib.Path(entry["marker"]), change)


def _outward_hold(event: Mapping[str, object], entry: RegistryEntry) -> int | None:
    """Return the deny or ask of an outward action, else None (F81).

    Only a part the check reads as outward is held. A part it cannot read runs, and a
    check that raised passes the call: refusing or asking on every unreadable local
    command stopped ordinary work, and a push is still held by the pre-push hook. A
    lead's part a live grant of the user's covers goes on to the later checks, with a
    line naming the grant (_granted).
    """
    from .outward import outward

    held = checked(outward, event, entry)
    if held is None or held.state != "outward":
        return None
    if not event.get("agent_id"):
        # "" covered; a raise (checked's None) asks the held part, never passes it
        ask = checked(_granted, event, entry, held)
        if ask == "":
            return None
        held = ask or held
    return _outward(event, held.kind, held.part, held.reason)


# the class a held part's text names, by the verb of its uncovered action
VERB_KINDS = {"delete-ref": "O3", "http-write": "O4"}


def _granted(
    event: Mapping[str, object], entry: RegistryEntry, held: "Held"
) -> "Held | Literal['']":
    """Return "" when live grants cover every outward part, else the part to ask.

    Covered: one line names each part with its grants and the user's words, and each
    action's use is logged. Else the first part whose action is not read or not
    covered, or whose grant does not stand, is asked: held itself when it is the held
    part or names no action, else its excerpt with the class of its verb (VERB_KINDS,
    else O1). With no live grant no action is read: reading one runs git. Each covering
    grant is checked again against its session's transcript (activate.grant_stands),
    once a run and never kept: the marker is a plain file, and a grant written into it
    by hand never passed `--grant`. No permission decision is printed, so the user's
    own ask rules still apply to the call.
    """
    from . import grants
    from .activate import grant_stands
    from .outward import bash_call, held_actions

    path = pathlib.Path(str(entry.get("marker") or ""))
    marker = common.read_marker(path) or {}
    if not grants.live(marker):
        return held
    cwd = bash_call(event)[1]
    rows = held_actions(held, cwd)
    if rows is None:
        return held
    live = grants.live(marker)
    told: dict[str, list[str]] = {}
    for excerpt, action in rows:
        ids = grants.covered([action], marker) if action else None
        covering = [g for g in live if g.get("id") in (ids or [])]
        if not ids or not all(
            grant_stands(g, marker, path, cwd or ".") for g in covering
        ):
            if action is None or excerpt == held.part:
                return held
            kind = VERB_KINDS.get(action.verb, "O1")
            return held._replace(kind=kind, part=excerpt, reason="")
        named = told.setdefault(excerpt, [])
        named += [i for i in ids if i not in named]
    ids = list(dict.fromkeys(i for found in told.values() for i in found))
    quotes = [str(g.get("quote")) for g in live if g.get("id") in ids]
    parts = ", ".join(f"`{p}` is granted by {', '.join(i)}" for p, i in told.items())
    emit(
        "PreToolUse",
        f'route_state.py (hook): {parts} ("{"; ".join(quotes)}") — no ask; the '
        "user's own ask rules still apply",
    )
    run = str(marker.get("run") or "")
    for _, action in rows:  # one use line per act, naming the grants that cover it
        if action is not None:
            grants.record_use(path, run, grants.covered([action], marker) or [], action)
    return ""


def _review(event: Mapping[str, object], entry: RegistryEntry) -> int | None:
    """Return the deny of a review post the route holds, else None (F104).

    A check stopped at the deadline holds the post, for the lead and an agent alike;
    one that failed otherwise passes it.
    """
    from .outward import review_post

    post, error = failed_closed(review_post, event, entry)
    if error == common.timed_out():
        command = (as_dict(event.get("tool_input")) or {}).get("command")
        return _unfinished(" ".join(str(command or event.get("tool_name")).split()))
    if not post:
        return None
    return _review_held(post, entry)


def _review_held(post: tuple[str, bool], entry: RegistryEntry) -> int | None:
    """Return the deny of review_post's post while the route holds it (F104)."""
    from .holds import review_hold, unrecorded_review

    act, shaped = post
    held, error = failed_closed(review_hold, entry)
    if error == common.timed_out():
        return _unfinished(act)
    if held:
        return deny(f"`{act}` posts a review comment; {held}")
    if not shaped:
        return None
    why, error = failed_closed(unrecorded_review, entry)
    if error == common.timed_out():
        return _unfinished(act)
    return deny(f"`{act}` posts a review; {why}") if why else None


def _unfinished(act: str) -> int:
    """Deny the review post act, its check stopped at the deadline (TD4); 0."""
    from .outward import EXCERPT

    return deny(
        f"`{act[:EXCERPT]}` posts a review comment; its check did not finish "
        f"({common.timed_out()}), so it cannot pass the post — retry it (F104)."
    )


def _forged_log(event: Mapping[str, object]) -> int | None:
    """Refuse a call that writes a gate log by hand; None when it writes none (F97)."""
    from .gate_log import gate_log_edit

    how, error = failed_closed(gate_log_edit, event)
    if error == common.timed_out():
        how = f"this call may write a gate log, and its check did not finish ({error})"
    if not how:
        return None
    return deny(
        f"{how}: a gate log holds only what the gate printed — it is the evidence "
        "a push and a lane return are judged on. Re-run the gate through the "
        "runner, which writes every line the push check reads (`<skill-dir>/"
        "scripts/gate.py <planning-dir> <name> -- '<gate>'`), or copy a real run's "
        "output in. A gate that cannot pass goes back to the lead and the user: "
        "escalating is a success, an edited log is not (F97)."
    )


def _lead_marker_edit(event: Mapping[str, object]) -> str | None:
    """Return why the lead's edit tool may not write the route's marker, else None.

    route_state.py writes the marker, and a grant in it lifts an ask: a hand edit is
    refused. The lead's Bash call is not checked here (an agent's is).
    """
    if event.get("tool_name") not in EDITS:
        return None
    from .holds import marker_write

    if hit := checked(marker_write, event):
        return (
            f"{hit}: the lead never edits the route's marker by hand — "
            "route_state.py writes it, and a grant is recorded with --grant, which "
            "checks the user's own words."
        )
    return None


def _pre_tool_use(
    event: Mapping[str, object], session: str, entry: RegistryEntry
) -> int:
    """Run the PreToolUse checks of a registered session."""
    if (refused := _review(event, entry)) is not None:
        return refused
    if (refused := _forged_log(event)) is not None:
        return refused
    if (held := _outward_hold(event, entry)) is not None:
        return held
    if event.get("agent_id"):
        return _agent_pre_tool_use(event, session, entry)
    if event.get("tool_name") in (*EDITS, "Bash"):
        from .lead_edits import edit_hold

        if held := _lead_marker_edit(event) or checked(
            edit_hold, event, session, entry
        ):
            return deny(held)
    if event.get("tool_name") == "Bash":
        _lead_bash_lines(event, entry)
    return _lead_dispatch(event, session, entry)


def _lead_bash_lines(event: Mapping[str, object], entry: RegistryEntry) -> None:
    """Emit the lines on the lead's Bash call: its setup line, then its wait line."""
    from .holds import setup_line, wait_line

    def setup() -> str | None:
        """Return setup_line for the repository the marker's route names."""
        route = route_args(load_json(pathlib.Path(entry["marker"])))
        return setup_line(event, route.repo or route.planning_dir)

    if line := checked(setup):
        emit("PreToolUse", line)
    if line := checked(wait_line, event):
        emit("PreToolUse", line)


def _agent_pre_tool_use(
    event: Mapping[str, object], session: str, entry: RegistryEntry
) -> int:
    """Run the PreToolUse checks of a route agent's call.

    The route's marker is the lead's: an agent's call that would write it is refused,
    naming what matched. A check that fails passes the call, as the outward check's
    does: it catches an agent's mistake, and the lead's own call is never checked.
    """
    from .holds import marker_write

    if hit := checked(marker_write, event):
        return deny(
            f"{hit}: the route's marker is the lead's: an agent never activates, ends "
            "or rules on the route, nor edits its marker — name what you need in your "
            "return (execution.md)."
        )
    from .agent import agent_pre

    return checked(agent_pre, event, session, entry) or 0


def _post_tool_use_line(
    event: Mapping[str, object], session: str, entry: RegistryEntry
) -> str | None:
    """Return the unthrottled PostToolUse line: the answers' tally; count lead files."""
    tool = event.get("tool_name")
    if tool in (*EDITS, "Bash"):
        from .lead_edits import record_edit

        _ = checked(record_edit, event, session, entry)
    if tool == "AskUserQuestion":
        from .inject import took

        return checked(took, event, entry)
    return None


def _claim(session: str) -> bool:
    """Return whether this hook claimed the session's current throttle window.

    The window is the time in THROTTLE_S slices. Its claim file is created exclusively,
    so of parallel hooks exactly one wins it. A claim of the previous window less than
    THROTTLE_S old keeps the gap, and one that cannot be read admits nobody. The claims
    two windows old and older are removed.
    """
    w = int(time.time()) // THROTTLE_S
    here = REGISTRY / f"{session}.{w}.checked"
    if here.exists():
        return False
    try:
        age = time.time() - (REGISTRY / f"{session}.{w - 1}.checked").stat().st_mtime
    except FileNotFoundError:
        age = THROTTLE_S
    except OSError:
        return False
    if age < THROTTLE_S:
        return False
    try:
        os.close(os.open(here, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
    except FileExistsError:
        return False
    for old in REGISTRY.glob(f"{session}.*.checked"):
        mid = old.name[len(session) + 1 : -len(".checked")]
        if mid.isdigit() and int(mid) <= w - 2:
            old.unlink(missing_ok=True)
    return True


def _quiet(name: str, event: Mapping[str, object], session: str) -> bool:
    """Return whether an event of the lead injects no state.

    A SessionStart other than compact and resume, a prompt that is no agent's return,
    and a PostToolUse whose throttle window another hook of the session already claimed.
    """
    if name == "SessionStart" and event.get("source") not in ("compact", "resume"):
        return True
    if name == "UserPromptSubmit" and not is_return(event.get("prompt")):
        return True
    if name == "PostToolUse":
        return not _claim(session)
    return False


def _reread(
    event: Mapping[str, object], a: RouteArgs, marker: Mapping[str, object]
) -> str:
    """Return what a compacted or resumed session re-reads before its next action."""
    from .inject import stage_docs
    from .report import HANDOFFS

    stage, docs = stage_docs(a, marker.get("rung"))
    base = pathlib.Path(a.planning_dir)
    handoff = " and ".join(
        str(base / n) for n in HANDOFFS if (base / n).exists()
    ) or str(base / HANDOFFS[0])
    where = f"for Stage {stage} (going by the planning dir) {docs}, in {SKILL_DIR}"
    return (
        f"Read {SKILL} in full — a resumed session has no skill text — then {handoff} "
        f"and, {where}"
        if event.get("source") == "resume"
        else f"Re-read {handoff} and, {where} (the skill text is re-attached; if it "
        f"ends truncated, Read {SKILL} in full)"
    )


def _delta(old: str | None, body: str, since: str, text: str) -> str:
    """Return the report's lines that changed since the last injection, "" for none."""
    if old == body:
        return ""
    if old is None:
        return f"route_state.py (hook) — the in-flight block's state:\n{text}"
    before = set(old.splitlines())
    now_lines = body.splitlines()
    new = [ln for ln in now_lines if ln not in before]
    # a flag is indented two spaces; a lane's or a file's line four
    cleared = sum(
        1
        for ln in before - set(now_lines)
        if ln.startswith("  ") and not ln.startswith("    ")
    )
    return (
        f"route_state.py (hook) — changed between {since} and "
        f"{time.strftime('%m-%d %H:%M')}:\n"
        + "\n".join(new)
        + (f"\n  ({cleared} earlier flags cleared)" if cleared else "")
    )


def _seed(path: pathlib.Path, last: pathlib.Path) -> pathlib.Path | None:
    """Return the file a session's delta starts from: its own `.last`, else a seed.

    The seed is the newest of the route's shared `.last` and the other sessions' ones,
    so a successor lead hears what changed instead of the whole report again. It is
    only read, never written.
    """
    if last.exists():
        return last
    seeds = [
        p
        for p in (path.with_suffix(".last"), *path.parent.glob(f"{path.stem}.*.last"))
        if p != last and p.exists()
    ]
    return max(seeds, key=lambda p: p.stat().st_mtime, default=None)


def _inject_state(
    name: str,
    event: Mapping[str, object],
    session: str,
    entry_path: pathlib.Path,
    entry: RegistryEntry,
) -> int:
    """Inject the round's state, or the lines of it that changed, into the context."""
    try:
        path = pathlib.Path(entry["marker"])
        marker = as_dict(parse_json(path.read_text())) or {}
        a = route_args(marker)
    except (OSError, ValueError, KeyError):
        return 0
    from .inject import budget_line, grants_lines, skill_changes
    from .report import report, rulings_line

    extra = [
        *budget_line(a.planning_dir, marker, a.phase),
        *rulings_line(marker),
        *grants_lines(event, path, marker),
    ]
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        _ = report(a, fresh=False, extra=extra)
    text = buf.getvalue().rstrip()
    body = text.partition("\n")[2]
    last = path.with_name(f"{path.stem}.{session}.last")
    seed = _seed(path, last)
    old = seed.read_text() if seed else None
    since = (
        time.strftime("%m-%d %H:%M", time.localtime(seed.stat().st_mtime))
        if seed and old
        else ""
    )
    _ = last.write_text(body)
    changed = skill_changes(entry_path, entry)
    note = (
        f"decision-spec-plan changed since this session read it: {', '.join(changed)} "
        f"(in {SKILL_DIR}). The skill text in your context is the old one — Read "
        "SKILL.md in full, then each changed file your current stage uses, before the "
        "next action (F78).\n"
        if changed
        else ""
    )
    if name == "SessionStart":
        emit(
            name,
            f"{note}decision-spec-plan route active. Before the next action: "
            f"{_reread(event, a, marker)}.\n"
            f"route_state.py (hook) — the in-flight block's state:\n{text}",
        )
        return 0
    delta = _delta(old, body, since, text)
    if note or delta:
        emit(name, (note + delta).rstrip())
    return 0


def _agent_stop(event: Mapping[str, object], session: str) -> int:
    """Send an agent ending its turn back to its own running job (F92)."""
    from .jobs import own_wait

    try:
        return own_wait(event, session)
    except Exception:  # noqa: BLE001 — a broken check never holds an agent
        return 0


def _switched_off(name: str, event: Mapping[str, object]) -> bool:
    """Return whether the event is one only the monitor wants, and the monitor is off.

    hooks.json runs those only with the switch on; a hand run or an edited hooks.json
    then records nothing, and touches no file.
    """
    if not record_only(name, event):
        return False
    from .switch import on

    return not on()


def _record(
    name: str, event: Mapping[str, object], entry: RegistryEntry, t0: float
) -> None:
    """Append the event to the session's log when the monitor is on.

    A SubagentStart also sweeps the old logs. Neither can fail the call.
    """
    from .switch import on

    if not on():
        return
    from .record import record, sweep

    _ = checked(record, event, entry, t0, LAST_DECISION.get())
    if name == "SubagentStart":
        _ = checked(sweep)


def _registered(
    name: str,
    event: Mapping[str, object],
    session: str,
    entry_path: pathlib.Path,
    t0: float,
) -> int:
    """Run the hooks of a session `--activate` registered, then record the event."""
    # --activate wrote the entry; a check that finds a key missing fails on its own
    entry = cast("RegistryEntry", cast("object", load_json(entry_path)))
    try:
        if record_only(name, event):
            return 0  # recorded below; a lead's Stop must never reach the report
        return _dispatch(name, event, session, entry_path, entry)
    finally:
        _record(name, event, entry, t0)


def _stop(event: Mapping[str, object], session: str, entry: RegistryEntry) -> None:
    """Send the lead's turn back once while its message or its asks fall short.

    A user message with no line in the ask list (F105), a command handed to the user
    that fails when pasted (F107).
    """
    if event.get("stop_hook_active"):
        return
    from .asks import asks_hold
    from .handed import handed_hold

    why = [
        w
        for w in (checked(asks_hold, session, entry), checked(handed_hold, event))
        if w
    ]
    if why:
        print(json.dumps({"decision": "block", "reason": "\n\n".join(why)}))


def _asks(
    name: str, event: Mapping[str, object], session: str, entry: RegistryEntry
) -> bool:
    """Run the ask list's part of the lead's event; whether that was all of it (F105).

    A Stop and a PreCompact are only that, and a user message (no agent's return) is
    numbered; a lead's Stop must never reach the report.
    """
    if name not in ("Stop", "PreCompact", "UserPromptSubmit"):
        return False
    from .asks import keep, record_ask

    if name == "Stop":
        _stop(event, session, entry)
    elif name == "PreCompact":
        if text := checked(keep, session, entry):
            print(text)  # the compaction summary's instructions
    elif line := checked(record_ask, event, session, entry):
        emit(name, line)
    else:
        return False
    return True


def _dispatch(
    name: str,
    event: Mapping[str, object],
    session: str,
    entry_path: pathlib.Path,
    entry: RegistryEntry,
) -> int:
    """Run the check or report a registered session's event calls for."""
    if name in ("SubagentStop", "TeammateIdle"):
        return _agent_stop(event, session)
    if name == "PreToolUse":
        return _pre_tool_use(event, session, entry)
    if event.get("agent_id") or _asks(name, event, session, entry):
        return 0
    if name == "PostToolUse" and (line := _post_tool_use_line(event, session, entry)):
        emit(name, line)
        return 0
    if _quiet(name, event, session):
        return 0
    return _inject_state(name, event, session, entry_path, entry)


def hook() -> int:
    """Run the hooks, for a session `--activate` registered.

    PreToolUse holds the lead's `exec-` dispatches to the recorded budget, gives each
    one it allows an ETA from the route's finished groups and, inside an `exec-` agent,
    applies the context stop and the rulings check; it asks the user before the lead's
    outward action on the hosted repository and refuses an agent's, and refuses a review
    comment while the review's decision document fails its check (F104). The other
    events put the round's state into the lead's context, never a subagent's or
    teammate's (agent_id): PostToolUse checks at most every THROTTLE_S and, like an
    agent's return as a prompt, injects only the lines that changed since this session's
    last injection — nothing when none did. SessionStart (compact, resume) injects the
    whole report and what to re-read. Each names the skill's files changed since the
    session read them. After an AskUserQuestion, unthrottled, PostToolUse tallies
    whether each answer took the recommended option, and says so past TAKE_RATE of the
    last TAKE_WINDOW. From the route's activation, PreToolUse denies the lead's write of
    a third repository file of its own — by an edit tool or a Bash command, in the main
    checkout as in a lane's worktree — and PostToolUse counts the files whose write ran:
    execution is a fresh group's (F68). Each user message is numbered and owed a line
    in the ask list: an `exec-` dispatch is held and the lead's Stop sent back once
    until each has one, and PreCompact tells the summary to keep the unlisted ones
    verbatim (F105). The lead's Stop is also sent back once when a command its last
    message hands the user fails when pasted (F107). Inside a `hunt-` agent PreToolUse
    refuses a commit, a `git config` write, an inline alias and an edit-tool write into
    the route's repository outside the planning dir, and runs every other Bash call
    under bubblewrap with that repository read-only (agent.hunter_pre); it holds the
    lead's `hunt-` dispatch to the budget as an `exec-` one, with no ETA, and says when
    bubblewrap cannot run: a backstop against a slip, not a sandbox, that checks spend
    at the dispatch and reserves nothing (F109).

    In a session no route registered, while a repository on this account has the gate
    on alone (route_state.py --gate-only), PreToolUse refuses a gate log written by hand
    (F97) and checks nothing else.

    Returns:
        The hook's exit code: 2 sends an agent back to its running job, else 0.
    """
    with one_output():  # the host reads one document a run
        return _hook()


def _hook() -> int:
    """Run the hooks on the event on stdin; hook()'s exit code."""
    t0 = time.time()  # the event's time in the monitor's log
    try:
        event = as_dict(parse_json(sys.stdin.read()))
    except ValueError:
        return 0
    if event is None:
        return 0
    session = str(event.get("session_id") or "")
    entry_path = REGISTRY / f"{session}.json"
    name = str(event.get("hook_event_name", ""))
    if session and name == "PreToolUse" and unrouted(event, entry_path):
        return deny(
            "this session has no active decision-spec-plan route, so the route's "
            "budget gate, push review and state reports are all off; dsp-deep and "
            "dsp-mechanical serve only that route. Load the decision-spec-plan skill "
            "with the Skill tool and follow SKILL.md — the rung announcement with its "
            f"cost, then `python3 {SCRIPT} <planning-dir> --phase <P> --repo "
            "<repo> --activate --rung <S|M|L>` — before you dispatch (F79)."
        )
    if (
        name == "UserPromptSubmit"
        and not event.get("agent_id")
        and not entry_path.exists()
    ):
        from .inject import after_end, unloaded

        if line := checked(unloaded, event) or checked(after_end, event):
            emit(name, line)
            return 0
    if session and not _switched_off(name, event) and entry_path.exists():
        # every git call of the run shares one deadline; one that reaches here was
        # outside every check (the report): it passes, as a failing report does
        with (
            contextlib.suppress(common.GitDeadlineError),
            common.git_deadline(common.HOOK_GIT_SECONDS),
        ):
            return _registered(name, event, session, entry_path, t0)
    return _unregistered(name, event)


def _unregistered(name: str, event: Mapping[str, object]) -> int:
    """Run the one check of a session no route registered; the hook's exit code, 0.

    While a repository on this account has the gate on alone (--gate-only), its gate
    logs are what a push is judged on, whoever writes them: a hand-written one is
    refused (F97), and a call that turns the gate off or edits its state goes to the
    user (an agent's is refused).
    """
    if name == "SessionStart" and not event.get("agent_id"):
        from .inject import reattach

        if line := checked(reattach, event):
            emit(name, line)
        return 0
    if name != "PreToolUse" or not common.gate_markers():
        return 0
    if (refused := _forged_log(event)) is not None:
        return refused
    return _gate_state(event) or 0


def _gate_state(event: Mapping[str, object]) -> int | None:
    """Ask the user about a call that turns a gate off or edits its state; None if none.

    The session a gate holds is the one that would turn it off: unlike a route's lead,
    it is never trusted with the gate's state. An agent's call is refused outright.
    """
    from .holds import gate_state_write

    # a check that raises lets the call run, as marker_write's (Msg37)
    how = checked(gate_state_write, event)
    if not how:
        return None
    if event.get("agent_id"):
        return deny(
            f"{how}: only the user turns a gate off (route_state.py --gate-only)."
        )
    return deny(
        f"{how}: a gate is on (route_state.py --gate-only), and its marker and its "
        "entry under ~/.claude/dsp-routes/gates/ are what hold an unproven push. Only "
        "the user turns it off or changes it: run this only on their explicit word.",
        "ask",
    )
