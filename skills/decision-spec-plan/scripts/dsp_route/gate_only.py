# SPDX-License-Identifier: MIT
"""--gate-only: the push gate on its own, with no route.

A marker in the repository's git directory, whose planning dir is
`<git-common-dir>/dsp-gate` (gate.py writes its logs under `lanes/` there, where no
commit takes them), an entry naming it under GATES, and git's pre-push hook. No session
is registered, so the route's other holds stay off: push_guard.py holds a push Claude
Code runs of a commit no gate log there passed, and `route_state.py --hook` refuses a
gate log written by hand. `--off` removes the marker and the entry; the pre-push hook
stays, and passes every push while no gate or route is on in the repository.
"""

import argparse
import json
import pathlib
import shlex
import time

from . import common
from .common import GATES, SCRIPT, default_branch, load_json, marker_path, write_atomic

GATE = SCRIPT.with_name("gate.py")
LOGS = "dsp-gate"
USAGE = "route_state.py --gate-only [--repo DIR] [--off]"


class _Args(argparse.Namespace):
    """The arguments of --gate-only."""

    repo: str = "."
    off: bool = False


def gate_only(argv: list[str]) -> int:
    """Turn the gate on alone in a repository, or off with --off; the exit status.

    Returns:
        0, or 2 outside a work tree or where a route's marker has that planning dir.
    """
    ap = argparse.ArgumentParser(prog="route_state.py", usage=USAGE)
    _ = ap.add_argument("--gate-only", action="store_true", required=True)
    _ = ap.add_argument("--repo", default=".")
    _ = ap.add_argument("--off", action="store_true")
    a = ap.parse_args(argv, namespace=_Args())
    rc, top = common.git(a.repo, "rev-parse", "--show-toplevel")
    rc2, git_dir = common.git(
        a.repo, "rev-parse", "--path-format=absolute", "--git-common-dir"
    )
    if rc or rc2 or not top or not git_dir:
        print(f"--gate-only: {a.repo} is not inside a git work tree")
        return 2
    planning = str(pathlib.Path(git_dir, LOGS))
    path = marker_path(top, planning)
    if path is None:  # git answered a moment ago
        print(f"--gate-only: {a.repo} is not inside a git work tree")
        return 2
    if path.exists() and load_json(path).get("gate_only") is not True:
        print(
            f"--gate-only: {path} is a route's marker, not the gate's; nothing changed"
        )
        return 2
    entry = GATES / path.name
    if a.off:
        return _off(top, planning, path, entry)
    args = [planning, "--phase", "gate", "--main", default_branch(top), "--repo", top]
    marker = {
        "args": args,
        "planning_dir": planning,
        "activated": time.time(),
        "gate_only": True,
    }
    pathlib.Path(planning, "lanes").mkdir(parents=True, exist_ok=True)
    write_atomic(path, json.dumps(marker) + "\n")
    GATES.mkdir(parents=True, exist_ok=True)
    write_atomic(entry, json.dumps({"marker": str(path), "repo": top}) + "\n")
    import push_guard  # only this mode needs it: the hook runs on every tool call

    install = [planning, "--phase", "gate", "--repo", top, "--install-pre-push"]
    hook = push_guard.install_hook(top, shlex.join(["python3", str(SCRIPT), *install]))
    run = shlex.join(["python3", str(GATE), planning, "<name>", "--"])
    off = shlex.join(["python3", str(SCRIPT), "--gate-only", "--off", "--repo", top])
    print(
        f"gate on: {top} — a push Claude Code runs from this repository needs a gate "
        "log showing that commit passed on a clean tree\n"
        f"{hook}\n"
        "Run the gate on the commit you will push, committed, through the runner:\n"
        f"  {run} '<your full test command>'\n"
        f"Off: {off}"
    )
    return 0


def _off(top: str, planning: str, path: pathlib.Path, entry: pathlib.Path) -> int:
    """Remove the gate's marker and entry; 0."""
    removed = [f for f in (path, entry) if f.exists()]
    for f in removed:
        f.unlink()
        print(f"removed {f}")
    if not removed:
        print(f"--gate-only --off: the gate is not on in {top}")
    print(
        "The pre-push hook stays: it passes every push while no gate or route is on "
        f"here. The gate logs stay in {planning}."
    )
    return 0
