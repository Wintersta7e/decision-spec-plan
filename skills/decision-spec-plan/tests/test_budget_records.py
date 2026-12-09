# SPDX-License-Identifier: MIT
"""Budget records: a base choice alone, a header naming the budget, a route-wide figure.

`--budget` and the dispatch hold run in process on a synthetic route, as in
test_budget_grant.py: the user's words, their answers and the spend are probed.
"""

import contextlib
import io
import json
import os
from collections.abc import Sequence
from pathlib import Path
from typing import cast
from unittest import mock

from dsp_route import common, spending, transcript
from support import decision_index as index
from support import jline
from test_budget_grant import ANSWER, T1, T2, Records, grant, record

REFUSED = 2  # the exit code of a --budget that records nothing
SAID = "2026-12-01T03:10:00.000Z"  # when the user's words in the turn were said
MOVED = ["origin/main moved: 1111111..2222222"]


class Budgets(Records):
    """`--budget` in process on the synthetic route of phase 1."""

    def budget(
        self,
        *args: str,
        words: Sequence[str] = (),
        moved: Sequence[str] = (),
    ) -> tuple[int, str]:
        """`--budget b <args>`: its exit code and output.

        `words`: the user's own words in the current turn, each said at SAID.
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
            mock.patch.object(
                budget, "user_words", return_value=[(w, SAID) for w in words]
            ),
            mock.patch.object(budget, "session_transcripts", return_value=[]),
            mock.patch.object(budget, "spend", return_value=1e6),
            mock.patch.object(budget, "leads", return_value=[]),
            mock.patch.object(budget, "first_finished", return_value=None),
            mock.patch.object(budget, "_print_fit"),
            mock.patch.object(report, "round_moved", return_value=list(moved)),
            contextlib.redirect_stdout(out),
        ):
            code = budget.budget(["--budget", "b", *args])
        return code, out.getvalue()

    def file(self) -> str:
        """The planning dir's budget file, as written."""
        return (self.T / common.BUDGETS).read_text()


class BaseAlone(Budgets):
    """AC-P14-2-20: `--base` alone records on the standing figure the user answered."""

    def base_held(self) -> str | None:
        """What the base hold says on the route's records, a ref moved under it."""
        from dsp_route import holds, report  # lazily (TID253)

        marker = cast(
            "dict[str, object]",
            json.loads((self.T / "dsp-route-x.json").read_text()),
        )
        found = common.budgets(self.T, marker, "1")
        with mock.patch.object(report, "round_moved", return_value=MOVED):
            return holds.base_hold({}, self.T, common.route_args(marker), found)

    def test_pin_alone_on_an_answered_figure(self) -> None:
        """`--base pin` alone after an answered 40M and the user's "pin": recorded."""
        answered = record("b", 40, T1, ANSWER)
        answered["groups"] = 4
        self.route(None, answered)
        self.ok("before the choice: the base hold", self.base_held() is not None)
        code, out = self.budget("--base", "pin", words=["Pin the recorded base"])
        last = common.budgets(self.T, {}, "1")[-1]
        self.ok("exit 0", code == 0, out)
        self.ok(
            "the record: the standing figure, its groups, the choice, the stamp",
            last.get("estimate") == 40  # noqa: PLR2004
            and last.get("groups") == 4  # noqa: PLR2004
            and last.get("base") == "pin"
            and last.get("answered") == SAID,
            last,
        )
        self.ok("no ask", "Ask exactly" not in out, out)
        self.ok("then the base hold passes", self.base_held() is None)

    def test_catch_up_alone_under_a_grant(self) -> None:
        """An unanswered figure under a live budget grant takes a typed "catch up"."""
        self.route(grant(T1, 95), record("b", 75, T2))
        code, out = self.budget(
            "--base", "catch-up", words=["catch up to it"], moved=MOVED
        )
        last = common.budgets(self.T, {}, "1")[-1]
        self.ok(
            "recorded on 75M",
            code == 0
            and last.get("base") == "catch-up"
            and last.get("moved") == MOVED
            and last.get("answered") == SAID,
            (out, last),
        )

    def test_a_kept_figure_keeps_its_origin(self) -> None:
        """A base choice on a kept figure keeps the figure the user answered."""
        self.route(None, record("b", 41, T1, ANSWER), record("b", 42, T2, ANSWER, 41))
        code, _ = self.budget("--base", "merge", words=["merge"])
        last = common.budgets(self.T, {}, "1")[-1]
        self.ok(
            "kept_from 41M stays",
            code == 0 and last.get("kept_from") == 41,  # noqa: PLR2004
            last,
        )

    def test_refusals_write_nothing(self) -> None:
        """Refused with no such answer, and with no answered or granted figure."""
        need = "--budget: --estimate is needed unless --base records a choice"
        rows: list[tuple[str, list[common.Budget], tuple[str, ...], list[str]]] = [
            ("neither --estimate nor --base", [record("b", 40, T1, ANSWER)], (), []),
            ("no record yet", [], ("--base", "pin"), ["pin"]),
            (
                "an unanswered figure, no grant",
                [record("b", 40, T1)],
                ("--base", "pin"),
                ["pin"],
            ),
            (
                "words that name no pin",
                [record("b", 40, T1, ANSWER)],
                ("--base", "pin"),
                ["pinned it", "catch up"],
            ),
            (
                "words that name pin, a merge asked",
                [record("b", 40, T1, ANSWER)],
                ("--base", "merge"),
                ["pin"],
            ),
        ]
        for what, found, args, words in rows:
            self.route(None, *found)
            before = self.file()
            code, out = self.budget(*args, words=words)
            self.ok(
                f"{what}: exit 2, nothing written",
                code == REFUSED and self.file() == before,
                out,
            )
            self.ok(f"{what}: says why", out.startswith("--budget: "), out)
            if not args:
                self.ok("the --estimate line", out.strip() == need, out)


def asked(
    path: Path, question: str, header: str, answer: str = "Yes", at: str = SAID
) -> None:
    """The user's answer to an AskUserQuestion of question under header, at `at`."""
    said = f'Your questions have been answered: "{question}"="{answer}"'
    result: dict[str, object] = {
        "questions": [{"question": question, "header": header, "options": []}],
        "answers": {question: answer},
    }
    _ = path.write_text(
        jline(
            {
                "type": "user",
                "timestamp": at,
                "toolUseResult": result,
                "message": {
                    "role": "user",
                    "content": [
                        {"type": "tool_result", "tool_use_id": "q", "content": said}
                    ],
                },
            }
        )
        + "\n"
    )


class HeaderAnswer(Budgets):
    """AC-P14-2-21: a question whose header names the budget answers its figure."""

    def test_header_names_the_budget(self) -> None:
        """A "Budget" or label header counts; a design header does not."""
        path = self.T / "lead.jsonl"
        for header, counts in (("Budget", True), ("route-b", True), ("Design", False)):
            asked(path, "Go ahead with 40M for the rest?", header)
            got = transcript.turn_answer([path], 40, "route-b")
            self.ok(
                f"header {header}: " + ("counts" if counts else "does not count"),
                (got == SAID) == counts,
                got,
            )
        asked(path, "Go ahead?", "Budget", answer="Yes")
        got = transcript.turn_answer([path], 40, "route-b")
        self.ok("a Budget header without the figure: no answer", got is None, got)

    def test_the_ask_names_the_header(self) -> None:
        """`--budget`'s ask and the dispatch hold say what the question must hold."""
        holds = "or the label in its header"
        self.route(None, record("b", 40, T1))
        _, out = self.budget("--estimate", "40")
        self.ok("--budget's ask", holds in out, out)
        self.held("the dispatch hold", 1, want=True, why=holds)


class RouteWide(Budgets):
    """AC-P14-2-22: an `all` record counts every phase while it stands."""

    def dispatch_as(self, name: str, spent_m: float) -> tuple[str, list[object]]:
        """The hold's output on dispatch name at spent_m M, and spend's phase args."""
        from dsp_route import holds  # lazily (TID253)

        event = {"tool_name": "Agent", "tool_input": {"name": name}}
        entry = {
            "marker": str(self.T / "dsp-route-x.json"),
            "planning_dir": str(self.T),
        }
        out = io.StringIO()
        with (
            mock.patch.object(holds, "spend", return_value=spent_m * 1e6) as spend,
            mock.patch.object(holds, "leads", return_value=[]),
            mock.patch.object(holds, "base_hold", return_value=None),
            mock.patch.object(holds, "_answer", return_value=None),
            mock.patch.object(holds, "first_finished", return_value=None),
            mock.patch.object(holds, "eta", return_value=""),
            contextlib.redirect_stdout(out),
        ):
            _ = holds.gate_dispatch(
                event, cast("common.RegistryEntry", cast("object", entry))
            )
        return out.getvalue(), [c.args[2] for c in spend.call_args_list]

    def test_all_record_stands_for_every_phase(self) -> None:
        """Another phase's dispatch passes; spend counts all; the phase record waits."""
        per_phase = record("b", 10, T1, ANSWER)
        route_wide = record("b", 100, T2, ANSWER)
        route_wide["phase"] = "all"
        self.route(None, per_phase)
        out, _ = self.dispatch_as("exec-p2-01-g1", 1)
        self.ok("no all record: another phase is held", '"deny"' in out, out)
        self.route(None, per_phase, route_wide)
        found = common.budgets(self.T, {}, "1")
        self.ok("budgets(): the all record only", found == [route_wide], found)
        out, scopes = self.dispatch_as("exec-p2-01-g1", 20)
        self.ok("another phase passes at 20M", '"deny"' not in out, out)
        self.ok("spend counts every phase", scopes == ["all"], scopes)

    def test_spend_counts_every_phase(self) -> None:
        """spend(…, "all") counts each phase's agents; a phase counts its own."""
        import usage_report  # lazily (TID253)

        agents = [
            {"name": "exec-p1-01-g1", "units": 1.0},
            {"name": "exec-p2-01-g1", "units": 2.0},
        ]
        cost: tuple[object, ...] = ({"units": 0.0, "idle": 0.0}, agents, [])
        with mock.patch.object(usage_report, "route_cost", return_value=cost):
            mine = spending.spend([self.T / "lead.jsonl"], T1, "1")
            every = spending.spend([self.T / "lead.jsonl"], T1, "all")
        self.ok("phase 1: its own agent", mine == 1.0, mine)
        self.ok("all: both phases", every == 3.0, every)  # noqa: PLR2004

    def test_record_all(self) -> None:
        """`--phase all` records a route-wide figure on a phase-1 route."""
        self.route(None)
        code, out = self.budget("--estimate", "100", "--phase", "all")
        last = common.budgets(self.T, {}, "1")[-1]
        self.ok(
            "exit 0, phase all",
            code == 0 and last.get("phase") == "all",
            (out, last),
        )
        code, out = self.budget("--estimate", "100", "--phase", "2")
        self.ok("another phase is still refused", code == REFUSED, out)


LEDGER = "route_state.py (hook): the decision ledger fails"


class LedgerLines(Records):
    """AC-P14-2-23: the ledger hold lists 10 lines, once a turn, without Coverage."""

    def ledger(self, fails: str | None = None, told: Sequence[str] = ()) -> str | None:
        """The ledger hold on an `exec-` dispatch, the turn's tool_result texts told.

        Each round fails with fails; None runs the real check.
        """
        from dsp_route import holds  # lazily (TID253)

        event = {
            "tool_name": "Agent",
            "tool_input": {"name": "exec-p1-01-g1"},
            "session_id": "s",
        }
        entry = {
            "marker": str(self.T / "dsp-route-x.json"),
            "planning_dir": str(self.T),
        }
        with contextlib.ExitStack() as stack:
            _ = stack.enter_context(
                mock.patch.object(holds, "turn_results", return_value=list(told))
            )
            if fails is not None:
                _ = stack.enter_context(
                    mock.patch.object(holds, "round_fails", return_value=fails)
                )
            return holds.ledger_hold(
                event, cast("common.RegistryEntry", cast("object", entry))
            )

    def round(self, text: str) -> Path:
        """Phase 1's review round `rev` with index text."""
        r = self.T / "decisions/phase1/rev"
        r.mkdir(parents=True, exist_ok=True)
        _ = (r / "00-index.md").write_text(text)
        return r

    def test_ten_lines_and_the_rest_counted(self) -> None:
        """25 failing lines print 10 and "and 15 more"; a second dispatch one line."""
        import decision_check  # lazily (TID253)

        self.route(None)
        r = self.round(index("| S1 | **x** | U2 |"))
        script = Path(decision_check.__file__).resolve()
        lines = "\n".join(f"FAIL  line {i}" for i in range(1, 26))
        out = self.ledger(lines) or ""
        self.ok(
            "the first 10 lines",
            "FAIL  line 10\n" in out and "FAIL  line 11" not in out,
            out,
        )
        self.ok(
            "and 15 more",
            out.endswith(f"and 15 more; run {script} {r}"),
            out,
        )
        told = [f"PreToolUse:Agent hook error: {LEDGER} `{script} {r}` — fix…"]
        out = self.ledger(lines, told) or ""
        self.ok(
            "a second dispatch in the turn: one line",
            out == f"the decision ledger still fails {script} {r} (listed above)",
            out,
        )
        other = [f"PreToolUse:Agent hook error: {LEDGER} `{script} {r}-b` — fix…"]
        out = self.ledger(lines, other) or ""
        self.ok("another round's listing: listed again", "FAIL  line 1\n" in out, out)
        out = self.ledger("FAIL  one\nFAIL  two") or ""
        self.ok("2 lines: all, no count", "more; run" not in out, out)

    def test_coverage_only_round(self) -> None:
        """A round missing only Coverage passes `exec-`; the review post is held."""
        from dsp_route import holds  # lazily (TID253)

        self.route(None)
        head = "> **Review**: `1111111..2222222` — a merge request into main\n"
        text = index("| S1 | **x** | U2 |").replace("# Phase 1\n", f"# Phase 1\n{head}")
        r = self.round(text)
        marker: dict[str, object] = {"args": [str(self.T), "--phase", "1"]}
        whole = holds.round_fails(r, marker) or ""
        self.ok("the round fails on Coverage alone", "Coverage" in whole, whole)
        self.ok(
            "without Coverage it passes",
            holds.round_fails(r, marker, coverage=False) is None,
        )
        out = self.ledger()
        self.ok("the exec- dispatch passes", out is None, out)
        entry = {
            "marker": str(self.T / "dsp-route-x.json"),
            "planning_dir": str(self.T),
        }
        posted = holds.review_hold(cast("common.RegistryEntry", cast("object", entry)))
        self.ok("the review post is held", "Coverage" in (posted or ""), posted)


class TurnResults(Records):
    """The tool_result texts of the lead's current turn, read by the ledger hold."""

    def test_only_the_current_turn(self) -> None:
        """A tool_result before the newest end_turn is not the turn's."""
        sid = "0" * 8 + "-0000-0000-0000-" + "0" * 12
        d = self.T / "projects/p"
        d.mkdir(parents=True)

        def result(text: str) -> str:
            return jline(
                {
                    "type": "user",
                    "message": {
                        "role": "user",
                        "content": [
                            {"type": "tool_result", "tool_use_id": "t", "content": text}
                        ],
                    },
                }
            )

        end = jline(
            {"type": "assistant", "message": {"stop_reason": "end_turn", "content": []}}
        )
        _ = (d / f"{sid}.jsonl").write_text(
            "\n".join([result("old"), end, result("new")]) + "\n"
        )
        with mock.patch.object(transcript, "PROJECTS", self.T / "projects"):
            got = transcript.turn_results(sid)
            none = transcript.turn_results("*")
        self.ok("the current turn's only", got == ["new"], got)
        self.ok("no transcript for a glob id", none == [], none)


class EtaAndFit(Records):
    """AC-P14-4-17: the ETA says what it is, and the fit never says 0."""

    def eta_out(self, name: str, spans: Sequence[tuple[str, float]]) -> str:
        """The hold's output on an allowed dispatch name, these agents finished."""
        from dsp_route import holds  # lazily (TID253)

        self.route(None, record("b", 40, T1, ANSWER))
        event = {"tool_name": "Agent", "tool_input": {"name": name}}
        entry = {
            "marker": str(self.T / "dsp-route-x.json"),
            "planning_dir": str(self.T),
        }
        out = io.StringIO()
        with (
            mock.patch.object(holds, "spend", return_value=1e6),
            mock.patch.object(holds, "leads", return_value=[]),
            mock.patch.object(holds, "base_hold", return_value=None),
            mock.patch.object(holds, "finished_spans", return_value=list(spans)),
            contextlib.redirect_stdout(out),
        ):
            _ = holds.gate_dispatch(
                event, cast("common.RegistryEntry", cast("object", entry))
            )
        return out.getvalue()

    def test_eta_lines(self) -> None:
        """An ETA names its median; none without a finished agent or for a review."""
        one = [("exec-p1-01-g1", 20.0)]
        out = self.eta_out("exec-p1-02-g1", one)
        self.ok(
            "one finished group: the route median",
            "ETA exec-p1-02-g1: about 20 min, the route median" in out,
            out,
        )
        out = self.eta_out("exec-p1-01-g2", one)
        self.ok("its own lane's: the lane median", "the lane median" in out, out)
        out = self.eta_out("exec-p1-02-g1", [])
        self.ok("none finished: no output at all", out == "", out)
        for name in ("verify-R1", "review-p1", "hunt-env"):
            out = self.eta_out(name, one)
            self.ok(f"{name}: no ETA", out == "", out)

    def test_zero_fit(self) -> None:
        """A fit of 0 tasks prints `under one task fits`, never `about 0 tasks`."""
        import usage_report  # lazily (TID253)
        from dsp_route import budget  # lazily (TID253)

        self.route(None)
        agent = {"name": "exec-p1-01-g1", "last": T1}
        out = io.StringIO()
        with (
            mock.patch.object(budget, "leads", return_value=[self.T / "lead.jsonl"]),
            mock.patch.object(usage_report, "subagents", return_value=[agent]),
            mock.patch.object(usage_report, "group_stats", return_value={}),
            mock.patch.object(
                usage_report, "task_fit", return_value={"fit": 0, "groups": 1}
            ),
            contextlib.redirect_stdout(out),
        ):
            budget._print_fit(  # noqa: SLF001  # pyright: ignore[reportPrivateUsage]
                budget.BudgetArgs(), self.T / "dsp-route-x.json"
            )
        said = out.getvalue()
        self.ok(
            "under one task fits",
            "measured fit: under one task fits a group (this route's 1 group)" in said
            and "about 0 tasks" not in said,
            said,
        )
