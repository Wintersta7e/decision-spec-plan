# SPDX-License-Identifier: MIT
"""Hold-time coverage of grants: the held lines a live grant covers, the parts asked.

A pipe stage the push guard lets follow a push and one the grant reader lets follow a
granted step come from one set, so the two readers never disagree on what may follow.
A request is named by its number or its branch, and a grant covers each name it was
given; what a merge or close also does (a branch delete, a comment) needs its own.
"""

import ast
import json
import subprocess
from pathlib import Path
from typing import ClassVar
from unittest import mock

from typing_extensions import override

import shell_cmd
import support
from dsp_route import commands
from test_gate_rulings import ended, typed
from test_route_grants import Grants, bash_event, decision

# each grant's scope and the user's words that grant it
WORDS = {
    "mr-merge@feat": "merge feat",
    "mr-merge!5": "merge PR 5",
    "mr-merge!6": "merge PR 6",
    "mr-merge@deps/*": "merge every PR on a deps branch",
    "delete-ref@feat": "delete the feat branch",
    "mr-merge,delete-ref@feat": "merge feat and delete the feat branch",
    "mr-close!211": "close PR 211",
    "mr-close#211": "close PR #211",
    "issue-close#5": "close issue 5",
    "mr-close!5": "close PR 5",
    "mr-close@deps/*": "close every PR on a deps branch",
    "mr-comment!5": "comment on PR 5",
    "mr-approve!5": "approve PR 5",
    "http-write@hooks.example.net/x": "post the results to hooks.example.net",
}


class Hook(Grants):
    """R on branch feat, one remote (URL); grants from the user's words."""

    no_hooks: ClassVar[bool] = False  # --activate installs the pre-push hook

    @override
    @classmethod
    def setUpClass(cls) -> None:
        """R checks out feat."""
        super().setUpClass()
        _ = cls.git("-C", cls.R, "checkout", "-q", "-b", "feat")

    @override
    def setUp(self) -> None:
        """No use log either."""
        super().setUp()
        self.uses_log().unlink(missing_ok=True)

    def uses_log(self) -> Path:
        """The route's grant use log."""
        return self.HOME / ".claude/dsp-routes" / f"{self.MK(self.R).stem}.grant-uses"

    def given(self, *scopes: str) -> None:
        """Each scope granted through `--grant`, from its own typed prompt (WORDS)."""
        said = [typed(-60 + i, WORDS[s]) for i, s in enumerate(scopes)]
        self.lead(ended(-100), *said)
        for s in scopes:
            r = self.grant("outward", s, WORDS[s])
            self.ok(f"{s} recorded", r.code == 0, r.out)

    def verdict(self, command: str) -> tuple[str | None, str]:
        """`route_state.py --hook` on the lead's command in R: decision, its text.

        The text is the context line of a call that goes on, else the whole output.
        """
        out = self.hook_out(json.dumps(bash_event(command, self.R))).out
        got, said = decision(out)
        return got, said if got is None else out

    def passes(self, command: str) -> None:
        """Command goes on with no decision and a line naming its grant."""
        got, said = self.verdict(command)
        self.ok(f"{command!r}: granted", got is None and "granted by G" in said, said)

    def asks(self, command: str) -> None:
        """Command is asked."""
        got, said = self.verdict(command)
        self.ok(f"{command!r}: asked", got == "ask", (got, said))


class Covered(Hook):
    """AC-P15-3-14: a request's number and its branch each name it."""

    def test_two_names(self) -> None:
        """A branch name and a request URL each name the request a grant names."""
        self.given("mr-merge@feat", "mr-merge!5")
        self.passes("gh pr merge feat")
        self.passes("gh pr merge https://example.net/o/r/pull/5")

    def test_class_item(self) -> None:
        """A class grant `@deps/*` covers a request named by a branch it matches."""
        self.given("mr-merge@deps/*")
        self.passes("gh pr merge deps/x")
        self.asks("gh pr merge feat")


class MustHold(Hook):
    """D1 §3 acceptance 6: what a grant does not name is asked."""

    def test_delete_branch(self) -> None:
        """A merge that deletes the branch needs a delete grant naming that branch."""
        self.given("mr-merge!5", "delete-ref@feat")
        self.asks("gh pr merge 5 --delete-branch")
        self.asks("gh pr merge 5 -d")

    def test_delete_branch_merge_only(self) -> None:
        """A merge grant alone never carries the branch delete."""
        self.given("mr-merge!5")
        self.asks("gh pr merge 5 --delete-branch")

    def test_admin(self) -> None:
        """`--admin` skips the branch's protections: always asked."""
        self.given("mr-merge!5")
        self.asks("gh pr merge 5 --admin")

    def test_number_not_branch(self) -> None:
        """A number and a branch are no proven names of one request."""
        self.given("mr-merge@feat")
        self.asks("gh pr merge 5")

    def test_close_comment(self) -> None:
        """A close that comments needs a comment grant too."""
        self.given("mr-close!211")
        self.asks("gh pr close 211 --comment x")
        self.asks("gh pr close 211 -c x")


class OldMarkers(Hook):
    """A grant written before a request's item was one name still reads as it was."""

    def rewrite(self, item: str) -> None:
        """The marker's grant G1 stored with item, as an older `--grant` wrote it."""
        m = self.mk()
        m["grants"] = [{**g, "item": item} for g in self.grants()]
        _ = self.MK(self.R).write_text(json.dumps(m) + "\n")

    def test_hash_item(self) -> None:
        """A `mr-close` grant stored as `#211` stands and covers `gh pr close 211`."""
        self.given("mr-close#211")
        self.rewrite("#211")
        self.passes("gh pr close 211")

    def test_issue_bang(self) -> None:
        """An `issue-close` grant stored as `!5` no longer stands: asked."""
        self.given("issue-close#5")
        self.passes("gh issue close 5")
        self.rewrite("!5")
        self.asks("gh issue close 5")

    def test_count_absent(self) -> None:
        """An entry written before `asked_question` counts as the user's words."""
        from dsp_route import grants

        self.given("mr-close#211")
        old = [
            {k: v for k, v in g.items() if k != "asked_question"} for g in self.grants()
        ]
        rows = grants.grants_line({**self.mk(), "grants": old}, None, {})
        want = "grants: 1 from the user's words, 0 answering the lead's question"
        self.ok("the count line counts it as the user's words", rows[-1] == want, rows)


def _assigned(tree: ast.Module, name: str) -> list[ast.expr]:
    """Return the values tree's module-level statements assign to name."""
    found: list[ast.expr] = []
    for node in tree.body:
        if isinstance(node, ast.Assign):
            targets, value = node.targets, node.value
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            targets, value = [node.target], node.value
        else:
            continue
        if any(isinstance(t, ast.Name) and t.id == name for t in targets):
            found.append(value)
    return found


class OneFilterSet(support.Sandbox):
    """AC-P15-3-16: one assignment of the pipe filter set, read by both readers."""

    def test_one_assignment(self) -> None:
        """`PIPE_FILTERS` is assigned once, in commands.py; no `FILTERS` has `tail`."""
        files = sorted(support.SCRIPTS.rglob("*.py"))
        pipe: list[str] = []
        tails: list[str] = []
        for path in files:
            tree = ast.parse(path.read_text(encoding="utf-8"))
            where = path.relative_to(support.SCRIPTS).as_posix()
            pipe += [where for _ in _assigned(tree, "PIPE_FILTERS")]
            tails += [
                where
                for value in _assigned(tree, "FILTERS")
                if any(
                    isinstance(c, ast.Constant) and c.value == "tail"
                    for c in ast.walk(value)
                )
            ]
        print(f"files scanned: {len(files)}")  # noqa: T201
        self.ok("files scanned", len(files) > 0)
        self.ok(
            "PIPE_FILTERS once, in commands.py", pipe == ["dsp_route/commands.py"], pipe
        )
        self.ok("no FILTERS holds tail", tails == [], tails)

    def test_push_guard_follows(self) -> None:
        """A program added to `commands.PIPE_FILTERS` is a filter to the push guard."""
        import push_guard  # the hook imports it lazily (TID253)

        is_filter = push_guard._filter  # noqa: SLF001  # pyright: ignore[reportPrivateUsage]

        stage = shell_cmd.Cmd([], [shell_cmd.literal("sort")], "|")
        self.ok("sort is no filter as shipped", not is_filter(stage))
        wider = commands.PIPE_FILTERS | {"sort"}
        with mock.patch.object(commands, "PIPE_FILTERS", wider):
            self.ok("sort follows the patched set", is_filter(stage))


# D1 §3 acceptance 6: a granted step beside anything that may change it is asked
NONLONE_HOLD = [
    "cd /x && gh pr merge 5",
    "export GH_REPO=a/b; gh pr merge 5",
    "gh() { :; }; gh pr merge 5",
    "source e.sh; gh pr merge 5",
    "git checkout other && gh pr merge",
    "git remote set-url origin u; gh pr merge 5",
    "(gh pr merge 5)",
    "gh pr merge 5 &",
    "gh pr merge $(cat n)",
    "eval gh pr merge 5",
    "gh pr merge 5 | git checkout x",
    "gh pr merge 5 | tee .git/config",
    "gh pr merge 5 && gh pr merge 6",
    "timeout 9 gh pr merge 5",
    "gh pr merge 5 | rg --pre ./x .",
    "gh pr merge 5 | rg -z x",
    "gh pr merge 5 | cat .git/config",
    "cat <<EOF | gh pr merge 5\nx\nEOF",
    "gh pr checkout 7 && gh pr merge",
    "echo x >> .git/config; gh pr merge 5",
    "printf -v GH_REPO a/b; gh pr merge 5",
    "gh pr merge 5 | tail > .git/config",
    "{ gh pr merge 5; }",
]
# D1 §3 acceptance 7: granted steps with only reads before them and filters after
NONLONE_COVERED = [
    "gh pr merge 5 | tail -3",
    "gh pr merge 5 | tail; gh pr view 5",
    "gh pr view 5 && gh pr merge 5",
    "gh pr merge 5 2>&1 | grep -c x > /dev/null",
    "gh pr merge 5; git checkout main",
]


class NonLone(Hook):
    """AC-P15-3-13: a line of granted steps is covered when nothing changes them."""

    def test_nonlone_must_hold(self) -> None:
        """Each line that runs something before or beside its granted step is asked."""
        self.given("mr-merge!5", "mr-merge@feat")
        for line in NONLONE_HOLD:
            self.asks(line)

    def test_nonlone_covered(self) -> None:
        """Reads before, filters after and anything after the last step: covered."""
        self.given("mr-merge!5", "mr-merge!6", "mr-merge,delete-ref@feat")
        for line in NONLONE_COVERED:
            self.passes(line)
        self.passes("gh pr merge feat -d")
        self.passes("gh pr merge 5 && gh pr merge 6")

    def test_quotes_that_part(self) -> None:
        """The ask quotes the one part no grant covers, not the covered one."""
        self.given("mr-merge!5")
        got, said = self.verdict("gh pr merge 5 && gh pr merge 6")
        self.ok("asked", got == "ask", (got, said))
        self.ok("quotes `gh pr merge 6`", "`gh pr merge 6`" in said, said)
        self.ok("not the covered part", "gh pr merge 5" not in said, said)

    def test_two_parts(self) -> None:
        """A covered two-part line: one context line naming both parts, two uses."""
        self.given("mr-merge!5", "mr-merge!6")
        got, said = self.verdict("gh pr merge 5 && gh pr merge 6")
        self.ok("no decision", got is None, (got, said))
        self.ok(
            "one line naming both parts and their grants",
            said.count("route_state.py (hook):") == 1
            and "`gh pr merge 5` is granted by G1" in said
            and "`gh pr merge 6` is granted by G2" in said,
            said,
        )
        rows = [
            json.loads(r)["grants"] for r in self.uses_log().read_text().splitlines()
        ]
        self.ok("two use lines, one a grant", rows == [["G1"], ["G2"]], rows)

    def test_raise_asks(self) -> None:
        """A grant check that raises asks the held part: it never passes it."""
        self.given("mr-merge!5")
        worker = self.write(self.T / "raise.py", RAISE)
        event = json.dumps(bash_event("gh pr merge 5", self.R))
        argv = [support.PY, worker, support.SCRIPTS, event, str(self.MK(self.R))]
        out = subprocess.run(
            argv, env=self.env, capture_output=True, text=True, check=False, timeout=120
        ).stdout
        self.ok("asked", decision(out)[0] == "ask" and "`gh pr merge 5`" in out, out)


RAISE = """
import json, sys
from unittest import mock
sys.path.insert(0, sys.argv[1])
from dsp_route import hook
event, entry = json.loads(sys.argv[2]), {"marker": sys.argv[3]}
with mock.patch.object(hook, "_granted", side_effect=RuntimeError("broken")):
    hook._outward_hold(event, entry)
"""

# an `R` inside a short cluster gives the CLI another repository than the one read
CLUSTER_R = [
    "gh pr merge 5 -sR other/repo",
    "gh pr merge 5 -sRother/repo",
    "glab mr merge 5 -yR other/repo",
    "gh pr comment 5 -b hi -eR other/repo",
    "gh pr comment 5 -b hi -cR other/repo",
]
# a second request or issue word: the CLI acts on each
SECOND_ITEM = [
    "glab mr close 5 6",
    "glab mr approve 5 6",
    "glab mr merge 5 6",
    "glab mr note 5 6 -m hi",
    "glab issue close 5 6",
    "gh pr close 5 6",
]
# an option that takes no value, `--`, or one no list holds: the next word is an item
OPTION_ARITY = [
    "glab mr close 5 -y 6",
    "glab mr close 5 --yes 6 7",
    "gh pr close 5 -- 6",
    "glab mr close 5 -- 6",
    "gh pr close 5 -c done 6",
    "gh pr comment 5 --edit-last -b x",
    "gh pr comment 5 -e -b x",
]
# acts no grant verb names (a review asking changes too: test_held_action's NONE_ROWS,
# as the hook denies a review no decision document records before any grant is read)
UNNAMED_VERBS = [
    "gh pr reopen 5",
    "glab mr reopen 5",
    "glab mr reopen 5 6",
    "gh issue reopen 5",
    "gh pr comment 5 --delete-last --yes",
]
# a newline after a pipe continues it: the stage after it is still a pipe stage
CONTINUED = [
    "gh pr merge 5 |\ntee out.txt",
    "gh pr merge 5 |\n\ntee out.txt",
    "gh pr merge 5 |&\ntee out.txt",
    "gh pr merge 5 |\nsh",
    "gh pr merge 5 |\n\nsh",
    "gh pr merge 5 |&\nsh",
]


class Narrowed(Hook):
    """A granted line whose CLI acts on more, or on another request, than it read."""

    def test_cluster_repo(self) -> None:
        """A short cluster holding `R` names a repository the hook did not read."""
        self.given("mr-merge!5", "mr-comment!5")
        for line in CLUSTER_R:
            self.asks(line)
        self.passes("gh pr merge 5 -s")
        self.passes("gh pr comment 5 -b hi")

    def test_second_item(self) -> None:
        """A second request or issue word makes the item unnamed; an option's is not."""
        self.given(
            "mr-close!5", "mr-merge!5", "mr-approve!5", "mr-comment!5", "issue-close#5"
        )
        for line in SECOND_ITEM:
            self.asks(line)
        self.passes("glab mr note 5 -m hi")
        self.passes("glab mr close 5")

    def test_option_arity(self) -> None:
        """Each word after the verb is the item or a listed option's: else asked."""
        self.given("mr-close!5", "mr-comment!5")
        for line in OPTION_ARITY:
            self.asks(line)
        self.passes("gh pr close 5 -c done")
        self.passes("gh pr close 5 --comment=done")
        self.passes("gh pr comment 5 -b x")

    def test_comma_and_bang(self) -> None:
        """A comma list names no branch; glab's `!5` is request 5."""
        self.given("mr-close@deps/*", "mr-close!5")
        self.asks("glab mr close deps/x,7")
        self.asks("gh pr close deps/x,7")
        self.passes("gh pr close deps/x")
        self.passes("glab mr close !5")

    def test_unnamed_verbs(self) -> None:
        """A reopen and a comment delete are always asked."""
        self.given("mr-close!5", "mr-comment!5", "issue-close#5")
        for line in UNNAMED_VERBS:
            self.asks(line)
        self.passes("gh pr close 5")
        self.passes("gh pr comment 5 -b hi")

    def test_glab_branch(self) -> None:
        """Glab may find a fork's request by a branch name: its branch word is asked."""
        self.given("mr-merge@feat")
        self.asks("glab mr merge feat")
        self.asks("glab mr merge")
        self.passes("gh pr merge feat")

    def configured(self, key: str, value: str) -> None:
        """R's git config key set to value until the test ends."""
        _ = self.git("-C", self.R, "config", key, value)
        self.addCleanup(self.git, "-C", self.R, "config", "--unset", key)

    def test_implicit_upstream(self) -> None:
        """The current request is `@<branch>` only while gh looks it up by that name."""
        self.given("mr-merge@feat", "delete-ref@feat")
        self.passes("gh pr merge")
        self.configured("branch.feat.merge", "refs/heads/other")
        self.asks("gh pr merge")
        self.asks("gh pr merge --delete-branch")

    def test_implicit_delete(self) -> None:
        """With no request word, gh deletes the request's head branch: asked."""
        self.given("mr-merge@feat", "delete-ref@feat")
        self.configured("branch.feat.merge", "refs/heads/feat")
        self.passes("gh pr merge")
        self.asks("gh pr merge --delete-branch")
        self.asks("gh pr merge -d")
        self.passes("gh pr merge feat -d")

    def test_implicit_push_remote(self) -> None:
        """A push remote, or a remote but R's one, may point gh at a fork's branch."""
        self.given("mr-merge@feat")
        for key, value in (
            ("branch.feat.pushRemote", "origin"),
            ("remote.pushDefault", "origin"),
            ("branch.feat.remote", "https://example.net/fork/r.git"),
        ):
            _ = self.git("-C", self.R, "config", key, value)
            try:
                self.asks("gh pr merge")
            finally:
                _ = self.git("-C", self.R, "config", "--unset", key)
        self.configured("branch.feat.remote", "origin")
        self.passes("gh pr merge")

    def test_continued_pipe(self) -> None:
        """A newline after `|` or `|&` keeps the next stage a pipe stage."""
        self.given("mr-merge!5")
        for line in CONTINUED:
            self.asks(line)
        self.passes("gh pr view 5 &&\ngh pr merge 5")
        self.passes("gh pr merge 5 |\ntail -3")

    def test_later_part_branch(self) -> None:
        """A part after the first outward one names no item from the current branch."""
        self.given("mr-merge,delete-ref@feat", "mr-merge!5")
        self.asks("gh pr merge feat -d && gh pr merge")
        self.asks("gh pr merge 5 -d && gh pr merge")
        self.passes("gh pr merge 5 && gh pr merge feat")

    def test_earlier_writer(self) -> None:
        """An outward part before the last but a forge CLI's may write a file."""
        self.given("http-write@hooks.example.net/x", "mr-merge!5")
        post = "curl -X POST https://hooks.example.net/x -d a"
        self.asks(f"{post} -o .git/config && gh pr merge 5")
        self.passes(f"gh pr merge 5 && {post} -o out.txt")


class LoneUnits(support.Sandbox):
    """The lone rule's own checks, on lines no reader gives today."""

    def test_via_asks(self) -> None:
        """A part run through a wrapper is not lone, its words matching the line's."""
        from dsp_route import outward  # the hook imports it lazily (TID253)

        lone = outward._lone  # noqa: SLF001  # pyright: ignore[reportPrivateUsage]
        words = [shell_cmd.literal(w) for w in ("gh", "pr", "merge", "5")]
        plain = shell_cmd.Cmd([], words)
        wrapped = shell_cmd.Cmd([], words)
        wrapped.via = ("timeout",)
        self.ok("the plain part is lone", lone("gh pr merge 5", [plain]))
        self.ok("the wrapped part is not", not lone("gh pr merge 5", [wrapped]))

    def test_continued_operator(self) -> None:
        """A newline after `|`, `|&`, `&&` or `||` keeps that operator."""
        from dsp_route import outward  # the hook imports it lazily (TID253)

        simples = outward._simples  # noqa: SLF001  # pyright: ignore[reportPrivateUsage]
        for op in ("|", "|&", "&&", "||"):
            for gap in ("\n", "\n\n", " \n "):
                found = simples(f"a {op}{gap}b")
                afters = [s.after for s in found or []]
                self.ok(f"{op!r}{gap!r}: kept", afters == ["", op], afters)
        found = simples("a\n\nb")
        self.ok(
            "a bare newline stays one", [s.after for s in found or []] == ["", "\n"]
        )
