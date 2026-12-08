# SPDX-License-Identifier: MIT
"""The outward actions the user's own words can grant for a route.

An action is a verb from the closed set VERBS on one concrete repository, named by its
canonical `host[:port]/path`, with the ref or item it touches. The readers of outward
commands emit actions; a grant covers an action only as exactly as the user named it.
"""

import re
import urllib.parse
from typing import NamedTuple


class Action(NamedTuple):
    """One outward step: a verb on a repository's ref or item."""

    verb: str  # a member of VERBS
    repo: str  # canonical "host[:port]/path" (canonical())
    ref: str | None  # push verbs: destination ref; mr-create: source; ci-run; release
    item: str | None  # "!<n>" MR, "#<n>" issue, "@<branch>"; api/http writes: the path


# Closed: an addition is a reviewed change.
VERBS: frozenset[str] = frozenset(
    {
        "push",
        "force-push",
        "tag-push",
        "delete-ref",
        "mr-create",
        "mr-edit",
        "mr-comment",
        "mr-approve",
        "mr-merge",
        "mr-close",
        "issue-create",
        "issue-edit",
        "issue-comment",
        "issue-close",
        "ci-run",
        "release",
        "api-write",
        "http-write",
    }
)

# A URL's port that names no other server than its scheme's own.
DEFAULT_PORTS = {"ssh": 22, "https": 443, "http": 80, "git": 9418}
SCHEME = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*://")
# git's scp-like form: `[user@]host:path`, a `:` before any `/`
SCP = re.compile(r"(?:[^@/]*@)?(?P<host>[^:/]+):(?P<path>.*)", re.DOTALL)
DRIVE = re.compile(r"[A-Za-z]:[\\/]")


def _repo(host: str, port: int | None, scheme: str, path: str) -> str | None:
    """Return `host[:port]/path` with the default port, a final `/` or `.git` cut."""
    if not host:
        return None
    host = host.lower()
    if ":" in host:  # an IPv6 address keeps its brackets
        host = f"[{host}]"
    if port is not None and port != DEFAULT_PORTS.get(scheme):
        host = f"{host}:{port}"
    path = path.strip("/").removesuffix(".git").rstrip("/")
    return f"{host}/{path}" if path else host


def canonical(url: str) -> str | None:
    """Return the repository url names as `host[:port]/path`, None for a local path.

    No scheme, user, default port, final `/` or `.git`; the host lower-cased. A local
    path (no scheme and no `:` before the first `/`, a drive letter, or `file://`)
    names no repository a grant could cover.
    """
    if SCHEME.match(url):
        parts = urllib.parse.urlsplit(url)
        scheme = parts.scheme.lower()
        if scheme == "file":
            return None
        try:
            port = parts.port
        except ValueError:
            return None
        return _repo(parts.hostname or "", port, scheme, parts.path)
    m = SCP.fullmatch(url)
    if m is None or DRIVE.match(url):
        return None
    return _repo(m["host"], None, "ssh", m["path"])
