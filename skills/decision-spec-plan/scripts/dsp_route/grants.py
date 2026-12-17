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
import unicodedata
import urllib.parse
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import NamedTuple, cast

from . import common, transcript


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
        "release": r"\b(?:release|publish)\b|" + _both("cut", r"\bv?\d+(?:\.\d+)+"),
        "api-write": _both("post|put|patch|delete|call", r"\b(?:api|endpoint)\b"),
        "http-write": r"\b(?:post|put|patch|upload|send)\b",
        "budget": r"\b(?:budget|costs?|spend|tokens|ceiling|cap|limit)\b",
    }.items()
}
# Each verb's step in the lead's question (ask_text), its targets written after it.
# Each opens with an action word (ACTIONS), so the question splits there into steps,
# and matches its VERB_WORDS.
STEP_WORDS: dict[str, str] = {
    "push": "push to branch",
    "force-push": "force-push branch",
    "tag-push": "push tag",
    "delete-ref": "delete ref",
    "mr-create": "open a pull request from branch",
    "mr-edit": "edit pull request",
    "mr-comment": "comment on pull request",
    "mr-approve": "approve pull request",
    "mr-merge": "merge pull request",
    "mr-close": "close pull request",
    "issue-create": "open an issue",
    "issue-edit": "edit issue",
    "issue-comment": "comment on issue",
    "issue-close": "close issue",
    "ci-run": "run the CI on branch",
    "release": "publish release",
    "api-write": "call the API at",
    "http-write": "send a request to",
    "budget": "set the budget to",
}
_ACTION = (
    r"(?:force[- ]push|push|tag|delete|remove|create|open|raise|update|edit|change"
    r"|assign|comment|reply|resolve|approve|merge|close|reopen|run|rerun|retry"
    r"|trigger|release|publish|post|put|patch|upload|send|call|cut)"
)
# A sentence that opens with one of these is an order to act.
ACTIONS = re.compile(rf"{_ACTION}\b", re.IGNORECASE)
# A word that opens with an action, inflected too (`pushes`, `merged`): its stem.
ACTION_STEM = re.compile(_ACTION, re.IGNORECASE)
# Where a typed step ends: `,` `;` `and` `then` `, then` `and then`, only where an
# action word (ACTIONS) follows, so "close PRs #211, #212 and #214" is one step.
STEP_SPLIT = re.compile(
    r"\s*(?:,\s*(?:and\s+)?then\b|\band\s+then\b|\bthen\b|\band\b|,|;)\s*"
    rf"(?={ACTIONS.pattern})",
    re.IGNORECASE,
)
# Where a clause of a quote unit may end (_clauses): the joint kept for a rejoin.
CLAUSE_SPLIT = re.compile(r"([,;:]|\b(?:but|and|while|though)\b)", re.IGNORECASE)
# A finite or copular verb: after an action word, it makes that word a subject.
STATEMENT: tuple[str, ...] = (
    "is", "are", "was", "were", "will", "would", "stays", "remains", "goes", "needs",
    "has", "have", "can", "should", "must", "may", "gets",
)  # fmt: skip
# The words a later clause of an order may open with before its action.
JOINED = re.compile(r"^(?:(?:then|and|also|now|please)\b[\s,]*)*", re.IGNORECASE)
# Doubt anywhere in the source record refuses it; `*` ends a word stem.
CUES: tuple[str, ...] = (
    "not", "n't", "never", "no", "nor", "none", "nothing", "without", "wait", "hold",
    "held", "waiting", "stop", "pause", "later", "yet", "until", "unless", "before",
    "instead", "if", "when", "after", "once", "ask me", "check with me", "let me",
    "skip", "except", "denied", "rejected", "revoked", "pending", "await*",
    "require*", "need*", "refuse*", "withdrawn", "dont", "cannot", "can't", "won't",
    "nope", "nein", "nicht", "kein*", "nie", "warte*", "später", "erst", "bevor",
)  # fmt: skip
# An approval is a phrase, never the bare word: "still needs your approval" is none.
PERMISSIONS: tuple[str, ...] = (
    "you can", "you may", "go ahead", "go", "ok", "okay", "feel free", "allowed",
    "approved", "approval granted", "approval is granted", "you have my approval",
    "with my approval", "please", "do it", "proceed", "ja", "darfst", "mach",
)  # fmt: skip
# "approval[ for <step words>] [is ]granted" closing its unit permits too (rule 3):
# the gap holds only GAP_WORDS, action words and the scope's targets (_approval).
APPROVAL_GRANTED = re.compile(
    r"\bapproval(?:\s+for\s+(?P<gap>.+?))?\s+(?:is\s+)?granted[\s.;!]*$",
    re.IGNORECASE,
)
GAP_WORDS: frozenset[str] = frozenset((
    "+", ",", "and", "the", "to", "branch", "branches", "tag", "tags", "ref", "refs",
    "pr", "prs", "mr", "mrs", "pull", "merge", "request", "requests", "issue",
    "issues", "release", "budget",
))  # fmt: skip
# A yes: a sentence that opens with a run of these or PERMISSIONS, then an action
# (ACTIONS), is an order to act.
AFFIRM: tuple[str, ...] = (
    "yes", "yep", "yeah", "yup", "y", "sure", "sounds good", "fine", "agreed",
)  # fmt: skip
# The lead's question a bare yes may answer, the whole last paragraph of its text:
# `Can I <step>[, <step>]*[,] [and <step>] [for this route]?` (check_reply).
ASK = re.compile(r"Can I (?P<body>[^?]+?)(?: for this route)?\?", re.IGNORECASE)
# Doubt anywhere in the lead's text or the selected option's description: a choice,
# an exception or a condition.
QUESTION_CUES: tuple[str, ...] = (
    *CUES, "or", "either", "rather", "but", "provided", "assuming", "as soon as",
    "tomorrow",
)  # fmt: skip
# The selected option's description refuses on these too: it declines or narrows.
OPTION_CUES: tuple[str, ...] = (
    *QUESTION_CUES, "declin*", "reject*", "deny*", "deni*", "cancel*", "abort*",
    "discard*", "skip*", "local*", "only", "just", "stays",
)  # fmt: skip
# A kind of thing a description's next word names (_unasked): `branch develop`.
KINDS: frozenset[str] = frozenset((
    "branch", "branches", "tag", "tags", "ref", "refs", "remote", "pr", "prs", "mr",
    "mrs", "request", "requests", "issue", "issues",
))  # fmt: skip
# A bare yes, the only reply the reply rule reads: case, a trailing `.` or `!` and a
# trailing ` (Recommended)` ignored. Any other word: rules 1-5 alone decide.
REPLIES: frozenset[str] = frozenset((
    "yes", "y", "ok", "okay", "sure", "proceed", "go ahead", "do it", "yes please",
    "yes, all of it", "ja",
))  # fmt: skip
# Each verb's step in the lead's question: its head, then its targets (STEP_TARGETS)
# and, but on budget and http-write, the step's own remote (`to`/`on [remote] <r>`).
# A request's or issue's `of branch` head takes branches, its bare head items.
_PRS = r"(?:pull requests?|PRs?|MRs?|merge requests?)"
_OF = r"(?P<of> of branch(?:es)?)?"
STEP_HEADS: dict[str, str] = {
    "push": r"push to branch(?:es)?|push branch(?:es)?|push",
    "force-push": r"force[- ]push(?: branch(?:es)?)?",
    "tag-push": r"push tags?",
    "delete-ref": r"(?:delete|remove) (?:refs?|branch(?:es)?|tags?)",
    "mr-create": rf"(?:open|create|raise) an? {_PRS} from branch",
    "mr-edit": rf"(?:edit|update) {_PRS}{_OF}",
    "mr-comment": rf"comment on {_PRS}{_OF}",
    "mr-approve": rf"approve {_PRS}{_OF}",
    "mr-merge": rf"merge {_PRS}{_OF}",
    "mr-close": rf"close {_PRS}{_OF}",
    "issue-create": r"(?:open|create|raise) an issue",
    "issue-edit": rf"(?:edit|update) issues?{_OF}",
    "issue-comment": rf"comment on issues?{_OF}",
    "issue-close": rf"close issues?{_OF}",
    "ci-run": r"(?:run|rerun|trigger) the CI on branch(?:es)?",
    "release": r"(?:publish|cut) release|publish|release",
    "api-write": r"call the API at",
    "http-write": r"send a request to",
    "budget": r"set the budget to",
}
# A step's words that name no target: its action, a kind of thing, a pronoun, a filler.
UNNAMING: frozenset[str] = frozenset(
    [
        "pr",
        "prs",
        "mr",
        "mrs",
        "merge",
        "request",
        "requests",
        "pull",
        "issue",
        "issues",
        "branch",
        "branches",
        "tag",
        "tags",
        "ref",
        "refs",
        "ci",
        "pipeline",
        "pipelines",
        "workflow",
        "workflows",
        "job",
        "jobs",
        "api",
        "endpoint",
        "force",
        "it",
        "its",
        "them",
        "their",
        "they",
        "this",
        "that",
        "these",
        "those",
        "the",
        "a",
        "an",
        "both",
        "all",
        "each",
        "every",
        "any",
        "my",
        "your",
        "our",
        "me",
        "you",
        "us",
        "of",
        "on",
        "to",
        "for",
        "with",
        "from",
        "into",
        "in",
        "at",
        "by",
        "now",
        "then",
        "also",
        "too",
        "again",
        "here",
        "there",
    ]
)
# A step's target or remote word: no word that names nothing (UNNAMING), no `onto`,
# `remote` or `and`; `,` and spaces end it.
_WORD = (
    r"(?!(?:"
    + "|".join(re.escape(w) for w in sorted(UNNAMING | {"onto", "remote", "and"}))
    + r")(?=[\s,]|$))[^\s,]+"
)
# A step of the lead's question as it reads (_read): its head (STEP_HEADS), its
# targets joined by `,` `and` `, and`, then its own remote.
STEP_READ: dict[str, re.Pattern[str]] = {
    verb: re.compile(
        rf"(?:{head})(?: (?P<targets>{_WORD}(?:(?:,| and|, and) {_WORD})*))?"
        + (
            ""
            if verb in ("budget", "http-write")
            else rf"(?: (?:to|on) (?:remote )?(?P<remote>{_WORD}))?"
        ),
        re.IGNORECASE,
    )
    for verb, head in STEP_HEADS.items()
}
REPLY_TOKEN = re.compile(r"[\w./#!-]+")
# a sentence's leading run of AFFIRM and PERMISSIONS words or a "granted", `,` `!` `.`
# between
LEAD = re.compile(
    r"(?:(?:"
    + "|".join(
        re.escape(w)
        for w in sorted((*AFFIRM, *PERMISSIONS, "granted"), key=len, reverse=True)
    )
    + r")\b[\s,!.]*)+",
    re.IGNORECASE,
)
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
# Two splits: rule 1 cuts a quote coarsely (QUOTE_END) so it never ends inside a word,
# the rest read finely (SENTENCE_END) so two steps' verbs never share a sentence.
QUOTE_END = re.compile(r"(?<=[.!?;])(?=\s|$)|\n")
# after `!?;` always, after `.` unless a digit follows or it joins letters (a host
# `far.example.net`): `2.2.2` is one word, `no push;merge #5` two sentences
SENTENCE_END = re.compile(
    r"(?<=[!?;])|(?<=\.)(?!\d)(?:(?<![A-Za-z-]\.)|(?![A-Za-z]))|\n"
)
SHORTEST_HEAD = 2  # a glob's literal head: one character reaches nearly every ref
BUDGET_SCOPE = "a budget scope is <F>M, <F> or standing"
SCOPE_GRAMMAR = common.SCOPE_GRAMMAR
# a comma that opens another target: one a sigil follows, spaces around it ignored
TARGET_COMMA = re.compile(r"\s*,\s*(?=[@!#])")
BUDGET_FIGURE = re.compile(r"\d+(?:\.\d+)?")
# an http-write target: `<host[:port]>[/<path>]`
HOST_TARGET = re.compile(
    r"(?P<host>\[[0-9A-Fa-f:.]+\]|[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?)"
    r"(?::(?P<port>\d+))?(?:/.*)?"
)
# `.` or `..` as a path segment, `%2e` and an encoded `/` included: it climbs elsewhere
DOT_SEGMENT = re.compile(r"(?:^|/|%2f)(?:\.|%2e){1,2}(?:/|%2f|$)", re.IGNORECASE)
REF_NAME = "a ref target is a branch or tag name, refs/heads/<b> or refs/tags/<t>"


# The cue word "n't": bound to its verb ("don't"), or with its apostrophe dropped
# after a verb that contracts so ("dont", "isnt"), never a word that only ends in nt.
NEGATION = (
    r"n't\b|\b(?:ai|are|ca|could|did|do|does|had|has|have|is|might|must|need|sha|"
    r"should|was|were|wo|would)nt\b"
)
# Marks typed for an apostrophe: typographic, modifier, fullwidth, prime, grave, acute.
APOSTROPHES = str.maketrans(
    dict.fromkeys("\u2018\u2019\u02bc\uff07\u2032\u0060\u00b4", "'")
)


def _words(words: tuple[str, ...]) -> re.Pattern[str]:
    """Return a pattern that finds any of words, word-bounded, in any case."""
    parts = [
        NEGATION
        if w == "n't"
        else r"\b"
        + re.escape(w).replace(r"\*", r"\w*")
        + ("" if w.endswith("*") else r"\b")
        for w in words
    ]
    return re.compile("|".join(parts), re.IGNORECASE)


def _cue(words: tuple[str, ...], text: str) -> re.Match[str] | None:
    """Return the first of words (_words) in text, its apostrophes read as `'`.

    The marks are mapped before NFKC, which splits an acute into a space and an
    accent, and after it, which may make a prime: smart punctuation keeps a no.
    """
    plain = unicodedata.normalize("NFKC", text.translate(APOSTROPHES))
    return _words(words).search(plain.translate(APOSTROPHES))


def sentences(text: str) -> list[str]:
    """Return text's sentences, split at a newline or a stop (SENTENCE_END).

    So a version `2.2.2` or a host `far.example.net` stays one word of one sentence; a
    stop with no space after it still ends one. The fine split: pairing, doubt, orders.
    """
    return [s.strip() for s in SENTENCE_END.split(text) if s.strip()]


def _quote_units(text: str) -> list[str]:
    """Return text cut at a newline or a stop before whitespace or the end (QUOTE_END).

    The coarse split, rule 1's only: a quoted run never ends inside a word (`api.v2.`).
    """
    return [s.strip() for s in QUOTE_END.split(text) if s.strip()]


class Scope(NamedTuple):
    """What a grant names: its kind, verbs, remote and targets as typed."""

    kind: str  # "outward" or "budget"
    verbs: tuple[str, ...]  # ("budget",) for a budget
    remote: str | None  # a named remote; None: the route repository's only one
    # each "@<ref>", "!<n>", "#<n>"; a budget's "<F>M" or "standing"; () for none
    targets: tuple[str, ...]
    tag: bool = False  # an `@` target was typed `@refs/tags/<t>`: a tag for rule 5

    @property
    def target(self) -> str | None:
        """Return the one target, or None for none or a list of them."""
        return self.targets[0] if len(self.targets) == 1 else None


def mr_item(verb: str, item: str | None) -> str | None:
    """Return item with `#<n>` read as `!<n>` on a PR verb, else item unchanged.

    One name per request: a grant stores and compares `!<n>` however it was typed.
    """
    if item and verb.startswith("mr-") and item.startswith("#"):
        return f"!{item[1:]}"
    return item


def pairs(scope: Scope) -> list[tuple[str, str]]:
    """Return scope's (verb, target) pairs, verb-major, a PR item read as `!<n>`.

    A verb without a target (issue-create) pairs with "".
    """
    return [
        (verb, mr_item(verb, target) or "")
        for verb in scope.verbs
        for target in scope.targets or ("",)
    ]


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

    The grammar is SCOPE_GRAMMAR. budget: `<F>M`, `<F>` read as `<F>M`, or
    `standing`. outward: the text before the first `:` is a remote only when it holds
    no `@`, as a host:port target of http-write does. A ref target is stored by its
    real name (_ref_target); a write's path names its own destination, so api-write and
    http-write go alone.
    """
    if kind == "budget":
        scope = f"{scope}M" if BUDGET_FIGURE.fullmatch(scope) else scope
        known = scope == "standing" or FIGURE.fullmatch(scope)
        return Scope("budget", ("budget",), None, (scope,)) if known else BUDGET_SCOPE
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
    """Return the outward Scope of `<verb>[,<verb>…]<target>[,<target>…]`, or why none.

    Spaces around a comma are ignored; every verb is checked with every target.
    """
    at = next((i for i, c in enumerate(scope) if c in "@!#"), len(scope))
    verbs = tuple(v.strip() for v in scope[:at].split(","))
    rest = scope[at:].strip()
    typed = tuple(TARGET_COMMA.split(rest)) if rest else ()
    for verb in verbs:
        if verb not in VERBS:
            return f"unknown verb {verb!r}; the verbs are {', '.join(sorted(VERBS))}"
    if PATH_VERBS & set(verbs) and len(verbs) > 1:
        return "api-write and http-write are each granted alone: a path is no ref"
    read = _targets(verbs, typed)
    if isinstance(read, str):
        return read
    targets, tag = read
    for verb in verbs:
        for target in targets or (None,):
            if error := _target_error(verb, target, remote):
                return error
    return Scope("outward", verbs, remote, targets, tag)


def _targets(
    verbs: tuple[str, ...], typed: tuple[str, ...]
) -> tuple[tuple[str, ...], bool] | str:
    """Return the typed targets, each ref by its real name, and whether one is a tag.

    Or why they name none: a write's path is its one destination, a list holds
    targets of one sigil, and `!<n>` names a pull request, never an issue.
    """
    path = PATH_VERBS & set(verbs)
    if path and len(typed) > 1:
        return f"{min(path)} takes one target: its path is the destination"
    issue = next((v for v in verbs if v.startswith("issue-")), None)
    if issue and any(t.startswith("!") for t in typed):
        return f"{issue} takes #<n> or @<branch>"
    if len({t[0] for t in typed}) > 1:
        return "a target list holds targets of one sigil: @, ! or #"
    targets: list[str] = []
    tag = False
    for target in typed:
        if target.startswith("@") and not path:
            read = _ref_target(target)
            if isinstance(read, str):
                return read
            targets.append(read[0])
            tag = tag or read[1]
        else:
            targets.append(target)
    return tuple(targets), tag


def _flat(text: str) -> str:
    """Return text with whitespace runs as one space and a final `.` or `!` cut."""
    return " ".join(text.split()).rstrip(".!")


def _whole_sentences(quote: str, record: str) -> bool:
    """Return whether quote is the record or a run of its whole units (_quote_units)."""
    want = _flat(quote)
    if want and want == _flat(record):
        return True
    parts = _quote_units(record)
    return bool(want) and any(
        _flat(" ".join(parts[i:j])) == want
        for i in range(len(parts))
        for j in range(i + 1, len(parts) + 1)
    )


def _names(quote: str, word: str) -> bool:
    """Return whether quote names word (a branch, remote or number) on its own."""
    found = re.search(rf"(?<![\w/-]){re.escape(word)}(?![\w/-])", quote, re.IGNORECASE)
    return found is not None


def _names_tag(quote: str, tag: str) -> bool:
    """Return whether quote names tag on its own, a `v` before a version optional.

    A shorter version is no name of a longer one: `2.2` is not named by `2.2.2`.
    """
    core = tag[1:] if re.fullmatch(r"[vV]\d.*", tag) else tag
    found = re.search(
        rf"(?<![\w/.-])v?{re.escape(core)}(?![\w/-]|\.\w)", quote, re.IGNORECASE
    )
    return found is not None


def _orders(sentence: str) -> bool:
    """Return whether sentence opens with an action, perhaps after a yes (LEAD).

    An action word a statement verb follows (_declared) is none.
    """
    lead = LEAD.match(sentence)
    found = ACTIONS.match(sentence, lead.end() if lead else 0) is not None
    return found and not _declared(sentence)


def _declared(text: str) -> bool:
    """Return whether a statement verb (STATEMENT) follows text's first action word.

    The action word is then a statement's subject, not an order or a permitted step:
    "Release v1.10.0 is for the next sprint."
    """
    action = re.search(rf"\b{ACTIONS.pattern}", text, re.IGNORECASE)
    return (
        action is not None and _words(STATEMENT).search(text, action.end()) is not None
    )


def _approval(unit: str, scope: Scope) -> bool:
    """Return whether unit closes on `approval[ for <gap>] [is ]granted`.

    Each gap word (APPROVAL_GRANTED) is a GAP_WORDS word, an action word (ACTIONS),
    one of scope's targets or its remote: in "approval for release v1.2.0 will be
    granted tomorrow" nothing is granted yet.
    """
    m = APPROVAL_GRANTED.search(unit)
    if m is None:
        return False
    names = {t.removeprefix("@").casefold() for t in scope.targets}
    names |= {f"#{t[1:]}" for t in scope.targets if ITEM.fullmatch(t)}
    names |= {scope.remote.casefold()} if scope.remote else set()
    return all(
        w.casefold() in GAP_WORDS | names or ACTIONS.fullmatch(w)
        for w in cast("list[str]", re.findall(r"[+,]|[^\s+,]+", m["gap"] or ""))
    )


def _allows(text: str, scope: Scope) -> bool:
    """Return whether text says the lead may act (PERMISSIONS, _approval)."""
    return bool(_words(PERMISSIONS).search(text) or _approval(text, scope))


def _ordered(unit: str) -> bool:
    """Return whether a sentence of a quote unit is an order to act (_orders)."""
    return any(_orders(s) for s in sentences(unit))


def _permits(unit: str, scope: Scope) -> bool:
    """Return whether a quote unit permits (_allows) or orders (_ordered) a step."""
    return _allows(unit, scope) or _ordered(unit)


def _clauses(unit: str) -> list[str]:
    """Return unit's clauses, cut where a clause naming a verb (_names_verb) ends.

    The cut is at `,` `;` `:`, and at `but` `and` `while` `though` where the text
    after it names a verb too; a clause naming none joins the next, so a leading "Go,"
    or "With my approval:" sits in the clause after it. `+` cuts nothing: `approval
    for push + release granted` is one clause.
    """
    parts = CLAUSE_SPLIT.split(unit)
    clauses = [parts[0]]
    for joint, text in zip(parts[1::2], parts[2::2], strict=True):
        if _names_verb(clauses[-1]) and (joint in ",;:" or _names_verb(text)):
            clauses.append(text)
        else:
            clauses[-1] += f"{joint}{text}"
    return [c.strip() for c in clauses if c.strip()]


def _names_verb(text: str) -> bool:
    """Return whether text holds a verb's words (VERB_WORDS) or an action word."""
    return bool(
        re.search(rf"\b{ACTIONS.pattern}", text, re.IGNORECASE)
        or any(p.search(text) for p in VERB_WORDS.values())
    )


def _unpermitted(scope: Scope, quote: str) -> str | None:
    """Return rule 3's refusal: no unit of quote permits, or none naming a verb does.

    A scope verb counts only in a clause (_clauses) of a unit (_quote_units) that
    names it and permits or orders it (_clause_permits), so "you have my approval to
    push feat. The release v1 is ready." and "you may push feat, the release v1 is
    next" grant no release; a verb no one clause names is permitted by none.
    """
    units = _quote_units(quote)
    if not any(_permits(u, scope) for u in units):
        return "the quote neither permits nor orders the step"
    for verb in scope.verbs:
        if any(VERB_WORDS[verb].search(u) for u in units) and not any(
            _clause_permits(clauses, i, scope)
            for clauses in map(_clauses, units)
            for i, c in enumerate(clauses)
            if VERB_WORDS[verb].search(c)
        ):
            return f"no clause that names {verb} permits or orders it"
    return None


def _clause_permits(clauses: list[str], i: int, scope: Scope) -> bool:
    """Return whether a unit's clause i permits (_permits) or carries on an order.

    A clause carries on an order when the unit's first clause is one (_ordered) and
    it opens with an action after `then` `and` `also` `now` `please` (JOINED): "push
    feat, then cut v2" orders both. A clause whose action word a statement verb
    follows (_declared) does neither: "Go, release v1 is next week".
    """
    rest = JOINED.sub("", clauses[i])
    return not _declared(clauses[i]) and (
        _permits(clauses[i], scope)
        or (i > 0 and _ordered(clauses[0]) and ACTIONS.match(rest) is not None)
    )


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
    cue = _cue(CUES, record)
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
    """Return rule 4's refusal: a verb, remote, target or destination left out."""
    parts = sentences(quote)
    for verb in scope.verbs:
        if not any(VERB_WORDS[verb].search(s) for s in parts):
            return f"the quote does not name {verb}"
    if scope.remote is not None and not _names(quote, scope.remote):
        return f"the quote does not name the remote {scope.remote}"
    if error := _destination_error(scope, quote, repos):
        return error
    # a pair proven in any sentence is proven
    for verb, target in pairs(scope):
        one = scope._replace(verbs=(verb,), targets=(target,) if target else ())
        found = [
            unpaired(one, s, borrowed=False, main=main, default=default, repos=repos)
            for s in parts
        ]
        if found and all(found):
            return str(found[0]).removeprefix("rule 4: ")
    return None


def _steps(text: str) -> list[str]:
    """Return text's steps: split at a separator an action word follows (STEP_SPLIT)."""
    return [s for s in STEP_SPLIT.split(text) if s.strip()]


def _names_target(step: str, verb: str, target: str) -> bool:
    """Return whether step names target as verb takes it.

    An item's number, a budget's figure, an http-write's host, an api-write's path, a
    tag (`v` optional), else the ref or branch.
    """
    path = target.removeprefix("@")
    if m := ITEM.fullmatch(target):
        return _names(step, m[1])
    if verb == "budget":  # standing names no figure
        figure = FIGURE.fullmatch(target)
        return figure is None or transcript.names_figure(step, float(target[:-1]))
    if verb == "http-write":
        host = HOST_TARGET.fullmatch(path)
        return host is not None and _names_host(step, host["host"], host["port"])
    if verb == "api-write":
        return _names_path(step, path)
    return _names_tag(step, path) if verb in TAG_VERBS else _names(step, path)


def _must_pair(
    verb: str, target: str, branches: set[str], repos: Sequence[str]
) -> bool:
    """Return whether typed words must name target with verb (rule 4 requires it).

    An item number, main or the default branch, a tag, a budget figure, an
    http-write's host, an api-write's path outside the route repo's API. Never a glob:
    rule 5 reads it.
    """
    path = target.removeprefix("@")
    if ITEM.fullmatch(target) or verb == "http-write":
        return True
    if verb == "budget":
        return FIGURE.fullmatch(target) is not None
    if verb == "api-write":
        return not _own_api(path, repos)
    if verb in TAG_VERBS:
        return not GLOB.search(path)
    return path.casefold() in branches


def unpaired(  # noqa: PLR0913 — the scope, its words, and the route's refs and repos
    scope: Scope,
    text: str,
    *,
    borrowed: bool,
    main: str = "",
    default: str = "",
    repos: Sequence[str] = (),
) -> str | None:
    """Return rule 4's refusal of the first verb and target text does not pair.

    text splits into steps (_steps); a pair is proven when one step holds the verb's
    words (VERB_WORDS) and names the target (_names_target). Typed words prove only
    the pairs rule 4 requires named (_must_pair), refused `rule 4`; borrowed words (the
    lead's question, refused `rule R`), every pair, a glob target past rule 5 in its
    own step, and none at all when a step holds a verb but names no target of its own
    (_unnamed: `delete its branch`, `push and merge feat`). Why: in "merge PR #5 and
    close PR #6" closing #5 was never asked for.
    """
    rule = "rule R" if borrowed else "rule 4"
    steps = _steps(text)
    branches = {b.casefold() for b in (main, default) if b}
    for s in steps if borrowed else ():
        if verb := _unnamed(s):
            return f"{rule}: the question does not pair {verb} with a target"
    protected = [main, default, "main", "master"]
    for verb, target in pairs(scope):
        if not (borrowed or (target and _must_pair(verb, target, branches, repos))):
            continue
        ref = target.removeprefix("@")
        glob = borrowed and scope.kind == "outward" and GLOB.search(ref)
        if not any(
            VERB_WORDS[verb].search(s)
            and (not target or _names_target(s, verb, target))
            and not (glob and _glob_error(scope, ref, s, protected))
            for s in steps
        ):
            return f"{rule}: the words do not pair {verb} with {target or 'its step'}"
    return None


def _unnamed(step: str) -> str | None:
    """Return a verb step holds that takes a target when no word of it names one.

    Every word is an action (ACTIONS), a kind of thing, a pronoun or a filler
    (UNNAMING). issue-create takes no target.
    """
    held = [v for v, p in VERB_WORDS.items() if v != "issue-create" and p.search(step)]
    if held and all(w in UNNAMING or ACTIONS.fullmatch(w) for w in _tokens(step)):
        return held[0]
    return None


def _tokens(text: str) -> list[str]:
    """Return text's words (REPLY_TOKEN), case-folded, a final `.` or `!` cut."""
    words = cast("list[str]", REPLY_TOKEN.findall(text))
    return [w.casefold().rstrip(".!") for w in words]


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
    3 a unit of the quote (_quote_units) says the lead may (PERMISSIONS, _approval)
    or opens a sentence with an action, perhaps after a yes (_orders), and so does a
    unit naming each scope verb the quote names (_unpermitted); 4 it names every
    verb, a named remote, an http-write's host and an api-write's path unless it lies
    under the API of repos (the route repository's canonical push URLs), and pairs
    each verb with each target it must name (unpaired: an item number, main or the
    default branch, a tag, a budget figure, a write's destination) in one step; 5 each
    glob target needs a set of targets in words, a literal head of SHORTEST_HEAD
    characters, and matches neither main, the default branch, `main`, `master` nor a
    tag. Why: the words of a "no", a question or a neighbouring sentence once
    recorded the opposite of what the user said.
    """
    if not _whole_sentences(quote, record_text):
        return "rule 1: the quote is not the user's record or whole sentences of it"
    if doubt := _doubt(record_text):
        return f"rule 2: the user's record holds {doubt}"
    if error := _unpermitted(scope, quote):
        return f"rule 3: {error}"
    if error := _named_error(scope, quote, main, default, repos):
        return f"rule 4: {error}"
    for target in scope.targets if scope.kind == "outward" else ():
        ref = target.removeprefix("@")
        if GLOB.search(ref) and (
            error := _glob_error(scope, ref, quote, [main, default, "main", "master"])
        ):
            return f"rule 5: {error}"
    return None


def question(asked: str) -> str | None:
    """Return the one question asked holds, its whole last paragraph; else None.

    One sentence (sentences) ends in `?`, and it is the whole last paragraph (split at
    a blank line): a `;` or a newline before it in that paragraph makes it none. An
    answer's key is its own last paragraph.
    """
    found = [s for s in sentences(asked) if s.endswith("?")]
    last = re.split(r"\n\s*\n", asked.strip())[-1]
    return found[0] if len(found) == 1 and sentences(last) == found else None


def _reply_error(quote: str, record: str) -> str | None:
    """Return why record is no bare yes (REPLIES), else None; the quote is all of it."""
    if _flat(quote) != _flat(record):
        return "the quote is not the whole record"
    said = " ".join(record.split()).casefold().rstrip(".!")
    said = said.removesuffix(" (recommended)").rstrip(".!")
    return None if said in REPLIES else "it is no bare yes"


def _read(step: str) -> list[tuple[str, list[str], str | None]]:
    """Return each (verb, targets, remote) step reads as (STEP_READ); [] for none.

    A request's or issue's `of branch` head takes branches, its bare head items
    (`#<n>`); issue-create takes no target, every other verb one or more.
    """
    step = " ".join(step.split()).strip(" ,")
    if step.casefold() == "set a standing budget":
        return [("budget", ["standing"], None)]
    found: list[tuple[str, list[str], str | None]] = []
    for verb, pattern in STEP_READ.items():
        m = pattern.fullmatch(step)
        if m is None:
            continue
        listed = cast("str | None", m["targets"])
        targets = (
            re.split(r", and |, | and ", listed, flags=re.IGNORECASE) if listed else []
        )
        if bool(targets) is (verb == "issue-create"):
            continue
        if "of" in pattern.groupindex and any(
            (re.fullmatch(r"#\d+", t) is None) is not (m["of"] is not None)
            for t in targets
        ):
            continue
        remote = (
            cast("str | None", m["remote"]) if "remote" in pattern.groupindex else None
        )
        found.append((verb, targets, remote))
    return found


def _is_target(verb: str, target: str, word: str) -> bool:
    """Return whether a step's target word is target as verb takes it.

    An item `#<n>`; a budget its equal figure or `standing`; a tag, its `v`
    optional; an api-write's path, its leading `/` optional; else the very name.
    """
    path = target.removeprefix("@")
    if m := ITEM.fullmatch(target):
        return word == f"#{m[1]}"
    if verb == "budget":
        figures = [FIGURE.fullmatch(w) for w in (word, target)]
        return word == target or (
            all(figures) and float(word[:-1]) == float(target[:-1])
        )
    if verb in TAG_VERBS and re.fullmatch(r"[vV]?\d.*", path):
        return re.fullmatch(rf"[vV]?{re.escape(path.lstrip('vV'))}", word) is not None
    if verb == "api-write":
        return word.lstrip("/").casefold() == path.lstrip("/").casefold()
    return word.casefold() == path.casefold()


def check_reply(  # noqa: PLR0913 — the quote, its record, the question, refs and repos
    scope: Scope,
    quote: str,
    record: str,
    asked: str,
    *,
    main: str,
    default: str,
    repos: Sequence[str] = (),
    about: str | None = "",
    others: Sequence[str] = (),
) -> str | None:
    """Return why a reply to the lead's text asked grants no scope; None: it does.

    Each refusal `rule R: <why>`: the last paragraph of asked is its one question,
    `Can I <step>, … [for this route]?` (question, ASK); asked as a whole holds no
    QUESTION_CUES word; the record is a bare yes (_reply_error; else `rule R: not a
    reply (<why>)`, and rules 1-5 alone decide); a selected option reads once, no other
    option (others: their labels) is a bare yes, and its description (about; None:
    unread) narrows nothing (_option_error); no step names no target of its own
    (unpaired); the steps join by `,` and `and` only, and each pair of the scope is a
    step that reads as its verb, the target and the remote that step names, none for
    none (_read). Why: a bare yes grants only what that one question named, step by
    step.
    """
    m = ASK.fullmatch(question(asked) or "")
    if m is None:
        return (
            "rule R: the lead's text asks no one question `Can I <step>, … "
            "[for this route]?` as its last paragraph"
        )
    if cue := _cue(QUESTION_CUES, asked):
        return f"rule R: the lead's text holds {cue[0]!r}"
    if error := _reply_error(quote, record):
        return f"rule R: not a reply ({error})"
    body = cast("str", m["body"])
    if error := _option_error(about, others, body, [main, default, "main", "master"]):
        return f"rule R: {error}"
    error = unpaired(
        scope, body, borrowed=True, main=main, default=default, repos=repos
    )
    return error or _unread(scope, body)


def _option_error(
    about: str | None, others: Sequence[str], body: str, protected: Sequence[str]
) -> str | None:
    """Return why the selected option makes its yes no bare one, else None.

    about is its description, None when the record does not give it once; others the
    other options' labels. Refused: an unread option, another option a bare yes too
    (REPLIES), a description holding an OPTION_CUES word or naming a verb or target
    the question's steps (body) do not (_unasked). An empty description, or one that
    only restates the steps, passes.
    """
    if about is None:
        return "the selected option is not read once in the record"
    if any(_reply_error(o, o) is None for o in others):
        return "another option of the question is a bare yes too"
    if cue := _cue(OPTION_CUES, about):
        return f"the option's text holds {cue[0]!r}"
    if word := _unasked(about, body, protected):
        return f"the option's text names {word!r}, which the question does not"
    return None


def _unasked(about: str, body: str, protected: Sequence[str]) -> str | None:
    """Return a word of about naming a verb or target no step of body names, else None.

    A verb: its words (VERB_WORDS) or a word opening with an action (ACTION_STEM). A
    target: a word with a digit or a sigil or inner `.` `/` `-`, main or the default
    branch, or the word that follows an action or a kind of thing (KINDS), fillers
    (UNNAMING) between. Why: "Grants push of branch develop" answers a question that
    asked for feature-x.
    """
    for pattern in VERB_WORDS.values():
        if (m := pattern.search(about)) and not pattern.search(body):
            return m[0]
    asked = set(_tokens(body))
    stems = {m[0].casefold() for w in asked if (m := ACTION_STEM.match(w))}
    names = {p.casefold() for p in protected if p}
    pointed = False
    for word in _tokens(about):
        stem = ACTION_STEM.match(word)
        pointing = stem is not None or word in KINDS
        if word in UNNAMING and not pointing:
            continue
        if word not in asked and (
            (stem is not None and stem[0].casefold() not in stems)
            or re.search(r"\d", word)
            or (re.search(r"[#!@./-]", word) and re.search(r"[^\W\d_]", word))
            or word in names
            or (pointed and not pointing)
        ):
            return word
        pointed = pointing
    return None


def _unread(scope: Scope, body: str) -> str | None:
    """Return rule R's refusal of a scope pair no step of the question reads as.

    body is the question past `Can I`; its steps (_steps) join by `,` and `and` only,
    and each pair needs a step that reads (_read) as its verb, the target and the very
    remote the scope names: a remote another step names is none, and a step naming a
    remote grants no scope without one (that scope would reach the only remote).
    """
    if re.search(r"\bthen\b", body, re.IGNORECASE):
        return "rule R: the question joins its steps by other than `,` and `and`"
    read = [r for s in _steps(body) for r in _read(s)]
    remote = (scope.remote or "").casefold()
    for verb, target in pairs(scope):
        if not any(
            v == verb
            and (not target or any(_is_target(verb, target, w) for w in words))
            and (r or "").casefold() == remote
            for v, words, r in read
        ):
            return f"rule R: no step of the question reads {verb} {target}".rstrip()
    return None


def _listed(names: Sequence[str]) -> str:
    """Return names as words: `a`, `a and b`, `a, b and c`."""
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"


def _step(scope: Scope, verb: str) -> str:
    """Return ask_text's step for verb: its STEP_WORDS phrase and its own targets.

    An item is written `#<n>` (a `!` would end the sentence), a request's branch
    `of branch <b>`, a budget its figure or `a standing budget`.
    """
    if verb == "budget" and scope.target == "standing":
        return "set a standing budget"
    names = [
        f"#{t[1:]}" if ITEM.fullmatch(t) else t.removeprefix("@") for t in scope.targets
    ]
    if not names:
        return STEP_WORDS[verb]
    of = (
        " of branch"
        if scope.targets[0].startswith("@") and verb not in (REF_VERBS | PATH_VERBS)
        else ""
    )
    return f"{STEP_WORDS[verb]}{of} {_listed(names)}"


def ask_text(scope: Scope) -> str:
    """Return the one question whose bare yes grants exactly scope (check_reply).

    `Can I <step>, … for this route?` (ASK): one `?`, no QUESTION_CUES word, a step
    per verb with its own targets written out (_step: never a pronoun, never a list
    two verbs share) and a named remote in each step, as a remote binds only the step
    that names it (_unread). Why: the lead asks the very question the reply rule
    accepts.
    """
    on = f" on remote {scope.remote}" if scope.remote else ""
    steps = [f"{_step(scope, verb)}{on}" for verb in scope.verbs]
    body = steps[0] if len(steps) == 1 else f"{', '.join(steps[:-1])}, and {steps[-1]}"
    return f"Can I {body} for this route?"


def reply_shaped(text: str) -> bool:
    """Return whether text reads as a bare reply: a yes, no `?`, no CUES word.

    A yes is an AFFIRM or PERMISSIONS word. It decides nothing: check_reply does.
    """
    return (
        "?" not in text
        and not _cue(CUES, text)
        and _words(AFFIRM + PERMISSIONS).search(text) is not None
    )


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
    item: a request's `#<n>` read as `!<n>` on both sides (mr_item, an older grant's
    form), a class grant's `@<glob>` matching an `@<branch>`. Why exact: a grant
    reaches only as far as the user's words named it.
    """
    repos = grant.get("repos")
    ref = grant.get("ref")
    item = grant.get("item")
    if grant.get("verb") != action.verb or not isinstance(repos, list):
        return False
    if action.repo not in cast("list[object]", repos):
        return False
    want = mr_item(action.verb, item) if isinstance(item, str) else item
    got = mr_item(action.verb, action.item)
    if grant.get("class") is True and isinstance(want, str) and want.startswith("@"):
        if not (got and got.startswith("@") and fnmatch.fnmatchcase(got, want)):
            return False
    elif want != got:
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
    (found) and the route's spend in M (None: not known to the caller). A grant from a
    reply names the question it answers (`asked_question`). A dropped or replaced grant
    is in force no more. The last line counts the grants from the user's words and
    those answering the lead's question (`asked_question` absent or null: the user's
    words); a report, never a check.
    """
    lines: list[str] = []
    every = live(marker)
    for g in every:
        q = g.get("asked_question")
        answering = f' answering "{q}"' if q else ""
        if g.get("kind") == "budget":
            lines.append(_budget_row(g, spend, found) + answering)
            continue
        repos = ", ".join(map(str, common.as_list(g.get("repos")) or []))
        said = str(g.get("said") or "")[:16]
        lines.append(
            f'{g.get("id")} {scope_text(g)} on {repos} — "{g.get("quote")}"'
            f"{answering} ({said}Z), used {uses.get(str(g.get('id')), 0)}×"
        )
    if every:
        asked = sum(1 for g in every if g.get("asked_question"))
        lines.append(
            f"grants: {len(every) - asked} from the user's words, {asked} answering "
            "the lead's question"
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
