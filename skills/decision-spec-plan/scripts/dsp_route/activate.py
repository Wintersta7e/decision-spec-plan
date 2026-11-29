# SPDX-License-Identifier: MIT
"""--activate: record a round's arguments where the hooks and push_guard.py see them."""

import fnmatch
import json
import os
import pathlib
import re
import secrets
import shlex
import sys
import time
from collections.abc import Mapping
from typing import cast

from . import common
from .common import (
    ABSENT_RETRY_S,
    LEDGER_CHECKS,
    MARKER,
    REGISTRY,
    SCRIPT,
    GitDeadlineError,
    PreviousRoute,
    RegistryEntry,
    RouteArgs,
    StrPath,
    ago,
    as_dict,
    as_list,
    checked,
    default_branch,
    git_deadline,
    load_json,
    marker_path,
    parse_json,
    route_args,
    routes,
    timed_out,
    write_atomic,
)
from .transcript import now, session_transcripts, shape_line, user_words

RUNNER = re.compile(r"\b(?:windows|macos)-(?:latest|\d[\w.-]*)\b")
# How many routes a session left its entry keeps: the way back to a route that
# recorded no event.
PREVIOUS_MAX = 8
# How recently an other route's lead was active for --activate to name the route.
RECENT_S = 48 * 3600


def foreign_runners(repo: StrPath) -> list[str]:
    """Return the CI runners on an OS other than this host's, named in the workflows.

    The local full gate never runs what they test (F90).
    """
    host = {"win32": "windows", "darwin": "macos"}.get(sys.platform, "linux")
    found: set[str] = set()
    for f in pathlib.Path(repo).glob(".github/workflows/*.y*ml"):
        found |= {m[0] for m in RUNNER.finditer(f.read_text(errors="replace"))}
    return sorted(r for r in found if not r.startswith(host))


def _marker_args(
    a: RouteArgs, prev: RouteArgs | None, planning: str, main: str
) -> list[str]:
    """Return the arguments the marker records, the previous marker's filling gaps.

    A re-activation that leaves out the route's repo, main branch, spec dir or (in the
    same phase) sections keeps them: execution.md's `--activate --sins on` names none
    of them.
    """
    same_phase = prev is not None and prev.phase == a.phase
    repo_arg = a.repo or (prev.repo if prev else None)
    sections = a.sections or (prev.sections if prev and same_phase else None)
    spec_dir = a.spec_dir or (prev.spec_dir if prev else None)
    args = [
        planning,
        "--phase",
        a.phase,
        "--main",
        a.main or (prev.main if prev else None) or main,
    ]
    if repo_arg:
        args += ["--repo", str(pathlib.Path(repo_arg).resolve())]
    if sections:
        args += ["--sections", sections]
    if spec_dir:
        args += ["--spec-dir", str(pathlib.Path(spec_dir).resolve())]
    return args


def _kept_fields(
    a: RouteArgs,
    old: Mapping[str, object],
    marker: dict[str, object],
    *,
    same_phase: bool,
) -> None:
    """Carry the fields a re-activation keeps from the old marker into the new one."""
    # A re-activation keeps the phase's rung (execution.md's `--activate --sins on`
    # names none), budgets --budget recorded here before they moved to the planning
    # dir, and the CI harness, a fact about the repository's CI rather than the round.
    if rung := a.rung or (old.get("rung") if same_phase else None):
        marker["rung"] = rung
    if budgets := old.get("budgets"):
        marker["budgets"] = budgets
    if asks := old.get("asks"):  # the answer tally spans the route (F89)
        marker["asks"] = asks
    harness = a.ci_harness or old.get("ci_harness")
    if harness and harness != "none":
        marker["ci_harness"] = harness
    elif a.ci_harness == "none" or (not a.ci_harness and old.get("ci_none")):
        marker["ci_none"] = True  # the answer: the local gate covers what CI runs
    # only --sins off and --review off drop these (_sins, _review)
    keep = ("sins", "sins_prior", "review") if old.get("sins") == "on" else ("review",)
    marker.update({k: old[k] for k in keep if k in old})
    # the user's rulings on checks last until --end (execution.md)
    if isinstance(kept := old.get("gate_rulings"), list):
        marker["gate_rulings"] = list(cast("list[object]", kept))
    elif "gate_rulings" in old:
        print(
            "gate rulings could not be read and were dropped: record each again from "
            "the user's words"
        )


QUOTE_MISSING = (
    "{flag}: that quote is not in the user's own words this turn — a prompt they typed "
    "or the answer they selected, never a question or an option you wrote. Ask them, "
    "then record their words verbatim (execution.md)."
)


def _whole(text: str) -> str:
    """Return text with whitespace runs as one space and no closing `.` or `!`."""
    return " ".join(text.split()).rstrip(".!")


def _said(quote: str, session: str) -> str | None:
    """Return when the user said quote in the lead's current turn, else None.

    The quote is the whole prompt they typed or the whole answer they selected, never
    part of one: "skip lint" cut from "don't skip lint", or a line of a question that
    offers it, would record the opposite of their words. A prompt that ends in `?` is a
    question, never a ruling. Whitespace runs count as one space; case
    counts.
    """
    want = _whole(quote)
    for text, stamp in reversed(user_words(session)):
        said = _whole(text)
        if want and want == said and not said.endswith("?"):
            return stamp
    return None


def _rule(a: RouteArgs, marker: dict[str, object], main: str, repo: StrPath) -> int:
    """Append the user's ruling `--gate-rule` names to marker; 2 when it is refused."""
    import push_guard  # only a ruling needs it: the hook runs on every tool call

    flag = "--gate-rule"
    session = os.environ.get("CLAUDE_CODE_SESSION_ID")
    if not session:
        print(
            f"{flag}: CLAUDE_CODE_SESSION_ID is unset, so the user's words cannot be "
            "read; nothing was recorded."
        )
        return 2
    quote = a.quote or ""
    said = _said(quote, session)
    if said is None:
        print(QUOTE_MISSING.format(flag=flag))
        return 2
    kind, _, arg = (a.gate_rule or "").partition(":")
    if kind == "ungated" and arg.startswith("refs/"):
        print(
            f"{flag} {a.gate_rule}: give a branch glob, not a ref: `ungated` covers "
            "branches only"
        )
        return 2
    if kind == "ungated" and arg:
        # in any case: a remote that stores refs case-insensitively updates main
        # from MAIN
        for branch in (main, default_branch(repo), "main", "master"):
            if fnmatch.fnmatchcase(branch.casefold(), arg.casefold()):
                print(
                    f"{flag} ungated:{arg}: it matches {branch}, the route's main or "
                    "the default branch, and `ungated` never covers either "
                    "(failure-modes F56); a bare `ungated` covers every other branch."
                )
                return 2
    for r in push_guard.rulings(marker) or ():
        if (r.kind, r.arg) == (kind, arg):
            print(f"gate ruling already in force: {r.label}")
            return 0
    entries = cast("list[object]", marker.setdefault("gate_rulings", []))
    rid = f"GR{1 + len(entries)}"
    entries.append(
        {"id": rid, "kind": kind, "arg": arg, "quote": quote, "said": said, "at": now()}
    )
    print(f'gate ruling recorded: {rid} {a.gate_rule} — "{quote}"')
    return 0


def _unrule(a: RouteArgs, marker: dict[str, object]) -> int:
    """Mark dropped the ruling `--gate-unrule` names; 2 when none in force has it."""
    import push_guard  # only a ruling needs it: the hook runs on every tool call

    active = {r.id: r for r in push_guard.rulings(marker) or ()}
    rid = a.gate_unrule or ""
    if rid not in active:
        print(
            f"--gate-unrule {rid}: no ruling in force has that id; in force: "
            f"{', '.join(active) or 'none'}"
        )
        return 2
    for item in cast("list[object]", marker["gate_rulings"]):
        entry = as_dict(item)
        if entry is not None and entry.get("id") == rid and "dropped" not in entry:
            entry["dropped"] = now()
    print(f"gate ruling dropped: {active[rid].label}")
    return 0


REVIEW_ON = (
    "review on: push_guard.py holds each push until a verdict covers it (the pre-push "
    "pair, execution.md); `--review off` once that push is out"
)


def _push_out(planning: str, prior: object, repo: StrPath) -> bool:
    """Return whether a verdict not in prior has `blocking=0` and its head on main.

    Its reviewed head, or a patch-identical commit for each of its commits, is on
    origin's default branch, the push target (_push_target). A head on another remote
    branch is no review whose push is out: a lane pushed for CI and then rebased would
    clear the hold its new head needs. No target, none is out. A git past the deadline
    counts as not run.
    """
    import push_guard  # only a review writer needs it: the hook runs on every call

    seen = set(as_list(prior) or ())
    target = None
    for v in sorted(pathlib.Path(planning, "reviews").glob("*-verdict.md")):
        if v.name in seen or not v.is_file():
            continue
        if (stamp := push_guard.verdict_stamp(v)) is None:
            continue
        try:
            if (target := target or _push_target(repo)) is None:
                return False
            # the reviewed head's commits that no commit of the target matches by patch
            rc, out = common.git(
                repo,
                *("rev-list", "-n1", "--right-only", "--cherry-pick"),
                f"{target}...{stamp[0]}",
            )
        except GitDeadlineError:
            return False
        if rc == 0 and not out:
            return True
    return False


def _push_target(repo: StrPath) -> str | None:
    """Return origin's default branch ref: origin/HEAD, else origin/main or master.

    Never the checked-out branch (common.default_branch's fallback): with origin/HEAD
    unrecorded, a main worktree on a lane made the lane's own remote branch the
    target, and a head pushed there for CI passed as out.
    """
    rc, ref = common.git(repo, "symbolic-ref", "--quiet", "refs/remotes/origin/HEAD")
    if rc == 0 and ref.startswith("refs/remotes/origin/"):
        return ref
    for name in ("main", "master"):
        ref = f"refs/remotes/origin/{name}"
        if common.git(repo, "rev-parse", "--verify", "--quiet", ref)[0] == 0:
            return ref
    return None


def _off(flag: str, a: RouteArgs, *, out: bool) -> str | None:
    """Return how flag ends an asked review, or None, printing why it may not.

    The review's push is out, or the user waived it in their own words (`--quote`).
    """
    if out:
        return "its push is out"
    session = os.environ.get("CLAUDE_CODE_SESSION_ID")
    if a.quote and not session:
        print(
            f"{flag}: CLAUDE_CODE_SESSION_ID is unset, so the user's words cannot be "
            "read; nothing was recorded."
        )
        return None
    if a.quote and session and _said(a.quote, session):
        return f'waived: "{a.quote}"'
    print(QUOTE_MISSING.format(flag=flag))
    return None


def _review(
    a: RouteArgs, marker: dict[str, object], planning: str, repo: StrPath
) -> int:
    """Turn the asked review on or off as `--review` says; 2 when off is refused.

    on needs no proof, it only adds a hold; a marker that has one keeps its own.
    """
    if a.review == "on":
        reviews = pathlib.Path(planning, "reviews").glob("*-verdict.md")
        prior = sorted(p.name for p in reviews)
        _ = marker.setdefault("review", {"at": now(), "prior": prior})
        return 0
    if a.review != "off" or "review" not in marker:
        return 0
    prior = (as_dict(marker["review"]) or {}).get("prior")
    how = _off("--review off", a, out=_push_out(planning, prior, repo))
    if how is None:
        return 2
    del marker["review"]
    print(f"review off: {how}")
    return 0


def _sins(a: RouteArgs, marker: dict[str, object], planning: str, repo: StrPath) -> int:
    """Turn the seven-sins review on or off as `--sins` says; 2 when off is refused.

    on records the verdicts already there as sins_prior; a marker that has the sins
    keeps its own. off is _review's rule with sins_prior (absent: none) as prior.
    """
    if a.sins == "on":
        if "sins" not in marker:
            reviews = pathlib.Path(planning, "reviews").glob("*-verdict.md")
            marker["sins_prior"] = sorted(p.name for p in reviews)
            marker["sins"] = "on"
        return 0
    if a.sins != "off" or "sins" not in marker:
        return 0
    prior = marker.get("sins_prior")
    how = _off("--sins off", a, out=_push_out(planning, prior, repo))
    if how is None:
        return 2
    del marker["sins"]
    _ = marker.pop("sins_prior", None)
    print(f"sins off: {how}")
    return 0


def _gate_ruling(
    a: RouteArgs, marker: dict[str, object], main: str, repo: StrPath
) -> int:
    """Record the gate ruling or review switch the arguments name; 2 when refused.

    It runs before the marker is written, so a refusal leaves the old one as it was,
    and its git runs under the hooks' deadline: a hung git refuses, never records.
    """
    if not (a.gate_rule or a.gate_unrule or a.review or a.sins):
        return 0
    flag = "--gate-rule" if a.gate_rule else "--gate-unrule"
    flag = flag if a.gate_rule or a.gate_unrule else f"--review {a.review}"
    flag = flag if a.gate_rule or a.gate_unrule or a.review else f"--sins {a.sins}"
    try:
        with git_deadline(common.HOOK_GIT_SECONDS):
            planning = str(marker["planning_dir"])
            if a.review and (code := _review(a, marker, planning, repo)):
                return code
            if a.sins and (code := _sins(a, marker, planning, repo)):
                return code
            if a.gate_rule:
                return _rule(a, marker, main, repo)
            return _unrule(a, marker) if a.gate_unrule else 0
    except GitDeadlineError:
        print(f"{flag}: {timed_out()}; nothing was recorded.")
        return 2


def _bound(value: object) -> dict[str, int]:
    """Return a ledger: {phase or round: bound} and `<phase>#checks`."""
    return {k: v for k, v in (as_dict(value) or {}).items() if isinstance(v, int)}


def _ledger(a: RouteArgs, old: Mapping[str, object], planning: str) -> dict[str, int]:
    """Return the decision ledger the marker and the registry entry record.

    The decision ledger (decision_check.py) binds a phase whose index did not exist
    when the phase was first activated: an index written before the check keeps its
    old format.
    """
    ledger = _bound(old.get("ledger"))
    # A route ended (its marker deleted) and begun again: its sessions' registry
    # entries keep it.
    kept: dict[str, int] = {}
    for f in REGISTRY.glob("*.json"):
        entry = load_json(f)
        if entry.get("planning_dir") == planning:
            for phase, bound in _bound(entry.get("ledger")).items():
                kept[phase] = kept.get(phase, False) or bound
    for phase, bound in kept.items():
        _ = ledger.setdefault(phase, bound)
    index = pathlib.Path(planning) / "decisions" / f"phase{a.phase}" / "00-index.md"
    if a.phase not in ledger:
        # so does a review round's own index (`phase<P>/<round>/00-index.md`); a round
        # written later is bound, absent from the ledger
        for r in sorted(index.parent.glob("*/00-index.md")):
            ledger[f"{a.phase}/{r.parent.name}"] = False
        # the checks the phase is bound under: one added later never holds an index
        # written before it
        ledger[f"{a.phase}#checks"] = LEDGER_CHECKS
    _ = ledger.setdefault(a.phase, not index.exists())
    return ledger


def _print_guards(marker: Mapping[str, object], repo_arg: str | None) -> list[str]:
    """Print the push holds the marker turns on; return the CI's foreign runners."""
    if "ci_harness" in marker:
        harness = marker["ci_harness"]
        print(
            f"CI harness {harness}: push_guard.py also holds every push until a gate "
            f"log with `harness={harness}` passed on that commit (`--ci-harness none` "
            "clears it)"
        )
    if "sins" in marker:
        print(
            "sins on: push_guard.py also holds every push until a seven-sins verdict "
            "covers it (references/sins/lead.md; `--sins off` clears it)"
        )
    if "review" in marker:
        print(REVIEW_ON)
    import push_guard  # only --activate needs it: the hook runs on every tool call

    for r in push_guard.rulings(marker) or ():
        effect = {
            "skip": f"the plans leave {r.arg} out and quote it; push_guard.py reads "
            "no skip",
            "final": f"a push to main also needs a gate log with harness={r.arg} on "
            "that commit",
            "ungated": f"a push to a branch matching {r.arg or 'any name'} — never "
            "main or the default branch — needs no gate log; CI is its gate",
        }[r.kind]
        print(f'gate ruling {r.label}: {effect} — "{r.quote}"')
    unanswered = "ci_harness" not in marker and "ci_none" not in marker
    foreign = foreign_runners(repo_arg) if unanswered and repo_arg else []
    if foreign:
        print(
            f"CI runs on {', '.join(foreign)}, which this host is not: the local full "
            "gate never runs what it tests. Activate again with --ci-harness <label> "
            "(each push then needs that suite's gate log, run where it can run: "
            "execution.md) or --ci-harness none when the local gate covers it (F90)"
        )
    return foreign


def _route(item: object) -> PreviousRoute | None:
    """Return item as a pointer to a route, or None without a str marker and dir."""
    d = as_dict(item) or {}
    marker, planning, run = d.get("marker"), d.get("planning_dir"), d.get("run")
    if not isinstance(marker, str) or not isinstance(planning, str):
        return None
    return {
        "marker": marker,
        "planning_dir": planning,
        "run": run if isinstance(run, str) else None,
    }


def _previous(
    old: Mapping[str, object], planning: str, run: str, *, upgraded: bool
) -> list[PreviousRoute]:
    """Return the routes the session left, newest first, for its new entry.

    The old entry joins them when it is another route or another run of this one (a
    route ended and begun again in the session), except a run-less entry of this route
    whose marker this activation upgraded: that entry is the live run.
    """
    items: list[object] = as_list(old.get("previous")) or []
    ptr = _route(old)
    if ptr is not None and not (
        ptr["run"] is None and ptr["planning_dir"] == planning and upgraded
    ):
        items = [ptr, *items]
    # the route being registered is no earlier route: A, B, A lists B only
    seen: set[tuple[str, str | None]] = {(planning, run)}
    kept: list[PreviousRoute] = []
    for r in map(_route, items):
        if r is None or (key := (r["planning_dir"], r["run"])) in seen:
            continue
        seen.add(key)
        kept.append(r)
    return kept[:PREVIOUS_MAX]


def _register(
    session: str,
    path: pathlib.Path,
    planning: str,
    ledger: dict[str, int],
    marker: Mapping[str, object],
) -> None:
    """Register this session's entry in REGISTRY."""
    REGISTRY.mkdir(parents=True, exist_ok=True)
    entry_path = REGISTRY / f"{session}.json"
    old = load_json(entry_path)
    # When this session last read the skill's files: a re-activation is no re-read.
    seen = old.get("skill_seen", old.get("activated", time.time()))
    run = str(marker["run"])
    entry: RegistryEntry = {
        "marker": str(path),
        "planning_dir": planning,
        "activated": time.time(),
        "ledger": ledger,
        "run": run,
        "args": [str(a) for a in as_list(marker["args"]) or []],
        "previous": _previous(
            old, planning, run, upgraded=marker.get("run_upgraded") is True
        ),
    }
    entry["skill_seen"] = seen if isinstance(seen, int | float) else time.time()
    # ...nor are the skill files' digests that check last compared
    digests = as_dict(old.get("skill_digests"))
    texts = {k: v for k, v in (digests or {}).items() if isinstance(v, str)}
    if digests is not None and len(texts) == len(digests):
        entry["skill_digests"] = texts
    write_atomic(entry_path, json.dumps(entry) + "\n")
    print(f"hooks registered for session {session}")


def _print_other_routes(session: str, path: pathlib.Path) -> None:
    """Print each other route on this account, with when its lead was last active.

    One whose lead was last active over RECENT_S ago is only counted: every marker a
    route left listed by name buried the live ones (R6).
    """
    # Activity = the newest write to any registered lead's transcript for that route; a
    # route restarted in a new session has two registry entries.
    latest: dict[str, float] = {}
    for sid, e in routes(session):
        if e["marker"] == str(path):
            continue
        seen = [p.stat().st_mtime for p in session_transcripts(sid)]
        seen = seen or [pathlib.Path(e["marker"]).stat().st_mtime]
        latest[e["planning_dir"]] = max(*seen, latest.get(e["planning_dir"], 0))
    now = time.time()
    older = [now - t for t in latest.values() if now - t > RECENT_S]
    for planning_dir, t in latest.items():
        if now - t <= RECENT_S:
            print(
                f"other route on this account: {planning_dir} (lead last active "
                f"{ago(now - t)} ago) — it shares the weekly and second-model quota"
            )
    if older:
        print(
            f"{len(older)} older route markers (oldest {ago(max(older))}) — end each "
            "from its own session with --end"
        )


def end(a: RouteArgs) -> int:
    """Retire this planning dir's route: its marker and every entry that names it.

    Every session's registry entry, not only this one's: a route restarted in a new
    session has two (R6).

    Returns:
        The exit code: 2 outside a repository, else 0.
    """
    planning = str(pathlib.Path(a.planning_dir).resolve())
    path = marker_path(pathlib.Path(a.repo or a.planning_dir).resolve(), planning)
    if path is None:
        print(f"--end: {a.repo or a.planning_dir} is not inside a git repository")
        return 2
    removed: list[pathlib.Path] = []
    for f in sorted(REGISTRY.glob("*.json")):
        if load_json(f).get("marker") == str(path):
            f.unlink(missing_ok=True)
            removed.append(f)
    if path.exists():
        path.unlink()
        removed.insert(0, path)
    for f in removed:
        print(f"removed {f}")
    if not removed:
        print(f"--end: no route marker or registry entry for {planning}")
    return 0


def new_run() -> str:
    """Return a new run id: the UTC time, sortable across zones, and 16 hex digits."""
    return time.strftime("%Y%m%dT%H%M%S", time.gmtime()) + "-" + secrets.token_hex(8)


def _old_marker(path: pathlib.Path) -> dict[str, object]:
    """Return the marker this activation replaces, or {} when there is none.

    A file missing or unreadable is read once more after ABSENT_RETRY_S: on drvfs an
    os.replace'd file looks briefly missing, and taking it for absent would mint a
    second run for a live route. A file that does not parse is no marker, at once.
    """
    try:
        try:
            return as_dict(parse_json(path.read_text())) or {}
        except OSError:
            time.sleep(ABSENT_RETRY_S)
            return as_dict(parse_json(path.read_text())) or {}
    except (OSError, ValueError):
        return {}


def _identity(old: Mapping[str, object], marker: dict[str, object]) -> None:
    """Keep the old marker's run id in marker, or mint one.

    A marker without one (an older version's, or the legacy per-repository marker) is
    an upgrade: the new id carries `run_upgraded`, which every later activation keeps,
    because readers treat the route's run-less entries as this run while it is set.
    """
    run = old.get("run")
    if isinstance(run, str) and run:
        marker["run"] = run
        if old.get("run_upgraded") is True:
            marker["run_upgraded"] = True
        return
    marker["run"] = new_run()
    if old:
        marker["run_upgraded"] = True


def activate(a: RouteArgs, main: str) -> int:
    """Record this round's arguments where the hooks and push_guard.py find them.

    Returns:
        The exit code: 2 outside a repository, 1 with no session to register or a CI
        runner this host is not, else 0.
    """
    # Absolute paths, so the hook resolves them from any working directory.
    planning = str(pathlib.Path(a.planning_dir).resolve())
    repo = pathlib.Path(a.repo or a.planning_dir).resolve()
    path = marker_path(repo, planning)
    if path is None:
        print(f"--activate: {a.repo or a.planning_dir} is not inside a git repository")
        return 2
    # A route activated before markers were per planning dir moves to its own.
    legacy = path.with_name(MARKER)
    old = _old_marker(path)
    if not old and load_json(legacy).get("planning_dir") == planning:
        old = load_json(legacy)
        legacy.unlink()
    prev = route_args(old) if old.get("args") else None
    same_phase = prev is not None and prev.phase == a.phase
    args = _marker_args(a, prev, planning, main)
    marker: dict[str, object] = {
        "args": args,
        "planning_dir": planning,
        "activated": time.time(),
    }
    _kept_fields(a, old, marker, same_phase=same_phase)
    if code := _gate_ruling(a, marker, args[4], repo):
        return code
    _identity(old, marker)
    ledger = _ledger(a, old, planning)
    marker["ledger"] = ledger
    write_atomic(path, json.dumps(marker) + "\n")
    print(f"route active: {path}")
    import push_guard  # only --activate needs it: the hook runs on every tool call

    install = [planning, "--phase", a.phase, "--repo", str(repo), "--install-pre-push"]
    print(push_guard.install_hook(repo, shlex.join(["python3", str(SCRIPT), *install])))
    foreign = _print_guards(marker, a.repo or (prev.repo if prev else None))
    session = os.environ.get("CLAUDE_CODE_SESSION_ID")
    if not session:
        print(
            "--activate: CLAUDE_CODE_SESSION_ID is unset, so no session is registered "
            "and the state hook stays silent; push_guard.py is active"
        )
        return 1
    _register(session, path, planning, ledger, marker)
    # The hooks read the transcript and let a call through on a shape they cannot
    # find: said here, a format change is a line at activation rather than gates
    # silently off.
    if line := checked(shape_line, session):
        print(line)
    _print_other_routes(session, path)
    return 1 if foreign else 0
