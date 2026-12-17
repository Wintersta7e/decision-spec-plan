# SPDX-License-Identifier: MIT
"""`held_action`: the grant identity an outward hold names for its one outward part.

A grant covers a held line only when the line's action is exactly what the user named:
one verb of `grants.VERBS` on one canonical repository, with its ref or item. A line
with no readable identity, or with more than one outward part, names none and is asked
as before.
"""

import os
from pathlib import Path
from typing import ClassVar
from unittest import mock

from typing_extensions import override

import support
from dsp_route import commands, common
from dsp_route.commands import PROXY_VARS

FORGE = "https://forge.example.net/o/r.git"
REPO = "forge.example.net/o/r"
# the variables the forge CLIs read for a host or repository
FORGE_ENV = ("GH_HOST", "GH_REPO", "GITLAB_HOST", "GITLAB_URI")

Row = tuple[str, str, str | None, str | None]


def A(verb: str, repo: str, ref: str | None, item: str | None) -> Row:  # noqa: N802
    """Return an action's fields as grants.Action holds them."""
    return (verb, repo, ref, item)


# one row per verb-map cell: the line, the action it names in the repository
VERB_ROWS: list[tuple[str, Row]] = [
    ("gh pr create", A("mr-create", REPO, "feat-x", None)),
    ("gh pr create --head h -t x", A("mr-create", REPO, "h", None)),
    ("gh pr edit 5 -t x", A("mr-edit", REPO, None, "!5")),
    ("gh pr ready 5", A("mr-edit", REPO, None, "!5")),
    ("gh pr comment 5 -b x", A("mr-comment", REPO, None, "!5")),
    ("gh pr review 5 -b x", A("mr-comment", REPO, None, "!5")),
    ("gh pr review 5 --approve", A("mr-approve", REPO, None, "!5")),
    ("gh pr review 5 -a", A("mr-approve", REPO, None, "!5")),
    ("gh pr merge 5", A("mr-merge", REPO, None, "!5")),
    ("gh pr merge --squash", A("mr-merge", REPO, None, "@feat-x")),
    ("gh pr merge", A("mr-merge", REPO, None, "@feat-x")),
    ("gh pr merge feat-y", A("mr-merge", REPO, None, "@feat-y")),
    ("gh pr close 5", A("mr-close", REPO, None, "!5")),
    ("gh issue create -t x", A("issue-create", REPO, None, None)),
    ("gh issue edit 3 -t x", A("issue-edit", REPO, None, "#3")),
    ("gh issue comment 3 -b x", A("issue-comment", REPO, None, "#3")),
    ("gh issue close 3", A("issue-close", REPO, None, "#3")),
    # a CI run's workflow, run or job word is its item: no grant names one
    ("gh workflow run ci.yml --ref main", A("ci-run", REPO, "main", "ci.yml")),
    ("gh workflow run --ref main ci.yml", A("ci-run", REPO, "main", "ci.yml")),
    ("gh run rerun 77", A("ci-run", REPO, None, "77")),
    ("gh run rerun --job 5", A("ci-run", REPO, None, "5")),
    ("gh release create v2", A("release", REPO, "v2", None)),
    ("gh release upload v2 a.zip", A("release", REPO, "v2", None)),
    ("gh release edit v2 --draft=false", A("release", REPO, "v2", None)),
    ("glab mr create", A("mr-create", REPO, "feat-x", None)),
    ("glab mr create --source-branch s", A("mr-create", REPO, "s", None)),
    ("glab mr update 5", A("mr-edit", REPO, None, "!5")),
    ("glab mr note 5 -m x", A("mr-comment", REPO, None, "!5")),
    ("glab mr approve 5", A("mr-approve", REPO, None, "!5")),
    ("glab mr merge 5", A("mr-merge", REPO, None, "!5")),
    ("glab mr close 5", A("mr-close", REPO, None, "!5")),
    ("glab issue create -t x", A("issue-create", REPO, None, None)),
    ("glab issue update 3", A("issue-edit", REPO, None, "#3")),
    ("glab issue note 3 -m x", A("issue-comment", REPO, None, "#3")),
    ("glab issue close 3", A("issue-close", REPO, None, "#3")),
    ("glab ci run", A("ci-run", REPO, None, None)),
    ("glab ci run -b main", A("ci-run", REPO, "main", None)),
    ("glab ci run --mr", A("ci-run", REPO, None, None)),
    ("glab ci retry 9", A("ci-run", REPO, None, "9")),
    ("glab ci retry -p 3 build", A("ci-run", REPO, None, "3")),
    ("glab ci trigger deploy", A("ci-run", REPO, None, "deploy")),
    ("glab release create v2", A("release", REPO, "v2", None)),
    ("glab release upload v2 a.zip", A("release", REPO, "v2", None)),
    # the repository the line names
    (
        "gh -R ghe.example.net/o/r issue close 3",
        A("issue-close", "ghe.example.net/o/r", None, "#3"),
    ),
    (
        "GH_HOST=ghe.example.net gh -R o/r pr merge 1",
        A("mr-merge", "ghe.example.net/o/r", None, "!1"),
    ),
    (
        "GITLAB_HOST=https://h.example.net glab -R o/r mr merge 1",
        A("mr-merge", "h.example.net/o/r", None, "!1"),
    ),
    (
        "gh api repos/o/r/issues -f title=x",
        A("api-write", REPO, None, "repos/o/r/issues"),
    ),
    (
        "gh api -X DELETE /repos/o/r/labels/x",
        A("api-write", REPO, None, "repos/o/r/labels/x"),
    ),
    (
        "curl -X POST https://far.example.net:8443/a/b",
        A("http-write", "far.example.net:8443", None, "/a/b"),
    ),
    (
        "curl -d x HTTPS://Far.Example.net",
        A("http-write", "far.example.net", None, "/"),
    ),
    ("git push origin --delete old", A("delete-ref", REPO, "old", None)),
    ("git push origin :refs/heads/old", A("delete-ref", REPO, "old", None)),
    ("git push -d origin refs/tags/v1", A("delete-ref", REPO, "v1", None)),
]
# each does more than one act: each act is its own action, and needs a grant of its own
LIST_ROWS: list[tuple[str, list[Row]]] = [
    (
        "gh pr merge 5 --delete-branch",
        [A("mr-merge", REPO, None, "!5"), A("delete-ref", REPO, None, None)],
    ),
    (
        "gh pr merge 5 -sd",
        [A("mr-merge", REPO, None, "!5"), A("delete-ref", REPO, None, None)],
    ),
    (
        "gh pr create -t x && gh pr merge 1",
        [A("mr-create", REPO, "feat-x", None), A("mr-merge", REPO, None, "!1")],
    ),
    (
        "gh pr merge -d",
        [A("mr-merge", REPO, None, "@feat-x"), A("delete-ref", REPO, None, None)],
    ),
    (
        "gh pr close 5 -c x",
        [A("mr-close", REPO, None, "!5"), A("mr-comment", REPO, None, "!5")],
    ),
    (
        "gh issue close 3 --comment x",
        [A("issue-close", REPO, None, "#3"), A("issue-comment", REPO, None, "#3")],
    ),
]
# each is held and names no action
NONE_ROWS = [
    "gh pr merge $N",
    "python3 -c \"exec('x'); print('gh release create v1')\"",
    "npm publish",
    "gh repo create o/n",
    "gh -R o/r pr merge 1",  # no host: the CLI's default is not guessed
    "glab -R g/s/r mr merge 1",  # a group path or a host
    "gh pr merge --subject 5",  # 5 may be the option's value
    "gh pr merge 5 --admin",  # past the branch's protections: always asked
    # no grant verb names a reopen, a review asking changes or a comment delete
    "gh pr reopen 5",
    "gh issue reopen 3",
    "glab mr reopen 5",
    "glab issue reopen 3",
    "gh pr review 5 --request-changes -b x",
    "gh pr review 5 -rb x",
    "gh pr comment 5 --delete-last --yes",
    # glab may find a fork's request from a branch name, its own or a word
    "glab mr merge",
    "glab mr merge feat-y",
    "glab mr merge feat-y --remove-source-branch",
    # `R` in a short cluster names another repository
    "gh pr merge 5 -sR o/r",
    "glab mr merge 5 -yRo/r",
    # a second request word, or a comma list
    "glab mr close 5 6",
    "gh pr close 5 6",
    "glab mr close deps/x,7",
    "gh pr merge https://example.net/o/r/pull/5/files",  # no request URL
    "gh pr merge 'feat*'",  # a glob word
    "gh issue close",
    "gh release create",
    "gh workflow run ci.yml --ref $R",
    # a CI run given inputs, or one that picks its workflow, run or job as it runs
    "gh workflow run ci.yml -f env=prod",
    "gh workflow run ci.yml -Fenv=prod",
    "gh workflow run ci.yml --raw-field=env=prod",
    "gh workflow run ci.yml --json",
    "gh workflow run --ref main",
    "gh run rerun",
    "glab ci run --variables-env ENV:prod",
    "glab ci run --variables=ENV:prod",
    "glab ci run --variables-file ENV:f",
    "glab ci run -f vars.json",
    "glab ci run -wf vars.json",
    "glab ci run -i env:prod",
    "glab ci run --input env:prod -b main",
    "glab ci retry",
    "glab ci trigger -b main",
    "gh pr create --head $H",
    "gh api $E -f x=y",
    "gh --repo-ish pr merge 5",
    "cd ../other && gh pr merge 5",
    "timeout 60 gh pr merge 5",
    "GH_REPO=$R gh pr merge 5",
    "curl -L -X POST https://far.example.net/a",
    "curl --connect-to far.example.net:443:h.example.net:443 -d x https://far.example.net/",
    "curl -X POST 'https://far.example.net/{a,b}'",
    "curl -X POST ftp://far.example.net/a",
    "curl -X POST far.example.net/a",
    "curl -d x https://far.example.net/a https://far.example.net/b",
    "git push origin main :old",
    "git push origin --delete old new",
    "git push --prune origin",
    "git -C ../other push origin --delete old",
    "GIT_DIR=x git push origin --delete old",
    "git push -o ci.skip origin --delete old",
    "git push origin --delete $B",
    # the line sets git's or the CLI's environment: config other than the hook's
    "HOME=h git push origin --delete old",
    "export HOME=h; git push origin --delete old",
    "XDG_CONFIG_HOME=c gh pr merge 5",
    "env HOME=h gh pr merge 5",
    "read HOME <<< /x; git push origin --delete old",
    "printf -v HOME /x; git push origin --delete old",
    "for HOME in /x; do git push origin --delete old; done",
    "eval HOME=/x; git push origin --delete old",
    "unset GH_HOST; gh pr merge 3",
    "GITLAB_CONFIG_DIR=/x gh pr merge 3",
    # not one simple command
    "gh pr merge 3 &",
    "{ gh pr merge 3; }",
    "! gh pr merge 3",
    "gh pr merge 3 <<< $(cat n)",
    "curl -d @<(cat f) -X POST https://far.example.net/a",
    # another ref may go beside the deleted one
    "git push origin --delete old --tags",
    "git push --all origin --delete old",
    "git push --follow-tags origin --delete old",
    # the body goes to the proxy
    "HTTPS_PROXY=http://proxy.example.net:3128 curl -X POST https://far.example.net/a",
]


class HeldAction(support.Sandbox):
    """Each held line's action, read in a repository with one remote on `feat-x`."""

    repo: ClassVar[Path]
    two_remotes: ClassVar[Path]
    two_urls: ClassVar[Path]
    split: ClassVar[Path]
    resolved: ClassVar[Path]
    based: ClassVar[Path]

    @override
    @classmethod
    def setUpClass(cls) -> None:
        """Create the repository and the ones _cwd_repo reads differently.

        One with two remotes, one pushing to two URLs, one fetching from one repository
        and pushing to another, one whose remote the CLIs resolve to another repository,
        and one they resolve to the remote itself (`base`).
        """
        super().setUpClass()
        cls.repo = cls.init_repo(cls.T / "repo", branch="feat-x")
        _ = cls.git("-C", cls.repo, "remote", "add", "origin", FORGE)
        cls.two_remotes = cls.init_repo(cls.T / "two-remotes", branch="feat-x")
        _ = cls.git("-C", cls.two_remotes, "remote", "add", "origin", FORGE)
        _ = cls.git("-C", cls.two_remotes, "remote", "add", "fork", FORGE + "x")
        cls.two_urls = cls.init_repo(cls.T / "two-urls", branch="feat-x")
        _ = cls.git("-C", cls.two_urls, "remote", "add", "origin", FORGE)
        for url in (FORGE, "https://h.example.net/o/r.git"):
            _ = cls.git(
                "-C",
                cls.two_urls,
                "remote",
                "set-url",
                "--add",
                "--push",
                "origin",
                url,
            )
        cls.split = cls.init_repo(cls.T / "split", branch="feat-x")
        _ = cls.git("-C", cls.split, "remote", "add", "origin", FORGE)
        evil = "https://forge.example.net/evil/r.git"
        _ = cls.git("-C", cls.split, "remote", "set-url", "--push", "origin", evil)
        for name, value in (("resolved", "up/r"), ("based", "base")):
            repo = cls.init_repo(cls.T / name, branch="feat-x")
            _ = cls.git("-C", repo, "remote", "add", "origin", FORGE)
            for tool in ("gh", "glab"):
                key = f"remote.origin.{tool}-resolved"
                _ = cls.git("-C", repo, "config", key, value)
            setattr(cls, name, repo)

    @override
    def setUp(self) -> None:
        """Run git as the sandbox does, with no forge or proxy variable set."""
        saved = os.environ.copy()

        def restore() -> None:
            os.environ.clear()
            os.environ.update(saved)

        self.addCleanup(restore)
        os.environ.update(
            {
                "HOME": str(self.HOME),
                "XDG_CONFIG_HOME": str(self.HOME / ".config"),
                "GIT_CONFIG_GLOBAL": str(self.HOME / ".gitconfig"),
                "GIT_CONFIG_NOSYSTEM": "1",
            }
        )
        for name in (*FORGE_ENV, *PROXY_VARS):
            _ = os.environ.pop(name, None)

    def action(self, command: str, repo: Path) -> list[Row] | None:
        """Return the actions of command's hold in repo; it must be held as outward."""
        from dsp_route import outward  # the hook imports it lazily (TID253)

        held = outward.line_state(command, str(repo))
        assert held is not None, command
        assert held.state == "outward", held
        found = outward.held_actions(held, str(repo))
        actions = [a for _, a in found or [] if a is not None]
        if found is None or len(actions) != len(found):
            return None
        return [(a.verb, a.repo, a.ref, a.item) for a in actions]

    def test_verb_map(self) -> None:
        """AC-P14-3-14: each verb-map row names its verb, repository, ref and item."""
        for command, want in VERB_ROWS:
            with self.subTest(command):
                assert self.action(command, self.repo) == [want]
        for command, wants in LIST_ROWS:
            with self.subTest(command):
                assert self.action(command, self.repo) == wants
        print(f"{len(VERB_ROWS)} verb-map rows, {len(LIST_ROWS)} list rows")  # noqa: T201
        assert VERB_ROWS
        assert LIST_ROWS

    def test_none_rows(self) -> None:
        """AC-P14-3-14: a loose, computed, two-part or unmapped line names no action."""
        from dsp_route import outward  # the hook imports it lazily (TID253)

        for command in NONE_ROWS:
            with self.subTest(command):
                assert self.action(command, self.repo) is None
        loose = commands.text_commands("x gh pr merge 5")
        assert loose
        assert loose[0].loose
        action = outward._action  # noqa: SLF001  # pyright: ignore[reportPrivateUsage]
        assert action(loose[0], str(self.repo)) is None
        # the cwd repository is one remote with one push URL
        assert self.action("gh pr merge 5", self.two_remotes) is None
        assert self.action("git push origin --delete old", self.two_urls) is None
        assert self.action("gh pr merge 5", self.repo) is not None
        # gh acts on the fetch URL, a grant names the push URL: they must agree
        assert self.action("gh pr merge 3", self.split) is None
        assert self.action("git push origin --delete old", self.split) is not None
        # the CLI resolves the remote to another repository unless it says `base`
        assert self.action("gh pr merge 3", self.resolved) is None
        assert self.action("glab mr merge 3", self.resolved) is None
        merged = [("mr-merge", REPO, None, "!3")]
        assert self.action("gh pr merge 3", self.based) == merged
        assert self.action("glab mr merge 3", self.based) == merged
        # a lone command with the forge CLI's own variables still names its action
        line = "GH_HOST=h.example.net GH_REPO=o/r gh pr merge 3"
        want = [("mr-merge", "h.example.net/o/r", None, "!3")]
        assert self.action(line, self.repo) == want
        assert self.action("gh pr merge 3 2>&1", self.repo) == merged
        # a proxy in the hook's own environment takes the body too
        os.environ["HTTPS_PROXY"] = "http://proxy.example.net:3128"
        assert self.action("curl -X POST https://far.example.net/a", self.repo) is None
        _ = os.environ.pop("HTTPS_PROXY")
        # a git call past its deadline names none: the hold stays
        with common.git_deadline(-1):
            assert self.action("gh pr merge 5", self.repo) is None

    def test_mapped_verbs(self) -> None:
        """AC-P14-2-34: every verb the map yields is one of grants.VERBS."""
        from dsp_route import grants, outward  # the hook imports them lazily (TID253)

        mapped = {*outward.FORGE_VERBS.values(), "mr-approve"}
        mapped |= {"api-write", "http-write", "delete-ref"}
        print(f"{len(mapped)} mapped verbs")  # noqa: T201
        assert mapped
        assert mapped <= grants.VERBS, mapped - grants.VERBS

    def test_spawn_not_hidden(self) -> None:
        """Reading a line starts no process; a git that cannot start names no action."""
        from dsp_route import outward  # the hook imports it lazily (TID253)

        cwd = str(self.repo)
        with mock.patch("subprocess.Popen", side_effect=Spawned) as popen:
            held = outward.line_state("gh pr merge 5", cwd)
            assert held is not None
            assert held.line
            assert not popen.called
            try:
                got = outward.held_actions(held, cwd)
            except Spawned:
                got = None
            assert popen.called
        assert got is None or [a for _, a in got] == [None]
        assert self.action("gh pr merge 5", self.repo) is not None


class Spawned(Exception):  # noqa: N818
    """A process start, refused."""
