# SPDX-License-Identifier: MIT
"""A command becomes a list of signatures, and nothing else of it survives."""

import pytest

from upkeep_evidence import Simple, signature, simple_commands


def signatures(command: str) -> list[str] | None:
    """The signatures of a command's simple commands, None when it does not parse."""
    simple = simple_commands(command)
    if simple is None:
        return None
    return [sig for one in simple if (sig := signature(one)) is not None]


# AC-P15-4-16: a body handed to an interpreter or a heredoc is never a step
BODIES: list[tuple[str, list[str] | None]] = [
    (
        "git add x && cat > f.txt <<'EOF'\nmake build\ncargo test\nEOF\nnpm run t",
        ["git add", "npm run"],
    ),
    ("cat <<-EOF\n\tmake build\n\tEOF\ncargo build", ["cargo build"]),
    ("git add x && python3 - <<EOF\nmake build\nEOF", ["git add"]),
    ("python3 <<< 'make build'", []),
    ("python3 -c 'print(1); make(\"build\")' && cargo test", ["cargo test"]),
    ("node -e 'run()' ; npm ci", ["npm ci"]),
    ("bash -c 'make build' && cargo test", ["cargo test"]),
    ("bash -lc 'make build'", []),
    ("perl -ne 'print' f", []),
]

WORDS: list[tuple[str, list[str] | None]] = [
    ("nice -n 19 ionice -c3 make build", ["make build"]),
    ("timeout -k 30 5m cargo test", ["cargo test"]),
    ("A=1 sudo -u alice make build", ["make build"]),
    ("env -u HOME B=2 /usr/bin/make -C sub build", ["make build"]),
    ("git -C repo status", []),
    ("git -C repo commit -m x", ["git commit"]),
    ("git -c core.x=1 log", []),
    ("ssh -p 22 deploy@host.example.net uptime", ["ssh host.example.net"]),
    ("ssh -i key", ["ssh"]),
    ("scp f user@host.example.net:/x", ["scp host.example.net"]),
    ("rsync -a d/ backup.example.net:/d", ["rsync backup.example.net"]),
    ("scp a b", ["scp"]),
    ("python3 /a/b/tool.py --x", ["python3 tool.py"]),
    ("python3 -m pytest -q", ["python3 -m pytest"]),
    ("python3", ["python3"]),
    ("( cd x; npm run t ) &", ["npm run"]),
    ("make build 2>&1 | tee out.log > /dev/null", ["make build", "tee"]),
    ("make build # then ship\ncargo test", ["make build", "cargo test"]),
    ("cargo ./weird", ["cargo"]),
    ("ls -la; git status; pwd", []),
    ('echo "x', None),
]

# AC-P15-4-19: no secret, path, URL or user part reaches a signature
LEAKS = [
    "curl --token=abc123 https://example.net/p",
    "cp /home/u/secret.txt .",
    "git push user@example.net:r",
]
FORBIDDEN = ("abc123", "/home/u", "https://", "user@")


@pytest.mark.parametrize(("command", "expected"), BODIES + WORDS)
def test_signatures(command: str, expected: list[str] | None) -> None:
    """Each command yields exactly the expected signatures."""
    assert signatures(command) == expected


@pytest.mark.parametrize("command", LEAKS)
def test_no_word_leaks(command: str) -> None:
    """AC-P15-4-19: a signature holds no token, path, URL or user part."""
    found = signatures(command)
    assert found
    for sig in found:
        assert not any(word in sig for word in FORBIDDEN)


def test_heredoc_marks_its_command() -> None:
    """The line opening a heredoc stays, marked; the body is gone."""
    assert simple_commands("python3 - <<EOF\nmake build\nEOF\nls") == [
        Simple(("python3", "-"), heredoc=True),
        Simple(("ls",), heredoc=False),
    ]
