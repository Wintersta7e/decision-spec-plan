<div align="center">

# decision-spec-plan

**A Claude Code plugin that holds Claude's `git push` until a logged test run shows that exact commit passing.**

[![CI](https://github.com/Wintersta7e/decision-spec-plan/actions/workflows/ci.yml/badge.svg)](https://github.com/Wintersta7e/decision-spec-plan/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/Wintersta7e/decision-spec-plan)](https://github.com/Wintersta7e/decision-spec-plan/releases/latest)
[![License](https://img.shields.io/github/license/Wintersta7e/decision-spec-plan)](LICENSE)
[![Last commit](https://img.shields.io/github/last-commit/Wintersta7e/decision-spec-plan)](https://github.com/Wintersta7e/decision-spec-plan/commits/main)
[![Python 3.11+, stdlib only](https://img.shields.io/badge/python-3.11%2B%20%C2%B7%20stdlib%20only-3776ab.svg?logo=python&logoColor=white)](skills/decision-spec-plan/scripts)

[Just the gate](#just-the-gate) · [What it checks](#what-it-checks) · [Is it worth it](#is-it-worth-it) · [How a route runs](#how-a-route-runs) · [Hooks](#hooks) · [Monitor](#monitor) · [Cost](#cost) · [Install](#install) · [Development](#development)

</div>

---

Claude Code can report "all tests pass", push, and still turn CI red. It may have run only some of
the tests, run them on a tree with uncommitted changes, or lost the failing exit status in a pipe.

With this plugin, a push that Claude Code runs goes out only when a log written by the gate runner
shows that exact commit passing your full test command on a clean tree. A push from your own
terminal is never touched.

<p align="center">
  <img src="docs/demo.svg" width="803" alt="A push from Claude Code is blocked because no gate log names the commit; the gate runner runs the tests and writes the log; the same push then goes out.">
</p>

Install, inside Claude Code:

```text
/plugin marketplace add Wintersta7e/decision-spec-plan
/plugin install decision-spec-plan@decision-spec-plan
```

Then either turn on [just the gate](#just-the-gate) in a repository, or give Claude a task with
**"dsp"** to run the whole [route](#how-a-route-runs) with every check below.

## Just the gate

The push gate works without the route. Run this from a terminal, inside the repository:

```bash
DSP=$(ls -d ~/.claude/plugins/cache/decision-spec-plan/decision-spec-plan/*/scripts | sort -V | tail -1)
python3 "$DSP/route_state.py" --gate-only
```

From a [manual install](INSTALL.md), the scripts are in `~/.claude/skills/decision-spec-plan/scripts`.

The command writes a marker into the repository's git directory and installs git's pre-push hook.
After that:

- A push Claude Code runs is held until `gate.py` has run the full test command on that commit, on a
  clean tree. The held push's message tells Claude how to run it.
- A push from your terminal passes.
- A gate log written by hand rather than by `gate.py` is refused.
- If Claude tries to turn the gate off, or to edit its marker or its entry under
  `~/.claude/dsp-routes/`, it waits for your approval. A subagent's attempt is refused.
- A bypass (`DSP_SKIP_PUSH_GUARD=1`) needs your approval. A subagent's is refused.
- A push whose target the guard cannot read (`sudo git push`, `git --git-dir=… push`, a
  `cd "$(…)"` first) is held in every repository on the account while any gate is on, as during a
  route. Push as plain `git push <remote> <ref>`. A command that shows no push runs, even if the
  guard cannot read all of it: git's pre-push hook checks anything it does push.

Gate logs live under `.git/dsp-gate/lanes/`, where no commit picks them up. If `core.hooksPath` is
set (husky and the like), nothing is written there. The command prints how to add the hook to that
directory, and until you do, the Bash hook checks each push command itself.

To turn it off: `python3 "$DSP/route_state.py" --gate-only --off`. The pre-push hook stays, and
passes every push while no gate or route is on.

## What it checks

Each check reads git and files, not the agent's report:

- **No push without a passing gate.** Git's pre-push hook holds a commit unless a gate log shows that
  exact commit passing the full gate on a clean tree. `gate.py` runs the gate and writes the log
  itself, so a pipe cannot hide its exit status and the log cannot be edited green. Four exceptions:
  - a check you ruled skipped;
  - a branch you ruled `ungated`, whose gate is the remote's CI, which has not run when the push
    leaves;
  - a rebase where every patch is identical to a gated commit's. It passes the gate (that tree was
    never gated) but never a review;
  - a push over http(s) to a near host (loopback, or the Windows host from WSL). It still needs its
    review.

  The ask before the push names the first three. The guard prints a line for the fourth. `ungated`
  never covers the main or default branch, tags or deletes.
- **No green gate bought by deleting tests.** `test_check.py` lists the acceptance tests a lane
  deleted, skipped, weakened or edited after they were written.
- **No spend past what you agreed.** A wave of agents waits until its budget is recorded and you
  have answered. A figure at or under the ceiling of your budget grant needs no answer. Past the
  ceiling of your budget grant, else past 125% of the budget, you are asked again.
- **No outward action without you.** Merges, releases and other writes to the hosted repository
  need your answer each time, unless your own words granted that verb and target for the route, or
  you gave a plain yes to the lead's one question naming them. Agents may not run them. Pushes are
  held by the pre-push hook. A local command the check cannot read just runs, and so does a Python
  body that builds its command in a variable (`references/gates.md` has the limits).
- **No review verdict on files nobody read.** A review records the commit range it covers, and
  `decision_check.py` wants a Coverage row for every file in that range. While that check fails,
  review comments and notes are held, whether they go through `gh`, `glab` or an MCP note tool.
- **Stage checkers** for the documents in between: every decision has its sources, every acceptance
  criterion maps to a task and a test file, every planned file traces back to something you asked
  for.

[`references/gates.md`](skills/decision-spec-plan/references/gates.md) says what each check proves
and what it does not.

The **route** is a reference workflow that uses all of these checks. Give Claude a bug, a bug hunt,
an investigation, a feature, a review or a whole phase, and say **"dsp"** ("use dsp", "dsp this").
The session becomes the **lead**. It frames the work, verifies every code claim before ruling on
it, dispatches agents, and settles conflicts where their work meets. It does not write the
decisions, specs or plans itself. Other route terms are in
[`references/glossary.md`](skills/decision-spec-plan/references/glossary.md).

Each stage splits the work differently, so no two agents own the same question:

```mermaid
flowchart TD
    D["Decisions: one agent per decision"] --> S["Spec: one author per file"]
    S --> R["Reconciliation: one per seam"]
    R --> P["Plans: one per lane"]
    P --> E["Execution: one per task group"]
```

> **Why it is built this way:** about 40 agents split by spec section left **105** cross-section
> contradictions. About 10 agents split by decision, with an arbiter settling the seams, left **1**.
> These were two phases of one project with different agent counts, so this is an observation, not
> a controlled comparison (`failure-modes.md` F1).

## Is it worth it

Not for a small, clear task, if cost is what you measure. One rung-S build was run once with plain
Claude Code and once with the route, in the same container:

| | Plain Claude Code | Route |
|---|---|---|
| Cost | $7.29 (**0.36×**) | $20.32 |
| Time | 19 min (**0.26×**) | 72 min |
| Project gate | passed | passed |
| Defects, 15 hidden acceptance scenarios | **7** | **4** |

Plain Claude merged two people who share a name, and treated a different note or local date at the
same minute as a duplicate. A second route build of the same task cost $18.05 in 68 minutes and had
**5** defects. An earlier pair, with an older version of the plugin, found the same name merge at
0.65× the cost. That is one task, two route runs and one plain run: an observation, not a benchmark
(`costs.md`, `failure-modes.md` F85).

Use plain Claude for one obvious fix. Use the route when there are open design decisions, when
several agents will build in parallel, or when you want every push and every merged lane checked.

## How a route runs

```mermaid
flowchart TD
    T(["Task + 'dsp'"]) --> RG["Pick rung S, M or L"]
    RG --> GO{{"M, L: you approve headcount and cost"}}
    GO --> DA["Decisions, one agent each"]
    DA --> Q{{"You answer the open calls"}}
    Q --> SP["Spec and plans"]
    SP --> EX["Task groups run in waves"]
    EX --> G{"Gated merge"}
    G -->|fail| EX
    G -->|pass| SN["L: seven-reviewer panel"]
    SN --> DONE(["Done"])

    classDef ask fill:#fff4e5,stroke:#d97757,color:#000
    class GO,Q ask
```

<sub>The full route, as run at rung L. Shaded steps wait for you. A gated merge checks tests, scope
and acceptance criteria. At rung S the lead writes the decisions, spec and plan itself, and one
second-model review replaces the decision agents, reviews and arbiter.</sub>

| Rung | When | Shape |
|---|---|---|
| **S** | 1–3 open decisions, and any PR review | The lead writes one decision document, one spec and one plan; fresh agents execute; one second-model review |
| **M** | 4–7 decisions, or fewer needing several plans | Harvest inline or by one agent, 2–4 spec authors, reconciliation |
| **L** | 8+ decisions, several subsystems | The full route, including the seven-reviewer panel |

[`references/worked-example.md`](skills/decision-spec-plan/references/worked-example.md) walks
through one rung-S route from a real run, from the task to the gated branch.

Questions reach you in one batch, at most four at a time. The recommended option comes first, and
every option states its consequence.

## Hooks

The plugin's hooks load in **every** session while it is enabled, but act only in a session that
ran `route_state.py --activate`. Any other session pays about 0.02 s per tool call. While tracking
is off, each of the seven recording-only hooks costs one `sh` and no Python.

```mermaid
sequenceDiagram
    participant C as Claude session
    participant H as Plugin hooks
    participant Y as You

    C->>H: route_state.py --activate
    C->>H: any tool call
    H-->>C: route state changes, budget recorded
    C->>H: git push
    H-->>C: held unless a full gate passed this commit
    C->>H: merge, release or close
    H->>Y: asks you first
```

| Hook | Event | Holds or reports |
|---|---|---|
| `push_guard.py --pre-push` | git's `pre-push`: per repository by `--activate`, or in your user-level hooks directory by `--install-pre-push` | A push of a commit no full gate passed, read from the exact refs git sends.<br>Passes without a gate: an identical-patch rebase of a gated commit; a branch you ruled ungated; a push over http(s) to a near host, which still needs its review |
| `push_guard.py` | PreToolUse:Bash | A push that is not a command of its own (beside another command, in a script, a fed shell or an alias).<br>A push that would skip or change the git hook's ground (`--no-verify`, a cleared environment, `HOME=`, `GIT_*`, `config`).<br>A push run as another user, host or container.<br>A bypass (`DSP_SKIP_*`), which you approve and agents may not use.<br>Every push of a commit no full gate passed, where git runs no hook of this plugin |
| `route_state.py --hook` | PreToolUse (including an MCP `create_note` tool), PostToolUse, UserPromptSubmit, SessionStart, Stop, PreCompact, SubagentStop, TeammateIdle | Route state and the recorded budget; a wave's dispatch held once its spend passes the ceiling of your budget grant, else 125% of the budget;<br>Holds a wave's dispatch and the lead's turn end until each of your messages has a line in the route's ask list, which a compaction keeps.<br>Holds outward actions for your answer unless your own words granted them; a command it cannot read is let through.<br>Holds a review dispatch that would open a 4th pre-push review round of one cycle, with one ask to you.<br>Holds a review comment while its Coverage fails, and an agent stopping while its own background jobs still run.<br>Sends the lead's turn back once when a command it hands you would fail when pasted.<br>Refuses hand-written gate logs, a gate ruling or review waiver an agent runs, and a message to a review seat past 150k context |
| `route_state.py --hook` (recording) | PreToolUse:AskUserQuestion, SubagentStart, PostToolUseFailure:Agent, PostCompact, Notification, StopFailure, SessionEnd | Nothing: with `DSP_MONITOR=1` they record the session's events for the monitor |

The guards target careless agents, not adversaries.
[`references/gates.md`](skills/decision-spec-plan/references/gates.md) says what each check
establishes, what it does not, and what happens when a hook fails.

The stage checkers (`plan_lint.py`, `scope_check.py`, `criteria_check.py`, `decision_check.py`,
`test_check.py`) are not hooks. The lead runs them at each gate. Every gate runs through `gate.py`,
which writes the log the push checks read: the commit, whether the tree was clean, the command, its
output and its exit status.

### Monitor tracking (off by default)

The seven recording-only hooks record a routed session's events for the monitor, and only while
tracking is on. To turn it on, add one line to your user settings file, `~/.claude/settings.json`
(recommended):

```json
"env": { "DSP_MONITOR": "1" }
```

- Saving `"1"` or `"0"` there switches a running session on or off. Removing the key takes effect
  only after a relaunch.
- The same line in a committed project settings file (`.claude/settings.json`) turns tracking on
  for everyone who clones the repository.
- Off, each of the seven costs one `sh` test (about 0.4–0.6 ms) and no Python. On, a hook tries the
  event log's lock at most 50 times, about 28 ms in the worst case, then drops the event.
- Recording needs a **POSIX hook shell** (Linux, macOS, Windows with Git Bash). Elsewhere the guard
  may print a shell error to the hook's output, and nothing is recorded.
- What is recorded, one line per hook event of a routed session: the event and its time, the
  route's run, the agent it fires in, a tool's name and call id, a dispatch's name and agent type, a
  launch's or return's agent id, model, duration and token counts, and the agent name or task id a
  TaskStop names.
- What is never stored: a prompt, a task description, a message's recipient or content, any other
  tool input, a tool's output, error text, the working directory, the last assistant message, a
  compaction summary, a transcript path.
- The logs live in `~/.claude/dsp-routes/events/`, one `<session-id>.jsonl` per session.
- Expiry is **opportunistic**: a log untouched for 14 days is removed the next time a subagent
  starts on that machine. A host that starts no subagents keeps its logs.
- Past 32 MiB, a log records each agent's tool calls at most once every 60 s, as a heartbeat. Other
  events are still recorded.
- Deleting `~/.claude/dsp-routes/events/` removes the recorded history. It does not turn tracking
  off: save `"0"` for that.

## Monitor

`dsp-monitor` serves one page that shows every route on this machine, live: each route's stage and
lanes, the agents its sessions run, what is waiting on you, its ended runs, and the budget recorded
for it (the label you set, never spend). Agents and waits come from
[Monitor tracking](#monitor-tracking-off-by-default). Without it, the page shows routes, stages and
lanes. You start it by hand; it prints the page's URL, and Ctrl-C stops it. [INSTALL.md](INSTALL.md)
has the shell function and alias to add to your rc file.

It serves on the first free port from 47961 to 47970. `--port` moves that range, and `--open` also
opens a browser tab. The page has four views:

- the overview of active routes;
- a route's detail: what needs attention, stage strip, budget label, lane board, wave graph,
  agents, gate logs;
- a read-only detail of one run;
- the ended routes.

The overview's attention band holds active routes only, one row per route. An idle route shows a
count in the idle list and its items on its own page. The wave graph and lane cards name each plan
by its title, the first heading of its plan file. A red gate log stops counting once a clean green
of the same harness ran on a later commit. Times are 24-hour, in your browser's time zone.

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

- It listens on `127.0.0.1` only, with no authentication: every local user's process on the
  loopback can connect and read every route's state. That covers home-abbreviated planning-dir and
  repository paths, session and run ids, agent, model, tool, lane, plan and gate-log names, and the
  budget label.
- On WSL2 every distro of the VM shares that loopback, and every Windows process reaches it through
  `localhost:<port>`. WSL's forwarder listens on Windows' loopback only, so other machines on the
  LAN cannot reach it.
- It never serves event text beyond names: no task description, working directory, message
  recipient, error, prompt or transcript.
- It answers only a request whose `Host` is `127.0.0.1:<port>` or `localhost:<port>`, so a page on
  another site cannot read it through a rebound DNS name. Another origin's page can send it a
  request but cannot read the answer, and a request changes nothing.

## Cost

> [!WARNING]
> Routes are expensive. These figures are measured on real routes, in millions of Opus
> input-equivalent tokens (M): 1M is about $4 at API prices (read 2026-10-17). On a subscription
> they count against your usage limits, which routes running at the same time share.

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

Add this repository as a marketplace, then install:

```
/plugin marketplace add Wintersta7e/decision-spec-plan
/plugin install decision-spec-plan@decision-spec-plan
/plugin install project-upkeep@decision-spec-plan
```

The last line is optional. It installs project-upkeep, a second plugin that keeps a project's
CLAUDE.md, AGENTS.md and project skills current; see [its README](skills/project-upkeep/README.md).

Each release bumps the plugin's version and is listed in [`CHANGELOG.md`](CHANGELOG.md). Claude
Code updates an install only when that version changes. To take a release, run
`claude plugin marketplace update decision-spec-plan`, then
`claude plugin update decision-spec-plan@decision-spec-plan`. To update automatically, turn on
auto-update for the marketplace under `/plugin` → Marketplaces.

Start a new session afterwards: hooks load at session start. Then add this to
`~/.claude/settings.json`:

```json
{
  "env": { "CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS": "1" },
  "modelSettings": {
    "claude-opus-5-6": { "autoCompactWindow": 300000 },
    "claude-opus-5-5": { "autoCompactWindow": 300000 }
  }
}
```

| Setting | Why |
|---|---|
| `CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS=1` | Required: the route dispatches agent teams |
| `autoCompactWindow: 300000` for the lead's model | Without it, Claude Code compacts near 400k on most 1M models where that default has rolled out (2.1.334); before it, leads grew to about 965k context, where each turn costs about 0.1M. The key is the exact model ID and a new model does not inherit it: add an entry for each model you lead with |
| `CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS=0` | Headless runs (`claude -p`) only: keeps background agents alive while the lead waits |
| `DSP_UPKEEP=0` | Optional: turns off the one line a route end prints naming the project-upkeep skill |

[`INSTALL.md`](INSTALL.md) covers a manual install into the skills directory, upgrades, and the MCP
tool list in the agent files.

### Requirements

- Claude Code with plugin support
- Python 3.11+, `bash` and `git`
- Optional: `systemd-run --user` for the execution agents' memory cap. Without it they fall back to
  `timeout` and `setsid`.
- Optional: a second model for cross-model review. Without one, a Claude agent does the review.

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
skills/project-upkeep/    the second plugin: its skill, two scripts and their tests
```

[`references/failure-modes.md`](skills/decision-spec-plan/references/failure-modes.md) records each
failure seen in real routes and the rule it produced. When an agent pushes back on a rule, the
evidence for it is in this log.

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
your projects or your Claude configuration. On every push and pull request, CI runs `make static`
and `make installed` on Python 3.12, `make cov` on 3.11 and 3.12, a secret scan and a
dependency-advisory scan. Releases are cut from the Conventional Commits history, so each version
and changelog entry follows from the commits it carries.

## License

[MIT](LICENSE) © 2026 Wintersta7e
