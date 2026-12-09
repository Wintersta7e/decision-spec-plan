# SPDX-License-Identifier: MIT
"""push_guard.py's checks past the gate log.

The seven-sins verdict a `--sins on` route needs on a gated push (F70), the pre-push
pair's verdict a `--review on` route needs, and the CI harness log a route that names
one needs (F90).
"""

import itertools
import json
import re
import shutil
import unittest
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import ClassVar, cast

from typing_extensions import override

import support
from support import GUARD, RS, Result, grep, grep_file
from test_gate_rulings import (
    QUOTE_MISSING,
    SID,
    answered,
    asked,
    ended,
    question,
    typed,
)
from test_git_deadline import RUNNER

HELD = 2  # the exit code of a held push


def gate_logs(cls: type[support.Route]) -> None:
    """The gate logs the gate-log section leaves: main red, dirty, then green."""
    lanes, main = cls.P / "lanes", cls.MAIN
    _ = cls.write(lanes / "red-gate.log", f"sha={main} dirty=0\n...\nexit=1\n")
    _ = cls.write(lanes / "dirty-gate.log", f"sha={main} dirty=3\n...\nexit=0\n")
    _ = cls.write(lanes / "wave1-int-gate.log", f"sha={main} dirty=0\nok\nexit=0\n")


class SinsReview(support.Route):
    """A rung alone asks no review; --sins on also asks a seven-sins verdict.

    --sins on is L's phase end, or the user asked: a gated push then also needs a
    seven-sins verdict (failure-modes F70).
    """

    @override
    @classmethod
    def setUpClass(cls) -> None:
        """Leave the gate logs of the gate-log section."""
        super().setUpClass()
        gate_logs(cls)

    def act(
        self, *extra: str, phase: str = "1", repo: bool = True, session: str = "s1"
    ) -> Result:
        """`--activate` of phase by session, --repo R and sections unless not repo."""
        args: list[object] = [self.P, "--phase", phase]
        if repo:
            args += ["--repo", self.R, "--sections", "1-"]
        return self.py(RS, *args, "--activate", *extra, session=session)

    def verdict(self, *lines: str) -> None:
        """The review verdict file, one review header before each line."""
        # printf '# pre-push review\n%s\n' "$@": the format repeats for each line
        _ = self.write(
            self.P / "reviews/w2-verdict.md",
            "".join(f"# pre-push review\n{line}\n" for line in lines),
        )

    def delta(self, start: str, end: str, stem: str = "w2") -> None:
        """A seat's fix-regression report under stem's folder: line 1 its stamp."""
        _ = self.write(
            self.P / f"reviews/{stem}/fixreg-r1.md", f"delta={start}..{end}\n"
        )

    def test_sins_verdict(self) -> None:
        """A --sins on route's gated push needs a verdict covering what it sends."""
        self.announces_sins()
        self.covers_fixes_and_bases()
        self.counts_slices()
        self.keeps_rung_and_args()

    def announces_sins(self) -> None:
        """--rung L records the rung alone; --sins on is recorded and announced."""
        repo = self.R
        r = self.act("--rung", "L")
        self.ok(
            "activate --rung L: rung in the marker, no review announced",
            grep_file(self.MK(repo), '"rung": "L"') and not grep(r.out, "sins"),
            r.out,
        )
        _ = self.guard(0, repo, "git push origin main")
        r = self.act("--rung", "L", "--sins", "on")
        self.ok(
            "activate --sins on: in the marker, announced",
            grep_file(self.MK(repo), '"sins": "on"')
            and grep(r.out, "sins on: push_guard.py"),
            r.out,
        )

    def covers_fixes_and_bases(self) -> None:
        """A verdict covers its commits and the fixes it lists, none below its base."""
        repo, plan, root, main = self.R, self.P, self.T, self.MAIN
        (plan / "reviews").mkdir()
        _ = self.git("-C", repo, "update-ref", "refs/remotes/origin/main", main)
        one = self.rev(repo, "main~1")
        tree = self.rev(repo, "main^{tree}")
        rev = self.git("-C", repo, "commit-tree", tree, "-p", main, "-m", "reviewed")
        fix = self.git("-C", repo, "commit-tree", tree, "-p", rev, "-m", "fix")
        ung = self.git("-C", repo, "commit-tree", tree, "-p", main, "-m", "ungated")
        _ = self.git("-C", repo, "update-ref", "refs/heads/rel", fix)
        _ = self.git("-C", repo, "update-ref", "refs/heads/ung", ung)
        _ = self.write(plan / "lanes/rel-gate.log", f"sha={fix} dirty=0\nok\nexit=0\n")
        _ = self.guard(2, repo, "git push origin main")
        self.verdict(f"reviewed={main} base={one} blocking=1")
        _ = self.guard(2, repo, "git push origin main")
        self.verdict(f"reviewed={main} base={one} blocking=0")
        _ = self.guard(0, repo, "git push origin main")
        _ = self.guard(0, repo, "git push origin HEAD:main")
        self.verdict(f"reviewed={main[:12]} base={one[:12]} blocking=0")
        _ = self.guard(2, repo, "git push origin main")
        # a fix committed after the review: covered only by a seat's delta= stamp
        self.verdict(f"reviewed={rev} base={main} blocking=0")
        _ = self.guard(2, repo, "git push origin rel")
        self.delta(rev, fix)
        _ = self.guard(0, repo, "git push origin rel")
        self.verdict(f"reviewed={main} base={one} blocking=0")
        self.delta(main, fix)
        _ = self.guard(0, repo, "git push origin rel")
        _ = self.git(
            "-C", repo, "worktree", "add", "-q", "--detach", root / "dw", "rel"
        )
        _ = self.guard(
            0, root / "dw", "git push origin HEAD"
        )  # a detached HEAD names no branch
        _ = self.git("-C", repo, "worktree", "remove", root / "dw")
        # the remote's tip behind the base: commits older than the base would go out
        # unreviewed
        _ = self.git("-C", repo, "update-ref", "refs/remotes/origin/rel", one)
        self.delta(rev, fix)
        self.verdict(f"reviewed={rev} base={one} blocking=0")
        _ = self.guard(0, repo, "git push origin rel")
        self.verdict(f"reviewed={rev} base={main} blocking=0")
        _ = self.guard(2, repo, "git push origin rel")
        _ = self.guard(2, repo, "git push origin rel:rel")
        _ = self.guard(0, repo, "git push origin rel:other")
        _ = self.git("-C", repo, "update-ref", "-d", "refs/remotes/origin/rel")
        # a branch the remote lacks: its base must be on the remote, under any of its
        # refs; a remote with no tracking refs (a URL) is never known to hold it
        self.verdict(f"reviewed={fix} base={rev} blocking=0")
        _ = self.guard(2, repo, "git push origin rel")
        self.verdict(f"reviewed={rev} base={main} blocking=0")
        _ = self.guard(2, repo, f"git push {root}/elsewhere.git rel")
        _ = self.guard(0, repo, "git push 'origin' \"rel:other2\"")

    def counts_slices(self) -> None:
        """A review over more than 30 commits counts only as slices of at most 30."""
        repo, plan, main = self.R, self.P, self.MAIN
        tree = self.rev(repo, "main^{tree}")
        # a phase-end review's 31 commits
        c = main
        chain: list[str] = []
        for i in range(1, 32):
            c = self.git("-C", repo, "commit-tree", tree, "-p", c, "-m", f"c{i}")
            chain.append(c)
        c14, c15 = chain[13], chain[14]
        _ = self.git("-C", repo, "update-ref", "refs/heads/wide", c)
        _ = self.write(plan / "lanes/wide-gate.log", f"sha={c} dirty=0\nexit=0\n")
        self.verdict(f"reviewed={c} base={main} blocking=0")
        _ = self.guard(2, repo, "git push origin wide")
        self.verdict(
            f"reviewed={c} base={main} blocking=0", f"slices={main}..{c15} {c15}..{c}"
        )
        _ = self.guard(0, repo, "git push origin wide")
        self.verdict(
            f"reviewed={c} base={main} blocking=0", f"slices={main}..{c14} {c15}..{c}"
        )
        _ = self.guard(2, repo, "git push origin wide")
        self.verdict(f"reviewed={c} base={main} blocking=0", f"slices={main}..{c}")
        _ = self.guard(2, repo, "git push origin wide")
        # one lane's merge of 31 commits splits along the lane's own history
        lm = self.git(
            "-C", repo, "commit-tree", tree, "-p", main, "-p", c, "-m", "merge lane"
        )
        _ = self.git("-C", repo, "update-ref", "refs/heads/wide", lm)
        _ = self.write(plan / "lanes/wide-gate.log", f"sha={lm} dirty=0\nexit=0\n")
        self.verdict(
            f"reviewed={lm} base={main} blocking=0", f"slices={main}..{c15} {c15}..{c}"
        )
        _ = self.guard(0, repo, "git push origin wide")
        _ = self.git("-C", repo, "update-ref", "-d", "refs/heads/wide")
        self.rm(plan / "lanes/wide-gate.log", plan / "reviews/w2-verdict.md")

    def keeps_rung_and_args(self) -> None:
        """A skip is asked; re-activations keep --sins, the rung and the args."""
        repo = self.R
        _ = self.guard("ask", repo, "DSP_SKIP_REVIEW=1 git push origin main")
        _ = self.guard(2, repo, "DSP_SKIP_REVIEW=1 git push origin ung")
        _ = self.guard("ask", repo, "DSP_SKIP_PUSH_GUARD=1 git push origin ung")
        _ = self.act("--rung", "S")
        _ = self.guard(
            2, repo, "git push origin main"
        )  # --sins on is kept across re-activations
        # turning the sins off before a reviewed push is out takes the user's words
        said = "turn the sins review off"
        lead = self.HOME / f".claude/projects/p/{SID}.jsonl"
        _ = self.write(lead, "\n".join((ended(-100), typed(-50, said))) + "\n")
        r = self.act("--rung", "S", "--sins", "off", "--quote", said, session=SID)
        self.ok(
            "--sins off with the user's words drops the sins",
            r.code == 0 and f'sins off: waived: "{said}"' in r.out,
            r.out,
        )
        _ = self.guard(0, repo, "git push origin main")
        _ = self.act()
        _ = self.guard(0, repo, "git push origin main")
        m = self.marker()
        self.ok(
            "a re-activation of the phase without --rung keeps its rung",
            m.get("rung") == "S",
            json.dumps(m),
        )
        _ = self.act(phase="2")
        self.ok(
            "a new phase without --rung has none", not grep_file(self.MK(repo), "rung")
        )
        _ = self.act()
        # execution.md's `--activate --sins on` names neither --repo nor --sections:
        # both kept
        before = self.marker()["args"]
        _ = self.act("--sins", "off", repo=False)
        after = self.marker()["args"]
        self.ok(
            "a re-activation keeps --repo, --sections and --main",
            after == before,
            f"{before} -> {after}",
        )


NOT_REVIEWED = (
    "  {src} = {sha12} is an identical-patch rebase of {G12}: its gate carries over, a "
    "review never does. Review this head again with the {kind} (execution.md)."
)
NOT_REVIEWED_LEN = 155  # the template's characters, placeholders included
REVIEW_ON = (
    "review on: push_guard.py holds each push until a verdict covers it (the pre-push "
    "pair, execution.md); `--review off` once that push is out"
)
HOOK_HELD = 1  # git's pre-push hook exits 1 on a held push
NO_SHA = "0" * 40


class PairReview(support.Route):
    """An asked review (`--review on`, the pre-push pair) or `--sins on` holds a push.

    Each push runs on both paths: the Bash guard, and git's pre-push input fed to
    `push_guard.py --pre-push`. A stamp names the head it read: a rebased head passes
    its gate as the gated head's, never its review.
    """

    cases: ClassVar["itertools.count[int]"] = itertools.count()

    @override
    def setUp(self) -> None:
        """S1's route asking no review, no verdict, origin's main at MAIN."""
        self.fields()
        shutil.rmtree(self.P / "reviews", ignore_errors=True)
        (self.P / "reviews").mkdir()
        _ = self.git("-C", self.R, "update-ref", "refs/remotes/origin/main", self.MAIN)

    def mk(self) -> dict[str, object]:
        """The route marker, as read from disk."""
        return cast("dict[str, object]", json.loads(self.MK(self.R).read_text()))

    def fields(self, **given: object) -> None:
        """The marker without `review` or `sins`, then with given."""
        m = self.mk()
        for k in ("review", "sins", "sins_prior"):
            _ = m.pop(k, None)
        m.update(given)
        _ = self.MK(self.R).write_text(json.dumps(m) + "\n")

    def verdict(self, *lines: str, name: str = "w2") -> Path:
        """The review verdict <name>-verdict.md holding lines."""
        return self.write(
            self.P / f"reviews/{name}-verdict.md", "\n".join(lines) + "\n"
        )

    def gated(self, sha: str, name: str) -> None:
        """A passing full-gate log of sha."""
        _ = self.write(
            self.P / f"lanes/{name}-gate.log", f"sha={sha} dirty=0\nexit=0\n"
        )

    def case(self) -> tuple[str, str, str, str]:
        """(k, G, C, M): G two gated commits on main, C them rebased past M.

        M, a commit of another file on main, is origin's main.
        """
        k, repo = str(next(self.cases)), self.R

        def commit(name: str) -> str:
            _ = self.write(repo / name, f"{name}\n")
            _ = self.git("-C", repo, "add", name)
            _ = self.git("-C", repo, "commit", "-q", "-m", name)
            return self.rev(repo)

        _ = self.git("-C", repo, "checkout", "-q", "-B", f"g{k}", self.MAIN)
        a = commit(f"a{k}")
        g = commit(f"b{k}")
        self.gated(g, f"g{k}")
        _ = self.git("-C", repo, "checkout", "-q", "-B", f"m{k}", self.MAIN)
        m = commit(f"main{k}")
        _ = self.git("-C", repo, "update-ref", "refs/remotes/origin/main", m)
        _ = self.git("-C", repo, "checkout", "-q", "-B", f"c{k}", m)
        _ = self.git("-C", repo, "cherry-pick", a, g)
        c = self.rev(repo)
        _ = self.git("-C", repo, "checkout", "-q", "main")
        return k, g, c, m

    def pushes(
        self, ref: str, sha: str, *, passes: bool, rx: str = "", theirs: str = NO_SHA
    ) -> None:
        """A push of sha to ref passes or holds on both paths, rx (re.search) printed.

        theirs is the remote ref's SHA git's pre-push input names.
        """
        event = {
            "tool_input": {"command": f"git push origin {ref}"},
            "cwd": str(self.R),
        }
        bash = self.py(GUARD, input=json.dumps(event), merge=True)
        hook = self.run_(
            [support.PY, GUARD, "--pre-push", "origin"],
            input=f"{ref} {sha} {ref} {theirs}\n",
            cwd=self.R,
            env={"CLAUDE_CODE_SESSION_ID": "s1"},
            merge=True,
        )
        for path, r, held in (("Bash", bash, HELD), ("pre-push", hook, HOOK_HELD)):
            self.ok(
                f"{path}: {ref} {'passes' if passes else 'holds'}"
                + (f", printing /{rx}/" if rx else ""),
                r.code == (0 if passes else held)
                and (not rx or re.search(rx, r.out) is not None),
                f"exit {r.code}: {r.out[:1200]}",
            )

    def test_a_stamp_never_crosses_a_rebase(self) -> None:
        """AC-P13-4-14: a rebased head passes its gate as G's, never G's review.

        With the pair and, separately, the sins on: a verdict on G holds C, naming the
        review the marker asks; a `delta=` stamp covering C's commits still holds (G is
        no ancestor of C); a verdict on C passes.
        """
        self.ok(
            f"the not-reviewed template is {NOT_REVIEWED_LEN} characters",
            len(NOT_REVIEWED) == NOT_REVIEWED_LEN,
        )
        pair: dict[str, object] = {
            "review": {"at": "2026-01-01T00:00:00Z", "prior": []}
        }
        sins: dict[str, object] = {"sins": "on"}
        for kind, given in (("pre-push pair", pair), ("seven-sins review", sins)):
            self.fields(**given)
            k, g, c, m = self.case()
            ref = f"refs/heads/c{k}"
            line = NOT_REVIEWED.format(src=ref, sha12=c[:12], G12=g[:12], kind=kind)
            _ = self.verdict(f"reviewed={g} base={self.MAIN} blocking=0")
            self.pushes(ref, c, passes=False, rx=re.escape(line))
            _ = self.write(self.P / "reviews/w2/fixreg-r1.md", f"delta={m}..{c}\n")
            self.pushes(ref, c, passes=False, rx=re.escape(line))
            _ = self.verdict(f"reviewed={c} base={m} blocking=0")
            self.pushes(ref, c, passes=True)

    def test_review_only_when_asked(self) -> None:
        """AC-P13-4-15: no review unless asked; `--review on` holds until a verdict."""
        one = self.rev(self.R, "main~1")
        _ = self.git("-C", self.R, "update-ref", "refs/remotes/origin/main", one)
        self.gated(self.MAIN, "main")
        r = self.activate_route("--rung", "S")
        self.ok("--rung S writes no review", "review" not in self.mk(), r.out)
        self.pushes("refs/heads/main", self.MAIN, passes=True, theirs=one)
        _ = self.verdict(f"reviewed={self.MAIN} base={one} blocking=1")
        r = self.activate_route("--review", "on")
        got = self.mk().get("review")
        self.ok(
            "--review on writes when and the verdicts there, and says what it holds",
            r.code == 0
            and isinstance(got, dict)
            and isinstance(cast("dict[str, object]", got).get("at"), str)
            and cast("dict[str, object]", got).get("prior") == ["w2-verdict.md"]
            and REVIEW_ON in r.out,
            f"{r.out}\n{got}",
        )
        self.pushes("refs/heads/main", self.MAIN, passes=False, rx="not reviewed: ")
        _ = self.verdict(f"reviewed={self.MAIN} base={one} blocking=0")
        self.pushes("refs/heads/main", self.MAIN, passes=True, theirs=one)
        self.rm(self.P / "reviews/w2-verdict.md")
        self.fields()  # a marker written before the field existed
        self.pushes("refs/heads/main", self.MAIN, passes=True, theirs=one)

    def off(
        self,
        *extra: str,
        runner: Mapping[str, str] | None = None,
        what: str = "review",
    ) -> Result:
        """`--activate --<what> off` by the lead session SID, plus extra.

        With runner, through the deadline runner with that environment.
        """
        args = [
            self.P,
            "--phase",
            "1",
            "--repo",
            self.R,
            "--activate",
            f"--{what}",
            "off",
        ]
        if runner is None:
            return self.py(RS, *args, *extra, session=SID, merge=True)
        return self.run_(
            [support.PY, "-c", RUNNER, RS, *args, *extra],
            env={**runner, "CLAUDE_CODE_SESSION_ID": SID},
            merge=True,
        )

    def refused(
        self, what: str, r: Result, before: bytes, flag: str = "--review off"
    ) -> None:
        """R exited 2 with flag's quote text, the marker as it was."""
        self.ok(
            f"{what}: exit 2 with the quote text, the marker byte-identical",
            r.code == HELD
            and QUOTE_MISSING.format(flag=flag) in r.out
            and self.MK(self.R).read_bytes() == before,
            r.out,
        )

    def master_target(self, c: str, m: str) -> None:
        """No origin/HEAD or origin/main: origin/master is the target; neither, none.

        Leaves origin/main at C, a new verdict w3m on C, its review off.
        """
        _ = self.verdict(f"reviewed={c} base={m} blocking=0", name="w3m")
        _ = self.git("-C", self.R, "update-ref", "-d", "refs/remotes/origin/main")
        before = self.MK(self.R).read_bytes()
        self.refused("no origin/main or origin/master", self.off(), before)
        _ = self.git("-C", self.R, "update-ref", "refs/remotes/origin/master", c)
        r = self.off()
        self.ok(
            "a new verdict whose head is on origin/master: off without a quote",
            r.code == 0 and "review off: its push is out" in r.out,
            r.out,
        )
        _ = self.git("-C", self.R, "update-ref", "-d", "refs/remotes/origin/master")
        _ = self.git("-C", self.R, "update-ref", "refs/remotes/origin/main", c)

    def test_review_off_is_verified(self) -> None:
        """AC-P13-4-16: `--review off` needs the asked review's push out, or a quote."""
        q = question("The review?", [("Turn the review off", "a"), ("Keep it", "b")])
        answer = answered(-50, q, "Turn the review off")
        _ = self.write(
            self.HOME / f".claude/projects/p/{SID}.jsonl",
            "\n".join((ended(-100), typed(-80, "go"), asked(-60, q), answer)) + "\n",
        )
        _ = self.activate_route("--review", "on")
        k, g, c, m = self.case()
        _ = self.verdict(f"reviewed={g} base={self.MAIN} blocking=0")
        before = self.MK(self.R).read_bytes()
        self.refused("a verdict on G, unpushed", self.off(), before)
        r = self.off("--quote", "Turn the review off")
        self.ok(
            "the selected answer waives it",
            r.code == 0
            and "review" not in self.mk()
            and 'review off: waived: "Turn the review off"' in r.out,
            r.out,
        )
        _ = self.activate_route("--review", "on")  # w2 is now prior
        _ = self.verdict(f"reviewed={c} base={m} blocking=0", name="w3")
        before = self.MK(self.R).read_bytes()
        self.refused("a verdict on C, C unpushed", self.off(), before)
        # a lane branch pushed for CI is not the push the review was asked for: a
        # rebase of it would reach main unreviewed
        _ = self.git("-C", self.R, "update-ref", f"refs/remotes/origin/c{k}", c)
        self.refused("a verdict on C, C on a lane branch only", self.off(), before)
        # with origin's HEAD unrecorded, the branch the main worktree has checked out
        # is no push target: on the lane, it named the lane's remote branch
        _ = self.git("-C", self.R, "checkout", "-q", f"c{k}")
        try:
            self.refused(
                "a verdict on C, the main worktree on C's lane", self.off(), before
            )
        finally:
            _ = self.git("-C", self.R, "checkout", "-q", "main")
        _ = self.git("-C", self.R, "update-ref", "refs/remotes/origin/main", c)
        r = self.off()
        self.ok(
            "a new verdict whose head is on the remote's main: off without a quote",
            r.code == 0
            and "review" not in self.mk()
            and "review off: its push is out" in r.out,
            r.out,
        )
        _ = self.activate_route("--review", "on")  # w2 and w3 are prior
        _ = self.verdict(f"reviewed={g} base={self.MAIN} blocking=0", name="w3g")
        r = self.off()
        self.ok(
            "a verdict on G, its patch-identical rebase C on main: off without a quote",
            r.code == 0 and "review off: its push is out" in r.out,
            r.out,
        )
        _ = self.activate_route("--review", "on")  # w2, w3 and w3g are prior
        self.master_target(c, m)
        _ = self.activate_route("--review", "on")  # w3m is prior too
        before = self.MK(self.R).read_bytes()
        self.refused("a verdict named in prior", self.off(), before)
        _ = self.verdict(f"reviewed={c} base={m} blocking=0", name="w4")
        shim = self.T / "slow-rev-list"
        real = shutil.which("git", path=self.env["PATH"])
        body = (
            '#!/bin/sh\ncase " $* " in *" rev-list "*) sleep 5;; esac\n'
            f'exec {real} "$@"\n'
        )
        self.chmod_x(self.write(shim / "git", body))
        r = self.off(runner={"DEADLINE": "0.5", "DEADLINE_PATH": str(shim)})
        self.refused("rev-list past the deadline", r, before)
        self.fields()
        r = self.off()
        self.ok("no review: a no-op, exit 0", r.code == 0 and "review" not in self.mk())

    def sins(self, what: str, prior: list[str] | None) -> None:
        """The marker has `sins` on and sins_prior prior (None: both gone)."""
        m = self.mk()
        got = (m.get("sins"), m.get("sins_prior"))
        self.ok(what, got == ((None, None) if prior is None else ("on", prior)), got)

    def test_sins_off_is_verified(self) -> None:
        """AC-P13-4-25: `--sins off` needs the sins' push out, or a quote."""
        said = "Turn the sins review off"
        q = question("The sins?", [(said, "a"), ("Keep it", "b")])
        _ = self.write(
            self.HOME / f".claude/projects/p/{SID}.jsonl",
            "\n".join((ended(-100), asked(-60, q), answered(-50, q, said))) + "\n",
        )
        flag = "--sins off"
        _ = self.activate_route("--sins", "on")
        self.sins("--sins on: no verdict there yet", [])
        k, g, c, m = self.case()
        _ = self.verdict(f"reviewed={g} base={self.MAIN} blocking=0")
        before = self.MK(self.R).read_bytes()
        self.refused("a verdict on G, C unpushed", self.off(what="sins"), before, flag)
        r = self.off("--quote", said, what="sins")
        self.ok(
            "the selected answer waives it",
            r.code == 0 and f'sins off: waived: "{said}"' in r.out,
            r.out,
        )
        self.sins("the waiver drops sins and sins_prior", None)
        _ = self.activate_route("--sins", "on")
        self.sins("--sins on names the verdict there", ["w2-verdict.md"])
        _ = self.verdict(f"reviewed={c} base={m} blocking=0", name="w3")
        before = self.MK(self.R).read_bytes()
        self.refused("a verdict on C, C unpushed", self.off(what="sins"), before, flag)
        _ = self.git("-C", self.R, "update-ref", f"refs/remotes/origin/c{k}", c)
        self.refused(
            "a verdict on C, C on a lane branch only",
            self.off(what="sins"),
            before,
            flag,
        )
        _ = self.git("-C", self.R, "update-ref", "refs/remotes/origin/main", c)
        r = self.off(what="sins")
        self.ok(
            "a new verdict whose head is on the remote's main: off without a quote",
            r.code == 0 and "sins off: its push is out" in r.out,
            r.out,
        )
        self.sins("its push out drops sins and sins_prior", None)
        _ = self.activate_route("--sins", "on")  # w2 and w3 are prior
        before = self.MK(self.R).read_bytes()
        self.refused(
            "a verdict named in sins_prior", self.off(what="sins"), before, flag
        )
        self.fields(sins="on")  # a marker written before sins_prior existed
        r = self.off(what="sins")
        self.ok(
            "no sins_prior: every verdict counts",
            r.code == 0 and "sins off: its push is out" in r.out,
            r.out,
        )
        r = self.off(what="sins")
        self.ok("no sins: a no-op, exit 0", r.code == 0 and "sins" not in self.mk())

    def test_unrouted_verdict_holds_nothing(self) -> None:
        """AC-P13-4-24: with no review asked, a verdict's fix ids hold no push.

        [p14] delta= stamps replace after=.
        """
        one = self.rev(self.R, "main~1")
        _ = self.git("-C", self.R, "update-ref", "refs/remotes/origin/main", one)
        self.gated(self.MAIN, "main")
        _ = self.verdict(f"reviewed={self.MAIN} base={one} blocking=1")
        _ = self.write(
            self.P / "reviews/w2/fixreg-r1.md", f"delta={'e' * 40}..{'f' * 40}\n"
        )
        self.pushes("refs/heads/main", self.MAIN, passes=True, theirs=one)


class CiHarness(support.Route):
    """A suite CI runs that the local gate does not.

    A gated push also needs that harness's log (F90).
    """

    @override
    @classmethod
    def setUpClass(cls) -> None:
        """Leave the gate logs, and the route at rung S with sins off."""
        super().setUpClass()
        gate_logs(cls)
        # the sins section leaves the route at rung S, sins off
        _ = cls.activate_route("--rung", "S", "--sins", "off")

    def activate_ci(self, *extra: str, merge: bool = False) -> Result:
        """`route_state.py --activate` of phase 1 on R, plus extra."""
        return self.py(
            RS,
            self.P,
            "--phase",
            "1",
            "--repo",
            self.R,
            "--sections",
            "1-",
            "--activate",
            *extra,
            session="s1",
            merge=merge,
        )

    def test_ci_harness(self) -> None:
        """A route naming a CI harness holds a push until that harness's log passes."""
        repo, plan, main = self.R, self.P, self.MAIN
        r = self.activate_ci("--ci-harness", "it-3db")
        self.ok(
            "activate --ci-harness: in the marker, announced",
            grep_file(self.MK(repo), '"ci_harness": "it-3db"')
            and grep(r.out, "CI harness it-3db: push_guard.py"),
            r.out,
        )
        stdin = json.dumps(
            {"tool_input": {"command": "git push origin main"}, "cwd": str(repo)}
        )
        r = self.py(support.GUARD, input=stdin, merge=True)
        self.ok(
            "guard: a commit gated locally only is held, with the harness log's "
            "command",
            r.code == HELD
            and grep(r.out, "^  not passed by the CI harness: main = ")
            and grep(r.out, "gate.py .* --harness it-3db -- "),
            r.out,
        )
        # the branch push that starts the CI run cannot carry its log
        _ = self.guard(0, repo, "git push origin main:refs/heads/ci-run")
        _ = self.guard(2, repo, "git push origin main:refs/heads/main")
        _ = self.guard(2, repo, "git push origin main:refs/tags/v9")
        # ...a bare name is read against the remote's refs, which may hold a tag of that
        # name
        _ = self.guard(2, repo, "git push origin main:ci-run")
        _ = self.guard(2, repo, "git push origin main:heads/main")
        _ = self.guard(2, repo, "git push origin main:refs/remotes/origin/x")
        _ = self.activate_ci("--main", "refs/heads/main")
        _ = self.guard(2, repo, "git push origin main:refs/heads/main")
        _ = self.activate_ci("--main", "main")
        log = plan / "lanes/ci-it-3db-gate.log"
        _ = self.write(log, f"sha={main} dirty=0\nharness=it-3db\nok\nexit=1\n")
        _ = self.guard(2, repo, "git push origin main")
        _ = self.write(log, f"sha={main} dirty=0\nharness=other\nok\nexit=0\n")
        _ = self.guard(2, repo, "git push origin main")
        _ = self.write(log, f"sha={main} dirty=0\nharness=it-3db\nok\nexit=0\n")
        _ = self.guard(0, repo, "git push origin main")
        _ = self.activate_ci()
        self.ok(
            "a re-activation keeps the CI harness",
            grep_file(self.MK(repo), '"ci_harness": "it-3db"'),
        )
        log.unlink()
        _ = self.guard(2, repo, "git push origin main")
        _ = self.activate_ci("--ci-harness", "none")
        _ = self.guard(0, repo, "git push origin main")
        self.ok(
            "--ci-harness none clears it", not grep_file(self.MK(repo), "ci_harness")
        )
        # CI on a runner this host is not: activation says so until the route names a
        # harness or none (live: Windows CI was "the only test" and no harness was ever
        # set)
        _ = self.write(
            repo / ".github/workflows/ci.yml",
            "jobs:\n  t:\n    runs-on: ${{ matrix.os }}\n    strategy:\n      matrix:\n"
            "        os: [ubuntu-latest, windows-latest]\n",
        )
        self.edit_marker(lambda m: m.pop("ci_none", None))
        r = self.activate_ci(merge=True)
        self.ok(
            "activate: CI on another OS asks for a harness",
            r.code == 1
            and grep(r.out, "CI runs on windows-latest")
            and grep(r.out, "--ci-harness none"),
            r.out,
        )
        _ = self.activate_ci("--ci-harness", "none")
        r = self.activate_ci(merge=True)
        self.ok(
            "--ci-harness none is remembered as the answer",
            r.code == 0 and not grep(r.out, "CI runs on"),
            r.out,
        )
        self.rm(repo / ".github")


CLAUDE = {"CLAUDECODE": "1", "CLAUDE_CODE_SESSION_ID": "s1", "GIT_TERMINAL_PROMPT": "0"}


class DeltaStamps(support.Route):
    """A fix after the review is covered only by a seat-written `delta=` stamp.

    Real pushes from R to a bare origin under tmp_path, through git's own hook.
    """

    cases: ClassVar["itertools.count[int]"] = itertools.count()

    @override
    @classmethod
    def setUpClass(cls) -> None:
        """A bare origin holding main, R's hook installed, git's hooks path global."""
        super().setUpClass()
        cls.ORIGIN: Path = cls.T / "origin.git"
        _ = cls.git("init", "-q", "--bare", "-b", "main", cls.ORIGIN)
        _ = cls.git("-C", cls.ORIGIN, "fetch", "-q", cls.R, "main:main")
        _ = cls.git("-C", cls.R, "remote", "add", "origin", cls.ORIGIN)
        _ = cls.git("-C", cls.R, "fetch", "-q", "origin")
        hooks = cls.T / "delta-hooks"
        hooks.mkdir()
        _ = cls.git("config", "--global", "core.hooksPath", hooks)
        r = cls.py(
            RS, cls.P, "--phase", "1", "--repo", cls.R, "--install-pre-push",
            merge=True,
        )  # fmt: skip
        assert r.code == 0, r.out

    def branch(self, length: int) -> tuple[str, list[str]]:
        """A new branch of length commits on main, gated at its tip; its name, SHAs."""
        name, tree = f"d{next(self.cases)}", self.rev(self.R, "main^{tree}")
        shas = [self.MAIN]
        for i in range(length):
            msg = f"{name} {i}"
            shas.append(
                self.git("-C", self.R, "commit-tree", tree, "-p", shas[-1], "-m", msg)
            )
        _ = self.git("-C", self.R, "update-ref", f"refs/heads/{name}", shas[-1])
        _ = self.write(
            self.P / f"lanes/{name}-gate.log", f"sha={shas[-1]} dirty=0\nexit=0\n"
        )
        return name, shas[1:]

    def push(self, name: str, *, passes: bool, rx: str = "") -> None:
        """A real push of name to origin passes or holds, rx (re.search) printed."""
        r = self.git(
            "-C",
            self.R,
            "push",
            "-q",
            "origin",
            name,
            check=False,
            env=CLAUDE,
            merge=True,
        )
        there = (
            self.git(
                "-C", self.ORIGIN, "rev-parse", "-q", "--verify", name, check=False
            ).code
            == 0
        )
        self.ok(
            f"{name} {'passes' if passes else 'holds'}"
            + (f", printing /{rx}/" if rx else ""),
            (r.code == 0) == passes == there and (not rx or re.search(rx, r.out)),
            f"exit {r.code}: {r.out[:1500]}",
        )

    def test_fix_needs_delta_stamp(self) -> None:
        """AC-P14-4-12: a fix after reviewed= passes only inside a seat's stamp."""
        pair: dict[str, object] = {
            "review": {"at": "2026-01-01T00:00:00Z", "prior": []}
        }
        sins: dict[str, object] = {"sins": "on"}

        def ask(given: dict[str, object]) -> Callable[[support.Marker], None]:
            def change(m: support.Marker) -> None:
                marker = cast("dict[str, object]", cast("object", m))
                for k in ("review", "sins"):
                    _ = marker.pop(k, None)
                marker.update(given)

            return change

        self.addCleanup(self.edit_marker, ask({}))
        for given in (pair, sins):
            self.edit_marker(ask(given))
            shutil.rmtree(self.P / "reviews", ignore_errors=True)
            name, shas = self.branch(31)
            rev, fix = shas[-2], shas[-1]
            stamp = f"reviewed={rev} base={self.MAIN} blocking=0"
            # a review of 30 commits, then a fix
            verdict = self.write(self.P / "reviews/w2-verdict.md", stamp + "\n")
            self.push(name, passes=False, rx=f"{fix[:12]}.*delta=|delta=.*{fix[:12]}")
            _ = verdict.write_text(f"{stamp}\ndelta={rev}..{fix}\n")
            self.push(name, passes=False)
            _ = verdict.write_text(f"{stamp}\nafter={fix}\n")
            self.push(name, passes=False)
            reports = self.P / "reviews/w2"
            _ = self.write(reports / "fixreg-r1.md", f"delta={self.MAIN}..{fix}\n")
            self.push(name, passes=False)  # 31 commits: over the slice limit
            _ = self.write(reports / "fixreg-r1.md", f"delta={rev}..{fix}\n")
            self.push(name, passes=True)


if __name__ == "__main__":
    _ = unittest.main()
