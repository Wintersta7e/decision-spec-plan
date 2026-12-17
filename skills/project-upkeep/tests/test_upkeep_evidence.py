# SPDX-License-Identifier: MIT
"""The evidence CLI: sections, candidates, covered and declined, the count line."""

import json
import os
import subprocess
import sys
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import cast

import pytest

from upkeep_evidence import DECLINED, MAX_CANDIDATES, Declined, load_declined, main
from upkeep_support import store_dir
from upkeep_testkit import env, isolate, repo, transcript

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "upkeep_evidence.py"
SHIP = ["make build", "cargo test", "npm run lint", "docker build ."]
SHIP_LINE = "  make build → cargo test → npm run → docker build"
OTHER = ["go build", "gh pr create", "uv sync", "pnpm install"]
COUNTS = (
    "read",
    "skipped_old",
    "skipped_other",
    "skipped_subagent",
    "skipped_sdk",
    "events",
    "skipped_cwd",
    "sections",
    "candidates",
)


@pytest.fixture
def home(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """An isolated HOME and git config under tmp_path."""
    return isolate(monkeypatch, tmp_path)


def stamp(days_ago: float = 1) -> str:
    """An ISO timestamp, as transcripts write it, days_ago before now."""
    when = datetime.now(UTC) - timedelta(days=days_ago)
    return when.isoformat().replace("+00:00", "Z")


def day(days_ago: float = 1) -> str:
    """The UTC date days_ago before now."""
    return (datetime.now(UTC) - timedelta(days=days_ago)).date().isoformat()


def procedure(  # noqa: PLR0913 - the shape of one generated procedure
    home: Path,
    project: Path,
    prefix: str,
    commands: Sequence[str],
    count: int,
    *,
    extra: Sequence[dict[str, object]] = (),
) -> None:
    """Write count sessions that each run commands once, in the project."""
    for n in range(count):
        events = [(str(project), stamp(), command) for command in commands]
        _ = transcript(home, project, f"{prefix}{n}", events, extra=extra)


def run(capsys: pytest.CaptureFixture[str], *argv: str) -> tuple[int, str, str]:
    """Run the CLI in-process; return its exit code, stdout and stderr."""
    try:
        code = main(list(argv))
    except SystemExit as stop:
        code = stop.code if isinstance(stop.code, int) else 1
    out, err = capsys.readouterr()
    return code, out, err


def mine(capsys: pytest.CaptureFixture[str], project: Path, *argv: str) -> list[str]:
    """A mine run that must exit 0 and end on the count line; return its lines."""
    code, out, _ = run(capsys, "--project", str(project), *argv)
    lines = out.splitlines()
    assert code == 0
    assert lines[-1].split("=")[0] == "read"
    assert [item.split("=")[0] for item in lines[-1].split()] == list(COUNTS)
    return lines


def counts(line: str) -> dict[str, int]:
    """The count line as a mapping."""
    return {key: int(value) for key, value in (i.split("=") for i in line.split())}


def test_declined_store(capsys: pytest.CaptureFixture[str], home: Path) -> None:
    """AC-P15-4-14: absent, written, replaced, and a corrupt file never overwritten."""
    project = repo(home.parent / "project")
    store = store_dir(project) / DECLINED
    assert not any(line.startswith("declined") for line in mine(capsys, project))
    before = day(0)
    code, out, _ = run(
        capsys, "--project", str(project), "--decline", "n", "--steps", "a x", "b", "c"
    )
    assert (code, out.splitlines()) == (0, ["declined n", f"store={store}"])
    entries = load_declined(store)
    assert entries in [
        [Declined("n", ("a x", "b", "c"), date)] for date in (before, day(0))
    ]
    code, _, _ = run(capsys, "--project", str(project), "--decline", "n")
    assert code == 0
    assert [(e.name, e.signature) for e in load_declined(store) or []] == [("n", ())]
    assert "declined n" in mine(capsys, project)
    _ = store.write_text("[{", encoding="utf-8")
    unreadable = f"declined.json unreadable: {store}"
    lines = mine(capsys, project)
    assert lines[0] == unreadable
    assert not any(line.startswith("declined ") for line in lines)
    code, out, err = run(capsys, "--project", str(project), "--json")
    assert (code, err.strip()) == (0, unreadable)
    assert json.loads(out)["declined"] == []
    code, _, err = run(capsys, "--project", str(project), "--decline", "m")
    assert (code, err.strip()) == (2, unreadable)
    assert store.read_bytes() == b"[{"


def test_threshold(capsys: pytest.CaptureFixture[str], home: Path) -> None:
    """AC-P15-4-15: a sequence in 3 sessions is a candidate; one in 2 is not."""
    project = repo(home.parent / "project")
    procedure(home, project, "ship", SHIP, 3)
    procedure(home, project, "other", OTHER, 2)
    lines = mine(capsys, project)
    assert lines[:-1] == [
        f"candidate 1: sessions=3 runs=3 first={day()} last={day()}",
        SHIP_LINE,
    ]
    assert counts(lines[-1]) == counts(
        "read=5 skipped_old=0 skipped_other=0 skipped_subagent=0 skipped_sdk=0"
        " events=20 skipped_cwd=0 sections=0 candidates=1"
    )


def test_a_script_run_prints_what_main_prints(
    capsys: pytest.CaptureFixture[str], home: Path
) -> None:
    """The script itself, run as the skill runs it, mines the same transcripts."""
    project = repo(home.parent / "project")
    procedure(home, project, "ship", SHIP, 3)
    done = subprocess.run(
        [sys.executable, str(SCRIPT), "--project", str(project)],
        capture_output=True,
        text=True,
        check=False,
        env=env(home, home.parent),
        cwd=home.parent,
    )
    assert (done.returncode, done.stderr) == (0, "")
    assert done.stdout.splitlines() == mine(capsys, project)


def test_runs_in_isolated_mode(capsys: pytest.CaptureFixture[str], home: Path) -> None:
    """`python -I` leaves the script's own dir off sys.path; its sibling still loads."""
    project = repo(home.parent / "project")
    procedure(home, project, "ship", SHIP, 3)
    done = subprocess.run(
        [sys.executable, "-I", str(SCRIPT), "--project", str(project)],
        capture_output=True,
        text=True,
        check=False,
        env=env(home, home.parent),
        cwd=home.parent,
    )
    assert (done.returncode, done.stderr) == (0, "")
    assert done.stdout.splitlines() == mine(capsys, project)


def test_help_names_usage_exit_codes_and_store(home: Path) -> None:
    """--help is the contract: both usages, exit codes, the store and the reads."""
    done = subprocess.run(
        [sys.executable, str(SCRIPT), "--help"],
        capture_output=True,
        text=True,
        check=False,
        env=env(home, home.parent),
        cwd=home.parent,
    )
    assert done.returncode == 0
    for text in [
        "[--project DIR] [--days N] [--json]",
        "[--project DIR] --decline NAME [--steps SIG …]",
        "0 ",
        "2 ",
        "~/.claude/project-upkeep/<project-key>/declined.json",
        "~/.claude/projects/",
        "CLAUDE.md",
    ]:
        assert text in done.stdout


def test_nothing_but_signatures(capsys: pytest.CaptureFixture[str], home: Path) -> None:
    """AC-P15-4-19: no token, path, URL, user or prompt text reaches the output."""
    project = repo(home.parent / "project")
    prompt: dict[str, object] = {
        "type": "user",
        "message": {"role": "user", "content": "zebra prompt words, tool_use Bash"},
    }
    commands = [
        "/opt/private-tools/bin/deployer --token=abc123 https://example.net/x/y",
        "cp /srv/private-data/file.txt out/",
        "ssh someone@buildhost.example 'make release'",
        "make build",
    ]
    procedure(home, project, "leak", commands, 3, extra=[prompt])
    text = "\n".join(mine(capsys, project))
    code, out, _ = run(capsys, "--project", str(project), "--json")
    assert code == 0
    assert "candidate 1: sessions=3" in text
    assert json.loads(out)["candidates"]
    for secret in [
        "abc123",
        "token",
        "/opt/private-tools",
        "/srv/private-data",
        "example.net",
        "someone@",
        "zebra",
        "release",
    ]:
        assert secret not in text
        assert secret not in out


def test_covered_and_declined(capsys: pytest.CaptureFixture[str], home: Path) -> None:
    """AC-P15-4-20: a covering skill and a declined entry each drop a procedure."""
    project = repo(home.parent / "project")
    procedure(home, project, "ship", SHIP, 3)
    procedure(home, project, "other", OTHER, 3)
    heads = [line.split(":")[0] for line in mine(capsys, project)]
    assert [head for head in heads if head.startswith("cand")] == [
        "candidate 1",
        "candidate 2",
    ]
    skill = project / ".claude" / "skills" / "ship" / "SKILL.md"
    skill.parent.mkdir(parents=True)
    _ = skill.write_text("1. make build\n2. cargo test\n3. npm run lint\n", "utf-8")
    steps = ["--steps", "x", "gh pr", "uv sync", "pnpm install"]
    code, _, _ = run(capsys, "--project", str(project), "--decline", "nope", *steps)
    assert code == 0
    lines = mine(capsys, project)
    assert lines[:-1] == ["covered by ship", "declined nope", "no candidates"]
    assert counts(lines[-1])["candidates"] == 0


def test_at_most_three_stable(capsys: pytest.CaptureFixture[str], home: Path) -> None:
    """AC-P15-4-21: five procedures give 3 blocks: sessions, then runs, then text."""
    project = repo(home.parent / "project")
    for index, count in enumerate([3, 5, 3, 4, 3]):
        steps = [f"build{index}", f"pack{index}", f"ship{index}"]
        procedure(home, project, f"p{index}-", steps, count)
    first = mine(capsys, project)
    heads = [line.split(" first=")[0] for line in first if line.startswith("cand")]
    assert heads == [
        "candidate 1: sessions=5 runs=5",
        "candidate 2: sessions=4 runs=4",
        "candidate 3: sessions=3 runs=3",
    ]
    windows = [line for line in first if line.startswith("  ")]
    assert windows == [
        "  build1 → pack1 → ship1",
        "  build3 → pack3 → ship3",
        "  build0 → pack0 → ship0",
    ]
    assert len(heads) == MAX_CANDIDATES
    assert counts(first[-1])["candidates"] == MAX_CANDIDATES
    assert mine(capsys, project) == first


def test_window_and_count_line(capsys: pytest.CaptureFixture[str], home: Path) -> None:
    """AC-P15-4-22: old files and old events are not counted; the count line is last."""
    project = repo(home.parent / "project")
    assert mine(capsys, project) == [
        "no candidates",
        (
            "read=0 skipped_old=0 skipped_other=0 skipped_subagent=0 skipped_sdk=0"
            " events=0 skipped_cwd=0 sections=0 candidates=0"
        ),
    ]
    procedure(home, project, "ship", SHIP, 3)
    old = home / ".claude" / "projects"
    then = (datetime.now(UTC) - timedelta(days=10)).timestamp()
    for path in old.rglob("ship*.jsonl"):
        os.utime(path, (then, then))
    stale = [(str(project), stamp(10), command) for command in SHIP]
    _ = transcript(home, project, "stale", stale)
    found = counts(mine(capsys, project, "--days", "5")[-1])
    assert (found["skipped_old"], found["read"], found["events"]) == (3, 1, 0)
    assert counts(mine(capsys, project, "--days", "30")[-1])["candidates"] == 1


@pytest.mark.parametrize(
    "argv",
    [
        ["--days", "0"],
        ["--days", "x"],
        ["--steps", "make build"],
        ["--decline", "n", "--days", "3"],
        ["--decline", "n", "--json"],
        ["--decline", "Not-A-Name"],
        ["--decline", "-n"],
    ],
)
def test_bad_arguments_exit_2(
    capsys: pytest.CaptureFixture[str], home: Path, argv: list[str]
) -> None:
    """AC-P15-4-22: bad --days, a misplaced option or a bad name exit 2."""
    project = repo(home.parent / "project")
    code, out, _ = run(capsys, "--project", str(project), *argv)
    assert (code, out) == (2, "")
    assert not (home / ".claude" / "project-upkeep").exists()


def test_a_missing_project_exits_2(
    capsys: pytest.CaptureFixture[str], home: Path
) -> None:
    """AC-P15-4-22: --project naming no directory exits 2."""
    code, out, err = run(capsys, "--project", str(home / "absent"))
    assert (code, out) == (2, "")
    assert "absent" in err


def test_json_holds_the_text_content(
    capsys: pytest.CaptureFixture[str], home: Path
) -> None:
    """--json is one object of the same content; its counts equal the count line's."""
    project = repo(home.parent / "project")
    _ = (project / "CLAUDE.md").write_text(
        "# Release\n1. a\n2. b\n3. c\n", encoding="utf-8"
    )
    procedure(home, project, "ship", SHIP, 3)
    lines = mine(capsys, project)
    code, out, err = run(capsys, "--project", str(project), "--json")
    assert (code, err) == (0, "")
    data = cast("dict[str, object]", json.loads(out))
    assert sorted(data) == ["candidates", "counts", "covered", "declined", "sections"]
    assert data["counts"] == counts(lines[-1])
    assert lines[0] == "section CLAUDE.md:1 steps=3 Release"
    assert data["sections"] == [
        {"path": "CLAUDE.md", "line": 1, "steps": 3, "heading": "Release"}
    ]
    assert data["candidates"] == [
        {
            "sessions": 3,
            "runs": 3,
            "first": day(),
            "last": day(),
            "windows": [["make build", "cargo test", "npm run", "docker build"]],
        }
    ]
