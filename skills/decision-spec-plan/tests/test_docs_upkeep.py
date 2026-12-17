# SPDX-License-Identifier: MIT
"""The install docs name every plugin the marketplace lists, the upkeep one included.

The upkeep plugin is read as files only, never imported; an installed copy of this
plugin has no folder beside it, and these tests skip there.
"""

import json
import re
import unittest
from typing import cast

import support
from support import PLUGIN

REPO = PLUGIN.parents[1]
MARKETPLACE = REPO / ".claude-plugin" / "marketplace.json"
has_upkeep = unittest.skipUnless(
    (REPO / "skills/project-upkeep").is_dir(),
    "the upkeep plugin is not beside this one",
)


def layout(readme: str) -> str:
    """The README's Layout fence: the first fenced block after `## Layout`."""
    found = re.search(r"\n## Layout\n.*?\n```\n(.*?)\n```", readme, re.DOTALL)
    return found.group(1) if found else ""


@has_upkeep
class UpkeepDocs(support.Sandbox):
    """README.md and INSTALL.md install both plugins and name the upkeep switch."""

    def test_install_lines(self) -> None:
        """Every marketplace entry: its install line, its archive line, its folder."""
        market = cast(
            "dict[str, object]",
            json.loads(MARKETPLACE.read_text(encoding="utf-8")),
        )
        entries = cast("list[dict[str, str]]", market["plugins"])
        readme = (REPO / "README.md").read_text(encoding="utf-8")
        install = (REPO / "INSTALL.md").read_text(encoding="utf-8")
        tree = layout(readme)
        self.ok(f"marketplace entries ({len(entries)})", entries)
        for entry in entries:
            line = f"/plugin install {entry['name']}@{market['name']}"
            folder = entry["source"].removeprefix("./")
            archive = (
                f"git archive HEAD {folder} | tar -x --strip-components=1"
                " -C ~/.claude/skills"
            )
            self.ok(f"README.md: {line}", line in readme)
            self.ok(f"INSTALL.md: {line}", line in install)
            self.ok(f"INSTALL.md: {archive}", archive in install)
            self.ok(f"README Layout: {folder}/", f"{folder}/" in tree, tree)

    def test_switch_documented(self) -> None:
        """AC-P15-4-11: both READMEs, INSTALL.md and --help name the upkeep switch."""
        from dsp_route import activate  # the hook imports it lazily (TID253)

        texts = {
            name: (REPO / name).read_text(encoding="utf-8")
            for name in ("INSTALL.md", "README.md", "skills/project-upkeep/README.md")
        }
        texts["route_state.py --help"] = self.py("route_state.py", "--help").out
        for name, text in texts.items():
            self.ok(f"{name} ({len(texts)} checked)", activate.UPKEEP_OFF in text)
