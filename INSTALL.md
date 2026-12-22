# decision-spec-plan — install

**From the marketplace** (the README's two commands),

    /plugin marketplace add Wintersta7e/decision-spec-plan
    /plugin install decision-spec-plan@decision-spec-plan

the plugin installs as `decision-spec-plan@decision-spec-plan`; skip to the settings below (agent
teams, auto-compact window, headless). Install one copy only: a marketplace copy beside a skills-directory copy loads
the plugin and its hooks twice. The rest of this section is the manual install from a clone.

`skills/decision-spec-plan/` is a Claude Code plugin that lives in the skills directory: the skill,
its two agents (`decision-spec-plan:dsp-deep`, `decision-spec-plan:dsp-mechanical`) and its hooks
(`hooks/hooks.json`) load together, as `decision-spec-plan@skills-dir`, in every session started
after it is in place:

    git archive HEAD skills/decision-spec-plan | tar -x --strip-components=1 -C ~/.claude/skills

`claude plugin list` then shows it under "Skills-directory plugins". Hooks load when a session
starts: a session already running keeps the hooks it started with. Without the hooks the route's
state hook (`route_state.py --hook`) and push guard (`push_guard.py`) stay off, and SKILL.md's claims
about them are false. Both act only for a session that ran `route_state.py --activate`; any other
session pays ~0.02 s per call. Turn it off with `claude plugin disable decision-spec-plan@skills-dir`.

`--activate` also writes a `pre-push` hook into the repository's `.git/hooks`; the push checks run
there, on the exact refs git sends. A pre-push hook the repository already had is renamed
`pre-push.dsp-orig` and runs after it. Nothing is written where `core.hooksPath` is set (husky and
the like): the Bash hook then checks each push command alone. The hook acts only in a Claude Code
shell while a route is active in the repository, so a push from your terminal passes and a
`!git push` typed in the session does not (prefix it with `DSP_SKIP_PUSH_GUARD=1`). To remove it,
delete `.git/hooks/pre-push` and rename `pre-push.dsp-orig` back.

`route_state.py --gate-only` installs the same hook with only the push gate on, no route (README,
Just the gate); `--gate-only --off` turns it off.

**Allow lines**: `--activate` prints one allow rule per script of the skill, only the ones your
settings lack (`~/.claude/settings.json`, the project's `.claude/settings.json` or
`.claude/settings.local.json`); add them under `permissions.allow`. Auto mode does not apply a
broad `python3` allow to an interpreter call, so each script needs its own. For the
skills-directory install they read as below, where `<home>` is your absolute home directory: the
print uses the absolute path, and a rule written with `~` is matched as text, so it would not
cover that command. A marketplace install prints its own path.

    Bash(python3 <home>/.claude/skills/decision-spec-plan/scripts/apply_markers.py *)
    Bash(python3 <home>/.claude/skills/decision-spec-plan/scripts/criteria_check.py *)
    Bash(python3 <home>/.claude/skills/decision-spec-plan/scripts/decision_check.py *)
    Bash(python3 <home>/.claude/skills/decision-spec-plan/scripts/dsp_monitor.py *)
    Bash(python3 <home>/.claude/skills/decision-spec-plan/scripts/gate.py *)
    Bash(python3 <home>/.claude/skills/decision-spec-plan/scripts/plan_lint.py *)
    Bash(python3 <home>/.claude/skills/decision-spec-plan/scripts/push_guard.py *)
    Bash(python3 <home>/.claude/skills/decision-spec-plan/scripts/route_state.py *)
    Bash(python3 <home>/.claude/skills/decision-spec-plan/scripts/scope_check.py *)
    Bash(python3 <home>/.claude/skills/decision-spec-plan/scripts/test_check.py *)
    Bash(python3 <home>/.claude/skills/decision-spec-plan/scripts/usage_report.py *)

**Upgrading**: the copy overwrites `agents/dsp-*.md`, so save each file's `tools:` line first if you
edited it, and put it back after. A file this package no longer ships stays behind: compare
`ls -R ~/.claude/skills/decision-spec-plan` with the package. Then run the hook suite (last
paragraph).

**From an install before the plugin** (hooks merged into `~/.claude/settings.json`, agents in
`~/.claude/agents/`), once, after copying: the old hook entries would run every hook twice, and the
old agents would stay dispatchable under their bare names. Remove the settings entries — back the
file up first:

    cp ~/.claude/settings.json ~/.claude/settings.json.bak
    jq '.hooks |= (with_entries(.value |= (map(.hooks |= map(select(.command | test("skills/decision-spec-plan/scripts") | not))) | map(select(.hooks | length > 0)))) | with_entries(select(.value | length > 0)))' ~/.claude/settings.json.bak > ~/.claude/settings.json

and delete `~/.claude/agents/dsp-deep.md`, `~/.claude/agents/dsp-mechanical.md` and
`~/.claude/skills/decision-spec-plan-workspace/`.

Agent teams are required: set `CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS=1` under `env` in
`~/.claude/settings.json`.

Monitor tracking is optional: set `DSP_MONITOR=1` under `env` to record routed sessions' events
(README, Monitor tracking).

The route-end upkeep line is on by default: set `DSP_UPKEEP=0` under `env` to stop `--end`
printing the one line that names the project-upkeep skill (below).

Set an auto-compact window of about 300000 for the lead's model, e.g.
`"modelSettings": {"claude-opus-5-6": {"autoCompactWindow": 300000}}` (or
`CLAUDE_CODE_AUTO_COMPACT_WINDOW`). The key is the exact model ID and a new model does not inherit
it, so add an entry for each model you lead with, `claude-opus-5-5` included. Without it Claude Code
compacts near 400k on most 1M models where that default has rolled out (2.1.334); before it, leads
grew to ~965k context, where every turn costs ~0.1M (SKILL.md, The route runs unattended).
`dsp-deep` runs on the lead's model.

Headless (`claude -p`): set `CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS=0`. Otherwise background agents
are stopped 10 minutes after the lead's last turn, and the lead ends its turn to wait for them.
A headless run has no user to answer the budget hold, so the hold lets dispatches through: cap the
spend with `claude -p --max-budget-usd <USD>` (it counts subagents; past the cap no new agent
starts and running background agents are stopped — a client-side estimate, and it can overshoot).

The monitor (README, Monitor) is one page that shows every route on this machine. It starts only
by hand: `dsp-monitor` prints the page's URL, Ctrl-C stops it, and `dsp-monitor --help` lists its
options. The command finds the enabled plugin through `claude plugin list --json` at every call, so
it follows an upgrade or a move between the two installs. Put this in your shell's rc file
(`~/.bashrc`, `~/.zshrc`): an alias works only from the line after the one that defines it and
never in a script, where you call `dsp_monitor` instead.

    dsp_monitor() {
        root=$(claude plugin list --json | python3 -c 'import json, sys; ps = [p["installPath"] for p in json.load(sys.stdin) if p["id"].startswith("decision-spec-plan@") and p["enabled"]]; print(ps[0] if ps else "")')
        if [ -z "$root" ]; then
            echo "dsp-monitor: no enabled decision-spec-plan plugin in claude plugin list" >&2
            return 1
        fi
        python3 "$root/scripts/dsp_monitor.py" "$@"
    }
    alias dsp-monitor=dsp_monitor

PowerShell, in your `$PROFILE` (native Windows is untested, README, Requirements):

    function dsp-monitor {
        $root = claude plugin list --json | python3 -c 'import json, sys; ps = [p[''installPath''] for p in json.load(sys.stdin) if p[''id''].startswith(''decision-spec-plan@'') and p[''enabled'']]; print(ps[0] if ps else str())'
        if (-not $root) {
            [Console]::Error.WriteLine("dsp-monitor: no enabled decision-spec-plan plugin in claude plugin list")
            $global:LASTEXITCODE = 1
            return
        }
        python3 "$root/scripts/dsp_monitor.py" @args
    }

Requires Python 3.11+, bash and git (jq only for the one-time migration above). `dsp-deep`'s memory cap uses `systemd-run --user`; without it
the agent falls back to `timeout` + `setsid`.

`agents/dsp-*.md` list no MCP tools — add any you want the route's agents to have (a documentation
server, say) to their `tools:` line.

Before editing the skill, and after: `python3 -m pytest ~/.claude/skills/decision-spec-plan/tests`
(it tests the copy it sits in; throwaway repos only; fails if SKILL.md grows past 19,300 characters:
every turn re-sends it. A compaction re-attached it whole in all 78 cases measured on
2.1.337–2.1.356; should it end truncated, the SessionStart hook says to re-read it). The suite needs
`pytest` and `typing-extensions`, which the plugin itself never imports:
`pip install pytest typing-extensions`.

## project-upkeep

The second plugin, `skills/project-upkeep/`, keeps a project's CLAUDE.md, AGENTS.md and project
skills current ([its README](skills/project-upkeep/README.md)). From the same marketplace:

    /plugin install project-upkeep@decision-spec-plan

or by hand from a clone, as `project-upkeep@skills-dir`:

    git archive HEAD skills/project-upkeep | tar -x --strip-components=1 -C ~/.claude/skills

Install one copy only, as for the first plugin. Its README lists the allow rules its scripts need.
