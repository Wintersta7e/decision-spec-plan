# SPDX-License-Identifier: MIT
"""The PreToolUse checks inside a route's agents: `exec-` and `hunt-`.

Inside an `exec-` agent the context stop (F75), and a commit held while its own lane's
rulings file changed after it last read it, or while a shared one holds an entry naming
it that it has not seen (F59); inside a `hunt-` agent the find-only hold and its shell
run with the route's repository read-only (F109).
"""

import json
import os
import pathlib
import re
import shlex
import subprocess
from collections.abc import Mapping

from .commands import makes_commit, writes_git_config
from .common import (
    CONTEXT_STOP,
    EDITS,
    EXEC,
    HUNT,
    PLAN_ID,
    REGISTRY,
    RegistryEntry,
    as_dict,
    as_list,
    deny,
    emit,
    id_name,
    load_json,
    route_args,
)
from .transcript import (
    agent_name,
    agent_transcript,
    context,
    dispatch_text,
    last_reads,
    read_records,
    tool_uses,
)

# The tools whose input naming a rulings file counts as the agent reading it.
READS = ("Read", "Bash", "Grep")
# A rulings entry's heading line: an entry runs from it to the next.
ENTRY = re.compile(r"^#{2,3} .*$", re.MULTILINE)
# How long bubblewrap's probe may take before the hook counts it as unable to run.
PROBE_S = 10
# Where the hook runs bwrap and git from: root-owned dirs, never the caller's PATH.
TRUSTED_DIRS = "/usr/bin:/bin:/usr/local/bin"
# The descriptor an absent ~/.gitconfig's empty stand-in is read from.
STAND_IN_FD = 9


def own_rulings(planning: pathlib.Path, name: str, dispatch: str) -> list[pathlib.Path]:
    """Return the lane rulings files that are this `exec-` agent's.

    Its name opens with the lane's name or plan id (`exec-p4-09-n` →
    `p4-09-ui-truth-rulings.md`), or its dispatch prompt names the file.
    """
    group = name.removeprefix(EXEC)
    own: list[pathlib.Path] = []
    for f in sorted((planning / "lanes").glob("*-rulings.md")):
        lane = f.name.removesuffix("-rulings.md")
        ids = [lane, *([m.group(0)] if (m := PLAN_ID.match(lane)) else [])]
        if f.name in dispatch or any(
            group == i or group.startswith(i + "-") for i in ids
        ):
            own.append(f)
    return own


def _lane_named(group: str, lane: str) -> bool:
    """Whether the group's name opens with the lane's (`p4-09-n` and `p4-09`)."""
    return group == lane or group.startswith(lane + "-")


def _results_text(transcript: pathlib.Path) -> str:
    """Return the text of every tool result in the agent's transcript."""
    parts: list[str] = []
    for r in read_records(transcript):
        for block in tool_uses(r, "tool_result"):
            content = block.get("content")
            if isinstance(content, str):
                parts.append(content)
                continue
            for item in as_list(content) or []:
                b = as_dict(item)
                if b is not None and b.get("type") == "text":
                    parts.append(str(b.get("text") or ""))
    return "\n".join(parts)


def _names(body: str, names: list[str]) -> bool:
    """Whether body names one of names as a word, or all lanes."""
    if re.search(r"all lanes", body, re.IGNORECASE):
        return True
    return any(re.search(rf"(?<![\w-]){re.escape(n)}(?![\w-])", body) for n in names)


def unread_rulings(
    transcript: pathlib.Path, planning: pathlib.Path, name: str, repo: str = ""
) -> list[tuple[pathlib.Path, bool]]:
    """Return (file, read before) for each own rulings file changed since it was read.

    Each of the agent's own rulings files that changed after its last read of them, or
    that it never read. Only its own: a listing of `lanes/` in its transcript once made
    every lane's file count as its (F59). A file it shares only by plan id or by its
    dispatch holds only for an entry (a `##`/`###` heading through the next) that names
    its group, plan id, lane, repository or all lanes, and whose heading no tool result
    in its transcript showed it; such a file with no entry heading holds as its own.
    """
    files = own_rulings(planning, name, dispatch_text(transcript))
    last = last_reads(transcript, files, READS) if files else {}
    stale = [(f, f in last) for f in files if last.get(f, 0) < f.stat().st_mtime]
    group = name.removeprefix(EXEC)
    names = [group, *([m.group(0)] if (m := PLAN_ID.match(group)) else [])]
    names += [
        lane
        for f in sorted((planning / "lanes").glob("*-rulings.md"))
        if _lane_named(group, lane := f.name.removesuffix("-rulings.md"))
    ]
    names += [repo] if repo else []
    seen: str | None = None
    held: list[tuple[pathlib.Path, bool]] = []
    for f, read in stale:
        text = f.read_text(encoding="utf-8", errors="replace")
        heads = list(ENTRY.finditer(text))
        if _lane_named(group, f.name.removesuffix("-rulings.md")) or not heads:
            held.append((f, read))
            continue
        if seen is None:
            seen = _results_text(transcript)
        ends = [h.start() for h in heads[1:]] + [len(text)]
        if any(
            h.group(0) not in seen and _names(text[h.start() : end], names)
            for h, end in zip(heads, ends, strict=True)
        ):
            held.append((f, read))
    return held


def _route_repo(entry: RegistryEntry) -> pathlib.Path:
    """Return the route's repository: the marker's `--repo`, else the common dir's."""
    marker_file = pathlib.Path(entry["marker"])
    marker = load_json(marker_file)
    # the marker sits in the repository's git common dir
    repo = (route_args(marker).repo if "args" in marker else None) or (
        marker_file.parent.parent
    )
    return pathlib.Path(repo).resolve()


def _git_configs() -> tuple[pathlib.Path, pathlib.Path]:
    """Return the global git config file and git's XDG config dir, resolved."""
    home = pathlib.Path.home()
    xdg = pathlib.Path(os.environ.get("XDG_CONFIG_HOME") or home / ".config")
    return (home / ".gitconfig").resolve(), (xdg / "git").resolve()


def trusted(name: str) -> str | None:
    """Return the path of the program name in the hook's trusted dirs, else None.

    The dirs are DSP_TRUSTED_PATH of the hook's own environment, which a hunter's
    shell cannot change (the tests' seam), else TRUSTED_DIRS — never PATH: a hunter
    can write a dir early on it (`~/.local/bin`), and a `bwrap` or `git` planted
    there would run outside the boundary on every later call.
    """
    from shutil import which  # shutil loads bz2, lzma and zlib: the hunter path alone

    return which(name, path=os.environ.get("DSP_TRUSTED_PATH") or TRUSTED_DIRS)


def _global_hooks() -> pathlib.Path | None:
    """Return the global `core.hooksPath` dir, resolved; None when unset or relative.

    Read with the files the global config includes, which may set it. A relative one
    is read in each repository's work tree: the hunted one is read-only already. A git
    that cannot be run, or exits other than 1 (unset), raises: the caller refuses the
    call.
    """
    git = trusted("git")
    if git is None:
        return None
    got = subprocess.run(
        [
            git,
            "config",
            "--global",
            "--includes",
            "--type=path",
            "--get",
            "core.hooksPath",
        ],
        capture_output=True,
        text=True,
        timeout=PROBE_S,
        check=False,
    )
    if got.returncode == 1:
        return None
    if got.returncode:
        msg = f"git config core.hooksPath: exit {got.returncode}: {got.stderr.strip()}"
        raise RuntimeError(msg)
    path = pathlib.Path(got.stdout.strip())
    return path.resolve() if path.is_absolute() else None


def _held_path(path: pathlib.Path, entry: RegistryEntry) -> bool:
    """Return whether a hunter may not write path.

    One inside the route's repository and outside its planning dir, a global git
    config (`~/.gitconfig`, `$XDG_CONFIG_HOME/git/`), where a hooks path or an alias
    reaches every repository, or the global hooks dir those name.
    """
    gitconfig, xdg_git = _git_configs()
    hooks = _global_hooks()
    if (
        path == gitconfig
        or path.is_relative_to(xdg_git)
        or (hooks is not None and path.is_relative_to(hooks))
    ):
        return True
    planning = pathlib.Path(entry["planning_dir"]).resolve()
    return path.is_relative_to(_route_repo(entry)) and not path.is_relative_to(planning)


def hunt_hold(event: Mapping[str, object], entry: RegistryEntry) -> str | None:
    """Return what a `hunt-` agent's call does that its find-only brief rules out.

    A commit, a git config write or an inline alias (writes_git_config) in a Bash call;
    a file an edit tool writes that _held_path holds: an edit runs in the harness, out
    of bubblewrap's reach. None for any other call: the rest of a hunter's shell runs
    with the route's repository read-only (bounded). Hunters under a find-only brief
    committed, changed the hooks path and wrote outside their clone (F109); a refusal
    names the rule, where a read-only file system only fails.
    """
    tool_input = as_dict(event.get("tool_input")) or {}
    cwd = event.get("cwd")
    here = cwd if isinstance(cwd, str) else None
    tool = event.get("tool_name")
    if tool == "Bash":
        command = str(tool_input.get("command") or "")
        if makes_commit(command, here):
            return "a commit"
        if writes_git_config(command, here):
            return "a git config write or an inline alias"
        return None
    if tool not in EDITS:
        return None
    raw = str(tool_input.get("file_path") or tool_input.get("notebook_path") or "")
    path = (pathlib.Path(here or ".") / raw).resolve() if raw else None
    if path is not None and _held_path(path, entry):
        return f"a write of {path}"
    return None


def bwrap() -> str | None:
    """Return bubblewrap's path where it can create a namespace here, else None.

    Found by trusted, never on PATH. Probed with `bwrap --dev-bind / / true` once per
    hook process (one event): a host without unprivileged user namespaces has the
    binary and cannot run it.
    """
    path = trusted("bwrap")
    if path is None:
        return None
    try:
        probe = subprocess.run(
            [path, "--dev-bind", "/", "/", "true"],
            capture_output=True,
            timeout=PROBE_S,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return path if probe.returncode == 0 else None


def bounded(command: str, entry: RegistryEntry, path: str) -> str:
    """Return command run by bubblewrap at path with the route's repository read-only.

    The whole file system is bound as it is, then the repository and its git common dir
    (where the marker sits, apart from the repository for a linked worktree) read-only,
    the planning dir inside it writable again, and the global git config read-only: a
    hooks path or an alias set there reaches every repository. So is the global hooks
    dir, outside the repository and git's XDG dir. One that does not exist gets a
    read-only stand-in, or a hunter could create it: an empty file read from
    STAND_IN_FD for ~/.gitconfig (git reads it as an empty config; /dev/null bound
    there makes every git call inside fail), an empty tmpfs for a dir. Bubblewrap
    leaves each missing mount point on the host, measured with 0.9.0: an empty
    ~/.gitconfig of mode 0444, an empty dir, both harmless to git. The command runs as
    `bash -c` in the directory the call runs in; its output and exit status are its own.
    """
    repo = _route_repo(entry)
    common = pathlib.Path(entry["marker"]).resolve().parent
    planning = pathlib.Path(entry["planning_dir"]).resolve()
    args = [path, "--dev-bind", "/", "/", "--ro-bind", str(repo), str(repo)]
    if not common.is_relative_to(repo):
        args += ["--ro-bind", str(common), str(common)]
    if planning.is_relative_to(repo):
        args += ["--bind", str(planning), str(planning)]
    gitconfig, xdg_git = _git_configs()
    stand_in = not gitconfig.exists()
    if stand_in:
        args += ["--ro-bind-data", str(STAND_IN_FD), str(gitconfig)]
    else:
        args += ["--ro-bind-try", str(gitconfig), str(gitconfig)]
    dirs = [xdg_git]
    hooks = _global_hooks()
    if hooks is not None and not (
        hooks.is_relative_to(xdg_git) or hooks.is_relative_to(repo)
    ):
        dirs.append(hooks)
    for d in map(str, dirs):
        exists = pathlib.Path(d).exists()
        args += ["--ro-bind-try", d, d] if exists else ["--tmpfs", d, "--remount-ro", d]
    joined = shlex.join([*args, "--", "bash", "-c", command])
    return f"{joined} {STAND_IN_FD}</dev/null" if stand_in else joined


def hunter_pre(event: Mapping[str, object], entry: RegistryEntry) -> int:
    """Run the checks inside a `hunt-` agent: hunt_hold, then its shell bounded.

    A Bash call hunt_hold passes is answered with `updatedInput`, the command bounded
    and every other input key kept, where bubblewrap runs (bwrap); where it does not,
    the call passes and the lead's `hunt-` dispatch was told so. Fail closed: a hold or
    a rewrite that raises refuses the call, unlike the hook's other checks.

    Returns:
        The hook's exit code, always 0.
    """
    find_only = (
        "a hunter is find-only (references/briefs/hunt-brief.md, F109), and its fix "
        "goes to a task group after the user's triage."
    )
    try:
        if act := hunt_hold(event, entry):
            return deny(f"{act} is refused: {find_only}")
        if event.get("tool_name") != "Bash" or (path := bwrap()) is None:
            return 0
        tool_input = dict(as_dict(event.get("tool_input")) or {})
        tool_input["command"] = bounded(
            str(tool_input.get("command") or ""), entry, path
        )
    # an unreadable marker's arguments exit in argparse: SystemExit refuses it too
    except (Exception, SystemExit):  # noqa: BLE001 — refused, never let through
        return deny(f"the read-only boundary could not be set up: {find_only}")
    print(
        json.dumps(
            {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "updatedInput": tool_input,
                }
            }
        )
    )
    return 0


def agent_pre(event: Mapping[str, object], session: str, entry: RegistryEntry) -> int:
    """Run the checks inside a route's agent.

    Inside an `exec-` agent the context stop (F75) and a commit held for a ruling
    (F59); inside a `hunt-` agent hunter_pre alone.

    Returns:
        The hook's exit code, always 0.
    """
    agent = str(event["agent_id"])
    transcript = agent_transcript(event, session, agent)
    if transcript is None:
        return 0
    name = agent_name(transcript)
    # An agent's id is `a<name>-<hash>` when the meta file lacks the name.
    name = str(name or id_name(agent))
    if name.startswith(HUNT):
        return hunter_pre(event, entry)
    if not name.startswith(EXEC):
        return 0
    command = str((as_dict(event.get("tool_input")) or {}).get("command") or "")
    cwd = event.get("cwd")
    if event.get("tool_name") == "Bash" and makes_commit(
        command, cwd if isinstance(cwd, str) else None
    ):
        planning = pathlib.Path(entry["planning_dir"])
        repo = _route_repo(entry).name
        stale = unread_rulings(transcript, planning, name, repo)
        if stale:
            why = {
                True: "the lead changed it after your last read",
                False: "you have not read it",
            }
            files = ", ".join(f"{f} ({why[read]})" for f, read in stale)
            return deny(
                f"re-read {files} before you commit. Apply each entry you have not "
                "applied and name its id in your checkpoint, then commit "
                "(execution.md, F59)."
            )
    size = context(transcript)
    stamp = REGISTRY / f"{session}.{agent}.stop"
    if size >= CONTEXT_STOP and not stamp.exists():
        stamp.touch()
        emit(
            "PreToolUse",
            f"route_state.py (hook): your context is {size // 1000}k tokens. Finish "
            "the task you are on — its commit and its gate — then overwrite the lane "
            "checkpoint (current state, orientation map, `Final SHA:`) and reply; do "
            "not start another task (execution.md, F75).",
        )
    return 0
