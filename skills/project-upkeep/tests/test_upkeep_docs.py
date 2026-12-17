# SPDX-License-Identifier: MIT
"""SKILL.md and README.md: what they name must exist and match the scripts' parsers."""

import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SKILL = Path(__file__).resolve().parents[1] / "SKILL.md"
SCRIPTS = SKILL.parent / "scripts"
# characters, the size at the commit that completed the file, rounded up to 500; only
# ever lowered
SKILL_MAX = 7000
DESCRIPTION_MAX = 1536
MAIN = 'if __name__ == "__main__":'
CHECK = "upkeep_check.py"
# Named on neither side: the skill never runs `--deep`; `--where` belongs to skill
# creation, which may or may not name it; `--help` is argparse's own, and the skill
# names it only as a thing never to run.
UNCOMPARED = frozenset({"--deep", "--where", "--help"})
FLAG = re.compile(r"--[a-z][a-z-]*")
README = SKILL.parent / "README.md"
SESSION_END = (
    "> Before writing the handoff, run the project-upkeep skill on this repository "
    "and carry the skill proposals it prints into the handoff."
)
"""The line a user pastes into a session-end routine; this test owns its text."""
WRITES = (
    "CLAUDE.md",
    ".claude/CLAUDE.md",
    "AGENTS.md",
    "CLAUDE.local.md",
    ".claude/rules/",
    ".claude/skills/",
    ".claude/project-upkeep.ignore",
    "~/.claude/project-upkeep/",
)
"""The set the plugin may write, and no more."""
BLOCK = (
    "## Keep CLAUDE.md current\n"
    "\n"
    "Run `python3 <this skill's dir>/scripts/upkeep_check.py check <repository "
    "top level>`. Exit 0, no `state` line and nothing this session established "
    "→ write nothing to CLAUDE.md, say so in one line, go to proposals.\n"
    "\n"
    "**Mode.** Triggered: a route end, a session-end routine, or the user "
    "correcting a project rule called you, and the user's own words this "
    "session do not ask for an update. Asked: they do.\n"
    "\n"
    "**Triggered — apply only:** a `stale` path replaced by the rename `check` "
    "prints; `state` lines refreshed in place with facts this session "
    "established; lines added from the user's own words this session or a "
    "measured fact with its evidence; a reformat that loses nothing. The file "
    "grows only by the lines you add. Never delete, reword or move anything "
    "else out.\n"
    "\n"
    "**Asked — any edit, but before writing, list in your reply every identifier "
    "or rule line you drop**, verbatim, each with one reason: `stale` (check "
    "shows it gone), "
    "`moved` (its destination: a project skill created this run, "
    "`.claude/rules/`, a nested CLAUDE.md or AGENTS.md), `user` (quote the "
    "user's words that replaced it). Shorter is never a reason. A rule keeps "
    "its never / always / only / MUST / MUST NOT exactly.\n"
    "\n"
    "**Every write, in this order:**\n"
    "1. `upkeep_check.py snapshot <file|skill dir>` (asked with drops: "
    "`--drops -` with the rows on stdin, `reason<TAB>item<TAB>detail` — never "
    "a TSV file you write). It prints `snapshot=` and `target=`. Exit 2 "
    "`outside-root` → write nothing; print the findings as proposals.\n"
    "2. Edit the `target=` path in place — never the link path, never "
    "write-then-rename.\n"
    "3. `upkeep_check.py preserve <file|skill dir> --against <the snapshot= "
    "path> [--state-lines N,…]` (the `state` lines you refreshed, by the line "
    "numbers `check` printed), plus `--asked` in asked mode. Exit ≠ 0 → "
    "restore the snapshot onto `target=` and print the edit as a proposal; "
    "never add a reason after the write.\n"
    "\n"
    "A project skill (`.claude/skills/<name>/`) is checked the same way, its "
    "directory as one unit. Never: run a command a document names (not even "
    "`--help`); `git add` or commit; edit `.gitignore` or `.git/info/exclude`; "
    "delete a skill or skill file; change a skill's `name` or `description` "
    "unasked.\n"
    "\n"
    "**Reply:** what you applied, the snapshot path, `modified, not committed` "
    "for a tracked file, and every finding you did not apply."
)
"""The keep-current section, verbatim: it mirrors the block the check's docs own."""


def entry_scripts() -> list[str]:
    """The scripts with a `__main__` entry, derived from the scripts themselves."""
    return sorted(
        path.name
        for path in SCRIPTS.glob("*.py")
        if MAIN in path.read_text(encoding="utf-8")
    )


def frontmatter(text: str) -> dict[str, str]:
    """The `key: value` lines between the first two `---` lines, quotes removed."""
    lines = text.split("\n")
    end = lines.index("---", 1)
    fields: dict[str, str] = {}
    for line in lines[1:end]:
        key, _, value = line.partition(": ")
        quoted = len(value) > 1 and value[0] == value[-1] == '"'
        fields[key] = value[1:-1] if quoted else value
    return fields


def section(text: str, heading: str) -> str:
    """The text from heading to the next `## ` heading, or "" when it is absent."""
    start = text.find(f"\n{heading}\n")
    if start < 0:
        return ""
    end = text.find("\n## ", start + 1)
    return text[start + 1 : end if end >= 0 else len(text)].rstrip("\n")


def cli_help(*argv: str) -> str:
    """The check's --help output for argv, run isolated with HOME in a temp dir."""
    with tempfile.TemporaryDirectory() as home:
        done = subprocess.run(
            [sys.executable, "-I", str(SCRIPTS / CHECK), *argv, "--help"],
            capture_output=True,
            text=True,
            check=False,
            env={**os.environ, "HOME": home},
        )
    assert done.returncode == 0, done.stderr
    return done.stdout


def cli_verbs(top: str) -> set[str]:
    """The verbs the top-level --help lists under its `VERB` positional."""
    lines = top.split("\n")
    first = lines.index("  VERB") + 1
    verbs: set[str] = set()
    for line in lines[first:]:
        listed = re.match(r" {4}([a-z]+) {2,}\S", line)
        if not listed:
            break
        verbs.add(listed.group(1))
    return verbs


def found(pattern: str | re.Pattern[str], text: str) -> set[str]:
    """Each match of pattern in text: its one group when it has one, else the whole."""
    return {match.group(match.lastindex or 0) for match in re.finditer(pattern, text)}


class DocCase(unittest.TestCase):
    """A docs test whose every check is a named subTest."""

    def ok(self, msg: str, cond: object, detail: object = "") -> None:
        """One check of the suite: a subTest named msg that holds cond."""
        with self.subTest(msg):
            if not cond:
                self.fail(f"{msg}\n{detail}"[:4000])


class SkillDoc(DocCase):
    """SKILL.md names the scripts that exist and the flags their parsers take."""

    def test_names_every_entry_script(self) -> None:
        """AC-P15-4-26: every entry script is named; every script named exists."""
        text, entries = SKILL.read_text(encoding="utf-8"), entry_scripts()
        self.ok(f"entry scripts found ({len(entries)})", entries)
        for name in entries:
            self.ok(f"names scripts/{name}", f"scripts/{name}" in text)
        for name in sorted(found(r"upkeep_\w+\.py", text)):
            self.ok(f"{name} exists", (SCRIPTS / name).is_file())

    def test_frontmatter_size_and_block(self) -> None:
        """AC-P15-4-27: frontmatter limits, the size cap, the block in its place."""
        text = SKILL.read_text(encoding="utf-8")
        fields = frontmatter(text)
        name, description = fields.get("name", ""), fields.get("description", "")
        self.ok("name is project-upkeep", name == "project-upkeep", name)
        self.ok(
            f"description <= {DESCRIPTION_MAX} ({len(description)})",
            0 < len(description) <= DESCRIPTION_MAX,
        )
        for field in (name, description):
            self.ok(f"no angle bracket in {field[:40]}", not set("<>") & set(field))
        for phrase in ("CLAUDE.md", "AGENTS.md", "corrects a project rule"):
            self.ok(f"description names {phrase}", phrase in description)
        n = len(text)
        self.ok(f"SKILL.md chars {n} <= {SKILL_MAX}", n <= SKILL_MAX)
        block = section(text, "## Keep CLAUDE.md current")
        self.ok("block equals the check's own", block == BLOCK, block)
        where = text.find
        self.ok(
            "block between When it runs and Proposals",
            0
            <= where("\n## When it runs\n")
            < where("\n## Keep CLAUDE.md current\n")
            < where("\n## Proposals\n"),
        )

    def test_skill_block_matches_cli(self) -> None:
        """AC-P15-5-17: SKILL.md gives the check its parser's verbs and flags."""
        text = SKILL.read_text(encoding="utf-8")
        lines = [line for line in text.split("\n") if CHECK in line]
        joined = "\n".join(lines)
        skill_verbs = found(r"upkeep_check\.py (\w+)", joined)
        skill_flags = found(FLAG, joined) - UNCOMPARED
        top = cli_help()
        cli_verb_set = cli_verbs(top)
        cli_flags: set[str] = set()
        for verb in cli_verb_set:
            usage = cli_help(verb).split("\n\n", 1)[0]
            cli_flags |= found(FLAG, usage)
        cli_flags -= UNCOMPARED
        self.ok(
            f"verbs: skill {len(skill_verbs)}, cli {len(cli_verb_set)}",
            skill_verbs and skill_verbs == cli_verb_set,
            (skill_verbs, cli_verb_set),
        )
        self.ok(
            f"flags: skill {len(skill_flags)}, cli {len(cli_flags)}",
            skill_flags and skill_flags == cli_flags,
            (skill_flags, cli_flags),
        )
        mixed = [line for line in lines if "upkeep_evidence.py" in line]
        self.ok("no line names both scripts", not mixed, mixed)


class ReadmeDoc(DocCase):
    """README.md states what the plugin writes and stores, and its allow rules."""

    def test_promises(self) -> None:
        """AC-P15-4-28: never commits, the session-end line, the store, allow rules."""
        text, entries = README.read_text(encoding="utf-8"), entry_scripts()
        self.ok("never stages or commits", "never stages or commits" in text)
        self.ok("session-end line", SESSION_END in text)
        self.ok("declined store", "declined.json" in text)
        self.ok(f"entry scripts found ({len(entries)})", entries)
        for name in entries:
            rule = (
                f"Bash(python3 <home>/.claude/skills/project-upkeep/scripts/{name} *)"
            )
            self.ok(f"allow rule for {name}", rule in text, rule)

    def test_limits(self) -> None:
        """An untracked, never snapshotted skill dir passes as new: README says so."""
        limits = section(README.read_text(encoding="utf-8"), "## Limits")
        self.ok("Limits section", limits)
        for word in ("untracked", "snapshot", "moved"):
            self.ok(f"Limits names {word}", word in limits, limits)

    def test_write_set(self) -> None:
        """The write set is the README's promise: each place the plugin may write."""
        writes = section(README.read_text(encoding="utf-8"), "## What it writes")
        self.ok(f"What it writes section ({len(WRITES)} places)", writes)
        for place in WRITES:
            self.ok(f"writes {place}", place in writes, writes)
