# SPDX-License-Identifier: MIT
"""Pre-push review rounds, counted per branch in `<planning-dir>/review-rounds.json`.

A review dispatch is told from the path its prompt names, or the pair's names; a round
is the dispatches at one HEAD until its verdict is written; a cycle ends only when the
branch moves on a far remote.
"""

import fcntl
import json
import multiprocessing
import multiprocessing.synchronize
import re
import shutil
import subprocess
import time
import tomllib
from pathlib import Path
from typing import cast

from typing_extensions import override

import support
from support import PY, RS, ev, human, jline, ts, used
from test_gate_rulings import REFUSED, SID, asked, ended, question, stamp, typed
from test_route_budget import teammate_idle
from test_route_grants import answer_line

PYPROJECT = support.PLUGIN.parents[1] / "pyproject.toml"
HEADS = 5  # the HEADs the parallel records go to, two seats each
CAP = 3  # the rounds a cycle has before the user is asked
DENIED = "deny:review round 4 on main"
ROUNDS = "review-rounds.json"
REVIEW = "Review the branch; write your report to {p}/reviews/{stem}/state.md"
# A sitecustomize that makes usage_report.route_cost raise once the hook imports it.
RAISING_COST = """\
import importlib.abc, importlib.util, sys

class Finder(importlib.abc.MetaPathFinder):
    def find_spec(self, name, path, target=None):
        if name != "usage_report":
            return None
        sys.meta_path.remove(self)
        spec = importlib.util.find_spec(name)
        run = spec.loader.exec_module

        def exec_module(module):
            run(module)

            def route_cost(*a, **k):
                raise OSError("unreadable transcript")

            module.route_cost = route_cost

        spec.loader.exec_module = exec_module
        return spec

sys.meta_path.insert(0, Finder())
"""


def _record_pair(
    planning: Path, go: "multiprocessing.synchronize.Event", head: str, seat: str
) -> None:
    """Record seat's dispatch at head once go is set."""
    from dsp_route import rounds

    _ = go.wait()
    cyc = rounds.Cycle("main", [], head)
    rounds.record_round(planning, cyc, f"p1-push{int(head[:8], 16)}", seat)


class Rounds(support.Route):
    """s1's route on R with a budget recorded and answered, so a pair's hunt passes."""

    @override
    @classmethod
    def setUpClass(cls) -> None:
        """Record an answered budget of phase 1, the lead's prompt before it."""
        super().setUpClass()
        _ = cls.write(cls.LEAD, human(-3600) + "\n")
        record = {
            "label": "w1",
            "estimate": 100,
            "phase": "1",
            "at": ts(-600),
            "session": "s1",
            "answered": ts(-590),
        }
        _ = cls.write(cls.P / "route-budget.json", json.dumps({"budgets": [record]}))

    @override
    def setUp(self) -> None:
        """No rounds recorded and no verdicts; R's config restored after the test."""
        (self.P / ROUNDS).unlink(missing_ok=True)
        shutil.rmtree(self.P / "reviews", ignore_errors=True)
        config = self.R / ".git/config"
        self.addCleanup(config.write_bytes, config.read_bytes())

    def agent(self, name: str, prompt: str = "") -> str:
        """A PreToolUse of the lead's Agent call that dispatches name with prompt."""
        tool = json.dumps({"name": name, "prompt": prompt})
        return ev(
            "PreToolUse",
            "s1",
            f'"tool_name":"Agent","tool_input":{tool},'
            f'"tool_use_id":"t1","transcript_path":"{self.LEAD}"',
        )

    def review(self, name: str, stem: str) -> str:
        """A dispatch of name whose prompt names the review directory of stem."""
        return self.agent(name, REVIEW.format(p=self.P, stem=stem))

    def allowed(self, event: str) -> str:
        """The hook runs event and decides nothing; its output."""
        out = self.hook_out(event).out
        self.ok(f"allowed  {event[-160:]}", "permissionDecision" not in out, out)
        return out

    def recorded(self) -> list[dict[str, object]]:
        """The rounds review-rounds.json holds; [] when it is absent."""
        path = self.P / ROUNDS
        if not path.exists():
            return []
        data = cast("dict[str, object]", json.loads(path.read_text()))
        return cast("list[dict[str, object]]", data["rounds"])

    def new_head(self) -> str:
        """A new commit on R's main, its SHA."""
        _ = self.git("-C", self.R, "commit", "-q", "--allow-empty", "-m", "x")
        return self.rev(self.R)


class ReviewRounds(Rounds):
    """What a review dispatch is, and its rounds recorded under the file's lock."""

    def test_dispatch_recognised(self) -> None:
        """AC-P14-4-1: a pre-push review is recorded; a hunt or an MR review is not."""
        _ = self.new_head()
        for event in (
            self.agent("hunt-r1-a", f"Find bugs; write to {self.P}/hunt/r1/a.md"),
            self.agent("rev-spec", f"Write {self.P}/reviews/p1-spec/state.md"),
            self.agent("exec-p1-01-a", f"Fix {self.P}/reviews/p1-push1/state.md"),
            self.agent("rev-mr", "Review merge request 12 against its ticket"),
        ):
            _ = self.hook_out(event)
        self.ok("no review dispatch: no round", self.recorded() == [], self.recorded())
        head = self.new_head()
        _ = self.allowed(self.review("rev-a", "p1-push1"))
        got = self.recorded()
        self.ok(
            "rev-a naming reviews/p1-push1/: round 1 of stem p1-push1",
            [(r["stem"], r["head"], r["seats"]) for r in got]
            == [("p1-push1", head, ["rev-a"])],
            got,
        )
        head = self.new_head()
        _ = self.allowed(self.agent("hunt-state-p1-push1", "Review the branch's state"))
        got = self.recorded()
        self.ok(
            "the pair's name, no path: stem ?",
            [(r["stem"], r["head"]) for r in got][-1:] == [("?", head)],
            got,
        )
        from dsp_route import rounds

        planning = self.T / "message"
        planning.mkdir(exist_ok=True)
        rnd: dict[str, object] = {"branch": "main", "onto": [], "head": head}
        rnd |= {"at": ts(-100), "stem": "p1-push3", "seats": ["rev-b"]}
        state = {"rounds": [rnd]}
        _ = self.write(planning / ROUNDS, json.dumps(state))
        verdict = planning / "reviews/p1-push3-verdict.md"
        _ = self.write(verdict, "blocking=0\n")
        message = {"tool_name": "SendMessage", "tool_input": {"to": "rev-b"}}
        got_stem = rounds.review_dispatch(message, planning)
        self.ok("a message to a closed round's seat: its stem", got_stem == "p1-push3")
        self.touch(verdict, -200)
        got_stem = rounds.review_dispatch(message, planning)
        self.ok("a message to an open round's seat: none", got_stem is None, got_stem)
        tool = cast(
            "dict[str, dict[str, object]]",
            tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))["tool"],
        )
        contracts = cast("list[dict[str, object]]", tool["importlinter"]["contracts"])
        layers = next(
            cast("list[str]", c["layers"])
            for c in contracts
            if c.get("type") == "layers"
        )
        names = [[n.strip() for n in layer.split("|")] for layer in layers]
        at = next(i for i, n in enumerate(names) if "report" in n)
        self.ok(
            "rounds alone in a layer below the one holding report",
            "rounds" in layers and at < layers.index("rounds"),
            layers,
        )

    def test_parallel_records(self) -> None:
        """AC-P14-4-2: dispatches at once lose no seat and split no round."""
        head = self.new_head()
        procs = [
            subprocess.Popen(
                [PY, RS, "--hook"],
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env=self.env,
                text=True,
            )
            for _ in range(2)
        ]
        for proc, name in zip(
            procs, ("hunt-state-p1-push1", "hunt-product-p1-push1"), strict=True
        ):
            assert proc.stdin is not None
            _ = proc.stdin.write(self.review(name, "p1-push1") + "\n")
            proc.stdin.close()
        codes = [p.wait(timeout=120) for p in procs]
        got = self.recorded()
        self.ok(
            "the pair at one HEAD: one round, both seats",
            codes == [0, 0]
            and [(r["head"], sorted(cast("list[str]", r["seats"]))) for r in got]
            == [(head, ["hunt-product-p1-push1", "hunt-state-p1-push1"])],
            (codes, got),
        )
        from dsp_route import rounds

        planning = self.T / "parallel"
        planning.mkdir(exist_ok=True)
        fork = multiprocessing.get_context("fork")
        go = fork.Event()
        writers = [
            fork.Process(
                target=_record_pair, args=(planning, go, f"{h + 1:040x}", seat)
            )
            for h in range(HEADS)
            for seat in ("a", "b")
        ]
        for w in writers:
            w.start()
        go.set()
        for w in writers:
            w.join()
        kept = rounds.load(planning)["rounds"]
        whole = [r for r in kept if sorted(cast("list[str]", r["seats"])) == ["a", "b"]]
        self.ok(
            f"{len(whole)} whole rounds of {HEADS}",
            len(kept) == len(whole) == HEADS and all(w.exitcode == 0 for w in writers),
            kept,
        )

    def test_count_survives_resets(self) -> None:
        """AC-P14-4-7: only the branch moving on a far remote starts a new cycle.

        Past the third round a new stem is the fourth round of the same cycle, held.
        """
        for n in range(2, 2 + CAP):
            _ = self.new_head()
            _ = self.allowed(self.review("rev-a", f"p1-push{n}"))
        for n in range(2 + CAP, 10):
            _ = self.new_head()
            _ = self.hook(DENIED, self.review("rev-a", f"p1-push{n}"))
        got = self.recorded()
        self.ok(
            "stems p1-push2 … p1-push9 at new HEADs: one cycle, held past round 3",
            len(got) == CAP and all(r["onto"] == [] for r in got),
            got,
        )
        _ = self.py(RS, self.P, "--phase", "1", "--repo", self.R, "--end", merge=True)
        _ = self.activate_route()
        self.ok("--end, then --activate: the file kept", len(self.recorded()) == CAP)
        _ = self.hook(DENIED, self.review("rev-a", "p1-push10"))
        main = self.rev(self.R)
        for name, url in (
            ("nf", f"file://{self.T}/x.git"),
            ("np", f"{self.T}/y.git"),
            ("nl", "http://127.0.0.1/r.git"),
        ):
            _ = self.git("-C", self.R, "remote", "add", name, url)
            _ = self.git("-C", self.R, "update-ref", f"refs/remotes/{name}/main", main)
        _ = self.new_head()
        _ = self.hook(DENIED, self.review("rev-a", "p1-push10"))
        got = self.recorded()
        self.ok(
            "a file:, local-path or loopback remote moved: the same cycle, held",
            len(got) == CAP and got[-1]["onto"] == [],
            got,
        )
        _ = self.git("-C", self.R, "remote", "add", "far", "https://example.net/r.git")
        _ = self.git("-C", self.R, "update-ref", "refs/remotes/far/main", main)
        _ = self.new_head()
        _ = self.allowed(self.review("rev-a", "p1-push11"))
        got = self.recorded()
        self.ok(
            "a far remote's branch moved: a new cycle, the old rounds dropped",
            [(r["stem"], r["onto"]) for r in got] == [("p1-push11", [main])],
            got,
        )
        _ = self.git("-C", self.R, "remote", "add", "pr", "http://127.0.0.1/p.git")
        _ = self.git(
            "-C", self.R, "config", "remote.pr.pushurl", "https://example.net/p.git"
        )
        moved = self.rev(self.R)
        _ = self.git("-C", self.R, "update-ref", "refs/remotes/pr/main", moved)
        _ = self.new_head()
        _ = self.allowed(self.review("rev-a", "p1-push12"))
        got = self.recorded()
        self.ok(
            "a pushurl rewriting a near URL to a far one counts as far",
            [(r["stem"], r["onto"]) for r in got]
            == [("p1-push12", sorted([main, moved]))],
            got,
        )

    def test_absent_and_stale_file(self) -> None:
        """AC-P14-4-11: no file or an unreadable one starts at round 1; the report.

        The plain report names the rounds and each answer's quote, and says nothing of
        rounds without the file.
        """
        from dsp_route import rounds

        plain = (RS, self.P, "--phase", "1", "--repo", self.R)
        out = self.py(*plain, merge=True).out
        self.ok("no file: no rounds line", "review rounds" not in out, out)
        head = self.new_head()
        _ = self.allowed(self.review("rev-a", "p1-push1"))
        got = self.recorded()
        self.ok("no file: round 1", [r["head"] for r in got] == [head], got)
        _ = self.write(self.P / ROUNDS, "{not json")
        head = self.new_head()
        _ = self.allowed(self.review("rev-a", "p1-push2"))
        got = self.recorded()
        self.ok("an unparsable file: round 1", [r["head"] for r in got] == [head], got)
        cyc = rounds.cycle(self.R, self.P)
        assert cyc is not None
        _ = rounds.add_answer(self.P, cyc, "more", "one more round", ts(-5))
        out = self.py(*plain, merge=True).out
        self.ok(
            "the report names the rounds and the answer's quote",
            "review rounds: 1 of 4 on main" in out and '"one more round"' in out,
            out,
        )


def _reason(out: str) -> str:
    """The permission reason a hook's output gives; "" without one."""
    spec = cast("dict[str, dict[str, object]]", json.loads(out or "{}"))
    return str(spec.get("hookSpecificOutput", {}).get("permissionDecisionReason", ""))


class Capped(Rounds):
    """Rounds made at new HEADs, seat spend and verdicts for the cap's tests."""

    def rounds_at(self, count: int, *seats: str) -> list[str]:
        """Rounds 1 … count at new HEADs, each dispatched to seats; the HEADs."""
        heads: list[str] = []
        for k in range(1, count + 1):
            heads.append(self.new_head())
            for seat in seats:
                _ = self.allowed(self.review(seat, f"p1-push{k}"))
        return heads

    def seat_spend(self, name: str, tokens: int) -> None:
        """A transcript of the lead's agent name, tokens used after the rounds began."""
        subagents = self.LEAD.parent / self.LEAD.stem / "subagents"
        _ = self.write(subagents / f"agent-{name}.jsonl", used(60, name, tokens) + "\n")
        _ = self.write(subagents / f"agent-{name}.meta.json", jline({"name": name}))
        self.addCleanup(shutil.rmtree, subagents, ignore_errors=True)

    def verdict(self, stem: str, blocking: int) -> Path:
        """The verdict of stem, written after every dispatch so far."""
        path = self.write(
            self.P / f"reviews/{stem}-verdict.md", f"blocking={blocking}\n"
        )
        self.touch(path, 2)
        return path


class RoundCap(Capped):
    """The fourth round is the user's to allow; from the third, a delta-only line."""

    def test_fourth_round_denied(self) -> None:
        """AC-P14-4-3: a fourth round is held, its findings and spend named."""
        heads = self.rounds_at(3, "rev-a", "rev-b")
        _ = self.allowed(self.review("rev-c", "p1-push3"))
        self.seat_spend("rev-a", 2_000_000)
        report = self.write(self.P / "reviews/p1-push3/state.md", "findings\n")
        verdict = self.verdict("p1-push3", 2)
        head = self.new_head()
        out = self.hook(DENIED, self.review("rev-a", "p1-push4"))
        reason = _reason(out)
        want = (
            f"{verdict}: blocking=2",
            f"the newest round's reports: {report}",
            ", ".join(h[:12] for h in heads),
            "review seats 2.0M over 3 rounds",
            "--review off --quote",
            "--review more --quote",
            "--review rethink --quote",
        )
        self.ok(
            "the deny names the verdict, reports, heads, spend and commands",
            all(w in reason for w in want)
            and re.search(r"the route \d+\.\dM since round 1", reason),
            reason,
        )
        _ = self.hook(DENIED, self.review("rev-b", "p1-push4"))
        got = self.recorded()
        self.ok(
            "the held round records nothing",
            [r["head"] for r in got] == heads and head not in heads,
            got,
        )

    def test_unreadable_spend_still_denied(self) -> None:
        """A fourth round is held when its message's spend cannot be read."""
        _ = self.rounds_at(3, "rev-a")
        _ = self.verdict("p1-push3", 1)
        _ = self.new_head()
        shim = self.T / "cost-shim"
        _ = self.write(shim / "sitecustomize.py", RAISING_COST)
        out = self.hook(
            DENIED,
            self.review("rev-a", "p1-push4"),
            env={"PYTHONPATH": str(shim)},
        )
        self.ok(
            "the unread parts say so",
            "review seats unreadable" in _reason(out)
            and "the route unreadable" in _reason(out),
            out,
        )

    def test_verdict_stamp_count(self) -> None:
        """The hold reads the blocking count from a verdict's one-line stamp."""
        _ = self.rounds_at(3, "rev-a")
        stamp = f"reviewed={'a' * 40} base={'b' * 40} blocking=3\n"
        verdict = self.write(
            self.P / "reviews/p1-push3-verdict.md", stamp + "# Seven-sins verdict\n"
        )
        self.touch(verdict, 2)
        _ = self.new_head()
        reason = _reason(self.hook(DENIED, self.review("rev-a", "p1-push4")))
        self.ok(
            "the hold names the stamp's count",
            f"{verdict}: blocking=3" in reason,
            reason,
        )

    def test_verdict_read_in_linear_time(self) -> None:
        """A verdict line of many key=value words without a count holds at once."""
        _ = self.rounds_at(3, "rev-a")
        verdict = self.verdict("p1-push3", 1)
        _ = self.new_head()
        event = self.review("rev-a", "p1-push4")
        t0 = time.monotonic()
        _ = self.hook(DENIED, event)
        bound = 10 * (time.monotonic() - t0) + 2
        _ = self.write(verdict, " ".join(["a=b=c"] * 40) + "\n")
        self.touch(verdict, 2)
        try:
            r = self.py(RS, "--hook", input=event + "\n", merge=True, timeout=bound)
        except subprocess.TimeoutExpired:
            self.fail(f"the hold took over {bound:.1f} s on a verdict without a count")
        self.ok(
            "the hold says the count is unread",
            f"{verdict}: blocking=?" in _reason(r.out),
            r.out,
        )

    def test_same_head_after_verdict(self) -> None:
        """AC-P14-4-4: past its verdict, a dispatch at a round's HEAD is a new round."""
        _ = self.rounds_at(3, "rev-a")
        _ = self.verdict("p1-push3", 0)
        _ = self.hook(DENIED, self.review("rev-b", "p1-push3"))
        (self.P / ROUNDS).unlink()
        _ = self.rounds_at(2, "rev-a")
        _ = self.new_head()
        _ = self.allowed(self.agent("hunt-state-p1-push3", "Review the state"))
        _ = self.verdict("p1-push3", 0)
        _ = self.allowed(self.agent("hunt-product-p1-push3", "Review the product"))
        got = self.recorded()
        self.ok(
            "a round known by name alone never closes by a verdict",
            [(r["stem"], len(cast("list[str]", r["seats"]))) for r in got][2:]
            == [("?", 2)],
            got,
        )

    def message(self, to: str) -> str:
        """A PreToolUse of the lead's SendMessage call to agent to."""
        return ev(
            "PreToolUse",
            "s1",
            '"tool_name":"SendMessage",'
            f'"tool_input":{{"to":"{to}","message":"go on"}},'
            f'"tool_use_id":"m1","transcript_path":"{self.LEAD}"',
        )

    def test_message_assignment(self) -> None:
        """AC-P14-4-5: a message to a closed round's seat is a review round, capped."""
        heads = self.rounds_at(2, "rev-a", "rev-b")
        heads.append(self.new_head())
        _ = self.allowed(self.message("rev-a"))
        got = self.recorded()
        self.ok("its round open: nothing counted", len(got) == len(heads) - 1, got)
        # the verdict written after round 2 began, before this message
        _ = self.write(self.P / "reviews/p1-push2-verdict.md", "blocking=1\n")
        for seat in ("rev-a", "rev-b"):
            _ = self.allowed(self.message(seat))
        got = self.recorded()
        self.ok(
            "its round closed: a new round at HEAD, both seats in it",
            [r["head"] for r in got] == heads
            and (got[-1]["stem"], got[-1]["seats"]) == ("p1-push2", ["rev-a", "rev-b"]),
            got,
        )
        _ = self.new_head()
        _ = self.verdict("p1-push2", 1)
        _ = self.hook(DENIED, self.message("rev-a"))
        got = self.recorded()
        self.ok("the held message records nothing", len(got) == len(heads), got)
        # a recipient its own check refuses gets that deny, not the cap's
        lead = self.LEAD.read_bytes()
        self.addCleanup(self.LEAD.write_bytes, lead)
        ended = {"completedStatus": "failed", "failureReason": "its run failed"}
        self.append(
            self.LEAD, teammate_idle(-30, "rev-b", idleReason="failed", **ended)
        )
        _ = self.hook("deny:rev-b stopped for good", self.message("rev-b"))
        self.seat_spend("rev-a", 150_001)
        _ = self.hook(
            "deny:rev-a is a pre-push review seat at 150k", self.message("rev-a")
        )

    def test_role_keyed_holds(self) -> None:
        """AC-P14-4-10: a recorded seat meets the seat hold, a review the budget."""
        _ = self.rounds_at(1, "rev-a")
        self.seat_spend("rev-a", 150_001)
        _ = self.hook(
            "deny:rev-a is a pre-push review seat at 150k", self.message("rev-a")
        )
        _ = self.hook("silent", self.message("rev-c"))
        budget = self.P / "route-budget.json"
        self.addCleanup(budget.write_bytes, budget.read_bytes())
        budget.unlink()
        _ = self.new_head()
        _ = self.hook("deny:phase 1 has no budget", self.review("rev-b", "p1-push2"))
        got = self.recorded()
        self.ok("the held review records nothing", len(got) == 1, got)
        subagents = self.LEAD.parent / self.LEAD.stem / "subagents"
        _ = self.write(subagents / "agent-r2.meta.json", jline({"name": "rev-b"}))
        _ = self.write(subagents / "agent-r2.jsonl", human(-60) + "\n")
        write = ev(
            "PreToolUse",
            "s1",
            '"agent_id":"r2","tool_name":"Bash",'
            '"tool_input":{"command":"git commit -q --allow-empty -m x"},'
            f'"transcript_path":"{self.LEAD}"',
        )
        _ = self.hook("silent", write)

    def test_round_three_line(self) -> None:
        """AC-P14-4-8: round 3's dispatches are told to review only the delta."""
        heads = self.rounds_at(2, "rev-a", "rev-b")
        out = self.allowed(self.review("rev-a", "p1-push2"))
        self.ok("round 2: no line", "review round" not in out, out)
        head = self.new_head()
        line = (
            f"review round 3 of 3 on main: re-review only the delta "
            f"{heads[-1][:12]}..{head[:12]}, one seat"
        )
        for seat in ("rev-a", "rev-b"):
            out = self.hook(f"/{re.escape(line)}/", self.review(seat, "p1-push3"))
            self.ok(
                f"{seat}: the line, no decision", "permissionDecision" not in out, out
            )


class RoundAnswers(Capped):
    """The user answers the cap with one more round or a rethink, in their words."""

    def lead(self, *lines: str) -> None:
        """The transcript of the lead session SID, holding lines."""
        _ = self.write(self.HOME / f".claude/projects/p/{SID}.jsonl", "\n".join(lines))

    def answer(self, *args: str) -> support.Result:
        """`--activate --review <args>` of phase 1 on R, run by SID."""
        return self.py(
            RS,
            self.P,
            "--phase",
            "1",
            "--repo",
            self.R,
            "--activate",
            "--review",
            *args,
            session=SID,
            merge=True,
        )

    def test_answers_quote_checked(self) -> None:
        """AC-P14-4-6: more allows one round, rethink starts again; words checked."""
        from dsp_route import grants, rounds

        _ = self.rounds_at(3, "rev-a")
        _ = self.verdict("p1-push3", 1)
        _ = self.new_head()
        _ = self.hook(DENIED, self.review("rev-a", "p1-push4"))
        q = question("Review rounds?", [("One more round", "a"), ("Waive", "b")])
        notice = f" The user {grants.AWAY_NOTICE} their keyboard."
        files = (self.MK(self.R), self.P / ROUNDS)
        said = "One more round"
        quoted = ("--quote", said)
        for what, lines, args in (
            ("a lead-offered line", [ended(-100), asked(-60, q)], ("more", *quoted)),
            (
                "a timed-out answer",
                [ended(-100), asked(-60, q), answer_line(-50, q, said, notice)],
                ("more", *quoted),
            ),
            (
                "an earlier turn's words",
                [typed(-200, said), ended(-100)],
                ("rethink", *quoted),
            ),
            ("no --quote", [ended(-100), typed(-50, said)], ("more",)),
        ):
            self.lead(*lines)
            before = support.snapshot(*files)
            r = self.answer(*args)
            self.ok(
                f"{what}: exit 2, the marker and the rounds byte-identical",
                r.code == REFUSED and support.snapshot(*files) == before,
                r.out,
            )
        self.lead(ended(-100), typed(-50, "One more round"))
        r = self.answer("more", "--quote", "One more round")
        self.ok("more: recorded", r.code == 0, r.out)
        _ = self.allowed(self.review("rev-a", "p1-push4"))
        _ = self.verdict("p1-push4", 1)
        _ = self.new_head()
        _ = self.hook("deny:review round 5 on main", self.review("rev-a", "p1-push5"))
        self.lead(ended(-100), typed(-50, "Rethink the change"))
        r = self.answer("rethink", "--quote", "Rethink the change")
        self.ok("rethink: recorded", r.code == 0, r.out)
        _ = self.allowed(self.review("rev-a", "p1-push5"))
        cyc = rounds.cycle(self.R, self.P)
        assert cyc is not None
        got = rounds.count(rounds.load(self.P), cyc)
        self.ok("after a rethink the next dispatch is round 1", got == (1, CAP), got)
        self.lead(ended(-100), typed(-50, "Waive the review"))
        on = self.answer("on")
        self.addCleanup(self.answer, "off", "--quote", "Waive the review")
        r = self.answer("off", "--quote", "Waive the review")
        kinds = [a.get("kind") for a in rounds.load(self.P)["answers"]]
        self.ok(
            "an off in the user's words is a waive",
            on.code == r.code == 0 and kinds == ["more", "rethink", "waive"],
            f"{r.out}\n{kinds}",
        )
        out = self.py(RS, "--help", merge=True).out
        self.ok(
            "--help names more and rethink", "more" in out and "rethink" in out, out
        )

    def test_one_answer_backs_one(self) -> None:
        """AC-P14-4-6: one user answer backs one cap answer; a second answer counts."""
        from dsp_route import rounds

        _ = self.rounds_at(3, "rev-a")
        _ = self.verdict("p1-push3", 1)
        _ = self.new_head()
        said = "One more round"
        end, first = ended(-100), typed(-50, said)
        self.lead(end, first)
        r = self.answer("more", "--quote", said)
        self.ok("the first more: recorded", r.code == 0, r.out)

        def clear(m: support.Marker) -> None:
            _ = cast("dict[str, object]", cast("object", m)).pop("review", None)

        on = self.answer("on")
        self.addCleanup(self.edit_marker, clear)
        files = (self.MK(self.R), self.P / ROUNDS)
        for what, args in (
            ("the same quote again", ("more", "--quote", said)),
            ("a rethink on the same quote", ("rethink", "--quote", said)),
            ("a waive on the same quote", ("off", "--quote", said)),
        ):
            before = support.snapshot(*files)
            r = self.answer(*args)
            self.ok(
                f"{what}: exit 2, says why, nothing recorded",
                on.code == 0
                and r.code == REFUSED
                and "already backs" in r.out
                and support.snapshot(*files) == before,
                r.out,
            )
        cyc = rounds.cycle(self.R, self.P)
        assert cyc is not None
        got = rounds.count(rounds.load(self.P), cyc)
        self.ok("one answer allowed one round", got[1] == CAP + 1, got)
        source = stamp(first)
        self.ok(
            "the answer names its words' at; a run that saw them free records none",
            rounds.backed(rounds.load(self.P), cyc) == {source}
            and not rounds.add_answer(self.P, cyc, "rethink", said, source),
            rounds.load(self.P),
        )
        self.lead(end, first, typed(-20, said))
        r = self.answer("more", "--quote", said)
        got = rounds.count(rounds.load(self.P), cyc)
        self.ok(
            "a second answer in the same words counts",
            r.code == 0 and got[1] == CAP + 2,
            f"{r.out}\n{got}",
        )

    def test_untimed_words_back_none(self) -> None:
        """AC-P14-4-6: words with no timestamp back no cap answer, quoted any times."""
        from dsp_route import rounds

        _ = self.rounds_at(3, "rev-a")
        _ = self.verdict("p1-push3", 1)
        _ = self.new_head()
        said = "One more round"
        untimed = cast("dict[str, object]", json.loads(typed(-50, said)))
        del untimed["timestamp"]
        self.lead(ended(-100), json.dumps(untimed))
        files = (self.MK(self.R), self.P / ROUNDS)
        for what in ("the first more", "the second more"):
            before = support.snapshot(*files)
            r = self.answer("more", "--quote", said)
            self.ok(
                f"{what}: exit 2, says why, nothing recorded",
                r.code == REFUSED
                and "no time" in r.out
                and support.snapshot(*files) == before,
                r.out,
            )
        cyc = rounds.cycle(self.R, self.P)
        assert cyc is not None
        self.ok(
            "an empty source records no answer",
            not rounds.add_answer(self.P, cyc, "more", said, ""),
            rounds.load(self.P),
        )


class Provenance(Rounds):
    """The first review dispatch turns the review hold on, as the dispatch's."""

    def review_field(self) -> dict[str, object] | None:
        """The marker's review, None without one."""
        m = cast("dict[str, object]", json.loads(self.MK(self.R).read_text()))
        return cast("dict[str, object] | None", m.get("review"))

    def kind(self) -> str:
        """The review kind push_guard reads from the route's marker."""
        import push_guard

        route = push_guard.Guard("s1", review_skip=False).route(str(self.MK(self.R)))
        assert route is not None
        return route.kind

    def test_dispatch_turns_review_on(self) -> None:
        """AC-P14-4-9: a dispatch writes review.by dispatch, under the marker's lock."""

        def clear(m: support.Marker) -> None:
            for k in ("review", "sins", "sins_prior"):
                _ = cast("dict[str, object]", cast("object", m)).pop(k, None)

        self.addCleanup(self.edit_marker, clear)
        self.edit_marker(clear)
        _ = self.new_head()
        lock = self.MK(self.R).with_name(self.MK(self.R).name + ".lock")
        before = self.MK(self.R).read_bytes()
        event = self.review("rev-a", "p1-push1") + "\n"
        with lock.open("a") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            proc = subprocess.Popen(
                [PY, RS, "--hook"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                env=self.env,
                text=True,
            )
            assert proc.stdin is not None
            _ = proc.stdin.write(event)
            proc.stdin.close()
            time.sleep(1.0)
            held = self.MK(self.R).read_bytes() == before and proc.poll() is None
            fcntl.flock(f, fcntl.LOCK_UN)
        assert proc.stdout is not None
        with proc.stdout as stream:
            out = cast("str", stream.read())
        _ = proc.wait(timeout=60)
        self.ok("the hook's write waits on the marker's lock", held, out)
        got = self.review_field() or {}
        self.ok(
            "the first review dispatch writes review.by dispatch and the agent",
            got.get("by") == "dispatch" and got.get("agent") == "rev-a",
            f"{out}\n{got}",
        )
        self.ok("a dispatch's review is named so", self.kind() == "pre-push review")
        self.gated()
        r = self.pre_push()
        self.ok(
            "an unreviewed push is held naming the review",
            r.code != 0 and "not reviewed:" in r.out,
            r.out,
        )
        self.edit_marker(clear)
        r = self.activate_route("--review", "on")
        got = self.review_field() or {}
        self.ok("--review on is the user's", got.get("by") == "user", f"{r.out}\n{got}")
        self.edit_marker(
            lambda m: cast("dict[str, object]", cast("object", m)).update(
                review={"at": ts(-60), "prior": []}
            )
        )
        self.ok("no by reads the user's: the pair", self.kind() == "pre-push pair")

    def gated(self) -> None:
        """A passing gate log of R's HEAD."""
        head = self.rev(self.R)
        _ = self.write(self.P / "lanes/prov-gate.log", f"sha={head} dirty=0\nexit=0\n")

    def pre_push(self) -> support.Result:
        """push_guard as git's pre-push hook in R, main to a new remote branch."""
        line = f"refs/heads/main {self.rev(self.R)} refs/heads/main {'0' * 40}\n"
        return self.py(
            support.GUARD,
            "--pre-push",
            "origin",
            str(self.T / "nowhere.git"),
            input=line,
            cwd=self.R,
            merge=True,
            env={"CLAUDE_CODE_SESSION_ID": "s1"},
        )
