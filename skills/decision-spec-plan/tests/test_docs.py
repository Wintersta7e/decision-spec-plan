# SPDX-License-Identifier: MIT
"""The plugin's own files agree with each other.

The agent tiers' role rules, the hook wiring, the files SKILL.md names, the
failure-mode rows cited as evidence, every script's --help and SKILL.md's size.
"""

import ast
import json
import re
import unittest
from pathlib import Path
from typing import ClassVar, NotRequired, Required, TypedDict, cast

import support
from support import PLUGIN, SCRIPTS

REPO = PLUGIN.parents[1]
# README.md and INSTALL.md live at the repo root: an installed copy ships neither
# (a `.git` above such a copy is not enough: a stray empty one in /tmp passed for it)
in_checkout = unittest.skipUnless(
    (REPO / ".git").exists() and (REPO / "skills" / PLUGIN.name).resolve() == PLUGIN,
    "not in a repo checkout",
)
# characters of SKILL.md. A compaction re-attaches a skill body "capped at 5,000 tokens
# per skill", and the file is above that (about 2.7 characters a token): "truncation
# keeps the start of the file", and the SessionStart hook's re-read restores the rest
SKILL_LIMIT = 19300
# the guarded events hooks.json runs in the background: none can block the session
ASYNC = [
    "Notification",
    "PostCompact",
    "PostToolUseFailure",
    "PreToolUse",
    "SubagentStart",
]

# one command of a hooks.json entry; the functional form, as `async` is a keyword
_Hook = TypedDict(
    "_Hook",
    {
        "command": str,
        "async": NotRequired[bool],
        "shell": NotRequired[str],
        "onFailure": NotRequired[str],
    },
)


class _Entry(TypedDict, total=False):
    """One hooks.json entry: an optional matcher and its commands."""

    matcher: str
    hooks: Required[list[_Hook]]


class _HooksFile(TypedDict):
    """hooks/hooks.json: the entries of each event."""

    hooks: dict[str, list[_Entry]]


def role_rules(path: Path) -> str:
    """An agent file from its `Your final message` line to the end."""
    lines = path.read_text(encoding="utf-8").split("\n")
    start = next(
        (i for i, ln in enumerate(lines) if ln.startswith("Your final message")), None
    )
    return "" if start is None else "\n".join(lines[start:]).rstrip("\n")


def flat(text: str) -> str:
    """Text with Python's adjacent string literals joined and whitespace collapsed."""
    return " ".join(re.sub(r'"\s*\n\s*"', "", text).split())


def hook_git_seconds() -> float:
    """HOOK_GIT_SECONDS as dsp_route/common.py assigns it: the deadline's one owner."""
    tree = ast.parse((SCRIPTS / "dsp_route/common.py").read_text(encoding="utf-8"))
    for node in tree.body:
        if (
            isinstance(node, ast.AnnAssign)
            and isinstance(node.target, ast.Name)
            and node.target.id == "HOOK_GIT_SECONDS"
            and isinstance(node.value, ast.Constant)
            and isinstance(node.value.value, int | float)
        ):
            return float(node.value.value)
    return 0.0


# Texts the push's host cases, its reader and its deadline replaced: a text that came
# back would describe the old guard (file, the text as it stood, whitespace collapsed).
SUPERSEDED = (
    (
        SCRIPTS / "push_guard.py",
        (
            "(the repository's own pre-push hook, if any, is kept as "
            "`pre-push.dsp-orig` and runs after it; none is written where "
            "core.hooksPath is set)"
        ),
    ),
    (
        SCRIPTS / "push_guard.py",
        (
            "While that hook is in place the command guard leaves a push to it and "
            "holds only what would skip it: `--no-verify`, and a command that names "
            "CLAUDECODE or hooks."
        ),
    ),
    (
        SCRIPTS / "push_guard.py",
        (
            "core.hooksPath is set: no pre-push hook installed; push_guard.py reads "
            "each push command instead"
        ),
    ),
    (
        PLUGIN / "references/execution.md",
        (
            "Where the repository sets `core.hooksPath` no hook is installed, and the "
            "Bash guard reads the command instead:"
        ),
    ),
    (
        PLUGIN / "references/gates.md",
        (
            "and a repository with `core.hooksPath` set gets no hook: there the Bash "
            "hook reads each push command instead, and holds the forms it cannot read."
        ),
    ),
    (PLUGIN / "references/gates.md", "Every check that throws lets the call through"),
    (
        REPO / "README.md",
        "git's `pre-push`, written into the repository by `--activate`",
    ),
    (
        REPO / "README.md",
        "every push, where the repository's hooks live elsewhere (`core.hooksPath`)",
    ),
    (SCRIPTS / "dsp_route/outward.py", "`gh pr create`/`issue create`."),
    (SCRIPTS / "route_state.py", "A check that fails lets the call through."),
)
SUPERSEDED_ROWS = 10
# ...and what each file says in their place
REPLACED = (
    (
        SCRIPTS / "push_guard.py",
        (
            "where `core.hooksPath` names a user-level directory, `route_state.py "
            "--install-pre-push` writes the same hook there on the user's answer"
        ),
    ),
    (
        SCRIPTS / "push_guard.py",
        (
            "While that hook is in place the command guard leaves a push that is the "
            "whole command to it, but holds one with `--no-verify`"
        ),
    ),
    (
        PLUGIN / "references/execution.md",
        "**Ask the user before you run `--install-pre-push`**",
    ),
    (
        PLUGIN / "references/execution.md",
        "Push as `git push <remote> <ref>…` in a command of its own",
    ),
    (
        PLUGIN / "references/execution.md",
        (
            "A command that may leave a process running (a status or start script, a "
            "server) runs as `timeout -k 10 <seconds> bash -c '<command>'`"
        ),
    ),
    (
        PLUGIN / "references/gates.md",
        "Git's pre-push hook checks every push where git runs it",
    ),
    (
        PLUGIN / "references/gates.md",
        "a push a non-shell program makes (`python3 rel.py`) is not seen",
    ),
    (
        PLUGIN / "references/gates.md",
        (
            "a check whose pass would let a push or a find-only agent's write "
            "through holds instead"
        ),
    ),
    (
        REPO / "README.md",
        (
            "per repository by `--activate`, or in your user-level hooks directory by "
            "`--install-pre-push`"
        ),
    ),
    (REPO / "README.md", "where git runs no hook of this plugin"),
    (SCRIPTS / "dsp_route/outward.py", "`gh issue create`."),
    (
        SCRIPTS / "route_state.py",
        (
            "A check that fails lets the call through, except a safety check whose "
            "git passes the deadline: it holds"
        ),
    ),
)
REPLACED_ROWS = 12
# What `push_guard.py --help` names: the three host cases, the forms the reader holds
# and the stated limit.
GUARD_HELP = (
    "(per repository;",
    "`route_state.py --install-pre-push` writes the same hook there",
    "Where git runs no shim",
    "`env -i`",
    "`HOME=",
    "`sudo`",
    "`systemd-run`",
    "`ssh`",
    "a `.exe`",
    "`git submodule foreach`",
    "`bash < f`",
    "an alias the command defines",
    "(`python3 rel.py`) is not seen",
)
GUARD_HELP_ROWS = 13
# The lead's count, before this section's docs were written, of the permission-prompt
# notifications the route's event records hold: "pass" — one was recorded while only an
# agent's call was open, so the hooks do see an agent's prompt, and gates.md's section
# on Claude Code internals claims no blind spot and keeps its earlier bytes.
B0A_VERDICT = "pass"
B0A_SENTENCES = (
    "The skill cannot see an agent's permission prompt; only the user's terminal shows "
    "it. A lead that is idle sees nothing either: no hook of the lead fires."
)
INTERNALS = (
    "## What depends on Claude Code internals\n"
    "\n"
    "The budget hold, the ETAs, the answer tally, the own-jobs wait, the context stop "
    "and\n"
    "`usage_report.py` read the session transcripts "
    "(`~/.claude/projects/*/<session>.jsonl`), a format\n"
    "Claude Code does not document. When it changes, those checks go quiet rather than "
    "wrong: each one\n"
    "that cannot read a record lets the call through. The push gate, the gate runner "
    "and the stage\n"
    "checkers read only git and the planning directory.\n"
)


def section(text: str, heading: str) -> str:
    """The section of a markdown text from its heading line to the next `## ` one."""
    head = re.search(f"^{re.escape(heading)}$", text, re.MULTILINE)
    if not head:
        return ""
    nxt = re.search(r"^## ", text[head.end() :], re.MULTILINE)
    return (
        text[head.start() : head.end() + nxt.start()] if nxt else text[head.start() :]
    )


class PluginFiles(support.Sandbox):
    """Checks of the plugin's shipped files against each other."""

    no_hooks: ClassVar[bool] = False

    def test_mechanical_tier_carries_the_deep_tiers_rules(self) -> None:
        """dsp-mechanical's role rules are dsp-deep's."""
        # a lane moved to the mechanical tier once ran with no one-group limit, context
        # stop, rulings, no-progress or heavy-run rule
        deep = role_rules(PLUGIN / "agents/dsp-deep.md")
        mech = role_rules(PLUGIN / "agents/dsp-mechanical.md")
        self.ok(
            "dsp-mechanical carries dsp-deep's role rules", deep != "" and deep == mech
        )

    def test_first_commit_floor(self) -> None:
        """AC-P13-5-13: a stop never ends a group before its first task commit."""
        for name in ("dsp-deep.md", "dsp-mechanical.md"):
            text = " ".join((PLUGIN / "agents" / name).read_text().split())
            self.ok(
                f"{name}: the dispatch's tasks, and no stop before one is committed",
                "(the consecutive plan tasks your dispatch names)" in text
                and "a stop never ends a group before one task is committed" in text
                and "(up to ~5 consecutive plan tasks)" not in text,
            )

    def test_mechanical_tier_at_high_effort(self) -> None:
        """dsp-mechanical runs Sonnet at high effort; prompts.md's cheaper pair too."""
        head = (PLUGIN / "agents/dsp-mechanical.md").read_text().split("---\n")[1]
        prompts = (PLUGIN / "references/prompts.md").read_text()
        self.ok(
            "dsp-mechanical's frontmatter: model sonnet, effort high, described so",
            re.search(r"^effort: high$", head, re.MULTILINE)
            and re.search(r"^model: sonnet$", head, re.MULTILINE)
            and "Sonnet-at-high role" in head,
            head,
        )
        self.ok(
            "prompts.md's cheaper pair names effort high",
            '(`model: "sonnet"`, `effort: "high"`)' in prompts
            and 'effort: "medium"' not in prompts,
        )

    def test_effort_named_high(self) -> None:
        """AC-P13-5-14: dsp-deep and prompts.md name effort high; none omits it."""
        head = (PLUGIN / "agents/dsp-deep.md").read_text().split("---\n")[1]
        prompts = " ".join((PLUGIN / "references/prompts.md").read_text().split())
        self.ok(
            "dsp-deep's frontmatter: effort high",
            re.search(r"^effort: high$", head, re.MULTILINE),
            head,
        )
        self.ok(
            "prompts.md never omits effort, never names xhigh, gives Haiku no role",
            "omit `effort`" not in prompts
            and 'effort: "xhigh"' not in prompts
            and "Haiku has no role until a replay holds" in prompts,
        )

    @in_checkout
    def test_readme_names_dsp_deep_effort(self) -> None:
        """AC-P13-5-14: the README's layout names dsp-deep's effort."""
        readme = (REPO / "README.md").read_text(encoding="utf-8")
        self.ok(
            "README: dsp-deep at the session's model and high effort",
            "dsp-deep (the session's model, high effort)" in readme,
        )

    def test_wiring(self) -> None:
        """The manifest's name, the hook registrations and the qualified agent names."""
        # its hooks run this plugin's scripts on every event the route needs, and a
        # dispatch names the agent as the plugin qualifies it (a bare `dsp-deep`
        # resolves to no agent)
        manifest = cast(
            "dict[str, object]",
            json.loads((PLUGIN / ".claude-plugin/plugin.json").read_text()),
        )
        self.ok(
            "plugin.json names the plugin decision-spec-plan",
            manifest.get("name") == "decision-spec-plan",
        )
        hooks = cast(
            "_HooksFile", json.loads((PLUGIN / "hooks/hooks.json").read_text())
        )["hooks"]
        reg = sorted(
            f"{event} {entry.get('matcher') or ''} {h['command']}"
            for event, entries in hooks.items()
            for entry in entries
            for h in entry["hooks"]
        )
        from dsp_route import switch  # the hook imports switch lazily (TID253)

        route = 'python3 "${CLAUDE_PLUGIN_ROOT}/scripts/route_state.py" --hook'
        # a recording-only command: one `sh` test while the switch is off, and never a
        # failing exit, so a Stop is never blocked
        g = f"{switch.GUARD} && {route} || true"
        want = [
            f"Notification  {g}",
            f"PostCompact  {g}",
            f"PostToolUse * {route}",
            f"PostToolUseFailure Agent {g}",
            # the user messages the ask list lacks, kept by the summary (F105)
            f"PreCompact  {route}",
            (
                "PreToolUse Agent|Bash|Write|Edit|MultiEdit|NotebookEdit|SendMessage "
                f"{route}"
            ),
            # recorded for the monitor's `asked` state; no check sees it
            f"PreToolUse AskUserQuestion {g}",
            'PreToolUse Bash python3 "${CLAUDE_PLUGIN_ROOT}/scripts/push_guard.py"',
            # an MCP tool's review note, held like `glab mr note` (F104); a matcher with
            # `^` or `$` is an unanchored regex, so both anchors are needed
            f"PreToolUse ^mcp__.*create_note$ {route}",
            f"SessionEnd  {g}",
            f"SessionStart compact|resume {route}",
            f"Stop  {route}",
            f"StopFailure  {g}",
            f"SubagentStart  {g}",
            f"SubagentStop  {route}",
            f"TeammateIdle  {route}",
            f"UserPromptSubmit  {route}",
        ]
        self.ok(
            "hooks.json registers route_state.py and push_guard.py on the route's "
            "hooks and the guarded recording hooks",
            reg == want,
            "\n".join(reg),
        )
        cmds = [
            (event, h)
            for event, entries in hooks.items()
            for e in entries
            for h in e["hooks"]
        ]
        timed = sorted(event for event, h in cmds if "async" in h)
        self.ok(
            f"async on {timed}, each true",
            sorted(ASYNC) == timed
            and all(h.get("async", True) is True for _, h in cmds),
        )
        self.ok("no command names a shell", not [h for _, h in cmds if "shell" in h])
        stray = [
            h["command"]
            for _, h in cmds
            if switch.GUARD in h["command"] and h["command"] != g
        ]
        self.ok("the guard opens only the guarded commands", not stray, stray)

        from dsp_route import hook  # imported lazily by route_state.py (TID253)

        guarded = {
            (event, e.get("matcher") or "")
            for event, entries in hooks.items()
            for e in entries
            for h in e["hooks"]
            if h["command"] == g
        }
        owned = {
            (e, "Agent" if e == "PostToolUseFailure" else "") for e in hook.RECORD_ONLY
        } | {("PreToolUse", t) for t in hook.RECORD_ONLY_TOOLS}
        self.ok(
            f"the {len(guarded)} guarded entries are hook.RECORD_ONLY and "
            "hook.RECORD_ONLY_TOOLS",
            guarded == owned,
            sorted(guarded),
        )
        bare = re.compile(r'subagent_type: "dsp-|agentType: .dsp-')
        files = [PLUGIN / "SKILL.md", *sorted((PLUGIN / "references").rglob("*"))]
        hits = [
            f"{f}:{n}"
            for f in files
            if f.is_file()
            for n, line in enumerate(f.read_text(errors="replace").split("\n"), 1)
            if bare.search(line)
        ]
        self.ok(
            "every dispatch names decision-spec-plan:dsp-*", not hits, "\n".join(hits)
        )

    def test_shebang_files_are_executable(self) -> None:
        """Each tracked file of the plugin with a shebang is executable in git."""
        # ruff's EXE001 is off under WSL, whose Windows drives show every file as
        # executable: a mode git lost there failed only CI's lint
        ls = self.git("-C", PLUGIN, "ls-files", "-s", check=False)
        if ls.code != 0:
            self.skipTest("not a git checkout: an installed copy")
        entries = (ln.split(maxsplit=3) for ln in ls.out.splitlines())
        # a golden file holds a script's expected text; it is never run
        lost = [
            path
            for mode, *_, path in entries
            if mode == "100644"
            and not path.startswith("tests/golden/")
            and (PLUGIN / path).read_bytes()[:2] == b"#!"
        ]
        self.ok(f"{len(lost)} files with a shebang not executable", not lost, lost)

    def test_named_files_and_cited_rows_exist(self) -> None:
        """Every file SKILL.md names and every failure-mode row a file cites exists."""
        # SKILL.md's pointer to the ask format once named a file the skill never
        # shipped
        skill = (PLUGIN / "SKILL.md").read_text(encoding="utf-8")
        found = cast("list[str]", re.findall(r"`([A-Za-z0-9_./-]+\.md)`", skill))
        names = sorted(set(found))
        shipped = {p.name for p in PLUGIN.rglob("*")}
        gone = [n for n in names if n.rsplit("/", 1)[-1] not in shipped]
        self.ok("every file SKILL.md names exists", not gone, " ".join(gone))
        # ...and every failure-mode row a file cites as a rule's evidence exists
        modes = PLUGIN / "references/failure-modes.md"
        rows = set(
            cast(
                "list[str]",
                re.findall(r"^\| (F[0-9]+) ", modes.read_text(), re.MULTILINE),
            )
        )
        sources = [PLUGIN / "SKILL.md"]
        for d in ("references", "agents", "scripts"):
            sources += [
                p
                for p in (PLUGIN / d).rglob("*")
                if p.is_file() and p.suffix in {".md", ".py"} and p.name != modes.name
            ]
        cited: set[str] = set()
        for p in sources:
            text = p.read_text(errors="replace")
            cited |= set(cast("list[str]", re.findall(r"\bF[0-9]+\b", text)))
        gone = sorted(cited - rows)
        self.ok(
            "every failure-mode row a file cites exists",
            bool(rows) and not gone,
            " ".join(gone),
        )

    def test_hunt_brief_and_prompts(self) -> None:
        """The hunt brief holds its rules; prompts.md has the hunt's three roles."""
        # the hunt benchmark's winning arm: two seats, suspects to a file, file-first
        # returns, function names beside lines, port 0 (failure-modes F108)
        brief = (PLUGIN / "references/briefs/hunt-brief.md").read_text()
        for rule in (
            r"(?i)environment seat",
            r"variant seat",
            r"suspects-",
            r"findings: in progress",
            r"port 0",
            r"`file:line` \*\*and\*\* the enclosing function",
            r"find-only",
            r"backstop",
            chr(0x2039) + "ADAPT",  # the slot every brief marks
        ):
            self.ok(f"hunt-brief.md holds {rule!r}", re.search(rule, brief))
        prompts = (PLUGIN / "references/prompts.md").read_text()
        for heading in ("§8 ", "§8b ", "§8c "):
            self.ok(f"prompts.md has ## {heading}", f"\n## {heading}" in prompts)
        b = prompts.split("\n## §8b ", 1)[-1]
        fixreg, check = b.split("\n## §8c ", 1) if "\n## §8c " in b else (b, "")
        self.ok("§8b names hunt-fixreg-", "hunt-fixreg-" in fixreg)
        self.ok("§8c names hunt-check-", "hunt-check-" in check)
        rows = [ln for ln in prompts.splitlines() if ln.startswith("|")]
        self.ok("the role table names hunt-", any("hunt-" in ln for ln in rows))

    def test_hunt_brief_measured_sections(self) -> None:
        """The three sections the second hunt trial measured, their evidence, cost."""
        # one project, two 5-hunter runs at one SHA, blind-regraded together (F111)
        refs = PLUGIN / "references"
        brief = (refs / "briefs/hunt-brief.md").read_text()
        order = (
            "## Ports and processes",
            "## Attack the boundaries",
            "## Build the harness",
            "## No early stop",
            "## Prove it or drop it",
        )
        at = [brief.find(f"\n{h}\n") for h in order]
        self.ok("hunt-brief.md holds each section", all(i >= 0 for i in at), at)
        self.ok("hunt-brief.md orders the sections", at == sorted(at), at)
        self.ok("hunt-brief.md labels a seam probe", "measured (seam:" in brief)
        modes = (refs / "failure-modes.md").read_text()
        self.ok("failure-modes.md has row F111", "\n| F111 |" in modes)
        costs = (refs / "costs.md").read_text().splitlines()
        self.ok(
            "costs.md has a 2026-11-19 hunt row",
            any(
                ln.startswith("|") and "unt" in ln and "2026-11-19" in ln
                for ln in costs
            ),
        )

    def test_hunt_routing_costs_and_evidence(self) -> None:
        """The hunt's routing row, its cost rows and its failure-mode rows exist."""
        refs = PLUGIN / "references"
        tasks = (refs / "tasks.md").read_text().splitlines()
        row = next((ln for ln in tasks if ln.startswith("| **A bug hunt**")), "")
        for name in ("hunt-brief.md", "§8b", "§8c"):
            self.ok(f"tasks.md's bug-hunt row names {name}", name in row, row)
        modes = (refs / "failure-modes.md").read_text()
        for n in ("F108", "F109", "F110"):
            self.ok(f"failure-modes.md has row {n}", f"\n| {n} |" in modes)
        costs = (refs / "costs.md").read_text().splitlines()
        self.ok(
            "costs.md prices the fix-regression check from 2026-11-26's readings",
            any(
                ln.startswith("|")
                and "fix-regression check" in ln
                and "2026-11-26" in ln
                for ln in costs
            ),
        )

    def test_help_is_the_whole_interface(self) -> None:
        """Every script's --help prints its whole docstring."""
        # shown only its docstring's first line, a lead read ~20k characters of the
        # scripts' source to learn their options (F84)
        for s in (
            "route_state.py",
            "push_guard.py",
            "criteria_check.py",
            "plan_lint.py",
            "scope_check.py",
            "test_check.py",
            "usage_report.py",
            "apply_markers.py",
            "decision_check.py",
            "dsp_monitor.py",
        ):
            doc = ast.get_docstring(ast.parse((SCRIPTS / s).read_text())) or ""
            last = doc.strip().splitlines()[-1].strip()
            out = self.py(s, "--help", merge=True).out
            self.ok(
                f"{s} --help prints its whole docstring",
                support.grep(out, last, F=True),
                last,
            )
        self.ok(
            "route_state.py --help says what the budget hold does headless",
            support.grep(self.py("route_state.py", "--help").out, "claude -p", F=True),
        )
        crit = self.py("criteria_check.py", "--help").out
        self.ok(
            "criteria_check.py --help names the file that holds a section",
            support.grep(crit, "<NN>-<slug>.md", F=True),
        )
        self.ok(
            "criteria_check.py --help shows the --test-re default",
            support.grep(crit, "__tests__", F=True),
        )

    def test_help_names_the_handoff_size_flagged(self) -> None:
        """route_state.py --help names the HANDOFF size the report flags."""
        from dsp_route import report

        said = (
            f"HANDOFF.md (or SESSION-HANDOFF.md) over {report.HANDOFF_MAX // 1000} KB"
        )
        helped = flat(self.py("route_state.py", "--help").out)
        self.ok(f"route_state.py --help says {said!r}", said in helped, helped[:400])

    @in_checkout
    def test_readme_tells_what_the_hook_shows(self) -> None:
        """README says the hook shows the recorded budget, not a wave's spend."""
        readme = (REPO / "README.md").read_text(encoding="utf-8")
        for gone in ("wave spend", "spend vs quota"):
            self.ok(f"README: no {gone!r}", gone not in readme)
        for said in (
            "route state changes, budget recorded",
            (
                "Route state and the recorded budget; a wave's dispatch held once its "
                "spend passes the ceiling of your budget grant, else 125% of the "
                "budget;"
            ),
        ):
            self.ok(f"README says {said!r}", said in readme)

    @in_checkout
    def test_monitor_switch_is_documented(self) -> None:
        """README, INSTALL.md and --help name the switch as switch.NAME spells it."""
        from dsp_route import record, switch  # the hook imports them lazily (TID253)

        readme = (REPO / "README.md").read_text(encoding="utf-8")
        events = "~/" + str(record.EVENTS.relative_to(Path.home()))
        for said in (switch.NAME, "POSIX hook shell", events, "opportunistic"):
            self.ok(f"README says {said!r}", said in readme)
        install = (REPO / "INSTALL.md").read_text(encoding="utf-8")
        self.ok(f"INSTALL.md says {switch.NAME}", switch.NAME in install)
        hooks = cast(
            "_HooksFile", json.loads((PLUGIN / "hooks/hooks.json").read_text())
        )["hooks"]
        entries = [(event, e.get("matcher")) for event, es in hooks.items() for e in es]
        names = {switch.NAME} | {event for event, _ in entries}
        names |= {m for _, m in entries if m and m != "*"}
        out = self.py("route_state.py", "--help").out
        fails = sorted(n for n in names if n not in out)
        self.ok(
            f"--help names the switch and {len(entries)} registrations: "
            f"{len(fails)} fails",
            entries and not fails,
            fails,
        )

    @in_checkout
    def test_install_monitor_command(self) -> None:
        """INSTALL.md's dsp-monitor function finds the enabled plugin and runs it."""
        install = (REPO / "INSTALL.md").read_text(encoding="utf-8")
        lines = install.split("\n")
        start = next(
            (i for i, ln in enumerate(lines) if ln == "    dsp_monitor() {"), 0
        )
        stop = next(
            (i for i, ln in enumerate(lines) if ln.startswith("Requires Py")), 0
        )
        end = next(
            (i for i in range(start, stop) if lines[i] and lines[i][:4] != "    "), stop
        )
        block = "\n".join(ln[4:] for ln in lines[start:end]).strip("\n")
        paragraph = "\n".join(lines[start:stop])
        self.ok(
            "INSTALL.md defines dsp_monitor() before its Requires line",
            0 < start < stop and block.startswith("dsp_monitor() {"),
            block,
        )
        for said in (
            "claude plugin list --json",
            "scripts/dsp_monitor.py",
            "alias dsp-monitor=dsp_monitor",
        ):
            self.ok(f"the POSIX block says {said!r}", said in block, block)
        self.ok(
            "INSTALL.md has the PowerShell form",
            "function dsp-monitor {" in paragraph,
        )
        found = [p for p in ("/home/", "/mnt/", "/Users/", "C:\\") if p in paragraph]
        self.ok(
            f"the Monitor blocks hold {len(found)} absolute paths", not found, found
        )

        bin_ = self.T / "bin"
        env = {"PATH": f"{bin_}:{self.env['PATH']}"}

        def stub(*, enabled: bool) -> None:
            plugins = [
                {"id": "other@skills-dir", "enabled": True, "installPath": "nowhere"},
                {
                    "id": "decision-spec-plan@skills-dir",
                    "version": "0",
                    "scope": "user",
                    "enabled": enabled,
                    "installPath": str(PLUGIN),
                },
            ]
            text = f"#!/bin/sh\ncat <<'EOF'\n{json.dumps(plugins)}\nEOF\n"
            self.chmod_x(self.write(bin_ / "claude", text))

        doc = ast.get_docstring(ast.parse((SCRIPTS / "dsp_monitor.py").read_text()))
        last = (doc or "").strip().splitlines()[-1].strip()
        stub(enabled=True)
        # dash expands an alias from the next line on; non-interactive bash never does
        for shell, call in (("sh", "dsp-monitor"), ("bash", "dsp_monitor")):
            r = self.run_([shell, "-c", f"{block}\n{call} --help"], env=env, merge=True)
            self.ok(
                f"{shell}: {call} --help prints dsp_monitor.py's --help",
                r.code == 0 and last in r.out,
                r.out,
            )
        stub(enabled=False)
        r = self.run_(["sh", "-c", f"{block}\ndsp-monitor --help"], env=env, merge=True)
        self.ok(
            f"no enabled plugin: {len(r.out.splitlines())} line, exit {r.code}",
            r.code == 1 and len(r.out.splitlines()) == 1,
            r.out,
        )

    @in_checkout
    def test_readme_states_the_monitor_boundary(self) -> None:
        """README's Monitor section says who can reach the monitor and what it shows."""
        readme = (REPO / "README.md").read_text(encoding="utf-8")
        head = re.search(r"^## Monitor$", readme, re.MULTILINE)
        section = ""
        if head:
            rest = readme[head.end() :]
            nxt = re.search(r"^## ", rest, re.MULTILINE)
            section = rest[: nxt.start()] if nxt else rest
        self.ok("README has a ## Monitor section", section.strip())
        text = " ".join(section.split())
        for said in (
            "`127.0.0.1`",
            "every local user's process on the loopback can connect",
            "On WSL2",
            "every Windows process reaches it through `localhost",
            "budget recorded",
        ):
            self.ok(f"README's Monitor section says {said!r}", said in text)
        nav = next((ln for ln in readme.splitlines() if "[Hooks](#hooks)" in ln), "")
        self.ok("README's nav links [Monitor](#monitor)", "[Monitor](#monitor)" in nav)

    @in_checkout
    def test_readme_layout_names_the_monitor_page(self) -> None:
        """README's Layout tree says scripts/ holds the monitor and its HTML page."""
        readme = (REPO / "README.md").read_text(encoding="utf-8")
        head = re.search(r"^## Layout$", readme, re.MULTILINE)
        rest = readme[head.end() :] if head else ""
        fence = re.search(r"^```\n(.*?)^```$", rest, re.MULTILINE | re.DOTALL)
        tree = fence.group(1).splitlines() if fence else []
        line = next((ln for ln in tree if ln.startswith("├── scripts/")), "")
        self.ok(f"Layout's scripts/ line: {line!r}", line, tree)
        for said in ("dsp_monitor", "HTML page"):
            self.ok(f"Layout's scripts/ line says {said!r}", said in line, line)

    @in_checkout
    def test_readme_publishes_no_outbound_after_the_browser_check(self) -> None:
        """README's Monitor section says the page requests nothing but its own server.

        Published only after a headless browser loaded every view and logged no other
        origin.
        """
        readme = (REPO / "README.md").read_text(encoding="utf-8")
        head = re.search(r"^## Monitor$", readme, re.MULTILINE)
        section = ""
        if head:
            rest = readme[head.end() :]
            nxt = re.search(r"^## ", rest, re.MULTILINE)
            section = rest[: nxt.start()] if nxt else rest
        text = " ".join(section.split())
        said = "requests nothing but its own server"
        self.ok(f"README's Monitor section says {said!r}", said in text, text)

    @in_checkout
    def test_push_texts_are_true(self) -> None:
        """The texts that describe the push say what the guard does (AC-P13-2-14).

        No superseded text came back, each replacement is there, `--help` names the
        host cases, the held forms, the stated limit and the deadline, and the deadline
        gates.md states is the one dsp_route/common.py owns.
        """
        texts: dict[Path, str] = {}

        def text(path: Path) -> str:
            if path not in texts:
                texts[path] = flat(path.read_text(encoding="utf-8"))
            return texts[path]

        for path, gone in SUPERSEDED:
            self.ok(f"{path.name}: no {gone!r}", flat(gone) not in text(path))
        n_gone = len(SUPERSEDED)
        self.ok(f"{n_gone} superseded texts", n_gone == SUPERSEDED_ROWS)
        for path, said in REPLACED:
            self.ok(f"{path.name} says {said!r}", flat(said) in text(path))
        self.ok(f"{len(REPLACED)} replacements", len(REPLACED) == REPLACED_ROWS)
        guard = flat(self.py("push_guard.py", "--help").out)
        for said in GUARD_HELP:
            self.ok(f"push_guard.py --help names {said!r}", said in guard)
        self.ok(f"{len(GUARD_HELP)} --help names", len(GUARD_HELP) == GUARD_HELP_ROWS)
        self.ok(
            "route_state.py --help names --install-pre-push",
            "--install-pre-push" in self.py("route_state.py", "--help").out,
        )
        n = hook_git_seconds()
        gates = text(PLUGIN / "references/gates.md")
        stated = [float(m[1]) for m in re.finditer(r"\b(\d+) s deadline", gates)]
        self.ok(
            f"gates.md states the deadline: {stated} = [{n:g}]",
            n > 0 and stated == [n],
        )
        self.ok(
            f"push_guard.py --help states a {n:g} s deadline",
            f"a {n:g} s deadline (`HOOK_GIT_SECONDS`" in guard,
        )

    def test_b0a_branch(self) -> None:
        """gates.md states the agent-prompt blind spot only where the count found one.

        AC-P13-2-18: with the count's verdict a pass, the section on Claude Code
        internals keeps its earlier bytes; not settled, it carries the two sentences.
        """
        gates = (PLUGIN / "references/gates.md").read_text(encoding="utf-8")
        internals = section(gates, "## What depends on Claude Code internals")
        if B0A_VERDICT == "pass":
            self.ok("the internals section keeps its bytes", internals == INTERNALS)
        else:
            self.ok(
                "the internals section states the blind spot",
                B0A_SENTENCES in flat(internals),
            )

    def test_skill_fits_a_compaction(self) -> None:
        """SKILL.md stays under its limit (SKILL_LIMIT says what a compaction keeps)."""
        # failure-modes F61: the limit keeps the file near the 5,000-token re-attach cap
        n = len((PLUGIN / "SKILL.md").read_text(encoding="utf-8"))
        self.ok(f"SKILL.md is {n} characters (limit {SKILL_LIMIT})", n <= SKILL_LIMIT)

    def test_skill_names_no_other_route(self) -> None:
        """AC-P14-4-38: SKILL.md asks for no other-route list `--activate` lacks."""
        skill = flat((PLUGIN / "SKILL.md").read_text(encoding="utf-8"))
        for gone in ("other active route", "`--activate` lists them"):
            self.ok(f"SKILL.md: no {gone!r}", gone not in skill)

    def test_skill_announcement_names_effort_high(self) -> None:
        """AC-P13-5-18: the announcement names the effort every dispatch carries."""
        skill = flat((PLUGIN / "SKILL.md").read_text(encoding="utf-8"))
        said = (
            "the session's model unless the role's row names another; "
            '`effort: "high"` on every dispatch'
        )
        self.ok(f"SKILL.md says {said!r}", said in skill)
        gone = "and effort unless the task calls for another pair"
        self.ok(f"SKILL.md: no {gone!r}", gone not in skill)

    @in_checkout
    def test_skill_limit_stated_once(self) -> None:
        """README, INSTALL and F61 state SKILL.md's limit as the test's constant.

        INSTALL and F61 also state the real cap: a compaction re-attaches a skill body
        capped at 5,000 tokens, never a cut at 20,000 characters.
        """
        stated = f"{SKILL_LIMIT:,} characters"
        fm = PLUGIN / "references/failure-modes.md"
        f61 = next(
            (
                ln
                for ln in fm.read_text(encoding="utf-8").splitlines()
                if "| F61 |" in ln
            ),
            "",
        )
        texts = {
            "README.md": (REPO / "README.md").read_text(encoding="utf-8"),
            "INSTALL.md": (REPO / "INSTALL.md").read_text(encoding="utf-8"),
            "F61": f61.rstrip(" |").rpartition(" | ")[2],  # its fix cell
        }
        for name, raw in texts.items():
            text = flat(raw)
            self.ok(f"{name} states {stated!r}", stated in text)
            self.ok(f"{name}: no '19,000 characters'", "19,000 characters" not in text)
            if name != "README.md":
                cap = "5,000 tokens"
                self.ok(f"{name} states {cap!r}", cap in text)
                self.ok(f"{name}: no 'at 20,000'", "at 20,000" not in text)
        self.ok(f"limit mirrors checked in {len(texts)} texts", texts)

    def test_a_failing_hook_lets_the_call_through(self) -> None:
        """No hooks.json entry carries `onFailure`: a hook that fails passes the call.

        A broken install would otherwise hold every Bash, Agent, file-edit and
        SendMessage call in every session.
        """
        hooks = cast(
            "_HooksFile", json.loads((PLUGIN / "hooks/hooks.json").read_text())
        )["hooks"]
        seen = 0
        for event, entries in hooks.items():
            for entry in entries:
                matcher = entry.get("matcher") or ""
                for h in entry["hooks"]:
                    seen += 1
                    self.ok(
                        f"{event} {matcher}: no onFailure", h.get("onFailure") is None
                    )
        self.ok(f"{seen} hooks read", seen > 0)

    def test_outward_text_is_one_rule(self) -> None:
        """AC-P13-4-21: one rule for the text the user's team reads, in tasks.md."""
        tasks = (PLUGIN / "references/tasks.md").read_text(encoding="utf-8")
        start = tasks.find("**Text the user's team reads**")
        para = flat(tasks[start : tasks.find("\n\n", start)]) if start >= 0 else ""
        self.ok("tasks.md lacks never several", "never several" not in tasks)
        default = "a review posts as one structured comment"
        self.ok(
            f"tasks.md names {default!r} exactly once",
            flat(tasks).count(default) == 1,
        )
        for said in (
            "the format the user named",
            "earlier posts",
            "one thread per finding",
            "The ask before you post it names its shape",
        ):
            self.ok(f"the outward-text paragraph names {said!r}", said in para, para)
        modes = (PLUGIN / "references/failure-modes.md").read_text(encoding="utf-8")
        row = next((ln for ln in modes.splitlines() if ln.startswith("| F106 |")), "")
        self.ok(f"the F106 row lacks {default!r}", row and default not in row, row)
        self.ok("the F106 row cites `tasks.md`", "`tasks.md`" in row, row)

    def test_outward_and_fit_texts(self) -> None:
        """AC-P13-3-20 (the --help leg): the outward texts say an unknown runs."""
        helped = flat(self.py("route_state.py", "--help").out)
        said = [
            s
            for s in re.split(r"(?<=\.) ", helped)
            if "lets a command it cannot read run" in s
        ]
        self.ok(
            "route_state.py --help names references/gates.md for the unknown pass",
            any("references/gates.md" in s for s in said),
            said,
        )
        self.ok("--help refuses no unknown", "refuses one it cannot read" not in helped)
        execution = flat(
            (PLUGIN / "references/execution.md").read_text(encoding="utf-8")
        )
        self.ok(
            "execution.md: a command it cannot read runs",
            "a command it cannot read runs, and a push stays the pre-push hook's"
            in execution
            and "refuses one it cannot read" not in execution,
        )
        self.ok(
            "execution.md lists no gh release verbs",
            "gh release create|delete|edit|upload" not in execution,
        )
        modes = (PLUGIN / "references/failure-modes.md").read_text(encoding="utf-8")
        rows = {
            ln.split(" | ")[0]: ln for ln in modes.splitlines() if ln.startswith("| F")
        }
        for rid, held, gone in (
            ("| F81", "the classes and limits are in `gates.md`", None),
            ("| F60", "÷ context per task finished", "÷ context per commit"),
            (
                "| F45",
                '`effort: "high"` on every dispatch',
                "the session's model and effort by default",
            ),
        ):
            row = rows.get(rid, "")
            self.ok(f"{rid} | holds {held!r}", held in row, row)
            if gone:
                self.ok(f"{rid} | lacks {gone!r}", row and gone not in row, row)

    def test_rulings_reach_the_plans(self) -> None:
        """AC-P13-4-20 (the plans' leg): plans, F90 and execution.md name rulings."""
        brief = flat(
            (PLUGIN / "references/briefs/plan-brief.md").read_text(encoding="utf-8")
        )
        self.ok(
            "plan-brief.md quotes each ruling the route records, `GR<n>`",
            "Quote beside it every gate ruling the route records (`GR<n>`" in brief,
        )
        modes = (PLUGIN / "references/failure-modes.md").read_text(encoding="utf-8")
        row = next((ln for ln in modes.splitlines() if ln.startswith("| F90 |")), "")
        self.ok(
            "the F90 row names the route's recorded ruling",
            "the route's recorded ruling" in row,
            row,
        )
        execution = flat(
            (PLUGIN / "references/execution.md").read_text(encoding="utf-8")
        )
        self.ok(
            "execution.md records a ruling with `--gate-rule <kind> --quote`",
            "--gate-rule <kind> --quote" in execution,
        )

    def test_published_interface(self) -> None:
        """AC-P13-4-23: --help names the flags that record the user's gate rulings.

        And the asked review's flag; push_guard.py's names the rulings and the review
        it reads.
        """
        helped = self.py("route_state.py", "--help").out
        for flag in ("--gate-rule", "--quote", "--gate-unrule", "--review"):
            self.ok(f"route_state.py --help names {flag}", f"{flag} " in helped)
        guard = flat(self.py("push_guard.py", "--help").out)
        for said in (
            "`ungated`",
            "`final:<check>`",
            "`git range-diff ",
            "`--review on`",
        ):
            self.ok(f"push_guard.py --help names {said}", said in guard)

    def test_seat_limit_is_the_one_holds_refuses_past(self) -> None:
        """AC-P13-4-18: execution.md and gates.md name holds.py's review-seat limit."""
        from dsp_route import holds  # the hook imports it lazily (TID253)

        said = f"past {holds.SEAT_LIMIT // 1000}k context"
        read = 0
        for name in ("execution.md", "gates.md"):
            text = flat((PLUGIN / "references" / name).read_text(encoding="utf-8"))
            read += 1
            self.ok(f"{name} names {said!r}", said in text)
        self.ok(f"{read} files read", read > 0)

    def test_pre_push_pair_texts(self) -> None:
        """The opt-in pre-push pair: prompt, exclusions, naming line and cost row."""
        refs = PLUGIN / "references"
        prompts = (refs / "prompts.md").read_text(encoding="utf-8")
        for said in (
            "## The pre-push pair",
            "`hunt-state-p<P>-push<n>`",
            "THE DOCUMENTS' OWN EXCLUSIONS",
            "a pre-push review's — before its push)",
        ):
            self.ok(f"prompts.md holds {said!r}", said in prompts)
        lead = flat((refs / "sins/lead.md").read_text(encoding="utf-8"))
        self.ok("sins/lead.md names §1e heading 5", "§1e heading 5" in lead)
        brief = (refs / "briefs/group-brief.md").read_text(encoding="utf-8")
        self.ok(
            "group-brief.md has the naming and language slot",
            "**Naming and language:** ‹ADAPT" in brief,  # noqa: RUF001 — a template slot
        )
        costs = (refs / "costs.md").read_text(encoding="utf-8").splitlines()
        self.ok(
            "costs.md prices the pre-push pair, unmeasured",
            any(
                ln.startswith("| Pre-push pair") and "unmeasured" in ln for ln in costs
            ),
        )
        execution = flat((refs / "execution.md").read_text(encoding="utf-8"))
        self.ok(
            "execution.md offers the pair below L",
            "**Below L, a review the user asks for may be the pre-push pair**"
            in execution,
        )
        modes = (refs / "failure-modes.md").read_text(encoding="utf-8")
        row = "\n| F113 |"
        self.ok("failure-modes.md has the pair's row", row in modes)
        skill = flat((PLUGIN / "SKILL.md").read_text(encoding="utf-8"))
        self.ok(
            "SKILL.md names the pair's flag",
            "(below L the user may pick two seats: `--review on`);" in skill,
        )

    @in_checkout
    def test_push_promise_names_its_exceptions(self) -> None:
        """AC-P13-4-19: SKILL.md and README name what a push passes without a gate."""
        text = (PLUGIN / "SKILL.md").read_text(encoding="utf-8")
        skill = flat(text)
        at = skill.find("push sends only commits a full gate passed")
        promise = skill[at : skill.find(". The seven sins", at)] if at >= 0 else ""
        for said in (
            "skipped",
            "`ungated`",
            "identical-patch rebase",
            "never its review",
            "near host",
            "`gates.md`",
        ):
            self.ok(
                f"SKILL.md's push sentence names {said!r}", said in promise, promise
            )
        self.ok(
            "SKILL.md's scripts row names the exceptions",
            "blocks a push no full gate passed, but for Stage 5's exceptions |" in text,
        )
        readme = (REPO / "README.md").read_text(encoding="utf-8")
        bullets = flat(readme).split("- **")
        bullet = next((b for b in bullets if b.startswith("No push without")), "")
        for said in ("skipped", "`ungated`", "has not run", "every patch is identical"):
            self.ok(f"README's push bullet names {said!r}", said in bullet, bullet)
        row = next(
            (
                ln
                for ln in readme.splitlines()
                if ln.startswith("| `push_guard.py --pre")
            ),
            "",
        )
        self.ok(
            "README's pre-push row names the identical-patch rebase",
            "identical-patch rebase" in row and "ungated" in row,
            row,
        )
        # 18,985 before this phase; +22 from the earlier tasks' texts, +229 from the
        # pair clause (+53), the push sentence (+146) and the scripts row (+30);
        # then -14 from the outward, quota and budget-hold edits
        self.ok(
            f"SKILL.md is {len(text)} characters",
            len(text) - 18_985 == 229 + 22 - 14,
        )
        ceiling = 19_300  # the release's ceiling the deltas were measured against
        self.ok(f"the limit is {ceiling:,}", ceiling == SKILL_LIMIT)

    @in_checkout
    def test_push_ask_names_what_the_gate_left_out(self) -> None:
        """AC-P13-4-20: the push's ask names the rulings, the rebase and the flag."""
        execution = (PLUGIN / "references/execution.md").read_text(encoding="utf-8")
        at = execution.find("**Outward actions are the user's.**")
        para = flat(execution[at : execution.find("\n\n", at)]) if at >= 0 else ""
        for said in (
            "`skip:`",
            "`ungated`",
            "identical-patch rebase",
            "verdict-unrouted",
        ):
            self.ok(f"execution.md's outward paragraph names {said!r}", said in para)
        readme = (REPO / "README.md").read_text(encoding="utf-8").splitlines()
        row = next(
            (ln for ln in readme if ln.startswith("| `route_state.py --hook`")), ""
        )
        for said in ("cannot read", "past 150k context"):
            self.ok(f"README's hook row names {said!r}", said in row, row)

    def test_pair_or_sins_question_is_written(self) -> None:
        """The pair paragraph asks the user's own question, and keeps no slot."""
        execution = (PLUGIN / "references/execution.md").read_text(encoding="utf-8")
        at = execution.find(
            "**Below L, a review the user asks for may be the pre-push pair**"
        )
        para = flat(execution[at : execution.find("\n\n", at)]) if at >= 0 else ""
        asked = (
            "ask once: "
            '"Review with the pre-push pair (two seats, ≈2M) or the full seven sins?"'
        )
        self.ok("the pair paragraph asks the user's question", asked in para, para)
        self.ok("the question ends on one terminal mark", f"{asked}." not in para, para)
        self.ok("the pair paragraph keeps no slot", at >= 0 and "‹COPY" not in para)  # noqa: RUF001

    @in_checkout
    def test_no_placeholder_ships(self) -> None:
        """AC-P13-4-22: every cited row is numbered and every copy slot filled.

        Template slots stay legal: the briefs' copy lines, the adapt and phase slots.
        """
        briefs = PLUGIN / "references/briefs"
        files = [
            p
            for p in [
                *(PLUGIN / "references").rglob("*"),
                *SCRIPTS.rglob("*"),
                PLUGIN / "SKILL.md",
                REPO / "README.md",
            ]
            if p.is_file()
            and not any(
                part == "__pycache__" or part.startswith(".")
                for part in p.relative_to(REPO).parts
            )
        ]
        self.ok(f"the scan read {len(files)} files", files)
        for path in files:
            text = path.read_text(encoding="utf-8")
            name = path.relative_to(REPO).as_posix()
            self.ok(f"{name} numbers every row it cites", "F‹" not in text)  # noqa: RUF001
            if briefs not in path.parents:
                self.ok(f"{name} fills every copy slot", "‹COPY:" not in text)  # noqa: RUF001
        modes = (PLUGIN / "references/failure-modes.md").read_text(encoding="utf-8")
        rows = re.findall(r"^\| (F\d+) \|", modes, re.MULTILINE)
        at = rows.index("F111") if "F111" in rows else len(rows)
        self.ok(
            "F112 and F113 follow F111",
            rows[at : at + 3] == ["F111", "F112", "F113"],
            rows[-4:],
        )


if __name__ == "__main__":
    _ = unittest.main()
