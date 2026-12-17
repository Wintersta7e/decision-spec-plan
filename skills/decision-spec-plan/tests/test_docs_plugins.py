# SPDX-License-Identifier: MIT
"""The repository's plugins agree with the marketplace and the release config.

One release version for every plugin manifest, and each marketplace entry names the
folder whose manifest carries the same name.
"""

import json
import unittest
from pathlib import Path
from typing import cast

from test_docs import REPO, in_checkout

MANIFEST = REPO / ".release-please-manifest.json"
RELEASE_CONFIG = REPO / "release-please-config.json"
MARKETPLACE = REPO / ".claude-plugin" / "marketplace.json"
UPKEEP = REPO / "skills" / "project-upkeep"
has_upkeep = unittest.skipUnless(UPKEEP.is_dir(), "no project-upkeep folder")
# decision-spec-plan and project-upkeep
PLUGINS = 2


def load(path: Path) -> dict[str, object]:
    """Read a JSON object from path."""
    return cast("dict[str, object]", json.loads(path.read_text(encoding="utf-8")))


@in_checkout
@has_upkeep
class TestPlugins(unittest.TestCase):
    """Every plugin of the repository ships under one version and one name."""

    def test_one_version(self) -> None:
        """AC-P15-4-2: every manifest carries the release version, bumped by it."""
        version = load(MANIFEST)["."]
        package = cast("dict[str, dict[str, object]]", load(RELEASE_CONFIG)["packages"])
        extra = cast("list[dict[str, str]]", package["."]["extra-files"])
        bumped = {entry["path"] for entry in extra}
        manifests = sorted(REPO.glob("skills/*/.claude-plugin/plugin.json"))
        compared = 0
        for path in manifests:
            with self.subTest(path=path.relative_to(REPO).as_posix()):
                assert load(path)["version"] == version
                assert path.relative_to(REPO).as_posix() in bumped
                compared += 1
        print(f"{compared} plugin manifests compared")  # noqa: T201
        assert compared == len(manifests)
        assert compared >= PLUGINS

    def test_names_agree(self) -> None:
        """Each marketplace entry, its folder and its manifest share one name.

        AC-P15-4-1: for the upkeep plugin the chain also holds the skill name the route
        end prints and the skill's own frontmatter name.
        """
        from dsp_route import activate  # the hook imports it lazily (TID253)

        entries = cast("list[dict[str, str]]", load(MARKETPLACE)["plugins"])
        compared = 0
        for entry in entries:
            with self.subTest(entry=entry["name"]):
                source = REPO / entry["source"]
                manifest = load(source / ".claude-plugin" / "plugin.json")
                assert manifest["name"] == entry["name"]
                assert source.name == entry["name"]
                if source == UPKEEP:
                    skill = (UPKEEP / "SKILL.md").read_text(encoding="utf-8")
                    head = skill.split("\n---\n", 1)[0].split("\n")
                    assert f"name: {entry['name']}" in head
                    assert entry["name"] == activate.UPKEEP_SKILL
                compared += 1
        print(f"{compared} marketplace entries compared")  # noqa: T201
        assert compared >= PLUGINS
