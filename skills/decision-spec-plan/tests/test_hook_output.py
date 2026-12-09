# SPDX-License-Identifier: MIT
"""Every `route_state.py --hook` run prints one output document (AC-P14-2-24).

The host reads one JSON document from a hook: a deny and a context line printed in one
run made two, and one of them was lost.
"""

import contextlib
import io
import json
from typing import cast

import support
from dsp_route import common
from support import ev, human, jline, ts


def documents(out: str) -> list[object]:
    """The JSON documents out holds, in order; a stray text raises."""
    decoder = json.JSONDecoder()
    found: list[object] = []
    i, out = 0, out.strip()
    while i < len(out):
        doc, i = cast("tuple[object, int]", decoder.raw_decode(out, i))
        found.append(doc)
        while i < len(out) and out[i].isspace():
            i += 1
    return found


def buffered(*calls: tuple[str, str]) -> list[object]:
    """The documents one_output prints for calls: ("emit", text) or ("deny", reason)."""
    out = io.StringIO()
    with contextlib.redirect_stdout(out), common.one_output():
        for kind, text in calls:
            if kind == "deny":
                _ = common.deny(text)
            else:
                common.emit("PreToolUse", text)
    return documents(out.getvalue())


def context(doc: object) -> object:
    """The additionalContext of a hook output document, else None."""
    spec = common.as_dict((common.as_dict(doc) or {}).get("hookSpecificOutput"))
    return spec.get("additionalContext") if spec is not None else None


class OneOutput(support.Route):
    """Buffered deny and emit, and one document from a real hook run."""

    def test_one_document(self) -> None:
        """A deny wins over context lines; context lines share one document."""
        docs = buffered(("emit", "one"), ("emit", "two"), ("deny", "held"))
        reason = "route_state.py (hook): held"
        self.ok(
            "emit, emit, deny: the deny alone",
            len(docs) == 1
            and docs[0]
            == {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": "deny",
                    "permissionDecisionReason": reason,
                }
            },
            docs,
        )
        docs = buffered(("emit", "one"), ("emit", "two"))
        self.ok(
            "two emits: one document, both lines",
            len(docs) == 1 and context(docs[0]) == "one\ntwo",
            docs,
        )
        self.ok("nothing buffered: nothing printed", buffered() == [], buffered())

    def test_an_allowed_dispatch(self) -> None:
        """An allowed `exec-` dispatch prints one parseable document, its ETA."""
        _ = self.activate_route("--rung", "M")
        _ = self.write(self.LEAD, human(-3600) + "\n")
        budget = {
            "label": "w1",
            "estimate": 10,
            "phase": "1",
            "at": ts(-600),
            "session": "s1",
            "answered": ts(-590),
        }
        _ = self.write(self.P / "route-budget.json", json.dumps({"budgets": [budget]}))
        # one finished group of the route, so the ETA has a figure to give
        agents = self.HOME / ".claude/projects/p/s1/subagents"
        first = {
            "type": "user",
            "timestamp": ts(-7200),
            "message": {"role": "user", "content": "go"},
        }
        last = {
            "type": "assistant",
            "timestamp": ts(-6600),
            "message": {
                "id": "m",
                "stop_reason": "end_turn",
                "content": [{"type": "text", "text": "done"}],
            },
        }
        _ = self.write(
            agents / "agent-f1.jsonl", jline(first) + "\n" + jline(last) + "\n"
        )
        _ = self.write(
            agents / "agent-f1.meta.json",
            '{"name":"exec-p1-00-a","agentType":"dsp-deep"}\n',
        )
        event = ev(
            "PreToolUse",
            "s1",
            '"tool_name":"Agent","tool_input":{"name":"exec-p1-01-a"},'
            f'"tool_use_id":"t1","transcript_path":"{self.LEAD}"',
        )
        out = self.hook_out(event).out
        docs = documents(out)
        self.ok(
            "one document, the ETA",
            len(docs) == 1 and str(context(docs[0])).startswith("ETA exec-p1-01-a"),
            out,
        )
