# SPDX-License-Identifier: MIT
"""The outward check's classes and limits are stated once, in gates.md and outward.py.

AC-P13-3-20: gates.md's Hooks table holds the one outward row with its limits, the hook
failure paragraph names the outward check that throws, and outward.py's docstring names
every class the check holds and no list of gaps.
"""

import re
import unittest

from support import PLUGIN

GATES = PLUGIN / "references" / "gates.md"
HOLD = "While a route is active, an outward action asks the user"
# what the limit cell and the docstring both name: the programs a package runner runs
# by name, the publishers off the check's list, and a tool's own plugin and config
# loading
PASSES = (
    *("`npx`", "`npm exec`", "`pnpm dlx`", "`pipx run`", "publisher list"),
    *("`pytest -p mod`", "`conftest.py`"),
    # a program file's text, an HTTP client's own config and a newer option are not
    # read; a static assignment fills each value it may take, the value unread too, a
    # declared attribute adds readings, an associative array's keyed element none
    *("its text is never read as commands", "`.curlrc`", "`.wgetrc`"),
    *("httpie's config", "is unread (a write beside it is still read)"),
    *("is read as each value it may take", "a later `export V` or `readonly V`"),
    *("a computed assignment or a `source` adding none", "an associative array"),
    *("held if any reading is outward", "only adds readings", "character by character"),
)
# what the limit cell must name: deploy tools, and every config file, script and
# option table the reader does not follow
LIMITS = (
    *PASSES,
    "`vercel`",
    "`firebase deploy`",
    "`terraform apply`",
    "`kubectl apply`",
    "`sed -i`",
    "git config",
    "`~/.ssh/config`",
    "`.npmrc`",
    "`.yarnrc`",
    "`.yarnrc.yml`",
    "`bunfig.toml`",
    "rg's and ack's config files",
    "`node_modules`",
    "prepack, prepare and postpack",
    "site-packages",
    "`.pth`",
    "curl 8.5",
    "wget 1.21",
    "httpie",
    "program file",
)
# the readings the checks gained since 1.9.1, each named where its limit stood
ADDED_READINGS = (
    "`${…}` operand",
    "read by neither check",
    "is read both ways",
    "unquoted heredoc body",
    "a quoted heredoc body is data",
    "a heredoc that expands, fed to a shell",
    "`trap`",
    "`mapfile -C`",
    "evaluates again",
    "an over-hold",
    "assembled at run time",
)
THROWS = (
    "outward or marker check that throws passes the call, as an unreadable command "
    "does (F81)"
)


def _section(heading: str) -> str:
    """The body of gates.md's `## <heading>` section, up to the next `## ` heading."""
    text = GATES.read_text(encoding="utf-8")
    start = text.index(f"## {heading}\n")
    end = text.find("\n## ", start + 1)
    return text[start : end if end >= 0 else len(text)]


def _rows() -> list[list[str]]:
    """The cells of each body row of the Hooks table (header and rule skipped)."""
    section = _section("Hooks on the lead and its agents")
    rows = [line for line in section.splitlines() if line.startswith("| ")]
    return [
        [cell.strip() for cell in re.split(r"(?<!\\)\|", row)[1:-1]] for row in rows[1:]
    ]


class GatesRow(unittest.TestCase):
    """gates.md states the outward list in one row, its limits beside it."""

    def test_one_outward_row(self) -> None:
        """One row holds the outward action, its limit cell every stated limit."""
        found = [row for row in _rows() if row[0].startswith(HOLD)]
        assert len(found) == 1, found
        for name in LIMITS:
            with self.subTest(name=name):
                assert name in found[0][1]

    def test_added_readings_named(self) -> None:
        """AC-P15-2-13: the limit cell names each reading added since 1.9.1."""
        found = [row for row in _rows() if row[0].startswith(HOLD)]
        assert len(found) == 1, found
        for phrase in ADDED_READINGS:
            with self.subTest(phrase=phrase):
                assert phrase in found[0][1]

    def test_d2_limits(self) -> None:
        """AC-P15-2-32: the limit cell says when a data body or a function word runs."""
        found = [row for row in _rows() if row[0].startswith(HOLD)]
        assert len(found) == 1, found
        cell = found[0][1]
        for phrase in (
            "starts the line",
            "runs it by path",
            "absolute paths in the body",
            "provably never runs it",
            "before its definition",
            "stays executable",
            "past 2048 function-body commands",
            "past 20000 proof steps",
        ):
            with self.subTest(phrase=phrase):
                assert phrase in cell
        assert "piped, chained, or behind `cd`" not in cell

    def test_gh_row_gone(self) -> None:
        """The row that listed only the `gh` writes it held is replaced."""
        assert not [row for row in _rows() if row[0].startswith("`gh` writes")]

    def test_hook_failure(self) -> None:
        """The failure paragraph names the throwing outward check and counts nothing."""
        para = _section("When a hook itself fails")
        assert "The one exception is the push" not in GATES.read_text(encoding="utf-8")
        assert THROWS in " ".join(para.split())
        # the holds are a list after "holds instead:"; a count word beside it drifts
        assert re.search(r"\bexceptions?\b", para, re.IGNORECASE) is None, para


class Docstring(unittest.TestCase):
    """outward.py's docstring names the classes the check holds and no gap list."""

    def test_classes(self) -> None:
        """Every unknown class REASONS gives and O1–O4 have a line; no known gaps."""
        from dsp_route import outward  # the hook imports it lazily (TID253)

        doc = outward.__doc__ or ""
        assert "known gaps" not in doc
        ids = {key.split("-")[0] for key in outward.REASONS}
        ids |= {f"O{n}" for n in range(1, 5)}
        assert {f"K{n}" for n in range(1, 9)} <= ids, ids
        for name in sorted(ids):
            with self.subTest(id=name):
                assert re.search(rf"(?m)^- {name} ", doc), name

    def test_limits(self) -> None:
        """The docstring's limits name a package runner's programs, and publishers."""
        from dsp_route import outward  # the hook imports it lazily (TID253)

        doc = " ".join((outward.__doc__ or "").split())
        for name in PASSES:
            with self.subTest(name=name):
                assert name in doc, name


if __name__ == "__main__":
    _ = unittest.main()
