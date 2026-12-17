# SPDX-License-Identifier: MIT
"""The declined store and the project skills that already cover a procedure."""

import json
from pathlib import Path

import pytest

from upkeep_evidence import (
    Cluster,
    Declined,
    covered_by,
    declined_match,
    load_declined,
    save_declined,
)
from upkeep_testkit import isolate, repo

WINDOW = ("make build", "cargo test", "npm run", "git commit")


def cluster(*windows: tuple[str, ...]) -> Cluster:
    """A cluster of windows with fixed counts and dates."""
    return Cluster(windows, 3, 3, "2026-01-01", "2026-01-02")


def skill(top: Path, name: str, text: str) -> Path:
    """Write a project skill's SKILL.md under top; return its path."""
    path = top / ".claude" / "skills" / name / "SKILL.md"
    path.parent.mkdir(parents=True)
    _ = path.write_text(text, encoding="utf-8")
    return path


def test_an_absent_store_holds_no_entry(tmp_path: Path) -> None:
    """No file yet: nothing was declined."""
    assert load_declined(tmp_path / "store" / "declined.json") == []


def test_a_saved_entry_reads_back(tmp_path: Path) -> None:
    """save_declined creates the dir and writes what load_declined reads."""
    path = tmp_path / "store" / "key" / "declined.json"
    entries = [
        Declined("release", ("make build", "git tag"), "2026-01-02"),
        Declined("notes", (), "2026-01-03"),
    ]
    save_declined(path, entries)
    assert load_declined(path) == entries
    assert json.loads(path.read_text(encoding="utf-8"))[0] == {
        "name": "release",
        "signature": ["make build", "git tag"],
        "date": "2026-01-02",
    }
    assert [p.name for p in path.parent.iterdir()] == ["declined.json"]


@pytest.mark.parametrize(
    "text",
    [
        "[{",
        '{"name": "x"}',
        '[{"name": "x", "signature": "make", "date": "2026-01-01"}]',
        '[{"name": "x", "signature": [1], "date": "2026-01-01"}]',
        '[{"name": "x", "signature": []}]',
        '[{"name": 1, "signature": [], "date": "2026-01-01"}]',
        '["x"]',
    ],
)
def test_an_unreadable_store_reads_as_none_untouched(tmp_path: Path, text: str) -> None:
    """A corrupt or wrong-shaped file is unreadable, and loading leaves its bytes."""
    path = tmp_path / "declined.json"
    _ = path.write_text(text, encoding="utf-8")
    assert load_declined(path) is None
    assert path.read_text(encoding="utf-8") == text


def test_a_store_that_is_a_directory_is_unreadable(tmp_path: Path) -> None:
    """An OSError other than a missing file is no empty store."""
    path = tmp_path / "declined.json"
    path.mkdir()
    assert load_declined(path) is None


def test_declined_matches_at_three_contiguous_signatures() -> None:
    """Three shared consecutive signatures match; two, or three apart, do not."""
    found = cluster(WINDOW)
    three = Declined("a", ("x", "cargo test", "npm run", "git commit"), "2026-01-01")
    two = Declined("b", ("cargo test", "npm run", "x"), "2026-01-01")
    apart = Declined("c", ("make build", "x", "cargo test", "npm run"), "2026-01-01")
    assert declined_match(found, three)
    assert not declined_match(found, two)
    assert not declined_match(found, apart)
    assert not declined_match(found, Declined("d", (), "2026-01-01"))


def test_covered_by_names_the_skill_listing_three_signatures(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Whitespace in the skill's text is normalised; two signatures are not enough."""
    _ = isolate(monkeypatch, tmp_path)
    top = repo(tmp_path / "project")
    found = cluster(WINDOW)
    _ = skill(top, "build", "Run `make  build`, then\n`cargo\n test`; done.\n")
    assert covered_by(found, top) is None
    _ = skill(top, "ship", "1. make\tbuild\n2. cargo   test\n3. npm\n   run lint\n")
    _ = skill(top, "zz-ship", "make build, cargo test, npm run\n")
    assert covered_by(found, top) == "ship"


def test_covered_by_skips_a_skill_outside_the_project(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A SKILL.md that resolves into another repository names no cover."""
    _ = isolate(monkeypatch, tmp_path)
    top = repo(tmp_path / "project")
    other = repo(tmp_path / "other")
    real = skill(other, "ship", "make build cargo test npm run\n")
    link = top / ".claude" / "skills" / "ship"
    link.parent.mkdir(parents=True)
    link.symlink_to(real.parent, target_is_directory=True)
    assert covered_by(cluster(WINDOW), top) is None
