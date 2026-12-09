#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Find plans that promise files no task creates.

A plan opens with a File structure section listing the files it will create. A plan
whose author ran out of output before the last task keeps that table and loses the tasks
— the table still names the file, so the gap is invisible unless the two are compared.
That is how ten of 21 plans in one project came to be missing their entire UI.

A promised file is UNIMPLEMENTED when its path appears at most once in its plan (only in
the table) and no other plan mentions it more than once. A mention is the whole path, or
in a plan whose table lists the file the bare name standing alone: `data.rs` does not
mention `a.rs`, nor `ui/mod.rs` `src/mod.rs`.

Bare filenames are resolved against the nearest preceding sub-heading that names a
directory in backticks, because plans group them that way:

    ### Rust — `core/src/session/`
    | `segment.rs` | The segment state machine |

The File structure section ends at the first `## Task`, `## Tasks`, `## Global` or
`## Interfaces` heading (either `##` or `###` depth), or at the end of a plan cut off
after its table.

With `--waves <plan-index>` it checks the wave order instead: every file two plans of
one wave both list in their File structure sections. Their lanes run in parallel
worktrees, so each edits the file without the other's change and the integrator meets
the collision — three lanes of one wave edited the same four UI files, and of the seven
seam defects that left, the integrator fixed four. Plans sharing a file go in different
waves. A `Depends on` cell opening with `all` waits for every plan of the waves it names
(`all of wave 1`), else of every earlier wave.

A file is a backticked path with one of `--ext`'s extensions, a build file that has none
(`Makefile`, `Dockerfile`, …) or a dotfile (`.gitignore`).

With `--asks <decision-index> [<arbiter>]` it checks the scope fence: every file row of
every File structure section must cite an ask (`Ask<n>`, a row of the index's asks
table) or a user ruling (`U<n>`) that one of those files defines, and none may list a
file the index's `Do not touch` section names. Unasked changes were the largest class of
user corrections in one project's review-fix rounds: a version bump, files the reviewer
had said to leave alone, other tickets' work. It checks the other direction too: every
ask must have a row that cites it, or a user ruling that names it — one a row cites, or
one that defers it (deferred, backlog, dropped, out of scope, not this round). One route
reported a phase finished with an ask no plan row served, and this check green. With
--glob, only the matched plans' rows serve. An ask a decision row (first cell
`**D<n>**`) cites in its `Serves` cell while the row says `backlog` is parked by that
decision, and fails as `Ask<n>  (parked by D<n> — a user ruling must defer it)` even
when a plan row cites it, unless a user ruling that names the ask defers it, or the row
cites a user ruling that defers: parking a literal ask is the user's call, never a
decision's.

With `--diff <base>..<head>` or `--diff <base>...<head>` (in `--repo`, default `.`) it
lists every file the range changed that no plan's File structure section lists: what a
task group added beyond its plan. A row is read whatever its extension; a directory row
(`src/api/`) covers the files under it, a template under a directory
(`src/gen/<domain>.ts`) any name in its place, and a test file beside a planned file (or
in a `__tests__`/`tests` directory under its directory) is that file's test.

Usage:
    scope_check.py <plans-dir> [--list] [--glob 'p4-*.md']
        [--ext rs,ts,tsx,py,go,sql,...]
    scope_check.py <plans-dir> --waves <plans-dir>/p<P>-00-index.md [--glob ...]
    scope_check.py <plans-dir> --asks <decisions-dir>/00-index.md
        [<decisions-dir>/00-arbiter.md]
    scope_check.py <plans-dir> --diff <base>..<head>|<base>...<head>
        [--repo <repo>] [--glob ...]

Exit 0 when nothing is unimplemented, 1 otherwise (a File structure section that lists
no file counts), 2 when no plan matched or no plan has a File structure section. With
`--waves`: 0 when no wave shares a file, 1 when one does or a plan is missing from the
index's plan set, 2 when the index has no table with `Plan` and `Wave` columns. With
`--asks`: 0 when every row cites an ask and every ask is served or deferred, 1 when a
row cites none or lists a file not to touch or an ask is neither or parked, 2 when the
plans list no file. With `--diff`: 0 when every changed file is planned, 1 when one is
not, 2 when the range changed nothing or git failed. 2 also when `--diff` is no range:
a single revision, a pathspec or an option is refused before git runs, since `git diff`
against the worktree rewrites a stat-dirty index.
"""

import argparse
import pathlib
import re
import shutil
import subprocess
import sys
from collections.abc import Callable, Iterator, Mapping

DEFAULT_EXT = (
    "rs,ts,tsx,mts,cts,js,jsx,mjs,cjs,css,scss,json,sql,yml,yaml,toml,py,go,java,kt,"
    "swift,c,h,cpp,hpp,cs,rb,sh,md,adoc,puml,html,xml,properties,gradle,kts"
)
SECTION_RE = re.compile(
    r"^#{2,3} File structure\s*$(.*?)(?:^#{2,3} (?:Task|Tasks|Global|Interfaces)|\Z)",
    re.MULTILINE | re.DOTALL | re.IGNORECASE,
)
NAMED = (
    "Makefile|GNUmakefile|Dockerfile|Containerfile|Jenkinsfile|Procfile|Gemfile|Rakefile"
    "|Justfile|justfile|Vagrantfile|LICENSE|CODEOWNERS"
)
DIR_RE = re.compile(r"`([A-Za-z0-9_./-]*/)`")
# --diff: a backticked path of a row, templates (`<domain>.ts`, `*.sql`) included
PATH_TOKEN = re.compile(r"`([A-Za-z0-9_./<>*-]+)`")
TEST_FILE = re.compile(
    r"(?:^|/)(?:__tests__|tests?)/|\.(?:test|spec)\.\w+$|(?:^|/)test_[^/]*\.py$|_test\.\w+$"
)
TEST_DIR = re.compile(r"(?:/(?:__tests__|tests?))+$")
PLAN_ID = re.compile(r"p\d+-\d+[a-z]?(?=-|$)")
ASK_RE = re.compile(r"\b((?:Ask|U)\d+)\b")
# an id is defined where a line, heading or table row opens with it
DEFINED_RE = re.compile(r"^[#>*|\s-]*\**((?:Ask|U)\d+)\b", re.MULTILINE)
# a user ruling that takes an ask out of the round
DEFERS = re.compile(
    r"\b(?:defer\w*|backlog|postpone\w*|drop\w*|later round|out of scope"
    r"|not (?:in )?this round)",
    re.IGNORECASE,
)
FENCE_RE = re.compile(
    r"^#{2,4} Do not touch\s*$(.*?)(?=^#{1,4} |\Z)", re.MULTILINE | re.DOTALL
)
# a plan stem: (its wave, its `Depends on` text)
PlanTable = dict[str, tuple[str, str]]


def group1(pattern: re.Pattern[str], text: str) -> list[str]:
    """The first group of every match of pattern in text, as `findall` lists them."""
    return [m[1] for m in pattern.finditer(text)]


def rows(section: str, file_re: re.Pattern[str]) -> Iterator[tuple[str, str]]:
    """(file, its line) for every file the section lists."""
    cur = ""
    for line in section.split("\n"):
        if line.startswith("#"):
            m = DIR_RE.search(line)
            cur = m.group(1) if m else ""
            continue
        for f in group1(file_re, line):
            yield (f if "/" in f else cur + f), line


def promised(section: str, file_re: re.Pattern[str]) -> list[str]:
    """The files the section lists, sorted, each once."""
    return sorted({f for f, _ in rows(section, file_re)})


def mentions(text: str, path: str, *, bare: bool) -> int:
    """How often text names path whole, plus, with bare, its file name standing alone.

    A name inside a longer path is another file: `data.rs` is not `a.rs`, `ui/mod.rs` is
    not `src/mod.rs`.
    """
    names = {path, path.rsplit("/", maxsplit=1)[-1]} if bare else {path}
    return sum(
        len(re.findall(rf"(?<![\w./-]){re.escape(n)}(?![\w/-]|\.\w)", text))
        for n in names
    )


def blocks(text: str) -> dict[str, str]:
    """{id: its text}: each `Ask<n>` or `U<n>` that a line defines.

    From the line that defines it to the next heading or line that defines one.
    """
    out: dict[str, str] = {}
    cur: str | None = None
    for line in text.split("\n"):
        if m := DEFINED_RE.match(line):
            cur = m[1]
        elif line.startswith("#"):
            cur = None
        if cur:
            out[cur] = out.get(cur, "") + line + "\n"
    return out


def unserved(text: str, cited: set[str]) -> list[str]:
    """The asks no plan row serves.

    A row serves an ask when it cites it, or cites a U<n> that names it; else a U<n>
    that names it defers it (DEFERS).
    """
    rulings = {k: v for k, v in blocks(text).items() if k.startswith("U")}
    asks = {k for k in group1(DEFINED_RE, text) if k.startswith("Ask")}
    out: list[str] = []
    for ask in sorted(asks, key=lambda k: int(k[3:])):
        named = [u for u, body in rulings.items() if ask in group1(ASK_RE, body)]
        if not (
            ask in cited
            or set(named) & cited
            or any(DEFERS.search(rulings[u]) for u in named)
        ):
            out.append(ask)
    return out


def decision_rows(text: str) -> list[tuple[str, str, str]]:
    """(D<n>, its Serves cell, the whole row) for each decision row of text.

    A decision row is a table row whose first cell is `**D<n>**`, in a table with a
    `Serves` header; a table without one contributes nothing.
    """
    out: list[tuple[str, str, str]] = []
    serves: int | None = None
    table = False
    for line in text.split("\n"):
        if not line.startswith("|"):
            table = False
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if not table:
            table = True
            serves = cells.index("Serves") if "Serves" in cells else None
            continue
        m = re.fullmatch(r"\*\*(D\d+)\*\*", cells[0])
        if m and serves is not None and serves < len(cells):
            out.append((m[1], cells[serves], line))
    return out


def parked(text: str) -> dict[str, str]:
    """{ask: D<n>} for each ask a decision row parks to the backlog without the user.

    A row parks the asks its Serves cell cites when it says `backlog`; a user ruling
    defers the park when it names the ask and defers it (DEFERS), or when the row
    cites it and it defers something: the park is then the user's own.
    """
    rulings = {k: v for k, v in blocks(text).items() if k.startswith("U")}
    out: dict[str, str] = {}
    for d, cell, row in decision_rows(text):
        if not re.search(r"\bbacklog\b", row, re.IGNORECASE) or any(
            u in rulings and DEFERS.search(rulings[u]) for u in group1(ASK_RE, row)
        ):
            continue
        for ask in group1(ASK_RE, cell):
            named = [u for u, body in rulings.items() if ask in group1(ASK_RE, body)]
            if ask.startswith("Ask") and not any(
                DEFERS.search(rulings[u]) for u in named
            ):
                _ = out.setdefault(ask, d)
    return out


def unasked(plans: dict[str, str], sources: list[str], file_re: re.Pattern[str]) -> int:
    """Print the plan rows that cite no ask or list a file not to touch; the status.

    A row fails when it cites no ask the index defines, or lists a file under its Do not
    touch; so do the asks no row serves and no user ruling defers.
    """
    text = "\n".join(pathlib.Path(s).read_text(errors="replace") for s in sources)
    known = set(group1(DEFINED_RE, text))
    cited: set[str] = set()
    m = FENCE_RE.search(text)
    fenced = set(group1(file_re, m.group(1))) if m else set[str]()
    print(
        f"{len(known)} asks and user rulings defined; {len(fenced)} files not to touch"
    )
    print(f"{'plan':<40} {'files':>5} {'UNASKED':>7}")
    print("-" * 54)
    total = 0
    bad: list[tuple[str, str, str]] = []
    for name, plan in plans.items():
        m = SECTION_RE.search(plan)
        found = list(rows(m.group(1), file_re)) if m else []
        total += len(found)
        cited |= {i for _, line in found for i in group1(ASK_RE, line)}
        miss = [
            (
                f,
                "do not touch"
                if f in fenced or f.split("/")[-1] in fenced
                else "no ask",
            )
            for f, line in found
            if f in fenced
            or f.split("/")[-1] in fenced
            or not set(group1(ASK_RE, line)) & known
        ]
        bad += [(name, f, why) for f, why in miss]
        print(f"{name:<40} {len(found):>5} {len(miss):>7}")
    for name, f, why in bad:
        print(f"   {name}  {f}  ({why})")
    print(
        f"\n{len(bad)} of {total} planned files cite no ask (Ask<n> or U<n>) or are "
        "not to be touched"
    )
    parks = parked(text)
    for ask, d in sorted(parks.items(), key=lambda kv: int(kv[0][3:])):
        print(f"   {ask}  (parked by {d} — a user ruling must defer it)")
    print(f"{len(decision_rows(text))} decision rows read; {len(parks)} asks parked")
    missing = [a for a in unserved(text, cited) if a not in parks]
    for ask in missing:
        print(f"   {ask}  (no plan row serves it, and no U<n> defers it)")
    asks = sum(k.startswith("Ask") for k in known)
    print(f"{len(missing)} of {asks} asks no plan row serves")
    return 2 if not total else 1 if bad or missing or parks else 0


def planned_paths(section: str) -> Iterator[str]:
    """Every path the section's rows name in backticks, of any extension.

    --ext lists what a plan may create, but a changed file a row names is planned
    whatever its extension. A backticked name with no dot and no slash is a symbol
    (`KeysSection`), not a path.
    """
    for path, _ in rows(section, PATH_TOKEN):
        name = path.rstrip("/").rpartition("/")[2]
        # a template with no directory (`<domain>.ts` in a description cell) would cover
        # every file of its extension
        if re.search(r"[<*]", path) and "/" not in path:
            continue
        if path.endswith("/") or "." in name or re.fullmatch(NAMED, name):
            yield path


def rev_range(value: str) -> str:
    """Return value when it is a range `<rev>..<rev>` or `<rev>...<rev>`; else raise.

    A single revision, a pathspec or an option would reach `git diff` against the
    worktree, which rewrites a stat-dirty index, or as an option (`--output=x` writes a
    file). argparse turns the `ArgumentTypeError` into exit 2 before any git runs.
    """
    sides = value.split("..." if "..." in value else "..")
    if value.count("..") == 1 and all(
        s and not s.startswith("-") and not re.search(r"\s", s) for s in sides
    ):
        return value
    msg = f"must be a range <rev>..<rev> or <rev>...<rev>, got '{value}'"
    raise argparse.ArgumentTypeError(msg)


def planned_matcher(plans: Mapping[str, str]) -> Callable[[str], bool] | None:
    """Return whether a path is planned by the plans' File structure sections.

    A row's path, a template's `<domain>` or `*` standing for any one name, a directory
    row covering everything under it, and a test beside a planned file. None when no
    section names a path.
    """
    covers: list[re.Pattern[str]] = []
    dirs: set[str] = set()
    for text in plans.values():
        m = SECTION_RE.search(text)
        for path in planned_paths(m.group(1)) if m else ():
            # a template's `<domain>` or `*` stands for any one name; a directory row
            # covers everything under it
            body = re.sub(r"<[^<>/]*>|\\\*", "[^/]+", re.escape(path))
            covers.append(
                re.compile(rf"(?:.*/)?{body}{'.+' if path.endswith('/') else ''}")
            )
            if not path.endswith("/") and "/" in path:
                dirs.add(path.rpartition("/")[0])
    if not covers:
        return None

    def planned(c: str) -> bool:
        if any(p.fullmatch(c) for p in covers):
            return True
        # a test beside a planned file, or in a test directory under its directory,
        # tests it
        if not TEST_FILE.search(c):
            return False
        home = TEST_DIR.sub("", c.rpartition("/")[0])
        return any(home == d or home.endswith("/" + d) for d in dirs)

    return planned


def unplanned(plans: dict[str, str], rev_range: str, repo: str) -> int:
    """Print the files a commit range changed that no plan lists; the exit status.

    A file is planned when a plan's File structure section lists it. Live, the check
    read rows by --ext alone and flagged 55 of 123 files on six lanes, all of them in a
    row: a `.mts`, `.adoc` or `.puml` file, a directory, a test beside its planned file;
    every integrator overrode it.
    """
    # --no-renames: a rename onto a planned path still deletes the old one. -z: a path
    # keeps its spaces and is never quoted.
    out = subprocess.run(
        [
            shutil.which("git") or "git",
            "-C",
            repo,
            "diff",
            "--name-only",
            "--no-renames",
            "-z",
            rev_range,
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if out.returncode:
        print(out.stderr.strip())
        return 2
    changed = [c for c in out.stdout.split("\0") if c]
    planned: Callable[[str], bool] = planned_matcher(plans) or (lambda _: False)
    extra = [c for c in changed if not planned(c)]
    for c in extra:
        print(f"   {c}")
    print(
        f"{len(extra)} of {len(changed)} changed files are in no plan's File structure"
    )
    return 2 if not changed else 1 if extra else 0


def plan_table(index: str) -> PlanTable:
    """{plan stem: (wave, its `Depends on` text)} from the plan index's plan-set table.

    The plan-set table is the one with `Plan` and `Wave` columns.
    """
    rows: PlanTable = {}
    cols: tuple[int, int, int | None] | None = None
    for line in pathlib.Path(index).read_text(errors="replace").splitlines():
        if not line.startswith("|"):
            cols = None
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if cols is None:
            names = [c.lower() for c in cells]
            if "plan" in names and "wave" in names:
                deps = names.index("depends on") if "depends on" in names else None
                cols = names.index("plan"), names.index("wave"), deps
        elif not set("".join(cells)) <= set("-: "):
            plan, wave, deps = cols
            rows[cells[plan].strip("`").removesuffix(".md")] = (
                cells[wave],
                cells[deps] if deps is not None and deps < len(cells) else "",
            )
    return rows


def wave_no(wave: str) -> int | None:
    """The number in a Wave cell, None for none."""
    m = re.search(r"\d+", wave)
    return int(m[0]) if m else None


def edges(rows: PlanTable) -> dict[str, tuple[set[str], set[int]]]:
    """{plan stem: (the plans its `Depends on` cell names, the waves it waits for)}.

    A cell opening with `all` waits for the waves it names (`all of wave 1`), else for
    every earlier wave in the table — never its own wave, which runs beside it.
    """
    ident = {s: m.group(0) if (m := PLAN_ID.match(s)) else s for s in rows}
    present = {w for wave, _ in rows.values() if (w := wave_no(wave)) is not None}

    def waves(s: str, text: str) -> set[int]:
        if not text.strip().lower().startswith("all"):
            return set()
        named = {
            int(n.group(1))
            for n in re.finditer(r"\bwaves?[\s-]*(\d+)", text, re.IGNORECASE)
        }
        mine = wave_no(rows[s][0])
        return named or (
            {w for w in present if w < mine} if mine is not None else set()
        )

    return {
        s: (
            {
                o
                for o in rows
                if o != s and re.search(rf"(?<![\w-]){re.escape(ident[o])}(?!\w)", text)
            },
            waves(s, text),
        )
        for s, (_, text) in rows.items()
    }


def depends(rows: PlanTable) -> dict[str, set[str]]:
    """{plan stem: every plan it waits for}, directly or through others.

    A cell opening with `all` waits for every plan of the waves it names
    (`all of wave 1`), else of every earlier wave — never its own wave's, which run
    beside it.
    """
    direct = {
        s: plans | {o for o in rows if o != s and wave_no(rows[o][0]) in waves}
        for s, (plans, waves) in edges(rows).items()
    }
    reach: dict[str, set[str]] = {}
    for s in rows:
        stack, seen = list(direct[s]), set[str]()
        while stack:
            if (o := stack.pop()) not in seen:
                seen.add(o)
                stack.extend(direct[o])
        reach[s] = seen
    return reach


def overlaps(plans: dict[str, str], index: str, file_re: re.Pattern[str]) -> int:
    """Print the files two plans of one wave both change; the exit status.

    Neither plan waits for the other: their lanes run in parallel worktrees, and each
    edits the file without the other's change until the integrator merges them.
    """
    rows = plan_table(index)
    if not rows:
        print(f"no plan-set table with Plan and Wave columns in {index}")
        return 2
    reach = depends(rows)
    owners: dict[tuple[str, str], list[str]] = {}
    unlisted: list[str] = []
    row: dict[str, str] = {}
    for name, text in plans.items():
        stem = name.removesuffix(".md")
        # the Plan column holds the stem or the plan id (`p1-02`), as the other docs
        # name a plan
        m = PLAN_ID.match(stem)
        key = stem if stem in rows else m.group(0) if m and m.group(0) in rows else None
        if key is None:
            unlisted.append(name)
            continue
        row[stem] = key
        m = SECTION_RE.search(text)
        for f in promised(m.group(1), file_re) if m else ():
            owners.setdefault((rows[key][0], f), []).append(stem)
    shared: list[str] = []
    for (wave, f), stems in sorted(owners.items()):
        both = sorted(
            {
                s
                for a in stems
                for b in stems
                if a != b
                and row[b] not in reach[row[a]]
                and row[a] not in reach[row[b]]
                for s in (a, b)
            }
        )
        if both:
            shared.append(f)
            print(f"wave {wave:<4} {f}  {', '.join(both)}")
    print(
        f"{len(shared)} files changed by two or more plans of one wave that run at once"
    )
    if unlisted:
        print(f"not in the index's plan set: {', '.join(unlisted)}")
    return 1 if shared or unlisted else 0


def file_pattern(ext: str) -> re.Pattern[str]:
    """A backticked file of --ext's comma-separated extensions, as a regex."""
    exts = "|".join(re.escape(e.strip()) for e in ext.split(",") if e.strip())
    # a path with one of the extensions, a build file with none, or a dotfile
    # (`.gitignore`)
    return re.compile(
        rf"`((?:[A-Za-z0-9_./-]*/)?(?:{NAMED}|\.[A-Za-z0-9_][A-Za-z0-9_.-]*)"
        rf"|[A-Za-z0-9_./-]+\.(?:{exts}))`"
    )


def unimplemented(
    plans: dict[str, str], file_re: re.Pattern[str], *, show: bool
) -> int:
    """Print each plan's promised files that no task creates; the exit status.

    With show, list them too.
    """
    # A bare name counts only in a plan whose own table resolves it to this path.
    lists = {
        name: set(promised(m.group(1), file_re))
        if (m := SECTION_RE.search(text))
        else set[str]()
        for name, text in plans.items()
    }

    def elsewhere(path: str, owner: str) -> bool:
        return any(
            mentions(text, path, bare=path in lists[name]) > 1
            for name, text in plans.items()
            if name != owner
        )

    print(f"{'plan':<40} {'tasks':>5} {'promised':>8} {'UNIMPL':>7}")
    print("-" * 66)
    total = 0
    detail: dict[str, list[str]] = {}
    empty: list[str] = []
    for name, text in plans.items():
        tasks = len(re.findall(r"^#{2,3} Task ", text, re.MULTILINE))
        m = SECTION_RE.search(text)
        if not m:
            print(
                f"{name:<40} {tasks:>5} {'—':>8} {'—':>7}   (no File structure section)"
            )
            continue
        files = promised(m.group(1), file_re)
        bad = [
            x
            for x in files
            if mentions(text, x, bare=True) <= 1 and not elsewhere(x, name)
        ]
        detail[name] = bad
        total += len(bad)
        if not files:
            empty.append(name)
        print(
            f"{name:<40} {tasks:>5} {len(files):>8} {len(bad):>7}"
            f"{'   <-- half-scoped' if bad else ''}"
            f"{'' if files else '   <-- lists no file'}"
        )

    if not detail:
        print(f"\n0 of {len(plans)} plans have a File structure section")
        return 2
    print(f"\n{total} promised files that no task in any plan creates")
    if empty:
        print(f"{len(empty)} File structure sections list no file: {', '.join(empty)}")
    if show:
        print_detail(detail)
    return 1 if total or empty else 0


def print_detail(detail: dict[str, list[str]]) -> None:
    """Print, under each plan's name, its promised files that no task creates."""
    for name, bad in detail.items():
        if bad:
            print(f"\n## {name}  ({len(bad)})")
            for x in bad:
                print(f"   {x}")


class Args(argparse.Namespace):
    """The command line, as main() parses it."""

    plans_dir: str = ""
    glob: str = "*.md"
    ext: str = DEFAULT_EXT
    # --list
    show: bool = False
    waves: str | None = None
    asks: list[str] | None = None
    diff: str | None = None
    repo: str = "."


def main() -> int:
    """Run the check the arguments pick; its exit status."""
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    _ = ap.add_argument("plans_dir")
    _ = ap.add_argument("--glob", default="*.md")
    _ = ap.add_argument("--ext", default=DEFAULT_EXT)
    _ = ap.add_argument("--list", action="store_true", dest="show")
    _ = ap.add_argument("--waves", metavar="PLAN_INDEX")
    _ = ap.add_argument("--asks", nargs="+", metavar="INDEX")
    _ = ap.add_argument("--diff", metavar="RANGE", type=rev_range)
    _ = ap.add_argument("--repo", default=".")
    args = ap.parse_args(namespace=Args())
    file_re = file_pattern(args.ext)

    plans = {
        f.name: f.read_text(errors="replace")
        for f in sorted(pathlib.Path(args.plans_dir).glob(args.glob))
        if not re.match(r"(p\d+-)?00-", f.name)
    }
    if not plans:
        print(f"no plans matched {args.glob} in {args.plans_dir}")
        return 2
    if args.waves:
        return overlaps(plans, args.waves, file_re)
    if args.asks:
        return unasked(plans, args.asks, file_re)
    if args.diff:
        return unplanned(plans, args.diff, args.repo)
    return unimplemented(plans, file_re, show=args.show)


if __name__ == "__main__":
    sys.exit(main())
