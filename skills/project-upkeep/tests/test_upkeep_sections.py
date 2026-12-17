# SPDX-License-Identifier: MIT
"""CLAUDE.md sections that hold a procedure of 3 steps or more."""

from pathlib import Path

import pytest

from upkeep_evidence import Section, sections
from upkeep_testkit import isolate, repo

CLAUDE = """\
Intro line.

## Release

1. Bump the version.
2. Build the archive.
3) Tag it.

## Two steps

1. One.
2. Two.

## Shell

```bash
make build
# a comment, never a heading
cargo test

npm run lint
```

## Notes

```text
one
two
three
```
"""

AGENTS = """\
### Deploy
1. Pull.
2. Build.
3. Restart.
"""


@pytest.fixture
def top(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """A repository with a CLAUDE.md and an AGENTS.md."""
    _ = isolate(monkeypatch, tmp_path)
    root = repo(tmp_path / "project")
    _ = (root / "CLAUDE.md").write_text(CLAUDE, encoding="utf-8")
    _ = (root / "AGENTS.md").write_text(AGENTS, encoding="utf-8")
    return root


def test_sections_with_three_steps(top: Path) -> None:
    """AC-P15-4-24: numbered and shell-fence steps count; 2 steps, text fences don't."""
    expected = [
        "section CLAUDE.md:3 steps=3 Release",
        "section CLAUDE.md:14 steps=3 Shell",
        "section AGENTS.md:1 steps=3 Deploy",
    ]
    found = sections(top)
    assert [s.text() for s in found] == expected
    assert len(found) == len(expected)
    assert found[0] == Section("CLAUDE.md", 3, 3, "Release")


def test_a_parent_heading_spans_its_children(top: Path) -> None:
    """A section runs to the next heading of the same or a higher level."""
    _ = (top / "CLAUDE.md").write_text("# Top\n" + CLAUDE, encoding="utf-8")
    texts = [s.text() for s in sections(top)]
    assert texts[0] == "section CLAUDE.md:1 steps=8 Top"


def test_a_symlink_out_of_the_repository_is_not_read(top: Path, tmp_path: Path) -> None:
    """A CLAUDE.md that resolves outside the project is never read."""
    outside = tmp_path / "outside.md"
    _ = outside.write_text(AGENTS, encoding="utf-8")
    (top / ".claude").mkdir()
    (top / ".claude" / "CLAUDE.md").symlink_to(outside)
    (top / "AGENTS.md").unlink()
    (top / "AGENTS.md").symlink_to(outside)
    assert [s.path for s in sections(top)] == ["CLAUDE.md", "CLAUDE.md"]
