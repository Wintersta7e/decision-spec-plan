# SPDX-License-Identifier: MIT
"""The lead's context lines from `route_state.py --hook`: effort, setup, returns.

A dispatch below the route roles' effort is named (AC-P14-2-25); a build or setup run
in the main checkout is pointed at a lane worktree's group (AC-P14-2-28); a message to
an `exec-` agent that returned is named once per return (AC-P14-2-26, -27); a session
no route registered is pointed back to its repository's route on a resume, and once
after `--end` (AC-P14-2-29, -30).
"""

import json
import os
from typing import cast

import support
from support import ev, human, jline, sent, ts

EFFORT = "/this dispatch runs at effort {}; route roles run at high \\(SKILL.md\\)/"
RETURNED = "/{} returned at .*goes to a fresh exec- agent.*already delivered/"
REATTACH = "/a decision-spec-plan route on {}, .*--activate`/"
AFTER_END = (
    "/Review fixes on the route's change re-activate the route \\(--activate\\)/"
)
SETUP = "/execution belongs to an exec- group in a lane worktree \\(execution.md\\)/"
SETUP_TEXT = "execution belongs to an exec- group"
WAIT = "/this runs in the background and its end wakes you/"
WAIT_TEXT = "its end wakes you"


def turn(offset: float, effort: str = "") -> str:
    """A lead's assistant record at offset seconds, at effort (none when empty)."""
    record: dict[str, object] = {
        "type": "assistant",
        "timestamp": ts(offset),
        "message": {
            "id": f"m{offset}",
            "role": "assistant",
            "content": [{"type": "text", "text": "ok"}],
        },
    }
    if effort:
        record["effort"] = effort
    return jline(record)


class Effort(support.Route):
    """The effort an Agent call runs at, its own or the lead's latest."""

    def dispatch(self, kind: str = "", effort: str = "") -> str:
        """The lead's Agent call of a helper of kind, at effort when given."""
        tool_input: dict[str, object] = {"name": "helper-1", "prompt": "x"}
        if kind:
            tool_input["subagent_type"] = kind
        if effort:
            tool_input["effort"] = effort
        return ev(
            "PreToolUse",
            "s1",
            f'"tool_name":"Agent","tool_input":{json.dumps(tool_input)},'
            f'"transcript_path":"{self.LEAD}"',
        )

    def test_effort_line(self) -> None:
        """AC-P14-2-25: below or above high gets the line; high or unread, none."""
        _ = self.write(self.LEAD, turn(-60, "high") + "\n")
        for kind in ("", "general-purpose", "decision-spec-plan:dsp-deep"):
            for effort in ("medium", "xhigh"):
                out = self.hook(EFFORT.format(effort), self.dispatch(kind, effort))
                self.ok(
                    f"{kind or 'no type'} at {effort}: never a decision",
                    "permissionDecision" not in out,
                    out,
                )
            _ = self.hook("silent", self.dispatch(kind, "high"))
        _ = self.write(
            self.LEAD, turn(-120, "high") + "\n" + turn(-60, "medium") + "\n"
        )
        _ = self.hook(EFFORT.format("medium"), self.dispatch())
        _ = self.write(
            self.LEAD, turn(-120, "medium") + "\n" + turn(-60, "high") + "\n"
        )
        _ = self.hook("silent", self.dispatch())
        # an effort that cannot be read says nothing
        _ = self.write(self.LEAD, turn(-60) + "\n")
        _ = self.hook("silent", self.dispatch())


class Lines(support.Route):
    """The lead's Bash events, for the lines the hook adds to them."""

    def bash(
        self,
        command: str,
        cwd: object,
        agent: str = "",
        run_in_background: object = None,
        session: str = "s1",
    ) -> str:
        """The PreToolUse event of a Bash command run in cwd, by agent when given.

        run_in_background, when not None, is the tool input's value for that key.
        """
        who = f',"agent_id":"{agent}"' if agent else ""
        bg = (
            ""
            if run_in_background is None
            else f',"run_in_background":{json.dumps(run_in_background)}'
        )
        return ev(
            "PreToolUse",
            session,
            f'"tool_name":"Bash","tool_input":{{"command":{json.dumps(command)}{bg}}},'
            f'"cwd":"{cwd}","transcript_path":"{self.LEAD}"{who}',
        )


class Setup(Lines):
    """A build or setup command the lead runs, by where it runs."""

    def test_setup_line(self) -> None:
        """AC-P14-2-28: the main checkout gets it; a lane worktree or agent, none."""
        for command in (
            "npm run setup",
            "npm ci",
            "make setup",
            "./setup.sh --all",
            "python3 scripts/gate.py .plan p1-01 -- make check",
        ):
            _ = self.hook(SETUP, self.bash(command, self.R))
        _ = self.hook(SETUP, self.bash("cd sub && npm run setup", self.R))
        for command in ("make test", "ls", "git status"):
            _ = self.hook("silent", self.bash(command, self.R))
        _ = self.hook("silent", self.bash("npm run setup", self.WT))
        _ = self.hook("silent", self.bash("npm run setup", self.R, agent="a1"))
        other = self.init_repo(self.T / "other")
        _ = self.hook("silent", self.bash("npm run setup", other))
        _ = self.hook("silent", self.bash("npm run setup", self.T))

    def test_setup_line_repo(self) -> None:
        """AC-P15-3-19: gate.py is judged by the directory it gates, in the foreground.

        This replaces the cwd-only test: a gate the lead runs from the main checkout
        on a lane's worktree is no setup run.
        """
        gate = "python3 scripts/gate.py .plan p1-01"
        for repo in (f"--repo {self.WT}", f"--repo={self.WT}", f"--re {self.WT}"):
            _ = self.hook("silent", self.bash(f"{gate} {repo} -- make check", self.R))
        back = os.path.relpath(self.R, self.WT)
        for repo in (
            f"--repo {self.R}",
            f"--repo={back}",
            f"--repo . --repo {self.R}",
        ):
            _ = self.hook(SETUP, self.bash(f"{gate} {repo} -- make check", self.WT))
        _ = self.hook(SETUP, self.bash(f"{gate} -- make --repo {self.WT}", self.R))
        for repo in ('--repo "$W"', "--repo $(pwd)", "--repo ~/r", '"$REPO_ARG"'):
            _ = self.hook("silent", self.bash(f"{gate} {repo} -- make check", self.R))
        for flag in (False, "true"):
            _ = self.hook(
                SETUP,
                self.bash(f"{gate} -- make check", self.R, run_in_background=flag),
            )
        out = self.hook(
            WAIT, self.bash(f"{gate} -- make check", self.R, run_in_background=True)
        )
        self.ok("a background gate gets no setup line", SETUP_TEXT not in out, out)
        _ = self.hook(SETUP, self.bash("npm run setup", self.R, run_in_background=True))


class Wait(Lines):
    """AC-P15-3-18: the lead's own background call is told what to do until it ends."""

    def test_wait_line(self) -> None:
        """Only the lead's boolean `run_in_background: true` gets WAIT_LINE."""
        from dsp_route.holds import WAIT_LINE

        out = self.hook(WAIT, self.bash("sleep 30", self.T, run_in_background=True))
        data = cast("dict[str, dict[str, str]]", json.loads(out))
        ctx = data["hookSpecificOutput"]["additionalContext"]
        self.ok("the whole line, alone", ctx == WAIT_LINE, ctx)
        _ = self.hook("silent", self.bash("sleep 30", self.T))
        for flag in (False, "true", 1):
            _ = self.hook(
                "silent", self.bash("sleep 30", self.T, run_in_background=flag)
            )
        _ = self.hook(
            "silent", self.bash("sleep 30", self.T, agent="a1", run_in_background=True)
        )
        _ = self.hook(
            "silent",
            self.bash("sleep 30", self.T, run_in_background=True, session="s9"),
        )

    def test_held_call_gets_no_wait_line(self) -> None:
        """A call the outward hold asks carries the decision alone."""
        out = self.hook(
            "ask:.", self.bash("gh pr merge 5", self.R, run_in_background=True)
        )
        self.ok("no wait line beside a decision", WAIT_TEXT not in out, out)

    def test_one_document(self) -> None:
        """A background setup run: one JSON document, the setup line then WAIT_LINE."""
        out = self.hook(
            WAIT, self.bash("npm run setup", self.R, run_in_background=True)
        )
        data = cast("dict[str, dict[str, str]]", json.loads(out))
        ctx = data["hookSpecificOutput"]["additionalContext"]
        at = (ctx.find(SETUP_TEXT), ctx.find(WAIT_TEXT))
        self.ok("setup line first, then WAIT_LINE", -1 < at[0] < at[1], ctx)


def idle(offset: float, name: str, **fields: str) -> str:
    """An agent's idle notice as the lead's transcript carries it: a user record."""
    body = {
        "type": "idle_notification",
        "from": name,
        "timestamp": ts(offset),
        **fields,
    }
    return jline(
        {
            "type": "user",
            "timestamp": ts(offset),
            "message": {
                "role": "user",
                "content": "Another Claude session sent a message:\n"
                f'<teammate-message teammate_id="{name}" color="blue">\n'
                f"{jline(body)}\n</teammate-message>",
            },
        }
    )


def told(offset: float, tool_id: str, to: str) -> str:
    """The lead's SendMessage call to agent to, `offset` seconds from now."""
    block = {
        "type": "tool_use",
        "id": tool_id,
        "name": "SendMessage",
        "input": {"to": to, "message": "go on"},
    }
    return jline(
        {
            "type": "assistant",
            "timestamp": ts(offset),
            "message": {"id": tool_id, "content": [block]},
        }
    )


class ReturnedRecipient(support.Route):
    """The lead's message to an `exec-` agent, by its state since its dispatch."""

    def message(
        self, to: str, text: str = "go on", agent: str = "", tool_id: str = "t9"
    ) -> str:
        """A PreToolUse of the lead's SendMessage call to to; by agent when given."""
        who = f',"agent_id":"{agent}"' if agent else ""
        return ev(
            "PreToolUse",
            "s1",
            '"tool_name":"SendMessage",'
            f'"tool_input":{{"to":"{to}","message":{json.dumps(text)}}},'
            f'"tool_use_id":"{tool_id}","transcript_path":"{self.LEAD}"{who}',
        )

    def lead(self, *records: str) -> None:
        """The lead's transcript: a prompt, then records."""
        _ = self.write(self.LEAD, "".join(r + "\n" for r in (human(-3600), *records)))

    def test_returned_recipient(self) -> None:
        """AC-P14-2-26, -27: nine recipient states through the hook entry."""
        g = "exec-p1-01-g1"
        # 1. dispatched, then returned: the message is named, never decided on
        self.lead(sent(-900, "a1", g), idle(-600, g))
        out = self.hook(RETURNED.format(g), self.message(g))
        self.ok("1: no decision", "permissionDecision" not in out, out)
        # the call itself already in the transcript is no earlier message
        self.lead(sent(-900, "a1", g), idle(-600, g), told(-1, "t9", g))
        _ = self.hook(RETURNED.format(g), self.message(g))
        # 2. a second message before its next return
        self.lead(sent(-900, "a1", g), idle(-600, g), told(-300, "t2", g))
        _ = self.hook("silent", self.message(g))
        # 3. running: dispatched, no notice since
        self.lead(sent(-900, "a1", g))
        _ = self.hook("silent", self.message(g))
        # 4. stopped at a limit, which a message resumes
        self.lead(sent(-900, "a1", g), idle(-600, g, idleReason="failed"))
        _ = self.hook("silent", self.message(g))
        # 5. its run ended: the dead-recipient deny alone
        self.lead(
            sent(-900, "a1", g),
            idle(-600, g, idleReason="failed", completedStatus="failed"),
        )
        out = self.hook(f"deny:{g} stopped for good", self.message(g))
        self.ok("5: no returned line", "returned at" not in out, out)
        # 6. dispatched again after its notice
        self.lead(sent(-900, "a1", g), idle(-600, g), sent(-300, "a2", g))
        _ = self.hook("silent", self.message(g))
        # 7. the message text never decides
        self.lead(sent(-900, "a1", g), idle(-600, g))
        for text in ("Next task: 4", "Ruling L3 applies", "Your reply was cut off"):
            _ = self.hook(RETURNED.format(g), self.message(g, text))
        self.lead(sent(-900, "a1", g), idle(-600, g), told(-300, "t2", g))
        for text in ("Next task: 4", "Ruling L3 applies", "Your reply was cut off"):
            _ = self.hook("silent", self.message(g, text))
        # 8. a recipient that is no task group, and an agent's own message
        self.lead(sent(-900, "a1", "plan-p1-08"), idle(-600, "plan-p1-08"))
        _ = self.hook("silent", self.message("plan-p1-08"))
        self.lead(sent(-900, "a1", g), idle(-600, g))
        _ = self.hook("silent", self.message(g, agent="a7"))
        # 9. a check that raises passes the call with no line
        self.LEAD.unlink()
        self.LEAD.mkdir()  # a transcript that cannot be read raises
        try:
            _ = self.hook("silent", self.message(g))
        finally:
            self.LEAD.rmdir()


class Unregistered(support.Route):
    """A session no route registered: a resume in a route's repository, and `--end`."""

    def test_resume_reattaches(self) -> None:
        """AC-P14-2-29: a resume in a route's repository names its planning dir."""

        def resume(cwd: object, source: str = "resume") -> str:
            """A SessionStart of s2, which no route registered, in cwd."""
            return ev("SessionStart", "s2", f'"source":"{source}","cwd":"{cwd}"')

        out = self.hook(REATTACH.format(self.P), resume(self.R))
        self.ok(
            "names the --activate command with the marker's arguments",
            f"--phase 1 --main main --repo {self.R}" in out
            and "--activate" in out
            and "another session" not in out,
            out,
        )
        _ = self.hook(REATTACH.format(self.P), resume(self.WT))
        _ = self.hook("silent", resume(self.R, "compact"))
        gated = self.init_repo(self.T / "gated")
        _ = self.write(
            gated / ".git/dsp-route-0123456789.json",
            json.dumps({"gate_only": True, "args": [str(gated / ".git/dsp-gate")]}),
        )
        _ = self.hook("silent", resume(gated))
        _ = self.hook("silent", resume(self.init_repo(self.T / "plain")))
        _ = self.hook("silent", resume(self.T))

    def test_after_end(self) -> None:
        """AC-P14-2-30: the first prompt after the lead's `--end` gets the line."""
        lead = self.HOME / ".claude/projects/p/s3.jsonl"
        end = (
            f"python3 <scripts>/route_state.py {self.P} --phase 1 --repo {self.R} --end"
        )
        block = {
            "type": "tool_use",
            "id": "e1",
            "name": "Bash",
            "input": {"command": end},
        }
        ended = jline(
            {
                "type": "assistant",
                "timestamp": ts(-60),
                "message": {"id": "e1", "content": [block]},
            }
        )

        def prompt() -> str:
            """A UserPromptSubmit of s3, which no route registered."""
            return ev(
                "UserPromptSubmit",
                "s3",
                f'"prompt":"fix the review findings","transcript_path":"{lead}"',
            )

        _ = self.write(lead, human(-120) + "\n")
        _ = self.hook("silent", prompt())
        self.append(lead, ended)
        out = self.hook(AFTER_END, prompt())
        # the host records the line it injected as an attachment
        copy = (
            "Review fixes on the route's change re-activate the route (--activate) "
            "and go to an exec- group."
        )
        self.ok("the line as written", json.dumps(copy) in out, out)
        attachment = {"type": "hook_additional_context", "content": [copy]}
        self.append(
            lead,
            jline(
                {"type": "attachment", "timestamp": ts(-30), "attachment": attachment}
            ),
        )
        _ = self.hook("silent", prompt())
        # a second --end owes the line again
        self.append(lead, ended.replace(ts(-60), ts(-10)))
        _ = self.hook(AFTER_END, prompt())
