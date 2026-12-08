# SPDX-License-Identifier: MIT
"""plan_lint.py on unbalanced fences and the gate table.

A plan cut off inside a code fence indented under a step is unbalanced.
"""

import unittest
from typing import ClassVar
from unittest import mock

import support
from support import grep

NO_PLANS = 2  # plan_lint.py's exit code when no plan matched


class PlanLint(support.Sandbox):
    """plan_lint.py on plans written into the sandbox."""

    no_hooks: ClassVar[bool] = False

    def test_indented_unclosed_fence(self) -> None:
        """A plan cut off inside an indented code fence is unbalanced."""
        lint = self.T / "lint"
        _ = self.write(
            lint / "p4-01-cut.md",
            "**Goal:** a\n**Spec:** b\n**Depends on:** none\n## Task 1 — a\n"
            "- Produces: a\n"
            "- Consumes: none\n- [ ] Step 1: write the test\n  ```python\n"
            "  def test_a():\n"
            "      assert a() ==\n",
        )
        r = self.py("plan_lint.py", lint)
        self.ok(
            "plan_lint: an indented unclosed fence is unbalanced",
            r.code == 1 and grep(r.out, r"unbalanced fences (1)"),
            f"exit {r.code}: {r.out}",
        )

    def test_gate_table(self) -> None:
        """Each gate's minutes and where it runs; a long one never in a group.

        12.12M went on a gate that never completed.
        """
        gates = self.T / "gates"
        head = (
            "**Goal:** a\n**Spec:** b\n**Depends on:** none\n## Task 1 — a\n"
            "- Produces: a\n"
            "- Consumes: none\n- [ ] Step 1: write the test\n"
        )
        table = "## Gates\n| Gate | Command | Minutes | Runs |\n|---|---|---|---|\n"
        _ = self.write(gates / "p1-01-none.md", head)
        _ = self.write(
            gates / "p1-02-good.md",
            head + table + "| unit | `npm test` | 3 | group |\n"
            "| e2e | `npm run e2e` | ~45 min | `lead` |\n"
            "| matrix | three databases | 90 | CI |\n",
        )
        _ = self.write(
            gates / "p1-03-bad.md",
            head + table + "| e2e | `npm run e2e` | 45 | group |\n"
            "| lint | `npm run lint` | quick | group |\n"
            "| db | `make db` | 5 | laptop |\n",
        )
        r = self.py("plan_lint.py", gates)
        self.ok(
            "plan_lint: the gate table — missing, good, a long gate in a group, "
            "no minutes, "
            "no place",
            r.code == 1
            and grep(r.out, "p1-01-none.md .*no gate table")
            and grep(r.out, "p1-02-good.md .* ok$")
            and grep(r.out, "gate 'e2e' takes 45 min in a group (over 30)")
            and grep(r.out, "gate 'lint' has no minutes")
            and grep(r.out, "gate 'db' runs 'laptop', not group, lead or CI"),
            f"exit {r.code}: {r.out}",
        )
        r = self.py("plan_lint.py", gates, "--glob", "p1-03-*", "--group-minutes", "60")
        self.ok(
            "plan_lint --group-minutes: the group's own limit",
            not grep(r.out, "gate 'e2e' takes"),
            r.out,
        )

    def test_gate_lines(self) -> None:
        """AC-P13-5-11: the gate table's lines, the one finder gates() reads through."""
        import plan_lint  # the scripts are imported lazily (TID253)

        text = (
            "# Plan\n\n## Task 1\n\nWork.\n\n## Task 2\n\nWork.\n\n## Gates\n"
            "| Gate | Command | Minutes | Runs |\n|---|---|---|---|\n"
            "| full | `make check` | 18 | group |\n| e2e | `make e2e` | 40 | lead |\n"
            "\nAfter the table.\n"
        )
        self.ok(
            "gate_lines: the header row to the last row",
            plan_lint.gate_lines(text) == (12, 15),
            plan_lint.gate_lines(text),
        )
        self.ok("no table: None", plan_lint.gate_lines("# Plan\n\n## Task 1\n") is None)
        self.ok(
            "gates() reads the table's rows",
            plan_lint.gates(text) == [("full", 18.0, "group"), ("e2e", 40.0, "lead")],
            plan_lint.gates(text),
        )
        with mock.patch.object(plan_lint, "gate_lines", return_value=None):
            self.ok("gates() reads through gate_lines", plan_lint.gates(text) is None)

    def test_digest_lines(self) -> None:
        """AC-P14-4-18: a group digest's lines, before the first task, out of fences."""
        import plan_lint  # the scripts are imported lazily (TID253)

        digest = "## Group digest\n- one rule\n- two\n"
        tasks = "## Task 1\n\nWork.\n"
        cases = {
            "a digest then a gate table": (
                f"# Plan\n\n{digest}\n## Gates\n| a |\n\n{tasks}",
                (3, 6),
            ),
            "a digest up to the first task": (f"# Plan\n\n{digest}\n{tasks}", (3, 6)),
            "a level-3 digest": (f"# Plan\n\n#{digest}### Notes\n{tasks}", (3, 5)),
            "no digest": (f"# Plan\n\n{tasks}", None),
            "in a fence": (f"# Plan\n\n```\n{digest}```\n\n{tasks}", None),
            "after the first task": (f"# Plan\n\n{tasks}\n{digest}", None),
            "another case": (f"# Plan\n\n## group digest\n- x\n\n{tasks}", None),
        }
        for what, (text, want) in cases.items():
            got = plan_lint.digest_lines(text)
            self.ok(f"digest_lines: {what}", got == want, got)

    def test_digest_and_header_bounds(self) -> None:
        """AC-P14-4-19: a digest over 40 lines, or a header over 40 without one."""
        plans = self.T / "bounds"
        fields = "**Goal:** a\n**Spec:** b\n**Depends on:** none\n"
        task = (
            "## Task 1 — a\n- Produces: a\n- Consumes: none\n"
            "- [ ] Step 1: write the test\n## Gates\n"
            "| Gate | Command | Minutes | Runs |\n|---|---|---|---|\n"
            "| unit | `make test` | 3 | group |\n"
        )

        def digest(n: int) -> str:
            # the blank lines at its end are not counted
            return "## Group digest\n" + "- a rule\n" * n + "\n\n"

        def header(n: int) -> str:
            return fields + "Context.\n" * (n - 3) + "\n\n"

        _ = self.write(plans / "p1-01-long-digest.md", fields + digest(41) + task)
        _ = self.write(plans / "p1-02-digest.md", fields + digest(40) + task)
        _ = self.write(plans / "p1-03-long-header.md", header(41) + task)
        _ = self.write(plans / "p1-04-header.md", header(40) + task)
        r = self.py("plan_lint.py", plans)
        self.ok(
            "plan_lint: a digest over 40 lines, a header over 40 without one",
            r.code == 1
            and grep(
                r.out, "p1-01-long-digest.md .*group digest: 41 lines, at most 40$"
            )
            and grep(r.out, "p1-02-digest.md .* ok$")
            and grep(
                r.out, "p1-03-long-header.md .*header: 41 lines and no ## Group digest$"
            )
            and grep(r.out, "p1-04-header.md .* ok$")
            and grep(r.out, "4 plans, 2 with problems"),
            f"exit {r.code}: {r.out}",
        )
        empty = self.T / "empty"
        empty.mkdir()
        r = self.py("plan_lint.py", empty)
        self.ok(
            "plan_lint: no plan matched exits 2",
            r.code == NO_PLANS and grep(r.out, "no plans matched"),
            f"exit {r.code}: {r.out}",
        )


if __name__ == "__main__":
    _ = unittest.main()
