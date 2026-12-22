# Stage 5 — executing the plans in waves

The plan index's wave order is the schedule. One agent per plan, one worktree per lane, merged into
the main branch between waves. (At S the one plan is the schedule and there is no register lane: you
run `criteria_check.py` on the one spec file.)

## Before wave 1
- **Lane 0 first**: the arbiter's list of shipped defects and false published claims lands before
  any new feature builds on them. It may be planned and executed while the rest of the plan round is
  still running.
- Record the **baseline gate with its SHA**: every suite's count, and the failing-test *identities*
  if any are red.
- **Lanes that run at once share no file.** `scope_check.py <plans-dir> --waves <index>` lists every
  file two plans of one wave change while neither waits for the other: move one to a later wave, or
  give the change to one plan. At S, with no plans per lane, list each lane's files before its
  dispatch; lanes sharing one run one after the other. **Why:** three lanes of one wave edited the
  same four UI files; of the seam defects that left, the integrator fixed four and three stayed open
  (`failure-modes` F82).
- **One budget a route, recorded at the go-ahead** (at S, with the plan): the figure of the rung
  announcement — the lead, every review and agent of the stages left, Stage 5 priced per
  `costs.md` — as `python3 <skill-dir>/scripts/route_state.py --budget "<route>" --estimate <M>
  [--agents <n> --tasks <t>]`, `<n>` the `exec-` agents, `<t>` the plan tasks their groups carry;
  with both, it prints the plan tasks that fit a group on the measured groups (`usage_report.py
  --groups`): the route's, else the newest earlier ones; and the groups `<t>` needs. It lives in `<planning-dir>/route-budget.json`, so a new lead session of
  the route keeps it and its answer. Ask the user in the sentence it prints (`user-questions.md`)
  — one question: an AskUserQuestion answered earlier in the turn that records the figure counts
  (F93); at S, tell them the first figure and go on. The hook holds every `exec-` dispatch until
  the user has answered after the record in the session that made it (at S, the first record
  never), and again once the route's spend since the first record passes 125% of the latest
  total: record the route's new total, say what ran over and why, and wait again. Under the
  user's budget grant (`--grant budget <F>M`, its figure, or `standing`: the latest estimate
  recorded by the grant's time × 1.25; outward steps below) a recorded figure at or under its
  ceiling is told, never asked, and the hold comes once the spend passes that ceiling instead. Waves, a later group's re-sizing and a context-stopped
  group's successor ask nothing new. **Why:** one run quoted its Stage 5 figure half a minute
  after its first dispatches, from the older group median five times too high; in another, a
  wave ran 42% over and the headcount rule never fired; in one window 58 of 121 questions were
  budget asks, 50 approved as offered, while sessions still ended at 152–364% of the first figure,
  the lead and reviews never priced (`failure-modes` F74).
- **A moved base is the user's call, asked with the budget.** `git fetch` before the figure; when
  `--budget` prints what moved under the round — the base's upstream past the local base, an
  assumed ref moved, merged or gone — put the choice with the figure: **pin** (build on the
  recorded base), **catch up** (re-check each ruling on the moved ref and re-plan, priced) or
  **track by merge** (merge the base into each lane as it goes), and record the answer with
  `--base pin|catch-up|merge`. The hook holds `exec-` dispatches while a move is undecided; a
  catch-up covers the moves it was recorded with, not the next. **Why:** one route's report flagged
  a moved base seven times and the lead never mentioned it before the user did; its three catch-up
  rounds cost 44.8M (`failure-modes` F91).

## A lane
- `git worktree add ../<repo>-<plan-id> -b <plan-id> <main-sha>`; symlink in the gitignored agent
  config and local instructions the agents need, and run the project's install/codegen sequence
  **inside** the worktree. **Never link the planning dir in**: every path to it in a dispatch is
  absolute, in the main checkout. **Why:** a planning dir under a tracked `docs/` was linked as
  `docs/docs` in a lane worktree, and agents wrote through it into the main checkout.
- **A repo on a Windows drive under WSL** (`/mnt/<drive>/…`): the lane worktree goes to
  `~/dsp-worktrees/<repo>-<plan-id>` instead, its install run there with a venv or `node_modules`
  of its own; `route_state.py --next` prints that path. Tests the project runs on Windows itself run
  from the main checkout after the merge. **Why:** the same tests ran 3.7 times slower from
  `/mnt/c` (22.0 s against 5.9 s), and a full gate 20 minutes against CI's 6.
- Dispatch the lane's execution agents **one task group at a time**, sequentially in the lane's
  worktree: a group is about 100 turns — **size it by what its tasks run, not by their count**: up to
  ~5 consecutive tasks that stay on one side of the stack, **2** when a task's steps run an
  end-to-end or GUI suite or change both sides of a process boundary (`failure-modes` F60).
  `--next` sizes each group by its measure — plan tasks finished per group, the lane's groups first,
  then the route's, then earlier routes' newest — and `--group-size` only caps it; a lane whose last
  group finished no task gets one. A ruling that adds work counts as a task: a group already at size
  gets it in the next group's dispatch.
  **The lane's last group runs the plan's final gate task**: the gates its plan's table marks
  `group`, on the SHA it reports, into `<planning-dir>/lanes/<plan-id>-gate.log` (the format under
  *Push only gated commits*), a red fixed under `dsp-deep`'s no-progress rule; the integrator
  refuses a lane SHA without it (`prompts.md` §5). A gate marked `lead` you run as your own
  background job through `gate.py` on that SHA when the group returns, one marked `CI` runs in the
  project's pipeline (a push, asked like any), and the next group or the integrator reads that
  log. **Never dispatch a group whose only task is a gate**: it closes the last group with work.
  **Why:** a local three-database gate cost 12.12M and 553 agent-minutes and never completed;
  four gate-only groups cost 2.31M (`failure-modes` F90).
  **Dispatch each group from `route_state.py <planning-dir> --phase <P> --repo <repo> --next`**
  (`--group-size 2` when the tasks run an end-to-end or GUI suite): send each Agent call it prints
  as it stands — add only a `model` you announced for groups (each call names `effort: "high"`)
  and the archived ruling ids a task needs. Each other lane gets a line saying why it takes none: an agent out, a red gate, a plan it waits for, ready for the
  integrator. A gate red only for failures the lane did not cause (proven red at its base SHA too) takes
  a line `Known red: <the failing tests>` in `<planning-dir>/lanes/<plan-id>-rulings.md`; `--next` then
  prints the lane's call, and any other failing test is the lane's own. The calls name `<planning-dir>/GROUP-BRIEF-p<P>.md`, which you write once before
  the phase's first group from `briefs/group-brief.md` — one standing brief a phase: a later wave or
  fix round appends its section under a heading naming it, never a brief that points to another —
  holding the house rules, the commit-message rules
  (the subject convention the repo's `git log` shows, lengths, trailers — **state them; subagents
  default to adding their own trailers**), "run a gate into a file and read the file, never pipe
  it through `tail`/`head`", and the checkpoint each group overwrites — ≤35 lines with an
  orientation map, a `Next task: <n>` line and `Final SHA: <sha>` last, the two lines
  `route_state.py` reads. `--next` prints no call while the brief keeps an `‹ADAPT›`. **Why:** a
  lead-written brief dropped one rule from 21 of 24 dispatches (F48); one route's briefs left out
  the repo's `type:` prefix and the lead's rewords collided with the agents' own and voided a
  gate; groups that never read the plan brief piped 17 gates in one wave, each refused by the
  project's own hook. The next group opens
  what the map names before it explores. **Why:** fresh groups reached 120–245k tokens of context
  before their first edit, mostly reading code the previous group had already read (`failure-modes`
  F67); with the map they reached a median ~85k, but checkpoints that kept every earlier group's
  part grew to 91 lines and each group re-read the stack (F76). **On its return, the hook's line
  for the lane is the check** — its SHA, commits since the main branch, the gate at that SHA, the
  commits' trailers, uncommitted work — never a hand probe of the tree (one lead spent 74% of its
  cost hand-checking 18 returns, F80); accepting a return ends with `TaskStop` on its agent; then
  dispatch the next group as a **new agent** — no user step.
  **Tell the user each `exec-` dispatch's ETA**: the hook gives it once a group of that kind has
  finished (an integrator's once an integrator has) — the median minutes of the route's finished
  groups, the lane's first, plus the minutes of the gates the lane's plan names — and the lane's,
  the median × its groups left plus those gates; with none finished it prints nothing, and you tell
  the user so. One wave ran 3 h 37 m with no ETA in any report until the user paused it, and the
  median alone said 77 min for a group that ran 341 (`failure-modes` F83).
  **Name every Stage 5 agent `exec-<plan-id>-<group>`** (a
  fix group `exec-<review>-fixes`, an integrator `exec-wave<w>`): `route_state.py`'s hooks find
  them by that prefix — they tell a group past 200k tokens of context to finish its task and
  return, and hold its `git commit` while its rulings file has an entry it has not read.
  Never hand a finished agent its next group by `SendMessage`, and never write a lane brief whose
  "groups" are checkpoints inside one agent; a merge point other lanes wait for is a group
  boundary, not a pause. `SendMessage` only resumes a group a limit interrupted or answers an
  agent's question. Your first message to a returned `exec-` agent since its return gets the hook's
  line naming the return: such a message only answers the question or blocker its return stopped
  on, asks for the rest of a cut-off return, or resumes it after a limit — the message is
  delivered all the same.
  **Why:** a turn re-sends the agent's whole context; whole-lane agents of 150–550 turns
  averaged 230–630k tokens per turn and cost 4–37M each here, 13–30M on another machine, and lanes kept alive
  across groups by message ran 314–719 turns and cost 23–46M each (`failure-modes` F46). `dsp-deep`
  enforces the one-group limit itself, and ends its group at the first task boundary after a
  compaction or once its context passes 200k tokens (the hook tells it; F75) — a group that does
  either has outgrown its size: size the lane's next groups smaller — `--next` does; the route's
  budget asks nothing new until its spend passes the ceiling of the user's budget grant, else
  125%. `dsp-deep` with the model and effort announced for task groups (`prompts.md` header).
- **Rulings reach a running lane through its file, never by message alone.** Append each ruling,
  verbatim with its id, to `<planning-dir>/lanes/<plan-id>-rulings.md` — append-only; a correction is
  a new entry naming the one it replaces — then `SendMessage` one line naming the id **to a group
  still running**, never to a finished one: it wakes to answer (seven pointers to finished groups
  cost 0.33M in one run), one message per ruling. A seam two plans share is ruled after both
  owning sections return, never on one side's account. The agent re-reads the file before each task and before each commit, and
  the hook holds an `exec-` agent's `git commit` while the file changed after its last read.
  Between groups, with none of the lane's running, move each ruling the lane has applied and no
  later task depends on, verbatim, to `<plan-id>-rulings-archive.md`; the dispatch names any
  archived id a task still needs, and the agent reads only those entries (`grep -n -A<n> '<id>'`).
  `route_state.py` flags an open lane's file over 12 KB. **Why:** every group read the whole file
  before its first edit — one lane's 38 KB of mostly applied entries cost its route's groups
  471 KB of reading (`failure-modes` F67).
  **Why:** a message reaches a busy agent only when it goes idle — a correction sent 52 s after a
  dispatch arrived 119 min later, and the group had built on the superseded text; in a later run
  every pointer still arrived 5–14 min late (`failure-modes` F59). A ruling that cannot wait for
  the next task boundary (the agent is doing harm now): `TaskStop` it, check `ps` for processes it
  started, append the ruling, and dispatch a fresh group from its last commit — the dispatch names
  what `git status` shows the stopped agent left uncommitted, and whether to keep it; an edit not
  kept goes with `git restore --worktree <file>`, file by file, on the agent's own files only.
- A lane the user hands to the second model instead cannot commit if its sandbox mounts `.git`
  read-only — commit on its behalf and re-run any red it reports yourself.
- **A delegate session** (another Claude session on this machine the user hands a lane or a task)
  gets its work by cross-session message: the hook never numbers one as the user's ask, so its
  `Msg` lines stay the user's own — never tell it to skip them.
- **Two lanes never share a worktree.** Before editing a worktree yourself, confirm its agent is
  idle and has no message pending — quiet is not idle.
- **The lanes run on the user's machine.** Each dispatch states the repeat counts it allows, and
  that builds and suites run at low priority (`dsp-deep`); a run that passed on a SHA is never
  re-run on it — yours included — its log is the evidence. Check load and memory before you
  dispatch an end-to-end or container run. Each lane builds into a build dir per lane, inside its
  worktree (`CARGO_TARGET_DIR` where the toolchain shares one), never one dir across lanes: a
  shared one aborted a concurrent gate. A lane's worktree leaves with its build dir and scratch
  clones. **Why:** an agent ran an end-to-end suite 60
  times where its brief said 20; a lead re-ran a green 20-minute check while the user's machine
  lagged and a game crashed out of memory; lane builds and scratch clones held 18 GB on a disk 89%
  full (`failure-modes` F100).
- **Before a lane's first group, check its plan against today's tree** when commits since the
  plan's base touched files its tasks name (`git log --oneline <base>..<main> -- <files>`). One
  `dsp-deep` preflight group checks each claim the tasks make (a path, a symbol, a behaviour, a
  test name — not line numbers, which a group finds in passing) against the lane's base, and writes
  the stale ones to `<planning-dir>/lanes/<plan-id>-preflight.md`; a plan over 8 tasks gets one
  preflight per half, by task range (two of four that checked ~95 claims each, line numbers
  included, hit the 200k stop, and one needed a second agent). You fix the plan before the first
  task group.
  **Why:** a lead that did this unprompted found 30 of 44 claims stale in a plan 230 commits old;
  published, a false premise is the commonest root cause of agent failure (30.7%, arXiv 2607.09510; F91).
- **Offer every unblocked lane at once.** When a lane ends, and when you start a wave, list each
  lane whose dependencies are merged and that shares no file with a running one
  (`scope_check.py --waves`). Offer them to run in parallel, with one combined figure. Only
  independent lanes: splitting one coupled task across agents does worse. **Why:** on two routes
  the lanes ran one after another until each user wrote, in the same hour, "you can use more
  lanes in parallel"; published, subagent fan-out inside one task fell from 71.7% to 50.0% at
  1.65× the cost (arXiv 2606.10662; F102).
- **A group that stops on no progress** (`dsp-deep`: the same failing tests after two fix attempts)
  returns a checkpoint naming the failing tests and the hypotheses it ruled out. You rule: a fresh
  agent told what is already ruled out, a plan fix, or a question to the user (`failure-modes` F58).
- **An idle notice that says the agent waits** on its own gate, build or run is a stall, not a
  return: nothing wakes it when that job ends (`failure-modes` F92). Message it at once to wait in
  the foreground (`dsp-deep`); one that waits on anything else has returned — rule it like a return.
- **Work after a lane closes is a fresh group's, never yours** — a post-merge bug, a real-data run,
  an install, a decompile or any other investigation gets a group with its own checkpoint. At S
  too: a plan never names the lead as a task's executor. **Why:** an S lead that ran a plan task
  and the post-lane debugging itself spent 21.8M of the run's 28.8M; at another rung a lead spent
  10.9M running end-to-end suites, CI and fixes itself (`failure-modes` F68).

## Merging — one integrator agent per wave
Once every lane of a wave has reported, dispatch one fresh `dsp-deep` **wave integrator**
(`prompts.md` §5). It merges into the main branch locally, lane by lane in the index's order:
1. **Merge the exact SHA the lane reported**, never the branch name — after
   `scope_check.py <plans-dir> --glob '<plan-id>-*.md' --diff <wave base>..<SHA> --repo <repo>`
   exits 0: a file outside the lane's plan stops that lane's merge and is recorded; **you** revert it
   or ask the user (F89). `test_check.py` with the same arguments must exit 0 too: a test file
   deleted or a test removed that the plan does not name, a skip added, assertions dropped, or an
   acceptance test's assertion changed after it was written in a test the plan's text does not name
   stops the merge, and **you** rule each
   line — restore the test, or record why the plan's intent covers it in the lane's rulings file
   (`lanes/<plan-id>-rulings.md`, quoting the line), so a re-dispatched integrator merges past
   the lines ruled there (F99). The lane's green gate cannot show what it stopped testing.
2. Resolve conflicts; **regenerate** every derived file and count (codegen, locks) — never
   hand-merge them.
3. **Run the full gate after every cross-lane merge**, less any check a `final:` ruling moves to the head pushed to main, its whole output to
   `<planning-dir>/lanes/<name>-gate.log` through `scripts/gate.py` (below), and hand-check any file both sides touched. A merge that compiles is
   not a merge that carries the values. Red: it stops and records; **you** rule the fix (a fresh
   agent on that lane, or a revert). The full gate is the plans' gate tables: the integrator runs
   the `group` gates; a `lead` gate is your background job on the merge SHA, a `CI` gate the
   pipeline's run, and the integrator reads their logs before it reports — it never runs a gate
   over its own ETA itself (F90).
4. Re-check `git merge-base --is-ancestor <sha> HEAD` (a lane can move past its reported SHA).
5. Clean build caches that accumulate stale artefacts.

It writes `<planning-dir>/lanes/wave<w>-integration.md` and returns the new main SHA. **On its return
you check first-hand, with no gate output in your context**: the route-state hook's next injection
(or one `route_state.py <planning-dir> --phase <P> --repo <repo>` run) shows every lane's checkpoint SHA merged —
by ancestry, by patch, or by its `Merged` line in the integration file when the lane was squashed
or rebased — no lane moved past its merged SHA, and every gate log's last `exit=` line; one `git rev-parse` of the main branch confirms the SHA it reported. On
red, grep the failing tests' names from the log, never read it whole. Then **delete each merged lane's branch and worktree** with `git worktree remove` (never `prune`
alone, which left the directory behind once) and check the directory is gone — leave no scaffolding
behind — and branch the next wave from the new SHA. **Why:** in two runs the lead ran tests and gates
(14–15% of its cost) and polled CI (3–11%) itself, at a ~530k mean context (`failure-modes` F56).

**Push only gated commits.** While the route is active, `scripts/push_guard.py` (a PreToolUse hook)
blocks a `git push` of any commit without a gate log in `<planning-dir>/lanes/` whose first `sha=`
line (within its first 20 lines) is `sha=<that commit> dirty=0` and whose last `exit=` line is
`exit=0` — the integrator's last log covers the main it returns, and any commit with the same tree
(a reword, a merge that changed no file: `gate.py` writes `tree=`). The newest of those logs (by the
`started=` time `gate.py` writes on that line) decides:
a rerun that went red holds the push beside an older pass, and says so. A commit that changes a file
needs its own full gate first, written by the gate runner, never by hand:
`<skill-dir>/scripts/gate.py <planning-dir> <name> -- '<full gate>'` (it writes the `sha=`, `cmd=`
and `exit=` lines itself, streams the output and exits with the gate's status).
A rebase counts as its gated head when it changed no patch: `push_guard.py` takes a passing log's
head and the pushed commit, each one's merge-base with the remote's main, and passes the push when
`git range-diff` pairs every commit in order as `=` and neither range holds a merge; it prints the
count. That tree was never gated (a change on the new base can still break it): the push ask says
so. A review never carries over: while the review hold is on, the rebased head is reviewed again by
the same kind of review — its verdict names the head it read.
On a route activated with `--ci-harness <label>` a push also needs a log of the CI's own suite
(only `<commit>:refs/heads/<branch>`, branch not main, the push that starts a CI run, needs just the full gate),
`gate.py <planning-dir> <name> --harness <label> -- '<the CI suite>'` — never a local stand-in for it (a stub in place of
the CI's database harness passed four times locally and failed four CI runs; F90). CI on a runner
this host is not (Windows, macOS) is such a suite: `--activate` names it until the route answers
`--ci-harness <label>` or `--ci-harness none`; run it where it can run (a Windows shell from WSL, a
scratch branch's CI run before main), never assume it. **A CI red that turns green on a rerun is a
defect until reproduced**: reproduce it (the test looped, under load) before the next push, and the
push ask names it — two such reds closed as "cause unknown" were real races, and main stayed red
for eight hours.
Push as `git push <remote> <ref>…` in a command of its own, perhaps after `cd <dir> &&`; its output
may go to a file or through `tail`/`grep`. Any other push is held, with or without git's hook:
beside another command, after `git -C`, a wrapper or an assignment (`env -i`, `HOME=`), in a script,
a shell fed a file or string, an alias or `eval`, or run as another user, session, host or
container (`sudo`, `systemd-run`, `ssh`, a `.exe`, `git submodule foreach`) — what runs first may
change what it sends. The checks run in git's pre-push hook, which reads the exact refs a push
sends; `--no-verify` is held. `--activate` writes it into the repository, or — where
`core.hooksPath` names a user-level directory — prints the `--install-pre-push` command that writes
it there. **Ask the user before you run `--install-pre-push`**: it writes into their hooks
directory (their own `pre-push` is kept and runs after it). Where `core.hooksPath` points into a
repository or comes from system or command-line config, no hook is written and the Bash guard
checks the push's refs against the gate logs itself: a push with no refspec, `--all` or the
matching refspec `:` is held there, since what it would send cannot be read from it.

**The user's rulings on checks are route facts.** Record one in the turn the user gives it, quoting
their words — a prompt they typed or the answer they selected; a question or an option you wrote is
refused:
`route_state.py <planning-dir> --phase <P> --activate --gate-rule <kind> --quote '<their words>'`,
kind `skip:<check>` (the plans leave it out), `final:<check>` (it runs once, through
`gate.py --harness <check>`, on the head pushed to main, which needs that log) or
`ungated[:<branch-glob>]` ("CI is the gate": a push to such a branch needs no gate log; never main
or the default branch). `--gate-unrule GR<n>` drops one the user withdraws. They last until `--end`,
win over the project's own rules for the route, the hook prints them each turn, and every plan and
push ask names them. **Why:** one ruling was given again in the next session of the same work, and
twelve bypasses went to one standing permission (`failure-modes` F112).

**Every gate run — yours included — goes through `gate.py`**, its log read by its last `exit=` line and a grep
for failing tests, never piped through `tail` or `head` (`failure-modes` F31): one lead piped 22
gates through `tail`, and one hid the lint error of a red commit. A gate log is never edited — a
log the guard refuses is rerun. **Why:** a lead pushed main twice ungated and both CI runs went
red, unnoticed for hours (`failure-modes` F56) — CI confirms a state proven green here; it never
discovers one. On a branch the user ruled `ungated`, CI is the gate; main still needs a log.
Each lane's gate also runs the cheap full-gate steps (lint, type checks). Your own full gate runs in
the background, with the one wait loop (`WAIT_LOOP` in `scripts/dsp_route/jobs.py`, `<log>` the
gate's log) as a second background command: its end is your notice. It also ends on a `stalled=`
line newer than its start: read the line's `running=` and the log's last line, then wait again — a
step known to run long — or stop the gate with `kill <pid>`, its `pid=` field, and treat the gate
as red with the reason named; never stop it on the line alone.

**While a job or an agent runs.** Once your gate, a CI watch or any long run is in the
background, or your agents are dispatched, no turn ends or waits while work the route can do
remains. Independent work is an item of this route that needs neither the running job's result
nor an awaited answer, shares no file with the running job or a running agent, raises no new ask
of the user, dispatches no `exec-` group past the granted budget and starts no CPU-heavy process
here. Take it in this order: a returned agent's work to rule; the next ready item's harvest,
preflight or plan review by read-only agents; a ready lane ("Offer every unblocked lane at once",
above); the planning files; a parked item, dispatched as a group. Never, beside a running job: a
build, suite, benchmark, mutation or fuzz run, install or container build of your own
(`failure-modes` F68, F100); an edit, commit or checkout in a tree a running gate reads
(`gate.py` records `sha=` and `dirty=` once, at its start) or in a file a running agent writes; a
watch beyond the one wait loop; a rerun of a gate that passed on that SHA; debugging the plugin —
a hold you think false goes to your ask queue while the other lanes run, never debugged inside a
route on another project. With nothing left, end the turn naming what you wait on and what wakes
it. The hook's lines say where work belongs: a resumed session no route registered, in a
repository with a route's marker, is told the route and its `--activate` command; after `--end`,
the next prompt is told once that review fixes on the route's change re-activate the route and go
to an `exec-` group; your `npm`, `make setup` or `./setup*` run in the main checkout, or your
foreground `gate.py` run on it (its `--repo`, else the directory it runs in), is told that
execution belongs to an `exec-` group in a lane worktree; and each call you run in the background
is told to take the route's next independent item until it ends.

**Below L, a review the user asks for may be the pre-push pair** (`prompts.md`, the pre-push pair) in place of the
seven sins below — the user picks. It never runs unasked. When the request names neither, ask once:
"Review with the pre-push pair (two seats, ≈2M) or the full seven sins?" The hook turns the push hold on at the
first review dispatch (`route_state.py <planning-dir> --phase <P> --activate --review on` is the user's own switch,
`--review off` once that push is out). Once the commit to push is gated, a state seat (races, superseded requests, what
survives each operation) and a product seat (each touched page's whole accessibility, what each new or changed test
proves, what the user sees on every failure path, the project's lint rules on the changed lines) each read the whole
branch against its base — over 30 commits, per slice as `sins/lead.md` cuts them — with the documents' exclusions as
claims (§1e heading 5), and report every severity. You write `<planning-dir>/reviews/p<P>-push<n>-verdict.md` with
the sins' stamp lines (`sins/lead.md` §4): `blocking` counts the new findings neither fixed nor waived by the user —
a medium or low may instead be declined with its reason. A round is the review work at one `HEAD`, closed by its
verdict. Fixes go to fresh task groups; each fix round's delta — a red CI's fix too — goes to a fresh fix-regression
check (§8b) whose seat writes, as line 1 of `fixreg-r<k>.md` under `reviews/p<P>-push<n>/`, the
`delta=<from>..<to>` stamp: full 40-character SHAs, at most 30 commits. `push_guard.py` counts a commit after the
reviewed one only inside such a stamp, never on the verdict's own lines. Never message a seat that has returned —
a message counts as a new round, a clarifying question included — and a seat stopped past 150k context is
re-dispatched to continue from its report — the hook refuses the message. A delta touching a file no seat read gets
a fresh pair over the whole branch. From round 3 a round reviews the delta only, one seat, at the user's bar (the
hook prints its range). Past three rounds the hook denies the next review dispatch with one ask: waive
(`--review off --quote "<their words>"`, `--sins off` when the sins are on), one more
(`--review more --quote "<their words>"`: one round past the cap) or rethink
(`--review rethink --quote "<their words>"`: the count starts again). The hook counts the rounds: every dispatch
whose prompt names the review's folder — a seven-sins claim verifier included — is one of its round's, and meets
the budget hold under any name. The next push is reviewed whole again. **Why:** a round
passed its review, every gate and CI, then a human reviewer found seven defects, three in the plan's own exclusions;
its later reviews had read only their newest commits (`failure-modes` F113).

**At L, review before the phase's last push; at any rung, before a push the user asks a review of**
(`sins/lead.md`, code mode; `route_state.py <planning-dir> --phase <P> --activate --sins on` first
— the route's other arguments are kept — `--sins off` once it is
out): once the commit to push is gated, seven reviewers read what it sends against the remote's
tip — over 30 commits, one review per slice of at most 30, cut at lane merges — and reproduce each
other's highs; a claim a reproduction fails goes to a verifier that writes a test. Its verdict,
`<planning-dir>/reviews/p<P>-push<n>-verdict.md`, opens with `reviewed=<SHA> base=<SHA>
blocking=<n>` and, when sliced, `slices=<from>..<to> …`; `push_guard.py` holds the push until
`blocking=0`, every commit after the reviewed one is inside a `delta=` stamp — each sins fix round's
delta gets its own §8b check, stamped as the pair's are above — the base is an ancestor of the
remote-tracking ref, and the slices cover every commit. The rounds and their cap are the pair's.
A new high is fixed by a fresh task group from the amended recommendation, or waived by the
user as a U-ruling; pre-existing highs go to the next phase's Lane 0. **Why:** a finished lane
whose full gate was ALL GREEN 25/25 still carried two new highs, and the review's second round struck a
first-proposed fix that would have crashed at every launch (`failure-modes` F70).

**Outward actions are the user's.** A push, a PR closed or merged, a branch deleted, an issue
closed, a release: ask for each when it happens, unless the user's own words granted it — an
earlier answer authorizes only what its option named. Record a grant before you act on it:
`route_state.py <planning-dir> --phase <P> --activate --grant outward <scope> --quote '<their
words>'`, or `--grant budget <F>M|standing` for spend (above), in the grammar `--help` prints:
`outward [<remote>:]<verb>[,<verb>…]<target>[,<target>…]: @<ref-or-glob> for push,
force-push, tag-push, delete-ref, ci-run, release, mr-create; !<n>, #<n> (kept as !<n>) or
@<branch-or-glob> for mr-edit, mr-comment, mr-approve, mr-merge, mr-close; #<n> or
@<branch-or-glob> for issue-edit, issue-comment, issue-close; none for issue-create; one @<path>
for api-write, one @<host[:port]>/<path> for http-write; a list holds targets of one sigil;
spaces around a comma are ignored. budget <F>M, <F> (read as <F>M) or standing.` A grant lasts
until `--end`, and `--grant-drop G<n>` drops one the user withdraws. A pull request has two
names, `!<n>` and `@<branch>`, and no forge read ties them: a grant on one does not cover the
other. When `--grant` refuses the quote, ask the question `--grant` prints, as the last
paragraph of your message, and run `--grant` again with their whole reply as the quote. A bare
yes to that one yes/no question grants exactly the steps it names; a reply that narrows or adds a
word, or a doubt word anywhere in your message, grants nothing by the reply. The hook lets the lead's outward action that
a live grant covers exactly through with a line naming the grant, and logs each use; the report
lists the grants with their uses. A push's verbs are `push`, `force-push` and `tag-push` — a
remote ref delete is `delete-ref`, never a push grant's — and on a push that passed its checks
`push_guard.py` prints `[push_guard] git push <args>: granted <ids>` or `[push_guard] git push
<args>: no grant: ask the user first (execution.md)`: an ungranted plain push stays your own ask,
in prose. A grant never lifts the gate proof or the review: a held push gets no line. A push's
ask also names what its gate left out: each `skip:` ruling in force, a branch ruled `ungated`
(its CI has not run), a head that passes as an identical-patch rebase (that tree was never gated:
a change on the new base can still break it), a rebased head whose review must run again, and a
standing `verdict-unrouted` flag. While a route is active the hook asks the user before each
outward action it recognises that no grant covers, and refuses it to every route agent; a command
it cannot read runs, and a push stays the pre-push hook's (`gates.md`). Raise an outward ask last
in the turn, after collecting the lanes' returns. **Why:** a lead closed nine dependency-update
PRs with `--delete-branch`, unasked, 16 minutes after the user's last answer (`failure-modes` F81).

**The user's "stop asking" hands you every call that is neither budget nor outward**: you rule
each one yourself. It never licenses `--end`, a guard bypass or the lead doing a group's work; a
guard in the target's own tooling stays the user's call. When one item blocks, start the next
independent item (**While a job or an agent runs**, above); at a phase end with the next phase's
work already named, start its next stage.

**CI**, after you push (an outward action — yours and the user's): one background blocking watch
(`gh run watch <run-id> --exit-status`, or the CI's equivalent) — one notification, no polling loop;
on red read only the failed job's log (`gh run view <run-id> --log-failed`).

A command that may leave a process running (a status or start script, a server) runs as
`timeout -k 10 <seconds> bash -c '<command>'` around the whole pipeline, or with its output
redirected to a file: a call moved to the background reports only when its pipeline ends, so a child
holding a pipe keeps the lead waiting for a notification that never comes.

## Registering the phase
- Run an **unwired-producer audit** (every new public producer has a production caller) before the
  register lane — green suites have hidden six uncalled producers in one phase. The last feature
  wave's integrator runs it.
- The **register lane runs last**: it folds every section's criteria into the machine-readable bar
  and proves each maps to a test that runs. **Never untag a test to go green**; a tag that is a false
  claim is renamed with the reason in the commit body.
- Drive the real product once (not only the suites) before calling the phase done — the integrator
  after the register lane does it and records what it ran and saw; open the screenshots you need, not
  all of them.

## Report
A "done" report, like the budget ask, opens with **the asks not delivered**: each `Ask<n>` of the
index with no merged change that serves it, verbatim, and the U-ruling that deferred it — or "every
ask delivered". Then status leads with the user's priority track: what merged (SHAs), the gate
figures with the SHA they were measured on, what is still in flight, and what is known-unfixed with
an owner. **Why:** one route reported "Phase 1 is finished" at 52.9M; the user found by hand that
the tool did nothing — one ask had no plan row (`failure-modes` F89).
