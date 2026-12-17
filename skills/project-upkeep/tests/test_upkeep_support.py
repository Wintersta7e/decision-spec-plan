# SPDX-License-Identifier: MIT
"""The project key and the "inside this project" test, on throwaway repositories."""

import hashlib
import subprocess
from pathlib import Path

import pytest

import upkeep_support
from upkeep_testkit import isolate, repo, worktree


@pytest.fixture
def home(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """An isolated HOME and git config under tmp_path."""
    return isolate(monkeypatch, tmp_path)


def test_one_key_for_every_checkout_of_a_repository(home: Path, tmp_path: Path) -> None:
    """AC-P15-4-12: main checkout, subdirectory and linked worktree share one key."""
    _ = home
    main = repo(tmp_path / "main")
    sub = main / "src" / "deep"
    sub.mkdir(parents=True)
    linked = worktree(main, tmp_path / "linked", "side")
    keys = {upkeep_support.project_key(p) for p in (main, sub, linked)}
    assert len(keys) == 1
    assert upkeep_support.common_dir(linked) == (main / ".git").resolve()


def test_paths_with_one_slug_get_two_keys(home: Path, tmp_path: Path) -> None:
    """AC-P15-4-12: repositories at x/a-b and x/a/b, one slug, are two projects."""
    _ = home
    dashed = repo(tmp_path / "x" / "a-b")
    nested = repo(tmp_path / "x" / "a" / "b")
    assert upkeep_support.project_key(dashed) != upkeep_support.project_key(nested)


def test_key_outside_git_hashes_the_resolved_path(home: Path, tmp_path: Path) -> None:
    """AC-P15-4-12: a directory in no repository is keyed by its resolved path."""
    _ = home
    plain = tmp_path / "plain"
    plain.mkdir()
    assert upkeep_support.common_dir(plain) is None
    expected = hashlib.sha256(str(plain.resolve()).encode()).hexdigest()[:16]
    assert upkeep_support.project_key(plain) == expected


def test_store_dir_is_under_home_and_not_created(home: Path, tmp_path: Path) -> None:
    """AC-P15-4-12: the store sits under the isolated home, left to its first writer."""
    main = repo(tmp_path / "main")
    store = upkeep_support.store_dir(main)
    assert store == home / upkeep_support.STORE / upkeep_support.project_key(main)
    assert not store.exists()


def test_worktrees_lists_every_checkout_or_the_start(
    home: Path, tmp_path: Path
) -> None:
    """Worktree roots come in git's order; outside git the start is the only root."""
    _ = home
    main = repo(tmp_path / "main")
    linked = worktree(main, tmp_path / "linked", "side")
    assert upkeep_support.worktrees(main) == [main.resolve(), linked.resolve()]
    plain = tmp_path / "plain"
    plain.mkdir()
    assert upkeep_support.worktrees(plain) == [plain.resolve()]


def test_inside_project_holds_for_its_checkouts(home: Path, tmp_path: Path) -> None:
    """AC-P15-4-13: a linked worktree's file and a gone dir under a root are inside."""
    _ = home
    main = repo(tmp_path / "main")
    linked = worktree(main, tmp_path / "linked", "side")
    _ = (linked / "notes.md").write_text("x\n", encoding="utf-8")
    assert upkeep_support.inside_project(linked / "notes.md", main)
    assert upkeep_support.inside_project(main / "gone" / "deeper", main)


def test_inside_project_refuses_a_nested_clone(home: Path, tmp_path: Path) -> None:
    """AC-P15-4-13: a clone under the root is another project, written or not."""
    _ = home
    main = repo(tmp_path / "main")
    nested = repo(main / "vendor" / "nested")
    _ = (nested / "file.md").write_text("x\n", encoding="utf-8")
    assert not upkeep_support.inside_project(nested / "file.md", main)
    assert not upkeep_support.inside_project(nested / "new" / "SKILL.md", main)


def test_inside_project_refuses_siblings_and_links_out(
    home: Path, tmp_path: Path
) -> None:
    """AC-P15-4-13: a sibling dir and a path under a .claude linked outside are out."""
    _ = home
    main = repo(tmp_path / "main")
    sibling = tmp_path / "main-other"
    sibling.mkdir()
    assert not upkeep_support.inside_project(sibling, main)
    outside = tmp_path / "elsewhere" / "claude"
    outside.mkdir(parents=True)
    (main / ".claude").symlink_to(outside, target_is_directory=True)
    assert not upkeep_support.inside_project(main / ".claude" / "skills" / "x", main)


def test_git_timeout_propagates(
    home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A hung git is unreadable, never read as "outside a repository"."""
    _ = home

    def hang(*_args: object, **_kwargs: object) -> subprocess.CompletedProcess[str]:
        raise subprocess.TimeoutExpired(cmd="git", timeout=60)

    monkeypatch.setattr(subprocess, "run", hang)
    with pytest.raises(subprocess.TimeoutExpired):
        _ = upkeep_support.common_dir(tmp_path)
