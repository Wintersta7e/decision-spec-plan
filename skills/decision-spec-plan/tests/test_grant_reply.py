# SPDX-License-Identifier: MIT
"""The reply rule: a bare yes grants what the lead's one question named, step by step.

A typed reply is bound to the lead's finished turn it answers through the transcript's
`parentUuid` chain, an AskUserQuestion label to the question it answers. The question is
re-read from the transcript at every use; the stored `asked_question` is a report only.
"""

import json
from typing import cast

import support
from support import RS, jline, ts
from test_gate_rulings import answered, asked, context, question, typed
from test_grant_cover import Hook
from test_route_grants import REFUSED, Grants

BUDGET_Q = "Can I set the budget to 90M for this route?"
# a budget question in free words: the step grammar does not read it
FREE_BUDGET_Q = (
    "Should I start phase 7 with a 90M budget, beginning with the code harvester?"
)
STATUS = "Phase 14 is merged and its report is written."
MERGE_Q = "Can I merge PR #5?"
FIELD_Q = (
    "Can I push branch feature-x to origin, merge its pull request into main, and "
    "publish release v1.10.0 for this route?"
)
LABEL = "Yes, all of it (Recommended)"


def chain(*lines: str) -> list[str]:
    """Transcript lines as one `parentUuid` chain: each one's parent the one before."""
    out: list[str] = []
    for i, line in enumerate(lines):
        record = cast("dict[str, object]", json.loads(line))
        record.update(uuid=f"u{i}", parentUuid=f"u{i - 1}" if i else None)
        out.append(jline(record))
    return out


def reworded(line: str, text: str) -> str:
    """The lead's finished turn line with its text replaced, its timestamp kept."""
    record = cast("dict[str, dict[str, object]]", json.loads(line))
    record["message"]["content"] = [{"type": "text", "text": text}]
    return jline(record)


def queued(offset: float, prompt: str) -> str:
    """A prompt the user queued while the lead worked, `offset` seconds from now."""
    return jline(
        {
            "type": "attachment",
            "timestamp": ts(offset),
            "attachment": {
                "type": "queued_command",
                "prompt": prompt,
                "origin": {"kind": "human"},
            },
        }
    )


def compacted(offset: float) -> str:
    """A compaction's boundary record, `offset` seconds from now."""
    return jline(
        {"type": "system", "subtype": "compact_boundary", "timestamp": ts(offset)}
    )


class ReplyGrants(Grants):
    """AC-P15-3-5: a yes to the lead's one question grants what that question named."""

    def test_proceed_grants_budget(self) -> None:
        """A proceed to a message whose last paragraph asks for 90M grants 90M."""
        lead = support.said(-100, f"{STATUS}\n\n{BUDGET_Q}")
        self.lead(*chain(lead, typed(-50, "proceed")))
        r = self.grant("budget", "90M", "proceed")
        got = [(g.get("ceiling"), g.get("asked_question")) for g in self.grants()]
        self.ok("budget 90M granted", r.code == 0, r.out)
        self.ok("its question recorded", got == [(90.0, BUDGET_Q)], got)

    def test_label_grants_budget(self) -> None:
        """A selected label on that question grants the same; its option text never."""
        q = question(BUDGET_Q, [(LABEL, "start now"), ("Not yet", "wait")])
        self.lead(asked(-100, q), answered(-50, q, LABEL))
        r = self.grant("budget", "90M", LABEL)
        got = [(g.get("ceiling"), g.get("asked_question")) for g in self.grants()]
        self.ok("budget 90M granted", r.code == 0, r.out)
        self.ok("its question recorded", got == [(90.0, BUDGET_Q)], got)

    def test_free_budget_question_refused(self) -> None:
        """A proceed to a budget question in free words grants nothing: rule R."""
        lead = support.said(-100, f"{STATUS}\n\n{FREE_BUDGET_Q}")
        self.lead(*chain(lead, typed(-50, "proceed")))
        r = self.grant("budget", "90M", "proceed")
        self.ok("refused, rule R", r.code == REFUSED and "rule R" in r.out, r.out)
        self.ok("nothing recorded", not self.grants(), self.grants())

    def test_yes_label_grants_each_step(self) -> None:
        """A selected Yes grants the push and the release its question named."""
        q = question(FIELD_Q, [("Yes", "go"), ("No", "stop")])
        self.lead(asked(-100, q), answered(-50, q, "Yes"))
        for scope in ("origin:push@feature-x", "release@v1.10.0"):
            r = self.grant("outward", scope, "Yes")
            self.ok(f"{scope} granted", r.code == 0, r.out)
        got = [g.get("asked_question") for g in self.grants()]
        self.ok("each records the question", got == [FIELD_Q, FIELD_Q], got)

    def test_words_grant_no_question(self) -> None:
        """A grant from the user's own words records no question."""
        self.lead(*chain(support.said(-100, "done"), typed(-50, "merge PR #5")))
        r = self.grant("outward", "mr-merge!5", "merge PR #5")
        got = [g.get("asked_question", "absent") for g in self.grants()]
        self.ok("granted with asked_question null", r.code == 0 and got == [None], got)


class ReplyRefusals(Grants):
    """AC-P15-3-6: each reply grants nothing; R's refusal only for a reply's shape."""

    def refused_as(self, what: str, quote: str, why: str, *lines: str) -> None:
        """mr-merge!5 from quote, the transcript lines, refused naming why, not R."""
        self.lead(*lines)
        r = self.grant("outward", "mr-merge!5", quote)
        self.ok(
            f"{what}: refused, {why}",
            r.code == REFUSED and why in r.out and not self.grants(),
            r.out,
        )
        if why != "rule R":
            self.ok(f"{what}: not R's refusal", "rule R" not in r.out, r.out)

    def test_bound_question_grants(self) -> None:
        """The control: a yes to the one question grants mr-merge!5."""
        self.lead(*chain(support.said(-100, MERGE_Q), typed(-50, "yes")))
        r = self.grant("outward", "mr-merge!5", "yes")
        got = [g.get("asked_question") for g in self.grants()]
        self.ok("granted", r.code == 0 and got == [MERGE_Q], (r.out, got))

    def test_two_questions(self) -> None:
        """Two questions in the lead's message."""
        two = support.said(-100, f"{MERGE_Q} Can I close PR #6?")
        self.refused_as(
            "two questions", "yes", "rule R", *chain(two, typed(-50, "yes"))
        )

    def test_no_question(self) -> None:
        """A status message asks nothing."""
        lead = support.said(-100, STATUS)
        self.refused_as("no question", "yes", "rule R", *chain(lead, typed(-50, "yes")))

    def test_no_wait(self) -> None:
        """A "no, wait" is doubt: rule 2."""
        lines = chain(support.said(-100, MERGE_Q), typed(-50, "no, wait"))
        self.refused_as("no, wait", "no, wait", "rule 2", *lines)

    def test_or_question(self) -> None:
        """A question offering a choice."""
        lead = support.said(-100, "Can I merge PR #5 or close it?")
        self.refused_as(
            "an or question", "yes", "rule R", *chain(lead, typed(-50, "yes"))
        )

    def test_but_question(self) -> None:
        """A question holding `but`."""
        lead = support.said(-100, "Can I merge PR #5 but keep the branch?")
        self.refused_as(
            "a but question", "yes", "rule R", *chain(lead, typed(-50, "yes"))
        )

    def test_skip_question(self) -> None:
        """A question holding `skip`."""
        lead = support.said(-100, "Can I merge PR #5 and skip the checks?")
        self.refused_as(
            "a skip question", "yes", "rule R", *chain(lead, typed(-50, "yes"))
        )

    def test_status_turn_between(self) -> None:
        """A reply after a status turn answers the status, not the question."""
        lines = chain(
            support.said(-100, MERGE_Q), support.said(-80, STATUS), typed(-50, "yes")
        )
        self.refused_as("after a status turn", "yes", "rule R", *lines)

    def test_queued_prompt(self) -> None:
        """A queued prompt on the chain binds no question: the rules alone refuse."""
        lines = chain(
            support.said(-100, MERGE_Q), queued(-80, "and rebase"), typed(-50, "yes")
        )
        self.refused_as("a queued prompt on the chain", "yes", "rule 3", *lines)

    def test_compaction(self) -> None:
        """A compaction on the chain binds no question."""
        lines = chain(support.said(-100, MERGE_Q), compacted(-80), typed(-50, "yes"))
        self.refused_as("a compaction on the chain", "yes", "rule 3", *lines)

    def test_answer_key_doubt(self) -> None:
        """An answer whose question holds "without"."""
        q = question("Can I merge PR #5 without the review?", [("Yes", "merge")])
        self.refused_as(
            "a key holding without",
            "Yes",
            "rule R",
            asked(-100, q),
            answered(-50, q, "Yes"),
        )

    def test_narrowed_reply(self) -> None:
        """A "yes, you can push" grants no merge the question also asked about."""
        lead = support.said(-100, "Can I push branch feat and merge PR #5?")
        lines = chain(lead, typed(-50, "yes, you can push"))
        self.refused_as("a narrowed reply", "yes, you can push", "rule 4", *lines)

    def test_not_a_reply(self) -> None:
        """Words the question never said: the rules alone decide, rule 4's refusal."""
        lines = chain(support.said(-100, MERGE_Q), typed(-50, "yes, push to staging"))
        self.refused_as(
            "yes, push to staging", "yes, push to staging", "rule 4", *lines
        )

    def test_no_ids(self) -> None:
        """A transcript without uuid fields binds nothing."""
        lines = (support.said(-100, MERGE_Q), typed(-50, "yes"))
        self.refused_as("no uuid fields", "yes", "rule 3", *lines)


FX_Q = "Can I push to branch feature-x for this route?"


class OptionAbout(Grants):
    """The selected option's description holds no doubt, or its Yes grants nothing."""

    def answer(self, about: str) -> tuple[int, str]:
        """A selected Yes on FX_Q whose option reads about: the grant's code, output."""
        q = question(FX_Q, [("Yes", about), ("No", "keep it local")])
        self.lead(asked(-100, q), answered(-50, q, "Yes"))
        r = self.grant("outward", "push@feature-x", "Yes")
        return r.code, r.out

    def test_doubt_refuses(self) -> None:
        """A "not" in the selected option's description: refused, rule R."""
        code, out = self.answer("Grants push only, not the release")
        self.ok("refused, rule R", code == REFUSED and "rule R" in out, out)
        self.ok("nothing recorded", not self.grants(), self.grants())

    def test_plain_grants(self) -> None:
        """A description free of doubt: the Yes grants the push."""
        code, out = self.answer("Grants push of branch feature-x")
        self.ok("granted", code == 0, out)

    def test_empty_or_restating_grants(self) -> None:
        """An empty description, or one that only restates the step, grants."""
        for about in ("", "Push to branch feature-x"):
            code, out = self.answer(about)
            self.ok(f"{about!r}: granted", code == 0, out)

    def test_narrowing_refuses(self) -> None:
        """A word that declines, narrows or keeps the step local: refused, rule R."""
        for about in NARROWING_ABOUT:
            self.grants_nothing(about, *self.answer(about))

    def test_other_step_refuses(self) -> None:
        """A verb word or a target the question's step does not name: refused."""
        for about in OTHER_STEP_ABOUT:
            self.grants_nothing(about, *self.answer(about))

    def test_unreadable_option_refuses(self) -> None:
        """A label two options share, or none, or a question not asked once: refused."""
        yes = ("Yes", "Grants push of branch feature-x")
        no = ("No", "Grants nothing")
        rows = {
            "two options labelled Yes": ([question(FX_Q, [yes, yes, no])], "Yes"),
            "no option labelled Yes": ([question(FX_Q, [("Push", yes[1]), no])], "Yes"),
            "another option a bare yes": (
                [question(FX_Q, [yes, ("OK", "Grants nothing"), no])],
                "Yes",
            ),
            "the question not in the record": (
                [question("Can I push to branch feature-y?", [yes, no])],
                "Yes",
            ),
            "the question asked twice": (
                [question(FX_Q, [yes, no]), question(FX_Q, [no, ("Yes", "keep")])],
                "Yes",
            ),
        }
        for what, (questions, label) in rows.items():
            self.lead(
                asked(-100, question(FX_Q, [yes, no])),
                answered_as(-50, questions, FX_Q, label),
            )
            r = self.grant("outward", "push@feature-x", label)
            self.grants_nothing(what, r.code, r.out)

    def grants_nothing(self, what: str, code: int, out: str) -> None:
        """The Yes for what was refused by rule R and recorded nothing."""
        self.ok(f"{what}: refused, rule R", code == REFUSED and "rule R" in out, out)
        self.ok(f"{what}: nothing recorded", not self.grants(), self.grants())


# a selected option's description that declines, narrows or keeps the step local
NARROWING_ABOUT = (
    "Declines for now",
    "Rejects for now",
    "Deny for now",
    "Denies for now",
    "Cancels for now",
    "Aborts for now",
    "Discards for now",
    "Skipping for now",
    "Keeps it locally",
    "Only for now",
    "Just for now",
    "Stays for now",
    "Don\u2019t push",
)
# a description naming a verb word or a target FX_Q's one step does not
OTHER_STEP_ABOUT = (
    "Push and merge feature-x",
    "Publishes feature-x",
    "Grants push of branch feature-y",
    "Grants push of branch develop",
    "Pushes to fork",
    "Grants push into main",
)


def answered_as(
    offset: float, questions: list[dict[str, object]], key: str, value: str
) -> str:
    """The user's answer value to the question key, its record asking questions."""
    said = f'Your questions have been answered: "{key}"="{value}"'
    return jline(
        {
            "type": "user",
            "timestamp": ts(offset),
            "toolUseResult": {"questions": questions, "answers": {key: value}},
            "message": {
                "role": "user",
                "content": [
                    {"type": "tool_result", "tool_use_id": "q1", "content": said}
                ],
            },
        }
    )


class ReDerived(Hook):
    """AC-P15-3-9: a reply's grant stands only while its question is re-proven."""

    def granted(self) -> list[str]:
        """A yes to MERGE_Q granting mr-merge!5; the transcript's lines."""
        lines = chain(support.said(-100, MERGE_Q), typed(-50, "yes"))
        self.lead(*lines)
        r = self.grant("outward", "mr-merge!5", "yes")
        self.ok("mr-merge!5 granted", r.code == 0, r.out)
        self.passes("gh pr merge 5")
        return lines

    def test_two_questions_later(self) -> None:
        """The bound message rewritten to two questions: the call is asked."""
        lines = self.granted()
        self.lead(reworded(lines[0], f"{MERGE_Q} Can I close PR #6?"), lines[1])
        self.asks("gh pr merge 5")

    def test_user_record_inserted(self) -> None:
        """A user record put on the chain: the call is asked."""
        lines = self.granted()
        said, yes = (cast("dict[str, object]", json.loads(x)) for x in lines)
        self.lead(*chain(jline(said), typed(-70, "hm"), jline(yes)))
        self.asks("gh pr merge 5")

    def test_question_edited(self) -> None:
        """The stored question edited to another: it covers as before."""
        _ = self.granted()
        m = self.mk()
        grants = cast("list[dict[str, object]]", m["grants"])
        grants[0]["asked_question"] = "Can I close PR #6?"
        _ = self.MK(self.R).write_text(json.dumps(m) + "\n")
        self.passes("gh pr merge 5")

    def test_hand_written(self) -> None:
        """An entry with a question and no bound source covers nothing."""
        lines = self.granted()
        records = [cast("dict[str, object]", json.loads(x)) for x in lines]
        unbound = [
            jline({k: v for k, v in r.items() if k not in ("uuid", "parentUuid")})
            for r in records
        ]
        self.lead(*unbound)
        self.asks("gh pr merge 5")


CROSS = "merge and close PRs 5 and 6"
CROSS_SCOPE = "mr-merge,mr-close!5,!6"


def ask_text(scope: str) -> str:
    """grants.ask_text of the outward scope: the question a yes to grants it."""
    from dsp_route import grants

    s = grants.parse_scope("outward", scope)
    assert not isinstance(s, str), s
    return grants.ask_text(s)


class UnpairedAsk(Grants):
    """AC-P15-3-23: a typed pair no step proves is refused with the question to ask."""

    def test_unproven_pairs_ask(self) -> None:
        """Merge #5 and #6 is unproven: refused, the question printed; close #6 not."""
        self.lead(*chain(support.said(-100, STATUS), typed(-50, CROSS)))
        for scope in (CROSS_SCOPE, "mr-merge!6"):
            r = self.grant("outward", scope, CROSS)
            self.ok(
                f"{scope}: refused, its question printed",
                r.code == REFUSED and f'"{ask_text(scope)}"' in r.out,
                r.out,
            )
        self.ok("nothing recorded", not self.grants(), self.grants())
        r = self.grant("outward", "mr-close!6", CROSS)
        self.ok("mr-close!6 granted alone", r.code == 0, r.out)

    def test_yes_to_the_question(self) -> None:
        """A yes to the printed question grants all four pairs through the reply."""
        q = ask_text(CROSS_SCOPE)
        self.lead(*chain(support.said(-100, f"{STATUS}\n\n{q}"), typed(-50, "yes")))
        r = self.grant("outward", CROSS_SCOPE, "yes")
        got = [
            (g.get("verb"), g.get("item"), g.get("asked_question"))
            for g in self.grants()
        ]
        want = [
            (verb, item, q)
            for verb in ("mr-merge", "mr-close")
            for item in ("!5", "!6")
        ]
        self.ok(
            "four entries, each answering it", r.code == 0 and got == want, (r.out, got)
        )


COUNT = "grants: 1 from the user's words, 1 answering the lead's question"
CLOSE_Q = "Can I close PR #6?"


class Reports(Grants):
    """AC-P15-3-15: the count line, a reply grant's question, an mr-* grant's forms."""

    def state(self) -> str:
        """The round's state the hook injects after a tool call, from scratch."""
        self.unthrottle()
        self.rm(*self.MK(self.R).parent.glob("*.last"))
        event = support.ev("PostToolUse", "s1", '"tool_name":"Read"')
        return context(self.hook_out(event).out)

    def plain(self) -> str:
        """The plain report of the route."""
        return self.py(RS, self.P, "--phase", "1", "--repo", self.R, merge=True).out

    def two(self) -> tuple[str, str]:
        """G1 from the user's words, G2 a yes to CLOSE_Q: their recorded lines."""
        self.lead(*chain(support.said(-100, STATUS), typed(-50, "merge PR #5")))
        words = self.grant("outward", "mr-merge!5", "merge PR #5").out
        self.lead(*chain(support.said(-100, CLOSE_Q), typed(-50, "yes")))
        reply = self.grant("outward", "mr-close!6", "yes").out
        return words, reply

    def test_count_line(self) -> None:
        """Both reports end with the count line; G2's row names its question."""
        _ = self.two()
        for where, out in (("injected", self.state()), ("plain", self.plain())):
            self.ok(f"{where}: the count line", COUNT in out.splitlines(), out)
            row = next((s for s in out.splitlines() if s.startswith("G2 ")), "")
            self.ok(
                f"{where}: G2's row answers its question, used 0×",
                f'"yes" answering "{CLOSE_Q}" (' in row and row.endswith("used 0×"),
                out,
            )

    def test_recorded_lines(self) -> None:
        """A reply's recorded line names its question; an mr-* line names its forms."""
        words, reply = self.two()
        self.ok(
            "the words: no question, the number form",
            "answering" not in words
            and '"merge PR #5"; covers the number and URL forms of !5 only\n' in words,
            words,
        )
        self.ok(
            "the reply: its question, the number form",
            f'"yes" answering "{CLOSE_Q}"; covers the number and URL forms of !6 only'
            in reply,
            reply,
        )
        self.lead(*chain(support.said(-100, STATUS), typed(-50, "merge feat")))
        r = self.grant("outward", "mr-merge@feat", "merge feat")
        self.ok(
            "a branch: the branch and bare forms",
            "; covers the branch form and the bare form on feat only" in r.out,
            r.out,
        )
