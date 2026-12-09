# SPDX-License-Identifier: MIT
"""The references and agent files state what the scripts do.

Each test reads a shipped text and checks the phrases that name the current behaviour
are there and the superseded ones are gone.
"""

import unittest

import support
from support import PLUGIN
from test_docs import flat, role_rules

AGENTS = ("dsp-deep.md", "dsp-mechanical.md")
# the agents' and every prompt's line against any command the user must approve
NO_APPROVAL = (
    "Run no command that makes the user approve anything — no `git push`, even to a "
    "throwaway or loopback remote, and no outward act; probe by config reads and "
    "static walks."
)
# the wait rule names the one loop and when it ends, and copies none
WAIT_ANCHORS = (
    "`scripts/dsp_route/jobs.py`",
    "an `exit=` line",
    "a `stalled=` line newer than the wait's start",
    "the job's end",
)
# a returned group's further work goes to a fresh agent; an answer or a resume continues
CARRIED_ANCHORS = (
    "a next task, a ruling to apply, a fix round, a gate of another head",
    "the rest of a cut-off return",
)
CARRIED_OLD = "A message that hands you a further group gets one reply"
# a fix's commits are covered by a seat's `delta=` stamp; the verdict lists no fixes
STAMP_DIRS = ("references", "scripts", "agents")
# failure-modes keeps its history row of the old stamp
STAMP_HISTORY = "references/failure-modes.md"
# execution.md: the hook opens and counts the rounds, the user answers past the cap
EXECUTION_ROUNDS = (
    "`delta=`",
    "`fixreg-r<k>.md`",
    "`--review more --quote",
    "`--review rethink --quote",
    "turns the push hold on",
    "From round 3",
    "a message counts as a new round",
)
ROUNDS_OLD = (
    "Three rounds at most, then the user: waive, one more, or rethink the change."
)
# execution.md: how the lead waits on its gates, briefs its groups and runs its lanes
LEAD_RUNS = (
    "returned `exec-` agent",
    "once a group of that kind has finished",
    "`running=`",
    "`kill <pid>`",
    "never a brief that points to another",
    "cross-session message",
    "a build dir per lane",
    "cheap full-gate steps",
    "after both owning sections return",
    "one message per ruling",
    "`git restore --worktree",
    "ends with `TaskStop`",
    "load and memory",
)
LEAD_RUNS_OLD = (
    "one shared output dir",
    "Tell the user the ETA the hook answers each `exec-` dispatch with",
)
# prompts.md: the paragraph for a prompt no brief covers
UNBRIEFED = "A prompt no brief covers"
# execution.md: what the user asks and grants, what the lead rules, push_guard's lines
OUTWARD_LEAD_IN = "**Outward actions are the user's.**"
LEAD_ASKS = (
    "unless the user's own words granted it",
    "`--grant`",
    "`--grant-drop G<n>`",
    ": granted <ids>`",
    "no grant: ask the user first (execution.md)`",
    "`push`, `force-push` and `tag-push`",
    "`--grant budget <F>M`",
    "`standing`",
    "stop asking",
    "never licenses `--end`",
    "the user's call",
    "no turn ends or waits while work the route can do remains",
    "outward ask last in the turn",
    "re-activate the route",
    "an `exec-` group in a lane worktree",
)
LEAD_ASKS_OLD = (
    "**Outward actions are the user's, each time.**",
    "asks nothing new until its spend passes 125%",
)
# glossary.md's budget entry names the grant's ceiling
GLOSSARY_BUDGET = ("budget grant", "`standing`")
# the reader capacity figure, built so this file is no hit of its own
READER_FIGURE = "4" + ",000"
READER_HOME = "references/tasks.md"
# the briefs name the group digest, doc tasks and the pushed commit
BRIEF_ANCHORS = {
    "references/tasks.md": ("`git diff --numstat`",),
    "references/briefs/group-brief.md": ("group digest", "`pushed=<SHA>`"),
    "references/briefs/plan-brief.md": ("Group digest", "`[doc]`"),
    "references/worked-example.md": ("digest",),
}


def closing_block(text: str) -> str:
    """prompts.md's closing lines: the quote after their heading, `> ` stripped."""
    lines = text.split("\n")
    start = next(
        i for i, ln in enumerate(lines) if ln.startswith("Every prompt ends with")
    )
    block: list[str] = []
    for ln in lines[start + 2 :]:
        if not ln.strip():
            break
        block.append(ln.removeprefix(">").strip())
    return " ".join(block)


class ReferenceTexts(support.Sandbox):
    """Checks of the references and agent files against the scripts."""

    def test_agents_wait_on_the_one_loop(self) -> None:
        """AC-P14-4-30: the agent files name the one wait loop and copy none."""
        for name in AGENTS:
            text = (PLUGIN / "agents" / name).read_text(encoding="utf-8")
            self.ok(f"{name}: no loop copied", "until grep" not in text)
            missing = [a for a in WAIT_ANCHORS if a not in flat(text)]
            self.ok(f"{name}: the wait rule names the loop", not missing, missing)

    def test_agents_run_nothing_the_user_approves(self) -> None:
        """AC-P14-4-31: agents and every prompt run nothing the user must approve."""
        for name in AGENTS:
            text = flat((PLUGIN / "agents" / name).read_text(encoding="utf-8"))
            self.ok(f"{name}: the no-approval line", NO_APPROVAL in text)
        prompts = (PLUGIN / "references/prompts.md").read_text(encoding="utf-8")
        block = flat(closing_block(prompts))
        self.ok(
            "prompts.md closing lines: the no-approval line",
            NO_APPROVAL in block,
            block,
        )

    def test_carried_group_rule_keyed_on_state(self) -> None:
        """AC-P14-4-32: further work after a done return is keyed on state, not text."""
        for name in AGENTS:
            text = flat((PLUGIN / "agents" / name).read_text(encoding="utf-8"))
            self.ok(f"{name}: the text-keyed rule is gone", CARRIED_OLD not in text)
            missing = [a for a in CARRIED_ANCHORS if a not in text]
            self.ok(f"{name}: the state-keyed rule", not missing, missing)
        deep = role_rules(PLUGIN / "agents/dsp-deep.md")
        mech = role_rules(PLUGIN / "agents/dsp-mechanical.md")
        self.ok("both agent files carry one rule text", deep != "" and deep == mech)

    def test_no_after_stamp_left(self) -> None:
        """AC-P14-4-14: no reference, script or agent file names the `after=` stamp."""
        files = [
            p
            for d in STAMP_DIRS
            for p in sorted((PLUGIN / d).rglob("*"))
            if p.suffix in (".md", ".py")
            and p.relative_to(PLUGIN).as_posix() != STAMP_HISTORY
        ]
        hits = [
            f"{p.relative_to(PLUGIN).as_posix()}:{i}"
            for p in files
            for i, ln in enumerate(p.read_text(encoding="utf-8").split("\n"), 1)
            if "after=" in ln
        ]
        print(f"{len(files)} files scanned, {len(hits)} after= hits", *hits, sep="\n")  # noqa: T201
        self.ok("files scanned", len(files) > 0)
        self.ok("no after= stamp left", not hits, hits)

    def test_review_texts_name_delta_and_the_cap(self) -> None:
        """The lead's texts name the delta stamp, the round cap and its answers."""
        refs = PLUGIN / "references"
        execution = flat((refs / "execution.md").read_text(encoding="utf-8"))
        missing = [a for a in EXECUTION_ROUNDS if a not in execution]
        self.ok("execution.md names the rounds and the stamp", not missing, missing)
        self.ok("execution.md: the prose cap is gone", ROUNDS_OLD not in execution)
        prompts = (refs / "prompts.md").read_text(encoding="utf-8")
        at = prompts.find("\n## §8b")
        end = prompts.find("\n## ", at + 1)
        check = flat(prompts[at:end]) if at >= 0 else ""
        for said in ("`delta=<from>..<to>`", "the user's bar"):
            self.ok(f"prompts.md §8b names {said}", said in check, check)
        costs = flat((refs / "costs.md").read_text(encoding="utf-8"))
        self.ok("costs.md prices a sins fix round", "sins fix round" in costs)

    def test_lead_runs_and_briefs(self) -> None:
        """The lead's gate waits, standing brief and lane lines are in place."""
        refs = PLUGIN / "references"
        execution = flat((refs / "execution.md").read_text(encoding="utf-8"))
        for said in LEAD_RUNS:
            self.ok(f"execution.md names {said!r}", said in execution)
        for old in LEAD_RUNS_OLD:
            self.ok(f"execution.md drops {old!r}", old not in execution)
        prompts = (refs / "prompts.md").read_text(encoding="utf-8")
        at = prompts.find(UNBRIEFED)
        para = flat(prompts[at : prompts.find("\n\n", at)]) if at >= 0 else ""
        for said in ("`GROUP-BRIEF-p<P>.md`", "a ruling's date"):
            self.ok(f"prompts.md's unbriefed paragraph names {said!r}", said in para)
        lens = "every lens and scope the user names"
        self.ok(f"prompts.md names {lens!r}", lens in flat(prompts))

    def test_lead_asks_only_what_is_the_users(self) -> None:
        """Outward steps are asked unless granted; the lead rules every other call."""
        refs = PLUGIN / "references"
        execution = flat((refs / "execution.md").read_text(encoding="utf-8"))
        self.ok("execution.md's outward lead-in", OUTWARD_LEAD_IN in execution)
        for said in LEAD_ASKS:
            self.ok(f"execution.md names {said!r}", said in execution)
        for old in LEAD_ASKS_OLD:
            self.ok(f"execution.md drops {old!r}", old not in execution)
        glossary = (refs / "glossary.md").read_text(encoding="utf-8")
        at = glossary.find("- **Budget hold**")
        end = glossary.find("\n- ", at + 1)
        block = flat(glossary[at:end]) if at >= 0 else ""
        for said in GLOSSARY_BUDGET:
            self.ok(f"glossary.md's budget hold names {said!r}", said in block, block)

    def test_reader_figure_has_one_home(self) -> None:
        """AC-P14-4-22: the reader capacity figure is written once, in tasks.md."""
        files = [
            p
            for p in sorted(PLUGIN.rglob("*"))
            if p.is_file()
            and p.relative_to(PLUGIN).parts[0] != "tests"
            and "__pycache__" not in p.parts
        ]
        hits = [
            f"{p.relative_to(PLUGIN).as_posix()}:{i}"
            for p in files
            for i, ln in enumerate(p.read_text(encoding="utf-8").split("\n"), 1)
            for _ in range(ln.count(READER_FIGURE))
        ]
        head = f"{len(files)} files scanned, {len(hits)} hits of {READER_FIGURE}"
        print(head, *hits, sep="\n")  # noqa: T201
        self.ok("files scanned", len(files) > 0)
        self.ok("exactly one hit", len(hits) == 1, hits)
        self.ok(
            f"the hit is in {READER_HOME}",
            hits[:1] != [] and hits[0].startswith(f"{READER_HOME}:"),
            hits,
        )

    def test_briefs_name_the_digest(self) -> None:
        """The briefs name the group digest, doc tasks and the pushed commit."""
        from plan_lint import DIGEST_MAX

        for rel, anchors in BRIEF_ANCHORS.items():
            text = flat((PLUGIN / rel).read_text(encoding="utf-8"))
            missing = [a for a in anchors if a not in text]
            self.ok(f"{rel} names its anchors", not missing, missing)
        brief = (PLUGIN / "references/briefs/plan-brief.md").read_text(encoding="utf-8")
        row = next(
            (ln for ln in brief.split("\n") if ln.startswith("| Group digest")), ""
        )
        self.ok(
            f"the Group digest row states plan_lint's {DIGEST_MAX} lines",
            f"{DIGEST_MAX} lines" in row,
            row,
        )


if __name__ == "__main__":
    _ = unittest.main()
