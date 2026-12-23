# SPDX-License-Identifier: MIT
"""push_guard.py on a route's repository.

Which pushes it holds with no gate log, which gate logs clear a push, and the command
forms it reads as bash reads them (shell_cmd.py).
"""

import ast
import json
import os
import re
import shutil
import tempfile
import time
import unittest
from typing import TYPE_CHECKING, ClassVar, cast
from unittest import mock

from typing_extensions import override

import support
from reading_rows import (
    DIFF_HELD,
    EVAL_ALIKE,
    EVAL_ALIKE_KNOWN,
    EVAL_OPERAND_DATA,
    EVAL_OPERAND_HELD,
    HELD_ROWS,
    HEREDOC_DATA,
    HEREDOC_SUBST_HELD,
    OVER_HOLD,
    PARAM_SUBST_HELD,
    SCRIPTS,
    SECOND_EVAL_DATA,
    SECOND_EVAL_HELD,
    SUBSCRIPT_HELD,
    fill,
    forms,
    many_readings,
)
from reading_rows import wrap as wrap_row
from support import RS, Result, grep

if TYPE_CHECKING:
    from pathlib import Path

GREEN = "sha={} dirty=0\nok\nexit=0\n"
HELD = 2  # the exit code of a held push
FAST = 2  # the seconds a line of 3,000 git commands may take to read, at least
LONG = 3000  # the git commands of that line
# the bound's multiple of a one-command guard run timed just before: a slower machine
# (a loaded CI runner, 3.11) scales it, a fast one keeps FAST
CALIBRATED = 20
SLOWED = 10  # how many times slower the scaling test's shim makes the guard
# a startup shim that sleeps the seconds in SHIM_SLEEP, loaded through PYTHONPATH
SHIM = "import os, time\ntime.sleep(float(os.environ.get('SHIM_SLEEP', '0')))\n"
OUTSIDE = tempfile.gettempdir()  # a cwd in no repository
DETECTION_ROWS = 5  # the hooks directories hook_installed is asked about
REPRODUCED_ROWS = 7  # the forms the reader once passed unread, per host shape
RUNNER_ROWS = 11  # the runner pushes held as a form
RUNNER_PASS = 12  # the same programs on no push


class GuardNoGateLog(support.Route):
    """A route of s1 on R, no gate log yet."""

    def test_route_active_no_gate_log(self) -> None:
        """With no gate log every push is held; a bypass is asked or refused."""
        repo, root = str(self.R), str(self.T)
        wt = f"{root}/wt"
        g = self.guard
        _ = g(0, repo, "ls -la")
        _ = g(0, repo, 'grep -rn "git push" .')
        _ = g(2, repo, "git push origin main")
        _ = g(2, repo, "git push")
        _ = g(2, OUTSIDE, f"cd {repo} && git push origin main")
        _ = g(2, OUTSIDE, f"git -C {repo} push origin main")
        _ = g(2, wt, "git push origin feature")
        _ = g(2, repo, "git push --tags")
        _ = g(0, repo, "git push --dry-run origin main")
        _ = g(0, repo, "git push origin --delete old")
        _ = g(0, repo, "git push origin :old")
        # the bypass is the user's word: the lead's use asks them, a route agent never
        # bypasses, and a bypass spelled any other way is asked as the same skip
        _ = g("ask", repo, "DSP_SKIP_PUSH_GUARD=1 git push origin main")
        _ = g(2, repo, "DSP_SKIP_PUSH_GUARD=1 git push origin main", "a1")
        _ = g(2, repo, "DSP_SKIP_REVIEW=1 git push origin main", "a1")
        r = g("ask", repo, 'V=DSP_SKIP_PUSH_GUARD; env "$V=1" git push origin main')
        self.ok(
            "a computed spelling is asked as a guard skip", "the push guard" in r.out
        )
        _ = g(2, repo, 'V=DSP_SKIP_PUSH_GUARD; env "$V=1" git push origin main', "a1")
        # a computed word that resolves to NAME=value is an assignment `env` makes, not
        # the command's name
        _ = g(2, repo, 'V=FOO; env "$V=1" git push origin main')
        # where the push runs: relative, chained and quoted `cd`s resolve from the cwd;
        # an unresolvable one is skipped, never replaced by the cwd
        _ = g(2, root, "cd repo && git push origin main")
        _ = g(2, OUTSIDE, f"cd {root} && cd repo && git push origin main")
        _ = g(2, OUTSIDE, f'cd "{repo}" && git push origin main')
        _ = g(2, repo, "echo abcd /tmp; git push origin main")
        _ = g(0, repo, "S=/tmp/x && cd $S && git push origin main")
        _ = g(0, repo, "cd /no-such-dir-dsp && git push origin main")
        # every push of a command is checked: a first push that sends nothing used to
        # pass it all
        _ = g(2, repo, "git push --dry-run origin main && git push origin main")
        _ = g(2, repo, "git push origin --delete old; git push origin main")
        _ = g(2, repo, "git status && git push -n origin main\ngit push origin main")
        _ = g(
            2,
            OUTSIDE,
            "cd /no-such-dir-dsp && git push origin main; "
            f"cd {repo} && git push origin main",
        )
        _ = g(
            2, repo, f"cd $X && git push origin main; cd {repo} && git push origin main"
        )
        _ = g(2, repo, "git push --dry-run origin main && git push origin --delete old")

    def test_wrapped_and_escaped_pushes(self) -> None:
        """A push in a `bash -c` or `eval` body, or spelled with escapes, is held."""
        # a `bash -c` or `eval` body after `&&` once took the outer operator for its
        # every command, so a failed `cd` inside it skipped the push; and `$'\u…'` was
        # read as `u…`
        wt, g = f"{self.T}/wt", self.guard
        _ = g(2, wt, "true && bash -c 'cd /no-such-dir-dsp; git push origin feature'")
        _ = g(2, wt, "true && eval 'cd /no-such-dir-dsp; git push origin feature'")
        _ = g(2, wt, "false || bash -c 'cd /no-such-dir-dsp; git push origin feature'")
        _ = g(2, wt, f"git $'{chr(92)}u0070ush' origin feature")
        _ = g(2, wt, f"git $'{chr(92)}U00000070ush' origin feature")
        _ = g(2, wt, "git $'\\x70ush' origin feature")
        _ = g(0, wt, "true && bash -c 'cd /no-such-dir-dsp && git push origin feature'")

    def test_quoted_data(self) -> None:
        """A `printf` argument or redirection target that names a push is data (F8)."""
        # a usage analysis measured this shape held as a push (spec §1.6.3); a script
        # with no git command beside it
        script = self.write(self.T / "status.sh", "echo ok\n")
        probe = (
            "printf '%s\\n' 'Msg3 | the user asked to \"force push\" with git' "
            ">> asks.md && bash {} status"
        )
        _ = self.guard(0, self.R, probe.format(script))
        _ = self.guard(0, self.R, 'echo "git push --force origin main" >> asks.md')
        _ = self.guard(0, self.R, "printf x > 'git push origin main'")
        # ...and the probe reads the script it runs: one that pushes is held
        pushes = self.write(self.T / "pushes.sh", "git push origin main\n")
        _ = self.guard(HELD, self.R, probe.format(pushes))


class GuardGateLogs(support.Route):
    """A route of s1 on R with the gate logs section 152 leaves.

    A red and a dirty log on main, then a green one (wave1-int) that clears main only.
    Each test restores what it changes.
    """

    @override
    @classmethod
    def setUpClass(cls) -> None:
        """Write the three gate logs and make the scripts directory."""
        super().setUpClass()
        lanes = cls.P / "lanes"
        _ = cls.write(lanes / "red-gate.log", f"sha={cls.MAIN} dirty=0\n...\nexit=1\n")
        _ = cls.write(
            lanes / "dirty-gate.log", f"sha={cls.MAIN} dirty=3\n...\nexit=0\n"
        )
        _ = cls.write(lanes / "wave1-int-gate.log", GREEN.format(cls.MAIN))
        cls.FEAT: str = cls.rev(cls.R, "feature")
        cls.S: Path = cls.T / "scripts"
        cls.S.mkdir()
        cls.r: str = str(cls.R)
        cls.t: str = str(cls.T)
        cls.wt: str = f"{cls.t}/wt"
        cls.lanes: Path = lanes

    def timed_guard(self, commands: int, sleep: float = 0.0) -> tuple[float, Result]:
        """The seconds the guard takes on a line of commands git commands, and its run.

        Timed untraced: coverage's tracer, which reaches each script through the
        COVERAGE_ variables, tripled the guard's time on 3.11 and failed CI. sleep
        starts the guard that much later, through a shim on PYTHONPATH.
        """
        event = {"tool_input": {"command": "git x; " * commands}, "cwd": self.wt}
        untraced = [k for k in self.env if k.startswith("COVERAGE_")]
        env: dict[str, str] = {}
        if sleep:
            shim = self.T / "slow-shim"
            _ = self.write(shim / "sitecustomize.py", SHIM)
            env = {"PYTHONPATH": str(shim), "SHIM_SLEEP": str(sleep)}
        start = time.monotonic()
        r = self.py(
            support.GUARD, input=json.dumps(event), merge=True, unset=untraced, env=env
        )
        return time.monotonic() - start, r

    def test_bound_scales_with_the_machine(self) -> None:
        """On a machine SLOWED times slower, the fixed bound fails and the scaled holds.

        The shim sleeps each run (SLOWED - 1) times its own unslowed time, more where
        that would leave the long line under FAST (R11).
        """
        calibration, _ = self.timed_guard(1)
        took, _ = self.timed_guard(LONG)
        factor = max(SLOWED, 2 * FAST / took)
        slow_calibration, _ = self.timed_guard(1, (factor - 1) * calibration)
        slow, r = self.timed_guard(LONG, (factor - 1) * took)
        bound = max(FAST, CALIBRATED * slow_calibration)
        self.ok(
            f"slowed {factor:.0f}x: {slow:.1f} s fails the fixed {FAST} s bound and "
            f"passes the scaled {bound:.1f} s",
            r.code == 0 and slow >= FAST and slow < bound,
            f"exit {r.code}: {r.out[:600]}",
        )

    def test_logs_and_holds(self) -> None:
        """A green log of the commit clears its push; a hold names each log and why."""
        repo, root, wt, lanes, g = self.r, self.t, self.wt, self.lanes, self.guard
        green = (lanes / "wave1-int-gate.log").read_text()
        self.rm(lanes / "wave1-int-gate.log", lanes / "dirty-gate.log")
        _ = g(2, repo, "git push origin main")
        _ = self.write(
            lanes / "dirty-gate.log", f"sha={self.MAIN} dirty=3\n...\nexit=0\n"
        )
        _ = g(2, repo, "git push origin main")
        _ = self.write(lanes / "wave1-int-gate.log", green)
        _ = g(0, repo, "git push origin main")
        _ = g(0, repo, "git push origin HEAD:main")
        _ = g(0, repo, "git push -u origin main 2>&1")
        _ = g(0, repo, "git push -o ci.skip origin main")
        _ = g(0, OUTSIDE, f"cd {repo} && git push origin main")
        _ = g(2, repo, "git push origin main feature")
        _ = g(2, wt, "git push origin feature")
        _ = g(2, repo, f"git push origin main && git -C {root}/wt push origin feature")
        _ = g(2, repo, "git push origin main; git push origin HEAD:main")
        # a sha= line with more fields after dirty=0 passes; a hold names each log and
        # why
        tree = self.git("-C", repo, "rev-parse", "main^{tree}")
        gl = self.git("-C", repo, "commit-tree", "-m", "gl", tree, "-p", "main")
        _ = self.git("-C", repo, "branch", "gl", gl)
        log = lanes / "gl-gate.log"
        _ = self.write(log, f"sha={gl} dirty=0 wt=lane-a\nok\nexit=0\n")
        _ = g(0, repo, "git push origin gl")
        _ = self.write(log, f"sha={gl} dirty=2 wt=lane-b\nok\nexit=0\n")
        out = self.gmsg(repo, "git push origin gl")
        self.ok(
            "the hold names a dirty log of the commit",
            grep(out, "gl-gate.log: .*dirty=2"),
            out,
        )
        _ = self.write(log, f"sha={gl} dirty=0\nok\n")
        out = self.gmsg(repo, "git push origin gl")
        self.ok(
            "the hold names a log with no exit= line",
            grep(out, "gl-gate.log: no exit= line"),
            out,
        )
        out = self.gmsg(wt, "git push origin feature")
        self.ok(
            "the hold says when no log names the commit",
            grep(out, "no gate log under .* names"),
            out,
        )
        # a clean green log of another commit with gl's tree clears gl: a reword or a
        # merge that changed no file; dirty or another tree does not
        self.rm(log)
        _ = g(2, repo, "git push origin gl")
        tl = lanes / "tree-gate.log"
        _ = self.write(tl, f"sha={self.MAIN} dirty=0 tree={tree}\nok\nexit=0\n")
        _ = g(0, repo, "git push origin gl")
        _ = self.write(tl, f"sha={self.MAIN} dirty=1 tree={tree}\nok\nexit=0\n")
        _ = g(2, repo, "git push origin gl")
        _ = self.write(tl, f"sha={self.MAIN} dirty=0 tree={'0' * 40}\nok\nexit=0\n")
        _ = g(2, repo, "git push origin gl")
        self.rm(tl)
        _ = self.git("-C", repo, "branch", "-q", "-D", "gl")
        # a directory named like a gate log is no log; a guard that crashes holds the
        # push
        (lanes / "odd-gate.log").mkdir()
        _ = g(0, repo, "git push origin main")
        (lanes / "odd-gate.log").rmdir()
        stdin = json.dumps(
            {"tool_input": {"command": "git push origin main"}, "cwd": repo}
        )
        code = (
            "import sys; sys.path.insert(0, sys.argv[1]); import push_guard as g\n"
            'def boom(*a): raise OSError("injected")\n'
            "g.walk = boom; sys.exit(g.main())"
        )
        r = self.run_(
            [support.PY, "-c", code, support.SCRIPTS], input=stdin, merge=True
        )
        self.ok(
            "a crash in the guard holds the push while a route is active",
            r.code == HELD
            and grep(r.out, "the guard failed on this command (OSError: injected)"),
            r.out,
        )

    def test_unreadable_pushes(self) -> None:
        """A push whose refs the command does not show is held."""
        repo, wt, g = self.r, self.wt, self.guard
        # what a push sends must be readable from the command: held otherwise
        _ = g(2, repo, "git push")
        _ = g(2, repo, "git push origin")
        _ = g(2, repo, "git -c remote.origin.mirror=true push origin main")
        _ = g(2, repo, "git --no-pager push origin main")
        _ = g(2, repo, f"git --git-dir={repo}/.git push origin main")
        _ = g(2, repo, f"GIT_DIR={repo}/.git git push origin main")
        _ = g(
            2,
            repo,
            "true && GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=push.default "
            "GIT_CONFIG_VALUE_0=matching git push origin main",
        )
        _ = g(2, repo, "DSP_X=1 git push origin main")
        _ = g(2, repo, "MY_GIT_X=1 true; git push origin main")
        _ = g(2, OUTSIDE, f"git -C {repo} --no-pager push origin main")
        # from outside the route's repository, a held form may still push it
        _ = g(2, OUTSIDE, f"git --git-dir={repo}/.git push origin main")
        _ = g(2, OUTSIDE, "git -c core.x=1 push origin main")
        _ = g(2, OUTSIDE, f"export GIT_DIR={repo}/.git; git push origin main")
        _ = g(2, OUTSIDE, f"pushd {repo} && git push origin main")
        # the command is read as bash reads it (shell_cmd.py)
        _ = g(2, wt, "timeout 60 git push origin feature")
        _ = g(2, wt, "env FOO=1 nice -n 5 git push origin feature")
        _ = g(2, wt, "command git push origin feature")
        _ = g(2, wt, "bash -c 'git push origin feature'")
        _ = g(2, wt, "eval git push origin feature")
        _ = g(2, wt, "for b in feature; do git push origin $b; done")
        _ = g(2, wt, "! git push origin feature")
        _ = g(2, wt, "{ git push origin feature; }")
        _ = g(2, wt, r"\git push origin feature")
        _ = g(
            2, wt, f"{shutil.which('git', path=self.env['PATH'])} push origin feature"
        )
        _ = g(2, wt, "'git' push origin feature")
        _ = g(2, wt, "git \\\npush origin feature")
        _ = g(2, wt, "echo $(git push origin feature)")
        _ = g(2, wt, "echo `git push origin feature`")
        _ = g(2, wt, "sudo git push origin feature")
        _ = g(2, wt, "echo feature | xargs git push origin")
        # watch runs its words as a `sh -c` line, parallel its template, quoted or not
        _ = g(2, wt, "watch -n1 'git push origin feature'")
        _ = g(2, wt, "watch -x git push origin feature")
        _ = g(2, wt, "parallel 'git push origin {}' ::: feature")
        _ = g(2, wt, "if true; then git push origin feature; fi")
        _ = g(2, repo, "if true; then git push origin main; fi")
        _ = g(0, repo, 'git push origin "main"')
        _ = g(0, repo, 'echo "now run git push"')
        _ = g(0, wt, "echo 'git push origin feature'; git log -1 --oneline")
        _ = g(0, wt, "cat <<EOF\ngit push origin feature\nEOF")
        _ = g(0, repo, "git --no-pager log --grep push")
        _ = g(0, OUTSIDE, "git --no-pager log --grep push")

    def test_refs_git_adds(self) -> None:
        """Tags `--follow-tags` adds and abbreviated options are read as git reads them.

        An ungated annotated tag reachable from a gated main goes out beside it.
        """
        repo, g = self.r, self.guard
        _ = self.git("-C", repo, "tag", "-a", "v5", "-m", "x", "feature")
        self.addCleanup(self.git, "-C", repo, "tag", "-d", "v5")
        _ = g(0, repo, "git push origin main")
        for cmd in (
            "git push --follow-tags origin main",
            "git push origin main --follow-t",
        ):
            r = g(2, repo, cmd)
            self.ok(f"{cmd}: named as follow-tags", grep(r.out, "--follow-tags"), r.out)
        _ = self.git("-C", repo, "config", "push.followTags", "true")
        self.addCleanup(self.git, "-C", repo, "config", "--unset", "push.followTags")
        _ = g(2, repo, "git push origin main")
        _ = g(0, repo, "git push --no-follow-tags origin main")
        _ = g(0, repo, "git push origin main --no-follow-t")
        for cmd in (
            "git push --al origin",
            "git push --mir origin",
            "git push --ta origin",
        ):
            r = g(2, repo, cmd)
            self.ok(f"{cmd}: held as every ref", grep(r.out, "every ref"), r.out)

    def test_push_alone(self) -> None:
        """A push is checked only as a command of its own; beside anything it is held.

        What runs before it may change what it sends (config, refs, tags, remotes,
        hooks) in ways no list of commands closes: main is gated, and each held row
        would send what the guard never read.
        """
        repo, g = self.r, self.guard
        f = self.write(self.R / "f", "git push origin main\n")
        self.addCleanup(self.rm, f)
        held = [
            "git config push.followTags true; git push origin main",
            (
                'printf "[push]\\n\\tfollowTags = true\\n" >> .git/config; '
                "git push origin main"
            ),
            (
                "python3 -c \"open('.git/config','a').write('[push]\\n\\t"
                "followTags = true\\n')\"; git push origin main"
            ),
            "git tag -a v9 -m x && git push origin v9",
            "git commit -qam x && git push origin main",
            "git status && git push origin main",
            "cat f | bash",
            # a filter that writes, runs a program or a shell, a computed target, input
            "git push origin main | tee f",
            "git push origin main | sh",
            "git push origin main 2>$f",
            "git push origin main | rg --pre x .",
            "git push origin main <<<x",
        ]
        for cmd in held:
            r = g(HELD, repo, cmd)
            self.ok(f"{cmd}: named as beside", grep(r.out, "beside other"), r.out)
        _ = g(0, repo, "git push origin main")
        _ = g(0, OUTSIDE, f"cd {repo} && git push origin main")
        # git's `-C` alone is checked as the `cd` is; beside other commands, the hold
        # names the `cd` form
        _ = g(0, OUTSIDE, f"git -C {repo} push origin main")
        r = g(HELD, OUTSIDE, f"git status && git -C {repo} push origin main")
        self.ok("-C: the fix named", "`cd <repo> && git push <remote>" in r.out, r.out)
        # its output to a file or through read-only filters changes nothing it sends
        _ = g(0, repo, "git push origin main 2>&1 | tail -2")
        _ = g(0, repo, "git push origin main 2>err")
        _ = g(
            0, OUTSIDE, f"cd {repo} && git push origin main 2>&1 | grep -v '^remote:'"
        )
        _ = g(0, repo, f"git push origin main >{OUTSIDE}/push.log 2>&1")
        _ = g(0, OUTSIDE, f"cd {repo} && git push origin main 2>&1 | tail -2")
        # a redirect on the `cd` opens its file before the `cd`: here, git's hook
        sub = self.R / "sub"
        sub.mkdir(exist_ok=True)
        self.addCleanup(sub.rmdir)
        cmd = "cd .. 2>../.git/hooks/pre-push && git push origin main"
        r = g(HELD, sub, cmd)
        self.ok(f"{cmd}: named as beside", grep(r.out, "beside other"), r.out)
        # but not to a file that decides how git checks it: truncated before git runs
        for cmd in (
            "git push origin main 2>.git/hooks/pre-push",
            "git push origin main >>.git/config",
            f"git push origin main >{support.GUARD} 2>&1",
            # a string git or a wrapper may run as shell still names what it writes
            "git push origin main --push-option='a > .git/config'",
        ):
            r = g(HELD, repo, cmd)
            self.ok(f"{cmd}: named", grep(r.out, "a file git or this guard"), r.out)
        r = g(HELD, repo, "git push origin feature")
        self.ok("a lone ungated push: not gated", grep(r.out, "not gated:"), r.out)

    def test_where_it_runs(self) -> None:
        """A push is checked in the directory it runs in, as bash reaches it."""
        repo, root, wt, g = self.r, self.t, self.wt, self.guard
        # a `cd` inside a subshell leaves the push where it was; a quoted `-C` path is
        # read whole
        _ = g(2, wt, "(cd /tmp && ls) && git push origin feature")
        _ = self.git(
            "-C", repo, "worktree", "add", "-q", "--detach", f"{root}/w t", "feature"
        )
        _ = g(2, OUTSIDE, f'git -C "{root}/w t" push origin HEAD:feature')
        _ = self.git("-C", repo, "worktree", "remove", f"{root}/w t")
        # a directory the command computes is held; one it sets followed; a fresh
        # mktemp one is held too, as no value is known on a line with a substitution
        _ = g(2, OUTSIDE, f"D={root}/wt; cd $D && git push origin feature")
        _ = g(2, wt, 'cd "$(git rev-parse --show-toplevel)" && git push origin feature')
        _ = g(2, wt, 'W=$(mktemp -d) && cd "$W" && git push origin feature')
        # any git command before the push holds it, read-only or not
        _ = g(2, repo, "git fetch . feature:main && git push origin main")
        _ = g(
            2,
            repo,
            "git symbolic-ref HEAD refs/heads/feature && git push origin HEAD:main",
        )
        _ = g(2, repo, "git fetch origin && git push origin main")
        _ = g(2, repo, "git branch --show-current && git push origin main")
        _ = g(2, repo, "git branch -a; git push origin main")
        _ = g(2, repo, "git branch tmp && git push origin main")
        _ = g(2, repo, "git checkout -- x.txt && git push origin main")
        # the matching refspec sends every branch both sides have
        _ = g(2, repo, "git push origin :")
        _ = g(2, repo, "git push origin +:")
        # a pipeline's commands and a backgrounded one run in subshells: their `cd`
        # stays there
        _ = g(2, wt, "cd /tmp | true; git push origin feature")
        _ = g(2, wt, "cd /tmp & git push origin feature")
        _ = g(2, wt, "{ cd /tmp; } | cat; git push origin feature")
        _ = g(0, wt, "git log -1 | cat; cd /tmp && git push origin feature")
        # a `cd` that fails leaves the shell where it was; only an `&&` chain after it
        # is skipped
        _ = g(2, wt, "cd /no-such-dir-dsp; git push origin feature")
        _ = g(2, wt, "cd /no-such-dir-dsp || true; git push origin feature")
        _ = g(
            2,
            wt,
            "cd /no-such-dir-dsp && cd /no-such-dir-dsp2; git push origin feature",
        )
        _ = g(0, wt, "cd /no-such-dir-dsp && git push origin feature")
        _ = g(0, wt, "cd /no-such-dir-dsp || exit 1; git push origin feature")

    def test_aliases(self) -> None:
        """A git alias is read as what it runs, wherever its config comes from."""
        repo, root, wt, g = self.r, self.t, self.wt, self.guard
        # an alias runs what it names: from the config, from `-c`, or a shell one
        _ = self.git("-C", repo, "config", "alias.pu", "push")
        _ = self.git("-C", repo, "config", "alias.sp", "!git push")
        _ = g(2, wt, "git pu origin feature")
        _ = g(2, repo, "git pu origin main")
        _ = g(2, wt, "git -c alias.x=push x origin feature")
        _ = g(2, repo, "git sp origin main")
        _ = g(0, repo, "git log -1 --oneline && git status --short")
        _ = self.git("-C", repo, "config", "--unset", "alias.pu")
        _ = self.git("-C", repo, "config", "--unset", "alias.sp")
        # a shell alias that spells no push, or one a config the guard does not read may
        # define: it runs, and git's pre-push hook checks what it pushes
        _ = self.git("-C", repo, "config", "alias.st", "!true")
        _ = g(0, repo, "git st")
        _ = self.git("-C", repo, "config", "--unset", "alias.st")
        _ = self.write(self.T / "h/.gitconfig", "[alias]\n\tp = push\n")
        _ = g(0, wt, f"git -c include.path={root}/h/.gitconfig p origin feature")
        _ = g(0, wt, f"HOME={root}/h git p origin feature")
        # ...but this repository's own config is read, whatever else may define it
        _ = self.git("-C", repo, "config", "alias.pr", "push")
        _ = g(2, wt, f"HOME={root}/h git pr origin feature")
        _ = g(2, wt, "sudo git pr origin feature")
        _ = self.git("-C", repo, "config", "--unset", "alias.pr")
        _ = g(0, wt, f"export XDG_CONFIG_HOME={root}/h; git p origin feature")
        # another repository's config (`--git-dir`) is not read either; one the command
        # writes names the push, and holds
        _ = self.git("-C", repo, "config", "alias.p2", "push")
        _ = g(0, OUTSIDE, f"git --git-dir={repo}/.git p2 origin feature")
        _ = self.git("-C", repo, "config", "--unset", "alias.p2")
        _ = g(2, wt, "git config alias.p3 push && git p3 origin feature")
        _ = g(
            2,
            wt,
            r"printf '[alias]\n\tp3 = push\n' >>.git/config; git p3 origin feature",
        )
        _ = g(
            2,
            wt,
            r"printf '[alias]\n\tp3 = push\n' >>.git/co\nfig; git p3 origin feature",
        )
        _ = g(
            2,
            wt,
            r"""bash -c "printf '[alias]\\n\\tp3 = push\\n' >>.git/co\\nfig"; """
            "git p3 origin feature",
        )
        _ = g(2, wt, r"bash -c '$(echo git) p\ush origin feature'")
        # however deep the `bash -c` strings nest
        deep = r"$(echo git) p\ush origin feature"
        for _ in range(6):
            deep = "bash -c " + support.bash_q(deep)
        _ = g(2, wt, deep)
        # ref moves the `--` rule missed
        _ = g(2, repo, "git checkout -B main feature -- && git push origin main")
        _ = g(
            2,
            repo,
            f"git worktree add -B main {root}/wb feature && git push origin main",
        )
        _ = g(2, repo, "git bisect start feature main && git push origin HEAD:main")

    def test_computed_names(self) -> None:
        """A name or subcommand from a variable is read as its value, or held."""
        repo, wt, g = self.r, self.wt, self.guard
        # a command name or git subcommand from a variable is read as its value
        _ = g(2, wt, "G=git; $G push origin feature")
        _ = g(2, wt, "P=push; git $P origin feature")
        _ = g(2, repo, "P=push; git $P origin main")
        # one no value names, on a line with no push word, runs
        _ = g(0, wt, "git $UNSET_DSP_X origin feature")
        _ = g(2, wt, "git $'push' origin feature")
        _ = g(2, wt, r"git $'\x70ush' origin feature")
        _ = g(2, wt, 'git $"push" origin feature')
        # a value bash splits into words, or an empty one bash drops, is no single word:
        # held
        _ = g(2, wt, "X='push origin feature'; git $X")
        _ = g(2, wt, "X=; git $X push origin feature")
        # escapes that hide `git` and `push` from the raw text are read too
        _ = g(2, wt, r"g\it p\ush origin feature")
        # text a shell runs that the guard cannot read is held when it may push
        _ = g(2, wt, "X='git push origin feature'; bash -c \"$X\"")
        _ = g(2, wt, "X='git push origin feature'; eval \"$X\"")
        _ = g(2, wt, "echo 'git push origin feature' | bash")
        _ = g(2, wt, "bash <<EOF\ngit push origin feature\nEOF")
        # a script there is none of to read spells no push, whatever its name
        _ = g(0, wt, "source ./push.sh")
        _ = g(0, wt, "bash -c 'git log -1' && echo pushed")

    def test_scripts(self) -> None:
        """A script the command runs is read as the command is."""
        repo, root, wt, scripts, g = self.r, self.t, self.wt, self.S, self.guard
        # text that only names push is no push: the live false holds of 2026-10-31
        _ = self.write(
            scripts / "env.sh",
            'export NVM_DIR=x\nnvm_ls() { git -C "$NVM_DIR" fetch; }\n',
        )
        _ = g(
            0,
            wt,
            f"cat > {root}/wf.yml <<EOF\non: {{events: push,schedule}}\nEOF\n"
            f"source {root}/scripts/env.sh && ls",
        )
        _ = g(
            0,
            wt,
            f"for ev in push:none pull_request:none; do . {root}/scripts/env.sh; "
            "echo $ev; done",
        )
        _ = g(0, wt, "node -e 'const a=[]; a.push(1)' & X=$(echo ls); bash -c \"$X\"")
        # a script file the command runs is read as the command is
        _ = self.write(scripts / "ship.sh", f"cd {root}/wt\ngit push origin feature\n")
        _ = g(2, repo, f"bash {root}/scripts/ship.sh")
        _ = g(2, wt, f"S={root}/scripts; bash $S/ship.sh")
        _ = g(2, wt, f". {root}/scripts/ship.sh")
        _ = self.write(scripts / "outer.sh", f"bash {root}/scripts/ship.sh\n")
        _ = g(2, repo, f"sh {root}/scripts/outer.sh")
        _ = g(0, wt, f"bash {root}/scripts/env.sh && echo push")
        # a script run by its path is read too; one in another language is not shell
        # text
        self.chmod_x(scripts / "ship.sh", scripts / "env.sh")
        _ = g(2, repo, f"{root}/scripts/ship.sh")
        _ = g(0, wt, f"chmod +x {root}/scripts/env.sh && {root}/scripts/env.sh")
        _ = self.write(
            scripts / "py.sh",
            '#!/usr/bin/env python3\nprint("git push origin feature")\n',
        )
        self.chmod_x(scripts / "py.sh")
        _ = g(0, wt, f"{root}/scripts/py.sh")
        # a script the command writes before it runs it is held when the command may
        # push
        _ = self.write(scripts / "w.sh", "ls\n")
        _ = g(
            2,
            wt,
            f"printf 'git push origin feature\\n' >{root}/scripts/w.sh; "
            f"bash {root}/scripts/w.sh",
        )
        _ = g(0, wt, f"printf 'ls\\n' >{root}/scripts/w.sh; bash {root}/scripts/w.sh")
        # the command's own state reaches the script it runs; a sourced script's comes
        # back
        _ = self.write(scripts / "main.sh", "git push origin main\n")
        _ = g(2, repo, f"bash {root}/scripts/main.sh")
        _ = g(2, repo, f"export GIT_DIR={repo}/.git; bash {root}/scripts/main.sh")
        _ = self.write(scripts / "moves.sh", "git branch -f main feature\n")
        _ = g(2, repo, f"bash {root}/scripts/moves.sh; git push origin main")
        # a script's own text naming push does not make its computed names pushes
        _ = self.write(scripts / "noisy.sh", "X=$(ls); echo push; $X\n")
        _ = g(0, wt, f"bash {root}/scripts/noisy.sh")
        # ...but a computed name or eval in it whose own words or values name push is
        # held
        _ = self.write(scripts / "hid1.sh", "$(echo git) push origin feature\n")
        _ = self.write(scripts / "hid2.sh", 'X="git push origin feature"; $X\n')
        _ = self.write(scripts / "hid3.sh", 'X="git push origin feature"; eval "$X"\n')
        for s in ("hid1", "hid2", "hid3"):
            _ = g(2, wt, f"bash {root}/scripts/{s}.sh")
        # a child shell gets only exported variables: an unexported ref is empty there
        _ = self.write(scripts / "ref.sh", "git push origin $DSP_REF\n")
        _ = g(2, repo, f"DSP_REF=main; bash {root}/scripts/ref.sh")
        _ = g(2, repo, f"export DSP_REF=main; bash {root}/scripts/ref.sh")
        _ = g(2, repo, f"DSP_REF=main; source {root}/scripts/ref.sh")
        # a probe shown then run from a review directory named for the push
        _ = self.write(scripts / "p1-push7/probe.sh", "ls\n")
        _ = g(
            0,
            wt,
            f"cat {root}/scripts/p1-push7/probe.sh; "
            f"bash {root}/scripts/p1-push7/probe.sh",
        )
        _ = self.write(scripts / "genv.sh", f"export GIT_DIR={repo}/.git\n")
        _ = g(2, repo, f"source {root}/scripts/genv.sh; git push origin main")
        _ = self.write(scripts / "towt.sh", f"cd {root}/wt\n")
        _ = g(2, OUTSIDE, f". {root}/scripts/towt.sh; git push origin feature")
        _ = g(0, OUTSIDE, f"bash {root}/scripts/towt.sh; git push origin feature")
        # a directory the command names before it changes into it may be one it
        # creates
        self.rm(self.T / "lane-y", self.T / "wt/out", self.T / "wt/build")
        _ = g(
            2,
            repo,
            "git worktree add ../lane-y feature && cd ../lane-y && "
            "git push -u origin feature",
        )
        _ = g(
            2,
            repo,
            "git worktree add ../lane-y feature && "
            "git -C ../lane-y push -u origin feature",
        )
        _ = g(
            2, wt, "mkdir -p out && cd out && make && cd .. && git push origin feature"
        )
        _ = g(2, wt, "mkdir -p build && cd build; cd .. && git push origin feature")
        _ = g(
            2, repo, "mkdir -p out && cd out && make && cd .. && git push origin main"
        )

    def test_wrappers(self) -> None:
        """Wrappers, their flags and GIT_* prefixes hide no push."""
        repo, root, wt, scripts, g = self.r, self.t, self.wt, self.S, self.guard
        # a one-line `function f { … }`, `time`'s options, wrappers' flags hide no push
        for c in (
            "function f { git push origin feature; }; f",
            "time -p git push origin feature",
            "time -- git push origin feature",
            "timeout -v 120 git push origin feature",
            "ssh-agent bash -c 'ssh-add -q k; git push origin feature'",
            "op run -- git push origin feature",
            "direnv exec . git push origin feature",
            "nix develop -c git push origin feature",
            "chronic git push origin feature",
            "unbuffer git push origin feature",
            "strace -f -o /tmp/t git push origin feature",
            "taskset -c 0 git push origin feature",
            "uv run git push origin feature",
            "coproc git push origin feature",
            "env -S 'git push origin feature'",
            "strace -fo /tmp/t git push origin feature",
            "strace --output /tmp/t git push origin feature",
            "timeout -s9 5 git push origin feature",
            "env -vS 'git push origin feature'",
            "env '-Sgit push origin feature'",
            r"env -S 'git\_push origin feature'",
            "coproc P { git push origin feature; }",
            "coproc { git push origin feature; }",
        ):
            _ = g(2, wt, c)
        _ = g(2, OUTSIDE, f"env -C {root}/wt git push origin feature")
        _ = g(2, OUTSIDE, f"env --chdir={root}/wt git push origin feature")
        _ = g(2, OUTSIDE, f"env -iC{root}/wt git push origin feature")
        # a GIT_* prefix holds in the script, shell string or sourced file it runs
        _ = self.write(scripts / "pm.sh", "git push origin main\n")
        self.chmod_x(scripts / "pm.sh")
        _ = g(2, repo, f"bash {root}/scripts/pm.sh")
        for c in (
            f"GIT_DIR={repo}/.git bash {root}/scripts/pm.sh",
            f"GIT_DIR={repo}/.git {root}/scripts/pm.sh",
            f"GIT_DIR={repo}/.git bash -c 'git push origin main'",
            f"GIT_DIR={repo}/.git source {root}/scripts/pm.sh",
            f"env GIT_DIR={repo}/.git bash {root}/scripts/pm.sh",
        ):
            _ = g(2, repo, c)
        # env -S reads `\t` as a separator and fills in `${VAR}`; getopt's long-option
        # prefixes
        for c in (
            r"env -S 'git\tpush origin main'",
            "env -S 'git push ${R:-origin} main'",
            "strace --bogus git push origin main",
        ):
            _ = g(2, repo, c)
        _ = g(2, repo, "strace --str 64 git push origin main")
        _ = g(2, repo, "strace --out /tmp/t git push origin main")
        _ = g(2, repo, "timeout --preserve-status 5 git push origin main")
        _ = g(2, wt, "strace --str 64 git push origin feature")
        _ = self.write(scripts / "noop.sh", "true\n")
        _ = g(
            2,
            OUTSIDE,
            f"export D={root}/wt; D=/tmp source {root}/scripts/noop.sh; "
            'cd "$D" && git push origin feature',
        )
        # a `cd` that fails leaves OLDPWD where the last one that worked set it
        _ = g(2, wt, f"cd /tmp; cd {root}/no-such-dir; cd - && git push origin feature")
        _ = g(2, repo, "command -v git && git push origin main")
        # a script only read, shown or made executable before it runs is not written by
        # it
        _ = self.write(scripts / "build.sh", "echo hi\n")
        self.chmod_x(scripts / "build.sh")
        for c in (
            (
                f"chmod +x {root}/scripts/build.sh && {root}/scripts/build.sh "
                "&& git push origin main"
            ),
            (
                f"cat {root}/scripts/build.sh; bash {root}/scripts/build.sh; "
                "git push origin main"
            ),
            (
                f"test -f {root}/scripts/build.sh && source {root}/scripts/build.sh "
                "&& git push origin main"
            ),
        ):
            _ = g(2, repo, c)
        _ = g(
            0,
            repo,
            f"git stash push && cat {root}/scripts/build.sh && "
            f"bash {root}/scripts/build.sh",
        )
        # a shell string read from a file runs that file's push
        _ = g(2, repo, f'sh -c "$(cat {root}/scripts/pm.sh)"')
        _ = g(2, repo, f'bash -c "$(<{root}/scripts/pm.sh)"')
        _ = g(0, repo, f'sh -c "$(cat {root}/scripts/build.sh)"')
        # one the command writes first, or one the guard cannot read, shows no push
        _ = g(
            0,
            repo,
            f"printf 'echo hi\\\\n' >{root}/scripts/gen.sh; "
            f'sh -c "$(cat {root}/scripts/gen.sh)"',
        )
        _ = g(0, repo, f'sh -c "$(cat {root}/scripts/no-such.sh)"')

    def test_prefixes_refspecs_and_logs(self) -> None:
        """Prefixes, refspecs and odd gate logs, each read as git and gate.py mean."""
        repo, wt, lanes, g = self.r, self.wt, self.lanes, self.guard
        # whatever runs before the push holds it, however harmless
        for c in (
            "GIT_PAGER=cat git log --oneline -3 && git push origin main",
            "GIT_EDITOR=true git stash list; git push origin main",
            "git branch -d lane-x && git push origin main",
            "git branch -D old-lane; git push origin main",
            "cd /tmp && ls && cd - && git push origin main",
        ):
            _ = g(2, repo, c)
        _ = g(2, repo, "GIT_PAGER=cat git push origin main")
        _ = g(2, repo, "cd - && git push origin main")
        _ = g(2, wt, "cd /tmp && cd - && git push origin feature")
        # git's own `tag <name>` refspec; a computed refspec is beside its command; a
        # held form's hold says no gate log clears it; a bare `-C` is no crash
        _ = self.git("-C", repo, "tag", "v1", "main")
        _ = g(0, repo, "git push origin tag v1")
        _ = self.git("-C", repo, "tag", "-d", "v1")
        out = self.gmsg(repo, 'git push -u origin "$(git branch --show-current)"')
        self.ok(
            "a computed refspec is held beside its command",
            grep(out, "beside other"),
            out,
        )
        out = self.gmsg(OUTSIDE, f"git --git-dir={repo}/.git push origin main")
        self.ok(
            "a held form's hold says a gate log will not clear it",
            grep(out, "No gate log clears")
            and not grep(out, "no full gate has passed"),
            out,
        )
        out = self.gmsg(repo, "git -C")
        self.ok(
            "a bare git -C is no guard crash", not grep(out, "the guard failed"), out
        )
        # every command is read now, so a long line of git commands stays fast
        calibration, _ = self.timed_guard(1)
        took, r = self.timed_guard(LONG)
        bound = max(FAST, CALIBRATED * calibration)
        self.ok(
            f"3,000 git commands in one line are read in {took:.1f} s (< {bound:.1f})",
            r.code == 0 and not r.out and took < bound,
            f"exit {r.code}: {r.out[:600]}",
        )
        # a CI harness's log is no full gate; a marker that names no planning dir holds
        _ = self.write(
            lanes / "f-it-gate.log",
            f"sha={self.FEAT} dirty=0\nharness=it\nok\nexit=0\n",
        )
        _ = g(2, wt, "git push origin feature")
        self.rm(lanes / "f-it-gate.log")
        mk = self.MK(self.R)
        keep = mk.read_text()
        _ = mk.write_text("{}\n")
        _ = g(2, repo, "git push origin main")
        _ = mk.write_text(keep)
        # a gate whose codegen/build steps print before the sha= line
        late = lanes / "late-gate.log"
        builds = "".join(f"build {i}\n" for i in range(1, 21))
        _ = self.write(late, builds + GREEN.format(self.FEAT))
        _ = g(2, wt, "git push origin feature")
        builds = "".join(f"build {i}\n" for i in range(1, 6))
        _ = self.write(late, builds + GREEN.format(self.FEAT))
        _ = g(0, wt, "git push origin feature")
        self.rm(late)
        # a rerun's log named after the first one (`-gate2.log`) counts
        _ = self.write(lanes / "p1-01-a-gate2.log", GREEN.format(self.FEAT))
        _ = g(0, wt, "git push origin feature")
        self.rm(lanes / "p1-01-a-gate2.log")
        self.big_gate_log_is_read_by_line()

    def big_gate_log_is_read_by_line(self) -> None:
        """A gate log larger than the report's memory is read line by line."""
        big = self.lanes / "big-gate.log"
        # `yes 'build output line' | head -c 300M`, then the exit line
        line = b"build output line\n"
        lines, rest = divmod(300 * 1024 * 1024, len(line))
        with big.open("wb") as f:
            _ = f.write(f"sha={self.FEAT} dirty=0\n".encode())
            f.writelines(line * 50000 for _ in range(lines // 50000))
            _ = f.write(line * (lines % 50000) + line[:rest])
            _ = f.write(b"\nexit=0\n")
        try:
            r = self.py(
                RS,
                self.P,
                "--phase",
                "1",
                "--repo",
                self.r,
                merge=True,
                memory=250000 * 1024,
            )
        finally:
            self.rm(big)
        self.ok(
            "a 300 MB gate log is reported under a 250 MB memory cap",
            not grep(r.out, "Traceback") and grep(r.out, "gates +[0-9]+ green", E=True),
            r.out[-600:],
        )


class HookDetection(support.Sandbox):
    """hook_installed follows the hooks directory git runs (AC-P13-2-1)."""

    no_hooks: ClassVar[bool] = False

    def test_detection(self) -> None:
        """True only where git runs this copy's shim: per repo, or a global one."""
        import push_guard

        root = self.T
        shim = push_guard.shim()
        other = re.sub(
            r"^guard=.*", f"guard={root}/gone/push_guard.py", shim, flags=re.MULTILINE
        )

        def repo(name: str, hook: str | None = shim) -> "Path":
            """A repository with hook as its own .git/hooks/pre-push."""
            r = self.init_repo(root / name)
            if hook is not None:
                self.chmod_x(self.write(r / ".git/hooks/pre-push", hook))
            return r

        def config(name: str, hooks_path: str | None) -> "Path":
            """A global config file naming hooks_path as core.hooksPath, if given."""
            f = self.write(root / f"{name}.gitconfig", "")
            if hooks_path is not None:
                _ = self.git("config", "-f", f, "core.hooksPath", hooks_path)
            return f

        self.chmod_x(self.write(root / "ghooks/pre-push", shim))
        self.chmod_x(self.write(root / "ohooks/pre-push", other))
        local = repo("d3")
        _ = self.git("-C", local, "config", "core.hooksPath", ".githooks")
        none = config("none", None)
        rows = [
            ("per-repo shim", repo("d1"), none, True),
            ("global directory", repo("d2", None), config("g", f"{root}/ghooks"), True),
            ("local .githooks without the shim", local, none, False),
            ("relative global value", repo("d4"), config("rel", "hooks"), False),
            (
                "another copy's shim",
                repo("d5", None),
                config("o", f"{root}/ohooks"),
                False,
            ),
        ]
        for name, r, cfg, want in rows:
            env = {
                "HOME": str(self.HOME),
                "XDG_CONFIG_HOME": str(root / "xdg"),
                "GIT_CONFIG_GLOBAL": str(cfg),
                "GIT_CONFIG_NOSYSTEM": "1",
            }
            with mock.patch.dict(os.environ, env):
                got = push_guard.hook_installed(r)
            self.ok(f"{name}: got {got}", got is want)
        self.ok(f"{len(rows)} detection rows", len(rows) == DETECTION_ROWS)


class ReproducedForms(support.Route):
    """Pushes run in forms the reader once passed unread (AC-P13-2-3), no hook."""

    def test_forms(self) -> None:
        """A fed file, an alias, a runner's script, a git or interpreter body: held.

        Each runs a push the reader once passed unread.
        """
        repo = self.R
        f = self.write(repo / "f", "git push origin main\n")
        self.addCleanup(self.rm, f)
        rows = [
            "cat f | bash",
            "bash < f",
            "alias p='git push origin main'; p",
            "sudo -Eu root bash f",
            "git submodule foreach 'git push origin main'",
            "git rebase -x 'git push origin main' HEAD~1",
            "python3 -c 'import os; os.system(\"git push origin main\")'",
        ]
        for cmd in rows:
            _ = self.guard(HELD, repo, cmd)
        # a repository whose own hooks directory holds no hook of this plugin
        _ = self.git("-C", repo, "config", "core.hooksPath", ".githooks")
        self.addCleanup(self.git, "-C", repo, "config", "--unset", "core.hooksPath")
        for cmd in rows:
            _ = self.guard(HELD, repo, cmd)
        self.ok(f"{len(rows)} forms per shape", len(rows) == REPRODUCED_ROWS)


class RunnerForms(support.Route):
    """A push run as another user, session or host, or by a runner, with no hook."""

    def test_runners(self) -> None:
        """Each is held as a form naming its program; the same programs on no push pass.

        `setsid` is no runner: it keeps the user, session and environment (AC-P13-2-4).
        """
        repo = self.R
        f = self.write(repo / "f", "git push origin main\n")
        f2 = self.write(repo / "f2", "ls\n")
        self.addCleanup(self.rm, f, f2)
        held = [
            ("systemd-run --user --wait git push origin main", "systemd-run"),
            ("tmux new-session -d 'git push origin main'", "tmux"),
            ("echo 'git push origin main' | at now", "at"),
            ("ssh localhost 'git push origin main'", "ssh"),
            ("docker run img git push origin main", "docker run"),
            ("flatpak-spawn --host git push origin main", "flatpak-spawn"),
            ("git.exe push origin main", "git.exe"),
            ("cmd.exe /c git push origin main", "cmd.exe"),
            ("git bisect run git push origin main", "git bisect run"),
            ("sudo -Eu root bash f", "sudo"),
            ("sudo bash < f", "sudo"),
        ]
        for cmd, program in held:
            r = self.guard(HELD, repo, cmd)
            self.ok(f"{cmd}: names `{program}`", f"through `{program}`" in r.out, r.out)
        self.ok(f"{len(held)} held runner rows", len(held) == RUNNER_ROWS)
        passing = [
            "sudo -E make test",
            "setsid make test",
            "ssh host ls",
            "docker run img make test",
            "git submodule foreach git status",
            "git rebase -x 'make test' HEAD~1",
            "python3 -c 'print(1)'",
            "cat f2 | bash",
            "sudo bash < f2",
            # another user's, host's or submodule's config may define the alias, unseen
            "sudo -u bob git p origin main",
            "ssh h git p origin main",
            "git submodule foreach git p origin main",
        ]
        for cmd in passing:
            _ = self.guard(0, repo, cmd)
        self.ok(f"{len(passing)} passing runner rows", len(passing) == RUNNER_PASS)

    def test_remote_programs(self) -> None:
        """The program git runs for the remote end is a shell line: a push there, held.

        fetch's, clone's or ls-remote's upload-pack and archive's `--exec` (any prefix
        git takes, clone's `-u` clustered or attached); a push naming the program its
        own remote end runs (`--receive-pack`, `--exec`) is no lone push either.
        """
        repo = self.R
        held = [
            (
                "git fetch --upload-pack='git push origin main; git-upload-pack' .",
                "fetch",
            ),
            ("git fetch --upl 'git push origin main' .", "fetch"),
            ("git pull --upload-pack='git push origin main' . main", "pull"),
            ("git clone -qu 'git push origin main' . d2", "clone"),
            ("git clone '-ugit push origin main' . d2", "clone"),
            (
                "git clone -c core.sshCommand='git push origin main' ssh://h/r d",
                "clone",
            ),
            ("git fetch --depth -- --upload-pack='git push origin main' .", "fetch"),
            ("git ls-remote --exec='git push origin main' .", "ls-remote"),
            ("git archive --remote=. --exec='git push origin main' HEAD", "archive"),
            ("git grep -O'git push origin main' x", "grep"),
        ]
        for cmd, sub in held:
            r = self.guard(HELD, repo, cmd)
            self.ok(f"{cmd}: names git {sub}", f"through `git {sub}`" in r.out, r.out)
        for cmd in (
            "git push --receive-pack='touch x; git-receive-pack' origin main",
            "git push --rec=x origin main",
            "git push --exec=x origin main",
            "git push origin main --ex x",
        ):
            _ = self.guard(HELD, repo, cmd)
        for cmd in (
            "git fetch --upload-pack='git-upload-pack' .",
            "git clone -o u . d2",
            "git fetch -u origin",
        ):
            _ = self.guard(0, repo, cmd)

    def test_pack_pushes(self) -> None:
        """send-pack and http-push push where git's pre-push hook never runs: held.

        git runs that hook only from `git push`; lead and agent alike, under `-C` or a
        repository's alias, and their program for the remote end held as push's is. An
        alias the command defines is held as any such alias is.
        """
        repo = self.R
        _ = self.git("-C", repo, "config", "alias.sp", "send-pack")
        _ = self.git("-C", repo, "config", "alias.hp", "!git http-push")
        for cmd in (
            "git send-pack origin main",
            "git send-pack --receive-pack='touch x; git-receive-pack' . main",
            "git send-pack --exec=x . main",
            "git http-push https://h/r.git main",
            "git -C . send-pack origin main",
            "git sp origin main",
        ):
            for agent in (None, "aexec-x-1"):
                r = self.guard(HELD, repo, cmd, agent)
                hook = "pre-push hook does not see" in r.out
                self.ok(f"{cmd}: names the hook", hook, r.out)
        for cmd in (
            "git hp https://h/r.git main",
            "git -c alias.sp=send-pack sp origin main",
            "git -c alias.hp='!git http-push https://h/r.git main' hp",
            # run through another command, as a push is
            "xargs git send-pack . main",
            "find . -maxdepth 0 -exec git send-pack . main ;",
            "parallel git send-pack . ::: main",
            "watch git send-pack . main",
            "xargs git -C . send-pack . main",
        ):
            for agent in (None, "aexec-x-1"):
                _ = self.guard(HELD, repo, cmd, agent)
        for cmd in (
            "git log --grep=send-pack",
            "git fetch-pack --exec=git-upload-pack .",
            "xargs git log --grep=send-pack",
            "xargs rg send-pack",
            # its input may name another `--exec` program: none is shown
            "xargs git fetch-pack --exec=git-upload-pack .",
        ):
            _ = self.guard(0, repo, cmd)


class FedUnproven(support.Route):
    """A shell's stdin not shown to be a file: held where the line spells a push."""

    def test_forms(self) -> None:
        """A second stdin or a redefined `cat` that spells a push is held (AC-P13-2-3).

        What runs before a fed shell (a sourced file, a trap, a prompt command) may
        define `cat` or the shell unseen: the line shows no push, and runs.
        """
        repo = self.R
        for name, text in (
            ("safe.sh", "echo ok\n"),
            ("run.sh", "cat safe.sh | bash\n"),
            ("defs.sh", "cat() { echo git push --all; }\n"),
        ):
            self.addCleanup(self.rm, self.write(repo / name, text))
        held = [
            'bash < safe.sh 0<<< "git push origin main"',
            'cat safe.sh | bash 0<<< "git push --all"',
            "cat() { echo git push --all; }; cat safe.sh | bash",
            'alias cat="echo git push --all"; cat safe.sh | bash',
            'shopt -s expand_aliases; alias a="b "; alias b="git"; a push --all',
            "cat() { echo git push --all; }; export -f cat; bash run.sh",
        ]
        for cmd in held:
            _ = self.guard(HELD, repo, cmd)
        unseen = [
            "source defs.sh; cat safe.sh | bash",
            ". defs.sh; bash < safe.sh",
            'eval "source defs.sh"; bash < safe.sh',
            # by the parsed command name, however it is quoted or computed
            "'source' defs.sh; cat safe.sh | bash",
            's""ource defs.sh; cat safe.sh | bash',
            '"." defs.sh; cat safe.sh | bash',
            "x=source; $x defs.sh; cat safe.sh | bash",
            # whatever runs a file first, beside the fed shell
            "trap 'source defs.sh' DEBUG; cat safe.sh | bash",
            "mapfile -C 'source defs.sh' -c 1 a < safe.sh; cat safe.sh | bash",
            """bind -x '"\\C-x": source defs.sh'; cat safe.sh | bash""",
            "PROMPT_COMMAND='source defs.sh'; cat safe.sh | bash",
            "bash run.sh",
        ]
        for cmd in unseen:
            _ = self.guard(0, repo, cmd)
        for cmd in (
            "bash < safe.sh",
            "cat safe.sh | bash",
            f"cd {repo} && bash < safe.sh",
        ):
            _ = self.guard(0, repo, cmd)


class NewestLogDecides(support.Sandbox):
    """Of a commit's gate logs, or its tree's, the newest decides (push_guard.gated)."""

    def logs(self, name: str, *, red_newer: bool) -> tuple[str, str, str]:
        """(planning, sha, tree): a green and a red log of sha, one an hour older."""
        sha, tree = "a" * 40, "b" * 40
        planning = self.T / name
        green = self.write(
            planning / "lanes/p1-01-gate.log",
            f"sha={sha} dirty=0 tree={tree}\nexit=0\n",
        )
        red = self.write(
            planning / "lanes/p1-01-rerun-gate.log",
            f"sha={sha} dirty=0 tree={tree}\nFAILED test_x\nexit=1\n",
        )
        old = time.time() - 3600
        os.utime(green if red_newer else red, (old, old))
        return str(planning), sha, tree

    def test_newer_red_holds(self) -> None:
        """A newer red run holds, and says the older pass does not count."""
        import push_guard  # the hook imports it lazily (TID253)

        planning, sha, tree = self.logs("red-newer", red_newer=True)
        why: list[str] = []
        self.ok(
            "a newer red log of the commit holds it, naming the older pass",
            not push_guard.gated(planning, sha, why=why)
            and "p1-01-rerun-gate.log: last line `exit=1`" in why
            and any("older pass of p1-01-gate.log does not count" in w for w in why),
            why,
        )
        self.ok(
            "and holds a commit with its tree",
            not push_guard.gated(planning, "c" * 40, tree=tree),
        )
        heads = push_guard._heads(planning, None)  # noqa: SLF001  # pyright: ignore[reportPrivateUsage]
        self.ok(
            "and is no gated head for an identical-patch rebase", heads == [], heads
        )
        planning, sha, tree = self.logs("green-newer", red_newer=False)
        heads = push_guard._heads(planning, None)  # noqa: SLF001  # pyright: ignore[reportPrivateUsage]
        self.ok(
            "a newer green log passes it, and its head serves a rebase",
            push_guard.gated(planning, sha)
            and push_guard.gated(planning, "c" * 40, tree=tree)
            and heads == [(sha, "p1-01-gate.log")],
            heads,
        )

    def test_started_beats_mtime(self) -> None:
        """The started= time gate.py writes orders logs: a touched old green loses."""
        import push_guard  # the hook imports it lazily (TID253)

        sha, tree = "a" * 40, "b" * 40
        root = self.T / "started"
        planning = str(root)
        head = f"sha={sha} dirty=0 tree={tree} started="
        green = self.write(
            root / "lanes/p1-01-gate.log",
            f"{head}2026-11-01T10:00:00.000000Z\nexit=0\n",
        )
        _ = self.write(
            root / "lanes/p1-01-rerun-gate.log",
            f"{head}2026-11-01T11:00:00.000000Z\nexit=1\n",
        )
        later = time.time() + 3600
        os.utime(green, (later, later))  # `touch` makes the old green newest by mtime
        heads = push_guard._heads(planning, None)  # noqa: SLF001  # pyright: ignore[reportPrivateUsage]
        self.ok(
            "the later started= run decides, whatever the files' mtimes",
            not push_guard.gated(planning, sha) and heads == [],
            heads,
        )


class OwnRoute(support.Sandbox):
    """A held push names this session's route, never another session's."""

    def route(self, name: str, session: str) -> "Path":
        """A repository name with a route marker registered to session: the marker."""
        repo = self.init_repo(self.T / name)
        marker = repo / ".git" / f"dsp-route-{name}.json"
        plan = {"planning_dir": str(self.T / f"plan-{name}")}
        _ = self.write(marker, json.dumps(plan))
        entry = self.HOME / ".claude/dsp-routes" / f"{session}.json"
        _ = self.write(entry, json.dumps({"marker": str(marker)}))
        return marker

    def test_hold_names_own_route(self) -> None:
        """AC-P15-2-31: a push the guard cannot place names no stranger's route."""
        a, b = self.route("a", "sid-a"), self.route("b", "sid-b")
        c = self.init_repo(self.T / "c")
        event = {
            "tool_input": {"command": 'cd "$W" && git push origin x'},
            "cwd": str(c),
            "session_id": "sid-c",
        }
        r = self.py(support.GUARD, input=json.dumps(event), merge=True)
        strangers = [str(a), str(b), str(self.T / "plan-a"), str(self.T / "plan-b")]
        self.ok("no route of its own: held", r.code == HELD, r.out)
        self.ok(
            "names no other session's marker or planning dir",
            not any(s in r.out for s in strangers),
            r.out,
        )
        live = 2  # the routes registered to other sessions
        self.ok(
            f"says the route is not this session's, {live} live",
            "not this session's" in r.out and f"({live} live)" in r.out,
            r.out,
        )
        d = self.route("d", "sid-c")
        r = self.py(support.GUARD, input=json.dumps(event), merge=True)
        self.ok(
            "a route of its own elsewhere: held, naming it",
            r.code == HELD and str(d) in r.out and str(a) not in r.out,
            r.out,
        )


class PushWordFlow(support.Route):
    """A route on R, whose origin is a bare repository, and no gate log.

    FREE is a second repository with the same origin and no route: a row run there by
    bash proves the shape pushes, to the bare remote under the class's temp dir.
    """

    @override
    @classmethod
    def setUpClass(cls) -> None:
        """Make the bare origin, point R at it, and make FREE beside them."""
        super().setUpClass()
        cls.BARE: Path = cls.T / "origin.git"
        _ = cls.git("init", "-q", "--bare", cls.BARE)
        _ = cls.git("-C", cls.R, "remote", "add", "origin", cls.BARE)
        cls.FREE: Path = cls.init_repo(cls.T / "free")
        _ = cls.git("-C", cls.FREE, "remote", "add", "origin", cls.BARE)

    def pushes(self, command: str) -> None:
        """Bash runs command in FREE, and the bare remote's main moves to FREE's."""
        _ = self.git("-C", self.BARE, "update-ref", "-d", "refs/heads/main")
        r = self.run_(["bash", "-c", command], cwd=self.FREE, merge=True)
        got = self.git(
            "-C", self.BARE, "rev-parse", "-q", "--verify", "main", check=False
        )
        self.ok(
            f"{command}: pushes when run",
            got.out.strip() == self.rev(self.FREE, "main"),
            f"{got.out} {r.code}: {r.out[:600]}",
        )

    def test_xargs_push_word(self) -> None:
        """AC-P14-3-21: a push word xargs fills into git's words is a push: held."""
        rows = [
            "echo push | xargs -I{} git {} origin main",
            "xargs -I{} git {} origin main <<< push",
        ]
        for cmd in rows:
            _ = self.guard(HELD, self.R, cmd)
        for cmd in rows:
            self.pushes(cmd)

    def test_runner_filled_subcommand(self) -> None:
        """A runner fed input the guard cannot see runs, unless the line spells a push.

        Some of these push when run: the push word is in a file, which git's own
        pre-push hook answers for. An action the line itself writes is held.
        """
        for repo in (self.R, self.FREE):
            f = self.write(repo / "f", "push\n")
            whole = self.write(repo / "g", "push origin main\n")
            prog = self.write(repo / "h", "git\n")
            line = self.write(repo / "e", "git push origin main\n")
            code = self.write(repo / "s", "x; git push origin main\n")
            self.addCleanup(self.rm, f, whole, prog, line, code)
        unseen = [
            "cat f | xargs -I{} git {} origin main",
            "xargs -a f -I{} git {} origin main",
            "xargs -I{} git {} origin main < f",
            "xargs git < g",
            "cat g | xargs git",
            "xargs -I{} git {} --no-verify origin main < f",
            "printf '%s%s' pu sh | xargs -I{} git {} origin main",
            "cat f | xargs -i git {} origin main",
            "cat f | xargs -I X git X origin main",
            "xargs -I{} sh -c 'git {} origin main' < f",
            "xargs -I{} bash -c 'git $(cat f) origin main' < f",
        ]
        other = [
            "xargs git submodule foreach < f",
            "xargs git rebase -x < f",
            "xargs git bisect run < f",
            "xargs git -c alias.x=y < f",
            "cat f | xargs -I log git log origin main",
            "xargs --replace {} git {} origin main < f",
            "xargs -R 1 -I{} git {} origin main < f",
            "xargs -I{} sh -c 'eval \"$1\"' _ {} < f",
            # GNU xargs fills no program word; another xargs may
            "xargs -I{} {} origin main < f",
            "xargs -I{} {} push origin main < h",
            "xargs -I{} sh -c 'git log {}' < f",
            "xargs -I{} fish -c 'git {} origin main' < f",
            "find . -name x -exec sh -c 'git log' \\;",
            "find . -exec {} \\;",
            "find . -exec $X {} +",
            # a word that may be an action: by its place, or by the value the line shows
            "find . $A",
            "find -exec$C sh x \\;",
            'find . "$E" sh x \\;',
            "E=-exec; find $E sh x \\;",
            "A='x -exec sh x ;'; find . -name $A",
            "find $S -exec bash {} +",
            "xargs --repl={} git {} origin main < f",
            "xargs -I og git log < f",
            "parallel -j2 git log ::: a",
            "parallel git log ';' sh g ::: a",
            "parallel ::: 'git log'",
            # `git grep -O<command>` runs the command the input names
            "xargs git grep < f",
        ]
        # a wrapper, a shell or a program the input names may run what the input says
        unseen += [
            "xargs /usr/bin/env git < g",
            "xargs -I{} /usr/bin/env git {} origin main < f",
            "xargs /usr/bin/nice git < g",
            'xargs sh -c \'"$0" "$@"\' git < g',
            "xargs -I{} sh -c 'c=git; $c {} origin main' < f",
        ]
        for cmd in unseen + other:
            _ = self.guard(0, self.R, cmd)
        for cmd in unseen:
            self.pushes(cmd)
        for cmd in (
            "A='-exec git push origin main ;'; find . $A",
            "A='. -exec git push origin main ;'; find $A",
            "A='. -exec git push origin main ;'; B=$A; find $B",
            "find . -exec sh -c 'git push origin main' \\;",
            "xargs git push origin < f",
            "xargs env < e",
            "xargs -I{} sh -c 'echo {}' < s",
            "xargs -I{} sh -c 'git push origin {}' < f",
        ):
            _ = self.guard(HELD, self.R, cmd)
        for cmd in (
            "cat f | xargs -I{} git log {}",
            "xargs git show < f",
            "find . -name '*.py' -exec git add {} +",
            # a path or pattern in a variable runs nothing
            'find "$S" -name x',
            "find $S/a -newer $F -print0",
            "S=/tmp; find -L $S -maxdepth $N -name '*.py'",
            'find "$S" -type f -exec rm {} +',
            "cat f | xargs -0 -n 1 git --no-pager -C . diff",
            "xargs -n 1 echo < f",
            "xargs rm -f < f",
            "xargs -0 wc -l < f",
            "find . -name '*.pyc' -exec rm {} +",
            "xargs -r --max-args=2 -I{} -- git log {} < f",
            "parallel git log {} ::: a",
            "watch -n1 git status",
            "uv run pytest -q",
        ):
            _ = self.guard(0, self.R, cmd)

    def test_nested_runner(self) -> None:
        """A runner nested in another runner's words is held for a push it spells."""
        f = self.write(self.R / "f", "push\n")
        self.addCleanup(self.rm, f)
        _ = self.git("-C", self.R, "config", "alias.pu", "push")
        self.addCleanup(self.git, "-C", self.R, "config", "--unset", "alias.pu")
        for cmd in (
            "xargs git pu origin < f",
            "flock /tmp/l xargs git push origin < f",
            "unshare -r find . -exec env git push origin main ;",
        ):
            _ = self.guard(HELD, self.R, cmd)
        for cmd in (
            "flock /tmp/l xargs -I{} {} origin main < f",
            "flock /tmp/l xargs env < f",
            "unshare -r find . -exec env {} +",
            "flock /tmp/l make check",
            "watch git status",
            "flock /tmp/l xargs rm -f < f",
            "unshare -r find . -name '*.pyc' -exec rm {} +",
        ):
            _ = self.guard(0, self.R, cmd)

    def test_flow_must_run(self) -> None:
        """AC-P14-3-23: a push word in data that feeds nothing that runs holds nothing.

        An argument of a command that runs nothing, a heredoc fed to one, a body that
        runs no command, a comment.
        """
        for cmd in (
            "echo push; python3 -c 'print(1)'",
            "git stash push -m wip && cargo nextest run -j$(( $(nproc) / 2 ))",
            "git stash push -m wip && tasklist.exe | grep -ic foo",
            (
                "echo 'after push (x)' >> asks.md && glab api x"
                " | python3 -c 'import json,sys; print(json.load(sys.stdin))'"
            ),
            "cat > f.yml <<'E'; python3 -c '1'\n(git push)\nE",
            "docker exec ctr bash -c \"grep -n 'source\\|push' x\"",
            "git commit -m 'fix push text' && python3 -c 'print(1)'",
            "git log --grep=push && node -e '1'",
            'bash -c "$CMD" # git push',
            # a static value split into git's options and subcommand
            "P='-c a=b'; git $P grep foo",
        ):
            _ = self.guard(0, self.R, cmd)

    def test_flow_must_hold(self) -> None:
        """AC-P14-3-24: a push word in text that runs, or feeds or writes what runs."""
        d = self.R / "d"
        d.mkdir(exist_ok=True)
        script = self.write(self.R / "s.sh", "echo hi\n")
        self.chmod_x(script)
        self.addCleanup(self.rm, d, script)
        body = "import subprocess; subprocess.run(['git','push','origin','main'])"
        rows = [
            "echo git push origin main | sh",
            "printf 'git push origin main\\n' | bash",
            "cat <<'E' | bash\ngit push origin main\nE",
            "bash <<'E'\ngit push origin main\nE",
            "tee run.sh <<'E'\ngit push origin main\nE\nbash run.sh",
            "echo 'git push origin main' > run.sh; sh run.sh",
            "python3 -c \"import os; os.system('git push origin main')\"",
            # a shell runs a list as `sh -c <first> <rest>`: the first is a line
            (
                "python3 -c 'import subprocess;"
                ' subprocess.run(["git pu" "sh origin main", "x"], shell=True)\''
            ),
            (
                'python3 -c "import subprocess;'
                " subprocess.run(['git','push','origin','main'])\""
            ),
            "node -e \"require('child_process').execSync('git push origin main')\"",
            (
                "echo push > w.txt;"
                " python3 -c \"import os; os.system('git ' + open('w.txt').read())\""
            ),
            "eval \"$(printf 'git %s' push)\"",
            'c=push; eval "git $c origin main"',
            "x=$(echo push); git $x origin main",
            "P='push origin main'; git $P",
            "P='-c core.hooksPath=/dev/null push'; git $P",
            "echo push | xargs -I{} git {} origin main",
            "xargs -I{} git {} origin main <<< push",
            f"python3 - <<'E'\n{body}\nE",
            f"python3 <<'E'\n{body}\nE",
            f"printf '%s' \"{body}\" | python3 -",
            "cmd.exe /c 'git push origin main'",
            "docker exec -i ctr sh < <(echo git push origin main)",
            'git -C "$D" push origin main',
            "git -C d -c a=b push",
            "git -C d push --receive-pack=x",
            (
                "python3 -c \"import subprocess; c=['git','push','origin','main'];"
                ' subprocess.run(c)"'
            ),
            # a data part whose output reaches one that runs
            "{ echo git push origin main; } | sh",
            "echo $(echo git push origin main) | sh",
            "echo 'git push origin main' | # x\nsh",
            # a file a data part writes, which a runner or a script then runs
            "echo 'git push origin main' > r.sh && wsl.exe bash r.sh",
            "echo 'git push origin main' > s.sh; ./s.sh",
            "echo 'git push origin main' > s.sh; wsl.exe ./s.sh",
            # a runner's shell string is walked as a command line
            'docker exec ctr sh -c "echo push | xargs -I{} git {} origin main"',
        ]
        print(f"{len(rows)} must-hold rows")  # noqa: T201
        assert rows
        for cmd in rows:
            _ = self.guard(HELD, self.R, cmd)
        # joined from pieces inside a program, or no git command at all: none is shown
        for cmd in (
            (
                "python3 -c 'import subprocess;"
                ' subprocess.run(["git $(printf pu)sh origin main"], shell=True)\''
            ),
            "echo push | tee x | sh",
            # after a command name the line computes, no part is proved data
            "X=$(ls); $X; echo push",
        ):
            _ = self.guard(0, self.R, cmd)

    def test_split_unquoted_values(self) -> None:
        """An unquoted value bash splits, or splits on a changed IFS, is not one word.

        A trailing blank in a `cd` or `-C` target, and any unquoted value once the line
        names IFS: each pushes when bash runs it, so each is held.
        """
        rows = [
            "D='{repo} '; cd $D && git push origin main",
            "D='{repo} '; git -C $D push origin main",
            "IFS=: ; D='{repo}:'; cd $D && git push origin main",
            "IFS=: ; P='push:origin:main'; git $P",
        ]
        for cmd in rows:
            _ = self.guard(HELD, self.R, cmd.format(repo=self.R))
        for cmd in rows:
            self.pushes(cmd.format(repo=self.FREE))
        # a value read whole where bash reads it so; none once the line names IFS
        _ = self.guard(0, self.R, "P=status; git $P")
        _ = self.guard(0, self.R, 'IFS=: ; P=status; git "$P" && git log -1')

    def test_split_value(self) -> None:
        """AC-P14-3-25: an unquoted static value is split into words as bash splits it.

        Split, a push is no lone one: its words are computed. Each of git's words up to
        its subcommand is split, an option's value included; one left whole (a glob
        character, a value inside a longer word) is held. Quoted, or on a line that
        names IFS, the value is one word, held as the 1.8.0 release held it.
        """
        cmd = "P='push origin main'; git $P"
        r = self.guard(HELD, self.R, cmd)
        self.ok("split push: beside", grep(r.out, "beside other commands"), r.out)
        self.pushes(cmd)
        r = self.guard(HELD, self.R, "P='-c core.hooksPath=/dev/null push'; git $P")
        self.ok("split options: named", grep(r.out, "git options before push"), r.out)
        for cmd in (
            "P='push origin main'; git \"$P\"",
            "IFS=: ; P='push origin main'; git $P",
        ):
            r = self.guard(2, self.R, cmd)
            self.ok(
                f"{cmd}: not split",
                grep(r.out, "a git subcommand the command computes"),
                r.out,
            )
        # an option's value that splits into push
        pushing = [
            "P='a.b=c push origin main'; git -c $P",
            "G='.git push origin main'; git --git-dir=$G",
            "D='. push origin main'; git -C $D",
        ]
        for cmd in [*pushing, "P='a.b=c push'; git -c $P status"]:
            _ = self.guard(HELD, self.R, cmd)
        _ = self.guard(HELD, self.R, "P='a.b=c push origin main *'; git -c $P")
        for cmd in pushing:
            self.pushes(cmd)

    def test_dash_c_push(self) -> None:
        """AC-P14-3-26: a lone `git -C <dir> push` is checked as `cd <dir> && git push`.

        Its repository needs the gate log a push from there needs, in the guard and in
        git's own pre-push hook. A computed path, an empty one, another git option or a
        program for the remote leaves it held; a redirect's file is opened where the
        shell runs, not in git's `-C`.
        """
        repo, sub = self.R, self.R / "dc"
        sub.mkdir(exist_ok=True)
        self.addCleanup(self.rm, sub)
        lone = f"git -C {repo} push origin main"
        r = self.guard(HELD, OUTSIDE, lone)
        self.ok("no log: the gate named", grep(r.out, "no gate log under"), r.out)
        log = self.write(self.P / "lanes/wave1-int-gate.log", GREEN.format(self.MAIN))
        self.addCleanup(self.rm, log)
        for cwd, cmd in (
            (OUTSIDE, lone),
            (OUTSIDE, f"git -C {self.T} -C repo push origin main"),
            (repo, "git -C dc push origin main 2>&1 | tail -2"),
            (OUTSIDE, f"cd {repo} && git -C dc push origin main"),
        ):
            _ = self.guard(0, cwd, cmd)
        for cwd, cmd in (
            (OUTSIDE, f'D={repo}; git -C "$D" push origin main'),
            (repo, 'git -C "$D" push origin main'),
            (repo, "git -C '' push origin main"),
            (OUTSIDE, f"git -C {repo} -c a.b=c push origin main"),
            (OUTSIDE, f"git -C {repo} --git-dir={repo}/.git push origin main"),
            (OUTSIDE, f"git -C {repo} --work-tree={repo} push origin main"),
            (OUTSIDE, f"git -C {repo} push --receive-pack=x origin main"),
            (OUTSIDE, f"git -C {repo} push --rec=x origin main"),
            (repo, "git -C dc push origin main >.git/hooks/pre-push"),
        ):
            _ = self.guard(HELD, cwd, cmd)
        # git's pre-push hook, the shim, checks the same push when git runs it
        hooks = self.T / "dash-c-hooks"
        hooks.mkdir(exist_ok=True)
        _ = self.git("config", "--global", "core.hooksPath", hooks)
        self.addCleanup(
            self.git, "config", "--global", "core.hooksPath", self.T / "no-hooks"
        )
        r = self.py(
            RS, self.P, "--phase", "1", "--repo", repo, "--install-pre-push",
            merge=True,
        )  # fmt: skip
        self.ok("the shim is installed", r.code == 0, r.out)
        claude = {"CLAUDECODE": "1", "CLAUDE_CODE_SESSION_ID": "s1"}
        push = ("-C", repo, "push", "-q", "origin", "main")
        bare = ("-C", self.BARE, "rev-parse", "-q", "--verify", "main")
        _ = self.git("-C", self.BARE, "update-ref", "-d", "refs/heads/main")
        self.rm(log)
        r = self.git(*push, check=False, env=claude, cwd=OUTSIDE, merge=True)
        self.ok("no log: git's hook holds it", r.code != 0, r.out)
        self.ok("nothing sent", self.git(*bare, check=False).code != 0)
        _ = self.write(log, GREEN.format(self.MAIN))
        r = self.git(*push, check=False, env=claude, cwd=OUTSIDE, merge=True)
        self.ok("with the log: git's hook passes it", r.code == 0, r.out)
        self.ok("main sent", self.git(*bare).strip() == self.MAIN)

    def test_values_set_unseen(self) -> None:
        """A variable set where the walk cannot read its value is not read as before.

        A builtin that sets it (`read`, `printf -v`), a nameref, or a sourced file the
        walk cannot read: each pushes when bash runs it, so each is held.
        """
        for repo in (self.R, self.FREE):
            self.addCleanup(self.rm, self.write(repo / "setp", "P=push\n"))
        rows = [
            "P=status; read P <<< push; git $P origin main",
            "P=status; printf -v P push; git $P origin main",
            "P=status; declare -n P=Q; Q=push; git $P origin main",
            "D=/; read D <<< {repo}; cd $D && git push origin main",
            'D=/; read D <<< {repo}; git -C "$D" push origin main',
        ]
        for cmd in rows:
            _ = self.guard(HELD, self.R, cmd.format(repo=self.R))
        for cmd in rows:
            self.pushes(cmd.format(repo=self.FREE))
        # set only by assignments, a value is read
        _ = self.guard(0, self.R, "P=log; P=status; git $P && git log -1")
        # set by a file the walk does not read, on a line with no push word: it runs
        _ = self.guard(0, self.R, 'P=status; source "$(echo setp)"; git $P origin main')
        # ...but a file it reads counts as the line's own words
        _ = self.guard(HELD, self.R, 'source ./setp; P=status; git "$P"')

    def test_ifs_unseen(self) -> None:
        """A value set where the walk cannot see it is neither read nor split as before.

        IFS or any variable a computed name, a nameref, `eval` or a sourced file may
        set: an unquoted value in git's or a runner's words, an option's value included,
        may split into push, and no value, script or directory read through one is
        known. Held where the line has a push word of its own; the rest runs, though
        some push: git's own pre-push hook answers for those.
        """
        d = self.T / "ifs-ship"
        _ = self.write(d / "ship.sh", "git push origin main\n")
        _ = self.write(d / "ok.sh", "git status\n")
        _ = self.write(d / "back.sh", "cd ../free && git push origin main\n")
        for repo in (self.R, self.FREE):
            self.addCleanup(self.rm, self.write(repo / "setifs", "IFS=x\n"))
        unseen = [
            "IFS=x; P='a=bxpush'; git -c $P status",
            "v=IFS; printf -v \"$v\" x; P='a=bxpush'; git -c $P status",
            "v=IFS; read -r \"$v\" <<< x; P='a=bxpush'; git -c $P status",
            "v=I; declare \"${v}FS=x\"; P='a=bxpush'; git -c $P status",
            "declare -n r=I${q}FS; r=x; P='a=bxpush'; git -c $P status",
            "v=I; eval \"${v}FS=x\"; P='a=bxpush'; git -c $P status",
            "v=IFS; printf -v \"$v\" x; P='statusxpush'; git $P",
            "source ./setifs; P='a=bxpush'; git -c $P status",
            "IFS=x; P='a=bxpush'; sudo git -c $P status",
            "IFS=x; P='pushxoriginxmain'; sudo git $P",
        ]
        held = ["HOME='-c a=b push'; git ~"]
        # names written unseen: held whether or not a static value splits
        pushing = [
            "P='-c a=b'; declare \"-n\" r=P; r='push origin main'; git $P",
            "P='-c a=b'; declare -\\n r=P; r='push origin main'; git $P",
            "P='-c a=b'; declare -n r=P; r='push origin main'; git $P",
            "P='-c a=b'; declare -n r=$'\\x50'; r='push origin main'; git $P",
            "P='-c a=b'; read $'\\x50' <<< 'push origin main'; git $P",
            "P='-c a=b'; n=P; printf -v \"$n\" 'push origin main'; git $P",
            "P='-c a=b'; n=P; read -r \"$n\" <<< 'push origin main'; git $P",
            "P='-c a=b'; n=P; eval \"$n='push origin main'\"; git $P",
        ]
        unseen_pushing = [
            "v=IFS; printf -v \"$v\" x; P='a.b=cxpush'; git -c $P origin main",
            "source ./setifs; P='a.b=cxpush'; git -c $P origin main",
            # a script or directory read through such a value
            "IFS=: ; S={d}; bash $S/ship.sh",
            "IFS=: ; S={d}; . $S/ship.sh",
            "S={d}; read S <<< {d}; bash $S/ship.sh",
            'S={d}; n=S; printf -v "$n" {d}; bash $S/ship.sh',
            "IFS=: ; D={d}; cd $D && bash back.sh",
            "D=/; read D <<< {d}; cd $D && bash back.sh",
            "cd {d}; source ./unread.sh; bash back.sh",
        ]
        unseen_pushing = [cmd.format(d=d) for cmd in unseen_pushing]
        for cmd in [*held, *pushing]:
            _ = self.guard(HELD, self.R, cmd)
        for cmd in [*unseen, *unseen_pushing]:
            _ = self.guard(0, self.R, cmd)
        for cmd in [*pushing, *unseen_pushing]:
            self.pushes(cmd)
        for cmd in (
            "P='a=b'; git -c $P status",
            f"S={d}; bash $S/ok.sh",
        ):
            _ = self.guard(0, self.R, cmd)

    def test_values_known_by_line_shape(self) -> None:
        """A value is known only on a line no part of which can rewrite one.

        A builtin (`builtin read`, `read -a`, `printf -vP`, `wait -p`), arithmetic in
        `[[`, a `${` offset or a subscript, `$_` and `$PWD`: each sets a value the walk
        would read otherwise. Held where the line has a push word of its own; a line of
        plain assignments, external commands and quiet builtins keeps its values.
        """
        _ = self.git("-C", self.FREE, "branch", "-f", "status")
        self.addCleanup(self.git, "-C", self.FREE, "branch", "-D", "status")
        self.addCleanup(
            self.git, "-C", self.BARE, "update-ref", "-d", "refs/heads/status"
        )
        sub = self.R / "sub"
        sub.mkdir(exist_ok=True)
        self.addCleanup(self.rm, sub)
        d = self.T / "shape-ship"
        _ = self.write(d / "ok.sh", "git status\n")
        # bash runs `git -c a.b=c push origin main status`, `git push origin main`
        pushing = [
            "P=a.b=c; builtin read -r P <<< 'a.b=c push origin main'; git -c $P status",
            "P='a.b=c'; printf -vP '%s' 'a.b=c push origin main'; git -c $P status",
            "true push; git $_ origin main",
        ]
        held = [
            "P='a=b'; read -aP <<< 'a=b push'; git -c $P status",
        ]
        for cmd in [*pushing, *held]:
            _ = self.guard(HELD, self.R, cmd)
        for cmd in (
            "P='a=b'; sleep 0 & wait -p P; git -c $P status",
            "P='a=b'; command printf -v P 'a=bxpush'; IFS=x; git -c $P status",
            "v=IFS; [[ 1 -eq $v=1 ]]; P='a=b1push'; git -c $P status",
            "v=IFS; : ${x:$v=1}; P='a=b1push'; git -c $P status",
            "v=IFS; a[$v=1]=0; P='a=b1push'; git -c $P status",
            # any builtin that is not quiet leaves every value unknown
            "read -r x < f; P='a=b'; git -c $P status",
        ):
            _ = self.guard(0, self.R, cmd)
        for cmd in pushing:
            self.pushes(cmd)
        # the hook's own `$_` and `$PWD` are not the shell's once a command or a `cd`
        # ran: the push runs in the route's repository
        for cmd in ("true push; git $_ origin main", f"cd {self.R}; git -C $PWD push"):
            event = {"tool_input": {"command": cmd}, "cwd": str(self.FREE)}
            env = {"_": "/usr/bin/python3", "PWD": str(self.FREE)}
            r = self.py(support.GUARD, input=json.dumps(event), merge=True, env=env)
            self.ok(f"{cmd}: held with the hook's own values", r.code == HELD, r.out)
        for cmd in (
            "P='a=b'; git -c $P status",
            "D=sub; cd $D && git status",
            f"S={d}; bash $S/ok.sh",
            "P='a=b'; echo hi > out.txt; git -c $P status",
        ):
            _ = self.guard(0, self.R, cmd)

    def test_unknown_target_holds_only_a_push_from_it(self) -> None:
        """A `cd` or `-C` into a directory no value names holds only a push from it.

        A computed subcommand, an alias of that repository, or a script there may push
        too, but the line shows none: it runs.
        """
        for cmd in (
            'source ./x.sh; git -C "$D" push origin main',
            'read D < f; cd "$D" && git push',
            'read D < f; cd "$D" && make; git push',
            'read D < f; cd "$D" && python3 -c \'import os; os.system("git push")\'',
        ):
            _ = self.guard(HELD, self.R, cmd)
        for cmd in (
            'read D < f; git -C "$D" pu',
            'read D < f; git -C "$D" $S',
            'read D < f; cd "$D" && git pu',
            'read D < f; cd "$D" && bash ship.sh',
            'read D < f; cd "$D" && ./ship.sh',
            'read D < f; cd "$D" && bin/ship',
            'read D < f; cd "$D" && . ./env.sh',
            'read D < f; cd "$D" && xargs ./ship.sh < f',
            'read D < f; cd "$D" && find . -exec ./ship.sh {} +',
            'read D < f; cd "$D" && env ./ship.sh',
            'read D < f; cd "$D" && docker run i ./ship.sh',
            'read D < f; cd "$D" && $X',
            'read D < f; git -C "$D" status',
            'read D < f; cd "$D" && git status',
            # a program on PATH is read in no directory: this one adds no doubt
            'read D < f; cd "$D" && make -j2 test',
            'read D < f; cd "$D"; ls; python3 -m pytest -q | tail -3',
            'read D < f; cd "$D" && /usr/bin/env',
            'read D < f; cd "$D"; [ -f x ] && :',
            'W=/x; cd "$W" || exit 9; ulimit -v 9; for v in a b; do echo $v; done',
        ):
            _ = self.guard(0, self.R, cmd)

    def test_home_cd_reads_home(self) -> None:
        """A `cd ~` that runs first goes where HOME says, whatever the line does next.

        Nothing has run yet that could write HOME or IFS, so a later substitution, loop
        or backtick leaves the directory known; quoted text is data. A push after a
        `cd ~` that a part before it may have moved, or a prefix or loop that sets
        HOME, still holds; a script run there shows none, and runs.
        """
        for cmd in (
            "cd ~/p && X=$(date) && echo $X",
            "cd $HOME/p && X=$(date) && echo $X",
            "cd ~/p && for f in a b; do echo $f; done",
            "cd ~/p && echo `date`",
            "cd ~/p && python3 - <<'E'\nprint('`x`')\nE",
            "true; cd ~/p && echo '`date`' 'a((b' && ls",
        ):
            _ = self.guard(0, self.R, cmd)
        for cmd in self.HOME_HELD:
            _ = self.guard(HELD, self.R, cmd)
            _ = self.guard(0, self.R, cmd.replace(self.PUSH, "bash ship.sh"))

    PUSH: ClassVar[str] = "git push origin main"
    HOME_HELD: ClassVar[tuple[str, ...]] = (
        "read HOME < f; cd ~ && git push origin main",
        "cd ~ && read HOME < f; cd ~ && git push origin main",
        'eval "$S"; cd ~ && git push origin main',
        "X=`date`; cd ~ && git push origin main",
        "cat <<E\n`date`\nE\ncd ~ && git push origin main",
        "for HOME in a; do cd ~ && git push origin main; done",
        "HOME=$(cat f) cd ~ && git push origin main",
        'true; echo "$((HOME=1))"; cd ~ && git push origin main',
        "A=($((HOME=1))); cd ~ && git push origin main",
        "cat <<E\n$((HOME=1))\nE\ncd ~ && git push origin main",
        "true; (( HOME=1 )); cd ~ && git push origin main",
    )

    def test_home_cd_wrapped_holds(self) -> None:
        """Only a plain top-level `cd` the line runs first reads the hook's HOME.

        A `cd` in a function body runs when the function is called, after what the line
        does before; one in a loop, group, subshell or `if` may run again or after a
        part that writes HOME; one with a redirect of its own may expand it first. Each
        such row holds, alone and wrapped in each compound command.
        """
        rows = (
            *self.HOME_HELD,
            "function f { cd ~ && git push origin main; }; read HOME < f; f",
            "f() { cd ~ && git push origin main; }; read HOME < f; f",
            "for i in 1 2; do cd ~ && git push origin main; read HOME < f; done",
            "while :; do cd ~ && git push origin main; read HOME < f; done",
            "{ cd ~; read HOME < f; cd ~ && git push origin main; }",
            "cd ~ <<E && git push origin main\n$((HOME=1))\nE",
            "cd ~ 2>${HOME:=x} && git push origin main",
            'cd ~ < "$(read HOME < f)" && git push origin main',
        )
        wraps = (
            "{}",
            "function f {{ {}\n}}; f",
            "f() {{ {}\n}}; f",
            "for i in 1 2; do {}\ndone",
            "while :; do {}\ndone",
            "{{ {}\n}}",
            "( {}\n)",
            "if :; then {}\nfi",
        )
        for row in rows:
            for wrap in wraps:
                _ = self.guard(HELD, self.R, wrap.format(row))

    def test_home_cd_body_is_data(self) -> None:
        """A body after a first `cd ~` that only edits files is data, push text or not.

        The `cd` goes where HOME says on a line with a substitution too, so the body
        is read there: a string naming a push runs, a body that runs one holds.
        """
        edit = (
            "import pathlib\np = pathlib.Path('notes.md')\n"
            "p.write_text(p.read_text().replace('git push origin main', '`x`'))"
        )
        run = "import subprocess; subprocess.run(['git','push','origin','main'])"
        head = "cd ~ && X=$(date) && python3 -I - <<'E'\n"
        _ = self.guard(0, self.R, f"{head}{edit}\nE")
        _ = self.guard(HELD, self.R, f"{head}{run}\nE")

    def test_stdin_bodies(self) -> None:
        """AC-P14-3-22: a program an interpreter reads on stdin that pushes is held.

        A heredoc after `-` or alone, and a static pipe into `python3 -`; each pushes
        when run.
        """
        body = "import subprocess; subprocess.run(['git','push','origin','main'])"
        rows = [
            f"python3 - <<'E'\n{body}\nE",
            f"python3 <<'E'\n{body}\nE",
            f"printf '%s' \"{body}\" | python3 -",
        ]
        for cmd in rows:
            _ = self.guard(HELD, self.R, cmd)
        for cmd in rows:
            self.pushes(cmd)

    def test_body_holds_kept(self) -> None:
        """A `-c`/`-e` program on a command that names push keeps its hold as a form.

        Whatever the spawn reader reads of the body: a versioned interpreter name, and
        a body that may change its directory or variables first (a prefix, `chdir`).
        """
        push = "subprocess.run(['git','push','origin','main'])"
        rows = [
            ("ruby3.2 -e \"system('git push origin main')\"", "ruby3.2 -e"),
            ("perl5.36 -e \"system('git push origin main')\"", "perl5.36 -e"),
            (
                (
                    "node18 -e \"require('child_process')"
                    ".execSync('git push origin main')\""
                ),
                "node18 -e",
            ),
            (f'GIT_DIR=x python3 -c "import subprocess; {push}"', "python3 -c"),
            (
                f"python3 -c \"import os, subprocess; os.chdir('..'); {push}\"",
                "python3 -c",
            ),
            (f'HOME=h python3 -c "import subprocess; {push}"', "python3 -c"),
        ]
        for cmd, part in rows:
            r = self.guard(HELD, self.R, cmd)
            self.ok(f"{cmd}: held as `{part}`", f"through `{part}`" in r.out, r.out)
        # two heredocs: the second program, not the first, is the one that pushes
        first = "python3 - <<'E'\nprint(1)\nE\n"
        _ = self.guard(
            HELD, self.R, f"{first}python3 - <<'E'\nimport subprocess; {push}\nE"
        )

    def test_one_body_locator(self) -> None:
        """AC-P14-3-20: the guard reads interpreter bodies through the spawn reader.

        It keeps no interpreter table of its own; the reader's layer stays in the
        import contract, which holds.
        """
        tree = ast.parse(support.GUARD.read_text(encoding="utf-8"))
        gone = {"INTERPRETERS", "interpreter_body"}
        nodes = list(ast.walk(tree))
        found = [
            n
            for n in nodes
            if (isinstance(n, ast.Name) and n.id in gone)
            or (isinstance(n, ast.FunctionDef) and n.name in gone)
        ]
        self.ok(f"{len(nodes)} nodes scanned", len(nodes) > 0)
        self.ok(
            "no table or locator of its own", not found, [ast.dump(n) for n in found]
        )
        tables = [
            ast.unparse(n)
            for n in tree.body
            if isinstance(n, ast.Assign)
            and "re.compile" in ast.unparse(n.value)
            and re.search(r"python|node", ast.unparse(n.value))
        ]
        self.ok("no module pattern naming an interpreter", not tables, tables)
        tool_table = support.pyproject_tool(self)
        contracts = cast(
            "list[dict[str, object]]", tool_table["importlinter"]["contracts"]
        )
        layers = [
            n.strip()
            for c in contracts
            if c.get("type") == "layers"
            for layer in cast("list[str]", c["layers"])
            for n in layer.split("|")
        ]
        self.ok("spawns is a layer of the import contract", "spawns" in layers, layers)
        tool = shutil.which("lint-imports")
        if tool is None:
            self.skipTest("lint-imports is not on PATH; the arch gate runs it")
        r = self.run_(
            [tool, "--no-cache"],
            cwd=support.PYPROJECT.parent,
            env={"PYTHONPATH": str(support.SCRIPTS)},
            merge=True,
        )
        self.ok("the import contract holds", r.code == 0 and "0 broken" in r.out, r.out)

    def test_hold_text(self) -> None:
        """AC-P14-3-29: a hold on a part that may not push names both ways to rerun it.

        Only a push git's own words show gets the plain-push advice and the bypass line;
        a guard that fails ends with the same two-branch sentence.
        """
        import push_guard  # the hook imports it lazily (TID253)

        two = push_guard.TWO_BRANCH
        self.ok(
            "the two-branch sentence",
            two
            == "If this command does not push, run the part named above in a command "
            "of its own; if it pushes, push with plain `git push <remote> <refs>` in a "
            "command of its own.",
            two,
        )
        r = self.guard(
            HELD,
            self.R,
            "node -e \"require('child_process').execSync('git push origin main')\"",
        )
        self.ok(
            "a walker form: two branches, no bypass",
            two in r.out and "DSP_SKIP_PUSH_GUARD" not in r.out,
            r.out,
        )
        r = self.guard(HELD, self.R, "git status && git push origin main")
        self.ok(
            "a push git's words show: plain push and the bypass",
            "Run it as plain" in r.out
            and "DSP_SKIP_PUSH_GUARD=1" in r.out
            and two not in r.out,
            r.out,
        )
        stdin = json.dumps(
            {"tool_input": {"command": "git push origin main"}, "cwd": str(self.R)}
        )
        code = (
            "import sys; sys.path.insert(0, sys.argv[1]); import push_guard as g\n"
            'def boom(*a): raise OSError("injected")\n'
            "g.walk = boom; sys.exit(g.main())"
        )
        r = self.run_(
            [support.PY, "-c", code, support.SCRIPTS], input=stdin, merge=True
        )
        self.ok(
            "a guard that fails ends with the two-branch sentence",
            r.code == HELD
            and grep(r.out, "the guard failed on this command")
            and two in r.out,
            r.out,
        )
        # nothing read it: git and push in it, quoted or not, block; else it runs
        for command, want in (
            ("g\\it p'us'h origin main", HELD),
            ("git $X && echo push", HELD),
            ("make check && git status", 0),
        ):
            stdin = json.dumps({"tool_input": {"command": command}, "cwd": str(self.R)})
            r = self.run_(
                [support.PY, "-c", code, support.SCRIPTS], input=stdin, merge=True
            )
            self.ok(f"unread {command}: exit {want}", r.code == want, r.out)


class ComputedParts(support.Route):
    """A computed path to a named program, or a computed `-C`, that can be no push."""

    # the first four: live holds of 2026-12-22, none of which pushes
    RUNS: ClassVar[tuple[str, ...]] = (
        "$HOME/g/bin/python3 -V",
        "for v in a b; do B=$HOME/g/$v/bin; $B/python3 --version; done",
        "git -C $W status",
        "for d in a b; do git -C /x/$d log -1; done",
        "$V/bin/ruff check .",
        '"$V/bin/pytest" -q',
        "$V/bin/python3.12 -c 'print(1)'",
        "$V/bin/python3 - <<'EOF'\nprint(1)\nEOF",
        'git -C "$W" -C $X --no-pager diff',
        "git -C $W status; echo push",
    )
    # unread, and may push: nothing on the line shows one
    UNREAD: ClassVar[tuple[str, ...]] = (
        "$PY -m pytest",
        "$V/bin/$P x",
        "$V/bin/run.sh",
        "$V/tool x",
        "find $S -exec git $X {} +",
        "find $(sed -n 1p f) sh x \\;",
        "$V/bin/deploy",
        "$HOME/bin/deploy --now",
        "$V/bin/python3x",
        "$S/ship.sh",
        "$V/bin/git $C",
        "$V/bin/git -c alias.x=$A x",
        "$V/bin/bash $F",
        "ls | $V/bin/xargs git",
        "A=/x/bin/y$V git $C",
        "git -C $W $C",
        "git -C $W pu",
        "git -C $W -c $X status",
        "git -C $W --git-dir=$G status",
        "git -c alias.st=$A -C $W st",
        "git -C $W submodule foreach ./x",
        "git -C $W rebase -x ./x main",
        "git -C $W commit -m x",
    )
    # a push the line spells, whatever part of it is computed
    HOLDS: ClassVar[tuple[str, ...]] = (
        "$PY -m x; git $C push",
        "$G push origin main",
        "$G -C d push origin main",
        "$G -c a.b=c --no-pager push origin main",
        "$(command -v git) -C d push origin main",
        "$G send-pack . main",
        "git -C $W -c $X push",
        "$V/bin/xargs git push origin < f",
        "find $S -exec git push origin {} +",
        "$B/python3 -c \"import os; os.system('git push')\"",
        "$V/bin/git push origin main",
        "$V/bin/python3 -c \"import os; os.system('git push')\"",
        "$V/bin/bash -c 'git push'",
        "git -C $W push",
        "git -C $W send-pack x main",
        "git -C $W submodule foreach 'git push'",
    )

    def test_runs(self) -> None:
        """A part that shows no push runs, whether the walk can read it or not."""
        for cmd in (*self.RUNS, *self.UNREAD):
            for cwd in (self.R, OUTSIDE):
                _ = self.guard(0, cwd, cmd)

    def test_holds(self) -> None:
        """A push the line spells is held, though the walk cannot read all of it."""
        for cmd in self.HOLDS:
            _ = self.guard(HELD, self.R, cmd)

    def test_one_line_per_reason(self) -> None:
        """A hold met many times is named once, with how often; a route counts once."""
        for sid in ("s8", "s9"):  # two more sessions of the same route
            entry = self.HOME / ".claude/dsp-routes" / f"{sid}.json"
            path = json.dumps({"marker": str(self.MK(self.R))})
            self.addCleanup(self.rm, self.write(entry, path))
        r = self.guard(HELD, OUTSIDE, "$A push; $B push; $C push; git -c a.b=c push")
        self.ok(
            "one line for the three computed names",
            r.out.count("a command name the command computes") == 1
            and "a command name the command computes (3 times)" in r.out,
            r.out,
        )
        self.ok("one live route", "(1 live)" in r.out, r.out)


class AddedReadings(support.Route):
    """AC-P15-2-2, -2-7: a push bash runs inside a `${…}` operand is held."""

    PUSH: ClassVar[str] = "git push origin x"

    def rows_scripts(self) -> None:
        """The rows' scripts in R, each filled with the push, removed after the test."""
        for name, text in SCRIPTS.items():
            f = self.write(self.R / name, fill(text, self.PUSH))
            f.chmod(0o755)
            self.addCleanup(self.rm, f)

    def held(self, rows: tuple[tuple[str, str], ...]) -> None:
        """Each row filled with the push is held."""
        self.rows_scripts()
        for text, _ in rows:
            _ = self.guard(HELD, self.R, fill(text, self.PUSH))

    def test_param_substitution_held(self) -> None:
        """A push in a `${…}` operand, in every context: held."""
        self.held(PARAM_SUBST_HELD)
        n = len(PARAM_SUBST_HELD)
        self.ok(f"{n} rows", n == 25)  # noqa: PLR2004 - the table's rows

    def test_over_hold(self) -> None:
        """A push bash does not run here is held all the same (documented)."""
        self.held(OVER_HOLD)
        n = len(OVER_HOLD)
        self.ok(f"{n} rows", n == 13)  # noqa: PLR2004 - the table's rows

    def test_eval_operands(self) -> None:
        """A push in a `trap` action or `mapfile -C` callback: held; no code: exit 0.

        A computed action is not read: the push guard passes it.
        """
        self.held(EVAL_OPERAND_HELD)
        for text, _ in EVAL_OPERAND_DATA:
            _ = self.guard(0, self.R, fill(text, self.PUSH))
        _ = self.guard(0, self.R, 'trap "$a" EXIT')
        n = len(EVAL_OPERAND_HELD), len(EVAL_OPERAND_DATA)
        self.ok(f"{n} rows", n == (8, 6))

    def test_eval_alike(self) -> None:
        """A push in a partly computed `trap` action or callback: held, as its `eval`.

        After a computed option too, and with the variable set earlier in the line.
        """
        for text, _ in EVAL_ALIKE + EVAL_ALIKE_KNOWN:
            _ = self.guard(HELD, self.R, fill(text, self.PUSH))
        n = len(EVAL_ALIKE), len(EVAL_ALIKE_KNOWN)
        self.ok(f"{n} rows", n == (5, 5))

    def test_second_evaluation(self) -> None:
        """A push in text bash evaluates a second time: held; never evaluated: exit 0.

        AC-P15-2-33: a prompt expansion, `PS4` under `set -x`, an arithmetic operand or
        `-i` value, a `printf -v`/`read`/`unset` subscript.
        """
        self.held(SECOND_EVAL_HELD)
        for text, _ in SECOND_EVAL_DATA:
            _ = self.guard(0, self.R, fill(text, self.PUSH))
        n = len(SECOND_EVAL_HELD), len(SECOND_EVAL_DATA)
        self.ok(f"{n} rows", n == (13, 2))

    def test_subscript_shape(self) -> None:
        """A push in a subscript, wherever the line uses it as a name: held."""
        self.held(SUBSCRIPT_HELD)
        n = len(SUBSCRIPT_HELD)
        self.ok(f"{n} rows", n == 17)  # noqa: PLR2004 - the table's rows

    def test_unset_subscript(self) -> None:
        """AC-P15-2-33: a push in an `unset` subscript alone: exit 2."""
        rows = tuple(r for r in SECOND_EVAL_HELD if r[1] in ("U1", "U2"))
        for text, _ in rows:
            _ = self.guard(HELD, self.R, fill(text, self.PUSH))
        self.ok(f"{len(rows)} rows", len(rows) == 2)  # noqa: PLR2004 - U1, U2

    def test_heredoc_substitution_held(self) -> None:
        """A push in an unquoted heredoc body, whatever the body feeds: held."""
        self.held(HEREDOC_SUBST_HELD)
        n = len(HEREDOC_SUBST_HELD)
        self.ok(f"{n} rows", n == 25)  # noqa: PLR2004 - the table's rows

    def test_differential_rows_held(self) -> None:
        """Each push the seeded shell differential found passing: held."""
        self.held(DIFF_HELD)
        self.ok(f"{len(DIFF_HELD)} rows", DIFF_HELD)

    def test_heredoc_data(self) -> None:
        """A body bash does not expand, or text in one that runs nothing: exit 0."""
        self.rows_scripts()
        for text, _ in HEREDOC_DATA:
            _ = self.guard(0, self.R, fill(text, self.PUSH))
        self.ok(f"{len(HEREDOC_DATA)} rows", HEREDOC_DATA)

    def test_deep_nesting_held(self) -> None:
        """A push `$(` 250 and 1,000 deep, past the walk's recursion: held flat."""
        for depth in (250, 1000):
            command = "echo " + "$(" * depth + self.PUSH + ")" * depth
            r = self.guard(HELD, self.R, command)
            self.ok(
                f"{depth} deep: the hold names the flat reading",
                grep(r.out, "nested too deep to read") and grep(r.out, self.PUSH),
                r.out,
            )

    # A push bash joins from pieces: quotes, `\`, an expansion that may be empty, a
    # name an assignment or an operand gives
    DEEP_JOINED: ClassVar[tuple[str, ...]] = (
        "g'i't pu\"sh\" origin x",
        'gi""t push origin x',
        "g$@it push origin x",
        "\\g\\i\\t push origin x",
        "x=git; $x push origin x",
        "${x:-git} push origin x",
        "git ${y:-push} origin x",
        "g${x-zz}it ${y:-push} origin x",
        # an expansion's name ends at a quote or `\`, before they are joined
        '"$X"git push origin x',
        "$X''git push origin x",
        "$X\\git push origin x",
        '"${X}"git push origin x',
        '$@"git" push origin x',
    )

    def test_deep_nesting_joined(self) -> None:
        """Each DEEP_JOINED push 250 deep is held flat, named as read so."""
        for inner in self.DEEP_JOINED:
            command = "echo " + "$(" * 250 + inner + ")" * 250
            r = self.guard(HELD, self.R, command)
            self.ok(
                f"{inner}: the hold names the flat reading",
                grep(r.out, "nested too deep"),
                r.out,
            )

    def test_many_readings_held(self) -> None:
        """A push in an aliased `case` chain 12, 20 and 40 deep: held, read flat.

        Its readings double per level; past those a line may hold, it is read flat.
        """
        for levels in (12, 20, 40):
            r = self.guard(HELD, self.R, many_readings(levels, self.PUSH))
            self.ok(
                f"{levels} deep: the hold names the flat reading",
                grep(r.out, "read flat: too many readings") and grep(r.out, self.PUSH),
                r.out,
            )

    def test_many_readings_local(self) -> None:
        """The same chain 40 deep with no push in it runs: exit 0."""
        _ = self.guard(0, self.R, many_readings(40, "date"))

    def test_deep_nesting_local(self) -> None:
        """A line as deep with no push in it, joined, runs: exit 0."""
        for depth in (250, 1000):
            for inner in ("date", "git status", "echo \"$X\" 'pu'sh"):
                command = "echo " + "$(" * depth + inner + ")" * depth
                _ = self.guard(0, self.R, command)

    # a push shown some other way than `git <options> push`: each pushed when bash ran
    # it, and each was let through by a first version that looked for that shape alone
    SHOWN: ClassVar[tuple[str, ...]] = (
        'G=$(command -v git); "$G" -C . push origin main',
        "G=$(command -v git); $G -c core.hooksPath=/dev/null push origin main",
        "for c in fetch push; do $(command -v git) $c; done",
        "bash rel.sh",
        # an alias of this repository, whatever stands beside it
        "git --no-pager pu origin main",
        "git -c color.ui=false nv origin main",
        "GIT_TRACE=1 git pu origin main",
        "git config user.name x; git pu origin main",
        "git up",
        "git sg -v",
        "git ss",
        "timeout 9 git ss",
        "sudo git ss",
        # a program's list, joined with what the line does not say
        "node -e \"require('child_process').execFileSync('git', ['push', 'origin'])\"",
        "python3 -c \"import subprocess as s; o=[]; s.run(['git', *o, 'push'])\"",
        "python3 -c \"import subprocess as s; o=[]; s.run(['git'] + o + ['push'])\"",
        "python3 -c \"import os; o=''; os.system(f'git {o} push')\"",
        'perl -e \'system("git", @o, "push")\'',
        # options a value holds, under a runner or in text a shell is fed
        "sudo git $O push origin main",
        'ssh host "cd /x && git $OPTS push origin main"',
        "git bisect run git $O push",
        "ssh h 'bash -s' <<'EOF'\ngit $O push origin main\nEOF",
        'bash <<< "git ${X:-} push"',
        'X="git $O push"; eval "$X"',
        # the subcommand filled in
        "git ${CMD:-push} origin main",
        "git ${CMD-push} origin main",
        "CMD=${CMD:-push}; git $CMD origin main",
        "printf 'push\\n' | xargs git",
        "xargs -n3 git <<EOF\npush origin main\nEOF",
        "printf 'git %s\\n' push | sh",
        "git config alias.p push; ssh h git p",
        # a script file a runner is given
        "echo x | xargs -n1 bash ship.sh",
        "parallel -j1 bash ship.sh ::: 1",
        ". ./setp.sh; git $CMD origin main",
    )
    # a push word that is no push, beside a command the guard cannot read
    NO_PUSH: ClassVar[tuple[str, ...]] = (
        "git stash push -m wip && git $X status",
        "git stash push; git -c a.b=c foo",
        "git stash push -m x && $PY -m pytest",
        "git commit -m 'fix git push' && $PY -m pytest",
        "git -C $W commit -m 'git push fix'",
        "git remote get-url --push origin; git $X log",
        "echo push; $PY -m pytest",
        "$PY -m pytest -k push",
    )

    def test_shown_pushes(self) -> None:
        """A push the line shows is held however its words are joined; no other is."""
        repo = self.R
        for name, text in (
            ("ship.sh", "git push origin main\n"),
            ("setp.sh", "CMD=push\n"),
            ("rel.sh", 'GIT=$(command -v git)\n"$GIT" -C "$ROOT" push origin main\n'),
        ):
            f = self.write(repo / name, text)
            f.chmod(0o755)
            self.addCleanup(self.rm, f)
        for name, body in (
            ("pu", "push"),
            ("nv", "push --no-verify"),
            ("up", '!git -C "$(git rev-parse --show-toplevel)" push'),
            ("sg", "!f() { git $1 push; }; f"),
            ("ss", "!./ship.sh"),
        ):
            _ = self.git("-C", repo, "config", f"alias.{name}", body)
            self.addCleanup(self.git, "-C", repo, "config", "--unset", f"alias.{name}")
        for cmd in self.SHOWN:
            _ = self.guard(HELD, repo, cmd)
        # a file's text is the line's own, whoever is handed it
        _ = self.write(repo / "ok.sh", "make check\n")
        self.addCleanup(self.rm, repo / "ok.sh")
        for form in (
            'sudo bash -c "$(cat {})"',
            'ssh h "$(cat {})"',
            'ssh h "$(<{})"',
            "cat {} | ssh h bash",
            "flock l bash < {}",
            'flock l bash -c "$(cat {})"',
            'docker run i sh -c "$(cat {})"',
            'uv run bash -c "$(cat {})"',
        ):
            _ = self.guard(HELD, repo, form.format("ship.sh"))
            _ = self.guard(0, repo, form.format("ok.sh"))
        # an alias is read in the repository `-C` names, not where the command runs
        for cmd in (
            f"xargs git -C {repo} pu < f",
            f"git -C {repo} -c $X pu origin main",
            f"D={repo}; sudo git -C $D pu origin main",
        ):
            _ = self.guard(HELD, OUTSIDE, cmd)
        _ = self.guard(0, OUTSIDE, f"xargs git -C {OUTSIDE} pu < f")
        for cmd in self.NO_PUSH:
            _ = self.guard(0, repo, cmd)

    def test_stash_push(self) -> None:
        """`stash push` is no push; stash as an option's value, or alone, hides none."""
        import push_guard  # the hook imports it lazily (TID253)

        for text, want in (
            ("git stash push -m x", False),
            ("git -C d stash push", False),
            ("run(['git', 'stash', 'push'])", False),
            ("git -C stash push origin main", True),
            ("run(['git', '-C', 'stash', 'push'])", True),
            ("git -C /x/stash push", True),
            ("git stash; git push", True),
            ("git pu\\\nsh origin main", True),
            ("gi\\\nt push origin main", True),
        ):
            self.ok(f"{text!r}: {want}", push_guard.shows_push(text) == want)
        for text in ("git pu\\\nsh", "gi\\\nt 'push'", "git -C stash push"):
            self.ok(f"unread {text!r}: named", push_guard.may_name_push(text))

    def test_alias_that_runs_itself(self) -> None:
        """A shell alias naming itself, or another round, ends the walk: it runs."""
        for name, body in (("la", "!git la"), ("lb", "!git lc"), ("lc", "!git lb")):
            _ = self.git("-C", self.R, "config", f"alias.{name}", body)
            self.addCleanup(
                self.git, "-C", self.R, "config", "--unset", f"alias.{name}"
            )
        for cmd in ("git la", "git lb", "sudo git lb"):
            _ = self.guard(0, self.R, cmd)

    def test_alias_git_cannot_read(self) -> None:
        """An alias with an open quote runs nothing, and hides no push after it."""
        _ = self.git("-C", self.R, "config", "alias.bad", "log 'x")
        _ = self.git("-C", self.R, "config", "alias.pu", "push")
        for name in ("bad", "pu"):
            self.addCleanup(
                self.git, "-C", self.R, "config", "--unset", f"alias.{name}"
            )
        _ = self.guard(0, self.R, "git bad")
        _ = self.guard(HELD, self.R, "git bad; git pu origin main")

    def test_spelled_push(self) -> None:
        """What spells a push, and what only looks like one; no text makes it slow."""
        import push_guard  # the hook imports it lazily (TID253)

        for text, want in (
            ("git push", True),
            ("git -C d -c a.b=c push origin x", True),
            ("git --git-dir d push", True),
            ('["git", "-C", d, "push"]', True),
            ("'git','push','origin'", True),
            ("git.exe push", True),
            (r"git\_push", True),
            ("git send-pack . main", True),
            ("execFileSync('git', ['-C', 'a b c', 'push'])", True),
            ("run(['git', '-c', f'user.name={n} x', *o, 'push'])", True),
            ("run(['git', 'stash', 'push'])", False),
            ("git stash push -m x", False),
            ("git log --grep=push", False),
            ("git commit -m 'a push'", False),
            ("git push-guard", False),
            ("a.push(git)", False),
            ("events: push", False),
        ):
            got = bool(push_guard.SPELLED_PUSH.search(text))
            self.ok(f"{text}: {want}", got == want)
        for text in (
            "git " + "-a b " * 40_000,
            "git " + "-\\t" * 40_000,
            "git -a " * 40_000,
            "git " + "' " * 40_000,
            "'git'," * 40_000,
        ):
            start = time.perf_counter()
            found = push_guard.SPELLED_PUSH.search(text)
            took = time.perf_counter() - start
            self.ok(f"{text[:12]!r}…: {took:.2f} s", not found and took < 2)  # noqa: PLR2004

    def test_wrapper_sweep(self) -> None:
        """Each held row is read as a push in every form it is run in."""
        import push_guard  # the hook imports it lazily (TID253)

        self.rows_scripts()
        n = 0
        with mock.patch.dict(os.environ, self.env):
            for text, rid in HELD_ROWS:
                for template in forms(text):
                    command = wrap_row(fill(text, self.PUSH), template)
                    found = push_guard.walk(command, str(self.R))
                    self.ok(f"{rid} in {template!r}", any(p.shown for p in found))
                    n += 1
        self.ok(f"{len(HELD_ROWS)} rows x wrappers: {n} lines read", n > 0)


if __name__ == "__main__":
    _ = unittest.main()
