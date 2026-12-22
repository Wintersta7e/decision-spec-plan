# SPDX-License-Identifier: MIT
"""--next: the Agent call of each lane that can take a task group now (execution.md).

A lane takes one when every plan it waits for is merged (an earlier wave's too), no
`exec-<plan-id>-` agent of it is out, its gate is not running or red (a red one the
lead ruled known, KNOWN_RED in the lane's rulings file, counts as run), and its plan has
a task left: from the checkpoint's `Next task:` line, or the plan's first task before
any checkpoint. A green lane is ready for its integrator only at `Next task: none`. At
rung S with no plan index, the one plan file is the index. Each
call names the phase's group brief, which carries the standing rules; a brief with an
unfilled `ADAPT` slot prints no call. It names the plan lines the group reads: the
plan's group digest when it has one, else its header, then its gate table and tasks.
The lead sends each call as printed and writes only its rulings; every other lane gets
a line saying why it takes none (F48, F102).
"""

import json
import os
import pathlib
import re
import time
from typing import TYPE_CHECKING

from .common import EXEC, NEXT, REGISTRY, RouteArgs, as_dict, checked, load_json
from .transcript import leads, read_records, session_transcripts, subagent_transcripts

if TYPE_CHECKING:
    from .report import Lane, State

AGENT_TYPE = "decision-spec-plan:dsp-deep"
OUT_MIN = 30  # an unfinished agent unwritten this long counts as gone, not out
ADAPT = "\u2039ADAPT"  # the brief templates' slot, `<ADAPT` in angle quotes
TASK = re.compile(r"^#{2,3} Task (\d+)\b", re.MULTILINE)
DOC = re.compile(r"^#{2,3} Task (\d+)\b.*\[doc\]\s*$", re.MULTILINE)
HEADING = re.compile(r"^(#{1,6})\s")
# the lead's ruling, in the lane's rulings file, that the gate's failures are not the
# lane's: red before it, or red elsewhere
KNOWN_RED = re.compile(r"^Known red: *\S", re.MULTILINE)


def _leads(session: str) -> tuple[list[pathlib.Path], pathlib.Path | None]:
    """Return the lead transcripts of the session's route, and its marker.

    Every lead session registered for the route, this one's first; without a route,
    this session's own transcripts and None.
    """
    own = [p.resolve() for p in session_transcripts(session)]
    marker = str(load_json(REGISTRY / f"{session}.json").get("marker") or "")
    if not marker:
        return own, None
    path = pathlib.Path(marker)
    return list(dict.fromkeys([*own, *leads({}, path)])), path


def _agents(paths: list[pathlib.Path]) -> dict[str, float | None]:
    """Return each of the leads' `exec-` agents: minutes since its last write if out."""
    out: dict[str, float | None] = {}
    for lead in paths:
        for path, _, name in subagent_transcripts(lead, None):
            if not name.startswith(EXEC):
                continue
            ended = False
            for r in read_records(path):
                message = as_dict(r.get("message"))
                if r.get("type") == "assistant" and message is not None:
                    ended = message.get("stop_reason") == "end_turn"
            age = (time.time() - path.stat().st_mtime) / 60
            # a name two leads dispatched stays out while either copy is
            if out.get(name) is None:
                out[name] = None if ended or age > OUT_MIN else age
    return out


def _tasks(plan: pathlib.Path) -> list[int]:
    """Return the plan's task numbers in order."""
    try:
        return [int(m[1]) for m in TASK.finditer(plan.read_text(errors="replace"))]
    except OSError:
        return []


def _ranges(text: str, tasks: list[int]) -> str:
    """Return the plan lines a group reads: its digest or header, gate table and tasks.

    A plan with a `## Group digest` before its first task is named by the digest
    (plan_lint.digest_lines), its gate table whenever the digest does not hold it.
    Without one, the header runs to the line before the first task heading, and the
    gate table is named only after it. A task runs to the line before the next heading
    of its level or higher, or the file's end. A line inside a ``` fence is never a
    heading.
    """
    from plan_lint import digest_lines, gate_lines

    lines = text.splitlines()
    headings: list[tuple[int, int, int | None]] = []  # (line, level, task number)
    fence = False
    for n, line in enumerate(lines, 1):
        if line.lstrip().startswith("```"):
            fence = not fence
        elif not fence and (h := HEADING.match(line)):
            task = TASK.match(line)
            headings.append((n, len(h[1]), int(task[1]) if task else None))
    first = next((n for n, _, t in headings if t is not None), len(lines) + 1)
    gate = gate_lines(text)
    if digest := digest_lines(text):
        parts = [f"{digest[0]}-{digest[1]} (group digest)"]
        held = gate and digest[0] <= gate[0] and gate[1] <= digest[1]
        if gate and not held:
            parts.append(f"{gate[0]}-{gate[1]} (gate table)")
    else:
        parts = [f"1-{first - 1} (header)"] if first > 1 else []
        if gate and gate[0] >= first:
            parts.append(f"{gate[0]}-{gate[1]} (gate table)")
    for k, (n, level, task) in enumerate(headings):
        if task in tasks:
            after = (m for m, lv, _ in headings[k + 1 :] if lv <= level)
            parts.append(f"{n}-{next(after, len(lines) + 1) - 1} (Task {task})")
    return "read lines " + ", ".join(parts)


def _start(checkpoint: pathlib.Path, tasks: list[int]) -> int | str | None:
    """Return the first task the next group takes; None: no task left; str: why not."""
    if not checkpoint.exists():
        return tasks[0] if tasks else None
    m = NEXT.search(checkpoint.read_text(errors="replace"))
    if m is None:
        return (
            f"{checkpoint.name} has no `Next task: <n>` line — add the task the next "
            "group starts from (the group brief asks each group for it)"
        )
    return None if m[1].lower() == "none" else int(m[1])


def _worktree(state: "State", lane: "Lane", repo: str) -> str:
    """Return the lane's worktree, or where a new one goes."""
    from .report import lane_dir

    g = state["git"]
    facts = g["lanes"].get(lane["id"]) if g else None
    if facts and facts["worktree"] and facts["worktree"]["path"]:
        return facts["worktree"]["path"]
    return str(lane_dir(pathlib.Path(repo).resolve(), lane["plan"]))


def _done(checkpoint: pathlib.Path) -> bool:
    """Return whether the checkpoint says `Next task: none`."""
    if not checkpoint.exists():
        return False
    m = NEXT.search(checkpoint.read_text(errors="replace"))
    return m is not None and m[1].lower() == "none"


def _why_not(
    lane: "Lane | None",
    left: list[str],
    out: list[str],
    *,
    done: bool,
    rulings: pathlib.Path,
) -> str | None:
    """Return why the lane takes no group now, None when it takes one.

    A green lane whose checkpoint names a next task (not done) takes its group: called
    ready, its next group was never dispatched. So does a red one ruled known in rulings
    (KNOWN_RED).
    """
    if lane and lane["state"] == "merged":
        return "merged"
    if left:
        return f"waits for {', '.join(left)}"
    if out:
        return f"out: {', '.join(out)}"
    state = lane["state"] if lane else "queued"
    if state == "ready" and not done:
        return None
    ruled = rulings.read_text(errors="replace") if rulings.exists() else ""
    if state == "red" and KNOWN_RED.search(ruled):
        return None
    return {
        "red": "red gate at its SHA — rule it before another group (dsp-deep's "
        "no-progress rule); failures that are not the lane's: a line `Known red: "
        f"<the failing tests>` in {rulings}",
        "gating": "its gate log has no `exit=` yet",
        "ready": "green gate — merged by the wave's integrator (prompts.md §5) once "
        "every lane of the wave is ready",
    }.get(state)


def _prompt(
    fields: dict[str, str], tasks: list[int], *, last: bool, doc: bool = False
) -> str:
    """Return the group's dispatch prompt; a doc group's says its tasks are prose."""
    from usage_report import DOC_TASKS

    f = fields
    lines = [
        f"You are task group {f['name']} of lane {f['plan']}, phase {f['phase']}.",
        (
            f"Brief: {f['brief']} — read it first; with dsp-deep's rules it is your "
            "whole standing brief."
        ),
        (
            f"Plan: {f['plan_path']} — {f['ranges']}; the rest only where a task "
            "points to it."
        ),
        f"Your tasks: {', '.join(map(str, tasks))}."
        + (f" {DOC_TASKS}" if doc else "")
        + (
            " They include the plan's last: run its final gate task as the brief says."
            if last
            else ""
        ),
        f"Worktree: {f['worktree']} (branch {f['plan']}).",
        f"Checkpoint: {f['checkpoint']} — "
        + (
            "the previous group's; open what its map names before you explore."
            if f["has_checkpoint"]
            else "none yet; you write the first."
        ),
        f"Rulings: {f['rulings']} — "
        + ("" if f["has_rulings"] else "none yet; ")
        + "re-read it before each task and each commit.",
    ]
    return "\n".join(lines)


def _no_task(paths: list[pathlib.Path], plan: str) -> str | None:
    """Return the lane's newest task group when it finished no task, else None."""
    import usage_report

    newest: tuple[int, usage_report.Agent] | None = None
    for lead in paths:
        for agent in usage_report.subagents(lead, None):
            m = re.fullmatch(rf"{EXEC}{plan}-g(\d+)", agent["name"])
            if m and (newest is None or int(m[1]) > newest[0]):
                newest = (int(m[1]), agent)
    if newest and usage_report.group_stats(newest[1], None)["tasks"] == 0:
        return newest[1]["name"]
    return None


def _size(
    a: RouteArgs,
    plan: str,
    leads: tuple[list[pathlib.Path], pathlib.Path | None],
    docs: int = 0,
) -> tuple[int, str, str]:
    """Return the group's task count, why, and the line a one-task floor adds.

    The measured fit sizes it, `--group-size` caps it, five at most; a run of `docs`
    [doc] tasks from the start is one group under the cap, whatever the fit; after a
    group that finished no task, one.
    """
    from .budget import measured_fit

    paths, marker = leads
    cap = a.group_size or 5
    if docs:
        size = min(cap, docs)
        why = f"doc tasks: {size}"
    else:
        fit = checked(measured_fit, marker, plan) if marker else None
        size = max(1, min(cap, fit["tasks"] if fit else 5, 5))
        why = f"fit {fit['tasks']}: {fit['source']}" if fit else "no measured fit"
        if a.group_size and a.group_size < (fit["tasks"] if fit else 5):
            why += f", at most {cap} (--group-size)"
    floor = ""
    if empty := checked(_no_task, paths, plan):
        size = 1
        floor = (
            f"  one task: {empty} finished no task; the worktree's uncommitted work "
            "is that group's (its checkpoint names it)\n"
        )
    return size, why, floor


def _eta_line(paths: list[pathlib.Path], name: str, planning_dir: str) -> str:
    """Return the group's ETA as an indented line, "" when it has none to print."""
    from .holds import eta

    text = eta(paths, name, planning_dir)
    return f"  {text}\n" if text.strip() else ""


def _call(
    a: RouteArgs,
    state: "State",
    lane: "Lane",
    agents: dict[str, float | None],
    leads: tuple[list[pathlib.Path], pathlib.Path | None],
) -> str:
    """Return the lane's Agent call and ETA, or the line saying why it has none."""
    from .report import foreign_worktree, lane_dir

    base = pathlib.Path(a.planning_dir).resolve()
    plan = lane["plan"]
    rel = state["plans"]["files"].get(plan.split("-", 1)[1])
    if rel is None:
        return f"{plan}: no plan file"
    tasks = _tasks(base / rel)
    checkpoint = base / "lanes" / f"{lane['id']}-checkpoint.md"
    # a branch of this name another route checked out is never the lane's worktree
    repo = a.repo or "."
    if foreign := checked(foreign_worktree, repo, plan, checkpoint):
        own = lane_dir(pathlib.Path(repo).resolve(), plan)
        return (
            f"{plan}: branch {plan} is checked out at {foreign}, "
            f"not this route's lane path {own}"
        )
    start = _start(checkpoint, tasks)
    if isinstance(start, str):
        return f"{plan}: {start}"
    if start is None or start not in tasks:
        return f"{plan}: no task left — its final gate's log decides the lane"
    i = tasks.index(start)
    text = (base / rel).read_text(errors="replace")
    doc = {int(m[1]) for m in DOC.finditer(text)}
    # the run of consecutive [doc] tasks from the start, 0 when it is untagged
    docs = next((k for k, t in enumerate(tasks[i:]) if t not in doc), len(tasks) - i)
    size, why, floor = _size(a, plan, leads, docs)
    group = tasks[i : i + size]
    done = [
        int(m[1]) for n in agents if (m := re.fullmatch(rf"{EXEC}{plan}-g(\d+)", n))
    ]
    name = f"{EXEC}{plan}-g{max(done, default=0) + 1}"
    worktree = _worktree(state, lane, a.repo or ".")
    rulings = base / "lanes" / f"{lane['id']}-rulings.md"
    span = f"task {group[0]}" if len(group) == 1 else f"tasks {group[0]}-{group[-1]}"
    fields = {
        "name": name,
        "plan": plan,
        "phase": a.phase,
        "brief": str(base / f"GROUP-BRIEF-p{a.phase}.md"),
        "plan_path": str(base / rel),
        "ranges": _ranges(text, group),
        "worktree": worktree,
        "checkpoint": str(checkpoint),
        "has_checkpoint": "1" if checkpoint.exists() else "",
        "rulings": str(rulings),
        "has_rulings": "1" if rulings.exists() else "",
    }
    call = {
        "name": name,
        "subagent_type": AGENT_TYPE,
        "run_in_background": True,
        "effort": "high",
        "description": f"{plan} {span}",
        "prompt": _prompt(fields, group, last=tasks[-1] in group, doc=bool(docs)),
    }
    g = state["git"]
    main = (g["main_sha"] if g else None) or "<main-sha>"
    first = (
        ""
        if pathlib.Path(worktree).exists()
        else f"  first: `git worktree add {worktree} -b {plan} {main}`, the "
        "project's install inside it, and the preflight check (execution.md)\n"
    )
    paths = session_transcripts(os.environ.get("CLAUDE_CODE_SESSION_ID", ""))
    return (
        f"{plan}: {name}, {span} of {len(tasks)} ({why})\n{floor}{first}"
        f"{_eta_line(paths, name, a.planning_dir)}"
        f"  {json.dumps(call, ensure_ascii=False)}"
    )


def _plan_ids(state: "State", index: pathlib.Path) -> list[str]:
    """Return the plan ids --next reads: the index's; at rung S with none, the one plan.

    A rung-S round writes one plan and may write no index; read from the index alone,
    its lane had no call.
    """
    ids = state["plans"]["index_ids"]
    files = list(state["plans"]["files"])
    if not ids and state["rung"] == "S" and not index.exists() and len(files) == 1:
        return files
    return ids


def _waits(state: "State", plan: str) -> list[str]:
    """Return the plans the plan waits for: its dependencies and every earlier wave's.

    A plan whose `Depends on` cell is empty still runs after the waves before its own.
    """
    waves = state["waves"]
    if (w := waves.get(plan)) is None:
        return []
    mine = w["wave_no"]
    earlier = {
        p
        for p, o in waves.items()
        if mine is not None and o["wave_no"] is not None and o["wave_no"] < mine
    }
    return sorted({*w["waits_for"], *earlier})


def next_groups(a: RouteArgs) -> int:
    """Print each lane's Agent call or why it takes none; 2 without a usable brief."""
    brief = pathlib.Path(a.planning_dir) / f"GROUP-BRIEF-p{a.phase}.md"
    if not brief.exists() or ADAPT in brief.read_text(errors="replace"):
        print(
            f"--next: {brief} is missing or keeps an {ADAPT} slot: copy "
            "references/briefs/group-brief.md there and fill it first"
        )
        return 2
    from .report import collect

    state = collect(a, write_cache=False)
    if state is None:
        print(f"no planning dir at {a.planning_dir}")
        return 2
    session = os.environ.get("CLAUDE_CODE_SESSION_ID", "")
    found: tuple[list[pathlib.Path], pathlib.Path | None] = (
        _leads(session) if session else ([], None)
    )
    agents = _agents(found[0])
    lanes = {ln["plan"]: ln for ln in state["lanes"] if ln["id"] == ln["plan"]}
    merged = {p for p, ln in lanes.items() if ln["state"] == "merged"}
    lines: list[str] = []
    base = pathlib.Path(a.planning_dir)
    for i in _plan_ids(state, base / "plans" / f"p{a.phase}-00-index.md"):
        plan = f"p{a.phase}-{i}"
        lane = lanes.get(plan)
        out = [
            f"{n} (written {age:.0f} min ago)"
            for n, age in agents.items()
            if age is not None and n.startswith(f"{EXEC}{plan}-")
        ]
        checkpoint = base / "lanes" / f"{lane['id'] if lane else plan}-checkpoint.md"
        rulings = base / "lanes" / f"{lane['id'] if lane else plan}-rulings.md"
        why = _why_not(
            lane,
            [w for w in _waits(state, plan) if w not in merged],
            out,
            done=_done(checkpoint),
            rulings=rulings,
        )
        if why:
            lines.append(f"{plan}: {why}")
        elif lane:
            lines.append(_call(a, state, lane, agents, found))
        else:
            lines.append(
                f"{plan}: no lane — checkpoint {checkpoint}; write it in the "
                "checkpoint shape of references/briefs/group-brief.md"
            )
    if not session:
        lines.append("(no CLAUDE_CODE_SESSION_ID: agents out are not known)")
    print("\n".join(lines) if lines else "no plan in the plan index")
    return 0
