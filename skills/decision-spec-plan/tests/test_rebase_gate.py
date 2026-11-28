# SPDX-License-Identifier: MIT
"""push_guard.py and the user's gate rulings, on both of its paths.

Each row runs twice: as a real push through git's pre-push hook (the shim --activate
installs), and as the PreToolUse:Bash guard on a repository whose core.hooksPath runs
no shim, so the guard checks the refspecs itself.
"""

import contextlib
import io
import itertools
import json
import os
import re
import shutil
import sys
import unittest
from pathlib import Path
from typing import ClassVar, NamedTuple, cast
from unittest import mock

from typing_extensions import override

import support
from dsp_route import common
from support import GUARD, RS, Result
from test_git_deadline import RUNNER

UNGATED = (
    "[push_guard] {ref}: no gate log needed — the user ruled this branch ungated "
    "({id}): CI is its gate, and it has not run on this commit yet."
)
UNGATED_LEN = 138  # the pass line's template characters, placeholders included
REBASE = (
    "[push_guard] {ref}: range-diff {n} of {n} '=' against {G12} ({log}) — this tree "
    "was never gated: patch equality misses a change on the new base. Name that in the "
    "push ask (execution.md)."
)
REBASE_LEN = 186
COUNTS = "range-diff against {G12} ({log}): {eq} '=', {bang} '!', {lt} '<', {gt} '>'"
COUNTS_LEN = 74
NO_SUBJECT = "no gated head in this repository has this commit's subject"
REGISTRY = ".claude/dsp-routes"  # under HOME
HOOK_HELD = 1  # git's pre-push hook exits 1 on a held push
BASH_HELD = 2  # the Bash guard exits 2 on one


class Side(NamedTuple):
    """One of the guard's two paths: its repository, bare origin and session."""

    name: str
    repo: Path
    bare: Path
    session: str

    @property
    def hook(self) -> bool:
        """Whether a push here runs git's pre-push hook."""
        return self.name == "pre-push"


def ruling(n: int, kind: str, arg: str = "") -> dict[str, str]:
    """A gate ruling entry as `--gate-rule` records it, from a synthetic quote."""
    at = "2026-01-01T00:00:00Z"
    return {
        "id": f"GR{n}",
        "kind": kind,
        "arg": arg,
        "quote": "a synthetic ruling",
        "said": at,
        "at": at,
    }


def said(out: str) -> str:
    """What a guard run printed: its JSON's text when it printed one, else out."""
    try:
        data = cast("dict[str, dict[str, str]]", json.loads(out))
    except ValueError:
        return out
    spec = data.get("hookSpecificOutput", {})
    return spec.get("additionalContext") or spec.get("permissionDecisionReason") or out


class RebaseGate(support.Sandbox):
    """Two repositories at one commit, each with a bare origin and a route on main.

    origin's HEAD names `dflt`, so the default branch is not the route's main.
    """

    # git's hooks must run on the pre-push side: no global core.hooksPath
    no_hooks: ClassVar[bool] = False
    sides: ClassVar[list[Side]]
    commits: ClassVar["itertools.count[int]"]

    @override
    @classmethod
    def setUpClass(cls) -> None:
        """Create both sides and activate a route on each."""
        super().setUpClass()
        cls.commits = itertools.count()
        cls.sides = []
        for name in ("pre-push", "Bash"):
            repo, bare = cls.T / name, cls.T / f"{name}.git"
            _ = cls.git("init", "-q", "--bare", bare)
            _ = cls.init_repo(repo, commits=("one",))
            _ = cls.git("-C", repo, "remote", "add", "origin", bare)
            _ = cls.git(
                "-C",
                repo,
                "symbolic-ref",
                "refs/remotes/origin/HEAD",
                "refs/remotes/origin/dflt",
            )
            # two more names for the same bare repository: `up` records its HEAD as
            # develop, `nohead` records none
            for extra in ("up", "nohead"):
                _ = cls.git("-C", repo, "remote", "add", extra, bare)
            _ = cls.git(
                "-C",
                repo,
                "symbolic-ref",
                "refs/remotes/up/HEAD",
                "refs/remotes/up/develop",
            )
            # `pu` pushes to a URL of its own (its pushurl), its HEAD release; `loose`
            # is a repository no remote names
            for other in ("pu", "loose"):
                _ = cls.git("init", "-q", "--bare", cls.T / f"{name}-{other}.git")
            _ = cls.git("-C", repo, "remote", "add", "pu", cls.T / f"{name}-pu-f.git")
            pushurl = ("remote.pu.pushurl", cls.T / f"{name}-pu.git")
            _ = cls.git("-C", repo, "config", *pushurl)
            head = ("refs/remotes/pu/HEAD", "refs/remotes/pu/release")
            _ = cls.git("-C", repo, "symbolic-ref", *head)
            (repo / ".plan/lanes").mkdir(parents=True)
            side = Side(name, repo, bare, f"rg-{len(cls.sides)}")
            _ = cls.py(
                RS,
                repo / ".plan",
                "--phase",
                "1",
                "--repo",
                repo,
                "--main",
                "main",
                "--activate",
                session=side.session,
                merge=True,
            )
            if not side.hook:
                # a hooks directory with no shim: the Bash guard checks the push
                (cls.T / "no-shim").mkdir()
                _ = cls.git("-C", repo, "config", "core.hooksPath", cls.T / "no-shim")
            cls.sides.append(side)

    def set_marker(self, s: Side, **fields: object) -> None:
        """The route marker of s with fields set."""
        (path,) = (s.repo / ".git").glob("dsp-route*.json")
        m = cast("dict[str, object]", json.loads(path.read_text()))
        m.update(fields)
        _ = path.write_text(json.dumps(m))

    def fresh(self, s: Side, *gates: str) -> str:
        """A new commit on s's main, gated by each of gates ("" the full gate)."""
        n = next(self.commits)
        _ = self.write(s.repo / f"f{n}", f"{n}\n")
        _ = self.git("-C", s.repo, "add", f"f{n}")
        _ = self.git("-C", s.repo, "commit", "-q", "-m", f"c{n}")
        for label in gates:
            harness = ("--harness", label) if label else ()
            _ = self.py(
                "gate.py",
                s.repo / ".plan",
                f"g{n}",
                "--repo",
                s.repo,
                *harness,
                "--",
                "true",
                merge=True,
            )
        return self.rev(s.repo)

    def push(  # noqa: PLR0913 — the push, its expected outcome and where it goes
        self,
        s: Side,
        spec: str,
        *,
        passes: bool,
        rx: str = "",
        remote: str = "origin",
        bare: Path | None = None,
    ) -> None:
        """A push of spec to remote on s passes or holds, rx (re.search) in its output.

        On the pre-push side the bare repository's ref shows whether the commit went out
        (s's bare origin unless bare names another). What it printed is kept in `last`.
        """
        r: Result
        sha = self.rev(s.repo, spec.partition(":")[0].removeprefix("+"))
        dst = spec.rpartition(":")[2]
        if s.hook:
            r = self.run_(
                ["git", "push", "-q", remote, spec],
                cwd=s.repo,
                env={"CLAUDECODE": "1", "CLAUDE_CODE_SESSION_ID": s.session},
                merge=True,
            )
            theirs = self.git(
                "-C", bare or s.bare, "rev-parse", "-q", "--verify", dst, check=False
            ).out.strip()
            right = r.code == (0 if passes else HOOK_HELD) and (theirs == sha) == passes
        else:
            event = {
                "tool_input": {"command": f"git push {remote} {spec}"},
                "cwd": str(s.repo),
                "session_id": s.session,
            }
            r = self.py(GUARD, input=json.dumps(event), merge=True)
            right = r.code == (0 if passes else BASH_HELD)
        self.ok(
            f"{s.name}: {spec} {'passes' if passes else 'holds'}"
            + (f", printing /{rx}/" if rx else ""),
            right and (not rx or re.search(rx, said(r.out)) is not None),
            f"exit {r.code}: {r.out[:900]}",
        )
        self.last: str = r.out

    def test_ungated(self) -> None:
        """AC-P13-4-8: `ungated` exempts only matching branches, never main."""
        self.ok(
            f"the ungated line's template is {UNGATED_LEN} characters",
            len(UNGATED) == UNGATED_LEN,
        )
        line = re.escape(UNGATED.format(ref="refs/heads/feat/a", id="GR1"))
        for s in self.sides:
            self.set_marker(s, gate_rulings=[ruling(1, "ungated", "feat/*")])
            _ = self.fresh(s)
            self.push(s, "HEAD:refs/heads/feat/a", passes=True, rx=line)
            for ref in ("other", "main", "dflt"):
                self.push(s, f"HEAD:refs/heads/{ref}", passes=False, rx="not gated: ")
            self.set_marker(s, gate_rulings=[ruling(1, "ungated")])
            _ = self.fresh(s)
            tag = f"v{next(self.commits)}"
            _ = self.git("-C", s.repo, "tag", tag)
            self.push(s, f"refs/tags/{tag}", passes=False, rx="not gated: ")
            self.push(s, "HEAD:refs/heads/main", passes=False, rx="not gated: ")
            self.push(s, "HEAD:refs/heads/dflt", passes=False, rx="not gated: ")
            self.push(s, "HEAD:refs/heads/any", passes=True, rx=r"ruled this branch")
            self.set_marker(s, sins="on")
            _ = self.fresh(s)
            self.push(s, "HEAD:refs/heads/feat/b", passes=False, rx="not reviewed: ")
            self.set_marker(s, sins="off", gate_rulings=[])
        bash = self.sides[1]
        self.set_marker(bash, gate_rulings=[ruling(1, "ungated", "feat/*")])
        _ = self.fresh(bash)
        event = {
            "tool_input": {
                "command": "DSP_SKIP_REVIEW=1 git push origin HEAD:refs/heads/feat/c"
            },
            "cwd": str(bash.repo),
            "session_id": bash.session,
        }
        r = self.py(GUARD, input=json.dumps(event), merge=True)
        self.ok(
            "a bypass ask carries the pass line in its reason",
            r.code == 0
            and '"ask"' in r.out
            and UNGATED.format(ref="refs/heads/feat/c", id="GR1") in said(r.out),
            r.out[:900],
        )
        self.set_marker(bash, gate_rulings=[])

    def test_ungated_protects_every_default(self) -> None:
        """A bare `ungated` exempts no spelling of main or master, nor a remote's HEAD.

        A remote that stores refs case-insensitively updates main from a push to MAIN.
        """
        held = "not gated: "
        for s in self.sides:
            self.set_marker(s, gate_rulings=[ruling(1, "ungated")])
            _ = self.fresh(s)
            for ref in ("MAIN", "Master"):
                self.push(s, f"HEAD:refs/heads/{ref}", passes=False, rx=held)
            up = "up"  # its recorded HEAD is develop
            self.push(s, "HEAD:refs/heads/develop", passes=False, rx=held, remote=up)
            self.push(s, "HEAD:refs/heads/feat-x", passes=True, remote=up)
            for ref in ("main", "master"):
                dst = f"HEAD:refs/heads/{ref}"
                self.push(s, dst, passes=False, rx=held, remote="nohead")
            # a push by URL counts as each remote with that url or pushurl: their
            # HEADs are protected, any other branch is exempt
            for i, url in enumerate((str(s.bare), f"file://{s.bare}")):
                dst = "HEAD:refs/heads/develop"
                self.push(s, dst, passes=False, rx=held, remote=url)
                dst = f"HEAD:refs/heads/feat-u{i}"
                self.push(s, dst, passes=True, rx="ruled this branch", remote=url)
            pu = self.T / f"{s.name}-pu.git"
            dst = "HEAD:refs/heads/release"
            self.push(s, dst, passes=False, rx=held, remote=str(pu))
            dst = "HEAD:refs/heads/feat-p"
            self.push(s, dst, passes=True, remote=str(pu), bare=pu)
            self.set_marker(s, gate_rulings=[ruling(1, "ungated", "*")])
            loose = str(self.T / f"{s.name}-loose.git")
            rx = f"{held}.*covers only a push to a configured remote"
            self.push(s, "HEAD:refs/heads/feat-y", passes=False, rx=rx, remote=loose)
            self.set_marker(s, gate_rulings=[])

    def test_final(self) -> None:
        """AC-P13-4-9: `final` adds a harness each push to main needs."""
        for s in self.sides:
            self.set_marker(s, gate_rulings=[ruling(1, "final", "e2e")])
            _ = self.fresh(s, "")
            self.push(
                s,
                "HEAD:refs/heads/main",
                passes=False,
                rx=r"not passed by the CI harness: .*\(e2e\)(.|\n)*--harness e2e ",
            )
            self.push(s, "HEAD:refs/heads/feat/x", passes=True)
            _ = self.fresh(s, "", "e2e")
            self.push(s, "HEAD:refs/heads/main", passes=True)
            self.set_marker(s, ci_harness="db")
            _ = self.fresh(s, "", "e2e")
            self.push(s, "HEAD:refs/heads/main", passes=False, rx=r"\(db\)")
            self.ok(
                f"{s.name}: the hold names only the failing label",
                "(e2e)" not in self.last and "`db, e2e`" in self.last,
                self.last[:900],
            )
            _ = self.fresh(s, "", "db")
            self.push(s, "HEAD:refs/heads/main", passes=False, rx=r"\(e2e\)")
            _ = self.fresh(s, "", "db", "e2e")
            self.push(s, "HEAD:refs/heads/main", passes=True)
            self.set_marker(s, ci_harness="", gate_rulings=[])

    def test_skip_is_no_bypass(self) -> None:
        """AC-P13-4-10: a `skip` ruling lets no ungated commit out."""
        for s in self.sides:
            self.set_marker(s, gate_rulings=[ruling(1, "skip", "ruff")])
            _ = self.fresh(s)
            self.push(s, "HEAD:refs/heads/main", passes=False, rx="not gated: ")
            self.set_marker(s, gate_rulings=[])

    def test_unreadable_rulings(self) -> None:
        """A gate_rulings field that is not a list holds every push of the route."""
        for s in self.sides:
            self.set_marker(s, gate_rulings="GR1")
            _ = self.fresh(s, "")
            self.push(
                s,
                "HEAD:refs/heads/feat/u",
                passes=False,
                rx="gate_rulings cannot be read — re-run --activate",
            )
            self.set_marker(s, gate_rulings=[])

    # A rebase of a gated head onto a moved main. Each case builds its branches from
    # main's tip on one side: g<k> the gated head G, m<k> the remote's new main (set as
    # refs/remotes/origin/main), c<k> the pushed C.

    def start(self, s: Side, **files: str) -> tuple[str, str]:
        """A new case on s: (k, its base), the base a commit of files on main's tip.

        s is left on branch g<k> at the base.
        """
        k = str(next(self.commits))
        self.on(s, f"g{k}", "main")
        base = self.commit(s, f"base{k}", **(files or {f"base{k}": "base\n"}))
        return k, base

    def on(self, s: Side, branch: str, start: str) -> None:
        """S on a new branch at start."""
        _ = self.git("-C", s.repo, "checkout", "-q", "-B", branch, start)

    def commit(self, s: Side, subject: str, **files: str) -> str:
        """A commit on s's branch writing each file's text; its SHA."""
        for name, text in files.items():
            _ = self.write(s.repo / name, text)
            _ = self.git("-C", s.repo, "add", name)
        _ = self.git("-C", s.repo, "commit", "-q", "-m", subject)
        return self.rev(s.repo)

    def gate(self, s: Side) -> tuple[str, str]:
        """A passing full-gate log of s's HEAD: (HEAD, the log's name)."""
        n = next(self.commits)
        _ = self.py(
            "gate.py", s.repo / ".plan", f"g{n}", "--repo", s.repo, "--", "true"
        )
        return self.rev(s.repo), f"g{n}-gate.log"

    def main_at(self, s: Side, sha: str | None) -> None:
        """S's refs/remotes/origin/main at sha; None deletes it."""
        ref = "refs/remotes/origin/main"
        _ = self.git("-C", s.repo, "update-ref", *((ref, sha) if sha else ("-d", ref)))

    def moved(self, s: Side, k: str, base: str, **files: str) -> str:
        """The remote's main moved past base by a commit of files (or another file)."""
        self.on(s, f"m{k}", base)
        m = self.commit(s, f"main{k}", **(files or {f"other{k}": "other\n"}))
        self.main_at(s, m)
        return m

    def picked(self, s: Side, k: str, onto: str, *shas: str) -> str:
        """c<k>: shas cherry-picked onto onto, s back on main; its SHA."""
        self.on(s, f"c{k}", onto)
        _ = self.git("-C", s.repo, "cherry-pick", "--allow-empty", *shas)
        c = self.rev(s.repo)
        _ = self.git("-C", s.repo, "checkout", "-q", "main")
        return c

    def sent(self, s: Side, k: str, *, passes: bool, rx: str) -> None:
        """A push of c<k> to refs/heads/c<k> passes or holds, printing rx."""
        ref = f"refs/heads/c{k}"
        self.push(s, f"{ref}:{ref}", passes=passes, rx=rx)

    def two(self, s: Side) -> tuple[str, str, str, str, str]:
        """A case whose G is two commits on the base: (k, base, a, G, G's log)."""
        k, base = self.start(s)
        a = self.commit(s, f"a{k}", **{f"a{k}": "a\n"})
        _ = self.commit(s, f"b{k}", **{f"b{k}": "b\n"})
        g, log = self.gate(s)
        return k, base, a, g, log

    def test_identical_rebase_passes(self) -> None:
        """AC-P13-4-11: every patch `=` in order passes, printing the pass line."""
        self.ok(
            f"the pass line's template is {REBASE_LEN} characters",
            len(REBASE) == REBASE_LEN,
        )
        for s in self.sides:
            k, base, a, g, log = self.two(s)
            m = self.moved(s, k, base)
            c = self.picked(s, k, m, a, g)
            self.ok(
                f"{s.name}: C's tree is not G's", self.tree(s, c) != self.tree(s, g)
            )
            line = REBASE.format(ref=f"refs/heads/c{k}", n=2, G12=g[:12], log=log)
            self.sent(s, k, passes=True, rx=re.escape(line))

    def test_the_named_risk_passes(self) -> None:
        """AC-P13-4-11: a rebase onto a base that breaks its head still passes.

        The new base changes the signature of a function G calls: every patch is `=`,
        so the push passes though C's tree calls f wrongly. This row documents the
        risk the pass line names; nothing here catches it.
        """
        for s in self.sides:
            k, base = self.start(s, **{"lib.py": "def f(x):\n    return x\n"})
            _ = self.commit(s, f"use{k}", **{f"use{k}.py": "from lib import f\nf(1)\n"})
            g, log = self.gate(s)
            m = self.moved(s, k, base, **{"lib.py": "def f(x, y):\n    return x\n"})
            _ = self.picked(s, k, m, g)
            line = REBASE.format(ref=f"refs/heads/c{k}", n=1, G12=g[:12], log=log)
            self.sent(s, k, passes=True, rx=re.escape(line))

    def tree(self, s: Side, sha: str) -> str:
        """The tree of commit sha on s."""
        return self.rev(s.repo, f"{sha}^{{tree}}")

    def counts(self, g: str, log: str, *n: int) -> str:
        """The hold's count line for G, as a regular expression."""
        eq, bang, lt, gt = n
        line = COUNTS.format(G12=g[:12], log=log, eq=eq, bang=bang, lt=lt, gt=gt)
        return re.escape(line)

    def test_changed_context_holds(self) -> None:
        """AC-P13-4-12: a base that changes a patch's context line gives `!`."""
        self.ok(
            f"the count line's template is {COUNTS_LEN} characters",
            len(COUNTS) == COUNTS_LEN,
        )
        lines = [f"{i}\n" for i in range(1, 8)]
        for s in self.sides:
            k, base = self.start(s, x="".join(lines))
            mine = lines.copy()
            mine[3] = "four\n"
            _ = self.commit(s, f"x{k}", x="".join(mine))
            g, log = self.gate(s)
            theirs = lines.copy()
            theirs[1] = "two\n"
            m = self.moved(s, k, base, x="".join(theirs))
            _ = self.picked(s, k, m, g)
            self.sent(s, k, passes=False, rx=self.counts(g, log, 0, 1, 0, 0))

    def test_dropped_commit_holds(self) -> None:
        """AC-P13-4-12: C without one of G's commits."""
        for s in self.sides:
            k, base, _a, g, log = self.two(s)
            m = self.moved(s, k, base)
            _ = self.picked(s, k, m, g)
            self.sent(s, k, passes=False, rx=self.counts(g, log, 1, 0, 1, 0))

    def test_added_commit_holds(self) -> None:
        """AC-P13-4-12: C with a commit G lacks, between G's two."""
        for s in self.sides:
            k, base, a, g, log = self.two(s)
            m = self.moved(s, k, base)
            self.on(s, f"c{k}", m)
            _ = self.git("-C", s.repo, "cherry-pick", a)
            _ = self.commit(s, f"extra{k}", **{f"extra{k}": "x\n"})
            _ = self.git("-C", s.repo, "cherry-pick", g)
            _ = self.git("-C", s.repo, "checkout", "-q", "main")
            self.sent(s, k, passes=False, rx=self.counts(g, log, 2, 0, 0, 1))

    def test_merge_in_the_gated_range_holds(self) -> None:
        """AC-P13-4-12: a merge between G's base and G."""
        for s in self.sides:
            k, base = self.start(s)
            a = self.commit(s, f"a{k}", **{f"a{k}": "a\n"})
            self.on(s, f"side{k}", base)
            side = self.commit(s, f"side{k}", **{f"side{k}": "s\n"})
            _ = self.git("-C", s.repo, "checkout", "-q", f"g{k}")
            _ = self.git("-C", s.repo, "merge", "-q", "--no-ff", "-m", f"m{k}", side)
            _ = self.commit(s, f"b{k}", **{f"b{k}": "b\n"})
            g, _log = self.gate(s)
            m = self.moved(s, k, base)
            _ = self.picked(s, k, m, a, side, g)
            self.sent(s, k, passes=False, rx=r"a merge in [0-9a-f]{12}\.\.[0-9a-f]{12}")

    def test_evil_merge_holds(self) -> None:
        """AC-P13-4-12: a merge in C's range, whose own change range-diff cannot see."""
        for s in self.sides:
            k, base, a, g, _log = self.two(s)
            m = self.moved(s, k, base)
            _ = self.picked(s, k, m, a, g)
            _ = self.git("-C", s.repo, "checkout", "-q", f"c{k}")
            _ = self.write(s.repo / f"evil{k}", "evil\n")
            _ = self.git("-C", s.repo, "add", f"evil{k}")
            tree = self.git("-C", s.repo, "write-tree")
            args = ("commit-tree", tree, "-p", "HEAD", "-p", m, "-m", f"b{k}")
            evil = self.git("-C", s.repo, *args)
            _ = self.git("-C", s.repo, "reset", "-q", "--hard")
            _ = self.git("-C", s.repo, "update-ref", f"refs/heads/c{k}", evil)
            _ = self.git("-C", s.repo, "checkout", "-q", "main")
            self.sent(s, k, passes=False, rx=r"a merge in [0-9a-f]{12}\.\.[0-9a-f]{12}")

    def test_reordered_holds(self) -> None:
        """AC-P13-4-12: G's patches, all `=`, in another order."""
        for s in self.sides:
            k, base, a, b, _log = self.two(s)
            _ = self.git("-C", s.repo, "checkout", "-q", f"g{k}")
            _ = self.commit(s, f"c{k}", **{f"c{k}": "c\n"})
            g, log = self.gate(s)
            m = self.moved(s, k, base)
            _ = self.picked(s, k, m, b, a, g)
            self.sent(
                s, k, passes=False, rx=re.escape(f"{log}): 3 '=' pairs out of order")
            )

    def test_missing_head_holds(self) -> None:
        """AC-P13-4-12: a passing log whose head git lacks drops out."""
        for s in self.sides:
            k, base, a, g, _log = self.two(s)
            m = self.moved(s, k, base)
            _ = self.picked(s, k, m, a, g)
            ghost = "0123456789abcdef" * 2 + "01234567"
            _ = self.write(
                s.repo / f".plan/lanes/ghost{k}-gate.log",
                f"sha={ghost} dirty=0\ncmd=true\nexit=0\n",
            )
            # G's own log would pass C: only the ghost's is left
            for log in (s.repo / ".plan/lanes").glob("*-gate.log"):
                if f"sha={g} " in log.read_text():
                    log.unlink()
            self.sent(s, k, passes=False, rx=NO_SUBJECT)

    def test_no_remote_main_holds(self) -> None:
        """AC-P13-4-12: no refs/remotes/origin/main to rebase onto."""
        for s in self.sides:
            k, base, a, g, _log = self.two(s)
            m = self.moved(s, k, base)
            _ = self.picked(s, k, m, a, g)
            self.main_at(s, None)
            self.sent(
                s, k, passes=False, rx="refs/remotes/origin/main does not resolve"
            )

    def test_older_base_holds(self) -> None:
        """AC-P13-4-12: C on an older base than G's (B0 no ancestor of B1)."""
        for s in self.sides:
            k, base, a, g, _log = self.two(s)
            self.main_at(s, base)
            _ = self.picked(s, k, f"{base}~1", a, g)
            self.sent(s, k, passes=False, rx=r"is no ancestor of this commit's base")

    def test_other_subject_holds(self) -> None:
        """AC-P13-4-12: a C whose subject is not G's."""
        for s in self.sides:
            k, base, a, g, _log = self.two(s)
            m = self.moved(s, k, base)
            _ = self.picked(s, k, m, a, g)
            _ = self.git("-C", s.repo, "checkout", "-q", f"c{k}")
            _ = self.git("-C", s.repo, "commit", "-q", "--amend", "-m", f"b{k} again")
            _ = self.git("-C", s.repo, "checkout", "-q", "main")
            self.sent(s, k, passes=False, rx=NO_SUBJECT)

    def test_the_cap_holds(self) -> None:
        """AC-P13-4-12: only the newest five heads with C's subject are compared."""
        for s in self.sides:
            k, base = self.start(s)
            heads: list[tuple[str, str]] = []
            for i in range(6):
                self.on(s, f"g{k}-{i}", base)
                _ = self.commit(s, f"s{k}", **{f"s{k}": f"{i}\n"})
                heads.append(self.gate(s))
            m = self.moved(s, k, base)
            _ = self.picked(s, k, m, heads[0][0])  # equal to the oldest only
            g, log = heads[-1]
            rx = (
                # a one-line file whose line differs: range-diff pairs nothing
                self.counts(g, log, 0, 0, 1, 1)
                + ".*"
                + re.escape("newest 5 of 6 subject matches checked (the cap)")
            )
            self.sent(s, k, passes=False, rx=rx)

    def test_filtered_content_holds(self) -> None:
        """A range-diff `=` over binary or `-diff` content that differs holds.

        range-diff reads `Binary files differ` on both sides of such a pair; the
        patch-id of each commit's full binary diff tells them apart. The same binary
        change rebased cleanly still passes. `-diff` sits in .git/info/attributes:
        range-diff reads the checkout's attributes, and main's has no .gitattributes.
        """
        for s in self.sides:
            info = s.repo / ".git/info/attributes"
            for name, attr, good, evil in (
                ("b.bin", "", "\0\1GOOD", "\0\1EVIL"),
                ("t.txt", "*.txt -diff\n", "good\n", "evil\n"),
            ):
                _ = self.write(info, attr)
                try:
                    start = "\0\1base" if name == "b.bin" else "base\n"
                    k, base = self.start(s, **{name: start})
                    _ = self.commit(s, f"swap{k}", **{name: good})
                    _ = self.gate(s)
                    self.on(s, f"c{k}", self.moved(s, k, base))
                    _ = self.commit(s, f"swap{k}", **{name: evil})
                    _ = self.git("-C", s.repo, "checkout", "-q", "main")
                    rx = "'=' but binary or filtered content differs at 1"
                    self.sent(s, k, passes=False, rx=rx)
                finally:
                    info.unlink()
            k, base = self.start(s, **{"b.bin": "\0\1base"})
            _ = self.commit(s, f"swap{k}", **{"b.bin": "\0\1GOOD"})
            g, log = self.gate(s)
            _ = self.picked(s, k, self.moved(s, k, base), g)
            line = REBASE.format(ref=f"refs/heads/c{k}", n=1, G12=g[:12], log=log)
            self.sent(s, k, passes=True, rx=re.escape(line))

    def remote_main(self, s: Side, sha: str, branch: str = "main") -> None:
        """S's bare origin's branch (main by default) at sha, fetched from s."""
        _ = self.git("-C", s.repo, "branch", "-f", "remote-tip", sha)
        spec = f"+refs/heads/remote-tip:refs/heads/{branch}"
        _ = self.git("-C", s.bare, "fetch", "-q", s.repo, spec)

    def restored(self, repo: Path, ref: str) -> None:
        """Repo's ref put back as it is now, after the test."""
        was = self.git(
            "-C", repo, "rev-parse", "-q", "--verify", ref, check=False
        ).out.strip()
        self.addCleanup(
            self.git, "-C", repo, "update-ref", *((ref, was) if was else ("-d", ref))
        )

    def test_push_to_a_protected_branch_reads_the_remote_tip(self) -> None:
        """A pre-push to MAIN or a protected branch takes M from git's input.

        A remote that stores refs case-insensitively updates main from MAIN; the
        remote's recorded HEAD (develop on `up`) is protected as main is. With the
        tracking ref at an ungated X under C, X would hide as the base.
        """
        s = self.sides[0]
        for remote, branch, tracking in (
            ("origin", "MAIN", "refs/remotes/origin/main"),
            ("up", "develop", "refs/remotes/up/main"),
        ):
            ref = f"refs/heads/{branch}"
            self.restored(s.bare, ref)
            self.restored(s.repo, tracking)
            k, base, a, g, log = self.two(s)
            self.remote_main(s, base, branch)
            self.on(s, f"x{k}", base)
            x = self.commit(s, f"x{k}", **{f"x{k}": "x\n"})
            _ = self.git("-C", s.repo, "update-ref", tracking, x)
            _ = self.picked(s, k, x, a, g)
            rx = self.counts(g, log, 2, 0, 0, 1)
            self.push(s, f"refs/heads/c{k}:{ref}", passes=False, rx=rx, remote=remote)

    def test_push_to_main_reads_the_remote_tip(self) -> None:
        """A pre-push to main takes M from git's input, never the tracking ref.

        `git update-ref` sets refs/remotes/origin/main anywhere: with it at an ungated
        X under C, X would hide as the base. The Bash path has no such input; the
        pre-push hook that follows it checks.
        """
        s = self.sides[0]
        ref = "refs/heads/main"
        self.restored(s.bare, ref)
        # the tracking ref at the remote's real tip: passes as before
        k, base, a, g, log = self.two(s)
        m = self.moved(s, k, base)
        self.remote_main(s, m)
        _ = self.picked(s, k, m, a, g)
        line = REBASE.format(ref=f"refs/heads/c{k}", n=2, G12=g[:12], log=log)
        self.push(s, f"refs/heads/c{k}:{ref}", passes=True, rx=re.escape(line))
        # forged: the tracking ref at X, an ungated commit on the remote's real main
        k, base, a, g, log = self.two(s)
        self.remote_main(s, base)
        self.on(s, f"x{k}", base)
        x = self.commit(s, f"x{k}", **{f"x{k}": "x\n"})
        self.main_at(s, x)
        _ = self.picked(s, k, x, a, g)
        rx = self.counts(g, log, 2, 0, 0, 1)
        self.push(s, f"refs/heads/c{k}:{ref}", passes=False, rx=rx)
        # the remote's tip is a commit this repository lacks: a forced push holds
        k, base, a, g, _log = self.two(s)
        m = self.moved(s, k, base)
        self.remote_main(s, m)
        tree = f"{m}^{{tree}}"
        y = self.git("-C", s.bare, "commit-tree", tree, "-p", m, "-m", f"y{k}")
        _ = self.git("-C", s.bare, "update-ref", ref, y.strip())
        _ = self.picked(s, k, m, a, g)
        rx = re.escape("fetch first: the remote's main is not in this repository")
        self.push(s, f"+refs/heads/c{k}:{ref}", passes=False, rx=rx)
        # the remote has no main: the tracking ref, whatever it names, is not used
        _ = self.git("-C", s.bare, "update-ref", "-d", ref)
        rx = re.escape("the remote has no main to compare with")
        self.push(s, f"refs/heads/c{k}:{ref}", passes=False, rx=rx)

    def test_odd_config(self) -> None:
        """AC-P13-4-13: config that changes git's output parses or holds, never passes.

        An unequal rebase holds; an equal one passes or holds; neither crashes.
        """
        for key, value in (
            ("color.ui", "always"),
            ("log.showSignature", "true"),
            ("diff.noprefix", "true"),
        ):
            for s in self.sides:
                _ = self.git("-C", s.repo, "config", key, value)
                try:
                    k, base, _a, g, log = self.two(s)
                    m = self.moved(s, k, base)
                    _ = self.picked(s, k, m, g)
                    self.sent(s, k, passes=False, rx=self.counts(g, log, 1, 0, 1, 0))
                    k, base, a, g, _log = self.two(s)
                    m = self.moved(s, k, base)
                    _ = self.picked(s, k, m, a, g)
                    ref = f"refs/heads/c{k}"
                    r = self.py(
                        GUARD,
                        input=json.dumps(
                            {
                                "tool_input": {"command": f"git push origin {ref}"},
                                "cwd": str(s.repo),
                                "session_id": s.session,
                            }
                        ),
                        merge=True,
                    )
                    self.ok(
                        f"{key}={value}: an equal rebase passes or holds",
                        r.code in (0, BASH_HELD) and "Traceback" not in r.out,
                        r.out[:900],
                    )
                finally:
                    _ = self.git("-C", s.repo, "config", "--unset", key)

    def test_deadline_holds(self) -> None:
        """AC-P13-4-13: a range-diff or merge-base past the deadline holds the push.

        In process, with the hook's deadline at 1 s, and through `push_guard.py
        --pre-push` with the test runner's deadline override.
        """
        import push_guard  # the scripts' directory is on sys.path (conftest.py)

        s = self.sides[0]
        k, base, a, g, _log = self.two(s)
        c = self.picked(s, k, self.moved(s, k, base), a, g)
        ref = f"refs/heads/c{k}"
        line = f"{ref} {c} {ref} {'0' * 40}\n"
        real = shutil.which("git", path=self.env["PATH"]) or "git"
        runner = self.write(self.T / "deadline_run.py", RUNNER)
        for slow in ("range-diff", "merge-base"):
            shim = self.write(
                self.T / f"slow-{slow}/git",
                f'#!/bin/sh\nfor a in "$@"; do [ "$a" = {slow} ] && exec sleep 60; '
                f"done\nexec '{real}' \"$@\"\n",
            )
            self.chmod_x(shim)
            path = f"{shim.parent}{os.pathsep}{self.env['PATH']}"
            env = {**self.env, "PATH": path, "CLAUDE_CODE_SESSION_ID": s.session}
            err = io.StringIO()
            cwd = Path.cwd()
            os.chdir(s.repo)
            try:
                with (
                    mock.patch.dict(os.environ, env, clear=True),
                    mock.patch.object(common, "HOOK_GIT_SECONDS", 1),
                    mock.patch.object(push_guard, "REGISTRY", self.HOME / REGISTRY),
                    mock.patch.object(sys, "argv", [GUARD, "--pre-push", "origin"]),
                    mock.patch.object(sys, "stdin", io.StringIO(line)),
                    contextlib.redirect_stderr(err),
                ):
                    code = push_guard._pre_push()  # noqa: SLF001  # pyright: ignore[reportPrivateUsage]
            finally:
                os.chdir(cwd)
            self.ok(
                f"in process, {slow} past the deadline: held, naming it",
                code == HOOK_HELD and f"git {slow} " in err.getvalue(),
                err.getvalue()[:900],
            )
            r = self.run_(
                [support.PY, runner, GUARD, "--pre-push", "origin"],
                input=line,
                env={
                    "DEADLINE": "1",
                    "DEADLINE_PATH": str(shim.parent),
                    "CLAUDE_CODE_SESSION_ID": s.session,
                },
                cwd=s.repo,
                merge=True,
            )
            self.ok(
                f"--pre-push, {slow} past the deadline: held, naming it",
                r.code == HOOK_HELD and f"git {slow} " in r.out,
                r.out[:900],
            )


if __name__ == "__main__":
    _ = unittest.main()
