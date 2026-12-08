# SPDX-License-Identifier: MIT
"""`route_state.py`'s report: lanes, sections, base drift, odd inputs and lane deltas.

Lanes and how each merged, spec sections, base drift, odd inputs, lanes that moved past
their merged SHA (F41), and the hook's delta on a changed lane line.
"""

import json
import shutil
import time
import unittest
from pathlib import Path

from typing_extensions import override

import scope_check
import support
from dsp_route import common
from support import RS, ev, grep, human
from test_route_budget import endturn


def x_text(n: int) -> str:
    """A text of n x characters."""
    return "x" * n


class Lanes(support.Route):
    """Final SHA, merged by ancestry, by patch, by the integrator's record; open lanes.

    An open lane's line too.
    """

    @override
    @classmethod
    def setUpClass(cls) -> None:
        """Write the gate logs and the lane checkpoint the report reads."""
        super().setUpClass()
        lanes = cls.P / "lanes"
        # the main gate logs section 152 left behind
        _ = cls.write(lanes / "red-gate.log", f"sha={cls.MAIN} dirty=0\n...\nexit=1\n")
        _ = cls.write(
            lanes / "dirty-gate.log", f"sha={cls.MAIN} dirty=3\n...\nexit=0\n"
        )
        _ = cls.write(
            lanes / "wave1-int-gate.log", f"sha={cls.MAIN} dirty=0\nok\nexit=0\n"
        )
        # the lane checkpoint section 846 wrote
        _ = cls.write(
            lanes / "p1-01-checkpoint.md", f"- [x] done\nFinal SHA: {cls.MAIN}\n"
        )

    def report(self, *extra: object) -> str:
        """route_state.py's report on phase 1 of R, plus extra."""
        return self.py(RS, self.P, "--phase", "1", "--repo", self.R, *extra).out

    def test_lanes(self) -> None:
        """How each lane merged, then an open lane's line and the hook's delta."""
        repo, plan, wt, main_sha = self.R, self.P, self.WT, self.MAIN
        lanes = plan / "lanes"
        _ = self.git("-C", wt, "commit", "-q", "--allow-empty", "-m", "lane-a")
        _ = self.write(wt / "f.txt", "x\n")
        _ = self.git("-C", wt, "add", "f.txt")
        _ = self.git("-C", wt, "commit", "-q", "-m", "lane-b")
        f2 = self.rev(wt)
        _ = self.git("-C", repo, "cherry-pick", f2)
        _ = self.write(
            lanes / "p1-02-checkpoint.md",
            f"Final SHA: {f2}\nnote: older commit {main_sha[:7]}\n",
        )
        out = self.report("--all")
        self.ok(
            "Final SHA used, rebased lane merged by patch",
            grep(out, f"p1-02 .*{f2[:7]}[0-9a-f]* merged (by patch)"),
            out,
        )
        self.ok(
            "ancestor lane merged; main's worktree not counted",
            grep(out, "p1-01 .*merged") and grep(out, "1 lane worktrees"),
            out,
        )
        _ = self.write(wt / "g.txt", "fixup\n")
        _ = self.git("-C", wt, "add", "g.txt")
        _ = self.git("-C", wt, "commit", "-q", "-m", "fixup! lane-b")
        f3 = self.rev(wt)
        _ = self.write(repo / "g.txt", "squashed\n")
        _ = self.git("-C", repo, "add", "g.txt")
        _ = self.git("-C", repo, "commit", "-q", "-m", "squashed")
        sq = self.rev(repo)
        _ = self.write(lanes / "p1-03-checkpoint.md", f"Final SHA: {f3}\n")
        out = self.report("--all")
        self.ok(
            "squashed lane without a record: not merged",
            grep(out, "p1-03 .*not merged"),
            out,
        )
        _ = self.write(
            lanes / "wave1-integration.md",
            f"# wave 1\nMerged p1-03 `{f3[:9]}` → `{sq[:9]}`\n",
        )
        out = self.report("--all")
        self.ok(
            "squashed lane merged per the integrator's record",
            grep(out, f"p1-03 .*merged as {sq[:9]} (wave1-integration.md)"),
            out,
        )
        self.ok(
            "no Final SHA flag when present",
            not grep(out, "no `Final SHA:` line"),
            out,
        )
        # a merged lane's long checkpoint: no next group reads it, so no
        # length flag (F76)
        _ = self.write(
            lanes / "p1-05-checkpoint.md",
            f"Final SHA: {main_sha}\n" + "".join(f"{i}\n" for i in range(1, 41)),
        )
        out = self.report("--all")
        self.ok(
            "no length flag on a merged lane's checkpoint",
            grep(out, "p1-05 .*merged")
            and not grep(out, "checkpoint over 35 lines *lanes/p1-05"),
            out,
        )
        self.rm(lanes / "p1-05-checkpoint.md")
        self.open_lane()

    def open_lane(self) -> None:
        """An open lane's line is the lead's check of a return (F80).

        Lanes are found whatever their name, never another phase's.
        """
        repo, main_sha = self.R, self.MAIN
        lanes = self.P / "lanes"
        wt2 = self.T / "wt2"
        _ = self.git("-C", repo, "worktree", "add", "-q", "-b", "fix-ui", wt2, "main")
        _ = self.write(wt2 / "a.txt", "a\n")
        _ = self.git("-C", wt2, "add", "a.txt")
        _ = self.git(
            "-C", wt2, "commit", "-q", "-m", "ui: a", "-m", "Co-Authored-By: t"
        )
        fx = self.rev(wt2)
        _ = self.write(
            lanes / "fix-ui-checkpoint.md", f"Worktree: {wt2}\nFinal SHA: {fx}\n"
        )
        _ = self.write(lanes / "p2-01-checkpoint.md", f"Final SHA: {main_sha}\n")
        _ = self.write(lanes / "fix-ui-rulings.md", x_text(13000))
        _ = self.write(lanes / "fix-ui-rulings-archive.md", x_text(20000))
        out = self.report()
        self.ok(
            "an open lane's line without --all, any name, not another phase's",
            grep(
                out,
                "fix-ui .* not merged · 1 commits · no gate log at this SHA · "
                "trailers Co-Authored-By ×1$",
            )
            and not grep(out, "p2-01"),
            out,
        )
        # an open lane's rulings file every group reads whole, past 12 KB; never
        # its archive (F67)
        self.ok(
            "an open lane's rulings file over 12 KB is flagged, its archive is not",
            grep(out, "rulings over 12 KB *lanes/fix-ui-rulings.md (13 KB")
            and not grep(out, "rulings-archive.md ("),
            out,
        )
        # a CI harness's log runs only that suite: no full gate, as push_guard.py reads
        # it
        _ = self.write(
            lanes / "fix-ui-it-gate.log", f"sha={fx} dirty=0\nharness=it\nok\nexit=0\n"
        )
        out = self.report()
        self.ok(
            "the lane line: a harness log is no full gate",
            grep(out, "fix-ui .* · no gate log at this SHA · "),
            out,
        )
        self.rm(lanes / "fix-ui-it-gate.log")
        _ = self.write(lanes / "fix-ui-gate.log", f"sha={fx} dirty=0\nok\nexit=0\n")
        _ = self.write(wt2 / "a.txt", "b\n", mode="a")
        out = self.report()
        self.ok(
            "the lane line: gate at its SHA, uncommitted work",
            grep(
                out,
                "fix-ui .* · gate exit=0 · "
                "trailers Co-Authored-By ×1 · "
                "1 uncommitted in its worktree$",
            ),
            out,
        )
        self.unthrottle()
        _ = self.hook("report", ev("SessionStart", "s1", '"source":"compact"'))
        _ = self.git("-C", wt2, "commit", "-q", "-am", "ui: b")
        _ = self.write(lanes / "fix-ui-checkpoint.md", f"Final SHA: {self.rev(wt2)}\n")
        self.unthrottle()
        _ = self.hook(
            r"/changed between [\s\S]*fix-ui +[0-9a-f]+ not merged · 2 commits · "
            r"no gate log at this SHA/",
            ev("PostToolUse", "s1", '"tool_name":"Bash"'),
        )


class Sections(support.Route):
    """--sections: a closed range with a pending section, an open range."""

    def test_sections(self) -> None:
        """An open range counts every section; a closed one lists the pending one."""
        plan = self.P
        _ = self.write(plan / "spec/01-scope.md", "x\n")
        _ = self.write(plan / "spec/02-core.md", "x\n")
        out = self.py(RS, plan, "--phase", "1", "--sections", "1-").out
        self.ok(
            "--sections 1- counts every section from §1",
            grep(out, "spec       2 sections from §1"),
            out,
        )
        out = self.py(RS, plan, "--phase", "1", "--sections", "1-3").out
        self.ok(
            "--sections 1-3 lists the pending one",
            grep(out, "spec       2/3 sections (pending §3)"),
            out,
        )


VERDICT = """# Seven-sins verdict — code · repo @ abc1234

## Standing findings
- FAB-1 high · s2/GLU-2 medium · FAB-7 low

## Routed
- FAB-1 → fix group 2
- s2/GLU-2: fix round
- FAB-7 → a follow-up issue, not this round

## Strengths · Scorecard
- FAB-9 fix
"""
UNROUTED = (
    "verdict reviews/p1-verdict.md: FAB-1, s2/GLU-2 routed to a fix are in no task "
    "or plan file"
)


class VerdictRouted(support.Route):
    """A verdict's findings routed to a fix must be named by a task or plan (D3)."""

    def test_verdict_unrouted(self) -> None:
        """Each fix-routed id no lane or plan file names is flagged; named, none."""
        plan = self.P
        _ = self.write(plan / "reviews/p1-verdict.md", VERDICT)
        out = self.py(RS, plan, "--phase", "1").out
        self.ok("the unrouted ids are flagged", grep(out, UNROUTED), out)
        self.ok("an id routed elsewhere is not", "FAB-7" not in out, out)
        self.ok("an id outside ## Routed is not", "FAB-9" not in out, out)
        _ = self.write(plan / "plans/p1-fix-tasks.md", "- Task 1: FAB-1, FAB-12\n")
        out = self.py(RS, plan, "--phase", "1").out
        self.ok(
            "a plan naming FAB-1 clears it, not s2/GLU-2",
            grep(out, "verdict reviews/p1-verdict.md: s2/GLU-2 routed to a fix"),
            out,
        )
        _ = self.write(plan / "lanes/p1-fix-notes.md", "s2/GLU-2 lands in task 2\n")
        out = self.py(RS, plan, "--phase", "1").out
        self.ok("both named: no flag", "routed to a fix" not in out, out)


class BaseDrift(support.Sandbox):
    """The base or an assumed branch moved since the decision index named it (F91)."""

    def test_base_drift(self) -> None:
        """Nothing moved, then the base moved and an assumed branch merged into it."""
        base = self.init_repo(self.T / "base", commits=("base",))
        _ = self.git("-C", base, "branch", "api")
        b0 = self.rev(base, "main")
        _ = self.write(
            base / ".plan/decisions/phase1/00-index.md",
            f"# Phase 1\n> **Base**: `main` at `{b0}`\n"
            f"> **Assumes**: `api` at `{b0[:12]}` — its new endpoints\n"
            f"> **Assumes**: `gone` at `{b0}`\n",
        )
        out = self.py(RS, base / ".plan", "--phase", "1", "--repo", base).out
        self.ok(
            "base drift: nothing moved, one assumed ref gone",
            not grep(out, r"base moved\|assumed ref moved")
            and grep(out, f"assumes ref gone *gone (recorded at {b0[:9]})"),
            out,
        )
        _ = self.git("-C", base, "checkout", "-q", "api")
        _ = self.git("-C", base, "commit", "-q", "--allow-empty", "-m", "endpoint")
        _ = self.git("-C", base, "checkout", "-q", "main")
        _ = self.git("-C", base, "merge", "-q", "--no-ff", "-m", "merge", "api")
        out = self.py(RS, base / ".plan", "--phase", "1", "--repo", base).out
        self.ok(
            "base drift: the base moved and an assumed branch merged into it",
            grep(out, f"base moved *main 2 commits past {b0[:9]}")
            and grep(
                out,
                f"assumed ref moved *api {b0[:9]} → [0-9a-f]\\{{9\\}}, "
                "merged into main",
            ),
            out,
        )


class OddInputs(support.Sandbox):
    """Squashed lanes in backticks, other phases' logs, CRs, odd bytes and repos.

    A squashed lane named in backticks, another phase's gate log, a carriage return
    before exit=, a non-UTF-8 byte, an en dash, a detached master repo.
    """

    def test_odd_inputs(self) -> None:
        """The report reads each odd input as the lead means it."""
        tmp = self.T
        srepo = self.init_repo(tmp / "srepo")
        _ = self.git("-C", srepo, "checkout", "-q", "-b", "p1-01")
        for f in ("a", "b"):
            _ = self.write(srepo / f, f"{f}\n")
            _ = self.git("-C", srepo, "add", f)
            _ = self.git("-C", srepo, "commit", "-q", "-m", f)
        lane = self.rev(srepo)
        _ = self.git("-C", srepo, "checkout", "-q", "main")
        _ = self.git("-C", srepo, "merge", "-q", "--squash", "p1-01")
        _ = self.git("-C", srepo, "commit", "-q", "-m", "squash")
        _ = self.git("-C", srepo, "branch", "-q", "-D", "p1-01")
        splan = srepo / ".plan"
        (splan / "lanes").mkdir(parents=True)
        (splan / "decisions/phase1").mkdir(parents=True)
        _ = self.write(splan / "lanes/p1-01-checkpoint.md", f"Final SHA: {lane}\n")
        short = self.git("-C", srepo, "rev-parse", "--short=9", "main")
        _ = self.write(
            splan / "lanes/wave1-integration.md",
            f"- Merged `p1-01` `{lane[:9]}` → `{short}`\n",
        )
        _ = self.write(
            splan / "lanes/p2-03-gate.log", f"sha={'a' * 40} dirty=0\nexit=1\n"
        )
        _ = self.write(
            splan / "lanes/wave1-gate.log",
            f"sha={self.rev(srepo, 'main')} dirty=0\nprogress 100%\rexit=0\n",
        )
        _ = self.write_bytes(
            splan / "decisions/phase1/00-index.md", b"| **D1** | Caf\xe9 |\n"
        )
        out = self.py(
            RS,
            splan,
            "--phase",
            "1",
            "--repo",
            srepo,
            "--sections",
            "1–2",
            merge=True,
        ).out
        self.ok(
            "report: a squashed lane recorded in backticks is merged",
            grep(out, "1 merged into main"),
            out,
        )
        self.ok(
            "report: another phase's gate log is not counted; a CR is no line break",
            not grep(out, "p2-03-gate.log")
            and grep(out, "gates      0 green · 0 red · 1 without exit="),
            out,
        )
        self.ok(
            "report: a cp1252 byte in the index and an en dash in --sections",
            grep(out, "decisions  0 D files (1 in the index")
            and grep(out, "spec       0/2 sections"),
            out,
        )
        drepo = self.init_repo(tmp / "drepo", branch="master", commits=("one", "lane"))
        _ = self.write(
            drepo / ".plan/lanes/p1-01-checkpoint.md",
            f"Final SHA: {self.rev(drepo)}\n",
        )
        _ = self.git("-C", drepo, "checkout", "-q", "--detach")
        out = self.py(RS, drepo / ".plan", "--phase", "1", "--repo", drepo).out
        self.ok(
            "report: a detached master repo with no origin uses master",
            grep(out, "1 merged into master") and not grep(out, "does not exist"),
            out,
        )


class BaseDriftMergedAndUpstream(support.Sandbox):
    """An assumed branch merged without moving; the base's upstream moved (F91).

    The upstream moved on a fetch.
    """

    def test_merged_and_upstream(self) -> None:
        """An assumed branch merged as it was, and an upstream fetched, not pulled."""
        tmp = self.T
        base2 = self.init_repo(tmp / "base2", commits=("base",))
        _ = self.git("-C", base2, "checkout", "-q", "-b", "feat")
        _ = self.git("-C", base2, "commit", "-q", "--allow-empty", "-m", "f")
        f0 = self.rev(base2, "feat")
        _ = self.git("-C", base2, "checkout", "-q", "main")
        _ = self.write(
            base2 / ".plan/decisions/phase1/00-index.md",
            f"> **Base**: `main` at `{self.rev(base2, 'main')}`\n"
            f"> **Assumes**: `feat` at `{f0}`\n",
        )
        _ = self.git("-C", base2, "merge", "-q", "--no-ff", "-m", "merge", "feat")
        out = self.py(RS, base2 / ".plan", "--phase", "1", "--repo", base2).out
        self.ok(
            "base drift: an assumed branch merged without moving",
            grep(out, f"assumed ref merged *feat {f0[:9]} into main"),
            out,
        )
        clone = tmp / "clone"
        _ = self.git("clone", "-q", base2, clone)
        c0 = self.rev(clone, "main")
        _ = self.write(
            clone / ".plan/decisions/phase1/00-index.md",
            f"> **Base**: `main` at `{c0}`\n",
        )
        _ = self.git("-C", base2, "commit", "-q", "--allow-empty", "-m", "later")
        _ = self.git("-C", clone, "fetch", "-q")
        out = self.py(RS, clone / ".plan", "--phase", "1", "--repo", clone).out
        self.ok(
            "base drift: the base's upstream moved, fetched not pulled",
            grep(out, f"main@{{upstream}} 1 commits past {c0[:9]}", F=True),
            out,
        )


class BaseMoves(support.Sandbox):
    """What moved the base past its recorded SHA that the route did not merge itself.

    AC-P14-4-15: the report's base line, the hold's input and the hook agree.
    """

    def route(self, name: str) -> tuple[Path, Path]:
        """A repository whose main merged lane p1-01-x, and its planning dir.

        The integrator's record names the merge; the base has no upstream.
        """
        repo = self.init_repo(self.T / name, commits=("base",))
        plan = repo / ".plan"
        _ = self.write(
            plan / "decisions/phase1/00-index.md",
            f"> **Base**: `main` at `{self.rev(repo, 'main')}`\n",
        )
        _ = self.git("-C", repo, "checkout", "-q", "-b", "p1-01-x")
        self.commit(repo, "lib/own.py")
        lane = self.rev(repo)
        _ = self.git("-C", repo, "checkout", "-q", "main")
        _ = self.git("-C", repo, "merge", "-q", "--no-ff", "-m", "merge", "p1-01-x")
        _ = self.write(
            plan / "lanes/wave1-integration.md",
            f"- Merged p1-01-x {lane} → {self.rev(repo, 'main')[:9]}\n",
        )
        return repo, plan

    def commit(self, repo: Path, path: str) -> None:
        """A commit on repo's checked-out branch that writes path."""
        _ = self.write(repo / path, f"{path}\n", "a")
        _ = self.git("-C", repo, "add", path)
        _ = self.git("-C", repo, "commit", "-q", "-m", path)

    def report(self, repo: Path, plan: Path) -> str:
        """route_state.py's report on phase 1 of repo."""
        return self.py(RS, plan, "--phase", "1", "--repo", repo).out

    def moved(self, repo: Path, plan: Path) -> list[str]:
        """report.round_moved of phase 1 of repo: what the base hold reads."""
        from dsp_route import report  # lazy, as the hook imports it (TID253)

        return report.round_moved(plan, common.RouteArgs(repo=str(repo), phase="1"))

    def activate(self, repo: Path, plan: Path, session: str) -> Path:
        """Session's route on repo with one answered budget; its lead's transcript."""
        _ = self.py(
            RS, plan, "--phase", "1", "--repo", repo, "--activate", session=session
        )
        lead = self.HOME / f".claude/projects/p/{session}.jsonl"
        _ = self.write(lead, human(-3600) + "\n")
        self.append(lead, endturn(0))
        _ = self.py(RS, "--budget", "w1", "--estimate", "10", session=session)
        time.sleep(1)
        self.append(lead, support.said(0, "w1: 10M?"), human(0))
        return lead

    def dispatch(self, session: str, lead: Path) -> str:
        """The hook's output on an exec-p1-01-a dispatch of session's lead."""
        return self.hook_out(
            ev(
                "PreToolUse",
                session,
                '"tool_name":"Agent","tool_input":{"name":"exec-p1-01-a"},'
                f'"tool_use_id":"t1","transcript_path":"{lead}"',
            )
        ).out

    def test_own_merges_never_move_the_base(self) -> None:
        """The route's own merge moves nothing; a foreign commit moves it by one."""
        repo, plan = self.route("own")
        lead = self.activate(repo, plan, "s1")
        out = self.report(repo, plan)
        self.ok("own merge: no base moved line", "base moved" not in out, out)
        moved = self.moved(repo, plan)
        self.ok("own merge: round_moved is empty", moved == [], moved)
        out = self.dispatch("s1", lead)
        self.ok("own merge: no hold", "planned on moved" not in out, out)
        self.commit(repo, "docs/b.md")
        out = self.report(repo, plan)
        self.ok(
            "foreign commit: base moved by it alone",
            grep(out, "base moved *main 1 commits past"),
            out,
        )
        moved = self.moved(repo, plan)
        self.ok(
            "foreign commit: round_moved names it",
            len(moved) == 1 and "main 1 commits past" in moved[0],
            moved,
        )
        out = self.dispatch("s1", lead)
        self.ok(
            "foreign commit: held", "what this round was planned on moved" in out, out
        )
        _ = self.write(
            plan / "lanes/wave1-integration.md",
            "- Merged p1-02-y deadbeef0 → deadbeef0\n",
            "a",
        )
        again = self.moved(repo, plan)
        self.ok("a record naming a missing SHA changes nothing", again == moved, again)

    def planned(self, plan: Path, name: str, *rows: str) -> None:
        """Plan name of phase 1, its File structure section listing rows."""
        table = "".join(f"| `{r}` | change |\n" for r in rows)
        _ = self.write(
            plan / f"plans/{name}.md",
            f"# {name}\n\n## File structure\n| File | Change |\n|---|---|\n{table}\n"
            "## Task 1 — x\n",
        )

    def case(self, repo: Path, plan: Path, lead: Path, path: str, *, held: bool) -> str:
        """Main reset to the route's merge plus one foreign commit writing path.

        The hook holds a dispatch when held; the report's output.
        """
        _ = self.git("-C", repo, "reset", "-q", "--hard", "p1-01-x-merged")
        self.commit(repo, path)
        out = self.dispatch("s1", lead)
        self.ok(
            f"{path}: {'held' if held else 'not held'}",
            ("what this round was planned on moved" in out) == held,
            out,
        )
        moved = self.moved(repo, plan)
        self.ok(f"{path}: round_moved {moved}", bool(moved) == held, moved)
        return self.report(repo, plan)

    def test_unrelated_moves_never_hold(self) -> None:
        """A foreign move that shares no route file is one report line, never a hold."""
        repo, plan = self.route("files")
        _ = self.git("-C", repo, "tag", "p1-01-x-merged")
        self.planned(plan, "p1-01-x", "src/a.py")
        lead = self.activate(repo, plan, "s1")
        out = self.case(repo, plan, lead, "docs/b.md", held=False)
        self.ok(
            "docs/b.md: no shared file",
            grep(out, "base moved, no shared file *main 1 commits, 1 files")
            and not grep(out, "base moved  *main"),
            out,
        )
        out = self.case(repo, plan, lead, "src/a.py", held=True)
        self.ok("src/a.py: base moved", grep(out, "base moved  *main 1 commits"), out)
        _ = self.case(repo, plan, lead, "lib/own.py", held=True)
        self.planned(plan, "p1-02-y", "src/")
        _ = self.case(repo, plan, lead, "src/c.py", held=True)
        (plan / "plans/p1-02-y.md").unlink()
        self.planned(plan, "p1-01-x")
        out = self.case(repo, plan, lead, "docs/b.md", held=True)
        self.ok(
            "no plan row: every move counts",
            grep(out, "base moved  *main 1 commits"),
            out,
        )
        clone = self.T / "clone"
        _ = self.git("-C", repo, "reset", "-q", "--hard", "p1-01-x-merged")
        _ = self.git("clone", "-q", repo, clone)
        cplan = clone / ".plan"
        _ = self.write(
            cplan / "decisions/phase1/00-index.md",
            f"> **Base**: `main` at `{self.rev(clone, 'main')}`\n",
        )
        self.planned(cplan, "p1-01-x", "src/a.py")
        self.commit(repo, "docs/b.md")
        _ = self.git("-C", clone, "fetch", "-q")
        clead = self.activate(clone, cplan, "s2")
        out = self.report(clone, cplan)
        self.ok(
            "upstream: no shared file",
            grep(out, "base moved, no shared file *main@{upstream} 1 commits, 1 files"),
            out,
        )
        moved = self.moved(clone, cplan)
        self.ok("upstream: round_moved is empty", moved == [], moved)
        out = self.dispatch("s2", clead)
        self.ok("upstream: no hold", "planned on moved" not in out, out)

    def test_unknown_base_sha(self) -> None:
        """A recorded base SHA the repository lacks moves the base by ? and holds."""
        repo, plan = self.route("unknown")
        _ = self.write(
            plan / "decisions/phase1/00-index.md",
            f"> **Base**: `main` at `{'deadbeef' * 5}`\n",
        )
        self.planned(plan, "p1-01-x", "src/a.py")
        self.commit(repo, "docs/b.md")
        lead = self.activate(repo, plan, "s1")
        out = self.report(repo, plan)
        self.ok(
            "unknown SHA: ? commits, no file count",
            grep(out, "base moved  *main ? commits past deadbeefd")
            and "no shared file" not in out,
            out,
        )
        moved = self.moved(repo, plan)
        self.ok("unknown SHA: round_moved names it", len(moved) == 1, moved)
        out = self.dispatch("s1", lead)
        self.ok("unknown SHA: held", "what this round was planned on moved" in out, out)

    def test_planned_matcher(self) -> None:
        """No plan row: no matcher; a directory row covers the files under it."""
        self.ok("no plans: None", scope_check.planned_matcher({}) is None)
        plans = {"p1-01.md": "## File structure\n| `src/` | new |\n## Task 1\n"}
        planned = scope_check.planned_matcher(plans)
        self.ok(
            "src/ covers src/x/y.py, not docs/b.md",
            planned is not None and planned("src/x/y.py") and not planned("docs/b.md"),
        )


class BasePinned(support.Sandbox):
    """A base move the user answered with --base is one report line.

    AC-P14-4-15: the hold already passes it; the report reads the record's answer
    stamp, never the transcript.
    """

    def test_answered_choice_is_one_line(self) -> None:
        """Pin and a catch-up that covers the move collapse it; the rest flag it."""
        repo = self.init_repo(self.T / "pin", commits=("base",))
        plan = repo / ".plan"
        _ = self.write(
            plan / "decisions/phase1/00-index.md",
            f"> **Base**: `main` at `{self.rev(repo, 'main')}`\n",
        )
        _ = self.write(
            plan / "plans/p1-01-x.md",
            "# p1-01-x\n\n## File structure\n| `src/a.py` | change |\n\n## Task 1\n",
        )
        _ = self.write(repo / "src/a.py", "a\n")
        _ = self.git("-C", repo, "add", "src/a.py")
        _ = self.git("-C", repo, "commit", "-q", "-m", "theirs")

        def report(**record: object) -> str:
            budget: dict[str, object] = {
                "label": "p1",
                "estimate": 4.0,
                "phase": "1",
                "at": "2026-01-01T00:00:00Z",
                "session": "s1",
                **record,
            }
            _ = self.write(
                plan / common.BUDGETS, json.dumps({"budgets": [budget]}) + "\n"
            )
            return self.py(RS, plan, "--phase", "1", "--repo", repo).out

        answered = "2026-01-01T00:00:00Z"
        collapsed = "base moved, answered *1 moves covered by --base"
        out = report(base="pin", answered=answered)
        self.ok(
            "pin answered: one line",
            grep(out, f"{collapsed} pin")
            and not grep(out, "base moved  *main")
            and out.count("base moved") == 1,
            out,
        )
        out = report(base="pin")
        self.ok(
            "pin never answered: the move flagged",
            grep(out, "base moved  *main 1 commits") and "answered" not in out,
            out,
        )
        from dsp_route import report as rep  # lazy, as the hook imports it (TID253)

        moved = rep.round_moved(plan, common.RouteArgs(repo=str(repo), phase="1"))
        out = report(base="catch-up", answered=answered, moved=moved)
        self.ok(
            "catch-up covering the move: one line",
            grep(out, f"{collapsed} catch-up") and not grep(out, "base moved  *main"),
            out,
        )
        out = report(base="catch-up", answered=answered, moved=[])
        self.ok(
            "catch-up not covering the move: the move flagged",
            grep(out, "base moved  *main 1 commits") and "answered" not in out,
            out,
        )


class LaneGitCalls(support.Sandbox):
    """The report's git calls do not grow with its merged lanes.

    The hook runs the report after a tool call; at two git calls a lane, a route with
    47 lane checkpoints on a slow drive spent 24 s in each.
    """

    def test_git_calls(self) -> None:
        """Eight merged lanes cost the report as many git calls as two."""
        tg = self.T / "calls"
        repo, log, wrapper = tg / "r", tg / "git.log", tg / "bin/git"
        _ = self.init_repo(repo, commits=("base",))
        _ = self.write(
            wrapper,
            f'#!/bin/sh\necho x >> "{log}"\nexec "{shutil.which("git")}" "$@"\n',
        )
        self.chmod_x(wrapper)
        env = {"PATH": f"{wrapper.parent}:{self.env['PATH']}"}

        def calls(lanes: range) -> tuple[int, str]:
            for i in lanes:
                _ = self.git("-C", repo, "commit", "-q", "--allow-empty", "-m", f"l{i}")
                _ = self.write(
                    tg / f"plan/lanes/p1-{i:02d}-checkpoint.md",
                    f"Final SHA: {self.rev(repo)}\n",
                )
            _ = self.write(log, "")
            out = self.py(RS, tg / "plan", "--phase", "1", "--repo", repo, env=env).out
            return len(log.read_text().splitlines()), out

        two, _ = calls(range(2))
        eight, out = calls(range(2, 8))
        self.ok(
            f"report: 8 merged lanes take as many git calls as 2 ({eight} vs {two})",
            eight == two and grep(out, "8 checkpoints .* 8 merged into main"),
            out,
        )


class LaneMovedPastMerge(support.Sandbox):
    """F41: a lane's commits past its merged SHA that main lacks.

    A lane the integrator rebased and merged has none, though its tip is not the
    checkpoint's SHA.
    """

    def test_f41(self) -> None:
        """A rebased and merged lane has not moved; a later commit has."""
        tf = self.T / "f41"
        r, wt = tf / "r", tf / "wt"
        _ = self.init_repo(r, commits=("base",))
        _ = self.git("-C", r, "worktree", "add", "-q", "-b", "p1-01-a", wt)
        _ = self.write(wt / "x", "x\n")
        _ = self.git("-C", wt, "add", "x")
        _ = self.git("-C", wt, "commit", "-q", "-m", "lane")
        c1 = self.rev(wt)
        _ = self.write(r / "y", "y\n")
        _ = self.git("-C", r, "add", "y")
        _ = self.git("-C", r, "commit", "-q", "-m", "main2")
        _ = self.git("-C", wt, "rebase", "-q", "main")
        _ = self.git("-C", r, "merge", "-q", "--ff-only", "p1-01-a")
        cp = self.write(
            tf / "plan/lanes/p1-01-a-checkpoint.md",
            f"Worktree: {wt}\nFinal SHA: {c1}\n",
        )
        self.touch(cp, -3600)

        def report() -> str:
            return self.py(
                RS, tf / "plan", "--phase", "1", "--repo", r, "--all", merge=True
            ).out

        out = report()
        self.ok(
            "report: a lane rebased and merged has not moved past its SHA",
            grep(out, "p1-01-a .*merged") and not grep(out, "F41"),
            out,
        )
        _ = self.write(wt / "z", "z\n")
        _ = self.git("-C", wt, "add", "z")
        _ = self.git("-C", wt, "commit", "-q", "-m", "late")
        out = report()
        self.ok(
            "report: a lane commit after its merge, missing from main, is flagged",
            grep(out, "lane moved past its merged SHA *p1-01-a (1 commits, F41)"),
            out,
        )
        # a red CI-harness run is reported like any gate log, though it is no full gate
        _ = self.write(
            tf / "plan/lanes/p1-01-a-gate-pg.log",
            f"sha={c1} dirty=0\nharness=pg\n3 failed\nexit=1\n",
        )
        out = report()
        self.ok(
            "report: a red CI-harness gate log is flagged",
            grep(out, "gates .* 1 red")
            and grep(out, "RED harness=pg exit=1 *lanes/p1-01-a-gate-pg.log"),
            out,
        )


class RungSWithoutRepo(support.Sandbox):
    """A rung-S route activated without --repo: no D file is pending.

    Its marker sits in the planning dir's repository, and its index rows are the
    decisions — no D file is pending (templates.md §1).
    """

    def test_rung_s_without_repo(self) -> None:
        """The report lists the index rows as the decisions, none pending."""
        sr = self.init_repo(self.T / "sr")
        _ = self.write(
            sr / ".plan/decisions/phase1/00-index.md", "| D1 | a |\n| D2 | b |\n"
        )
        _ = self.py(
            RS,
            sr / ".plan",
            "--phase",
            "1",
            "--activate",
            "--rung",
            "S",
            session="rs1",
            cwd=self.T,
        )
        out = self.hook_out(
            '{"hook_event_name":"PostToolUse","session_id":"rs1","cwd":"/tmp",'
            '"tool_name":"Read"}'
        ).out
        self.ok(
            "report: a rung-S route without --repo lists no D file as pending",
            grep(out, "decisions  0 D files (2 in the index)")
            and not grep(out, "pending"),
            out,
        )


class NoIndexLock(support.Sandbox):
    """The hook reads a lane worktree's status without taking or rewriting its index."""

    def test_hook_takes_no_lock(self) -> None:
        """A stat-dirty worktree's index is the same before and after the hook."""
        r, wt = self.T / "lock/r", self.T / "lock/wt"
        _ = self.init_repo(r, commits=())
        _ = self.write(r / "g", "g\n")
        _ = self.write(r / "h", "h\n")
        _ = self.git("-C", r, "add", "g", "h")
        _ = self.git("-C", r, "commit", "-q", "-m", "base")
        _ = self.git("-C", r, "worktree", "add", "-q", "-b", "p1-01-a", wt)
        _ = self.git("-C", wt, "commit", "-q", "--allow-empty", "-m", "l1")
        cp = r / ".plan/lanes/p1-01-a-checkpoint.md"
        _ = self.write(cp, f"Worktree: {wt}\nFinal SHA: {self.rev(wt)}\n")
        self.touch(cp, -3600)
        _ = self.py(
            RS, r / ".plan", "--phase", "1", "--repo", r, "--activate", session="lk1"
        )
        _ = self.write(wt / "h", "h changed\n")
        self.stat_dirty(wt / "g")
        before = self.index_state(wt)
        _ = self.hook_out(ev("PostToolUse", "lk1", '"tool_name":"Read"'))
        after = self.index_state(wt)
        self.ok(
            "hook: index unchanged and no index.lock in a stat-dirty lane worktree",
            after == before,
            f"before {before}\nafter  {after}",
        )
        common = self.git(
            "-C", r, "rev-parse", "--path-format=absolute", "--git-common-dir"
        )
        lasts = list(Path(common).glob("dsp-route-*.last"))
        self.ok(
            f"hook: {len(lasts)} state file, holding the lane's uncommitted change",
            len(lasts) == 1
            and grep(lasts[0].read_text(), "1 uncommitted in its worktree"),
            [p.read_text() for p in lasts],
        )
        _ = self.git("-C", wt, "status", "--porcelain")
        control = self.index_state(wt)
        self.ok(
            "control: plain git status rewrites the index the hook left unchanged",
            control != before,
            f"before {before}\ncontrol {control}",
        )


class DeltaLaneLine(support.Sandbox):
    """The hook's delta: a lane line that changed is no cleared flag."""

    def test_changed_lane_line(self) -> None:
        """A lane's new commit changes its line; the delta does not call it cleared."""
        tc = self.T / "cl"
        r, wt = tc / "r", tc / "wt"
        _ = self.init_repo(r, commits=("base",))
        _ = self.git("-C", r, "worktree", "add", "-q", "-b", "p1-01-a", wt)
        _ = self.git("-C", wt, "commit", "-q", "--allow-empty", "-m", "l1")
        cp = r / ".plan/lanes/p1-01-a-checkpoint.md"
        _ = self.write(cp, f"Worktree: {wt}\nFinal SHA: {self.rev(wt)}\n")
        self.touch(cp, -3600)
        _ = self.py(
            RS, r / ".plan", "--phase", "1", "--repo", r, "--activate", session="rc1"
        )
        cev = (
            '{"hook_event_name":"PostToolUse","session_id":"rc1","cwd":"/tmp",'
            '"tool_name":"Read"}'
        )
        _ = self.hook_out(cev)
        _ = self.git("-C", wt, "commit", "-q", "--allow-empty", "-m", "l2")
        _ = self.write(cp, f"Final SHA: {self.rev(wt)}\n")
        self.touch(cp, -3600)
        self.rm(*(self.HOME / ".claude/dsp-routes").glob("rc1.*.checked"))
        out = self.hook_out(cev).out
        self.ok(
            "hook delta: a changed lane line is no cleared flag",
            grep(out, "changed between") and not grep(out, "flags cleared"),
            out,
        )


if __name__ == "__main__":
    _ = unittest.main()
