# SPDX-License-Identifier: MIT
"""A budget grant: the user's ceiling replaces the 125% line; a figure under it is told.

Kept answers: a re-record within the band keeps the user's answer, and an unanswered
raise holds only past the line that answer set.

The dispatch hold and `--budget` run in process on a synthetic route, its spend, the
user's answer and the route's finished agents probed: they read only the records, the
grant and the spend.
"""

import contextlib
import io
import json
import os
from typing import cast
from unittest import mock

import support
from dsp_route import common

T0, T1, T2, T3 = (f"2026-12-01T0{h}:00:00.000Z" for h in range(4))
LINE = "Under grant G1 (ceiling 95M), tell the user the figure in one line and go on."
ANSWER = "2026-12-01T01:05:00.000Z"


def record(
    label: str,
    estimate: float,
    at: str,
    answered: str | None = None,
    kept_from: float | None = None,
) -> common.Budget:
    """One budget record of phase 1, unanswered unless answered names when.

    `kept_from`: the figure the user answered, when this record kept that answer.
    """
    b: common.Budget = {
        "label": label,
        "estimate": estimate,
        "phase": "1",
        "at": at,
        "session": "s",
    }
    if answered:
        b["answered"] = answered
    if kept_from is not None:
        b["kept_from"] = kept_from
    return b


def grant(at: str, figure: float | None) -> dict[str, object]:
    """G1: a live budget grant, of a figure or standing (None)."""
    return {
        "id": "G1",
        "kind": "budget",
        "ceiling": figure,
        "standing": figure is None,
        "basis": None,
        "at": at,
        "dropped": None,
        "replaced_by": None,
    }


class Records(support.Sandbox):
    """A synthetic route of phase 1: its marker, budget records and dispatch hold."""

    def route(
        self, g: dict[str, object] | None, *found: common.Budget, rung: str = "M"
    ) -> None:
        """The marker of phase 1 at rung holding grant g, and the records found."""
        marker: dict[str, object] = {
            "args": [str(self.T), "--phase", "1"],
            "rung": rung,
        }
        if g is not None:
            marker["grants"] = [g]
        _ = (self.T / "dsp-route-x.json").write_text(json.dumps(marker))
        _ = (self.T / common.BUDGETS).write_text(json.dumps({"budgets": list(found)}))

    def dispatch(self, spent_m: float, returned: str | None = None) -> str:
        """The hold's output on an `exec-` dispatch at spent_m M spent, unanswered.

        `returned`: when the route's first `exec-` agent finished, None while none has.
        """
        from dsp_route import holds  # lazily (TID253)

        event = {"tool_name": "Agent", "tool_input": {"name": "exec-x"}}
        entry = {
            "marker": str(self.T / "dsp-route-x.json"),
            "planning_dir": str(self.T),
        }
        out = io.StringIO()
        with (
            mock.patch.object(holds, "spend", return_value=spent_m * 1e6),
            mock.patch.object(holds, "leads", return_value=[]),
            mock.patch.object(holds, "base_hold", return_value=None),
            mock.patch.object(holds, "_answer", return_value=None),
            mock.patch.object(holds, "first_finished", return_value=returned),
            mock.patch.object(holds, "eta", return_value=""),
            contextlib.redirect_stdout(out),
        ):
            _ = holds.gate_dispatch(
                event, cast("common.RegistryEntry", cast("object", entry))
            )
        return out.getvalue()

    def held(
        self,
        what: str,
        spent_m: float,
        *,
        want: bool,
        why: str = "",
        returned: str | None = None,
    ) -> None:
        """The dispatch at spent_m is held (want) or passes; its output names why."""
        out = self.dispatch(spent_m, returned)
        self.ok(what, ('"deny"' in out) == want and why in out, out)


class BudgetGrant(Records):
    """AC-P14-2-17: the dispatch hold and `--budget`'s line under a budget grant."""

    def test_figure_grant(self) -> None:
        """Under `budget 95M` with a 75M record: 94M passes unasked, 95.1M is held."""
        self.route(None, record("b", 75, T1))
        self.held("no grant: the 75M record is asked", 1, want=True)
        self.route(grant(T0, 95), record("b", 75, T1))
        self.held("94M spent: passes unasked", 94, want=False)
        self.held("95.1M: held", 95.1, want=True, why="past grant G1's ceiling of 95M")
        self.route(grant(T0, 95), record("b", 75, T1), record("b", 100, T2))
        self.held("a 100M record past the ceiling: asked", 1, want=True)

    def test_standing_grant(self) -> None:
        """`budget standing` on a 40M record: held past 50M; a later 45M is told.

        Only a record made by the grant's time sets its basis: a later one, of any
        figure, would set the ceiling the user granted.
        """
        fifty = "ceiling of 50M"
        self.route(grant(T2, None), record("b", 40, T1))
        self.held("49M: passes", 49, want=False)
        self.held("50.1M: held", 50.1, want=True, why=fifty)
        self.route(grant(T2, None), record("b", 40, T1), record("b", 45, T3))
        self.held("a later 45M record: told, 49M passes", 49, want=False)
        self.held("one before and a larger after: 50M", 50.1, want=True, why=fifty)
        self.route(grant(T0, None), record("b", 40, T1))
        self.held("granted before any record: no ceiling, asked", 1, want=True)

    def test_budget_line_and_report(self) -> None:
        """`--budget` under the grant tells the figure; the report names one past it."""
        from dsp_route import budget, grants  # lazily (TID253)

        marker = {"grants": [grant(T0, 95)]}
        under = [record("b", 75, T1)]
        told = budget._under_grant  # noqa: SLF001  # pyright: ignore[reportPrivateUsage]
        self.ok(
            "a figure under the ceiling: the told line", told(marker, under) == LINE
        )
        over = [*under, record("b", 100, T2)]
        self.ok("a figure past it: no told line", told(marker, over) is None)
        rows = grants.grants_line(marker, 3.0, {}, over)
        want = [
            "G1 budget ceiling 95M — spend 3.0M — exceeded by b 100M",
            "grants: 1 from the user's words, 0 answering the lead's question",
        ]
        self.ok("the report names the record past the ceiling", rows == want, rows)


class KeptAnswers(Records):
    """AC-P14-2-18, -19: re-records keep the user's answer; a raise holds past it."""

    def recorded(
        self, estimate: float, *, spent_m: float = 1.0, returned: str | None = None
    ) -> tuple[str, common.Budget]:
        """`--budget b --estimate <estimate>` in process: its output and its record.

        No answer in the turn; `returned` as in dispatch.
        """
        from dsp_route import budget, report  # lazily (TID253)

        reg = self.T / "registry"
        reg.mkdir(exist_ok=True)
        entry = {
            "marker": str(self.T / "dsp-route-x.json"),
            "planning_dir": str(self.T),
        }
        _ = (reg / "s.json").write_text(json.dumps(entry))
        out = io.StringIO()
        with (
            mock.patch.dict(os.environ, {"CLAUDE_CODE_SESSION_ID": "s"}),
            mock.patch.object(budget, "REGISTRY", reg),
            mock.patch.object(budget, "answered_this_turn", return_value=None),
            mock.patch.object(budget, "spend", return_value=spent_m * 1e6),
            mock.patch.object(budget, "leads", return_value=[]),
            mock.patch.object(budget, "first_finished", return_value=returned),
            mock.patch.object(budget, "_print_fit"),
            mock.patch.object(report, "round_moved", return_value=[]),
            contextlib.redirect_stdout(out),
        ):
            code = budget.budget(["--budget", "b", "--estimate", f"{estimate:g}"])
        self.ok(f"--budget {estimate:g}M: exit 0", code == 0, out.getvalue())
        found = common.budgets(self.T, {}, "1")
        return out.getvalue(), found[-1]

    def test_re_records_keep_the_answer(self) -> None:
        """AC-P14-2-18: same, lower and +4% keep the answer; +6% is asked."""
        # (estimate, keeps the answer, a raise: above the previous with spend behind)
        rows = ((40, True, False), (30, True, False), (41.6, True, True))
        for estimate, kept, raised in (*rows, (42.4, False, True)):
            self.route(None, record("b", 40, T1, ANSWER))
            out, last = self.recorded(estimate)
            self.ok(
                f"{estimate:g}M after an answered 40M: "
                + ("keeps the answer" if kept else "asked"),
                (last.get("answered") == ANSWER) == kept
                and ("Ask exactly" in out) != kept,
                (out, last),
            )
            stands = f"re-recorded: {estimate:g}M (previous 40M); the answer of "
            self.ok(
                f"{estimate:g}M: " + ("a raise" if raised else "the answer stands"),
                (f"{stands}{ANSWER} stands" in out) != raised
                and ("raise: " in out) == raised,
                out,
            )
            self.ok(
                f"{estimate:g}M: the kept answer is named",
                (f"The user's answer of {ANSWER} stands" in out) == kept,
                out,
            )

    def test_no_raise_line_without_a_raise(self) -> None:
        """AC-P14-2-18: no `raise:` for an unchanged figure or 0.0M spent."""
        self.route(None, record("b", 40, T1))
        out, _ = self.recorded(40, spent_m=3)
        self.ok("an unchanged figure: re-recorded, no raise", "raise: " not in out, out)
        self.ok(
            "it names the previous figure",
            "re-recorded: 40M (previous 40M)" in out,
            out,
        )
        self.route(None, record("b", 40, T1))
        out, _ = self.recorded(60, spent_m=0.04)
        self.ok("0.0M spent: no raise line", "raise: " not in out, out)
        self.route(None, record("b", 40, T1))
        out, _ = self.recorded(60, spent_m=3)
        self.ok("a raise with spend: the raise line", "raise: 60M total" in out, out)

    def test_s_before_the_first_return(self) -> None:
        """AC-P14-2-18: at S a record before the first `exec-` return is told."""
        back = "2026-12-01T01:30:00.000Z"
        found = (record("b", 40, T1), record("b", 60, T2))
        self.route(None, *found, rung="S")
        self.held("a raise at S, no group returned: told", 1, want=False)
        self.held(
            "a raise at S after a group returned: asked",
            1,
            want=True,
            why="has not answered",
            returned=back,
        )
        self.route(None, *found, rung="M")
        self.held("the same raise at M: asked", 1, want=True)
        self.route(None, record("b", 40, T1), rung="S")
        out, _ = self.recorded(60)
        self.ok(
            "--budget at S before a return: told",
            "At S, tell the user" in out and "Ask exactly" not in out,
            out,
        )
        self.route(None, record("b", 40, T1), rung="S")
        out, _ = self.recorded(60, returned=back)
        self.ok(
            "--budget at S after a return: asked",
            "Ask exactly" in out and "At S, tell the user" not in out,
            out,
        )

    def test_unanswered_raise_holds_past_the_answered_line(self) -> None:
        """AC-P14-2-19: after an answered 40M, a raise holds only past 50M (or G1's)."""
        pending = "the pending raise to 60M is still to be asked"
        self.route(None, record("b", 40, T1, ANSWER), record("b", 60, T2))
        self.held("49M spent: passes", 49, want=False, why=pending)
        self.held("50.1M: held", 50.1, want=True, why="has not answered")
        self.route(None, record("b", 60, T2))
        self.held("no answered record: held at once", 1, want=True)
        raised = (record("b", 40, T1, ANSWER), record("b", 70, T2))
        self.route(grant(T0, 60), *raised)
        self.held("under a 60M grant, 59M: passes", 59, want=False)
        self.held("60.1M: held", 60.1, want=True, why="has not answered")
        self.route(None, record("b", 40, T1, ANSWER))
        out, _ = self.recorded(60)
        self.ok(
            "--budget on the raise says where the hook holds",
            "spend since its first record passes 50M, the line their last answer set"
            in out,
            out,
        )

    def test_kept_answers_never_chain(self) -> None:
        """A kept figure bands against the figure the user answered, never its own."""
        self.route(None, record("b", 100, T1, ANSWER))
        _, kept = self.recorded(105)
        self.ok(
            "105M after an answered 100M: kept, from 100M",
            kept.get("answered") == ANSWER and kept.get("kept_from") == 100,  # noqa: PLR2004
            kept,
        )
        out, last = self.recorded(110)
        self.ok(
            "110M after a kept 105M: asked, not kept",
            not last.get("answered") and "Ask exactly" in out,
            (out, last),
        )

    def test_a_kept_figure_never_moves_the_line(self) -> None:
        """The line a kept answer sets is the answered figure × SLACK, never above."""
        from dsp_route import grants  # lazily (TID253)

        answered = record("b", 100, T1, ANSWER)
        kept = record("b", 104, T2, ANSWER, kept_from=100)
        line = grants.pending_line({}, [answered, kept, record("b", 130, T3)])
        self.ok("a raise after a kept 104M holds past 125M", line == 125, line)  # noqa: PLR2004
        self.route(None, answered, kept)
        self.held("a kept 104M latest, 124M spent: passes", 124, want=False)
        self.held("126M spent: held", 126, want=True, why="more than 25% over")
