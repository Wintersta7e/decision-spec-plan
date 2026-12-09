# SPDX-License-Identifier: MIT
"""The outward actions the user's own words can grant for a route.

An action is a verb from the closed set VERBS on one concrete repository, named by its
canonical `host[:port]/path`, with the ref or item it touches. The readers of outward
commands emit actions; a grant covers an action only as exactly as the user named it.
"""

import fnmatch
import json
import os
import re
import time
import urllib.parse
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import NamedTuple, cast

from . import common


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


# --- the words that grant: a quote names each verb, says it may, and holds no doubt

_MR = r"\b(?:MRs?|PRs?|merge requests?|pull requests?)\b"
_ISSUE = r"\bissues?\b"


def _both(first: str, second: str) -> str:
    """Return a pattern that finds a word of first and second in one sentence."""
    return rf"^(?=.*\b(?:{first})\b)(?=.*{second})"


# Each verb's words, found in one sentence of the quote, word-bounded, in any case.
VERB_WORDS: dict[str, re.Pattern[str]] = {
    verb: re.compile(pattern, re.IGNORECASE)
    for verb, pattern in {
        "push": r"(?<!force[- ])\bpush\b",
        "force-push": r"\bforce[- ]push\b|(?<![\w-])--force\b|\bforce-with-lease\b",
        "tag-push": _both("push", r"\btags?\b"),
        "delete-ref": _both("delete|remove", r"\b(?:branch(?:es)?|tags?|refs?)\b"),
        "mr-create": _both("create|open|raise", _MR),
        "mr-edit": _both("update|edit|change|assign", _MR) + r"|\bassign\b",
        "mr-comment": r"\b(?:comment|reply|resolve)\b",
        "mr-approve": r"\bapprove\b",
        "mr-merge": r"\bmerge\b(?!\s+requests?\b)",
        "mr-close": _both("close|reopen", _MR),
        "issue-create": _both("create|open|raise", _ISSUE),
        "issue-edit": _both("update|edit|change|assign", _ISSUE),
        "issue-comment": _both("comment|reply|resolve", _ISSUE),
        "issue-close": _both("close|reopen", _ISSUE),
        "ci-run": _both(
            "run|rerun|retry|trigger", r"\b(?:CI|pipelines?|workflows?|jobs?)\b"
        ),
        "release": r"\b(?:release|publish)\b",
        "api-write": _both("post|put|patch|delete|call", r"\b(?:api|endpoint)\b"),
        "http-write": r"\b(?:post|put|patch|upload|send)\b",
        "budget": r"\b(?:budget|costs?|spend|tokens|ceiling|cap|limit)\b",
    }.items()
}
# A sentence that opens with one of these is an order to act.
ACTIONS = re.compile(
    r"(?:force[- ]push|push|tag|delete|remove|create|open|raise|update|edit|change"
    r"|assign|comment|reply|resolve|approve|merge|close|reopen|run|rerun|retry"
    r"|trigger|release|publish|post|put|patch|upload|send|call)\b",
    re.IGNORECASE,
)
# Doubt anywhere in the source record refuses it; `*` ends a word stem.
CUES: tuple[str, ...] = (
    "not", "n't", "never", "no", "nor", "none", "nothing", "without", "wait", "hold",
    "stop", "pause", "later", "yet", "until", "unless", "before", "instead", "if I",
    "when I", "after I", "once I", "ask me", "check with me", "let me", "nicht",
    "kein*", "nie", "warte*", "später", "erst", "bevor",
)  # fmt: skip
PERMISSIONS: tuple[str, ...] = (
    "you can", "you may", "go ahead", "go", "ok", "okay", "feel free", "allowed",
    "approved", "please", "do it", "ja", "darfst", "mach",
)  # fmt: skip
# A glob target needs a set of targets in words: one word of each, in one sentence.
CLASS_WORDS: tuple[tuple[str, ...], tuple[str, ...]] = (
    ("any", "every", "each", "all"),
    ("branch", "branches", "PR", "PRs", "MR", "MRs", "merge request", "merge requests",
     "pull request", "pull requests", "issue", "issues"),
)  # fmt: skip
# A narrow part of the host's notice on a question that timed out with the user away.
# Its wording in a result is unmeasured on this host; a miss lets a selected answer by.
AWAY_NOTICE = "may be away from"

REF_VERBS = frozenset(
    {"push", "force-push", "tag-push", "delete-ref", "ci-run", "release", "mr-create"}
)
TAG_VERBS = frozenset({"tag-push", "release"})
PATH_VERBS = frozenset({"api-write", "http-write"})
GLOB = re.compile(r"[*?\[]")
ITEM = re.compile(r"[!#](\d+)")
FIGURE = re.compile(r"\d+(?:\.\d+)?M")
SENTENCE_END = re.compile(r"(?<=[.!?;])|\n")
SHORTEST_HEAD = 2  # a glob's literal head: one character reaches nearly every ref
BUDGET_SCOPE = "a budget scope is <F>M or standing"
# an http-write target: `<host[:port]>[/<path>]`
HOST_TARGET = re.compile(
    r"(?P<host>\[[0-9A-Fa-f:.]+\]|[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?)"
    r"(?::(?P<port>\d+))?(?:/.*)?"
)
# `.` or `..` as a path segment, `%2e` and an encoded `/` included: it climbs elsewhere
DOT_SEGMENT = re.compile(r"(?:^|/|%2f)(?:\.|%2e){1,2}(?:/|%2f|$)", re.IGNORECASE)
REF_NAME = "a ref target is a branch or tag name, refs/heads/<b> or refs/tags/<t>"


def _words(words: tuple[str, ...]) -> re.Pattern[str]:
    """Return a pattern that finds any of words, word-bounded, in any case."""
    parts = [
        # a contraction's n't is bound to its verb: "don't" holds it
        ("" if w.startswith("n'") else r"\b")
        + re.escape(w).replace(r"\*", r"\w*")
        + ("" if w.endswith("*") else r"\b")
        for w in words
    ]
    return re.compile("|".join(parts), re.IGNORECASE)


def sentences(text: str) -> list[str]:
    """Return text's sentences: split after `.` `!` `?` `;` or at a newline."""
    return [s.strip() for s in SENTENCE_END.split(text) if s.strip()]


class Scope(NamedTuple):
    """What a grant names: its kind, verbs, remote and target as typed."""

    kind: str  # "outward" or "budget"
    verbs: tuple[str, ...]  # ("budget",) for a budget
    remote: str | None  # a named remote; None: the route repository's only one
    target: str | None  # "@<ref>", "!<n>", "#<n>"; a budget's "<F>M" or "standing"
    tag: bool = False  # the target was typed `@refs/tags/<t>`: a tag for rule 5


def _ref_target(target: str) -> tuple[str, bool] | str:
    """Return a `@<ref>` target's real name and whether it is a tag, or why it is none.

    A leading `refs/heads/` or `refs/tags/` is cut, as git reads it; any other
    `refs/` name (a remote-tracking ref, a pull request's head) is refused, so rule 4
    compares the branch git would really update.
    """
    ref, tag = target.removeprefix("@"), False
    if ref.startswith("refs/heads/"):
        ref = ref.removeprefix("refs/heads/")
    elif ref.startswith("refs/tags/"):
        ref, tag = ref.removeprefix("refs/tags/"), True
    return REF_NAME if ref.casefold().startswith("refs/") else (f"@{ref}", tag)


def _path_error(verb: str, target: str) -> str | None:
    """Return why a write's `@<path>` target names no one destination, else None."""
    path = target.removeprefix("@")
    if GLOB.search(path):
        return f"{verb} takes no glob: its target is the destination"
    if DOT_SEGMENT.search(path):
        return f"{verb} takes no dot segment: it may climb to another path"
    if verb == "http-write" and not HOST_TARGET.fullmatch(path):
        return f"{verb} takes a target @<host[:port]>/<path>"
    return None


def _target_error(verb: str, target: str | None, remote: str | None) -> str | None:
    """Return why target (or remote) does not fit verb, else None."""
    if verb == "issue-create":
        return f"{verb} takes no target" if target else None
    if verb == "http-write" and remote is not None:
        return f"{verb} takes no remote: its target names the host"
    if verb in REF_VERBS or verb in PATH_VERBS:
        if not target or not re.fullmatch(r"@.+", target):
            return f"{verb} takes a target @<ref>"
        return _path_error(verb, target) if verb in PATH_VERBS else None
    if target and (ITEM.fullmatch(target) or re.fullmatch(r"@.+", target)):
        return None
    return f"{verb} takes a target !<n>, #<n> or @<branch>"


def parse_scope(kind: str, scope: str) -> Scope | str:
    """Return the Scope that scope names, or why it names none.

    budget: `<F>M` or `standing`. outward: `[<remote>:]<verb>[,<verb>…]<target>`; the
    text before the first `:` is a remote only when it holds no `@`, as a host:port
    target of http-write does. A ref target is stored by its real name (_ref_target);
    a write's path names its own destination, so api-write and http-write go alone.
    """
    if kind == "budget":
        known = scope == "standing" or FIGURE.fullmatch(scope)
        return Scope("budget", ("budget",), None, scope) if known else BUDGET_SCOPE
    if kind != "outward":
        return "the kind is outward or budget"
    remote: str | None = None
    head, colon, rest = scope.partition(":")
    if colon and "@" not in head:
        if not head:
            return "the scope names no remote before its `:`"
        remote, scope = head, rest
    return _outward_scope(remote, scope)


def _outward_scope(remote: str | None, scope: str) -> Scope | str:
    """Return the outward Scope of `<verb>[,<verb>…]<target>`, or why it names none."""
    at = next((i for i, c in enumerate(scope) if c in "@!#"), len(scope))
    verbs, target = tuple(scope[:at].split(",")), scope[at:] or None
    for verb in verbs:
        if verb not in VERBS:
            return f"unknown verb {verb!r}; the verbs are {', '.join(sorted(VERBS))}"
    if PATH_VERBS & set(verbs) and len(verbs) > 1:
        return "api-write and http-write are each granted alone: a path is no ref"
    tag = False
    if target and target.startswith("@") and not PATH_VERBS & set(verbs):
        read = _ref_target(target)
        if isinstance(read, str):
            return read
        target, tag = read
    for verb in verbs:
        if error := _target_error(verb, target, remote):
            return error
    return Scope("outward", verbs, remote, target, tag)


def _flat(text: str) -> str:
    """Return text with whitespace runs as one space and a final `.` or `!` cut."""
    return " ".join(text.split()).rstrip(".!")


def _whole_sentences(quote: str, record: str) -> bool:
    """Return whether quote is the record or a run of its whole sentences."""
    want = _flat(quote)
    if want and want == _flat(record):
        return True
    parts = sentences(record)
    return bool(want) and any(
        _flat(" ".join(parts[i:j])) == want
        for i in range(len(parts))
        for j in range(i + 1, len(parts) + 1)
    )


def _names(quote: str, word: str) -> bool:
    """Return whether quote names word (a branch, remote or number) on its own."""
    found = re.search(rf"(?<![\w/-]){re.escape(word)}(?![\w/-])", quote, re.IGNORECASE)
    return found is not None


def _set_phrase(quote: str) -> bool:
    """Return whether one sentence of quote names a set of targets (CLASS_WORDS)."""
    each, kinds = (_words(w) for w in CLASS_WORDS)
    return any(each.search(s) and kinds.search(s) for s in sentences(quote))


def _glob_error(scope: Scope, ref: str, quote: str, protected: list[str]) -> str | None:
    """Return rule 5's refusal of the glob target ref, else None."""
    if not _set_phrase(quote):
        return "a glob target needs the quote to name a set (any/every/each/all …)"
    if len(GLOB.split(ref, maxsplit=1)[0]) < SHORTEST_HEAD:
        return f"the glob {ref!r} has a literal head under {SHORTEST_HEAD} characters"
    if any(fnmatch.fnmatchcase(b.casefold(), ref.casefold()) for b in protected if b):
        return f"the glob {ref!r} matches the main or default branch"
    if TAG_VERBS & set(scope.verbs) or scope.tag:
        return f"the glob {ref!r} names tags"
    return None


def _doubt(record: str) -> str | None:
    """Return rule 2's find in the whole record: a question or a CUES word."""
    if "?" in record:
        return "a question"
    cue = _words(CUES).search(record)
    return repr(cue[0]) if cue else None


def _names_host(quote: str, host: str, port: str | None) -> bool:
    """Return whether quote names host, its port or none, and no longer host or port."""
    with_port = rf"(?::{port})?" if port else ""
    found = re.search(
        rf"(?<![\w.-]){re.escape(host)}{with_port}(?![\w-]|\.[\w-]|:\d)",
        quote,
        re.IGNORECASE,
    )
    return found is not None


def _names_path(quote: str, path: str) -> bool:
    """Return whether quote names path on its own, its leading `/` optional."""
    body = re.escape(path.lstrip("/"))
    found = re.search(rf"(?<![\w/.-])/?{body}(?![\w/-]|\.[\w-])", quote, re.IGNORECASE)
    return found is not None


def _own_api(path: str, repos: Sequence[str]) -> bool:
    """Return whether an API path lies under a route repository's own.

    gh's `repos/<owner>/<repo>/`, glab's `projects/<owner%2Frepo>/`, from the
    canonical `host/<owner>/<repo>` of repos.
    """
    path = path.lstrip("/").casefold()
    for repo in repos:
        name = repo.partition("/")[2]
        own = (f"repos/{name}/", f"projects/{urllib.parse.quote(name, safe='')}/")
        if name and any(path.startswith(p.casefold()) for p in own):
            return True
    return False


def _destination_error(scope: Scope, quote: str, repos: Sequence[str]) -> str | None:
    """Return rule 4's refusal of a write whose destination the quote leaves out.

    An http-write's host is its whole destination; an api-write's path is, unless it
    lies under the route repository's own API (_own_api).
    """
    path = (scope.target or "").removeprefix("@")
    m = HOST_TARGET.fullmatch(path)
    if (
        "http-write" in scope.verbs
        and m
        and not _names_host(quote, m["host"], m["port"])
    ):
        return f"the quote does not name the host {m['host']}"
    if "api-write" in scope.verbs and not (
        _own_api(path, repos) or _names_path(quote, path)
    ):
        return f"the quote does not name the path {path}, outside the route repo's API"
    return None


def _named_error(
    scope: Scope, quote: str, main: str, default: str, repos: Sequence[str]
) -> str | None:
    """Return rule 4's refusal: a verb, remote, item, branch or destination left out."""
    parts = sentences(quote)
    for verb in scope.verbs:
        if not any(VERB_WORDS[verb].search(s) for s in parts):
            return f"the quote does not name {verb}"
    if scope.remote is not None and not _names(quote, scope.remote):
        return f"the quote does not name the remote {scope.remote}"
    if error := _destination_error(scope, quote, repos):
        return error
    target = scope.target or ""
    if (m := ITEM.fullmatch(target)) and not _names(quote, m[1]):
        return f"the quote does not name the item {target}"
    ref = target.removeprefix("@")
    branches = {b.casefold() for b in (main, default) if b}
    if ref.casefold() in branches and not _names(quote, ref):
        return f"the quote does not name the branch {ref}"
    return None


def check_quote(  # noqa: PLR0913 — the quote, its record, and the route's refs and repos
    scope: Scope,
    quote: str,
    record_text: str,
    *,
    main: str,
    default: str,
    repos: Sequence[str] = (),
) -> str | None:
    """Return why quote, from the user's record_text, grants no scope; None: it does.

    The rules, in order, each refusal `rule <n>: <why>`: 1 the quote is the record or
    a run of its whole sentences; 2 the whole record holds no `?` and no CUES word;
    3 the quote says the lead may (PERMISSIONS) or a sentence opens with an action; 4
    it names every verb, a named remote, an item number, main or the default branch
    when the target is one, an http-write's host, and an api-write's path unless it
    lies under the API of repos (the route repository's canonical push URLs); 5 a
    glob target needs a set of targets in words, a
    literal head of SHORTEST_HEAD characters, and matches neither main, the default
    branch, `main`, `master` nor a tag. A budget figure is the caller's to check. Why:
    the words of a "no", a question or a neighbouring sentence once recorded the
    opposite of what the user said.
    """
    if not _whole_sentences(quote, record_text):
        return "rule 1: the quote is not the user's record or whole sentences of it"
    if doubt := _doubt(record_text):
        return f"rule 2: the user's record holds {doubt}"
    if not _words(PERMISSIONS).search(quote) and not any(
        ACTIONS.match(s) for s in sentences(quote)
    ):
        return "rule 3: the quote neither permits nor orders the step"
    if error := _named_error(scope, quote, main, default, repos):
        return f"rule 4: {error}"
    ref = (scope.target or "").removeprefix("@")
    if scope.kind == "outward" and GLOB.search(ref):
        error = _glob_error(scope, ref, quote, [main, default, "main", "master"])
        if error:
            return f"rule 5: {error}"
    return None


def unanswered(result_text: str, answers: Mapping[str, object]) -> str | None:
    """Return why an AskUserQuestion result grants nothing, else None.

    The question timed out while the user was away (AWAY_NOTICE), or no option was
    selected: the host submits a timed-out dialog's selections, and an empty one is
    no word of the user's.
    """
    if AWAY_NOTICE in result_text:
        return "the question timed out (away notice)"
    for value in answers.values():
        labels = cast("list[object]", value) if isinstance(value, list) else [value]
        if any(isinstance(s, str) and s.strip() for s in labels):
            return None
    return "no option was selected"


def live(marker: Mapping[str, object]) -> list[dict[str, object]]:
    """Return the marker's live grants: neither dropped nor replaced, in their order."""
    every = marker.get("grants")
    found: list[dict[str, object]] = []
    for g in cast("list[object]", every) if isinstance(every, list) else []:
        entry = cast("dict[str, object]", g) if isinstance(g, dict) else {}
        if entry and entry.get("dropped") is None and entry.get("replaced_by") is None:
            found.append(entry)
    return found


def _covers(grant: Mapping[str, object], action: Action) -> bool:
    """Return whether one live outward grant covers action, exactly as it was named.

    The same verb (no verb implies another), the action's repository among the grant's,
    the same ref (a class grant's pattern matching it, fnmatch.fnmatchcase), the same
    item. Why exact: a grant reaches only as far as the user's words named it.
    """
    repos = grant.get("repos")
    ref = grant.get("ref")
    if grant.get("verb") != action.verb or not isinstance(repos, list):
        return False
    if (
        action.repo not in cast("list[object]", repos)
        or grant.get("item") != action.item
    ):
        return False
    if grant.get("class") is True and isinstance(ref, str) and action.ref is not None:
        return fnmatch.fnmatchcase(action.ref, ref)
    return ref == action.ref


def covered(
    actions: Sequence[Action | None], marker: Mapping[str, object]
) -> list[str] | None:
    """Return the ids of the live grants that cover every action, else None.

    None for no action at all, for any None among them (a part no reader resolved),
    and when one action has no live outward grant covering it (_covers).
    """
    if not actions:
        return None
    outward = [g for g in live(marker) if g.get("kind") == "outward"]
    ids: list[str] = []
    for action in actions:
        if action is None:
            return None
        grant = next((g for g in outward if _covers(g, action)), None)
        if grant is None:
            return None
        if (gid := str(grant.get("id"))) not in ids:
            ids.append(gid)
    return ids


def uses_path(marker_path: Path) -> Path:
    """Return the route's grant use log: `REGISTRY/<marker stem>.grant-uses`."""
    return common.REGISTRY / f"{marker_path.stem}.grant-uses"


def record_use(marker_path: Path, run: str, ids: list[str], action: Action) -> None:
    """Append one line to the use log: the run, the grants and the action they passed.

    One write under the marker's lock, so concurrent hooks never interleave a line.
    Never called while the marker's own change holds that lock: one process would
    wait on itself.
    """
    row = {"at": time.time(), "run": run, "grants": ids, "action": list(action)}
    path = uses_path(marker_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with common.exclusive(common.marker_lock(marker_path)):
        fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        try:
            _ = os.write(fd, (json.dumps(row) + "\n").encode())
        finally:
            os.close(fd)


def uses(marker_path: Path, run: str) -> dict[str, int]:
    """Return how many logged passes each grant id has in run: passes, not results."""
    counts: dict[str, int] = {}
    try:
        lines = uses_path(marker_path).read_text().splitlines()
    except OSError:
        return counts
    for line in lines:
        try:
            row = common.as_dict(common.parse_json(line)) or {}
        except ValueError:
            continue
        if row.get("run") != run:
            continue
        for gid in common.as_list(row.get("grants")) or []:
            if isinstance(gid, str):
                counts[gid] = counts.get(gid, 0) + 1
    return counts


def scope_text(g: Mapping[str, object]) -> str | None:
    """Return an outward grant's `<verb><target>` as `--grant` was given it, else None.

    Built from the fields covered matches: a ref verb's `@<ref>`, an item's `!<n>` or
    `#<n>`, an api-write's `@<path>`, an http-write's `@<host><path>` (its host is its
    one repo). No remote: a scope that named one also names it before a `:`.
    """
    verb, ref, item = g.get("verb"), g.get("ref"), g.get("item")
    repos = common.as_list(g.get("repos")) or []
    if not isinstance(verb, str):
        return None
    if verb == "http-write":
        target = f"@{repos[0]}{item}" if len(repos) == 1 else ""
    elif verb == "api-write":
        target = f"@{item}"
    elif verb in REF_VERBS:
        target = f"@{ref}" if ref else ""
    else:
        target = str(item) if item else ""
    return f"{verb}{target}"


def budget_grant(marker: Mapping[str, object]) -> dict[str, object] | None:
    """Return the marker's live budget grant, else None (one a route)."""
    found = [g for g in live(marker) if g.get("kind") == "budget"]
    return found[-1] if found else None


def _basis(grant: Mapping[str, object], found: Sequence[common.Budget]) -> float | None:
    """Return a standing grant's basis: the estimate it was granted on, else None.

    The latest record made by the grant's time; None without one, since a record
    written later, of any figure, would set the ceiling the user granted. Computed at
    each read, never written. The stamps are transcript.now's, which compare as strings.
    """
    at = str(grant.get("at") or "")
    before = [b for b in found if b["at"] <= at]
    return float(before[-1]["estimate"]) if before else None


def ceiling(
    grant: Mapping[str, object], found: Sequence[common.Budget]
) -> float | None:
    """Return a budget grant's ceiling in M, None while a standing one has no basis.

    A figure grant's own ceiling; a standing grant's basis × SLACK (_basis).
    """
    figure = grant.get("ceiling")
    if isinstance(figure, (int, float)):
        return float(figure)
    basis = _basis(grant, found)
    return None if basis is None else basis * common.SLACK


def pending_line(
    marker: Mapping[str, object], found: Sequence[common.Budget]
) -> float | None:
    """Return the spend line (M) an unanswered latest record holds past, else None.

    The live budget grant's ceiling, else the line the latest earlier answered record
    set (common.answered_line): the user's last answer stands until the spend passes
    it. None when the latest record is answered or no earlier one is.
    """
    if not found or found[-1].get("answered"):
        return None
    prior = next((r for r in reversed(found[:-1]) if r.get("answered")), None)
    if prior is None:
        return None
    g = budget_grant(marker)
    top = ceiling(g, found) if g else None
    return top if top is not None else common.answered_line(prior)


def _budget_row(
    g: Mapping[str, object], spend: float | None, found: Sequence[common.Budget]
) -> str:
    """Return a budget grant's report line: ceiling, spend (M), a record past it.

    A record above the ceiling is named while it is the latest: the user's new words
    are the lead's to record.
    """
    top, basis = ceiling(g, found), _basis(g, found)
    line = f"{g.get('id')} budget ceiling "
    if top is None:
        line += f"standing ×{common.SLACK:g}"
    elif g.get("standing") is True and basis is not None:
        line += f"{top:g}M standing ×{common.SLACK:g} of {basis:g}M"
    else:
        line += f"{top:g}M"
    if spend is not None:
        line += f" — spend {spend:.1f}M"
    if top is not None and found and found[-1]["estimate"] > top:
        line += f" — exceeded by {found[-1]['label']} {found[-1]['estimate']:g}M"
    return line


def grants_line(
    marker: Mapping[str, object],
    spend: float | None,
    uses: Mapping[str, int],
    found: Sequence[common.Budget] = (),
) -> list[str]:
    """Return the report's lines of the grants in force, one per live grant.

    An outward grant: its scope, repositories, the user's quote, when they said it,
    and its logged passes (uses); a budget grant: its ceiling over the phase's records
    (found) and the route's spend in M (None: not known to the caller). A dropped or
    replaced grant is in force no more.
    """
    lines: list[str] = []
    for g in live(marker):
        if g.get("kind") == "budget":
            lines.append(_budget_row(g, spend, found))
            continue
        repos = ", ".join(map(str, common.as_list(g.get("repos")) or []))
        said = str(g.get("said") or "")[:16]
        lines.append(
            f'{g.get("id")} {scope_text(g)} on {repos} — "{g.get("quote")}" '
            f"({said}Z), used {uses.get(str(g.get('id')), 0)}×"
        )
    return lines


def nudge(prompt: str) -> tuple[list[str], str] | None:
    """Return the outward verbs a prompt seems to permit and its sentence, else None.

    The first sentence holding a PERMISSIONS cue and a verb's words, in a prompt with
    no doubt in it (check_quote's rule 2). It decides nothing: `--grant` checks.
    """
    if _doubt(prompt):
        return None
    for s in sentences(prompt):
        if not _words(PERMISSIONS).search(s):
            continue
        verbs = [v for v, w in VERB_WORDS.items() if v != "budget" and w.search(s)]
        if verbs:
            return verbs, s
    return None
