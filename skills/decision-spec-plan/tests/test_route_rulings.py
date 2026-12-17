# SPDX-License-Identifier: MIT
"""An `exec-` agent's commit held for a ruling: only an entry that names the agent.

A rulings file the agent shares only by plan id or by its dispatch holds its commit
for an unread entry naming its group, plan id, lane, repository or all lanes; its own
lane's file, and a file with no entry headings, hold on any change.
"""

import shutil
import unittest
from typing import TYPE_CHECKING

from typing_extensions import override

import support
from support import ev, jline, ts

if TYPE_CHECKING:
    from pathlib import Path

HELD = "deny:re-read .*{}"
OTHER = "## R1 — p1-07: rename the flag\n\nOnly p1-07 renames it.\n"


class ScopedRulings(support.Route):
    """AC-P14-4-25: a ruling for another lane does not hold this agent's commit."""

    @override
    @classmethod
    def setUpClass(cls) -> None:
        """Begin the lead's transcript and create the subagents dir."""
        super().setUpClass()
        _ = cls.write(cls.LEAD, support.human(-3600) + "\n")
        cls.SUB: Path = cls.HOME / ".claude/projects/p/s1/subagents"
        cls.SUB.mkdir(parents=True)

    @override
    def setUp(self) -> None:
        """Start each test with no rulings file and no agent."""
        for f in (self.P / "lanes").glob("*-rulings.md"):
            f.unlink()
        shutil.rmtree(self.SUB)
        self.SUB.mkdir()

    def agent(self, agent: str, name: str, dispatch: str) -> None:
        """An agent named name, dispatched with the text dispatch."""
        _ = self.write(
            self.SUB / f"agent-{agent}.meta.json",
            f'{{"name":"{name}","agentType":"dsp-deep"}}\n',
        )
        first = {
            "type": "user",
            "timestamp": ts(-60),
            "message": {"role": "user", "content": dispatch},
        }
        _ = self.write(self.SUB / f"agent-{agent}.jsonl", jline(first) + "\n")

    def commit(self, agent: str) -> str:
        """The agent's PreToolUse of a commit."""
        return ev(
            "PreToolUse",
            "s1",
            f'"agent_id":"{agent}","tool_name":"Bash",'
            '"tool_input":{"command":"git commit -m x"},'
            f'"transcript_path":"{self.LEAD}"',
        )

    def rulings(self, name: str, text: str) -> str:
        """The lanes file name written with text, changed after any read; its name."""
        f = self.P / "lanes" / name
        _ = self.write(f, text)
        self.touch(f, 120)
        return name

    def test_plan_id_file(self) -> None:
        """A file shared by plan id holds only for an entry naming the agent."""
        self.agent(
            "z1", "exec-p1-03-c", "Read your brief first: /w/dispatch-p1-03-c.md"
        )
        wide = "p1-03-wide-rulings.md"
        _ = self.rulings(wide, "# p1 rulings\n\n" + OTHER)
        _ = self.hook("silent", self.commit("z1"))
        for said in ("p1-03", "p1-03-c", self.R.name, "All lanes"):
            text = OTHER + f"\n## R2 — keep the flag\n\n{said}: keep it.\n"
            _ = self.rulings(wide, text)
            _ = self.hook(HELD.format(wide), self.commit("z1"))
        # an entry the agent has seen in a tool result counts as read
        _ = self.rulings(wide, OTHER + "\n## R2 — p1-03: keep the flag\n")
        seen = {
            "type": "user",
            "timestamp": ts(30),
            "message": {
                "role": "user",
                "content": [
                    {
                        "type": "tool_result",
                        "tool_use_id": "g1",
                        "content": [
                            {"type": "text", "text": "4:## R2 — p1-03: keep the flag"}
                        ],
                    }
                ],
            },
        }
        self.append(self.SUB / "agent-z1.jsonl", jline(seen))
        _ = self.hook("silent", self.commit("z1"))

    def test_own_lane_file(self) -> None:
        """The lane's own file holds on any change, whichever lane its entry names."""
        self.agent("z2", "exec-p1-03-c", "Go.")
        name = self.rulings("p1-03-c-rulings.md", OTHER)
        _ = self.hook(HELD.format(name), self.commit("z2"))

    def test_non_tri_commit(self) -> None:
        """AC-P15-2-30: a commit given to an in-text function holds as a commit does."""
        self.agent("z5", "exec-p1-03-c", "Go.")
        name = self.rulings("p1-03-c-rulings.md", OTHER)
        plain = self.commit("z5")
        _ = self.hook(HELD.format(name), plain)
        wrapped = plain.replace("git commit -m x", "f() { :; }; f git commit -m x")
        self.ok("the call is in the event", wrapped != plain, wrapped)
        _ = self.hook(HELD.format(name), wrapped)

    def test_dispatch_file(self) -> None:
        """A file the dispatch names holds only for an entry naming the agent."""
        self.agent("z3", "exec-p1-03-c", "Rulings: lanes/p1-09-x-rulings.md")
        name = self.rulings("p1-09-x-rulings.md", OTHER)
        _ = self.hook("silent", self.commit("z3"))
        _ = self.rulings(name, OTHER + "\n### R2 — p1-03 keeps the flag\n")
        _ = self.hook(HELD.format(name), self.commit("z3"))

    def test_no_entry_headings(self) -> None:
        """A shared file with no entry headings holds on any change."""
        self.agent("z4", "exec-p1-03-c", "Go.")
        name = self.rulings("p1-03-wide-rulings.md", "R1 wide\n")
        _ = self.hook(HELD.format(name), self.commit("z4"))


if __name__ == "__main__":
    _ = unittest.main()
