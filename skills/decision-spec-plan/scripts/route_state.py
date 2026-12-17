#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""One screen of a decision-spec-plan round's state, for the lead's in-flight block.

Reports, never rules. Expected files come from the round's own indexes: the decision
index's `D<n>` rows and the plan index's plan ids; one not written yet is listed as
pending. For each file that exists it flags the ends a lead must not misread (F38):
empty, an unpaired code fence, written in the last two minutes. With --repo it also
reads git: each lane checkpoint's `Final SHA:` line, whether the main branch contains it
(by ancestry, or by patch for a rebased lane), and a lane branch that moved past a
merged checkpoint (F41); each lane not merged gets a line with its commits since the
main branch, the gate log at its SHA, their trailers and what its worktree left
uncommitted — the check of a group's return (F80). A lane is any `lanes/*-checkpoint.md`
but another phase's `p<Q>-…`. Every gate log's last `exit=` line is reported; a log
without one is still running or was piped. A HANDOFF.md (or SESSION-HANDOFF.md) over 12
KB and an unmerged lane's checkpoint over 35 lines are flagged (F76), and its rulings
file over 12 KB (F67). With --repo, the decision index's
`> **Base**: `<ref>` at `<sha>`` and `> **Assumes**: `<ref>` at `<sha>`` lines are
checked against the refs as of the last fetch: a base that moved, an assumed ref that
moved or merged into the base, a ref gone (F91).

Usage:
    route_state.py <planning-dir> --phase P [--repo DIR] [--main BRANCH]
        [--sections 38-48 | 38-] [--spec-dir DIR] [--all]
        [--activate [--rung S|M|L] [--ci-harness LABEL] [--sins on|off]
            [--review on|off|more|rethink]
            [--gate-rule KIND[:ARG] --quote WORDS | --gate-unrule GR<n>
             | --grant outward|budget SCOPE --quote WORDS | --grant-drop G<n>]]
    route_state.py <planning-dir> --phase P [--repo DIR] --install-pre-push
    route_state.py <planning-dir> --phase P --repo DIR --next [--group-size N]
    route_state.py <planning-dir> --phase P --repo DIR --end
    route_state.py --budget LABEL --estimate M [--agents N --tasks T] [--phase P]
        [--repo R] [--base pin|catch-up|merge]
    route_state.py --fingerprint REPO
    route_state.py --gate-only [--repo DIR] [--off]

--main defaults to the repository's default branch. --sections `38-` counts every
section from §38 on (a phase whose last section is not known yet). --all lists every
file with its size, age and last line. Exit 0 on a report, 2 when the planning dir does
not exist.

--activate also writes the arguments to <git-common-dir>/dsp-route-<id>.json, one per
planning dir, which marks the repository as running that route (push_guard.py then holds
pushes to gated commits; two routes in one repository keep separate phases, budgets and
spend, F93), and registers this session in ~/.claude/dsp-routes/<session-id>.json (the
marker keeps the route's run id across re-activations; the entry keeps that `run`, the
marker's arguments and up to 8 routes the session left), which `route_state.py --hook`
reads: after the lead's tool calls (PostToolUse, at most every
20 s) and on an agent's return as a prompt (UserPromptSubmit) it puts what changed in
the report into the lead's context, with the skill's files changed since the session
read them (F78), and after a compaction or a resume (SessionStart) the whole report and
what to re-read. Re-run with --activate at each phase and in each new lead session;
--end ends the route: it removes the marker and every session's registry entry that
names it, and prints each; when it removed the marker it then prints one `upkeep:`
line — run the project-upkeep skill on the repository, or none is installed
(DSP_UPKEEP=0 in the settings env turns it off). When the session's transcript lacks
a record shape the hooks read (Claude Code changed its format), it prints a line naming
the checks that are off: each lets every call through on a shape it cannot find.
`--ci-harness <label>` names a suite CI runs that the local full gate does not;
push_guard.py then also wants, per pushed commit, a gate log whose first 20 lines hold
`harness=<label>` (F90).

--install-pre-push writes this plugin's pre-push hook into a user-level `core.hooksPath`
directory, on the user's answer; it prints no report.

--next prints, for each lane of the plan index (at rung S with no index, of the one
plan) that can take a task group now, the Agent call to send as it stands: its name
(`exec-<plan-id>-g<k>`), the phase's group brief (`<planning-dir>/GROUP-BRIEF-p<P>.md`;
no call while it is missing or keeps an ADAPT slot), the plan, the group's tasks (from
the checkpoint's `Next task:` line, sized by the measured fit, `--group-size` at most),
the worktree, checkpoint and rulings file, and the ETA. Every other lane gets why it
takes none: merged, a plan it waits for (every open plan of an earlier wave too), an
`exec-` agent of it out (unfinished, its transcript written in the last 30 min), a red
or running gate, a green one at `Next task: none` for the integrator (F48, F102); a
green lane with a task left gets its next group's call.

--fingerprint prints one sha256 over a repository's git state: HEAD, its refs, the stash
count, `git status --porcelain=v1 --ignored -z`, its own config (the local and
worktree lists with origins, the bytes of each file they name, `config.worktree`),
the files under its `info/`, and its hooks dir's path, names and bytes
(`core.hooksPath` honoured); global and system config stay out. The lead prints it
before a hunt's first dispatch and after its last return; a different digest stops
the route for the user (prompts.md §8, F109). Exit 2 when REPO is no git repository.

--gate-only turns the push gate on by itself, with no route: the repository (default:
the current directory) gets a marker whose planning dir is `<git-common-dir>/dsp-gate`,
an entry under ~/.claude/dsp-routes/gates/ and the pre-push hook --activate installs.
No session is registered, so no other hold of the route applies: push_guard.py holds a
push Claude Code runs of a commit no gate log in `<git-common-dir>/dsp-gate/lanes/`
passed (gate.py writes them), and the hook refuses a gate log written by hand in every
session. A push from a terminal passes. --off removes the marker and the entry; the
pre-push hook stays and passes every push while no gate or route is on. Exit 2 outside
a git work tree, or when that planning dir's marker is a route's.

--budget records the route's estimate in M units (costs.md) — the lead, every review and
agent of the stages left — in <planning-dir>/route-budget.json, one budget a route
(execution.md). As a PreToolUse hook (Registration, below), it then holds the lead's
dispatch of an `exec-` agent until the phase has a budget and the user has answered
after it in the lead session that recorded it — or answered an AskUserQuestion earlier
in the turn that records it, so ask, then record, and the one answer is enough (F93); an
answer is a budget question's, or a prompt after the lead named the figure. At rung S
the first recorded figure is enough; a later record is a raise, the route's new total,
asked at every rung. The answer is kept with the record, so a new lead session of the
route asks nothing again. It holds again once the spend since the first record — the
route's leads, their agents but those naming another phase, and hook sessions — passes
125% of the latest total (F74), and holds an `exec-` agent whose name names another
phase, which that spend leaves out. A session whose transcript holds no prompt the user
typed (headless `claude -p`) has no answer to wait for, so the hold lets its own
dispatches through, never another session's, and keeps no answer: record the budget
anyway and report it at the end. While something moved under the round since its
decision index recorded it — commits the Base's upstream has that the local Base lacks,
a Base with no upstream past its SHA, an Assumes ref moved, merged or gone, as of the
last fetch — it holds the dispatch until a budget records the user's choice with
`--base`: pin and merge cover any move, catch-up the moves seen when it was recorded
(F91). Inside an `exec-` agent it tells a group past 200k tokens of context to finish
its task and return (F75), and holds a `git commit` while its own lane's rulings file
changed after the agent last read it (F59). In a session with no active route it holds a
`dsp-deep` or `dsp-mechanical` dispatch until the route is activated (F79). On a route
activated with `--rung S` it refuses the lead's dispatch of an agent whose name or
description says harvest: at S the lead harvests itself (F87). While a route is active
it asks the user before the lead's outward actions, lets a command it cannot read run
for the lead and agents alike, and refuses outward actions inside a route agent
(`references/gates.md`, F81). A lead's outward action that a live grant from the
user's own words covers exactly (`--grant`) is not asked: a line names the grant, each
use is logged, and the user's own ask rules still apply. The report lists the grants in
force with their uses. An Agent call whose effort, its own or else the lead's latest,
is not high gets a line naming it, never a hold. The lead's `npm`, `make setup`,
`./setup*` or gate.py run in the route repository's main checkout gets a line: a
task's build or setup belongs to an `exec-` group in a lane worktree. The lead's
first message to an `exec-` agent since it returned gets a line: a next task, fix
round or ruling goes to a fresh agent (F46). A resumed session no route registered,
in a repository with a route's marker, is told its planning dir and its `--activate`
command; after the lead's `--end`, its next prompt is told once that review fixes on
the route's change re-activate the route and go to an `exec-` group. It refuses a
hand-written gate log (`lanes/*gate*.log`)
to the lead and its agents alike: Write or Edit on one, `sed -i` on one,
`echo`/`printf`/heredoc text or a literal `exit=<n>` redirected into one (F97). A check
that fails lets the call through, except a safety check whose git passes the deadline:
it holds (references/gates.md). Registered for SubagentStop and TeammateIdle, it sends
an agent that ends its turn while its own
background shell or monitor runs back to wait on it, twice at most per job: nothing
wakes it when the job ends (F92). It holds the lead's `exec-` dispatch while
`decision_check.py` fails on the phase — one whose index did not exist at its first
--activate — and a `verify-` agent whose prompt is not the file
`decision_check.py --verifier` wrote. It numbers each user message to the lead and
holds an `exec-` dispatch, and sends the lead's Stop back once, until each has a line
in `<planning-dir>/asks.md`; PreCompact keeps the unlisted ones in the summary (F105).
Its Stop also goes back once when a fenced block or an inline `! cmd` span in the lead's
last message would fail pasted: a WSL stop among other lines, a prompt program followed
by its input, a `cd` or `git -C` to a missing directory or a relative one from off the
repository root, a Windows drive program in a WSL shell's block, a push to a remote
whose push URL is disabled (F107). Inside a `hunt-` agent it refuses a commit, a
`git config` write, an inline alias and an edit-tool write into the route's repository
outside the planning dir, and where bubblewrap runs it rewrites every other Bash call to
run under `bwrap` with that repository and its git common dir read-only in the kernel;
a rewrite it cannot build refuses the call. It holds the lead's `hunt-` dispatch to the
budget as an `exec-` one, with no ETA, and tells the lead when bubblewrap cannot run: a
backstop against a slip, not a sandbox, that checks spend at the dispatch and reserves
nothing (F109).

Registration: the plugin's `hooks/hooks.json` runs `route_state.py --hook` under
SessionStart matcher `compact|resume`, PostToolUse matcher `*`, UserPromptSubmit,
PreToolUse matcher `Agent|Bash|Write|Edit|MultiEdit|NotebookEdit|SendMessage`,
PreToolUse matcher `^mcp__.*create_note$` (a review note posted through an MCP tool,
held as a `gh` or `glab` review comment is), Stop, PreCompact, SubagentStop and
TeammateIdle; and `push_guard.py` under PreToolUse matcher `Bash`. Seven more run
`--hook` only when the hook shell sees `DSP_MONITOR=1`: SubagentStart,
PostToolUseFailure matcher `Agent`, PostCompact, Notification, StopFailure, SessionEnd
and PreToolUse matcher `AskUserQuestion`. They record the session's events under
`~/.claude/dsp-routes/events/` (README, Monitor tracking). Those seven print nothing.
"""

import argparse
import re
import sys
from pathlib import Path

# loaded on every path, the hook's too
from dsp_route.common import (
    RouteArgs,
    budgets,
    default_branch,
    marker_path,
    parser,
    read_marker,
)

# A --gate-rule value: a check is a gate.py harness label.
RULING = re.compile(r"(?:skip|final):[A-Za-z0-9._-]+|ungated(?::.+)?")


def install_pre_push(a: RouteArgs) -> int:
    """Write the pre-push hook into the user-level hooks directory; the exit status.

    Its line goes to stdout, a refusal's to stderr.
    """
    import push_guard  # only this mode needs it: the hook runs on every tool call

    code, line = push_guard.install_user_hook(a.repo or Path.cwd())
    print(line, file=sys.stderr if code else sys.stdout)
    return code


def usage_errors(ap: argparse.ArgumentParser, a: RouteArgs) -> None:
    """Exit 2 through ap on modes, or route settings, given where they do not apply."""
    if a.install_pre_push and (a.activate or a.end or a.next):
        ap.error("--install-pre-push takes no --activate, --end or --next")
    if a.next and (a.activate or a.end):
        ap.error("--next takes no --activate or --end")
    flags = {
        "--rung": a.rung,
        "--sins": a.sins,
        "--ci-harness": a.ci_harness,
        "--gate-rule": a.gate_rule,
        "--quote": a.quote,
        "--gate-unrule": a.gate_unrule,
        "--grant": a.grant,
        "--grant-drop": a.grant_drop,
        "--review": a.review,
    }
    if not a.next and (given := [f for f, v in flags.items() if v]) and not a.activate:
        # dropped in silence, a lead believed the route had them (live)
        ap.error(f"{', '.join(given)} take effect only with --activate")
    if a.end and a.activate:
        ap.error("--end takes no --activate")
    if a.gate_rule and a.gate_unrule:
        ap.error("--gate-rule takes no --gate-unrule")
    if a.gate_rule and not RULING.fullmatch(a.gate_rule):
        ap.error(
            f"--gate-rule {a.gate_rule}: give skip:<check>, final:<check>, ungated or "
            "ungated:<branch-glob> (a check: letters, digits, '.', '_', '-')"
        )
    if a.gate_unrule and not re.fullmatch(r"GR\d+", a.gate_unrule):
        ap.error(f"--gate-unrule {a.gate_unrule}: give a ruling's id, GR<n>")
    quote_errors(ap, a)
    grant_errors(ap, a)


def quote_errors(ap: argparse.ArgumentParser, a: RouteArgs) -> None:
    """Exit 2 through ap on --quote given to no ruling, or a ruling given none."""
    if a.gate_rule and not a.quote:
        ap.error("--gate-rule needs --quote with the user's words")
    answer = a.review in {"off", "more", "rethink"}
    if a.quote and not (a.gate_rule or a.grant or answer or a.sins == "off"):
        ap.error(
            "--quote goes with --gate-rule, --grant, --review off|more|rethink or "
            "--sins off"
        )
    if a.review in {"more", "rethink"} and not a.quote:
        ap.error(f"--review {a.review} needs --quote with the user's words")


def grant_errors(ap: argparse.ArgumentParser, a: RouteArgs) -> None:
    """Exit 2 through ap on --grant or --grant-drop given with what they exclude."""
    if a.grant:
        if a.gate_rule or a.gate_unrule or a.grant_drop:
            ap.error("--grant takes no --gate-rule, --gate-unrule or --grant-drop")
        if not a.quote:
            ap.error("--grant needs --quote with the user's words")
        if a.grant[0] not in ("outward", "budget"):
            ap.error(f"--grant {a.grant[0]}: the kind is outward or budget")
    if a.grant_drop:
        if not re.fullmatch(r"G\d+", a.grant_drop):
            ap.error(f"--grant-drop {a.grant_drop}: give a grant's id, G<n>")
        if a.quote:
            ap.error("--grant-drop takes no --quote: dropping a grant only narrows")


def own_arguments(argv: list[str]) -> int:
    """Run --gate-only, --budget or --fingerprint, which parse argv themselves."""
    if "--gate-only" in argv:
        from dsp_route.gate_only import gate_only

        return gate_only(argv)
    if "--budget" in argv:
        from dsp_route.budget import budget

        return budget(argv)
    from dsp_route.fingerprint import fingerprint_cli

    return fingerprint_cli(argv)


def grants_extra(a: RouteArgs) -> list[str]:
    """Return the plain report's grants in force, when the route's marker holds any.

    No spend: the plain report has no session to read the leads' transcripts from.
    """
    from dsp_route import grants

    base = Path(a.planning_dir)
    path = marker_path(a.repo or base, str(base.resolve())) if base.is_dir() else None
    marker = read_marker(path) if path else None
    if path is None or not marker or "grants" not in marker:
        return []
    run, found = str(marker.get("run") or ""), budgets(a.planning_dir, marker, a.phase)
    return grants.grants_line(marker, None, grants.uses(path, run), found)


def main() -> int:
    """Run the hook, the budget mode or the report (and --activate); the exit status."""
    # Each mode imports only its own modules: the hook runs on every tool call of every
    # session.
    argv = sys.argv[1:]
    if "--hook" in argv:
        from dsp_route.hook import hook

        return hook()
    if {"--gate-only", "--budget", "--fingerprint"} & set(argv):
        return own_arguments(argv)
    from dsp_route.activate import activate, end
    from dsp_route.report import report

    ap = parser(__doc__)
    a = ap.parse_args(namespace=RouteArgs())
    usage_errors(ap, a)
    if a.next:
        from dsp_route.next_groups import next_groups

        return next_groups(a)
    if a.install_pre_push or a.end:
        return install_pre_push(a) if a.install_pre_push else end(a)
    code = report(a, extra=grants_extra(a))
    if code == 0 and a.activate:
        code = activate(a, a.main or (default_branch(a.repo) if a.repo else "main"))
    return code


if __name__ == "__main__":
    sys.exit(main())
