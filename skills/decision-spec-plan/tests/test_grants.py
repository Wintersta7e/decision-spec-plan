# SPDX-License-Identifier: MIT
"""`dsp_route/grants.py`: the outward action a grant names, and its place in the layers.

A grant is matched on a concrete repository: the canonical `host[:port]/path` of a push
URL, with no scheme, user, default port or `.git`; a local path names no repository.
"""

import ast
from pathlib import Path
from typing import cast

import support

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
        tool = support.pyproject_tool(self)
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
        for kind, scope in (("budget", "lots"), ("deploy", "x")):
            s = grants.parse_scope(kind, scope)
            self.ok(f"{kind} {scope} refused", isinstance(s, str), s)

    def test_sentences(self) -> None:
        """A sentence ends after `.` `!` `?` `;` or at a newline."""
        from dsp_route import grants

        got = grants.sentences("One. Two!\nthree; four? five")
        want = ["One.", "Two!", "three;", "four?", "five"]
        self.ok("five sentences", got == want, got)


# (kind, scope, (verbs, targets) read, or the refusal's words)
FIELD_SCOPES: list[tuple[str, str, tuple[tuple[str, ...], tuple[str, ...]] | str]] = [
    ("outward", "push, mr-merge@x", (("push", "mr-merge"), ("@x",))),
    ("outward", "push,release @main", (("push", "release"), ("@main",))),
    ("outward", "mr-close!211,!212", (("mr-close",), ("!211", "!212"))),
    ("outward", "mr-close!211 , !212", (("mr-close",), ("!211", "!212"))),
    ("outward", "mr-close#211", (("mr-close",), ("#211",))),
    ("outward", "issue-create", (("issue-create",), ())),
    ("outward", "issue-close!5", "issue-close takes #<n> or @<branch>"),
    ("outward", "mr-merge!5,@x", "one sigil"),
    ("outward", "api-write@a,@b", "api-write takes one target"),
    ("outward", "fix the CI and take care of PRs on remote", "unknown verb"),
    ("outward", "take care of PRs on remote as well", "unknown verb"),
    ("budget", "90", (("budget",), ("90M",))),
]
# (scope, quote, rule): a target list is checked target by target
LIST_QUOTES: list[tuple[str, str, int | None]] = [
    ("push@main,@feat", "push feat", 4),
    ("push@main,@feat", "push feat and main", None),
    ("mr-merge@x,@deps/*", "merge x and deps", 5),
    ("mr-close!211,!212", "close PRs #211 and #212", None),
    ("mr-close!211,!212", "close PR #211", 4),
]


class ScopeGrammar(support.Sandbox):
    """A grant scope takes verb and target lists, spaced commas, `#` on a PR verb."""

    def test_field_rows(self) -> None:
        """Each field scope parses to its verbs and targets, or is refused."""
        from dsp_route import grants

        for kind, scope, want in FIELD_SCOPES:
            s = grants.parse_scope(kind, scope)
            got = s if isinstance(s, str) else (s.verbs, s.targets)
            ok = (
                want in got
                if isinstance(want, str) and isinstance(got, str)
                else (got == want)
            )
            self.ok(f"{kind} {scope} → {want}", ok, got)

    def test_list_rules(self) -> None:
        """Rule 4's item and branch check and rule 5's glob check read every target."""
        for scope, quote, rule in LIST_QUOTES:
            got = quote_check("outward", scope, quote, None)
            self.ok(f"{scope} ← {quote!r}: rule {rule}", refused_by(got, rule), got)

    def test_mr_item(self) -> None:
        """`#<n>` on a PR verb is read as `!<n>`; any other item is kept."""
        from dsp_route import grants

        rows = [
            ("mr-close", "#211", "!211"),
            ("mr-merge", "!5", "!5"),
            ("issue-close", "#5", "#5"),
            ("mr-edit", "@feat", "@feat"),
            ("mr-edit", None, None),
        ]
        for verb, item, want in rows:
            got = grants.mr_item(verb, item)
            self.ok(f"{verb} {item} → {want}", got == want, got)


SWEEP = "push and merge the dep sweep PR, then cut the 2.2.2 release"
# (scope, rule) for SWEEP: a version is one word, a release names its tag
SWEEP_SCOPES: list[tuple[str, int | None]] = [
    ("push@deps/sweep", None),
    ("mr-merge@deps/sweep", None),
    ("release@v2.2.2", None),
    ("release@2.2.2", None),
    ("mr-merge!7", 4),
    ("delete-ref@deps/sweep", 4),
    ("mr-close@deps/sweep", 4),
    ("tag-push@v2.2.2", 4),
    ("force-push@deps/sweep", 4),
    ("release@v2.2", 4),
]
GRANTED = "approval for push + release granted;"
# (scope, quote, rule): approval and granted permit the step, doubt still refuses
PERMIT_QUOTES: list[tuple[str, str, int | None]] = [
    ("push,release@main", GRANTED, 4),  # permitted, but main is never named
    ("push@feat", "approval for the push to feat granted;", None),
    ("release@v1.2.0", "approval for release v1.2.0 granted;", None),
    ("push@main", "approval for the push to main granted", None),
    ("push@feat", "You have my approval to push feat.", None),
    ("push@feat", "approval not granted", 2),
    ("push@feat", "the push to feat is not granted", 2),
    ("push@feat", "the push still needs your approval", 2),
    ("push@feat", "the push to feat still needs your approval", 2),
    ("push@feat", "approval pending", 2),
    ("push@feat", "the push to feat: approval pending", 2),
    ("release@v1.2.0", "release requires approval", 2),
    ("release@v1.2.0", "release v1.2.0 requires approval", 2),
    ("push@feat", "approval denied", 2),
    ("push@feat", "push to feat: approval denied", 2),
    ("push@feat", "push not granted", 2),
    ("push@feat", "Granted, push feat.", None),
    ("push@feat", "With my approval: push to feat.", None),
    ("push@feat", "approval is granted to push feat", None),
]


class QuoteDeltas(support.Sandbox):
    """The user's words: a version, a yes before an order, a tag a release names."""

    def test_permission_words(self) -> None:
        """`approval` and `granted` permit a step; a doubt beside them still refuses."""
        for scope, quote, rule in PERMIT_QUOTES:
            got = quote_check("outward", scope, quote, None)
            self.ok(f"{scope} ← {quote!r}: rule {rule}", refused_by(got, rule), got)

    def test_version_split(self) -> None:
        """`2.2.2` is no sentence end: a quote cut inside it is no whole sentence."""
        for scope, rule in SWEEP_SCOPES:
            got = quote_check("outward", scope, SWEEP, None)
            self.ok(f"{scope} ← sweep: rule {rule}", refused_by(got, rule), got)
        cut = "push and merge the dep sweep PR, then cut the 2."
        got = quote_check("outward", "push@deps/sweep", cut, SWEEP)
        self.ok("the quote cut inside 2.2.2: rule 1", refused_by(got, 1), got)

    def test_sentences_version(self) -> None:
        """A sentence ends after `!?;` always, after `.` unless a digit follows it."""
        from dsp_route import grants

        for text, want in SPLITS:
            got = grants.sentences(text)
            self.ok(f"{text!r} → {want}", got == want, got)

    def test_no_space_stop(self) -> None:
        """A stop with no space after it still ends a sentence: no verb crosses it."""
        for kind, scope, quote, record, rule in NO_SPACE_QUOTES:
            got = quote_check(kind, scope, quote, record)
            self.ok(f"{scope} ← {quote!r}: rule {rule}", refused_by(got, rule), got)


# (text, its sentences)
SPLITS: list[tuple[str, list[str]]] = [
    ("cut 2.2.2 now. Then push;next", ["cut 2.2.2 now.", "Then push;", "next"]),
    ("release 2.2.2 now", ["release 2.2.2 now"]),
    ("release v2.2.2. push main", ["release v2.2.2.", "push main"]),
    ("no push;merge #5", ["no push;", "merge #5"]),
    ("don't merge #5.push main", ["don't merge #5.", "push main"]),
    ("not yet!push main", ["not yet!", "push main"]),
    (
        "post it to far.example.net. Then stop",
        ["post it to far.example.net.", "Then stop"],
    ),
]
# (kind, scope, quote, its whole record when another, the rule that refuses or None)
NO_SPACE_QUOTES: list[tuple[str, str, str, str | None, int | None]] = [
    ("outward", "push@feat", "no push;merge #5", None, 2),
    ("budget", "12", "Go, budget 12M", None, None),
    ("budget", "12", "Go, budget 20M", None, 4),
    # rule 1 cuts a record only before whitespace: a quote never ends inside a word
    ("outward", "mr-merge!5", "merge #5", "no push;merge #5", 1),
    ("outward", "push@feat", "push to api.v2.", "push to api.v2.example.com", 1),
    ("outward", "push@feat", "push to s3.", "push to s3.example.com", 1),
    ("outward", "push@feat", "push feat.", "push feat. Thanks", None),
]


# (text, scope, whether its words pair every verb with every target)
TYPED_STEPS: list[tuple[str, str, bool]] = [
    ("merge and close PRs 5 and 6", "mr-close!5", True),
    ("merge and close PRs 5 and 6", "mr-close!6", True),
    ("merge and close PRs 5 and 6", "mr-merge!5", False),
    ("merge and close PRs 5 and 6", "mr-merge!6", False),
    ("close PRs #211, #212 and #214", "mr-close!211,!212,!214", True),
    ("merge PR #5 and close PR #6", "mr-merge!5", True),
    ("merge PR #5 and close PR #6", "mr-close!5", False),
    ("merge PR #5, then close PR #6", "mr-close!6", True),
    ("merge PR #5, then close PR #6", "mr-merge!6", False),
]
CROSS = "merge PR #218 and close PRs #211 and #212 for this route"
# (the words, typed or asked, a scope, whether they grant it): AC-P15-3-7 and -22
CROSS_PAIRS: list[tuple[str, str, bool]] = [
    (CROSS, "mr-merge!218", True),
    (CROSS, "mr-close!211", True),
    (CROSS, "mr-close!212", True),
    (CROSS, "mr-close!218", False),
    (CROSS, "mr-merge!211", False),
    ("merge PR #5 and close PR #6", "mr-merge!5", True),
    ("merge PR #5 and close PR #6", "mr-close!6", True),
    ("merge PR #5 and close PR #6", "mr-close!5", False),
    ("merge PR #5 and close PR #6", "mr-merge!6", False),
]
# a question whose step names no target of its own grants nothing, for any scope
UNPAIRED_QUESTIONS: list[tuple[str, list[str]]] = [
    ("push and merge feat", ["push@feat", "mr-merge@feat"]),
    ("merge PR #5 and delete its branch", ["mr-merge!5", "delete-ref@feat"]),
]


def reply_check(scope: str, asked: str, reply: str = "yes") -> str | None:
    """grants.check_reply's refusal of reply, its whole record, to the text asked."""
    from dsp_route import grants

    s = grants.parse_scope("outward", scope)
    if isinstance(s, str):
        return f"scope refused: {s}"
    return grants.check_reply(
        s, reply, reply, asked, main="main", default="main", repos=ROUTE
    )


class Pairing(support.Sandbox):
    """A typed verb grants only the target its own step names."""

    def test_typed_steps(self) -> None:
        """Steps split before an action word only; a step pairs its verb and target."""
        from dsp_route import grants

        for text, scope, paired in TYPED_STEPS:
            s = grants.parse_scope("outward", scope)
            assert not isinstance(s, str), s
            got = grants.unpaired(s, text, borrowed=False)
            ok = got is None if paired else "do not pair" in (got or "")
            self.ok(f"{scope} ← {text!r}: paired {paired}", ok, got)

    def test_cross_pair(self) -> None:
        """AC-P15-3-7: a yes grants each verb only the targets its own step names."""
        for text, scope, paired in CROSS_PAIRS:
            got = reply_check(scope, f"Can I {text}?")
            ok = got is None if paired else (got or "").startswith("rule R: ")
            self.ok(f"{scope} ← yes to {text!r}: granted {paired}", ok, got)
        for text, scopes in UNPAIRED_QUESTIONS:
            for scope in scopes:
                got = reply_check(scope, f"Can I {text}?")
                self.ok(
                    f"{scope} ← yes to {text!r}: nothing granted",
                    "does not pair" in (got or ""),
                    got,
                )

    def test_one_pairing_function(self) -> None:
        """AC-P15-3-24: typed words and a borrowed question prove the same pairs.

        One pairing function: `unpaired` is called from rule 4 and from the reply
        rule, and the step separator is used in one place only.
        """
        from dsp_route import grants

        for text, scope, paired in CROSS_PAIRS:
            typed = quote_check("outward", scope, text, None)
            borrowed = reply_check(scope, f"Can I {text}?")
            self.ok(
                f"{scope} ← {text!r}: typed and borrowed agree ({paired})",
                (typed is None) is paired and (borrowed is None) is paired,
                (typed, borrowed),
            )
        tree = ast.parse(Path(grants.__file__).read_text())
        callers: set[str] = set()
        splits = 0
        for fn in ast.walk(tree):
            if not isinstance(fn, ast.FunctionDef):
                continue
            for node in ast.walk(fn):
                func = node.func if isinstance(node, ast.Call) else None
                if isinstance(func, ast.Name) and func.id == "unpaired":
                    callers.add(fn.name)
                if isinstance(node, ast.Name) and node.id == "STEP_SPLIT":
                    splits += 1
        print(f"unpaired call sites: {sorted(callers)}")  # noqa: T201
        self.ok("unpaired has callers", len(callers) > 0)
        self.ok(
            "unpaired called from rule 4 and the reply rule",
            callers == {"_named_error", "check_reply"},
            callers,
        )
        self.ok("one step split", splits == 1, splits)


class GrammarText(support.Sandbox):
    """AC-P15-3-2: the grammar is one text, carried whole wherever a scope is taught."""

    def test_carriers(self) -> None:
        """`route_state.py --help` and execution.md carry SCOPE_GRAMMAR, whitespace cut.

        Cut, not folded: argparse wraps a help line after a hyphen (`delete-` `ref`).
        """
        from dsp_route import grants

        want = "".join(grants.SCOPE_GRAMMAR.split())
        execution = support.PLUGIN / "references" / "execution.md"
        carriers = {
            "route_state.py --help": self.py(support.RS, "--help").out,
            "execution.md": execution.read_text(encoding="utf-8"),
        }
        for name, text in carriers.items():
            self.ok(f"{name} carries the grammar", want in "".join(text.split()))
        print(f"carriers checked: {len(carriers)}")  # noqa: T201
        self.ok("carriers checked", len(carriers) > 0)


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


# (kind, a scope, a pair outside it): one scope per verb of VERBS and budget
ROUND_TRIP: list[tuple[str, str, str]] = [
    ("outward", "push@feat", "push@other"),
    ("outward", "force-push@feat", "force-push@other"),
    ("outward", "tag-push@v1.2.0", "tag-push@v1.2"),
    ("outward", "delete-ref@old", "delete-ref@feat"),
    ("outward", "mr-create@feat", "mr-create@other"),
    ("outward", "mr-edit!5", "mr-edit!6"),
    ("outward", "mr-comment#5", "mr-comment!6"),
    ("outward", "mr-approve@feat", "mr-approve@other"),
    ("outward", "mr-merge!5", "mr-merge!55"),
    ("outward", "mr-close!5,!6", "mr-close!7"),
    ("outward", "issue-create", "issue-close#7"),
    ("outward", "issue-edit#7", "issue-edit#8"),
    ("outward", "issue-comment#7", "issue-comment#8"),
    ("outward", "issue-close@feat", "issue-close@other"),
    ("outward", "ci-run@feat", "ci-run@other"),
    ("outward", "release@v1.2.0", "release@v1.3.0"),
    ("outward", "api-write@repos/other/repo/labels", "api-write@repos/other/repo"),
    ("outward", "http-write@far.example.net/hook", "http-write@near.example.net/hook"),
    ("outward", "upstream:push@feat,@dev", "upstream:push@other"),
    ("outward", "mr-merge,mr-close!5,!6", "mr-merge!7"),
    ("budget", "90M", "50M"),
    ("budget", "standing", "90M"),
]


class RoundTrip(support.Sandbox):
    """AC-P15-3-8: a yes to the printed question grants exactly the scope it asks."""

    def reply(self, kind: str, scope: str, asked: str) -> str | None:
        """grants.check_reply's refusal of a bare "Yes" to asked, for scope."""
        from dsp_route import grants

        s = grants.parse_scope(kind, scope)
        if isinstance(s, str):
            return f"scope refused: {s}"
        return grants.check_reply(
            s, "Yes", "Yes", asked, main="main", default="main", repos=ROUTE
        )

    def test_round_trip(self) -> None:
        """Each scope, each of its pairs alone, granted; a pair outside it refused."""
        from dsp_route import grants

        cues = grants._words(grants.QUESTION_CUES)  # noqa: SLF001  # pyright: ignore[reportPrivateUsage]
        verbs: set[str] = set()
        for kind, scope, outside in ROUND_TRIP:
            s = grants.parse_scope(kind, scope)
            assert not isinstance(s, str), s
            q = grants.ask_text(s)
            self.ok(f"{scope}: {q!r} grants it", self.reply(kind, scope, q) is None)
            self.ok(f"{scope}: no doubt in {q!r}", not cues.search(q), q)
            remote = f"{s.remote}:" if s.remote else ""
            for verb, target in grants.pairs(s):
                one = target if kind == "budget" else f"{remote}{verb}{target}"
                got = self.reply(kind, one, q)
                self.ok(f"{scope}: {one} alone granted", got is None, got)
                verbs.add(verb)
            got = self.reply(kind, outside, q)
            self.ok(f"{scope}: {outside} refused", got is not None, got)
        print(f"{len(verbs)} verbs round-tripped: {sorted(verbs)}")  # noqa: T201
        self.ok(
            "every verb and budget exercised",
            len(verbs) > 0 and verbs == {*grants.VERBS, "budget"},
            sorted(verbs),
        )

    def test_step_words(self) -> None:
        """Each verb's STEP_WORDS phrase holds its own VERB_WORDS."""
        from dsp_route import grants

        self.ok(
            "a phrase per verb and budget",
            set(grants.STEP_WORDS) == {*grants.VERBS, "budget"},
            sorted(grants.STEP_WORDS),
        )
        for verb, phrase in grants.STEP_WORDS.items():
            self.ok(f"{verb}: {phrase!r}", grants.VERB_WORDS[verb].search(phrase))


FX_Q = "Can I push to branch feature-x for this route?"
PAIR_Q = "Can I push to branch feature-x and feature-y for this route?"
TWO_Q = "Can I push to branch feature-x, and publish release v1.10.0 for this route?"
MERGE_Q = "Can I merge pull request #5 and #6 for this route?"
FIELD_Q = (
    "Can I push branch feature-x to origin, merge its pull request into main, and "
    "publish release v1.10.0 for this route?"
)
# (kind, scope, the lead's text, the reply): a reply that grants nothing, the quote
# rules and the reply rule read together as the grant command reads them
REPLY_REFUSALS: list[tuple[str, str, str, str]] = [
    # a no in the lead's text, whatever its apostrophe
    ("outward", "push@feature-x", f"CI isn\u2019t green.\n\n{FX_Q}", "Yes"),
    # a reply's own narrowing is no bare yes
    ("outward", "mr-merge!6", MERGE_Q, "Yes, merge #5"),
    ("outward", "mr-merge!6", MERGE_Q, "ok, only #5"),
    ("outward", "mr-merge!6", MERGE_Q, "Yes, just #5"),
    ("outward", "push@feature-y", PAIR_Q, "Yes, only feature-x"),
    ("outward", "push@feature-y", PAIR_Q, "Yes, just feature-x"),
    ("outward", "release@v1.10.0", TWO_Q, "Yes, only this"),
    ("outward", "push@feature-x", TWO_Q, "Yes, just that"),
    # a condition anywhere in the lead's text
    *(
        ("outward", "push@feature-x", f"Can I push to branch feature-x {c}?", "Yes")
        for c in (
            "if CI is green",
            "only if CI passes",
            "once CI is green",
            "after the review",
            "when CI passes",
            "provided CI passes",
            "as soon as CI passes",
            "tomorrow",
        )
    ),
    (
        "outward",
        "push@feature-x",
        "Can I push branch feature-x, assuming CI passes?",
        "Yes",
    ),
    (
        "outward",
        "push@feature-x",
        "Once CI is green: can I push to branch feature-x?",
        "Yes",
    ),
    (
        "outward",
        "push@feature-x",
        "After review: can I push to branch feature-x?",
        "Yes",
    ),
    (
        "outward",
        "release@v1.10.0",
        "Only after the CI is green.\n\nCan I publish release v1.10.0 for this route?",
        "yes",
    ),
    # a target counts only as its step's object, right after its noun
    (
        "outward",
        "delete-ref@feature-x",
        (
            "Can I remove the debug print from branch feature-x and push to branch "
            "feature-x?"
        ),
        "Yes",
    ),
    (
        "outward",
        "mr-comment!5",
        "Can I resolve the conflict on pull request #5 and merge pull request #5?",
        "Yes",
    ),
    (
        "outward",
        "mr-merge!5",
        "Can I merge the pull request that fixes issue #5?",
        "Yes",
    ),
    ("outward", "push@main", "Can I push branch feature-x, which tracks main?", "Yes"),
    (
        "outward",
        "release@v2",
        "Can I release the lock file on branch v2 and push to branch v2?",
        "Yes",
    ),
    ("outward", "mr-merge@main", FIELD_Q, "Yes"),
    ("outward", "origin:mr-merge@main", FIELD_Q, "Yes"),
    ("outward", "mr-merge@main", "Can I merge it into main?", "Yes"),
    (
        "outward",
        "mr-merge@main",
        "Can I merge pull request of branch feature-x into main?",
        "Yes",
    ),
    # a step's remote is its own
    (
        "outward",
        "origin:push@feature-x",
        "Can I push to branch feature-x on fork and publish release v1.0 on origin?",
        "Yes",
    ),
    # a step naming a remote grants no scope without that remote: it would cover origin
    ("outward", "push@feature-x", "Can I push to branch feature-x to fork?", "Yes"),
    ("outward", "push@feature-x", "Can I push branch feature-x on remote fork?", "Yes"),
    ("outward", "release@v1.0", "Can I publish release v1.0 on fork?", "Yes"),
    # a budget figure named but not asked for
    ("budget", "200M", "Can I spend 30M of the 200M budget?", "Yes"),
    ("budget", "standing", "Can I raise the budget?", "Yes"),
    ("budget", "100M", "Can I raise the budget to 90M?", "Yes"),
]
# (kind, scope, the lead's text, the reply): a bare yes of the closed set granting
REPLY_GRANTS: list[tuple[str, str, str, str]] = [
    ("outward", "push@feature-x", FX_Q, "yes please"),
    ("outward", "push@feature-x", FX_Q, "Go ahead."),
    ("outward", "push@feature-x", FX_Q, "Yes, all of it (Recommended)"),
    ("outward", "origin:push@feature-x", FIELD_Q, "Yes"),
    ("outward", "release@v1.10.0", FIELD_Q, "Yes"),
    ("outward", "mr-merge!5", MERGE_Q, "do it"),
]
# (scope, quote, rule): a permission counts only in the unit that names the step
UNIT_QUOTES: list[tuple[str, str, int | None]] = [
    ("release@v1.10.0", "Approval for release v1.10.0 will be granted tomorrow.", 3),
    ("release@v1.10.0", "Approval for release v1.10.0 will be granted.", 3),
    (
        "release@v1.10.0",
        "Approval for release v1.10.0 is to be granted by the release manager.",
        3,
    ),
    (
        "release@v1.10.0",
        "You have my approval to push branch feature-x; release v1.10.0 stays held.",
        2,
    ),
    (
        "release@v1.10.0",
        "Approval granted for the push, the release v1.10.0 is held back.",
        2,
    ),
    ("release@v1.10.0", "Granted, release v1.10.0 is waiting on CI.", 2),
    ("release@v1.10.0", "Release v1.10.0 can go out after CI is green.", 2),
    ("push@main", "Ok, push to main if CI is green.", 2),
    ("push@main", "With my approval, push to main after the review.", 2),
    (
        "release@v1.10.0",
        "You have my approval to push branch feature-x. The release v1.10.0 is ready.",
        3,
    ),
    ("push@feat", GRANTED, None),
    ("push@feature-x", "You have my approval to push branch feature-x.", None),
    # a permission counts only in the clause naming the step
    *(
        (
            "release@v1.10.0",
            f"You may push branch feature-x{j} the release v1.10.0 is next.",
            3,
        )
        for j in (",", ":", " and", " but", " while", " though")
    ),
    ("release@v1.10.0", "Push branch feature-x, the release v1.10.0 is next.", 3),
    (
        "release@v1.10.0",
        "You may push branch feature-x, you may release v1.10.0.",
        None,
    ),
    ("release@v1.10.0", "Push branch feature-x, then release v1.10.0.", None),
    # a verb word a statement verb follows is no order: it is a statement's subject
    (
        "release@v1.10.0",
        (
            "Approval granted to push branch feature-x. Release v1.10.0 is for the "
            "next sprint."
        ),
        3,
    ),
    ("push@feat", "Release v1.10.0 is ready, then push feat.", 3),
    *(
        (
            "release@v1.10.0",
            f"You may push branch feature-x{j} release v1.10.0 is next.",
            3,
        )
        for j in (",", ":", " and", " but", " while", " though")
    ),
    ("release@v1.10.0", "Go, release v1.10.0 is next week.", 3),
    ("release@v1.10.0", "Yes, release v1.10.0 will be ready.", 3),
    ("mr-merge!5", "Ok, push to main. Merge #5 is for later.", 2),
    ("mr-merge!5", "Ok, push to main. Merge PR #5 stays open.", 3),
    ("release@v1.10.0", "Yes, release v1.10.0.", None),
    # a no reads as a no, whatever its apostrophe
    ("push@main", "Ok, dont push to main.", 2),
    ("push@main", "Ok, don\u2019t push to main.", 2),
    ("push@main", "Ok, don\u2018t push to main.", 2),
    ("push@main", "Nein. Push to main.", 2),
    ("push@main", "Nope. Push to main.", 2),
    ("push@main", "Ok, can't push to main.", 2),
    ("push@main", "Ok, push to main cannot happen.", 2),
    ("push@main", "Ok, cant push to main.", 2),
    ("push@main", "Ok, isnt to push to main.", 2),
    ("push@main", "Ok, can\u02bct push to main.", 2),
    ("push@main", "Ok, can\uff07t push to main.", 2),
    ("push@main", "Ok, can\u2032t push to main.", 2),
    ("push@main", "Ok, can`t push to main.", 2),
    ("push@main", "Ok, can\u00b4t push to main.", 2),
    # a word that only ends in "nt" is no no
    ("mr-comment!5", "Ok, comment on #5.", None),
    ("push@feature-x", "Ok, push the current branch feature-x.", None),
]


def granted(kind: str, scope: str, asked: str, reply: str) -> bool:
    """Whether reply, its whole record, grants scope as the grant command reads it.

    The quote rules first; past a rule 3 or 4 refusal, the reply rule to asked.
    """
    from dsp_route import grants

    s = grants.parse_scope(kind, scope)
    assert not isinstance(s, str), s
    error = grants.check_quote(
        s, reply, reply, main="main", default="main", repos=ROUTE
    )
    if error is None or not error.startswith(("rule 3:", "rule 4:")):
        return error is None
    got = grants.check_reply(
        s, reply, reply, asked, main="main", default="main", repos=ROUTE
    )
    return got is None


class ReviewRows(support.Sandbox):
    """The reply review's rows: each fail-open read refused, each bare yes granted."""

    def test_reply_refusals(self) -> None:
        """A narrowed reply, a condition, a stray target, a far remote or figure."""
        for kind, scope, asked, reply in REPLY_REFUSALS:
            self.ok(
                f"{scope} ← {reply!r} to {asked!r}: refused",
                not granted(kind, scope, asked, reply),
            )

    def test_reply_grants(self) -> None:
        """A closed-set yes to a question of the grammar grants its steps."""
        for kind, scope, asked, reply in REPLY_GRANTS:
            self.ok(
                f"{scope} ← {reply!r} to {asked!r}: granted",
                granted(kind, scope, asked, reply),
            )

    def test_one_unit(self) -> None:
        """A permission counts only in the unit naming the step; doubt words refuse."""
        for scope, quote, rule in UNIT_QUOTES:
            got = quote_check("outward", scope, quote, None)
            self.ok(f"{scope} ← {quote!r}: rule {rule}", refused_by(got, rule), got)
