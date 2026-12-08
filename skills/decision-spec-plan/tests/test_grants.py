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
