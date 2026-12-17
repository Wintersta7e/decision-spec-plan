# project-upkeep

A Claude Code skill that keeps a project's `CLAUDE.md`, `AGENTS.md` and project skills true to its code: it
replaces stale paths and state lines without losing a rule, and proposes project skills for procedures the project
repeats. Two standard-library scripts do the checking — `upkeep_check.py` finds the tokens of the instruction files
that died and fails a rewrite that lost an identifier or a rule; `upkeep_evidence.py` finds repeated procedures in
this project's own sessions. The model does the editing, under the rules in `SKILL.md`.

## When it runs

- A decision-spec-plan route ends: its `--end` prints one `upkeep:` line naming this skill. `DSP_UPKEEP=0` under
  `env` in a settings file turns that line off; the skill itself has no switch beyond disabling or uninstalling the
  plugin.
- Your session-end routine calls it (below).
- You ask to update the project's `CLAUDE.md`, `AGENTS.md` or project skills.
- You correct a project rule: the corrected rule becomes a line in your own words.

Only the asked run edits freely, and only it creates a skill, on your consent. The other three apply safe edits
(a stale path renamed, a state line refreshed, a line you dictated) and print their skill proposals.

## What it writes

Inside the repository only:

- the instruction files `CLAUDE.md`, `.claude/CLAUDE.md`, `AGENTS.md` and `CLAUDE.local.md`;
- `.claude/rules/**/*.md`;
- a nested `CLAUDE.md` or `AGENTS.md`, as the destination of a moved line;
- existing project skills under `.claude/skills/` and, on your consent, a new one;
- `.claude/project-upkeep.ignore`, only on your own words.

Outside the repository, only its store `~/.claude/project-upkeep/<project-key>/`.

It never stages or commits, a tracked CLAUDE.md included, and never edits `.gitignore` or `.git/info/exclude`.

## Session end

Paste this line into your own session-end routine:

> Before writing the handoff, run the project-upkeep skill on this repository and carry the skill proposals it prints into the handoff.

## What it reads

The instruction files and project skills above, and git's read verbs. For proposals, this project's lead transcripts
— `~/.claude/projects/<slug>/*.jsonl` of each of its worktrees, never `subagents/` — and in them only the commands
of Bash `tool_use` calls, reduced to program and subcommand signatures. Nothing else is kept or printed. Neither
script runs a command a document names.

## Stores

Under `~/.claude/project-upkeep/<project-key>/`, outside every worktree:

- `declined.json` — the proposals you declined. Delete an entry, or the file, to be asked about it again.
- `snapshots/` — a copy of each file or skill directory before it is rewritten, the newest 10 per file.

## Allow rules

So the scripts run without a prompt, add one rule per script to `permissions.allow` in your settings, with `<home>`
written out as your home directory:

```
Bash(python3 <home>/.claude/skills/project-upkeep/scripts/upkeep_check.py *)
Bash(python3 <home>/.claude/skills/project-upkeep/scripts/upkeep_evidence.py *)
```

## Limits

A skill directory that is untracked and was never snapshotted by this plugin passes as "new" when a dropped line
names it as its `moved` destination: the loss check cannot tell it from a skill created this run.
