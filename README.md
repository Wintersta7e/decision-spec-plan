<div align="center">

# decision-spec-plan

**Claude Code says "all tests pass" and pushes. This makes it prove it first.**

[![CI](https://github.com/Wintersta7e/decision-spec-plan/actions/workflows/ci.yml/badge.svg)](https://github.com/Wintersta7e/decision-spec-plan/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Claude Code plugin](https://img.shields.io/badge/Claude%20Code-plugin-d97757.svg)](#install)
[![Python 3](https://img.shields.io/badge/python-3.11%2B%20%C2%B7%20stdlib%20only-3776ab.svg?logo=python&logoColor=white)](skills/decision-spec-plan/scripts)
[![Platform](https://img.shields.io/badge/platform-Linux%20%C2%B7%20WSL2-lightgrey.svg)](#requirements)

[Just the gate](#just-the-gate) · [What it checks](#what-it-checks) · [Is it worth it](#is-it-worth-it) · [How a route runs](#how-a-route-runs) · [Hooks](#hooks) · [Monitor](#monitor) · [Cost](#cost) · [Install](#install) · [Development](#development)

</div>

---

You ask Claude Code for a fix. It reports "all tests pass", commits and pushes, and CI goes red:
it ran a subset of the tests, or ran them on a tree with changes it never committed, or a pipe
swallowed the failing exit status. Its word was all you had to go on.

With this plugin, a push Claude Code runs goes out only when a log written by the gate runner shows
that exact commit passing your full test command on a clean tree. A push from your own terminal is
never touched.

<p align="center">
  <img src="docs/demo.svg" width="803" alt="A push from Claude Code is blocked because no gate log names the commit; the gate runner runs the tests and writes the log; the same push then goes out.">
</p>

Install, inside Claude Code:

```text
/plugin marketplace add Wintersta7e/decision-spec-plan
/plugin install decision-spec-plan@decision-spec-plan
```

Then turn on [just the gate](#just-the-gate) in a repository, or hand Claude a task with **"dsp"**
to run the whole [route](#how-a-route-runs) and every check below.

## Just the gate

The push gate works on its own, without the route and its other checks. In the repository, from a
terminal:

```bash
DSP=$(ls -d ~/.claude/plugins/cache/decision-spec-plan/decision-spec-plan/*/scripts | sort -V | tail -1)
python3 "$DSP/route_state.py" --gate-only
```

(From a [manual install](INSTALL.md) the scripts are in `~/.claude/skills/decision-spec-plan/scripts`.)
That writes a marker into the repository's git directory and installs git's pre-push hook. From
then on:

- A push Claude Code runs is held until `gate.py` has run the full test command on that commit,
  committed, on a clean tree. The held push's message tells Claude how to run it.
- A push from your terminal passes.
- A gate log written by hand rather than by `gate.py` is refused.
- Claude turning the gate off, or editing its marker or its entry under `~/.claude/dsp-routes/`,
  waits for your approval; a subagent's attempt is refused.
- A bypass (`DSP_SKIP_PUSH_GUARD=1`) needs your approval, and a subagent's is refused.
- A push the guard cannot read (`sudo`, `ssh`, `git --git-dir=…`, a `cd "$(…)"` first) is held in
  every repository on the account while any gate is on, as during a route. Push as plain
  `git push <remote> <ref>`.

The logs live under `.git/dsp-gate/lanes/`, where no commit picks them up. Where `core.hooksPath` is
set (husky and the like) nothing is written there: the command prints how to add the hook to that
directory, and until then the Bash hook checks each push command itself.
`python3 "$DSP/route_state.py" --gate-only --off` turns it off; the pre-push hook stays and passes
every push while no gate or route is on.

## What it checks

Agents report "tests pass" and "done". This plugin makes those claims checkable, from git and files
rather than from the agent's word:

- **No push without a passing gate.** Git's pre-push hook holds any commit that has no gate log
  showing that exact commit, on a clean tree, passing the full gate. `gate.py` runs the gate and
  writes that log itself, so it cannot lose its exit status to a pipe or be edited green. Four
  exceptions: a check you ruled skipped; a branch you ruled `ungated`, whose gate is the remote's
  CI — which has not run when the push leaves; a rebase whose every patch is identical to a gated
  commit's, which passes the gate (that tree was never gated) but never a review; and a push over
  http(s) to a near host (loopback, or the Windows host from WSL), which still needs its review.
  The first three are named in the ask before the push; the guard prints a line for the fourth.
  `ungated` never covers the main or default branch, tags or deletes.
- **No green gate bought by deleting tests.** `test_check.py` lists the acceptance tests a lane
  deleted, skipped, weakened or edited after they were written.
- **No spend past what you agreed.** A wave of agents waits until its budget is recorded and you
  have answered — a figure at or under the ceiling of your budget grant needs no answer; past the
  ceiling of your budget grant, else past 125% of the budget, it asks again.
- **No outward action without you.** Merges, releases and other writes to the hosted repository are
  asked for each time unless your own words granted that verb and target for the route, and agents
  may not run them; a local command the check cannot read just runs — a Python body that builds its
  command in a variable runs too (`references/gates.md` has the limits) — and pushes are held by the
  pre-push hook.
- **No review verdict on files nobody read.** A review records the commit range it covers, and
  `decision_check.py` wants a Coverage row for every file that range changed. While that check
  fails, review comments and notes are held, whether they go through `gh`, `glab` or an MCP note
  tool.
- **Stage checkers** for the documents in between: every decision's sources, every acceptance
  criterion mapped to a task and a test file, every planned file traced to something you asked for.

What each check proves, and what it does not, is in
[`references/gates.md`](skills/decision-spec-plan/references/gates.md).

The checks come with a reference workflow, the **route**, that uses all of them. Hand Claude a bug,
a bug hunt, an investigation, a feature, a review or a whole phase, and say
**"dsp"** ("use dsp", "dsp this"). The session becomes the **lead** (the route's other terms:
[`references/glossary.md`](skills/decision-spec-plan/references/glossary.md)). It frames the work, verifies
every code claim before ruling on it, dispatches agents and arbitrates where their work meets. It
does not write the decisions, specs or plans itself.

> **Why it is built this way:** about 40 agents partitioned by spec section left **105**
> cross-section contradictions. About 10 agents partitioned by decision, with an arbiter settling
> the seams, left **1**. That is two phases of one project with different agent counts, an
> observation rather than a controlled comparison (`failure-modes.md` F1).

The unit of work changes with the stage, so no two agents ever own the same question:

```mermaid
flowchart LR
    D["Decisions<br/><i>one agent per decision</i>"] --> S["Spec<br/><i>one author per file</i>"]
    S --> R["Reconciliation<br/><i>one per seam</i>"]
    R --> P["Plans<br/><i>one per lane</i>"]
    P --> E["Execution<br/><i>one per task group</i>"]
```

## Is it worth it

Not for a small, clear task, if cost is what you measure. On one rung-S build, run once each in the
same container, plain Claude Code cost **0.36×** the route ($7.29 against $20.32) in **0.26×** the
time (19 against 72 minutes), and both passed the project's gate. Against 15 hidden acceptance
scenarios the route's branch had **4** defects and plain Claude's **7**: plain Claude merged two
people who share a name, and treated a different note or local date at the same minute as a
duplicate. A second route build of the same task cost $18.05 in 68 minutes and had **5** defects.
An earlier pair, with an older version of the plugin, found the same name merge at 0.65× the cost.
That is one task, two route runs and one plain run, an observation rather than a benchmark
(`costs.md`, `failure-modes.md` F85).

Use plain Claude for one obvious fix. Use the route when there are open design decisions, when
several agents will build in parallel, or when you want every push and every merged lane checked.

## How a route runs

```mermaid
flowchart TD
    T(["Task + 'dsp'"]) --> RG{"Rung<br/>S · M · L"}
    RG -->|"announce headcount,<br/>models, cost"| GO{{"M / L: your go-ahead"}}
    GO --> H["Harvest<br/>code, docs, prior decisions"]
    H --> F["Frame<br/>decision index + fences"]
    F --> DA["Decision agents<br/>one ruling each"]
    DA --> RV["Framing + seam review<br/>second model if available"]
    RV --> AR["Arbiter<br/>settles conflicts"]
    AR --> Q{{"Ask you the few<br/>calls that matter"}}
    Q --> SP["Spec authors → reconcilers"]
    SP --> PL["Plan authors<br/>one plan per lane"]
    PL --> EX["Waves of task groups<br/>on lane worktrees"]
    EX --> G{"Gated merge<br/>tests · scope · criteria"}
    G -->|fail| EX
    G -->|pass| SN["L: seven-reviewer panel<br/>before the last push"]
    SN --> DONE([Done])

    classDef ask fill:#fff4e5,stroke:#d97757,color:#000
    class GO,Q ask
```

<sub>The full route, as run at rung L. Shaded steps wait for you. At rung S the lead writes the
decisions, spec and plan itself, and one second-model review replaces the agents, reviews and
arbiter.</sub>

| Rung | When | Shape |
|---|---|---|
| **S** | 1–3 open decisions, and any PR review | The lead writes one decision document, one spec and one plan; fresh agents execute; one second-model review |
| **M** | 4–7 decisions, or fewer needing several plans | Harvest inline or by one agent, 2–4 spec authors, reconciliation |
| **L** | 8+ decisions, several subsystems | The full route, including the seven-reviewer panel |

One rung-S route from a real run, from the task to the gated branch, is walked through in
[`references/worked-example.md`](skills/decision-spec-plan/references/worked-example.md).

Questions reach you in one batch, at most four at a time. The recommended option comes first, and
every option states its consequence.

## Hooks

While the plugin is enabled, its hooks load in **every** session but act only in a session that ran
`route_state.py --activate`. Any other session pays about 0.02 s per tool call. Each of the eight
recording-only hooks costs one `sh` and no Python while tracking is off.

```mermaid
sequenceDiagram
    autonumber
    participant L as Lead session
    participant RS as route_state.py
    participant PG as push_guard.py
    participant U as You

    L->>RS: --activate (route registered)
    Note over RS,PG: hooks are now armed for this session
    L->>RS: each tool call (PostToolUse)
    RS-->>L: route state changes, budget recorded
    L->>PG: git push (PreToolUse:Bash)
    alt no full gate passed this commit
        PG-->>L: hold, names the missing gate
    else gate passed
        PG-->>L: allow
    end
    L->>RS: merge / release / close
    RS->>U: ask before the outward action
```

| Hook | Event | Holds or reports |
|---|---|---|
| `push_guard.py --pre-push` | git's `pre-push`: per repository by `--activate`, or in your user-level hooks directory by `--install-pre-push` | A push of any commit that no full gate passed (an identical-patch rebase of a gated one passes; a branch you ruled ungated needs none, nor does a push over http(s) to a near host, which still needs its review), read from the exact refs git sends |
| `push_guard.py` | PreToolUse:Bash | A push that is not a command of its own (beside another command, in a script, a fed shell or an alias) or that would skip or change the git hook's ground (`--no-verify`, a cleared environment, `HOME=`, `GIT_*`, `config`); a push run as another user, host or container; a bypass (`DSP_SKIP_*`), which you approve and agents may not use; every push of a commit no full gate passed, where git runs no hook of this plugin |
| `route_state.py --hook` | PreToolUse (including an MCP `create_note` tool), PostToolUse, UserPromptSubmit, SessionStart, Stop, PreCompact, SubagentStop, TeammateIdle | Route state and the recorded budget; a wave's dispatch held once its spend passes the ceiling of your budget grant, else 125% of the budget; a wave's dispatch and the lead's turn end held until each of your messages has a line in the route's ask list, which a compaction keeps; the lead's turn sent back once when a command it hands you would fail when pasted; outward actions held for your answer unless your own words granted them, a command it cannot read let through; a review dispatch that would open a 4th pre-push review round of one cycle held with one ask to you; a review comment held while its Coverage fails; hand-written gate logs refused; an agent stopping while its own background jobs still run; a gate ruling or review waiver an agent runs refused; a message to a review seat past 150k context refused |
| `route_state.py --hook` (recording) | PreToolUse:AskUserQuestion, SubagentStart, PostToolUseFailure:Agent, PostCompact, Notification, StopFailure, SessionEnd | Nothing: with `DSP_MONITOR=1` they record the session's events for the monitor |

The guards target careless agents, not adversaries:
[`references/gates.md`](skills/decision-spec-plan/references/gates.md) says what each check
establishes, what it does not, and what happens when a hook fails. The stage checkers (`plan_lint.py`,
`scope_check.py`, `criteria_check.py`, `decision_check.py`, `test_check.py`) are not hooks. The lead
runs them at each gate; `test_check.py`, for example, flags acceptance tests that were deleted,
skipped or edited after they were written. Every gate runs through `gate.py`, which writes the log
the push checks read: the commit, whether the tree was clean, the command, its output and its exit
status.

### Monitor tracking (optional, off by default)

The seven recording-only hooks record a routed session's events for the monitor, and only while
tracking is on. Turn it on with one line in your user settings file, `~/.claude/settings.json`
(recommended):

```json
"env": { "DSP_MONITOR": "1" }
```

- Saving `"1"` or `"0"` there switches a running session on or off. Removing the key takes effect
  only after a relaunch.
- The same line in a committed project settings file (`.claude/settings.json`) turns tracking on
  for everyone who clones the repository.
- Off, each of the eight costs one `sh` test (about 0.4–0.6 ms) and no Python. On, a hook waits for
  the event log's lock at most 50 attempts, about 28 ms in the worst case, then drops the event
  rather than wait longer.
- Recording needs a **POSIX hook shell** (Linux, macOS, Windows with Git Bash). Elsewhere the guard
  may print a shell error to the hook's output and records nothing.
- Recorded, one line per hook event of a routed session: the event and its time, the route's run,
  the agent it fires in, a tool's name and call id, a dispatch's name and agent type, a launch's or
  return's agent id, model, duration and token counts, and the agent name or task id a TaskStop
  names. Never stored: a prompt, a task description, a message's recipient or content, any other
  tool input, a tool's output, error text, the working directory, the last assistant message, a
  compaction summary, a transcript path.
- The logs live in `~/.claude/dsp-routes/events/`, one `<session-id>.jsonl` per session.
- Expiry is **opportunistic**: a log untouched for 14 days is removed the next time a subagent
  starts on that machine, so a host that starts none keeps its logs.
- A log stops growing freely at 32 MiB: past it, each agent's tool calls are recorded at most once
  every 60 s, as a heartbeat, and the other events are still recorded.
- Removing `~/.claude/dsp-routes/events/` is an optional, destructive cleanup that deletes the
  recorded history. It does not turn tracking off: save `"0"` for that.

## Monitor

`dsp-monitor` serves one page that shows every route on this machine, live: each route's stage and
lanes, the agents its sessions run, what is waiting on you, its ended runs, and the budget recorded
for it — the label you set, never spend. Agents and waits come from
[Monitor tracking](#monitor-tracking-optional-off-by-default); without it the page shows routes,
stages and lanes. It starts only by hand and prints the page's URL; Ctrl-C stops it. Set the
command up from [INSTALL.md](INSTALL.md) (a shell function and an alias for your rc file).

It serves on the first free port from 47961 to 47970; `--port` moves that range and `--open` also
opens a browser tab. The page has four views: the overview of active routes, a route's detail
(what needs attention, stage strip, budget label, lane board, wave graph, agents, gate logs), a
read-only detail of one run, and the ended routes. The overview's attention band holds active routes
only, one row per route; an idle route shows a count in the idle list and its items on its own page.
The wave graph and lane cards name each plan by its title, the first heading of its plan file. A red
gate log stops counting once a clean green of the same harness ran on a later commit. Times are
24-hour, in your browser's time zone.

| Key | Does |
|---|---|
| `o`, `Esc` | overview |
| `e` | ended routes |
| `1`–`9` | open the nth active route |
| `j`, `k` · `Enter` | move to the next or previous item · open it |
| `r` | refresh now |
| `t` | switch theme: auto, light, dark |
| `?` | show or hide the shortcut sheet |

It writes nothing anywhere: no lock, PID, cache or log file. Its git reads take no lock, so a
session's commits never wait on it. The page requests nothing but its own server: no font, script,
image or other file from anywhere else.

Who can read it:

- It listens on `127.0.0.1` only, and it has no authentication: every local user's process on the
  loopback can connect and read every route's state — home-abbreviated planning-dir and repository
  paths, session and run ids, agent, model, tool, lane, plan and gate-log names, and the budget
  label.
- On WSL2 every distro of the VM shares that loopback, and every Windows process reaches it through
  `localhost:<port>`. WSL's forwarder listens on Windows' loopback only, so another machine on the
  LAN does not reach it.
- It never serves event text beyond names: no task description, working directory, message
  recipient, error, prompt or transcript.
- It answers only a request whose `Host` is `127.0.0.1:<port>` or `localhost:<port>`, so a page on
  another site cannot read it through a rebound DNS name. Another origin's page can send it a
  request but cannot read the answer, and a request changes nothing.

## Cost

> [!WARNING]
> Routes are expensive. These are measured on real routes, in millions of Opus input-equivalent
> tokens (M): 1M is about $4 at API prices (read 2026-10-17). On a subscription they count against
> your usage limits, which routes running at once share.

| Route | Typical |
|---|---|
| Rung S review of a merge request | 1.6–10.8M (median ≈ 2.6–4.2M) |
| Rung S build, with execution | 5.7–6.7M |
| Execution task group | median ≈ 1.0M |
| Lead at rung M or L | 5–35M (one three-phase session reached 66M) |

[`references/costs.md`](skills/decision-spec-plan/references/costs.md) has the full table. The lead
prices every stage from these figures, or from your project's own medians once it has run a route,
and asks before spending at M and L.

## Install

From this repository as a marketplace:

```
/plugin marketplace add Wintersta7e/decision-spec-plan
/plugin install decision-spec-plan@decision-spec-plan
```

Each release bumps the plugin's version and is listed in [`CHANGELOG.md`](CHANGELOG.md). Claude
Code updates an install only when that version changes. To take a release, run
`claude plugin marketplace update decision-spec-plan`, then
`claude plugin update decision-spec-plan@decision-spec-plan`. To have it done for you, turn on
auto-update for the marketplace under `/plugin` → Marketplaces.

Start a new session afterwards, because hooks load at session start. Then add to
`~/.claude/settings.json`:

```json
{
  "env": { "CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS": "1" },
  "modelSettings": { "claude-opus-5-5": { "autoCompactWindow": 300000 } }
}
```

| Setting | Why |
|---|---|
| `CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS=1` | Required: the route dispatches agent teams |
| `autoCompactWindow: 300000` for the lead's model | Without it, leads grew to about 965k context, where each turn costs about 0.1M |
| `CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS=0` | Headless runs (`claude -p`) only: keeps background agents alive while the lead waits |

[`INSTALL.md`](INSTALL.md) covers a manual install into the skills directory, upgrades and the MCP
tool list in the agent files.

### Requirements

- Claude Code with plugin support
- Python 3.11+, `bash` and `git`
- Optional: `systemd-run --user` for the execution agents' memory cap; without it they fall back to
  `timeout` and `setsid`
- Optional: a second model for cross-model review; without one, a Claude agent does the review

Developed and tested on Linux (WSL2). macOS and native Windows are untested.

## Layout

```
skills/decision-spec-plan/
├── SKILL.md              the lead's instructions (kept under 19,300 characters)
├── agents/               dsp-deep (the session's model, high effort) and dsp-mechanical (Sonnet, high effort)
├── references/           briefs, prompts, templates, costs, execution, the failure-mode log
├── scripts/              hooks, stage checkers and the dsp_monitor server (Python, standard library only), with its one HTML page
├── hooks/hooks.json      hook wiring
└── tests/                pytest suite (dev-only packages), run against throwaway repositories
```

[`references/failure-modes.md`](skills/decision-spec-plan/references/failure-modes.md) records each
failure seen in real routes and the rule it produced. When an agent pushes back on a rule, the
evidence for that rule is in this log.

## Development

```
pip install -r requirements-dev.txt   # the pinned tools; the plugin itself needs none
make check                            # make static, make cov, then make installed
make static                           # format, lint, types, architecture, dependencies, dead code, workflows
make cov                              # the suite under branch coverage, failing below its floor
make installed                        # the suite from a temp copy of the plugin folder alone, as installed
python3 -m pytest skills/decision-spec-plan/tests   # the suite alone; tests the copy it sits in
```

The suite builds throwaway repositories and points `HOME` at a temp directory, so it never touches
your projects or your Claude configuration. On every push and pull request CI runs `make static` and
`make installed` on Python 3.12 and `make cov` on 3.11 and 3.12, plus a secret scan and a
dependency-advisory scan.
Releases are cut from the Conventional Commits history, so each one's version and changelog follow
the commits it carries.

## License

[MIT](LICENSE) © 2026 Wintersta7e
