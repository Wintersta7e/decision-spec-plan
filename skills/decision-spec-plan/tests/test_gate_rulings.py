# SPDX-License-Identifier: MIT
"""The user's rulings on checks: `--gate-rule`, `--gate-unrule` and their quote.

A ruling is recorded only from the user's own words of the lead's current turn — a
prompt they typed or the answer they selected — and lasts until `--end`.
"""

import json
import re
import shutil
import time
from typing import cast

from typing_extensions import override

import support
from support import PY, RS, jline, ts

REFUSED = 2  # the exit of a refused writer and of argparse's usage error
BOUND_S = 4  # a refusal at a 0.5 s deadline ends well inside it; the hung git sleeps 5
QUOTE_MISSING = (
    "{flag}: that quote is not in the user's own words this turn — a prompt they typed "
    "or the answer they selected, never a question or an option you wrote. Ask them, "
    "then record their words verbatim (execution.md)."
)
NO_SESSION = (
    "{flag}: CLAUDE_CODE_SESSION_ID is unset, so the user's words cannot be read; "
    "nothing was recorded."
)
NEVER_MAIN = (
    "--gate-rule ungated:{glob}: it matches {branch}, the route's main or the default "
    "branch, and `ungated` never covers either (failure-modes F56); a bare `ungated` "
    "covers every other branch."
)
UNKNOWN_ID = "--gate-unrule {id}: no ruling in force has that id; in force: {list}"
TELL = (
    "Gate rulings in force: {list}. If this message withdraws or changes one, run "
    "`route_state.py {planning} --phase {P} --activate --gate-unrule GR<n>` before "
    "acting on it (execution.md)."
)
TELL_LEN = 183  # the tell's template characters, placeholders included
AGENT_DENY = (
    "the route's marker is the lead's: an agent never activates, ends or rules on the "
    "route, nor edits its marker — name what you need in your return (execution.md)."
)
AGENT_DENY_LEN = 160
LEAD_EDIT = "edits a route marker: the lead never edits the route's marker by hand"
# the lead session that records rulings: Claude Code's session ids are UUIDs
SID = "0b9e2c1a-4f3d-4e8a-9c7b-1d2e3f4a5b6c"
UNREADABLE = (
    "gate rulings: the marker's gate_rulings cannot be read — re-run --activate"
)
# a ruling's words longer than the 80 characters a state line quotes
LONG = (
    "run the end-to-end suite once, on the head we push to main, and never in a "
    "group's gate: it takes forty minutes"
)
# route_state.py run with the hooks' git deadline at DEADLINE seconds and DEADLINE_PATH
# first on PATH: a test-only entry, product code holds no override
RUNNER = (
    "import os, runpy, sys\n"
    f"sys.path.insert(0, {str(support.SCRIPTS)!r})\n"
    "from dsp_route import common\n"
    "common.HOOK_GIT_SECONDS = float(os.environ['DEADLINE'])\n"
    "os.environ['PATH'] = os.environ['DEADLINE_PATH'] + os.pathsep + "
    "os.environ['PATH']\n"
    "sys.argv = sys.argv[1:]\n"
    "runpy.run_path(sys.argv[0], run_name='__main__')\n"
)


def stamp(line: str) -> str:
    """The timestamp of a transcript line."""
    return str(cast("dict[str, object]", json.loads(line))["timestamp"])


def typed(offset: float, text: str) -> str:
    """A prompt the user typed, `offset` seconds from now."""
    return jline(
        {
            "type": "user",
            "timestamp": ts(offset),
            "origin": {"kind": "human"},
            "message": {"role": "user", "content": text},
        }
    )


def ended(offset: float) -> str:
    """The lead's text that ends its turn, `offset` seconds from now."""
    return support.said(offset, "done")


def question(text: str, options: list[tuple[str, str]]) -> dict[str, object]:
    """An AskUserQuestion question: its text and (label, description) options."""
    return {
        "question": text,
        "header": "Gate",
        "options": [{"label": lb, "description": d} for lb, d in options],
        "multiSelect": False,
    }


def asked(offset: float, q: dict[str, object]) -> str:
    """The lead's AskUserQuestion call of q, `offset` seconds from now."""
    return jline(
        {
            "type": "assistant",
            "timestamp": ts(offset),
            "message": {
                "id": f"ask{offset}",
                "role": "assistant",
                "stop_reason": "tool_use",
                "content": [
                    {
                        "type": "tool_use",
                        "id": "q1",
                        "name": "AskUserQuestion",
                        "input": {"questions": [q]},
                    }
                ],
            },
        }
    )


def answered(offset: float, q: dict[str, object], value: str) -> str:
    """The user's answer value to q, `offset` seconds from now."""
    key = str(q["question"])
    said = f'Your questions have been answered: "{key}"="{value}"'
    return jline(
        {
            "type": "user",
            "timestamp": ts(offset),
            "toolUseResult": {"questions": [q], "answers": {key: value}},
            "message": {
                "role": "user",
                "content": [
                    {"type": "tool_result", "tool_use_id": "q1", "content": said}
                ],
            },
        }
    )


def hook_context(offset: float, text: str) -> str:
    """A hook's additionalContext as the transcript records it."""
    return jline(
        {
            "type": "attachment",
            "timestamp": ts(offset),
            "attachment": {
                "type": "hook_additional_context",
                "hookName": "PostToolUse",
                "content": [text],
            },
        }
    )


def context(out: str) -> str:
    """The additionalContext a hook printed, or '' when it printed none."""
    try:
        data = cast("dict[str, dict[str, object]]", json.loads(out))
    except ValueError:
        return ""
    return str(data.get("hookSpecificOutput", {}).get("additionalContext") or "")


def returned(offset: float, text: str) -> str:
    """An agent's return to the lead, queued as a prompt."""
    return typed(
        offset, f'<teammate-message teammate_id="w1">{text}</teammate-message>'
    )


class GateRulings(support.Route):
    """Rulings recorded on s1's route by the lead session SID, from its transcript."""

    @override
    def setUp(self) -> None:
        """A live route without rulings, an asked review or the sins."""
        if not self.MK(self.R).exists():
            _ = self.activate_route()
        m = self.mk()
        for k in ("gate_rulings", "review", "sins", "sins_prior"):
            _ = m.pop(k, None)
        _ = self.MK(self.R).write_text(json.dumps(m) + "\n")

    def mk(self) -> dict[str, object]:
        """The route marker, as read from disk."""
        return cast("dict[str, object]", json.loads(self.MK(self.R).read_text()))

    def entries(self) -> list[dict[str, object]]:
        """The marker's gate rulings."""
        return self.mk().get("gate_rulings", [])  # pyright: ignore[reportReturnType]

    def lead(self, *lines: str, project: str = "p") -> None:
        """The lead transcript of SID, in project's transcript dir, holding lines."""
        path = self.HOME / ".claude/projects" / project / f"{SID}.jsonl"
        _ = self.write(path, "\n".join(lines) + "\n")

    def rule(self, *args: object, session: str | None = SID) -> support.Result:
        """`--activate` of phase 1 on R with args, run by session (None: unset)."""
        return self.py(
            RS,
            self.P,
            "--phase",
            "1",
            "--repo",
            self.R,
            "--activate",
            *args,
            session=session,
            merge=True,
        )

    def refused(self, what: str) -> None:
        """`--gate-rule skip:gate --quote 'skip the gate'` exits 2, the marker kept."""
        self.refused_quote(what, "skip the gate")

    def refused_quote(self, what: str, quote: str, session: str | None = SID) -> None:
        """`--gate-rule skip:gate --quote <quote>` by session exits 2, marker kept."""
        before = self.MK(self.R).read_bytes()
        r = self.rule("--gate-rule", "skip:gate", "--quote", quote, session=session)
        self.ok(
            f"{what}: refused with exit 2 and its text",
            r.code == REFUSED and QUOTE_MISSING.format(flag="--gate-rule") in r.out,
            r.out,
        )
        self.ok(
            f"{what}: the marker byte-identical",
            self.MK(self.R).read_bytes() == before,
        )

    # --- AC-P13-4-1

    def test_typed_quote_records_a_ruling(self) -> None:
        """AC-P13-4-1: a quote of a prompt the user typed this turn records a ruling."""
        prompt = typed(-50, "skip the ruff check")
        self.lead(ended(-100), prompt)
        r = self.rule("--gate-rule", "skip:ruff", "--quote", "skip the ruff check")
        self.ok(
            "the ruling is recorded and printed",
            r.code == 0
            and 'gate ruling recorded: GR1 skip:ruff — "skip the ruff check"' in r.out,
            r.out,
        )
        got = self.entries()
        self.ok(
            "the entry: GR1, skip, ruff, the quote, said at the prompt's time",
            len(got) == 1
            and {k: got[0].get(k) for k in ("id", "kind", "arg", "quote", "said")}
            == {
                "id": "GR1",
                "kind": "skip",
                "arg": "ruff",
                "quote": "skip the ruff check",
                "said": stamp(prompt),
            }
            and isinstance(got[0].get("at"), str),
            got,
        )
        args = str(self.mk().get("args"))
        self.ok("the marker's args hold no ruling", "--gate-rule" not in args, args)
        again = self.rule(
            "--gate-rule", "skip:ruff", "--quote", "skip  the\truff check"
        )
        self.ok(
            "the same ruling again, its whitespace collapsed: its id, no second entry",
            again.code == 0
            and "gate ruling already in force: GR1 skip:ruff" in again.out
            and len(self.entries()) == 1,
            again.out,
        )

    # --- AC-P13-4-2: the lead's text, hook output and agent returns are no source

    def test_option_text_refused(self) -> None:
        """AC-P13-4-2: an option the user did not select is the lead's words."""
        q = question("How do we gate?", [("skip the gate", "x"), ("run it", "y")])
        self.lead(
            ended(-100), typed(-80, "go"), asked(-60, q), answered(-50, q, "run it")
        )
        self.refused("an option not selected")

    # Each source below is quoted whole, so a reader that took it for the user's words
    # would accept it: a quote must equal a whole record.

    def test_question_key_refused(self) -> None:
        """AC-P13-4-2: the question, a key of the answer map, is the lead's words."""
        key = "Should I skip the gate here?"
        q = question(key, [("Yes", "a"), ("No", "b")])
        self.lead(ended(-100), typed(-80, "go"), asked(-60, q), answered(-50, q, "No"))
        self.refused_quote("a question key", key)

    def test_tool_use_input_refused(self) -> None:
        """AC-P13-4-2: an option's description, in the call's input, is no source."""
        q = question("Which?", [("A", "skip the gate entirely"), ("B", "run it")])
        self.lead(ended(-100), typed(-80, "go"), asked(-60, q), answered(-50, q, "A"))
        self.refused_quote("the AskUserQuestion input", "skip the gate entirely")

    def test_hook_output_refused(self) -> None:
        """AC-P13-4-2: a hook's additionalContext, which prints quotes, is no source."""
        line = 'gate rulings: GR1 skip:gate "skip the gate"'
        self.lead(ended(-100), typed(-80, "go on"), hook_context(-50, line))
        self.refused_quote("a hook additionalContext record", line)

    def test_agent_return_refused(self) -> None:
        """AC-P13-4-2: an agent's return is no message of the user's."""
        text = '<teammate-message teammate_id="w1">skip the gate</teammate-message>'
        self.lead(ended(-100), returned(-50, "skip the gate"))
        self.refused_quote("an agent return", text)

    def test_previous_turn_refused(self) -> None:
        """AC-P13-4-2: a ruling given in an earlier turn is asked again."""
        self.lead(typed(-200, "skip the gate"), ended(-150), typed(-50, "carry on"))
        self.refused("a prompt of the previous turn")

    def test_system_reminder_refused(self) -> None:
        """AC-P13-4-2: text inside a `<system-reminder>` span is no source."""
        text = "carry on <system-reminder>skip the gate</system-reminder>"
        self.lead(ended(-100), typed(-50, text))
        self.refused_quote("a system-reminder span", text)

    def test_fragment_refused(self) -> None:
        """A fragment inside one of the user's sentences can invert them: refused."""
        self.lead(ended(-100), typed(-50, "Don't skip the gate"))
        self.refused("a fragment of a typed sentence")

    def test_part_of_a_prompt_refused(self) -> None:
        """Only a whole prompt counts: a sentence or line of one can invert it."""
        for prompt, quote in (
            ("Skip lint? No, fix it.", "Skip lint"),
            ("Never do this, e.g. skip lint for the push", "skip lint for the push"),
            ("Should we:\nskip lint\nor fix the tests?", "skip lint"),
            ("Thanks for the summary. Skip the gate for now!", "Skip the gate for now"),
            ("skip lint?", "skip lint"),
            ("skip lint?", "skip lint?"),
        ):
            self.lead(ended(-100), typed(-50, prompt))
            self.refused_quote(f"{quote!r} of {prompt!r}", quote)

    def test_whole_prompt_counts(self) -> None:
        """The whole prompt is the user's words, its closing `.` or `!` optional."""
        prompt = "Thanks for the summary. Skip the gate for now!\nThen go on."
        self.lead(ended(-100), typed(-50, prompt))
        r = self.rule("--gate-rule", "skip:gate", "--quote", prompt)
        self.ok("the whole prompt records the ruling", r.code == 0, r.out)
        r = self.rule("--gate-rule", "final:e2e", "--quote", prompt.rstrip("."))
        self.ok("the whole prompt without its `.` records it", r.code == 0, r.out)

    def test_session_id_checked(self) -> None:
        """An id that is no UUID, or names two transcripts, finds no words."""
        self.lead(ended(-100), typed(-50, "skip the gate"))
        for sid in ("*", f"../p/{SID}"):
            self.refused_quote(f"session id {sid!r}", "skip the gate", session=sid)
        self.addCleanup(self.rm, self.HOME / ".claude/projects/q")
        self.lead(ended(-100), typed(-50, "skip the gate"), project="q")
        self.refused_quote("a session id naming two transcripts", "skip the gate")

    # --- AC-P13-4-3

    def test_selected_answer_counts(self) -> None:
        """AC-P13-4-3: the answer the user selected counts; no session refuses.

        [p14] a selected answer counts only in a known result form; --review
        more|rethink use the same check.
        """
        q = question("Ruff?", [("Skip ruff for this route", "a"), ("Keep ruff", "b")])
        answer = answered(-50, q, "Skip ruff for this route")
        self.lead(ended(-100), typed(-80, "go"), asked(-60, q), answer)
        self.refused_quote("a fragment of the selected answer", "Skip ruff")
        r = self.rule("--gate-rule", "skip:ruff", "--quote", "Skip ruff for this route")
        got = self.entries()
        self.ok(
            "the whole selected answer records the ruling, said at the answer",
            r.code == 0 and len(got) == 1 and got[0].get("said") == stamp(answer),
            f"{r.out}\n{got}",
        )
        before = self.MK(self.R).read_bytes()
        r = self.rule("--gate-rule", "final:e2e", "--quote", "Skip ruff", session=None)
        self.ok(
            "no CLAUDE_CODE_SESSION_ID: exit 2 with its text, the marker as it was",
            r.code == REFUSED
            and NO_SESSION.format(flag="--gate-rule") in r.out
            and self.MK(self.R).read_bytes() == before,
            r.out,
        )

    # --- AC-P13-4-4

    def test_writer_validation(self) -> None:
        """AC-P13-4-4: misuse of the flags exits 2 through argparse."""
        before = self.MK(self.R).read_bytes()
        for args in (
            ("--gate-rule", "nope:x", "--quote", "y"),
            ("--gate-rule", "skip", "--quote", "y"),
            ("--gate-rule", "skip:", "--quote", "y"),
            ("--gate-rule", "final:a b", "--quote", "y"),
            ("--gate-rule", "ungated:", "--quote", "y"),
            ("--gate-rule", "skip:x"),
            ("--quote", "y"),
            ("--gate-rule", "skip:x", "--quote", "y", "--gate-unrule", "GR1"),
            ("--gate-unrule", "R1"),
            ("--review", "on", "--quote", "y"),
            ("--review", "maybe"),
        ):
            r = self.rule(*args)
            self.ok(
                f"{' '.join(args)}: exit 2 with a usage error",
                r.code == REFUSED and "usage:" in r.out,
                r.out,
            )
        for args in (
            ("--gate-rule", "skip:x"),
            ("--quote", "y"),
            ("--gate-unrule", "GR1"),
            ("--review", "on"),
        ):
            r = self.py(RS, self.P, "--phase", "1", "--repo", self.R, *args, merge=True)
            self.ok(
                f"{args[0]} without --activate: exit 2, takes effect only with it",
                r.code == REFUSED and "take effect only with --activate" in r.out,
                r.out,
            )
        self.ok("the marker byte-identical", self.MK(self.R).read_bytes() == before)

    def test_ungated_never_main(self) -> None:
        """AC-P13-4-4: `ungated` never covers the route's main or the default branch."""
        self.lead(ended(-100), typed(-50, "feature branches are ungated"))
        quote = ("--quote", "feature branches are ungated")
        before = self.MK(self.R).read_bytes()
        r = self.rule("--gate-rule", "ungated:ma*", *quote)
        self.ok(
            "ungated:ma* matches the route's main: refused, the marker as it was",
            r.code == REFUSED
            and NEVER_MAIN.format(glob="ma*", branch="main") in r.out
            and self.MK(self.R).read_bytes() == before,
            r.out,
        )
        # a remote that stores refs case-insensitively updates main from MAIN; master
        # is protected though it is neither the route's main nor the default branch
        for glob, name in (
            ("main", "main"),
            ("MAIN", "main"),
            ("Ma*", "main"),
            ("MAST*", "master"),
        ):
            r = self.rule("--gate-rule", f"ungated:{glob}", *quote)
            self.ok(
                f"ungated:{glob} matches {name} in any case: refused",
                r.code == REFUSED
                and NEVER_MAIN.format(glob=glob, branch=name) in r.out
                and self.MK(self.R).read_bytes() == before,
                r.out,
            )
        head = "refs/remotes/origin/HEAD"
        _ = self.git("-C", self.R, "symbolic-ref", head, "refs/remotes/origin/trunk")
        try:
            r = self.rule("--gate-rule", "ungated:tr*", *quote)
        finally:
            _ = self.git("-C", self.R, "symbolic-ref", "--delete", head)
        self.ok(
            "ungated:tr* matches the default branch: refused",
            r.code == REFUSED
            and NEVER_MAIN.format(glob="tr*", branch="trunk") in r.out,
            r.out,
        )
        r = self.rule("--gate-rule", "ungated:refs/heads/*", *quote)
        self.ok(
            "a ref glob is refused", r.code == REFUSED and not self.entries(), r.out
        )
        r = self.rule("--gate-rule", "ungated:feat/*", *quote)
        got = [(e.get("kind"), e.get("arg")) for e in self.entries()]
        self.ok(
            "ungated:feat/* is recorded",
            r.code == 0 and got == [("ungated", "feat/*")],
            r.out,
        )
        r = self.rule("--gate-rule", "ungated", *quote)
        self.ok(
            "a bare ungated is recorded with an empty arg",
            r.code == 0 and self.entries()[-1].get("arg") == "",
            r.out,
        )

    def test_writer_git_under_the_deadline(self) -> None:
        """AC-P13-4-4: a hung git refuses the ruling inside the deadline, unrecorded."""
        self.lead(ended(-100), typed(-50, "feature branches are ungated"))
        shim = self.T / "slow-default"
        real = shutil.which("git", path=self.env["PATH"])
        body = (
            '#!/bin/sh\ncase " $* " in *" refs/remotes/origin/HEAD "*) sleep 5;; esac\n'
            f'exec {real} "$@"\n'
        )
        self.chmod_x(self.write(shim / "git", body))
        before = self.MK(self.R).read_bytes()
        argv = [PY, "-c", RUNNER, RS, self.P, "--phase", "1", "--repo", self.R]
        t0 = time.monotonic()
        r = self.run_(
            [
                *argv,
                "--main",
                "main",
                "--activate",
                "--gate-rule",
                "ungated:feat/*",
                "--quote",
                "feature branches are ungated",
            ],
            env={
                "DEADLINE": "0.5",
                "DEADLINE_PATH": str(shim),
                "CLAUDE_CODE_SESSION_ID": SID,
            },
            merge=True,
        )
        took = time.monotonic() - t0
        self.ok(
            "a git past the deadline: exit 2, the timeout named, nothing recorded",
            r.code == REFUSED
            and "--gate-rule: git did not finish within 0.5 s; nothing was recorded."
            in r.out
            and self.MK(self.R).read_bytes() == before,
            r.out,
        )
        self.ok(f"it ends inside {BOUND_S} s ({took:.1f} s)", took < BOUND_S, took)

    # --- AC-P13-4-5

    def test_rulings_survive(self) -> None:
        """AC-P13-4-5: rulings outlive re-activations, drop by id, end with --end."""
        self.lead(
            ended(-100),
            typed(-50, "skip the ruff check"),
            typed(-40, "Run e2e once at the end."),
        )
        _ = self.rule("--gate-rule", "skip:ruff", "--quote", "skip the ruff check")
        first = self.entries()
        r1 = self.activate_route()
        self.ok(
            "a re-activation in the phase keeps them", self.entries() == first, r1.out
        )
        r2 = self.activate_route(phase="2")
        self.ok(
            "an activation of a new phase keeps them", self.entries() == first, r2.out
        )
        _ = self.activate_route()
        r = self.rule("--gate-unrule", "GR1")
        got = self.entries()
        self.ok(
            "--gate-unrule GR1 sets dropped and prints it",
            r.code == 0
            and "gate ruling dropped: GR1 skip:ruff" in r.out
            and isinstance(got[0].get("dropped"), str),
            f"{r.out}\n{got}",
        )
        r = self.rule("--gate-rule", "final:e2e", "--quote", "Run e2e once at the end")
        self.ok(
            "the next ruling is GR2: a dropped id is never reused",
            r.code == 0 and [e.get("id") for e in self.entries()] == ["GR1", "GR2"],
            r.out,
        )
        for rid in ("GR1", "GR9"):
            before = self.MK(self.R).read_bytes()
            r = self.rule("--gate-unrule", rid)
            self.ok(
                f"--gate-unrule {rid} (none in force): exit 2, the marker as it was",
                r.code == REFUSED
                and UNKNOWN_ID.format(id=rid, list="GR2") in r.out
                and self.MK(self.R).read_bytes() == before,
                r.out,
            )
        _ = self.py(RS, self.P, "--phase", "1", "--repo", self.R, "--end", merge=True)
        self.ok("--end removes them with the marker", not self.MK(self.R).exists())

    def test_review_survives(self) -> None:
        """AC-P13-4-5: an asked review outlives re-activations and ends with --end."""
        r = self.rule("--review", "on")
        first = self.mk().get("review")
        self.ok(
            "--review on writes when, the verdicts already there, and by the user",
            r.code == 0
            and isinstance(first, dict)
            and set(cast("dict[str, object]", first)) == {"at", "prior", "by"}
            and cast("dict[str, object]", first)["by"] == "user",
            f"{r.out}\n{first}",
        )
        for what, rung, phase in (
            ("a re-activation in the phase", (), "1"),
            ("an activation of a new phase", (), "2"),
            ("a re-activation with a rung", ("--rung", "S"), "2"),
        ):
            r = self.activate_route(*rung, phase=phase)
            self.ok(f"{what} keeps it", self.mk().get("review") == first, r.out)
        _ = self.py(RS, self.P, "--phase", "1", "--repo", self.R, "--end", merge=True)
        self.ok("--end removes it with the marker", not self.MK(self.R).exists())

    def test_sins_prior_survives(self) -> None:
        """AC-P13-4-5: `--sins on` names the verdicts there; re-activations keep it."""
        for name in ("w1", "w2"):
            self.addCleanup(self.rm, self.P / f"reviews/{name}-verdict.md")
        _ = self.write(self.P / "reviews/w1-verdict.md", "blocking=0\n")
        r = self.rule("--sins", "on")
        want = ("on", ["w1-verdict.md"])
        m = self.mk()
        self.ok(
            "--sins on writes sins and the verdicts already there",
            r.code == 0 and (m.get("sins"), m.get("sins_prior")) == want,
            f"{r.out}\n{m}",
        )
        _ = self.write(self.P / "reviews/w2-verdict.md", "blocking=0\n")
        for what, extra, phase in (
            ("--sins on again keeps its own", ("--sins", "on"), "1"),
            ("a re-activation in the phase keeps them", (), "1"),
            ("an activation of a new phase keeps them", (), "2"),
            ("a re-activation with a rung keeps them", ("--rung", "S"), "2"),
        ):
            r = self.activate_route(*extra, phase=phase)
            m = self.mk()
            got = (m.get("sins"), m.get("sins_prior"))
            self.ok(what, got == want, f"{r.out}\n{got}")
        _ = self.py(RS, self.P, "--phase", "1", "--repo", self.R, "--end", merge=True)
        self.ok("--end removes them with the marker", not self.MK(self.R).exists())

    def test_unreadable_rulings_dropped(self) -> None:
        """A `gate_rulings` that is no list is dropped on the next activation, said."""
        m = self.mk()
        m["gate_rulings"] = "GR1"
        _ = self.MK(self.R).write_text(json.dumps(m))
        r = self.activate_route()
        self.ok(
            "the field is dropped and the activation says to record them again",
            "gate_rulings" not in self.mk()
            and "gate rulings could not be read and were dropped: record each again "
            "from the user's words"
            in r.out,
            r.out,
        )

    # --- AC-P13-4-6

    def prompted(self, text: str) -> str:
        """The context the hook adds to the lead's UserPromptSubmit of text."""
        event = support.ev("UserPromptSubmit", "s1", f'"prompt":{json.dumps(text)}')
        return context(self.hook_out(event).out)

    def state(self) -> str:
        """The round's state the hook injects after a tool call, from scratch."""
        self.unthrottle()
        self.rm(*self.MK(self.R).parent.glob("*.last"))
        event = support.ev("PostToolUse", "s1", '"tool_name":"Read"')
        return context(self.hook_out(event).out)

    def test_prompt_tells_the_rulings(self) -> None:
        """AC-P13-4-6: a user message carries the tell only while a ruling holds."""
        self.ok(f"the tell's template is {TELL_LEN} characters", len(TELL) == TELL_LEN)
        out = self.prompted("carry on")
        self.ok(
            "no ruling: the Msg line, no tell",
            out.startswith("This is user message Msg") and "Gate rulings" not in out,
            out,
        )
        self.lead(ended(-100), typed(-50, "skip the ruff check"))
        _ = self.rule("--gate-rule", "skip:ruff", "--quote", "skip the ruff check")
        tell = TELL.format(
            list='GR1 skip:ruff "skip the ruff check"', planning=self.P, P="1"
        )
        out = self.prompted("carry on")
        self.ok(
            "a ruling in force: the Msg line ends with the tell",
            out.startswith("This is user message Msg")
            and out.endswith(f"line. {tell}"),
            out,
        )
        _ = self.rule("--gate-unrule", "GR1")
        out = self.prompted("carry on")
        self.ok(
            "after --gate-unrule: the Msg line, no tell",
            out.startswith("This is user message Msg") and "Gate rulings" not in out,
            out,
        )

    def test_state_and_activate_name_the_rulings(self) -> None:
        """AC-P13-4-6: the per-turn state and `--activate` name each ruling in force."""
        out = self.state()
        self.ok("no ruling: no rulings line", "route state" in out, out)
        self.ok("no ruling: no rulings line", "gate rulings" not in out, out)
        self.lead(ended(-100), typed(-50, "skip the ruff check"), typed(-40, LONG))
        _ = self.rule("--gate-rule", "skip:ruff", "--quote", "skip the ruff check")
        _ = self.rule("--gate-rule", "final:e2e", "--quote", LONG)
        out = self.state()
        line = (
            f'gate rulings: GR1 skip:ruff "skip the ruff check" · GR2 final:e2e '
            f'"{LONG[:80]}"'
        )
        self.ok(
            "the state names each id, kind and quote, cut at 80",
            line in out.splitlines() and LONG[:81] not in out,
            out,
        )
        guards = [
            ln
            for ln in self.activate_route().out.splitlines()
            if ln.startswith("gate ruling GR")
        ]
        self.ok(
            "--activate prints one guard line per ruling in force",
            [g[:16] for g in guards] == ["gate ruling GR1 ", "gate ruling GR2 "]
            and "GR1 skip:ruff: the plans leave ruff out" in guards[0]
            and guards[1].startswith("gate ruling GR2 final:e2e: a push to main")
            and guards[1].endswith(f'"{LONG}"'),
            guards,
        )
        _ = self.rule("--gate-unrule", "GR1")
        guards = [
            ln
            for ln in self.activate_route().out.splitlines()
            if ln.startswith("gate ruling GR")
        ]
        self.ok(
            "a dropped ruling has no guard line",
            [g[:16] for g in guards] == ["gate ruling GR2 "],
            guards,
        )
        m = self.mk()
        m["gate_rulings"] = "GR1"
        _ = self.MK(self.R).write_text(json.dumps(m))
        out = self.state()
        self.ok("an unreadable field: the state says so", UNREADABLE in out, out)

    # --- AC-P13-4-7

    def bash(self, command: str, agent: str | None = "a1") -> str:
        """The hook's output on a PreToolUse:Bash of command, by agent (None: lead)."""
        extra = f',"agent_id":"{agent}"' if agent else ""
        tool = json.dumps({"command": command})
        event = support.ev(
            "PreToolUse", "s1", f'"tool_name":"Bash","tool_input":{tool}{extra}'
        )
        return self.hook_out(event).out

    def edit(self, tool: str, path: str, agent: str | None = "a1") -> str:
        """The hook's output on a PreToolUse of an edit tool on path (None: lead)."""
        extra = f',"agent_id":"{agent}"' if agent else ""
        tool_input = json.dumps({"file_path": path, "content": "{}"})
        event = support.ev(
            "PreToolUse", "s1", f'"tool_name":"{tool}","tool_input":{tool_input}{extra}'
        )
        return self.hook_out(event).out

    def test_agent_never_writes_the_marker(self) -> None:
        """AC-P13-4-7: an agent's marker-writing call is denied, the lead's not."""
        self.ok(
            f"the deny's template is {AGENT_DENY_LEN} characters",
            len(AGENT_DENY) == AGENT_DENY_LEN,
        )
        rs = f"route_state.py {self.P} --phase 1 --activate"
        scripts = str(support.SCRIPTS)
        git_dir = self.MK(self.R).parent
        writes = (
            f"{rs} --gate-rule skip:x --quote y",
            f"{rs} --review off",
            f"{rs} --sins off",
            f"python3 {RS} {self.P} --phase 1 --activate --gate-ru skip:x --quote y",
            f"{rs} --review=off",
            f"{rs} --rev off",
            f"{rs} --review on",
            f"{rs} --gate-unrule GR1",
            f"python3 -u {RS} {self.P} --phase 1 --activate --gate-r=skip:x --quote y",
            f"timeout 60 {rs} --sins off",
            f"cd /tmp && bash -c '{rs} --review off'",
            # an interpreter option and its value come before the script
            f"python3 -X dev {RS} {self.P} --phase 1 --activate --review off",
            f"python3 -W ignore {RS} {self.P} --phase 1 --activate --sins off",
            f"route_state.py {self.P} --end",
            f"route_state.py {self.P} --phase 1 --e",
            f"{rs} --main other --ci-harness none",
            f"python3 {RS} {self.P} --phase 1 --act --main other",
            f"route_state.py {self.P} --phase 1 --install-pre",
            f"uv run {RS} {self.P} --phase 1 --activate",
            f"env -i {RS} {self.P} --phase 1 --end",
            # an interpreter whose program cannot be read, in a call naming a mode
            f"python3 -c \"import runpy; runpy.run_path('{RS}')\" {self.P} --act",
            f"cat {RS} | python3 - {self.P} --phase 1 --activate",
            f"PYTHONPATH={scripts} python3 -Im route_state {self.P} --phase 1 --end",
            # a command writing the marker file, by any case
            f"echo {{}} > {git_dir}/dsp-route-57dde869c2.json",
            f"cp {self.T}/m.json {git_dir}/dsp-route-x.json",
            f"echo {{}} | tee -a {git_dir}/DSP-ROUTE.JSON",
            "sed -i s/a/b/ dsp-route-x.json",
            "rm dsp-route.json",
            "bash -c 'cat x > dsp-route.json'",
            # programs that read a file and can write another are no readers
            "xxd x dsp-route.json",
            "less -o dsp-route.json x",
            "less --log-file=dsp-route.json x",
            # rg runs programs by option, env and config file, so is no reader
            "rg --pre ./w.sh x dsp-route.json",
            "rg --pre=./w.sh x dsp-route.json",
            "rg --pre-glob '*.json' x dsp-route.json",
            "rg -n x dsp-route.json",
            "rg -e x -- --pre dsp-route.json",
            # a reader's option that writes a file, after `--` too
            "file -C -m dsp-route.json",
            "file --comp -m dsp-route.json",
            "file -m dsp-route.json -- -C",
        )
        for command in writes:
            out = self.bash(command)
            self.ok(
                f"an agent's `{command}`: denied with the text",
                support.hook_matches("deny:" + re.escape(AGENT_DENY), out),
                out,
            )
        # the deny names what matched: a redirect writes the marker; a word of a
        # program the check cannot read as a plain read only names it
        named = "a route marker, and the check cannot read that as a plain read"
        for command, matched in (
            (
                "bash -c 'cat x > dsp-route.json'",
                "`cat x` writes dsp-route.json, a route marker",
            ),
            ("rm dsp-route.json", f"`rm dsp-route.json` names dsp-route.json, {named}"),
            (
                "rg -n x dsp-route.json",
                f"`rg -n x dsp-route.json` names dsp-route.json, {named}",
            ),
            ("file -C -m dsp-route.json", f"names dsp-route.json, {named}"),
            (f"{rs} --sins off", "runs route_state.py's --activate, which writes"),
            (
                f"cat {RS} | python3 - {self.P} --phase 1 --end",
                f"`python3 - {self.P} --phase 1 --end` runs a Python program",
            ),
        ):
            out = self.bash(command)
            self.ok(
                f"an agent's `{command}`: the deny names {matched}",
                support.hook_matches("deny:" + re.escape(matched), out),
                out,
            )
        for command, agent in (
            *((c, None) for c in writes[:5]),
            # reads, and a program that names route_state but no mode, run
            ("python3 -c 'import route_state'", "a1"),
            # a line too deep for the reader: the check raises, and the call runs (U18)
            ("echo " + "$(echo " * 200 + "x" + ")" * 200, "a1"),
            ("grep -n route_state x.py | python3 -", "a1"),
            (f"python3 < {RS}", "a1"),
            (f"python3 -c \"import runpy; runpy.run_path('{RS}')\" {self.P}", "a1"),
            ("bash -c 'cat dsp-route.json'", "a1"),
            (f"jq . {git_dir}/dsp-route-x.json", "a1"),
            ("grep -c x dsp-route.json < dsp-route.json", "a1"),
            ("file -b dsp-route.json", "a1"),
            (f"route_state.py {self.P} --phase 1", "a1"),
            (f"python3 {RS} {self.P} --phase 1 --short", "a1"),
            (f"python3 {RS} {self.P} --phase 1 --next", "a1"),
            (f"route_state.py {self.P} --phase 1 --all --sections 3-", "a1"),
            ("grep -n -- --gate-rule x.py", "a1"),
            ("pytest -k gate_rule", "a1"),
            ("python3 -m pytest tests/test_route_state.py -q", "a1"),
            ("echo route_state.py --review off", "a1"),
            # no word is a marker's file name
            ("rg -n dsp-route skills/", "a1"),
        ):
            out = self.bash(command, agent)
            self.ok(
                f"{'the lead' if agent is None else 'an agent'}'s `{command}`: no "
                "decision",
                "permissionDecision" not in out,
                out,
            )
        marker = self.MK(self.R)
        link = self.T / "notes.json"
        link.unlink(missing_ok=True)
        link.symlink_to(marker)
        # a symlink loop cannot be followed to its target, so it counts as a hit
        loop_a, loop_b = self.T / "loop-a.json", self.T / "loop-b.json"
        for a, b in ((loop_a, loop_b), (loop_b, loop_a)):
            a.unlink(missing_ok=True)
            a.symlink_to(b)
        for tool, path, agent, denied in (
            ("Write", str(marker.parent / "dsp-route.json"), "a1", True),
            ("Edit", str(marker), "a1", True),
            ("Write", str(marker.parent / marker.name.upper()), "a1", True),
            ("Write", str(link), "a1", True),
            ("Write", str(loop_a), "a1", True),
            ("Write", str(self.T / "plain/notes.json"), "a1", False),
            ("Write", str(marker.parent / "dsp-route-notes.md"), "a1", False),
            # the lead's edit tools are refused too, with its own text
            ("Write", str(marker), None, True),
        ):
            out = self.edit(tool, path, agent)
            who = "the lead" if agent is None else "an agent"
            text = LEAD_EDIT if agent is None else re.escape(AGENT_DENY)
            self.ok(
                f"{who}'s {tool} of {path.rpartition('/')[2]}: "
                + ("denied with the text" if denied else "no decision"),
                support.hook_matches("deny:" + text, out)
                if denied
                else "permissionDecision" not in out,
                out,
            )
        from dsp_route.holds import marker_write  # the hook imports it lazily (TID253)

        # The stated limit: a renamed copy of the script is not seen. (The outward
        # check refuses this one: the command writes the script it then runs.)
        copy = (
            f"cp {RS} {scripts}/rs.py && python3 {scripts}/rs.py {self.P} "
            "--phase 1 --activate --review off"
        )
        # And a program body that builds the script's name.
        built = (
            f"python3 -c \"import runpy; runpy.run_path('{scripts}/route_' + "
            f"'state.py')\" {self.P} --phase 1 --activate"
        )
        for what, command in (("a renamed copy", copy), ("a built name", built)):
            self.ok(
                f"{what} of the script is the check's stated limit",
                not marker_write(
                    {
                        "tool_name": "Bash",
                        "tool_input": {"command": command},
                        "agent_id": "a1",
                    }
                ),
            )
