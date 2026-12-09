# SPDX-License-Identifier: MIT
"""`dsp_route/grants.py`: the outward action a grant names, and its place in the layers.

A grant is matched on a concrete repository: the canonical `host[:port]/path` of a push
URL, with no scheme, user, default port or `.git`; a local path names no repository.
"""

import tomllib
from typing import cast

import support

PYPROJECT = support.PLUGIN.parents[1] / "pyproject.toml"
VERB_COUNT = 18  # the closed set of outward verbs

# (url, canonical form): one row per URL syntax git reads
CANONICAL: list[tuple[str, str | None]] = [
    ("https://User@Example.NET:443/o/r.git", "example.net/o/r"),
    ("git@example.net:o/r.git", "example.net/o/r"),
    ("ssh://git@example.net:22/o/r", "example.net/o/r"),
    ("ssh://example.net:2222/o/r", "example.net:2222/o/r"),
    ("http://example.net:80/o/r/", "example.net/o/r"),
    ("git://example.net:9418/o/r.git", "example.net/o/r"),
    ("https://example.net:8443/o/r", "example.net:8443/o/r"),
    ("git@example.net:/o/r.git", "example.net/o/r"),
    ("https://example.net", "example.net"),
    ("https://[2001:DB8::1]:8443/o/r", "[2001:db8::1]:8443/o/r"),
    ("https://example.net:port/o/r", None),
    ("https:///o/r", None),
    ("/srv/r.git", None),
    ("file:///srv/r", None),
    ("./r", None),
    ("r", None),
    ("C:/srv/r", None),
]


class Canonical(support.Sandbox):
    """`canonical`: one repository, however its URL spells it."""

    def test_canonical(self) -> None:
        """Each URL form gives host[:port]/path, a local path None."""
        from dsp_route import grants  # lazy, as the hook imports it (TID253)

        for url, want in CANONICAL:
            got = grants.canonical(url)
            self.ok(f"canonical({url}) is {want}", got == want, got)

    def test_action(self) -> None:
        """Action holds verb, repo, ref and item; VERBS is the closed set of 18."""
        from dsp_route import grants

        a = grants.Action("push", "example.net/o/r", "main", None)
        self.ok(
            "Action's fields: verb, repo, ref, item",
            a._fields == ("verb", "repo", "ref", "item"),
            a._fields,
        )
        self.ok(
            f"VERBS: {len(grants.VERBS)} names, push among them",
            len(grants.VERBS) == VERB_COUNT and a.verb in grants.VERBS,
            sorted(grants.VERBS),
        )


class Layers(support.Sandbox):
    """AC-P14-2-33: grants has its own import layer and loads lazily."""

    def test_layer(self) -> None:
        """Grants sits alone between the activate… and commands… layers; TID253."""
        tool = cast(
            "dict[str, dict[str, object]]",
            tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))["tool"],
        )
        contracts = cast("list[dict[str, object]]", tool["importlinter"]["contracts"])
        layers = next(
            cast("list[str]", c["layers"])
            for c in contracts
            if c.get("type") == "layers"
        )
        at = {name: i for i, layer in enumerate(layers) for name in layer.split(" | ")}
        here = at.get("grants", -1)
        self.ok(
            f"layers: {len(layers)}; grants alone at {here}, between activate "
            f"({at.get('activate')}) and commands ({at.get('commands')})",
            here >= 0
            and layers[here] == "grants"
            and at.get("activate") == here - 1
            and at.get("commands") == here + 1,
            layers,
        )
        ruff = cast("dict[str, dict[str, dict[str, list[str]]]]", tool["ruff"])
        banned = ruff["lint"]["flake8-tidy-imports"]["banned-module-level-imports"]
        self.ok("dsp_route.grants loads lazily (TID253)", "dsp_route.grants" in banned)


SHAPED = "push, open a PR and assign it to me"
THREE = "you can push or force-push, update the PR description"
# (kind, scope, quote, its whole record when another, the rule that refuses or None)
QUOTES: list[tuple[str, str, str, str | None, int | None]] = [
    ("outward", "push@feat", SHAPED, None, None),
    ("outward", "mr-create@feat", SHAPED, None, None),
    ("outward", "mr-edit@feat", SHAPED, None, None),
    ("outward", "push@feat", THREE, None, None),
    ("outward", "force-push@feat", THREE, None, None),
    ("outward", "mr-edit@feat", THREE, None, None),
    ("outward", "force-push@feat", "you can push", None, 4),  # never implied
    ("budget", "standing", "i give you now my ok for the costs", None, None),
    ("budget", "125M", "Go, 100M, ceiling 125M", None, None),
    ("outward", "push@feat", "don't push yet", None, 2),
    ("outward", "push@feat", "you can't push", None, 2),
    ("outward", "push@feat", "should I push?", None, 2),
    ("outward", "push@feat", "Push? No, fix it first.", None, 2),
    ("outward", "push@feat", "push to main", "Never do this, e.g. push to main", 2),
    ("outward", "push@feat", "push", "Should we:\npush\nor fix the tests?", 2),
    ("outward", "push@feat", "push?", None, 2),
    ("outward", "push@feat", "push", "please push the branch", 1),  # a cut
    ("outward", "push@feat", "the branch is ready to push", None, 3),
    ("outward", "push@feat", "Fix it. Push", "Fix it. Push. Thanks", None),  # a run
]
# (scope, quote, the rule that refuses or None), main "main" and default "trunk"
WIDEN: list[tuple[str, str, int | None]] = [
    ("mr-merge@feat", "go ahead and push", 4),  # a verb the quote does not name
    ("push@main", "go ahead and push", 4),
    ("push@main", "push to main", None),
    ("push@trunk", "go ahead and push", 4),
    ("push@trunk", "push to trunk", None),
    ("push@feat-*", "push the feature branches", 5),  # no set of targets in words
    ("push@feat-*", "push every feat branch", None),
    ("push@f*", "push every branch", 5),  # a 1-character head
    ("push@ma*", "push all branches", 5),  # matches main
    ("push@Tr*", "push all branches", 5),  # matches the default branch
    ("push@mas*", "push all branches", 5),  # matches master
    ("tag-push@v1*", "push all the v1 tags to every branch", 5),  # a tag glob
    ("mr-comment!12", "comment on the PR", 4),  # an item number not named
    ("mr-comment!12", "comment on PR 12", None),
    ("upstream:push@feat", "push feat", 4),  # a remote not named
    ("upstream:push@feat", "push feat to upstream", None),
    ("push@refs/heads/main", "push it", 4),  # the real name is main
    ("push@refs/heads/feat", "push it", None),
    ("tag-push@refs/tags/v*", "push all the v1 tags to every branch", 5),  # a tag
    ("push@refs/tags/v1*", "push all the v1 tags to every branch", 5),  # a tag
    ("push@refs/heads/ma*", "push all branches", 5),  # matches main
]
ROUTE = ["example.net/o/r"]  # the route repository's canonical push URL
POST = "post the comment through the api"
# (scope, quote, the route's repos, the rule that refuses or None)
WRITES: list[tuple[str, str, list[str], int | None]] = [
    ("http-write@far.example.net/x", "go ahead and post the results", [], 4),
    ("http-write@far.example.net/x", "post the results to far.example.net", [], None),
    (
        "http-write@far.example.net/x",
        "post them to https://far.example.net/x",
        [],
        None,
    ),
    ("http-write@far.example.net:8080/x", "post it to far.example.net", [], None),
    ("http-write@far.example.net:8080/x", "post it to far.example.net:8080", [], None),
    ("http-write@far.example.net:8080/x", "post it to far.example.net:9090", [], 4),
    ("http-write@far.example.net/x", "post it to far.example.net.example.org", [], 4),
    ("http-write@far.example.net/x", "post it to near.far.example.net", [], 4),
    ("api-write@repos/other/repo/issues", POST, ROUTE, 4),
    ("api-write@repos/o/r/issues", POST, ROUTE, None),
    ("api-write@repos/O/R/issues", POST, ROUTE, None),
    ("api-write@projects/o%2Fr/issues", POST, ROUTE, None),
    ("api-write@repos/o/r-x/issues", POST, ROUTE, 4),  # another repo, same head
    ("api-write@repos/o/r/issues", POST, [], 4),  # no route repo given
    (
        "api-write@repos/other/repo/issues",
        f"{POST} to /repos/other/repo/issues",
        [],
        None,
    ),
]
# (scope, the remote and target read, or the refusal's words)
SCOPES: list[tuple[str, str]] = [
    ("origin:push,mr-create@feat", "origin @feat push,mr-create"),
    ("http-write@example.net:8080/hook", "None @example.net:8080/hook http-write"),
    ("issue-create", "None None issue-create"),
    ("mr-edit#4", "None #4 mr-edit"),
    ("pull@feat", "unknown verb"),
    ("push", "takes a target"),
    ("push!3", "takes a target"),
    ("issue-create@feat", "takes no target"),
    ("origin:http-write@example.net/hook", "takes no remote"),
    (":push@feat", "names no remote"),
    ("push@refs/heads/feat", "None @feat push"),
    ("tag-push@refs/tags/v1", "None @v1 tag-push"),
    ("push@refs/remotes/x", "a branch or tag name"),
    ("push@refs/heads/refs/tags/v1", "a branch or tag name"),
    ("mr-edit@refs/pull/3/head", "a branch or tag name"),
    ("http-write@far.example.net/*", "no glob"),
    ("api-write@repos/o/r/*", "no glob"),
    ("api-write@repos/o/r/../../x/y/issues", "dot segment"),
    ("api-write@projects/o%2Fr%2F%2e%2e/issues", "dot segment"),
    ("http-write@/x", "@<host[:port]>/<path>"),
    ("push,api-write@feat", "granted alone"),
]


def quote_check(
    kind: str, scope: str, quote: str, record: str | None, default: str = "main"
) -> str | None:
    """grants.check_quote's refusal of quote for scope, its record quote itself."""
    from dsp_route import grants

    s = grants.parse_scope(kind, scope)
    if isinstance(s, str):
        return f"scope refused: {s}"
    record = quote if record is None else record
    return grants.check_quote(s, quote, record, main="main", default=default)


def write_check(scope: str, quote: str, repos: list[str]) -> str | None:
    """grants.check_quote's refusal of an outward quote, the route's repos given."""
    from dsp_route import grants

    s = grants.parse_scope("outward", scope)
    if isinstance(s, str):
        return f"scope refused: {s}"
    return grants.check_quote(s, quote, quote, main="main", default="main", repos=repos)


def refused_by(got: str | None, rule: int | None) -> bool:
    """Whether got is no refusal for rule None, else a refusal naming rule."""
    return got is None if rule is None else (got or "").startswith(f"rule {rule}: ")


class QuoteProbes(support.Sandbox):
    """AC-P14-2-6, AC-P14-2-8: a quote grants exactly the scope it names."""

    def test_quotes(self) -> None:
        """Each accepted row passes; each refusal names its rule (AC-P14-2-6)."""
        for kind, scope, quote, record, rule in QUOTES:
            got = quote_check(kind, scope, quote, record)
            self.ok(f"{scope} ← {quote!r}: rule {rule}", refused_by(got, rule), got)

    def test_never_widen(self) -> None:
        """A grant never reaches past the quote's words (AC-P14-2-8)."""
        for scope, quote, rule in WIDEN:
            got = quote_check("outward", scope, quote, None, default="trunk")
            self.ok(f"{scope} ← {quote!r}: rule {rule}", refused_by(got, rule), got)

    def test_write_destinations(self) -> None:
        """A write's quote names its host, or its API path unless the route repo's."""
        for scope, quote, repos, rule in WRITES:
            got = write_check(scope, quote, repos)
            self.ok(f"{scope} ← {quote!r}: rule {rule}", refused_by(got, rule), got)

    def test_scopes(self) -> None:
        """parse_scope reads the remote before the first `:` unless an `@` is there."""
        from dsp_route import grants

        for scope, want in SCOPES:
            s = grants.parse_scope("outward", scope)
            got = (
                s
                if isinstance(s, str)
                else f"{s.remote} {s.target} {','.join(s.verbs)}"
            )
            self.ok(f"{scope} → {want}", want in got, got)
        for scope in ("standing", "12.5M"):
            s = grants.parse_scope("budget", scope)
            self.ok(f"budget {scope}", not isinstance(s, str) and s.target == scope, s)
        for kind, scope in (("budget", "12"), ("budget", "lots"), ("deploy", "x")):
            s = grants.parse_scope(kind, scope)
            self.ok(f"{kind} {scope} refused", isinstance(s, str), s)

    def test_sentences(self) -> None:
        """A sentence ends after `.` `!` `?` `;` or at a newline."""
        from dsp_route import grants

        got = grants.sentences("One. Two!\nthree; four? five")
        want = ["One.", "Two!", "three;", "four?", "five"]
        self.ok("five sentences", got == want, got)


class VerbTables(support.Sandbox):
    """AC-P14-2-34: every verb has the words that name it.

    The other half, every verb the outward readers' map yields is in VERBS, is
    test_held_action.py's HeldAction.test_mapped_verbs.
    """

    def test_verb_words(self) -> None:
        """Each VERBS member and budget has a VERB_WORDS pattern."""
        from dsp_route import grants

        missing = sorted((grants.VERBS | {"budget"}) - grants.VERB_WORDS.keys())
        self.ok(
            f"VERBS {len(grants.VERBS)}, with words {len(grants.VERB_WORDS)}",
            len(grants.VERBS) > 0 and not missing,
            missing,
        )


class Unanswered(support.Sandbox):
    """A timed-out question or one with no selected option grants nothing."""

    def test_unanswered(self) -> None:
        """The away notice, read from the constant, and an empty answer are refused."""
        from dsp_route import grants

        said = "Your questions have been answered: "
        rows: list[tuple[str, dict[str, object], str | None]] = [
            (
                f"{said} you {grants.AWAY_NOTICE} the keyboard",
                {"Q": "Yes"},
                "timed out",
            ),
            (said, {"Q": ""}, "no option was selected"),
            (said, {"Q": ["", " "]}, "no option was selected"),
            (said, {}, "no option was selected"),
            (said, {"Q": "Yes"}, None),
            (said, {"Q": ["", "Push"]}, None),
        ]
        for text, answers, want in rows:
            got = grants.unanswered(text, answers)
            ok = got is None if want is None else want in (got or "")
            self.ok(f"{answers} → {want}", ok, got)


def outward_grant(
    gid: str, verb: str, ref: str | None, item: str | None, **extra: object
) -> dict[str, object]:
    """A live outward grant on example.net/o/r, as --grant stores it."""
    pattern = ref or item or ""
    return {
        "id": gid,
        "kind": "outward",
        "verb": verb,
        "repos": ["example.net/o/r"],
        "ref": ref,
        "item": item,
        "class": any(c in pattern for c in "*?["),
        "dropped": None,
        "replaced_by": None,
        **extra,
    }


class Covered(support.Sandbox):
    """AC-P14-2-10, the `covered` half: every action of a call, exactly as granted."""

    def test_covered(self) -> None:
        """Each call is covered by the ids of the grants named, or by none."""
        from dsp_route import grants

        repo, other = "example.net/o/r", "example.net/o/other"
        marker: dict[str, object] = {
            "grants": [
                outward_grant("G1", "mr-comment", None, "!3"),
                outward_grant("G2", "push", "feat-*", None),
                outward_grant("G3", "push", "feat", None),
                outward_grant("G4", "mr-edit", None, "@feat"),
                outward_grant("G5", "mr-close", None, "!3", dropped="2026-01-01"),
                outward_grant("G6", "mr-merge", None, "!3", replaced_by="G7"),
                {"id": "G8", "kind": "budget", "ceiling": 9.0},
            ]
        }
        a = grants.Action
        rows: list[tuple[str, list[grants.Action | None], list[str] | None]] = [
            ("a granted comment", [a("mr-comment", repo, None, "!3")], ["G1"]),
            ("no action", [], None),
            ("a None action", [a("mr-comment", repo, None, "!3"), None], None),
            (
                "two destinations, a grant for one",
                [a("push", repo, "feat", None), a("push", repo, "release", None)],
                None,
            ),
            (
                "a second push URL no grant names",
                [a("push", repo, "feat", None), a("push", other, "feat", None)],
                None,
            ),
            ("an @feat grant against !3", [a("mr-edit", repo, None, "!3")], None),
            ("the @feat item itself", [a("mr-edit", repo, None, "@feat")], ["G4"]),
            (
                "a class grant: feat-* covers feat-x",
                [a("push", repo, "feat-x", None)],
                ["G2"],
            ),
            ("a class grant never covers main", [a("push", repo, "main", None)], None),
            ("no verb implies another", [a("force-push", repo, "feat", None)], None),
            ("a dropped grant", [a("mr-close", repo, None, "!3")], None),
            ("a replaced grant", [a("mr-merge", repo, None, "!3")], None),
            (
                "two actions, two grants",
                [a("push", repo, "feat", None), a("mr-comment", repo, None, "!3")],
                ["G3", "G1"],
            ),
        ]
        for what, actions, want in rows:
            got = grants.covered(actions, marker)
            self.ok(f"{what} → {want}", got == want, got)
