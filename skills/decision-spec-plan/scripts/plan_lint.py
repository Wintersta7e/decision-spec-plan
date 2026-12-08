#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Structural lint for plan documents.

Checks what makes a plan executable, so a truncated or malformed one fails:
  - at least one task, counting BOTH `## Task` and `### Task` headings (plans use both
    depths; a grep for one depth reports a healthy plan as empty)
  - a column-0 `- Produces` line per task (one shortfall allowed: a final gate task may
    export nothing) and `- Consumes` lines, the machine-readable form a registry
    extractor needs
  - balanced code fences
  - checkbox steps (`- [ ]` or ticked `- [x]` — an executed plan is still a plan)
  - the required header fields
  - a gate table, `| Gate | Command | Minutes | Runs |`: each gate's measured minutes
    and where it runs — `group` (the task group runs it), `lead` (the lead's background
    job through gate.py; the group reads its log) or `CI` (the project's pipeline; the
    group reads its run's log). A gate over --group-minutes (default 30) never runs in a
    group: one local three-database gate cost 12.12M and 553 agent-minutes and never
    completed
  - a `## Group digest` of at most 40 lines or, without one, a header (the lines
    before the first task heading) of at most 40: every task group reads it first.
    Blank lines at the end are not counted

Index files (`00-*.md`, `p<N>-00-*.md`) are skipped: an index is not a plan.

Usage:
    plan_lint.py <plans-dir> [--require '**Goal:**' --require '**Spec:**' ...]
        [--glob 'p4-*.md'] [--group-minutes 30]

Exit 0 when every plan is ok, 1 when any has problems, 2 when no plan matched.
"""

import argparse
import pathlib
import re
import sys

DEFAULT_REQUIRED = ["**Goal:**", "**Spec:**", "**Depends on:**"]
RUNS = ("group", "lead", "ci")
GROUP_MINUTES = 30
DIGEST_MAX = 40

# (gate, minutes or None, runs) of one gate table row
Gate = tuple[str, float | None, str]


class _Args(argparse.Namespace):
    """The parsed command line; argparse keeps these defaults, so they match its own."""

    plans_dir: str = ""
    glob: str = "*.md"
    require: list[str] | None = None
    group_minutes: float = GROUP_MINUTES


def cells(line: str) -> list[str]:
    """Return a table row's cells, stripped of spaces, backticks and bold."""
    return [c.strip().strip("`*").strip() for c in line.strip().strip("|").split("|")]


def gate_lines(text: str) -> tuple[int, int] | None:
    """Return the gate table's first and last line (1-based), or None without one.

    From the header row whose cells hold gate, minutes and runs to the last `|` line
    after it.
    """
    lines = text.split("\n")
    for i, line in enumerate(lines):
        head = {c.lower() for c in cells(line)}
        if line.lstrip().startswith("|") and {"gate", "minutes", "runs"} <= head:
            end = i
            while end + 1 < len(lines) and lines[end + 1].lstrip().startswith("|"):
                end += 1
            return i + 1, end + 1
    return None


def digest_lines(text: str) -> tuple[int, int] | None:
    """Return the `## Group digest` section's first and last line (1-based), or None.

    The heading (level 2 or 3, case as written) counts only before the first task
    heading and outside a ``` fence; the section runs to the line before the next
    heading of its level or higher, or before the first task heading.
    """
    start = level = 0
    fence = False
    lines = text.splitlines()
    for n, line in enumerate(lines, 1):
        if line.lstrip().startswith("```"):
            fence = not fence
            continue
        if fence or not (h := re.match(r"(#{1,6})\s", line)):
            continue
        if re.match(r"#{2,3} Task \d", line) or (start and len(h[1]) <= level):
            return (start, n - 1) if start else None
        if re.fullmatch(r"#{2,3} Group digest\s*", line):
            start, level = n, len(h[1])
    return (start, len(lines)) if start else None


def gates(text: str) -> list[Gate] | None:
    """[(gate, minutes or None, runs)] of the plan's gate table, or None without one."""
    found = gate_lines(text)
    if found is None:
        return None
    header, *rows = text.split("\n")[found[0] - 1 : found[1]]
    head = [c.lower() for c in cells(header)]
    g, m, r = (head.index(k) for k in ("gate", "minutes", "runs"))
    out: list[Gate] = []
    for row in rows:
        c = cells(row) + [""] * len(head)
        if not "".join(c).strip("-: "):
            continue  # the separator row
        n = re.fullmatch(r"~?(\d+(?:\.\d+)?)\s*(?:min\w*)?", c[m])
        out.append((c[g], float(n[1]) if n else None, c[r].lower()))
    return out


def gate_problems(text: str, group_minutes: float) -> list[str]:
    """Return the problems of the plan's gate table."""
    found = gates(text)
    if found is None:
        return ["no gate table (| Gate | Command | Minutes | Runs |)"]
    if not found:
        return ["the gate table lists no gate"]
    problems: list[str] = []
    for gate, minutes, runs in found:
        if minutes is None:
            problems.append(f"gate '{gate}' has no minutes")
        if runs not in RUNS:
            problems.append(f"gate '{gate}' runs '{runs}', not group, lead or CI")
        elif runs == "group" and minutes and minutes > group_minutes:
            problems.append(
                f"gate '{gate}' takes {minutes:g} min in a group "
                f"(over {group_minutes:g}): "
                "the lead's background job or CI runs it, and the group reads its log"
            )
    return problems


def lint(
    text: str, required: list[str], group_minutes: float = GROUP_MINUTES
) -> tuple[int, int, int, int, list[str]]:
    """Return a plan's task, Produces, Consumes and step counts and its problems."""
    tasks = len(re.findall(r"^#{2,3} Task ", text, re.MULTILINE))
    produces = len(re.findall(r"^- Produces\b", text, re.MULTILINE))
    consumes = len(re.findall(r"^- Consumes", text, re.MULTILINE))
    steps = len(re.findall(r"^- \[[ xX]\]", text, re.MULTILINE))
    # Indented too: a fence under a `- [ ]` step is one, and a plan cut off inside it
    # is broken.
    fences = len(re.findall(r"^[ \t]*```", text, re.MULTILINE))
    problems: list[str] = []
    if tasks == 0:
        problems.append("no tasks")
    if fences % 2:
        problems.append(f"unbalanced fences ({fences})")
    if steps == 0:
        problems.append("no checkbox steps")
    if produces == 0:
        problems.append("no column-0 '- Produces' line")
    if tasks and produces and produces < tasks - 1:
        problems.append(f"{tasks} tasks but only {produces} Produces lines")
    problems.extend(f"missing {field}" for field in required if field not in text)
    problems += gate_problems(text, group_minutes)
    problems += size_problems(text)
    return tasks, produces, consumes, steps, problems


def _counted(lines: list[str]) -> int:
    """Return the number of lines once the blank ones at their end are dropped."""
    while lines and not lines[-1].strip():
        lines = lines[:-1]
    return len(lines)


def size_problems(text: str) -> list[str]:
    """Return the problem of a group digest over DIGEST_MAX lines, or of a header.

    The digest's body runs from the line after its heading; without a digest, the
    header (the lines before the first task heading) is held to the same bound. Blank
    lines at the end of either are not counted.
    """
    lines = text.splitlines()
    found = digest_lines(text)
    if found is not None:
        n = _counted(lines[found[0] : found[1]])
        return (
            [f"group digest: {n} lines, at most {DIGEST_MAX}"] if n > DIGEST_MAX else []
        )
    task = re.search(r"^#{2,3} Task \d", text, re.MULTILINE)
    n = _counted(text[: task.start()].splitlines()) if task else 0
    return [f"header: {n} lines and no ## Group digest"] if n > DIGEST_MAX else []


def main() -> int:
    """Lint every plan in the directory and print one row each; the exit status."""
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    _ = ap.add_argument("plans_dir")
    _ = ap.add_argument("--glob", default="*.md")
    _ = ap.add_argument(
        "--require", action="append", help="header field that must appear (repeatable)"
    )
    _ = ap.add_argument(
        "--group-minutes",
        type=float,
        default=GROUP_MINUTES,
        help="the longest gate a task group runs itself (default 30; the route's group "
        "ETA once one has finished)",
    )
    args = ap.parse_args(namespace=_Args())
    required = args.require or DEFAULT_REQUIRED

    files = [
        f
        for f in sorted(pathlib.Path(args.plans_dir).glob(args.glob))
        if not re.match(r"(p\d+-)?00-", f.name)
    ]
    if not files:
        print(f"no plans matched {args.glob} in {args.plans_dir}")
        return 2
    print(f"{'plan':<44} {'tasks':>5} {'prod':>5} {'cons':>5} {'steps':>6}  problems")
    print("-" * 96)
    bad = 0
    for f in files:
        tasks, produces, consumes, steps, problems = lint(
            f.read_text(errors="replace"), required, args.group_minutes
        )
        bad += bool(problems)
        print(
            f"{f.name:<44} {tasks:>5} {produces:>5} {consumes:>5} {steps:>6}  "
            f"{'; '.join(problems) if problems else 'ok'}"
        )
    print(f"\n{len(files)} plans, {bad} with problems")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
