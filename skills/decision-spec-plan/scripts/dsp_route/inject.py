# SPDX-License-Identifier: MIT
"""The lines the hook puts into the lead's context beside the report.

The skill's files changed since the session read them (F78), the stage and what to
re-read, the budget, a prompt naming the route in a session that never loaded it, and
the answer tally (F89).
"""

import hashlib
import json
import pathlib
import re
import shlex
from collections.abc import Mapping

from .common import (
    REGISTRY,
    RETURNS,
    SCRIPT,
    SKILL,
    SKILL_DIR,
    RegistryEntry,
    RouteArgs,
    StrPath,
    as_dict,
    as_list,
    budgets,
    git,
    load_json,
    route_args,
    update_marker,
    write_atomic,
)
from .spending import spend
from .transcript import leads, read_records, skill_loaded, tool_uses

# answers taking the recommended option: past 9 of the last 10, the asks stopped
# informing anyone (F89)
TAKE_WINDOW, TAKE_RATE = 10, 9
# a prompt asking to run the route, not one naming the skill as its subject ("our dsp
# skill", "decision-spec-plan's hooks", F10); "DSP" in capitals is signal processing,
# `dsp-deep` an agent type
RUN_REQUEST = re.compile(
    r"\b(?i:use|with|via|run|start|through)\s+(?:the\s+)?(?:dsp|decision-spec-plan)\b"
    r"(?![-'\u2019])|\bdsp\s+(?:this|it)\b"
)
# the slash command, read before paths are dropped
SLASH = re.compile(r"(?:^|\s)/decision-spec-plan\b(?![-/])")


def skill_changes(entry_path: pathlib.Path, entry: RegistryEntry) -> list[str]:
    """Return the skill's files changed since this session last read them; mark them.

    A file written since is changed only when its text is: an upgrade (`git archive |
    tar -x`) rewrites every file, and told every running lead to re-read all of them.
    """
    seen = entry.get("skill_seen", entry.get("activated", 0))
    files = {
        str(f.relative_to(SKILL_DIR)): f
        for f in [SKILL, *sorted((SKILL_DIR / "references").rglob("*.md"))]
    }
    held = as_dict(entry.get("skill_digests"))
    newer = [rel for rel, f in files.items() if f.stat().st_mtime > seen]
    if not newer and held is not None:
        return []
    digests = {
        rel: hashlib.sha256(f.read_bytes()).hexdigest()[:16] for rel, f in files.items()
    }
    # an entry from before the digests: the mtime alone decides, this once
    changed = [rel for rel in newer if held is None or held.get(rel) != digests[rel]]
    if newer:
        entry["skill_seen"] = max(files[rel].stat().st_mtime for rel in newer)
    entry["skill_digests"] = digests
    write_atomic(entry_path, json.dumps(entry) + "\n")
    return changed


def stage_docs(a: RouteArgs, rung: object) -> tuple[int, str]:
    """Return (stage, the lead documents it reads) by which phase files exist."""
    from .report import lane_checkpoints

    base, p = pathlib.Path(a.planning_dir), a.phase
    sins = ", references/sins/lead.md" if rung == "L" else ""
    dec = base / "decisions" / f"phase{p}"
    if any((base / "lanes").glob(f"p{p}-*")) or lane_checkpoints(base / "lanes", p):
        return 5, "references/execution.md" + sins
    if any(
        not f.name.startswith(f"p{p}-00") for f in (base / "plans").glob(f"p{p}-*.md")
    ):
        return 4, "references/templates.md §4, references/briefs/plan-brief.md"
    if any((base / "reconcile").glob(f"p{p}-*.md")):
        return 3, "references/briefs/reconcile-brief.md" + sins
    if (dec / "00-arbiter.md").exists():
        return 2, "references/templates.md §3, references/briefs/spec-brief.md"
    if dec.is_dir():
        return 1, "references/templates.md §1-2, references/briefs/decision-brief.md"
    return 0, "references/prompts.md §0"


def budget_line(
    planning_dir: StrPath, marker: Mapping[str, object], phase: str
) -> list[str]:
    """Return the report's `budget` line of the phase's latest budget, if any."""
    found = budgets(planning_dir, marker, phase)
    if not found:
        return []
    b = found[-1]
    line = f"budget     {b['label']} · {b['estimate']:g}M"
    if "groups" in b:
        line += f" · {b['groups']} exec- agents"
    return [f"{line} · since {b['at'][:16]}Z"]


def grants_lines(
    event: Mapping[str, object], path: pathlib.Path, marker: Mapping[str, object]
) -> list[str]:
    """Return the injected block's grants in force, if the marker holds grants.

    The route's spend is read only under a live budget grant: it reads every lead's
    transcript.
    """
    if "grants" not in marker:
        return []
    from . import grants

    a, used = route_args(marker), None
    found = budgets(a.planning_dir, marker, a.phase)
    if found and grants.budget_grant(marker):
        used = spend(leads(event, path), found[0]["at"], found[0]["phase"]) / 1e6
    run = str(marker.get("run") or "")
    return grants.grants_line(marker, used, grants.uses(path, run), found)


def unloaded(event: Mapping[str, object]) -> str | None:
    """Return the line for a request to run the route where the skill never loaded."""
    prompt = str(event.get("prompt") or "")
    # an agent's return is not the user; a path (the skill's repository, `src/dsp/`)
    # names no route
    if prompt.lstrip().startswith(RETURNS) or not (
        SLASH.search(prompt) or RUN_REQUEST.search(re.sub(r"\S*/\S*", " ", prompt))
    ):
        return None
    if skill_loaded(str(event.get("transcript_path") or "")):
        return None
    return (
        "The user named the decision-spec-plan route: load it with the Skill tool "
        "before any other work — the rung announcement, its cost and `--activate` come "
        "first (one lead did 43 minutes of work before loading it). Route the task the "
        "user named, never the skill's nearest stage (`references/tasks.md`)."
    )


def reattach(event: Mapping[str, object]) -> str | None:
    """Return the line pointing a resumed session no route registered at its route.

    A resume keeps its session id, so a resumed session with no registry entry is one
    the route never registered: each route marker in the git common dir of the event's
    cwd (a gate-only one is no route) gives its planning dir and its `--activate`
    command. Outside a repository, nothing (a known limit).
    """
    cwd = event.get("cwd")
    session = str(event.get("session_id") or "")
    if event.get("source") != "resume" or not cwd or not session:
        return None
    if (REGISTRY / f"{session}.json").exists():
        return None
    where = ("rev-parse", "--path-format=absolute", "--git-common-dir")
    rc, common = git(str(cwd), *where)
    if rc or not common:
        return None
    lines: list[str] = []
    for marker in sorted(pathlib.Path(common).glob("dsp-route-*.json")):
        m = load_json(marker)
        args = [str(a) for a in as_list(m.get("args")) or []]
        if m.get("gate_only") or not args:
            continue
        command = shlex.join(["python3", str(SCRIPT), *args, "--activate"])
        lines.append(
            "route_state.py (hook): this repository has a decision-spec-plan route on "
            f"{args[0]}, and this session is not registered with it. To lead it, "
            f"re-activate it first: `{command}`."
        )
    return "\n".join(lines) or None


AFTER_END = (
    "Review fixes on the route's change re-activate the route (--activate) and go to "
    "an exec- group."
)
END_CALL = re.compile(r"\broute_state\.py\b.*\s--end\b")


def _ends(record: Mapping[str, object]) -> bool:
    """Return whether a record holds a Bash call that ends a route (`--end`)."""
    return any(
        END_CALL.search(str((as_dict(b.get("input")) or {}).get("command") or ""))
        for b in tool_uses(record)
        if b.get("name") == "Bash"
    )


def after_end(event: Mapping[str, object]) -> str | None:
    """Return AFTER_END for the first prompt after the session's `--end`, else None.

    The session's transcript holds its `route_state.py … --end` call and no hook
    context attachment holding the line after it: the host records each line a hook
    adds, so the line comes once an `--end`.
    """
    session = str(event.get("session_id") or "")
    if (REGISTRY / f"{session}.json").exists():
        return None
    path = pathlib.Path(str(event.get("transcript_path") or ""))
    # every prompt of every session comes here: most hold no `--end` at all
    if not path.is_file() or b"--end" not in path.read_bytes():
        return None
    ended = told = False
    for r in read_records(path):
        attachment = as_dict(r.get("attachment")) or {}
        if _ends(r):
            ended, told = True, False
        elif attachment.get("type") == "hook_additional_context":
            told = told or (ended and AFTER_END in json.dumps(attachment))
    return AFTER_END if ended and not told else None


def _taken(asked: Mapping[str, object], answers: Mapping[str, object]) -> list[bool]:
    """Return whether each answer that had a recommended option took it."""
    taken: list[bool] = []
    for item in as_list(asked.get("questions")) or []:
        q = as_dict(item) or {}
        best = [
            o.get("label")
            for o in (as_dict(x) or {} for x in as_list(q.get("options")) or [])
            if "(Recommended)" in str(o.get("label"))
        ]
        question = q.get("question")
        if best and isinstance(question, str) and question in answers:
            taken.append(answers[question] in best)
    return taken


def took(event: Mapping[str, object], entry: RegistryEntry) -> str | None:
    """Tally whether each answer took the recommended option; flag a run of them.

    The tally goes into the marker, whose run it spans: a new run's marker starts
    without one. Past TAKE_RATE of the last TAKE_WINDOW, an answer that itself took the
    recommendation returns the line telling the lead its asks stopped informing (F89).
    """
    asked = as_dict(event.get("tool_input")) or {}
    response = as_dict(event.get("tool_response")) or {}
    answers = as_dict(response.get("answers")) or {}
    added = _taken(asked, answers)
    tally: list[object] = []

    def change(m: dict[str, object]) -> int:
        """Append this answer's tally to the marker m's; 1 when m is no route's."""
        held = as_list(m.setdefault("asks", [])) if "args" in m else None
        if held is None:
            return 1
        held += added
        tally[:] = held
        return 0

    _ = update_marker(pathlib.Path(entry["marker"]), change)
    last = tally[-TAKE_WINDOW:]
    took_n = sum(bool(t) for t in last)
    if not any(added) or len(last) < TAKE_WINDOW or took_n < TAKE_RATE:
        return None
    return (
        f"The user took your recommendation in {took_n} of their last {TAKE_WINDOW} "
        "answers: an ask answered that way no longer tells you what they want. Ask "
        "only the calls you are unsure of, each with the strongest case against your "
        "recommendation and a `backlog` option where it adds scope; rule the rest as "
        "defaults they may overturn (F89)."
    )
