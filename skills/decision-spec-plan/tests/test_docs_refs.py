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


if __name__ == "__main__":
    _ = unittest.main()
