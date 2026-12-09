# SPDX-License-Identifier: MIT
"""The test sandbox itself: what every test's environment holds."""

import support


class SandboxEnv(support.Sandbox):
    """The environment each sandboxed run starts from."""

    def test_no_enclosing_repository(self) -> None:
        """AC-P14-4-35: git in the sandbox never finds a repository enclosing it."""
        ceiling = self.env.get("GIT_CEILING_DIRECTORIES")
        self.ok(
            "git stops at the sandbox's parent",
            ceiling == str(self.T.parent),
            ceiling,
        )
        got = self.run_(["git", "rev-parse", "--show-toplevel"], cwd=self.HOME)
        self.ok("no repository found from HOME", got.code != 0, got)
