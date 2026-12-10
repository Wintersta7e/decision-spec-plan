# Gates and their limits

What each mechanical check establishes, and what it does not. The checks target careless agents —
a log piped through `tail`, a test quietly skipped, a push before the gate — not an agent working
to deceive them; each limit below is a way through that a careless agent is unlikely to take and a
deliberate one could.

## The push gate

**Establishes**: every commit a push sends has a gate log under `<planning-dir>/lanes/` whose first
`sha=` line (within its first 20 lines) names that commit with `dirty=0`, and whose last `exit=`
line is `exit=0`; with `--ci-harness <label>`, a second such log names the harness (except a push
to a non-main branch, which starts the CI run); with `--sins on` or `--review on`, a seven-sins or pair verdict with
`blocking=0` covers the commits since the remote's tip, the commits made after the reviewed one
only inside `delta=` stamps a review seat wrote (line 1 of `reviews/<name>/fixreg-r<k>.md`, full
SHAs, at most 30 commits; never the verdict's own lines). A commit with no log of its own passes when
`git range-diff` pairs it in order as `=` with a gated head over merge-free ranges; a push to a
branch ruled `ungated` needs no log (never main or the default branch, a tag or a delete); a
`final:` check's log is needed on a push to main. A push to a near host needs no gate or harness
log when every URL git pushes to, its rewrites applied, is http(s) to loopback or the WSL host,
with no proxy variable, no `http.proxy`, `remote.<r>.proxy` or `remote.<r>.vcs` and no
`http.curloptResolve`: a near-host push skips the gate proof, never the review. ssh, `git://`,
`file:` and a local path are never near. The check runs in git's pre-push hook, on
the exact refs git sends, and `gate.py` writes the log itself. While the route holds a live
outward grant, the Bash hook prints for each plain push it does not hold, a near one aside,
`granted <ids>` when the user's grants cover every ref it sends, else `no grant: ask the user
first`; a grant lifts neither the gate proof nor the review.

**Does not establish**: that the logged command was the project's *full* gate (the `cmd=` line
records which command ran; nothing compares it with the CI's); that the log came from `gate.py` (a
log written another way with the same lines passes); that CI on another OS or database agrees,
unless the route named that suite with `--ci-harness`; that an `ungated` ruling spares every
default branch — it never covers the route's main, the default branch, main, master or the pushed
remote's recorded HEAD, in any case, but it misses an unrecorded remote default named other than
main/master — record it with `git remote set-head <remote> -a`; and an exemption needs a configured
remote (a push by URL counts as each remote whose url or pushurl it is); that a rebase passed as its
gated head (every patch `=` and the same patch-id) still works on its new base, or, on a push to a
branch other than main, that the remote's main is where the local tracking ref says — a push to
main, master or the remote's recorded HEAD branch, in any case, checks the remote's real tip; that CI ran before an `ungated` branch push; that a quote means
the ruling it records; that a verdict came from the kind of review the marker names. A push from outside Claude Code (a
terminal) is never checked. Git's pre-push hook checks every push where git runs it — the
repository's own hooks directory (`--activate`) or a user-level `core.hooksPath` directory
(`--install-pre-push`, on the user's answer). Where git runs no such hook (a project's hooks
directory, `system`-scope hooks, an install the user declined) the Bash hook is the only check: it
reads each push command and holds the forms it cannot read, and a push a non-shell program makes
(`python3 rel.py`) is not seen. Everywhere, a push is checked only when it is the whole command —
`git push …` with static words, perhaps after `cd <path> &&` or as `git -C <dir> push` with a
static directory, no assignment, wrapper or git option but `-C` before `push`, no
`--receive-pack` or `--exec`, its output only to a file a static word names that decides nothing
of how git checks it — by git's hook where it runs, else by the Bash hook against the gate logs;
any other push (beside `git status`, in a script, a fed shell, an alias, `eval`, a loop, or run as
another user, session, host or container) is held, since what runs first may change what it
sends. The Bash hook reads a push in literal words: a program that builds the push word
(`'pu'+'sh'` in a Python body) or is read from a file (`python3 prog.py`, `python3 - < prog.py`)
is not read as a push — git's pre-push hook checks that push itself, unless the program also
skips the hook — nor is a script a generic runner runs that the same line wrote
(`echo … > s.sh; watch ./s.sh`), nor a command git runs from its config (`git -c
core.fsmonitor=<cmd> status`, the `GIT_CONFIG_*` variables, a Python body that sets them in
`os.environ`): a push it makes meets git's pre-push hook, the gate check, but not the Bash hook,
so no grant note or ask comes with it. Held though it may push nothing: a git command a runner runs
(`xargs`, `parallel`, `find -exec`, a runner's `sh -c` body) unless its subcommand is a static
read on `RUNNER_READS` (`log`, `show`, `diff`, `status`, `blame`, `ls-files`, `ls-tree`,
`cat-file`, `rev-parse`, `rev-list`, `check-ignore`, `check-attr`, `show-ref`, `for-each-ref`,
`describe`, `shortlog`, `add`, `rm`, `mv`) with no git option but `-C <dir>` or `--no-pager`
before it — so `xargs git checkout`, `xargs git commit`, `xargs git grep` (its `-O` runs a
command) and a replace-string in git's subcommand position hold; a runner running a shell, an
interpreter, a wrapper (`env`, `nice`, `sudo`, `timeout`, …), a runner, `docker` or `busybox`;
an `xargs` option outside GNU's table; `parallel` with any option or a command word that is not
plain; `find` with a computed word; a program word that is the replace-string or holds `{`; any
shell under `watch`, `flock`, `uv`, `nix`, `direnv`, `op` or another runner the guard cannot
follow; a `push` word in a part that writes a file (`echo … > f`, `tee` with or without a file)
beside a runner, a script it cannot read, an unread interpreter body or a computed name, or on a
line with a `node -e` or `ruby -e` body. After a directory change the guard cannot read
(`read D < f; cd "$D"`), every later command but assignments, another `cd` and a git built-in
that cannot push is held, an absolute program too (`…; ls`, `…; make`, `…; ./run.sh`), because a
relative program or a relative `PATH` entry would run from there; `read D < f; cd "$D" && git
status` runs. A git value (`git $P`, `-c $P`, `-C $D`) is read only on
a line of plain assignments, external programs and `cd`, `echo`, `true`, `false`, `:`, `pwd`,
`test`, `printf` without `-v` or `git`, with no arithmetic, `[[`, special `${…}`, subscript,
substitution or compound command outside quoted text and quoted heredocs; elsewhere — a
builtin, `if`, `$(mktemp -d)`, `{fd}>`, `&>`, `set -e`, a line that names `IFS` or declares a
nameref — the git command holds. A plain `cd` the line runs first runs before anything can set
a value, so it reads the hook's `HOME` and variables on any line (`cd ~/p && X=$(date) && …`
runs where `~/p` is); one after a part that may set them does not, nor one with a redirect
or inside a function, loop, `{ }`, `( )`, `if` or `case`. `$_` and `$PWD`
are never read (`git -C "$PWD" push` holds), and an unquoted git word before the subcommand
whose value is unknown, unset or a glob holds (`git -c $UNSET status`). Known limit: a value
holding an extended glob (`@(push)`) is read as one word, which bash under `extglob` may match
to a file named `push`. A hook planted, or a hooks directory changed, by an
earlier command is not seen: the guard checks pushes made in error, it is no sandbox against the
agent.

## Hand-written gate logs

`route_state.py --hook` refuses an edit tool on a `lanes/*gate*.log`, `sed -i`/`perl -i` on one,
interpreter code that writes one, and `echo`/`printf`/heredoc text spelling `exit=`, `dirty=` or
`sha=` redirected into one. **Not caught**: a value built to hide the claim, a log named through a
glob or a computed path. It reads what a command says, not why.

## Stage checkers (the lead runs them at each gate)

| Script | Establishes | Does not establish |
|---|---|---|
| `decision_check.py` | Every SETTLED row cites a ruling or document, not only today's code; every requirement dimension has an owner or N/A; every review finding has a disposition | That a ruling is right |
| `criteria_check.py` | Every acceptance criterion in the spec has an id, and every id maps to a plan task and a test file | That the test exists, runs or checks the criterion |
| `plan_lint.py` | A plan has the structure an executor needs (it catches truncated plans) | That the plan is correct |
| `scope_check.py` | Every file a plan promises is created by some task; no two plans of one wave change the same file; every planned file cites an ask or a user ruling; a merged lane changed no file outside its plan | Exact coverage: the match is by path text, a heuristic (`failure-modes` F25) |
| `test_check.py` | The acceptance tests a commit range deleted, skipped, weakened or edited after they were written | That the remaining tests are meaningful; it lists, the lead rules |

## Hooks on the lead and its agents

| Hold | Limit |
|---|---|
| A Stage 5 wave's dispatches wait for a recorded budget and the user's answer, and past 125 % of it for a new one; under the user's live budget grant (`--grant budget <F>M`, or `standing`: the estimate it was granted on × 1.25) a figure at or under its ceiling needs no answer and the hold comes past that ceiling. Every pre-push review dispatch meets it, whatever its name, a seven-sins claim verifier too | Headless (`claude -p`) has no user, so it holds nothing: cap the run with `--max-budget-usd` |
| While a route is active, an outward action asks the user — unless a live grant from the user's own words covers its verb, its repository and its ref or item — and is refused to agents, grant or none: a `gh`/`glab` subcommand off its read-only list, a package, image or release publish, an HTTP write to a host that is not loopback, a remote ref delete by `git push`. A command whose run the check cannot read — a script it cannot open or writes first, a shell fed a program's output, a computed name or body, an unknown runner option, an unreadable `make`/`npm run` entry, an interpreter body it cannot read whole — runs, for the lead and agents alike: only an action the check reads as outward is held, and an unreadable part beside one does not hide it | Reads files, never runs one. Not classified: deploy tools (`vercel`, `firebase deploy`, `terraform apply`, `kubectl apply`, …); a publish by a tool off the check's publisher list; a program a package runner runs by its literal name (`npx`, `npm exec`, `pnpm dlx`, `yarn dlx`, `bunx`, `uvx`, `pipx run`): its own code, as any installed tool's (a publisher run so is read); a tool's own plugin and config loading where the check does not model the tool (`pytest -p mod`, `conftest.py`, a config file the tool finds by itself); task runners other than `make` and the npm family; a computed name inside a non-shell file (`"pu"+"sh"`); a verb, noun or method only a computed word gives, one the line's own assignments do not fill (`npm $V`, `gh $X`, `curl -X $M`, a command substitution, a `read`); a static one (bare, `export`, `declare`, `local`, `readonly`, `typeset`, an array, a `for` list) is read as each value it may take: every static value the line gives it, a later `export V` or `readonly V` keeping them, a computed assignment or a `source` adding none and removing none (`V=publish; V=$(cat x); npm $V` holds), and a name the line also sets to a value it cannot name, or `source`s past, is read unfilled too, held if any reading is outward (`X=--version; X=$(cat y); gh $X pr merge 1` holds); an attribute of `declare`, `local` or `typeset` only adds readings: `-l` or `-u` each later static value cased, character by character, beside it (`declare -u V; V=publish; npm $V` holds), `-i`, `-n` or `-A` the value unread; a name with no static value, and an associative array's keyed element (`${M[k]}`), stay unread; a line with more value combinations than `FILLS` (32) is read only in part; a process an interpreter's program file starts (its text is never read as commands, so a docstring or comment naming one runs; a pwsh script's alone is, by `pwsh -File x.ps1` or as `./x.ps1` by its `#!`); a file written by a program other than those it lists (`sed -i`, `base64 -d >`); a container's or remote host's own files; config a tool finds itself: a repo's or the user's git config, `~/.ssh/config`, `.npmrc`, `.yarnrc`, `.yarnrc.yml`, `bunfig.toml` (project, user or global), rg's and ack's config files, `.curlrc`, `.wgetrc` and httpie's config; dependencies' own install scripts in `node_modules`, and `npm pack`'s prepack, prepare and postpack scripts; an interpreter's module resolution past the options and variables it reads (site-packages, `.pth`, `node_modules`, gems). curl's, wget's and httpie's options come from curl 8.5, wget 1.21 and a fixed httpie list: a newer option, long or short, is unread (a write beside it is still read). A PowerShell script (`pwsh -File x.ps1`, or `./x.ps1` by its `#!`) is read as one word list, so a program word and an outward verb anywhere in it hold the call, on separate lines too (`npm ci`, later `Write-Host "publish"`): run it with the lead's go, or name its steps. A plain push is the push gate's (above). Interpreter bodies: a Python body that builds its command in a variable runs (`c=[…]; subprocess.run(c)`), and a body in another language is never read whole; a process a body starts through a call outside `spawns.py`'s tables (`invoke.run`, `sh`, `plumbum`, `fabric`, an encoded payload, an HTTP library) is not read as that call — the body keeps the word reading, so a literal `gh pr merge` in it holds while an encoded payload or an HTTP library's write runs; a Python body that only prints or computes runs unheld only when its line is that one interpreter command alone (`python3 -c …` or `python3 - <<'EOF'`, a few flags, `2>&1` or `/dev/null` redirects) — piped, chained, or behind `cd` or an assignment its words are read as on any line, so a string naming `gh`, `curl` or a push in it holds: put such a probe in a file and run `python3 -I <file>`. Near hosts: a loopback or WSL-host port that forwards or relays to a far host (a port forward, a tunnel) reads as near — an HTTP write to it runs, a push to it skips the gate proof; a computed URL with a literal loopback head runs (`http://127.0.0.1:8080/$P`: scheme, host, port, then `/`), and a script's top-level `name=$N` reads its literal argument (`u=$1` in `s.sh`, run as `bash s.sh <url>`); a URL whose host is the WSL gateway written as `$(ip route … default …)` reads as near only under WSL with NAT networking (`wslinfo --networking-mode` prints `nat`), and only on a line that defines no function, runs no builtin or reserved word but `echo`, `true`, `false`, `:`, `test`, `[` and `pwd` and no computed command name, and assigns no `PATH`, `BASH_ENV`, `ENV` or `IFS` — so a write to the gateway on a line with `cd`, `if` or `printf` holds; a `file:` URL with a `\`, or a path opening `//`, holds (a Windows program reads it as a network share). curl: a `-K` config file (`--config`) is never read, so curl given one holds as a write to a far host, to loopback too; `-L` holds a write as a redirect it may follow, with `--max-redirs 0` too (the reader does not read `--max-redirs`). GNU `sed`'s `e` command, which runs its text, is not read. Grants: the doubt words that refuse a quote are a denylist (a doubt worded otherwise is not seen); the notice that marks a question timed out while the user was away is matched by unmeasured wording (`AWAY_NOTICE`), and a miss lets a selected answer by; a grant pass is no `allow`: the user's own ask rules still prompt; ssh `Host` aliases compare as written (`~/.ssh/config` is not read); the use count counts passes, not results. A grant is checked again against its lead session's transcript at each use, so one written into the marker by hand covers nothing; a user record forged inside the transcript file is not caught (the transcript is trusted as the user's record), nor a grant the lead dropped and written back by hand with its own quote — its words were the user's, in this run |
| A command that may set a bypass (`DSP_SKIP_PUSH_GUARD`, `DSP_SKIP_REVIEW`) asks the user, naming the one it skips; an agent's is blocked. Naming it in a search, a log query, a commit message or a comment is no bypass | Reads assignments, setter builtins, aliases and NAME=value words, quotes removed: a bypass in a file the command writes as a heredoc and sources, a name assembled from pieces, held in a `for` list or set by arithmetic (`(( NAME = 1 ))`) reaches git's hook unseen. Where git's hook is installed, a review skip is asked before the hook checks the gate; the hook still holds an ungated commit |
| A route agent's write to a route marker is refused, the deny naming what matched: route_state.py --activate/--end/--gate-rule/--gate-unrule/--install-pre-push (any abbreviation), a `>` redirect to a marker file, a marker file as a word or an option's value (`--log-file=<marker>`) of a program that is no reader (`cat`, `jq`, `grep` … read it; `xxd`, `less`, `rg` and `file` with `-C` can write a file or run a program, so are none), a Python string, module or stdin in a call naming route_state and one of those modes, or an edit of the marker | Reads the parsed command and the edited path, its symlinks followed; a check that raises lets the call run. Not seen: a renamed copy of the script; a program, or a `-c` body, that builds the script's or the marker's name or a mode word, or writes the marker itself; a hard link made earlier under another name. The check catches an agent's mistake; it is not a sandbox |
| An agent ending its turn while its own background job runs is sent back, twice per job at most | Reads the agent's transcript |
| A task group past 200k context is told to finish and return | Reads the agent's transcript |
| The lead's message to a pre-push review seat past 150k context is refused | Reads the seat's transcript by name, a seat being a pre-push pair name or a name the review-rounds record holds; a seat it cannot find passes |
| A pre-push review dispatch that would open the 4th review round of one cycle (a branch and its commits on far remotes; one round more per `--review more` answer) is denied with one ask to the user, naming the findings and the spend: waive (`--review off`, or `--sins off` when the sins are on), one more round (`--review more`), or rethink the change (`--review rethink`, which starts the count again); from round 3 a dispatch is told to review only the delta | A review dispatch is one whose prompt names a `reviews/p<P>-push<n>` path, or a seat named as the pair is (`hunt-state-`, `hunt-product-`): a renamed seat writing elsewhere is not counted. A push by URL moves no tracking ref, so its cycle goes on; a push or fetch that moves the branch on a far remote starts a new one. A round of stem `?`, known by the pair's names alone, never closes by a verdict. Held though no new review starts: any message to a seat of a closed round counts as a new round, a clarifying question too; a seven-sins claim verifier whose prompt names `reviews/p<P>-push<n>/` counts against the cap. An answer's quote is checked for being the user's whole words, one recorded answer per user answer, never for its meaning: `--review rethink` on words that said "one more" is recorded, and printed as such |
| A gate silent for `DSP_GATE_STALL_MIN` minutes gets a `stalled=` line in its log and on stderr from `gate.py`, and another at each doubling of that silence; nothing ends the gate, and the one wait loop (`dsp_route/jobs.py`) ends on a `stalled=` line newer than its start | It reports silence, not a hang: a stuck step that prints more often than every `DSP_GATE_STALL_MIN` minutes is never reported, and a step whose output goes to a file reads as silence. A `stalled=` line written between two 240-s waits is seen at the next doubling; a rerun that truncates the log a wait reads hides a stall from that wait (it counts the old lines). SIGKILL to `gate.py` itself orphans the child group; `kill <pid>` ends it |
| The lead's own writes to the route's repository past two files are refused, in the main checkout as in a lane's worktree: execution is a group's (a rebase, merge or cherry-pick in progress passes until its branch is pushed) | Counts edit-tool files and what a Bash command writes — redirects, `tee`, `sed -i`, `perl -i`, `patch`, `git apply` — every shell's `-c` operand, here-string and heredoc read too. Not counted: a string piped into a shell (`echo '… > f' \| bash`), a file a computed word names, a relative redirect after a `cd` |
| A dispatch the budget hold meets waits while what the round was planned on moved — the base's upstream, an assumed ref — until the user picks pin, catch-up or merge (`--budget … --base pin\|catch-up\|merge`) | Reads git as of the last fetch. A move that shares no file with the route is left out (the report shows it), so a semantic conflict in a file outside the route's files goes unflagged until a gate runs on the moved base |
| The lead's `exec-` dispatches wait while `decision_check.py` fails | Only for a phase whose index did not exist at its first `--activate` |

## When a hook itself fails

A check that fails lets the call through: a broken install must not stop every session's tool
calls, so no hook carries `onFailure: "block"` — at an accepted cost: a hook that crashes or times
out lets the call through unchecked. While a route is active, a check whose pass would
let a push or a find-only agent's write through holds instead: the Bash hook
blocks a push-shaped command it failed to read, and the pre-push hook holds a route's pushes when
the guard it calls is gone (the plugin moved or was removed: re-run `--activate`). An outward
or marker check that throws passes the call, as an unreadable command does (F81). Every git call of
one hook run shares a 30 s deadline (`HOOK_GIT_SECONDS`), so a hung git never stalls a tool call:
past it the Bash hook blocks the command, the pre-push hook holds the push, and
`route_state.py --hook` refuses a review comment, a hand-written gate log and a `hunt-` agent's call,
each naming the timeout. A check
that only reports, or holds for the route's discipline, passes at the deadline as on any other
failure.

## What depends on Claude Code internals

The budget hold, the ETAs, the answer tally, the own-jobs wait, the context stop and
`usage_report.py` read the session transcripts (`~/.claude/projects/*/<session>.jsonl`), a format
Claude Code does not document. When it changes, those checks go quiet rather than wrong: each one
that cannot read a record lets the call through. The push gate, the gate runner and the stage
checkers read only git and the planning directory.
