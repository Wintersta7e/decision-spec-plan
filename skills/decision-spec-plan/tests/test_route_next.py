# SPDX-License-Identifier: MIT
"""`route_state.py --next`: the Agent call of each lane that can take a group now.

A lane mid-plan starts at its checkpoint's `Next task:`, a queued one at its plan's
first task with the worktree still to add; a lane waiting on an unmerged plan, one with
an agent out, and a checkpoint with no `Next task:` line get the reason instead. No call
is printed while the group brief is missing or keeps an ADAPT slot.
"""

import json
import os
import time
import unittest
from pathlib import Path
from typing import cast
from unittest import mock

from typing_extensions import override

import support
from support import RS, jline

REFUSED = 2  # --next with no usable brief
INDEX = """# Phase 1 plans

| Plan | Wave | Depends on |
|---|---|---|
| p1-01 | 1 | — |
| p1-02 | 1 | — |
| p1-03 | 2 | p1-01 |
| p1-04 | 1 | — |
"""


def plan(tasks: int) -> str:
    """A plan with that many tasks."""
    return "# Plan\n\n" + "".join(
        f"## Task {n}\n\nWork.\n\n" for n in range(1, tasks + 1)
    )


class _Next(support.Route):
    """`--next` and its printed calls, for the classes below."""

    def next_(self, *extra: object) -> support.Result:
        """`--next` of phase 1 on R, by session s1."""
        return self.py(
            RS, self.P, "--phase", "1", "--repo", self.R, "--next", *extra, session="s1"
        )

    def calls(self, out: str) -> dict[str, dict[str, object]]:
        """The printed Agent calls by name."""
        found = (
            cast("dict[str, object]", json.loads(ln))
            for ln in out.splitlines()
            if ln.startswith("  {")
        )
        return {str(c["name"]): c for c in found}


class Next(_Next):
    """Phase 1 of R: four plans, lane p1-01 mid-plan on its own branch."""

    @override
    @classmethod
    def setUpClass(cls) -> None:
        """Write the plans and lane p1-01's commit and checkpoint."""
        super().setUpClass()
        _ = cls.write(cls.P / "plans/p1-00-index.md", INDEX)
        for i, n in (("01", 3), ("02", 7), ("03", 1), ("04", 2)):
            _ = cls.write(cls.P / f"plans/p1-{i}-x.md", plan(n))
        cls.LANE: Path = cls.T / "repo-p1-01"
        _ = cls.git("-C", cls.R, "worktree", "add", "-q", "-b", "p1-01", cls.LANE)
        _ = cls.write(cls.LANE / "a.txt", "a\n")
        _ = cls.git("-C", cls.LANE, "add", "a.txt")
        _ = cls.git("-C", cls.LANE, "commit", "-qm", "feat: task 2")
        sha = cls.rev(cls.LANE)
        _ = cls.write(
            cls.P / "lanes/p1-01-checkpoint.md",
            f"Tasks 1-2 done.\nNext task: 3\nFinal SHA: {sha}\n",
        )
        _ = cls.write(
            cls.P / "lanes/p1-04-checkpoint.md", f"Task 1 done.\nFinal SHA: {sha}\n"
        )
        _ = cls.write(cls.LEAD, jline({"type": "user"}) + "\n")

    def agent(self, name: str, *, ended: bool) -> None:
        """A subagent transcript of the lead's, by name, finished or still working."""
        sub = self.LEAD.parent / "s1/subagents"
        stop = "end_turn" if ended else "tool_use"
        _ = self.write(sub / f"agent-{name}.meta.json", json.dumps({"name": name}))
        _ = self.write(
            sub / f"agent-{name}.jsonl",
            jline({"type": "assistant", "message": {"stop_reason": stop}}) + "\n",
        )

    def test_next(self) -> None:
        """Each lane gets its call or the reason it takes none."""
        brief = self.P / "GROUP-BRIEF-p1.md"
        r = self.next_()
        self.ok(
            "no brief, no call",
            r.code == REFUSED and "GROUP-BRIEF-p1.md" in r.out,
            r.out,
        )
        _ = self.write(brief, "# brief\n\u2039ADAPT: commit rules\u203a\n")
        r = self.next_()
        self.ok(
            "an ADAPT slot left, no call", r.code == REFUSED and "keeps an" in r.out
        )
        _ = self.write(brief, "# brief\nCommit as `type: subject`.\n")

        r = self.next_("--group-size", "2")
        calls = self.calls(r.out)
        mid = calls.get("exec-p1-01-g1", {})
        prompt = str(mid.get("prompt", ""))
        self.ok(
            "a lane mid-plan starts at Next task, and its last task runs the gate",
            r.code == 0
            and mid.get("subagent_type") == "decision-spec-plan:dsp-deep"
            and mid.get("run_in_background") is True
            and "Your tasks: 3." in prompt
            and "the plan's last" in prompt
            and str(self.LANE) in prompt
            and str(brief) in prompt
            and "the previous group's" in prompt,
            r.out,
        )
        queued = str(calls.get("exec-p1-02-g1", {}).get("prompt", ""))
        self.ok(
            "a queued lane starts at task 1 for the group size, its worktree to add",
            "Your tasks: 1, 2." in queued
            and "the plan's last" not in queued
            and "none yet" in queued
            and f"git worktree add {self.T / 'repo-p1-02'} -b p1-02 {self.MAIN}`"
            in r.out,
            r.out,
        )
        self.ok(
            "two calls, each with its ETA",
            set(calls) == {"exec-p1-01-g1", "exec-p1-02-g1"}
            and r.out.count("ETA exec-p1-0") == len(calls),
            r.out,
        )
        high = [n for n, c in calls.items() if c.get("effort") == "high"]
        print(f"calls naming effort high: {len(high)} of {len(calls)}")  # noqa: T201
        self.ok(
            "AC-P13-5-14: every call names effort high",
            calls and len(high) == len(calls),
            r.out,
        )
        self.ok("a lane waiting on a plan", "p1-03: waits for p1-01" in r.out, r.out)
        self.ok(
            "a checkpoint with no Next task line",
            "p1-04: p1-04-checkpoint.md has no `Next task: <n>` line" in r.out,
            r.out,
        )

        self.agent("exec-p1-02-g1", ended=False)
        r = self.next_()
        self.ok(
            "an agent out holds its lane",
            "p1-02: out: exec-p1-02-g1" in r.out
            and "exec-p1-02-g" not in str(self.calls(r.out)),
            r.out,
        )
        self.agent("exec-p1-02-g1", ended=True)
        self.ok(
            "once it ended, the next group is g2",
            "exec-p1-02-g2" in self.calls(self.next_().out),
        )

    def test_group_numbers_over_every_lead(self) -> None:
        """AC-P13-5-8: another lead session's groups count, its agents out too."""
        brief = self.P / "GROUP-BRIEF-p1.md"
        saved = brief.read_text() if brief.exists() else None
        _ = self.write(brief, "# brief\nCommit as `t: s`.\n")
        reg = self.HOME / ".claude/dsp-routes"
        _ = self.write(reg / "s7.json", (reg / "s1.json").read_text())
        lead7 = self.LEAD.parent / "s7.jsonl"
        _ = self.write(lead7, jline({"type": "user"}) + "\n")
        sub = self.LEAD.parent / "s7/subagents"

        def agent(name: str, stop: str) -> None:
            _ = self.write(sub / f"agent-{name}.meta.json", json.dumps({"name": name}))
            _ = self.write(
                sub / f"agent-{name}.jsonl",
                jline({"type": "assistant", "message": {"stop_reason": stop}}) + "\n",
            )

        try:
            agent("exec-p1-02-g1", "end_turn")
            agent("exec-p1-02-g2", "end_turn")
            r = self.next_()
            self.ok(
                "--next numbers a lane's group after another lead session's",
                "exec-p1-02-g3" in self.calls(r.out),
                r.out,
            )
            agent("exec-p1-02-g3", "tool_use")
            r = self.next_()
            self.ok(
                "another lead session's agent out holds the lane",
                "p1-02: out: exec-p1-02-g3" in r.out,
                r.out,
            )
            # the name dispatched again: out in this session, ended in the other
            agent("exec-p1-02-g3", "end_turn")
            self.agent("exec-p1-02-g3", ended=False)
            r = self.next_()
            self.ok(
                "a name out in one lead session and ended in another is out",
                "p1-02: out: exec-p1-02-g3" in r.out,
                r.out,
            )
        finally:
            own = self.LEAD.parent / "s1/subagents"
            if saved is None:
                self.rm(brief)
            else:
                _ = self.write(brief, saved)
            self.rm(reg / "s7.json", lead7, sub.parent)
            self.rm(
                *(own / f"agent-exec-p1-02-g3{s}" for s in (".jsonl", ".meta.json"))
            )

    def test_lane_dir(self) -> None:
        """A repo on a Windows drive gets its lane worktree on WSL's own disk."""
        from dsp_route.next_groups import lane_dir

        cases = {
            "/mnt/c/src/app": Path.home() / "dsp-worktrees/app-p1-01",
            "/mnt/d/work/app": Path.home() / "dsp-worktrees/app-p1-01",
            "/mnt/wsl/app": Path("/mnt/wsl/app-p1-01"),
            "/home/u/app": Path("/home/u/app-p1-01"),
        }
        for top, want in cases.items():
            got = lane_dir(Path(top), "p1-01")
            self.ok(f"{top}: {got}", got == want, f"want {want}")


class NextGreen(_Next):
    """Lane p1-01 green at its checkpoint; p1-02 a wave later with no Depends on."""

    @override
    @classmethod
    def setUpClass(cls) -> None:
        """Write the plans, the brief, and lane p1-01's commit, checkpoint and gate."""
        super().setUpClass()
        _ = cls.write(
            cls.P / "plans/p1-00-index.md",
            "| Plan | Wave | Depends on |\n|---|---|---|\n"
            "| p1-01 | 1 | — |\n| p1-02 | 2 | — |\n",
        )
        for i, n in (("01", 3), ("02", 2)):
            _ = cls.write(cls.P / f"plans/p1-{i}-x.md", plan(n))
        _ = cls.write(cls.P / "GROUP-BRIEF-p1.md", "# brief\n")
        lane = cls.T / "repo-p1-01"
        _ = cls.git("-C", cls.R, "worktree", "add", "-q", "-b", "p1-01", lane)
        _ = cls.write(lane / "a.txt", "a\n")
        _ = cls.git("-C", lane, "add", "a.txt")
        _ = cls.git("-C", lane, "commit", "-qm", "feat: task 2")
        cls.SHA: str = cls.rev(lane)
        _ = cls.write(
            cls.P / "lanes/p1-01-gate.log", f"sha={cls.SHA} dirty=0\nexit=0\n"
        )
        _ = cls.write(cls.LEAD, jline({"type": "user"}) + "\n")

    def checkpoint(self, after: str) -> None:
        """Lane p1-01's checkpoint, its `Next task:` line saying after."""
        _ = self.write(
            self.P / "lanes/p1-01-checkpoint.md",
            f"Tasks 1-2 done.\nNext task: {after}\nFinal SHA: {self.SHA}\n",
        )

    def test_green(self) -> None:
        """A green lane with a task left gets its call; with none it is ready."""
        self.checkpoint("3")
        r = self.next_()
        mid = str(self.calls(r.out).get("exec-p1-01-g1", {}).get("prompt", ""))
        self.ok("green with a next task: its call", "Your tasks: 3." in mid, r.out)
        self.ok(
            "a later wave waits for an open earlier one",
            "p1-02: waits for p1-01" in r.out and "exec-p1-02" not in r.out,
            r.out,
        )
        self.checkpoint("none")
        r = self.next_()
        self.ok(
            "green with none left: ready, no call",
            "p1-01: green gate" in r.out and not self.calls(r.out),
            r.out,
        )
        # at rung S with no plan index, the one plan is the index
        self.rm(self.P / "plans/p1-00-index.md")
        self.rm(self.P / "plans/p1-02-x.md")
        self.checkpoint("3")
        r = self.next_("--rung", "S")
        mid = str(self.calls(r.out).get("exec-p1-01-g1", {}).get("prompt", ""))
        self.ok("at S the one plan is read", "Your tasks: 3." in mid, r.out)


def assistant(i: int, tokens: int, content: list[object], stop: str) -> str:
    """An assistant request of a group's transcript at that context."""
    return jline(
        {
            "type": "assistant",
            "requestId": f"r{i}",
            "message": {
                "id": f"m{i}",
                "model": "claude-opus-5-5",
                "stop_reason": stop,
                "content": content,
                "usage": {"cache_read_input_tokens": tokens},
            },
        }
    )


class NextSize(_Next):
    """Lane p1-01 of nine tasks, sized by its groups, its route's or earlier ones."""

    @override
    @classmethod
    def setUpClass(cls) -> None:
        """Write the plan index, the nine-task plan, the brief and the lead."""
        super().setUpClass()
        _ = cls.write(
            cls.P / "plans/p1-00-index.md",
            "| Plan | Wave | Depends on |\n|---|---|---|\n| p1-01 | 1 | — |\n",
        )
        _ = cls.write(cls.P / "plans/p1-01-x.md", plan(9))
        _ = cls.write(cls.P / "GROUP-BRIEF-p1.md", "# brief\n")
        _ = cls.write(cls.LEAD, jline({"type": "user"}) + "\n")

    @override
    def tearDown(self) -> None:
        """Remove every group the test wrote, and the earlier session."""
        projects = self.LEAD.parent
        self.rm(projects / "s1", projects / "s0", projects / "s0.jsonl")
        super().tearDown()

    def group(
        self,
        name: str,
        tasks: str,
        context: tuple[int, int],
        next_task: str | None,
        session: str = "s1",
    ) -> Path:
        """An ended task group: context at its first edit and peak, its checkpoint."""
        first, peak = context
        sub = self.LEAD.parent / session / "subagents"
        edit = {"file_path": "a.py", "old_string": "a", "new_string": "b"}
        calls: list[tuple[str, dict[str, str]]] = [("Edit", edit)]
        if next_task is not None:
            content = f"Next task: {next_task}\nFinal SHA: abc\n"
            path = "lanes/p1-01-checkpoint.md"
            calls.append(("Write", {"file_path": path, "content": content}))
        records = [
            jline({"type": "user", "message": {"content": f"Your tasks: {tasks}."}})
        ]
        records += [
            assistant(
                i,
                first,
                [{"type": "tool_use", "id": f"{name}-t{i}", "name": n, "input": inp}],
                "tool_use",
            )
            for i, (n, inp) in enumerate(calls)
        ]
        text: list[object] = [{"type": "text", "text": "done"}]
        records.append(assistant(len(calls), peak, text, "end_turn"))
        _ = self.write(sub / f"agent-{name}.meta.json", json.dumps({"name": name}))
        return self.write(sub / f"agent-{name}.jsonl", "\n".join(records) + "\n")

    def first_line(self, out: str) -> str:
        """The first line of lane p1-01's call."""
        return next((ln for ln in out.splitlines() if ln.startswith("p1-01:")), "")

    def prompt(self, out: str) -> str:
        """The prompt of the one printed call, empty without one."""
        calls = list(self.calls(out).values())
        return str(calls[0].get("prompt", "")) if calls else ""

    def tasks_of(self, out: str) -> str:
        """The `Your tasks:` list of the printed call's prompt."""
        return self.prompt(out).split("Your tasks: ", 1)[-1].split(".", 1)[0]

    def test_size_is_the_fit_under_the_cap(self) -> None:
        """AC-P13-5-6: the measured fit sizes the group; --group-size only caps it."""
        r = self.next_()
        self.ok(
            "no measured group: five tasks",
            self.first_line(r.out)
            == "p1-01: exec-p1-01-g1, tasks 1-5 of 9 (no measured fit)"
            and self.tasks_of(r.out) == "1, 2, 3, 4, 5",
            r.out,
        )
        _ = self.group("exec-p1-01-g1", "1", (100_000, 190_000), "2")
        r = self.next_("--group-size", "5")
        self.ok(
            "fit 1 under --group-size 5: one task",
            self.first_line(r.out)
            == "p1-01: exec-p1-01-g2, task 1 of 9 (fit 1: this lane's 1 group)"
            and self.tasks_of(r.out) == "1",
            r.out,
        )
        _ = self.group("exec-p1-01-g1", "1", (40_000, 80_000), "2")
        r = self.next_("--group-size", "2")
        self.ok(
            "fit 4 under --group-size 2: two tasks, the cap named",
            self.first_line(r.out)
            == "p1-01: exec-p1-01-g2, tasks 1-2 of 9 "
            "(fit 4: this lane's 1 group, at most 2 (--group-size))"
            and self.tasks_of(r.out) == "1, 2",
            r.out,
        )
        _ = self.group("exec-p1-01-g1", "1", (210_000, 210_000), "2")
        r = self.next_()
        self.ok(
            "fit 0: one task",
            self.first_line(r.out)
            == "p1-01: exec-p1-01-g2, task 1 of 9 (fit 0: this lane's 1 group)"
            and self.tasks_of(r.out) == "1",
            r.out,
        )

    def test_one_task_after_a_group_that_finished_none(self) -> None:
        """AC-P13-5-7: the lane's newest group finished no task: the next takes one."""
        _ = self.group("exec-p1-01-g1", "1", (40_000, 80_000), "2")
        _ = self.group("exec-p1-01-g2", "2, 3", (40_000, 80_000), None)
        r = self.next_("--group-size", "5")
        self.ok(
            "one task, and the line saying whose work is left",
            self.first_line(r.out)
            == "p1-01: exec-p1-01-g3, task 1 of 9 (fit 4: this lane's 1 group)"
            and "\n  one task: exec-p1-01-g2 finished no task; the worktree's "
            "uncommitted work is that group's (its checkpoint names it)\n"
            in r.out
            and self.tasks_of(r.out) == "1",
            r.out,
        )
        _ = self.group("exec-p1-01-g3", "2, 3", (40_000, 80_000), "3")
        r = self.next_("--group-size", "5")
        self.ok(
            "once the newest group finished a task, the fit sizes it again",
            "one task:" not in r.out and self.tasks_of(r.out) == "1, 2, 3, 4",
            r.out,
        )

    def test_fit_sources(self) -> None:
        """AC-P13-5-5: the lane's groups, else the route's, else earlier routes'."""
        _ = self.group("exec-p1-02-g1", "1", (100_000, 190_000), "2")
        r = self.next_()
        self.ok(
            "only another lane's phase-1 group: the route's fit",
            self.first_line(r.out)
            == "p1-01: exec-p1-01-g1, task 1 of 9 (fit 1: this route's 1 group)",
            r.out,
        )
        _ = self.group("exec-p1-01-g1", "1", (40_000, 80_000), "2")
        r = self.next_()
        self.ok(
            "a lane group that finished a task: the lane's fit first",
            self.first_line(r.out)
            == "p1-01: exec-p1-01-g2, tasks 1-4 of 9 (fit 4: this lane's 1 group)",
            r.out,
        )
        self.rm(self.LEAD.parent / "s1")
        earlier = self.write(self.LEAD.parent / "s0.jsonl", jline({"type": "user"}))
        prior = self.group("exec-p0-01-g1", "1, 2", (40_000, 80_000), "3", "s0")
        old = time.time() - 20 * 86_400
        for path in (earlier, prior):
            os.utime(path, (old, old))
        r = self.next_()
        self.ok(
            "neither: the newest groups of an earlier route, 20 days old",
            self.first_line(r.out)
            == "p1-01: exec-p1-01-g1, tasks 1-5 of 9 "
            "(fit 8: prior: newest 1 group of earlier routes)"
            and self.tasks_of(r.out) == "1, 2, 3, 4, 5",
            r.out,
        )

    def test_line_ranges(self) -> None:
        """AC-P13-5-11: the call names the header's, gate table's and tasks' lines."""
        import plan_lint  # the scripts are imported lazily (TID253)
        import usage_report
        from dsp_route import next_groups

        fixture = self.P / "plans/p1-01-x.md"
        _ = self.write(fixture, RANGES)
        try:
            prompt = self.prompt(self.next_().out)
            self.ok(
                "the header, the gate table after Task 2, each task to a next heading",
                f"Plan: {fixture.resolve()} — read lines 1-4 (header), 21-23 (gate "
                "table), 5-15 (Task 1), 16-19 (Task 2); the rest only where a task "
                "points to it.\nYour tasks: 1, 2. They include the plan's last"
                in prompt,
                prompt,
            )
            self.ok(
                "the production reader reads the printed task list",
                usage_report.dispatch_tasks(prompt) == [1, 2],
                prompt,
            )
            _ = self.write(fixture, IN_HEADER)
            prompt = self.prompt(self.next_().out)
            self.ok(
                "a gate table in the header: no range of its own",
                "read lines 1-6 (header), 7-9 (Task 1); the rest" in prompt
                and "(gate table)" not in prompt
                and usage_report.dispatch_tasks(prompt) == [1],
                prompt,
            )
            ranges = next_groups._ranges  # noqa: SLF001  # pyright: ignore[reportPrivateUsage]
            with mock.patch.object(plan_lint, "gate_lines", return_value=None):
                patched = ranges(RANGES, [1, 2])
            self.ok(
                "the ranges read the gate table through plan_lint.gate_lines",
                "(gate table)" in ranges(RANGES, [1, 2])
                and "(gate table)" not in patched,
                patched,
            )
        finally:
            _ = self.write(fixture, plan(9))


RANGES = """# Plan

**Goal:** a plan.

## Task 1 — one

```bash
# a comment, not a heading
make x
```

### Steps

- [ ] do it

## Task 2 — two

Work.

## Gates
| Gate | Command | Minutes | Runs |
|---|---|---|---|
| full | `make check` | 18 | group |

## Notes

Done.
"""
IN_HEADER = """# Plan

| Gate | Command | Minutes | Runs |
|---|---|---|---|
| full | `make check` | 18 | group |

## Task 1 — one

Work.
"""


if __name__ == "__main__":
    _ = unittest.main()
