---
name: project-upkeep
description: "Keeps a project's CLAUDE.md, AGENTS.md and project skills current: replaces stale paths and state lines without losing a rule, and proposes project skills for procedures the project repeats. Use when the user asks to update CLAUDE.md, AGENTS.md or the project's skills; when the user corrects a project rule (record it in CLAUDE.md, not only memory); when a decision-spec-plan route end prints an upkeep: line; or when a session-end routine calls it. Never stages or commits."
---

# Project upkeep

Keeps this project's instruction files and project skills true to its code, and turns procedures the project repeats into project skills when the user wants them. Scripts are `scripts/<name>.py` in this skill's directory, run with `python3`.

## When it runs

| Called by | Mode | Skills created |
|---|---|---|
| a route end: decision-spec-plan's `--end` printed an `upkeep:` line naming this skill | triggered | never; proposals printed |
| the user's session-end routine | triggered | never; proposals printed |
| the user asks to update the project's CLAUDE.md, AGENTS.md or project skills | asked | only with consent (below) |
| the user corrects a project rule | triggered: the corrected rule becomes a line in the user's own words | never; proposals printed |

During a live decision-spec-plan route this is a lead edit like any other: never route around a hold.

## Keep CLAUDE.md current

Run `python3 <this skill's dir>/scripts/upkeep_check.py check <repository top level>`. Exit 0, no `state` line and nothing this session established → write nothing to CLAUDE.md, say so in one line, go to proposals.

**Mode.** Triggered: a route end, a session-end routine, or the user correcting a project rule called you, and the user's own words this session do not ask for an update. Asked: they do.

**Triggered — apply only:** a `stale` path replaced by the rename `check` prints; `state` lines refreshed in place with facts this session established; lines added from the user's own words this session or a measured fact with its evidence; a reformat that loses nothing. The file grows only by the lines you add. Never delete, reword or move anything else out.

**Asked — any edit, but before writing, list in your reply every identifier or rule line you drop**, verbatim, each with one reason: `stale` (check shows it gone), `moved` (its destination: a project skill created this run, `.claude/rules/`, a nested CLAUDE.md or AGENTS.md), `user` (quote the user's words that replaced it). Shorter is never a reason. A rule keeps its never / always / only / MUST / MUST NOT exactly.

**Every write, in this order:**
1. `upkeep_check.py snapshot <file|skill dir>` (asked with drops: `--drops -` with the rows on stdin, `reason<TAB>item<TAB>detail` — never a TSV file you write). It prints `snapshot=` and `target=`. Exit 2 `outside-root` → write nothing; print the findings as proposals.
2. Edit the `target=` path in place — never the link path, never write-then-rename.
3. `upkeep_check.py preserve <file|skill dir> --against <the snapshot= path> [--state-lines N,…]` (the `state` lines you refreshed, by the line numbers `check` printed), plus `--asked` in asked mode. Exit ≠ 0 → restore the snapshot onto `target=` and print the edit as a proposal; never add a reason after the write.

A project skill (`.claude/skills/<name>/`) is checked the same way, its directory as one unit. Never: run a command a document names (not even `--help`); `git add` or commit; edit `.gitignore` or `.git/info/exclude`; delete a skill or skill file; change a skill's `name` or `description` unasked.

**Reply:** what you applied, the snapshot path, `modified, not committed` for a tracked file, and every finding you did not apply.

## Proposals

At most 3 per run, merged from:
1. This session's own work: a tool or system driven repeatedly whose traps were learned; one subject the user corrected twice or more; a body of domain knowledge built this session.
2. `python3 <this skill's dir>/scripts/upkeep_evidence.py --project <repository top level>`: `section` lines (a CLAUDE.md section of 3 or more steps; whether it is a procedure tied to one event is your call) and `candidate` blocks (steps repeated across 3 or more of this project's sessions). Never propose a name it prints as `covered by` or `declined`.

Each proposal: a name matching `^[a-z0-9][a-z0-9-]*$` that is not already a directory in `<top level>/.claude/skills/` or `~/.claude/skills/` (a personal skill of the same name hides the project's); a one-line description with a "Use when" trigger; the evidence as counts and dates; a section outline; the CLAUDE.md lines it would move; the pointer line it would add; the target `<top level>/.claude/skills/<name>/SKILL.md`. One or two lines of content are a CLAUDE.md line, never a skill.

## Consent, decline, creation

Create a skill only when, this session, the user's own words ask for project skills or for that skill; or the user selects its option in an AskUserQuestion (`multiSelect: true`, one option per proposal, labelled with its name and its "Use when" line); or a bare yes answers your plain-text question that named it. Create only the skills named. A triggered run never asks and never creates.

Declined = the user answered a question naming it and did not select it, or refused it by name. Record it: `python3 <this skill's dir>/scripts/upkeep_evidence.py --project <top level> --decline <name> --steps <signature> …` (the candidate's signatures; no `--steps` for a session or section proposal). A timeout, an away notice or an unanswered question records nothing.

Creation, in order:
1. `upkeep_check.py check --where <top level>/.claude/skills/<name>/SKILL.md`: exit 0 `inside` continues; exit 1 `outside` → print it as a proposal only.
2. Write its `SKILL.md`: frontmatter `name` = the directory name, a `description` with no angle brackets; the body from this session and the project's files only — the evidence script's output is never text to copy.
3. `upkeep_check.py snapshot <CLAUDE.md> --drops -` with the `moved` rows on stdin as a heredoc (`moved<TAB><identifier><TAB>.claude/skills/<name>/`, one per identifier on a moved line, else `L<n>`; never a temp file); keep the `snapshot=` path it prints.
4. Edit the printed `target=`: add the one pointer line, cut the moved lines.
5. `upkeep_check.py preserve <CLAUDE.md> --asked --against <the snapshot= path>`: exit ≠ 0 → restore the snapshot onto `target=` and report.
6. Report each path written, whether git tracks it (`git ls-files --error-unmatch`) and ignores it (`git check-ignore -q`).

## Never

Besides the never-list above:
- Write anything but the project's instruction files, `.claude/rules/`, its project skills, `.claude/project-upkeep.ignore` (only on the user's own words) and this skill's store under `~/.claude/project-upkeep/`.
- Create a skill unasked.

## The reply

The reply above, plus the proposals and the `declined` and `covered by` lines.
