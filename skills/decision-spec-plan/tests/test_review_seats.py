# SPDX-License-Identifier: MIT
"""The lead never resumes a pre-push review seat past its context limit.

A resumed seat re-reads its whole context each turn: past the limit the lead's
message to it is refused, and a fresh seat continues from its report.
"""

import json
import re
import unittest

import support
from support import ev, human, used

SEAT_DENY = (
    "{to} is a pre-push review seat at {k}k tokens of context, past 150k: a resumed "
    "seat re-reads all of it each turn, and resumed reviewers ran at 5.5–9× the median "
    "reviewer. Dispatch a fresh seat told to continue from its report (execution.md, "
    "failure-modes F‹pair›)."  # noqa: RUF001 — the row's number lands with the row
)
SEAT_DENY_LEN = 264  # the template's characters, placeholders included


class ReviewSeats(support.Route):
    """AC-P13-4-17: the lead's message to a review seat past 150k is refused."""

    def seat(self, name: str, tokens: int) -> None:
        """A subagent of the lead named name whose latest turn used tokens."""
        sub = self.LEAD.parent / self.LEAD.stem / "subagents"
        _ = self.write(
            sub / f"agent-{name}.jsonl", used(-10, f"r-{name}", tokens) + "\n"
        )
        _ = self.write(sub / f"agent-{name}.meta.json", json.dumps({"name": name}))

    def message(self, to: str) -> str:
        """A PreToolUse of the lead's SendMessage call to agent to."""
        return ev(
            "PreToolUse",
            "s1",
            '"tool_name":"SendMessage",'
            f'"tool_input":{{"to":"{to}","message":"go on"}},'
            f'"transcript_path":"{self.LEAD}"',
        )

    def test_seat_limit(self) -> None:
        """A seat past 150k is refused; under it, the sins, exec- and unknown pass."""
        self.ok(
            f"the deny template is {SEAT_DENY_LEN} characters",
            len(SEAT_DENY) == SEAT_DENY_LEN,
        )
        _ = self.write(self.LEAD, human(-3600) + "\n")
        for name, tokens in (
            ("hunt-state-p1-push1", 150_001),
            ("hunt-product-p1-push1", 149_999),
            ("hunt-fixreg-p1-push1-r1", 150_001),
            ("wrath-p1-push1", 300_000),
            ("exec-p1-01-g1", 300_000),
        ):
            self.seat(name, tokens)
        for to in ("hunt-state-p1-push1", "hunt-fixreg-p1-push1-r1"):
            deny = SEAT_DENY.format(to=to, k=150)
            _ = self.hook(f"deny:{re.escape(deny)}", self.message(to))
        for to in (
            "hunt-product-p1-push1",
            "wrath-p1-push1",
            "exec-p1-01-g1",
            "hunt-state-p1-push9",
        ):
            _ = self.hook("silent", self.message(to))


if __name__ == "__main__":
    _ = unittest.main()
