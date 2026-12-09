# SPDX-License-Identifier: MIT
"""A push to a near host over http(s) skips only the gate proof.

Near is decided from the URLs git itself pushes to, every rewrite applied: each one
http(s) to loopback or the WSL host, with no proxy in the environment or git's config
and no curl resolve override. The review check still runs; every other push is held
exactly as before.
"""

import json
from collections.abc import Mapping
from pathlib import Path
from typing import cast
from unittest import mock

from typing_extensions import override

import support
from dsp_route import common
from support import GUARD, RS, Result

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
