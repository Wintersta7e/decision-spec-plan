# SPDX-License-Identifier: MIT
"""A push to a near host over http(s) skips only the gate proof.

Near is decided from the URLs git itself pushes to, every rewrite applied: each one
http(s) to loopback or the WSL host, with no proxy in the environment or git's config
and no curl resolve override. The review check still runs; every other push is held
exactly as before.
"""

import json
import os
import shutil
import time
from collections.abc import Mapping
from pathlib import Path
from typing import cast
from unittest import mock

from typing_extensions import override

import support
from dsp_route import common
from support import GUARD, RS, Result
from test_gate_rulings import context, ended, typed

GATE = "sha={} dirty=0\nok\nexit=0\n"

CLAUDE = {"CLAUDECODE": "1", "CLAUDE_CODE_SESSION_ID": "s1", "GIT_TERMINAL_PROMPT": "0"}
PROXIES = (
    "http_proxy",
    "HTTP_PROXY",
    "https_proxy",
    "HTTPS_PROXY",
    "all_proxy",
    "ALL_PROXY",
)
HELD = 2
NEAR = "near host ("
FAR = "http://far.example.net/"
LOOP = "http://127.0.0.1:9/"  # never contacted: each row is decided before a push
ZERO = "0" * 40
GATEWAY = "172.29.0.1"  # an injected WSL gateway, never read from this host

# a far-side row: what it is, the local config it sets (git config words), the
# environment it adds, the command, and the remote and URL git's own hook is handed
# (None: a command shape git's hook never sees)
Row = tuple[str, list[list[str]], dict[str, str], str, tuple[str, str] | None]


class NearPush(support.Route):
    """R's route with no repository hook, and bare repositories served over http."""

    @override
    @classmethod
    def setUpClass(cls) -> None:
        """Start the http server; no proxy variable reaches any run."""
        super().setUpClass()
        for name in PROXIES:
            _ = cls.env.pop(name, None)
        cls.SERVED: Path = cls.T / "served"
        cls.SERVED.mkdir()
        url, stop = support.git_http_server(cls.SERVED)
        cls.URL: str = url
        cls.addClassCleanup(stop)

    def bash(self, command: str, env: Mapping[str, str] | None = None) -> Result:
        """push_guard.py as the Bash hook on command from R, env added."""
        event = {"tool_input": {"command": command}, "cwd": str(self.R)}
        return self.py(GUARD, input=json.dumps(event), merge=True, env=env)

    def pre_push(
        self, name: str, url: str, env: Mapping[str, str] | None = None
    ) -> Result:
        """push_guard.py as git's pre-push hook in R, handed name and url."""
        line = f"refs/heads/main {self.MAIN} refs/heads/main {ZERO}\n"
        return self.py(
            GUARD,
            "--pre-push",
            name,
            url,
            input=line,
            cwd=self.R,
            merge=True,
            env={**CLAUDE, **(env or {})},
        )

    def bare(self, name: str) -> Path:
        """A bare repository served as <URL><name> that takes pushes."""
        path = self.SERVED / name
        _ = self.git("init", "-q", "--bare", "-b", "main", path)
        _ = self.git("-C", path, "config", "http.receivepack", "true")
        return path

    def test_near_push_passes(self) -> None:
        """AC-P14-3-27: a loopback http push needs no gate log, and still a review."""
        bare = self.bare("r.git")
        plain = f"{self.URL}r.git"
        url = plain.replace("http://", "http://u:pw@")
        line = f"push to {plain}: near host (loopback), not gated"
        r = self.bash(f"git push {url} main")
        self.ok(
            "Bash entry: exit 0, the near line, userinfo stripped",
            r.code == 0 and line in r.out and ":pw@" not in r.out,
            r.out,
        )
        r = self.pre_push("origin", "http://localhost:9/r.git")
        self.ok(
            "pre-push entry: localhost passes with the near line",
            r.code == 0 and "push to http://localhost:9/r.git: near host" in r.out,
            r.out,
        )
        # git's own hook, the shim, checks the real push
        hooks = self.T / "near-hooks"
        hooks.mkdir(exist_ok=True)
        _ = self.git("config", "--global", "core.hooksPath", hooks)
        self.addCleanup(
            self.git, "config", "--global", "core.hooksPath", self.T / "no-hooks"
        )
        r = self.py(
            RS, self.P, "--phase", "1", "--repo", self.R, "--install-pre-push",
            merge=True,
        )  # fmt: skip
        self.ok("the shim is installed", r.code == 0, r.out)
        push = ("-C", self.R, "push", "-q", url, "main")
        r = self.git(*push, check=False, env=CLAUDE, merge=True)
        self.ok(
            "a real push to loopback moves the ref, naming the near host",
            r.code == 0
            and self.rev(bare, "main") == self.MAIN
            and line in r.out
            and ":pw@" not in r.out,
            r.out,
        )

        def review_off(m: support.Marker) -> None:
            _ = cast("dict[str, object]", cast("object", m)).pop("review", None)

        self.addCleanup(self.edit_marker, review_off)
        r = self.activate_route("--review", "on")
        self.ok("--review on", r.code == 0, r.out)
        _ = self.git("-C", bare, "update-ref", "-d", "refs/heads/main")
        r = self.git(*push, check=False, env=CLAUDE, merge=True)
        self.ok(
            "with --review on and no verdict the near push is held for its review",
            r.code != 0
            and "no pre-push review" in r.out
            and self.git(
                "-C", bare, "rev-parse", "-q", "--verify", "main", check=False
            ).code
            != 0,
            r.out,
        )

    def far_rows(self) -> list[Row]:
        """The pushes that reach a far host, or one the guard cannot prove near."""
        lit = f"{LOOP}r.git"
        far = f"{FAR}r.git"
        glob = self.write(
            self.T / "far.gitconfig", f'[url "{FAR}"]\n\tinsteadOf = {LOOP}\n'
        )
        nr = ["remote", "add", "nr", lit]
        rows: list[Row] = [
            (
                "insteadOf in local config",
                [[f"url.{FAR}.insteadOf", LOOP]],
                {},
                f"git push {lit} main",
                (lit, far),
            ),
            (
                "insteadOf in a GIT_CONFIG_GLOBAL file",
                [],
                {"GIT_CONFIG_GLOBAL": str(glob)},
                f"git push {lit} main",
                (lit, far),
            ),
            (
                "insteadOf in GIT_CONFIG_COUNT",
                [],
                {
                    "GIT_CONFIG_COUNT": "1",
                    "GIT_CONFIG_KEY_0": f"url.{FAR}.insteadOf",
                    "GIT_CONFIG_VALUE_0": LOOP,
                },
                f"git push {lit} main",
                (lit, far),
            ),
            (
                "pushInsteadOf, a literal URL push",
                [[f"url.{FAR}.pushInsteadOf", LOOP]],
                {},
                f"git push {lit} main",
                (lit, far),
            ),
            (
                "pushInsteadOf, a named remote",
                [nr, [f"url.{FAR}.pushInsteadOf", LOOP]],
                {},
                "git push nr main",
                ("nr", far),
            ),
            (
                "a far pushurl",
                [nr, ["remote.nr.pushurl", far]],
                {},
                "git push nr main",
                ("nr", far),
            ),
            (
                "two pushurls, near and far",
                [
                    nr,
                    ["--add", "remote.nr.pushurl", lit],
                    ["--add", "remote.nr.pushurl", far],
                ],
                {},
                "git push nr main",
                ("nr", far),
            ),
            *(
                (
                    f"{v} set",
                    [],
                    {v: "http://far.example.net:3128"},
                    f"git push {lit} main",
                    (lit, lit),
                )
                for v in PROXIES
            ),
            (
                "http.<url>.proxy",
                [[f"http.{LOOP}.proxy", "http://far.example.net:3128"]],
                {},
                f"git push {lit} main",
                (lit, lit),
            ),
            (
                "remote.<n>.proxy",
                [nr, ["remote.nr.proxy", "http://far.example.net:3128"]],
                {},
                "git push nr main",
                ("nr", lit),
            ),
            (
                "remote.<n>.vcs, a remote helper",
                [nr, ["remote.nr.vcs", "x"]],
                {},
                "git push nr main",
                ("nr", lit),
            ),
            (
                "http.curloptResolve",
                [["http.curloptResolve", "127.0.0.1:9:192.0.2.1"]],
                {},
                f"git push {lit} main",
                (lit, lit),
            ),
        ]
        rows.extend(
            (url, [], {}, f"git push {url} main", (url, url))
            for url in (
                "http://127.0.0.1@far.example.net/r.git",
                "http://127.0.0.1.example.net/r.git",
                "http://2130706433/r.git",
                "ssh://127.0.0.1/r",
                f"file://{self.T}/served/r.git",
            )
        )
        rows += [
            (
                "beside another command",
                [],
                {},
                f"git status && git push {lit} main",
                None,
            ),
            ("--no-verify", [], {}, f"git push --no-verify {lit} main", None),
            ("--no-veri", [], {}, f"git push --no-veri {lit} main", None),
            ("a GIT_TRACE=1 prefix", [], {}, f"GIT_TRACE=1 git push {lit} main", None),
        ]
        return rows

    def test_near_push_keeps_review(self) -> None:
        """AC-P14-4-13: a near push skips the gate proof, never the review."""

        def review_off(m: support.Marker) -> None:
            _ = cast("dict[str, object]", cast("object", m)).pop("review", None)

        self.addCleanup(self.edit_marker, review_off)
        self.addCleanup(shutil.rmtree, self.P / "reviews", ignore_errors=True)
        r = self.activate_route("--review", "on")
        self.ok("--review on", r.code == 0, r.out)
        one = self.rev(self.R, "main~1")
        tracking = "refs/remotes/origin/main"
        _ = self.git("-C", self.R, "update-ref", tracking, one)
        self.addCleanup(self.git, "-C", self.R, "update-ref", "-d", tracking)
        r = self.pre_push("origin", "http://localhost:9/r.git")
        self.ok(
            "unreviewed: held for its review, no gate-log hold",
            r.code != 0 and "not reviewed:" in r.out and "a gate log" not in r.out,
            r.out,
        )
        verdict = f"reviewed={one} base={one} blocking=0\n"
        _ = self.write(self.P / "reviews/w2-verdict.md", verdict)
        stamp = f"delta={one}..{self.MAIN}\n"
        _ = self.write(self.P / "reviews/w2/fixreg-r1.md", stamp)
        r = self.pre_push("origin", "http://localhost:9/r.git")
        self.ok("reviewed and stamped: passes", r.code == 0, r.out)

    def test_near_far_side(self) -> None:
        """AC-P14-3-28: a far, rewritten, proxied or unread host keeps the gate hold."""
        config = self.R / ".git/config"
        before = config.read_bytes()
        for what, sets, env, command, pre in self.far_rows():
            try:
                for words in sets:
                    if words[0] == "remote":
                        _ = self.git("-C", self.R, *words)
                    else:
                        _ = self.git("-C", self.R, "config", *words)
                r = self.bash(command, env)
                self.ok(
                    f"Bash entry held  {what}  {command}",
                    r.code == HELD and NEAR not in r.out,
                    r.out[:600],
                )
                if pre is not None:
                    r = self.pre_push(*pre, env=env)
                    self.ok(
                        f"pre-push held  {what}  {pre}",
                        r.code == 1 and NEAR not in r.out,
                        r.out[:600],
                    )
            finally:
                _ = config.write_bytes(before)
        import push_guard

        url = f"http://{GATEWAY}/r.git"
        with mock.patch.object(common, "wsl_gateway", return_value=None):
            got = push_guard.near_push(str(self.R), None, [url], self.env)
        self.ok("a gateway literal with no WSL gateway is not near", got is None, got)
        with mock.patch.object(common, "wsl_gateway", return_value=GATEWAY):
            got = push_guard.near_push(str(self.R), None, [url], self.env)
        self.ok("the WSL gateway literal is near", got == (url, "WSL host"), got)
        got = push_guard.near_push(str(self.R), None, [], self.env)
        self.ok("no URL is not near", got is None, got)


SID = "7c1d2e3f-4a5b-4c6d-8e9f-0a1b2c3d4e5f"  # the lead session
ORIGIN = "https://example.net/o/r.git"
OTHER = "https://example.net/other/r.git"
REPO = "example.net/o/r"
GRANTED = "[push_guard] git push {args}: granted {ids}"
NO_GRANT = "[push_guard] git push {args}: no grant: ask the user first (execution.md)"
GRANT_WORDS = (": granted ", ": no grant: ")


class PushActions(support.Route):
    """A route on R, whose only remote is origin, with a grant to push feature."""

    @override
    @classmethod
    def setUpClass(cls) -> None:
        """R gets origin; main and feature each have a passing gate log."""
        super().setUpClass()
        _ = cls.git("-C", cls.R, "remote", "add", "origin", ORIGIN)
        cls.FEAT: str = cls.rev(cls.R, "feature")
        for name, sha in (("main", cls.MAIN), ("feature", cls.FEAT)):
            _ = cls.write(cls.P / f"lanes/{name}-gate.log", GATE.format(sha))

    def mk(self) -> dict[str, object]:
        """The route marker, as read from disk."""
        return cast("dict[str, object]", json.loads(self.MK(self.R).read_text()))

    def uses(self) -> list[str]:
        """The lines of the route's grant use log."""
        path = self.HOME / ".claude/dsp-routes" / f"{self.MK(self.R).stem}.grant-uses"
        return path.read_text().splitlines() if path.exists() else []

    def grant(self, scope: str, prompt: str) -> None:
        """A grant of scope recorded from prompt, the lead's own words."""
        path = self.HOME / ".claude/projects/p" / f"{SID}.jsonl"
        _ = self.write(path, f"{ended(-100)}\n{typed(-50, prompt)}\n")
        r = self.py(
            RS, self.P, "--phase", "1", "--repo", self.R, "--activate",
            "--grant", "outward", scope, "--quote", prompt,
            session=SID, merge=True,
        )  # fmt: skip
        self.ok(
            f"grant {scope} recorded", r.code == 0 and "grant recorded" in r.out, r.out
        )

    def no_grants(self) -> None:
        """The marker without grants, its run begun an hour ago."""
        m = self.mk()
        _ = m.pop("grants", None)
        m["run_at"] = time.time() - 3600
        _ = self.MK(self.R).write_text(json.dumps(m) + "\n")

    def test_push_actions(self) -> None:
        """AC-P14-3-30, AC-P14-2-10: a passing push names the grant for each ref."""
        self.no_grants()
        r = self.guard(0, self.R, "git push origin feature")
        self.ok("no grant in the marker: nothing printed", r.out == "", r.out)
        self.grant("push@feature", "you can push feature")
        self.addCleanup(self.no_grants)
        before = len(self.uses())
        r = self.bash("git push origin feature")
        want = GRANTED.format(args="origin feature", ids="G1")
        self.ok(
            "a covered push: granted G1", r.code == 0 and want in context(r.out), r.out
        )
        rows = [json.loads(x) for x in self.uses()[before:]]
        self.ok(
            "one use logged, naming G1 and the push",
            len(rows) == 1
            and rows[0]["grants"] == ["G1"]
            and rows[0]["action"] == ["push", REPO, "feature", None],
            rows,
        )
        r = self.bash("git push origin feature main")
        want = NO_GRANT.format(args="origin feature main")
        self.ok("one of two refs covered: no grant", want in context(r.out), r.out)
        r = self.bash("git push -d origin feature")
        self.ok(
            "a delete: no push_guard grant line",
            r.code == 0 and not any(w in r.out for w in GRANT_WORDS),
            r.out,
        )
        r = self.bash("git push http://127.0.0.1:9/r.git feature")
        self.ok(
            "a near push: the near line, no grant line",
            r.code == 0
            and "near host (loopback)" in r.out
            and not any(w in r.out for w in GRANT_WORDS),
            r.out,
        )
        r = self.bash("git status && git push origin feature")
        self.ok(
            "a held push: no grant line",
            r.code == HELD and not any(w in r.out for w in GRANT_WORDS),
            r.out,
        )
        new = self.git(
            "-C", self.R, "commit-tree", "HEAD^{tree}", "-p", "HEAD", "-m", "x"
        )
        r = self.bash(f"git push origin {new.strip()}:feature")
        self.ok(
            "a lone push held for its gate log: no grant line",
            r.code == HELD and not any(w in r.out for w in GRANT_WORDS),
            r.out,
        )
        self.ok("no use logged past the covered push", len(self.uses()) == before + 1)
        config = self.R / ".git/config"
        saved = config.read_bytes()
        self.addCleanup(config.write_bytes, saved)
        for url in (ORIGIN, OTHER):
            _ = self.git(
                "-C", self.R, "remote", "set-url", "--add", "--push", "origin", url
            )
        r = self.bash("git push origin feature")
        want = NO_GRANT.format(args="origin feature")
        self.ok(
            "two pushurls, a grant for one: no grant", want in context(r.out), r.out
        )
        import push_guard

        with mock.patch.dict(os.environ, self.env, clear=True):
            urls = common.push_urls(self.R, "origin", os.environ)
            p = push_guard.Push(str(self.R), args=["origin", "feature"], lone=True)
            got = push_guard.push_actions(str(self.R), p, urls)
        two = len([ORIGIN, OTHER])
        self.ok("two pushurls: two actions", len(got) == two and None not in got, got)

    def test_grant_line_installed_hook(self) -> None:
        """With git's pre-push hook installed, a lone push still names its grant."""
        hooks = self.T / "grant-hooks"
        hooks.mkdir(exist_ok=True)
        _ = self.git("config", "--global", "core.hooksPath", hooks)
        self.addCleanup(
            self.git, "config", "--global", "core.hooksPath", self.T / "no-hooks"
        )
        r = self.py(
            RS, self.P, "--phase", "1", "--repo", self.R, "--install-pre-push",
            merge=True,
        )  # fmt: skip
        self.ok("the shim is installed", r.code == 0, r.out)
        self.no_grants()
        self.grant("push@feature", "you can push feature")
        self.addCleanup(self.no_grants)
        before = len(self.uses())
        r = self.bash("git push origin feature")
        want = GRANTED.format(args="origin feature", ids="G1")
        self.ok(
            "a covered push under the hook: granted G1",
            r.code == 0 and want in context(r.out),
            r.out,
        )
        rows = [json.loads(x) for x in self.uses()[before:]]
        self.ok(
            "one use logged, naming G1",
            len(rows) == 1 and rows[0]["grants"] == ["G1"],
            rows,
        )

    def test_action_verbs(self) -> None:
        """Each push's verb and ref, as a grant names them."""
        import push_guard

        _ = self.git("-C", self.R, "tag", "v1", self.FEAT)
        self.addCleanup(self.git, "-C", self.R, "tag", "-d", "v1")
        rows: list[tuple[list[str], list[tuple[str, str | None] | None]]] = [
            (["origin", "feature"], [("push", "feature")]),
            (["origin", "HEAD"], [("push", "main")]),
            (["origin", "feature:refs/heads/x"], [("push", "x")]),
            (["origin", "+feature"], [("force-push", "feature")]),
            (["-f", "origin", "feature"], [("force-push", "feature")]),
            (
                ["--force-with-lease=feature", "origin", "feature"],
                [("force-push", "feature")],
            ),
            (["-qf", "origin", "feature"], [("force-push", "feature")]),
            (["origin", "v1"], [("tag-push", "v1")]),
            (["origin", "tag", "v1"], [("tag-push", "v1")]),
            (["origin", "feature:refs/tags/t2"], [("tag-push", "t2")]),
            (["-o", "ci.skip", "origin", "feature"], [("push", "feature")]),
            (["origin"], [None]),
            (["origin", ":"], [None]),
            (["origin", "refs/heads/*:refs/heads/*"], [None]),
            (["--all", "origin"], [None]),
            (["--tags", "origin", "feature"], [None]),
            (["--follow-tags", "origin", "feature"], [None]),
            (["--recurse-submodules=on-demand", "origin", "feature"], [None]),
            (["--repo=x", "origin", "feature"], [None]),
            (["-d", "origin", "feature"], []),
            (["--delete", "origin", "feature"], []),
            (["--prune", "origin", "feature"], []),
            (["origin", ":feature"], []),
            (["origin", "main", ":feature"], []),
            (["-n", "origin", "feature"], []),
            (["--dry-run", "origin", "feature"], []),
        ]
        with mock.patch.dict(os.environ, self.env, clear=True):
            for args, want in rows:
                p = push_guard.Push(str(self.R), args=args, lone=True)
                got = push_guard.push_actions(str(self.R), p, [ORIGIN])
                flat = [a and (a.verb, a.ref) for a in got]
                self.ok(f"git push {' '.join(args)}", flat == want, got)
                self.ok(
                    f"{args}: every action on {REPO}",
                    all(a is None or a.repo == REPO for a in got),
                    got,
                )
            p = push_guard.Push(str(self.R), args=["origin", "feature"], lone=True)
            got = push_guard.push_actions(str(self.R), p, None)
            self.ok("URLs not known: [None]", got == [None], got)
            got = push_guard.push_actions(str(self.R), p, ["../local.git"])
            self.ok("a local path: [None]", got == [None], got)

    def bash(self, command: str) -> Result:
        """push_guard.py as the Bash hook on command from R."""
        event = {"tool_input": {"command": command}, "cwd": str(self.R)}
        return self.py(GUARD, input=json.dumps(event), merge=True)
