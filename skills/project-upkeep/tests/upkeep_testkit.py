# SPDX-License-Identifier: MIT
"""Sandboxes for the upkeep tests: a private HOME and git config, throwaway repos.

Every root a test touches lives under its tmp_path; nothing reads the real home's git
config, transcripts or upkeep store.
"""

import json
import os
import shutil
import subprocess
from collections.abc import Sequence
from pathlib import Path

import pytest

from upkeep_evidence import slug

_COMMIT = ["-c", "user.name=t", "-c", "user.email=t@example.net"]


def isolate(monkeypatch: pytest.MonkeyPatch, tmp: Path) -> Path:
    """Point HOME and git's config at a fresh home under tmp; return that home."""
    home = tmp / "home"
    home.mkdir(parents=True, exist_ok=True)
    for key, value in _sandbox(home, tmp).items():
        monkeypatch.setenv(key, value)
    return home


def env(home: Path, ceiling: Path) -> dict[str, str]:
    """Build a subprocess environment from scratch: the sandbox, PATH and coverage's."""
    return {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        **_sandbox(home, ceiling),
        # coverage's subprocess patch reaches each script run through these
        **{
            k: v
            for k, v in os.environ.items()
            if k.startswith(("COVERAGE_", "COV_CORE_"))
        },
    }


def repo(path: Path) -> Path:
    """Create a repository on branch main at path with one commit; return path."""
    path.mkdir(parents=True, exist_ok=True)
    _run("-C", str(path), "init", "-q", "-b", "main")
    _run(
        *_COMMIT,
        "-C",
        str(path),
        "commit",
        "-q",
        "--allow-empty",
        "--no-verify",
        "-m",
        "init",
    )
    return path


def worktree(main: Path, path: Path, branch: str) -> Path:
    """Add a linked worktree of main at path on a new branch; return path."""
    _run("-C", str(main), "worktree", "add", "-q", "-b", branch, str(path))
    return path


def transcript(  # noqa: PLR0913 - the record shapes a test varies
    home: Path,
    workdir: Path,
    name: str,
    events: Sequence[tuple[str, str, str]],
    *,
    sdk: bool = False,
    subagent: bool = False,
    extra: Sequence[dict[str, object]] = (),
) -> Path:
    """Write a generated transcript into workdir's transcript dir; return its path.

    Each event is (cwd, timestamp, command): one assistant record with one Bash
    tool_use; an empty cwd leaves the key out. `extra` records follow the events; a
    subagent transcript goes under `<name>/subagents/`.
    """
    folder = home / ".claude" / "projects" / slug(workdir)
    if subagent:
        folder = folder / name / "subagents"
    folder.mkdir(parents=True, exist_ok=True)
    entry = "sdk-cli" if sdk else "cli"
    records: list[dict[str, object]] = []
    for number, (cwd, timestamp, command) in enumerate(events):
        use = {
            "type": "tool_use",
            "id": f"toolu_{number}",
            "name": "Bash",
            "input": {"command": command, "description": "run"},
        }
        record: dict[str, object] = {
            "type": "assistant",
            "entrypoint": entry,
            "sessionId": name,
            "timestamp": timestamp,
            "message": {"role": "assistant", "content": [use]},
        }
        if cwd:
            record["cwd"] = cwd
        records.append(record)
    records.extend(extra)
    path = folder / f"{name}.jsonl"
    lines = [json.dumps(r) for r in records]
    _ = path.write_text("".join(f"{line}\n" for line in lines), encoding="utf-8")
    return path


def _sandbox(home: Path, ceiling: Path) -> dict[str, str]:
    """The variables that keep git and Path.home() inside the sandbox."""
    return {
        "HOME": str(home),
        "GIT_CONFIG_GLOBAL": str(home / ".gitconfig"),
        "GIT_CONFIG_NOSYSTEM": "1",
        # a sandbox under a checkout would otherwise find the enclosing repository
        "GIT_CEILING_DIRECTORIES": str(ceiling),
        "LANG": "C.UTF-8",
    }


def _run(*args: str) -> None:
    """Run git with args in the current environment; fail the test on an error exit."""
    git = shutil.which("git") or "git"
    _ = subprocess.run([git, *args], check=True, capture_output=True, text=True)
