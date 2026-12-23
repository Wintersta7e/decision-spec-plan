# SPDX-License-Identifier: MIT
"""--activate: record a round's arguments where the hooks and push_guard.py see them."""

import fnmatch
import glob
import json
import os
import pathlib
import re
import secrets
import shlex
import sys
import time
from collections.abc import Mapping
from typing import TYPE_CHECKING, Literal, NamedTuple, cast

if TYPE_CHECKING:
    from . import grants

from . import common
from .common import (
    LEDGER_CHECKS,
    MARKER,
    REGISTRY,
    SCRIPT,
    GitDeadlineError,
    PreviousRoute,
    RegistryEntry,
    RouteArgs,
    StrPath,
    as_dict,
    as_list,
    checked,
    default_branch,
    exclusive,
    git_deadline,
    load_json,
    marker_lock,
    marker_path,
    route_args,
    routes,
    timed_out,
    update_marker,
    write_atomic,
)
from .transcript import (
    Source,
    answer_form_line,
    epoch,
    now,
    shape_line,
    user_sources,
)

RUNNER = re.compile(r"\b(?:windows|macos)-(?:latest|\d[\w.-]*)\b")
# How many routes a session left its entry keeps: the way back to a route that
# recorded no event.
PREVIOUS_MAX = 8
# The skill a route end names, which is also its plugin's name.
UPKEEP_SKILL = "project-upkeep"
# "0" in the --end environment turns that line off; any other value leaves it on.
UPKEEP_OFF = "DSP_UPKEEP"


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
    # the user's rulings on checks and their grants last until --end (execution.md)
    for field, name in (("gate_rulings", "gate rulings"), ("grants", "grants")):
        if isinstance(kept := old.get(field), list):
            marker[field] = list(cast("list[object]", kept))
        elif field in old:
            print(
                f"{name} could not be read and were dropped: record each again from "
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


def _quoted(quote: str, session: str) -> list[Source]:
    """Return the user's words in the lead's current turn that are exactly quote.

    The quote is the whole prompt they typed or the whole answer they selected, never
    part of one: "skip lint" cut from "don't skip lint", or a line of a question that
    offers it, would record the opposite of their words. A prompt that ends in `?` is a
    question, never a ruling. Whitespace runs count as one space; case
    counts.
    """
    want = _whole(quote)
    return [
        s
        for s in user_sources(session)
        if want and want == (said := _whole(s.text)) and not said.endswith("?")
    ]


def _said(quote: str, session: str) -> str | None:
    """Return when the user last said quote in the lead's current turn (_quoted)."""
    found = _quoted(quote, session)
    return found[-1].at if found else None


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


BACKED = (
    '{flag}: each of the user\'s answers "{quote}" this turn already backs a recorded '
    "round-cap answer, and one answer backs one; nothing was recorded."
)
UNTIMED = (
    '{flag}: the user\'s answer "{quote}" carries no time, so it cannot be told '
    "from an answer already used; nothing was recorded."
)
CAP_ANSWERS = ("--review more", "--review rethink")  # flags that buy review rounds


def _backed(places: tuple[str, StrPath]) -> set[str]:
    """Return the `at`s of the user's words backing a round-cap answer of the cycle."""
    from . import rounds

    planning, repo = places
    cyc = rounds.cycle(repo, planning)
    return rounds.backed(rounds.load(planning), cyc) if cyc is not None else set()


def _off(
    flag: str, a: RouteArgs, places: tuple[str, StrPath], *, out: bool
) -> tuple[str, str] | None:
    """Return how flag ends an asked review and the words' `at`, or None, saying why.

    The review's push is out (no words), or the user waived it in their own words
    (`--quote`): an answer counts only past grants.unanswered, as for a grant, and
    only when it backs no round-cap answer of the cycle yet; words with no time back
    no more or rethink, since nothing tells whether they were used. Why: the host
    submits a timed-out question's preselected option as an answer the user never
    gave, and one answer quoted twice bought two rounds.
    """
    from . import grants

    if out:
        return "its push is out", ""
    session = os.environ.get("CLAUDE_CODE_SESSION_ID")
    if a.quote and not session:
        print(
            f"{flag}: CLAUDE_CODE_SESSION_ID is unset, so the user's words cannot be "
            "read; nothing was recorded."
        )
        return None
    found = _quoted(a.quote, session) if a.quote and session else []
    noes: list[str] = []
    given: list[str] = []
    for s in found:
        no = grants.unanswered(s.result, s.answers) if s.kind == "answer" else None
        if no:
            noes.append(no)
        else:
            given.append(s.at)
    if given:
        used = _backed(places)
        if flag in CAP_ANSWERS:
            used.add("")  # words with no time cannot be told from used ones
        if fresh := [at for at in given if at not in used]:
            return f'waived: "{a.quote}"', fresh[0]
        print((BACKED if any(given) else UNTIMED).format(flag=flag, quote=a.quote))
        return None
    if noes:
        print(
            f"{flag}: the answer is no word of the user's: {noes[0]}; nothing changed."
        )
        return None
    print(QUOTE_MISSING.format(flag=flag))
    return None


Answer = Literal["more", "rethink", "waive"]  # the user's answers to the round cap
Answered = tuple[Answer, str, str]  # an answer, its quote, the `at` of the user's words


def _review(
    a: RouteArgs,
    marker: dict[str, object],
    places: tuple[str, StrPath],
    answers: list[Answered],
) -> int:
    """Turn the asked review on or off as `--review` says; 2 when refused.

    on needs no proof, it only adds a hold; a marker that has one keeps its own. more
    and rethink answer the review-round cap: the quote is checked as off's is, and
    the answer goes to answers, written by the caller once the marker is; the
    marker's review stays as it was. An off the user's words ended is a waive there.
    """
    planning, repo = places
    if a.review == "on":
        reviews = pathlib.Path(planning, "reviews").glob("*-verdict.md")
        prior = sorted(p.name for p in reviews)
        review = {"at": now(), "prior": prior, "by": "user"}
        _ = marker.setdefault("review", review)
        return 0
    if a.review in {"more", "rethink"}:
        if (off := _off(f"--review {a.review}", a, places, out=False)) is None:
            return 2
        kind: Answer = "more" if a.review == "more" else "rethink"
        answers.append((kind, str(a.quote), off[1]))
        print(f'review {a.review}: "{a.quote}"')
        return 0
    if a.review != "off" or "review" not in marker:
        return 0
    prior = (as_dict(marker["review"]) or {}).get("prior")
    off = _off("--review off", a, places, out=_push_out(planning, prior, repo))
    if off is None:
        return 2
    del marker["review"]
    how, source = off
    if a.quote and source:
        answers.append(("waive", a.quote, source))
    print(f"review off: {how}")
    return 0


def _sins(
    a: RouteArgs,
    marker: dict[str, object],
    places: tuple[str, StrPath],
    answers: list[Answered],
) -> int:
    """Turn the seven-sins review on or off as `--sins` says; 2 when off is refused.

    on records the verdicts already there as sins_prior; a marker that has the sins
    keeps its own. off is _review's rule with sins_prior (absent: none) as prior, a
    waive in answers when the user's words ended it.
    """
    planning, repo = places
    if a.sins == "on":
        if "sins" not in marker:
            reviews = pathlib.Path(planning, "reviews").glob("*-verdict.md")
            marker["sins_prior"] = sorted(p.name for p in reviews)
            marker["sins"] = "on"
        return 0
    if a.sins != "off" or "sins" not in marker:
        return 0
    prior = marker.get("sins_prior")
    off = _off("--sins off", a, places, out=_push_out(planning, prior, repo))
    if off is None:
        return 2
    del marker["sins"]
    _ = marker.pop("sins_prior", None)
    how, source = off
    if a.quote and source:
        answers.append(("waive", a.quote, source))
    print(f"sins off: {how}")
    return 0


def _gate_ruling(
    a: RouteArgs,
    marker: dict[str, object],
    main: str,
    repo: StrPath,
    answers: list[Answered],
) -> int:
    """Record the gate ruling or review switch the arguments name; 2 when refused.

    It runs before the marker is written, so a refusal leaves the old one as it was,
    and its git runs under the hooks' deadline: a hung git refuses, never records.
    The round cap's answers go to answers, for the caller to write after the marker.
    """
    if not (a.gate_rule or a.gate_unrule or a.review or a.sins):
        return 0
    flag = "--gate-rule" if a.gate_rule else "--gate-unrule"
    flag = flag if a.gate_rule or a.gate_unrule else f"--review {a.review}"
    flag = flag if a.gate_rule or a.gate_unrule or a.review else f"--sins {a.sins}"
    try:
        with git_deadline(common.HOOK_GIT_SECONDS):
            planning = str(marker["planning_dir"])
            places = (planning, repo)
            if a.review and (code := _review(a, marker, places, answers)):
                return code
            if a.sins and (code := _sins(a, marker, places, answers)):
                return code
            if a.gate_rule:
                return _rule(a, marker, main, repo)
            return _unrule(a, marker) if a.gate_unrule else 0
    except GitDeadlineError:
        print(f"{flag}: {timed_out()}; nothing was recorded.")
        return 2


# The tail of a refusal by rules 2-5 or R: the question grants.ask_text builds.
GRANT_ASK = (
    " Ask the user this one question as the last paragraph of your message, or as an "
    'AskUserQuestion with the options Yes and No: "{question}", then run this --grant '
    "again with --quote set to their whole reply."
)
# The tail of a rule-1 refusal whose quote reads as a reply (grants.reply_shaped).
REPLY_HINT = " Pass the user's whole reply; the question is read from the transcript."
# what the user pasted or quoted is no word of theirs
PASTED = re.compile(r"<pasted_content\b.*?(?:</pasted_content>|\Z)", re.DOTALL)
RULE_1 = "rule 1: the quote is not the user's record or whole sentences of it"


def _own_text(text: str) -> str:
    """Return text less what the user pasted or quoted: pasted spans, `>` lines."""
    lines = PASTED.sub("", text).splitlines()
    return "\n".join(s for s in lines if not s.lstrip().startswith(">"))


def _logged_sources(path: pathlib.Path, since: float) -> list[Source]:
    """Return the route's logged prompts since `since`, each one its session's record.

    A row of the route's asks log counts only through a prompt of the same text in
    the transcript of the session it names, said since then too. Why: the log is a
    plain file an agent's Bash can append to; the transcript is the user's record.
    """
    try:
        lines = common.asks_log(path).read_text().splitlines()
    except OSError:
        return []
    typed: dict[str, list[Source]] = {}
    found: list[Source] = []
    for line in lines:
        try:
            row = as_dict(common.parse_json(line)) or {}
        except ValueError:
            continue
        at, session, text = row.get("at"), row.get("session"), row.get("text")
        if (
            row.get("route") != str(path)
            or not isinstance(at, (int, float))
            or at < since
            or not isinstance(session, str)
            or not isinstance(text, str)
        ):
            continue
        if session not in typed:
            every = user_sources(session, whole=True)
            typed[session] = [s for s in every if s.kind == "prompt"]
        found += [
            s
            for s in typed[session]
            if _whole(s.text) == _whole(text) and (epoch(s.at) or 0) >= since
        ]
    return found


def _grant_sources(
    path: pathlib.Path, m: Mapping[str, object], session: str, *, whole: bool = False
) -> list[Source]:
    """Return the user's words a grant may quote, in their order of trust.

    The route's logged prompts (_logged_sources), then the current turn's prompts
    (whole: every turn's), then its answers; none said before the run began
    (`run_at`).
    """
    run_at = m.get("run_at")
    since = float(run_at) if isinstance(run_at, (int, float)) else time.time()
    turn = user_sources(session, whole=whole)
    sources = [
        *_logged_sources(path, since),
        *(s for s in turn if s.kind == "prompt"),
        *(s for s in turn if s.kind == "answer"),
    ]
    return [s for s in sources if (epoch(s.at) or 0) >= since]


def _match(
    scope: "grants.Scope", quote: str, sources: list[Source], where: "GrantPlace"
) -> tuple[Source | None, str, str | None]:
    """Return the first source quote grants scope from, why none does, its question.

    The quote is a source or a run of its whole sentences (rule 1), then every rule
    of grants.check_quote holds on that whole source; an answer counts only past
    grants.unanswered (rule 4 pairs a budget figure as any target). When rule 3 or 4
    refuses a source bound to the lead's text (Source.asked), the reply rule
    (grants.check_reply) may grant it instead, the question returned; its refusal is
    reported when the source is shaped as a reply, else the rules'.
    """
    from . import grants

    why = ""
    for s in sources:
        text = _own_text(s.text)
        error = grants.check_quote(
            scope,
            quote,
            text,
            main=where.main,
            default=where.default,
            repos=where.repos,
        )
        if error and error.startswith("rule 1:"):
            continue
        asked = None
        if s.kind == "answer" and (no := grants.unanswered(s.result, s.answers)):
            error = f"the answer is no word of the user's: {no}"
        elif error and re.match(r"rule [34]:", error) and s.asked:
            reply = grants.check_reply(
                scope,
                quote,
                text,
                s.asked,
                main=where.main,
                default=where.default,
                repos=where.repos,
                about=s.about,
                others=s.others,
            )
            if reply is None:
                error, asked = None, grants.question(s.asked)
            elif not reply.startswith("rule R: not a reply"):
                error = reply
        if not error:
            return s, "", asked
        why = why or error
    return None, why or RULE_1, None


class GrantPlace(NamedTuple):
    """Where an outward grant reaches: its repos and remote, the protected branches."""

    repos: list[str]
    remote: str | None
    main: str
    default: str


def _grant_place(scope: "grants.Scope", repo: StrPath, main: str) -> "GrantPlace | str":
    """Return the repos and remote scope reaches, or why it names none.

    The remote is the one named, else the repository's only one; repos are git's
    own push URLs for it (common.push_urls), canonical. An http-write reaches its
    target's host. Run under the hooks' git deadline.
    """
    from . import grants

    if scope.kind == "budget":
        return GrantPlace([], None, main, main)
    default = default_branch(repo)
    if "http-write" in scope.verbs:
        host = grants.canonical(f"https://{(scope.target or '').removeprefix('@')}")
        if host is None:
            return "the target names no host"
        return GrantPlace([host.partition("/")[0]], None, main, default)
    remote = scope.remote
    if remote is None:
        code, out = common.git(repo, "remote")
        names = out.split()
        if code or len(names) != 1:
            return f"rule 4: name the remote (the repository has {len(names)})"
        remote = names[0]
    urls = common.push_urls(repo, remote, os.environ) or []
    repos = [grants.canonical(u) for u in urls]
    if not urls or None in repos:
        return f"rule 4: a push URL of {remote} names no repository a grant can cover"
    return GrantPlace(sorted({r for r in repos if r}), remote, main, default)


def _grant_entries(  # noqa: PLR0913 — the scope, its place, and the words that grant it
    scope: "grants.Scope",
    where: GrantPlace,
    quote: str,
    said: Source,
    session: str,
    *,
    asked: str | None = None,
) -> list[dict[str, object]]:
    """Return the marker entries a grant adds: the budget's one, or one per pair.

    A pair is a verb and a target (grants.pairs): each is checked and dropped on its
    own. asked is the lead's question a reply granted it by (`asked_question`, a report
    only: grant_stands never reads it), None for the user's own words.
    """
    from . import grants

    told = {
        "quote": quote,
        "source": said.kind,
        "said": said.at,
        "session": session,
        "asked_question": asked,
        "at": now(),
        "dropped": None,
        "replaced_by": None,
    }
    if scope.kind == "budget":
        figure = scope.target or ""
        standing = figure == "standing"
        ceiling = None if standing else float(figure[:-1])
        budget = {"ceiling": ceiling, "standing": standing, "basis": None}
        return [{"kind": "budget", **budget, **told}]
    entries: list[dict[str, object]] = []
    for verb, target in grants.pairs(scope):
        ref = target[1:] if verb in grants.REF_VERBS else None
        item = None if verb in grants.REF_VERBS else target or None
        if verb == "api-write":
            item = target[1:].lstrip("/")
        elif verb == "http-write":
            item = "/" + target[1:].partition("/")[2]
        entries.append(
            {
                "kind": "outward",
                "verb": verb,
                "repos": where.repos,
                "remote": where.remote,
                "ref": ref,
                "item": item,
                "class": bool(grants.GLOB.search(ref or item or "")),
                **told,
            }
        )
    return entries


def _identity_key(g: Mapping[str, object]) -> tuple[object, ...]:
    """Return a grant's identity: a new grant with a live one's replaces it."""
    if g.get("kind") == "budget":
        return ("budget",)
    repos = as_list(g.get("repos")) or []
    return (
        "outward",
        g.get("verb"),
        sorted(map(str, repos)),
        g.get("ref"),
        g.get("item"),
    )


def _add_grants(
    marker: dict[str, object], entries: list[dict[str, object]]
) -> list[tuple[str, list[str]]]:
    """Append entries to marker's grants under new ids: (id, the ids it replaces).

    An id is one past the highest the marker holds, so none is ever reused; a live
    grant with a new one's identity (_identity_key) gets `replaced_by`.
    """
    every = as_list(marker.get("grants")) or []
    old = [cast("dict[str, object]", g) for g in every if isinstance(g, dict)]
    ids = [
        int(i[1:])
        for g in old
        if isinstance(i := g.get("id"), str) and re.fullmatch(r"G\d+", i)
    ]
    n = max(ids, default=0)
    added: list[tuple[str, list[str]]] = []
    for e in entries:
        n += 1
        new: dict[str, object] = {"id": f"G{n}", **e}
        replaced = [
            g
            for g in old
            if g.get("dropped") is None
            and g.get("replaced_by") is None
            and _identity_key(g) == _identity_key(new)
        ]
        for g in replaced:
            g["replaced_by"] = new["id"]
        every.append(new)
        old.append(new)
        added.append((f"G{n}", [str(g.get("id")) for g in replaced]))
    marker["grants"] = every
    return added


def _grant(a: RouteArgs, m: dict[str, object], repo: StrPath, session: str) -> int:
    """Record in m the grant `--grant` names from the user's own words; 2 refused.

    The quote must be one of the user's words this run (_grant_sources) and grant
    exactly the scope (grants.check_quote); the scope's remote resolves to git's own
    push URLs. Refused, nothing is written: the marker's change returns first; a
    refusal by rules 2-5 or R ends with the one question to ask (GRANT_ASK), a rule-1
    refusal of a reply-shaped quote with REPLY_HINT. Each recorded line names the
    question a reply answered and an `mr-*` grant's command forms (_form).
    """
    from . import grants

    kind, text = a.grant or ("", "")
    flag = f"--grant {kind} {text}"
    if not session:
        print(
            f"{flag}: CLAUDE_CODE_SESSION_ID is unset, so the user's words cannot be "
            "read; nothing was recorded."
        )
        return 2
    scope = grants.parse_scope(kind, text)
    if isinstance(scope, str):
        # the grammar, never a guess at what the scope meant
        print(f"{flag}: {scope}; nothing was recorded.\n{grants.SCOPE_GRAMMAR}")
        return 2
    try:
        with git_deadline(common.HOOK_GIT_SECONDS):
            where = _grant_place(scope, repo, route_args(m).main or "main")
            path = marker_path(repo, str(m["planning_dir"]))
    except GitDeadlineError:
        print(f"{flag}: {timed_out()}; nothing was recorded.")
        return 2
    if isinstance(where, str) or path is None:
        print(f"{flag}: {where}; nothing was recorded.")
        return 2
    quote = a.quote or ""
    said, why, asked = _match(scope, quote, _grant_sources(path, m, session), where)
    if said is None:
        ask = ""
        if re.match(r"rule (?:[2-5]|R):", why):
            ask = GRANT_ASK.format(question=grants.ask_text(scope))
        elif why.startswith("rule 1:") and grants.reply_shaped(quote):
            ask = REPLY_HINT
        print(f"{flag}: refused, {why}; nothing was recorded.{ask}")
        return 2
    added = _add_grants(
        m, _grant_entries(scope, where, quote, said, session, asked=asked)
    )
    on = ", ".join(where.repos)
    answering = f' answering "{asked}"' if asked else ""
    for (gid, replaced), (verb, target) in zip(added, grants.pairs(scope), strict=True):
        what = f"budget {target}" if kind == "budget" else f"{verb}{target} on {on}"
        tail = f" (replaces {', '.join(replaced)})" if replaced else ""
        print(
            f'grant recorded: {gid} {what} — "{quote}"{answering}'
            f"{_form(verb, target)}{tail}"
        )
    return 0


def _form(verb: str, target: str) -> str:
    """Return which command forms an `mr-*` grant covers, after `; `; else ""."""
    if not verb.startswith("mr-"):
        return ""
    if target.startswith("!"):
        return f"; covers the number and URL forms of {target} only"
    return f"; covers the branch form and the bare form on {target[1:]} only"


def _grant_drop(a: RouteArgs, m: dict[str, object]) -> int:
    """Mark dropped the live grant `--grant-drop` names; 2 when none live has it."""
    from . import grants

    gid = a.grant_drop or ""
    found = [g for g in grants.live(m) if g.get("id") == gid]
    if not found:
        print(f"--grant-drop {gid}: no live grant has that id")
        return 2
    for g in found:
        g["dropped"] = now()
    print(f"grant dropped: {gid}")
    return 0


def _grants(a: RouteArgs, marker: dict[str, object], repo: StrPath) -> int:
    """Record the grant `--grant` names, or drop `--grant-drop`'s; 2 refused."""
    if a.grant:
        return _grant(a, marker, repo, os.environ.get("CLAUDE_CODE_SESSION_ID") or "")
    return _grant_drop(a, marker) if a.grant_drop else 0


def _scope_texts(g: Mapping[str, object]) -> list[str]:
    """Return the `--grant outward` scopes an outward grant's fields could come from.

    grants.scope_text, with the remote and without it: a scope that named none
    resolved the repository's only remote, and rule 4 asks a named remote to be in the
    quote.
    """
    from . import grants

    bare, remote = grants.scope_text(g), g.get("remote")
    if bare is None:
        return []
    return [bare, f"{remote}:{bare}"] if isinstance(remote, str) and remote else [bare]


def grant_stands(
    g: Mapping[str, object],
    marker: Mapping[str, object],
    path: pathlib.Path,
    cwd: StrPath,
) -> bool:
    """Return whether an outward grant in the marker still stands on the user's words.

    The marker is a plain file, so a grant in it may never have passed `--grant`. Its
    checks run again here on the grant's own record: its session is one the registry
    holds for this marker (a lead of the route); among `--grant`'s own sources
    (_grant_sources, every turn of that session, none before `run_at`) the one said
    at its `said` grants its quote the scope (_match); and that scope yields exactly
    the grant's fields (_grant_entries). Any of these missing: it does not stand.
    Not caught: a user record forged in the transcript file itself, and a dropped
    grant written back by hand with its own quote.
    """
    from . import grants

    a = route_args(marker)
    repo = pathlib.Path(a.repo or a.planning_dir or cwd).resolve()
    session, quote = str(g.get("session") or ""), str(g.get("quote") or "")
    if session not in {sid for sid, e in routes() if e.get("marker") == str(path)}:
        return False
    sources = [
        s
        for s in _grant_sources(path, marker, session, whole=True)
        if s.at == g.get("said")
    ]
    keys = ("kind", "verb", "repos", "remote", "ref", "class")
    verb = str(g.get("verb"))
    item = g.get("item")
    # a PR item compares as `!<n>` on both sides, however an older grant stored it
    item = grants.mr_item(verb, item) if isinstance(item, str) else item
    for text in _scope_texts(g) if sources else ():
        scope = grants.parse_scope("outward", text)
        if isinstance(scope, str):
            continue
        where = _grant_place(scope, repo, a.main or "main")
        if isinstance(where, str):
            continue
        said, _, _ = _match(scope, quote, sources, where)
        built = _grant_entries(scope, where, quote, said, session) if said else []
        if any(
            all(e.get(k) == g.get(k) for k in keys) and e.get("item") == item
            for e in built
        ):
            return True
    return False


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


def _allow_rules(home: pathlib.Path, repo: pathlib.Path) -> list[str]:
    """Return the allow rules for the skill's own scripts that no settings file holds.

    One `Bash(python3 <script> *)` per script with a `__main__` entry, derived so a new
    script needs no list kept by hand; the user's, the project's and the local settings
    are only read.
    """
    held: set[object] = set()
    for f in (
        home / ".claude/settings.json",
        repo / ".claude/settings.json",
        repo / ".claude/settings.local.json",
    ):
        allow = as_list((as_dict(load_json(f).get("permissions")) or {}).get("allow"))
        held.update(allow or [])
    return [
        rule
        for script in sorted(SCRIPT.parent.glob("*.py"))
        if (rule := f"Bash(python3 {script} *)") not in held
        and 'if __name__ == "__main__":' in script.read_text(encoding="utf-8")
    ]


def _print_allow_rules(repo: pathlib.Path) -> None:
    """Print the skill's allow rules the user's settings lack, under one line."""
    if rules := _allow_rules(pathlib.Path.home(), repo):
        print(
            "these allow rules let the skill's own scripts run unprompted — add them "
            "to your settings:"
        )
        for rule in rules:
            print(rule)


def _upkeep_installed(home: pathlib.Path, toplevel: pathlib.Path) -> bool:
    """Whether a source finds the upkeep skill and its plugin key is not disabled.

    The sources are a skills-directory copy (the user's or the repository's) and an
    installed-plugin record whose install path exists. A key is disabled when the last
    settings file holding it in `enabledPlugins` says false: the user's, then the
    project's, then the local one. Nothing of that plugin is imported; unreadable JSON
    finds nothing.
    """
    skill = pathlib.Path(".claude/skills", UPKEEP_SKILL, "SKILL.md")
    keys: list[str] = []
    if any((d / skill).is_file() for d in (home, toplevel)):
        keys.append(f"{UPKEEP_SKILL}@skills-dir")
    record = load_json(home / ".claude/plugins/installed_plugins.json")
    for key, installs in (as_dict(record.get("plugins")) or {}).items():
        paths = [(as_dict(i) or {}).get("installPath") for i in as_list(installs) or []]
        if key.startswith(f"{UPKEEP_SKILL}@") and any(
            isinstance(p, str) and pathlib.Path(p).is_dir() for p in paths
        ):
            keys.append(key)
    scopes = [
        as_dict(load_json(f).get("enabledPlugins")) or {}
        for f in (
            home / ".claude/settings.json",
            toplevel / ".claude/settings.json",
            toplevel / ".claude/settings.local.json",
        )
    ]
    return any(
        next((s[k] for s in reversed(scopes) if k in s), True) is not False
        for k in keys
    )


def _print_upkeep_line(a: RouteArgs) -> None:
    """Print the one line that names the upkeep skill, unless the switch is off."""
    if os.environ.get(UPKEEP_OFF) == "0":
        return
    start = pathlib.Path(a.repo or a.planning_dir).resolve()
    rc, top = common.git(start, "rev-parse", "--show-toplevel")
    toplevel = pathlib.Path(top) if rc == 0 and top else start
    switch = f"({UPKEEP_OFF}=0 in settings env turns this line off)"
    if _upkeep_installed(pathlib.Path.home(), toplevel):
        print(
            f"upkeep: the route has ended — run the {UPKEEP_SKILL} skill on {toplevel}"
            f" now {switch}"
        )
    else:
        print(f"upkeep: no {UPKEEP_SKILL} skill installed, nothing to run {switch}")


def end(a: RouteArgs) -> int:
    """Retire this planning dir's route: its marker and every entry that names it.

    Every session's registry entry, not only this one's: a route restarted in a new
    session has two (R6), and the files the hooks kept beside each entry
    (`<session>.*`). When the marker itself went, one last line names the upkeep
    skill, or says none is installed.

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
            for own in REGISTRY.glob(f"{glob.escape(f.stem)}.*"):
                own.unlink(missing_ok=True)
    with exclusive(marker_lock(path)):
        if path.exists():
            path.unlink()
            removed.insert(0, path)
    for f in removed:
        print(f"removed {f}")
    # only the marker's own removal ends a route: a stale registry entry is no end
    if path in removed:
        _print_upkeep_line(a)
    if not removed:
        print(f"--end: no route marker or registry entry for {planning}")
    return 0


def new_run() -> str:
    """Return a new run id: the UTC time, sortable across zones, and 16 hex digits."""
    return time.strftime("%Y%m%dT%H%M%S", time.gmtime()) + "-" + secrets.token_hex(8)


def _identity(old: Mapping[str, object], marker: dict[str, object]) -> None:
    """Keep the old marker's run id in marker, or mint one.

    A marker without one (an older version's, or the legacy per-repository marker) is
    an upgrade: the new id carries `run_upgraded`, which every later activation keeps,
    because readers treat the route's run-less entries as this run while it is set.
    `run_at`, when the run began, goes with it: words said before it grant nothing. A
    kept run without one starts it now, which only narrows that window.
    """
    run, run_at = old.get("run"), old.get("run_at")
    if isinstance(run, str) and run:
        marker["run"] = run
        known = isinstance(run_at, (int, float)) and not isinstance(run_at, bool)
        marker["run_at"] = run_at if known else time.time()
        if old.get("run_upgraded") is True:
            marker["run_upgraded"] = True
        return
    marker["run"] = new_run()
    marker["run_at"] = time.time()
    if old:
        marker["run_upgraded"] = True


def _add_answers(repo: StrPath, planning: str, answers: list[Answered]) -> int:
    """Record the round cap's answers in repo's cycle, outside the marker's lock.

    2 when words another run recorded since _off read the file already back one:
    two runs at once each saw them free.
    """
    if not answers:
        return 0
    from . import rounds

    code = 0
    if (cyc := rounds.cycle(repo, planning)) is not None:
        for kind, quote, source in answers:
            if not rounds.add_answer(planning, cyc, kind, quote, source):
                print(BACKED.format(flag="--quote", quote=quote))
                code = 2
    return code


def activate(a: RouteArgs, main: str) -> int:
    """Record this round's arguments where the hooks and push_guard.py find them.

    Returns:
        The exit code: 2 outside a repository or when a round-cap answer's words
        already back one, 1 with no session to register or a CI runner this host is
        not, else 0.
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
    prev: RouteArgs | None = None
    marker: dict[str, object] = {}
    ledger: dict[str, int] = {}
    answers: list[Answered] = []

    def change(m: dict[str, object]) -> int:
        """Rebuild the marker m from the old one it holds; _gate_ruling's refusal."""
        nonlocal prev, ledger
        answers.clear()
        old = dict(m)
        if not old and load_json(legacy).get("planning_dir") == planning:
            old = load_json(legacy)
            legacy.unlink()
        prev = route_args(old) if old.get("args") else None
        same_phase = prev is not None and prev.phase == a.phase
        args = _marker_args(a, prev, planning, main)
        marker.update(args=args, planning_dir=planning, activated=time.time())
        _kept_fields(a, old, marker, same_phase=same_phase)
        if code := _gate_ruling(a, marker, args[4], repo, answers):
            return code
        _identity(old, marker)
        if code := _grants(a, marker, repo):
            return code
        ledger = _ledger(a, old, planning)
        marker["ledger"] = ledger
        m.clear()
        m.update(marker)
        return 0

    if code := update_marker(path, change, create=True):
        return code
    # the round cap's answers, under their own file's lock once the marker's is let go
    taken = _add_answers(repo, planning, answers)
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
    if line := checked(answer_form_line, session):
        print(line)
    _print_allow_rules(repo)
    return taken or (1 if foreign else 0)
