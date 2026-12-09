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
`blocking=0` covers the commits since the remote's tip. A commit with no log of its own passes when
`git range-diff` pairs it in order as `=` with a gated head over merge-free ranges; a push to a
branch ruled `ungated` needs no log (never main or the default branch, a tag or a delete); a
`final:` check's log is needed on a push to main. The check runs in git's pre-push hook, on
the exact refs git sends, and `gate.py` writes the log itself.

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
(`python3 rel.py`) is not seen. Everywhere, a push is checked only as a command of its own —
`git push …` with static words, perhaps after `cd <path> &&`, no assignment, wrapper or git option
before `push`, no `--receive-pack` or `--exec`, no file written — by git's hook where it runs, else
by the Bash hook against the gate logs; any other push (beside `git status`, in a script, a fed
shell, an alias, `eval`, a loop, or run as another user, session, host or container) is held,
since what runs first may change what it sends. A hook planted, or a hooks directory changed, by an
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
| A Stage 5 wave's dispatches wait for a recorded budget and the user's answer | Headless (`claude -p`) has no user, so it holds nothing: cap the run with `--max-budget-usd` |
| While a route is active, an outward action asks the user and is refused to agents: a `gh`/`glab` subcommand off its read-only list, a package, image or release publish, an HTTP write to a host that is not loopback, a remote ref delete by `git push`. A command whose run the check cannot read — a script it cannot open or writes first, a shell fed a program's output, a computed name or body, an unknown runner option, an unreadable `make`/`npm run` entry, an interpreter body that starts a process — runs, for the lead and agents alike: only an action the check reads as outward is held, and an unreadable part beside one does not hide it | Reads files, never runs one. Not classified: deploy tools (`vercel`, `firebase deploy`, `terraform apply`, `kubectl apply`, …); a publish by a tool off the check's publisher list; a program a package runner runs by its literal name (`npx`, `npm exec`, `pnpm dlx`, `yarn dlx`, `bunx`, `uvx`, `pipx run`): its own code, as any installed tool's (a publisher run so is read); a tool's own plugin and config loading where the check does not model the tool (`pytest -p mod`, `conftest.py`, a config file the tool finds by itself); task runners other than `make` and the npm family; a computed name inside a non-shell file (`"pu"+"sh"`); a verb, noun or method only a computed word gives, one the line's own assignments do not fill (`npm $V`, `gh $X`, `curl -X $M`, a command substitution, a `read`); a static one (bare, `export`, `declare`, `local`, `readonly`, `typeset`, an array, a `for` list) is read as each value it may take: every static value the line gives it, a later `export V` or `readonly V` keeping them, a computed assignment or a `source` adding none and removing none (`V=publish; V=$(cat x); npm $V` holds), and a name the line also sets to a value it cannot name, or `source`s past, is read unfilled too, held if any reading is outward (`X=--version; X=$(cat y); gh $X pr merge 1` holds); an attribute of `declare`, `local` or `typeset` only adds readings: `-l` or `-u` each later static value cased, character by character, beside it (`declare -u V; V=publish; npm $V` holds), `-i`, `-n` or `-A` the value unread; a name with no static value, and an associative array's keyed element (`${M[k]}`), stay unread; a line with more value combinations than `FILLS` (32) is read only in part; a process an interpreter's program file starts (its text is never read as commands, so a docstring or comment naming one runs; a pwsh script's alone is, by `pwsh -File x.ps1` or as `./x.ps1` by its `#!`); a file written by a program other than those it lists (`sed -i`, `base64 -d >`); a container's or remote host's own files; config a tool finds itself: a repo's or the user's git config, `~/.ssh/config`, `.npmrc`, `.yarnrc`, `.yarnrc.yml`, `bunfig.toml` (project, user or global), rg's and ack's config files, `.curlrc`, `.wgetrc` and httpie's config; dependencies' own install scripts in `node_modules`, and `npm pack`'s prepack, prepare and postpack scripts; an interpreter's module resolution past the options and variables it reads (site-packages, `.pth`, `node_modules`, gems). curl's, wget's and httpie's options come from curl 8.5, wget 1.21 and a fixed httpie list: a newer option, long or short, is unread (a write beside it is still read). A PowerShell script (`pwsh -File x.ps1`, or `./x.ps1` by its `#!`) is read as one word list, so a program word and an outward verb anywhere in it hold the call, on separate lines too (`npm ci`, later `Write-Host "publish"`): run it with the lead's go, or name its steps. A plain push is the push gate's (above) |
| A command that may set a bypass (`DSP_SKIP_PUSH_GUARD`, `DSP_SKIP_REVIEW`) asks the user, naming the one it skips; an agent's is blocked. Naming it in a search, a log query, a commit message or a comment is no bypass | Reads assignments, setter builtins, aliases and NAME=value words, quotes removed: a bypass in a file the command writes as a heredoc and sources, a name assembled from pieces, held in a `for` list or set by arithmetic (`(( NAME = 1 ))`) reaches git's hook unseen. Where git's hook is installed, a review skip is asked before the hook checks the gate; the hook still holds an ungated commit |
| A route agent's write to a route marker is refused, the deny naming what matched: route_state.py --activate/--end/--gate-rule/--gate-unrule/--install-pre-push (any abbreviation), a `>` redirect to a marker file, a marker file as a word or an option's value (`--log-file=<marker>`) of a program that is no reader (`cat`, `jq`, `grep` … read it; `xxd`, `less`, `rg` and `file` with `-C` can write a file or run a program, so are none), a Python string, module or stdin in a call naming route_state and one of those modes, or an edit of the marker | Reads the parsed command and the edited path, its symlinks followed; a check that raises lets the call run. Not seen: a renamed copy of the script; a program, or a `-c` body, that builds the script's or the marker's name or a mode word, or writes the marker itself; a hard link made earlier under another name. The check catches an agent's mistake; it is not a sandbox |
| An agent ending its turn while its own background job runs is sent back, twice per job at most | Reads the agent's transcript |
| A task group past 200k context is told to finish and return | Reads the agent's transcript |
| The lead's message to a pre-push review seat past 150k context is refused | Reads the seat's transcript by name, a seat being a pre-push pair name or a name the review-rounds record holds; a seat it cannot find passes |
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
