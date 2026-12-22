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

import report_shapes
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

    def test_known_red(self) -> None:
        """A red gate the lead ruled known in the lane's rulings file takes a group."""
        brief = self.write(self.P / "GROUP-BRIEF-p1.md", "# brief\n")
        self.addCleanup(self.rm, brief)
        sha = self.rev(self.LANE)
        log = self.write(
            self.P / "lanes/p1-01-gate.log", f"sha={sha} dirty=0\nexit=1\n"
        )
        self.addCleanup(self.rm, log)
        rulings = self.P / "lanes/p1-01-rulings.md"
        self.addCleanup(self.rm, rulings)
        for text in ("", "R1: the Known red: line is not used here\n", "Known red:\n"):
            _ = self.write(rulings, text)
            out = self.next_().out
            self.ok(
                f"red, rulings {text!r}: no call, and how to rule it known",
                "p1-01: red gate at its SHA" in out
                and f"`Known red: <the failing tests>` in {rulings}" in out
                and "exec-p1-01-g1" not in out,
                out,
            )
        _ = self.write(rulings, "R1: red on main too.\nKnown red: test_a, test_b\n")
        r = self.next_()
        self.ok(
            "ruled known: the lane's call, at its next task",
            "exec-p1-01-g1" in self.calls(r.out)
            and "p1-01: red gate" not in r.out
            and str(rulings) in str(self.calls(r.out)["exec-p1-01-g1"]["prompt"]),
            r.out,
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
            "two calls, no ETA before a task group finished",
            set(calls) == {"exec-p1-01-g1", "exec-p1-02-g1"}
            and "ETA exec-p1-0" not in r.out,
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
        from dsp_route.report import lane_dir

        cases = {
            "/mnt/c/src/app": Path.home() / "dsp-worktrees/app-p1-01",
            "/mnt/d/work/app": Path.home() / "dsp-worktrees/app-p1-01",
            "/mnt/wsl/app": Path("/mnt/wsl/app-p1-01"),
            "/home/u/app": Path("/home/u/app-p1-01"),
        }
        for top, want in cases.items():
            got = lane_dir(Path(top), "p1-01")
            self.ok(f"{top}: {got}", got == want, f"want {want}")


class NextWorktree(_Next):
    """AC-P14-4-16: a lane takes its branch's worktree only at this route's path.

    One plan, p1-01; its branch checked out elsewhere (another route's of that name)
    is refused unless the lane's checkpoint names that path.
    """

    @override
    @classmethod
    def setUpClass(cls) -> None:
        """Write the one-plan index, its plan and the brief."""
        super().setUpClass()
        _ = cls.write(
            cls.P / "plans/p1-00-index.md",
            "| Plan | Wave | Depends on |\n|---|---|---|\n| p1-01 | 1 | — |\n",
        )
        _ = cls.write(cls.P / "plans/p1-01-x.md", plan(2))
        _ = cls.write(cls.P / "GROUP-BRIEF-p1.md", "# brief\nCommit as `t: s`.\n")
        _ = cls.write(cls.LEAD, jline({"type": "user"}) + "\n")

    def worktree(self, where: Path) -> str:
        """Branch p1-01 checked out at where, alone; its head."""
        _ = self.git("-C", self.R, "worktree", "prune")
        self.rm(self.T / "elsewhere", self.T / "repo-p1-01")
        _ = self.git("-C", self.R, "worktree", "prune")
        _ = self.git("-C", self.R, "branch", "-q", "-f", "p1-01", "main")
        _ = self.git("-C", self.R, "worktree", "add", "-q", where, "p1-01")
        _ = self.git("-C", where, "commit", "-q", "--allow-empty", "-m", "task 0")
        return self.rev(where)

    def lane_worktree(self) -> str | None:
        """The path of report.collect's git worktree fact of lane p1-01, or None."""
        state = report_shapes.collect_json(
            type(self), [str(self.P), "--phase", "1", "--repo", str(self.R)]
        )
        g = state["git"]
        wt = g["lanes"]["p1-01"]["worktree"] if g else None
        return wt["path"] if wt else None

    def test_foreign_worktree(self) -> None:
        """Elsewhere: refused unless the checkpoint names it; the lane path: a call."""
        checkpoint = self.P / "lanes/p1-01-checkpoint.md"
        elsewhere = self.T / "elsewhere"
        own = self.T / "repo-p1-01"
        refusal = (
            f"p1-01: branch p1-01 is checked out at {elsewhere}, "
            f"not this route's lane path {own}"
        )
        head = self.worktree(elsewhere)
        out = self.next_().out
        self.ok(
            "no checkpoint, elsewhere: refused, no call",
            refusal in out and not self.calls(out),
            out,
        )
        _ = self.write(checkpoint, f"Next task: 1\nFinal SHA: {head}\n")
        out = self.next_().out
        self.ok(
            "a checkpoint not naming elsewhere: refused, no call",
            refusal in out and not self.calls(out),
            out,
        )
        wt = self.lane_worktree()
        self.ok("the report keeps no foreign worktree", wt is None, wt)
        _ = self.write(
            checkpoint, f"Worktree: {elsewhere}\nNext task: 1\nFinal SHA: {head}\n"
        )
        out = self.next_().out
        prompt = str(self.calls(out).get("exec-p1-01-g1", {}).get("prompt", ""))
        self.ok(
            "the checkpoint names elsewhere: a call naming it",
            f"Worktree: {elsewhere} " in prompt and "checked out at" not in out,
            out,
        )
        head = self.worktree(own)
        _ = self.write(checkpoint, f"Next task: 1\nFinal SHA: {head}\n")
        out = self.next_().out
        prompt = str(self.calls(out).get("exec-p1-01-g1", {}).get("prompt", ""))
        self.ok(
            "at the lane path: a call naming it",
            f"Worktree: {own} " in prompt and "checked out at" not in out,
            out,
        )
        wt = self.lane_worktree()
        self.ok(
            "the report keeps the lane path's worktree",
            wt == str(own),
            wt,
        )

    def test_prose_sha_and_no_lane(self) -> None:
        """A SHA in prose is no lane head; a plan with no lane is told what to write."""
        checkpoint = self.P / "lanes/p1-01-checkpoint.md"
        _ = self.write(
            checkpoint, "merged abc1234 earlier\nhead deadbeef1\nNext task: 1\n"
        )
        state = report_shapes.collect_json(
            type(self), [str(self.P), "--phase", "1", "--repo", str(self.R)]
        )
        shas = [c["sha"] for c in state["checkpoints"]]
        self.ok("a prose SHA is not the checkpoint's", shas == [None], shas)
        out = self.py(RS, self.P, "--phase", "1", "--repo", self.R).out
        self.ok(
            "the report says no SHA was read",
            "no `Final SHA:` line               lanes/p1-01-checkpoint.md (no SHA read)"
            in out,
            out,
        )
        # a checkpoint under another lane id of the plan: the plan itself has no lane
        self.rm(checkpoint)
        other = self.P / "lanes/p1-01-x-checkpoint.md"
        _ = self.write(other, "Next task: 1\n")
        try:
            out = self.next_().out
        finally:
            self.rm(other)
        self.ok(
            "no lane: the checkpoint to write and its shape",
            f"p1-01: no lane — checkpoint {checkpoint}; write it in the checkpoint "
            "shape of references/briefs/group-brief.md" in out,
            out,
        )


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

    def test_group_digest_ranges(self) -> None:
        """AC-P14-4-18: a plan's group digest replaces its header in the read lines."""
        from dsp_route import next_groups

        fixture = self.P / "plans/p1-01-x.md"
        _ = self.write(fixture, DIGEST)
        try:
            prompt = self.prompt(self.next_().out)
        finally:
            _ = self.write(fixture, plan(9))
        self.ok(
            "the digest, the gate table after it, the tasks; no header",
            f"Plan: {fixture.resolve()} — read lines 3-33 (group digest), 35-37 (gate "
            "table), 39-42 (Task 1), 43-45 (Task 2); the rest"
            in prompt
            and "(header)" not in prompt,
            prompt,
        )
        ranges = next_groups._ranges  # noqa: SLF001  # pyright: ignore[reportPrivateUsage]
        inside = DIGEST.replace("\n## Gates\n", "\n### Gates\n")
        got = ranges(inside, [1])
        self.ok(
            "a gate table inside the digest: no range of its own",
            got == "read lines 3-38 (group digest), 39-42 (Task 1)",
            got,
        )

    def test_doc_tasks_share_a_group(self) -> None:
        """AC-P14-4-20: a run of [doc] tasks is one group, whatever the fit."""
        import usage_report

        fixture = self.P / "plans/p1-01-x.md"
        checkpoint = self.P / "lanes/p1-01-checkpoint.md"
        _ = self.write(
            fixture,
            "# Plan\n\n"
            + "".join(
                f"## Task {n} — {'prose [doc]' if 3 <= n <= 8 else 'code'}\n\nWork.\n\n"  # noqa: PLR2004
                for n in range(1, 10)
            ),
        )
        _ = self.group("exec-p1-01-g1", "1", (100_000, 190_000), "2")
        try:
            _ = self.write(checkpoint, "# checkpoint\nNext task: 3\n")
            r = self.next_()
            prompt = self.prompt(r.out)
            self.ok(
                "fit 1, a [doc] start: the run of five, the sentence after the list",
                self.first_line(r.out)
                == "p1-01: exec-p1-01-g2, tasks 3-7 of 9 (doc tasks: 5)"
                and "Your tasks: 3, 4, 5, 6, 7. Each is a [doc] task: prose only."
                in prompt
                and usage_report.dispatch_tasks(prompt) == [3, 4, 5, 6, 7],
                r.out,
            )
            r = self.next_("--group-size", "2")
            self.ok(
                "--group-size caps the run",
                self.tasks_of(r.out) == "3, 4" and "(doc tasks: 2)" in r.out,
                r.out,
            )
            _ = self.write(checkpoint, "# checkpoint\nNext task: 1\n")
            r = self.next_()
            self.ok(
                "an untagged start: the fit sizes it, no sentence",
                self.tasks_of(r.out) == "1"
                and "(fit 1: " in self.first_line(r.out)
                and "[doc]" not in self.prompt(r.out),
                r.out,
            )
        finally:
            _ = self.write(fixture, plan(9))
            self.rm(checkpoint)

    def test_no_eta_line(self) -> None:
        """A blank ETA prints no line; an ETA prints indented on its own line."""
        from dsp_route import holds, next_groups

        eta_line = next_groups._eta_line  # noqa: SLF001  # pyright: ignore[reportPrivateUsage]
        with mock.patch.object(holds, "eta", return_value=""):
            blank = eta_line([], "exec-p1-01-g1", str(self.P))
        with mock.patch.object(holds, "eta", return_value="ETA x"):
            line = eta_line([], "exec-p1-01-g1", str(self.P))
        self.ok("a blank ETA: no line", blank == "", blank)
        self.ok("an ETA: its line", line == "  ETA x\n", line)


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
# a title, a 30-line digest, a gate table in the header after it, then two tasks
DIGEST = (
    "# Plan\n\n## Group digest\n"
    + "".join(f"- rule {k}\n" for k in range(1, 30))
    + "\n## Gates\n| Gate | Command | Minutes | Runs |\n|---|---|---|---|\n"
    "| full | `make check` | 18 | group |\n\n"
    "## Task 1 — one\n\nWork.\n\n## Task 2 — two\n\nWork.\n"
)


if __name__ == "__main__":
    _ = unittest.main()
