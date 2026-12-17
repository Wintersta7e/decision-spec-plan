# SPDX-License-Identifier: MIT
"""Tell which tokens of a project's instruction files died, without running any of them.

    upkeep_check.py check [--deep] [PATH ...]

`check` reads the project's instruction files: CLAUDE.md, .claude/CLAUDE.md, AGENTS.md
and CLAUDE.local.md at the top level of the git worktree holding the first PATH
(default: the current directory), nested CLAUDE.md and AGENTS.md files git lists,
.claude/rules/**/*.md (for the size budget only) and each .claude/skills/<name>/
directory as one unit. A file PATH scans that file only. Only code spans and the lines
of shell fences are read, never prose words.

It prints one line per finding,

    <file>:<line>: <status> <class> `<token>` — <evidence>

and last, always, the count line `checked= stale= info= state= unnamed= unchecked=
suppressed= chars= files=`. A project with no instruction file prints `files=0` and
exits 0.

The script runs no program but git, and git only for its read verbs; it never runs a
command a document names, `--help` included, and writes nothing.
"""

import argparse
import hashlib
import json
import os
import re
import shlex
import shutil
import stat
import subprocess
import sys
from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import cached_property
from pathlib import Path, PurePosixPath
from typing import Final, Literal, NamedTuple, cast

# `python -I` (and PYTHONSAFEPATH) leave the script's own directory off sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import upkeep_support

PROG: Final = "upkeep_check.py"
# Claude Code's memory documentation ("How Claude remembers your project", sections "My
# CLAUDE.md is too large" and "Claude ignores the end of my subdirectory CLAUDE.md"):
# with a 200K context window the warning starts at 40,000 characters per file, and an
# on-demand file over it is truncated. The smaller window's figure holds in both.
BUDGET_CHARS: Final = 40_000
GIT_READS: Final[frozenset[str]] = frozenset(
    {
        "rev-parse",
        "ls-files",
        "log",
        "cat-file",
        "grep",
        "worktree",
        "for-each-ref",
        "ls-tree",
    }
)
IGNORE_FILE: Final = ".claude/project-upkeep.ignore"
READ_CAP: Final = 1 << 20
COUNT_KEYS: Final = (
    "checked",
    "stale",
    "info",
    "state",
    "unnamed",
    "unchecked",
    "suppressed",
    "chars",
    "files",
)
TOP_NAMES: Final = ("CLAUDE.md", ".claude/CLAUDE.md", "AGENTS.md", "CLAUDE.local.md")
NESTED_NAMES: Final = frozenset({"CLAUDE.md", "AGENTS.md"})
RULES_DIR: Final = ".claude/rules"
SKILLS_DIR: Final = ".claude/skills"
SHELL_TAGS: Final = frozenset({"", "bash", "sh", "shell", "console"})

CHECK_EPILOG: Final = """\
exit codes:
  0  no stale and no over-budget line
  1  at least one stale or over-budget line
  2  usage, an absent or unreadable file, a PATH outside every worktree,
     git failed

check --where PATH prints `inside` (exit 0) or `outside <resolved path>` (exit 1);
PATH need not exist; 2 on usage.

statuses, one line each: stale, info, state, unnamed, over-budget; info, state and
unnamed never change the exit code. The count line is always last."""

SNAPSHOT_EPILOG: Final = """\
exit codes:
  0  stored; prints snapshot=<entry> then target=<resolved path>, the path to edit
  2  usage, or one line:
       absent <path>
       outside-root <resolved path>      (nothing is stored)
       outside-worktree <resolved path>  (git lists no worktree holding it)
       unreadable <path>: <error>
       drops-malformed line <n>: <reason>
       store-unwritable <dir>: <error>

The store is ~/.claude/project-upkeep/<project key>/snapshots/, outside every
worktree; the newest 10 entries per file and worktree are kept. A drop row is
<reason>TAB<item>TAB<detail>: reason stale (no detail), moved (the destination)
or user (the user's words); item an identifier of the target as check prints it,
or L<n> for a line of it."""

PRESERVE_EPILOG: Final = """\
exit codes:
  0  every identifier and rule line of the snapshot is accounted
  1  at least one lost, rule-lost or rejected item
  2  usage, or one line:
       absent <path>
       outside-root <resolved path>
       outside-worktree <resolved path>
       unreadable <path>
       no-snapshot <target or entry>
       entry-mismatch <entry>              (--against names another target's entry)
       rule-line-not-state L<n>
       drops-malformed line <n>: <reason>  (the entry's .drops)

Prints one line per item not kept,
  <target>:<line>: <outcome> <class> `<item>` — <detail>
then identifiers= rule-lines= kept= stale= moved= user= lost= rule-lost= rejected=
snapshot=<entry>. Kept means present in the new target (a skill dir: in any of its
files); the only equivalences are a rename git recorded and a SHA's shorter or
longer form.

An item not kept is accounted only by the entry's .drops row naming it, and only
with --asked; without it every row is rejected (a --state-lines line is stale
either way). stale: check shows it gone. moved: a new .claude/skills/<name>/ dir,
a .claude/rules/ file or a nested CLAUDE.md or AGENTS.md holds it. user: the
user's words. Shorter is never a reason."""

_FENCE = re.compile(r" {0,3}(`{3,}|~{3,})\s*([^\s`]*)")
_TICKS = re.compile(r"`+")
_STATE_START = re.compile(
    r"(?:NOW|Next|Then|Status|Phase):|Open for [^:]*:", re.IGNORECASE
)
_STATE_HOLDS = re.compile(
    r"not yet|unanswered|in progress|unsaved|is pending", re.IGNORECASE
)
_STATE_WIP = re.compile(r"\bWIP\b")
_MARKUP = re.compile(r"(?:[-*+>#]+\s*|\d+[.)]\s+)*[*_]*")
_VERSION = re.compile(r"v?\d+(?:\.\d+){1,3}")
_EXT = re.compile(r"\.[A-Za-z0-9]{1,5}$")
_SHA = re.compile(r"(?=[0-9a-f]*\d)(?=[0-9a-f]*[a-f])[0-9a-f]{7,40}")
_POINTER = re.compile(r"(?P<p>.+?):(?P<n>\d+)(?:[-:]\d+)?")
_ENV = re.compile(r"\$\w|\$\{|%\w+%")
_NEGATION = re.compile(
    r"\b(?:no|not|never|deleted|removed|fails|created|instead of)\b", re.IGNORECASE
)
_SEPARATORS = frozenset({"&&", "||", ";", "|"})
_GLOB = frozenset("*?[")
_RULE = re.compile(r"([^\s#:=][^:=]*?)\s*::?(?!=)(.*)")
_INCLUDE = re.compile(r"-?include\s+(.*)")
_IDENT = re.compile(r"[A-Za-z_]\w*(?:::\w+)*")
_SNAKE = re.compile(r"\w+_\w+")
_CAMEL = re.compile(r"[a-z0-9][A-Z]")
MAKEFILES: Final = ("GNUmakefile", "makefile", "Makefile")
INCLUDE_CAP: Final = 32
KEEP: Final = 10
DROP_REASONS: Final = frozenset({"stale", "moved", "user"})
DROP_FIELDS: Final = 3
_ENTRY_TAIL = re.compile(r"(\d{8}T\d{6}Z)(?:-(\d+))?")
_STORED_TAIL = re.compile(r"[0-9a-f]{8}\.\d{8}T\d{6}Z(?:-\d+)?(?:\.drops)?")
PRESERVE_KEYS: Final = (
    "identifiers",
    "rule-lines",
    "kept",
    "stale",
    "moved",
    "user",
    "lost",
    "rule-lost",
    "rejected",
)
FRONTMATTER_KEYS: Final = ("name", "description")
STOP_WORDS: Final = frozenset(
    [
        "a",
        "an",
        "the",
        "and",
        "or",
        "of",
        "to",
        "in",
        "on",
        "for",
        "is",
        "are",
        "be",
        "it",
        "this",
        "that",
        "with",
        "as",
        "at",
        "by",
        "from",
    ]
)
_BULLET = re.compile(r"\s*(?:[-*+]|\d+[.)])\s+")
_RULE_CUE = re.compile(
    r"\b(?:never|always|must|only|not|do not|don't|rule)\b|→", re.IGNORECASE
)
_MARKERS = re.compile(
    r"\b(?:(must\s+not|mustn't)|(do\s+not|don't|doesn't|cannot|can't|no|not)"
    r"|(never|always|only|must))\b"
)
_WORD = re.compile(r"[a-z0-9_]+")
SHA_MIN: Final = 7
_HEX = re.compile(r"\b[0-9a-f]{7,40}\b")
_FIGURE_UNITS = r"ms|s|min|h|%|KB|MB|GB|k|M|chars|characters|lines|tests"
ID_PATTERNS: Final = (
    (
        "pointer",
        re.compile(r"(?<![\w./-])(?=[\w./-]*[/.])[\w./-]*\w:\d+(?:-\d+)?(?!\w)"),
    ),
    ("sha", re.compile(r"\b(?=[0-9a-f]*\d)(?=[0-9a-f]*[a-f])[0-9a-f]{7,40}\b")),
    ("constant", re.compile(r"\b[A-Z][A-Z0-9]*_[A-Z0-9_]+\b")),
    ("env", re.compile(r"\$\{?[A-Za-z_]\w*")),
    ("flag", re.compile(r"(?<![\w-])--[A-Za-z][\w-]*")),
    ("ruling", re.compile(r"\b(?:Msg|[A-Z]{1,3})\d+\b")),
    ("version", re.compile(r"\bv?\d+\.\d+\.\d+\b")),
    ("url", re.compile(r"https?://[^\s<>()\[\]`'\"]+")),
    ("figure", re.compile(rf"\b\d+(?:[.,]\d+)?\s?(?:{_FIGURE_UNITS})(?!\w)")),
)
MAKE_OPTIONS: Final = frozenset({"-C", "--directory", "-f", "--file", "--makefile"})
NPM_OPTIONS: Final = frozenset({"--workspace", "-w", "--prefix"})
RUNNERS: Final = frozenset({"python", "python3", "node", "bash", "sh"})
UNNAMED_EXEMPT: Final = frozenset({"__init__.py", "mod.rs", "lib.rs"})

Kind = Literal["instruction", "rules", "skill"]


class Token(NamedTuple):
    """A code span or a logical shell line, with the line it starts on."""

    line: int
    text: str
    kind: Literal["span", "shell"]
    line_text: str


class Drop(NamedTuple):
    """One `.drops` row: why an item left, the item, the detail, and its line."""

    reason: str
    item: str
    detail: str
    line: int


class RuleLine(NamedTuple):
    """A line carrying a rule cue: its first and last line, text, markers, words."""

    line: int
    end: int
    text: str
    markers: frozenset[str]
    words: frozenset[str]


class _Finding(NamedTuple):
    """One printed item before its file and line are known."""

    status: str
    cls: str
    token: str
    evidence: str


@dataclass(frozen=True)
class _Unit:
    """One thing `check` scans: an instruction file, a rules file or a skill."""

    path: Path
    kind: Kind

    def files(self) -> list[Path]:
        """The unit's files: a skill directory's *.md files, else the path itself."""
        if self.kind == "skill" and self.path.is_dir():
            return _walk_md(self.path)
        return [self.path]


@dataclass
class _Repo:
    """The root being checked and what git says about it, asked once per run."""

    root: Path
    in_git: bool
    trees: dict[str, frozenset[str]] = field(default_factory=dict)

    @cached_property
    def files(self) -> frozenset[str]:
        """Tracked and untracked, not ignored, paths relative to the root."""
        if not self.in_git:
            return frozenset()
        _, out = git_read(self.root, "ls-files", "-co", "--exclude-standard", "-z")
        return frozenset(name for name in out.split("\0") if name)

    @cached_property
    def branch(self) -> str:
        """The current branch's short name (`HEAD` when detached)."""
        _, out = git_read(self.root, "rev-parse", "--abbrev-ref", "HEAD")
        return out

    @cached_property
    def branches(self) -> list[str]:
        """Every other local branch, by short name."""
        refs = ("for-each-ref", "refs/heads", "--format=%(refname:short)")
        _, out = git_read(self.root, *refs)
        return [name for name in out.splitlines() if name and name != self.branch]

    def tree(self, branch: str) -> frozenset[str]:
        """Every path of branch's tip, asked once per branch and run."""
        if branch not in self.trees:
            args = ("ls-tree", "-r", "--name-only", branch)
            _, out = git_read(self.root, *args)
            self.trees[branch] = frozenset(out.splitlines())
        return self.trees[branch]


@dataclass(frozen=True)
class _Doc:
    """The file being scanned: its unit, its path and the name it prints as."""

    unit: _Unit
    path: Path
    rel: str


@dataclass
class _Run:
    """One `check` run: its repository, counts, printed lines and exit state."""

    repo: _Repo
    start: Path
    counts: dict[str, int] = field(default_factory=lambda: dict.fromkeys(COUNT_KEYS, 0))
    inside: dict[Path, bool] = field(default_factory=dict)
    texts: dict[str, str] = field(default_factory=dict)
    makes: dict[Path, frozenset[str] | None] = field(default_factory=dict)
    symbols: dict[str, list[tuple[str, Token]]] = field(default_factory=dict)
    included: int = 0
    ignored: frozenset[tuple[str, str]] = frozenset()
    failed: bool = False
    dirty: bool = False


class _Args(argparse.Namespace):
    """The command line."""

    verb: str = ""
    deep: bool = False
    where: str | None = None
    paths: list[str] | None = None
    target: str = ""
    drops: str | None = None
    against: str | None = None
    asked: bool = False
    state_lines: list[int] | None = None


def git_read(cwd: Path, *args: str) -> tuple[int, str]:
    """Run one of git's read verbs in cwd; any other subcommand raises ValueError."""
    verb = args[:1]
    listing = verb != ("worktree",) or args[1:2] == ("list",)
    if not verb or verb[0] not in GIT_READS or not listing:
        message = f"not a read-only git subcommand: {' '.join(args[:2])}"
        raise ValueError(message)
    return upkeep_support.git(cwd, *args)


def _walk_md(top: Path) -> list[Path]:
    """Every *.md file under top, in sorted walk order; none when top is no dir."""
    found: list[Path] = []
    for here, dirs, names in os.walk(top):
        dirs.sort()
        found += [Path(here) / name for name in sorted(names) if name.endswith(".md")]
    return found


def _fence(line: str) -> tuple[str, str] | None:
    """Return (marker, tag) when line opens a fenced block, else None."""
    opened = _FENCE.match(line)
    if opened is None:
        return None
    marker = opened[1]
    if marker[0] == "`" and "`" in line[opened.end(1) :]:
        return None
    return marker, opened[2].lower()


def _fence_end(lines: list[str], start: int, marker: str) -> int:
    """Index of the line closing the fence opened at start; len(lines) when none."""
    closing = re.compile(rf" {{0,3}}{re.escape(marker[0])}{{{len(marker)},}}\s*")
    for index in range(start + 1, len(lines)):
        if closing.fullmatch(lines[index]):
            return index
    return len(lines)


def _spans(number: int, line: str) -> list[Token]:
    """Inline code spans of one prose line: a backtick run closes at one as long."""
    found: list[Token] = []
    runs = list(_TICKS.finditer(line))
    index = 0
    while index < len(runs):
        opener = runs[index]
        closer = next(
            (j for j in range(index + 1, len(runs)) if runs[j][0] == opener[0]), None
        )
        if closer is None:
            index += 1
            continue
        content = line[opener.end() : runs[closer].start()]
        if content.startswith(" ") and content.endswith(" ") and content.strip():
            content = content[1:-1]
        if content.strip():
            found.append(Token(number, content, "span", line))
        index = closer + 1
    return found


def _shell_lines(first: int, body: list[str], *, console: bool) -> list[Token]:
    """Logical lines of a shell fence: continuations joined, comments skipped."""
    found: list[Token] = []
    logical = ""
    start = first
    for offset, raw in enumerate([*body, ""]):
        if not logical:
            start = first + offset
        if raw.endswith("\\"):
            logical += raw[:-1].strip() + " "
            continue
        text = logical + raw.strip()
        logical = ""
        if console:
            text = text.removeprefix("$ ")
        if text and not text.startswith("#"):
            found.append(Token(start, text, "shell", text))
    return found


def tokens(text: str) -> list[Token]:
    """Code spans outside fences and logical lines of shell fences, in text order."""
    found: list[Token] = []
    lines = text.splitlines()
    index = 0
    while index < len(lines):
        opened = _fence(lines[index])
        if opened is None:
            found += _spans(index + 1, lines[index])
            index += 1
            continue
        marker, tag = opened
        end = _fence_end(lines, index, marker)
        if tag in SHELL_TAGS:
            body = lines[index + 1 : end]
            found += _shell_lines(index + 2, body, console=tag == "console")
        index = end + 1
    return found


def _state_cue(line: str) -> str | None:
    """The cue that makes line a state line, else None; a date is never one."""
    bare = _MARKUP.sub("", line.strip(), count=1)
    start = _STATE_START.match(bare)
    if start is not None:
        cue = start[0]
        return "Open for …:" if cue.lower().startswith("open for") else cue
    held = _STATE_HOLDS.search(line) or _STATE_WIP.search(line)
    return held[0] if held is not None else None


def _read(path: Path) -> tuple[str | None, str]:
    """Return (text, "") or (None, why): `absent` or `unreadable: <error>`.

    Only a regular file is read, and at most READ_CAP bytes of it: a FIFO or a
    device a link points at is unreadable at once, never a hang.
    """
    try:
        if not stat.S_ISREG(path.stat().st_mode):
            return None, "unreadable: not a regular file"
        with path.open("rb") as handle:
            data = handle.read(READ_CAP + 1)
        if len(data) > READ_CAP:
            return None, f"unreadable: larger than {READ_CAP} bytes"
        return data.decode("utf-8", errors="strict"), ""
    except FileNotFoundError:
        return None, "absent"
    except (OSError, UnicodeDecodeError) as error:
        return None, f"unreadable: {error}"


def _rel(path: Path, root: Path) -> str:
    """Path as printed: relative to the root, forward slashes."""
    return PurePosixPath(Path(os.path.relpath(path, root))).as_posix()


def _kind(path: Path, root: Path) -> Kind:
    """The kind of a file named on the command line, by where it sits."""
    rel = _rel(path, root)
    if rel.startswith(f"{RULES_DIR}/"):
        return "rules"
    if rel.startswith(f"{SKILLS_DIR}/"):
        return "skill"
    return "instruction"


def _default_units(repo: _Repo) -> list[_Unit]:
    """The default set, in discovery order; never a file above the root."""
    root = repo.root
    units = [
        _Unit(root / name, "instruction")
        for name in TOP_NAMES
        if os.path.lexists(root / name)
    ]
    nested = sorted(
        name
        for name in repo.files
        if PurePosixPath(name).name in NESTED_NAMES
        and "/" in name
        and not name.startswith(".claude/")
    )
    units += [_Unit(root / name, "instruction") for name in nested]
    units += [_Unit(path, "rules") for path in _walk_md(root / RULES_DIR)]
    skills = root / SKILLS_DIR
    if skills.is_dir():
        units += [_Unit(d, "skill") for d in sorted(skills.iterdir()) if d.is_dir()]
    return units


def _units(repo: _Repo, paths: list[str]) -> list[_Unit]:
    """The units the PATHs name: a file, a skill dir, or for any other dir the set."""
    if not paths:
        return _default_units(repo)
    units: list[_Unit] = []
    for raw in paths:
        path = Path(os.path.normpath(Path.cwd() / raw))
        if not path.is_dir():
            units.append(_Unit(path, _kind(path, repo.root)))
        elif path.parent.name == "skills" and path.parent.parent.name == ".claude":
            units.append(_Unit(path, "skill"))
        else:
            units += _default_units(repo)
    return list(dict.fromkeys(units))


def _repo_of(first: str) -> _Repo:
    """The root: the top level of the worktree holding first, else first's dir."""
    path = Path(os.path.normpath(Path.cwd() / first))
    where = path if path.is_dir() else path.parent
    code, top = git_read(where, "rev-parse", "--show-toplevel")
    if code == 0:
        return _Repo(Path(top), in_git=True)
    return _Repo(where.resolve(), in_git=False)


def _line(rel: str, number: int, finding: _Finding) -> str:
    """Format one finding line: `<file>:<line>: <status> <class> `<token>` — <e>`."""
    tail = f" — {finding.evidence}" if finding.evidence else ""
    return f"{rel}:{number}: {finding.status} {finding.cls} `{finding.token}`{tail}"


def _emit(run: _Run, rel: str, number: int, finding: _Finding) -> str | None:
    """Count a finding and return its line, or None when the sidecar suppresses it."""
    if (rel, finding.token) in run.ignored:
        run.counts["suppressed"] += 1
        return None
    if finding.status in run.counts:
        run.counts[finding.status] += 1
    if finding.status in {"stale", "over-budget"}:
        run.dirty = True
    return _line(rel, number, finding)


def _segments(text: str) -> list[list[str]]:
    """Split a shell line into its simple commands' words at `&&`, `||`, `;`, `|`."""
    lexer = shlex.shlex(text, posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    try:
        words = list(lexer)
    except ValueError:
        words = text.split()
    segments: list[list[str]] = [[]]
    for word in words:
        if word in _SEPARATORS:
            segments.append([])
        else:
            segments[-1].append(word)
    return [segment for segment in segments if segment]


def _excluded(word: str) -> bool:
    """Outside the vocabulary: options, placeholders, URLs, variables, versions."""
    return (
        word.startswith(("-", "~"))
        or any(c in word for c in "<>=")
        or "://" in word
        or _ENV.search(word) is not None
        or _VERSION.fullmatch(word) is not None
    )


def _bare(word: str) -> bool:
    """A word with no `/` and no extension: a command or tool name, never a path."""
    return "/" not in word and _EXT.search(word) is None


def _clean(word: str, root: Path) -> str | None:
    """The word as a root-relative path; None for an absolute path outside the root."""
    path = Path(word)
    if not path.is_absolute():
        return word.removeprefix("./")
    path = Path(os.path.normpath(path))
    return path.relative_to(root).as_posix() if path.is_relative_to(root) else None


def _skill_dir(path: Path) -> Path:
    """The `.claude/skills/<name>` directory holding path, else path's parent."""
    for candidate in (path, *path.parents):
        if (
            candidate.parent.name == "skills"
            and candidate.parent.parent.name == ".claude"
        ):
            return candidate
    return path.parent


def _contained(run: _Run, path: Path) -> bool:
    """Tell whether path is inside the project, asked once per resolved directory.

    An existing file belongs where its resolved directory belongs.
    """
    real = Path(os.path.realpath(path))
    key = real.parent if real.is_file() else real
    if key not in run.inside:
        run.inside[key] = _inside(key, run.start)
    return run.inside[key]


def _read_inside(run: _Run, path: Path) -> tuple[str | None, str]:
    """Read a file a document or the sidecar names: only one inside the project."""
    if not _contained(run, path):
        return None, "unreadable: outside the project"
    return _read(path)


def _resolve_path(token: str, doc: _Doc, run: _Run) -> Path | Literal["outside"] | None:
    """Find token: the skill dir, the root, the file's dir, a unique suffix match.

    Only a path inside the project is returned. A token found only outside, or
    missing and lying outside wherever it is looked for, is "outside"; None is a
    path missing inside.
    """
    repo = run.repo
    bases = [_skill_dir(doc.unit.path)] if doc.unit.kind == "skill" else []
    bases += [repo.root, doc.path.parent]
    outside = False
    for base in bases:
        if os.path.lexists(base / token):
            if _contained(run, base / token):
                return base / token
            outside = True
    name = token.rstrip("/")
    matches = [path for path in repo.files if path.endswith(f"/{name}")]
    found = repo.root / matches[0] if len(matches) == 1 else None
    if found is not None and os.path.lexists(found) and _contained(run, found):
        return found
    if outside or not any(_contained(run, base / token) for base in bases):
        return "outside"
    return None


def _rename_or_delete(root: Path, token: str) -> tuple[str, str] | None:
    """How this branch's history lost token: ("renamed", new) or ("deleted", sha)."""
    name = token.rstrip("/")
    spec = f":(glob)**/{name}"
    deleted = ("log", "-1", "--no-renames", "--diff-filter=D", "--format=%H")
    _, sha = git_read(root, *deleted, "--", spec)
    if not sha:
        return None
    renamed = ("log", "-1", "-M", "--diff-filter=R", "--name-status", "--format=")
    _, rows = git_read(root, *renamed, sha)
    for row in rows.splitlines():
        parts = row.split("\t")
        old = parts[1] if len(parts) == len(("R", "old", "new")) else ""
        if old == name or old.endswith(f"/{name}"):
            return "renamed", parts[2]
    return "deleted", sha


def _on_branch(repo: _Repo, token: str) -> str | None:
    """The first other local branch whose tip holds token's path, else None."""
    name = token.rstrip("/")
    for branch in repo.branches:
        if any(p == name or p.endswith(f"/{name}") for p in repo.tree(branch)):
            return branch
    return None


def _history(run: _Run, doc: _Doc, word: str, clean: str) -> _Finding | None:
    """Judge a missing path by git: died here, lives elsewhere, or never was."""
    moved = _rename_or_delete(run.repo.root, clean)
    if moved is not None:
        how, where = moved
        if how == "renamed":
            return _Finding("stale", "path", word, f"renamed to {where}")
        return _Finding("stale", "path", word, f"deleted in {where[:12]}")
    branch = _on_branch(run.repo, clean)
    if branch is not None:
        return _Finding("info", "path", word, f"on branch {branch}")
    parents = ((run.repo.root / clean).parent, (doc.path.parent / clean).parent)
    if any(parent.is_dir() for parent in parents):
        return _Finding("info", "path", word, "never tracked")
    return None


def _judge_glob(run: _Run, word: str) -> _Finding | None:
    """A glob is never a finding; one matching a file inside counts as checked."""
    clean = _clean(word, run.repo.root)
    try:
        matches = run.repo.root.glob(clean) if clean else iter(())
        if any(_contained(run, match) for match in matches):
            run.counts["checked"] += 1
    except ValueError:
        pass
    return None


def _judge_path(run: _Run, doc: _Doc, word: str) -> _Finding | None:
    """The `path` class: live, outside, unchecked outside git, or what history says."""
    clean = _clean(word, run.repo.root)
    found = None if clean is None else _resolve_path(clean, doc, run)
    if clean is None:
        return None
    if found == "outside":
        return _Finding("info", "outside", word, "")
    if found is not None:
        run.counts["checked"] += 1
        return None
    if not run.repo.in_git:
        run.counts["unchecked"] += 1
        return None
    run.counts["checked"] += 1
    return _history(run, doc, word, clean)


def _judge_pointer(
    run: _Run, doc: _Doc, word: str, target: tuple[str, int]
) -> _Finding | None:
    """The `pointer` class: a `file:line` past the file's end; a lost file is a path."""
    name, number = target
    clean = _clean(name, run.repo.root)
    path = None if clean is None else _resolve_path(clean, doc, run)
    if not isinstance(path, Path):
        finding = _judge_path(run, doc, name)
        return None if finding is None else finding._replace(token=word)
    run.counts["checked"] += 1
    text, _ = _read_inside(run, path)
    total = len(text.splitlines()) if text is not None else number
    if total >= number:
        return None
    return _Finding("stale", "pointer", word, f"{total} lines")


def _judge_sha(run: _Run, word: str) -> _Finding | None:
    """The `sha` class: stale when git cannot resolve it to a commit."""
    if not run.repo.in_git:
        run.counts["unchecked"] += 1
        return None
    run.counts["checked"] += 1
    code, _ = git_read(run.repo.root, "cat-file", "-e", f"{word}^{{commit}}")
    return None if code == 0 else _Finding("stale", "sha", word, "")


def _judge(run: _Run, doc: _Doc, word: str) -> _Finding | None:
    """Run the first class a word fits; None when nothing is printed for it."""
    if _excluded(word):
        return None
    if _SHA.fullmatch(word):
        return _judge_sha(run, word)
    pointer = _POINTER.fullmatch(word)
    if pointer is not None and not _bare(pointer["p"]):
        return _judge_pointer(run, doc, word, (pointer["p"], int(pointer["n"])))
    if _bare(word):
        return None
    if _GLOB & set(word):
        return _judge_glob(run, word)
    return _judge_path(run, doc, word)


def _budget_lines(run: _Run, unit: _Unit, rel: str, text: str) -> list[tuple[int, str]]:
    """The size line of an instruction or rules file over the budget."""
    if unit.kind == "skill":
        return []
    size = len(text)
    run.counts["chars"] = max(run.counts["chars"], size)
    if size <= BUDGET_CHARS:
        return []
    over = f"{size} characters > {BUDGET_CHARS}"
    line = _emit(run, rel, 1, _Finding("over-budget", "budget", rel, over))
    return [] if line is None else [(1, line)]


def _state_lines(run: _Run, rel: str, text: str) -> list[tuple[int, str]]:
    """One `state` line per line of text carrying a state cue."""
    found: list[tuple[int, str]] = []
    for number, raw in enumerate(text.splitlines(), 1):
        cue = _state_cue(raw)
        finding = _Finding("state", "line", cue, raw.strip()) if cue else None
        line = None if finding is None else _emit(run, rel, number, finding)
        if line is not None:
            found.append((number, line))
    return found


def _options(
    words: list[str], names: frozenset[str]
) -> tuple[dict[str, str], list[str]]:
    """Split words into the named options' values and the positional words.

    `-x V`, `--x V` and `--x=V` are read for the named options; any other option word
    is dropped, and so is a positional that is a number (`-j 4`).
    """
    values: dict[str, str] = {}
    positional: list[str] = []
    pending = ""
    for word in words:
        if pending:
            values[pending] = word
            pending = ""
        elif word in names:
            pending = word
        elif word.startswith("-"):
            name, eq, value = word.partition("=")
            if eq and name in names:
                values[name] = value
        elif not word.isdigit():
            positional.append(word)
    return values, positional


def _included(
    run: _Run, makefile: Path, names: list[str], seen: set[Path]
) -> frozenset[str] | None:
    """The targets makefile's literal includes add; None when one cannot be judged.

    A file already read in this lookup and a missing file add nothing. An include
    outside the project, or one past INCLUDE_CAP included files per run, is never
    read and makes the lookup unjudgeable.
    """
    found: set[str] = set()
    for name in names:
        path = makefile.parent / name
        if Path(os.path.realpath(path)) in seen:
            continue
        if not _contained(run, path):
            return None
        if not os.path.lexists(path):
            continue
        if run.included >= INCLUDE_CAP:
            return None
        run.included += 1
        more = _make_targets(run, path, seen)
        if more is None:
            return None
        found |= more
    return frozenset(found)


def _make_targets(
    run: _Run, makefile: Path, seen: set[Path] | None = None
) -> frozenset[str] | None:
    """The targets a static read of makefile finds; None when it cannot judge.

    It cannot judge an include naming a variable, a `%` pattern rule or a target
    built from a variable. Literal includes inside the project are read too, each
    file once per lookup.
    """
    seen = set() if seen is None else seen
    seen.add(Path(os.path.realpath(makefile)))
    text, _ = _read_inside(run, makefile)
    if text is None:
        return None
    names: set[str] = set()
    for raw in text.splitlines():
        include = _INCLUDE.fullmatch(raw.strip())
        if include is not None:
            more = (
                None
                if "$" in include[1]
                else _included(run, makefile, include[1].split(), seen)
            )
            if more is None:
                return None
            names |= more
            continue
        rule = None if raw.startswith("\t") else _RULE.fullmatch(raw)
        heads = [] if rule is None else rule[1].split()
        if any("%" in head or "$" in head for head in heads):
            return None
        names.update(heads)
        if ".PHONY" in heads and rule is not None:
            names.update(rule[2].split())
    return frozenset(names)


def _folder(run: _Run, doc: _Doc, name: str | None) -> Path | None:
    """The directory inside the project a command reaches: under the root or doc's."""
    if name is None:
        return run.repo.root
    clean = _clean(name, run.repo.root)
    if clean is None:
        return None
    for base in (run.repo.root, doc.path.parent):
        if (base / clean).is_dir() and _contained(run, base / clean):
            return base / clean
    return None


def _judge_make(
    run: _Run, doc: _Doc, words: list[str], here: str | None
) -> list[_Finding]:
    """The `make` class: each target against a static parse of the Makefile reached."""
    values, targets = _options(words[1:], MAKE_OPTIONS)
    if not targets:
        return []
    folder = _folder(run, doc, values.get("-C") or values.get("--directory") or here)
    named = values.get("-f") or values.get("--file") or values.get("--makefile")
    candidates = [named] if named else list(MAKEFILES)
    found = [folder / n for n in candidates if folder and (folder / n).is_file()]
    if found and found[0] not in run.makes:
        run.makes[found[0]] = _make_targets(run, found[0])
    known = run.makes[found[0]] if found else None
    if known is None:
        run.counts["unchecked"] += len(targets)
        return []
    run.counts["checked"] += len(targets)
    where = _rel(found[0], run.repo.root)
    return [_Finding("stale", "make", t, where) for t in targets if t not in known]


def _npm_scripts(run: _Run, package: Path) -> frozenset[str] | None:
    """The `scripts` names of a package.json; None when it cannot be read."""
    text, _ = _read_inside(run, package)
    try:
        data = cast("object", json.loads(text or ""))
    except ValueError:
        return None
    scripts = (
        cast("dict[str, object]", data).get("scripts")
        if isinstance(data, dict)
        else None
    )
    return (
        frozenset(cast("dict[str, object]", scripts))
        if isinstance(scripts, dict)
        else None
    )


def _judge_npm(
    run: _Run, doc: _Doc, words: list[str], here: str | None
) -> list[_Finding]:
    """The `npm` class: `npm run <s>` against the package.json the command reaches."""
    values, positional = _options(words[1:], NPM_OPTIONS)
    if positional[:1] not in (["run"], ["run-script"]) or len(positional) < len(
        ("run", "s")
    ):
        return []
    script = positional[1]
    name = values.get("--workspace") or values.get("-w") or values.get("--prefix")
    folder = _folder(run, doc, name or here)
    known = None if folder is None else _npm_scripts(run, folder / "package.json")
    if folder is None or known is None:
        run.counts["unchecked"] += 1
        return []
    run.counts["checked"] += 1
    if script in known:
        return []
    return [
        _Finding("stale", "npm", script, _rel(folder / "package.json", run.repo.root))
    ]


def _judge_flags(run: _Run, doc: _Doc, words: list[str]) -> list[_Finding]:
    """The `flag` class: each `--name` against the text of the script it is given to."""
    at = 1 if words[0] in RUNNERS else 0
    script = words[at] if len(words) > at else ""
    clean = (
        None if _excluded(script) or _bare(script) else _clean(script, run.repo.root)
    )
    path = None if clean is None else _resolve_path(clean, doc, run)
    text, _ = _read_inside(run, path) if isinstance(path, Path) else (None, "")
    if not isinstance(path, Path) or text is None:
        return []
    flags = [w.partition("=")[0] for w in words[at + 1 :] if w.startswith("--")]
    flags = [flag for flag in flags if flag not in {"--", "--help"}]
    run.counts["checked"] += len(flags)
    where = _rel(path, run.repo.root)
    return [_Finding("stale", "flag", f, where) for f in flags if f not in text]


def _commands(run: _Run, doc: _Doc, segments: list[list[str]]) -> list[_Finding]:
    """Judge each simple command; a `cd D` sets where the next ones run."""
    found: list[_Finding] = []
    here: str | None = None
    for words in segments:
        if words[0] == "cd":
            here = words[1] if len(words) > 1 else None
        elif words[0] == "make":
            found += _judge_make(run, doc, words, here)
        elif words[0] == "npm":
            found += _judge_npm(run, doc, words, here)
        else:
            found += _judge_flags(run, doc, words)
    return found


def _split(token: Token) -> list[list[str]]:
    """A one-word span as one segment of itself; any other token as shell segments."""
    if token.kind == "span" and not any(c.isspace() for c in token.text):
        return [[token.text]]
    return _segments(token.text)


def _token_findings(run: _Run, doc: _Doc, token: Token) -> list[_Finding]:
    """Every finding of one token: its commands first, then each word's class."""
    segments = _split(token)
    words = sum(len(words) for words in segments)
    found = _commands(run, doc, segments) if words > 1 else []
    for words in segments:
        found += [f for f in (_judge(run, doc, w) for w in words) if f is not None]
    return found


def _named(run: _Run, doc: _Doc, token: Token) -> list[str]:
    """The tracked files a token names, as root-relative paths."""
    found: list[str] = []
    for word in (w for words in _split(token) for w in words):
        clean = None if _excluded(word) or _bare(word) else _clean(word, run.repo.root)
        path = None if clean is None else _resolve_path(clean, doc, run)
        rel = _rel(path, run.repo.root) if isinstance(path, Path) else None
        if rel is not None and rel in run.repo.files:
            found.append(rel)
    return found


def _unnamed_lines(
    run: _Run, doc: _Doc, named: dict[str, int]
) -> list[tuple[int, str]]:
    """List a directory's other files when a file names at least 3 and half of it."""
    by_dir: dict[str, list[str]] = {}
    for rel in named:
        by_dir.setdefault(PurePosixPath(rel).parent.as_posix(), []).append(rel)
    found: list[tuple[int, str]] = []
    for parent, names in by_dir.items():
        children = sorted(
            f for f in run.repo.files if PurePosixPath(f).parent.as_posix() == parent
        )
        if len(names) < len("abc") or 2 * len(names) < len(children):
            continue
        rest = [c for c in children if c not in names and not _exempt(c)]
        number = min(named[n] for n in names)
        finding = _Finding("unnamed", "dir", f"{parent}/", ", ".join(rest))
        line = _emit(run, doc.rel, number, finding) if rest else None
        if line is not None:
            found.append((number, line))
    return found


def _exempt(rel: str) -> bool:
    """A file a directory needs but nobody names: package markers and entry points."""
    name = PurePosixPath(rel).name
    return name in UNNAMED_EXEMPT or name.startswith(("main.", "index."))


def _shown(finding: _Finding, token: Token) -> _Finding:
    """The finding as printed: a stale one on a negating line is info `negated`."""
    if finding.status == "stale" and _NEGATION.search(token.line_text):
        return finding._replace(status="info", evidence="negated")
    return finding


def _symbols(found: list[Token]) -> dict[str, Token]:
    """The code-shaped one-word spans, each with its first token.

    Code-shaped: an identifier in snake case, with an internal capital, joined by
    `::`, or followed by `()`.
    """
    symbols: dict[str, Token] = {}
    for token in found:
        name = token.text.removesuffix("()")
        shaped = (
            token.text.endswith("()")
            or "::" in name
            or _SNAKE.fullmatch(name) is not None
            or _CAMEL.search(name) is not None
        )
        if token.kind == "span" and shaped and _IDENT.fullmatch(name):
            _ = symbols.setdefault(token.text, token)
    return symbols


def _token_lines(run: _Run, doc: _Doc, text: str) -> list[tuple[int, str]]:
    """Judge every token, then `unnamed`; symbols wait for the run's one grep."""
    found: list[tuple[int, str]] = []
    named: dict[str, int] = {}
    every = tokens(text)
    for token in every:
        for finding in _token_findings(run, doc, token):
            line = _emit(run, doc.rel, token.line, _shown(finding, token))
            if line is not None:
                found.append((token.line, line))
        for rel in _named(run, doc, token):
            _ = named.setdefault(rel, token.line)
    for name, token in _symbols(every).items():
        run.symbols.setdefault(name, []).append((doc.rel, token))
    return found + _unnamed_lines(run, doc, named)


def _excludes(scanned: list[str]) -> tuple[str, ...]:
    """The pathspec of the whole tree but the scanned files: no file proves itself."""
    return ("--", ".", *(f":(exclude,literal){rel}" for rel in scanned))


def _grep_found(root: Path, symbols: list[str], scanned: list[str]) -> set[str] | None:
    """The symbols one `git grep` finds outside the scanned files; None if git cannot.

    A symbol is found when it is a substring of a matching line, so a prefix of a
    live symbol is found. A matching line git prints in no UTF-8 leaves every
    symbol unjudged.
    """
    names = sorted({symbol.removesuffix("()") for symbol in symbols})
    args = ["grep", "--untracked", "-F", "-I", "-h", "--no-color"]
    args += [arg for name in names for arg in ("-e", name)]
    try:
        code, out = git_read(root, *args, *_excludes(scanned))
    except UnicodeDecodeError:
        return None
    if code not in {0, 1}:
        return None
    return {symbol for symbol in symbols if symbol.removesuffix("()") in out}


def _removed_in(root: Path, symbol: str, scanned: list[str]) -> str | None:
    """The last commit outside the scanned files that changed symbol's count."""
    args = ("log", f"-S{symbol.removesuffix('()')}", "-1", "--format=%H")
    _, sha = git_read(root, *args, *_excludes(scanned))
    return sha or None


def _symbol_lines(run: _Run, *, deep: bool) -> list[str]:
    """The `symbol` class: one grep for every symbol, history only under deep.

    A symbol the grep misses is unchecked without deep; with it, stale when
    history held it, else silent: a word git never held is not stale.
    """
    scanned = list(run.texts)
    symbols = list(run.symbols)
    live = _grep_found(run.repo.root, symbols, scanned) if run.repo.in_git else None
    order = {rel: n for n, rel in enumerate(scanned)}
    found: list[tuple[int, int, str]] = []
    for symbol, places in run.symbols.items():
        judged = live is not None and (symbol in live or deep)
        run.counts["checked" if judged else "unchecked"] += len(places)
        if live is None or symbol in live or not deep:
            continue
        sha = _removed_in(run.repo.root, symbol, scanned)
        evidence = f"removed in {sha[:12]}" if sha else ""
        for rel, token in places if sha else []:
            finding = _shown(_Finding("stale", "symbol", symbol, evidence), token)
            line = _emit(run, rel, token.line, finding)
            if line is not None:
                found.append((order[rel], token.line, line))
    return [line for _, _, line in sorted(found)]


def _scan_file(run: _Run, unit: _Unit, path: Path) -> list[tuple[int, str]]:
    """Scan one file of a unit; return (line number, printed line) pairs."""
    rel = _rel(path, run.repo.root)
    text, why = _read(path)
    if text is None:
        run.failed = True
        return [(0, f"{rel}: {why}")]
    run.counts["files"] += 1
    run.texts[rel] = text
    found = _budget_lines(run, unit, rel, text)
    if unit.kind != "rules":
        found += _state_lines(run, rel, text)
        found += _token_lines(run, _Doc(unit, path, rel), text)
    return found


def _load_ignore(run: _Run) -> tuple[list[tuple[int, str, str]] | None, str]:
    """The sidecar's (line, file, token) entries: [] when absent, None unreadable."""
    sidecar = run.repo.root / IGNORE_FILE
    if not os.path.lexists(sidecar):
        return [], ""
    text, why = _read_inside(run, sidecar)
    if text is None:
        return ([], "") if why == "absent" else (None, why)
    entries: list[tuple[int, str, str]] = []
    for number, raw in enumerate(text.splitlines(), 1):
        rel, tab, token = raw.partition("\t")
        if tab and token and not rel.startswith("#"):
            entries.append((number, rel, token))
    return entries, ""


def _unused(run: _Run, entries: list[tuple[int, str, str]]) -> list[str]:
    """Report each sidecar entry that suppresses nothing; no file is read for it.

    An entry for a file this run did not scan is `invalid-suppression`; one whose
    token its scanned file no longer holds is `unused-suppression`.
    """
    found: list[str] = []
    for number, rel, token in entries:
        text = run.texts.get(rel)
        if text is not None and token in text:
            continue
        status = "unused-suppression" if text is not None else "invalid-suppression"
        finding = _Finding("info", status, token, rel)
        line = _emit(run, IGNORE_FILE, number, finding)
        if line is not None:
            found.append(line)
    return found


def _inside(path: Path, start: Path) -> bool:
    """Tell whether path belongs to start's project (it need not exist)."""
    return upkeep_support.inside_project(path, start)


def _outside_every_worktree(paths: list[str], start: Path) -> str | None:
    """The first PATH whose lexical location is under no worktree of start's repo."""
    roots = upkeep_support.worktrees(start)
    for raw in paths:
        lexical = Path(os.path.normpath(start / raw))
        if not any(lexical == r or lexical.is_relative_to(r) for r in roots):
            return raw
    return None


def _scan_unit(run: _Run, unit: _Unit, start: Path) -> list[str]:
    """Scan one unit; its lines in file then line order, `outside-root` first."""
    found: list[tuple[int, int, str]] = []
    for order, path in enumerate(unit.files()):
        found += [(order, n, line) for n, line in _scan_file(run, unit, path)]
    lines = [line for _, _, line in sorted(found, key=lambda item: item[:2])]
    if _inside(unit.path, start):
        return lines
    rel = _rel(unit.path, run.repo.root)
    finding = _Finding("info", "outside-root", rel, os.path.realpath(unit.path))
    line = _emit(run, rel, 0, finding)
    return lines if line is None else [line, *lines]


def _check(args: _Args) -> int:
    """Run `check`: discover, read, classify, print; return the exit code."""
    start = Path.cwd()
    if args.where is not None:
        if _inside(Path(args.where), start):
            print("inside")
            return 0
        print(f"outside {os.path.realpath(args.where)}")
        return 1
    paths = args.paths or []
    stray = _outside_every_worktree(paths, start) if paths else None
    if stray is not None:
        print(f"{stray}: outside every worktree")
        return 2
    run = _Run(_repo_of(paths[0] if paths else "."), start)
    entries, why = _load_ignore(run)
    if entries is None:
        print(f"{IGNORE_FILE}: {why}")
        return 2
    run.ignored = frozenset((rel, token) for _, rel, token in entries)
    out: list[str] = []
    for unit in _units(run.repo, paths):
        out += _scan_unit(run, unit, start)
    out += _symbol_lines(run, deep=args.deep) if run.symbols else []
    out += _unused(run, entries)
    out.append(" ".join(f"{key}={run.counts[key]}" for key in COUNT_KEYS))
    print("\n".join(out))
    if run.failed:
        return 2
    return 1 if run.dirty else 0


def _drop_fault(fields: list[str]) -> str:
    """Why one split `.drops` row is malformed, else ""."""
    if len(fields) != DROP_FIELDS:
        return f"{len(fields)} fields, {DROP_FIELDS} wanted"
    reason, item, detail = fields
    if reason not in DROP_REASONS:
        return f"unknown reason {reason}"
    if not item:
        return "no item"
    if reason == "stale" and detail:
        return "a stale row takes no detail"
    if reason != "stale" and not detail:
        return f"a {reason} row needs a detail"
    return ""


def _parse_drops(text: str) -> list[Drop] | str:
    """The rows of a `.drops` text, or why it is malformed: `line <n>: <reason>`."""
    drops: list[Drop] = []
    for number, raw in enumerate(text.splitlines(), 1):
        fields = raw.split("\t")
        fault = _drop_fault(fields)
        if fault:
            return f"line {number}: {fault}"
        reason, item, detail = fields
        drops.append(Drop(reason, item, detail, number))
    return drops


def _drops_text(arg: str) -> tuple[str | None, str]:
    """The `--drops` rows the user gives, `-` for stdin; else (None, the exit line)."""
    if arg == "-":
        try:
            return sys.stdin.read(), ""
        except (OSError, UnicodeDecodeError) as error:
            return None, f"unreadable -: {error}"
    text, why = _read(Path(arg))
    if text is not None:
        return text, ""
    if why == "absent":
        return None, f"absent {arg}"
    return None, f"unreadable {arg}: {why.removeprefix('unreadable: ')}"


def _entry_key(resolved: Path, start: Path) -> tuple[Path, str, str] | None:
    """The worktree root holding resolved, resolved's path in it, the root's hash.

    None when git lists no worktree holding resolved.
    """
    roots = [
        root
        for root in upkeep_support.worktrees(start)
        if resolved == root or resolved.is_relative_to(root)
    ]
    if not roots:
        return None
    root = max(roots, key=lambda candidate: len(candidate.parts))
    wt8 = hashlib.sha256(str(root).encode()).hexdigest()[:8]
    return root, resolved.relative_to(root).as_posix(), wt8


def _entries(store: Path, rel: str, wt8: str) -> list[tuple[str, int, Path]]:
    """The stored entries of rel from one worktree, oldest first: (stamp, n, path)."""
    parent = (store / rel).parent
    prefix = f"{PurePosixPath(rel).name}.{wt8}."
    found: list[tuple[str, int, Path]] = []
    for child in sorted(parent.iterdir()) if parent.is_dir() else []:
        tail = child.name.removeprefix(prefix)
        match = _ENTRY_TAIL.fullmatch(tail) if tail != child.name else None
        if match is not None:
            found.append((match[1], int(match[2] or 0), child))
    return sorted(found)


def _stamp() -> str:
    """The current UTC second as an entry stamp, YYYYMMDDTHHMMSSZ."""
    return datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")


def _tree_fault(source: Path, start: Path) -> str:
    """Why a skill dir cannot be copied as content, else "".

    Only regular files are copied: never a linked directory, a FIFO or a device,
    and never a link resolving outside the project.
    """
    for top, dirs, files in os.walk(source):
        for name in dirs:
            if (Path(top) / name).is_symlink():
                return f"{Path(top) / name}: a linked directory"
        for name in files:
            path = Path(top) / name
            if path.is_symlink() and not _inside(path, start):
                return f"{path}: links outside the project"
            if not path.is_file():
                return f"{path}: not a regular file"
    return ""


def _remove(path: Path) -> None:
    """Delete one store path: a tree, a file, or nothing when absent."""
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    elif os.path.lexists(path):
        path.unlink()


def _store(resolved: Path, start: Path, drops: str | None) -> tuple[Path | None, str]:
    """Copy resolved and its drops into the store, keep the newest KEEP entries.

    Returns (entry, "") or (None, the exit line).
    """
    key = _entry_key(resolved, start)
    if key is None:
        return None, f"outside-worktree {resolved}"
    _, rel, wt8 = key
    store = upkeep_support.store_dir(start) / "snapshots"
    parent = (store / rel).parent
    try:
        parent.mkdir(parents=True, exist_ok=True)
    except OSError as error:
        return None, f"store-unwritable {parent}: {error}"
    stamp = _stamp()
    same = [n for s, n, _ in _entries(store, rel, wt8) if s == stamp]
    suffix = f"-{max(same) + 1}" if same else ""
    entry = parent / f"{PurePosixPath(rel).name}.{wt8}.{stamp}{suffix}"
    try:
        if resolved.is_dir():
            _ = shutil.copytree(resolved, entry, symlinks=False)
        else:
            _ = shutil.copyfile(resolved, entry)
        if drops is not None:
            _ = Path(f"{entry}.drops").write_bytes(drops.encode())
    except OSError as error:
        _remove(entry)
        _remove(Path(f"{entry}.drops"))
        return None, f"store-unwritable {parent}: {error}"
    for _, _, old in _entries(store, rel, wt8)[:-KEEP]:
        _remove(old)
        _remove(Path(f"{old}.drops"))
    return entry, ""


def _target_fault(arg: str, resolved: Path, start: Path) -> str:
    """Why a snapshot target is refused, as its exit line, else ""."""
    if not resolved.exists():
        return f"absent {arg}"
    if not _inside(resolved, start):
        return f"outside-root {resolved}"
    lexical = Path(os.path.normpath(start / arg))
    if resolved.is_dir():
        if _skill_dir(lexical) != lexical:
            return f"unreadable {arg}: not a file or a skill directory"
        fault = _tree_fault(resolved, start)
        return f"unreadable {arg}: {fault}" if fault else ""
    if not resolved.is_file():
        return f"unreadable {arg}: not a regular file"
    return ""


def _item_fault(rows: list[Drop], target: Path, arg: str) -> str:
    """`line <n>: <reason>` for the first row whose item target does not name, else "".

    An item is what `preserve` would account: an identifier of the target, a
    skill's frontmatter key, or `L<n>` naming one of its lines.
    """
    texts = _unit_texts(target) or []
    names = {_norm(item) for _, text in texts for *_, item in _identifiers(text)}
    names.update(_frontmatter(_skill_md(texts, target.name)))
    count = max((len(text.splitlines()) for _, text in texts), default=0)
    names.update(f"L{number}" for number in range(1, count + 1))
    bad = next((row for row in rows if _norm(row.item) not in names), None)
    if bad is None:
        return ""
    fix = "name the span as check prints it, or L<n>"
    return f"line {bad.line}: item is not an identifier of {arg} — {fix}"


def _snapshot(args: _Args) -> int:
    """Run `snapshot`: refuse what lies outside, check the drops, then store."""
    start = Path.cwd()
    resolved = Path(os.path.realpath(start / args.target))
    fault = _target_fault(args.target, resolved, start)
    drops: str | None = None
    if not fault and args.drops is not None:
        drops, fault = _drops_text(args.drops)
        parsed = _parse_drops(drops or "")
        if not fault and not isinstance(parsed, str):
            parsed = _item_fault(parsed, resolved, args.target) or parsed
        if not fault and isinstance(parsed, str):
            fault = f"drops-malformed {parsed}"
    entry: Path | None = None
    if not fault:
        entry, fault = _store(resolved, start, drops)
    if entry is None:
        print(fault)
        return 2
    print(f"snapshot={entry}\ntarget={resolved}")
    return 0


def _fenced(lines: list[str]) -> set[int]:
    """The 1-based numbers of every line of a fenced block, its markers included."""
    inside: set[int] = set()
    index = 0
    while index < len(lines):
        opened = _fence(lines[index])
        if opened is None:
            index += 1
            continue
        end = _fence_end(lines, index, opened[0])
        inside.update(range(index + 1, end + 2))
        index = end + 1
    return inside


def _identifiers(text: str) -> list[tuple[int, str, str]]:
    """Every identifier of text, unique by value at its first line: (line, class, item).

    A code span counts whole and its text is not scanned again; a fenced line is
    scanned for the other classes only.
    """
    found: dict[str, tuple[int, str]] = {}
    lines = text.splitlines()
    fenced = _fenced(lines)
    for number, line in enumerate(lines, 1):
        rest = line
        for span in _spans(number, line) if number not in fenced else []:
            _ = found.setdefault(span.text, (number, "span"))
            rest = rest.replace(span.text, " ", 1)
        for cls, pattern in ID_PATTERNS:
            for match in pattern.finditer(rest):
                item = match[0].rstrip(".,;:") if cls == "url" else match[0]
                _ = found.setdefault(item, (number, cls))
    return [(number, cls, item) for item, (number, cls) in found.items()]


def _norm(text: str) -> str:
    """Text as identifiers are compared: backticks dropped, whitespace collapsed."""
    return " ".join(text.replace("`", "").split())


def _same_sha(one: str, other: str) -> bool:
    """Tell whether two hex words name one commit: a prefix of at least 7 digits."""
    short, long = sorted((one, other), key=len)
    return len(short) >= SHA_MIN and long.startswith(short)


def _renamed(item: str, root: Path) -> str | None:
    """Item with each path word git records as renamed put at its new path, else None.

    A command span keeps its other words, so `python3 old.py` becomes `python3 new.py`.
    """
    words = item.split()
    for index, word in enumerate(words):
        if _bare(word) or _excluded(word):
            continue
        moved = _rename_or_delete(root, word)
        if moved is not None and moved[0] == "renamed":
            words[index] = moved[1]
    renamed = " ".join(words)
    return renamed if renamed != _norm(item) else None


def _kept(item: str, new: list[str], root: Path) -> bool:
    """Tell whether item survives in the new texts, by value or an equivalence.

    The only equivalences are a SHA's shorter or longer form and a rename git
    recorded, whose new path is present in the item's place.
    """
    value = _norm(item)
    if any(value in text for text in new):
        return True
    if _SHA.fullmatch(item):
        words = (m[0] for text in new for m in _HEX.finditer(text))
        return any(_same_sha(item, word) for word in words)
    renamed = _renamed(item, root)
    return renamed is not None and any(_norm(renamed) in text for text in new)


def _frontmatter(text: str) -> dict[str, tuple[int, str]]:
    """A SKILL.md's `name` and `description` between its first two `---` lines."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}
    found: dict[str, tuple[int, str]] = {}
    for number, line in enumerate(lines[1:], 2):
        if line.strip() == "---":
            break
        key, colon, value = line.partition(":")
        if colon and key.strip() in FRONTMATTER_KEYS:
            found[key.strip()] = (number, value.strip())
    return found


def _logical_lines(text: str) -> list[tuple[int, int, str]]:
    """Each bullet with its indented continuations joined, else each non-blank line.

    Returns (first line, last line, text); fenced lines are code, never rules.
    """
    lines = text.splitlines()
    fenced = _fenced(lines)
    units: list[tuple[int, int, str, bool]] = []
    for number, line in enumerate(lines, 1):
        if number in fenced or not line.strip():
            continue
        bullet = _BULLET.match(line) is not None
        if units and units[-1][3] and units[-1][1] == number - 1:
            first, _, joined, _ = units[-1]
            if line[:1].isspace() and not bullet:
                units[-1] = (first, number, f"{joined} {line.strip()}", True)
                continue
        units.append((number, number, line.strip(), bullet))
    return [(first, last, joined) for first, last, joined, _ in units]


def _marks(text: str) -> tuple[frozenset[str], frozenset[str]]:
    """A line's marker set and its content words, markers and stop words removed."""
    markers: set[str] = set()

    def mark(match: re.Match[str]) -> str:
        markers.add("must-not" if match[1] else "not" if match[2] else match[3] or "")
        return " "

    rest = _MARKERS.sub(mark, text.lower().replace("\u2019", "'"))
    words = frozenset(m[0] for m in _WORD.finditer(rest) if m[0] not in STOP_WORDS)
    return frozenset(markers), words


def _rule_lines(text: str) -> list[RuleLine]:
    """The logical lines of text that carry a rule cue."""
    return [
        RuleLine(first, last, joined, *_marks(joined))
        for first, last, joined in _logical_lines(text)
        if _RULE_CUE.search(joined)
    ]


def _unit_texts(path: Path) -> list[tuple[str, str]] | None:
    """A file's text as [("", text)], or each UTF-8 file of a dir by its name in it.

    None when the file cannot be read; a dir skips the files it cannot read.
    """
    if not path.is_dir():
        text, _ = _read(path)
        return None if text is None else [("", text)]
    found: list[tuple[str, str]] = []
    for top, dirs, files in os.walk(path):
        dirs.sort()
        for name in sorted(files):
            text, _ = _read(Path(top) / name)
            if text is not None:
                found.append(((Path(top) / name).relative_to(path).as_posix(), text))
    return found


def _skill_md(texts: list[tuple[str, str]], rel: str) -> str:
    """The SKILL.md text of a unit's texts, "" when it has none."""
    for label, text in texts:
        if label == "SKILL.md" or (not label and PurePosixPath(rel).name == "SKILL.md"):
            return text
    return ""


@dataclass
class _Drops:
    """The entry's drop rows and what judging them needs: the mode and the resolver."""

    rows: list[Drop]
    asked: bool
    start: Path
    store: Path
    target: Path
    scanned: list[str]
    resolver: _Run | None = None

    def find(self, item: str) -> Drop | None:
        """The first row naming item, backticks and spacing aside."""
        value = _norm(item)
        return next((row for row in self.rows if _norm(row.item) == value), None)

    def run(self, root: Path) -> _Run:
        """The `check` resolver for this target's root, made once."""
        if self.resolver is None:
            self.resolver = _Run(_repo_of(str(root)), self.start)
        return self.resolver


@dataclass
class _Compare:
    """One `preserve` comparison: where it prints, what is new, and its tallies."""

    rel: str
    root: Path
    new: list[str]
    counts: dict[str, int] = field(
        default_factory=lambda: dict.fromkeys(PRESERVE_KEYS, 0)
    )
    lines: list[tuple[int, int, int, str]] = field(default_factory=list)
    state: frozenset[tuple[str, int]] = frozenset()
    stale_rows: list[str] = field(default_factory=list)
    drops: _Drops | None = None

    def note(self, order: int, where: str, finding: _Finding, number: int) -> None:
        """Count a non-kept item; its line prints in file, line, then found order."""
        self.counts[finding.status] += 1
        line = _line(where, number, finding)
        self.lines.append((order, number, len(self.lines), line))


def _candidates(texts: list[str]) -> list[tuple[frozenset[str], frozenset[str]]]:
    """The marker set and content words of every logical line of texts."""
    return [_marks(joined) for text in texts for _, _, joined in _logical_lines(text)]


def _rule_held(
    rule: RuleLine, candidates: list[tuple[frozenset[str], frozenset[str]]]
) -> bool:
    """Tell whether one candidate keeps rule: equal markers and half its words."""
    return any(
        markers == rule.markers and 2 * len(rule.words & words) >= len(rule.words)
        for markers, words in candidates
    )


def _stored(store: Path, rel: str) -> bool:
    """Tell whether the store holds an entry of rel or of any file under it."""
    if (store / rel).is_dir():
        return True
    parent = (store / rel).parent
    prefix = f"{PurePosixPath(rel).name}."
    names = [c.name for c in parent.iterdir()] if parent.is_dir() else []
    return any(
        _STORED_TAIL.fullmatch(name.removeprefix(prefix))
        for name in names
        if name.startswith(prefix)
    )


def _new_skill(root: Path, rel: str, store: Path) -> bool:
    """Tell whether a skill dir was made for this move.

    Nothing under it is tracked or in HEAD, and the store holds no entry of it.
    """
    _, tracked = git_read(root, "ls-files", "-c", "-z", "--", rel)
    code, held = git_read(root, "ls-tree", "-r", "--name-only", "HEAD", "--", rel)
    return not tracked and not (code == 0 and held) and not _stored(store, rel)


def _destination_ok(dest: Path, start: Path, store: Path) -> bool:
    """Tell whether a `moved` row may name dest.

    Only a new `.claude/skills/<name>/` dir, a `.claude/rules/**/*.md` file or a
    nested CLAUDE.md or AGENTS.md inside the project; never an existing skill, the
    root's own files, `.claude/CLAUDE.md` or anything in the snapshot store.
    """
    real = Path(os.path.realpath(dest))
    if real.is_relative_to(os.path.realpath(store)) or not _inside(dest, start):
        return False
    key = _entry_key(real, start)
    if key is None:
        return False
    root, rel, _ = key
    parts = PurePosixPath(rel).parts
    if parts[:2] == (".claude", "skills"):
        return (
            len(parts) == len(("", "", ""))
            and real.is_dir()
            and _new_skill(root, rel, store)
        )
    if parts[:2] == (".claude", "rules"):
        return len(parts) > len(("", "")) and real.suffix == ".md"
    return len(parts) > 1 and parts[0] != ".claude" and parts[-1] in NESTED_NAMES


def _dest_texts(run: _Run, dest: Path) -> list[str]:
    """The texts of a destination: a file, or each file of a skill dir."""
    files: list[Path] = [] if dest.is_dir() else [dest]
    if dest.is_dir():
        for top, dirs, names in os.walk(dest):
            dirs.sort()
            files += [Path(top) / name for name in sorted(names)]
    texts = [_read_inside(run, path)[0] for path in files]
    return [text for text in texts if text is not None]


def _symbol_dead(run: _Run, item: str, scanned: list[str]) -> _Finding | None:
    """A code-shaped item the grep misses and history held, as `check --deep` says."""
    token = Token(1, item, "span", item)
    if not run.repo.in_git or not _symbols([token]):
        return None
    live = _grep_found(run.repo.root, [item], scanned)
    sha = None if live is None or live else _removed_in(run.repo.root, item, scanned)
    return _Finding("stale", "symbol", item, f"removed in {sha[:12]}") if sha else None


def _stale_evidence(drops: _Drops, root: Path, items: list[str]) -> str | None:
    """What `check`'s resolver says killed every item; None unless each is dead."""
    if not items:
        return None
    run = drops.run(root)
    target = drops.target
    path = target / "SKILL.md" if target.is_dir() else target
    unit = _Unit(target, "skill" if target.is_dir() else _kind(target, root))
    doc = _Doc(unit, path, _rel(path, root))
    evidence: list[str] = []
    for item in items:
        token = Token(1, item, "span", item)
        dead = [f for f in _token_findings(run, doc, token) if f.status == "stale"]
        symbol = None if dead else _symbol_dead(run, item, drops.scanned)
        if symbol is not None:
            dead.append(symbol)
        if not dead:
            return None
        evidence.append(dead[0].evidence)
    return "; ".join(e for e in dict.fromkeys(evidence) if e)


def _moved_outcome(
    cmp: _Compare,
    drops: _Drops,
    lost: _Finding,
    judged: tuple[list[Drop], RuleLine | None],
) -> _Finding:
    """A moved item: each row names an allowed destination that holds it.

    A rule line needs an equal-marker line there; an identifier, its value.
    """
    rows, rule = judged
    for row in rows:
        dest = cmp.root / row.detail
        if not _destination_ok(dest, drops.start, drops.store):
            why = f"not a destination: {row.detail}"
            return lost._replace(status="rejected", evidence=why)
        texts = _dest_texts(drops.run(cmp.root), dest)
        if rule is not None:
            held = _rule_held(rule, _candidates(texts))
        else:
            held = _kept(lost.token, [_norm(text) for text in texts], cmp.root)
        if not held:
            return lost._replace(evidence=f"not in {row.detail}")
    return lost._replace(status="moved", evidence=rows[-1].detail)


def _outcome(
    cmp: _Compare,
    lost: _Finding,
    rows: list[Drop],
    judged: tuple[list[str], RuleLine | None],
) -> _Finding:
    """What the drop rows make of a non-kept item; lost when no row names it.

    judged holds the identifiers a stale row must show dead and, for a rule
    line, the rule a destination must hold.
    """
    drops = cmp.drops
    if drops is None or not rows:
        return lost
    reason = rows[0].reason
    if not drops.asked:
        why = f"a {reason} row needs --asked"
        return lost._replace(status="rejected", evidence=why)
    if reason == "user":
        return lost._replace(status="user", evidence=rows[0].detail)
    if reason == "moved":
        return _moved_outcome(cmp, drops, lost, (rows, judged[1]))
    evidence = _stale_evidence(drops, cmp.root, judged[0])
    if evidence is None:
        return lost._replace(status="rejected", evidence="stale not confirmed")
    return lost._replace(status="stale", evidence=evidence)


def _row_of(cmp: _Compare, item: str) -> list[Drop]:
    """The row naming item, as a list: empty when none does."""
    row = None if cmp.drops is None else cmp.drops.find(item)
    return [] if row is None else [row]


def _rule_rows(cmp: _Compare, rule: RuleLine, items: list[str]) -> list[Drop]:
    """A rule line's rows: its `L<n>` row, else one per identifier, of one reason."""
    own = _row_of(cmp, f"L{rule.line}")
    if own or not items:
        return own
    rows = [row for item in items for row in _row_of(cmp, item)]
    same = len(rows) == len(items) and len({row.reason for row in rows}) == 1
    return rows if same else []


def _compare_identifiers(cmp: _Compare, old: list[tuple[str, str]]) -> None:
    """Account every old identifier, each once: kept, stale, a drop row's, or lost."""
    seen: set[str] = set()
    for order, (label, text) in enumerate(old):
        where = f"{cmp.rel}/{label}" if label else cmp.rel
        for number, cls, item in _identifiers(text):
            if item in seen:
                continue
            seen.add(item)
            cmp.counts["identifiers"] += 1
            if _kept(item, cmp.new, cmp.root):
                cmp.counts["kept"] += 1
            elif (label, number) in cmp.state:
                cmp.stale_rows.append(f"stale\t{item}\t")
                finding = _Finding("stale", cls, item, "state line")
                cmp.note(order, where, finding, number)
            else:
                lost = _Finding("lost", cls, item, "")
                found = _outcome(cmp, lost, _row_of(cmp, item), ([item], None))
                cmp.note(order, where, found, number)


def _compare_rules(
    cmp: _Compare, old: list[tuple[str, str]], new: list[tuple[str, str]]
) -> None:
    """Account every old rule line: kept beside equal markers and half its words."""
    candidates = _candidates([text for _, text in new])
    for order, (label, text) in enumerate(old):
        where = f"{cmp.rel}/{label}" if label else cmp.rel
        for rule in _rule_lines(text):
            cmp.counts["rule-lines"] += 1
            if _rule_held(rule, candidates):
                cmp.counts["kept"] += 1
                continue
            items = [item for _, _, item in _identifiers(rule.text)]
            item = items[0] if items else f"L{rule.line}"
            shown = _MARKUP.sub("", rule.text, count=1)
            lost = _Finding("rule-lost", "rule", item, shown)
            rows = _rule_rows(cmp, rule, items)
            cmp.note(order, where, _outcome(cmp, lost, rows, (items, rule)), rule.line)


def _state_label(old: list[tuple[str, str]]) -> str:
    """The file `--state-lines` numbers: the file itself, or a skill's SKILL.md."""
    return "" if old and not old[0][0] else "SKILL.md"


def _state_fault(old: list[tuple[str, str]], numbers: list[int]) -> str:
    """`rule-line-not-state L<n>` for the first declared line inside a rule line."""
    label = _state_label(old)
    text = next((text for name, text in old if name == label), "")
    rules = {n for rule in _rule_lines(text) for n in range(rule.line, rule.end + 1)}
    bad = [number for number in numbers if number in rules]
    return f"rule-line-not-state L{bad[0]}" if bad else ""


def _append_stale(entry: Path, rows: list[str]) -> None:
    """Append the stale rows the entry's `.drops` does not hold yet."""
    drops = Path(f"{entry}.drops")
    texts = _unit_texts(drops) if drops.exists() else None
    held = texts[0][1] if texts else ""
    fresh = [row for row in dict.fromkeys(rows) if row not in held.splitlines()]
    if fresh:
        gap = "\n" if held and not held.endswith("\n") else ""
        with drops.open("a", encoding="utf-8") as handle:
            _ = handle.write(gap + "\n".join(fresh) + "\n")


def _compare_frontmatter(
    cmp: _Compare, old: list[tuple[str, str]], new: list[tuple[str, str]]
) -> None:
    """A skill's frontmatter `name` or `description` changed is lost.

    Only a `user` row accounts it; any other row is rejected.
    """
    before = _frontmatter(_skill_md(old, cmp.rel))
    after = _frontmatter(_skill_md(new, cmp.rel))
    where = cmp.rel if not old or not old[0][0] else f"{cmp.rel}/SKILL.md"
    for key, (number, value) in before.items():
        if after.get(key, (0, None))[1] == value:
            continue
        lost = _Finding("lost", "frontmatter", key, "")
        rows = _row_of(cmp, key)
        asked = cmp.drops is not None and cmp.drops.asked
        if asked and rows and rows[0].reason != "user":
            found = lost._replace(status="rejected", evidence="only a user row")
        else:
            found = _outcome(cmp, lost, rows, ([], None))
        cmp.note(len(old), where, found, number)


def _pick_entry(
    args: _Args, key: tuple[Path, str, str], start: Path
) -> tuple[Path | None, str]:
    """The entry to compare against: --against's, else the newest of the target."""
    _, rel, wt8 = key
    store = upkeep_support.store_dir(start) / "snapshots"
    entries = [path for _, _, path in _entries(store, rel, wt8)]
    if args.against is None:
        return (entries[-1], "") if entries else (None, f"no-snapshot {args.target}")
    if not os.path.lexists(args.against):
        return None, f"no-snapshot {args.against}"
    chosen = Path(os.path.realpath(args.against))
    if chosen not in {Path(os.path.realpath(path)) for path in entries}:
        return None, f"entry-mismatch {args.against}"
    return chosen, ""


def _entry_drops(entry: Path) -> tuple[list[Drop] | None, str]:
    """The rows of `<entry>.drops`, none when absent; else (None, the exit line)."""
    path = Path(f"{entry}.drops")
    if not os.path.lexists(path):
        return [], ""
    texts = _unit_texts(path) if path.is_file() else None
    if not texts:
        return None, f"unreadable {path}"
    rows = _parse_drops(texts[0][1])
    if isinstance(rows, str):
        return None, f"drops-malformed {rows}"
    return rows, ""


def _preserve(args: _Args) -> int:
    """Run `preserve`: account every identifier of the snapshot in the new target."""
    start = Path.cwd()
    resolved = Path(os.path.realpath(start / args.target))
    fault = _target_fault(args.target, resolved, start)
    held = None if fault else _entry_key(resolved, start)
    if not fault and held is None:
        fault = f"outside-worktree {resolved}"
    entry: Path | None = None
    if held is not None:
        entry, fault = _pick_entry(args, held, start)
    old = None if entry is None else _unit_texts(entry)
    new = None if old is None else _unit_texts(resolved)
    if held is None or entry is None or old is None or new is None:
        print(fault or f"unreadable {entry if old is None else args.target}")
        return 2
    numbers = args.state_lines or []
    fault = _state_fault(old, numbers)
    if fault:
        print(fault)
        return 2
    rows, fault = _entry_drops(entry)
    if rows is None:
        print(fault)
        return 2
    root, rel, _ = held
    cmp = _Compare(rel, root, [_norm(text) for _, text in new])
    cmp.state = frozenset((_state_label(old), number) for number in numbers)
    store = upkeep_support.store_dir(start) / "snapshots"
    scanned = [f"{rel}/{label}" if label else rel for label, _ in new]
    cmp.drops = _Drops(rows, args.asked, start, store, resolved, scanned)
    _compare_identifiers(cmp, old)
    _compare_rules(cmp, old, new)
    _compare_frontmatter(cmp, old, new)
    _append_stale(entry, cmp.stale_rows)
    out = [line for *_, line in sorted(cmp.lines)]
    tally = " ".join(f"{key}={cmp.counts[key]}" for key in PRESERVE_KEYS)
    print("\n".join([*out, f"{tally} snapshot={entry}"]))
    failed = sum(cmp.counts[key] for key in ("lost", "rule-lost", "rejected"))
    return 1 if failed else 0


def _line_numbers(value: str) -> list[int]:
    """Parse `--state-lines N,…`: snapshot line numbers, each at least 1."""
    try:
        numbers = [int(part) for part in value.split(",")]
    except ValueError:
        numbers = []
    if not numbers or min(numbers) < 1:
        message = f"not a list of line numbers: {value}"
        raise argparse.ArgumentTypeError(message)
    return numbers


def build_parser() -> argparse.ArgumentParser:
    """The command line: one sub-command per verb, each --help naming its exits."""
    parser = argparse.ArgumentParser(
        prog=PROG,
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    verbs = parser.add_subparsers(dest="verb", required=True, metavar="VERB")
    check = verbs.add_parser(
        "check",
        help="print the stale tokens of the project's instruction files",
        description="Print the stale tokens of the project's instruction files.",
        epilog=CHECK_EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    _ = check.add_argument(
        "--deep", action="store_true", help="look up missed symbols in git history"
    )
    _ = check.add_argument(
        "--where",
        metavar="PATH",
        help="print whether PATH, existing or not, is inside this project",
    )
    _ = check.add_argument("paths", nargs="*", metavar="PATH")
    snapshot = verbs.add_parser(
        "snapshot",
        help="store a copy of a file or skill dir before it is rewritten",
        description="Store a copy of a file or skill dir before it is rewritten.",
        epilog=SNAPSHOT_EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    _ = snapshot.add_argument("target", metavar="FILE|SKILL-DIR")
    _ = snapshot.add_argument(
        "--drops",
        metavar="FILE",
        help="the drop rows to keep beside the entry; - reads them from stdin",
    )
    preserve = verbs.add_parser(
        "preserve",
        help="fail a rewrite that lost an identifier or a rule of its snapshot",
        description="Fail a rewrite that lost an identifier or a rule of its snapshot.",
        epilog=PRESERVE_EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    _ = preserve.add_argument("target", metavar="FILE|SKILL-DIR")
    _ = preserve.add_argument(
        "--against",
        metavar="ENTRY",
        help="compare with this snapshot entry, not the target's newest",
    )
    _ = preserve.add_argument(
        "--asked",
        action="store_true",
        help="the user asked for this rewrite: the entry's drop rows count",
    )
    _ = preserve.add_argument(
        "--state-lines",
        type=_line_numbers,
        metavar="N,…",
        help="snapshot lines that are state, refreshed: their identifiers are stale",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    """Run the command line; return the exit code."""
    parser = build_parser()
    args = parser.parse_args(argv, namespace=_Args())
    if args.where is not None and (args.deep or args.paths):
        parser.error("check --where takes neither --deep nor a PATH")
    try:
        verbs = {"snapshot": _snapshot, "preserve": _preserve}
        return verbs.get(args.verb, _check)(args)
    except (subprocess.TimeoutExpired, OSError) as error:
        print(f"git failed: {error}")
        return 2


if __name__ == "__main__":
    sys.exit(main())
