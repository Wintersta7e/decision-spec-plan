# SPDX-License-Identifier: MIT
"""`route_state.py --gate-only`: the push gate on its own, with no route.

A push Claude Code runs needs a gate log of that commit; a push from a terminal passes;
a gate log written by hand is refused in any session; no other hold of the route arms.
"""

import json
import shlex
from pathlib import Path
from typing import ClassVar, cast

from typing_extensions import override

import support
from dsp_route.common import route_slug
from support import RS, Result, grep

CLAUDE = {"CLAUDECODE": "1"}
REFUSED = 2  # the exit code of a --gate-only that writes nothing


def gate_marker(repo: Path) -> Path:
    """The gate's marker in repo: its planning dir is <repo>/.git/dsp-gate."""
    return repo / ".git" / f"dsp-route-{route_slug(str(repo / '.git/dsp-gate'))}.json"


def read(path: Path) -> dict[str, object]:
    """The JSON object in path."""
    return cast("dict[str, object]", json.loads(path.read_text()))


class GateOnly(support.Sandbox):
    """Repository r with a bare origin, git's hooks run (no global core.hooksPath)."""

    no_hooks: ClassVar[bool] = False

    @override
    @classmethod
    def setUpClass(cls) -> None:
        """Create r at one commit and its bare origin."""
        super().setUpClass()
        cls.R: Path = cls.T / "r"
        _ = cls.git("init", "-q", "--bare", "-b", "main", cls.T / "r.git")
        _ = cls.git("init", "-q", "-b", "main", cls.R)
        _ = cls.write(cls.R / "f", "a\n")
        _ = cls.git("-C", cls.R, "add", "f")
        _ = cls.git("-C", cls.R, "commit", "-q", "-m", "one")
        _ = cls.git("-C", cls.R, "remote", "add", "origin", cls.T / "r.git")
        cls.LOGS: Path = cls.R / ".git/dsp-gate"
        cls.MARKER: Path = gate_marker(cls.R)
        cls.ENTRY: Path = cls.HOME / ".claude/dsp-routes/gates" / cls.MARKER.name

    def gate_only(self, *extra: str, repo: Path | None = None) -> Result:
        """`route_state.py --gate-only` on repo (default r), from session g1."""
        return self.py(
            RS,
            "--gate-only",
            "--repo",
            repo or self.R,
            *extra,
            session="g1",
            merge=True,
        )

    def push(self, ref: str, *, claude: bool = True) -> Result:
        """`git push origin <ref>` from r, in a Claude Code shell unless not claude."""
        return self.run_(
            ["git", "push", "-q", "origin", ref],
            cwd=self.R,
            env=CLAUDE if claude else None,
            merge=True,
        )

    def remote(self, ref: str) -> str | None:
        """The commit origin's ref names, None when it has none."""
        r = self.git(
            "-C", self.T / "r.git", "rev-parse", "-q", "--verify", ref, check=False
        )
        return r.out if r.code == 0 else None

    def gate(self, command: str) -> Result:
        """gate.py run as gate `full` on r's HEAD with command."""
        return self.py(
            "gate.py", self.LOGS, "full", "--repo", self.R, "--", command, merge=True
        )

    def commit(self, text: str) -> str:
        """A commit on r's main that changes f to text; its SHA."""
        _ = self.write(self.R / "f", text)
        _ = self.git("-C", self.R, "commit", "-q", "-am", text.strip())
        return self.rev(self.R)

    def write_event(self, path: Path) -> str:
        """A PreToolUse Write of path by session x, which no route registered."""
        tool = {"file_path": str(path), "content": "sha=0 dirty=0\nexit=0\n"}
        extra = f'"tool_name":"Write","tool_input":{json.dumps(tool)}'
        return support.ev("PreToolUse", "x", extra)

    def test_gate_only(self) -> None:
        """On, held, gated, passed, forged log refused, bypass asked, off: in order."""
        self.turns_on()
        self.holds_an_ungated_push()
        self.passes_a_gated_push()
        self.refuses_a_hand_written_log()
        self.asks_for_a_bypass()
        self.asks_before_its_state_changes()
        self.turns_off()

    def turns_on(self) -> None:
        """The marker, its entry and the hook are written; no session is registered."""
        r = self.gate_only()
        self.ok("--gate-only exits 0", r.code == 0, r.out)
        self.ok(
            "it says the gate is on and how to run it",
            grep(r.out, "^gate on: ", E=True)
            and grep(r.out, "pre-push hook installed")
            and grep(r.out, f"gate.py {self.LOGS} '<name>' --", F=True),
            r.out,
        )
        marker = read(self.MARKER)
        self.ok(
            "the marker is the gate's, its planning dir in the git dir",
            marker.get("gate_only") is True
            and marker.get("planning_dir") == str(self.LOGS),
            marker,
        )
        entry = read(self.ENTRY)
        self.ok("the entry names the marker", entry.get("marker") == str(self.MARKER))
        hook = self.R / ".git/hooks/pre-push"
        self.ok(
            "the pre-push hook is installed",
            hook.is_file() and "decision-spec-plan pre-push" in hook.read_text(),
        )
        self.ok(
            "no session is registered",
            not (self.HOME / ".claude/dsp-routes/g1.json").exists(),
        )
        again = self.gate_only()
        self.ok("a second --gate-only exits 0", again.code == 0, again.out)

    def holds_an_ungated_push(self) -> None:
        """Claude Code's push of an ungated commit is held; a terminal's passes."""
        r = self.push("main")
        self.ok(
            "a push from Claude Code with no gate log is held",
            r.code != 0
            and grep(r.out, "not gated: refs/heads/main")
            and grep(r.out, "(decision-spec-plan gate on: ", F=True),
            r.out,
        )
        self.ok("the held push sent nothing", self.remote("main") is None)
        r = self.push("main:refs/heads/term", claude=False)
        self.ok("a push from a terminal passes", r.code == 0, r.out)

    def passes_a_gated_push(self) -> None:
        """A green gate log of the commit lets it out; a red one holds the next."""
        r = self.gate("true")
        self.ok("the gate ran green", r.code == 0, r.out)
        r = self.push("main")
        self.ok("a gated push goes out", r.code == 0, r.out)
        self.ok("origin has main", self.remote("main") == self.rev(self.R))
        sha = self.commit("b\n")
        r = self.gate("false")
        self.ok("the gate ran red", r.code != 0, r.out)
        r = self.push("main")
        self.ok(
            "a commit whose gate failed is held",
            r.code != 0 and grep(r.out, f"not gated: refs/heads/main = {sha[:12]}"),
            r.out,
        )

    def refuses_a_hand_written_log(self) -> None:
        """Any session's hand-written gate log is refused while a gate is on."""
        _ = self.hook(
            "deny:a gate log holds only what the gate printed",
            self.write_event(self.LOGS / "lanes/full-gate.log"),
        )
        _ = self.hook("silent", self.write_event(self.R / "notes.md"))

    def asks_for_a_bypass(self) -> None:
        """A bypass is the user's to approve, and never an agent's."""
        cmd = "DSP_SKIP_PUSH_GUARD=1 git push origin main"
        _ = self.guard("ask", self.R, cmd)
        _ = self.guard(2, self.R, cmd, agent="a1")

    def bash_event(self, command: str, *, agent: bool = False) -> str:
        """A PreToolUse Bash call by session x, from agent a1 when agent."""
        extra = f'"tool_name":"Bash","tool_input":{json.dumps({"command": command})}'
        return support.ev(
            "PreToolUse", "x", ('"agent_id":"a1",' if agent else "") + extra
        )

    def asks_before_its_state_changes(self) -> None:
        """Turning the gate off, or editing its marker or entry, is the user's call."""
        off = f"python3 {RS} --gate-only --off --repo {self.R}"
        asked = "ask:only[\\s\\S]*the user turns it off"
        for command in (
            off,
            f"rm {self.ENTRY}",
            f"rm -rf {self.HOME}/.claude/dsp-routes",
            f"echo '{{}}' > {self.HOME}/.claude/dsp-routes/gates/x.json",
        ):
            _ = self.hook(asked, self.bash_event(command))
        tool = {"file_path": str(self.MARKER), "content": "{}"}
        write = f'"tool_name":"Write","tool_input":{json.dumps(tool)}'
        _ = self.hook(asked, support.ev("PreToolUse", "x", write))
        _ = self.hook(
            "deny:only the user turns a gate off", self.bash_event(off, agent=True)
        )
        _ = self.hook("silent", self.bash_event(f"cat {self.ENTRY}"))
        _ = self.hook("silent", self.bash_event("git status"))
        _ = self.hook("silent", self.bash_event(f"find {self.HOME}/.claude/dsp-routes"))

    def turns_off(self) -> None:
        """--off removes the marker and the entry; the push and the log write pass."""
        r = self.gate_only("--off")
        self.ok(
            "--off removes the marker and the entry",
            r.code == 0
            and not self.MARKER.exists()
            and not self.ENTRY.exists()
            and grep(r.out, f"removed {self.MARKER}", F=True),
            r.out,
        )
        r = self.gate_only("--off")
        self.ok(
            "a second --off says the gate is not on",
            r.code == 0 and grep(r.out, "the gate is not on in"),
            r.out,
        )
        _ = self.hook("silent", self.write_event(self.LOGS / "lanes/full-gate.log"))
        r = self.push("main")
        self.ok("with the gate off the push goes out", r.code == 0, r.out)

    def test_refusals(self) -> None:
        """Outside a work tree, or over a route's marker, nothing is written."""
        r = self.gate_only(repo=self.T)
        self.ok(
            "outside a work tree: exit 2",
            r.code == REFUSED and grep(r.out, "is not inside a git work tree"),
            r.out,
        )
        other = self.T / "o"
        _ = self.init_repo(other)
        marker = gate_marker(other)
        route = '{"planning_dir": "x"}\n'
        _ = self.write(marker, route)
        for extra in ((), ("--off",)):
            r = self.gate_only(*extra, repo=other)
            self.ok(
                f"a route's marker is left as it was  {' '.join(extra)}",
                r.code == REFUSED and marker.read_text() == route,
                r.out,
            )
        unreadable = b"{not json\n"
        _ = marker.write_bytes(unreadable)
        r = self.gate_only(repo=other)
        self.ok(
            "a marker file that does not parse is left as it was",
            r.code == REFUSED and marker.read_bytes() == unreadable,
            r.out,
        )


class GateOnlyHooksPath(support.Sandbox):
    """Git's global core.hooksPath names a user-level directory (no_hooks)."""

    def test_hooks_path(self) -> None:
        """No hook is written; the printed install command writes it there."""
        repo, origin = self.T / "h", self.T / "h.git"
        _ = self.git("init", "-q", "--bare", "-b", "main", origin)
        _ = self.init_repo(repo)
        _ = self.git("-C", repo, "remote", "add", "origin", origin)
        r = self.py(RS, "--gate-only", "--repo", repo, merge=True)
        line = next(
            (x for x in r.out.splitlines() if "then run: " in x and "--install" in x),
            "",
        )
        self.ok(
            "--gate-only names the user-level directory and the install command",
            r.code == 0 and grep(r.out, "^core.hooksPath is ", E=True) and bool(line),
            r.out,
        )
        argv = shlex.split(line.split("then run: ", 1)[1])
        r = self.run_(argv, cwd=repo, merge=True)
        hook = self.T / "no-hooks/pre-push"
        self.ok(
            "the printed command installs the hook there",
            r.code == 0 and hook.is_file(),
            r.out,
        )
        push = ["git", "push", "-q", "origin", "main"]
        r = self.run_(push, cwd=repo, env=CLAUDE, merge=True)
        self.ok(
            "a push from Claude Code with no gate log is held",
            r.code != 0 and grep(r.out, "not gated: refs/heads/main"),
            r.out,
        )
        logs = repo / ".git/dsp-gate"
        r = self.py("gate.py", logs, "full", "--repo", repo, "--", "true", merge=True)
        r = self.run_(push, cwd=repo, env=CLAUDE, merge=True)
        self.ok("a gated push goes out", r.code == 0, r.out)
