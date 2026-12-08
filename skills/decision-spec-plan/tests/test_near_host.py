# SPDX-License-Identifier: MIT
"""`dsp_route/common.py`'s near-host predicate: the one place a URL host is near.

The outward reader and the push guard both ask whether a URL names this machine; one
predicate answers both, and its IPv4-mapped rule is explicit, so 3.11 and 3.12 agree.
"""

import ast
import subprocess
import sys

import support
from dsp_route import common
from support import SCRIPTS

GATEWAY = "172.29.0.1"  # an injected WSL gateway, never read from this host

# one row each: the text, the gateway, the near kind
NEAR_URLS: list[tuple[str, str | None, str | None]] = [
    ("http://localhost:8080/x", None, "loopback"),
    ("HTTP://LOCALHOST/", None, "loopback"),
    (":8080/x", None, "loopback"),
    ("http://127.0.0.1:1/x", None, "loopback"),
    ("http://127.9.9.9/", None, "loopback"),
    ("http://[::1]:8080/", None, "loopback"),
    ("http://172.29.0.1:8080/x", GATEWAY, "WSL host"),
    ("http://172.29.0.1:8080/x", None, None),
    ("http://172.29.0.2:8080/x", GATEWAY, None),
    ("http://10.0.0.5/x", GATEWAY, None),
    ("file:///tmp/x", None, "file"),
    ("file://localhost/tmp/x", None, "file"),
    ("file://127.0.0.1/x", None, "file"),
    ("file://far.example.net/x", None, None),
    ("-", None, "no host"),
    ("../r.git", None, "path"),
    ("/srv/r.git", None, "path"),
    ("r.git", None, "path"),
    ("example.net/x", None, "path"),
    ("host:r.git", None, None),
    ("ssh://127.0.0.1/r", None, "loopback"),
    ("http://127.0.0.1@far.example.net/x", None, None),
    ("http://127.0.0.1:1@far.example.net/x", None, None),
    ("http://127.0.0.1.far.example.net/x", None, None),
    ("http://127.0.0.1.h.example.net/x", None, None),
    ("http://0x7f000001/x", None, None),
    ("http://2130706433/x", None, None),
    ("http://[::ffff:127.0.0.1]/x", None, None),
    ("https://far.example.net", None, None),
]

# Run with -I: importing the push guard and calling the predicate loads no reader.
LIGHT = f"""
import sys
sys.path.insert(0, {str(SCRIPTS)!r})
import push_guard
from dsp_route import common
common.near_url("http://localhost/")
assert "dsp_route.outward" not in sys.modules, "outward loaded"
assert "dsp_route.commands" not in sys.modules, "commands loaded"
"""


class NearHost(support.Sandbox):
    """AC-P14-3-1, AC-P14-3-2: one predicate, one table."""

    def test_near_url_table(self) -> None:
        """Each text reads as its near kind, or None for a far or unknown host."""
        print(f"{len(NEAR_URLS)} near_url rows")  # noqa: T201
        self.ok("the table has rows", NEAR_URLS)
        for text, gateway, want in NEAR_URLS:
            got = common.near_url(text, gateway=gateway)
            self.ok(
                f"near_url({text!r}, gateway={gateway}) is {want}", got == want, got
            )

    def test_one_predicate(self) -> None:
        """No script but common.py tests a loopback IP or reads the route table."""
        files = [
            p for p in sorted(SCRIPTS.rglob("*.py")) if "__pycache__" not in p.parts
        ]
        print(f"{len(files)} script files scanned")  # noqa: T201
        self.ok("scripts/ holds Python files", files)
        home = SCRIPTS / "dsp_route" / "common.py"
        for path in files:
            if path == home:
                continue
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            hits = [
                node.lineno
                for node in ast.walk(tree)
                if (isinstance(node, ast.Attribute) and node.attr == "is_loopback")
                or (
                    isinstance(node, ast.Constant)
                    and isinstance(node.value, str)
                    and "net/route" in node.value
                )
            ]
            name = path.relative_to(SCRIPTS).as_posix()
            self.ok(f"{name} leaves the near-host test to common.py", not hits, hits)
        proc = subprocess.run(
            [sys.executable, "-I", "-c", LIGHT],
            capture_output=True,
            text=True,
            check=False,
        )
        self.ok(
            "the push guard and the predicate load no reader",
            proc.returncode == 0,
            proc.stderr,
        )
