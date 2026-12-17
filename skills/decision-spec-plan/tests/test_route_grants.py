# SPDX-License-Identifier: MIT
"""`route_state.py --activate --grant`: the user's own words grant a route's steps.

A grant is recorded only from words the user said in this run, exactly as they named the
step, on the repositories git itself pushes to.
"""

import contextlib
import io
import json
import subprocess
import time
from pathlib import Path
from typing import ClassVar, cast
from unittest import mock

from typing_extensions import override

import support
from dsp_route import common
from support import RS, jline
from test_gate_rulings import answered, asked, context, ended, question, stamp, typed

SID = "7c1d2e3f-4a5b-4c6d-8e9f-0a1b2c3d4e5f"  # the lead session
OTHER = "1a2b3c4d-5e6f-4a7b-8c9d-0e1f2a3b4c5d"  # another lead session of the route
URL = "https://example.net/o/r.git"
REPO = "example.net/o/r"
REFUSED = 2

SHAPED = "push, open a PR and assign it to me"
THREE = "you can push or force-push, update the PR description"
# (the prompt, kind, scope, quote or None for the prompt, (verb, ref, item) or the
# refusal's words)
RECORD: list[
    tuple[str, str, str, str | None, list[tuple[str, str | None, str | None]] | str]
] = [
    (
        SHAPED,
        "outward",
        "push,mr-create,mr-edit@feat",
        None,
        [
            ("push", "feat", None),
            ("mr-create", "feat", None),
            ("mr-edit", None, "@feat"),
        ],
    ),
    (
        THREE,
        "outward",
        "push,force-push,mr-edit@feat",
        None,
        [
            ("push", "feat", None),
            ("force-push", "feat", None),
            ("mr-edit", None, "@feat"),
        ],
    ),
    ("you can push", "outward", "force-push@feat", None, "rule 4"),
    (
        "comment on PR 12",
        "outward",
        "mr-comment!12",
        None,
        [("mr-comment", None, "!12")],
    ),
    ("don't push yet", "outward", "push@feat", None, "rule 2"),
    ("should I push?", "outward", "push@feat", None, "rule 2"),
    ("Push? No, fix it first.", "outward", "push@feat", "No, fix it first.", "rule 2"),
    (
        "Never do this, e.g. push to main",
        "outward",
        "push@main",
        "push to main",
        "rule 2",
    ),
    ("Should we:\npush\nor fix the tests?", "outward", "push@feat", "push", "rule 2"),
    ("push?", "outward", "push@feat", None, "rule 2"),
    ("the branch is ready to push", "outward", "push@feat", None, "rule 3"),
]
# (the prompt, scope, ceiling, standing or the refusal's words)
BUDGETS: list[tuple[str, str, float | None, bool | str]] = [
    ("i give you now my ok for the costs", "standing", None, True),
    ("Go, 100M, ceiling 125M", "125M", 125.0, False),
    ("Go, 100M, ceiling 125M", "130M", None, "rule 4"),
]


class Grants(support.Route):
    """A route on R, whose only remote is origin, and its lead session SID."""

    @override
    @classmethod
    def setUpClass(cls) -> None:
        """R gets its one remote."""
        super().setUpClass()
        _ = cls.git("-C", cls.R, "remote", "add", "origin", URL)

    @override
    def setUp(self) -> None:
        """No grants, no logged prompts, and a run that began an hour ago."""
        self.reset(time.time() - 3600)
        log = self.HOME / ".claude/dsp-routes" / f"{self.MK(self.R).stem}.asks"
        log.unlink(missing_ok=True)

    def reset(self, run_at: float) -> None:
        """The marker without grants, its run begun at run_at."""
        m = self.mk()
        _ = m.pop("grants", None)
        m["run_at"] = run_at
        _ = self.MK(self.R).write_text(json.dumps(m) + "\n")

    def mk(self) -> dict[str, object]:
        """The route marker, as read from disk."""
        return cast("dict[str, object]", json.loads(self.MK(self.R).read_text()))

    def grants(self) -> list[dict[str, object]]:
        """The marker's grants."""
        return cast("list[dict[str, object]]", self.mk().get("grants", []))

    def lead(self, *lines: str, session: str = SID) -> None:
        """The transcript of session, holding lines."""
        path = self.HOME / ".claude/projects/p" / f"{session}.jsonl"
        _ = self.write(path, "\n".join(lines) + "\n")

    def grant(
        self, kind: str, scope: str, quote: str, session: str | None = SID
    ) -> support.Result:
        """`--activate --grant kind scope --quote quote` on R, run by session."""
        return self.py(
            RS,
            self.P,
            "--phase",
            "1",
            "--repo",
            self.R,
            "--activate",
            "--grant",
            kind,
            scope,
            "--quote",
            quote,
            session=session,
            merge=True,
        )

    def refused(self, what: str, scope: str, quote: str, why: str = "") -> None:
        """--grant outward scope from quote exits 2 naming why; the marker unchanged."""
        before = self.MK(self.R).read_bytes()
        r = self.grant("outward", scope, quote)
        self.ok(
            f"{what}: refused with exit 2{f', naming {why}' if why else ''}",
            r.code == REFUSED and why in r.out and "nothing was recorded" in r.out,
            r.out,
        )
        self.ok(
            f"{what}: the marker byte-identical", self.MK(self.R).read_bytes() == before
        )


class Record(Grants):
    """AC-P14-2-6 end to end: each quote records exactly its scope, or nothing.

    A grant stores every push URL git resolves for its remote (`repos`) and names a
    non-default remote as a `<remote>:` prefix of its scope; this replaces the earlier
    design's single `repo` field and `--remote <name>` flag.
    """

    def test_outward_rows(self) -> None:
        """Each prompt's quote records its verbs on origin's URL, or is refused."""
        for prompt, kind, scope, quote, want in RECORD:
            self.reset(time.time() - 3600)
            self.lead(ended(-100), typed(-50, prompt))
            if isinstance(want, str):
                self.refused(f"{scope} ← {prompt!r}", scope, quote or prompt, want)
                continue
            r = self.grant(kind, scope, quote or prompt)
            got = [(g.get("verb"), g.get("ref"), g.get("item")) for g in self.grants()]
            self.ok(
                f"{scope} ← {prompt!r}: {want}",
                r.code == 0 and got == want,
                f"{r.out}\n{got}",
            )
            ok = all(
                g.get("repos") == [REPO]
                and g.get("remote") == "origin"
                and g.get("quote") == prompt
                and g.get("source") == "prompt"
                and g.get("session") == SID
                and g.get("dropped") is None
                and g.get("replaced_by") is None
                for g in self.grants()
            )
            self.ok(
                f"{scope}: on {REPO} by origin, said in a prompt", ok, self.grants()
            )

    def test_budget_rows(self) -> None:
        """A budget quote records a ceiling or standing; an unnamed figure, none."""
        for prompt, scope, ceiling, want in BUDGETS:
            self.reset(time.time() - 3600)
            self.lead(ended(-100), typed(-50, prompt))
            before = self.MK(self.R).read_bytes()
            r = self.grant("budget", scope, prompt)
            if isinstance(want, str):
                self.ok(
                    f"budget {scope} ← {prompt!r}: refused, {want}",
                    r.code == REFUSED
                    and want in r.out
                    and self.MK(self.R).read_bytes() == before,
                    r.out,
                )
                continue
            got = [
                (g.get("kind"), g.get("ceiling"), g.get("standing"))
                for g in self.grants()
            ]
            self.ok(
                f"budget {scope} ← {prompt!r}",
                r.code == 0 and got == [("budget", ceiling, want)],
                f"{r.out}\n{got}",
            )

    def test_recorded_line_and_replace(self) -> None:
        """The recorded line names id, scope, repo, quote; a second grant replaces."""
        prompt = "you can push feat"
        self.lead(ended(-100), typed(-50, prompt))
        r1 = self.grant("outward", "push@feat", prompt)
        r2 = self.grant("outward", "push@feat", prompt)
        line = f'grant recorded: G1 push@feat on {REPO} — "{prompt}"'
        self.ok("the first grant's line", r1.code == 0 and line in r1.out, r1.out)
        g = self.grants()
        self.ok(
            "the same grant again is G2 and replaces G1",
            r2.code == 0
            and "G2" in r2.out
            and "replaces G1" in r2.out
            and [x.get("replaced_by") for x in g] == ["G2", None],
            f"{r2.out}\n{g}",
        )

    def test_no_session(self) -> None:
        """No CLAUDE_CODE_SESSION_ID: exit 2, nothing recorded."""
        self.lead(ended(-100), typed(-50, "you can push feat"))
        before = self.MK(self.R).read_bytes()
        r = self.grant("outward", "push@feat", "you can push feat", session=None)
        self.ok(
            "refused with exit 2, the marker unchanged",
            r.code == REFUSED
            and "CLAUDE_CODE_SESSION_ID" in r.out
            and self.MK(self.R).read_bytes() == before,
            r.out,
        )

    def test_two_remotes(self) -> None:
        """AC-P14-2-8: two remotes, none named, are refused; a named one counts."""
        _ = self.git(
            "-C", self.R, "remote", "add", "upstream", "https://example.net/up/r.git"
        )
        try:
            self.lead(ended(-100), typed(-50, "push feat to upstream"))
            self.refused(
                "two remotes, none named",
                "push@feat",
                "push feat to upstream",
                "name the remote",
            )
            r = self.grant("outward", "upstream:push@feat", "push feat to upstream")
            g = self.grants()
            self.ok(
                "upstream named: recorded on upstream's URL",
                r.code == 0
                and [(x.get("remote"), x.get("repos")) for x in g]
                == [("upstream", ["example.net/up/r"])],
                f"{r.out}\n{g}",
            )
        finally:
            _ = self.git("-C", self.R, "remote", "remove", "upstream")


class ScopeRecord(Grants):
    """A scope's verb and target lists record one entry per verb and target."""

    def test_target_list(self) -> None:
        """`mr-close!211,!212` records an entry for each item."""
        prompt = "close PRs #211 and #212"
        self.lead(ended(-100), typed(-50, prompt))
        r = self.grant("outward", "mr-close!211,!212", prompt)
        got = [(g.get("verb"), g.get("item")) for g in self.grants()]
        want = [("mr-close", "!211"), ("mr-close", "!212")]
        self.ok("two entries", r.code == 0 and got == want, f"{r.out}\n{got}")
        self.ok(
            "each entry's own line",
            "G1 mr-close!211 on" in r.out and "G2 mr-close!212 on" in r.out,
            r.out,
        )

    def test_verb_major(self) -> None:
        """Verbs times targets, verb-major in the scope's order."""
        prompt = "close PRs #211 and #212 and comment on PRs #211 and #212"
        self.lead(ended(-100), typed(-50, prompt))
        r = self.grant("outward", "mr-close,mr-comment#211,#212", prompt)
        got = [(g.get("verb"), g.get("item")) for g in self.grants()]
        want = [
            ("mr-close", "!211"),
            ("mr-close", "!212"),
            ("mr-comment", "!211"),
            ("mr-comment", "!212"),
        ]
        self.ok("four entries", r.code == 0 and got == want, f"{r.out}\n{got}")

    def test_pr_hash_stored_bang(self) -> None:
        """`mr-close#211` stores the item `!211`: one name per request."""
        prompt = "close PR #211"
        self.lead(ended(-100), typed(-50, prompt))
        r = self.grant("outward", "mr-close#211", prompt)
        got = [(g.get("verb"), g.get("item")) for g in self.grants()]
        self.ok("item !211", r.code == 0 and got == [("mr-close", "!211")], r.out)

    def test_prose_scope(self) -> None:
        """A prose scope exits 2 printing the grammar; the marker byte-identical."""
        from dsp_route import grants

        prompt = "fix the CI and take care of PRs on remote"
        self.lead(ended(-100), typed(-50, prompt))
        self.refused("prose scope", prompt, prompt, grants.SCOPE_GRAMMAR)


DELEGATIONS = (
    "fix the CI and take care of PRs on remote",
    "take care of PRs on remote as well",
)
DELEGATED_SCOPES = (
    "mr-merge!217",
    "mr-merge@deps/sweep",
    "mr-close#211",
    "push@deps/sweep",
    "release@v2.2.2",
    "delete-ref@deps/sweep",
    "mr-merge@*",
)
# (the prompt, scope, the refusal's words)
TYPED_REFUSED = [
    ("you can release", "release@v9", "rule 4"),
    ("merge #5 and skip CI", "mr-merge!5", "rule 2"),
    ("merge #5 except the docs", "mr-merge!5", "rule 2"),
]


class TypedDeltas(Grants):
    """A yes before an order grants; doubt, an unnamed tag and delegation do not."""

    def test_yes_before_order(self) -> None:
        """`yes, push and merge #5` grants `push@feat` and `mr-merge!5`."""
        prompt = "yes, push and merge #5"
        self.lead(ended(-100), typed(-50, prompt))
        for scope in ("push@feat", "mr-merge!5"):
            r = self.grant("outward", scope, prompt)
            self.ok(f"{scope} granted", r.code == 0, r.out)

    def refused_asking(self, what: str, scope: str, prompt: str, why: str) -> None:
        """--grant outward scope from prompt refused naming why, printing its question.

        The question is grants.ask_text(scope), the one a bare yes to grants it.
        """
        from dsp_route import grants

        s = grants.parse_scope("outward", scope)
        assert not isinstance(s, str), s
        before = self.MK(self.R).read_bytes()
        r = self.grant("outward", scope, prompt)
        self.ok(
            f"{what}: refused, {why}, printing the question",
            r.code == REFUSED
            and why in r.out
            and "nothing was recorded" in r.out
            and f'"{grants.ask_text(s)}"' in r.out,
            r.out,
        )
        self.ok(
            f"{what}: the marker byte-identical", self.MK(self.R).read_bytes() == before
        )

    def test_refused(self) -> None:
        """An unnamed tag is rule 4; `skip` and `except` are doubt, rule 2."""
        for prompt, scope, why in TYPED_REFUSED:
            self.reset(time.time() - 3600)
            self.lead(ended(-100), typed(-50, prompt))
            self.refused_asking(f"{scope} ← {prompt!r}", scope, prompt, why)

    def test_delegation_refused(self) -> None:
        """Each delegation phrase grants none of the scopes it might mean: rule 3."""
        for prompt in DELEGATIONS:
            self.lead(ended(-100), typed(-50, prompt))
            for scope in DELEGATED_SCOPES:
                self.refused_asking(f"{scope} ← {prompt!r}", scope, prompt, "rule 3")


SWEEP = "push and merge the dep sweep PR, then cut the 2.2.2 release"
# (the prompt, the scopes it still grants): AC-P15-3-25
NARROWED = [
    (SWEEP, ("push@deps/sweep", "mr-merge@deps/sweep", "release@v2.2.2")),
    ("yes, push and merge #5", ("push@feat", "mr-merge!5")),
]


class TypedPairs(Grants):
    """AC-P15-3-22, AC-P15-3-25: a typed verb grants only its own clause's target."""

    def test_typed_cross_pair(self) -> None:
        """`merge PR #5 and close PR #6` grants each verb its own item only."""
        prompt = "merge PR #5 and close PR #6"
        self.lead(ended(-100), typed(-50, prompt))
        for scope in ("mr-merge!5", "mr-close!6"):
            r = self.grant("outward", scope, prompt)
            self.ok(f"{scope} granted", r.code == 0, r.out)
        for scope in ("mr-close!5", "mr-merge!6"):
            self.refused(f"{scope} ← {prompt!r}", scope, prompt, "do not pair")

    def test_narrowing_kept(self) -> None:
        """What the paired rule leaves granted: its rows, and a budget's ceiling."""
        for prompt, scopes in NARROWED:
            self.reset(time.time() - 3600)
            self.lead(ended(-100), typed(-50, prompt))
            for scope in scopes:
                r = self.grant("outward", scope, prompt)
                self.ok(f"{scope} ← {prompt!r} granted", r.code == 0, r.out)
        prompt = "Go, 100M, ceiling 125M"
        self.reset(time.time() - 3600)
        self.lead(ended(-100), typed(-50, prompt))
        r = self.grant("budget", "125M", prompt)
        self.ok("budget 125M granted", r.code == 0, r.out)


class Window(Grants):
    """AC-P14-2-7: only words the user said in this run count."""

    def test_before_run_at(self) -> None:
        """A prompt said before the run began is refused."""
        self.lead(ended(-100), typed(-50, "you can push feat"))
        self.reset(time.time())
        self.refused(
            "a prompt before run_at", "push@feat", "you can push feat", "rule 1"
        )

    def test_quoted_or_pasted(self) -> None:
        """A `>` line and a pasted span are no words of the user's."""
        self.lead(ended(-100), typed(-50, "> you can push feat\nthanks"))
        self.refused("a `>` line", "push@feat", "you can push feat", "rule 1")
        pasted = '<pasted_content id="1">you can push feat</pasted_content>'
        self.lead(ended(-100), typed(-50, pasted))
        self.refused("a pasted span", "push@feat", "you can push feat", "rule 1")

    def test_answers(self) -> None:
        """An option the user did not select is refused; their selection counts."""
        q = question("Push?", [("You can push feat", "a"), ("Keep it local", "b")])
        self.lead(
            ended(-100),
            typed(-80, "go on"),
            asked(-60, q),
            answered(-50, q, "Keep it local"),
        )
        self.refused(
            "an option not selected", "push@feat", "You can push feat", "rule 1"
        )
        answer = answered(-50, q, "You can push feat")
        self.lead(ended(-100), typed(-80, "go on"), asked(-60, q), answer)
        r = self.grant("outward", "push@feat", "You can push feat")
        g = self.grants()
        self.ok(
            "the selected answer records the grant, said at the answer",
            r.code == 0
            and [(x.get("source"), x.get("said")) for x in g]
            == [("answer", stamp(answer))],
            f"{r.out}\n{g}",
        )

    def log(self, session: str, text: str) -> None:
        """A row of the route's asks log: session's message text, now."""
        row = {
            "at": time.time(),
            "route": str(self.MK(self.R)),
            "session": session,
            "n": 1,
            "text": text,
        }
        _ = self.write(
            self.HOME / ".claude/dsp-routes" / f"{self.MK(self.R).stem}.asks",
            jline(row) + "\n",
        )

    def test_logged_prompts(self) -> None:
        """A logged prompt counts only through its session's transcript."""
        self.lead(ended(-100), typed(-50, "thanks"))
        self.lead(ended(-100), typed(-50, "fix the tests"), session=OTHER)
        self.log(OTHER, "you can push feat")
        self.refused(
            "a logged row with no prompt in its session",
            "push@feat",
            "you can push feat",
            "rule 1",
        )
        said = typed(-40, "you can push feat")
        self.lead(said, ended(-30), typed(-20, "fix the tests"), session=OTHER)
        r = self.grant("outward", "push@feat", "you can push feat")
        g = self.grants()
        self.ok(
            "the logged row of an earlier turn, confirmed, records the grant",
            r.code == 0 and [x.get("said") for x in g] == [stamp(said)],
            f"{r.out}\n{g}",
        )


class ConcreteRepo(Grants):
    """AC-P14-2-9, its store half: repos are git's resolved push URLs, canonical."""

    @override
    @classmethod
    def setUpClass(cls) -> None:
        """Origin pushes to two rewritten pushurls; mirror through pushInsteadOf."""
        super().setUpClass()
        for args in (
            ("url.https://example.net/.insteadOf", "alias:"),
            ("url.ssh://git@push.example.net/.pushInsteadOf", "alias:"),
            ("remote.origin.url", "alias:o/r"),
            ("remote.origin.pushurl", "alias:o/push"),
        ):
            _ = cls.git("-C", cls.R, "config", *args)
        _ = cls.git(
            "-C", cls.R, "config", "--add", "remote.origin.pushurl", "alias:o/second"
        )
        _ = cls.git("-C", cls.R, "remote", "add", "mirror", "alias:o/m")

    def test_resolved_urls(self) -> None:
        """Each remote's grant holds the URLs git pushes to, not the ones configured."""
        rows = [
            (
                "origin:push@feat",
                "push feat to origin",
                ["example.net/o/push", "example.net/o/second"],
            ),
            ("mirror:push@feat", "push feat to mirror", ["push.example.net/o/m"]),
        ]
        for scope, prompt, want in rows:
            self.reset(time.time() - 3600)
            self.lead(ended(-100), typed(-50, prompt))
            r = self.grant("outward", scope, prompt)
            got = [x.get("repos") for x in self.grants()]
            self.ok(
                f"{scope}: repos {want}",
                r.code == 0 and got == [want],
                f"{r.out}\n{got}",
            )


class Lifetime(Grants):
    """AC-P14-2-16: grants last the run, across activations and lead sessions."""

    def reactivate(self, *extra: str, session: str = SID) -> support.Result:
        """`--activate` of phase 1 on R by session, plus extra."""
        args = [self.P, "--phase", "1", "--repo", self.R, "--activate", *extra]
        return self.py(RS, *args, session=session, merge=True)

    def test_kept_until_end(self) -> None:
        """Re-activation and another lead session keep grants; --end ends them."""
        self.lead(ended(-100), typed(-50, "you can push feat"))
        r = self.grant("outward", "push@feat", "you can push feat")
        run_at = self.mk().get("run_at")
        self.ok("G1 recorded", r.code == 0 and "G1" in r.out, r.out)
        for what, session in (("a re-activation", SID), ("another lead", OTHER)):
            r = self.reactivate(session=session)
            g = self.grants()
            self.ok(
                f"{what} keeps G1 live and the run's start",
                r.code == 0
                and [(x.get("id"), x.get("dropped")) for x in g] == [("G1", None)]
                and self.mk().get("run_at") == run_at,
                f"{r.out}\n{g}",
            )
        end = self.py(RS, self.P, "--phase", "1", "--repo", self.R, "--end")
        self.ok(
            "--end removes the marker and its grants",
            end.code == 0 and not self.MK(self.R).exists(),
            end.out,
        )
        r = self.reactivate()
        self.ok(
            "the next run holds no grant and begins now",
            r.code == 0
            and "grants" not in self.mk()
            and float(cast("float", self.mk()["run_at"])) > time.time() - 30,
            f"{r.out}\n{self.mk()}",
        )
        self.refused(
            "a quote said before the new run began",
            "push@feat",
            "you can push feat",
            "rule 1",
        )

    def test_unreadable_dropped(self) -> None:
        """An unreadable grants list is dropped with a line asking for each again."""
        m = self.mk()
        m["grants"] = "G1"
        _ = self.MK(self.R).write_text(json.dumps(m) + "\n")
        r = self.reactivate()
        self.ok(
            "the line names the drop; the marker holds no grants",
            r.code == 0
            and "grants could not be read and were dropped: record each again from "
            "the user's words"
            in r.out
            and "grants" not in self.mk(),
            r.out,
        )


def answer_line(offset: float, q: dict[str, object], value: str, notice: str) -> str:
    """The user's answer to q as answered() writes it, its map empty when no value.

    notice follows the host's text in the tool result.
    """
    said = answered(offset, q, value)
    record = cast("dict[str, dict[str, object]]", json.loads(said))
    if not value:
        record["toolUseResult"]["answers"] = {}
    block = cast("list[dict[str, str]]", record["message"]["content"])[0]
    block["content"] += notice
    return jline(record)


class AwayNotice(Grants):
    """AC-P14-2-35: a timed-out question's answer is no word of the user's."""

    def test_timed_out_answers(self) -> None:
        """An away notice or an empty map refuses; a plain selection records."""
        from dsp_route import grants  # lazy, as the hook imports it (TID253)

        q = question("Push?", [("You can push feat", "a"), ("Keep it local", "b")])
        notice = f" The user {grants.AWAY_NOTICE} their keyboard."
        rows = [
            ("an away notice", "You can push feat", notice, "the question timed out"),
            ("an empty answers map", "", "", "rule 1"),
        ]
        for what, value, tail, why in rows:
            line = answer_line(-50, q, value, tail)
            self.lead(ended(-100), typed(-80, "go on"), asked(-60, q), line)
            self.refused(what, "push@feat", "You can push feat", why)
            self.ok(f"{what}: no grant", self.grants() == [], self.grants())
        line = answer_line(-50, q, "You can push feat", "")
        self.lead(ended(-100), typed(-80, "go on"), asked(-60, q), line)
        r = self.grant("outward", "push@feat", "You can push feat")
        self.ok("a selection with no notice records", r.code == 0, r.out)

    def test_review_off(self) -> None:
        """`--review off --quote` from a timed-out answer is refused."""
        from dsp_route import grants

        said = "Turn the review off"
        q = question("The review?", [(said, "a"), ("Keep it", "b")])
        notice = f" The user {grants.AWAY_NOTICE} their keyboard."
        self.lead(ended(-100), asked(-60, q), answer_line(-50, q, said, notice))
        base = [self.P, "--phase", "1", "--repo", self.R, "--activate", "--review"]
        try:
            on = self.py(RS, *base, "on", session=SID, merge=True)
            before = self.MK(self.R).read_bytes()
            r = self.py(RS, *base, "off", "--quote", said, session=SID, merge=True)
            self.ok(
                "refused with exit 2 naming the timeout; the marker unchanged",
                on.code == 0
                and r.code == REFUSED
                and "the question timed out (away notice)" in r.out
                and self.MK(self.R).read_bytes() == before,
                f"{on.out}\n{r.out}",
            )
        finally:
            m = self.mk()
            _ = m.pop("review", None)
            _ = self.MK(self.R).write_text(json.dumps(m) + "\n")


class Drop(Grants):
    """`--grant-drop G<n>` ends a live grant; an id no live grant has is refused."""

    def drop(self, gid: str) -> support.Result:
        """`--activate --grant-drop gid` on R by the lead session."""
        args = [self.P, "--phase", "1", "--repo", self.R, "--activate"]
        return self.py(RS, *args, "--grant-drop", gid, session=SID, merge=True)

    def test_drop(self) -> None:
        """G1 dropped is no longer live; dropping it again or G9 exits 2."""
        self.lead(ended(-100), typed(-50, "you can push feat"))
        _ = self.grant("outward", "push@feat", "you can push feat")
        r = self.drop("G1")
        g = self.grants()
        self.ok(
            "G1 dropped",
            r.code == 0 and "grant dropped: G1" in r.out and g[0].get("dropped"),
            f"{r.out}\n{g}",
        )
        for gid in ("G1", "G9"):
            before = self.MK(self.R).read_bytes()
            r = self.drop(gid)
            self.ok(
                f"--grant-drop {gid}: exit 2, the marker unchanged",
                r.code == REFUSED
                and f"--grant-drop {gid}: no live grant has that id" in r.out
                and self.MK(self.R).read_bytes() == before,
                r.out,
            )


def bash_event(command: str, cwd: Path, agent: str = "") -> dict[str, object]:
    """A lead's (or agent's) PreToolUse event of a Bash command run in cwd."""
    event: dict[str, object] = {
        "hook_event_name": "PreToolUse",
        "session_id": "s1",
        "cwd": str(cwd),
        "tool_name": "Bash",
        "tool_input": {"command": command},
    }
    if agent:
        event["agent_id"] = agent
    return event


def decision(out: str) -> tuple[str | None, str]:
    """The permission decision a hook printed (None for none) and its context."""
    try:
        data = cast("dict[str, dict[str, object]]", json.loads(out))
    except ValueError:
        return None, ""
    spec = data.get("hookSpecificOutput", {})
    got = spec.get("permissionDecision")
    return (str(got) if got else None), str(spec.get("additionalContext") or "")


EACH = "30"  # covered calls per process
WORKER = """
import json, sys
sys.path.insert(0, sys.argv[1])
from dsp_route import hook
event, entry = json.loads(sys.argv[2]), {"marker": sys.argv[3]}
for _ in range(int(sys.argv[4])):
    hook._outward_hold(event, entry)
"""


class HookConsumer(Grants):
    """AC-P14-2-11 … -13 and AC-P14-2-9's cover half: a grant asks nothing it covers."""

    no_hooks: ClassVar[bool] = False  # --activate installs the pre-push hook

    @override
    def setUp(self) -> None:
        """No use log either."""
        super().setUp()
        self.uses_log().unlink(missing_ok=True)

    def uses_log(self) -> Path:
        """The route's grant use log."""
        return self.HOME / ".claude/dsp-routes" / f"{self.MK(self.R).stem}.grant-uses"

    def run_hook(self, command: str, agent: str = "") -> str:
        """`route_state.py --hook` on command run in R; its output."""
        event = json.dumps(bash_event(command, self.R, agent))
        return self.hook_out(event).out

    def comment_grant(self) -> None:
        """G1: mr-comment!3, from the user's prompt."""
        self.lead(ended(-100), typed(-50, "comment on PR 3"))
        r = self.grant("outward", "mr-comment!3", "comment on PR 3")
        self.ok("G1 recorded", r.code == 0 and "G1" in r.out, r.out)

    def test_granted_call(self) -> None:
        """A covered lead call goes on with a line; others are asked or denied."""
        asked = self.run_hook("gh pr comment 4 -b ok")
        self.comment_grant()
        got, said = decision(self.run_hook("gh pr comment 3 -b ok"))
        self.ok(
            "the covered call: a line naming G1 and its quote, no decision",
            got is None
            and "`gh pr comment 3 -b ok` is granted by G1" in said
            and '("comment on PR 3") — no ask' in said,
            said,
        )
        rows = self.uses_log().read_text().splitlines()
        self.ok(
            "one use line, of G1",
            len(rows) == 1 and json.loads(rows[0])["grants"] == ["G1"],
            rows,
        )
        got, _ = decision(self.run_hook("gh pr comment 3 -b ok", "aexec-x-1"))
        self.ok("an agent's covered call is denied", got == "deny", got)
        self.ok(
            "an uncovered call: the ask it got with no grant, byte for byte",
            self.run_hook("gh pr comment 4 -b ok") == asked
            and decision(asked)[0] == "ask",
            asked,
        )
        got, _ = decision(
            self.run_hook("gh pr comment 3 -b ok && gh release create v2")
        )
        self.ok("a covered part beside another outward part is asked", got == "ask")
        self.ok(
            "no use logged for the asked or denied calls",
            len(self.uses_log().read_text().splitlines()) == 1,
        )

    def test_substitution_never_lone(self) -> None:
        """AC-P15-2-17: a covered call carrying a substitution bash runs is asked."""
        self.lead(ended(-100), typed(-50, "merge PR 1"))
        r = self.grant("outward", "mr-merge!1", "merge PR 1")
        self.ok("G1 recorded", r.code == 0 and "G1" in r.out, r.out)
        got, said = decision(self.run_hook("gh pr merge 1"))
        self.ok(
            "the plain call: granted by G1, no decision",
            got is None and "`gh pr merge 1` is granted by G1" in said,
            said,
        )
        rows = [
            'gh pr merge 1 "${x:-$(true)}"',
            "gh pr merge 1 <<EOF\n$(true)\nEOF",
            "trap 'gh pr merge 1' EXIT",
        ]
        for command in rows:
            got, said = decision(self.run_hook(command))
            self.ok(f"asked: {command}", got == "ask", said)
        self.ok(f"{len(rows)} rows", rows)

    def test_remote_replaced(self) -> None:
        """AC-P14-2-9: the sole remote's URL replaced, the same call is asked."""
        self.comment_grant()
        _ = self.git("-C", self.R, "remote", "set-url", "origin", URL + "x")
        try:
            got, _ = decision(self.run_hook("gh pr comment 3 -b ok"))
            self.ok("another repository's comment is asked", got == "ask", got)
        finally:
            _ = self.git("-C", self.R, "remote", "set-url", "origin", URL)

    def test_no_live_grant_runs_no_git(self) -> None:
        """With no live grant the hold reads no action: no process starts."""
        from dsp_route import hook

        entry = cast(
            "common.RegistryEntry", cast("object", {"marker": str(self.MK(self.R))})
        )
        event = bash_event("gh pr comment 3 -b ok", self.R)
        out = io.StringIO()
        with (
            mock.patch("subprocess.Popen", side_effect=OSError("no process")) as popen,
            contextlib.redirect_stdout(out),
        ):
            _ = hook._outward_hold(event, entry)  # noqa: SLF001  # pyright: ignore[reportPrivateUsage]
        self.ok(
            "asked, and no process started",
            popen.call_count == 0 and decision(out.getvalue())[0] == "ask",
            f"{popen.call_count} {out.getvalue()}",
        )
        m = self.mk()
        m["grants"] = [{"id": "G1", "kind": "outward", "dropped": None}]
        _ = self.MK(self.R).write_text(json.dumps(m) + "\n")
        with (
            mock.patch("subprocess.Popen", side_effect=OSError("no process")) as popen,
            contextlib.redirect_stdout(io.StringIO()),
        ):
            _ = hook._outward_hold(event, entry)  # noqa: SLF001  # pyright: ignore[reportPrivateUsage]
        self.ok("with a live grant the action is read", popen.call_count > 0)

    def test_concurrent_uses(self) -> None:
        """AC-P14-2-13: two processes, 30 covered calls each: 60 lines, 60 uses."""
        from dsp_route import grants

        self.comment_grant()
        worker = self.write(self.T / "worker.py", WORKER)
        event = json.dumps(bash_event("gh pr comment 3 -b ok", self.R))
        argv = [support.PY, worker, support.SCRIPTS, event, str(self.MK(self.R)), EACH]
        procs = [
            subprocess.Popen(argv, env=self.env, stdout=subprocess.PIPE, text=True)
            for _ in range(2)
        ]
        outs = [p.communicate(timeout=300)[0] for p in procs]
        lines = [s for out in outs for s in out.splitlines()]
        self.ok(
            "60 whole JSON lines, each naming G1",
            len(lines) == 2 * int(EACH)
            and all("granted by G1" in decision(s)[1] for s in lines),
            outs,
        )
        rows = [json.loads(s) for s in self.uses_log().read_text().splitlines()]
        run = str(self.mk()["run"])
        with mock.patch.object(common, "REGISTRY", self.uses_log().parent):
            uses = grants.uses(self.MK(self.R), run)
        self.ok(
            "60 use lines; uses counts 60 for G1",
            len(rows) == 2 * int(EACH) and uses == {"G1": 2 * int(EACH)},
            len(rows),
        )

    def test_never_past_the_push_checks(self) -> None:
        """AC-P14-2-12: a grant clears no push check and no review hold."""
        self.lead(ended(-100), typed(-50, "you can push feat"))
        r = self.grant("outward", "push@feat", "you can push feat")
        self.ok("push@feat recorded", r.code == 0, r.out)
        bare = self.T / "bare" / "r.git"
        _ = self.git("init", "-q", "--bare", bare)
        rewrite = f"url.file://{bare.parent}/.insteadOf"
        _ = self.git("-C", self.R, "branch", "-f", "feat", "main")
        _ = self.git("-C", self.R, "config", rewrite, "https://example.net/o/")
        try:
            env = {"CLAUDECODE": "1", "CLAUDE_CODE_SESSION_ID": SID}
            pushed = self.run_(
                ["git", "push", "-q", "origin", "feat"], cwd=self.R, env=env, merge=True
            )
            self.ok(
                "the pre-push hook blocks an ungated head",
                pushed.code != 0 and "not gated" in pushed.out,
                f"{pushed.code} {pushed.out}",
            )
        finally:
            _ = self.git("-C", self.R, "config", "--unset", rewrite)
        _ = self.guard("ask", self.R, "DSP_SKIP_PUSH_GUARD=1 git push origin feat")
        self.lead(ended(-100), typed(-50, "approve PR 5"))
        r = self.grant("outward", "mr-approve!5", "approve PR 5")
        got, _ = decision(self.run_hook("gh pr review 5 --approve"))
        self.ok("a review no decision covers is still denied", got == "deny", got)

    def forge(self, **fields: object) -> None:
        """G1 rewritten in the marker by hand: fields replace its own."""
        m = self.mk()
        cast("list[dict[str, object]]", m["grants"])[0].update(fields)
        _ = self.MK(self.R).write_text(json.dumps(m) + "\n")

    def test_grant_rechecked_at_use(self) -> None:
        """A grant covers only while its session's transcript holds the user's words.

        The marker is a plain file: a grant written into it by hand was never checked.
        """
        self.comment_grant()
        got, said = decision(self.run_hook("gh pr comment 3 -b ok"))
        self.ok(
            "recorded through --grant from the user's record: no ask",
            got is None and "granted by G1" in said,
            said,
        )
        for what, fields, command in (
            ("a quote in no transcript", {"quote": "you may comment on PR 3"}, "3"),
            ("an item the quote never named", {"item": "!4"}, "4"),
            ("a session with no transcript", {"session": OTHER}, "3"),
            ("no session", {"session": None}, "3"),
        ):
            self.forge(**fields)
            got, said = decision(self.run_hook(f"gh pr comment {command} -b ok"))
            self.ok(f"{what}: asked, no grant line", got == "ask" and not said, said)
            self.reset(time.time() - 3600)
            self.comment_grant()
        (self.HOME / ".claude/projects/p" / f"{SID}.jsonl").unlink()
        got, _ = decision(self.run_hook("gh pr comment 3 -b ok"))
        self.ok("the transcript removed after recording: asked", got == "ask", got)
        self.ok(
            "no use logged for an asked call",
            len(self.uses_log().read_text().splitlines()) == 1,
        )

    def test_grant_window_at_use(self) -> None:
        """A grant covers only within --grant's own window: run, session, record."""
        own = self.HOME / ".claude/projects/p" / f"{SID}.jsonl"
        other = own.with_name(f"{OTHER}.jsonl")
        self.comment_grant()
        m = self.mk()
        m["run_at"] = time.time()
        _ = self.MK(self.R).write_text(json.dumps(m) + "\n")
        got, _ = decision(self.run_hook("gh pr comment 3 -b ok"))
        self.ok("a record said before run_at: asked", got == "ask", got)
        try:
            for what, fields in (
                ("another session holding the quote", {"session": OTHER}),
                ("a said that is not the record's", {"said": "2026-01-01T00:00:00Z"}),
            ):
                self.reset(time.time() - 3600)
                self.comment_grant()
                _ = other.write_bytes(own.read_bytes())
                self.forge(**fields)
                got, _ = decision(self.run_hook("gh pr comment 3 -b ok"))
                self.ok(f"{what}: asked", got == "ask", got)
        finally:
            other.unlink(missing_ok=True)

    def test_lead_marker_edit_denied(self) -> None:
        """The lead's edit tools never write the marker: route_state.py does."""
        marker = self.MK(self.R)
        for tool in ("Write", "Edit"):
            event = bash_event("", self.R)
            event["tool_name"] = tool
            event["tool_input"] = {"file_path": str(marker), "content": "{}"}
            out = self.hook_out(json.dumps(event)).out
            spec = cast("dict[str, dict[str, object]]", json.loads(out or "{}"))
            spec_out = spec.get("hookSpecificOutput", {})
            reason = str(spec_out.get("permissionDecisionReason") or "")
            self.ok(
                f"the lead's {tool} of the marker: denied, naming the marker",
                spec_out.get("permissionDecision") == "deny"
                and str(marker) in reason
                and "never edits the route's marker by hand" in reason,
                out,
            )


TELL = (
    " Grants in force: G1; if this message withdraws or changes one, run --grant-drop "
    "G<n> or a new --grant before acting."
)
REPLY_TELL = (
    " If it answers your question naming outward steps or a budget, record them with "
    '--grant … --quote "<the whole reply>".'
)


class Reports(Grants):
    """AC-P14-2-14, -15: the grants in force in the reports and a message's tells."""

    def state(self) -> str:
        """The round's state the hook injects after a tool call, from scratch."""
        self.unthrottle()
        self.rm(*self.MK(self.R).parent.glob("*.last"))
        event = support.ev("PostToolUse", "s1", '"tool_name":"Read"')
        return context(self.hook_out(event).out)

    def plain(self) -> str:
        """The plain report of the route."""
        return self.py(RS, self.P, "--phase", "1", "--repo", self.R, merge=True).out

    def prompted(self, text: str) -> str:
        """The context the hook adds to the lead's UserPromptSubmit of text."""
        event = support.ev("UserPromptSubmit", "s1", f'"prompt":{json.dumps(text)}')
        return context(self.hook_out(event).out)

    def test_grants_in_force(self) -> None:
        """AC-P14-2-14: each live grant, its quote and uses; no dropped or replaced."""
        self.lead(ended(-100), typed(-50, "comment on PR 3"))
        _ = self.grant("outward", "mr-comment!3", "comment on PR 3")
        log = self.HOME / ".claude/dsp-routes" / f"{self.MK(self.R).stem}.grant-uses"
        row = {"at": 0, "run": str(self.mk()["run"]), "grants": ["G1"], "action": []}
        head = f'G1 mr-comment!3 on {REPO} — "comment on PR 3" ('
        for n in (1, 10, 40):
            _ = self.write(log, (json.dumps(row) + "\n") * n)
            for where, out in (("injected", self.state()), ("plain", self.plain())):
                line = next((s for s in out.splitlines() if head in s), "")
                self.ok(
                    f"{where}, {n} uses: G1's line ends `used {n}×`",
                    line.endswith(f"), used {n}×"),
                    out,
                )
        log.unlink()
        _ = self.grant("outward", "mr-comment!3", "comment on PR 3")
        out = self.state()
        self.ok(
            "a replaced grant is not listed; its replacement is",
            "G1 mr-comment" not in out and "G2 mr-comment!3" in out,
            out,
        )
        args = [self.P, "--phase", "1", "--repo", self.R, "--activate"]
        _ = self.py(RS, *args, "--grant-drop", "G2", session=SID, merge=True)
        for where, out in (("injected", self.state()), ("plain", self.plain())):
            self.ok(
                f"{where}: a dropped grant is not listed", "mr-comment!3" not in out
            )

    def test_prompt_tells(self) -> None:
        """AC-P14-2-15: the in-force tell with a live grant; a permission's nudge."""
        out = self.prompted("carry on")
        self.ok("no grant: no tell", "Grants in force" not in out, out)
        out = self.prompted("you can push feat-x")
        self.ok(
            "the nudge names the verb and quotes the sentence",
            out.endswith(
                " It names push; if it grants them for the route, record --grant "
                'outward … --quote "you can push feat-x" now.'
            ),
            out,
        )
        out = self.prompted("don't push feat-x")
        self.ok("a refusal: no nudge", "It names" not in out, out)
        self.lead(ended(-100), typed(-50, "comment on PR 3"))
        _ = self.grant("outward", "mr-comment!3", "comment on PR 3")
        out = self.prompted("carry on")
        self.ok("a live grant: the tell ends the line", out.endswith(TELL), out)

    def test_reply_nudge(self) -> None:
        """AC-P15-3-17: a bare reply gets the reply tell; one with doubt gets none."""
        out = self.prompted("proceed")
        self.ok("proceed: the reply tell", out.endswith(REPLY_TELL), out)
        out = self.prompted("no, wait")
        self.ok("no, wait: no tell", "answers your question" not in out, out)
        out = self.prompted("you can push feat-x")
        self.ok("a nudged permission: no reply tell", "answers your" not in out, out)
