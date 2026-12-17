# SPDX-License-Identifier: MIT
"""--end names the upkeep skill in one line, once the route marker itself is gone."""

import json
import shutil
from pathlib import Path
from typing import ClassVar

from typing_extensions import override

import support
from support import RS

SWITCH = "(DSP_UPKEEP=0 in settings env turns this line off)"
INSTALLED = (
    "upkeep: the route has ended — run the project-upkeep skill on {top} now " + SWITCH
)
ABSENT = "upkeep: no project-upkeep skill installed, nothing to run " + SWITCH
SKILL = Path(".claude/skills/project-upkeep/SKILL.md")


class UpkeepLine(support.Route):
    """The `upkeep:` line --end prints: which install it finds, and when it is silent.

    [p15] supersedes the route_state.py docstring's "--end ends the route: it removes
    the marker and every session's registry entry that names it, and prints each.":
    --end also prints one upkeep: line.
    """

    activate: ClassVar[bool] = False

    @override
    def setUp(self) -> None:
        """No install source, no settings, no route left by an earlier test."""
        for d in (
            self.HOME / ".claude/skills",
            self.HOME / ".claude/plugins",
            self.HOME / ".claude/dsp-routes",
            self.R / ".claude",
            self.WT / ".claude",
        ):
            shutil.rmtree(d, ignore_errors=True)
        (self.HOME / ".claude/settings.json").unlink(missing_ok=True)
        self.MK(self.R).unlink(missing_ok=True)

    def activated(self) -> None:
        """A route activated on R by session s1."""
        r = self.activate_route()
        assert r.code == 0, r.out

    def ended(self, repo: Path, env: dict[str, str] | None = None) -> support.Result:
        """`route_state.py --end` of the route, run with --repo repo."""
        return self.py(
            RS, self.P, "--phase", "1", "--repo", repo, "--end", env=env, merge=True
        )

    def end(self, repo: Path, env: dict[str, str] | None = None) -> support.Result:
        """Activate the route on R, then end it with --repo repo."""
        self.activated()
        return self.ended(repo, env)

    @staticmethod
    def upkeep(out: str) -> list[str]:
        """The `upkeep:` lines of out."""
        return [line for line in out.split("\n") if line.startswith("upkeep:")]

    def skill_at(self, base: Path) -> None:
        """A skills-directory copy of the upkeep skill under base."""
        _ = self.write(base / SKILL, "---\nname: project-upkeep\n---\n")

    def plugin_record(self, install: Path) -> None:
        """An installed_plugins.json entry for the upkeep plugin at install."""
        record = {
            "version": 2,
            "plugins": {"project-upkeep@example": [{"installPath": str(install)}]},
        }
        _ = self.write(
            self.HOME / ".claude/plugins/installed_plugins.json", json.dumps(record)
        )

    def enabled(self, path: Path, *, on: bool) -> None:
        """A settings file at path that turns the skills-dir upkeep plugin on or off."""
        _ = self.write(
            path, json.dumps({"enabledPlugins": {"project-upkeep@skills-dir": on}})
        )

    def test_installed_sources(self) -> None:
        """AC-P15-4-7: each install source, each switch value: the line or none."""
        install = self.T / "upkeep-install"
        install.mkdir(exist_ok=True)
        sources = (
            ("user skills dir", self.R, lambda: self.skill_at(self.HOME)),
            ("worktree skills dir", self.WT, lambda: self.skill_at(self.WT)),
            ("plugin record", self.R, lambda: self.plugin_record(install)),
        )
        cases = 0
        for name, repo, put in sources:
            for value in (None, "1", "0"):
                cases += 1
                self.setUp()
                put()
                r = self.end(repo, None if value is None else {"DSP_UPKEEP": value})
                lines = r.out.split("\n")
                want = [] if value == "0" else [INSTALLED.format(top=repo)]
                self.ok(
                    f"case {cases}/9: {name}, DSP_UPKEEP={value}",
                    r.code == 0
                    and not self.MK(self.R).exists()
                    and self.upkeep(r.out) == want
                    and (not want or lines[-1] == want[0]),
                    r.out,
                )
        self.ok(f"cases run ({cases})", cases == 9)  # noqa: PLR2004 - 3 sources x 3 values

    def test_absent_or_disabled(self) -> None:
        """AC-P15-4-8: no source, a gone install path, the last scope's off and on."""
        r = self.end(self.R)
        self.ok("no source: the absent line", self.upkeep(r.out) == [ABSENT], r.out)
        self.setUp()
        self.plugin_record(self.T / "gone")
        r = self.end(self.R)
        self.ok("install path gone: absent", self.upkeep(r.out) == [ABSENT], r.out)
        self.setUp()
        self.skill_at(self.HOME)
        self.enabled(self.HOME / ".claude/settings.json", on=False)
        r = self.end(self.R)
        self.ok("user scope off: absent", self.upkeep(r.out) == [ABSENT], r.out)
        self.setUp()
        self.skill_at(self.HOME)
        self.enabled(self.HOME / ".claude/settings.json", on=False)
        self.enabled(self.R / ".claude/settings.local.json", on=True)
        r = self.end(self.R)
        want = [INSTALLED.format(top=self.R)]
        self.ok("local scope on: installed", self.upkeep(r.out) == want, r.out)

    def test_once_per_route_end(self) -> None:
        """AC-P15-4-9: a second --end and an --end outside git print no upkeep line."""
        self.skill_at(self.HOME)
        r = self.end(self.R)
        self.ok("first --end names the skill", len(self.upkeep(r.out)) == 1, r.out)
        r = self.ended(self.R)
        self.ok(
            "second --end: no marker, no upkeep line",
            r.code == 0
            and "--end: no route marker" in r.out
            and not self.upkeep(r.out),
            r.out,
        )
        nogit = self.T / "nogit"
        nogit.mkdir(exist_ok=True)
        r = self.py(RS, nogit, "--phase", "1", "--repo", nogit, "--end", merge=True)
        self.ok(
            "outside git: exit 2, no upkeep line",
            r.code == 2 and not self.upkeep(r.out),  # noqa: PLR2004 - usage exit
            r.out,
        )

    def test_raising_check_runs(self) -> None:
        """AC-P15-4-10: unreadable install records and settings never stop --end."""
        for source, want in ((True, INSTALLED.format(top=self.R)), (False, ABSENT)):
            self.setUp()
            if source:
                self.skill_at(self.HOME)
            self.activated()
            _ = self.write(self.HOME / ".claude/plugins/installed_plugins.json", "{")
            _ = self.write(self.HOME / ".claude/settings.json", "{")
            r = self.ended(self.R)
            self.ok(
                f"broken JSON, skills dir {source}: exit 0, the line",
                r.code == 0
                and not self.MK(self.R).exists()
                and self.upkeep(r.out) == [want],
                r.out,
            )

    def test_registry_only_removal_prints_no_line(self) -> None:
        """A registry entry removed without the marker is no route end: no line."""
        self.skill_at(self.HOME)
        self.activated()
        self.MK(self.R).unlink()
        r = self.ended(self.R)
        registry = self.HOME / ".claude/dsp-routes/s1.json"
        self.ok(
            "registry entry removed, no upkeep line",
            r.code == 0 and f"removed {registry}" in r.out and not self.upkeep(r.out),
            r.out,
        )
