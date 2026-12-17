# SPDX-License-Identifier: MIT
"""The project key: which repository a directory belongs to, and where its store lives.

Every worktree of one repository shares one key, taken from git's common directory;
two repositories whose paths flatten to one transcript slug (`x/a-b`, `x/a/b`) get two.
"""

import hashlib
import os
import shutil
import subprocess
from pathlib import Path

STORE = ".claude/project-upkeep"
_GIT_TIMEOUT = 60


def git(cwd: Path, *args: str) -> tuple[int, str]:
    """Run `git -C cwd args`; return its exit code and stripped stdout.

    A timeout or a missing git raises: an unreadable answer is never read as "outside a
    repository". A non-zero exit is git's own answer and is returned.
    """
    done = subprocess.run(
        [shutil.which("git") or "git", "-C", str(cwd), *args],
        capture_output=True,
        text=True,
        timeout=_GIT_TIMEOUT,
        check=False,
        env={**os.environ, "GIT_OPTIONAL_LOCKS": "0"},
    )
    return done.returncode, done.stdout.strip()


def common_dir(start: Path) -> Path | None:
    """Return the resolved common git directory of start's repository, else None."""
    where = start if start.is_dir() else start.parent
    code, out = git(where, "rev-parse", "--path-format=absolute", "--git-common-dir")
    return Path(out).resolve() if code == 0 else None


def worktrees(start: Path) -> list[Path]:
    """Return the resolved root of every worktree of start's repository, in git's order.

    Outside a repository the start itself is the only root.
    """
    code, out = git(start, "worktree", "list", "--porcelain")
    if code != 0:
        return [start.resolve()]
    prefix = "worktree "
    return [
        Path(line.removeprefix(prefix)).resolve()
        for line in out.splitlines()
        if line.startswith(prefix)
    ]


def inside_project(path: Path, start: Path) -> bool:
    """Tell whether path belongs to start's project.

    The path, symlinks resolved, must lie under one of the project's worktree roots,
    and its nearest existing ancestor must share start's common git directory: a clone
    nested under a root is another project, for its files and for those not written yet.
    """
    real = Path(os.path.realpath(path))
    if not any(real == root or real.is_relative_to(root) for root in worktrees(start)):
        return False
    anchor = real
    while not anchor.exists():
        anchor = anchor.parent
    return common_dir(anchor) == common_dir(start)


def project_key(start: Path) -> str:
    """Return the 16-hex-digit key of start's project: its common dir, else its path."""
    source = common_dir(start) or start.resolve()
    return hashlib.sha256(str(source).encode()).hexdigest()[:16]


def store_dir(start: Path) -> Path:
    """Return the project's upkeep store under the home directory; never creates it."""
    return Path.home() / STORE / project_key(start)
