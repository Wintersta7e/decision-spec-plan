#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Let a `git push` send only commits the full gate passed (a PreToolUse:Bash hook).

PreToolUse:Bash — while a decision-spec-plan route is active in a repository
(<git-common-dir>/dsp-route-<id>.json, written by `route_state.py --activate`), a `git
push` may only send commits the full gate passed: a gate log under <planning-dir>/lanes/
that names no CI harness, whose first `sha=` line, within its first 20 lines (codegen or
a build may print first), is `sha=<that commit> dirty=0` and whose last `exit=` line is
`exit=0`. A clean log of another commit counts when its `tree=` field (gate.py writes
it) is that commit's tree: a reword or a merge that changed no file gates nothing new.
A push to a near host needs no gate or harness log when every URL git pushes to, its
rewrites applied, is http(s) to loopback or the WSL host with no proxy in the
environment or git's config and no curl resolve override (near_push) — a port that
forwards to a far host reads as near, a known limit.

A rebase that changed no patch counts as its gated head. For a commit C with no log of
its own, the guard takes each passing log's head G whose subject is C's (the newest 5),
M the remote's main, B0 = merge-base(G, M) and B1 = merge-base(C, M); C passes when B0
is an ancestor of B1, neither B0..G nor B1..C holds a merge (range-diff cannot see one),
`git range-diff B0..G B1..C` pairs every commit, in order, as `=`, and each pair's full
binary diff has one `git patch-id` (range-diff shows a binary, `-diff` or textconv file
alike whatever its content). It prints `range-diff <n> of <n> '='` naming G and its log;
a held C's line names the counts or the condition that failed. On git's pre-push hook a
push to main or a protected branch, in any case, takes M from git's input, the
remote's real tip (none, or one this
repository lacks: held, fetch first); every other push takes the tracking ref
`refs/remotes/<remote>/<main>`, which `git update-ref` can set. That tree was never
gated: patch equality misses a change on the new base (a function C calls whose
signature changed), and the push ask names that risk. The same holds for each CI
harness log.

With the sins on, or the pair (`--review on` in the marker: a review the user asked for
below L; `--sins on`: rung L's phase-end push, or a review the user asked for), the push
also needs a review that covers it, a seven-sins or pair verdict alike: a verdict under
<planning-dir>/reviews/ whose first 10 lines hold `reviewed=<sha> base=<sha> blocking=0`
(full SHAs), the reviewed commit an ancestor of the pushed one, every non-merge commit
between them (fixes made after the review) inside a `delta=<from>..<to>` stamp a seat
wrote under reviews/<name>/ (`fixreg-r<k>.md` line 1, at most 30 commits; never the
verdict's own lines), and the base an ancestor of the
remote-tracking ref — or, for a branch the remote lacks, of one of that remote's
tracking refs (nothing older than the base is unsent). A review of more than 30 commits
counts only with a `slices=` line whose ranges, each at most 30 commits, cover every
commit of it (sins/lead.md: one review per slice). A review never carries across a
rebase: a commit that passed its gate as an identical-patch rebase is held until a
verdict names it, the hold naming the kind of review the marker asks for.

With a CI harness in the marker (`--ci-harness <label>`: a suite CI runs that the local
gate does not) a push also needs a passing gate log for that commit whose first 20 lines
hold `harness=<label>`, except one to `refs/heads/<branch>` other than main — the push
that starts the CI run, which needs only the full gate (a bare name may be a tag on the
remote).

The user's gate rulings in the marker (`route_state.py --gate-rule`, recorded from their
own words) are read here. Each `final:<check>` adds a harness label: a push to main also
needs a passing log with `harness=<check>`, under the same exemption. `ungated` (every
branch) or `ungated:<glob>` lets a push to `refs/heads/<b>` out with no gate or harness
log when b matches the glob and is, in any case, none of the route's main, the default
branch, main, master or the pushed remote's HEAD as recorded locally (a remote that
stores refs case-insensitively updates main from MAIN): CI
is that branch's gate, and it has not run yet, so the push prints a line naming the
ruling. A tag or any other ref never matches, and the review check still applies. A
`skip:<check>` ruling changes nothing here (the plans leave that check out of their
gate), and a `gate_rulings` field that cannot be read holds every push.

Every `git push` the command runs is found — inside `if`/`for`, `( )`, `$( )`, `bash
-c`, `eval`, pass-through wrappers (`env`, `timeout`, …), a script file it runs (`bash
x.sh`, `source x`, three files deep), a file fed to a shell, and a git alias read as
what it runs — each in the repository its `cd`s and `-C`s reach (shell_cmd.py reads the
command as bash does: a pipeline's `cd` stays in its subshell, a `cd` that fails skips
only its `&&` chain). A push is checked only when it is the whole command: one `git push
…` with static words, perhaps after `cd <path> &&` or as `git -C <path> push`, with no
assignment (`HOME=<dir>`; a `DSP_SKIP_*` bypass aside), wrapper (`env -i`, `nohup`) or
other git option before `push`, no `--receive-pack` or `--exec`, and no input redirect;
its output
may go to a file a static word names (`2>&1`, `>f`), never one that decides how git
checks it (its hooks, config, repository or this guard), and through one pipeline of
`tail`, `head`, `grep`, `rg`, `wc` or a bare `cat`.
Any other push in a route's repository is held: what runs before it may change what it
sends (config, refs, tags, remotes, hooks), and no list of such commands closes. These
forms may push a route's repository from outside it, so they are held wherever they run
while any route on the account is active: git options before `push` other than `-C
<dir>`, a GIT_* variable set before it, a `pushd`/`popd`, a directory the command
computes (`cd "$(…)"`, a variable it does not set), a push run through `xargs` or the
like, a push run as another user or session or on another host or container (`sudo`,
`su`, `runuser`, `systemd-run`, `tmux`, `at`, `ssh`, `docker run`, a `.exe`), through
`git submodule foreach`, `rebase -x` or `bisect run`, or by an interpreter's program
body (`-c`/`-e`, or fed on stdin by a heredoc, a here-string or a pipe) the spawn reader
cannot read or that runs a command it builds (a body it reads is walked line by line), a
command name or git subcommand the command computes, a shell alias (`!…`), an alias
after a git option other than `-C` or in a command that sets GIT_*, HOME or
XDG_CONFIG_HOME or names `config` (it may define the alias first), stdin or a computed
string fed to a shell, a script that cannot be read now, and `git send-pack` or
`git http-push`, which push where git's pre-push hook never runs. A runner's words,
each also as a command line, and a file fed to it are read as the command is; a file
fed to a shell (`bash < f`, `cat f | bash`) and an alias the command defines are read.
A `cd` to a fresh `mktemp` directory leaves the push in no route's repository.

Each of these is held only when the command shows a push (Push.shown): git and a push
word on one line of its text that is not proved data (shows_push), a git command, alias,
script file or static value it reads that pushes, or, for a git subcommand the line
computes, a push word anywhere on it. A command that only may push runs, unread: git's
pre-push hook checks what it sends. That leaves a hidden push unchecked where git runs
no such hook, or where the push itself switches the hook off (references/gates.md).

Where git runs no shim (a project's hooks directory, `system`-scope hooks, an install
the user declined) the reader is the only check: it holds the forms above, but a push a
non-shell program makes (`python3 rel.py`) is not seen and passes, as does one no word
of the command shows. It reads files, never runs one.

Why: on 2026-10-07 a lead pushed main twice without a gate and both CI runs went red; CI
confirms a state already proven green locally, it never discovers one (failure-modes
F56). A finished lane whose full gate was green still carried two new high defects a
review found (F70). The bash guard read the command with regexes until 2026-10-30, and a
probe passed `timeout 60 git push`, `git fetch . lane:main && git push`, `(cd x && ls)
&& git push`, `git push origin :` and a quoted `-C` path, while it held `if …; then git
push` and `git log --grep push`.

Git's own hook: `route_state.py --activate` installs a pre-push hook in the repository
(per repository; where `core.hooksPath` names a user-level directory,
`route_state.py --install-pre-push` writes the same hook there on the user's answer,
keeping an existing `pre-push` as `pre-push.dsp-orig` to run after it). It runs
`push_guard.py --pre-push`, which applies the same gate, harness and review checks to
the exact refs and commits git is about to send — so `--all` and a push with no refspec
are read as they are, not held. It acts only in a Claude Code shell (CLAUDECODE set)
while a route's marker is in the repository; a push from a terminal passes. While that
hook is in place the command guard leaves a push that is the whole command to it, but
holds one with `--no-verify`; where it is not, the command guard checks that push's
refs against the gate logs itself, and holds one with no refspec or the matching
refspec `:`.

`route_state.py --gate-only` turns the gate on with no route: its marker, in the
repository's git directory, counts as a route's everywhere above, with no rung, harness,
ruling or review, and its gate logs under `<git-common-dir>/dsp-gate/lanes/`.

Every git call of one run shares a 30 s deadline (`HOOK_GIT_SECONDS` in
dsp_route/common.py); past it a command naming git and push, or git's own push, is
blocked while a route is active, naming the timeout; any other command runs.

Bypass, only on the user's explicit word: DSP_SKIP_PUSH_GUARD=1 in the command skips
both checks; DSP_SKIP_REVIEW=1 skips only the review. Both reach the hook as environment
variables. While a route is active, the command guard asks the user to approve a push
that names either one, and blocks it outright for a route agent.
"""

import collections
import dataclasses
import fnmatch
import functools
import itertools
import json
import os
import pathlib
import re
import shlex
import sys
from collections.abc import Collection, Iterable, Mapping, Sequence
from typing import TYPE_CHECKING, NamedTuple, cast

from dsp_route import common
from shell_cmd import (
    OUTPUTS,
    REDIRECTS,
    SHELLS,
    SYNTAX,
    TEMP,
    Assign,
    Cmd,
    Event,
    GitOptions,
    Opaque,
    Redirect,
    Token,
    TooManyReadingsError,
    Word,
    events,
    flat_texts,
    git_args,
    git_options,
    literal,
    read_script,
    redirects,
    run_script,
    scan,
    words,
)

if TYPE_CHECKING:
    from dsp_route import grants

StrPath = str | os.PathLike[str]
# A shell's variables: None for one set to what the reader cannot compute.
Env = dict[str, str | None]
# Where a `cd` that failed left the shell, as (dir,).
Failed = tuple[str | None] | None
# A shell's directory, its variables, and where a `cd` that failed left it.
Frame = tuple[str | None, Env, Failed]
# (marker, planning, rung, harness) of the push that failed.
Blocked = tuple[str, str, str, str]

REGISTRY = pathlib.Path.home() / ".claude" / "dsp-routes"
SLICE_MAX = 30
SCRIPT_DEPTH = 3
# The fields of a line git hands its pre-push hook.
PRE_PUSH_FIELDS = 4
# A line that runs git with a push word after it: a heredoc's text no word holds.
GIT_PUSH_LINE = re.compile(r"\bgit\b[^\n]*?(?<![\w.$-])push(?![\w(-])")
# A push spelled out: git, any options of its own, then a subcommand that pushes, as a
# shell line, as `env -S` escapes it, or as the strings of a list (`["git", "-C", d,
# "push"]`). `git stash push` is none. A gap and a word share no character, and the
# options are capped, so no text makes the match backtrack.
_GAP = r"""(?:[\s,"']|\\[_tnrfv])+"""
_CHAR = r"""(?:[^\s,"'\\]|\\(?![_tnrfv]))"""
SPELLED_PUSH = re.compile(
    rf"""\bgit(?:\.exe)?(?:{_GAP}-{_CHAR}+(?:{_GAP}(?!-){_CHAR}+)?){{0,20}}"""
    rf"""{_GAP}(?:push|send-pack|http-push)(?![\w(-])"""
    # git and push as two strings of one line's list, whatever stands between them
    r"""|["']git(?:\.exe)?["']\s*,(?!\s*\[?\s*["']stash)[^\n]{0,300}?"""
    r"""["'](?:push|send-pack|http-push)["']"""
)
# A pushing subcommand as a word of its own, `${1:-push}`'s default included; not a part
# of a path, a name or an option's value (`origin/push`, `pre-push`, `a.push(`)
NAMES_PUSH = re.compile(
    r"(?:(?<![\w./-])|(?<=:-)|\$\{\w+-)(?:push|send-pack|http-push)(?![\w(-])"
)
# git subcommands whose words are a message or a name, never a command
TAKES_TEXT = frozenset({"commit", "tag", "merge", "notes", "stash"})
# git as a word of its own or the end of a path; `stash push`, which pushes nothing
# unless stash is the value of git's option before it (`git -C stash push`)
GIT_WORD = re.compile(r"(?<![\w.-])git(?:\.exe)?(?![\w/.-])")
STASH_PUSH = re.compile(
    r"""(?:(-C|-c|--git-dir|--work-tree|--namespace)["',\s]+)?"""
    r"""(?<![\w./-])stash["', \t]+push\b"""
)
# Variables that point git at another config, which may define an alias.
CONFIG_HOMES = {"HOME", "XDG_CONFIG_HOME"}
# Frequent git commands, so an alias lookup runs only for a rare name: git runs no alias
# named like a command of its own.
COMMON = {
    "commit",
    "merge",
    "rebase",
    "reset",
    "cherry-pick",
    "revert",
    "am",
    "pull",
    "checkout",
    "switch",
    "update-ref",
    "branch",
    "fetch",
    "symbolic-ref",
    "replace",
    "filter-branch",
    "bisect",
    "push",
    "tag",
    "status",
    "log",
    "diff",
    "show",
    "add",
    "rm",
    "mv",
    "config",
    "rev-parse",
    "rev-list",
    "init",
    "clone",
    "remote",
    "stash",
    "grep",
    "worktree",
    "ls-files",
    "describe",
    "restore",
    "notes",
    "blame",
    "clean",
    "merge-base",
}
# Commands that run their arguments as a command line this guard cannot follow:
# `op run --`, `direnv exec .`, `nix develop -c`, `uv run` among them.
OPAQUE = {
    "xargs",
    "parallel",
    "watch",
    "flock",
    "nsenter",
    "unshare",
    "script",
    "find",
    "watchexec",
    "entr",
    "op",
    "direnv",
    "nix",
    "uv",
}
# The git subcommands a runner (OPAQUE) may run unheld: none runs a command or a push,
# so input the guard cannot see in their words sends nothing. An alias is not one, nor
# `grep`, whose `-O<command>` runs a command.
RUNNER_READS = frozenset(
    {
        "log",
        "show",
        "diff",
        "status",
        "blame",
        "ls-files",
        "ls-tree",
        "cat-file",
        "rev-parse",
        "rev-list",
        "check-ignore",
        "check-attr",
        "show-ref",
        "for-each-ref",
        "describe",
        "shortlog",
        "add",
        "rm",
        "mv",
    }
)
# Programs that run their words, or the file fed to them, as a command as another user,
# in another session, or on another host or container, where git's hook may not see
# the route or the environment. `setsid` keeps both: a pass-through wrapper (WRAPPERS).
# A program given by path is classed by its basename; any `.exe`, `docker`/`podman`
# with `run`/`exec` and `kubectl exec` as well (_runner_name).
RUNNERS = frozenset(
    {
        "sudo",
        "doas",
        "su",
        "runuser",
        "run0",
        "pkexec",
        "systemd-run",
        "at",
        "batch",
        "tmux",
        "screen",
        "ssh",
        "chroot",
        "flatpak-spawn",
        "toolbox",
        "distrobox",
    }
)
# Commands that write no file they name: a script named by one is not written before it
# runs.
READ_ONLY = {
    "cat",
    "chmod",
    "test",
    "[",
    "ls",
    "stat",
    "file",
    "head",
    "tail",
    "wc",
    "grep",
    "rg",
    "less",
    "bat",
    "shellcheck",
    "diff",
    "cmp",
    "echo",
    "printf",
    "realpath",
}
# Builtins whose words may set a variable the shell exports.
DECLARERS = ("export", "declare", "typeset", "local", "readonly")
MISSING_DIR = "\0missing"
VARIABLE = re.compile(r"[A-Za-z_]\w*")


def _basename(text: str) -> str:
    """Return the last `/`-separated part of text, as os.path.basename does."""
    return text.rpartition("/")[2]


def _home(text: str) -> str:
    """Return text with a leading `~` read as a home; an unknown user's stays as is."""
    if not text.startswith("~"):
        return text
    try:
        return str(pathlib.Path(text).expanduser())
    except RuntimeError:
        return text


def _is_dir(path: StrPath) -> bool:
    """Return whether path is a directory; False where it cannot be read."""
    try:
        return pathlib.Path(path).is_dir()
    except OSError:  # one it may not read (EACCES): os.path.isdir's False
        return False


def _is_file(path: StrPath) -> bool:
    """Return whether path is a file; False where it cannot be read."""
    try:
        return pathlib.Path(path).is_file()
    except OSError:  # one it may not read (EACCES): os.path.isfile's False
        return False


def _json_object(text: str) -> dict[str, object]:
    """Return the JSON object text holds, an empty one for any other JSON value."""
    value = cast("object", json.loads(text))
    return cast("dict[str, object]", value) if isinstance(value, dict) else {}


def git(repo: StrPath, *args: str) -> str | None:
    """Return git's stripped stdout in repo, or None when it fails (common.git).

    Only the run's deadline raises (`common.GitDeadlineError`).
    """
    rc, out = common.git(repo, *args)
    return out if rc == 0 else None


def commit(repo: StrPath, rev: str) -> str | None:
    """Return the commit rev names in repo, or None."""
    return git(repo, "rev-parse", "--verify", "-q", f"{rev}^{{commit}}")


def head_lines(path: pathlib.Path, n: int) -> list[str]:
    """Return the first n lines of the file, line ends removed."""
    with path.open(errors="replace", newline="\n") as f:
        return [ln.rstrip("\n").replace("\r", "") for ln in itertools.islice(f, n)]


def _last_exit(log: pathlib.Path) -> str | None:
    """Return the log's last `exit=` line, stripped, or None."""
    last = None
    with log.open(errors="replace", newline="\n") as f:
        for ln in f:
            if re.fullmatch(r"exit=[0-9]+\s*", ln):
                last = ln.strip()
    return last


def _logs_commit(
    head: Sequence[str], sha: str, harness: str | None, tree: str | None = None
) -> bool:
    """Return whether a log whose head is head is one of sha, naming harness or none.

    Or of another commit with sha's tree: the same files, so the same gate result.
    """
    fields = next((ln for ln in head if ln.startswith("sha=")), "").split(" ")
    if fields[0] != f"sha={sha}" and not (tree and f"tree={tree}" in fields[1:]):
        return False
    named = [ln for ln in head if ln.startswith("harness=")]
    return (f"harness={harness}" in named) if harness else not named


def gated(
    planning: str,
    sha: str,
    harness: str | None = None,
    why: list[str] | None = None,
    tree: str | None = None,
) -> bool:
    """Return whether a gate log for sha, or for a commit with its tree, passed.

    With harness, one that names it, else one that names none. Its first sha= line may
    carry more fields after `dirty=0` (`wt=<lane>`, `tree=<tree>`): a reworded commit
    or a merge that changed no file keeps its tree, and its gate. The newest such log
    (by common.run_time) decides: a rerun that went red is the latest evidence, and an
    older pass beside it once passed the push unremarked. why, a list, gets each log of
    sha that fails and the reason: a hold that named none made a lead edit a log to fit
    (2026-10-31).
    """
    runs: list[tuple[float, str, str | None]] = []
    for log in sorted(pathlib.Path(planning, "lanes").glob("*-gate*.log")):
        if not log.is_file():
            continue
        head = head_lines(log, 20)
        if not _logs_commit(head, sha, harness, tree):
            continue
        first = next((ln for ln in head if ln.startswith("sha=")), "")
        if not re.fullmatch(r"sha=[0-9a-f]{40} dirty=0(\s.*)?", first):
            if why is not None:
                why.append(f"{log.name}: `{first[:80]}`, not dirty=0")
            continue
        runs.append((common.run_time(log, first), log.name, _last_exit(log)))
    if not runs:
        return False
    runs.sort(reverse=True)
    _, name, last = runs[0]
    if last == "exit=0":
        return True
    if why is not None:
        why.append(
            f"{name}: last line `{last}`"
            if last
            else f"{name}: no exit= line (still running, or piped through tail/tee)"
        )
        if passed := [n for _, n, x in runs[1:] if x == "exit=0"]:
            why.append(
                f"{name} is the newest run of this commit: the older pass of "
                f"{', '.join(passed)} does not count"
            )
    return False


EQUIV_MAX = 5  # the gated heads with C's subject an identical-patch rebase is tried on
REBASE = (
    "[push_guard] {ref}: range-diff {n} of {n} '=' against {G12} ({log}) — this tree "
    "was never gated: patch equality misses a change on the new base. Name that in the "
    "push ask (execution.md)."
)
COUNTS = "range-diff against {G12} ({log}): {eq} '=', {bang} '!', {lt} '<', {gt} '>'"
NOT_REVIEWED = (
    "  {src} = {sha12} is an identical-patch rebase of {G12}: its gate carries over, a "
    "review never does. Review this head again with the {kind} (execution.md)."
)
# one commit pair of `git range-diff`: `<i>: <sha> <status> <j>: <sha> <subject>`
PAIR = re.compile(
    r"\s*(-|\d+):\s+(-+|[0-9a-f]+)\s+([=!<>])\s+(-|\d+):\s+(-+|[0-9a-f]+)"
)
# (G, C, the remote main's commit) → n, or why G is no identical-patch base of C
Memo = dict[tuple[str, str, str], int | str]


def _heads(planning: str, harness: str | None) -> list[tuple[str, str]]:
    """Return (head, log name) of each passing log for harness, newest log first.

    A log `gated()` accepts in shape: its first `sha=` line `dirty=0`, its last `exit=`
    line `exit=0`, the harness label as `_logs_commit` reads it; one per head, and only
    a head whose newest such log passed (gated's rule).
    """
    found: list[tuple[float, str, str, bool]] = []
    for log in pathlib.Path(planning, "lanes").glob("*-gate*.log"):
        if not log.is_file():
            continue
        head = head_lines(log, 20)
        first = next((ln for ln in head if ln.startswith("sha=")), "")
        m = re.fullmatch(r"sha=([0-9a-f]{40}) dirty=0(\s.*)?", first)
        if m and _logs_commit(head, m[1], harness):
            passed = _last_exit(log) == "exit=0"
            found.append((common.run_time(log, first), log.name, m[1], passed))
    seen: dict[str, tuple[str, bool]] = {}
    for _, name, g, passed in sorted(found, reverse=True):
        _ = seen.setdefault(g, (name, passed))
    return [(g, name) for g, (name, passed) in seen.items() if passed]


def _pair(
    repo: StrPath, g: str, log: str, side: tuple[str, str, str, int]
) -> int | str:
    """Return n when G's commits since the remote's main are C's, each `=`, in order.

    Else why not. side is C's: (C, the remote main's commit, B1, n = |B1..C|).
    """
    c, m, b1, n = side
    at = f"range-diff against {g[:12]} ({log})"
    # a rewritten remote main, or C on an older base than G's, fails here
    b0 = git(repo, "merge-base", g, m)
    if b0 is None or git(repo, "merge-base", "--is-ancestor", b0, b1) is None:
        return (
            f"{at}: its base {(b0 or 'none')[:12]} is no ancestor of this commit's "
            f"base {b1[:12]}"
        )
    if merge := _merges(repo, at, b0, g):
        return merge
    out = git(
        repo, "range-diff", "--no-color", "--no-notes", f"{b0}..{g}", f"{b1}..{c}"
    )
    if out is None:
        return f"{at}: git range-diff failed"
    lines = out.splitlines()
    pairs = [p for ln in lines if (p := PAIR.match(ln))]
    tally = {k: sum(p[3] == k for p in pairs) for k in "=!<>"}
    if len(lines) == len(pairs) == n == tally["="]:
        if not all(p[1] == p[4] == str(i) for i, p in enumerate(pairs, 1)):
            return f"{at}: {n} '=' pairs out of order"
        return _same_content(repo, at, (b0, g), (b1, c)) or n
    return COUNTS.format(
        G12=g[:12],
        log=log,
        eq=tally["="],
        bang=tally["!"],
        lt=tally["<"],
        gt=tally[">"],
    )


def _patch_ids(repo: StrPath, base: str, tip: str) -> list[str] | None:
    """Return the `git patch-id --stable` of each commit of base..tip, oldest first.

    Of its full diff: binary content, no textconv or external diff. A commit with an
    empty diff gets "". base..tip holds no merge (checked first), so its commits are
    one line. None when git fails.
    """
    shas = git(repo, "rev-list", "--reverse", "--no-merges", f"{base}..{tip}")
    if shas is None:
        return None
    rc, diff = common.git(
        repo,
        "diff-tree",
        "--stdin",
        "-p",
        "--binary",
        "--no-textconv",
        "--no-ext-diff",
        "--no-color",
        stdin=f"{shas}\n",
    )
    if rc:
        return None
    rc, out = common.git(repo, "patch-id", "--stable", stdin=f"{diff}\n")
    if rc:
        return None
    # each line `<patch-id> <commit>`
    ids = {f[1]: f[0] for ln in out.splitlines() if len(f := ln.split()) == 2}  # noqa: PLR2004
    return [ids.get(c, "") for c in shas.split()]


def _same_content(
    repo: StrPath, at: str, gated_range: tuple[str, str], sent: tuple[str, str]
) -> str | None:
    """Return why the commits of two `=` ranges differ in content, None if they don't.

    range-diff shows a binary or `-diff` file, or one a textconv driver filters, as
    the same line on both sides whatever its content; the patch-id of the full
    binary diff does not.
    """
    ours, theirs = _patch_ids(repo, *gated_range), _patch_ids(repo, *sent)
    if ours is None or theirs is None or len(ours) != len(theirs):
        return f"{at}: git diff-tree or patch-id failed"
    for i, (a, b) in enumerate(zip(ours, theirs, strict=True), 1):
        if a != b:
            return f"{at}: '=' but binary or filtered content differs at {i}"
    return None


def _merges(repo: StrPath, at: str, base: str, tip: str) -> str | None:
    """Return why base..tip fails as a range-diff range (a merge in it), None if not.

    range-diff cannot see a merge: an evil merge reads all `=`. at prefixes the reason.
    """
    merges = git(repo, "rev-list", "--merges", f"{base}..{tip}")
    if merges is None:
        return f"{at}: git rev-list failed"
    return f"{at}: a merge in {base[:12]}..{tip[:12]}" if merges else None


def _pushed(repo: StrPath, sha: str, ref: str) -> tuple[str, str, int] | str:
    """Return (M, B1, n) for pushed sha: ref's commit, merge-base(sha, M), |B1..sha|.

    Else why sha cannot be compared.
    """
    m = commit(repo, ref)
    if not m:
        return f"range-diff: {ref} does not resolve"
    b1 = git(repo, "merge-base", sha, m)
    if not b1:
        return f"range-diff: no merge-base with {ref}"
    if merge := _merges(repo, "range-diff", b1, sha):
        return merge
    n = len((git(repo, "rev-list", "--no-merges", f"{b1}..{sha}") or "").split())
    return (m, b1, n) if n else f"range-diff: this commit is already on {ref}"


def equivalent(  # noqa: PLR0913, PLR0917 — the check's six, why=, memo= and onto=
    repo: StrPath,
    planning: str,
    sha: str,
    remote: str,
    main: str,
    harness: str | None = None,
    *,
    why: list[str] | None = None,
    memo: Memo | None = None,
    onto: str | None = None,
) -> tuple[str, str, int] | None:
    """Return (G, G's log name, n) when sha is an identical-patch rebase of gated G.

    G is the head of a passing log for harness whose subject is sha's (the newest
    EQUIV_MAX of them, newest log first); with M the remote's main (onto when given,
    else `refs/remotes/<remote>/<main>`), B0 = merge-base(G, M) and B1 =
    merge-base(sha, M): B0 an ancestor of B1, no merge in B0..G or B1..sha, `git
    range-diff B0..G B1..sha` pairing all n commits of each, in order, as `=`, and
    each pair's full binary diff the same patch-id. Else None, why getting the reason
    (for the newest G compared). memo, keyed by (G, sha, M), spares a second harness
    label the git calls.
    """
    reasons: list[str] = [] if why is None else why
    heads = _heads(planning, harness)
    if not heads:
        return None
    subject = git(repo, "log", "-1", "--no-show-signature", "--format=%s", sha)
    shown = git(
        repo,
        "log",
        "--no-walk",
        "--ignore-missing",
        "--no-show-signature",
        "--format=%H %s",
        *(g for g, _ in heads),
    )
    subjects = dict(
        ln.split(" ", 1)
        for ln in (shown or "").splitlines()
        if re.match(r"[0-9a-f]{40} ", ln)
    )
    kept = [(g, log) for g, log in heads if subject and subjects.get(g) == subject]
    if not kept:
        reasons.append(
            "range-diff: no gated head in this repository has this commit's subject"
        )
        return None
    pushed = _pushed(repo, sha, onto or f"refs/remotes/{remote}/{main}")
    if isinstance(pushed, str):
        reasons.append(pushed)
        return None
    m, b1, n = pushed
    newest: str | None = None
    for g, log in kept[:EQUIV_MAX]:
        got = memo.get((g, sha, m)) if memo is not None else None
        if got is None:
            got = _pair(repo, g, log, (sha, m, b1, n))
            if memo is not None:
                memo[g, sha, m] = got
        if isinstance(got, int):
            return g, log, got
        newest = newest or got
    if newest:
        reasons.append(newest)
    if len(kept) > EQUIV_MAX:
        reasons.append(
            f"newest {EQUIV_MAX} of {len(kept)} subject matches checked (the cap)"
        )
    return None


def covered(repo: StrPath, base: str, reviewed: str, slices: Sequence[str]) -> bool:
    """Return whether a review of base..reviewed counts, as a whole or by its slices.

    A review of more than SLICE_MAX commits counts only as slices (`<from>..<to>`, full
    SHAs) of at most SLICE_MAX that cover every commit: review recall collapses on a
    large diff. Merge commits are not counted — a lane split along its own history
    leaves its merge in no two-dot range.
    """

    def commits(spec: str) -> set[str]:
        return set((git(repo, "rev-list", "--no-merges", spec) or "").split())

    if not slices:
        return len(commits(f"{base}..{reviewed}")) <= SLICE_MAX
    seen: set[str] = set()
    for s in slices:
        if not re.fullmatch(r"[0-9a-f]{40}\.\.[0-9a-f]{40}", s):
            return False
        part = commits(s)
        if len(part) > SLICE_MAX:
            return False
        seen |= part
    return commits(f"{base}..{reviewed}") <= seen


def verdict_stamp(path: pathlib.Path) -> tuple[str, str] | None:
    """Return (reviewed, base) of the verdict's `reviewed=… base=… blocking=0` stamp.

    The stamp is a line within its first 10, full SHAs; None without one.
    """
    for ln in head_lines(path, 10):
        if m := re.fullmatch(
            r"reviewed=([0-9a-f]{40}) base=([0-9a-f]{40}) blocking=0\s*", ln
        ):
            return m[1], m[2]
    return None


def delta_stamps(planning: str, stem: str) -> list[tuple[str, str]]:
    """Return the (from, to) of each `delta=<from>..<to>` stamp a seat wrote for stem.

    A stamp is a line within the first 10 of a `*.md` under reviews/<stem>/, full
    SHAs; the verdict, beside that folder, never holds one.
    """
    stamp = re.compile(r"delta=([0-9a-f]{40})\.\.([0-9a-f]{40})\s*")
    return [
        (m[1], m[2])
        for p in sorted(pathlib.Path(planning, "reviews", stem).rglob("*.md"))
        if p.is_file()
        for ln in head_lines(p, 10)
        if (m := stamp.fullmatch(ln))
    ]


def _uncovered(repo: StrPath, planning: str, stem: str, span: str) -> list[str]:
    """Return the non-merge commits of span no `delta=` stamp of stem covers.

    A stamp over SLICE_MAX non-merge commits covers nothing.
    """

    def commits(spec: str) -> list[str]:
        return (git(repo, "rev-list", "--no-merges", spec) or "").split()

    fixes = commits(span)
    if not fixes:
        return []
    seen: set[str] = set()
    for start, end in delta_stamps(planning, stem):
        if len(part := commits(f"{start}..{end}")) <= SLICE_MAX:
            seen |= set(part)
    return [f for f in fixes if f not in seen]


def reviewed(
    repo: StrPath, planning: str, sha: str, remote: str, onto: str | None
) -> list[str] | None:
    """Return [] when a verdict covers sha, else the fixes the best one leaves out.

    The best verdict passes every other check (stamp, ancestry, base, slices) and
    leaves the fewest non-merge commits after its `reviewed=` outside a seat's
    `delta=` stamps; None when no verdict passes those. onto is the remote-tracking
    commit of the pushed branch, if any.
    """
    best: list[str] | None = None
    for v in sorted(pathlib.Path(planning, "reviews").glob("*-verdict.md")):
        if not v.is_file() or (stamp := verdict_stamp(v)) is None:
            continue
        head = head_lines(v, 10)
        r, b = stamp
        if git(repo, "merge-base", "--is-ancestor", r, sha) is None:
            continue
        if onto:
            if git(repo, "merge-base", "--is-ancestor", b, onto) is None:
                continue
        # a branch the remote lacks: the base must be on the remote already, under any
        # of its refs
        elif git(repo, "rev-list", "-n1", b, "--not", f"--remotes={remote}") != "":
            continue
        line = next((ln for ln in head if ln.startswith("slices=")), "slices=")
        slices = [s for s in re.split(r"[ ,]+", line.partition("=")[2].strip()) if s]
        if not covered(repo, b, r, slices):
            continue
        stem = v.name.removesuffix("-verdict.md")
        if not (left := _uncovered(repo, planning, stem, f"{r}..{sha}")):
            return []
        if best is None or len(left) < len(best):
            best = left
    return best


def active_route() -> str | None:
    """Return the marker of any route registered on this account that is still active.

    A route is registered by route_state.py --activate; a repository with the gate on
    alone, by route_state.py --gate-only.
    """
    for f in sorted(REGISTRY.glob("*.json")):
        try:
            marker = _json_object(f.read_text(errors="replace")).get("marker")
        except ValueError:
            continue
        if isinstance(marker, str) and marker and _is_file(marker):
            return marker
    gates = common.gate_markers()
    return gates[0] if gates else None


def session_route(session: str) -> str | None:
    """Return the marker of the session's own registered route, while it is a file."""
    try:
        mine = _json_object((REGISTRY / f"{session}.json").read_text()).get("marker")
    except (OSError, ValueError):
        return None
    return mine if isinstance(mine, str) and mine and _is_file(mine) else None


def live_routes() -> int:
    """Return how many registered routes have their marker, else how many gates."""
    markers: set[str] = set()  # one route, however many sessions share it
    for f in REGISTRY.glob("*.json"):
        try:
            marker = _json_object(f.read_text(errors="replace")).get("marker")
        except ValueError:
            continue
        if isinstance(marker, str) and marker and _is_file(marker):
            markers.add(marker)
    return len(markers) or len(common.gate_markers())


def route_marker(repo: StrPath, session: str) -> str | None:
    """Return the pushing session's route when it runs in repo, else the newest there.

    Two routes in one repository each have a marker (route_state.py --activate, F93).
    """
    common = git(repo, "rev-parse", "--path-format=absolute", "--git-common-dir")
    if not common:
        return None
    mine = session_route(session)
    if mine and str(pathlib.Path(mine).parent) == common:
        return mine
    found = sorted(
        pathlib.Path(common).glob("dsp-route*.json"), key=lambda p: p.stat().st_mtime
    )
    return str(found[-1]) if found else None


HOOK_TAG = "# decision-spec-plan pre-push"
# the name a pre-push hook the shim replaces is kept under, run after the shim
ORIG = "pre-push.dsp-orig"
GIT_FATAL = 128  # git's exit on a fatal error (`not a git repository`)
GATE = pathlib.Path(__file__).resolve().with_name("gate.py")
# the directory of the guard the hook runs, and of the modules it imports
GUARD_DIR = pathlib.Path(__file__).resolve().parent
SHIM = """#!/bin/sh
{tag}, written by route_state.py --activate. In a Claude Code shell, while
# a decision-spec-plan route is active in this repository, it holds a push the route's \
gates have
# not passed (push_guard.py --pre-push); a push from a terminal passes. The \
repository's own
# pre-push hook, if it had one, is pre-push.dsp-orig and runs after it. To remove: \
delete this
# file and rename pre-push.dsp-orig back.
guard={guard}
input=$(cat)
if [ -n "$CLAUDECODE" ]; then
	if [ -f "$guard" ]; then
		printf '%s\\n' "$input" | python3 "$guard" --pre-push "$@" || exit 1
	elif ls "$(git rev-parse --git-common-dir)"/dsp-route*.json >/dev/null 2>&1; then
		echo "[push_guard] a decision-spec-plan route is active here, but its \
guard $guard is gone (the plugin moved or was removed) — BLOCKED. Re-run \
route_state.py --activate, or end the route by deleting its marker." >&2
		exit 1
	fi
fi
orig="$(dirname "$0")/pre-push.dsp-orig"
[ -x "$orig" ] || exit 0
if [ -n "$input" ]; then printf '%s\\n' "$input"; fi | "$orig" "$@"
"""


def shim() -> str:
    """Return the pre-push hook this guard installs."""
    return SHIM.format(
        tag=HOOK_TAG, guard=shlex.quote(str(pathlib.Path(__file__).resolve()))
    )


def hook_installed(repo: StrPath) -> bool:
    """Return whether git runs this guard's own hook in repo, byte for byte.

    The hooks directory is git's own answer (`rev-parse --git-path hooks`), which
    follows core.hooksPath at any scope: the repository's hooks, or a user-level
    directory. One written by another copy of the plugin (an upgrade moves its path) may
    call a guard that is gone; a git that fails reads as no hook, so the command guard
    checks the push itself.
    """
    return _runs_shim(hooks_dir(repo))


def hooks_dir(repo: StrPath) -> pathlib.Path | None:
    """Return the hooks directory git runs in repo; None where git fails."""
    hooks = git(repo, "rev-parse", "--path-format=absolute", "--git-path", "hooks")
    return pathlib.Path(hooks) if hooks else None


def writes_git(repo: str, targets: Sequence[str]) -> bool:
    """Whether a file a push's redirects write may decide how git checks the push.

    One in the repository's git directory (its hooks, config, marker), in the hooks
    directory git runs, this guard's own directory, or a config file git reads: the
    shell truncates it before git starts, and an emptied hook or guard passes every
    push. A git that fails counts as one.
    """
    if not targets:
        return False
    common = git(repo, "rev-parse", "--path-format=absolute", "--git-common-dir")
    hooks = hooks_dir(repo)
    listed = git(repo, "config", "--list", "--show-origin", "--name-only", "-z")
    if common is None or hooks is None or listed is None:
        return True
    files = {
        pathlib.Path(repo, o.removeprefix("file:")).resolve()
        for o in listed.split("\0")[::2]
        if o.startswith("file:")
    }
    dirs = [pathlib.Path(d).resolve() for d in (common, hooks, GUARD_DIR)]
    for t in targets:
        f = pathlib.Path(repo, _home(t)).resolve()
        if f in files or any(f.is_relative_to(d) for d in dirs):
            return True
    return False


def _runs_shim(hooks: pathlib.Path | None) -> bool:
    """Whether hooks holds this guard's own pre-push hook, executable, byte for byte."""
    f = hooks / "pre-push" if hooks else None
    try:
        return bool(f and os.access(f, os.X_OK) and f.read_text() == shim())
    except (OSError, UnicodeDecodeError):
        return False


def install_hook(repo: StrPath, install_cmd: str) -> str:
    """Install the pre-push hook (route_state.py --activate); return the line it prints.

    Why: the command guard reads what a push would send from the command's text, so it
    holds whatever it cannot read (`--all`, no refspec, a ref moved earlier in the
    command) — live sessions met those holds on pushes that were gated. Git hands its
    pre-push hook the exact refs and commits instead. While core.hooksPath is set git
    runs no repository's own hook, so nothing is written: the line names the hook git
    runs (hooks_line), for a user-level directory with install_cmd, printed, never run.
    """
    hp = hooks_config(repo)
    if isinstance(hp, HooksPath):
        return hooks_line(repo, hp, install_cmd)
    hooks = hooks_dir(repo) if hp is None else None
    if hooks is None:
        return (
            "no pre-push hook installed: git cannot say where its hooks are; "
            "push_guard.py reads each push command instead"
        )
    f = hooks / "pre-push"
    orig = f.with_name(ORIG)
    if _clashes(f):
        return (
            f"no pre-push hook installed: {f} and {orig} both exist; push_guard.py "
            "reads each push command instead"
        )
    _, kept = _write_shim(f)
    kept_line = f" (the repository's own runs after it: {ORIG})" if kept else ""
    return f"pre-push hook installed: {f}{kept_line}"


def _foreign(f: pathlib.Path) -> bool:
    """Whether the pre-push hook f exists and is no shim of this plugin (HOOK_TAG)."""
    return f.exists() and HOOK_TAG not in f.read_text(errors="replace")


def _clashes(f: pathlib.Path) -> bool:
    """Whether a foreign pre-push hook f sits beside a kept one: the shim waits."""
    return _foreign(f) and f.with_name(ORIG).exists()


def _write_shim(f: pathlib.Path) -> tuple[bool, bool]:
    """Write the shim as the pre-push hook f; return (written, kept a hook as ORIG).

    One already in place (_runs_shim) is left as it is; another copy's shim (HOOK_TAG)
    is rewritten; any other hook is renamed to ORIG first, after the caller refused a
    clash (_clashes). The directory is created when missing.
    """
    orig = f.with_name(ORIG)
    if _runs_shim(f.parent):
        return False, orig.exists()
    if _foreign(f):
        _ = f.rename(orig)
    f.parent.mkdir(parents=True, exist_ok=True)
    _ = f.write_text(shim())
    f.chmod(0o755)
    return True, orig.exists()


class HooksPath(NamedTuple):
    """git's effective core.hooksPath: its config's scope and origin, its directory.

    tree: the work tree holding the directory, "unreadable" when git cannot tell, or
    None.
    """

    scope: str
    origin: str
    hooks: pathlib.Path
    tree: str | None


def hooks_config(repo: StrPath) -> HooksPath | int | None:
    """Return where core.hooksPath points git's hooks in repo; None where it is unset.

    An int: git's exit code when it fails otherwise (a git rejecting `--show-scope`).
    The directory is git's own resolution (hooks_dir): `~` expanded, a relative value
    against the worktree.
    """
    p = common.run_git(
        repo, "config", "--show-origin", "--show-scope", "--get", "core.hooksPath"
    )
    if p.returncode == 1:
        return None
    if p.returncode != 0:
        return p.returncode
    scope, origin, value = p.stdout.rstrip("\n").split("\t", 2)
    hooks = hooks_dir(repo)
    if hooks is None:
        return HooksPath(scope, origin, pathlib.Path(value), "unreadable")
    return HooksPath(scope, origin, hooks, _work_tree(repo, hooks))


def _work_tree(repo: StrPath, hooks: pathlib.Path) -> str | None:
    """Return the work tree holding hooks, "unreadable" when git cannot tell, or None.

    git is asked from hooks' nearest existing directory (`rev-parse --show-toplevel`,
    which stops at a filesystem boundary); a `.git` entry in it or above it, or one of
    repo's worktrees holding hooks, counts as well.
    """
    d = hooks
    while not d.is_dir() and d != d.parent:
        d = d.parent
    p = common.run_git(d, "rev-parse", "--show-toplevel")
    if p.returncode == 0:
        return p.stdout.strip()
    if p.returncode != GIT_FATAL or "not a git repository" not in p.stderr:
        return "unreadable"
    for a in (d, *d.parents):
        if os.path.lexists(a / ".git"):
            return str(a)
    listed = common.run_git(repo, "worktree", "list", "--porcelain")
    if listed.returncode != 0:
        return "unreadable"
    for line in listed.stdout.splitlines():
        top = line.removeprefix("worktree ")
        if top != line and hooks.is_relative_to(top):
            return top
    return None


def hooks_line(repo: StrPath, hp: HooksPath, install_cmd: str) -> str:
    """Return --activate's line where core.hooksPath (hp) is set: the hook git runs.

    This guard's shim (hook_installed); a directory in a repository (local or worktree
    config, or inside a work tree); a user-level one, with install_cmd; one set
    elsewhere (system or command config). A repository's own pre-push beside it is
    named as not run; install_cmd stays last, so it runs as printed.
    """
    reads = "push_guard.py reads each push command and holds the forms it cannot read"
    common = git(repo, "rev-parse", "--path-format=absolute", "--git-common-dir")
    own = pathlib.Path(common, "hooks") if common else None
    # a core.hooksPath naming the repository's own hooks directory runs that hook
    shadowed = (
        own and (own / "pre-push").exists() and own.resolve() != hp.hooks.resolve()
    )
    unrun = (
        "; the repository's own .git/hooks/pre-push is not run while core.hooksPath "
        "is set"
        if shadowed
        else ""
    )
    if hook_installed(repo):
        f = hp.hooks / "pre-push"
        return f"pre-push hook in place: {f} (core.hooksPath, {hp.scope} config){unrun}"
    if hp.scope in {"local", "worktree"} or hp.tree is not None:
        return (
            f"core.hooksPath points into a repository ({hp.hooks}): no pre-push hook "
            f"written, so git does not check this route's pushes — {reads}{unrun}"
        )
    if hp.scope == "global":
        return (
            f"core.hooksPath is {hp.hooks} (global config) and holds no pre-push hook "
            "of this copy of the plugin: push_guard.py reads each push command until "
            f"one is installed{unrun}. Ask the user, then run: {install_cmd}"
        )
    return (
        f"core.hooksPath is set in the {hp.scope} config ({hp.hooks}): no pre-push "
        f"hook written; {reads}{unrun}"
    )


def install_user_hook(repo: StrPath) -> tuple[int, str]:
    """Install the shim in the user-level hooks directory; return (exit, its line).

    route_state.py --install-pre-push, on the user's answer. Every refusal comes before
    any change: core.hooksPath unset, set by a config other than the global one, or
    pointing into a work tree, or a pre-push beside a kept ORIG.
    Why: while core.hooksPath is set git runs no repository's own hook, so --activate
    cannot install one, and the command guard alone holds what it cannot read.
    """
    tag = "--install-pre-push:"
    hp = hooks_config(repo)
    if hp is None:
        return 1, (
            f"{tag} core.hooksPath is not set for {repo}; --activate installs the "
            "repository's own pre-push hook"
        )
    scope, origin = (
        ("unknown", "git config --show-scope failed")
        if isinstance(hp, int)
        else (hp.scope, hp.origin)
    )
    if isinstance(hp, int) or scope != "global":
        return 1, (
            f"{tag} core.hooksPath comes from the {scope} config ({origin}); only a "
            "user-level hooks directory is written — nothing changed"
        )
    if hp.tree is not None:
        return 1, (
            f"{tag} {hp.hooks} is inside a git work tree ({hp.tree}); a project's "
            "hooks directory is never written — nothing changed"
        )
    f = hp.hooks / "pre-push"
    if _clashes(f):
        return 1, f"{tag} {f} and {f.with_name(ORIG)} both exist — nothing changed"
    written, kept = _write_shim(f)
    if not written:
        return 0, f"pre-push hook already in place: {f}"
    after = f" (your own pre-push runs after it: {ORIG})" if kept else ""
    undo = f" and rename {ORIG} back" if kept else ""
    return 0, f"pre-push hook installed: {f}{after}. To remove: delete {f}{undo}."


def cd(state: str | None, target: str | None, made: Collection[str] = ()) -> str | None:
    """Return the directory after `cd target` from state.

    A path, None (computed by the command) or MISSING_DIR (a directory that does not
    exist, or a fresh temp one). A missing one whose name the command also uses
    elsewhere (made) is followed as one it may create first: `mkdir -p out && cd out`,
    `git worktree add ../x && cd ../x`.
    """
    if target is None:
        return None
    if TEMP in target:
        return MISSING_DIR
    if target.startswith("/"):
        path = os.path.normpath(target)
    elif state is None or state == MISSING_DIR:
        return state
    else:
        path = os.path.normpath(pathlib.Path(state, target))
    return path if _is_dir(path) or _basename(path) in made else MISSING_DIR


@functools.cache
def builtins() -> set[str]:
    """Return every git command's name: git never runs an alias named like one."""
    return set((git(_home("~"), "--list-cmds=main,others") or "").split())


@functools.cache
def alias(repo: str | None, sub: str) -> str | None:
    """Return the config's `alias.<sub>` in repo, or in the home directory's config.

    The home directory's when repo is no directory; once per name, so a long line of
    `git x` runs no lookup per command.
    """
    real = repo is not None and repo != MISSING_DIR and _is_dir(repo)
    return git(
        repo if real and repo is not None else _home("~"),
        "config",
        "--get",
        f"alias.{sub}",
    )


def unalias(
    repo: str | None,
    sub: str | None,
    args: list[str],
    opts: GitOptions,
    *,
    config_env: bool,
) -> tuple[str | None, list[str], str | None]:
    """Return (subcommand, args, None) with an alias replaced by what it runs.

    A held form takes the third place when the alias cannot be read: a shell alias
    (`!…`, which runs anything), a git option before it other than `-C` (`-c
    include.path=`, `--git-dir`), a config the command may change (config_env), a loop.
    """
    for _ in range(10):
        if not sub or sub in COMMON or sub in builtins():
            return sub, args, None
        form = None
        if any(o != "-C" for o, _ in opts):
            form = "git options before an alias (another config or repository)"
        elif config_env:
            form = "a git alias the command's config change may define"
        if form:
            return sub, args, form
        value = alias(repo, sub)
        if not value:
            return sub, args, None
        if value.startswith("!"):
            return sub, args, f"a shell alias `git {sub}` = `{value}`"
        try:
            split = shlex.split(value)
        except ValueError:  # an open quote: git refuses the alias, the line goes on
            return sub, args, f"a git alias git cannot read, `{sub}` = `{value}`"
        sub, args = (split[0] if split else ""), split[1:] + args
    return sub, args, "a git alias loop"


def may_push(cmd: Cmd, repo: str | None, *, config_env: bool) -> bool:
    """Return whether cmd, a git command run through another (`sudo git …`), may push.

    A subcommand that is push or another that pushes (PACK_PUSHES), computed, or an
    alias the guard cannot read.
    """
    g = git_args(cmd)
    if not g:
        return False
    sub, _, form = unalias(repo, g[1], [], g[0], config_env=config_env)
    return sub in ("push", None) or sub in PACK_PUSHES or bool(form)


def _without_stash(text: str) -> str:
    """Return text with its continued lines joined, as bash does, and no stash push."""
    return STASH_PUSH.sub(lambda m: m[0] if m[1] else "stash", text.replace("\\\n", ""))


def names_push_word(text: str) -> bool:
    """Return whether text holds a pushing subcommand as a word (`stash push` aside)."""
    return bool(NAMES_PUSH.search(_without_stash(text)))


def shows_push(text: str) -> bool:
    """Return whether text shows a push: one spelled out, or git and push on one line.

    In any order and with anything between (`git $O push`, `echo push | xargs git`).
    """
    text = _without_stash(text)
    return bool(SPELLED_PUSH.search(text)) or any(
        GIT_WORD.search(line) and NAMES_PUSH.search(line) for line in text.splitlines()
    )


# The builtins that run a command their words compute
COMMAND_RUNNERS = frozenset({"eval", "exec", "source", ".", "command", "builtin"})
# Programs that run their words as a command, beside git, a shell (SHELLS, `fish`), an
# interpreter, a runner (RUNNERS, OPAQUE) and COMMAND_RUNNERS: a runner fed input the
# guard cannot see runs none of them unheld.
RUNS_ARGS = frozenset(
    {
        "fish",
        "env",
        "nice",
        "nohup",
        "sudo",
        "doas",
        "timeout",
        "stdbuf",
        "ionice",
        "chrt",
        "taskset",
        "setsid",
        "time",
        "chroot",
        "flock",
        "unbuffer",
        "script",
        "watch",
        "strace",
        "ltrace",
        "busybox",
        "toybox",
        "docker",
        "podman",
        "kubectl",
    }
)
# GNU xargs's options, all it reads before its program: short ones with no value, ones
# whose value is the rest of the word or the next word, ones whose value is only the
# rest of the word; long ones by full name, to "" (no value), "=" (a value after `=` or
# the next word) or "?" (a value only after `=`).
XARGS_FLAGS = frozenset("0oprtx")
XARGS_VALUED = frozenset("EILPadns")
XARGS_GLUED = frozenset("eil")
XARGS_LONG = {
    "null": "",
    "open-tty": "",
    "interactive": "",
    "no-run-if-empty": "",
    "show-limits": "",
    "verbose": "",
    "exit": "",
    "help": "",
    "version": "",
    "arg-file": "=",
    "delimiter": "=",
    "max-lines": "=",
    "max-args": "=",
    "max-procs": "=",
    "max-chars": "=",
    "process-slot-var": "=",
    "eof": "?",
    "replace": "?",
}
# The find actions whose next word is a program find runs
FIND_RUNS = frozenset({"-exec", "-execdir", "-ok", "-okdir"})
# The find options before its first starting point, and the tests whose next word is a
# value find compares with
FIND_LEADS = frozenset({"-H", "-L", "-P"})
FIND_TESTS = frozenset(
    [
        "-name",
        "-iname",
        "-path",
        "-ipath",
        "-wholename",
        "-iwholename",
        "-regex",
        "-iregex",
        "-newer",
        "-anewer",
        "-cnewer",
        "-samefile",
        "-user",
        "-group",
        "-type",
        "-size",
        "-perm",
        "-mtime",
        "-mmin",
        "-atime",
        "-amin",
        "-ctime",
        "-cmin",
        "-maxdepth",
        "-mindepth",
    ]
)
# The words after which parallel reads its input, not its command
PARALLEL_INPUTS = frozenset({":::", "::::", ":::+", "::::+"})
# The runners another runner may pass its words to, each proved by its own table
NESTED_RUNNERS = frozenset({"xargs", "find", "parallel"})
# A program word a runner may run: a name or path, no option, no shell code
PLAIN_PROGRAM = re.compile(r"[\w./+][\w./+-]*")
# A word of parallel's command, which a shell reads: no quote, expansion or operator
PLAIN_TEMPLATE = re.compile(r"[\w./+,:=@%{}-]*")


def reads_only(ws: Sequence[Word], marks: Collection[str]) -> bool:
    """Return whether ws, a git command's words from `git`, run a RUNNER_READS one.

    Nothing before its subcommand but `-C <static dir>` or `--no-pager`, the
    subcommand a static word on the list, and no word up to it holding a
    replace-string (marks) the runner fills from input.
    """
    g = git_args(Cmd([], list(ws)))
    if g is None:
        return False
    opts, sub, args = g
    head = ws[: len(ws) - len(args)]
    return (
        all(
            (o == "-C" and v is not None and v.static)
            or (o == "--no-pager" and v is None)
            for o, v in opts
        )
        and sub in RUNNER_READS
        and not any(m in w.text for m in marks for w in head)
    )


def _xargs_option(ws: Sequence[Word], i: int, marks: set[str]) -> int | None:
    """Return the index past the GNU xargs option at ws[i], or None.

    None when the word is no option of GNU xargs's (an abbreviation included) or it or
    its value is computed. The replace-string it sets (`-I`, `-i`, `--replace`) is
    added to marks.
    """
    t = ws[i].text
    if not ws[i].static:
        return None
    value: str | None
    if t.startswith("--"):
        name, eq, value = t[2:].partition("=")
        kind = XARGS_LONG.get(name)
        if kind is None or (eq and not kind):
            return None
        needs, mark, value = (
            kind == "=" and not eq,
            name == "replace",
            value if eq else None,
        )
    else:
        j = next((j for j, c in enumerate(t[1:], 1) if c not in XARGS_FLAGS), len(t))
        if j == len(t):
            return i + 1
        c, value = t[j], t[j + 1 :] or None
        if c not in XARGS_VALUED | XARGS_GLUED:
            return None
        needs, mark = c in XARGS_VALUED and value is None, c in "Ii"
    if needs:
        i += 1
        if i == len(ws) or not ws[i].static:
            return None
        value = ws[i].text
    if mark:
        marks.add("{}" if value is None else value)
    return i + 1


def _xargs_program(ws: Sequence[Word]) -> tuple[int, set[str]] | None:
    """Return where xargs's program starts in ws, its words past `xargs`, and marks.

    The marks are the replace-strings it fills from input (_xargs_option). None when a
    word before the program is no GNU xargs option or is computed.
    """
    marks: set[str] = set()
    i = 0
    while i < len(ws) and ws[i].text.startswith("-") and ws[i].text not in ("-", "--"):
        at = _xargs_option(ws, i, marks)
        if at is None:
            return None
        i = at
    return i + (i < len(ws) and ws[i].text == "--"), marks


def _proven(ws: Sequence[Word], marks: Collection[str]) -> bool:
    """Return whether ws, a runner's words from its program word on, run a proven one.

    No program (xargs runs echo); else a static plain word (PLAIN_PROGRAM) holding no
    replace-string (marks): git running a RUNNER_READS subcommand (reads_only), or a
    program that is no git, shell, interpreter, runner or program that runs its words.
    """
    if not ws:
        return True
    p = ws[0].text
    if not ws[0].static or not PLAIN_PROGRAM.fullmatch(p) or any(m in p for m in marks):
        return False
    name = p.rpartition("/")[2]
    if name == "git":
        return reads_only(ws, marks)
    return not (
        name in SHELLS
        or name in RUNS_ARGS
        or name in COMMAND_RUNNERS
        or name in OPAQUE
        or runner_name([name])
        or interpreter_named(name)
    )


def runner_proven(cmd: Cmd) -> bool:
    """Return whether a runner (OPAQUE) cmd runs only a proven program (_proven).

    Input the guard cannot see may fill its words. xargs by its option table, each
    program find runs, parallel with no option and a command of plain words
    (PLAIN_TEMPLATE); any other runner by every word it passes: git a reading one
    (reads_only), no shell, and an xargs, find or parallel among them proved itself.
    """
    ws = cmd.words[1:]
    if cmd.name == "xargs":
        at = _xargs_program(ws)
        return at is not None and _proven(ws[at[0] :], at[1])
    if cmd.name == "find":
        return all(w.static for w in ws) and all(
            _proven(ws[i + 1 :], {"{}"})
            for i, w in enumerate(ws)
            if w.text in FIND_RUNS
        )
    if cmd.name == "parallel":
        end = next((i for i, w in enumerate(ws) if w.text in PARALLEL_INPUTS), len(ws))
        return (
            end > 0
            and _proven(ws, {"{"})
            and all(
                w.static and PLAIN_TEMPLATE.fullmatch(w.text) and "{=" not in w.text
                for w in ws[:end]
            )
        )
    for i, w in enumerate(ws):
        name = w.text.rpartition("/")[2]
        if (
            name in SHELLS
            or name == "fish"
            or (name == "git" and not reads_only(ws[i:], ()))
            or (name in NESTED_RUNNERS and not runner_proven(Cmd([], list(ws[i:]))))
        ):
            return False
    return True


def find_reads(cmd: Cmd, env: Env) -> Cmd:
    """Return a find cmd without the computed words that only say where or what to look.

    Its first starting point and the value of a test (FIND_TESTS). A word anywhere else
    may be an action (`find . $A`), and so may one whose value the line shows to be
    several words or to start with `-`: those stay, unproved.
    """
    if cmd.name != "find":
        return cmd
    ws = cmd.words[1:]
    first = next((i for i, w in enumerate(ws) if w.text not in FIND_LEADS), 0)

    def reads(i: int, w: Word) -> bool:
        if w.static or not (i == first or ws[i - 1].text in FIND_TESTS):
            return False
        value = w.expand(env) or w.text
        return not value.startswith("-") and len(value.split()) < 2  # noqa: PLR2004

    kept = [w for i, w in enumerate(ws) if not reads(i, w)]
    return Cmd([], [cmd.words[0], *kept])


def runner_name(argv: Sequence[str]) -> str | None:
    """Return how a hold names the runner argv starts with (RUNNERS), or None.

    By the program's basename: `docker run`, `podman exec`, `kubectl exec`, any `.exe`.
    """
    name = argv[0].rpartition("/")[2] if argv else ""
    if name in RUNNERS or name.lower().endswith(".exe"):
        return name
    verbs = ("run", "exec") if name in ("docker", "podman") else ("exec",)
    if name in ("docker", "podman", "kubectl"):
        verb = next((w for w in argv[1:] if w in verbs), None)
        return verb and f"{name} {verb}"
    return None


def git_runner(sub: str, args: Sequence[str]) -> str | None:
    """Return how a hold names a git subcommand that runs a command, or None.

    `submodule foreach`, `rebase -x`/`--exec` (or a prefix git reads as it), `bisect
    run`.
    """
    if sub == "submodule" and "foreach" in args:
        return "git submodule foreach"
    if sub == "rebase" and any(
        _abbreviates(a, "--exec") or re.match(r"-[^-]*x", a) for a in args
    ):
        return "git rebase -x"
    if sub == "bisect" and args[:1] == ["run"]:
        return "git bisect run"
    return None


def git_reads(sub: str | None, texts: Sequence[str], form: str | None) -> bool:
    """Return whether git sub, its alias read (unalias), runs nothing _git records.

    No held form, a static subcommand that is no push (PACK_PUSHES), runs no command
    (git_runner) and has no line or unread option git_options finds.
    """
    if form or sub is None or sub == "push" or sub in PACK_PUSHES:
        return False
    lines, unread = git_options(sub, texts)
    return git_runner(sub, texts) is None and not lines and not unread


def interpreter_named(name: str) -> bool:
    """Return whether name is a program whose body the spawn reader reads.

    By the reader's own table (spawns.LANGS), lowercased with any `.exe` off, with or
    without a version suffix (`ruby3.2`, `node18`); the reader is imported only for a
    command that runs one.
    """
    from dsp_route import spawns  # noqa: PLC0415 — stdlib-only, read on demand

    name = name.lower().removesuffix(".exe")
    return any(spawns.LANGS.fullmatch(n) for n in (name, re.sub(r"[\d.]+$", "", name)))


def program_flag(cmd: Cmd) -> str | None:
    """Return `<name> -c` (a Python) or `<name> -e` when an interpreter cmd runs one.

    The flag alone or among short options (`perl -we`): a push run so is held as a
    form whatever the spawn reader reads of its body.
    """
    base = re.sub(r"[\d.]+$", "", cmd.name.lower())
    flag = "c" if base.startswith(("python", "pypy")) else "e"
    if any(re.fullmatch(rf"-\w*{flag}\w*", w) for w in cmd.argv[1:]):
        return f"{cmd.name} -{flag}"
    return None


def resolved(word: Word, env: Env, *, ifs: bool = False) -> Word:
    """Return word as a static word of its value when the command sets its variables.

    Not while a variable may be set where the walk cannot see it (ifs:
    written_unseen), nor when the text the word was read from may (_known).
    """
    value = None if word.static or ifs or not _known(word) else word.expand(env)
    # an unquoted value with blanks or glob characters is split or globbed, an empty one
    # dropped
    if not value or TEMP in value or re.search(r"[\s*?\[]", value):
        return word
    return literal(value)


def split_resolved(word: Word, env: Env, *, ifs: bool) -> list[Word]:
    """Return the words bash splits word into, when it is a value the command sets.

    Only an unquoted `$NAME` or `${NAME}` alone, whose value the command's own
    assignment gives (not the hook's) while values and IFS are known (ifs:
    written_unseen; _known): text with a field, no glob character and no fresh temp
    directory, split on blanks. Any other word as resolved reads it.
    """
    raw = word.source[word.start : word.end] if word.source is not None else ""
    m = re.fullmatch(r"\$(?:([A-Za-z_]\w*)|\{([A-Za-z_]\w*)\})", raw)
    name = m and (m[1] or m[2])
    value = env.get(name) if name and not ifs and _known(word) else None
    if (
        not name
        or not value
        or not value.strip(" \t\n")
        or value == os.environ.get(name)
        or TEMP in value
        or re.search(r"[*?\[]|[^\S \t\n]", value)
    ):
        return [resolved(word, env, ifs=ifs)]
    return [literal(f) for f in value.split()]


def split_command(ws: Sequence[Word], env: Env, *, ifs: bool) -> list[Word]:
    """Return a command's words, its name and git's up to its subcommand split.

    Each so split as split_resolved does, an option's value included (`git -c $P`),
    the rest as resolved does.
    """
    out = split_resolved(ws[0], env, ifs=ifs) if ws else []
    rest = list(ws[1:])
    while (
        rest
        and out[0].static
        and out[0].text == "git"
        and (g := git_args(Cmd([], out))) is not None
        and g[1] == ""
    ):
        out += split_resolved(rest.pop(0), env, ifs=ifs)
    return out + [resolved(w, env, ifs=ifs) for w in rest]


def value_of(word: Word, env: Env, *, ifs: bool, fresh: bool = False) -> str | None:
    """Return word's value, None when bash may split, glob or drop it.

    An unquoted expansion whose value is empty or holds a blank or glob character;
    None as well for a word that reads a variable or `~` while one may be set where
    the walk cannot see it (ifs: written_unseen), or whose text may (_known; fresh as
    it takes it).
    """
    unseen = ifs and _names(word) != []
    value = word.expand(env) if _known(word, fresh=fresh) and not unseen else None
    if (
        value is not None
        and not word.static
        and _unquoted(word)
        and (not value or re.search(r"[ \t\n*?\[]", value))
    ):
        return None
    return value


def _names(word: Word) -> list[str] | None:
    """Return the variables word reads: each `$NAME`/`${NAME}`, HOME for a leading `~`.

    None for a `~user`, `~+` or `~-`, whose directory the walk does not read.
    """
    names: list[str] = []
    for i, (kind, s) in enumerate(word.parts):
        m = re.fullmatch(r"\$(?:([A-Za-z_]\w*)|\{([A-Za-z_]\w*)\})", s)
        if kind == "exp" and m:
            names.append(m[1] or m[2])
        elif kind == "lit" and i == 0 and s.startswith("~"):
            if s != "~" and not s.startswith("~/"):
                return None
            names.append("HOME")
    return names


def _known(word: Word, *, fresh: bool = False) -> bool:
    """Whether the walk knows each variable word reads (values_known).

    Read from the text the word was scanned from; `~` reads HOME, and `~user` is not
    known; nor is `$_`, which every command sets to its last word, or `$PWD`, which
    each `cd` sets. A word built from a value has no such text and keeps its reading;
    a fresh one, of the part the command runs first, reads the hook's values whatever
    the text does after it.
    """
    if word.source is None:
        return True
    names = _names(word)
    return names == [] or (
        names is not None
        and not {"_", "PWD"} & set(names)
        and (fresh or values_known(word.source))
    )


# bash's builtins and reserved words (`compgen -b -k`): a command so named runs in the
# shell itself, and may set any of its variables
SHELL_WORDS = frozenset(
    [
        "!",
        ".",
        ":",
        "[",
        "[[",
        "]]",
        "alias",
        "bg",
        "bind",
        "break",
        "builtin",
        "caller",
        "case",
        "cd",
        "command",
        "compgen",
        "complete",
        "compopt",
        "continue",
        "coproc",
        "declare",
        "dirs",
        "disown",
        "do",
        "done",
        "echo",
        "elif",
        "else",
        "enable",
        "esac",
        "eval",
        "exec",
        "exit",
        "export",
        "false",
        "fc",
        "fg",
        "fi",
        "for",
        "function",
        "getopts",
        "hash",
        "help",
        "history",
        "if",
        "in",
        "jobs",
        "kill",
        "let",
        "local",
        "logout",
        "mapfile",
        "popd",
        "printf",
        "pushd",
        "pwd",
        "read",
        "readarray",
        "readonly",
        "return",
        "select",
        "set",
        "shift",
        "shopt",
        "source",
        "suspend",
        "test",
        "then",
        "time",
        "times",
        "trap",
        "true",
        "type",
        "typeset",
        "ulimit",
        "umask",
        "unalias",
        "unset",
        "until",
        "wait",
        "while",
        "{",
        "}",
    ]
)
# the builtins that set no variable the walk reads: `cd` sets the directories it
# follows; printf only with no `-v`
QUIET_BUILTINS = frozenset({"cd", "echo", "true", "false", ":", "pwd", "test", "["})
# text that may write a variable whatever command holds it: arithmetic, `[[`, a
# substitution, a `${` that assigns, indirects, slices or subscripts
REWRITES = re.compile(r"\(\(|\$\[|\[\[|[<>]\(|`|\$\(|\$\{[^}]*[:\[!@=]")
SEPARATORS = frozenset({";", "&&", "||", "|", "|&", "&", "\n"})


@functools.lru_cache(maxsize=64)
def values_known(text: str) -> bool:
    """Whether text's variables, IFS included, hold only what its assignments give.

    Only when no part of it can rewrite one: the text names no IFS, its shell code
    (_code) holds no REWRITES, each part is a plain `NAME=word` or a simple command that
    sets no variable (_quiet), and each redirect is one that names none
    (_quiet_redirect). A list of the commands that write a variable never closes: on a
    line of any other shape every value is unknown.
    """
    if re.search(r"\bIFS\b", " ".join([text, *(w.text for w in words(text))])):
        return False
    tokens: list[Token] = [*scan(text)[0], ";"]
    if REWRITES.search(_code(tokens)):
        return False
    pairs = list(itertools.pairwise(tokens))
    if not all(
        isinstance(to, Word) and _quiet_redirect(op, to)
        for op, to in pairs
        if isinstance(op, Redirect)
    ):
        return False
    targets = {id(to) for op, to in pairs if isinstance(op, Redirect)}
    part: list[Word] = []
    for t in tokens:
        if isinstance(t, Redirect) or id(t) in targets:
            continue
        if isinstance(t, Word):
            part.append(t)
        elif t not in SEPARATORS or not _quiet(part):
            return False
        else:
            part = []
    return True


def _code(tokens: Iterable[Token]) -> str:
    """Return the text of tokens bash reads as code, where a REWRITES match can write.

    Each word's unquoted text and expansions, an array's elements' too, and the body of
    a heredoc that expands; operators joined with nothing between, as `((` is scanned
    as two. Quoted text and a quoted heredoc's body are data.
    """
    out: list[str] = []
    for t in tokens:
        if not isinstance(t, Word):
            out.append(t)
            continue
        out.extend(
            "".join(s for kind, s in w.parts if kind != "q")
            for w in [t, *(t.array or [])]
        )
        if t.heredoc is not None and t.expands:
            out.append(t.heredoc)
        out.append(" ")
    return "".join(out)


def _quiet(part: Sequence[Word]) -> bool:
    """Whether a simple command's words, its assignments first, set no variable unseen.

    Each assignment a plain `NAME=word` (no `+=`, no subscript, no array), no word
    holding a substitution, and a static name that is no shell builtin or reserved word
    (an external program cannot set the shell's variables), one of QUIET_BUILTINS, or
    printf whose first word is static and no word starts `-v`.
    """
    if any(w.subs or w.array is not None for w in part):
        return False
    shapes = [
        re.match(
            r"[A-Za-z_]\w*(=|\+=|\[)", w.source[w.start : w.end] if w.source else ""
        )
        for w in part
    ]
    n = next((i for i, m in enumerate(shapes) if m is None), len(part))
    if any(m is not None and m[1] != "=" for m in shapes[:n]):
        return False
    if n == len(part):
        return True
    name, args = part[n], part[n + 1 :]
    if not name.static:
        return False
    if name.text == "printf":
        return all(a.static for a in args[:1]) and not any(
            a.text.startswith("-v") for a in args
        )
    return name.text in QUIET_BUILTINS or name.text not in SHELL_WORDS


def _quiet_redirect(op: Redirect, to: Word) -> bool:
    """Whether a redirect names no variable and no file a value computes.

    A heredoc or here-string; else on a numbered descriptor, `>`, `>>` or `<` to a
    static file, any to /dev/null, and `2>&1`. Not `{fd}>`, which sets fd.
    """
    if op.fd is not None and not op.fd.isdigit():
        return False
    if op in ("<<", "<<-", "<<<"):
        return True
    return to.static and (
        op in (">", ">>", "<")
        or to.text == "/dev/null"
        or (op == ">&" and op.fd == "2" and to.text == "1")
    )


def written_unseen(command: str, env: Env) -> bool:
    """Whether IFS or any variable may be set where the walk cannot see it.

    When the command's values are not known (values_known), or the hook's own IFS is
    not the default.
    """
    return not values_known(command) or odd_ifs(env)


def odd_ifs(env: Env) -> bool:
    """Whether env's IFS is set to other than bash's default."""
    return env.get("IFS", " \t\n") != " \t\n"


def plain_first(command: str, found: Sequence[Event]) -> bool:
    """Whether found's first event is a plain simple command command's text starts with.

    Its words are all the text holds up to the first list or pipe operator, so no
    function, loop, group, subshell, `if` or `case` holds it: a body may run after any
    later part, a loop again. It has no assignment, wrapper or redirect of its own.
    """
    c = found[0][1] if found else None
    if not isinstance(c, Cmd) or c.assigns or c.via or c.redirects:
        return False
    head = itertools.takewhile(
        lambda t: isinstance(t, Word) or t not in SEPARATORS, scan(command)[0]
    )
    spans = [(t.start, t.end) if isinstance(t, Word) else None for t in head]
    return spans == [(w.start, w.end) for w in c.words]


# the programs a computed path is read as by its last part, beside an interpreter: check
# tools of a virtual environment. Any other (`$S/ship.sh`, `$HOME/bin/deploy`) may be a
# script that pushes, its text unread
CHECK_TOOLS = frozenset(
    {"basedpyright", "coverage", "mypy", "pip", "pyright", "pytest", "ruff"}
)


def _computed_program(word: Word) -> str | None:
    """Return the interpreter or check tool a computed path names in its static end."""
    if not word.parts or word.parts[-1][0] == "exp" or "=" in word.text:
        return None
    _, slash, name = word.parts[-1][1].rpartition("/")
    return name if slash and (name in CHECK_TOOLS or interpreter_named(name)) else None


def _unquoted(word: Word) -> bool:
    """Whether an expansion in word is outside quotes (one with no source text is)."""
    raw = word.source[word.start : word.end] if word.source is not None else "$"
    quote, i = "", 0
    while i < len(raw):
        ch = raw[i]
        if ch == "\\" and quote != "'":
            i += 2
            continue
        if quote:
            quote = "" if ch == quote else quote
        elif ch in "'\"":
            quote = ch
        elif ch in "$`":
            return True
        i += 1
    return False


PUSH_WORD = re.compile(r"(?<![\w.$-])push(?![\w(-])")


FILE_SUB = re.compile(r"\$\(\s*(?:cat\s+|<\s*)([^\s()|;&<>`$]+)\s*\)")


def names_push(
    ws: Iterable[Word],
    env: Env,
    here: str | None = "",
    written: Collection[str] = (),
) -> bool:
    """Return whether a computed command's words may name push.

    Its own words, the values they expand to, or a file a `$(cat f)` or `$(<f)` in them
    reads (`$(echo git) push`, `X="git push …"; $X`, `sh -c "$(cat deploy.sh)"`). A file
    the guard cannot read, or one whose name the command writes (written: basenames)
    before it runs, may hold anything.
    """
    for w in ws:
        if PUSH_WORD.search(w.expand(env) or w.text):
            return True
        for name in _file_subs(w):
            if _basename(name) in written:
                return True
            text = _file_text(name, here)
            if text is None or PUSH_WORD.search(text):
                return True
    return False


def _file_subs(w: Word) -> list[str]:
    """Return the files a `$(cat f)` or `$(<f)` in w reads."""
    return [_home(sub[1].strip("'\"")) for sub in FILE_SUB.finditer(w.text)]


def _file_text(name: str, here: str | None) -> str | None:
    """Return what the file name holds, up to a million characters; None if unread."""
    try:
        with pathlib.Path(here or "", name).open(errors="replace") as f:
            return f.read(1_000_000)
    except (OSError, ValueError):  # missing, or MISSING_DIR's NUL in the path
        return None


def words_show_push(ws: Iterable[Word], env: Env, here: str | None) -> bool:
    """Return whether ws show a push: their text, values, or a file they read.

    What the guard cannot read shows none.
    """
    return any(
        t is not None and shows_push(t)
        for w in ws
        for t in (w.text, w.expand(env), *(_file_text(n, here) for n in _file_subs(w)))
    )


# Builtins that set a variable they name (`export NAME`, `read NAME`, `declare -n
# r=NAME`), and `alias`, whose body runs in this shell.
SETTERS = {
    "export",
    "declare",
    "typeset",
    "local",
    "readonly",
    "read",
    "mapfile",
    "readarray",
    "getopts",
    "alias",
}
SKIP_NAMES = {"DSP_SKIP_PUSH_GUARD", "DSP_SKIP_REVIEW"}


def skip_names(command: str) -> set[str]:
    """Return the bypass variables (DSP_SKIP_*) the command may set.

    "?" for one it names by a part (`DSP_SKIP_$X`). A name sets one in an assignment (or
    its value: `V=DSP_SKIP_…; env "$V=1"`), in a word of a setter builtin or of
    `printf -v`, as a NAME=value word of a command that passes it on or writes it out
    (`make`, `env`, `echo … >env.sh`), in `${NAME:=}`, and anywhere in text the reader
    cannot follow. Text the shell sets nothing from is no bypass: `grep`,
    `git log --grep`, a commit message, a comment.
    """
    texts = setting_texts(events(command), r"DSP_SKIP\w*")
    found = [m[0] for m in re.finditer(r"DSP_SKIP\w*", " ".join(texts))]
    return {n if n in SKIP_NAMES else "?" for n in found}


def setting_texts(found: Iterable[Event], name: str) -> list[str]:
    """Return the texts of a command's events that may set a variable matching name.

    name is a pattern. The texts are each assignment as NAME=value, every word of a
    setter builtin (SETTERS) or of `printf -v`, a NAME=value word of a command that
    passes it on or writes it out (`make`, `env`, `echo … >env.sh`), a word holding
    `${NAME:=}`, and all the text of what the reader cannot follow. The bypass check
    and the config check read them alike.
    """
    texts: list[str] = []
    for _, c in found:
        if isinstance(c, Cmd):
            argv = c.argv
            texts += [f"{n}={v.text}" for n, v in c.assigns]
            # `printf -v NAME` and `printf -vNAME` both set NAME
            printf_v = c.name == "printf" and any(a.startswith("-v") for a in argv[1:])
            if c.name in SETTERS or printf_v:
                texts += argv
            elif c.name not in READ_ONLY or c.name in ("echo", "printf"):
                texts += [a for a in argv if re.fullmatch(rf"(?:{name})=\S*", a)]
            texts += [a for a in argv if re.search(rf"\$\{{(?:{name}):?=", a)]
        elif isinstance(c, Opaque):
            texts += [str(c), *(f"{n}={v.text}" for n, v in c.assigns)]
            texts += [w.text for w in [*c.words, c.script] if w is not None]
    return texts


# The letters of `env`'s and `exec`'s options that take a value, and env's long options
# as the letter each one is.
VALUED_LETTERS = {"env": "uCS", "exec": "a"}
ENV_LONG = {
    "--ignore-environment": "i",
    "--unset": "u",
    "--chdir": "C",
    "--split-string": "S",
    "--null": "0",
    "--debug": "v",
    "--help": "h",
    "--version": "V",
}


# The variables that point git at another config, or whose loss makes the pre-push
# hook let a push through; and one of them where a text may set it: an operand of a
# setter, NAME=, a nameref's value (`r=HOME`), `-vNAME`, `${NAME:=}` (not `$HOME`).
UNHOOKING = r"GIT_\w+|HOME|XDG_CONFIG_HOME|CLAUDECODE"
SETS_UNHOOKING = re.compile(rf"(?:^|[\s=]|^-v|\{{)(?:{UNHOOKING})(?:$|\s|:?=)")


def _config_name(name: str) -> bool:
    """Whether a variable points git at another config: a GIT_* one, HOME, XDG."""
    return name.startswith("GIT_") or name in CONFIG_HOMES


def _env_options(argv: Sequence[str]) -> list[tuple[str, str | None]]:
    """Return each option an `env` or `exec` word of argv gives before its command.

    As (`<wrapper> -<letter>`, its value), the way getopt reads them: `-iv` is -i and
    -v, `-uHOME` and `--unset=HOME` carry their value, a unique prefix of one of env's
    long options is that option, and env's bare `-` is its -i.
    """
    out: list[tuple[str, str | None]] = []
    for i, w in enumerate(argv):
        name = w.rpartition("/")[2]
        if name in VALUED_LETTERS:
            out += _wrapper_options(name, list(argv[i + 1 :]))
    return out


def _short(name: str, t: str) -> str | None:
    """Return env's long option or bare `-` as its short form; None for an unknown one.

    `--unset=HOME` is `-uHOME`; any other word is returned as it is.
    """
    if name != "env" or t == "--" or not t.startswith("-"):
        return t
    if t == "-":
        return "-i"
    if not t.startswith("--"):
        return t
    opt, _, value = t.partition("=")
    hits = [o for o in ENV_LONG if o.startswith(opt)]
    return f"-{ENV_LONG[hits[0]]}{value}" if len(hits) == 1 else None


def _wrapper_options(name: str, rest: list[str]) -> list[tuple[str, str | None]]:
    """Return the options wrapper name gives at the head of rest, as _env_options."""
    valued = VALUED_LETTERS[name]
    out: list[tuple[str, str | None]] = []
    while rest:
        t = _short(name, rest.pop(0))
        if t is None:
            break
        if t.startswith("-") and t != "--" and len(t) > 1:
            for k, ch in enumerate(t[1:], 2):
                if ch in valued:
                    value = t[k:] or (rest.pop(0) if rest else None)
                    out.append((f"{name} -{ch}", value))
                    if ch == "S" and value is not None:
                        # env splits it into its own options and command
                        rest[:0] = value.split()
                    break
                out.append((f"{name} -{ch}", None))
        elif not (name == "env" and re.match(r"[A-Za-z_]\w*=", t)):
            break
    return out


def _unhooking_name(name: str) -> bool:
    """Whether removing the variable name may run git with no hook of this plugin.

    One that points git at a config, CLAUDECODE, or a name the command computes.
    """
    return _config_name(name) or name == "CLAUDECODE" or bool(re.search(r"[$`]", name))


# A word part the shell globs or brace-expands: the word's value is not its text.
GLOB = re.compile(r"[*?]|\[.*\]|\{[^}]*(?:,|\.\.)")
# git push's options naming the program git runs for the remote, before any hook
PUSH_PROGRAMS = ("--receive-pack", "--exec")
# git's other subcommands that push: git runs the pre-push hook only from push, so none
# of their pushes is checked; each is held
PACK_PUSHES = frozenset({"send-pack", "http-push"})
# git's builtin commands (`git --list-cmds=builtins`) but those that push: git never
# runs an alias so named, so one reads the same whatever repository it runs in
GIT_BUILTINS = frozenset(
    [
        "add",
        "am",
        "annotate",
        "apply",
        "archive",
        "bisect",
        "blame",
        "branch",
        "bugreport",
        "bundle",
        "cat-file",
        "check-attr",
        "check-ignore",
        "check-mailmap",
        "check-ref-format",
        "checkout",
        "checkout--worker",
        "checkout-index",
        "cherry",
        "cherry-pick",
        "clean",
        "clone",
        "column",
        "commit",
        "commit-graph",
        "commit-tree",
        "config",
        "count-objects",
        "credential",
        "credential-cache",
        "credential-cache--daemon",
        "credential-store",
        "describe",
        "diagnose",
        "diff",
        "diff-files",
        "diff-index",
        "diff-tree",
        "difftool",
        "fast-export",
        "fast-import",
        "fetch",
        "fetch-pack",
        "fmt-merge-msg",
        "for-each-ref",
        "for-each-repo",
        "format-patch",
        "fsck",
        "fsck-objects",
        "fsmonitor--daemon",
        "gc",
        "get-tar-commit-id",
        "grep",
        "hash-object",
        "help",
        "hook",
        "index-pack",
        "init",
        "init-db",
        "interpret-trailers",
        "log",
        "ls-files",
        "ls-remote",
        "ls-tree",
        "mailinfo",
        "mailsplit",
        "maintenance",
        "merge",
        "merge-base",
        "merge-file",
        "merge-index",
        "merge-ours",
        "merge-recursive",
        "merge-recursive-ours",
        "merge-recursive-theirs",
        "merge-subtree",
        "merge-tree",
        "mktag",
        "mktree",
        "multi-pack-index",
        "mv",
        "name-rev",
        "notes",
        "pack-objects",
        "pack-redundant",
        "pack-refs",
        "patch-id",
        "pickaxe",
        "prune",
        "prune-packed",
        "pull",
        "range-diff",
        "read-tree",
        "rebase",
        "receive-pack",
        "reflog",
        "remote",
        "remote-ext",
        "remote-fd",
        "repack",
        "replace",
        "rerere",
        "reset",
        "restore",
        "rev-list",
        "rev-parse",
        "revert",
        "rm",
        "shortlog",
        "show",
        "show-branch",
        "show-index",
        "show-ref",
        "sparse-checkout",
        "stage",
        "stash",
        "status",
        "stripspace",
        "submodule--helper",
        "switch",
        "symbolic-ref",
        "tag",
        "unpack-file",
        "unpack-objects",
        "update-index",
        "update-ref",
        "update-server-info",
        "upload-archive",
        "upload-archive--writer",
        "upload-pack",
        "var",
        "verify-commit",
        "verify-pack",
        "verify-tag",
        "version",
        "whatchanged",
        "worktree",
        "write-tree",
    ]
)


def unread_program(c: Cmd | Opaque) -> bool:
    """Whether part c runs a program the guard reads in no directory at all.

    A static name on PATH or an absolute path that is no git, shell, runner or program
    that runs its words (_proven), or an interpreter: `make` in a directory the walk
    knows is not read either. A relative path is: the script there.
    """
    if isinstance(c, Opaque) or not c.words or not c.words[0].static:
        return False
    text = c.words[0].text
    if "/" in text and not text.startswith("/"):
        return False
    if text in ("[", ":"):  # builtins, no plain program name (PLAIN_PROGRAM)
        return True
    return c.name != "git" and (interpreter_named(c.name) or _proven(c.words, set()))


def reads_anywhere(c: Cmd | Opaque) -> bool:
    """Whether part c pushes nothing whatever directory it runs in.

    Assignments alone, a `cd`, or git with a static builtin subcommand outside the
    push family (GIT_BUILTINS); any other git may run an alias that directory's config
    defines, and any other part a file there.
    """
    if isinstance(c, Opaque):
        return False
    if not c.words or c.argv[:1] == ["cd"]:
        return True
    g = git_args(c) if c.name == "git" else None
    return g is not None and g[1] in GIT_BUILTINS


def lone_push(command: str, found: Sequence[Event]) -> bool:
    """Whether the command is one `git push` alone, perhaps after `cd <path> &&`.

    Each a simple command with no wrapper or glob and static words, no assignment but
    a bypass the user is asked for (`DSP_SKIP_REVIEW=1`), and no other word (a `for`
    loop, a `{ }` group, `!`); git with no option before `push` but `-C <path>`, its
    repository checked as `cd <path> && git push` is, and none naming the program it
    runs for the remote (`--receive-pack`, `--exec`, or a prefix of one: git takes
    abbreviations). Its output may go to a file a static word names (`2>&1`,
    `>f`, `&>f`) and through one pipeline of read-only filters (PIPE_FILTERS); it
    reads no input redirect. Only such a push is checked: anything beside it (an editor
    it runs, git config, a loop variable) may change what it sends or the hooks git runs
    without naming them.
    """
    cmds = [c for _, c in found if isinstance(c, Cmd)]
    if any(isinstance(c, Opaque) for _, c in found) or not all(
        not (c.via or c.loose)
        and all(n in SKIP_NAMES and v.static for n, v in c.assigns)
        and all(
            w.static and not any(k == "lit" and GLOB.search(s) for k, s in w.parts)
            for w in c.words
        )
        for c in cmds
    ):
        return False
    lead = 1 if cmds and cmds[0].argv[:1] == ["cd"] else 0
    match [c.argv for c in cmds[: lead + 1]]:
        case [["cd", to], argv] if not to.startswith("-") and cmds[1].after == "&&":
            pass
        case [argv] if not lead:
            pass
        case _:
            return False
    # each `-C <path>` git is given: never `-C ''`, which leaves git where it is
    i = 1
    while argv[i : i + 1] == ["-C"] and re.match(r"[^-]", [*argv, ""][i + 1]):
        i += 2
    if (
        argv[:1] != ["git"]
        or argv[i : i + 1] != ["push"]
        or not all(c.after in ("|", "|&") and _filter(c) for c in cmds[lead + 1 :])
        or _top_words(command)
        != [
            a for c in cmds for a in [*(f"{n}={v.text}" for n, v in c.assigns), *c.argv]
        ]
        or not _output_only(command, cd=bool(lead))
    ):
        return False
    heads = [a.split("=", 1)[0] for a in argv[i + 1 :]]
    return not any(
        h.startswith("--") and h != "--" and n.startswith(h)
        for h in heads
        for n in PUSH_PROGRAMS
    )


# ripgrep's options that run a program on each file it searches (`-z` as well)
RG_PROGRAMS = ("--pre", "--search-zip")


def _filter(c: Cmd) -> bool:
    """Whether c is a read-only filter of a push's output, with no assignment.

    The filters are commands.PIPE_FILTERS, imported only when a push is piped.
    """
    from dsp_route import commands  # noqa: PLC0415 — only a piped push pays it

    if c.assigns or c.argv[0] not in commands.PIPE_FILTERS:
        return False
    rest = c.argv[1:]
    if c.argv[0] == "cat":
        return not rest
    return c.argv[0] != "rg" or not any(
        w.startswith(RG_PROGRAMS) or (re.match(r"-[^-]", w) and "z" in w) for w in rest
    )


def _output_only(command: str, *, cd: bool) -> bool:
    """Whether each top-level operator joins a lone push's pipeline or sends output.

    `&&` (after a `cd`), `|`, `|&` and a newline; a redirect of output to a descriptor
    (`2>&1`) or to a file a static word names, with no `$`, backtick or glob. No input
    redirect (`<`, a here-doc or here-string), `( )`, `;` or `&`, and none on the `cd`
    (cd): the shell opens its file before the `cd`, where a target is read after it.
    """
    tokens = scan(command)[0]
    for t, target in zip(tokens, [*tokens[1:], None], strict=True):
        if not isinstance(t, str):
            continue
        if isinstance(t, Redirect) and cd:
            return False
        cd = cd and t != "&&"
        if not isinstance(t, Redirect):
            if t not in ("&&", "|", "|&", "\n"):
                return False
            continue
        if (t.fd is not None and not t.fd.isdigit()) or not isinstance(target, Word):
            return False
        text = target.text
        if t == ">&" and text.isdigit():
            continue
        if (
            t not in (*OUTPUTS, ">&")
            or text in ("", "-")
            or not target.static
            or re.search(r"[$`]", text)
            or GLOB.search(text)
        ):
            return False
    return True


def _top_words(command: str) -> list[str]:
    """Return the words of the command's top level, but redirect targets."""
    out: list[str] = []
    target = False
    for t in scan(command)[0]:
        if isinstance(t, str):
            target = t in REDIRECTS
        elif not target:
            out.append(t.text)
        else:
            target = False
    return out


def _abbreviates(word: str, *names: str) -> bool:
    """Whether word is one of the long options names, or a prefix of one, as git reads.

    Git takes an unambiguous prefix of a long option (`--al` for `--all`); one prefix of
    two names is ambiguous to git, which then refuses the push. A `=value` is ignored.
    """
    head = word.split("=", 1)[0]
    return (
        head.startswith("--")
        and head != "--"
        and any(n.startswith(head) for n in names)
    )


def _unsets_config(words: Sequence[str]) -> bool:
    """Whether words remove an unhooking variable (`env -u HOME`, `env -u "$N"`)."""
    return any(
        o == "env -u" and v is not None and _unhooking_name(v)
        for o, v in _env_options(words)
    )


@dataclasses.dataclass
class Seen:
    """What the command did before a push that changes how the push reads."""

    git_env: bool = False
    config_env: bool = False
    pushd: bool = False
    # IFS or any variable may be set where the walk cannot see it (written_unseen): no
    # value is known, and an unquoted one may split anywhere
    ifs: bool = False
    # a `cd` went where only such a value says: a part run there but reads_anywhere
    # may push
    lost: bool = False


@dataclasses.dataclass
class State:
    """A walk's variables, exported names, what it saw, and the directory it ends in."""

    env: Env
    exported: set[str]
    seen: Seen
    pushing: bool
    dir: str | None = None
    # whether text of the command that is not proved data shows a push (shows_push), and
    # whether any of its text, data or not, has a push word (names_push_word)
    showing: bool = False
    naming: bool = False


@dataclasses.dataclass
class Push:
    """A push the command runs: what the check needs of it.

    form is set for a push whose target the command does not let the guard read; lone,
    for one that is the whole command (lone_push), the only push the guard checks;
    writes, the files a lone push's redirects write; dash_c, whether git is given its
    directory by `-C`; shown, whether what the walk read shows a push: a git command
    that pushes, or text that spells one. A part that only may push is not shown, and
    runs: git's pre-push hook checks what it sends.
    """

    dir: str | None
    form: str | None = None
    opts: list[str] = dataclasses.field(default_factory=list[str])
    args: list[str] = dataclasses.field(default_factory=list[str])
    git_env: bool = False
    pushd: bool = False
    lone: bool = False
    writes: list[str] = dataclasses.field(default_factory=list[str])
    dash_c: bool = False
    shown: bool = False


def _tokens(command: str) -> list[tuple[Word, int, bool]]:
    """Return each word words() reads in command, as it reads them.

    With the index in the list of the top-level word it is read from, and whether a
    `$( )`, backticks, `<( )` or `>( )` holds it.
    """
    out: list[tuple[Word, int, bool]] = []

    def collect(
        tokens: list[Token], text: str, top: int | None, *, nested: bool
    ) -> None:
        for t in tokens:
            if isinstance(t, str):
                continue
            at = len(out) if top is None else top
            out.append((t, at, nested))
            for sub in t.subs:
                collect(sub, text, at, nested=True)
            if t.static and t.text != text and SYNTAX.search(t.text):
                collect(scan(t.text)[0], t.text, at, nested=nested)

    collect(scan(command)[0], command, None, nested=False)
    return out


def _writes(c: Cmd) -> bool:
    """Return whether c writes a file: a redirect, tee's, dd's, `sed -i`, `perl -i`."""
    return (
        any(op in OUTPUTS and w.text != "/dev/null" for op, w in c.redirects)
        or c.name in ("tee", "dd", "sponge")
        or (
            c.name in ("sed", "perl")
            and any(re.match(r"-[a-zA-Z]*i|--in-place", t) for t in c.argv[1:])
        )
    )


def _blanked(command: str, spans: Iterable[tuple[int, int]]) -> str:
    """Return command with each span's text but its newlines turned to blanks."""
    chars = list(command)
    for a, b in spans:
        for i in range(a, b):
            if chars[i] != "\n":
                chars[i] = " "
    return "".join(chars)


def _comments(
    command: str, covered: Sequence[tuple[int, int]]
) -> list[tuple[int, int]]:
    """Return the span of each comment in command: a `#` outside every covered span."""
    out: list[tuple[int, int]] = []
    for m in re.finditer("#", command):
        p = m.start()
        if any(a <= p < b for a, b in [*covered, *out]):
            continue
        end = command.find("\n", p)
        out.append((p, len(command) if end < 0 else end))
    return out


def _fresh_state() -> State:
    """Return the state a walk of the whole command starts from.

    Whether it pushes is set by the walk (_Walk._pushing): a push word counts only in
    a part not proved data, never in a word holding push (`events=push`, `push:none`,
    `a.push(`), which held five agents' local work on 2026-10-31.
    """
    return State(
        # OLDPWD is the hook's, not the shell's: `cd -` before any `cd` is computed
        env={k: v for k, v in os.environ.items() if k != "OLDPWD"},
        exported=set(os.environ),
        seen=Seen(),
        pushing=False,
    )


class _Walk:
    """One walk of a command's events, with the shells' directories and variables."""

    def __init__(
        self, command: str, cwd: str | None, depth: int, state: State | None
    ) -> None:
        """Read the command, and what its words say about the files it writes."""
        decoded = [w.text for w in words(command)]
        self.state: State = state or _fresh_state()
        text = " ".join([command, *decoded])
        # a script's text runs after what ran it, which may have redefined `cat` or the
        # shell (an exported function): only the command itself feeds a shell a file
        self.found: list[Event] = events(command, pipes=depth == 0)
        self.seen: Seen = self.state.seen
        self.seen.ifs |= written_unseen(command, self.state.env)
        self.depth: int = depth
        self.command: str = command  # the text a fed program's heredoc is found in
        self.pushes: list[Push] = []
        # a GIT_*, HOME or XDG_CONFIG_HOME variable, or `config` anywhere (`git config
        # alias.p push`, `>> .git/config`): an alias read now may not be the one the
        # command runs
        if "config" in text or _unsets_config(decoded) or self._sets_unhooking(decoded):
            self._config()
        # the names of files a command may write: a redirect target, a script a shell
        # runs, a word of a command that writes none it names is not one (`chmod +x x.sh
        # && ./x.sh` was held); a script so named twice may be written before it runs
        # a string git or a wrapper may run as shell still names what it writes
        written = [t.text for t, _ in redirects(command, every_string=True)]
        # only a push that is the whole command is checked: anything beside it may
        # change what it sends
        self.lone: bool = depth == 0 and lone_push(command, self.found)
        self.writes: list[str] = [t for t in written if t != "/dev/null"]
        for _, c in self.found:
            if isinstance(c, Cmd) and c.words and c.name not in READ_ONLY:
                written += [w.text for w in c.words]
            elif isinstance(c, Opaque) and c.script:
                written.append(c.script.text)
        self.named: list[str] = [_basename(t) for t in written]
        # a directory named twice may be made before a `cd` or `-C` into it (`mkdir -p
        # out && cd out`, `git clone <url>/x.git && cd x`)
        counts = collections.Counter(
            _basename(t.rstrip("/")).removesuffix(".git") for t in decoded
        )
        self.made: set[str] = {n for n, k in counts.items() if k > 1}
        # each shell's directory, its variables, and (dir,) where a `cd` that failed
        # left it
        self.stack: list[Frame] = [(cwd, self.state.env, None)]
        # whether the command's first part is a plain top-level one (plain_first), and
        # whether the part walked is it: nothing ran before it that could write a value
        self.plain: bool = depth == 0 and plain_first(command, self.found)
        self.fresh: bool = False
        # a child walk (a script, a runner's words, a spawned line) keeps its parent's
        self.pushing: bool = (
            self._pushing(command, self.found, cwd) or self.state.pushing
        )
        self.state.pushing = self.pushing
        self.showing: bool = self.state.showing
        self.state.naming |= names_push_word(text)

    def walk(self) -> list[Push]:
        """Return each push the command runs; the state records where it ends."""
        for i, (kind, c) in enumerate(self.found):
            self.fresh = i == 0 and self.plain
            if kind == "open":
                here, env, failed = self.stack[-1]
                self.stack.append((here, dict(env), failed))
            elif c is None:
                if len(self.stack) > 1:
                    _ = self.stack.pop()
            else:
                if (
                    self.seen.lost
                    and self.stack[-1][0] is None
                    and not reads_anywhere(c)
                    and (self.pushing or not unread_program(c))
                ):
                    # in a directory a value the walk does not know chose: any one
                    self.pushes.append(Push(dir=None))
                self._walk_part(c)
        self.state.dir = shell = self.stack[0][0]
        for p in self.pushes:
            p.shown |= self.showing
            p.lone, p.writes = self.lone, self.writes
            if p.dash_c and p.writes:
                # the shell opens a redirect's file where it runs, not in git's `-C`
                p.lone = p.lone and shell is not None
                p.writes = [str(pathlib.Path(shell or "", _home(t))) for t in p.writes]
        return self.pushes

    def _walk_part(self, c: Cmd | Opaque) -> None:
        """Walk one part, and mark its pushes shown when the part itself says push.

        Whatever branch read it as a push it only may be: its words, values and files
        decide in one place.
        """
        here, env, _ = self.stack[-1]
        n, before = len(self.pushes), dict(env)
        if isinstance(c, Opaque):
            self._opaque(c)
        else:
            self._command(c)
        unshown = [p for p in self.pushes[n:] if not p.shown]
        if unshown and self._says_push(c, here, before):
            for p in unshown:
                p.shown = True

    def _says_push(self, c: Cmd | Opaque, here: str | None, env: Env) -> bool:
        """Whether the words of part c, or the file fed to it, show a push.

        Not a git command that only reads or takes a message (`git commit -m '…'`).
        """
        g = git_args(c) if isinstance(c, Cmd) else None
        if g and (g[1] in RUNNER_READS or g[1] in TAKES_TEXT):
            return False
        if words_show_push(c.words, env, here):
            return True
        if not isinstance(c, Cmd) or not c.fed:
            return False
        text = read_script(resolved(c.fed, env, ifs=self.seen.ifs), here)
        return text is not None and shows_push(text)

    def _pushing(self, command: str, found: Sequence[Event], cwd: str | None) -> bool:
        """Return whether a push word sits in text of command that is not proved data.

        Today's test (a `push` word, a line running git with push after it) over the
        text left once the words and heredocs of proved-data parts (_proved) and the
        comments are blanked, and over each line a body spawns, which is never data. A
        runner's word its child walk runs as a command line (_runner) counts as itself:
        that walk reads it as shell code.
        """
        toks = _tokens(command)
        blank, bodies, spawned, run = self._proved(command, found, cwd, toks)
        tops = [(w.start, w.end) for i, (w, top, _) in enumerate(toks) if top == i]
        located: list[tuple[int, int]] | None = []
        for i, (w, top, _) in enumerate(toks):
            if top == i and w.heredoc is not None and located is not None:
                at = command.find(w.heredoc, w.end)
                located = [*located, (at, at + len(w.heredoc))] if at >= 0 else None
        notes = [] if located is None else _comments(command, [*tops, *located])
        spans = [(toks[t][0].start, toks[t][0].end) for t in blank]
        text = "\n".join([_blanked(command, [*spans, *bodies, *notes]), *spawned])
        decoded = [
            w.text
            for w, top, _ in toks
            if top not in blank and not (top in run and w.source != command)
        ]
        decoded += [w.text for line in spawned for w in words(line)]
        self.state.showing |= shows_push(text) or shows_push(" ".join(decoded))
        return "push" in decoded or bool(GIT_PUSH_LINE.search(text))

    def _dispatch(self, cmd: Cmd, here: str | None) -> str:
        """Return what a command with a name runs: the branch _simple takes for it.

        `pushd`, `cd`, `runner` (runner_name), `bodies` (an interpreter), `through`
        (OPAQUE), `git`, `script` (a file run_script reads), else `none`.
        """
        tests = (
            ("pushd", lambda: cmd.name in ("pushd", "popd")),
            ("cd", lambda: cmd.name == "cd"),
            ("runner", lambda: runner_name(cmd.argv) is not None),
            ("bodies", lambda: interpreter_named(cmd.name)),
            ("through", lambda: cmd.name in OPAQUE),
            ("git", lambda: git_args(cmd) is not None),
            (
                "script",
                lambda: (
                    self.depth < SCRIPT_DEPTH
                    and run_script(cmd.words[0], here) is not None
                ),
            ),
        )
        return next((run for run, test in tests if test()), "none")

    def _git_dir(self, opts: GitOptions, here: str | None, env: Env) -> str | None:
        """Return the directory git's `-C` options leave it in; None when unread.

        A bare `-C` is a usage error: git runs nothing.
        """
        for opt, value in opts:
            if opt == "-C":
                to = value and value_of(value, env, ifs=self.seen.ifs)
                here = cd(here, to, self.made) if value else MISSING_DIR
        return here

    def _git_reads(
        self,
        parsed: tuple[GitOptions, str | None, list[Word]],
        here: str | None,
        env: Env,
        *,
        config_env: bool,
    ) -> bool:
        """Return whether a git command runs nothing _git records (git_reads)."""
        opts, sub, args = parsed
        repo = self._git_dir(opts, here, env)
        sub, texts, form = unalias(
            repo, sub, [w.text for w in args], opts, config_env=config_env
        )
        return git_reads(sub, texts, form)

    def _part(
        self, c: Cmd, run: str, here: str | None, env: Env, *, config_env: bool
    ) -> tuple[bool, bool, list[str]]:
        """Return whether part c, which runs run (_dispatch), is data, can be read.

        And the lines its bodies spawn. Data: a command that runs nothing, a git that
        runs nothing _git records, an interpreter with a body the reader finds and
        every body `data` or `read` with no command it builds (its text but the lines
        it spawns). Read: data, a `cd` or a git command.
        """
        from dsp_route import commands  # noqa: PLC0415 — only an interpreter pays it

        data, lines = False, list[str]()
        if run == "none":
            data = "/" not in c.name
        elif run == "git" and (parsed := git_args(c)):
            data = self._git_reads(parsed, here, env, config_env=config_env)
        elif run == "bodies":
            # a body the reader does not find (`ruby3.2 -e`) is no data
            readings = commands.spawn_readings(c, self.command)
            data = bool(readings) and all(
                r.spawned.state == "data"
                or (r.spawned.state == "read" and not r.spawned.k7)
                for r in readings
            )
            lines = [line for r in readings for line in r.spawned.lines]
        # a runner or a script may run a file the line writes first, unread
        return data, data or run in ("cd", "git"), lines

    def _parts(
        self, found: Sequence[Event], cwd: str | None
    ) -> list[tuple[Cmd, str, bool, bool, list[str]]] | None:
        """Return each part of found with what it runs and whether it is data.

        As (part, its _dispatch, whether it is data itself, whether the walk can read
        it, the lines its bodies spawn: _part), replaying only `cd` and plain
        assignments; None when found holds a part the walk cannot place (one the
        reader cannot follow). After a `cd` it cannot resolve, a `pushd`, or a command
        name it computes, no later part is data.
        """
        stack: list[tuple[str | None, Env]] = [(cwd, dict(self.state.env))]
        config_env = self.seen.config_env or self.seen.git_env
        lost = False
        out: list[tuple[Cmd, str, bool, bool, list[str]]] = []
        for i, (kind, c) in enumerate(found):
            if kind == "open":
                stack.append((stack[-1][0], dict(stack[-1][1])))
                continue
            if c is None:
                if len(stack) > 1:
                    _ = stack.pop()
                continue
            if isinstance(c, Opaque):
                return None
            here, env = stack[-1]
            if not c.words:
                for name, value in c.assigns:
                    env[name] = value.expand(env)
                config_env |= any(
                    n.startswith("GIT_") or _config_name(n) for n, _ in c.assigns
                )
                out.append((c, "assign", False, True, []))
                continue
            lost = lost or c.loose or not c.words[0].static
            run = "lost" if lost else self._dispatch(c, here)
            if run == "cd":
                to = next((w for w in c.words[1:] if w.text not in ("-L", "-P")), None)
                # read as _cd reads a plain `cd` the command runs first
                fresh = i == 0 and self.plain
                new = (
                    None
                    if to is None or to.text in ("-", "--")
                    else value_of(
                        to,
                        env,
                        ifs=odd_ifs(env) if fresh else self.seen.ifs,
                        fresh=fresh,
                    )
                )
                new = new and cd(here, new, self.made)
                lost = new in (None, MISSING_DIR)
                stack[-1] = (new, env)
            lost = lost or run == "pushd"
            out.append((c, run, *self._part(c, run, here, env, config_env=config_env)))
        return out

    def _proved(
        self,
        command: str,
        found: Sequence[Event],
        cwd: str | None,
        toks: Sequence[tuple[Word, int, bool]],
    ) -> tuple[set[int], list[tuple[int, int]], list[str], set[int]]:
        """Return the top-level words (_tokens) and heredoc bodies of command to blank.

        A part is proved data when it runs nothing (_parts), no `$( )` or the like holds
        it, its output reaches no part in its pipeline that is not data, and it writes
        no file while any part of the line is one the walk cannot read. A runner's
        words are never data: they are judged in its child walk and here. A word is
        blanked when every part holding it is so; a heredoc fed to a data part that
        does not expand, too. Then the lines the parts' bodies spawn, and the top-level
        words a runner's child walk runs as a command line (_runner).
        """
        parts = self._parts(found, cwd)
        where: dict[tuple[str | None, int, int], list[tuple[int, bool]]] = {}
        for w, top, nested in toks:
            where.setdefault((w.source, w.start, w.end), []).append((top, nested))
        if parts is None:
            return set(), [], [], set()
        spawned = [line for *_, lines in parts for line in lines]
        run = {
            i
            for c, kind, *_ in parts
            if kind == "runner"
            for i, (w, top, _) in enumerate(toks)
            if top == i
            and w.source == command
            and w.static
            and re.search(r"[\s;&|]", w.text)
            and any(
                (x.source, x.start, x.end) == (command, w.start, w.end)
                for x in c.words[1:]
            )
        }
        unreadable = not all(readable for *_, readable, _ in parts)
        data: dict[int, bool] = {}
        owners: dict[int, list[bool]] = {}
        bodies: list[tuple[int, int]] = []
        # per pipeline, the furthest place a part read so far (all later) is not data
        worst: dict[int, int] = {}
        for k in range(len(parts) - 1, -1, -1):
            c, _, itself, _, _ = parts[k]
            ws = [*c.words, *(w for _, w in c.redirects)]
            hits = [where.get((w.source, w.start, w.end)) for w in ws]
            if any(h is None for h in hits):
                return set(), [], spawned, run
            downstream = all(worst.get(id(p), -1) <= i for p, i in c.at)
            flows = (
                downstream
                and not any(n for h in hits if h for _, n in h)
                and not (unreadable and _writes(c))
            )
            data[k] = flows and itself
            for q, j in () if data[k] else c.at:
                worst[id(q)] = max(worst.get(id(q), -1), j)
            for h in hits:
                for top, _ in h or ():
                    owners.setdefault(top, []).append(data[k])
            for op, w in c.redirects if data[k] else ():
                if op in ("<<", "<<-") and w.heredoc and not w.expands:
                    at = command.find(w.heredoc, w.end) if w.source == command else -1
                    bodies += [(at, at + len(w.heredoc))] if at >= 0 else []
        return {t for t, o in owners.items() if all(o)}, bodies, spawned, run

    def _config(self) -> None:
        """Record that the command changes git's config or where git reads it."""
        self.seen.config_env = True

    def _sets_unhooking(self, decoded: Sequence[str]) -> bool:
        """Whether the command may set an UNHOOKING variable other than by NAME=value.

        A setter builtin (`read HOME`, `printf -v HOME`, a nameref `declare -n r=HOME`),
        `${HOME:=…}`, or a `for`/`select` loop variable.
        """
        texts = setting_texts(self.found, UNHOOKING)
        loops = [n for k, n in itertools.pairwise(decoded) if k in ("for", "select")]
        return any(SETS_UNHOOKING.search(t) for t in [*texts, *loops])

    def _child(self, env: Env, pre: Mapping[str, str | None]) -> State:
        """Return the state of a child process of the shell, with the prefixes pre.

        It gets only exported variables and its prefixes, and what it changes stays in
        it.
        """
        exported, seen = self.state.exported, self.seen
        git_pre = any(n.startswith("GIT_") for n in pre)
        return dataclasses.replace(
            self.state,
            env={**{k: v for k, v in env.items() if k in exported}, **pre},
            exported=set(exported) | set(pre),
            seen=dataclasses.replace(
                seen,
                git_env=seen.git_env or git_pre,
                config_env=seen.config_env
                or git_pre
                or any(n in CONFIG_HOMES for n in pre),
            ),
        )

    def _run(
        self,
        script: Word,
        text: str | None,
        *,
        sourced: bool,
        assigns: Sequence[Assign] = (),
    ) -> str | None:
        """Walk a script file the command runs; return the shell's directory after it.

        The prefixes assigns (`GIT_DIR=x ./deploy.sh`) hold while it runs; a sourced one
        shares the shell, and the directory it ends in is the command's after it.
        """
        here, env, _ = self.stack[-1]
        seen = self.seen
        pre = {n: v.expand(env) for n, v in assigns}
        git_pre = any(n.startswith("GIT_") for n in pre)
        config_pre = git_pre or any(n in CONFIG_HOMES for n in pre)
        before = {n: (n in env, env.get(n)) for n in pre}  # whether the shell set it
        if sourced:
            env.update(pre)
            seen.git_env |= git_pre
            seen.config_env |= config_pre
            inner = dataclasses.replace(self.state, env=env)
        else:
            inner = self._child(env, pre)
        if text is not None:
            self.pushes.extend(walk(text, here, self.depth + 1, inner))
        # a prefix holds while the sourced file runs; a value the file set itself stays
        if sourced:
            self.state.naming |= inner.naming
            for n, (was, old) in before.items():
                if n in env and env[n] == pre[n]:
                    if not was:
                        _ = env.pop(n, None)
                    else:
                        env[n] = old
        # a file named for push (`push.sh`); a directory so named holds a route's review
        # probes
        name = _basename(script.text)
        if (self.pushing or "push" in name) and (
            text is None or self.named.count(name) > 1
        ):
            # unreadable, or written by the command before it runs: not the file read
            # now
            self.pushes.append(Push(dir=here, form=f"a push run through {script.text}"))
        elif text is None and self._lost(script, here):
            self.pushes.append(Push(dir=here, form="a script the command computes"))
        return inner.dir if sourced and text is not None else here

    def _hidden(self, word: Word, env: Env, *, fresh: bool = False) -> bool:
        """Whether word reads a value the walk would know but for a write it cannot see.

        While any variable may be set unseen (Seen.ifs; for a fresh word, of the part
        the command runs first, only the hook's own IFS), or one word reads is set by a
        builtin or the like (_known); `~` reads HOME. Not one whose value the walk
        cannot compute anyway: each name it reads holds a command's output (`X=$(ls);
        $X`).
        """
        names = _names(word)
        ifs = odd_ifs(env) if fresh else self.seen.ifs
        return (
            names != []
            and (ifs or not _known(word, fresh=fresh))
            and (names is None or any(env.get(n, "") is not None for n in names))
        )

    def _splits(self, ws: Sequence[Word]) -> bool:
        """Whether a word of ws is an unquoted value split on an IFS it cannot read.

        A runner's words may so become `git push` (`sudo $P`) while IFS may differ
        (Seen.ifs).
        """
        return self.seen.ifs and any(not w.static and _unquoted(w) for w in ws)

    def _lost(self, script: Word, here: str | None) -> bool:
        """Whether script is a relative path in a directory the walk cannot see set.

        A sourced file it could not read may have changed it (Seen.ifs, here None).
        """
        return here is None and self.seen.ifs and not script.text.startswith(("/", "~"))

    def _opaque(self, c: Opaque) -> None:
        """Walk what a shell runs that the reader cannot see: a script file it reads."""
        here, env, failed = self.stack[-1]
        script = c.script and resolved(c.script, env, ifs=self.seen.ifs)
        text = read_script(script, here) if self.depth < SCRIPT_DEPTH else None
        unread = c.sourced and (not script or text is None)
        if unread:
            # a file sourced unread may set any variable, and `cd`: none is known after
            # it, nor the directory
            env.clear()
        if script and self._hidden(script, env):
            # unread, or read through a `~` of a HOME set unseen, only for a value the
            # walk does not know: it may be any script
            self.pushes.append(Push(dir=here, form="a script the command computes"))
        if script:
            after = self._run(script, text, sourced=c.sourced, assigns=c.assigns)
            self.stack[-1] = (None if unread else after, env, failed)
        else:
            if c.held or self.pushing or names_push(c.words, env, here, self.named):
                self.pushes.append(Push(dir=here, form=f"a push run through {c}"))
            if unread:
                self.stack[-1] = (None, env, failed)

    def _computed_name(self, cmd: Cmd, here: str | None, env: Env) -> str | None:
        """Return the program cmd's computed name is read as, else None, held if unread.

        None too for a name the walk cannot compute anyway in a command naming no push.
        """
        pushes = self.pushing or names_push(cmd.words, env, here, self.named)
        if not pushes and (program := _computed_program(cmd.words[0])):
            return program
        if pushes or self._hidden(cmd.words[0], env):
            # read as git's, the words after the name push (`$G -C d push`)
            shown = self._git_pushes([literal("git"), *cmd.words[1:]], here)
            form = "a command name the command computes"
            self.pushes.append(Push(dir=here, form=form, shown=shown))
        return None

    def _command(self, c: Cmd) -> None:
        """Walk a simple command: after a failed `cd`, a computed name, assignments."""
        here, env, failed = self.stack[-1]
        if failed and c.after == "||" and c.name in ("exit", "return"):
            # `cd x || exit`: what follows runs only where the `cd` went
            self.stack[-1] = (here, env, None)
            return
        if failed and c.after != "&&":
            # a `cd` that fails leaves the shell where it was; only its `&&` chain is
            # skipped
            here, failed = failed[0], None
            self.stack[-1] = (here, env, None)
        # a computed first word that resolves to NAME=value is an assignment `env`
        # makes, which the reader left in place: the command's name is past it (`V=X;
        # env "$V=1" git push`)
        assigned = bool(
            c.words
            and not c.words[0].static
            and re.fullmatch(
                r"[A-Za-z_]\w*=.*", c.words[0].expand(env) or "", re.DOTALL
            )
        )
        # an unquoted value names the command, and git's options and subcommand, by the
        # words bash splits it into (`P='-c a=b'; git $P grep x`)
        ifs = self.seen.ifs
        cmd = Cmd(c.assigns, split_command(c.words, env, ifs=ifs), c.after)
        # what its stdin reads, and where it runs, locate a program fed to it
        # (`printf … | python3 -`)
        cmd.fed, cmd.fed_text, cmd.redirects, cmd.at = (
            c.fed,
            c.fed_text,
            c.redirects,
            c.at,
        )
        if cmd.words and (assigned or not cmd.words[0].static):
            program = self._computed_name(cmd, here, env)
            if not program:
                return
            cmd.words[0] = literal(program)
        if not cmd.argv:
            # set in the shell: they hold for every later command
            for name, value in cmd.assigns:
                env[name] = value.expand(env)
            self.seen.git_env |= any(n.startswith("GIT_") for n, _ in cmd.assigns)
            if any(_config_name(n) for n, _ in cmd.assigns):
                self._config()
            return
        if "/" in cmd.words[0].text and self._lost(cmd.words[0], here):
            self.pushes.append(Push(dir=here, form="a script the command computes"))
        self._simple(cmd, here, env, failed)

    def _declare(self, cmd: Cmd, env: Env) -> None:
        """Record the variables `export`, `declare` and the like set and export."""
        exports = cmd.name == "export" or any(
            re.fullmatch(r"-\w*x\w*", t) for t in cmd.argv[1:]
        )
        for w in cmd.words[1:]:
            name, eq, _ = w.text.partition("=")
            if exports and VARIABLE.fullmatch(name):
                self.state.exported.add(name)
            self.seen.git_env |= bool(eq) and name.startswith("GIT_")
            if eq and _config_name(name):
                self._config()
            if eq and VARIABLE.fullmatch(name):
                value = w.expand(env)
                env[name] = value.partition("=")[2] if value is not None else None

    def _simple(self, cmd: Cmd, here: str | None, env: Env, failed: Failed) -> None:
        """Walk a command with a name and words: `cd`, a wrapper, git, a script file."""
        prefix_git = any(n.startswith("GIT_") for n, _ in cmd.assigns)
        prefix_config = any(n in CONFIG_HOMES for n, _ in cmd.assigns)
        if cmd.name in DECLARERS:
            self._declare(cmd, env)
        elif cmd.name == "unset" and any(
            _unhooking_name(w.text) or not w.static for w in cmd.words[1:]
        ):
            # git reads its config from where HOME and GIT_* no longer point, and with
            # no CLAUDECODE the hook lets the push through
            self._config()
        # a prefix holds for its own command only (`GIT_PAGER=cat git log; git push`)
        git_env = self.seen.git_env or prefix_git
        config_env = self.seen.config_env or prefix_config or git_env
        run = self._dispatch(cmd, here)
        if run == "pushd":
            self.seen.pushd = True
        elif run == "cd":
            self._cd(cmd, here, env, failed)
        elif run == "runner" and (program := runner_name(cmd.argv)):
            self._runner(cmd, here, program, elsewhere=True)
        elif run == "bodies":
            self._bodies(cmd, here, env)
        elif run == "through":
            self._through(cmd, here, config_env=config_env)
        elif (
            run == "git"
            and (parsed := git_args(cmd))
            and not self._split_git(cmd, parsed, here)
        ):
            self._git(parsed, here, env, git_env=git_env, config_env=config_env)
        elif run == "script" and (text := run_script(cmd.words[0], here)) is not None:
            _ = self._run(cmd.words[0], text, sourced=False, assigns=cmd.assigns)

    def _split_git(
        self,
        cmd: Cmd,
        parsed: tuple[GitOptions, str | None, list[Word]],
        here: str | None,
    ) -> bool:
        """Record, and return whether, git's words split in a way the walk cannot read.

        Each unquoted expansion up to and including its subcommand, an option's value
        included, that split_command left whole: its value is unknown, holds a glob
        character or is the hook's, or IFS may differ (Seen.ifs), and it may split into
        push (`-c $P`, `--git-dir=$G`). Not a `-C` value before a static subcommand that
        reads (RUNNER_READS), in a command that names no push.
        """
        opts, sub, args = parsed
        head = cmd.words[1 : len(cmd.words) - len(args)]
        reads = sub in RUNNER_READS and git_reads(sub, [w.text for w in args], None)
        if reads and not self.pushing:
            dirs = [id(v) for o, v in opts if o == "-C"]
            head = [w for w in head if id(w) not in dirs]
        split = any(not w.static and _unquoted(w) for w in head)
        if split:
            # with a push word on the line, what the walk cannot read of git's own words
            # is where that push goes; a `-C` value alone hides no subcommand
            dirs = [id(v) for o, v in opts if o == "-C"]
            computed = any(not w.static and id(w) not in dirs for w in head)
            shown = (computed and self.state.naming) or self._git_pushes(
                cmd.words, here
            )
            form = "a git subcommand the command computes"
            self.pushes.append(Push(dir=here, form=form, shown=shown))
        return split

    def _bodies(self, cmd: Cmd, here: str | None, env: Env) -> None:
        """Record the pushes an interpreter's program texts start (spawn_readings).

        While the command names push, a `-c`/`-e` program (program_flag) is held as a
        form, whatever its body reads as, and so is every body the reader finds; one it
        cannot read, or one that runs a command it builds, also when the body names
        push. Each command line a read body spawns is walked beside that, in a child of
        the shell with the command's prefixes: the body may change its directory or
        variables first, so a line read so never stands in for the hold.
        """
        from dsp_route import commands  # noqa: PLC0415 — only an interpreter pays it

        flag = program_flag(cmd)
        if self.pushing and flag:
            self.pushes.append(Push(dir=here, form=f"a push run through `{flag}`"))
        pre = {n: v.expand(env) for n, v in cmd.assigns}
        for r in commands.spawn_readings(cmd, self.command):
            s = r.spawned
            for line in s.lines if s.state == "read" else ():
                self.pushes += walk(line, here, self.depth + 1, self._child(env, pre))
            unread = s.state == "unreadable" or s.k7
            if not (self.pushing and flag) and (
                self.pushing
                or (
                    unread
                    and r.text is not None
                    and names_push([literal(r.text)], env, here, self.named)
                )
            ):
                self.pushes.append(
                    Push(dir=here, form=f"a push run through `{r.part}`")
                )

    def _cd(self, cmd: Cmd, here: str | None, env: Env, failed: Failed) -> None:
        """Move the shell's directory as `cd` does, and record a `cd` that fails."""
        target = next(
            (w for w in cmd.words[1:] if w.text not in ("-L", "-P", "--")), None
        )
        moved_to: bool | None = True  # whether the `cd` succeeds; None: it may not have
        # a plain `cd` the command runs first runs before any part can write a value:
        # only the hook's own IFS may differ
        fresh = self.fresh
        ifs = odd_ifs(env) if fresh else self.seen.ifs
        # OLDPWD or HOME, or the value target reads, may be set where the walk cannot
        # see it: any directory
        unseen = ifs if target is None else self._hidden(target, env, fresh=fresh)
        if target is not None and target.text == "-":
            # where the last `cd` left; None before any
            new = None if ifs else env.get("OLDPWD")
            unseen = ifs
        else:
            to = (
                (None if ifs else env.get("HOME"))
                if target is None
                else value_of(target, env, ifs=ifs, fresh=fresh)
            )
            unseen = unseen and to is None
            new = cd(here, to, self.made)
            if new == MISSING_DIR and to is not None and TEMP not in to:
                failed, moved_to = failed or (here,), False
        if new is None:
            moved_to = None
        self.seen.lost |= unseen
        # a `cd` that fails leaves OLDPWD as it was
        if moved_to is not False:
            env["OLDPWD"] = here if moved_to else None
        self.stack[-1] = (new, env, failed)

    def _sub_pushes(self, repo: str | None, sub: str | None) -> bool:
        """Whether git's subcommand sub pushes in repo, itself or by an alias it reads.

        A shell alias (`!…`) is walked as the command line it is.
        """
        if sub is None:
            return False
        name, _, form = unalias(repo, sub, [], [], config_env=False)
        if name in ("push", *PACK_PUSHES):
            return True
        body = alias(repo, name) if form and name else None
        if not body or self.depth >= SCRIPT_DEPTH:
            return False
        state = self._child(self.stack[-1][1], {})
        found = walk(body.removeprefix("!"), repo, self.depth + 1, state)
        return any(p.shown for p in found)

    def _git_pushes(self, ws: Sequence[Word], here: str | None) -> bool:
        """Whether ws are a git command that pushes (_sub_pushes)."""
        g = git_args(Cmd([], list(ws)))
        if g is None:
            return False
        repo = self._git_dir(g[0], here, self.stack[-1][1])
        # an alias of an unread directory may still be the user's, read from here
        return self._sub_pushes(here if repo is None else repo, g[1])

    def _through_shows(self, cmd: Cmd, here: str | None, *, git: bool) -> bool:
        """Whether a push shows in what cmd runs through another command.

        A push word on a line where it runs git, a git command that pushes among its
        words, or a script file they name.
        """
        ws = cmd.words[1:]
        if (git and self.state.naming) or any(
            self._git_pushes(ws[i:], here) for i in range(len(ws))
        ):
            return True
        if self.depth >= SCRIPT_DEPTH:
            return False
        starts = (
            i
            for i, w in enumerate(ws)
            if w.static
            and (_basename(w.text) in SHELLS or run_script(w, here) is not None)
        )
        lines = (
            shlex.join(w.text for w in itertools.takewhile(lambda w: w.static, ws[i:]))
            for i in starts
        )
        return any(
            q.shown
            for t in lines
            for q in walk(t, here, self.depth + 1, self._child(self.stack[-1][1], {}))
        )

    def _through(self, cmd: Cmd, here: str | None, *, config_env: bool) -> None:
        """Record a push a command runs through another (`sudo`, `xargs`, …)."""
        rest = " ".join(cmd.argv[1:])
        git_at = re.search(r"\bgit\b", rest)
        aliased = any(
            may_push(Cmd([], cmd.words[i:]), here, config_env=config_env)
            for i in range(1, len(cmd.words))
        )
        # a push word in the command may be what the runner fills into git's words
        # (`echo push | xargs -I{} git {} origin main`)
        if (
            aliased
            or (git_at and re.search(r"\bpush\b", rest[git_at.end() :]))
            or (git_at and self.pushing)
            or self._splits(cmd.words[1:])
        ):
            form = f"a push run through `{cmd.name}`"
            shown = self._through_shows(cmd, here, git=git_at is not None)
            self.pushes.append(Push(dir=here, form=form, shown=shown))
        elif not runner_proven(
            cmd if self.pushing else find_reads(cmd, self.stack[-1][1])
        ):
            # input the guard cannot see may make any git but a reading one push (`cat f
            # | xargs git`), and so may a shell body that runs what it computes (`eval`)
            form = f"what `{cmd.name}` runs, which may be a push"
            shown = self._through_shows(cmd, here, git=git_at is not None)
            self.pushes.append(Push(dir=here, form=form, shown=shown))

    def _runner(
        self, cmd: Cmd, here: str | None, program: str, *, elsewhere: bool
    ) -> None:
        """Record, once, a push a runner (RUNNERS, git_runner) runs.

        When the command names push (pushing), or when the runner's words hold one:
        walked as a command from every word position, each word also as a command line,
        and the file fed to it as a script, each in a child of the shell. A runner of
        another user, session, host or container, or one that runs in another
        repository (`git submodule foreach`), gives git a config the guard cannot see
        (elsewhere), so its child counts as one whose config changed.
        """

        def child() -> State:
            """Return the state the runner's command is walked in."""
            state = self._child(env, pre)
            state.seen.config_env |= elsewhere
            return state

        _, env, _ = self.stack[-1]
        ws = cmd.words[1:]
        texts = [
            shlex.join(w.text for w in ws[i:])
            for i in range(len(ws))
            if all(w.static for w in ws[i:])
        ]
        texts += [w.text for w in ws if w.static and re.search(r"[\s;&|]", w.text)]
        fed = None
        if cmd.fed and self.depth < SCRIPT_DEPTH:
            fed = read_script(resolved(cmd.fed, env, ifs=self.seen.ifs), here)
            texts += [fed] if fed else []
        pre = {n: v.expand(env) for n, v in cmd.assigns}
        unread = (
            self.pushing
            or names_push([w for w in ws if not w.static], env, here, self.named)
            or (cmd.fed is not None and fed is None and self._hidden(cmd.fed, env))
            or self._splits(ws)
        )
        found = shown = False
        # a line that shows a push shows it whatever the child walks find
        for t in () if unread and self.showing else texts:
            pushes = walk(t, here, self.depth + 1, child())
            found = found or bool(pushes)
            if shown := any(q.shown for q in pushes):
                break
        if unread or found:
            form = f"a push run through `{program}`"
            self.pushes.append(Push(dir=here, form=form, shown=shown))

    def _git(
        self,
        parsed: tuple[GitOptions, str | None, list[Word]],
        here: str | None,
        env: Env,
        *,
        git_env: bool,
        config_env: bool,
    ) -> None:
        """Record a push a git command runs, itself or through an alias."""
        opts, sub, args = parsed
        repo = self._git_dir(opts, here, env)
        for opt, value in opts:
            if (
                opt == "-C"
                and value
                and value_of(value, env, ifs=self.seen.ifs) is None
                and self._hidden(value, env)
                and sub not in GIT_BUILTINS
            ):
                # unread only for a value the walk does not know: any repository,
                # where a push or an alias its config defines runs
                self.pushes.append(Push(dir=None))
        sub, texts, form = unalias(
            repo, sub, [w.text for w in args], opts, config_env=config_env
        )
        if form or sub is None:
            form = form or "a git subcommand the command computes"
            # the push the line names, or one an alias of this repository runs, whatever
            # config or option the command gives git beside it
            shown = self.state.naming or self._sub_pushes(repo, sub)
            self.pushes.append(Push(dir=repo, form=form, shown=shown))
        elif sub == "push":
            self.pushes.append(
                Push(
                    dir=repo,
                    opts=[o for o, _ in opts if o != "-C"],
                    args=texts,
                    git_env=git_env,
                    pushd=self.seen.pushd,
                    dash_c=any(o == "-C" for o, _ in opts),
                    shown=True,
                )
            )
        elif sub in PACK_PUSHES:
            form = f"`git {sub}`, a push git's pre-push hook does not see"
            self.pushes.append(Push(dir=repo, form=form, shown=True))
        elif program := git_runner(sub, texts):
            ws = [literal(t) for t in ["git", *texts]]
            # each submodule is its own repository, with a local config of its own
            foreach = program == "git submodule foreach"
            self._runner(Cmd([], ws), repo, program, elsewhere=foreach)
        elif (found := git_options(sub, texts))[0] or found[1]:
            # the lines git runs through a shell (`--upload-pack=…`); with an option the
            # guard does not know (`clone -c core.sshCommand=…`), each word's value too
            lines = [line for _, line in found[0]]
            lines += [
                v
                for t in texts
                if found[1] and "=" in t
                for v in (t.partition("=")[2], t.rpartition("=")[2])
            ]
            ws = [literal(t) for t in ["git", *texts, *lines]]
            self._runner(Cmd([], ws), repo, f"git {sub}", elsewhere=False)


def walk(
    command: str, cwd: str | None, depth: int = 0, state: State | None = None
) -> list[Push]:
    """Return each push the command runs, with what the check needs of it.

    A script file it runs is walked in turn, SCRIPT_DEPTH deep, from the command's
    variables and flags (state); a sourced one shares them, and the directory it ends in
    (state.dir) is the command's after it. A command nested deeper than the walk
    recurses, or holding more extra readings than the scan reads
    (TooManyReadingsError), is read flat (_flat_push): a push found so is held, as one
    whose target the guard cannot read.
    """
    try:
        return _Walk(command, cwd, depth, state).walk()
    except RecursionError as e:
        found = _flat_push(command, cwd, readings=isinstance(e, TooManyReadingsError))
        return [] if found is None else [Push(dir=cwd, form=found, shown=True)]


def _flat_push(command: str, cwd: str | None, *, readings: bool) -> str | None:
    """Return the hold's text for a push in a command read flat, None for none.

    Each git command commands.flat_commands finds that may push (may_push), or holds a
    push word anywhere in its words: they come in no known order. Else `git` and a push
    word anywhere in the line's flat texts, inside longer words too: bash may join them
    from pieces the words miss (`x=git; $x push`). readings: the line is read flat for
    holding too many readings, not for its depth; the hold says which.
    """
    from dsp_route import commands  # noqa: PLC0415 — only a line this deep pays it

    origin = commands.FLAT_READINGS if readings else commands.FLAT_ORIGIN
    pushes = ("push", *sorted(PACK_PUSHES))
    for c in commands.flat_commands(command, origin):
        if c.name == "git" and (
            any(w in pushes for w in c.argv) or may_push(c, cwd, config_env=False)
        ):
            return f"`{' '.join(c.argv)[:120]}` ({origin})"
    texts = flat_texts(command)
    if any("git" in t for t in texts) and any(p in t for p in pushes for t in texts):
        why = "too many readings" if readings else "nested too deep"
        return f"`git push` (read flat: {why}; `git` and `push` appear in it)"
    return None


class Ruling(NamedTuple):
    """A gate ruling the user gave and the lead recorded (`--gate-rule`), in force."""

    id: str
    kind: str
    arg: str
    quote: str
    said: str
    at: str

    @property
    def label(self) -> str:
        """Return the ruling as the hooks print it: `GR1 skip:ruff`, `GR2 ungated`."""
        return f"{self.id} {self.kind}" + (f":{self.arg}" if self.arg else "")


RULING_KINDS = ("skip", "final", "ungated")


def rulings(marker: Mapping[str, object]) -> tuple[Ruling, ...] | None:
    """Return the marker's gate rulings in force; None when the field cannot be read.

    The only parser of `gate_rulings`: an entry that does not parse, or was dropped,
    grants nothing; a field present but not a list holds every push of the route.
    """
    entries = marker.get("gate_rulings", [])
    if not isinstance(entries, list):
        return None
    found: list[Ruling] = []
    for item in cast("list[object]", entries):
        if not isinstance(item, dict) or "dropped" in item:
            continue
        entry = cast("dict[str, object]", item)
        values = [entry.get(f) for f in Ruling._fields]
        strings = [v for v in values if isinstance(v, str)]
        if len(strings) == len(values) and entry.get("kind") in RULING_KINDS:
            found.append(Ruling._make(strings))
    return tuple(found)


UNGATED = (
    "[push_guard] {ref}: no gate log needed — the user ruled this branch ungated "
    "({id}): CI is its gate, and it has not run on this commit yet."
)


def ruling_items(rs: Iterable[Ruling]) -> str:
    """Return rulings as one line: each label and its quote, cut at 80 characters."""
    return " · ".join(f'{r.label} "{r.quote[:80]}"' for r in rs)


class Route(NamedTuple):
    """What a route's marker says about its pushes."""

    planning: str
    rung: str
    # the marker's CI harness, then each `final:` ruling's label: each one's log is
    # needed
    harness: tuple[str, ...]
    review: bool
    main: str | None
    ungated: tuple[Ruling, ...] = ()
    # the review the hold asks for, as its text names it
    kind: str = "seven-sins review"


class Sent(NamedTuple):
    """A commit a push sends: from src to the remote's ref to, onto its known commit.

    theirs is the remote ref's SHA as git's pre-push input names it (all zeros when
    the remote lacks the ref), None on the Bash path; onto is that commit when this
    repository has it.
    """

    src: str
    sha: str
    to: str
    onto: str | None = None
    theirs: str | None = None


def _held_form(p: Push) -> str | None:
    """Return why the guard cannot read the push's target from the command, if so."""
    form = None
    if p.opts:
        form = f"git options before push ({' '.join(p.opts)})"
    if p.git_env:
        form = "a GIT_* variable set before the push"
    if p.pushd:
        form = "pushd/popd before the push"
    if p.form:
        form = p.form
    if p.dir is None:
        form = (
            "a directory the command computes (a `cd` or `-C` to a variable it does "
            "not set, or to a command's output) — cd to a literal path"
        )
    elif p.dir and not _is_dir(p.dir):
        # one the command may create first (cd()): which repository it is in cannot be
        # read
        form = (
            "a push from a directory the command creates — push in a command of its own"
        )
    return form


def _unchecked(p: Push) -> str | None:
    """Return why a push in a route's repository is held unread, if so.

    One beside other commands, and one whose output goes to a file that decides how
    git checks it (writes_git).
    """
    if not p.lone:
        push = "cd <repo> && git push" if p.dash_c else "git push"
        return (
            f"a push beside other commands — run `{push} <remote> <refs>` in a "
            "command of its own"
        )
    if p.dir and writes_git(p.dir, p.writes):
        return (
            "a push whose output goes to a file git or this guard reads (its hooks, "
            "config or repository) — redirect it elsewhere"
        )
    return None


def _push_specs(rest: list[str]) -> list[str]:
    """Return the refspecs of a push's words after the remote.

    git reads `tag <name>` as refs/tags/<name>:refs/tags/<name>.
    """
    specs: list[str] = []
    while rest:
        if rest[0] == "tag" and rest[1:]:
            specs.append(f"refs/tags/{rest[1]}")
            rest = rest[2:]
        else:
            specs.append(rest.pop(0))
    return specs


def _no_verify(args: Sequence[str]) -> bool:
    """Return whether a push's words hold `--no-verify`.

    git reads an unambiguous abbreviation as the option: `--no-veri` is `--no-verify`.
    """
    return any(a.startswith("--no-v") and "--no-verify".startswith(a) for a in args)


# the variables that send curl's requests through a proxy (`no_proxy` only narrows them)
PROXY_VARS = (
    "http_proxy",
    "HTTP_PROXY",
    "https_proxy",
    "HTTPS_PROXY",
    "all_proxy",
    "ALL_PROXY",
)
NEAR = (
    "[push_guard] {ref}: push to {url}: near host ({kind}), not gated — no gate or "
    "harness log needed"
)


def _config_unset(repo: str, env: Mapping[str, str], *args: str) -> bool:
    """Return whether `git config <args>` in repo finds no value, or an empty one.

    A config git cannot read is not unset.
    """
    r = common.run_git(repo, "config", *args, env=env)
    return r.returncode == 1 or (r.returncode == 0 and not r.stdout.strip())


def near_push(
    repo: str, remote: str | None, urls: Sequence[str], env: Mapping[str, str]
) -> tuple[str, str] | None:
    """Return the first URL, userinfo removed, and its near kind, when a push is near.

    Near: urls (git's resolved push URLs) is not empty and each is http(s) to loopback
    or the WSL host (common.near_url), with no proxy variable set in env, no
    `http.proxy` git applies to it, no `remote.<remote>.proxy` and no
    `remote.<remote>.vcs` (a remote helper pushes instead), and no
    `http.curloptResolve` (it points a host at another address). ssh, git, file and a
    local path are never near. None otherwise.
    """
    if not urls or any(env.get(v) for v in PROXY_VARS):
        return None
    gateway = common.wsl_gateway()
    kinds = [
        common.near_url(u, gateway=gateway)
        if re.match(r"https?://", u, re.IGNORECASE)
        else None
        for u in urls
    ]
    if any(k not in ("loopback", "WSL host") for k in kinds):
        return None
    if not _config_unset(repo, env, "--get-regexp", r"^http\.(.+\.)?curloptresolve$"):
        return None
    if remote is not None and not all(
        _config_unset(repo, env, "--get", f"remote.{remote}.{key}")
        for key in ("proxy", "vcs")
    ):
        return None
    if not all(
        _config_unset(repo, env, "--get-urlmatch", "http.proxy", u) for u in urls
    ):
        return None
    url = re.sub(r"^([A-Za-z][\w+.-]*://)[^/?#@]*@", r"\1", urls[0])
    return url, str(kinds[0])


GRANTED = "[push_guard] git push {args}: granted {ids}"
NO_GRANT = "[push_guard] git push {args}: no grant: ask the user first (execution.md)"


def _push_parts(args: Sequence[str]) -> tuple[list[str], bool, bool] | None:
    """Return a push's positional words, whether it forces, and whether it sends none.

    It sends none for a delete (`-d`, `--delete`, `--prune`, which a grant to push
    never covers), a dry run or `-h`. None when an option sends refs the words do not
    name (`--all`, `--tags`, `--follow-tags`, submodules) or names another remote or
    program (`--repo`, `--receive-pack`, `--exec`). Long options are read by any
    prefix git takes (_abbreviates).
    """
    given = _abbreviates
    pos: list[str] = []
    force = none = skip = False
    for i, w in enumerate(args):
        if skip:
            skip = False
        elif w == "--":
            pos += args[i + 1 :]
            break
        elif w.startswith("--"):
            if given(w, "--all", "--branches", "--mirror", "--tags", "--follow-tags"):
                return None
            if given(w, "--recurse-submodules", "--repo", "--receive-pack", "--exec"):
                return None
            force |= given(w, "--force", "--force-with-lease")
            none |= given(w, "--delete", "--prune", "--dry-run", "--help")
            skip = "=" not in w and given(w, "--push-option")
        elif w.startswith("-") and w != "-":
            flags, _, value = w[1:].partition("o")
            force |= "f" in flags
            none |= bool(set(flags) & set("dnh"))
            skip = w[1:] != flags and not value  # `-o <option>`
        else:
            pos.append(w)
    return pos, force, none


def push_actions(
    repo: str, p: Push, urls: list[str] | None
) -> "list[grants.Action | None]":
    """Return the outward actions of a push: one per URL in urls and destination ref.

    The verb is `force-push` for a forced push or a `+` refspec, else `tag-push` for a
    destination under refs/tags/ or a source that resolves there, else `push`; the ref
    is the destination, `refs/heads/` or `refs/tags/` cut and HEAD read as the current
    branch. [None] when the URLs or a destination are not known; [] for a push that
    sends none (_push_parts), a `:<ref>` delete among them.
    """
    from dsp_route import grants

    parts = _push_parts(p.args)
    if parts is None:
        return [None]
    pos, force, none = parts
    if none or any(re.fullmatch(r"\+?:.+", s) for s in pos[1:]):
        return []
    specs = _push_specs(pos[1:])
    if urls is None or not specs:
        return [None]
    if git(repo, "config", "--bool", "push.followTags") == "true":
        return [None]  # tags the command does not name go with it
    branch = git(repo, "symbolic-ref", "-q", "--short", "HEAD")
    refs: list[tuple[str, str] | None] = []
    for spec in specs:
        src, colon, dst = spec.removeprefix("+").partition(":")
        to = dst if colon else src
        to = (branch or "") if to == "HEAD" else to
        if not src or not to or "*" in spec:
            refs.append(None)  # the matching refspec, a glob, or a detached HEAD
            continue
        full = git(repo, "rev-parse", "--symbolic-full-name", src) or ""
        tag = to.startswith("refs/tags/") or full.startswith("refs/tags/")
        verb = "force-push" if force or spec.startswith("+") else "push"
        verb = "tag-push" if tag and verb == "push" else verb
        refs.append((verb, re.sub(r"^refs/(?:heads|tags)/", "", to)))
    actions: list[grants.Action | None] = []
    for url in urls:
        where = grants.canonical(url)
        actions += [
            grants.Action(r[0], where, r[1], None) if r and where else None
            for r in refs
        ]
    return actions


# how to rerun a command held on a part the guard read no push in: the part may run
# none (a word that only names push), so neither a plain push nor a bypass is the one
# way out
TWO_BRANCH = (
    "If this command does not push, run the part named above in a command of its own; "
    "if it pushes, push with plain `git push <remote> <refs>` in a command of its own."
)


class Guard:
    """The checks of a command's or a pre-push hook's pushes, and the holds found."""

    def __init__(self, session: str, *, review_skip: bool) -> None:
        """Start with no holds, for the session's pushes."""
        self.session: str = session
        self.review_skip: bool = review_skip
        # whether a held push is one git's own words show (Push.form is None)
        self.git_read: bool = False
        self.missing: list[str] = []
        self.no_harness: list[str] = []
        self.failed_labels: list[str] = []  # the harness labels no_harness names
        self.unreviewed: list[str] = []
        # the lines a push that goes out prints: what it was let through without
        self.passes: list[str] = []
        # each (repository, remote)'s branches no `ungated` ruling covers
        # (None: a push to no configured remote, never exempt)
        self.defaults: dict[tuple[str, str], frozenset[str] | None] = {}
        self.equiv: Memo = {}  # equivalent()'s per-(G, C, M) results, for each label
        self.rebase_of: dict[str, str] = {}  # each commit passed as a rebase: its G
        # pushes whose target the command does not let the guard read
        self.forms: list[str] = []
        self.blocked: Blocked | None = None  # the route of the push that failed
        # the lone pushes read with no hold on their form, each with its route's marker
        self.lone: list[tuple[str, Push]] = []
        # the markers of routes another session holds, which a hold does not name
        self.foreign: set[str] = set()

    def failures(self) -> int:
        """Return how many holds the checks found."""
        return (
            len(self.missing)
            + len(self.no_harness)
            + len(self.unreviewed)
            + len(self.forms)
        )

    def route(self, marker: str) -> Route | None:
        """Return what the route's marker says; None when it names no planning dir.

        A marker that names none, or whose gate rulings cannot be read, is recorded as a
        hold.
        """
        try:
            m = _json_object(pathlib.Path(marker).read_text(errors="replace"))
        except (OSError, ValueError):
            m = {}
        planning = m.get("planning_dir")
        if not isinstance(planning, str) or not planning:
            self.missing.append(
                "the route's marker names no planning dir — re-run route_state.py "
                "--activate"
            )
            self.blocked = (marker, "<planning-dir>", "", "")
            return None
        if (rs := rulings(m)) is None:
            self.missing.append(
                "the marker's gate_rulings cannot be read — re-run --activate"
            )
            self.blocked = (marker, planning, "", "")
            return None
        args = m.get("args")
        args = cast("list[object]", args) if isinstance(args, list) else []
        given = args[args.index("--main") + 1] if "--main" in args[:-1] else None
        main = given if isinstance(given, str) else None
        labels = [
            str(m.get("ci_harness") or ""),
            *(r.arg for r in rs if r.kind == "final"),
        ]
        sins = m.get("sins") == "on"
        # any present `review` value is on: the asked pre-push pair, or the review a
        # dispatch turned on (`by` absent: the user's)
        asked = m.get("review")
        by = (
            cast("dict[str, object]", asked).get("by")
            if isinstance(asked, dict)
            else None
        )
        kind = "pre-push review" if by == "dispatch" else "pre-push pair"
        return Route(
            planning,
            str(m.get("rung") or ""),
            tuple(dict.fromkeys(label for label in labels if label)),
            (sins or "review" in m) and not self.review_skip,
            main and main.removeprefix("refs/heads/"),
            tuple(r for r in rs if r.kind == "ungated"),
            "seven-sins review" if sins else kind,
        )

    def pre_push(
        self,
        repo: str,
        marker: str,
        remote: str,
        url: str | None,
        lines: Iterable[str],
    ) -> None:
        """Check git's pre-push hook input, a push to remote at url (git's $1, $2).

        Each line is `<local ref> <local sha> <remote ref> <remote sha>`. git runs the
        hook once per URL it pushes to, so near is decided on url alone.
        """
        route = self.route(marker)
        if route is None:
            return
        near = near_push(repo, remote, [url], os.environ) if url else None
        for line in lines:
            parts = line.split()
            if len(parts) != PRE_PUSH_FIELDS or not parts[1].strip("0"):
                continue  # a deletion sends no commit
            local, sha, to, theirs = parts
            if (c := commit(repo, sha)) is None:
                self.missing.append(f"{local} = {sha[:12]} (not a commit)")
                continue
            onto = commit(repo, theirs) if theirs.strip("0") else None
            sent = Sent(local, c, to, onto, theirs)
            self.commit_ok(repo, route, remote, sent, near=near)
        if self.failures():
            self.blocked = (
                marker,
                route.planning,
                route.rung,
                ", ".join(route.harness),
            )

    def marker(self, p: Push, *, held: bool) -> str | None:
        """Return the marker of the route the push answers to, if any.

        A held form may push a route's repository from anywhere (`--git-dir=`,
        `GIT_DIR=`, `pushd`): this session's route decides, else any active one,
        recorded in foreign when it is another session's.
        """
        marker = route_marker(p.dir, self.session) if p.dir else None
        if not marker and held:
            marker = session_route(self.session)
            if not marker and (marker := active_route()):
                self.foreign.add(marker)
        return marker

    def check(self, p: Push) -> None:
        """Check one push the command runs, and record the holds it meets.

        Only a push that is the whole command (lone_push) is checked: by git's pre-push
        hook where it is installed, unless `--no-verify` skips it, else here by its
        refspecs. Any other push is held.
        """
        if p.dir == MISSING_DIR or not p.shown:
            return
        form = _held_form(p)
        if not (marker := self.marker(p, held=bool(form))):
            return
        form = form or _unchecked(p)
        if not form and p.dir and hook_installed(p.dir):
            if not _no_verify(p.args):
                self.lone.append((marker, p))
                return
            form = (
                "`--no-verify`, which skips the pre-push hook that checks what a push "
                "sends"
            )
        route = self.route(marker)
        if route is None:
            return
        had = self.failures()
        if form:
            self.forms.append(form)
            self.git_read |= p.form is None
        elif p.dir:
            self.refspecs(p.dir, route, p)
            self.lone.append((marker, p))
        if self.failures() > had:
            # the message names the route of the push that failed
            self.blocked = (
                marker,
                route.planning,
                route.rung,
                ", ".join(route.harness),
            )

    def grant_lines(self) -> list[str]:
        """Return a line per lone push naming the grant covering it, logging the use.

        Only for a push whose route's marker holds a live outward grant, and that is
        not near (near_push): the grants that cover every action it takes
        (push_actions), or that none does. A push that sends none gets no line, and a
        command with a hold gets none at all.
        """
        from dsp_route import grants

        out: list[str] = []
        for marker, p in self.lone if self.blocked is None else ():
            path = pathlib.Path(marker)
            m = common.read_marker(path) or {}
            outward = [g for g in grants.live(m) if g.get("kind") == "outward"]
            if not outward or not p.dir:
                continue
            parts = _push_parts(p.args)
            remote = parts[0][0] if parts and parts[0] else None
            urls = common.push_urls(p.dir, remote, os.environ) if remote else None
            near = urls and not _no_verify(p.args)
            if near and near_push(p.dir, remote, urls or [], os.environ):
                continue
            actions = push_actions(p.dir, p, urls)
            if not actions:
                continue
            args = " ".join(p.args)
            ids = grants.covered(actions, m)
            if ids is None or actions[0] is None:
                out.append(NO_GRANT.format(args=args))
                continue
            out.append(GRANTED.format(args=args, ids=", ".join(ids)))
            grants.record_use(path, str(m.get("run") or ""), ids, actions[0])
        return out

    def _positional(self, repo: str, args: Sequence[str]) -> list[str] | None:
        """Return a push's positional words; None to stop, with the hold it met if any.

        A push that sends nothing, or no commit, stops with no hold. A long option is
        read as git reads it, by any unambiguous prefix (`--al` is `--all`); one that
        sends tags the command does not name (`--follow-tags`, or `push.followTags` in
        repo's config) is held.
        """
        given = _abbreviates
        pos: list[str] = []
        skip = False
        follow = git(repo, "config", "--bool", "push.followTags") == "true"
        for w in args:
            if skip:
                skip = False
            elif w in ("-n", "-h", "-d") or given(w, "--dry-run", "--help", "--delete"):
                return None  # sends nothing, or sends no commit
            elif given(w, "--all", "--mirror", "--tags", "--branches"):
                self.missing.append(
                    "every ref (--all/--mirror/--tags/--branches) — push explicit refs"
                )
                return None
            elif given(w, "--follow-tags", "--no-follow-tags"):
                follow = given(w, "--follow-tags")
            elif w == "-o" or (
                "=" not in w
                and given(w, "--push-option", "--repo", "--receive-pack", "--exec")
            ):
                skip = True  # the option's value is the next word
            elif not w.startswith("-"):
                pos.append(w)
        if follow:
            self.forms.append(
                "`--follow-tags`, which also sends tags the command does not name — "
                "push the tags by name"
            )
            return None
        return pos

    def refspecs(self, repo: str, route: Route, p: Push) -> None:
        """Check each commit a readable push sends, by its refspecs."""
        pos = self._positional(repo, p.args)
        if pos is None:
            return
        if not pos[1:]:
            # what goes out depends on push.default, push refspecs, mirror and
            # pushRemote config
            self.missing.append(
                "a push with no refspec — name the remote and the refs: "
                "git push <remote> <ref>"
            )
            return
        remote, branch = pos[0], git(repo, "symbolic-ref", "-q", "--short", "HEAD")
        near = None
        # a push that skips git's hook is never read as near
        if not _no_verify(p.args) and (
            urls := common.push_urls(repo, remote, os.environ)
        ):
            near = near_push(repo, remote, urls, os.environ)
        for spec in _push_specs(pos[1:]):
            src, colon, dst = spec.removeprefix("+").partition(":")
            if not src:
                if not dst:
                    self.missing.append(
                        f"the matching refspec `{spec}` — name the refs"
                    )
                continue  # `:ref` deletes a remote ref and sends no commit
            sha = commit(repo, src)
            if not sha:
                self.missing.append(f"{src} (does not resolve to a commit in {repo})")
                continue
            to = dst if colon else src
            to = (branch or "") if to == "HEAD" else to
            self.commit_ok(repo, route, remote, Sent(src, sha, to), near=near)

    def _protected(self, repo: str, remote: str) -> frozenset[str] | None:
        """Return the casefolded branches no `ungated` ruling covers on remote.

        The default branch, main, master and the recorded HEAD (local, no network) of
        each remote remote names: the remote of that name, else each one whose url or
        pushurl is remote (git hands its hook the URL a push names). None when remote
        names no configured remote. Resolved once per repository and remote, under the
        run's deadline.
        """
        if (repo, remote) in self.defaults:
            return self.defaults[repo, remote]
        urls = git(repo, "config", "--get-regexp", r"^remote\..*\.(url|pushurl)$") or ""
        configured: dict[str, set[str]] = {}
        for line in urls.splitlines():
            key, _, url = line.partition(" ")
            name = key.removeprefix("remote.").rpartition(".")[0]
            configured.setdefault(name, set()).add(url.removeprefix("file://"))
        found = (
            [remote]
            if remote in configured
            else [
                n
                for n, us in configured.items()
                if remote.removeprefix("file://") in us
            ]
        )
        names = [common.default_branch(repo), "main", "master"]
        for name in found:
            prefix = f"refs/remotes/{name}/"
            head = git(repo, "symbolic-ref", "--quiet", f"{prefix}HEAD")
            if head and head.startswith(prefix):
                names.append(head.removeprefix(prefix))
        got = frozenset(n.casefold() for n in names) if found else None
        self.defaults[repo, remote] = got
        return got

    def _mains(self, repo: str, remote: str, main: str) -> frozenset[str] | None:
        """Return the casefolded branches a push to remote updates main through.

        main and each protected branch (_protected()): a remote that stores refs
        case-insensitively updates main from MAIN. None when remote names no
        configured remote.
        """
        protected = self._protected(repo, remote)
        return None if protected is None else protected | {main.casefold()}

    def _ungated(
        self, repo: str, route: Route, remote: str, to: str
    ) -> Ruling | str | None:
        """Return the `ungated` ruling that exempts a push to ref to, None if none does.

        Only a `refs/heads/<b>` ref, b in no case the route's main or a protected
        branch: a remote that stores refs case-insensitively updates main from MAIN. A
        push to no configured remote is never exempt: then the hold's clause saying so.
        """
        branch = to.removeprefix("refs/heads/")
        if not route.ungated or branch == to:
            return None
        ruled = next(
            (
                r
                for r in route.ungated
                if not r.arg or fnmatch.fnmatchcase(branch, r.arg)
            ),
            None,
        )
        if ruled is None:
            return None
        mains = self._mains(repo, remote, route.main or "")
        if mains is None:
            return "`ungated` covers only a push to a configured remote"
        return None if branch.casefold() in mains else ruled

    def _rebased(  # noqa: PLR0913 — the commit's check, and where its reasons go
        self,
        repo: str,
        route: Route,
        remote: str,
        sent: Sent,
        *,
        harness: str | None,
        why: list[str],
    ) -> bool:
        """Return whether the commit sent is an identical-patch rebase of a gated head.

        A pass records the pass line; a failure's reasons go to why. A pre-push to main
        or a protected branch, in any case (_mains()), compares against the remote's
        real tip, from git's input: the tracking ref is one `git update-ref` away from
        naming an ungated commit as the base. Every other push compares against the
        tracking ref.
        """
        main = route.main or common.default_branch(repo)
        planning, sha = route.planning, sent.sha
        branch = sent.to.removeprefix("refs/heads/")
        onto = None
        if (
            sent.theirs is not None
            and branch != sent.to
            and branch.casefold()
            in (self._mains(repo, remote, main) or {main.casefold()})
        ):
            if not sent.theirs.strip("0"):
                why.append(f"range-diff: the remote has no {main} to compare with")
                return False
            if sent.onto is None:
                why.append("fetch first: the remote's main is not in this repository")
                return False
            onto = sent.onto
        eq = equivalent(
            repo,
            planning,
            sha,
            remote,
            main,
            harness,
            why=why,
            memo=self.equiv,
            onto=onto,
        )
        if eq is None:
            return False
        g, log, n = eq
        line = REBASE.format(ref=sent.src, n=n, G12=g[:12], log=log)
        if line not in self.passes:
            self.passes.append(line)
        _ = self.rebase_of.setdefault(sha, g)
        return True

    def _gated(
        self, repo: str, route: Route, remote: str, sent: Sent, *, note: str = ""
    ) -> bool:
        """Return whether a commit passed the full gate and each harness it needs.

        A commit with no log of its own passes a check as an identical-patch rebase of
        a head that passed it (equivalent()). Each failure is recorded as a hold, the
        gate's ending with note when one is given.
        """
        # the branch push that starts the CI run cannot carry its log: the harness
        # guards every push but one to `refs/heads/<x>`, x not main — the remote reads a
        # bare name against its own refs, which may hold a tag of that name
        branch_ref = sent.to.startswith("refs/heads/")
        to = sent.to.removeprefix("refs/heads/")
        main = route.main
        ci = main is None or not branch_ref or to == main
        why: list[str] = []
        src, sha = sent.src, sent.sha
        tree = git(repo, "rev-parse", "--verify", "-q", f"{sha}^{{tree}}")
        rebase: list[str] = []
        if not gated(route.planning, sha, why=why, tree=tree) and not self._rebased(
            repo, route, remote, sent, harness=None, why=rebase
        ):
            own = why or [f"no gate log under {route.planning}/lanes/ names it"]
            reason = "; ".join([*own, *rebase, *([note] if note else [])])
            self.missing.append(f"{src} = {sha[:12]} — {reason}")
            return False
        failed = [
            label
            for label in (route.harness if ci else ())
            if not gated(route.planning, sha, label, tree=tree)
            and not self._rebased(repo, route, remote, sent, harness=label, why=[])
        ]
        for label in failed:
            self.no_harness.append(f"{src} = {sha[:12]} ({label})")
            if label not in self.failed_labels:
                self.failed_labels.append(label)
        return not failed

    def commit_ok(
        self,
        repo: str,
        route: Route,
        remote: str,
        sent: Sent,
        *,
        near: tuple[str, str] | None = None,
    ) -> None:
        """Record where a commit a push sends fails a check, and what it passes by.

        A push to a branch the user ruled `ungated`, or to a near host (near: its URL
        and kind, near_push), needs no gate or harness log; the review check still
        applies. A review never carries across a rebase: a commit that passed its gate
        as an identical-patch rebase needs a verdict on itself.
        """
        exempt = self._ungated(repo, route, remote, sent.to)
        if isinstance(exempt, Ruling):
            self.passes.append(UNGATED.format(ref=sent.to, id=exempt.id))
        elif near is not None:
            self.passes.append(NEAR.format(ref=sent.to, url=near[0], kind=near[1]))
        elif not self._gated(repo, route, remote, sent, note=exempt or ""):
            return
        if route.review:
            src, sha, to = sent.src, sent.sha, sent.to.removeprefix("refs/heads/")
            onto = sent.onto or commit(repo, f"refs/remotes/{remote}/{to}")
            if (left := reviewed(repo, route.planning, sha, remote, onto)) != []:
                tracking = f" (remote {remote}/{to} = {onto[:12]})" if onto else ""
                entry = f"{src} = {sha[:12]}{tracking}"
                if left:
                    entry += f"\n  no delta= stamp: {' '.join(f[:12] for f in left)}"
                if g := self.rebase_of.get(sha):
                    line = NOT_REVIEWED.format(
                        src=src, sha12=sha[:12], G12=g[:12], kind=route.kind
                    )
                    entry += f"\n{line}"
                self.unreviewed.append(entry)

    def report(self, blocked: Blocked) -> str:
        """Return the message of the push that failed, blocked naming its route."""
        marker, planning, rung, harness = blocked
        gate_only = common.load_json(pathlib.Path(marker)).get("gate_only") is True
        active = "gate on" if gate_only else "route active"
        route = f"decision-spec-plan {active}: {marker}"
        ci, reviewed = f"route: {marker}", f"rung {rung} route: {marker}"
        if marker in self.foreign:  # another session's route: no path of it is named
            route = ci = reviewed = (
                "a decision-spec-plan route is active on this account, not this "
                f"session's ({live_routes()} live)"
            )
            planning = "<planning-dir>"
        out: list[str] = []
        if self.forms:
            out.append(
                "[push_guard] a push whose target the guard cannot read from the "
                f"command — BLOCKED ({route}).\n"
            )
            out += [
                f"  held: {s}" + (f" ({n} times)" if n > 1 else "")
                for s, n in collections.Counter(self.forms).items()
            ]
            # only a push git's own words show is surely a push: a walker form may name
            # a part that runs none
            rerun = (
                """Run it as plain `git push <remote> <refs>` (after `cd <dir> &&` if \
need be), in a command of its own.
Bypass only on the user's explicit instruction: prefix the push with \
DSP_SKIP_PUSH_GUARD=1."""
                if self.git_read
                else TWO_BRANCH
            )
            out.append(f"""
No gate log clears this hold: which commits go out, or to where, depends on what the \
command does
before the push. {rerun}""")
        if self.missing:
            out.append(
                "[push_guard] `git push` of a commit no full gate has passed — BLOCKED "
                f"({route}).\n"
            )
            out += [f"  not gated: {s}" for s in self.missing]
            out.append(f"""
CI confirms a state already proven green here; it never discovers one. Check out that \
exact commit
on a clean tree and run the full gate through the gate runner, which writes the log:

  {GATE} {planning} <name> -- '<full gate>'

The push goes through once a log there has `sha=<the commit> dirty=0` as its first \
`sha=` line,
within its first 20 lines (a build may print first), and `exit=0` as its last `exit=` \
line —
or a clean log of another commit with the same tree (`tree=` on that line).
Bypass only on the user's explicit instruction: prefix the push with \
DSP_SKIP_PUSH_GUARD=1.""")
        if self.no_harness:
            out.append(
                "[push_guard] `git push` of a commit the CI harness "
                f"`{harness}` has not passed — BLOCKED ({ci}).\n"
            )
            out += [f"  not passed by the CI harness: {s}" for s in self.no_harness]
            runs = "\n".join(
                f"  {GATE} {planning} <name> --harness {label} -- '<the CI's command>'"
                for label in self.failed_labels
            )
            out.append(f"""
CI runs a suite the local full gate does not (route_state.py --ci-harness), and a \
commit green
locally went red there four times in one round. Run that suite on the exact commit, on \
a clean
tree, through the gate runner, into a log that names it:

{runs}

The push goes through once such a log ends `exit=0`. A suite only CI can run: push the \
commit to
another branch first as `<commit>:refs/heads/<branch>` (that push needs only the full \
gate), let
CI run it there, and record that run the same way, with `-- 'gh run watch <run-id> \
--exit-status'`
(or the CI's equivalent) as the command. Bypass only on the user's explicit \
instruction: DSP_SKIP_PUSH_GUARD=1.""")
        if self.unreviewed:
            out.append(
                "[push_guard] `git push` of a commit no pre-push review covers — "
                f"BLOCKED ({reviewed}).\n"
            )
            out += [f"  not reviewed: {s}" for s in self.unreviewed]
            out.append(f"""
With the sins on (rung L's phase-end push, or a review the user asked for) or the \
pair on (--review on)
a push first gets the seven-sins review, or the pre-push pair (execution.md), of what \
it sends
(references/sins/lead.md, base = the remote's tip after a `git fetch`);
`route_state.py --activate --sins off` (`--review off` for the pair) ends it once that \
push is out.
Its verdict,
{planning}/reviews/<name>-verdict.md, opens with

  reviewed=<full SHA reviewed> base=<full SHA of the base> blocking=<new criticals and \
highs neither fixed nor waived>
  slices=<from>..<to> …   (over {SLICE_MAX} commits: the slices reviewed, each at most \
{SLICE_MAX} commits)

and a fix committed after the review needs a seat-written stamp: line 1 of
{planning}/reviews/<name>/fixreg-r<k>.md reads delta=<full SHA>..<full SHA> (at most \
{SLICE_MAX} commits).
The push goes through once blocking=0, the reviewed commit is an ancestor of the \
pushed one, every
commit between them lies in a delta= stamp, the base is an ancestor of the \
remote-tracking ref (for
a new branch, of one of that remote's tracking refs), and a review of more than \
{SLICE_MAX} commits
has slices that cover every one.
Bypass only on the user's explicit instruction: DSP_SKIP_REVIEW=1 (the gate check \
still applies).""")
        return "\n".join(out)


def _pre_push() -> int:
    """Run as git's pre-push hook, at the top of the worktree; a held push exits 1.

    Its git calls share one deadline (HOOK_GIT_SECONDS): past it the push is held.
    """
    if os.environ.get("DSP_SKIP_PUSH_GUARD") == "1":
        return 0
    session = os.environ.get("CLAUDE_CODE_SESSION_ID", "")
    top = str(pathlib.Path.cwd())
    try:
        with common.git_deadline(common.HOOK_GIT_SECONDS):
            if not (marker := route_marker(top, session)):
                return 0
            skip = os.environ.get("DSP_SKIP_REVIEW") == "1"
            guard = Guard(session, review_skip=skip)
            remote = sys.argv[2] if sys.argv[2:] else "origin"
            url = sys.argv[3] if sys.argv[3:] else None
            guard.pre_push(top, marker, remote, url, sys.stdin)
            if guard.blocked is None:
                for line in guard.passes:
                    print(line, file=sys.stderr)
                return 0
            print(guard.report(guard.blocked), file=sys.stderr)
            return 1
    except common.GitDeadlineError as e:
        print(
            f"[push_guard] pre-push: {e} — git took longer than "
            f"{common.HOOK_GIT_SECONDS:g} s, so this push could not be checked — "
            "BLOCKED. Push again; if git stays slow, find what holds it first.",
            file=sys.stderr,
        )
        return 1


def _ask(*, bypass: bool, passes: Sequence[str] = ()) -> None:
    """Print the hook's ask for a push that names a bypass, the pass lines after it."""
    what = "the push guard" if bypass else "the pre-push review"
    ask = (
        f"push_guard.py: this push skips {what} of the active decision-spec-plan "
        "route. Approve only if you asked for that."
    )
    print(
        json.dumps(
            {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": "ask",
                    "permissionDecisionReason": "\n".join((ask, *passes)),
                }
            }
        )
    )


def may_name_push(command: str) -> bool:
    r"""Return whether a command the guard could not read has git and a push word in it.

    With its quotes and backslashes dropped (`g\it p"us"h`), on any of its lines: wider
    than shows_push, since nothing else will read the command.
    """
    text = re.sub(r"""["'\\]""", "", command.replace("\\\n", ""))
    return bool(GIT_WORD.search(text) and NAMES_PUSH.search(text))


def _bash_hook() -> int:
    """Run as the PreToolUse:Bash hook on the event on stdin; a held push exits 2.

    Its git calls share one deadline (HOOK_GIT_SECONDS): past it, while a route is
    active, a command that names git and push is blocked; any other passes.
    """
    try:
        event = _json_object(sys.stdin.read())
    except ValueError:
        return 0
    try:
        with common.git_deadline(common.HOOK_GIT_SECONDS):
            return _bash_event(event)
    except common.GitDeadlineError as e:
        given = event.get("tool_input")
        given = cast("dict[str, object]", given) if isinstance(given, dict) else {}
        if not may_name_push(str(given.get("command"))) or not active_route():
            return 0
        print(
            f"[push_guard] {e} — git took longer than {common.HOOK_GIT_SECONDS:g} s "
            "while a decision-spec-plan route is active, so this command's pushes "
            "could not be checked — BLOCKED. Run it again; if git stays slow, find "
            "what holds it (a lock, a slow PATH entry) first.",
            file=sys.stderr,
        )
        return 2


def _bash_event(event: Mapping[str, object]) -> int:
    """Check the Bash call event names; 2 when it holds a push, else 0."""
    given = event.get("tool_input")
    given = cast("dict[str, object]", given) if isinstance(given, dict) else {}
    command = str(given.get("command") or "")
    session = str(event.get("session_id") or "")
    # the bypass variables reach git's hook from the environment, so the words that set
    # them are read first, whatever the walk makes of the rest: a bypass is the user's
    # to give, never a route agent's (copied from a hold message), whatever runs the
    # push (a Makefile's reaches the hook with it set)
    try:
        names = skip_names(command) if active_route() else set[str]()
    except Exception:  # noqa: BLE001 — text the reader cannot split may still set one
        names = {"?"} if "DSP_SKIP" in command else set[str]()
    bypass = bool(names & {"DSP_SKIP_PUSH_GUARD", "?"})
    if names and event.get("agent_id"):
        print(
            "[push_guard] a route agent never skips the push guard or its review "
            "(DSP_SKIP_*) — BLOCKED. Name the push and what holds it in your return; "
            "the lead asks the user.",
            file=sys.stderr,
        )
        return 2
    guard = None
    try:
        guard = Guard(session, review_skip=bool(names & {"DSP_SKIP_REVIEW", "?"}))
        cwd = event.get("cwd")
        # every command is read: an alias pushes with no `push` in the text, escapes
        # hide `git`
        for p in (
            walk(
                command,
                cwd if isinstance(cwd, str) and cwd else str(pathlib.Path.cwd()),
            )
            if not bypass
            else ()
        ):
            guard.check(p)
        guard.passes += guard.grant_lines()
    except common.GitDeadlineError:
        raise
    except Exception as e:  # noqa: BLE001 — a hook that exits 1 lets the push through
        if may_name_push(command) and active_route():
            print(
                f"[push_guard] the guard failed on this command ({type(e).__name__}: "
                f"{e}) while a decision-spec-plan route is active — BLOCKED. "
                + TWO_BRANCH,
                file=sys.stderr,
            )
            return 2
    if guard is not None and guard.blocked is not None:
        print(guard.report(guard.blocked), file=sys.stderr)
        return 2
    passes = guard.passes if guard is not None else []
    if names:
        _ask(bypass=bypass, passes=passes)
    elif passes:
        spec = {"hookEventName": "PreToolUse", "additionalContext": "\n".join(passes)}
        print(json.dumps({"hookSpecificOutput": spec}))
    return 0


def main() -> int:
    """Run as --help, as git's pre-push hook (--pre-push), or as the Bash hook."""
    if sys.argv[1:2] in (["--help"], ["-h"]):
        print(__doc__)
        return 0
    if sys.argv[1:2] == ["--pre-push"]:
        return _pre_push()
    return _bash_hook()


if __name__ == "__main__":
    sys.exit(main())
