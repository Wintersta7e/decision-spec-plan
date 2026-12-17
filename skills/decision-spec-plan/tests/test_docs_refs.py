# SPDX-License-Identifier: MIT
"""The references and agent files state what the scripts do.

Each test reads a shipped text and checks the phrases that name the current behaviour
are there and the superseded ones are gone.
"""

import re
import unittest
from typing import ClassVar

import support
from support import PLUGIN, SCRIPTS
from test_docs import REPO, flat, in_checkout, role_rules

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
# gates.md's push gate: the delta stamps, the near-host push, `-C`, what the Bash hook
# reads of a runner and a program body
GATES_PUSH = (
    "`delta=` stamps",
    "a near-host push skips the gate proof, never the review",
    "`git -C <dir> push`",
    "`RUNNER_READS`",
    "`'pu'+'sh'`",
    "`@(push)`",
    *("a directory change the guard cannot read", '`read D < f; cd "$D"`'),
    "a relative program or a relative `PATH` entry",
    "a command git runs from its config",
)
GATES_PUSH_OLD = "a push is checked only as a command of its own"
# gates.md's Hooks rows, each found by a phrase of its hold cell: what its hold cell
# and its limit cell name
GATES_ROWS = (
    (
        "A Stage 5 wave's dispatches wait",
        ("budget grant", "`standing`", "claim verifier"),
        (),
    ),
    (
        "While a route is active, an outward action asks the user",
        ("the user's own words",),
        (
            *("builds its command in a variable runs", "`spawns.py`", "`invoke.run`"),
            *("port forward", "`-K` config", "literal loopback head"),
            *("top-level `name=$N`", "GNU `sed`'s `e` command", "denylist"),
            *("unmeasured wording", "a grant pass is no `allow`"),
            *("`Host` aliases compare as written", "counts passes"),
            *("`wslinfo --networking-mode`", "network share", "`--max-redirs`"),
            *("forged", "written back by hand", "`python3 -I <file>`"),
        ),
    ),
    (
        "4th review round",
        ("`--review more`", "`--review rethink`"),
        (
            *("`reviews/p<P>-push<n>`", "renamed seat", "moves no tracking ref"),
            *("stem `?`", "clarifying question", "claim verifier"),
            "never for its meaning",
        ),
    ),
    (
        "`stalled=`",
        ("`DSP_GATE_STALL_MIN`",),
        (
            *("more often than every", "reads as silence", "next doubling"),
            *("orphans", "truncates the log"),
        ),
    ),
    ("lead's own writes", (), ("piped into a shell",)),
    (
        "planned on moved",
        (),
        ("a semantic conflict in a file outside the route's files",),
    ),
)
GATES_OLD = (
    "an interpreter body that starts a process — runs",
    "every 9 minutes",
    "`zsh -c`",
    "`dash -c`",
)
# failure-modes.md: the rows added on top of the highest id before them, each a title
MODES_BEFORE = 113
MODES_NEW = (
    "Unbounded pre-push review rounds",
    "Reader slices sized by a guessed figure",
    "A hung gate nobody waited on",
    "The lead idling while its own job runs",
)
# rule cells the merged code made false: what each now holds and what it no longer says
MODES_RULES = (
    ("F46", "the hook names a message to a returned `exec-` agent", None),
    ("F63", "the ceiling of the user's budget grant", "lists every other route"),
    ("F74", "the ceiling of the user's budget grant", None),
    ("F76", "under 12 KB of current state", "40 KB"),
    ("F81", "the user's own words granted", None),
    ("F113", "`delta=` stamp", "three rounds at most, then the user"),
    ("F100", "DSP_GATE_SLOTS", "a few gate slots"),
)
# README's claims, each bullet found by its opening words: what it names now
README_BULLETS = (
    ("No push without", ("Four exceptions", "near host", "over http(s)")),
    ("No spend past", ("the ceiling of your budget grant", "else past 125%")),
    ("No outward action", ("granted", "builds its command in a variable")),
)
README_OLD = ("Three exceptions", "past 125% of it, it asks again")
# README's hook table rows, each found by its first cell: what it names now
README_ROWS = (
    ("| `push_guard.py --pre-push` |", ("a push over http(s) to a near host",)),
    ("| `route_state.py --hook` |", ("granted", "a 4th pre-push review round")),
)
# INSTALL.md spells the scripts dir --activate prints so
INSTALL_SCRIPTS = "<home>/.claude/skills/decision-spec-plan/scripts"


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


def section(text: str, heading: str) -> str:
    """The body of a `## <heading>` section, up to the next `## ` heading."""
    start = text.find(f"## {heading}\n")
    if start < 0:
        return ""
    end = text.find("\n## ", start + 1)
    return text[start : end if end >= 0 else len(text)]


def hook_rows(text: str) -> list[tuple[str, str]]:
    """gates.md's Hooks table: each body row's hold and limit cells, blanks folded."""
    lines = section(text, "Hooks on the lead and its agents").splitlines()
    rows = [ln for ln in lines if ln.startswith("| ")][1:]
    cells = [[flat(c) for c in re.split(r"(?<!\\)\|", r)[1:-1]] for r in rows]
    return [(c[0], c[1]) for c in cells if len(c) > 1]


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
            and not any(
                part == "__pycache__"
                or (part.startswith(".") and part.endswith("_cache"))
                for part in p.relative_to(PLUGIN).parts
            )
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

    def test_gates_states_what_ships(self) -> None:
        """AC-P14-4-33: gates.md states the push gate, the round cap and the holds."""
        text = (PLUGIN / "references/gates.md").read_text(encoding="utf-8")
        push = flat(section(text, "The push gate"))
        for said in GATES_PUSH:
            with self.subTest(row="push gate", anchor=said):
                self.ok(f"the push gate names {said!r}", said in push)
        self.ok("the push gate's old rule is gone", GATES_PUSH_OLD not in push)
        rows = hook_rows(text)
        print(f"{len(rows)} hook rows read")  # noqa: T201
        self.ok("hook rows read", len(rows) > 0)
        for key, holds, limits in GATES_ROWS:
            found = [r for r in rows if key in r[0]]
            self.ok(f"one row holds {key!r}", len(found) == 1, found)
            hold, limit = found[0] if len(found) == 1 else ("", "")
            for cell, anchors in ((hold, holds), (limit, limits)):
                for said in anchors:
                    with self.subTest(row=key, anchor=said):
                        self.ok(f"{key!r} row names {said!r}", said in cell)
        for old in GATES_OLD:
            self.ok(f"gates.md drops {old!r}", old not in flat(text))

    def test_failure_modes_numbered_once(self) -> None:
        """failure-modes.md numbers each row once and its rule cells state the code.

        F101 was never written, so the ids are not one contiguous run: each id is
        unique and the highest is the last before plus the rows added.
        """
        text = (PLUGIN / "references/failure-modes.md").read_text(encoding="utf-8")
        rows = [ln for ln in text.splitlines() if re.match(r"\| F\d+ \|", ln)]
        cells = {
            c[0]: c
            for c in ([flat(x) for x in re.split(r"(?<!\\)\|", r)[1:-1]] for r in rows)
        }
        ids = [int(r.split(" | ")[0].removeprefix("| F")) for r in rows]
        print(f"{len(rows)} failure-mode rows read")  # noqa: T201
        self.ok("rows read", len(rows) > 0)
        self.ok("every id once", len(set(ids)) == len(ids), sorted(ids))
        top = MODES_BEFORE + len(MODES_NEW)
        self.ok(f"the highest id is F{top}", max(ids, default=0) == top, max(ids))
        self.ok("no unnumbered row", "F‹" not in text)  # noqa: RUF001
        titles = [c[1] for c in cells.values() if len(c) > 1]
        for title in MODES_NEW:
            self.ok(f"a row is titled {title!r}", title in titles)
        for rid, held, gone in MODES_RULES:
            rule = cells.get(rid, ["", "", "", ""])[-1]
            with self.subTest(row=rid):
                self.ok(f"{rid}'s rule holds {held!r}", held in rule, rule)
                if gone:
                    self.ok(f"{rid}'s rule lacks {gone!r}", gone not in rule, rule)

    @in_checkout
    def test_readme_claims_match_the_build(self) -> None:
        """AC-P14-4-37: README's push, spend and outward claims and its hook rows."""
        readme = (REPO / "README.md").read_text(encoding="utf-8")
        bullets = flat(readme).split("- **")
        for start, anchors in README_BULLETS:
            bullet = next((b for b in bullets if b.startswith(start)), "")
            for said in anchors:
                with self.subTest(bullet=start, anchor=said):
                    self.ok(
                        f"README's {start!r} names {said!r}", said in bullet, bullet
                    )
        for old in README_OLD:
            self.ok(f"README drops {old!r}", old not in flat(readme))
        lines = readme.splitlines()
        for start, anchors in README_ROWS:
            found = [ln for ln in lines if ln.startswith(start)]
            self.ok(f"one row {start!r}", len(found) == 1, found)
            row = found[0] if found else ""
            for said in anchors:
                with self.subTest(row=start, anchor=said):
                    self.ok(f"README's row {start!r} names {said!r}", said in row, row)


class GrantsAndWait(support.Sandbox):
    """AC-P15-3-20: the published grant text names the reply rule and its limits."""

    @in_checkout
    def test_grant_text(self) -> None:
        """gates.md, README.md and user-questions.md name the yes to one question."""
        refs = PLUGIN / "references"
        gates = flat((refs / "gates.md").read_text(encoding="utf-8"))
        for said in ("one yes/no question", "`!<n>`", "`@<branch>`"):
            self.ok(f"gates.md names {said!r}", said in gates)
        readme = flat((REPO / "README.md").read_text(encoding="utf-8"))
        bullet = next(
            (b for b in readme.split("- **") if b.startswith("No outward action")), ""
        )
        said = "a plain yes to the lead's one question"
        self.ok(f"README's outward bullet names {said!r}", said in bullet, bullet)
        asks = flat((refs / "user-questions.md").read_text(encoding="utf-8"))
        said = "the message's one `?` sentence"
        self.ok(f"user-questions.md names {said!r}", said in asks)

    def test_wait_paragraph(self) -> None:
        """WAIT_LINE's paragraph follows the gate wait and precedes "stop asking"."""
        from dsp_route.holds import WAIT_LINE

        m = re.search(r'"([^"]+)"\)\.$', WAIT_LINE)
        title = m[1] if m else ""
        self.ok("WAIT_LINE names its paragraph", bool(title), WAIT_LINE)
        text = (PLUGIN / "references/execution.md").read_text(encoding="utf-8")
        paras = text.split("\n\n")
        at = [i for i, p in enumerate(paras) if p.startswith(f"**{title}.**")]
        self.ok(f"one paragraph opens {title!r}", len(at) == 1, at)
        i = at[0] if len(at) == 1 else 0
        gate_wait = "never stop it on the line alone"
        self.ok("it follows the gate wait", gate_wait in flat(paras[i - 1]))
        stop = [k for k, p in enumerate(paras) if '"stop asking"' in p]
        self.ok('"stop asking" follows it', len(stop) == 1 and stop[0] > i, stop)
        moved = "no turn ends or waits while work the route can do remains"
        self.ok("the moved sentence is in it", moved in flat(paras[i]), paras[i])


class InstallTexts(support.Route):
    """INSTALL.md names the allow lines `--activate` prints."""

    activate: ClassVar[bool] = False

    @in_checkout
    def test_install_names_the_allow_lines(self) -> None:
        """AC-P14-4-36: each printed allow line is in INSTALL.md, as many as printed."""
        r = self.activate_route()
        printed = [
            ln.replace(str(SCRIPTS), INSTALL_SCRIPTS)
            for ln in r.out.splitlines()
            if ln.startswith("Bash(python3 ")
        ]
        print(f"{len(printed)} allow lines printed")  # noqa: T201
        self.ok("allow lines printed", len(printed) > 0, r.out)
        install = (REPO / "INSTALL.md").read_text(encoding="utf-8")
        listed = [
            ln.strip()
            for ln in install.splitlines()
            if ln.strip().startswith("Bash(python3 ")
        ]
        missing = [ln for ln in printed if ln not in listed]
        self.ok("INSTALL.md lists each printed line", not missing, missing)
        self.ok(
            "INSTALL.md lists as many as printed",
            len(listed) == len(printed),
            listed,
        )


if __name__ == "__main__":
    _ = unittest.main()
