# SPDX-License-Identifier: MIT
"""Two plugins share one sys.path in a session: no module name may mean two files.

Each plugin's conftest puts its own scripts and tests first on sys.path; a second
`support.py` would silently import the other plugin's copy.
"""

import ast
import json
from pathlib import Path
from typing import cast

import pytest

UPKEEP = Path(__file__).resolve().parent.parent
SIBLING = UPKEEP.parent / "decision-spec-plan"
PREFIXES = ("upkeep_", "test_upkeep_")
FOLDERS = ("scripts", "tests")


def module_names(plugin: Path) -> set[str]:
    """Top-level module and package names of a plugin's two folders, conftest aside."""
    names: set[str] = set()
    for folder in FOLDERS:
        root = plugin / folder
        if not root.is_dir():
            continue
        for child in root.iterdir():
            if child.is_file() and child.suffix == ".py":
                names.add(child.stem)
            elif (child / "__init__.py").is_file():
                names.add(child.name)
    names.discard("conftest")
    return names


def imported_names(plugin: Path) -> set[str]:
    """First dotted part of every absolute import in a plugin's scripts and tests."""
    names: set[str] = set()
    for folder in FOLDERS:
        for source in (plugin / folder).rglob("*.py"):
            if "__pycache__" in source.parts:
                continue
            tree = ast.parse(source.read_text(encoding="utf-8"), filename=str(source))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    names.update(alias.name.split(".")[0] for alias in node.names)
                elif (
                    isinstance(node, ast.ImportFrom) and node.level == 0 and node.module
                ):
                    names.add(node.module.split(".")[0])
    return names


def layout_problems(upkeep: Path, dsp: Path | None) -> tuple[list[str], int, int]:
    """Return the layout problems and the module-name counts of both plugins."""
    ours = module_names(upkeep)
    problems = [
        f"{name}: an upkeep module name starts with upkeep_ or test_upkeep_"
        for name in sorted(ours)
        if not name.startswith(PREFIXES)
    ]
    if dsp is None:
        return problems, len(ours), 0
    theirs = module_names(dsp)
    problems += [f"{name}: both plugins define it" for name in sorted(ours & theirs)]
    problems += [
        f"{name}: the upkeep plugin imports the other plugin's module"
        for name in sorted(imported_names(upkeep) & (theirs - ours))
    ]
    problems += [
        f"{name}: the other plugin imports an upkeep module"
        for name in sorted(imported_names(dsp) & (ours - theirs))
    ]
    return problems, len(ours), len(theirs)


def test_layout() -> None:
    """Every upkeep module carries the prefix; no name crosses between the plugins."""
    problems, ours, _ = layout_problems(UPKEEP, None)
    assert problems == []
    assert ours > 0
    if not SIBLING.is_dir():
        pytest.skip("the other plugin is not beside this one (an installed copy)")
    problems, ours, theirs = layout_problems(UPKEEP, SIBLING)
    print(f"upkeep names={ours} dsp names={theirs}")  # noqa: T201
    assert problems == []
    assert theirs > 0


def test_layout_catches_support(tmp_path: Path) -> None:
    """A planted support.py is caught for its prefix and, beside dsp, its clash."""
    planted = tmp_path / "planted"
    (planted / "scripts").mkdir(parents=True)
    (planted / "tests").mkdir()
    _ = (planted / "scripts" / "support.py").write_text("", encoding="utf-8")
    _ = (planted / "tests" / "test_upkeep_x.py").write_text("", encoding="utf-8")
    dsp = SIBLING if SIBLING.is_dir() else None
    problems, ours, _ = layout_problems(planted, dsp)
    assert ours == len(["support", "test_upkeep_x"])
    assert any(p.startswith("support: an upkeep module name") for p in problems)
    if dsp is not None:
        assert "support: both plugins define it" in problems


def test_plugin_shape() -> None:
    """AC-P15-4-3: the plugin ships skills only, no hooks and no agents."""
    path = UPKEEP / ".claude-plugin" / "plugin.json"
    manifest = cast("dict[str, object]", json.loads(path.read_text(encoding="utf-8")))
    assert manifest["skills"] == ["./"]
    assert "hooks" not in manifest
    assert "agents" not in manifest
    assert not (UPKEEP / "hooks").exists()
    assert not (UPKEEP / "agents").exists()
