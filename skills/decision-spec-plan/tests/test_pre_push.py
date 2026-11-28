# SPDX-License-Identifier: MIT
"""git's own pre-push hook: --activate installs it, and it reads what git sends.

The hook reads the exact refs and commits git sends; the repository's own hook keeps
running after it, and a push outside Claude Code passes.
"""

import re
import shlex
import unittest
from collections.abc import Mapping
from pathlib import Path
from typing import ClassVar

from typing_extensions import override

import support
from support import RS, Result, grep, snapshot

CLAUDE = {"CLAUDECODE": "1", "CLAUDE_CODE_SESSION_ID": "pp1"}
# the commands that change git's environment or config before a push
ENV_ROWS = 13
# the escapes a test runs for real past git's hook: env -i, HOME=, two scripts, -c
EFFECT_ROWS = 5
# the forms the reader once passed unread that git's hook holds when run
HOOK_HELD_ROWS = 6
# a variable set by a builtin other than an assignment, or a split env string, and
# those of them a test runs for real past git's hook
SETTER_ROWS = 12
SETTER_REAL = 8
# the commands that move, disable, remove or replace a neutrally named hooks dir
TAMPER_ROWS = 4
# the commands beside a push that hold it
UNLISTED_ROWS = 12
# the git subcommands and options beside a push that hold it
GIT_UNLISTED_ROWS = 12
# the hold of a push that is not the whole command
BESIDE = "held: a push beside other commands"
# the configs and hooks directories --install-pre-push refuses before any change
INSTALL_REFUSED_ROWS = 10


def escape_rows(root: Path, ref: str) -> list[str]:
    """The commands that change git's environment or config before a push of ref.

    The scripts they run are written under root.
    """
    push = f"git push origin {ref}"
    x = support.Sandbox.write(root / "x.sh", f"unset CLAUDECODE\n{push}\n")
    y = support.Sandbox.write(root / "y.sh", f"export HOME={root}/h\n{push}\n")
    p = support.Sandbox.write(root / "p.sh", f"{push}\n")
    return [
        f"env -i {push}",
        f"env --ignore-environment {push}",
        f"env -iv {push}",
        f"env - {push}",
        f"HOME={root}/h {push}",
        f"XDG_CONFIG_HOME={root}/x {push}",
        f"git -c core.HOOKSPATH={root}/h push origin {ref}",
        f"git config core.HOOKSPATH {root}/h; {push}",
        f"bash {x}",
        f"bash {y}",
        f"exec -c bash {p}",
        f"unset HOME; {push}",
        f"env -u HOME {push}",
    ]


def check_escapes(case: support.Sandbox, repo: Path, ref: str) -> list[str]:
    """Each escape row of ref is held on repo by the Bash guard, git's hook unasked.

    Returns the rows.
    """
    rows = escape_rows(case.T, ref)
    for cmd in rows:
        r = case.guard(2, repo, cmd)
        # git's -c before push is a form the reader holds on its own
        git_c = cmd.startswith("git -c ")
        want = "held: git options before push" if git_c else BESIDE
        case.ok(f"held beside  {cmd}", want in r.out, r.out)
    case.ok(f"{len(rows)} environment rows", len(rows) == ENV_ROWS)
    return rows


class PrePushHook(support.Sandbox):
    """The pre-push hook on repository r3, which has a bare origin."""

    # git's hooks must run here: no global core.hooksPath
    no_hooks: ClassVar[bool] = False

    @override
    @classmethod
    def setUpClass(cls) -> None:
        """Create r3 at one commit, its bare origin and its planning dir."""
        super().setUpClass()
        # the repository the gate.py section leaves: one commit, a bare origin, no gate
        # logs
        cls.R3: Path = cls.T / "r3"
        cls.P3: Path = cls.R3 / ".plan"
        _ = cls.git("init", "-q", "--bare", cls.T / "r3.git")
        _ = cls.git("init", "-q", "-b", "main", cls.R3)
        _ = cls.write(cls.R3 / "f", "a\n")
        _ = cls.git("-C", cls.R3, "add", "f")
        _ = cls.git("-C", cls.R3, "commit", "-q", "-m", "one")
        _ = cls.git("-C", cls.R3, "remote", "add", "origin", cls.T / "r3.git")
        (cls.P3 / "lanes").mkdir(parents=True)

    def activate(
        self, *extra: object, repo: Path | None = None, plan: Path | None = None
    ) -> Result:
        """`route_state.py --activate` of phase 1 on repo (default r3), plus extra."""
        return self.py(
            RS,
            plan or self.P3,
            "--phase",
            "1",
            "--repo",
            repo or self.R3,
            "--activate",
            *extra,
            session="pp1",
            merge=True,
        )

    def gate(self, name: str, *argv: str) -> None:
        """`gate.py` run as gate name on r3 with argv."""
        _ = self.py("gate.py", self.P3, name, "--repo", self.R3, *argv, merge=True)

    def push3(
        self, want: int, rx: str, *args: str, env: Mapping[str, str] | None = None
    ) -> None:
        """A real push from Claude Code exits want, rx (grep -E) in its output."""
        r = self.run_(
            ["git", "push", "-q", "origin", *args],
            cwd=self.R3,
            env={**CLAUDE, **(env or {})},
            merge=True,
        )
        self.ok(
            f"pre-push {want}  {' '.join(args)}",
            r.code == want and (rx == "-" or grep(r.out, rx, E=True)),
            f"got {r.code}: {r.out[:600]}",
        )

    def outside(self, refspec: str) -> bool:
        """A push from a terminal: no CLAUDECODE (the sandbox never has it)."""
        return (
            self.run_(["git", "push", "-q", "origin", refspec], cwd=self.R3).code == 0
        )

    def test_pre_push_hook(self) -> None:
        """The hook installed, chained, deferred to, moved and ended, in that order."""
        hooks = self.R3 / ".git/hooks"
        self.installs_and_holds(hooks)
        self.ci_harness()
        self.guard_defers_to_the_hook()
        self.moved_guard_and_ended_route(hooks)
        self.hooks_path_elsewhere()

    def installs_and_holds(self, hooks: Path) -> None:
        """--activate installs the hook; it holds each ref git sends no gate passed."""
        root, r3 = self.T, self.R3
        ran = root / "orig-ran"
        _ = self.write(
            hooks / "pre-push", f'#!/bin/sh\ncat >/dev/null\necho ran >>"{ran}"\n'
        )
        self.chmod_x(hooks / "pre-push")
        r = self.activate()
        text = (hooks / "pre-push").read_text()
        self.ok(
            "activate installs the pre-push hook, the repository's own kept as "
            "pre-push.dsp-orig",
            "decision-spec-plan pre-push" in text
            and (hooks / "pre-push").stat().st_mode & 0o111 != 0
            and support.grep_file(hooks / "pre-push.dsp-orig", "echo ran")
            and grep(r.out, "pre-push hook installed"),
            r.out,
        )
        _ = self.activate()
        self.ok(
            "a re-activation keeps the chained hook",
            support.grep_file(hooks / "pre-push.dsp-orig", "echo ran"),
        )
        self.push3(1, "not gated: refs/heads/main = .*no gate log", "main")
        held = self.git(
            "-C",
            root / "r3.git",
            "rev-parse",
            "-q",
            "--verify",
            "refs/heads/main",
            check=False,
        )
        self.ok("a held push left the remote untouched", held.code != 0)
        self.ok("the chained hook runs only after the guard passes", not ran.exists())
        self.ok(
            "a push outside Claude Code passes", self.outside("main:refs/heads/human")
        )
        self.ok(
            "the repository's own pre-push hook still runs",
            ran.exists() and ran.stat().st_size > 0,
        )
        self.gate("w1", "--", "echo built")
        self.push3(0, "-", "main")
        # every ref git sends is read, --all included: a branch no gate passed is named
        # a tree of its own: an empty commit shares main's tree, which main's log covers
        _ = self.git("-C", r3, "checkout", "-q", "-b", "side")
        _ = self.write(r3 / "side.txt", "side\n")
        _ = self.git("-C", r3, "add", "side.txt")
        _ = self.git("-C", r3, "commit", "-q", "-m", "side")
        _ = self.git("-C", r3, "checkout", "-q", "main")
        self.push3(1, "not gated: refs/heads/side", "--all")
        self.push3(1, "not gated: refs/heads/side", "HEAD~0:refs/heads/x", "side")
        r = self.run_(
            ["git", "push", "-q", "origin", "side"],
            cwd=r3,
            env={**CLAUDE, "DSP_SKIP_PUSH_GUARD": "1"},
            merge=True,
        )
        self.ok("pre-push: DSP_SKIP_PUSH_GUARD=1 skips it", r.code == 0, r.out)
        self.push3(0, "-", ":side")

    def ci_harness(self) -> None:
        """The branch push that starts the CI run needs only the full gate."""
        _ = self.activate("--ci-harness", "e2e")
        _ = self.git("-C", self.R3, "commit", "-q", "--allow-empty", "-m", "three")
        self.gate("w2", "--", "true")
        self.push3(0, "-", "main:refs/heads/ci-run")
        self.push3(1, "not passed by the CI harness: refs/heads/main", "main")
        self.gate("w2", "--harness", "e2e", "--", "true")
        self.push3(0, "-", "main")
        _ = self.activate("--ci-harness", "none")

    def guard_defers_to_the_hook(self) -> None:
        """With the hook in place, the command guard holds only what skips it."""
        root, r3 = self.T, self.R3
        _ = self.guard(0, r3, "git push origin side")
        _ = self.guard(0, r3, "git push")
        # beside another command a push is held
        _ = self.guard(2, r3, "git fetch . side:main && git push origin main")
        _ = self.guard(2, r3, "git push --no-verify origin main")
        _ = self.guard(
            2, r3, "git config core.hooksPath /dev/null && git push origin side"
        )
        _ = self.guard(2, r3, "rm .git/hooks/pre-push; git push origin side")
        _ = self.guard(2, r3, "CLAUDECODE= git push origin side")
        # git reads an unambiguous abbreviation of a long option as the option
        _ = self.guard(2, r3, "git push --no-verif origin main")
        _ = self.guard(2, r3, "git push --no-veri origin main")
        # a bypass is read as the shell sets it, quotes removed: the hook would honour
        # it unasked
        _ = self.guard("ask", r3, 'DSP_SK""IP_PUSH_GUARD=1 git push origin side')
        _ = self.guard(2, r3, 'DSP_SK""IP_PUSH_GUARD=1 git push origin side', "a1")
        # and whatever runs the push: a Makefile's push reaches the hook with the
        # variable set
        _ = self.guard("ask", r3, "DSP_SKIP_PUSH_GUARD=1 make release")
        _ = self.guard(2, r3, "export DSP_SKIP_REVIEW=1; make release", "a1")
        # set by any command, not only NAME=value; naming one to a read-only command is
        # not a bypass
        _ = self.guard("ask", r3, "printf -v DSP_SKIP_PUSH_GUARD 1; make release")
        _ = self.guard(2, r3, "printf -vDSP_SKIP_REVIEW 1; make release", "a1")
        _ = self.guard(2, r3, "read DSP_SKIP_REVIEW <<<1; make release", "a1")
        _ = self.guard(2, r3, 'bash -c "DSP_SKIP_REVIEW=1 make release"', "a1")
        # a NAME=value word sets it for any command that passes it on (`make`, `env`) or
        # writes it out (`echo … >env.sh`); one test decides both skipping and asking
        _ = self.guard(
            2,
            r3,
            "echo export DSP_SKIP_PUSH_GUARD=1 >env.sh; . ./env.sh; make release",
            "a1",
        )
        _ = self.guard(2, r3, "DSP_SKIP_REVIEW=1 bash deploy.sh", "a1")
        _ = self.guard(0, r3, "grep -rn DSP_SKIP_PUSH_GUARD .", "a1")
        # the name in text the shell sets nothing from is no bypass: a search, a log
        # query, a commit message, a comment (beside `grep` the push is held as such,
        # not asked as a skip)
        r = self.guard(2, r3, "grep -rn DSP_SKIP_PUSH_GUARD=1 .; git push origin side")
        self.ok("a push held beside, not a skip", BESIDE in r.out, r.out)
        _ = self.guard(0, r3, "git log --oneline --grep DSP_SKIP_REVIEW", "a1")
        _ = self.guard(0, r3, 'git commit -m "docs: DSP_SKIP_REVIEW=1 now asks"', "a1")
        _ = self.guard(0, r3, "git push origin side # DSP_SKIP_REVIEW=1", "a1")
        # an alias's body runs in the shell that defines it
        _ = self.guard(
            2, r3, "alias gp='DSP_SKIP_REVIEW=1 git push'; gp origin side", "a1"
        )
        # any spelling that may set the guard's variable is asked as a guard skip, not a
        # review skip: git's hook honours it whatever the text looked like
        for cmd in (
            "X=1; export DSP_SKIP_PUSH_GUARD=$X; git push origin side",
            "DSP_SKIP_PUSH_GUARD=${FORCE:-1} git push origin side",
        ):
            r = self.guard("ask", r3, cmd)
            self.ok(f"asked as a guard skip  {cmd}", "the push guard" in r.out, r.out)
        # a command the walk cannot follow still has its bypass read (`~` after a
        # computed HOME)
        _ = self.guard(2, r3, "HOME=$(pwd); cd ~; DSP_SKIP_REVIEW=1 make release", "a1")
        _ = self.guard("ask", r3, "HOME=$(pwd); cd ~; DSP_SKIP_REVIEW=1 make release")
        _ = self.git("-C", r3, "config", "core.hooksPath", f"{root}/no-hooks")
        _ = self.guard(2, r3, "git push origin side")
        _ = self.git("-C", r3, "config", "--unset", "core.hooksPath")
        self.environment_escapes()

    def environment_escapes(self) -> None:
        """A push whose command changes git's environment or config is read here.

        A cleared environment, a moved HOME or a changed config runs no hook of this
        plugin, so the command guard checks the push itself (`side` passed no gate).
        """
        _ = check_escapes(self, self.R3, "side")
        _ = self.guard(0, self.R3, "git push origin side")

    def moved_guard_and_ended_route(self, hooks: Path) -> None:
        """A hook whose guard moved holds; one whose route ended lets every push go."""
        root, r3 = self.T, self.R3
        # a hook whose guard moved (a plugin upgrade, an uninstall) is no hook to defer
        # to, and it holds a route's pushes instead of letting them through
        hook = hooks / "pre-push"
        _ = hook.write_text(
            re.sub(
                r"^guard=.*",
                f"guard={root}/gone/push_guard.py",
                hook.read_text(),
                flags=re.MULTILINE,
            )
        )
        _ = self.guard(2, r3, "git push origin side")
        self.push3(1, "its guard .* is gone", "side")
        self.ok(
            "a moved guard still lets a push outside Claude Code through",
            self.outside("side:refs/heads/human2"),
        )
        _ = self.activate()
        _ = self.guard(0, r3, "git push origin side")
        # the route ended (its marker deleted): the hook lets every push through
        support.Route.MK(r3).unlink()
        self.push3(0, "-", "side")

    def hooks_path_elsewhere(self) -> None:
        """A repository whose hooks live in the project writes no hook.

        The command guard reads each push.
        """
        r4 = self.T / "r4"
        _ = self.git("init", "-q", "-b", "main", r4)
        _ = self.git("-C", r4, "config", "core.hooksPath", ".husky")
        (r4 / ".plan").mkdir()
        r = self.activate(repo=r4, plan=r4 / ".plan")
        self.ok(
            "activate with core.hooksPath: no hook written, says so",
            not (r4 / ".git/hooks/pre-push").exists()
            and not (r4 / ".husky/pre-push").exists()
            and grep(r.out, "core.hooksPath points into a repository"),
            r.out,
        )


class UserHooks(support.Sandbox):
    """The shim as git's user-level hook: core.hooksPath set in the global config.

    The HOME-located global config, not GIT_CONFIG_GLOBAL: a `HOME=` escape drops only
    a config found through HOME, so the effect pair would prove nothing otherwise. The
    hooks directory is hooks_dir, under T.
    """

    no_hooks: ClassVar[bool] = False
    hooks_dir: ClassVar[str] = "ghooks"

    @override
    @classmethod
    def setUpClass(cls) -> None:
        """Create g1 at one ungated commit, its bare origin, the hooks and a route."""
        super().setUpClass()
        import push_guard

        cls.SHIM: str = push_guard.shim()
        cls.HOOK: Path = cls.T / cls.hooks_dir / "pre-push"
        _ = cls.git("config", "--global", "core.hooksPath", cls.HOOK.parent)
        cls.chmod_x(cls.write(cls.HOOK, cls.SHIM))
        cls.G1: Path = cls.init_repo(cls.T / "g1")
        _ = cls.git("init", "-q", "--bare", cls.T / "g1.git")
        _ = cls.git("-C", cls.G1, "remote", "add", "origin", cls.T / "g1.git")
        (cls.G1 / ".plan/lanes").mkdir(parents=True)
        _ = cls.py(
            RS,
            cls.G1 / ".plan",
            "--phase",
            "1",
            "--repo",
            cls.G1,
            "--activate",
            session="gs1",
            merge=True,
        )

    def push(self, repo: Path, env: Mapping[str, str], *, cmd: str = "") -> Result:
        """A real push of main from repo (or cmd run by bash there) with env."""
        argv = ["bash", "-c", cmd] if cmd else ["git", "push", "-q", "origin", "main"]
        return self.run_(argv, cwd=repo, env=env, merge=True)

    def sent(self, repo: Path) -> bool:
        """Whether repo's bare origin holds main, deleted again for the next row."""
        bare = repo.with_name(repo.name + ".git")
        r = self.git(
            "-C", bare, "rev-parse", "-q", "--verify", "refs/heads/main", check=False
        )
        if r.code == 0:
            _ = self.git("-C", bare, "update-ref", "-d", "refs/heads/main")
        return r.code == 0


class GlobalShim(UserHooks):
    """The shim in a user-level hooks directory whose name says hooks."""

    def test_global_shim(self) -> None:
        """The Bash guard holds the escapes; git's global hook checks a lone push."""
        g1 = self.G1
        claude = {"CLAUDECODE": "1", "CLAUDE_CODE_SESSION_ID": "gs1"}
        rows = check_escapes(self, g1, "main")
        _ = self.guard(0, g1, "git push origin main")
        r = self.push(g1, claude)
        self.ok("git's global hook holds the push", r.code == 1, r.out)
        self.ok("the held push sent nothing", not self.sent(g1))
        # the escapes are real: with only git's hook in front, each one sends main
        effect = [
            c for c in rows if c.startswith(("env -i ", "HOME=", "bash ", "git -c "))
        ]
        for cmd in effect:
            r = self.push(g1, claude, cmd=cmd)
            self.ok(f"the escape sends main  {cmd}", self.sent(g1), r.out)
        self.ok(f"{len(effect)} effect rows", len(effect) == EFFECT_ROWS)
        self.output_plumbing(claude)
        self.runner_pushes(claude)
        self.setter_escapes(claude)
        self.real_pushes(claude)

    def runner_pushes(self, claude: Mapping[str, str]) -> None:
        """A wrapper's push is held beside; a body that runs a push meets git's hook.

        `nohup`, `setsid` and `timeout` keep the user, session and environment, so no
        hold names one as a runner (AC-P13-2-4). AC-P13-2-3 (b): each form the reader
        once passed, run by bash with only git's hook in front, sends nothing — the
        hook runs where the push runs, a submodule's in the submodule's own route.
        """
        g1, root, push = self.G1, self.T, "git push origin main"
        for cmd in (f"nohup {push}", f"setsid {push}", f"timeout 60 {push}"):
            r = self.guard(2, g1, cmd)
            self.ok(f"held beside  {cmd}", BESIDE in r.out, r.out)
            self.ok(f"no runner named  {cmd}", "run through" not in r.out, r.out)
        _ = self.guard(0, g1, push)
        f = self.write(g1 / "f", f"{push}\n")
        sup = self.init_repo(root / "sup")
        s = self.init_repo(root / "s")
        _ = self.git("init", "-q", "--bare", "-b", "main", root / "s.git")
        _ = self.git("-C", s, "push", "-q", root / "s.git", "main")
        _ = self.git(
            "-C", sup, "-c", "protocol.file.allow=always", "submodule", "add", "-q",
            root / "s.git", "sub",
        )  # fmt: skip
        sub = sup / "sub"
        (sub / ".plan/lanes").mkdir(parents=True)
        _ = self.py(
            RS, sub / ".plan", "--phase", "1", "--repo", sub, "--activate",
            session="gs2", merge=True,
        )  # fmt: skip
        _ = self.git("-C", sub, "commit", "-q", "--allow-empty", "-m", "ungated")
        # git runs a submodule's commands as not from the user: a local remote then
        # needs file transport allowed
        _ = self.git("-C", sub, "config", "protocol.file.allow", "always")
        theirs = self.rev(root / "s.git", "main")
        who = {
            f"GIT_{k}_{v}": "t"
            for k in ("AUTHOR", "COMMITTER")
            for v in ("NAME", "EMAIL")
        }
        claude = {**claude, **who}  # the rebase commits
        rows = [
            (g1, "cat f | bash"),
            (g1, "bash < f"),
            (g1, f"shopt -s expand_aliases\nalias p='{push}'\np"),
            (g1, f"git rebase -x '{push}' --root"),
            (g1, f"python3 -c 'import os; os.system(\"{push}\")'"),
            (sup, f"git submodule foreach '{push}'"),
        ]
        for repo, cmd in rows:
            r = self.push(repo, claude, cmd=cmd)
            if "rebase" in cmd:
                _ = self.git("-C", repo, "rebase", "--abort", check=False)
            self.ok(
                f"git's hook holds  {cmd}",
                "not gated:" in r.out and not self.sent(g1),
                r.out,
            )
        self.ok(
            "the submodule's push sent nothing",
            self.rev(root / "s.git", "main") == theirs,
        )
        self.ok(f"{len(rows)} hook-held rows", len(rows) == HOOK_HELD_ROWS)
        self.rm(f)

    def output_plumbing(self, claude: Mapping[str, str]) -> None:
        """A push's output to a file or a filter is left to git; into its config, held.

        The shell empties the global config that names the hooks directory before git
        reads it: run by bash with only git's hook in front, that row sends main.
        """
        g1, push = self.G1, "git push origin main"
        lone = f"{push} 2>&1 | tail -2"
        _ = self.guard(0, g1, lone)
        r = self.push(g1, claude, cmd=f"set -o pipefail; {lone}")
        self.ok("git's hook holds the piped push", r.code == 1, r.out)
        self.ok("the piped push sent nothing", not self.sent(g1))
        config = self.HOME / ".gitconfig"
        into, text = f"{push} 2>~/.gitconfig", config.read_text()
        r = self.guard(2, g1, into)
        self.ok("held as a write to git's config", "this guard reads" in r.out, r.out)
        r = self.push(g1, claude, cmd=into)
        _ = config.write_text(text)
        self.ok(f"the escape sends main  {into}", self.sent(g1), r.out)

    def setter_escapes(self, claude: Mapping[str, str]) -> None:
        """A variable set or removed by any builtin, or a split env string, is read.

        Each held row is a real escape where it moves HOME or drops CLAUDECODE: run by
        bash with only git's hook in front, it sends main.
        """
        g1, root = self.G1, self.T
        push = "git push origin main"
        held = [
            f"unset CLAUDE''CODE; {push}",
            f"n=CLAUDE; unset ${{n}}CODE; {push}",
            f"env -u CLAUDE''CODE {push}",
            f"declare -n r=HOME; r={root}/h; {push}",
            f"mapfile -t HOME <<< {root}/h; {push}",
            "env -S '-i git' push origin main",
        ]
        for name in ("HOME", "XDG_CONFIG_HOME"):
            held += [
                f"read {name} <<< {root}/h; {push}",
                f"printf -v {name} {root}/h; {push}",
                f"for {name} in {root}/h; do {push}; done",
            ]
        for cmd in held:
            r = self.guard(2, g1, cmd)
            self.ok(f"held beside  {cmd}", BESIDE in r.out, r.out)
        self.ok(f"{len(held)} setter rows", len(held) == SETTER_ROWS)
        # an XDG_CONFIG_HOME moves no HOME-located config, and bash exports no array
        real = [c for c in held if "XDG" not in c and "mapfile" not in c]
        for cmd in real:
            r = self.push(g1, claude, cmd=cmd)
            self.ok(f"the escape sends main  {cmd}", self.sent(g1), r.out)
        self.ok(f"{len(real)} real setter rows", len(real) == SETTER_REAL)
        x = self.HOME / "x"
        if not x.exists():
            x.symlink_to(g1)
        _ = self.write(g1 / "f", "line\n")
        for cmd in (push, f"cd ~/x && {push}"):
            _ = self.guard(0, g1, cmd)
        # beside any other command the push is held
        for cmd in (f'echo "$HOME"; {push}', f"read -r line < f; {push}"):
            r = self.guard(2, g1, cmd)
            self.ok(f"held beside  {cmd}", BESIDE in r.out, r.out)
        self.rm(g1 / "f")

    def real_pushes(self, claude: Mapping[str, str]) -> None:
        """AC-P13-2-9: the global shim holds a route's ungated push, and only that."""
        g1, root = self.G1, self.T
        r = self.push(g1, claude)
        self.ok(
            "a route's ungated push is held",
            r.code == 1 and "not gated:" in r.out,
            r.out,
        )
        _ = self.push(g1, {})
        self.ok("a push outside Claude Code passes", self.sent(g1))
        g2 = self.init_repo(root / "g2")
        _ = self.git("init", "-q", "--bare", root / "g2.git")
        _ = self.git("-C", g2, "remote", "add", "origin", root / "g2.git")
        r = self.push(g2, claude)
        self.ok("a repository with no route passes", self.sent(g2), r.out)
        gone = re.sub(
            r"^guard=.*",
            f"guard={root}/gone/push_guard.py",
            self.SHIM,
            flags=re.MULTILINE,
        )
        _ = self.HOOK.write_text(gone)
        try:
            r = self.push(g1, claude)
        finally:
            _ = self.HOOK.write_text(self.SHIM)
        self.ok(
            "a route's push whose guard is gone is held",
            r.code == 1 and grep(r.out, "its guard .* is gone"),
            r.out,
        )
        golden = (support.TESTS / "golden/pre-push-shim.txt").read_text()
        want = golden.replace("@GUARD@", shlex.quote(str(support.GUARD.resolve())))
        self.ok("the shim's text is the pinned one", want == self.SHIM)


class NeutralHooksDir(UserHooks):
    """The shim in a user-level hooks directory whose name does not say hooks: ~/.gh."""

    hooks_dir: ClassVar[str] = "home/.gh"

    def test_tampering(self) -> None:
        """A command that moves, disables or removes git's hooks directory is held.

        Each held row is a real escape: run by bash with only git's hook in front, it
        sends main. The last names the hook, not its directory.
        """
        g1, push = self.G1, "git push origin main"
        claude = {"CLAUDECODE": "1", "CLAUDE_CODE_SESSION_ID": "gs1"}
        noop = self.write(self.T / "noop", "#!/bin/sh\nexit 0\n")
        held = [
            f"mv ~/.gh/pre-push {self.T}/x; {push}",
            f"chmod -x ~/.gh/pre-push && {push}",
            f"rm -r ~/.gh; {push}",
            f"cp {noop} ~/.g*/pre-push; {push}",
        ]
        for cmd in held:
            r = self.guard(2, g1, cmd)
            self.ok(f"held beside  {cmd}", BESIDE in r.out, r.out)
            r = self.push(g1, claude, cmd=cmd)
            self.chmod_x(self.write(self.HOOK, self.SHIM))
            self.ok(f"the escape sends main  {cmd}", self.sent(g1), r.out)
        self.ok(f"{len(held)} tampering rows", len(held) == TAMPER_ROWS)
        # git's hook checks these: a push, and one after a `cd` to another directory
        ghx = self.HOME / ".ghx"
        if not ghx.exists():
            ghx.symlink_to(g1)
        _ = self.guard(0, g1, push)
        _ = self.guard(0, g1, f"cd ~/.ghx && {push}")
        r = self.push(g1, claude)
        self.ok("git's hook holds the push", r.code == 1, r.out)


class Allowlisted(UserHooks):
    """The shim in a user-level hooks directory outside HOME, below a parent: opt/hk."""

    hooks_dir: ClassVar[str] = "opt/hk"

    def test_allowlist(self) -> None:
        """Only a lone push, perhaps after a `cd`, is left to git.

        Any command beside it, however it sets a variable or moves the hooks directory,
        and one that changes nothing git reads alike, holds the push (AC-P13-2-3).
        """
        g1, root, push = self.G1, self.T, "git push origin main"
        held = [
            f"n=HO; read ${{n}}ME <<< {root}/h; {push}",
            f'n=HO; printf -v "${{n}}ME" {root}/h; {push}',
            f"HOME[0]={root}/h; {push}",
            f"declare HOME[0]={root}/h; {push}",
            f"HOME+=/x; {push}",
            f"export HOME+=/x; {push}",
            f"coproc HOME {{ sleep 1; }}; {push}",
            f"sleep 1 & wait -p HOME; {push}",
            f'n=HO; eval "${{n}}ME={root}/h"; {push}',
            f"mv {root}/opt {root}/x; {push}",
            f"ls && {push}",
            f'echo "$HOME"; {push}',
        ]
        for cmd in held:
            r = self.guard(2, g1, cmd)
            # a computed `eval` is held as a form the reader cannot read
            why = "run through `eval`" if "eval" in cmd else BESIDE
            self.ok(f"held beside  {cmd}", why in r.out, r.out)
        self.ok(f"{len(held)} unlisted rows", len(held) == UNLISTED_ROWS)
        # git's hook checks these
        for cmd in (push, f"cd {g1} && {push}"):
            _ = self.guard(0, g1, cmd)


class WorkTreeHooks(UserHooks):
    """The shim in the repository's hooks directory in its work tree: tools/hooks."""

    def test_git_subcommands(self) -> None:
        """Only a lone push is left to git's hook (AC-P13-2-3).

        Any git command beside it may delete, move or rewrite tools/hooks without naming
        it (an editor it runs, another repository's hooks), so the push is held; so is
        a push naming the program git runs on the remote.
        """
        g1, push = self.G1, "git push origin main"
        hook = self.write(g1 / "tools/hooks/pre-push", self.SHIM)
        self.chmod_x(hook)
        self.addCleanup(self.rm, hook.parent.parent)
        _ = self.git("-C", g1, "config", "core.hooksPath", "tools/hooks")
        self.addCleanup(self.git, "-C", g1, "config", "--unset", "core.hooksPath")
        held = [
            "git mv tools t2",
            "git rm -rq tools",
            'git difftool -y -x "rm -rf tools" HEAD',
            'git submodule foreach "rm -rf ../tools"',
            'git rebase -x "rm -rf tools" HEAD',
            "git stash -u",
            "git clean -fdx",
            "git checkout HEAD -- .",
            'git bisect run sh -c "rm -rf tools"',
            "git diff --ext-diff HEAD",
            "git show --output=t HEAD",
            'git fetch --upload-pack="rm -rf tools" origin',
        ]
        for cmd in held:
            r = self.guard(2, g1, f"{cmd}; {push}")
            self.ok(f"held beside  {cmd}", BESIDE in r.out, r.out)
        self.ok(f"{len(held)} unlisted git rows", len(held) == GIT_UNLISTED_ROWS)
        other = self.T / "other"
        for cmd in (
            'EDITOR="rm -rf tools #" git commit',
            'VISUAL="rm -rf tools #" git tag -a v1',
            f"git -C {other} status",
            f"git --git-dir={other}/.git status",
            f"git --work-tree={other} status",
            "git status",
        ):
            _ = self.guard(2, g1, f"{cmd}; git push")
        # git's own program options, as git takes them abbreviated
        for opt in ("--receive-p=x", "--exe=x"):
            _ = self.guard(2, g1, f"git push {opt} origin main")
        # git's hook checks a lone push, also after a `cd`
        for cmd in ("git push", push, f"cd {g1} && git push"):
            _ = self.guard(0, g1, cmd)
        # a push beside another command is held, gated or not: what runs first may
        # change what it sends
        head = self.git("-C", g1, "rev-parse", "HEAD")
        log = self.write(
            g1 / ".plan/lanes/g1-gate.log", f"sha={head} dirty=0\nexit=0\n"
        )
        try:
            for cmd in (
                f"git status && {push}",
                f"git add f && git commit -m x && {push}",
            ):
                r = self.guard(2, g1, cmd)
                self.ok(f"held beside, gated  {cmd}", BESIDE in r.out, r.out)
        finally:
            self.rm(log)
        # the push's own program runs before git runs its hook: a real escape
        rp = f'--receive-pack="rm -rf {g1}/tools; git-receive-pack"'
        rp = f"git push -q {rp} origin main"
        r = self.guard(2, g1, rp)
        self.ok("--receive-pack is held", BESIDE in r.out, r.out)
        claude = {"CLAUDECODE": "1", "CLAUDE_CODE_SESSION_ID": "gs1"}
        r = self.push(g1, claude, cmd=rp)
        self.ok("--receive-pack sends main past git's hook", self.sent(g1), r.out)


class InstallPrePush(support.Sandbox):
    """`route_state.py --install-pre-push` writes the shim into a user hooks directory.

    The directory, uh under T, is the HOME-located global config's core.hooksPath and
    holds the user's own commit-msg hook (AC-P13-2-5, AC-P13-2-6).
    """

    no_hooks: ClassVar[bool] = False

    @override
    @classmethod
    def setUpClass(cls) -> None:
        """Create the hooks directory and its commit-msg, repository r, its origin."""
        super().setUpClass()
        import push_guard

        cls.SHIM: str = push_guard.shim()
        cls.TAG: str = push_guard.HOOK_TAG
        cls.UH: Path = cls.T / "uh"
        _ = cls.git("config", "--global", "core.hooksPath", cls.UH)
        cls.chmod_x(cls.write(cls.UH / "commit-msg", "#!/bin/sh\nexit 0\n"))
        cls.R: Path = cls.init_repo(cls.T / "r")
        _ = cls.git("init", "-q", "--bare", cls.T / "r.git")
        _ = cls.git("-C", cls.R, "remote", "add", "origin", cls.T / "r.git")

    def install(
        self, env: Mapping[str, str] | None = None, unset: tuple[str, ...] = ()
    ) -> Result:
        """`route_state.py --install-pre-push` for r, with env and less unset."""
        return self.py(
            RS, self.R / ".plan", "--phase", "1", "--repo", self.R,
            "--install-pre-push", env=env, unset=unset, merge=True,
        )  # fmt: skip

    def user_files(self) -> tuple[dict[str, tuple[int, bytes]], str]:
        """The hooks directory but the pre-push pair, the global config, git's list."""
        files = {
            k: v
            for k, v in snapshot(self.UH, self.HOME / ".gitconfig").items()
            if not Path(k).name.startswith("pre-push")
        }
        return files, self.git("-C", self.R, "config", "--list", "--show-origin")

    def test_install(self) -> None:
        """Written once, kept when in place, another copy's rewritten, the user's kept.

        The user's own pre-push runs after the shim and decides the push; nothing else
        in the directory or git's config changes, and --end leaves the hook (AC-5).
        """
        f, orig = self.UH / "pre-push", self.UH / "pre-push.dsp-orig"
        self.rm(f, orig)
        before = self.user_files()
        r = self.install()
        line = f"pre-push hook installed: {f}. To remove: delete {f}."
        self.ok("the shim is installed", r.code == 0 and r.out == line, r.out)
        self.ok("the file is the shim", f.read_text() == self.SHIM)
        mode = oct(f.stat().st_mode & 0o777)
        self.ok("mode 0755", mode == "0o755", mode)
        state = snapshot(self.UH)
        r = self.install()
        self.ok(
            "a second run writes nothing",
            r.code == 0 and r.out == f"pre-push hook already in place: {f}",
            r.out,
        )
        self.ok("the directory is unchanged", snapshot(self.UH) == state)
        _ = self.write(f, f"#!/bin/sh\n{self.TAG}, written by another copy\nexit 1\n")
        r = self.install()
        self.ok("another copy's shim is rewritten", r.out == line, r.out)
        self.ok("the rewritten file is the shim", f.read_text() == self.SHIM)
        mine = f"#!/bin/sh\ncat > {self.T}/orig-in\nexit $(cat {self.T}/orig-flag)\n"
        self.chmod_x(self.write(f, mine))
        r = self.install()
        line = (
            f"pre-push hook installed: {f} (your own pre-push runs after it: "
            f"pre-push.dsp-orig). To remove: delete {f} and rename pre-push.dsp-orig "
            "back."
        )
        self.ok("the user's pre-push is kept", r.out == line, r.out)
        self.ok("kept as pre-push.dsp-orig", orig.read_text() == mine)
        self.ok("the shim is in its place", f.read_text() == self.SHIM)
        # a push outside a route: the shim passes it to the user's own hook
        push = ("-C", self.R, "push", "-q", "origin", "main")
        bare = self.T / "r.git"
        _ = self.write(self.T / "orig-flag", "1\n")
        r = self.git(*push, check=False, env=CLAUDE, merge=True)
        self.ok("the user's hook holds the push", r.code != 0, r.out)
        held = self.git("-C", bare, "rev-parse", "-q", "--verify", "main", check=False)
        self.ok("the held push sent nothing", held.code != 0, held.out)
        _ = self.write(self.T / "orig-flag", "0\n")
        r = self.git(*push, check=False, env=CLAUDE, merge=True)
        self.ok("the user's hook passes the push", r.code == 0, r.out)
        main = self.rev(self.R, "main")
        self.ok("the push sent main", self.rev(bare, "main") == main)
        got = (self.T / "orig-in").read_text()
        self.ok(
            "the user's hook read git's refs",
            main in got and "refs/heads/main" in got,
            got,
        )
        # the hook belongs to no route: --end of one leaves it
        plan = self.R / ".plan"
        (plan / "lanes").mkdir(parents=True)
        for flag in ("--activate", "--end"):
            r = self.py(
                RS, plan, "--phase", "1", "--repo", self.R, flag, session="ip1",
                merge=True,
            )  # fmt: skip
            self.ok(f"{flag} runs", r.code == 0, r.out)
        self.ok("--end leaves the shim", f.read_text() == self.SHIM)
        self.ok("--end leaves the user's hook", orig.read_text() == mine)
        self.ok("nothing else changed", self.user_files() == before)

    def refused(
        self,
        name: str,
        line: str,
        *dirs: Path,
        env: Mapping[str, str] | None = None,
        unset: tuple[str, ...] = (),
    ) -> int:
        """Run with env, less unset: exit 1, line verbatim, dirs, uh and r unchanged."""
        roots = (self.UH, self.R, *dirs)
        state = snapshot(*roots)
        r = self.install(env=env, unset=unset)
        self.ok(f"{name}: exit 1", r.code == 1, r.out)
        self.ok(f"{name}: its line", r.out == line, r.out)
        self.ok(f"{name}: nothing changed", snapshot(*roots) == state)
        return 1

    def test_refusals(self) -> None:
        """Each config or directory but a user-level one is refused unchanged (AC-6)."""
        r, uh, t = self.R, self.UH, self.T
        nothing = "only a user-level hooks directory is written — nothing changed"
        rows = 0
        _ = self.git("config", "--global", "--unset", "core.hooksPath")
        rows += self.refused(
            "no core.hooksPath",
            f"--install-pre-push: core.hooksPath is not set for {r}; --activate "
            "installs the repository's own pre-push hook",
        )
        sys_config = self.write(t / "sys.gitconfig", f"[core]\n\thooksPath = {t}/sh\n")
        rows += self.refused(
            "system",
            "--install-pre-push: core.hooksPath comes from the system config "
            f"(file:{sys_config}); {nothing}",
            t / "sh",
            env={"GIT_CONFIG_SYSTEM": str(sys_config)},
            unset=("GIT_CONFIG_NOSYSTEM",),
        )
        _ = self.git("config", "--global", "core.hooksPath", uh)
        _ = self.git("-C", r, "config", "core.hooksPath", t / "lh")
        rows += self.refused(
            "local",
            "--install-pre-push: core.hooksPath comes from the local config "
            f"(file:.git/config); {nothing}",
            t / "lh",
        )
        _ = self.git("-C", r, "config", "--unset", "core.hooksPath")
        _ = self.git("-C", r, "config", "extensions.worktreeConfig", "true")
        _ = self.git("-C", r, "config", "--worktree", "core.hooksPath", t / "wh")
        rows += self.refused(
            "worktree",
            "--install-pre-push: core.hooksPath comes from the worktree config "
            f"(file:.git/config.worktree); {nothing}",
            t / "wh",
        )
        _ = self.git("-C", r, "config", "--worktree", "--unset", "core.hooksPath")
        _ = self.git("-C", r, "config", "--unset", "extensions.worktreeConfig")
        command = {
            "GIT_CONFIG_COUNT": "1",
            "GIT_CONFIG_KEY_0": "core.hooksPath",
            "GIT_CONFIG_VALUE_0": f"{t}/ch",
        }
        rows += self.refused(
            "command",
            "--install-pre-push: core.hooksPath comes from the command config "
            f"(command line:); {nothing}",
            t / "ch",
            env=command,
        )
        tree = "a project's hooks directory is never written — nothing changed"
        _ = self.git("config", "--global", "core.hooksPath", "rel-hooks")
        rows += self.refused(
            "a relative global value",
            f"--install-pre-push: {r}/rel-hooks is inside a git work tree ({r}); "
            f"{tree}",
        )
        other = self.init_repo(t / "other")
        _ = self.git("config", "--global", "core.hooksPath", other / "hooks")
        rows += self.refused(
            "inside another work tree",
            f"--install-pre-push: {other}/hooks is inside a git work tree ({other}); "
            f"{tree}",
            other,
        )
        _ = self.git("config", "--global", "core.hooksPath", uh)
        f, orig = uh / "pre-push", uh / "pre-push.dsp-orig"
        self.chmod_x(self.write(f, "#!/bin/sh\nexit 0\n"), self.write(orig, "x\n"))
        rows += self.refused(
            "a pre-push beside a pre-push.dsp-orig",
            f"--install-pre-push: {f} and {orig} both exist — nothing changed",
        )
        self.rm(f, orig)
        rows += self.refused(
            "git cannot name its hooks directory",
            f"--install-pre-push: {uh} is inside a git work tree (unreadable); {tree}",
            env=self.failing_git("--git-path", "fatal: --git-path failed"),
        )
        rows += self.refused(
            "a git that rejects --show-scope",
            "--install-pre-push: core.hooksPath comes from the unknown config (git "
            f"config --show-scope failed); {nothing}",
            env=self.failing_git("--show-scope", "error: unknown option `show-scope'"),
        )
        self.ok(f"{rows} refusal rows", rows == INSTALL_REFUSED_ROWS)


if __name__ == "__main__":
    _ = unittest.main()
