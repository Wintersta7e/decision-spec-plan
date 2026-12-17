# SPDX-License-Identifier: MIT
"""The staleness check: what it reads, what it counts, and the programs it may run."""

import ast
import hashlib
import io
import itertools
import os
import re
import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any, cast

import pytest

import upkeep_check
import upkeep_support
from upkeep_testkit import env, isolate, repo, worktree

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
KEYS = (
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
DIRTY = 1
USAGE = 2
_COMMIT = ["-c", "user.name=t", "-c", "user.email=t@example.net"]
TOKENS_TEXT = """\
Prose alpha.py and `beta.py`, then ``a `tick` b`` and ` gamma.py `.
An unpaired ` tick stays prose.
```bash
make build \\
  --fast
# a comment

```
```console
$ npm run dev
```
```python
import delta
```
~~~
cat epsilon.txt
~~~
``` `not a fence` ```
"""


@pytest.fixture
def home(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """An isolated HOME and git config under tmp_path."""
    return isolate(monkeypatch, tmp_path)


@pytest.fixture
def root(home: Path, tmp_path: Path) -> Path:
    """A fresh repository on branch main under tmp_path."""
    _ = home
    return repo(tmp_path / "p")


def write(root: Path, files: dict[str, str]) -> None:
    """Write each file under root, its directories created."""
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        _ = path.write_text(text, encoding="utf-8")


def write_commit(root: Path, files: dict[str, str]) -> None:
    """Write files under root and commit exactly those names."""
    write(root, files)
    git(root, "add", "--", *files)
    git(root, *_COMMIT, "commit", "-q", "--no-verify", "-m", "step")


def git(root: Path, *args: str) -> None:
    """Run git in root (fixture building); fail the test on an error exit."""
    exe = shutil.which("git") or "git"
    _ = subprocess.run([exe, "-C", str(root), *args], check=True, capture_output=True)


def run(
    root: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    *argv: str,
) -> tuple[int, list[str]]:
    """Run the script's main in root; return its exit code and stdout lines."""
    monkeypatch.chdir(root)
    rc = upkeep_check.main(list(argv))
    return rc, capsys.readouterr().out.splitlines()


def counts(line: str) -> dict[str, int]:
    """Read the count line into a mapping, keys in their printed order."""
    pairs = [field.split("=", 1) for field in line.split()]
    return {key: int(value) for key, value in pairs}


def test_count_line_only_on_clean_fixture(
    root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """AC-P15-5-3: prose and a live path print the count line alone, exit 0."""
    write_commit(
        root,
        {
            "alpha.py": "x = 1\n",
            "CLAUDE.md": "# Project\n\nPlain prose here.\n\nRun `alpha.py` to start.\n",
        },
    )
    rc, out = run(root, monkeypatch, capsys, "check", str(root))
    assert rc == 0
    assert len(out) == 1
    found = counts(out[0])
    assert tuple(found) == KEYS
    assert found["files"] == 1
    assert found["chars"] == len((root / "CLAUDE.md").read_text(encoding="utf-8"))
    assert found["stale"] == 0
    assert found["checked"] > 0


def test_no_instruction_file_is_files_zero(
    root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """AC-P15-5-3: a project with no instruction file costs one line and exits 0."""
    rc, out = run(root, monkeypatch, capsys, "check")
    assert rc == 0
    assert out == [" ".join(f"{key}=0" for key in KEYS)]


def test_budget_counts_characters(
    root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """AC-P15-5-4: characters, not bytes; rules files count, skill files do not."""
    budget = upkeep_check.BUDGET_CHARS
    write(root, {"CLAUDE.md": "é" * budget})
    rc, out = run(root, monkeypatch, capsys, "check")
    assert rc == 0
    assert counts(out[-1])["chars"] == budget
    write(root, {"CLAUDE.md": "é" * (budget + 1)})
    rc, out = run(root, monkeypatch, capsys, "check")
    assert rc == DIRTY
    over = f"{budget + 1} characters > {budget}"
    assert out[0] == f"CLAUDE.md:1: over-budget budget `CLAUDE.md` — {over}"
    write(
        root,
        {
            "CLAUDE.md": "short\n",
            ".claude/rules/x.md": "a" * (budget + 1),
            ".claude/skills/x/SKILL.md": "b" * (budget + 1),
        },
    )
    rc, out = run(root, monkeypatch, capsys, "check")
    assert rc == DIRTY
    assert out[:-1] == [
        f".claude/rules/x.md:1: over-budget budget `.claude/rules/x.md` — {over}"
    ]
    assert counts(out[-1])["chars"] == budget + 1
    assert counts(out[-1])["files"] == len(["CLAUDE.md", "x.md", "SKILL.md"])


def test_budget_constant_defined_once() -> None:
    """AC-P15-5-4: one owner of the budget figure among the plugin's scripts."""
    definition = re.compile(r"^\s*BUDGET_CHARS\b[^=\n]*=(?!=)", re.MULTILINE)
    found = sum(
        len(definition.findall(script.read_text(encoding="utf-8")))
        for script in SCRIPTS.glob("*.py")
    )
    print(f"BUDGET_CHARS definitions={found}")  # noqa: T201
    assert found > 0
    assert found == 1


def test_state_lines(
    root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Each state cue fires once on its line; a date alone does not."""
    lines = [
        "NOW: wiring the parser",
        "- Next: the store",
        "Then: the docs",
        "**Status:** green",
        "Phase: two",
        "Open for review: the schema",
        "The migration is not yet done.",
        "Two questions unanswered.",
        "Export in progress.",
        "The WIP branch.",
        "A draft is unsaved.",
        "The review is pending.",
        "Released 2026-01-02.",
        "A wipe of the cache.",
    ]
    write(root, {"CLAUDE.md": "\n".join(lines) + "\n"})
    rc, out = run(root, monkeypatch, capsys, "check")
    assert rc == 0
    cues = [
        "NOW:",
        "Next:",
        "Then:",
        "Status:",
        "Phase:",
        "Open for …:",
        "not yet",
        "unanswered",
        "in progress",
        "WIP",
        "unsaved",
        "is pending",
    ]
    assert out[:-1] == [
        f"CLAUDE.md:{n}: state line `{cue}` — {lines[n - 1].strip()}"
        for n, cue in enumerate(cues, 1)
    ]
    assert counts(out[-1])["state"] == len(cues)


def test_default_set(
    root: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    """The default set: four top-level names, nested files, rules and skill dirs."""
    status = "Status: here\n"
    write(tmp_path, {"CLAUDE.md": status})
    write_commit(
        root,
        {
            ".gitignore": "CLAUDE.local.md\nignored/\n",
            "CLAUDE.md": status,
            "sub/CLAUDE.md": status,
            "sub/deep/AGENTS.md": status,
        },
    )
    write(
        root,
        {
            ".claude/CLAUDE.md": status,
            "AGENTS.md": status,
            "CLAUDE.local.md": status,
            "ignored/CLAUDE.md": status,
            "other/README.md": status,
            ".claude/rules/a.md": status,
            ".claude/rules/deep/b.md": status,
            ".claude/skills/x/SKILL.md": status,
            ".claude/skills/x/ref/more.md": status,
            ".claude/skills/x/notes.txt": status,
        },
    )
    rc, out = run(root, monkeypatch, capsys, "check")
    assert rc == 0
    assert [line.split(":", 1)[0] for line in out[:-1]] == [
        "CLAUDE.md",
        ".claude/CLAUDE.md",
        "AGENTS.md",
        "CLAUDE.local.md",
        "sub/CLAUDE.md",
        "sub/deep/AGENTS.md",
        ".claude/skills/x/SKILL.md",
        ".claude/skills/x/ref/more.md",
    ]
    assert counts(out[-1])["files"] == len(out) - 1 + len(["a.md", "b.md"])
    rc, out = run(root, monkeypatch, capsys, "check", "AGENTS.md")
    assert rc == 0
    assert out[0].startswith("AGENTS.md:1: state line")
    assert counts(out[-1])["files"] == 1
    rc, out = run(root, monkeypatch, capsys, "check", ".claude/skills/x")
    assert rc == 0
    assert counts(out[-1])["files"] == len(["SKILL.md", "more.md"])


def test_absent_and_unreadable_files_exit_2(
    root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A dangling link reads as absent, broken UTF-8 as unreadable; both exit 2."""
    (root / "CLAUDE.md").symlink_to(root / "nowhere.md")
    _ = (root / "AGENTS.md").write_bytes(b"\xff\xfe broken\n")
    rc, out = run(root, monkeypatch, capsys, "check")
    assert rc == USAGE
    assert out[0] == "CLAUDE.md: absent"
    assert out[1].startswith("AGENTS.md: unreadable: ")
    assert out[-1].startswith("checked=")


def test_tokens_from_spans_and_shell_fences() -> None:
    """Only code spans and shell-fenced lines are tokens; prose never is."""
    found = [(t.line, t.text, t.kind) for t in upkeep_check.tokens(TOKENS_TEXT)]
    assert found == [
        (1, "beta.py", "span"),
        (1, "a `tick` b", "span"),
        (1, "gamma.py", "span"),
        (4, "make build --fast", "shell"),
        (10, "npm run dev", "shell"),
        (16, "cat epsilon.txt", "shell"),
        (18, "`not a fence`", "span"),
    ]


def test_git_allowlist_refuses_writes(tmp_path: Path) -> None:
    """Git runs only its read verbs: a write verb raises before any process starts."""
    for args in (("commit", "-m", "x"), ("worktree", "add", "x"), ()):
        with pytest.raises(ValueError, match="read-only"):
            _ = upkeep_check.git_read(tmp_path, *args)


def test_git_failure_exits_2_without_a_count_line(
    root: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A git timeout is never read as "no repository": exit 2, no claimed count."""

    def slow(cwd: Path, *args: str) -> tuple[int, str]:
        raise subprocess.TimeoutExpired(["git", str(cwd), *args], 60)

    monkeypatch.setattr(upkeep_support, "git", slow)
    rc, out = run(root, monkeypatch, capsys, "check")
    assert rc == USAGE
    assert len(out) == 1
    assert out[0].startswith("git failed: ")


def test_where_inside_outside(
    root: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    """AC-P15-5-14: a path not written yet is judged; a link out or a clone is out."""
    target = ".claude/skills/new/SKILL.md"
    assert run(root, monkeypatch, capsys, "check", "--where", target) == (0, ["inside"])
    outside = tmp_path / "outside"
    outside.mkdir()
    (root / ".claude").symlink_to(outside)
    rc, out = run(root, monkeypatch, capsys, "check", "--where", target)
    assert rc == DIRTY
    assert out == [f"outside {outside.resolve() / 'skills/new/SKILL.md'}"]
    clone = repo(root / "sub")
    rc, out = run(root, monkeypatch, capsys, "check", "--where", "sub/CLAUDE.md")
    assert rc == DIRTY
    assert out == [f"outside {clone.resolve() / 'CLAUDE.md'}"]
    for extra in (["--deep"], ["CLAUDE.md"]):
        with pytest.raises(SystemExit) as stop:
            _ = run(root, monkeypatch, capsys, "check", "--where", target, *extra)
        assert stop.value.code == USAGE


def test_check_symlink_outside_is_info(
    root: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    """A file reached through a link out is scanned, with an info line first."""
    write(tmp_path, {"outside/CLAUDE.md": "Status: green\n"})
    (root / "CLAUDE.md").symlink_to(tmp_path / "outside" / "CLAUDE.md")
    rc, out = run(root, monkeypatch, capsys, "check")
    assert rc == 0
    resolved = (tmp_path / "outside" / "CLAUDE.md").resolve()
    assert out[:-1] == [
        f"CLAUDE.md:0: info outside-root `CLAUDE.md` — {resolved}",
        "CLAUDE.md:1: state line `Status:` — Status: green",
    ]
    assert counts(out[-1])["info"] == 1
    clone = repo(root / "sub")
    write(clone, {"CLAUDE.md": "plain\n"})
    rc, out = run(root, monkeypatch, capsys, "check", "sub/CLAUDE.md")
    assert rc == 0
    assert " info outside-root " in out[0]


def test_check_path_outside_repo_exits_2(
    root: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    """A PATH under no worktree of the project is a usage error, not a scan."""
    write(tmp_path, {"elsewhere.md": "Status: green\n"})
    elsewhere = str(tmp_path / "elsewhere.md")
    rc, out = run(root, monkeypatch, capsys, "check", elsewhere)
    assert rc == USAGE
    assert out == [f"{elsewhere}: outside every worktree"]


def head(root: Path) -> str:
    """The full sha of root's HEAD commit."""
    exe = shutil.which("git") or "git"
    done = subprocess.run(
        [exe, "-C", str(root), "rev-parse", "HEAD"],
        check=True,
        capture_output=True,
        text=True,
    )
    return done.stdout.strip()


def history(root: Path) -> str:
    """Commit src/old.py and gone.txt, then rename one and delete the other.

    Also leaves feature.txt on a branch `side` only; returns the deleting commit.
    """
    write_commit(root, {"src/old.py": "a\nb\nc\n", "gone.txt": "x\n"})
    git(root, "checkout", "-q", "-b", "side")
    write_commit(root, {"feature.txt": "f\n"})
    git(root, "checkout", "-q", "main")
    git(root, "mv", "src/old.py", "src/new.py")
    git(root, "rm", "-q", "gone.txt")
    git(root, *_COMMIT, "commit", "-q", "--no-verify", "-m", "move")
    return head(root)


STALE_DOC = """\
# Notes
Edit `src/old.py` first.
Read `gone.txt`.
Fixed in `deadbe7`.
See `src/new.py:99`.
Run `git status` and `<file>` and `/usr/share/x`.
Docs at `https://example.net/a`, version `1.2.3`, `$HOME/x`, `*.nothing`.
The file `src/old.py` was removed.
Branch file `feature.txt`.
Planned `src/never.py`.
Live `src/new.py:2` and `src/*.py`.
"""


def test_paths_git_saw_die(
    root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """AC-P15-5-1, AC-P15-5-2, AC-P15-5-5: stale only where git shows a death."""
    sha = history(root)
    write(root, {"CLAUDE.md": STALE_DOC})
    rc, out = run(root, monkeypatch, capsys, "check")
    assert rc == DIRTY
    assert out[:-1] == [
        "CLAUDE.md:2: stale path `src/old.py` — renamed to src/new.py",
        f"CLAUDE.md:3: stale path `gone.txt` — deleted in {sha[:12]}",
        "CLAUDE.md:4: stale sha `deadbe7`",
        "CLAUDE.md:5: stale pointer `src/new.py:99` — 3 lines",
        "CLAUDE.md:8: info path `src/old.py` — negated",
        "CLAUDE.md:9: info path `feature.txt` — on branch side",
        "CLAUDE.md:10: info path `src/never.py` — never tracked",
    ]
    found = counts(out[-1])
    assert found["checked"] > 0
    assert (found["stale"], found["info"], found["unchecked"]) == (4, 3, 0)


IGNORE_TEXT = "# mine\n\nCLAUDE.md\tgone.txt\nCLAUDE.md\tnope.md\n"


def test_ignore_sidecar(
    root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A sidecar entry suppresses; a dead entry is info; an inline marker is not."""
    _ = history(root)
    write(
        root,
        {
            "CLAUDE.md": "Read `gone.txt`.\nEdit `src/old.py` <!-- upkeep-ignore -->\n",
            upkeep_check.IGNORE_FILE: IGNORE_TEXT,
        },
    )
    rc, out = run(root, monkeypatch, capsys, "check")
    assert rc == DIRTY
    assert out[:-1] == [
        "CLAUDE.md:2: stale path `src/old.py` — renamed to src/new.py",
        f"{upkeep_check.IGNORE_FILE}:4: info unused-suppression `nope.md` — CLAUDE.md",
    ]
    assert counts(out[-1])["suppressed"] == 1
    (root / upkeep_check.IGNORE_FILE).unlink()
    (root / upkeep_check.IGNORE_FILE).mkdir()
    rc, out = run(root, monkeypatch, capsys, "check")
    assert rc == USAGE
    assert out[0].startswith(".claude/project-upkeep.ignore: unreadable: ")


def test_outside_git_is_unchecked(
    home: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    """Outside a repository a missing path or a sha is unchecked, never stale."""
    _ = home
    plain = tmp_path / "plain"
    write(plain, {"CLAUDE.md": "Edit `src/gone.py` and `deadbe7`; `here.md`.\n"})
    write(plain, {"here.md": "x\n"})
    rc, out = run(plain, monkeypatch, capsys, "check")
    assert rc == 0
    found = counts(out[-1])
    assert (found["unchecked"], found["checked"], found["stale"]) == (2, 1, 0)


COMMANDS_DOC = """\
# Build
```bash
make build
make check && make lint
make -C sub x
npm run build --workspace packages/web
cd packages/web && npm run dev
python3 tool.py --slow
python3 tool.py --fast --help
```
Code in `lib/a.py`, `lib/b.py` and `lib/c.py`.
"""


def test_make_npm_flag_and_unnamed(
    root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """AC-P15-5-1: make targets, npm scripts and flags read statically, never run."""
    lib = {f"lib/{name}": "x = 1\n" for name in ("a.py", "b.py", "c.py", "d.py")}
    write_commit(
        root,
        {
            "Makefile": ".PHONY: lint\ncheck:\n\techo ok\n",
            "sub/Makefile": "x:\n\ttrue\n",
            "packages/web/package.json": '{"scripts": {"dev": "vite"}}\n',
            "tool.py": 'FLAGS = ["--fast"]\n',
            "lib/__init__.py": "",
            **lib,
        },
    )
    write(root, {"CLAUDE.md": COMMANDS_DOC})
    rc, out = run(root, monkeypatch, capsys, "check")
    assert rc == DIRTY
    assert out[:-1] == [
        "CLAUDE.md:3: stale make `build` — Makefile",
        "CLAUDE.md:6: stale npm `build` — packages/web/package.json",
        "CLAUDE.md:8: stale flag `--slow` — tool.py",
        "CLAUDE.md:11: unnamed dir `lib/` — lib/d.py",
    ]
    found = counts(out[-1])
    assert (found["stale"], found["unnamed"], found["unchecked"]) == (3, 1, 0)


def test_unjudgeable_commands_are_unchecked(
    root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A Makefile the parser cannot follow, or a workspace by name, is unchecked."""
    write_commit(
        root,
        {
            "gen/Makefile": "include $(CONF)\nall:\n",
            "pat/Makefile": "%.o: %.c\n\tcc $<\n",
            "package.json": '{"scripts": {"dev": "vite"}}\n',
        },
    )
    doc = "```sh\nmake -C gen nope\nmake -C pat nope\nnpm run nope -w web\n```\n"
    write(root, {"CLAUDE.md": doc})
    rc, out = run(root, monkeypatch, capsys, "check")
    assert rc == 0
    assert counts(out[-1])["unchecked"] == len(["gen", "pat", "web"])


def test_sidecar_reads_only_scanned_files(
    root: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    """A sidecar entry for a file the run does not scan is reported, never read."""
    write(tmp_path, {"outside.md": "secret-token\n"})
    os.mkfifo(root / "pipe.md")
    write(
        root,
        {
            "CLAUDE.md": "plain\n",
            upkeep_check.IGNORE_FILE: (
                "../outside.md\tsecret-token\npipe.md\tx\nCLAUDE.md\tplain\n"
            ),
        },
    )
    rc, out = run(root, monkeypatch, capsys, "check")
    assert rc == 0
    invalid = "info invalid-suppression"
    assert out[:-1] == [
        f"{upkeep_check.IGNORE_FILE}:1: {invalid} `secret-token` — ../outside.md",
        f"{upkeep_check.IGNORE_FILE}:2: {invalid} `x` — pipe.md",
    ]


def test_reads_only_regular_files(
    root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A FIFO or a device in the scan set is unreadable at once, never a hang."""
    os.mkfifo(root / "CLAUDE.md")
    (root / "AGENTS.md").symlink_to("/dev/zero")
    rc, out = run(root, monkeypatch, capsys, "check")
    assert rc == USAGE
    assert out[0] == "CLAUDE.md: unreadable: not a regular file"
    assert "AGENTS.md: unreadable: not a regular file" in out


def test_tokens_outside_the_project_are_outside(
    root: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    """A token resolving outside is info `outside` whether or not it exists."""
    write(tmp_path, {"secret": "s\n", "dir/Makefile": "x:\n", "pkg/package.json": "{}"})
    (root / "link.md").symlink_to(tmp_path / "secret")
    doc = (
        "`../secret`, `../../secret`, `../nothing/x.py`, `link.md:9`.\n"
        "```sh\nmake -C ../dir y\nnpm run y --prefix ../pkg\n```\n"
    )
    write(root, {"CLAUDE.md": doc})
    rc, out = run(root, monkeypatch, capsys, "check")
    assert rc == 0
    assert out[:-1] == [
        "CLAUDE.md:1: info outside `../secret`",
        "CLAUDE.md:1: info outside `../../secret`",
        "CLAUDE.md:1: info outside `../nothing/x.py`",
        "CLAUDE.md:1: info outside `link.md:9`",
        "CLAUDE.md:3: info outside `../dir`",
        "CLAUDE.md:4: info outside `../pkg`",
    ]
    assert counts(out[-1])["unchecked"] == len(["y", "y"])


READ_LIMIT = 2000
INCLUDE_CAP = 32
ReadFn = Callable[[Path], tuple[str | None, str]]


def record_reads(monkeypatch: pytest.MonkeyPatch) -> list[Path]:
    """Record each path the script's one reader opens; past READ_LIMIT it reads none."""
    reads: list[Path] = []
    real = cast("ReadFn", vars(upkeep_check)["_read"])

    def recording(path: Path) -> tuple[str | None, str]:
        reads.append(path)
        return real(path) if len(reads) <= READ_LIMIT else (None, "absent")

    monkeypatch.setattr(upkeep_check, "_read", recording)
    return reads


def test_only_the_contained_reader_reads_named_files() -> None:
    """A file a document or the sidecar names is read only through `_read_inside`.

    Only the files the user names take the bare reader: the scan set, `--drops`,
    and a `snapshot`/`preserve` target with its store entry (`_unit_texts`).
    """
    tree = ast.parse((SCRIPTS / "upkeep_check.py").read_text(encoding="utf-8"))
    callers = {
        function.name
        for function in ast.walk(tree)
        if isinstance(function, ast.FunctionDef)
        for call in ast.walk(function)
        if isinstance(call, ast.Call)
        and isinstance(call.func, ast.Name)
        and call.func.id == "_read"
    }
    assert callers == {"_read_inside", "_scan_file", "_drops_text", "_unit_texts"}


def test_make_include_outside_is_not_read(
    root: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    """`include ../outside.mk` is never opened; a target it might hold is unchecked."""
    write(tmp_path, {"outside.mk": "y:\n"})
    write_commit(root, {"Makefile": "include ../outside.mk\nall:\n"})
    write(root, {"CLAUDE.md": "```sh\nmake y\n```\n"})
    reads = record_reads(monkeypatch)
    rc, out = run(root, monkeypatch, capsys, "check")
    assert rc == 0
    assert all(path.name != "outside.mk" for path in reads)
    assert out[:-1] == []
    assert counts(out[-1])["unchecked"] == 1


def test_self_including_makefile_is_read_once(
    root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A Makefile that includes itself terminates after one read and still judges."""
    write_commit(root, {"Makefile": "include Makefile\nall:\n"})
    write(root, {"CLAUDE.md": "```sh\nmake all\nmake nope\n```\n"})
    reads = record_reads(monkeypatch)
    rc, out = run(root, monkeypatch, capsys, "check")
    assert rc == DIRTY
    assert out[:-1] == ["CLAUDE.md:3: stale make `nope` — Makefile"]
    assert [path.name for path in reads].count("Makefile") == 1


def test_make_includes_stop_at_the_cap(
    root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """50 include names at 3 levels read at most 32 files; the target is unchecked."""
    files: dict[str, str] = {}
    levels = ("a", "b", "c", "")
    for level, below in itertools.pairwise(levels):
        names = " ".join(f"{below}{n}.mk" for n in range(50))
        head = f"include {names}\n" if below else ""
        files |= {f"{level}{n}.mk": f"{head}{level}{n}:\n" for n in range(50)}
    files["Makefile"] = "include " + " ".join(f"a{n}.mk" for n in range(50)) + "\n"
    write_commit(root, files)
    write(root, {"CLAUDE.md": "```sh\nmake a0\n```\n"})
    reads = record_reads(monkeypatch)
    rc, out = run(root, monkeypatch, capsys, "check")
    included = [path for path in reads if path.suffix == ".mk"]
    print(f"included reads: {len(included)}")  # noqa: T201
    assert 0 < len(included) <= INCLUDE_CAP
    assert rc == 0
    assert out[:-1] == []
    assert counts(out[-1])["unchecked"] == 1


def fifty_symbols() -> list[str]:
    """50 code-shaped symbols, every shape: snake, Camel, `::` and a trailing `()`."""
    shapes = ("helper_{:02}", "helperNo{:02}", "mod{:02}::item", "run{:02}()")
    return [shapes[n % len(shapes)].format(n) for n in range(50)]


def git_argvs(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    """Record the argv of every process the script starts; each one still runs."""
    argvs: list[list[str]] = []
    real = subprocess.Popen

    class Recording(real[str]):
        """A Popen that notes its argv first."""

        def __init__(
            self,
            args: list[str],
            **options: Any,  # noqa: ANN401  # pyright: ignore[reportAny, reportExplicitAny]
        ) -> None:
            argvs.append(list(args))
            super().__init__(args, **options)  # pyright: ignore[reportAny]

    monkeypatch.setattr(subprocess, "Popen", Recording)
    return argvs


def test_symbols_are_grepped_once(
    root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """AC-P15-5-7: 50 symbols cost one `git grep`; `git log -S` only under --deep."""
    symbols = fifty_symbols()
    live = "\n".join(s.removesuffix("()") for s in symbols[:10])
    write_commit(root, {"src/live.txt": f"{live}\n"})
    write(root, {"CLAUDE.md": "".join(f"Call `{s}`.\n" for s in symbols)})
    argvs = git_argvs(monkeypatch)
    rc, out = run(root, monkeypatch, capsys, "check")
    greps = [argv for argv in argvs if argv[3:4] == ["grep"]]
    digs = [argv for argv in argvs if any(a.startswith("-S") for a in argv)]
    shallow = f"check: {len(greps)} grep, {len(digs)} log -S"
    assert (rc, len(greps), len(digs)) == (0, 1, 0)
    assert counts(out[-1])["unchecked"] == len(symbols) - len(symbols[:10])
    argvs.clear()
    rc, out = run(root, monkeypatch, capsys, "check", "--deep")
    greps = [argv for argv in argvs if argv[3:4] == ["grep"]]
    digs = [argv for argv in argvs if any(a.startswith("-S") for a in argv)]
    print(f"{shallow}; --deep: {len(greps)} grep, {len(digs)} log -S")  # noqa: T201
    assert (rc, len(greps)) == (0, 1)
    assert sorted(a for argv in digs for a in argv if a.startswith("-S")) == sorted(
        f"-S{s.removesuffix('()')}" for s in symbols[10:]
    )
    assert out[:-1] == []
    assert counts(out[-1])["unchecked"] == 0


def test_deep_finds_a_removed_symbol(
    root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """AC-P15-5-1/5-2: a removed symbol is stale with its commit, a live prefix not."""
    write_commit(root, {"src/a.py": "def old_helper():\n    pass\nfoo_bar = 1\n"})
    write_commit(root, {"src/a.py": "foo_bar = 1\n"})
    removed = head(root)
    doc = "Call `old_helper()`, `foo_ba` and `never_was_here`.\n"
    write_commit(root, {"CLAUDE.md": doc})
    rc, out = run(root, monkeypatch, capsys, "check")
    assert (rc, out[:-1]) == (0, [])
    assert counts(out[-1])["unchecked"] == len(["old_helper()", "never_was_here"])
    rc, out = run(root, monkeypatch, capsys, "check", "--deep")
    assert rc == DIRTY
    assert out[:-1] == [
        f"CLAUDE.md:1: stale symbol `old_helper()` — removed in {removed[:12]}"
    ]
    assert counts(out[-1])["unchecked"] == 0


def test_symbols_git_cannot_answer_are_unchecked(
    root: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    """Outside git, or when a matching line is no UTF-8, a symbol is unchecked."""
    plain = tmp_path / "plain"
    write(plain, {"CLAUDE.md": "Call `old_helper()`.\n"})
    rc, out = run(plain, monkeypatch, capsys, "check", "--deep")
    assert (rc, counts(out[-1])["unchecked"]) == (0, 1)
    _ = (root / "latin.txt").write_bytes(b"old_helper \xe9\n")
    write(root, {"CLAUDE.md": "Call `old_helper()`.\n"})
    rc, out = run(root, monkeypatch, capsys, "check", "--deep")
    assert (rc, out[:-1], counts(out[-1])["unchecked"]) == (0, [], 1)


ROWS = "stale\talpha.py\t\nuser\t--fast\tkeep it short, the user said\n"
ROWS_TEXT = "Run `alpha.py` with `--fast`.\n"
STAMP = "20260101T000000Z"
DROPS_STDIN = ("CLAUDE.md", "--drops", "-")


def snapshots(root: Path) -> Path:
    """The snapshot store of root's project."""
    return upkeep_support.store_dir(root) / "snapshots"


def stored(root: Path) -> list[str]:
    """Every path under the store's snapshots dir, relative to it, sorted."""
    top = snapshots(root)
    return sorted(p.relative_to(top).as_posix() for p in top.rglob("*"))


def porcelain(root: Path) -> str:
    """`git status --porcelain` of root, verbatim."""
    exe = shutil.which("git") or "git"
    done = subprocess.run(
        [exe, "-C", str(root), "status", "--porcelain", "--ignored"],
        check=True,
        capture_output=True,
        text=True,
    )
    return done.stdout


def wt8(root: Path) -> str:
    """The 8-hex hash of a worktree root, as entry names carry it."""
    return hashlib.sha256(str(root.resolve()).encode()).hexdigest()[:8]


def test_snapshot_stores_a_file_outside_git_status(
    root: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    """AC-P15-5-8: the entry lands in the home store, drops beside it, status still."""
    write_commit(root, {"CLAUDE.md": ROWS_TEXT})
    write(tmp_path, {"d.tsv": ROWS})
    before = porcelain(root)
    rc, out = run(
        root, monkeypatch, capsys, "snapshot", "CLAUDE.md", "--drops", "../d.tsv"
    )
    assert rc == 0
    home = Path.home() / ".claude" / "project-upkeep"
    top = home / upkeep_support.project_key(root) / "snapshots"
    entry = top / f"CLAUDE.md.{wt8(root)}.{out[0].rsplit('.', 1)[1]}"
    assert out == [f"snapshot={entry}", f"target={root.resolve() / 'CLAUDE.md'}"]
    assert re.fullmatch(r"\d{8}T\d{6}Z", entry.name.rsplit(".", 1)[1])
    assert entry.read_text(encoding="utf-8") == ROWS_TEXT
    assert Path(f"{entry}.drops").read_bytes() == ROWS.encode()
    assert porcelain(root) == before


def test_snapshot_copies_a_skill_dir_as_a_tree(
    root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A skill directory is one entry: a copy of the whole tree."""
    skill = {".claude/skills/x/SKILL.md": "s\n", ".claude/skills/x/ref/r.md": "r\n"}
    write_commit(root, skill)
    rc, out = run(root, monkeypatch, capsys, "snapshot", ".claude/skills/x")
    assert rc == 0
    entry = Path(out[0].removeprefix("snapshot="))
    assert entry.parent == snapshots(root) / ".claude/skills"
    assert entry.name.startswith(f"x.{wt8(root)}.")
    assert (entry / "SKILL.md").read_text(encoding="utf-8") == "s\n"
    assert (entry / "ref/r.md").read_text(encoding="utf-8") == "r\n"


def test_snapshot_reads_drops_from_stdin(
    root: Path,
    home: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """`--drops -` stores the piped rows byte for byte, in-process and as a process."""
    write_commit(root, {"CLAUDE.md": ROWS_TEXT})
    monkeypatch.setattr(sys, "stdin", io.StringIO(ROWS))
    rc, out = run(root, monkeypatch, capsys, "snapshot", "CLAUDE.md", "--drops", "-")
    assert rc == 0
    entry = out[0].removeprefix("snapshot=")
    assert Path(f"{entry}.drops").read_bytes() == ROWS.encode()
    done = subprocess.run(
        [sys.executable, str(SCRIPTS / "upkeep_check.py"), "snapshot", *DROPS_STDIN],
        input=ROWS,
        capture_output=True,
        text=True,
        cwd=root,
        env=env(home, home.parent),
        check=False,
    )
    assert done.returncode == 0, done.stdout
    entry = done.stdout.splitlines()[0].removeprefix("snapshot=")
    assert Path(f"{entry}.drops").read_bytes() == ROWS.encode()


@pytest.mark.parametrize(
    ("rows", "why"),
    [
        ("stale\talpha.py\n", "line 1: 2 fields, 3 wanted"),
        ("stale\talpha.py\t\ngone\tx\ty\n", "line 2: unknown reason gone"),
        ("stale\talpha.py\twhy\n", "line 1: a stale row takes no detail"),
        ("moved\talpha.py\t\n", "line 1: a moved row needs a detail"),
        ("user\t\twords\n", "line 1: no item"),
    ],
)
def test_malformed_drops_store_nothing(
    root: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    rows: str,
    why: str,
) -> None:
    """A malformed `--drops`, piped or a file, exits 2 before anything is stored."""
    write_commit(root, {"CLAUDE.md": "x\n"})
    write(root, {"d.tsv": rows})
    rc, out = run(
        root, monkeypatch, capsys, "snapshot", "CLAUDE.md", "--drops", "d.tsv"
    )
    assert (rc, out) == (USAGE, [f"drops-malformed {why}"])
    monkeypatch.setattr(sys, "stdin", io.StringIO(rows))
    rc, out = run(root, monkeypatch, capsys, "snapshot", "CLAUDE.md", "--drops", "-")
    assert (rc, out) == (USAGE, [f"drops-malformed {why}"])
    assert stored(root) == []


ITEM_FIX = (
    "item is not an identifier of CLAUDE.md — name the span as check prints it, or L<n>"
)


@pytest.mark.parametrize(
    ("rows", "why"),
    [
        (
            "stale\tTo rebuild the index, run `scripts/reindex.sh`.\t\n",
            f"line 1: {ITEM_FIX}",
        ),
        (
            "stale\tscripts/reindex.sh\t\nuser\tnot_here()\tthe words\n",
            f"line 2: {ITEM_FIX}",
        ),
        ("stale\tL4\t\n", f"line 1: {ITEM_FIX}"),
        ("user\tL0\tthe words\n", f"line 1: {ITEM_FIX}"),
        ("moved\tdescription\t.claude/rules/x.md\n", f"line 1: {ITEM_FIX}"),
    ],
)
def test_snapshot_refuses_an_item_the_target_does_not_name(
    root: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    rows: str,
    why: str,
) -> None:
    """An item is an identifier of the target or `L<n>` of its lines; else exit 2."""
    text = "# Notes\n\nTo rebuild the index, run `scripts/reindex.sh`.\n"
    write_commit(root, {"CLAUDE.md": text})
    monkeypatch.setattr(sys, "stdin", io.StringIO(rows))
    rc, out = run(root, monkeypatch, capsys, "snapshot", *DROPS_STDIN)
    assert (rc, out) == (USAGE, [f"drops-malformed {why}"])
    assert stored(root) == []


def test_snapshot_takes_the_items_preserve_reads(
    root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A span with or without backticks, `L<n>`, a skill's frontmatter key all store."""
    skill = ".claude/skills/x"
    write_commit(
        root,
        {
            f"{skill}/SKILL.md": "---\nname: x\ndescription: d\n---\nRun `a.sh`.\n",
            f"{skill}/ref/r.md": "Never call `b()`.\n",
        },
    )
    rows = (
        "stale\t`a.sh`\t\nmoved\tb()\t.claude/rules/r.md\n"
        "user\tdescription\tthe words\nuser\tL5\tthe words\n"
    )
    monkeypatch.setattr(sys, "stdin", io.StringIO(rows))
    rc, out = run(root, monkeypatch, capsys, "snapshot", skill, "--drops", "-")
    assert rc == 0, out
    assert Path(f"{out[0].removeprefix('snapshot=')}.drops").read_text() == rows


def test_snapshot_keeps_the_newest_ten(
    root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """12 snapshots in one second leave the newest 10 entries and their drops."""
    write_commit(root, {"CLAUDE.md": ROWS_TEXT})
    monkeypatch.setattr(upkeep_check, "_stamp", lambda: STAMP)
    for _ in range(12):
        monkeypatch.setattr(sys, "stdin", io.StringIO(ROWS))
        rc, _out = run(
            root, monkeypatch, capsys, "snapshot", "CLAUDE.md", "--drops", "-"
        )
        assert rc == 0
    names = [f"CLAUDE.md.{wt8(root)}.{STAMP}-{n}" for n in range(2, 12)]
    assert stored(root) == sorted(names + [f"{name}.drops" for name in names])


def test_snapshot_refuses_targets_outside(
    root: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    """A link out of the project or a nested clone exits 2 before the store exists."""
    write(tmp_path, {"out/CLAUDE.md": "o\n", "out/skills/x/SKILL.md": "s\n"})
    (root / "CLAUDE.md").symlink_to(tmp_path / "out/CLAUDE.md")
    (root / ".claude").symlink_to(tmp_path / "out", target_is_directory=True)
    nested = repo(root / "sub")
    write(nested, {"CLAUDE.md": "n\n"})
    rc, out = run(root, monkeypatch, capsys, "snapshot", "CLAUDE.md")
    assert (rc, out) == (USAGE, [f"outside-root {tmp_path.resolve()}/out/CLAUDE.md"])
    rc, out = run(root, monkeypatch, capsys, "snapshot", ".claude/skills/x")
    assert (rc, out) == (USAGE, [f"outside-root {tmp_path.resolve()}/out/skills/x"])
    rc, out = run(root, monkeypatch, capsys, "snapshot", "sub/CLAUDE.md")
    assert (rc, out) == (USAGE, [f"outside-root {nested.resolve()}/CLAUDE.md"])
    rc, out = run(root, monkeypatch, capsys, "snapshot", "missing.md")
    assert (rc, out) == (USAGE, ["absent missing.md"])
    assert not snapshots(root).exists()


def test_snapshot_refuses_a_skill_linking_out(
    root: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    """A skill dir holding a link out of the project or a FIFO stores nothing."""
    write(tmp_path, {"secret.md": "s\n"})
    write(
        root, {".claude/skills/x/SKILL.md": "s\n", ".claude/skills/y/SKILL.md": "s\n"}
    )
    (root / ".claude/skills/x/leak.md").symlink_to(tmp_path / "secret.md")
    os.mkfifo(root / ".claude/skills/y/pipe.md")
    for name in ("x", "y"):
        rc, out = run(root, monkeypatch, capsys, "snapshot", f".claude/skills/{name}")
        assert rc == USAGE
        assert out[0].startswith(f"unreadable .claude/skills/{name}: ")
    assert [p for p in stored(root) if Path(p).name.startswith(("x.", "y."))] == []


def test_snapshot_exit_lines(
    root: Path,
    home: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Each refusal prints its one exit line and stores nothing."""
    write(root, {"CLAUDE.md": "x\n", "docs/a.md": "a\n", ".claude/skills/z/S.md": "s"})
    (root / ".claude/skills/z/sub").symlink_to(root / "docs")
    os.mkfifo(root / "pipe.md")
    cases = {
        ("CLAUDE.md", "--drops", "none.tsv"): "absent none.tsv",
        ("CLAUDE.md", "--drops", "pipe.md"): "unreadable pipe.md: not a regular file",
        ("docs",): "unreadable docs: not a file or a skill directory",
        ("pipe.md",): "unreadable pipe.md: not a regular file",
        (".claude/skills/z",): (
            f"unreadable .claude/skills/z: {root.resolve()}/.claude/skills/z/sub:"
            " a linked directory"
        ),
    }
    for argv, line in cases.items():
        rc, out = run(root, monkeypatch, capsys, "snapshot", *argv)
        assert (rc, out) == (USAGE, [line])
    _ = (home / ".claude").write_text("a file where the store's parent goes\n")
    rc, out = run(root, monkeypatch, capsys, "snapshot", "CLAUDE.md")
    assert rc == USAGE
    assert out[0].startswith(f"store-unwritable {home}/.claude/project-upkeep/")


def test_a_target_in_no_listed_worktree_exits_2(
    root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Contained, yet git lists no worktree holding it: one line, nothing stored.

    The worktree list can change between the containment test and the store.
    """

    def inside(_path: Path, _start: Path) -> bool:
        return True

    def no_worktrees(_start: Path) -> list[Path]:
        return []

    write_commit(root, {"CLAUDE.md": "Run `alpha.py`.\n"})
    monkeypatch.setattr(upkeep_check, "_inside", inside)
    monkeypatch.setattr(upkeep_support, "worktrees", no_worktrees)
    line = f"outside-worktree {root.resolve() / 'CLAUDE.md'}"
    for verb in ("snapshot", "preserve"):
        rc, out = run(root, monkeypatch, capsys, verb, "CLAUDE.md")
        assert (rc, out) == (USAGE, [line])
    assert not snapshots(root).exists()


def snapshot(
    root: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    target: str,
) -> str:
    """Snapshot target in root; return the entry path it prints."""
    rc, out = run(root, monkeypatch, capsys, "snapshot", target)
    assert rc == 0, out
    return out[0].removeprefix("snapshot=")


def tally(line: str, entry: str) -> dict[str, int]:
    """Read preserve's last line into its counts; its snapshot= must be entry."""
    head, _, path = line.partition(" snapshot=")
    assert path == entry
    return counts(head)


OLD_DOC = """\
Run `alpha.py` with --fast as R42 says, since 1.2.3.
Edit `src/old.py` first.
Fixed in `abc1234ef56`.
Then `gamma()`.
"""
NEW_DOC = """\
Since 1.2.3, R42 says: run `alpha.py`  --fast.
Edit `src/new.py` first.
Fixed in abc1234.
Then `gamma()`.
"""


def test_preserve_counts_kept_and_lost(
    root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """AC-P15-5-9: a reword keeps every identifier; a dropped span is lost, exit 1."""
    write_commit(root, {"src/old.py": "x\n", "CLAUDE.md": OLD_DOC})
    git(root, "mv", "src/old.py", "src/new.py")
    git(root, *_COMMIT, "commit", "-q", "--no-verify", "-m", "move")
    entry = snapshot(root, monkeypatch, capsys, "CLAUDE.md")
    write(root, {"CLAUDE.md": NEW_DOC})
    rc, out = run(root, monkeypatch, capsys, "preserve", "CLAUDE.md")
    assert (rc, out[:-1]) == (0, [])
    found = tally(out[-1], entry)
    assert (found["identifiers"], found["kept"], found["lost"]) == (7, 7, 0)
    write(root, {"CLAUDE.md": NEW_DOC.replace("`gamma()`", "it")})
    rc, out = run(root, monkeypatch, capsys, "preserve", "CLAUDE.md")
    assert (rc, out[:-1]) == (DIRTY, ["CLAUDE.md:4: lost span `gamma()`"])
    assert tally(out[-1], entry)["lost"] == 1


def test_preserve_keeps_a_command_span_whose_path_git_renamed(
    root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """AC-P15-5-9: a command span whose path became its git-recorded rename is kept.

    Any other change to the span still loses it.
    """
    old = "- Build: `python3 tools/old_name.py --all`.\n"
    write_commit(root, {"tools/old_name.py": "x\n", "CLAUDE.md": old})
    git(root, "mv", "tools/old_name.py", "tools/new_name.py")
    git(root, *_COMMIT, "commit", "-q", "--no-verify", "-m", "move")
    entry = snapshot(root, monkeypatch, capsys, "CLAUDE.md")
    write(root, {"CLAUDE.md": old.replace("old_name", "new_name")})
    rc, out = run(root, monkeypatch, capsys, "preserve", "CLAUDE.md")
    assert (rc, out[:-1]) == (0, [])
    found = tally(out[-1], entry)
    assert (found["identifiers"], found["kept"], found["lost"]) == (1, 1, 0)
    write(root, {"CLAUDE.md": old.replace("old_name", "new_name").replace("all", "x")})
    rc, out = run(root, monkeypatch, capsys, "preserve", "CLAUDE.md")
    lost = "CLAUDE.md:1: lost span `python3 tools/old_name.py --all`"
    assert (rc, out[:-1]) == (DIRTY, [lost])


def test_preserve_names_each_identifier_class(
    root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Every identifier class of a dropped text is lost once, at its first line."""
    old = (
        "See tool.py:12 and `a b` then a1b2c3d, MAX_SIZE, $HOME, --dry-run.\n"
        "Per Msg12 and U5 in v2.0.1, https://example.net/x took 40 ms and 3 tests.\n"
        "Again `a b` and MAX_SIZE.\n"
        "```sh\nmake `x` --keep-going\n```\n"
    )
    write_commit(root, {"CLAUDE.md": old})
    entry = snapshot(root, monkeypatch, capsys, "CLAUDE.md")
    write(root, {"CLAUDE.md": "Nothing left.\n"})
    rc, out = run(root, monkeypatch, capsys, "preserve", "CLAUDE.md")
    assert rc == DIRTY
    assert out[:-1] == [
        "CLAUDE.md:1: lost span `a b`",
        "CLAUDE.md:1: lost pointer `tool.py:12`",
        "CLAUDE.md:1: lost sha `a1b2c3d`",
        "CLAUDE.md:1: lost constant `MAX_SIZE`",
        "CLAUDE.md:1: lost env `$HOME`",
        "CLAUDE.md:1: lost flag `--dry-run`",
        "CLAUDE.md:2: lost ruling `Msg12`",
        "CLAUDE.md:2: lost ruling `U5`",
        "CLAUDE.md:2: lost version `v2.0.1`",
        "CLAUDE.md:2: lost url `https://example.net/x`",
        "CLAUDE.md:2: lost figure `40 ms`",
        "CLAUDE.md:2: lost figure `3 tests`",
        "CLAUDE.md:5: lost flag `--keep-going`",
    ]
    assert tally(out[-1], entry)["identifiers"] == len(out) - 1


def test_preserve_picks_its_entry(
    root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The newest entry by default, --against an older one; refusals exit 2."""
    write_commit(root, {"CLAUDE.md": "Use `old_id`.\n", "AGENTS.md": "a\n"})
    rc, out = run(root, monkeypatch, capsys, "preserve", "CLAUDE.md")
    assert (rc, out) == (USAGE, ["no-snapshot CLAUDE.md"])
    older = snapshot(root, monkeypatch, capsys, "CLAUDE.md")
    write(root, {"CLAUDE.md": "Use `new_id`.\n"})
    newest = snapshot(root, monkeypatch, capsys, "CLAUDE.md")
    other = snapshot(root, monkeypatch, capsys, "AGENTS.md")
    rc, out = run(root, monkeypatch, capsys, "preserve", "CLAUDE.md")
    assert (rc, tally(out[-1], newest)["kept"]) == (0, 1)
    rc, out = run(
        root, monkeypatch, capsys, "preserve", "CLAUDE.md", "--against", older
    )
    assert (rc, out[:-1]) == (DIRTY, ["CLAUDE.md:1: lost span `old_id`"])
    assert tally(out[-1], older)["lost"] == 1
    rc, out = run(
        root, monkeypatch, capsys, "preserve", "CLAUDE.md", "--against", other
    )
    assert (rc, out) == (USAGE, [f"entry-mismatch {other}"])
    missing = f"{older}-9"
    rc, out = run(
        root, monkeypatch, capsys, "preserve", "CLAUDE.md", "--against", missing
    )
    assert (rc, out) == (USAGE, [f"no-snapshot {missing}"])


def test_preserve_reads_a_skill_dir_as_one_unit(
    root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An identifier moved between a skill's files is kept; a renamed skill is lost."""
    skill = ".claude/skills/x"
    head = "---\nname: x\ndescription: does x\n---\n"
    write_commit(root, {f"{skill}/SKILL.md": f"{head}Run `beta.py`.\n"})
    entry = snapshot(root, monkeypatch, capsys, skill)
    write(root, {f"{skill}/SKILL.md": head, f"{skill}/reference.md": "`beta.py`\n"})
    rc, out = run(root, monkeypatch, capsys, "preserve", skill)
    assert (rc, out[:-1]) == (0, [])
    assert tally(out[-1], entry)["kept"] == 1
    write(root, {f"{skill}/SKILL.md": head.replace("name: x", "name: y")})
    rc, out = run(root, monkeypatch, capsys, "preserve", skill)
    assert (rc, out[:-1]) == (DIRTY, [f"{skill}/SKILL.md:2: lost frontmatter `name`"])


def rewrite(
    root: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    texts: tuple[str, str],
    *argv: str,
) -> tuple[int, list[str], str]:
    """Commit the old CLAUDE.md, snapshot it, write the new one, run preserve."""
    old, new = texts
    write_commit(root, {"CLAUDE.md": old})
    entry = snapshot(root, monkeypatch, capsys, "CLAUDE.md")
    write(root, {"CLAUDE.md": new})
    rc, out = run(root, monkeypatch, capsys, "preserve", "CLAUDE.md", *argv)
    return rc, out, entry


@pytest.mark.parametrize(
    "case",
    [
        (
            "- MUST run `make check`\n",
            "- MUST NOT run `make check`\n",
            "CLAUDE.md:1: rule-lost rule `make check` — MUST run `make check`",
        ),
        (
            "never push\n",
            "always push\n",
            "CLAUDE.md:1: rule-lost rule `L1` — never push",
        ),
        (
            "Deploy only from `main`.\n",
            "Deploy from `main`.\n",
            "CLAUDE.md:1: rule-lost rule `main` — Deploy only from `main`.",
        ),
        (
            "Intro.\n- Do not touch generated files.\n",
            "Intro.\n",
            "CLAUDE.md:2: rule-lost rule `L2` — Do not touch generated files.",
        ),
        (
            "- Always write tests first,\n  then the code.\n",
            "- Write tests first, always.\n",
            "",
        ),
        (
            "- MUST run `make check` before a commit.\n",
            "- Before every commit you MUST run `make check`.\n",
            "",
        ),
    ],
)
def test_rule_lines_keep_their_markers(
    root: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    case: tuple[str, str, str],
) -> None:
    """AC-P15-5-11: a flipped or dropped marker is rule-lost though the words stay."""
    old, new, lost = case
    rc, out, entry = rewrite(root, monkeypatch, capsys, (old, new))
    assert (rc, out[:-1]) == ((DIRTY, [lost]) if lost else (0, []))
    found = tally(out[-1], entry)
    assert (found["rule-lines"], found["rule-lost"], found["lost"]) == (
        1,
        int(bool(lost)),
        0,
    )


STATE_OLD = "Rules.\nNOW: phase 3 `alpha.py`\n- NEVER force-push.\n"
STATE_NEW = "Rules.\nNOW: phase 4 `beta.py`\n- NEVER force-push.\n"


def test_state_lines_record_stale_rows(
    root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """AC-P15-5-12: a refreshed state line's identifiers are stale, recorded once."""
    texts = (STATE_OLD, STATE_NEW)
    rc, out, entry = rewrite(root, monkeypatch, capsys, texts, "--state-lines", "2")
    assert (rc, out[:-1]) == (0, ["CLAUDE.md:2: stale span `alpha.py` — state line"])
    assert tally(out[-1], entry)["stale"] == 1
    drops = Path(f"{entry}.drops")
    assert drops.read_text(encoding="utf-8") == "stale\talpha.py\t\n"
    rc, out = run(
        root, monkeypatch, capsys, "preserve", "CLAUDE.md", "--state-lines", "2"
    )
    assert rc == 0
    assert drops.read_text(encoding="utf-8") == "stale\talpha.py\t\n"
    rc, out = run(root, monkeypatch, capsys, "preserve", "CLAUDE.md")
    line = "CLAUDE.md:2: rejected span `alpha.py` — a stale row needs --asked"
    assert (rc, out[:-1]) == (DIRTY, [line])
    rc, out = run(
        root, monkeypatch, capsys, "preserve", "CLAUDE.md", "--state-lines", "2,3"
    )
    assert (rc, out) == (USAGE, ["rule-line-not-state L3"])
    assert drops.read_text(encoding="utf-8") == "stale\talpha.py\t\n"


def test_state_rows_append_to_the_snapshot_drops(
    root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Rows `snapshot --drops` stored stay; the stale rows follow them."""
    write_commit(root, {"CLAUDE.md": STATE_OLD})
    monkeypatch.setattr(sys, "stdin", io.StringIO("user\tL1\tthe words"))
    rc, out = run(root, monkeypatch, capsys, "snapshot", *DROPS_STDIN)
    assert rc == 0
    entry = out[0].removeprefix("snapshot=")
    write(root, {"CLAUDE.md": STATE_NEW})
    rc, out = run(
        root, monkeypatch, capsys, "preserve", "CLAUDE.md", "--state-lines", "2"
    )
    assert rc == 0
    drops = Path(f"{entry}.drops").read_text(encoding="utf-8")
    assert drops == "user\tL1\tthe words\nstale\talpha.py\t\n"


def account(
    root: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    case: tuple[str, str, str, str],
    *argv: str,
) -> tuple[int, list[str]]:
    """Write a unit's old text, snapshot it with rows piped in, write the new, preserve.

    case is (unit, old, new, rows); a skill unit's text is its SKILL.md.
    """
    unit, old, new, rows = case
    file = f"{unit}/SKILL.md" if unit.startswith(".claude/skills/") else unit
    write(root, {file: old})
    monkeypatch.setattr(sys, "stdin", io.StringIO(rows))
    rc, out = run(root, monkeypatch, capsys, "snapshot", unit, "--drops", "-")
    assert rc == 0, out
    write(root, {file: new})
    return run(root, monkeypatch, capsys, "preserve", unit, *argv)


MOVE_OLD = "Deploy with `deploy.sh`.\n"
MOVE_NEW = "Deploy as the skill says.\n"


def move_fixture(root: Path) -> None:
    """A tracked unrelated skill holding the item; new and other destinations."""
    write_commit(
        root,
        {
            "CLAUDE.md": MOVE_OLD,
            ".claude/skills/old/SKILL.md": "Runs `deploy.sh`.\n",
            "docs/AGENTS.md": "Docs.\n",
        },
    )
    write(
        root,
        {
            ".claude/skills/x/SKILL.md": "Use `deploy.sh`.\n",
            ".dev/notes.md": "`deploy.sh`\n",
            ".claude/rules/ops.md": "`deploy.sh` lives here.\n",
            ".claude/rules/empty.md": "Nothing.\n",
            "docs/AGENTS.md": "Docs: `deploy.sh`.\n",
        },
    )


@pytest.mark.parametrize(
    ("rows", "line"),
    [
        (
            "moved\t`deploy.sh`\t.claude/skills/x/\n",
            "moved span `deploy.sh` — .claude/skills/x/",
        ),
        ("", "lost span `deploy.sh`"),
        (
            "moved\tdeploy.sh\t.dev/notes.md\n",
            "rejected span `deploy.sh` — not a destination: .dev/notes.md",
        ),
        (
            "moved\tdeploy.sh\t.claude/skills/old/\n",
            "rejected span `deploy.sh` — not a destination: .claude/skills/old/",
        ),
        (
            "moved\tdeploy.sh\tCLAUDE.md\n",
            "rejected span `deploy.sh` — not a destination: CLAUDE.md",
        ),
        (
            "moved\tdeploy.sh\t../away/CLAUDE.md\n",
            "rejected span `deploy.sh` — not a destination: ../away/CLAUDE.md",
        ),
        (
            "moved\tdeploy.sh\t.claude/rules/ops.md\n",
            "moved span `deploy.sh` — .claude/rules/ops.md",
        ),
        (
            "moved\tdeploy.sh\tdocs/AGENTS.md\n",
            "moved span `deploy.sh` — docs/AGENTS.md",
        ),
        (
            "moved\tdeploy.sh\t.claude/rules/empty.md\n",
            "lost span `deploy.sh` — not in .claude/rules/empty.md",
        ),
    ],
)
def test_moved_needs_a_destination_made_for_it(
    root: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    rows: str,
    line: str,
) -> None:
    """AC-P15-5-10: only a new skill, a rules file or a nested file takes a move."""
    move_fixture(root)
    case = ("CLAUDE.md", MOVE_OLD, MOVE_NEW, rows)
    rc, out = account(root, monkeypatch, capsys, case, "--asked")
    assert (rc, out[:-1]) == (
        DIRTY if " moved " not in f" {line}" else 0,
        [f"CLAUDE.md:1: {line}"],
    )
    assert counts(out[-1].partition(" snapshot=")[0])["identifiers"] == 1


def test_a_moved_row_needs_asked(
    root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """AC-P15-5-13: a triggered run rejects a move it would accept when asked."""
    move_fixture(root)
    case = ("CLAUDE.md", MOVE_OLD, MOVE_NEW, "moved\tdeploy.sh\t.claude/skills/x/\n")
    rc, out = account(root, monkeypatch, capsys, case)
    line = "CLAUDE.md:1: rejected span `deploy.sh` — a moved row needs --asked"
    assert (rc, out[:-1]) == (DIRTY, [line])
    assert counts(out[-1].partition(" snapshot=")[0])["rejected"] == 1


@pytest.mark.parametrize("held", [".claude/skills/x", ".claude/skills/x/SKILL.md"])
def test_a_snapshotted_skill_is_not_new(
    root: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    held: str,
) -> None:
    """An untracked skill the store holds, whole or a file of it, existed before."""
    move_fixture(root)
    _ = snapshot(root, monkeypatch, capsys, held)
    case = ("CLAUDE.md", MOVE_OLD, MOVE_NEW, "moved\tdeploy.sh\t.claude/skills/x\n")
    rc, out = account(root, monkeypatch, capsys, case, "--asked")
    line = (
        "CLAUDE.md:1: rejected span `deploy.sh` — not a destination: .claude/skills/x"
    )
    assert (rc, out[:-1]) == (DIRTY, [line])


def test_a_stale_symbol_row_needs_history(
    root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A symbol row is stale only when the grep misses it and history held it."""
    old = "Call `old_helper()` and `never_held()`.\n"
    write_commit(root, {"lib.py": "def old_helper(): pass\n", "CLAUDE.md": old})
    write_commit(root, {"lib.py": "x = 1\n"})
    sha = head(root)[:12]
    rows = "stale\told_helper()\t\nstale\tnever_held()\t\n"
    case = ("CLAUDE.md", old, "Call nothing.\n", rows)
    rc, out = account(root, monkeypatch, capsys, case, "--asked")
    assert (rc, out[:-1]) == (
        DIRTY,
        [
            f"CLAUDE.md:1: stale span `old_helper()` — removed in {sha}",
            "CLAUDE.md:1: rejected span `never_held()` — stale not confirmed",
        ],
    )


def test_a_malformed_entry_drops_exits_2(
    root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A `.drops` edited after the snapshot is read as `snapshot` would: exit 2."""
    write_commit(root, {"CLAUDE.md": MOVE_OLD})
    entry = snapshot(root, monkeypatch, capsys, "CLAUDE.md")
    _ = Path(f"{entry}.drops").write_text("shorter\tdeploy.sh\tx\n", encoding="utf-8")
    rc, out = run(root, monkeypatch, capsys, "preserve", "CLAUDE.md", "--asked")
    assert (rc, out) == (USAGE, ["drops-malformed line 1: unknown reason shorter"])


def test_stale_rows_need_the_resolver(
    root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """AC-P15-5-13: a stale row counts only when asked and `check` shows it gone."""
    old = "Run `alpha.py`, then `gone.py`.\n"
    write_commit(root, {"alpha.py": "a\n", "gone.py": "g\n", "CLAUDE.md": old})
    git(root, "rm", "-q", "gone.py")
    git(root, *_COMMIT, "commit", "-q", "--no-verify", "-m", "drop")
    sha = head(root)[:12]
    case = ("CLAUDE.md", old, "Run nothing.\n", "stale\talpha.py\t\nstale\tgone.py\t\n")
    rc, out = account(root, monkeypatch, capsys, case, "--asked")
    assert (rc, out[:-1]) == (
        DIRTY,
        [
            "CLAUDE.md:1: rejected span `alpha.py` — stale not confirmed",
            f"CLAUDE.md:1: stale span `gone.py` — deleted in {sha}",
        ],
    )
    rc, out = account(root, monkeypatch, capsys, case)
    assert (rc, out[:-1]) == (
        DIRTY,
        [
            "CLAUDE.md:1: rejected span `alpha.py` — a stale row needs --asked",
            "CLAUDE.md:1: rejected span `gone.py` — a stale row needs --asked",
        ],
    )


def test_user_rows_quote_the_user(
    root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A user row is rejected unasked and accounted, its quote shown, when asked."""
    rows = 'user\t--fast\t"drop the flag"\n'
    case = ("CLAUDE.md", "Run with --fast.\n", "Run.\n", rows)
    rc, out = account(root, monkeypatch, capsys, case)
    line = "CLAUDE.md:1: rejected flag `--fast` — a user row needs --asked"
    assert (rc, out[:-1]) == (DIRTY, [line])
    rc, out = account(root, monkeypatch, capsys, case, "--asked")
    assert (rc, out[:-1]) == (0, ['CLAUDE.md:1: user flag `--fast` — "drop the flag"'])
    assert counts(out[-1].partition(" snapshot=")[0])["user"] == 1


def test_a_description_change_needs_the_users_words(
    root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """AC-P15-5-15: a changed description is lost unasked, a user drop when asked."""
    skill = ".claude/skills/x"
    old = "---\nname: x\ndescription: does x\n---\n"
    new = old.replace("does x", "does y")
    rc, out = account(root, monkeypatch, capsys, (skill, old, new, ""))
    assert (rc, out[:-1]) == (
        DIRTY,
        [f"{skill}/SKILL.md:3: lost frontmatter `description`"],
    )
    rows = 'user\tdescription\t"say it does y"\n'
    rc, out = account(root, monkeypatch, capsys, (skill, old, new, rows), "--asked")
    line = f'{skill}/SKILL.md:3: user frontmatter `description` — "say it does y"'
    assert (rc, out[:-1]) == (0, [line])
    rows = "moved\tdescription\t.claude/rules/ops.md\n"
    rc, out = account(root, monkeypatch, capsys, (skill, old, new, rows), "--asked")
    line = f"{skill}/SKILL.md:3: rejected frontmatter `description` — only a user row"
    assert (rc, out[:-1]) == (DIRTY, [line])


@pytest.mark.parametrize(
    ("texts", "lines"),
    [
        (
            (
                "- NEVER run `deploy.sh` on main.\n",
                "moved\tdeploy.sh\t.claude/rules/ops.md\n",
                "- NEVER run `deploy.sh` on main.\n",
            ),
            [
                "moved span `deploy.sh` — .claude/rules/ops.md",
                "moved rule `deploy.sh` — .claude/rules/ops.md",
            ],
        ),
        (
            (
                "- never push on fridays.\n",
                "moved\tL1\t.claude/rules/ops.md\n",
                "- Never push on fridays.\n",
            ),
            ["moved rule `L1` — .claude/rules/ops.md"],
        ),
        (
            (
                "- never push on fridays.\n",
                "moved\tL1\t.claude/rules/ops.md\n",
                "- Always push on fridays.\n",
            ),
            ["rule-lost rule `L1` — not in .claude/rules/ops.md"],
        ),
        (
            (
                "- never push on fridays.\n",
                "stale\tL1\t\n",
                "",
            ),
            ["rejected rule `L1` — stale not confirmed"],
        ),
    ],
)
def test_rule_lines_move_with_their_markers(
    root: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    texts: tuple[str, str, str],
    lines: list[str],
) -> None:
    """A moved rule line needs an equal-marker line at its destination."""
    old, rows, rules = texts
    write(root, {".claude/rules/ops.md": rules})
    case = ("CLAUDE.md", old, "Nothing here.\n", rows)
    rc, out = account(root, monkeypatch, capsys, case, "--asked")
    failed = any(" moved " not in f" {line}" for line in lines)
    assert (rc, out[:-1]) == (int(failed), [f"CLAUDE.md:1: {line}" for line in lines])


def test_runs_in_isolated_mode(home: Path, tmp_path: Path) -> None:
    """`python -I` leaves the script's own dir off sys.path; its sibling still loads."""
    script = str(SCRIPTS / "upkeep_check.py")
    done = subprocess.run(
        [sys.executable, "-I", script, "check", "--where", "."],
        capture_output=True,
        text=True,
        cwd=tmp_path,
        env=env(home, tmp_path),
        check=False,
    )
    assert (done.returncode, done.stderr) == (0, "")
    assert done.stdout == "inside\n"


def subcommand(argv: list[str]) -> str:
    """The git subcommand of an argv: the first item past `-C <dir>` and `-c k=v`."""
    rest = argv[1:]
    while rest[:1] in (["-C"], ["-c"]):
        rest = rest[2:]
    return rest[0] if rest else ""


def test_only_git_reads_run(
    root: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    """AC-P15-5-6: the whole cycle starts git's read verbs and nothing a doc names."""
    write_commit(
        root,
        {
            "boom.sh": f"#!/bin/sh\ntouch '{tmp_path}/ran-sh'\n",
            "tool.py": f"#!/usr/bin/env python3\nopen('{tmp_path}/ran-py', 'w')\n",
            "Makefile": f"boom:\n\ttouch '{tmp_path}/ran-make'\n",
            "CLAUDE.md": "Run `./boom.sh`, `make boom` and `./tool.py --help`.\n",
        },
    )
    for name in ("boom.sh", "tool.py"):
        (root / name).chmod(0o755)
    argvs = git_argvs(monkeypatch)
    _ = run(root, monkeypatch, capsys, "check", "--deep")
    case = (
        "CLAUDE.md",
        (root / "CLAUDE.md").read_text(),
        "Run.\n",
        "stale\t./boom.sh\t\n",
    )
    _ = account(root, monkeypatch, capsys, case, "--asked")
    _ = run(root, monkeypatch, capsys, "preserve", "CLAUDE.md")
    print(f"git calls: {len(argvs)}")  # noqa: T201
    assert len(argvs) > 0
    assert {Path(argv[0]).name for argv in argvs} == {"git"}
    assert {subcommand(argv) for argv in argvs} <= upkeep_check.GIT_READS
    assert sorted(p.name for p in tmp_path.glob("ran-*")) == []


def test_production_path_end_to_end(root: Path, home: Path, tmp_path: Path) -> None:
    """AC-P15-5-16: check, snapshot, edit, preserve as processes; git is left alone."""
    write_commit(
        root,
        {
            "src/old.py": "x\n",
            ".gitignore": "*.log\n",
            "CLAUDE.md": "Edit `src/old.py`.\n",
        },
    )
    git(root, "mv", "src/old.py", "src/new.py")
    git(root, *_COMMIT, "commit", "-q", "--no-verify", "-m", "move")
    kept = (".gitignore", ".git/info/exclude")
    before = {name: (root / name).read_bytes() for name in kept}
    exe = shutil.which("git") or "git"

    def rc(*args: str) -> subprocess.CompletedProcess[str]:
        argv = [exe, "-C", str(root), *args]
        return subprocess.run(argv, capture_output=True, text=True, check=False)

    commits = rc("rev-list", "--count", "HEAD").stdout

    def cli(*argv: str) -> subprocess.CompletedProcess[str]:
        script = str(SCRIPTS / "upkeep_check.py")
        return subprocess.run(
            [sys.executable, "-I", script, *argv],
            capture_output=True,
            text=True,
            cwd=root,
            env=env(home, tmp_path),
            check=False,
        )

    done = cli("check", str(root))
    assert done.returncode == DIRTY, done.stdout + done.stderr
    assert "renamed to src/new.py" in done.stdout
    done = cli("snapshot", "CLAUDE.md")
    assert done.returncode == 0, done.stdout + done.stderr
    fields = dict(line.split("=", 1) for line in done.stdout.splitlines())
    target = Path(fields["target"])
    text = target.read_text(encoding="utf-8").replace("src/old.py", "src/new.py")
    _ = target.write_text(text, encoding="utf-8")
    done = cli("preserve", "CLAUDE.md", "--against", fields["snapshot"])
    assert done.returncode == 0, done.stdout + done.stderr
    assert rc("diff", "--quiet").returncode == 1
    assert rc("diff", "--cached", "--quiet").returncode == 0
    assert rc("rev-list", "--count", "HEAD").stdout == commits
    assert {name: (root / name).read_bytes() for name in kept} == before


def test_lane_symlink_written_in_place(
    root: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    """AC-P15-5-14: a lane's linked CLAUDE.md is stored and edited at the main file."""
    exclude = root / ".git/info/exclude"
    _ = exclude.write_text(exclude.read_text() + "CLAUDE.md\n")
    write(root, {"CLAUDE.md": "Run `alpha.py`.\n"})
    lane = worktree(root, tmp_path / "lane", "lane")
    (lane / "CLAUDE.md").symlink_to(root / "CLAUDE.md")
    rc, out = run(lane, monkeypatch, capsys, "snapshot", "CLAUDE.md")
    assert rc == 0, out
    target = Path(out[1].removeprefix("target="))
    assert target == root.resolve() / "CLAUDE.md"
    _ = target.write_text("Run `alpha.py` first.\n", encoding="utf-8")
    rc, out = run(lane, monkeypatch, capsys, "preserve", "CLAUDE.md")
    assert (rc, out[:-1]) == (0, [])
    assert (lane / "CLAUDE.md").is_symlink()


@pytest.mark.parametrize(
    ("verb", "codes", "words"),
    [
        ("check", "012", ("stale", "info", "state", "unnamed", "over-budget")),
        ("snapshot", "02", ("outside-root", "drops-malformed")),
        (
            "preserve",
            "012",
            ("lost", "rule-lost", "rejected", "no-snapshot", "rule-line-not-state"),
        ),
    ],
)
def test_help_names_exit_codes(
    capsys: pytest.CaptureFixture[str], verb: str, codes: str, words: tuple[str, ...]
) -> None:
    """AC-P15-5-18: each verb's --help names its exit codes and its statuses."""
    with pytest.raises(SystemExit) as exited:
        _ = upkeep_check.main([verb, "--help"])
    assert exited.value.code == 0
    out = capsys.readouterr().out
    assert [c for c in codes if not re.search(rf"^  {c}  ", out, re.MULTILINE)] == []
    assert [word for word in words if word not in out] == []
