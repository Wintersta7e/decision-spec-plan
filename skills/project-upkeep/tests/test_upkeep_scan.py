# SPDX-License-Identifier: MIT
"""The transcript scan: lead Bash commands only, each step attributed by its own cwd."""

import ast
import os
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from upkeep_evidence import SLUG_RE, clusters, scan
from upkeep_testkit import isolate, repo, transcript, worktree

NOW = datetime(2026, 3, 1, 12, 0, tzinfo=UTC)
SEQUENCE = ["make build", "cargo test", "npm run lint"]
SIGNATURES = ("make build", "cargo test", "npm run")
DSP_TRANSCRIPT = (
    Path(__file__).resolve().parents[2]
    / "decision-spec-plan"
    / "scripts"
    / "dsp_route"
    / "transcript.py"
)


@pytest.fixture
def home(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """An isolated HOME and git config under tmp_path."""
    return isolate(monkeypatch, tmp_path)


def stamp(days_ago: float = 1) -> str:
    """An ISO timestamp, as transcripts write it, days_ago before NOW."""
    return (NOW - timedelta(days=days_ago)).isoformat().replace("+00:00", "Z")


def events(cwd: Path | str, commands: Sequence[str]) -> list[tuple[str, str, str]]:
    """One event per command, all recorded in cwd."""
    return [(str(cwd), stamp(), command) for command in commands]


def test_each_step_is_attributed_by_its_own_cwd(home: Path, tmp_path: Path) -> None:
    """AC-P15-4-17: another repo's steps never count; a cd into the project does."""
    project = repo(tmp_path / "project")
    other = repo(tmp_path / "other")
    away = [f"cd {other} && {command}" for command in SEQUENCE]
    back = [f"cd {project} && {command}" for command in SEQUENCE]
    for n in range(3):
        _ = transcript(home, project, f"elsewhere{n}", events(other, SEQUENCE))
        _ = transcript(home, project, f"away{n}", events(project, away))
    found = scan(project, 30, NOW)
    assert clusters(found.sessions) == []
    assert found.skipped_cwd == 2 * 3 * len(SEQUENCE)
    assert (found.read, found.skipped_other, found.events) == (6, 6, 18)
    for n in range(3):
        _ = transcript(home, project, f"back{n}", events(other, back))
    found = scan(project, 30, NOW)
    assert [c.windows for c in clusters(found.sessions)] == [(SIGNATURES,)]
    assert found.skipped_cwd == 2 * 3 * len(SEQUENCE)


def test_a_cd_out_ends_the_segment(home: Path, tmp_path: Path) -> None:
    """A step run in another repository splits the steps around it."""
    project = repo(tmp_path / "project")
    other = repo(tmp_path / "other")
    split = ["make build", f"cd {other} && make dist", "cargo test", "npm run lint"]
    for n in range(3):
        _ = transcript(home, project, f"s{n}", events(project, split))
    found = scan(project, 30, NOW)
    assert clusters(found.sessions) == []
    assert [len(segments) for segments in found.sessions.values()] == [2, 2, 2]
    assert found.skipped_cwd == len(found.sessions)


def test_cd_forms(home: Path, tmp_path: Path) -> None:
    """Relative, home and computed cd targets move or lose the cwd as a shell would."""
    project = repo(tmp_path / "project")
    sub = project / "sub"
    sub.mkdir()
    lines = [
        "cd sub && cd .. && make build",
        "cd && make lost",
        "cd $SOMEWHERE && cd /x && make gone",
        "cd ~/x && make home",
    ]
    for n in range(3):
        _ = transcript(home, project, f"s{n}", events(sub, lines))
        _ = transcript(home, project, f"n{n}", [("", stamp(), "make orphan")])
    found = scan(project, 30, NOW)
    steps = [
        step.sig for segments in found.sessions.values() for s in segments for step in s
    ]
    assert steps == ["make build"] * 3
    assert found.skipped_cwd == 3 * 4


def test_only_lead_tool_use_is_read(home: Path, tmp_path: Path) -> None:
    """AC-P15-4-18: subagent, tool_result and SDK transcripts yield no cluster."""
    project = repo(tmp_path / "project")
    result: dict[str, object] = {
        "type": "user",
        "message": {
            "role": "user",
            "content": [
                {
                    "type": "tool_result",
                    "tool_use_id": "toolu_0",
                    "content": "Bash: make build && cargo test && npm run lint",
                }
            ],
        },
    }
    prompt: dict[str, object] = {
        "type": "user",
        "message": {"role": "user", "content": "make build"},
    }
    for n in range(3):
        seq = events(project, SEQUENCE)
        _ = transcript(home, project, f"sub{n}", seq, subagent=True)
        _ = transcript(home, project, f"sdk{n}", seq, sdk=True)
        _ = transcript(home, project, f"res{n}", [], extra=[prompt, result])
    found = scan(project, 30, NOW)
    assert clusters(found.sessions) == []
    assert (found.skipped_subagent, found.skipped_sdk) == (3, 3)
    assert (found.read, found.skipped_other, found.events) == (3, 3, 0)


def test_old_files_and_events_are_skipped(home: Path, tmp_path: Path) -> None:
    """An old file is never opened; an old event is no event."""
    project = repo(tmp_path / "project")
    old = transcript(home, project, "old", events(project, SEQUENCE))
    then = (NOW - timedelta(days=40)).timestamp()
    os.utime(old, (then, then))
    stale = [(str(project), stamp(40), "make build"), (str(project), "x", "make y")]
    _ = transcript(home, project, "stale", stale)
    found = scan(project, 30, NOW)
    assert (found.skipped_old, found.read, found.events) == (1, 1, 0)


def test_a_directory_outside_git(home: Path, tmp_path: Path) -> None:
    """AC-P15-4-23: a project without git is matched by its resolved path."""
    _ = home
    plain = tmp_path / "plain"
    plain.mkdir()
    link = tmp_path / "link"
    link.symlink_to(plain)
    for n in range(3):
        _ = transcript(home, plain, f"s{n}", events(plain, SEQUENCE))
    found = scan(link, 30, NOW)
    assert [c.sessions for c in clusters(found.sessions)] == [3]


def test_linked_worktree_counts_for_the_main_checkout(
    home: Path, tmp_path: Path
) -> None:
    """A linked worktree's transcript dir is read for its main checkout."""
    main = repo(tmp_path / "main")
    linked = worktree(main, tmp_path / "linked", "side")
    for n in range(3):
        _ = transcript(home, linked, f"s{n}", events(linked, SEQUENCE))
    found = scan(main, 30, NOW)
    assert [c.sessions for c in clusters(found.sessions)] == [3]


def test_slug_rule_mirrors_the_other_plugin() -> None:
    """AC-P15-4-25: the slug pattern equals the route plugin's, read as text."""
    if not DSP_TRANSCRIPT.is_file():
        pytest.skip("the other plugin is not beside this one (an installed copy)")
    tree = ast.parse(DSP_TRANSCRIPT.read_text(encoding="utf-8"))
    patterns = [
        call.args[0].value
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef) and node.name == "slug"
        for call in ast.walk(node)
        if isinstance(call, ast.Call)
        and isinstance(call.func, ast.Attribute)
        and call.func.attr == "sub"
        and isinstance(call.args[0], ast.Constant)
    ]
    print(f"{len(patterns)} slug rule compared")  # noqa: T201
    assert patterns == [SLUG_RE]
