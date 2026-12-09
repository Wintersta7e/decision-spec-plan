# SPDX-License-Identifier: MIT
"""usage_report.py: what a round spent, by session, model, effort and task group.

--since and --until, --project-dir, units by model, efforts, --groups, the measured
group fit --budget prints, and which transcripts are a route's lead, agents and hook
sessions.
"""

import datetime as dt
import json
import re
import shutil
import unittest
from collections.abc import Iterable
from typing import TypedDict, cast

from typing_extensions import override

import support
from dsp_route import common
from support import RS, Result, crec, human, jline, peer, sent, ts, used

UR = support.SCRIPTS / "usage_report.py"
# argparse's exit code on an argument it cannot read
USAGE_ERROR = 2


class _Message(TypedDict):
    """The message of an assistant turn grec writes."""

    id: str
    model: str
    content: list[dict[str, object]]
    usage: dict[str, int]


class _Turn(TypedDict):
    """An assistant turn grec writes."""

    type: str
    timestamp: str
    requestId: str
    message: _Message


def rec(
    offset: float, request: str, model: str, tokens: int, entrypoint: str = ""
) -> str:
    """An assistant turn of model that read tokens from the cache, from entrypoint."""
    r: dict[str, object] = {
        "type": "assistant",
        "timestamp": ts(offset),
        "requestId": request,
        "message": {
            "id": request,
            "model": model,
            "content": [],
            "usage": {"cache_read_input_tokens": tokens},
        },
    }
    if entrypoint:
        r["entrypoint"] = entrypoint
    return jline(r)


def erec(offset: float, request: str, effort: str) -> str:
    """An assistant turn its request records at effort (none when empty)."""
    r: dict[str, object] = {
        "type": "assistant",
        "timestamp": ts(offset),
        "requestId": request,
        "message": {
            "id": request,
            "model": "claude-sonnet-5-5",
            "content": [],
            "usage": {"input_tokens": 1000},
        },
    }
    if effort:
        r["effort"] = effort
    return jline(r)


def grec(
    offset: float,
    request: str,
    tokens: int,
    content: Iterable[dict[str, object]] = (),
) -> str:
    """A task group's assistant turn at tokens of context, holding content."""
    turn: _Turn = {
        "type": "assistant",
        "timestamp": ts(offset),
        "requestId": request,
        "message": {
            "id": request,
            "model": "claude-opus-5-5",
            "content": list(content),
            "usage": {"cache_read_input_tokens": tokens},
        },
    }
    return jline(turn)


def tool(
    tool_id: str, name: str, command: str = "", args: dict[str, object] | None = None
) -> list[dict[str, object]]:
    """The content of a turn that calls tool name with command, or with args."""
    given = args if args is not None else {"command": command}
    return [{"type": "tool_use", "id": tool_id, "name": name, "input": given}]


def ckpt(
    tool_id: str,
    text: str,
    name: str = "Write",
    path: str = "lanes/p1-01-checkpoint.md",
) -> list[dict[str, object]]:
    """The content of a turn that writes text to a checkpoint with Write or Edit."""
    key = "content" if name == "Write" else "new_string"
    return tool(tool_id, name, args={"file_path": path, key: text})


def urec(offset: float, text: str) -> str:
    """A user record of text: the dispatch prompt, first in an agent's transcript."""
    return jline(
        {
            "type": "user",
            "timestamp": ts(offset),
            "message": {"role": "user", "content": text},
        }
    )


def denied(offset: float, tool_id: str) -> str:
    """The tool result of a call a hook denied."""
    return jline(
        {
            "type": "user",
            "timestamp": ts(offset),
            "message": {
                "role": "user",
                "content": [
                    {
                        "type": "tool_result",
                        "tool_use_id": tool_id,
                        "is_error": True,
                        "content": "PreToolUse:Bash hook error: denied",
                    }
                ],
            },
        }
    )


def compact(offset: float) -> str:
    """The summary record a compaction writes."""
    return jline(
        {
            "type": "user",
            "timestamp": ts(offset),
            "isCompactSummary": True,
            "message": {"role": "user", "content": "This session is being continued"},
        }
    )


def endturn(offset: float) -> str:
    """An assistant turn that ends the lead's turn."""
    return jline(
        {
            "type": "assistant",
            "timestamp": ts(offset),
            "message": {
                "id": "e",
                "stop_reason": "end_turn",
                "content": [{"type": "text", "text": "ok"}],
            },
        }
    )


def auq(offset: float, question: str) -> str:
    """The user's answer to question, asked with AskUserQuestion."""
    said = f'Your questions have been answered: "{question}"="Yes"'
    return jline(
        {
            "type": "user",
            "timestamp": ts(offset),
            "toolUseResult": {
                "questions": [{"question": question}],
                "answers": {question: "Yes"},
            },
            "message": {
                "role": "user",
                "content": [
                    {"type": "tool_result", "tool_use_id": "q", "content": said}
                ],
            },
        }
    )


FIT_READS_NO_SDK = """import pathlib, sys; sys.path.insert(0, sys.argv[1])
from dsp_route import budget, transcript
def read(*a): raise SystemExit("sdk sessions read")
transcript.sdk_transcripts = read
marker = pathlib.Path(sys.argv[2])
print(budget.measured_fit(marker, None)["tasks"])
print(budget.measured_fit(marker, "p1-01")["source"])
print(budget.measured_fit(pathlib.Path(sys.argv[3]), None)["line"])"""
# a call of the re module, in source text
RE_CALL = re.compile(r"\bre\.\w+\(")

# the budget hold's spend of a route's leads, in millions
SPEND = """import pathlib, sys; sys.path.insert(0, sys.argv[1])
from dsp_route import holds
leads = [pathlib.Path(p) for p in sys.argv[3:]]
print(f"{holds.spend(leads, sys.argv[2], '1') / 1e6:.1f}")"""


def slug(path: object) -> str:
    """The transcript dir name Claude Code gives a working directory."""
    return re.sub(r"[^A-Za-z0-9]", "-", str(path))


class UsageReport(support.Route):
    """usage_report.py on the route's lead and on transcripts written for each check."""

    @override
    @classmethod
    def setUpClass(cls) -> None:
        """Write the lead transcripts the report reads."""
        super().setUpClass()
        reg = cls.HOME / ".claude/dsp-routes"
        # the --main section's s9 copy of the route, and the lead transcripts the budget
        # and two-routes sections wrote: the lead's own records, in the order they were
        # written
        _ = shutil.copy(reg / "s1.json", reg / "s9.json")
        p = cls.HOME / ".claude/projects/p"
        _ = cls.write(p / "s9.jsonl", "")
        cls.append(p / "s9.jsonl", human(1), human(2), used(2, "u9", 5000000))
        _ = cls.write(cls.LEAD, "")
        cls.append(
            cls.LEAD,
            human(-3600),
            peer(1),
            human(1),
            *(sent(2, f"t{i}", f"exec-p1-0{i}-a") for i in range(1, 5)),
            sent(2, "t5", "exec-p1-05-a"),
            human(1),
            used(2, "u1", 11000),
            used(2, "u2", 2000),
            human(2),
            human(3),
            endturn(-2),
            human(-1),
            auq(-1, "Which lane runs first, p1-01 or p1-02?"),
            auq(-1, "Wave w5: ≈50M for 9 exec- agents — go ahead?"),
            endturn(0),
            human(3),
        )
        _ = cls.write(p / "s5.jsonl", human(1) + "\n")

    def usage(self, *args: object, merge: bool = True) -> Result:
        """usage_report.py on args, stderr merged into its output unless not merge."""
        return self.py(UR, *args, merge=merge)

    def test_usage_report(self) -> None:
        """Windows, project dirs, units, efforts, task groups and the budget's fit."""
        self.since_and_project_dir()
        self.units_and_efforts()
        self.task_groups()
        self.budget_fit()

    def since_and_project_dir(self) -> None:
        """--since in any offset, an unreadable --since, and --project-dir."""
        home = self.HOME
        pdir = home / ".claude/projects/p"
        r = self.usage("s1", "--project-dir", pdir)
        self.ok(
            "usage_report without --since",
            r.code == 0 and support.grep(r.out, "^lead .*turns=   2"),
            r.out,
        )
        z = ts(-600)
        o = (
            dt.datetime.fromisoformat(z)
            .astimezone(dt.timezone(dt.timedelta(hours=2)))
            .isoformat()
        )

        def lead_line(since: str) -> str:
            out = self.usage(
                "s1", "--project-dir", pdir, "--since", since, merge=False
            ).out
            return "\n".join(ln for ln in out.split("\n") if ln.startswith("lead"))

        a, b = lead_line(z), lead_line(o)
        self.ok(
            f"usage_report --since {o} counts as {z}",
            a == b and support.grep(a, "turns=   2"),
            f"{a} | {b}",
        )
        r = self.usage("s1", "--project-dir", pdir, "--since", "yesterday")
        self.ok(
            "usage_report refuses an unparseable --since",
            r.code == USAGE_ERROR and support.grep(r.out, "argument --since"),
            r.out,
        )
        # --project-dir naming the project itself, as a lead did (live)
        proj = self.T / "proj.x"
        proj.mkdir()
        sproj = home / ".claude/projects" / re.sub(r"[^A-Za-z0-9]", "-", str(proj))
        sproj.mkdir(parents=True)
        _ = shutil.copy(self.LEAD, sproj)
        r = self.usage("s1", "--project-dir", proj)
        self.ok(
            "usage_report --project-dir of the project reads its transcripts",
            r.code == 0 and support.grep(r.out, "^lead .*turns=   2"),
            r.out,
        )
        self.rm(proj, sproj)

    def units_and_efforts(self) -> None:
        """The units by model, hook sessions up to the round's end, and agent efforts.

        Hook sessions count only up to the round's last record or --until.
        """
        udir = self.HOME / ".claude/projects/u"
        udir.mkdir(parents=True)
        self.append(
            udir / "u1.jsonl",
            rec(-100, "q1", "claude-opus-5-5", 10000000),
            rec(-90, "q2", "claude-sonnet-5-5", 20000000),
            rec(-50, "q3", "claude-haiku-5-5", 24000000),
        )
        self.append(
            udir / "u2.jsonl",
            rec(-60, "k1", "claude-opus-5-5", 4000000, "sdk-ts"),
            rec(100, "k2", "claude-opus-5-5", 10000000, "sdk-ts"),
        )
        out = self.usage("u1", "--project-dir", udir).out
        self.ok(
            "usage_report: units by model, hook sessions up to the round's end",
            support.grep(
                out, "^total 1.5M = lead 1.3M + 0 agents 0.0M + 1 hook sessions 0.2M"
            ),
            out,
        )
        out = self.usage("u1", "--project-dir", udir, "--until", ts(-55)).out
        self.ok(
            "usage_report --until",
            support.grep(
                out, "^total 1.2M = lead 1.0M + 0 agents 0.0M + 1 hook sessions 0.2M"
            ),
            out,
        )
        # each agent's effort as its requests record it, a change mid-run included
        self.append(udir / "u3.jsonl", erec(-30, "e0", "xhigh"))
        sub = udir / "u3/subagents"
        sub.mkdir(parents=True)
        self.append(
            sub / "agent-ax.jsonl",
            erec(-20, "e1", "high"),
            erec(-10, "e2", "xhigh"),
            erec(-5, "e3", "high"),
        )
        self.append(sub / "agent-ay.jsonl", erec(-20, "e4", ""))
        out = self.usage("u3", "--project-dir", udir).out
        self.ok(
            "usage_report prints each agent's effort",
            support.grep(out, "^lead .* effort xhigh$")
            and support.grep(out, "^agent .*claude-sonnet-5-5 *high/xhigh  *agent-ax$")
            and support.grep(out, "^agent .*claude-sonnet-5-5 *-  *agent-ay$"),
            out,
        )
        self.ok(
            "AC-P13-5-17: a mid-run change and no effort are not at high",
            support.grep(out, "^effort 2 of 2 agents not at high: agent-ax, agent-ay$"),
            out,
        )
        for session, efforts in (("u4", ("medium", "", "high")), ("u5", ("high",) * 3)):
            self.append(udir / f"{session}.jsonl", erec(-30, f"{session}l", "high"))
            (udir / session / "subagents").mkdir(parents=True)
            for i, effort in enumerate(efforts):
                self.append(
                    udir / session / "subagents" / f"agent-a{i}.jsonl",
                    *(erec(-20 + k, f"{session}{i}{k}", effort) for k in range(3 - i)),
                )
        out = self.usage("u4", "--project-dir", udir, "--top", "1").out
        self.ok(
            "AC-P13-5-17: every agent counted, --top 1 or not, named in printed order",
            support.grep(out, "^effort 2 of 3 agents not at high: agent-a0, agent-a1$"),
            out,
        )
        out = self.usage("u5", "--project-dir", udir).out
        self.ok(
            "every agent at high: none named",
            support.grep(out, "^effort 0 of 3 agents not at high$"),
            out,
        )

    def task_groups(self) -> None:
        """--groups: a task group's context at its first edit, its peak and tasks.

        It also prints how many tasks fit under the 200k stop (F60, F75); any other
        exec- agent is listed with no task count (AC-P13-5-10).
        """
        gproj = self.HOME / ".claude/projects/g"
        g1 = gproj / "g1/subagents"
        g1.mkdir(parents=True)
        self.append(gproj / "g1.jsonl", grec(-700, "l1", 1000))
        commit = tool("t2", "Bash", "git add a && git commit -m x")
        self.append(
            g1 / "agent-e1.jsonl",
            urec(-610, "You are task group exec-p1-01-g1. Your tasks: 1, 2."),
            grec(-600, "e1", 30000),
            grec(-500, "e2", 80000, tool("t1", "Edit")),
            grec(-400, "e3", 120000, commit),
            grec(-400, "e3", 120000, commit),  # a streamed copy
            grec(-300, "e4", 160000, tool("t3", "Bash", "git -C /w commit -m y")),
            grec(-250, "e6", 170000, ckpt("t8", "Next task: 3\nFinal SHA: 1a2b3c\n")),
            grec(-240, "e5", 190000, tool("t4", "Bash", "git log")),
        )
        _ = self.write(
            g1 / "agent-e1.meta.json",
            '{"name":"exec-p1-01-g1","agentType":"dsp-deep"}\n',
        )
        # an integrator, its dispatch naming a task: listed, outside every median
        self.append(
            g1 / "agent-e2.jsonl",
            urec(-210, "You are the wave integrator. Your tasks: 1."),
            grec(-200, "w1", 50000, tool("t5", "Write")),
            grec(-100, "w2", 60000, tool("t6", "Bash", "git commit -m m")),
        )
        _ = self.write(
            g1 / "agent-e2.meta.json", '{"name":"exec-wave1","agentType":"dsp-deep"}\n'
        )
        out = self.usage("g1", "--project-dir", gproj, "--groups").out
        self.ok(
            "usage_report --groups",
            support.grep(
                out,
                "^group  exec-p1-01-g1 .*first-edit=  80k  peak= 190k  tasks= 2  "
                "per-task=  55k  compacted=0 +6 min",
                E=True,
            )
            and support.grep(
                out,
                "^group  exec-wave1 .*first-edit=  50k  peak=  60k  tasks=-  "
                "per-task=    -  compacted=0 ",
            )
            and support.grep(
                out,
                "^groups 1: median 6 min, 0.0M; first edit at 80k, "
                "+55k context per task: about 2 tasks fit under 200k; "
                "0 of 1 groups finished no task (0 peaked past 200k, 0 compacted)$",
            ),
            out,
        )
        r = self.usage("g1", "--project-dir", gproj, "--groups", "3")
        self.ok(
            "usage_report --groups takes no count",
            r.code == USAGE_ERROR and support.grep(r.out, "unrecognized arguments: 3"),
            r.out,
        )
        # a turn after a gap past the cache's 5 minutes that writes the whole prompt
        # again: a 10-minute wait loop cost 38.0M of one window's agent spend so (F92)
        rewrite = cast("_Turn", json.loads(grec(-1300, "r2", 0)))
        rewrite["message"]["usage"] = {"cache_creation_input_tokens": 100000}
        self.append(
            g1 / "agent-e3.jsonl",
            grec(-1700, "r1", 90000, tool("t7", "Edit")),
            jline(rewrite),
            grec(-1250, "r3", 100000),
        )
        _ = self.write(
            g1 / "agent-e3.meta.json",
            '{"name":"exec-p1-02-g1","agentType":"dsp-deep"}\n',
        )
        out = self.usage("g1", "--project-dir", gproj, "--groups").out
        self.ok(
            "usage_report counts the cache rewrites after a gap past 5 minutes",
            support.grep(out, "^group  exec-p1-02-g1 .* rewrites=1$")
            and support.grep(out, "^group  exec-p1-01-g1 .* rewrites=0$")
            and support.grep(
                out, "^cache +0.1M  1 agent turns wrote the whole prompt", E=True
            ),
            out,
        )
        (g1 / "agent-e3.jsonl").unlink()
        (g1 / "agent-e3.meta.json").unlink()

    def budget_fit(self) -> None:
        """--budget prints that measure where the lead prices the wave (F60, F75)."""
        tmp = self.T
        m = self.marker()
        m["budgets"] = []
        _ = self.write(tmp / "gm.json", json.dumps(m))
        reg = self.HOME / ".claude/dsp-routes/g1.json"
        _ = self.write(
            reg,
            jline({"marker": str(tmp / "gm.json"), "planning_dir": str(self.P)}) + "\n",
        )

        def budget(*args: str) -> str:
            return self.py(RS, "--budget", *args, session="g1", merge=True).out

        out = budget("wg", "--estimate", "5", "--groups", "3", "--tasks", "9")
        self.ok(
            "--budget prints the route's measured group fit "
            "and the groups the tasks need",
            support.grep(
                out, "^measured fit: about 2 tasks a group (this route's 1 group)$"
            )
            and support.grep(out, "9 tasks need at least 5 task groups, not 3"),
            out,
        )
        out = budget("wg2", "--estimate", "5", "--groups", "6", "--tasks", "9")
        self.ok(
            "--budget with enough groups only prints the fit",
            support.grep(out, "about 2 tasks a group")
            and not support.grep(out, "need at least"),
            out,
        )
        # AC-P13-5-4: --budget's N is the report's N, from one fit function
        report = self.usage(
            "g1", "--project-dir", self.HOME / ".claude/projects/g", "--groups"
        )
        mine = re.findall(r"about (\d+) tasks a group", out)
        theirs = re.findall(r"about (\d+) tasks? fits?", report.out)
        self.ok(
            f"--budget's fit {mine} is usage_report's {theirs}",
            mine and mine == theirs,
            report.out,
        )
        source = (support.SCRIPTS / "dsp_route/budget.py").read_text(encoding="utf-8")
        parsed = len(RE_CALL.findall(source)) + source.count('"about ')
        self.ok(
            f"budget.py parses no printed fit: {parsed} re calls or about literals",
            parsed == 0,
        )
        # a second route in the project, with no group yet, is sized on the first's
        _ = self.write(tmp / "gm7.json", json.dumps(m))
        reg7 = self.HOME / ".claude/dsp-routes/g7.json"
        _ = self.write(reg7, jline({"marker": str(tmp / "gm7.json")}) + "\n")
        self.append(self.HOME / ".claude/projects/g/g7.jsonl", grec(-50, "l7", 1000))
        # the fit reads task groups only: a scan of every hook session per transcript
        # took 54 s
        out = self.run_(
            [
                support.PY,
                "-c",
                FIT_READS_NO_SDK,
                support.SCRIPTS,
                tmp / "gm.json",
                tmp / "gm7.json",
            ],
            merge=True,
        ).out
        self.ok(
            "--budget's fit never reads the hook sessions; a lane's fit is its own, a "
            "new route's the earlier groups'",
            out
            == "2\nthis lane's 1 group\nmeasured fit: about 2 tasks a group (prior: "
            "newest 1 group of earlier routes)",
            out,
        )
        self.rm(reg, reg7, self.HOME / ".claude/projects/g/g7.jsonl")

    def groups_of(self, project: str, agents: dict[str, list[str]]) -> str:
        """usage_report.py --groups on a lead whose subagents are {name: records}."""
        proj = self.HOME / ".claude/projects" / project
        sub = proj / project / "subagents"
        sub.mkdir(parents=True)
        self.append(proj / f"{project}.jsonl", grec(-900, f"{project}l", 1000))
        for i, (name, records) in enumerate(agents.items()):
            self.append(sub / f"agent-{project}{i}.jsonl", *records)
            meta = jline({"name": name, "agentType": "dsp-deep"})
            _ = self.write(sub / f"agent-{project}{i}.meta.json", meta + "\n")
        return self.usage(project, "--project-dir", proj, "--groups").out

    def test_task_count_ignores_commit_calls(self) -> None:
        """AC-P13-5-1: a denied commit, an amend pair and a script count no task."""
        out = self.groups_of(
            "c1",
            {
                "exec-p1-03-g1": [
                    urec(-700, "Plan: plans/p1-03.md. Your tasks: 3, 4, 5. Go."),
                    grec(-690, "c1a", 30000, tool("c1", "Edit", args={})),
                    grec(-680, "c1b", 40000, tool("c2", "Bash", "git commit -m x")),
                    denied(-679, "c2"),
                    grec(-670, "c1c", 50000, tool("c3", "Bash", "git commit -m a")),
                    grec(
                        -660,
                        "c1d",
                        60000,
                        tool("c4", "Bash", "git commit --amend --no-edit"),
                    ),
                    grec(
                        -650,
                        "c1e",
                        70000,
                        tool("c5", "Bash", "python3 - <<'EOF'\ngit commit -m s\nEOF"),
                    ),
                    grec(-640, "c1f", 90000, ckpt("c6", "Next task: 4\n")),
                    grec(-630, "c1g", 100000, ckpt("c7", "Next task: 5", "Edit")),
                    grec(
                        -620,
                        "c1h",
                        110000,
                        ckpt("c8", "notes\n", path="lanes/notes-checkpoint.md"),
                    ),
                ]
            },
        )
        self.ok(
            "usage_report --groups counts plan tasks, not commit calls",
            support.grep(
                out,
                "^group  exec-p1-03-g1 .*first-edit=  30k  peak= 110k  tasks= 2  "
                "per-task=  40k  compacted=0 ",
            ),
            out,
        )

    def test_task_count_reads_the_dispatch_list(self) -> None:
        """AC-P13-5-2: tasks run out of order, `none`, and a dispatch with no list."""

        def group(n: int, dispatch: str, *records: str) -> list[str]:
            edit = grec(-690, f"d{n}a", 30000, tool(f"d{n}", "Edit", args={}))
            return [urec(-700, dispatch), edit, *records]

        def next_task(n: int, value: str) -> str:
            return grec(-600, f"d{n}b", 50000, ckpt(f"d{n}c", f"Next task: {value}"))

        out = self.groups_of(
            "d1",
            {
                "exec-p1-04-g1": group(1, "Your tasks: 5, 3, 4.", next_task(1, "4")),
                "exec-p1-04-g2": group(2, "Your tasks: 5, 3, 4.", next_task(2, "None")),
                "exec-p1-04-g3": group(3, "Run tasks 3 to 5.", next_task(3, "none")),
                "exec-p1-04-g4": group(4, "Your tasks: 3, 5.", next_task(4, "4")),
                "exec-x-fixes": group(5, "Your tasks: 3.", next_task(5, "none")),
            },
        )
        self.ok(
            "usage_report --groups counts the dispatch's tasks before the next one",
            support.grep(out, "^group  exec-p1-04-g1 .* tasks= 2  ")
            and support.grep(out, "^group  exec-p1-04-g2 .* tasks= 3  ")
            and support.grep(out, "^group  exec-p1-04-g3 .* tasks=-  ")
            and support.grep(out, "^group  exec-p1-04-g4 .* tasks= 1  ")
            and support.grep(out, "^group  exec-x-fixes .* tasks=-  ")
            and support.grep(out, "^groups 3: "),
            out,
        )

    def test_groups_that_finished_no_task(self) -> None:
        """AC-P13-5-3: no-task, compacted and past-the-stop groups are counted."""

        def group(n: int, peak: int, *records: str) -> list[str]:
            edit = grec(-690, f"f{n}a", 40000, tool(f"f{n}", "Edit", args={}))
            top = grec(-680, f"f{n}b", peak)
            return [urec(-700, "Your tasks: 1, 2."), edit, top, *records]

        out = self.groups_of(
            "f1",
            {
                "exec-p1-05-g1": group(1, 90000),
                "exec-p1-05-g2": group(
                    2,
                    150000,
                    compact(-670),
                    grec(-660, "f2c", 60000, ckpt("f2d", "Next task: 2")),
                ),
            },
        )
        self.ok(
            "usage_report --groups counts the groups that finished no task",
            support.grep(out, "^group  exec-p1-05-g1 .* tasks= 0  per-task=    -  ")
            and support.grep(out, "^group  exec-p1-05-g2 .* tasks= 1 .* compacted=1 ")
            and support.grep(
                out,
                "; first edit at 40k, +110k context per task: about 1 task fits under "
                "200k; 1 of 2 groups finished no task (0 peaked past 200k, 1 "
                "compacted)$",
            ),
            out,
        )
        out = self.groups_of(
            "f2",
            {
                "exec-p1-06-g1": group(
                    3, 210000, grec(-660, "f3c", 80000, ckpt("f3d", "Next task: 2"))
                ),
                "exec-p1-06-g2": group(
                    4, 100000, grec(-660, "f4c", 80000, ckpt("f4d", "Next task: none"))
                ),
            },
        )
        self.ok(
            "usage_report --groups: every group finished a task",
            support.grep(
                out,
                "; 0 of 2 groups finished no task (1 peaked past 200k, 0 compacted)$",
            ),
            out,
        )

    def test_fit_under_one_task(self) -> None:
        """AC-P14-4-17: a fit of zero tasks reads "under one task", never "about 0"."""
        out = self.groups_of(
            "u1",
            {
                "exec-p1-07-g1": [
                    urec(-700, "Your tasks: 1, 2."),
                    grec(-690, "u1a", 190000, tool("u1", "Edit", args={})),
                    grec(-680, "u1b", 230000),
                    grec(-660, "u1c", 200000, ckpt("u1d", "Next task: 2")),
                ],
            },
        )
        self.ok(
            "usage_report --groups: a fit under one task",
            "+40k context per task: under one task fits under 200k" in out
            and "about 0 tasks" not in out,
            out,
        )

    def test_doc_groups_stay_out_of_the_fit(self) -> None:
        """AC-P14-4-21: a group of [doc] tasks is listed, marked, and not measured."""
        out = self.groups_of(
            "dg",
            {
                "exec-p1-08-g1": [
                    urec(-700, "Your tasks: 1, 2."),
                    grec(-690, "dga", 40000, tool("dg1", "Edit", args={})),
                    grec(-680, "dgb", 80000, ckpt("dgc", "Next task: 3")),
                ],
                "exec-p1-08-g2": [
                    urec(
                        -600,
                        "Your tasks: 3, 4, 5, 6, 7. Each is a [doc] task: prose only.",
                    ),
                    grec(-590, "dgd", 40000, tool("dg2", "Edit", args={})),
                    grec(-580, "dge", 60000, ckpt("dgf", "Next task: none")),
                ],
            },
        )
        self.ok(
            "usage_report --groups: the code group alone sizes the fit",
            "+20k context per task: about 8 tasks fit under 200k" in out,
            out,
        )
        self.ok(
            "usage_report --groups: a doc group's line ends doc, a code group's not",
            support.grep(out, "^group  exec-p1-08-g2 .* doc$")
            and not support.grep(out, "^group  exec-p1-08-g1 .* doc$"),
            out,
        )


class HookSessions(support.Sandbox):
    """Which transcripts are a route's leads, and which the running session's own.

    A route's other headless lead is a lead, a project named alike is not a worktree,
    and with no session id the running session's own transcript.
    """

    def test_leads_and_hook_sessions(self) -> None:
        """A second lead counts as lead; hook sessions and a look-alike do not."""
        tmp, home = self.T, self.HOME
        tab = self.init_repo(tmp / "tab")
        _ = self.git(
            "-C", tab, "worktree", "add", "-q", tmp / "tab-p1-01", "-b", "p1-01"
        )
        _ = self.git("init", "-q", "-b", "main", tmp / "tab-v2")
        projects = home / ".claude/projects"
        for d in ("-t-tab", "-t-tab-p1-01", "-t-tab-v2"):
            (projects / d).mkdir(parents=True)
        self.append(
            projects / "-t-tab/lead.jsonl",
            crec(-100, "a1", 1000000, str(tab)),
            crec(-50, "a2", 1000000, str(tab)),
        )
        self.append(
            projects / "-t-tab/lead2.jsonl",
            crec(-80, "b1", 5000000, str(tab), "sdk-cli"),
        )
        _ = self.write(home / ".claude/dsp-routes/lead2.json", "{}\n")
        self.append(
            projects / "-t-tab-p1-01/hook.jsonl",
            crec(-80, "c1", 2000000, str(tmp / "tab-p1-01"), "sdk-ts"),
        )
        self.append(
            projects / "-t-tab-v2/other.jsonl",
            crec(-80, "d1", 7000000, str(tmp / "tab-v2"), "sdk-py"),
        )
        self.touch(projects / "-t-tab/lead.jsonl", -60)
        out = self.py(UR, "lead", "--project-dir", projects / "-t-tab", merge=True).out
        self.ok(
            "usage_report: hook sessions are neither a route's lead "
            "nor another project",
            support.grep(
                out, "^total 4.0M = lead 2.0M + 0 agents 0.0M + 1 hook sessions 2.0M"
            ),
            out,
        )
        out = self.py(
            UR, "--project-dir", projects / "-t-tab", session="lead", merge=True
        ).out
        self.ok(
            "usage_report without a session id reports the running session",
            support.grep(out, "^session lead "),
            out,
        )
        (home / ".claude/dsp-routes/lead2.json").unlink()

    def test_lead_outside_its_repository(self) -> None:
        """A lead run from outside the repo counts the repo's and worktrees' hooks.

        Two leads ran from a directory in no repository: their hook sessions ran in the
        repository and its worktrees, and the report counted none of them.
        """
        tmp, home = self.T, self.HOME
        tab = self.init_repo(tmp / "repo")
        _ = self.git(
            "-C", tab, "worktree", "add", "-q", tmp / "repo-p1-01", "-b", "p1-01"
        )
        _ = self.git("init", "-q", "-b", "main", tmp / "repo-v2")
        hub = tmp / "hub"
        hub.mkdir()
        projects = home / ".claude/projects"
        lead = projects / slug(hub) / "lead.jsonl"
        lead2 = projects / slug(tab) / "lead2.jsonl"
        for d in ("", "-p1-01", "-v2"):
            (projects / (slug(tab) + d)).mkdir(parents=True)
        lead.parent.mkdir(parents=True)
        self.append(
            lead,
            crec(-100, "a1", 1000000, str(hub)),
            crec(-50, "a2", 1000000, str(hub)),
        )
        self.append(
            lead2,
            crec(-100, "b1", 1000000, str(tab)),
            crec(-40, "b2", 1000000, str(tab)),
        )
        self.append(
            projects / slug(tab) / "hook.jsonl",
            crec(-80, "c1", 2000000, str(tab), "sdk-ts"),
        )
        self.append(
            projects / slug(tab) / "human.jsonl",
            crec(-80, "c2", 5000000, str(tab)),
        )
        self.append(
            projects / (slug(tab) + "-p1-01") / "hook.jsonl",
            crec(-80, "c3", 3000000, str(tmp / "repo-p1-01"), "sdk-cli"),
        )
        self.append(
            projects / (slug(tab) + "-v2") / "other.jsonl",
            crec(-80, "c4", 7000000, str(tmp / "repo-v2"), "sdk-py"),
        )
        marker = jline({"marker": str(tab / ".git/dsp-route-0123456789.json")})
        for name in ("lead", "lead2"):
            _ = self.write(home / f".claude/dsp-routes/{name}.json", marker + "\n")
        want = "^total 7.0M = lead 2.0M + 0 agents 0.0M + 2 hook sessions 5.0M"
        out = self.py(UR, "lead", "--project-dir", lead.parent, merge=True).out
        self.ok(
            "usage_report: a registered lead outside its repository counts the "
            "repository's hook sessions",
            support.grep(out, want),
            out,
        )
        # the route's two leads count each hook session once
        out = self.run_(
            [support.PY, "-c", SPEND, support.SCRIPTS, ts(-200), lead, lead2],
            merge=True,
        ).out
        self.ok("the budget's spend counts a hook session once", out == "9.0", out)
        for name in ("lead", "lead2"):
            (home / f".claude/dsp-routes/{name}.json").unlink()
        out = self.py(
            UR, "lead", "--project-dir", lead.parent, "--repo", tab, merge=True
        ).out
        self.ok(
            "usage_report --repo counts that repository's hook sessions",
            support.grep(out, want),
            out,
        )

    def test_removed_worktrees(self) -> None:
        """A removed worktree inside the checkout counts; a removed sibling does not.

        A wave removes its worktrees, so their hook sessions stopped counting after
        the cleanup. A gone directory beside the checkout may have been another clone.
        """
        tmp, home = self.T, self.HOME
        repo = self.init_repo(tmp / "gone")
        projects = home / ".claude/projects"
        lead = projects / slug(repo) / "lead.jsonl"
        lead.parent.mkdir(parents=True)
        self.append(
            lead,
            crec(-100, "a1", 1000000, str(repo)),
            crec(-50, "a2", 1000000, str(repo)),
        )
        inside, beside = repo / ".dev/wt-x", tmp / "gone-x"
        _ = self.write(
            projects / slug(inside) / "hook.jsonl",
            crec(-80, "c1", 2000000, str(inside), "sdk-ts") + "\n",
        )
        _ = self.write(
            projects / slug(beside) / "hook.jsonl",
            crec(-80, "c2", 3000000, str(beside), "sdk-ts") + "\n",
        )
        out = self.py(UR, "lead", "--project-dir", lead.parent, merge=True).out
        self.ok(
            "usage_report: a removed worktree's hook sessions count only inside "
            "the checkout",
            support.grep(
                out, "^total 4.0M = lead 2.0M + 0 agents 0.0M + 1 hook sessions 2.0M"
            ),
            out,
        )


class ContextStop(support.Sandbox):
    """The 200k context stop the hook and the report read is one constant."""

    def test_context_stop_has_one_owner(self) -> None:
        """AC-P13-5-12: one CONTEXT_STOP assignment, in common.py, read by both."""
        assign = re.compile(r"^\s*CONTEXT_STOP\s*(:\s*\w+\s*)?=(?!=)", re.MULTILINE)
        paths = sorted(support.SCRIPTS.rglob("*.py"))
        files = [
            p.relative_to(support.SCRIPTS).as_posix()
            for p in paths
            if assign.search(p.read_text(encoding="utf-8"))
        ]
        n = len(files)
        self.ok(
            f"CONTEXT_STOP assignments: {n} in {files} of {len(paths)} files",
            paths and n == 1 and files == ["dsp_route/common.py"],
        )
        import usage_report  # imported lazily by the budget (TID253)
        from dsp_route import agent  # imported lazily by the hook (TID253)

        self.ok(
            "usage_report and agent read common's CONTEXT_STOP",
            # their names imported from common, which the type checker keeps private
            all(
                vars(m)["CONTEXT_STOP"] is common.CONTEXT_STOP
                for m in (usage_report, agent)
            ),
        )


def mrec(offset: float, request: str, model: str, usage: dict[str, int]) -> str:
    """An assistant turn of model (none when empty) with usage."""
    message: dict[str, object] = {"id": request, "content": [], "usage": usage}
    if model:
        message["model"] = model
    r = {"type": "assistant", "timestamp": ts(offset), "requestId": request}
    return jline({**r, "message": message})


class ModelIdentity(support.Sandbox):
    """Each model family's price, and every name priced as Opus without a match."""

    def test_model_identity(self) -> None:
        """AC-P13-5-15: Opus and Fable priced by family; an unknown name is named."""
        pdir = self.HOME / ".claude/projects/m"
        (pdir / "wr/subagents").mkdir(parents=True)
        reads = {"cache_read_input_tokens": 10_000_000}
        million = {"cache_read_input_tokens": 1_000_000}
        self.append(pdir / "op.jsonl", mrec(-50, "o1", "claude-opus-5-5", reads))
        self.append(pdir / "fr.jsonl", mrec(-50, "f1", "claude-fable-5-2", reads))
        self.append(
            pdir / "fi.jsonl",
            mrec(-50, "f2", "claude-fable-5-2", {"input_tokens": 100_000}),
        )
        # an unknown name totalled over the lead and its agents; a turn with no
        # tokens is no request priced
        self.append(pdir / "wr.jsonl", mrec(-50, "w1", "claude-wren-1", million))
        self.append(
            pdir / "wr/subagents/agent-aw.jsonl",
            mrec(-40, "w2", "claude-wren-1", million),
            mrec(-30, "w3", "claude-wren-1", {"output_tokens": 0}),
        )
        self.append(pdir / "no.jsonl", mrec(-50, "n1", "", million))
        for session, total, unknown in (
            ("op", "0.5M", None),
            ("fr", "0.5M", None),
            ("fi", "0.2M", None),
            ("wr", "0.1M", "claude-wren-1 priced as Opus: 2 requests"),
            ("no", "0.1M", "- priced as Opus: 1 requests"),
        ):
            out = self.py(UR, session, "--project-dir", pdir, merge=True).out
            named = [ln for ln in out.split("\n") if ln.startswith("unknown model")]
            self.ok(
                f"{session}: total {total}, unknown model {unknown}",
                support.grep(out, f"^total {total} ")
                and named == ([f"unknown model {unknown}"] if unknown else []),
                out,
            )

    def test_rates_named_in_costs(self) -> None:
        """AC-P13-5-16: costs.md's rates sentence names every family's price."""
        import usage_report  # imported lazily by the budget (TID253)

        costs = support.PLUGIN / "references/costs.md"
        text = costs.read_text(encoding="utf-8")
        start = text.index("**Rates.**")
        para = text[start : text.find("\n\n", start)].replace("\n", " ")
        checked = 0
        for family, factor, _read in usage_report.MODELS:
            name = family.capitalize()
            self.ok(
                f"costs.md's rates name {name} at x{factor:g}",
                f"Units are {name} " in para
                if factor == 1.0
                else re.search(rf"{name} \d+\.\d+ ×{factor:g}\b", para) is not None,
                para,
            )
            checked += 1
        self.ok(f"families checked against costs.md: {checked}", checked > 0)


if __name__ == "__main__":
    _ = unittest.main()
